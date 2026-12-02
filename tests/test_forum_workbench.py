"""W2.3 论坛试点接入工作台：经 workbench 的正常服务路径完成配置、预览、手动与定时。

不访问网络。全部用随库交付的合成回放数据源（fixtures/forum-synthetic），真实数据源只被
创建、不被请求。授权检查、限流占位、版本保存、后台运行、证据读取都是 workbench 的真实代码。

在仓库根目录运行：python3 -m unittest tests.test_forum_workbench
"""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pigsy_scout import forum, forum_workbench as fw, workbench

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "forum-synthetic"
import inspect as _inspect

# 主线是否已让框架预览跳过预扣；探测的是共享文件本身，对方改好后自动启用对应用例
_PREVIEW_SKIPS_PRECHARGE = "rate_limit_per_request" in _inspect.getsource(
    workbench.WorkbenchStore.preview_source)
REPLAY = "forum-synthetic-replay"


class ForumWorkbenchCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        for name in ("forum-synthetic", "forum-synthetic-electronics", "forum-synthetic-engineering"):
            shutil.copytree(FIXTURES.parent / name, self.root / "fixtures" / name)
        fw.register()
        self.wb = workbench.WorkbenchStore(self.root / "data" / "workbench.sqlite", self.root)
        sources = fw.ensure_sources(self.wb)
        self.assertEqual(sorted(s["source_id"] for s in sources), sorted([
            "boardgames-stackexchange-api", REPLAY, "electronics-stackexchange-api",
            "electronics-synthetic-replay", "engineering-stackexchange-api", "engineering-synthetic-replay"]))
        self.assertFalse((self.root / "data" / "forum-shared").exists())  # 登记来源不发任何请求
        self.live_requests = 0

    def scout(self, name, keywords, **extra):
        scout = self.wb.create_scout(
            name=name, path_type="forum",
            config={"source": {"source_id": REPLAY, "forum_keywords": keywords, **extra}},
        )
        self.wb.set_scout_status(scout["scout_id"], "enabled")
        return scout

    def shared(self, source=None, fetch_fn=None):
        source = source or self.wb.get_source(REPLAY)
        key, _ = fw.input_key(self.wb, source, fetch_fn)
        state = forum.ForumState(fw.shared_state_path(self.wb, source["config"]["site"], key))
        self.addCleanup(state.close)
        return state

    def test_register_is_idempotent_and_lists_one_forum_connector(self):
        fw.register()
        self.assertEqual(sum(1 for c in workbench.list_connectors() if c["id"] == fw.CONNECTOR), 1)
        self.assertEqual(len(fw.ensure_sources(self.wb)), 6)

    def test_scout_rules_are_normalized_into_the_version(self):
        scout = self.scout("规则", "Custom, custom，manufacturer", forum_window_days=7,
                           forum_schedule_minutes=90)
        src = self.wb.get_version(scout["active_version_id"])["config"]["source"]
        self.assertEqual(src["forum_keywords"], ["custom", "manufacturer"])
        self.assertEqual((src["forum_window_days"], src["forum_schedule_minutes"], src["forum_site"]),
                         (7, 90, "synthetic"))
        self.assertEqual(src["purpose"], "forum_scouting")
        self.assertIn("post_id", self.wb.get_version(scout["active_version_id"])["config"]["pooling"]["dedup_key"])

    def test_invalid_rules_are_rejected_on_save(self):
        for bad in ({"forum_keywords": " "}, {"forum_schedule_minutes": 5}, {"forum_window_days": 400},
                    {"forum_pagesize": 101}):
            with self.subTest(bad=bad), self.assertRaises(workbench.WorkbenchError):
                self.wb.create_scout(name="坏", path_type="forum",
                                     config={"source": {"source_id": REPLAY, **bad}})

    def test_source_preview_through_workbench_is_marked_replay(self):
        result = self.wb.preview_source(REPLAY)
        self.assertTrue(result["ok"], result)
        preview = result["preview"]
        self.assertEqual((preview["data_class"], preview["total"], preview["matched"]), ("replay", 4, 2))
        self.assertEqual(preview["shown"], 4)
        self.assertIn("Stack Exchange", preview["attribution"])
        self.assertEqual(preview["items"][0]["content_license"], "CC BY-SA 4.0")
        self.assertTrue(all(i["url"].startswith("https://example.invalid/questions/") for i in preview["items"]))
        self.assertEqual(self.shared().identity_counts()["total"], 4)
        # 预览不写当批
        self.assertEqual(self.shared().conn.execute("SELECT COUNT(*) FROM forum_members").fetchone()[0], 0)

    def live_source(self, name, **config):
        return self.wb.create_source(
            name=name, connector=fw.CONNECTOR, access_mode=fw.ACCESS_MODE, description="",
            data_scope="", auth_subject="合成", allowed_purposes=[fw.FORUM_PURPOSE], usage_policy="allowed",
            auth_note="测试", rate_limit_per_hour=120, endpoint_or_path="https://example.invalid",
            config={"site": "synthetic", "keywords": ["custom"], **config})

    def injected(self, tag, first_page=None):  # noqa: E731
        recording = fw.replay_fetch(self.root / "fixtures" / "forum-synthetic")

        def fetch(url):
            if "page=1" in url and first_page is not None:
                return first_page
            return recording(url)

        fetch.replay_fingerprint = tag
        fetch.demo_observed_at = fw.demo_observed_at(self.wb, self.wb.get_source(REPLAY))
        return fetch

    def test_preview_respects_authorization_and_rate_limit(self):
        # 来源每小时只允许 1 次：第一页占位成功，第二页的占位被拒，不发第二个请求
        self.wb.update_source(REPLAY, rate_limit_per_hour=1)
        limited = fw.preview_scout(self.wb, self.scout("限流", "custom")["scout_id"])
        self.assertFalse(limited["ok"])
        self.assertFalse(limited["rate_limit"]["allowed"])
        self.assertEqual(self.wb.check_rate_limit(REPLAY, 1)["used_last_hour"], 1)
        # 框架预览不预扣：第一页占位被拒，以错误形式返回、不发明知请求
        with self.assertRaises(workbench.WorkbenchError) as caught:
            self.wb.preview_source(REPLAY, purpose="forum_scouting")
        self.assertIn("频率上限", str(caught.exception))
        self.assertEqual(self.wb.check_rate_limit(REPLAY, 1)["used_last_hour"], 1)
        self.wb.update_source(REPLAY, rate_limit_per_hour=120, usage_policy="forbidden", auth_note="站点撤回许可")
        blocked = fw.preview_scout(self.wb, self.scout("阻断", "custom")["scout_id"])
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["auth"]["status"], "forbidden")

    def test_manual_run_freezes_members_hits_and_evidence(self):
        scout = self.scout("手动", "custom, manufacturer")
        run_row = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual(run_row["status"], "succeeded", run_row["error_message"])
        self.assertEqual(run_row["summary"]["data_class"], "replay")
        self.assertEqual(run_row["summary"]["ingest_channel"], "forum_replay")
        # 取到 5 条（7001 跨两页重复），冻结为 4 名成员，2 条命中进入条目
        self.assertEqual((run_row["summary"]["fetched"], run_row["summary"]["parsed"],
                          run_row["summary"]["batch_members"], run_row["summary"]["evaluated_items"]), (5, 4, 4, 2))
        self.assertEqual(sorted(i["item_key"] for i in run_row["items"]), ["synthetic:7001", "synthetic:7004"])
        item = next(i for i in run_row["items"] if i["item_key"] == "synthetic:7001")
        self.assertEqual(item["final_outcome"], "verify")
        self.assertEqual(item["notice_url"], "https://example.invalid/questions/7001/synthetic-one")
        self.assertIn("[关键词 custom]", item["reason"])
        self.assertIn("Stack Exchange", item["reason"])
        evidence = self.wb.get_run_evidence(run_row["run_id"])
        self.assertEqual(len(evidence), 2)
        self.assertTrue(all(e["verified"] for e in evidence))
        self.assertEqual(len(evidence), len(run_row["items"]))  # 一个帖子一条独立证据
        self.assertTrue(all(e["notice_url"] for e in evidence))
        self.assertFalse(any(e["buyer_name"] or e["buyer_id"] for e in evidence))  # 作者不是买家
        members = fw.handle(self.wb, "GET", f"/api/forum/runs/{run_row['run_id']}/members")[1]["members"]
        self.assertTrue(all(m["author_name"] and m["content_license"] for m in members))
        single = self.wb.get_run_item(run_row["run_id"], "synthetic:7004")
        self.assertEqual(single["evidence"][0]["ocid"], "synthetic:7004")

    def test_second_scout_and_preview_do_not_overwrite_first_batch(self):
        first = self.wb.start_run(self.scout("甲", "custom")["scout_id"], sync=True)
        second = self.wb.start_run(self.scout("乙", "rules")["scout_id"], sync=True)
        third = self.scout("丙", "custom")
        fw.preview_scout(self.wb, third["scout_id"])
        reread_first = self.wb.get_run(first["run_id"])
        reread_second = self.wb.get_run(second["run_id"])
        self.assertEqual([i["item_key"] for i in reread_first["items"]], ["synthetic:7004", "synthetic:7001"])
        self.assertEqual([i["item_key"] for i in reread_second["items"]], ["synthetic:7002"])
        self.assertEqual(reread_first["summary"]["batch_sha256"], first["summary"]["batch_sha256"])
        self.assertEqual(reread_second["summary"]["batch_sha256"], second["summary"]["batch_sha256"])
        self.assertNotEqual(first["summary"]["batch_sha256"], second["summary"]["batch_sha256"])
        self.assertEqual(self.shared().identity_counts()["total"], 4)

    def test_zero_hit_batch_reports_zero_and_earlier_batch_unchanged(self):
        earlier = self.wb.start_run(self.scout("早", "custom")["scout_id"], sync=True)
        later = self.wb.start_run(self.scout("晚", "zzz-nothing")["scout_id"], sync=True)
        self.assertEqual((later["summary"]["batch_members"], later["summary"]["evaluated_items"]), (4, 0))
        self.assertEqual(later["items"], [])
        state = forum.ForumState(Path(later["pool_db_path"]))
        try:
            self.assertEqual(forum.batch_counts(state, later["run_id"])["matched"], 0)
        finally:
            state.close()
        self.assertEqual(self.wb.get_run(earlier["run_id"])["summary"]["batch_sha256"],
                         earlier["summary"]["batch_sha256"])
        self.assertEqual(len(self.wb.get_run(earlier["run_id"])["items"]), 2)

    def test_retry_reruns_same_version_without_new_identity(self):
        scout = self.scout("重试", "custom")
        run_row = self.wb.start_run(scout["scout_id"], sync=True)
        retry = self.wb.retry_run(run_row["run_id"], sync=True)
        self.assertEqual(retry["status"], "succeeded")
        self.assertEqual(retry["trigger_kind"], "retry")
        self.assertEqual(retry["version_id"], run_row["version_id"])
        self.assertEqual([i["item_key"] for i in retry["items"]], [i["item_key"] for i in run_row["items"]])
        self.assertEqual((retry["summary"]["inserted"], retry["summary"]["batch_sha256"]),
                         (0, run_row["summary"]["batch_sha256"]))

    def test_scheduled_run_waits_for_interval_and_shares_cache(self):
        scout = self.scout("定时", "custom", forum_schedule_minutes=60)
        manual = self.wb.start_run(scout["scout_id"], sync=True)
        soon = fw.run_scheduled(self.wb, scout["scout_id"], sync=True)
        self.assertFalse(soon["started"])
        self.assertIn("未到 60 分钟", soon["reason"])
        later = datetime.fromisoformat(manual["observed_at"].replace("Z", "+00:00")) + timedelta(minutes=61)
        due = fw.run_scheduled(self.wb, scout["scout_id"], sync=True, now_dt=later)
        self.assertTrue(due["started"], due)
        self.assertEqual(due["run"]["trigger_kind"], "scheduled")
        self.assertEqual(due["run"]["summary"]["evaluated_items"], manual["summary"]["evaluated_items"])
        self.assertEqual(self.wb.list_runs(scout_id=scout["scout_id"])[0]["summary"]["cache_hits"], 2)
        self.assertEqual([d["scout_id"] for d in fw.due_scouts(self.wb, later)], [scout["scout_id"]])
        self.assertEqual(fw.due_scouts(self.wb), [])

    def test_blocked_source_never_reaches_the_forum_client(self):
        scout = self.scout("阻断", "custom")
        self.wb.update_source(REPLAY, usage_policy="missing_auth", auth_note="缺授权依据")
        run_row = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual((run_row["status"], run_row["ingest_channel"]), ("blocked", "blocked_before_fetch"))
        self.assertIn("缺授权依据", run_row["error_message"])
        self.assertFalse(fw.shared_state_path(self.wb, "synthetic").exists())

    def test_items_keep_attribution_apart_from_buyer_and_deadline(self):
        run_row = self.wb.start_run(self.scout("署名", "custom, manufacturer")["scout_id"], sync=True)
        item = next(i for i in run_row["items"] if i["item_key"] == "synthetic:7001")
        self.assertIsNone(item["buyer"])
        self.assertEqual(item["deadline_raw"], "")
        self.assertEqual((item["author_name"], item["content_license"]), ("Synthetic Maker", "CC BY-SA 4.0"))
        self.assertEqual(len(item["matched_keywords"]), 2)
        self.assertEqual(item["evidence_count"], 1)  # 词数不是证据数
        self.assertEqual(len(item["release_ids"]), 1)
        preview = self.wb.preview_source(REPLAY)["preview"]["items"][0]
        self.assertIsNone(preview["buyer"])
        self.assertIsNone(preview["deadline"])
        self.assertEqual((preview["evidence_count"], preview["content_license"]), (1, "CC BY-SA 4.0"))

    def test_live_and_replay_inputs_on_same_site_are_isolated_both_ways(self):
        calls = []
        calls = []
        recording = fw.replay_fetch(self.root / "fixtures" / "forum-synthetic")

        def counted(url):
            calls.append(url)
            return recording(url)

        counted.replay_fingerprint = "injected-test-input"
        counted.demo_observed_at = fw.demo_observed_at(self.wb, self.wb.get_source(REPLAY))
        live_source = self.wb.create_source(
            name="同名的真实来源", connector=fw.CONNECTOR, access_mode=fw.ACCESS_MODE, description="",
            data_scope="", auth_subject="合成", allowed_purposes=[fw.FORUM_PURPOSE], usage_policy="allowed",
            auth_note="测试", rate_limit_per_hour=120, endpoint_or_path="https://example.invalid",
            config={"site": "synthetic", "keywords": ["custom"]},
        )
        replay = self.wb.start_run(self.scout("录制", "custom")["scout_id"], sync=True)
        # 对真实来源注入另一份输入：结果如实标为回放，且不与录制来源共用任何东西
        live = self.wb.start_run(self.wb.create_scout(
            name="注入输入", path_type="forum",
            config={"source": {"source_id": live_source["source_id"], "forum_keywords": "custom"}},
        )["scout_id"], sync=True, fetch_fn=counted)
        self.assertEqual((replay["summary"]["data_class"], live["summary"]["data_class"]), ("replay", "replay"))
        self.assertIn("input=replay-", live["summary"]["input_ref"])
        self.assertNotEqual(live["summary"]["input_ref"].split("input=")[1],
                            replay["summary"]["input_ref"].split("input=")[1])
        self.assertEqual(len(calls), 2)  # 各自发请求，没有共用缓存
        replay_state = self.shared()
        live_state = self.shared(live_source, counted)
        self.assertNotEqual(replay_state.path, live_state.path)
        self.assertEqual((replay_state.identity_counts()["total"], live_state.identity_counts()["total"]), (4, 4))
        expected = sorted("synthetic-replay-" + tag + ".sqlite" for tag in (
            "injected-test-input", fw.replay_fingerprint(self.root / "fixtures" / "forum-synthetic")))
        actual = sorted(p.name for p in (self.root / "data" / "forum-shared").glob("synthetic-*.sqlite"))
        self.assertEqual(actual, expected)
        self.assertFalse((self.root / "data" / "forum-shared" / "api-live.sqlite").exists())  # 没有真实请求

    def test_two_recordings_with_same_site_are_isolated(self):
        other = self.root / "fixtures" / "forum-synthetic-b"
        shutil.copytree(self.root / "fixtures" / "forum-synthetic", other)
        page = json.loads((other / "page-1.json").read_text())
        page["items"][0]["title"] = "Edited recording title"
        (other / "page-1.json").write_text(json.dumps(page))
        self.wb.create_source(
            name="另一份录制", connector=fw.CONNECTOR, access_mode=fw.ACCESS_MODE, description="",
            data_scope="", auth_subject="合成", allowed_purposes=[fw.FORUM_PURPOSE], usage_policy="allowed",
            auth_note="", rate_limit_per_hour=120, endpoint_or_path="fixtures/forum-synthetic-b",
            config={"site": "synthetic", "replay_dir": "fixtures/forum-synthetic-b", "keywords": ["custom"]},
        )
        first = self.wb.start_run(self.scout("录制一", "custom")["scout_id"], sync=True)
        second = self.wb.start_run(self.wb.create_scout(
            name="录制二", path_type="forum",
            config={"source": {"source_id": next(s["source_id"] for s in self.wb.list_sources()
                                                 if s["name"] == "另一份录制"), "forum_keywords": "custom"}},
        )["scout_id"], sync=True)
        self.assertNotEqual(first["summary"]["batch_sha256"], second["summary"]["batch_sha256"])
        titles = {m["title"] for m in self.wb.get_run(second["run_id"])["items"]}
        self.assertIn("Edited recording title", titles)
        self.assertNotIn("Edited recording title", {m["title"] for m in self.wb.get_run(first["run_id"])["items"]})
        files = sorted(p.name for p in (self.root / "data" / "forum-shared").glob("synthetic-*.sqlite"))
        self.assertEqual(len(files), 2)

    def test_posts_after_frozen_upper_bound_do_not_enter_batch_even_on_retry(self):
        late = json.loads((self.root / "fixtures" / "forum-synthetic" / "page-1.json").read_text())
        late["items"][0]["creation_date"] += 86_400  # 晚于观察时刻一天；7001 在两页都出现
        directory = self.root / "fixtures" / "forum-synthetic"
        (directory / "page-1.json").write_text(json.dumps(late))
        page_two = json.loads((directory / "page-2.json").read_text())
        page_two["items"][1]["creation_date"] += 86_400
        (directory / "page-2.json").write_text(json.dumps(page_two))
        observed = "2023-11-14T23:00:00Z"  # 样本在 22:13 发布，晚发的那条在次日
        scout = self.scout("上界", "custom, manufacturer")
        run_row = self.wb.start_run(scout["scout_id"], sync=True, observed_at=observed)
        self.assertEqual(run_row["status"], "succeeded", run_row["error_message"])
        self.assertEqual((run_row["summary"]["excluded_after_window"], run_row["summary"]["batch_members"]), (2, 3))
        self.assertNotIn("synthetic:7001", [i["item_key"] for i in run_row["items"]])
        retry = self.wb.retry_run(run_row["run_id"], sync=True)
        self.assertEqual([i["item_key"] for i in retry["items"]], [i["item_key"] for i in run_row["items"]])
        self.assertEqual(retry["summary"]["window_to"], run_row["summary"]["window_to"])
        self.assertEqual(retry["summary"]["batch_sha256"], run_row["summary"]["batch_sha256"])

    def test_frozen_version_is_verified_and_same_run_is_not_overwritten(self):
        import hashlib
        scout = self.scout("版本", "custom")
        run_row = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual(run_row["summary"]["batch_intact"], run_row["summary"]["batch_members"])
        state = forum.ForumState(Path(run_row["pool_db_path"]))
        try:
            members = forum.batch_members(state, run_row["run_id"])
            edited = [dict(m, body="<p>later edit</p>", body_sha256="later") for m in members]
            frozen_at = run_row["summary"]["observed_at"]
            forum.freeze_batch(state, run_row["run_id"], edited, scout_id=scout["scout_id"],
                               version_id=run_row["version_id"], trigger="manual", observed_at=frozen_at)
            after = forum.batch_members(state, run_row["run_id"])
            self.assertEqual([m["body_sha256"] for m in after], [m["body_sha256"] for m in members])
            self.assertEqual(len(forum.revisions(state, run_row["run_id"])), len(members))
            # 参与匹配的字段被改动可检出
            state.conn.execute("UPDATE forum_members SET title = 'Tampered' WHERE post_id = 7001")
            state.conn.execute("UPDATE forum_members SET hits = '[]' WHERE post_id = 7004 AND matched = 1")
            state.conn.commit()
            by_id = {m["post_id"]: m for m in forum.batch_members(state, run_row["run_id"])}
            self.assertFalse(by_id[7001]["intact"])
            self.assertFalse(by_id[7004]["hits_reproduced"])
            self.assertTrue(by_id[7002]["intact"] and by_id[7002]["hits_reproduced"])
            status, body = fw.handle(self.wb, "GET", f"/api/forum/runs/{run_row['run_id']}/members")
            self.assertEqual((body["counts"]["intact"], len(body["revisions"])), (2, len(members)))
        finally:
            state.close()

    def test_rate_limit_charges_per_real_upstream_request(self):
        self.wb.update_source(REPLAY, rate_limit_per_hour=100)
        used = lambda: self.wb.check_rate_limit(REPLAY, 100)["used_last_hour"]  # noqa: E731
        scout = self.scout("计费", "custom")
        self.assertEqual(self.wb.start_run(scout["scout_id"], sync=True)["summary"]["upstream_requests"], 2)
        self.assertEqual(used(), 2)  # 两个冷页：预扣算第一页，第二页再扣一次
        cached = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual(cached["summary"]["upstream_requests"], 0)
        self.assertEqual(used(), 2)  # 全部命中缓存：不扣
        self.assertTrue(fw.preview_scout(self.wb, scout["scout_id"])["ok"])  # 缓存，不扣
        self.assertEqual(used(), 2)

        shared = self.shared()
        with shared.conn:
            shared.conn.execute("DELETE FROM forum_cache")  # 让缓存失效
        self.assertTrue(fw.preview_scout(self.wb, scout["scout_id"])["ok"])
        self.assertEqual(used(), 4)  # 按 Scout 预览：两个冷页各扣一次，没有预扣

    def test_quota_exhaustion_charges_once_and_rate_limit_blocks_before_sending(self):
        drained = json.dumps({"items": [], "has_more": True, "quota_remaining": 0}).encode()
        source = self.live_source("额度来源")
        scout = self.wb.create_scout(name="额度", path_type="forum",
                                     config={"source": {"source_id": source["source_id"], "forum_keywords": "custom"}})
        run_row = self.wb.start_run(scout["scout_id"], sync=True, fetch_fn=self.injected("injected-quota", drained))
        self.assertEqual(run_row["status"], "failed")
        self.assertIn("额度", run_row["error_message"])
        # 第一页报告额度耗尽后，第二页没有发出：框架预扣的那一次就是全部计费
        self.assertEqual(self.wb.check_rate_limit(source["source_id"], 120)["used_last_hour"], 1)
        shared = next((self.root / "data" / "forum-shared").glob("synthetic-replay-injected-quota.sqlite"))
        state = forum.ForumState(shared)
        try:
            self.assertEqual([r["status"] for r in reversed(state.requests())], ["ok", "quota_exhausted"])
        finally:
            state.close()


    def test_cached_request_succeeds_when_limit_is_already_full(self):
        self.wb.update_source(REPLAY, rate_limit_per_hour=2)
        scout = self.scout("满额", "custom")
        self.assertEqual(self.wb.start_run(scout["scout_id"], sync=True)["status"], "succeeded")
        self.assertEqual(self.wb.check_rate_limit(REPLAY, 2)["used_last_hour"], 2)  # 上限已满
        again = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual((again["status"], again["summary"]["upstream_requests"]), ("succeeded", 0))
        self.assertTrue(fw.preview_scout(self.wb, scout["scout_id"])["ok"])
        self.assertEqual(self.wb.check_rate_limit(REPLAY, 2)["used_last_hour"], 2)
        # 再要一次冷请求才会被拦：运行记为 blocked，请求不发出
        shared = self.shared()
        with shared.conn:  # 同一个连接里删除并提交，不留写锁
            shared.conn.execute("DELETE FROM forum_cache")
        blocked = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual(blocked["status"], "blocked", blocked["error_message"])
        self.assertIn("频率上限", blocked["error_message"])

    def test_concurrent_runs_share_requests_and_charge_each_upstream_page_once(self):
        import threading
        results = {}

        def worker(name):
            try:
                results[name] = self.wb.start_run(self.wb.scout_id_holder["scout_id"], sync=True)
            except Exception as exc:
                results[name] = exc

        self.wb.scout_id_holder = self.scout("并发", "custom")
        threads = [threading.Thread(target=worker, args=(n,)) for n in ("a", "b")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        for name in ("a", "b"):
            self.assertNotIsInstance(results[name], Exception), results[name]
            self.assertEqual(results[name]["status"], "succeeded", results[name]["error_message"])
        total = sum(r["summary"]["upstream_requests"] for r in results.values())
        self.assertEqual(total, 2)  # 两个冷页各只发一次、各扣一次
        self.assertEqual(self.wb.check_rate_limit(REPLAY, 120)["used_last_hour"], 2)
        self.assertEqual(results["a"]["summary"]["batch_sha256"], results["b"]["summary"]["batch_sha256"])

    @unittest.skipUnless(
        _PREVIEW_SKIPS_PRECHARGE,
        "主线 WorkbenchStore.preview_source 尚未按 rate_limit_per_request 跳过预扣",
    )
    def test_eight_concurrent_runs_keep_their_own_batches_and_counts(self):
        import threading
        scout = self.scout("八并发", "custom, manufacturer")
        results, errors = {}, []
        barrier = threading.Barrier(8)

        def worker(name):
            try:
                barrier.wait(15)
                results[name] = self.wb.start_run(scout["scout_id"], sync=True)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 8)
        hashes = set()
        for run_row in results.values():
            self.assertEqual(run_row["status"], "succeeded", run_row["error_message"])
            self.assertEqual(run_row["summary"]["batch_members"], 4)
            self.assertEqual(len(run_row["items"]), 2)
            hashes.add(run_row["summary"]["batch_sha256"])
            state = forum.ForumState(Path(run_row["pool_db_path"]))
            try:
                self.assertEqual([m["run_id"] for m in forum.batch_members(state, run_row["run_id"])][:1],
                                 [run_row["run_id"]] * 1)
                self.assertEqual(len(forum.batch_members(state, run_row["run_id"])), 4)  # 各批成员互不混入
            finally:
                state.close()
        self.assertEqual(len(hashes), 1)  # 同一输入，八批内容一致
        self.assertEqual(self.shared().identity_counts(), {"total": 4, "max_sightings": 16})  # 8 批 × 7001 跨两页两次
        self.assertEqual(self.wb.check_rate_limit(REPLAY, 120)["used_last_hour"], 2)  # 上游仍只有两个冷页

    def test_framework_preview_does_not_precharge(self):
        self.wb.update_source(REPLAY, rate_limit_per_hour=2)
        scout = self.scout("框架预览", "custom")
        self.assertEqual(self.wb.start_run(scout["scout_id"], sync=True)["status"], "succeeded")
        self.assertEqual(self.wb.check_rate_limit(REPLAY, 2)["used_last_hour"], 2)  # 上限已满
        self.assertTrue(self.wb.preview_source(REPLAY)["ok"])  # 全部命中缓存：不预扣、不被拦
        self.assertEqual(self.wb.check_rate_limit(REPLAY, 2)["used_last_hour"], 2)

    def test_title_only_change_returns_this_run_title_and_fingerprint(self):
        """同 Scout 同帖、正文不变只改标题：两次运行经通用原文入口各返回本次的标题与完整版本指纹。"""

        directory = self.root / "fixtures" / "forum-synthetic"
        scout = self.scout("改标题", "custom, manufacturer")
        first = self.wb.start_run(scout["scout_id"], sync=True)
        item1 = next(i for i in first["items"] if i["item_key"] == "synthetic:7001")
        page = json.loads((directory / "page-1.json").read_text())
        page["items"][0]["title"] = "Renamed custom card question"  # 正文不变
        (directory / "page-1.json").write_text(json.dumps(page))
        second = self.wb.start_run(scout["scout_id"], sync=True)
        item2 = next(i for i in second["items"] if i["item_key"] == "synthetic:7001")
        self.assertEqual(item1["body_sha256"], item2["body_sha256"])
        self.assertNotEqual(item1["version_sha256"], item2["version_sha256"])
        e1 = next(e for e in self.wb.get_run_evidence(first["run_id"]) if e["ocid"] == "synthetic:7001")
        e2 = next(e for e in self.wb.get_run_evidence(second["run_id"]) if e["ocid"] == "synthetic:7001")
        self.assertEqual((e1["title"], e1["release_id"]), (item1["title"], item1["version_sha256"]))
        self.assertEqual((e2["title"], e2["release_id"]), ("Renamed custom card question", item2["version_sha256"]))
        self.assertEqual(e1["raw_sha256"], e2["raw_sha256"])  # 正文指纹相同
        self.assertTrue(e1["verified"] and e2["verified"])
        # 按条目取也各是本次的；旧批复查不变
        s1 = self.wb.get_run_evidence(first["run_id"], item_key="synthetic:7001")
        s2 = self.wb.get_run_evidence(second["run_id"], item_key="synthetic:7001")
        self.assertEqual([e["title"] for e in s1], [item1["title"]])
        self.assertEqual([e["title"] for e in s2], ["Renamed custom card question"])
        self.assertEqual(len(s1), 1)  # 一个帖子一条证据
        self.assertNotEqual(e1["release_id"], e2["release_id"])

    def test_recorded_old_posts_are_checked_against_frozen_lower_bound(self):
        directory = self.root / "fixtures" / "forum-synthetic"
        page = json.loads((directory / "page-1.json").read_text())
        page["items"][2]["creation_date"] -= 40 * 86_400  # 比演示观察时刻早 40 天的旧帖
        (directory / "page-1.json").write_text(json.dumps(page))
        run_row = self.wb.start_run(self.scout("旧帖", "custom, prototype")["scout_id"], sync=True)
        summary = run_row["summary"]
        # 今天触发的回放按录制自带的演示时刻取窗，样本不会被今天的窗口整批拦掉
        self.assertEqual(summary["window_basis"], "recording_demo_observed_at")
        self.assertEqual(summary["window_to"], "2023-11-14T23:00:00+00:00")
        self.assertEqual((summary["excluded_before_window"], summary["batch_members"]), (1, 3))
        self.assertNotIn("synthetic:7003", [i["item_key"] for i in run_row["items"]])

    def test_injected_input_without_demo_date_is_checked_strictly(self):
        source = self.live_source("无演示日期")
        fetch = self.injected("injected-no-demo-date")
        fetch.demo_observed_at = None
        run_row = self.wb.start_run(self.wb.create_scout(
            name="严格界", path_type="forum",
            config={"source": {"source_id": source["source_id"], "forum_keywords": "custom"}},
        )["scout_id"], sync=True, fetch_fn=fetch)
        summary = run_row["summary"]
        self.assertEqual((summary["window_basis"], summary["excluded_before_window"], summary["batch_members"]),
                         ("observed_at", 5, 0))

    def shared_files(self):
        directory = self.root / "data" / "forum-shared"
        return sorted(p.name for p in directory.glob("*.sqlite")) if directory.is_dir() else []

    def test_electronics_and_engineering_replay_sources_preview_and_run(self):
        expected = {"electronics-synthetic-replay": ("electronics", 4, 3, 3),
                    "engineering-synthetic-replay": ("engineering", 3, 2, 2)}
        for source_id, (site, total, matched, item_count) in expected.items():
            with self.subTest(source_id=source_id):
                preview = self.wb.preview_source(source_id, purpose="forum_scouting")
                self.assertTrue(preview["ok"], preview)
                self.assertEqual((preview["preview"]["data_class"], preview["preview"]["total"],
                                  preview["preview"]["matched"]), ("replay", total, matched))
                scout = self.wb.create_scout(
                    name=f"scout-{site}", path_type="forum",
                    config={"source": {"source_id": source_id,
                                       "forum_keywords": self.wb.get_source(source_id)["config"]["keywords"]}})
                run_row = self.wb.start_run(scout["scout_id"], sync=True)
                self.assertEqual(run_row["status"], "succeeded", run_row["error_message"])
                self.assertEqual(run_row["summary"]["data_class"], "replay")
                self.assertEqual((run_row["summary"]["batch_members"], run_row["summary"]["evaluated_items"]),
                                 (total, item_count))
                evidence = self.wb.get_run_evidence(run_row["run_id"])
                self.assertEqual(len(evidence), item_count)
                self.assertTrue(all(e["ocid"].startswith(f"{site}:") and e["verified"] for e in evidence))
        # 两站都只落回放库；没有任何真实站点的库被创建
        self.assertTrue(all("-live" not in name for name in self.shared_files()), self.shared_files())
        self.assertIn("electronics-replay-" + fw.replay_fingerprint(
            self.root / "fixtures" / "forum-synthetic-electronics")[:16] + ".sqlite", self.shared_files())
        self.assertIn("engineering-replay-" + fw.replay_fingerprint(
            self.root / "fixtures" / "forum-synthetic-engineering")[:16] + ".sqlite", self.shared_files())

    def test_same_post_ids_on_different_sites_are_kept_apart(self):
        runs = {}
        for site in ("electronics", "engineering"):
            source_id = f"{site}-synthetic-replay"
            scout = self.wb.create_scout(name=f"同号-{site}", path_type="forum",
                                         config={"source": {"source_id": source_id,
                                                            "forum_keywords": self.wb.get_source(source_id)["config"]["keywords"]}})
            runs[site] = self.wb.start_run(scout["scout_id"], sync=True)
        elec = self.wb.get_run_evidence(runs["electronics"]["run_id"])
        eng = self.wb.get_run_evidence(runs["engineering"]["run_id"])
        elec_7001 = next(e for e in elec if e["ocid"] == "electronics:7001")
        eng_7001 = next(e for e in eng if e["ocid"] == "engineering:7001")
        self.assertNotIn("electronics:7001", [e["ocid"] for e in eng])
        self.assertNotIn("engineering:7001", [e["ocid"] for e in elec])
        self.assertNotEqual(elec_7001["title"], eng_7001["title"])  # 同号不同帖
        self.assertNotEqual(elec_7001["release_id"], eng_7001["release_id"])
        self.assertNotEqual(runs["electronics"]["summary"]["batch_sha256"], runs["engineering"]["summary"]["batch_sha256"])
        self.assertNotEqual(Path(runs["electronics"]["pool_db_path"]).name, Path(runs["engineering"]["pool_db_path"]).name)
        # 身份按 (site, post_id)：两站各自的库里都有一条 7001，互不覆盖
        for site in ("electronics", "engineering"):
            key, _ = fw.input_key(self.wb, self.wb.get_source(f"{site}-synthetic-replay"))
            state = forum.ForumState(fw.shared_state_path(self.wb, site, key))
            try:
                rows = state.conn.execute("SELECT site, post_id FROM forum_identity ORDER BY post_id").fetchall()
                self.assertEqual([tuple(r) for r in rows][:1], [(site, 7001)])
                self.assertTrue(all(r[0] == site for r in rows))
            finally:
                state.close()

    def test_live_and_replay_with_the_same_site_name_share_nothing(self):
        site = "electronics"
        keywords = self.wb.get_source(f"{site}-synthetic-replay")["config"]["keywords"]
        replay_scout = self.wb.create_scout(name="回放", path_type="forum",
                                            config={"source": {"source_id": f"{site}-synthetic-replay",
                                                               "forum_keywords": keywords}})
        replay_run = self.wb.start_run(replay_scout["scout_id"], sync=True)
        live_source = self.wb.get_source(f"{site}-stackexchange-api")
        self.assertEqual((live_source["config"]["site"], live_source["config"].get("replay_dir")), ("electronics", None))
        # 真实来源只做授权与预览入口的检查，不触网：注入一份带指纹的输入代替网络
        fetch = fw.replay_fetch(self.root / "fixtures" / "forum-synthetic-electronics")
        fetch.replay_fingerprint = "injected-electronics-live"  # 同一份样本内容，但当作另一份输入
        fetch.demo_observed_at = fw.demo_observed_at(self.wb, self.wb.get_source(f"{site}-synthetic-replay"))
        live_scout = self.wb.create_scout(name="真实来源-注入", path_type="forum",
                                          config={"source": {"source_id": live_source["source_id"],
                                                             "forum_keywords": keywords}})
        live_run = self.wb.start_run(live_scout["scout_id"], sync=True, fetch_fn=fetch)
        self.assertEqual((replay_run["summary"]["data_class"], live_run["summary"]["data_class"]), ("replay", "replay"))
        self.assertNotIn("input=replay-injected-electronics-live", replay_run["summary"]["input_ref"])
        self.assertIn("input=replay-injected-electronics-live", live_run["summary"]["input_ref"])
        files = self.shared_files()
        self.assertFalse(any(name == "electronics-live.sqlite" for name in files), files)
        self.assertEqual(len([n for n in files if n.startswith("electronics-")]), 2, files)
        # 同一份样本内容经两份输入各自入批：真实来源按自己的翻页上限只取 1 页
        self.assertEqual((replay_run["summary"]["batch_members"], live_run["summary"]["batch_members"]), (4, 2))

    def test_live_sources_are_registered_with_real_site_parameters_but_never_requested_here(self):
        for site, keywords, pages in (("electronics", ["obsolete", "discontinued", "substitute", "shortage", "counterfeit", "refurbished"], 1),
                                      ("engineering", ["supplier", "prototype", "custom", "manufacturer", "tolerance", "certified"], 1)):
            source = self.wb.get_source(f"{site}-stackexchange-api")
            self.assertEqual((source["usage_policy"], source["allowed_purposes"]), ("allowed", ["forum_scouting"]))
            self.assertEqual(source["endpoint_or_path"], f"https://{site}.stackexchange.com")
            self.assertEqual((source["config"]["site"], source["config"]["keywords"], source["config"]["max_pages"]),
                             (site, keywords, pages))
        self.assertEqual(self.shared_files(), [])

    def web_stub(self):
        from pigsy_scout import web
        stub = type("AppStub", (), {"_first_recorded_source_of_connector": web.App._first_recorded_source_of_connector,
                                    "_first_recorded_source": web.App._first_recorded_source,
                                    "_apply_forum_default_keywords": web.App._apply_forum_default_keywords,
                                    "LEGACY_FORUM_REPLAY": web.App.LEGACY_FORUM_REPLAY})
        stub.workbench = self.wb
        return stub()

    def test_replay_mode_maps_each_live_forum_source_explicitly(self):
        stub = self.web_stub()
        pick = lambda connector, site=None: stub._first_recorded_source_of_connector(connector, site)  # noqa: E731
        self.assertEqual(pick(fw.CONNECTOR, "electronics"), "electronics-synthetic-replay")
        self.assertEqual(pick(fw.CONNECTOR, "engineering"), "engineering-synthetic-replay")
        self.assertEqual(pick(fw.CONNECTOR, "boardgames"), "forum-synthetic-replay")  # 历史映射，显式而非靠排序
        # 不匹配的自定义站点：不悄悄换成别的论坛
        self.assertIsNone(pick(fw.CONNECTOR, "custom-site"))
        self.assertIsNone(pick(fw.CONNECTOR, "arduino"))  # "synthetic" 本身是通用样本的站点参数，会命中
        # 不带站点的连接器（采购等）保持「同连接器第一个录制来源」
        # 不带站点的连接器走「同连接器第一个录制来源」。失败时把当时的来源与注册表一并打出，
        # 以便区分是来源未登记、未被识别为录制，还是连接器规格被改。
        listed = [(s["source_id"], s["connector"], s["access_mode"], workbench.source_is_recorded(s))
                  for s in self.wb.list_sources()]
        registry = {k: v.get("recorded_access_modes") for k, v in workbench.CONNECTORS.items()}
        self.assertEqual(pick(workbench.find_tender.CONNECTOR), "find-tender-replay",
                         f"connector={workbench.find_tender.CONNECTOR!r} sources={listed} registry={registry}")
        self.assertIsNone(pick("no-such-connector", "electronics"))  # 绝不跨连接器改类型
        # --replay 下论坛新建页的默认来源仍是历史通用样本，即便按名称排序 Electronics 样本排在前面；
        # 显式统一两者的 created_at，避免 ensure_sources 跨秒写入导致 ORDER BY created_at ASC 偶发倒序。
        with self.wb._conn(write=True) as conn:
            conn.execute(
                "UPDATE sources SET created_at = '2026-12-02T00:00:00Z' "
                "WHERE source_id IN ('electronics-synthetic-replay', 'forum-synthetic-replay')"
            )
        order = [s["source_id"] for s in self.wb.list_sources()]
        self.assertLess(order.index("electronics-synthetic-replay"), order.index("forum-synthetic-replay"))
        self.assertEqual(stub._first_recorded_source("forum"), "forum-synthetic-replay")
        self.assertEqual(stub._first_recorded_source("procurement"), "find-tender-replay")

    def test_switching_source_replaces_untouched_default_keywords_only(self):
        stub = self.web_stub()
        electronics = self.wb.get_source("electronics-synthetic-replay")["config"]["keywords"]
        engineering = self.wb.get_source("engineering-synthetic-replay")["config"]["keywords"]
        rendered = ", ".join(electronics)

        def saved(source_id, submitted, hidden):
            parsed = {"config": {"source": {"source_id": source_id, "forum_keywords": [submitted]}}}
            form = {"forum_keywords": [submitted], "forum_keywords_rendered_default": [hidden]}  # parse_qs 形状
            stub._apply_forum_default_keywords(parsed, form)
            return parsed["config"]["source"]["forum_keywords"]

        self.assertEqual(saved("engineering-synthetic-replay", rendered, rendered), engineering)  # QA-1
        self.assertEqual(saved("engineering-synthetic-replay", "tolerance, prototype", rendered), ["tolerance, prototype"])  # 手改保留
        self.assertEqual(saved("engineering-synthetic-replay", rendered, ""), [rendered])  # 旧表单无隐藏域：原样
        self.assertEqual(saved("electronics-synthetic-replay", rendered, rendered), electronics)  # 来源未变

    def test_forum_form_carries_default_keywords_for_source_switch(self):
        from pigsy_scout import webviews
        html = webviews.render_scout_editor(self.wb, path_type="forum")
        self.assertIn('name="forum_keywords_rendered_default"', html)
        self.assertIn('data-forum-keywords="obsolete, discontinued, substitute, shortage, counterfeit, refurbished"', html)
        self.assertIn('data-forum-keywords="supplier, prototype, custom, manufacturer, tolerance, certified"', html)
        self.assertIn('id="f-forum-kw"', html)
        import re
        shown = re.search(r'data-default-keywords="([^"]*)"', html).group(1)  # 预填值 = 某个可选来源的默认词
        self.assertIn(f'data-forum-keywords="{shown}"', html)
        self.assertEqual(re.search(r'name="forum_keywords_rendered_default" value="([^"]*)"', html).group(1), shown)

    def test_unsupported_mode_is_reported(self):
        status, body = fw.handle(self.wb, "POST", "/api/forum/sources", {"mode": "rss", "name": "某论坛"})
        self.assertEqual(status, 400)
        self.assertEqual(body["unsupported"], "rss")
        self.assertIn("尚未适配", body["error"])


