"""W2.1/W2.2 工作台运行引擎回归：版本化、授权、限流、当批冻结、中断恢复。

只用随库交付的 fixtures/fts-2026-11-30.json 与 fixtures/m2/*，不读 data/，不联网；
真实 Find a Tender 分页用 fetch 替身模拟。全部走真实的 WorkbenchStore 代码。
在仓库根目录运行：python3 -m unittest tests.test_workbench
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import unittest
from zoneinfo import ZoneInfo

from pigsy_scout import find_tender, harvest, ocds, workbench
from pigsy_scout.workbench import WorkbenchError, WorkbenchStore

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "fixtures" / "fts-2026-11-30.json"
REPLAY = "find-tender-replay"
API = "find-tender-api"
AT = "2026-12-01T00:00:00Z"  # 显式历史回放用的评估/观察时点（二者一致）


def package_of(releases, **extra) -> dict:
    base = json.loads(FIXTURE.read_text(encoding="utf-8"))
    base["releases"] = releases
    base.update(extra)
    return base


def release(ocid: str, rid: str, title: str, *, deadline="2027-01-08T12:00:00Z", date="2026-11-30T10:00:00Z") -> dict:
    return {"ocid": ocid, "id": rid, "date": date, "tag": ["tender"],
            "buyer": {"name": f"Buyer {ocid}"},
            "tender": {"id": f"t-{rid}", "status": "active", "title": title,
                       "tenderPeriod": {"endDate": deadline}}}


class WbBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        # 项目根固定为真实仓库（只读 fixtures）；工作台库放在临时目录
        self.wb = WorkbenchStore(self.dir / "wb.sqlite", ROOT, extra_roots=(self.dir,))
        self.addCleanup(self.wb.close)

    def scout(self, source_id=REPLAY, name="采购", path_type="procurement", **src):
        cfg = workbench.default_scout_config(path_type, source_id)
        cfg["source"].update(src)
        scout = self.wb.create_scout(name=name, path_type=path_type, config=cfg)
        self.wb.set_scout_status(scout["scout_id"], "enabled")
        return scout

    def api_scout(self, **src):
        return self.scout(API, **src)

    def fetch_pages(self, *packages, calls=None):
        """返回按调用顺序给出 release package 的 fetch 替身（真实 HTTP 的替身）。"""
        queue = list(packages)

        def fetch(url):
            if calls is not None:
                calls.append(url)
            if not queue:
                raise harvest.HarvestError("no more pages")
            pkg = queue.pop(0)
            return json.dumps(pkg).encode("utf-8")

        fetch.remaining = queue
        return fetch


# ---------------------------------------------------------------- 反例 1：当批成员只来自本次实际取得的证据


class BatchMembership(WbBase):
    def test_empty_window_has_zero_members_not_history(self):
        scout = self.scout()
        first = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual((first["status"], first["summary"]["evaluated_items"]), ("succeeded", 10))
        # 同一 Scout 下一轮取到空窗口：当批必须为 0，不能把上一批 10 条当成当批商机
        empty = self.dir / "empty.json"
        empty.write_text(json.dumps(package_of([])), encoding="utf-8")
        second = self.wb.start_run(scout["scout_id"], sync=True, input_override=str(empty))
        self.assertEqual(second["status"], "succeeded")
        self.assertEqual((second["summary"]["evaluated_items"], second["summary"]["processes_total"]), (0, 0))
        self.assertEqual(second["items"], [])
        self.assertEqual(second["evidence_keys"], [])
        # 历史池里仍有 10 条，但没有混进当批
        self.assertEqual(second["summary"]["pool_evidence_total"], 10)

    def test_api_scout_with_no_new_window_reports_zero_not_history(self):
        scout = self.api_scout(initial_from="2026-11-30T08:00:00", max_window_minutes=60)
        calls = []
        now = datetime(2026, 11, 30, 8, 0, 0, tzinfo=ZoneInfo("Europe/London"))  # == initial_from：没有可采区间
        run = self.wb.start_run(scout["scout_id"], sync=True, now_dt=now,
                                fetch_fn=self.fetch_pages(calls=calls))
        self.assertEqual((run["status"], run["window_mode"]), ("succeeded", "auto_empty"))
        self.assertEqual(calls, [])
        self.assertEqual((run["summary"]["evaluated_items"], run["items"], run["evidence_keys"]), (0, [], []))
        # 已追平后再跑一轮真实窗口（取到 0 条）：同样 0 成员
        later = datetime(2026, 11, 30, 9, 0, 0, tzinfo=ZoneInfo("Europe/London"))
        run2 = self.wb.start_run(scout["scout_id"], sync=True, now_dt=later, fetch_fn=self.fetch_pages(package_of([])))
        self.assertEqual((run2["status"], run2["window_mode"], run2["summary"]["evaluated_items"]), ("succeeded", "auto", 0))

    def test_repeated_hits_in_one_run_count_once_but_stay_in_frozen_list(self):
        rel = release("ocds-a", "1-2026", "Printer paper")
        # 真实的两页响应：第一页满页带 links.next，第二页末页；同一公告跨两页重复到达
        page1 = package_of([rel])
        page1["links"] = {"next": find_tender.page_url(stages="tender", updated_from="2026-11-30T08:00:00",
                                                       updated_to="2026-11-30T09:00:00", limit=1, cursor="abc")}
        fetch = self.fetch_pages(page1, package_of([rel]))
        scout = self.api_scout(page_size=1, max_window_minutes=480)
        run = self.wb.start_run(scout["scout_id"], sync=True, fetch_fn=fetch,
                                window_from="2026-11-30T08:00:00", window_to="2026-11-30T09:00:00")
        self.assertEqual(run["status"], "succeeded", run["error_message"])
        self.assertEqual((run["summary"]["inserted"], run["summary"]["existing"]), (1, 1))  # 第二页重复到达按证据键忽略
        self.assertEqual(run["summary"]["evaluated_items"], 1)
        self.assertEqual([e["release_id"] for e in run["evidence_keys"]], ["1-2026"])

    def test_correction_notice_member_keeps_prior_notice_as_decision_basis(self):
        scout = self.scout()
        original = release("ocds-c", "10-2026", "Original title", deadline="2027-01-08T12:00:00Z")
        correction = release("ocds-c", "11-2026", "Corrected title", deadline="2026-11-01T12:00:00Z",
                             date="2026-11-30T11:00:00Z")
        first = self.dir / "first.json"
        first.write_text(json.dumps(package_of([original])), encoding="utf-8")
        self.wb.start_run(scout["scout_id"], sync=True, input_override=str(first),
                          evaluated_at=AT, observed_at=AT)
        second = self.dir / "second.json"
        second.write_text(json.dumps(package_of([correction])), encoding="utf-8")
        run = self.wb.start_run(scout["scout_id"], sync=True, input_override=str(second),
                                observed_at="2026-12-01T01:00:00Z", evaluated_at="2026-12-01T01:00:00Z")
        self.assertEqual(run["summary"]["batch_processes"], 1)  # 当批成员：一个 OCID
        self.assertEqual(len(run["items"]), 2)  # 规则把更正公告当作新一轮次，逐轮次评估
        by_round = {it["round_id"]: it for it in run["items"]}
        original, corrected = by_round["t-10-2026"], by_round["t-11-2026"]
        # 当次命中：两条都是更正公告 11-2026；决定依据：原轮次仍读到先前公告 10-2026
        for it in (original, corrected):
            self.assertEqual(it["batch_release_ids"], ["11-2026"])
        self.assertEqual(original["basis_release_ids"], ["10-2026"])
        self.assertEqual(corrected["basis_release_ids"], ["11-2026"])
        # 原轮次截止 2027 → 通过；更正轮次截止已过 → 淘汰本轮，不影响原轮次
        self.assertEqual((original["final_outcome"], corrected["final_outcome"]), ("pass", "reject"))
        roles = {e["release_id"]: e["role"] for e in run["evidence_keys"]}
        self.assertEqual(roles, {"11-2026": "batch_hit", "10-2026": "prior_decision_basis"})

    def test_run_item_and_evidence_carry_scout_version_buyer_and_verification(self):
        scout = self.scout()
        run = self.wb.start_run(scout["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        item_key = run["items"][0]["item_key"]
        bundle = self.wb.get_run_item(run["run_id"], item_key)
        self.assertEqual(bundle["scout"]["scout_id"], scout["scout_id"])
        self.assertEqual(bundle["version"]["version_id"], run["version_id"])
        self.assertEqual(bundle["item"]["final_outcome"], run["items"][0]["final_outcome"])
        self.assertTrue(bundle["evidence"])
        for ev in bundle["evidence"]:
            self.assertEqual(ev["verified"], True)
            self.assertEqual(ev["verify_status"], "verified")
            self.assertIn("buyer_id", ev)
            self.assertIn("raw_sha256", ev)

    def test_evidence_outside_the_batch_is_never_returned(self):
        scout = self.scout()
        run = self.wb.start_run(scout["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        other = [it for it in run["items"] if it["item_key"] != run["items"][0]["item_key"]]
        ev = self.wb.get_run_evidence(run["run_id"], item_key=run["items"][0]["item_key"])
        ocids = {e["ocid"] for e in ev}
        self.assertTrue(ocids)
        self.assertFalse(ocids & {it["ocid"] for it in other})


# ---------------------------------------------------------------- 反例 2：窗口与输入先持久化，中断重试幂等


class InterruptedRun(WbBase):
    def test_retry_after_crash_reuses_persisted_window_and_does_not_skip(self):
        scout = self.api_scout(page_size=100, max_window_minutes=60, initial_from="2026-11-30T08:00:00")
        now = datetime(2026, 11, 30, 12, 0, 0, tzinfo=ZoneInfo("Europe/London"))
        rel = release("ocds-w", "20-2026", "Window A")

        def crash_after_commit(run_id):
            raise RuntimeError("simulated crash after cursor advanced and rows committed")

        run = self.wb.start_run(scout["scout_id"], sync=True, now_dt=now,
                                fetch_fn=self.fetch_pages(package_of([rel])), after_pool_commit_hook=crash_after_commit)
        self.assertEqual(run["status"], "failed")
        self.assertIn("simulated crash", run["error_message"])
        # 窗口在崩溃前已持久化；游标已推进到 09:00
        self.assertEqual((run["window_from"], run["window_to"]), ("2026-11-30T08:00:00", "2026-11-30T09:00:00"))
        pool = sqlite3.connect(self.wb._pool_path_for(scout["scout_id"], "real"))
        self.assertEqual(pool.execute("SELECT updated_to FROM harvest_progress").fetchone()[0], "2026-11-30T09:00:00")
        pool.close()

        # 重试：若重新计算窗口会得到 09:00–10:00（跳窗）。必须复用原窗口 08:00–09:00。
        retry = self.wb.retry_run(run["run_id"], sync=True, fetch_fn=self.fetch_pages(package_of([rel])))
        self.assertEqual(retry["status"], "succeeded", retry["error_message"])
        self.assertEqual((retry["window_from"], retry["window_to"]), ("2026-11-30T08:00:00", "2026-11-30T09:00:00"))
        self.assertEqual(retry["summary"]["evaluated_items"], 1)
        self.assertEqual((retry["summary"]["inserted"], retry["summary"]["existing"]), (0, 1))  # 证据键去重
        # 重试沿用原运行的评估时点及其来源模式，不把 runtime_frozen 误标成 override
        self.assertEqual(retry["evaluated_at"], run["evaluated_at"])
        self.assertEqual(retry["evaluated_at_mode"], run["evaluated_at_mode"])

    def test_second_instance_does_not_mark_live_instance_runs_interrupted(self):
        scout = self.api_scout(max_window_minutes=480)
        started = threading.Event()
        release_gate = threading.Event()

        def slow_fetch(url):
            started.set()
            release_gate.wait(10)
            return json.dumps(package_of([release("ocds-slow", "30-2026", "Slow")])).encode("utf-8")

        run = self.wb.start_run(scout["scout_id"], sync=False, fetch_fn=slow_fetch,
                                window_from="2026-11-30T08:00:00", window_to="2026-11-30T09:00:00")
        self.assertTrue(started.wait(10))
        self.assertEqual(self.wb.get_run(run["run_id"])["status"], "running")

        # 同一工作区打开第二个实例（拿不到写锁）：不得把第一个实例在途的任务改成失败
        second = WorkbenchStore(self.wb.db_path, ROOT, extra_roots=(self.dir,), claim_writer=True)
        self.addCleanup(second.close)
        self.assertFalse(second.is_writer_owner)
        self.assertEqual(second.mark_interrupted_runs(), 0)
        self.assertEqual(self.wb.get_run(run["run_id"])["status"], "running")

        release_gate.set()
        final = self.wb.wait_for_run(run["run_id"], 20)
        self.assertEqual(final["status"], "succeeded", final["error_message"])
        self.assertTrue(self.wb.is_writer_owner)

    def test_owner_restart_marks_orphan_runs_retryable(self):
        scout = self.api_scout(max_window_minutes=480)
        run = self.wb.start_run(scout["scout_id"], sync=True, fetch_fn=self.fetch_pages(package_of([])),
                                window_from="2026-11-30T08:00:00", window_to="2026-11-30T09:00:00")
        # 伪造前任实例遗留的 running 记录（owner 不同），然后让现任持有者退出
        with self.wb._conn(write=True) as conn:
            conn.execute("UPDATE runs SET status='running', owner_id='pid-0-deadbeef' WHERE run_id=?", (run["run_id"],))
        self.wb.close()
        self.assertFalse(self.wb.is_writer_owner)
        again = WorkbenchStore(self.wb.db_path, ROOT, extra_roots=(self.dir,), claim_writer=True)
        self.addCleanup(again.close)
        self.assertTrue(again.is_writer_owner)
        self.assertEqual(again.get_run(run["run_id"])["status"], "failed")
        self.assertIn("重试", again.get_run(run["run_id"])["error_message"])
        # 重试复用原窗口与输入
        retry = again.retry_run(run["run_id"], sync=True, fetch_fn=self.fetch_pages(package_of([])))
        self.assertEqual(retry["status"], "succeeded", retry["error_message"])


# ---------------------------------------------------------------- 反例 3：版本与运行引用在同一事务内


class VersionAtomicity(WbBase):
    def test_saving_after_a_run_never_overwrites_the_used_version(self):
        scout = self.scout()
        v1 = scout["latest_version_id"]
        cfg = json.loads(json.dumps(scout["latest_version"]["config"]))
        cfg["screening"]["title_keywords"] = "print"
        scout, v2 = self.wb.save_scout_version(scout["scout_id"], name=scout["name"], config=cfg, create_new_version=False)
        # 尚未运行、且显式要求覆盖草稿时允许原地保存；一旦运行过则必须分支
        run = self.wb.start_run(scout["scout_id"], sync=True)
        used = run["version_id"]
        cfg["screening"]["title_keywords"] = "packaging"
        scout, v3 = self.wb.save_scout_version(scout["scout_id"], name=scout["name"], config=cfg,
                                               base_version_id=used, create_new_version=False)
        self.assertNotEqual(v3["version_id"], used)
        self.assertEqual(self.wb.get_version(used)["config"]["screening"]["title_keywords"], "print")
        self.assertEqual(v3["config"]["screening"]["title_keywords"], "packaging")
        self.assertEqual(v3["parent_version_id"], used)
        self.assertEqual(v1, scout["versions"][-1]["version_id"])  # v1 完整保留

    def test_concurrent_saves_allocate_unique_version_numbers(self):
        scout = self.scout()
        cfg = scout["latest_version"]["config"]
        results, errors = [], []

        def save(i):
            try:
                results.append(self.wb.save_scout_version(scout["scout_id"], name=f"n{i}", config=cfg, create_new_version=True)[1])
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(save, range(8)))
        self.assertEqual(errors, [])
        nums = sorted(r["version_num"] for r in results)
        self.assertEqual(nums, list(range(2, 10)))
        self.assertEqual(len({r["version_id"] for r in results}), 8)

    def test_run_is_bound_to_version_read_in_the_same_transaction(self):
        scout = self.scout()
        cfg = scout["latest_version"]["config"]
        _, v2 = self.wb.save_scout_version(scout["scout_id"], name=scout["name"], config=cfg)
        run = self.wb.start_run(scout["scout_id"], version_id=v2["version_id"], sync=True)
        self.assertEqual(run["version_id"], v2["version_id"])
        with self.assertRaises(WorkbenchError):
            self.wb.start_run(scout["scout_id"], version_id="ver-nope", sync=True)


# ---------------------------------------------------------------- 反例 4：共享配额原子预留


class RateLimit(WbBase):
    def test_last_quota_slot_is_won_by_exactly_one_of_many_parallel_callers(self):
        self.wb.update_source(REPLAY, rate_limit_per_hour=1)
        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(lambda _: self.wb.acquire_rate_limit(REPLAY, 1, "preview"), range(12)))
        self.assertEqual(sum(1 for r in results if r["allowed"]), 1)
        self.assertEqual(sum(1 for r in results if not r["allowed"]), 11)
        with self.wb._conn() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_requests WHERE source_id=?", (REPLAY,)).fetchone()[0], 1)

    def test_online_paging_consumes_one_slot_per_actual_http_request(self):
        self.wb.update_source(API, rate_limit_per_hour=3)
        calls = []
        rel_a, rel_b = release("ocds-p1", "40-2026", "A"), release("ocds-p2", "41-2026", "B")
        # 两页：第一页满页带 next，第二页末页 —— 用 harvest.collect 真实分页逻辑
        page1 = package_of([rel_a]); page1["links"] = {"next": find_tender.page_url(
            stages="tender", updated_from="2026-11-30T08:00:00", updated_to="2026-11-30T09:00:00", limit=1, cursor="abc")}
        page2 = package_of([rel_b])
        scout = self.api_scout(page_size=1, max_window_minutes=480)
        run = self.wb.start_run(scout["scout_id"], sync=True, window_from="2026-11-30T08:00:00",
                                window_to="2026-11-30T09:00:00", fetch_fn=self.fetch_pages(page1, page2, calls=calls))
        self.assertEqual(run["status"], "succeeded", run["error_message"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(run["summary"]["http_requests"], 2)
        with self.wb._conn() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_requests WHERE source_id=?", (API,)).fetchone()[0], 2)

    def test_preview_and_run_share_the_same_quota(self):
        self.wb.update_source(REPLAY, rate_limit_per_hour=2)
        self.assertTrue(self.wb.preview_source(REPLAY)["ok"])
        self.assertTrue(self.wb.preview_source(REPLAY)["ok"])
        scout = self.scout()
        run = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual(run["status"], "blocked")
        self.assertIn("频率上限", run["error_message"])
        self.assertEqual(run["summary"], {})  # 未取数
        self.assertEqual(run["evidence_keys"], [])

    def test_manual_window_respects_configured_max_width(self):
        scout = self.api_scout(max_window_minutes=60)
        with self.assertRaises(WorkbenchError):
            self.wb.start_run(scout["scout_id"], sync=True, window_from="2026-11-30T08:00:00",
                              window_to="2026-11-30T10:00:00")
        self.assertEqual(self.wb.list_runs(scout_id=scout["scout_id"]), [])  # 未留下运行记录


# ---------------------------------------------------------------- 授权：先于打开文件；停用拒绝定时；默认评估时点


class AuthorizationAndDefaults(WbBase):
    def test_forbidden_local_source_is_blocked_before_the_file_is_opened(self):
        self.wb.update_source(REPLAY, usage_policy="forbidden", auth_note="站点撤回许可")
        opened = []
        real_open = open

        def spy_open(path, *a, **k):
            opened.append(str(path))
            return real_open(path, *a, **k)

        import builtins
        builtins.open = spy_open
        try:
            scout = self.scout()
            run = self.wb.start_run(scout["scout_id"], sync=True)
        finally:
            builtins.open = open
        self.assertEqual(run["status"], "blocked")
        self.assertEqual(run["auth_check"]["status"], "forbidden")
        self.assertFalse([p for p in opened if "fts-2026-11-30" in p], opened)
        preview = self.wb.preview_source(REPLAY)
        self.assertFalse(preview["ok"])
        self.assertIsNone(preview["preview"])

    def test_missing_auth_and_purpose_mismatch_block(self):
        self.wb.update_source(REPLAY, usage_policy="missing_auth", auth_note="缺授权依据")
        scout = self.scout()
        self.assertEqual(self.wb.start_run(scout["scout_id"], sync=True)["auth_check"]["status"], "missing_auth")
        self.wb.update_source(REPLAY, usage_policy="allowed", allowed_purposes=["creator_scouting"])
        run = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual(run["auth_check"]["status"], "purpose_mismatch")

    def test_disabled_scout_blocks_scheduled_visibly_but_allows_manual(self):
        scout = self.scout()
        self.wb.set_scout_status(scout["scout_id"], "draft")
        blocked = self.wb.start_run(scout["scout_id"], sync=True, trigger_kind="scheduled")
        # 可见阻断：留下 blocked 记录并说明原因，而不是只抛错；未取数、未冻结证据
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(blocked["auth_check"]["status"], "scout_disabled")
        self.assertIn("不接受定时采集", blocked["auth_check"]["reason"])
        self.assertEqual((blocked["evidence_keys"], blocked["summary"]), ([], {}))
        # 人工试跑按页面设计允许
        self.assertEqual(self.wb.start_run(scout["scout_id"], sync=True, trigger_kind="manual")["status"], "succeeded")

    def test_retry_of_a_scheduled_run_on_a_disabled_scout_is_blocked(self):
        scout = self.scout()
        scheduled = self.wb.start_run(scout["scout_id"], sync=True, trigger_kind="scheduled", evaluated_at=AT, observed_at=AT)
        self.assertEqual(scheduled["status"], "succeeded")
        self.wb.set_scout_status(scout["scout_id"], "draft")
        retry = self.wb.retry_run(scheduled["run_id"], sync=True)
        # 重试仍记为 "retry"，但沿用原触发类型 scheduled → 受「须启用」门禁，并可见
        self.assertEqual(retry["trigger_kind"], "retry")
        self.assertEqual(retry["origin_trigger"], "scheduled")
        self.assertEqual(retry["status"], "blocked")
        self.assertEqual(retry["auth_check"]["status"], "scout_disabled")
        self.assertEqual(retry["retry_of_run_id"], scheduled["run_id"])
        # 对比：人工运行的重试在停用后仍允许（人工试跑）
        manual = self.wb.start_run(scout["scout_id"], sync=True, trigger_kind="manual", evaluated_at=AT, observed_at=AT)
        self.wb.set_scout_status(scout["scout_id"], "draft")
        r2 = self.wb.retry_run(manual["run_id"], sync=True)
        self.assertEqual((r2["trigger_kind"], r2["origin_trigger"], r2["status"]), ("retry", "manual", "succeeded"))

    def test_forbidden_source_is_blocked_before_any_file_read_even_if_file_missing(self):
        self.wb.update_source(REPLAY, usage_policy="forbidden", auth_note="站点撤回许可")
        scout = self.scout()
        opened = []
        real_open = open
        import builtins

        def spy_open(path, *a, **k):
            opened.append(str(path))
            return real_open(path, *a, **k)

        builtins.open = spy_open
        try:
            missing = self.wb.start_run(scout["scout_id"], sync=True, input_override=str(self.dir / "does-not-exist.json"))
            existing = self.dir / "present.json"
            existing.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
            present = self.wb.start_run(scout["scout_id"], sync=True, input_override=str(existing))
        finally:
            builtins.open = real_open
        for run in (missing, present):
            self.assertEqual(run["status"], "blocked")
            self.assertEqual(run["auth_check"]["status"], "forbidden")
            # 先说明用途被禁止，而不是报「文件不存在」
            self.assertIn("禁止", run["error_message"])
            self.assertNotIn("不存在", run["error_message"])
            self.assertIsNone(run["input_sha256"])  # 未读取、未散列
        self.assertFalse([p for p in opened if "does-not-exist" in p or "present.json" in p], opened)

    def test_default_evaluated_at_is_frozen_at_run_time_without_typing(self):
        scout = self.scout()  # evaluated_at 留空
        self.assertEqual(scout["latest_version"]["config"]["screening"]["evaluated_at"], "")
        run = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual(run["evaluated_at_mode"], "runtime_frozen")
        self.assertEqual(run["evaluated_at"], run["observed_at"])
        self.assertEqual(run["summary"]["evaluated_items"], 10)  # 全部被评估，而不是 0
        self.assertEqual(run["summary"]["passed"] + run["summary"]["rejected"] + run["summary"]["verify"], 10)

    def test_explicit_evaluated_at_before_data_yields_no_items_but_is_recorded(self):
        scout = self.scout()
        cfg = json.loads(json.dumps(scout["latest_version"]["config"]))
        cfg["screening"]["evaluated_at"] = "2026-11-01T00:00:00Z"
        scout, _ = self.wb.save_scout_version(scout["scout_id"], name=scout["name"], config=cfg)
        run = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual((run["evaluated_at_mode"], run["summary"]["evaluated_items"]), ("configured", 0))
        self.assertEqual(len(run["evidence_keys"]), 10)  # 证据已冻结，可复查


# ---------------------------------------------------------------- 输入原件冻结与属性保留


class FrozenInputs(WbBase):
    def test_replay_file_replaced_on_disk_is_detected_and_original_restored(self):
        scout = self.scout()
        local = self.dir / "input.json"
        shutil.copy(FIXTURE, local)
        first = self.wb.start_run(scout["scout_id"], sync=True, input_override=str(local), evaluated_at=AT, observed_at=AT)
        self.assertEqual(first["summary"]["input_verification"]["status"], "matched")
        # 同名替换：少两条公告
        replaced = package_of(json.loads(FIXTURE.read_text(encoding="utf-8"))["releases"][:8])
        local.write_text(json.dumps(replaced), encoding="utf-8")
        retry = self.wb.retry_run(first["run_id"], sync=True)
        self.assertEqual(retry["status"], "succeeded", retry["error_message"])
        ver = retry["summary"]["input_verification"]
        self.assertEqual(ver["status"], "restored_from_frozen")
        self.assertNotEqual(ver["disk_sha256"], ver["expected_sha256"])
        self.assertEqual(retry["summary"]["evaluated_items"], 10)  # 仍按原输入 10 条复现
        self.assertEqual(retry["input_sha256"], first["input_sha256"])

    def test_data_class_is_kept_apart_for_real_and_replay(self):
        replay = self.scout(REPLAY)
        live = self.api_scout(max_window_minutes=480)
        r1 = self.wb.start_run(replay["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        r2 = self.wb.start_run(live["scout_id"], sync=True, evaluated_at="2026-12-01T00:00:00Z",
                               fetch_fn=self.fetch_pages(package_of([release("ocds-x", "50-2026", "X")])),
                               window_from="2026-11-30T08:00:00", window_to="2026-11-30T09:00:00")
        self.assertEqual((r1["data_class"], r2["data_class"]), ("replay", "real"))
        self.assertNotEqual(r1["pool_db_path"], r2["pool_db_path"])

    def test_creator_run_freezes_authorization_even_if_input_file_changes(self):
        scout = self.scout("creator-operator-file", name="博主", path_type="creator")
        first = self.wb.start_run(scout["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        self.assertEqual(first["status"], "succeeded", first["error_message"])
        key = first["items"][0]["item_key"]
        bundle = self.wb.get_run_item(first["run_id"], key)
        ev = bundle["evidence"][0]
        self.assertTrue(ev["verified"])
        self.assertIn("authorization", ev)
        self.assertEqual(ev["verify_status"], "verified")
        # 原输入被替换成另一个合法文件（同名字）：冻结证据必须原样可复查
        local = self.dir / "creator.json"
        shutil.copy(ROOT / "fixtures" / "m2" / "simulated-creator-base.json", local)
        raw = json.loads(local.read_text(encoding="utf-8"))
        raw["candidates"][0]["authorization"]["commercial_use"] = "forbidden"
        local.write_text(json.dumps(raw), encoding="utf-8")
        retry = self.wb.retry_run(self.wb.start_run(scout["scout_id"], sync=True, input_override=str(local),
                                                     evaluated_at=AT, observed_at=AT)["run_id"], sync=True)
        self.assertEqual(retry["summary"]["input_verification"]["status"], "matched")
        again = self.wb.get_run_item(first["run_id"], key)["evidence"][0]
        self.assertEqual(again["authorization"], ev["authorization"])  # 首次运行的冻结授权未受影响

    def test_frozen_creator_record_with_tampered_hash_is_not_completed(self):
        scout = self.scout("creator-operator-file", name="博主", path_type="creator")
        run = self.wb.start_run(scout["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        keys = run["evidence_keys"]
        keys[0]["authorization_sha256"] = "0" * 64  # 篡改哈希
        with self.wb._conn(write=True) as conn:
            conn.execute("UPDATE runs SET evidence_keys_json=? WHERE run_id=?",
                         (json.dumps(keys, ensure_ascii=False), run["run_id"]))
        ev = self.wb.get_run_evidence(run["run_id"])[0]
        self.assertFalse(ev["verified"])
        self.assertIsNone(ev["authorization"])  # 严禁越权补全
        self.assertIsNone(ev["authorization_raw_json"])


# ---------------------------------------------------------------- 版本差异解释


class ExplainableDiff(WbBase):
    def test_changing_one_filter_condition_explains_the_difference(self):
        scout = self.scout()
        run_a = self.wb.start_run(scout["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        cfg = json.loads(json.dumps(scout["latest_version"]["config"]))
        titles = [it["title"] for it in run_a["items"]]
        # 选一个只出现在第一条标题里的词：结果差异必须能由这一个条件解释
        first_words = [w.strip(",.") for w in titles[0].split()]
        keyword = next(w for w in first_words if len(w) > 4 and sum(w in t for t in titles) == 1)
        cfg["screening"]["title_keywords"] = keyword
        _, v2 = self.wb.save_scout_version(scout["scout_id"], name=scout["name"], config=cfg)
        run_b = self.wb.start_run(scout["scout_id"], version_id=v2["version_id"], sync=True, evaluated_at=AT, observed_at=AT)
        diff = workbench.compare_runs(run_a, run_b, scout["latest_version"], v2)
        self.assertEqual([d["field"] for d in diff["config_changes"]], ["title_keywords"])
        self.assertTrue(diff["explanation"].startswith("配置变更驱动："))
        # 旧版 9 通过 / 1 淘汰 → 新版只剩命中关键词的 1 条通过，其余全部淘汰
        self.assertEqual((diff["metric_deltas"]["passed"][0], diff["metric_deltas"]["passed"][1]), (9, 1))
        self.assertEqual((diff["metric_deltas"]["rejected"][0], diff["metric_deltas"]["rejected"][1]), (1, 9))
        changed = diff["changed_items"]
        # 结论变化 = 旧版 9 条通过里的 8 条（第 9 条本来就命中关键词）
        self.assertEqual(len(changed), 8)
        for c in changed:
            self.assertEqual((c["before_outcome"], c["after_outcome"]), ("pass", "reject"))
            self.assertNotIn(keyword, c["title"])
            self.assertIn("附加条件", c["after_reason"])
        # 结论不变、只是理由补充的 2 条单独列出，不混进「结论变化」
        self.assertEqual(len(diff["reason_only_changes"]), 2)
        self.assertTrue(all(c["before_outcome"] == c["after_outcome"] for c in diff["reason_only_changes"]))
        self.assertIn("结论变化 8 条", diff["explanation"])
        self.assertIn("2 条结论不变但理由补充", diff["explanation"])


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- 正式返工 66be2818：A / B / C


class ExtraFiltersDriveTasks(WbBase):
    """B：附加条件必须在入库前合并进规则草稿，由 record_screening 按最终结论开/关核实任务。"""

    def scout_with(self, name, **screen):
        cfg = workbench.default_scout_config("procurement", REPLAY)
        cfg["screening"].update(screen)
        return self.wb.create_scout(name=name, path_type="procurement", config=cfg)["scout_id"]

    def pool_tasks(self, scout_id):
        pool = sqlite3.connect(self.wb._pool_path_for(scout_id, "replay")); pool.row_factory = sqlite3.Row
        try:
            return [dict(x) for x in pool.execute("SELECT status, reason_code FROM verification_tasks")], \
                   [dict(x) for x in pool.execute("SELECT outcome, reason_code FROM rule_decisions")]
        finally:
            pool.close()

    def _notice(self, name, ocid, title, *, deadline="2027-06-01T12:00:00Z", amount=None):
        rel = release(ocid, "1-2026", title, deadline=deadline)
        if amount is None:
            rel["tender"].pop("tenderPeriod", None) if False else None
        else:
            rel["tender"]["value"] = {"amount": amount, "currency": "GBP"}
        path = self.dir / name
        path.write_text(json.dumps(package_of([rel])), encoding="utf-8")
        return str(path)

    def test_missing_min_amount_with_valid_deadline_opens_a_verify_task(self):
        scout = self.scout_with("缺金额", min_amount="1000")
        run = self.wb.start_run(scout, sync=True, input_override=self._notice("a.json", "ocds-x1", "No amount"), evaluated_at=AT, observed_at=AT)
        item = run["items"][0]
        self.assertEqual((item["rule_outcome"], item["final_outcome"]), ("pass", "verify"))
        self.assertEqual(item["reason_code"], "extra_filter_verify")
        self.assertEqual((item["task_id"] is not None, item["task_action"]), (True, "created"))
        tasks, decisions = self.pool_tasks(scout)
        self.assertEqual(tasks, [{"status": "open", "reason_code": "extra_filter_verify"}])
        self.assertEqual(decisions, [{"outcome": "verify", "reason_code": "extra_filter_verify"}])

    def test_hard_exclude_keyword_rejects_and_leaves_no_open_task(self):
        scout = self.scout_with("排除词", exclude_keywords="training")
        run = self.wb.start_run(scout, sync=True, input_override=self._notice("b.json", "ocds-x2", "Staff training services", amount=5000), evaluated_at=AT, observed_at=AT)
        item = run["items"][0]
        self.assertEqual((item["rule_outcome"], item["final_outcome"]), ("pass", "reject"))
        self.assertEqual(item["reason_code"], "extra_filter_reject")
        self.assertIsNone(item["task_id"])
        tasks, decisions = self.pool_tasks(scout)
        self.assertEqual(tasks, [])
        self.assertEqual(decisions, [{"outcome": "reject", "reason_code": "extra_filter_reject"}])

    def test_amount_below_min_rejects_and_rule_reject_stays_reject_without_task(self):
        scout = self.scout_with("金额不足", min_amount="1000")
        run = self.wb.start_run(scout, sync=True, input_override=self._notice("c.json", "ocds-x3", "Small thing", amount=100), evaluated_at=AT, observed_at=AT)
        self.assertEqual((run["items"][0]["final_outcome"], run["items"][0]["task_id"]), ("reject", None))
        # 规则本身已淘汰（截止已过）：附加条件通过也不开任务、不改结论
        scout2 = self.scout_with("已过期", title_keywords="expired")
        run2 = self.wb.start_run(scout2, sync=True, input_override=self._notice("d.json", "ocds-x4", "expired thing", deadline="2026-01-01T12:00:00Z", amount=5000), evaluated_at=AT, observed_at=AT)
        self.assertEqual((run2["items"][0]["rule_outcome"], run2["items"][0]["final_outcome"], run2["items"][0]["task_id"]), ("reject", "reject", None))


class RoundLotScopedDisplay(WbBase):
    """C：展示字段与附加规则只取目标 round/lot、且不晚于冻结 evaluated_at 的证据。"""

    def setUp(self):
        super().setUp()
        cfg = workbench.default_scout_config("procurement", REPLAY)
        cfg["screening"]["title_keywords"] = "printer"
        self.scout_id = self.wb.create_scout(name="t", path_type="procurement", config=cfg)["scout_id"]

    def run_file(self, name, releases, observed, evaluated):
        path = self.dir / name
        path.write_text(json.dumps(package_of(releases)), encoding="utf-8")
        return self.wb.start_run(self.scout_id, sync=True, input_override=str(path), observed_at=observed, evaluated_at=evaluated)

    def test_each_round_shows_its_own_evidence_not_the_other_rounds(self):
        orig = release("ocds-c9", "10-2026", "Printer paper supply", deadline="2027-06-01T12:00:00Z")
        orig["tender"]["value"] = {"amount": 5000, "currency": "GBP"}
        self.run_file("a.json", [orig], "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z")
        corr = release("ocds-c9", "11-2026", "Corrected title no keyword", deadline="2026-01-01T12:00:00Z", date="2026-12-01T02:00:00Z")
        corr["tender"]["value"] = {"amount": 900, "currency": "GBP"}
        run = self.run_file("b.json", [corr], "2026-12-01T03:00:00Z", "2026-12-01T03:00:00Z")
        by_round = {it["round_id"]: it for it in run["items"]}
        self.assertEqual(by_round["t-10-2026"]["title"], "Printer paper supply")  # 原轮次：自己的公告
        self.assertEqual(by_round["t-10-2026"]["final_outcome"], "pass")
        self.assertEqual(by_round["t-11-2026"]["title"], "Corrected title no keyword")  # 更正轮次：自己的公告
        self.assertEqual(by_round["t-11-2026"]["final_outcome"], "reject")
        # 当批命中 / 历史依据继续可区分
        self.assertEqual(by_round["t-10-2026"]["batch_release_ids"], ["11-2026"])
        self.assertEqual(by_round["t-10-2026"]["basis_release_ids"], ["10-2026"])
        self.assertEqual({e["release_id"]: e["role"] for e in run["evidence_keys"]},
                         {"11-2026": "batch_hit", "10-2026": "prior_decision_basis"})

    def test_future_correction_observed_after_frozen_evaluated_at_never_leaks(self):
        orig = release("ocds-c9", "10-2026", "Printer paper supply", deadline="2027-06-01T12:00:00Z")
        self.run_file("a.json", [orig], "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z")
        future = release("ocds-c9", "12-2026", "Future correction printer", deadline="2028-01-01T12:00:00Z", date="2026-12-01T05:00:00Z")
        future["tender"]["value"] = {"amount": 99999, "currency": "GBP"}
        # 本次运行观察于 06:00，但冻结评估时点为 04:00：05:00 之后的公告不得进入
        run = self.run_file("c.json", [future], "2026-12-01T06:00:00Z", "2026-12-01T04:00:00Z")
        for item in run["items"]:
            self.assertNotIn("Future", item["title"])
            self.assertNotIn("99999", item["reason"])
        self.assertEqual(len(run["items"]), 1)  # 只评估评估时点已知的原轮次


class CustomSourceSameFile(WbBase):
    """A：自定义回放 / 博主来源的预览与默认运行必须同一文件；不把随库 fixture 强塞给别的 source_id。"""

    def custom_replay(self, title):
        path = self.dir / "custom-A.json"
        path.write_text(json.dumps(package_of([release("ocds-customA", "9001-2026", title, deadline="2027-06-01T12:00:00Z")])), encoding="utf-8")
        return self.wb.create_source(
            name="自定义回放 A", connector="find_tender", access_mode="replay_file", description="c", data_scope="c",
            auth_subject="ops", allowed_purposes=["procurement_scouting"], usage_policy="allowed", auth_note="",
            rate_limit_per_hour=60, endpoint_or_path=str(path),
        )

    def custom_creator(self):
        path = self.dir / "creator-A.json"
        shutil.copy(ROOT / "fixtures" / "m2" / "simulated-creator-base.json", path)
        return self.wb.create_source(
            name="博主自定义 A", connector="operator", access_mode="operator_file", description="c", data_scope="c",
            auth_subject="ops", allowed_purposes=["creator_scouting"], usage_policy="allowed", auth_note="",
            rate_limit_per_hour=60, endpoint_or_path=str(path),
        )

    def test_default_config_does_not_preseed_bundled_fixture_for_custom_source(self):
        src = self.custom_replay("Custom source A notice")
        self.assertEqual(workbench.default_scout_config("procurement", src["source_id"])["source"]["replay_file"], "")
        csrc = self.custom_creator()
        self.assertEqual(workbench.default_scout_config("creator", csrc["source_id"])["source"]["operator_file"], "")
        # 随库来源仍保留随库路径
        self.assertEqual(workbench.default_scout_config("procurement", REPLAY)["source"]["replay_file"], "fixtures/fts-2026-11-30.json")

    def test_replay_preview_and_default_run_read_the_same_source_file(self):
        src = self.custom_replay("Custom source A notice")
        scout = self.wb.create_scout(name="A", path_type="procurement", config=workbench.default_scout_config("procurement", src["source_id"]))
        preview = self.wb.preview_source(src["source_id"])["preview"]
        run = self.wb.start_run(scout["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        self.assertEqual(preview["source_ref"], run["summary"]["input_ref"])
        self.assertEqual([i["title"] for i in preview["items"]], [i["title"] for i in run["items"]])
        self.assertEqual(scout["latest_version"]["config"]["source"]["replay_file"], src["endpoint_or_path"])

    def test_creator_preview_and_default_run_read_the_same_source_file(self):
        src = self.custom_creator()
        scout = self.wb.create_scout(name="B", path_type="creator", config=workbench.default_scout_config("creator", src["source_id"]))
        preview = self.wb.preview_source(src["source_id"])["preview"]
        run = self.wb.start_run(scout["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        self.assertEqual(preview["source_ref"].split(" ")[0], run["summary"]["input_ref"])
        self.assertEqual(scout["latest_version"]["config"]["source"]["operator_file"], src["endpoint_or_path"])

    def test_form_cannot_redirect_a_source_to_the_bundled_fixture(self):
        src = self.custom_replay("Custom source A notice")
        cfg = workbench.default_scout_config("procurement", src["source_id"])
        cfg["source"]["replay_file"] = "fixtures/fts-2026-11-30.json"  # 页面预填的随库路径
        with self.assertRaises(WorkbenchError) as ctx:
            self.wb.create_scout(name="A2", path_type="procurement", config=cfg)
        self.assertIn("与来源登记的文件不一致", str(ctx.exception))
        csrc = self.custom_creator()
        cfg2 = workbench.default_scout_config("creator", csrc["source_id"])
        cfg2["source"]["operator_file"] = "fixtures/m2/simulated-creator-base.json"
        with self.assertRaises(WorkbenchError):
            self.wb.create_scout(name="B2", path_type="creator", config=cfg2)


class ProcurementInputsFrozenAtSave(WbBase):
    """W3 接口：保存采购版本时经 freeze_procurement_inputs() 冻结样本，首次与重试同一指纹。"""

    def test_version_carries_frozen_inputs_sha_identical_on_retry(self):
        from pigsy_scout import webassess

        scout = self.scout()
        fine = scout["latest_version"]["config"]["fine"]
        self.assertTrue(fine["inputs_sha256"])
        self.assertEqual(fine["inputs_data_class"], "simulated")
        with self.wb._conn() as conn:
            row = conn.execute("SELECT raw_text FROM frozen_inputs WHERE sha256 = ?", (fine["inputs_sha256"],)).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(workbench.text_sha256(row["raw_text"]), fine["inputs_sha256"])
        first = self.wb.start_run(scout["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        retry = self.wb.retry_run(first["run_id"], sync=True)
        v1 = self.wb.get_version(first["version_id"])["config"]["fine"]
        v2 = self.wb.get_version(retry["version_id"])["config"]["fine"]
        self.assertEqual(v1["inputs_sha256"], v2["inputs_sha256"])
        # W3 resolver 可据此加载
        resolved = webassess.WorkbenchResolver(self.wb).resolve(first["run_id"], first["items"][0]["item_key"])
        self.assertIsNotNone(resolved)

    def test_invalid_inputs_file_does_not_block_save_and_is_marked_unfrozen(self):
        cfg = workbench.default_scout_config("procurement", REPLAY)
        bad = self.dir / "bad.json"
        bad.write_text("{}", encoding="utf-8")
        cfg["fine"]["inputs_file"] = str(bad)
        scout = self.wb.create_scout(name="bad", path_type="procurement", config=cfg)
        fine = scout["latest_version"]["config"]["fine"]
        self.assertIsNone(fine["inputs_sha256"])
        self.assertIn("未冻结", fine["inputs_freeze_note"])


# ---------------------------------------------------------------- ② 取数/翻页前读当前授权


class AuthReReadBeforeEachPage(WbBase):
    def test_source_revoked_between_pages_stops_before_the_next_request(self):
        rel_a, rel_b = release("ocds-p1", "40-2026", "A"), release("ocds-p2", "41-2026", "B")
        page1 = package_of([rel_a]); page1["links"] = {"next": find_tender.page_url(
            stages="tender", updated_from="2026-11-30T08:00:00", updated_to="2026-11-30T09:00:00", limit=1, cursor="abc")}
        page2 = package_of([rel_b])
        scout = self.api_scout(page_size=1, max_window_minutes=480)
        calls = []

        def revoke_after_first_page(url):
            calls.append(url)
            if len(calls) == 1:
                # 第 1 页已取回：此时来源被改为禁止用途
                self.wb.update_source(API, usage_policy="forbidden", auth_note="站点撤回许可")
                return json.dumps(page1).encode("utf-8")
            return json.dumps(page2).encode("utf-8")

        run = self.wb.start_run(scout["scout_id"], sync=True, window_from="2026-11-30T08:00:00",
                                window_to="2026-11-30T09:00:00", fetch_fn=revoke_after_first_page)
        self.assertEqual(run["status"], "blocked")
        self.assertEqual(run["auth_check"]["status"], "forbidden")
        self.assertEqual(run["ingest_channel"], "blocked_before_fetch")
        self.assertEqual(len(calls), 1)  # 第 2 页没有发出
        self.assertEqual(run["summary"], {})  # 中途撤销：整次运行不作数，不留下半批成员

    def test_replay_file_revoked_before_run_reads_nothing(self):
        scout = self.scout()
        self.wb.update_source(REPLAY, usage_policy="forbidden", auth_note="撤回")
        run = self.wb.start_run(scout["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        self.assertEqual((run["status"], run["auth_check"]["status"]), ("blocked", "forbidden"))
        self.assertEqual(run["evidence_keys"], [])


# ---------------------------------------------------------------- rate_limit_per_request：连接器按实际访问扣费


class PerRequestRateLimitConnector(WbBase):
    """register_connector(..., rate_limit_per_request=True)：引擎不预占；连接器经 before_request 按实际访问占位；
    缓存命中与额度满时的纯缓存读取不占位；用途检查照常在网络前。"""

    def setUp(self):
        super().setUp()
        self.calls = {"preview": 0, "run": 0, "charges": 0}
        wb = self.wb

        def before_request(trigger):
            def charge():
                rate = wb.acquire_rate_limit("perreq-src", 3, trigger)
                if not rate["allowed"]:
                    raise workbench.WorkbenchError("rate limited")
                wb_calls["charges"] += 1
            return charge

        wb_calls = self.calls

        self.cache = {"warm": False}

        def preview(wb_, source, **kw):
            self.calls["preview"] += 1
            if not self.cache["warm"]:
                before_request("preview")()  # 首次：一次真实访问，经 before_request 占位
                self.cache["warm"] = True
            # 缓存已热：纯缓存读取，不调用 before_request、不占位（额度满时也允许）
            return {"data_class": "replay", "data_class_label": "录制回放样本", "channel": "stub", "source_ref": "stub",
                    "total": 0, "shown": 0, "items": [], "note": ""}

        def run(wb_, *, run_row, source, version, pool_db, fetch_fn=None, after_pool_commit_hook=None):
            self.calls["run"] += 1
            before_request(run_row["trigger_kind"])()
            before_request(run_row["trigger_kind"])()  # 两次实际访问
            return {"parsed": 0, "inserted": 0, "existing": 0, "evaluated_items": 0, "passed": 0, "rejected": 0, "verify": 0, "blocked": 0}, [], []

        workbench.register_connector("perreq", label="按次计费桩", access_modes=("api",), preview_fn=preview, run_fn=run,
                                     default_purpose="procurement_scouting", rate_limit_per_request=True)
        self.addCleanup(workbench.CONNECTORS.pop, "perreq", None)
        self.src = self.wb.create_source(name="按次来源", connector="perreq", access_mode="api", description="d", data_scope="d",
                                         auth_subject="ops", allowed_purposes=["procurement_scouting"], usage_policy="allowed",
                                         auth_note="", rate_limit_per_hour=3, endpoint_or_path="https://example.invalid/api",
                                         source_id="perreq-src")
        self.calls["charges"] = 0

    def used(self):
        with self.wb._conn() as c:
            return c.execute("SELECT count(*) FROM source_requests WHERE source_id='perreq-src'").fetchone()[0]

    def test_engine_does_not_precharge_preview_or_run(self):
        self.wb.update_source(self.src["source_id"], rate_limit_per_hour=3)
        res = self.wb.preview_source("perreq-src")
        self.assertTrue(res["ok"])
        self.assertEqual((self.calls["preview"], self.calls["charges"], self.used()), (1, 1, 1))  # 恰好 1 次实际访问
        scout = self.wb.create_scout(name="p", path_type="procurement", config={"source": {"source_id": "perreq-src"}})
        run = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual(run["status"], "succeeded", run["error_message"])
        self.assertEqual((self.calls["run"], self.used()), (1, 3))  # 2 次实际访问，无 +1 预占

    def test_quota_exhausted_allows_pure_cache_without_charging(self):
        # 先用一次真实访问把缓存预热，再把配额占满（3/3）
        self.assertTrue(self.wb.preview_source("perreq-src")["ok"])
        while self.used() < 3:
            self.assertTrue(self.wb.acquire_rate_limit("perreq-src", 3, "manual")["allowed"])
        self.assertEqual(self.used(), 3)
        # 预览不再预占：仍可进入连接器（由它决定走纯缓存），占位数不变
        res = self.wb.preview_source("perreq-src")
        self.assertTrue(res["ok"])
        self.assertFalse(res["rate_limit"]["allowed"])  # 页面可见：配额已满
        self.assertEqual(self.used(), 3)

    def test_revoked_purpose_blocks_before_any_request(self):
        self.wb.update_source("perreq-src", usage_policy="forbidden", auth_note="撤回")
        res = self.wb.preview_source("perreq-src")
        self.assertEqual((res["ok"], res["auth"]["status"]), (False, "forbidden"))
        self.assertEqual((self.calls["preview"], self.used()), (0, 0))