class RoutesOverHttp(ForumWorkbenchCase):
    """用真实本机 HTTP 服务走一遍服务路由；页面联调前先用它验证接口形状。"""

    def setUp(self):
        super().setUp()
        wb = self.wb

        class Handler(BaseHTTPRequestHandler):
            def _reply(self, status, body):
                payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                self._reply(*fw.handle(wb, "GET", self.path))

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                fields = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"), keep_blank_values=True)
                form = {k: v[0] for k, v in fields.items()}
                self._reply(*fw.handle(wb, "POST", self.path, form))

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def call(self, method, path, data=None):
        body = urllib.parse.urlencode(data).encode() if data else None
        request = urllib.request.Request(self.base + path, data=body, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read())
            finally:
                exc.close()

    def test_routes_over_http(self):
        status, body = self.call("GET", "/api/forum/sources")
        self.assertEqual((status, len(body["sources"])), (200, 6))
        scout = self.scout("路由", "custom")
        status, body = self.call("POST", f"/api/forum/scouts/{scout['scout_id']}/preview")
        self.assertEqual(status, 200)
        self.assertEqual(body["preview"]["matched"], 2)
        status, body = self.call("POST", f"/api/forum/scouts/{scout['scout_id']}/run", {"sync": "1"})
        self.assertEqual(status, 202)
        run_id = body["run"]["run_id"]
        status, body = self.call("GET", f"/api/forum/runs/{run_id}/members")
        self.assertEqual((status, body["counts"]["matched"]), (200, 2))
        self.assertTrue(all(m["hits"] for m in body["members"] if m["matched"]))
        status, body = self.call("GET", "/api/forum/schedule")
        self.assertEqual(status, 200)
        self.assertEqual(body["due"], [])
        status, body = self.call("GET", "/api/forum/nothing")
        self.assertEqual(status, 404)



if __name__ == "__main__":
    unittest.main()
