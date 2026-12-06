"""路径 B · P1 任务 4「定时增量」离线测试：可控时钟、隔离库、合成 YouTube / 评论响应，零外联。"""

from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path

from pigsy_scout import pathb_aggregate as agg, pathb_analysis, pathb_comments as comments, scout_schedule as sch, web, webstore
from tests.test_pathb_comments import _FakeOpener, _FakeResponse
from tests.test_webviews import assert_balanced_html
from tests.test_youtube_multiterm import _TermOpener, _channel, _video

T0 = "2026-12-07T12:00:00Z"
BUDGET = "预算已用完，剩余待续"
PROJECT = Path(__file__).resolve().parent.parent
VIDEOS = ("v1", "v2", "v3")


def _at(minutes: int) -> str:
    return f"2026-12-07T{12 + (minutes // 60):02d}:{minutes % 60:02d}:00Z"


def _thread(video_id: str, cid: str, published: str, text: str = "storage jig please") -> dict:
    return {"id": cid, "snippet": {"videoId": video_id, "totalReplyCount": 0, "topLevelComment": {"id": cid, "snippet": {
        "videoId": video_id, "authorDisplayName": "Bob", "authorChannelId": {"value": f"UCfan-{cid}"},
        "textOriginal": text, "likeCount": 1, "publishedAt": published}}}}


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        key_file = self.tmp / "key.txt"
        key_file.write_text("SYNTH-KEY\n", encoding="utf-8")
        self.key_file = key_file

        class _Shared(_TermOpener):
            def open(self, req, timeout=20.0):
                return state["opener"].open(req, timeout=timeout)

        state = {"opener": None}
        self.yt_state = state
        self.wb = sch.wb_mod.WorkbenchStore(
            self.tmp / "wb.sqlite", PROJECT, youtube_api_key_file=str(key_file), youtube_opener=_Shared({}, []))
        self._use_youtube()
        store = webstore.Store(PROJECT / "fixtures" / "web-demo", "replay")
        store.startup()
        self.app = web.App(store, workbench=self.wb)
        self.host = "127.0.0.1:8934"
        self.headers = {"Origin": f"http://{self.host}", "Content-Type": "application/x-www-form-urlencoded"}
        form = {"path_type": "creator", "name": "定时木工夹具", "source_id": "youtube-public-api",
                "purpose": "creator_scouting", "yt_fields_present": "1", "yt_max_pages": "1",
                "yt_seed_terms": "woodworking jig\n木工夹具", "yt_expansion_rules": "{seed} build"}
        self.assertEqual(self._post("/scouts", form)[0], 303)
        self.scout = self.wb.list_scouts()[0]
        self.assertEqual(self.wb.set_scout_status(self.scout["scout_id"], "enabled")["status"], "enabled")
        # 评论数据：按视频列出全部线程，接口按时间倒序返回最新的一页
        self.feed = {v: {} for v in VIDEOS}
        self.fail_videos = set()
        self.fail_pages = set()  # （视频, 令牌）：读到该页时合成接口失败
        self.comment_opener = _FakeOpener(self._comment_handler)
        self.comment_svc = comments.PathBCommentService(self.wb, key_file=str(key_file), opener=self.comment_opener)
        # 评论与探测共用来源每小时计数；这里的用例一轮接一轮地跑，放宽上限，限流另有专门用例
        with contextlib.closing(sqlite3.connect(self.tmp / "wb.sqlite")) as conn, conn:
            conn.execute("UPDATE sources SET rate_limit_per_hour = 600 WHERE source_id = 'youtube-public-api'")
        self.now = T0
        self.analyzed = []
        self.svc = sch.ScheduleService(
            self.wb, comments=self.comment_svc, clock=lambda: self.now,
            analyzer=lambda ctx, run_id, item_key, video_id, batch, at: self.analyzed.append(video_id) or {"analyzed": 1, "hits": 0})

    def tearDown(self):
        self._td.cleanup()

    # ---- 工具

    def _use_youtube(self):
        self.yt = _TermOpener(
            {"woodworking jig": {"items": [_video("v1", "UC-A"), _video("v2", "UC-A")]},
             "木工夹具": {"items": [_video("v2", "UC-A"), _video("v3", "UC-B")]},
             "woodworking jig build": {"items": []}, "木工夹具 build": {"items": []}},
            [_channel("UC-A"), _channel("UC-B")])
        self.yt_state["opener"] = self.yt
        return self.yt

    def _comment_handler(self, req):
        params = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(req.full_url).query).items()}
        video_id = params["videoId"]
        assert params["order"] == "time", "增量必须按时间序读首页"
        if video_id in self.fail_videos:
            raise comments.CommentError("合成读取失败", kind="http_error")
        size = int(params["maxResults"])
        page = int(params.get("pageToken", "p1")[1:]) - 1
        if (video_id, f"p{page + 1}") in self.fail_pages:
            raise comments.CommentError("合成读取失败", kind="http_error")
        items = sorted(self.feed[video_id].values(), key=lambda t: t["snippet"]["topLevelComment"]["snippet"]["publishedAt"],
                       reverse=True)
        more = {"nextPageToken": f"p{page + 2}"} if (page + 1) * size < len(items) else {}
        return _FakeResponse({"items": items[page * size:(page + 1) * size], **more})

    def _post(self, path, data):
        return self.app.post(path, self.host, urllib.parse.urlencode(data).encode("utf-8"), self.headers)

    def _add(self, video_id, cid, published, text="storage jig please"):
        self.feed[video_id][cid] = _thread(video_id, cid, published, text)

    def _schedule(self, **extra):
        return self.svc.save({"scout_id": self.scout["scout_id"], "timezone": "UTC", "frequency": "interval",
                              "interval_minutes": "15", "budget_requests": "10", "page_size": "100", **extra},
                             by="op", now=self.now)

    def _runs(self):
        return self.svc.store.list_runs(self.scout["scout_id"])

    def _steps(self, run):
        return {(s["source"], s["video_id"]): s for s in self.svc.store.list_steps(run["run_id"])}

    def _sql(self, query):
        with contextlib.closing(sqlite3.connect(self.tmp / "wb.sqlite")) as conn:
            return [tuple(r) for r in conn.execute(query).fetchall()]

    def _table(self, name, columns="*"):
        return self._sql(f"SELECT {columns} FROM {name} ORDER BY 1")

    # ---- 未到点 / 到点

    def test_not_due_then_due_runs_once_and_advances(self):
        s = self._schedule()
        self.assertFalse(s["enabled"])
        self.assertEqual((s["next_run_at"], s["version_id"]), (T0[:10] + "T12:15:00Z", self.scout["active_version_id"]))
        self.assertEqual(self.svc.tick(now=_at(5)), [])  # 暂停中：到点也不执行
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        self.assertEqual(self.svc.tick(now=_at(14)), [])  # 未到点
        self.assertEqual((len(self.yt.calls), len(self.comment_opener.calls)), (0, 0))
        runs = self.svc.tick(now=_at(15))  # 到点
        self.assertEqual([(r["status"], r["trigger_kind"]) for r in runs], [("succeeded", "tick")])
        steps = self._steps(runs[0])
        self.assertEqual((self.yt.count("search"), len(self.comment_opener.calls)), (4, 3))
        self.assertEqual(sorted(steps), [("comments", "v1"), ("comments", "v2"), ("comments", "v3"), ("discovery", "")])
        self.assertTrue(all(s["status"] == "ok" for s in steps.values()))
        self.assertEqual(steps[("discovery", "")]["cursor_after"], _at(15))
        self.assertEqual(self.svc.store.get(self.scout["scout_id"])["next_run_at"], _at(30))
        self.assertEqual(self.svc.tick(now=_at(16)), [])  # 认领后下一次在 12:30，不会连跑

    def test_daily_frequency_uses_timezone(self):
        s = self._schedule(frequency="daily", daily_at="09:00", timezone="Asia/Shanghai")
        self.assertEqual(s["next_run_at"], "2026-12-08T01:00:00Z")  # 上海 09:00 已过，取明天
        with self.assertRaises(sch.ScheduleError):
            self._schedule(frequency="daily", daily_at="9:00", timezone="Asia/Shanghai")
        with self.assertRaises(sch.ScheduleError):
            self._schedule(timezone="Mars/Olympus")
        with self.assertRaises(sch.ScheduleError):
            self._schedule(interval_minutes="5")

    # ---- 并发与重启

    def test_concurrent_ticks_run_once(self):
        self._schedule()
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        other = sch.ScheduleService(self.wb, comments=self.comment_svc, clock=lambda: self.now,
                                    analyzer=lambda *a: {"analyzed": 0, "hits": 0})
        barrier, results = threading.Barrier(2), {}

        def go(service, name):
            barrier.wait()
            results[name] = service.tick(now=_at(15))

        threads = [threading.Thread(target=go, args=(svc, n)) for svc, n in ((self.svc, "a"), (other, "b"))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(len(v) for v in results.values()), 1)
        self.assertEqual(len(self._runs()), 1)
        self.assertEqual(len(self.comment_opener.calls), 3)

    def test_restart_marks_interrupted_and_retry_redoes_only_missing_steps(self):
        self._schedule()
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        dead = sch.ScheduleService(self.wb, comments=self.comment_svc, clock=lambda: self.now)
        stale = dead.store.open_run(run_id="sch-deadbeef0001", scout_id=self.scout["scout_id"], version_id=self.scout["active_version_id"],
                                    trigger_kind="tick", retry_of="", now=_at(15), owner="process-that-exited")
        with contextlib.closing(sqlite3.connect(self.tmp / "wb.sqlite")) as conn, conn:
            conn.execute("UPDATE scout_schedules SET state = 'running', next_run_at = ? WHERE scout_id = ?", (_at(30), self.scout["scout_id"]))
        runs = self.svc.tick(now=_at(16))
        self.assertEqual(runs, [])  # 下次在 12:30，未到点
        self.assertEqual(self.svc.store.get_run(stale["run_id"])["status"], "interrupted")
        self.assertEqual(self.svc.store.get(self.scout["scout_id"])["state"], "idle")
        self.assertEqual(self.svc.store.cursor(self.scout["scout_id"], "discovery"), "")  # 游标未推进
        with self.assertRaises(sch.ScheduleError):
            self.svc.retry(stale["run_id"], by="op", now=self.now)  # 没有步骤记录，无可重试
        # 给中断的运行补一条失败步骤后重试：只重做探测与失败的视频
        dead.store.add_step({"run_id": stale["run_id"], "scout_id": self.scout["scout_id"], "source": "discovery", "status": "ok",
                             "cursor_after": _at(15), "at": _at(15)})
        dead.store.add_step({"run_id": stale["run_id"], "scout_id": self.scout["scout_id"], "source": "comments", "video_id": "v2",
                             "status": "skipped", "message": "进程退出", "at": _at(15)})
        self.svc.store.recover(self.svc.owner, self.now)
        new = self.svc.retry(stale["run_id"], by="op", now=_at(17))
        self.assertEqual((new["status"], new["trigger_kind"], new["retry_of"]), ("succeeded", "retry", stale["run_id"]))
        self.assertEqual(sorted(self._steps(new)), [("comments", "v2")])
        self.assertEqual(len(self.comment_opener.calls), 1)
        self.assertEqual(self.yt.count("search"), 4)  # 探测已成功，不重做

    # ---- 迟到评论、旧视频新增评论、预算

    def test_new_and_late_comments_on_old_video(self):
        self._add("v1", "c-old", "2026-11-01T10:00:00Z")
        self._add("v1", "c-mid", "2026-11-20T10:00:00Z")
        self._schedule()
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        first = self.svc.tick(now=_at(15))[0]
        step = self._steps(first)[("comments", "v1")]
        self.assertEqual((step["status"], step["new_comments"], step["late_comments"]), ("ok", 0, 0))  # 首次读取建立基线
        self.assertEqual(step["cursor_after"], "2026-11-01T10:00:00Z")
        self.assertEqual(sorted(self.analyzed), ["v1"])
        # 之后：v1（旧视频）来了一条新评论，和一条发布时间早于游标、但此前没出现过的迟到评论
        self._add("v1", "c-new", "2026-12-07T11:00:00Z")
        self._add("v1", "c-late", "2026-10-15T10:00:00Z")
        second = self.svc.tick(now=_at(30))[0]
        step = self._steps(second)[("comments", "v1")]
        self.assertEqual((step["cursor_before"], step["status"], step["new_comments"], step["late_comments"]),
                         ("2026-11-01T10:00:00Z", "ok", 1, 1))
        self.assertEqual(step["cursor_after"], "2026-11-01T10:00:00Z")  # 游标不倒退
        self.assertEqual(self.analyzed.count("v1"), 2)

    def test_backlog_over_one_page_is_resumed_without_missing_or_advancing(self):
        self._add("v1", "c0", "2026-11-01T10:00:00Z")
        self._add("v1", "c1", "2026-11-02T10:00:00Z")
        self._schedule(page_size="2", budget_requests="3")
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        first = self.svc.tick(now=_at(15))[0]
        self.assertEqual(self._steps(first)[("comments", "v1")]["cursor_after"], "2026-11-01T10:00:00Z")
        for n in range(6):  # 之后积压了 6 条比游标新的评论：三页
            self._add("v1", f"n{n}", f"2026-12-06T{10 + n // 2:02d}:{n % 2 * 30:02d}:00Z")
        seen_new, statuses, cursors = 0, [], []
        pages = []  # v1 每次请求用的续页令牌，按时间顺序
        for minute in (30, 45, 60):
            before = len(self.comment_opener.calls)
            run = self.svc.tick(now=_at(minute))[0]
            step = self._steps(run)[("comments", "v1")]
            statuses.append(step["status"])
            seen_new += step["new_comments"]
            cursors.append(self.svc.store.cursor(self.scout["scout_id"], "comments", "v1"))
            pages += [c["url"] for c in self.comment_opener.calls[before:] if "videoId=v1" in c["url"]]
        # 三个视频都读过，按视频 ID 排序 v1 在前：第 1 轮用满预算读三页仍未读到已见过的评论；
        # 第 2 轮从积压令牌续读一页读到基线；第 3 轮首页已全部见过即停
        self.assertEqual((statuses, seen_new), (["pending", "ok", "ok"], 6))  # 三页 6 条全部读到，没有漏项
        self.assertEqual(cursors, ["2026-11-01T10:00:00Z", "2026-11-01T10:00:00Z", "2026-12-06T12:00:00Z"])  # 末次 = 首页最老一条
        self.assertEqual([u.split("pageToken=")[1][:2] if "pageToken=" in u else "p1" for u in pages],
                         ["p1", "p2", "p3", "p4", "p1"])
        self.assertIsNone(self.svc.store.get_backlog(self.scout["scout_id"], "v1"))
        run = self.svc.tick(now=_at(75))[0]
        step = self._steps(run)[("comments", "v1")]
        self.assertEqual((step["status"], step["new_comments"], step["requests"]), ("ok", 0, 1))  # 首页已见过即停
        self.assertEqual(sorted(c for c in self.svc.store.known_comments(self.scout["scout_id"], "v1")),
                         ["c0", "c1", "n0", "n1", "n2", "n3", "n4", "n5"])
        # 足够的预算一次读完三页
        for n in range(6, 8):
            self._add("v1", f"n{n}", f"2026-12-07T0{n}:00:00Z")
        self.svc.store.save({**self.svc.store.get(self.scout["scout_id"]), "budget_requests": 10})
        run = self.svc.tick(now=_at(90))[0]
        step = self._steps(run)[("comments", "v1")]
        self.assertEqual((step["status"], step["new_comments"], step["requests"]), ("ok", 2, 2))

    def test_comment_budget_is_shared_across_videos(self):
        # 预算 3：v1 首页就读到已见过的评论，只用 1 次；v2 积压四页，只能用剩下的 2 次
        self._add("v1", "c1", "2026-11-01T10:00:00Z")
        self._add("v2", "c2", "2026-11-01T10:00:00Z")
        self._schedule(page_size="2", budget_requests="3")
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        self.svc.tick(now=_at(15))
        self._add("v1", "c9", "2026-12-07T11:00:00Z")
        for n in range(6):
            self._add("v2", f"m{n}", f"2026-12-06T{10 + n // 2:02d}:{n % 2 * 30:02d}:00Z")

        def spent(run):
            steps = self._steps(run)
            return (sum(s["requests"] for (src, _), s in steps.items() if src == "comments"),
                    {v: steps[("comments", v)]["status"] for v in ("v1", "v2", "v3")})

        self.fail_pages = {("v2", "p2")}  # v2 的第二页失败：第一页已发出，仍占用额度
        second = self.svc.tick(now=_at(30))[0]
        self.assertEqual(spent(second), (3, {"v1": "ok", "v2": "failed", "v3": "skipped"}))
        self.assertEqual(self._steps(second)[("comments", "v2")]["requests"], 2)
        self.assertIn("预算", self._steps(second)[("comments", "v3")]["message"])
        self.fail_pages = set()
        third = self.svc.tick(now=_at(45))[0]
        # 失败后续页令牌作废，v2 从首页重读；这一轮按视频 ID 排在 v1 之后，只分到剩下的 2 次
        self.assertEqual((spent(third)[0], spent(third)[1]["v2"]), (3, "pending"))
        self.assertEqual(self.svc.store.get_backlog(self.scout["scout_id"], "v2")["token"], "p3")  # 下次从第 3 页续读
        fourth = self.svc.tick(now=_at(60))[0]  # 有积压的排最前，2 次读完并停在已见过的基线
        self.assertEqual((spent(fourth)[0], spent(fourth)[1]["v2"]), (3, "ok"))
        seen_new = sum(s["new_comments"] for r in (second, third, fourth) for (src, v), s in self._steps(r).items()
                       if src == "comments" and v == "v2")
        self.assertEqual(seen_new, 6)  # 没有漏项
        self.assertIsNone(self.svc.store.get_backlog(self.scout["scout_id"], "v2"))

    def test_discovery_is_bounded_by_source_hourly_limit(self):
        self._schedule()
        with contextlib.closing(sqlite3.connect(self.tmp / "wb.sqlite")) as conn, conn:
            conn.execute("UPDATE sources SET rate_limit_per_hour = 3 WHERE source_id = 'youtube-public-api'")
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        run = self.svc.tick(now=_at(15))[0]
        steps = self._steps(run)
        self.assertEqual(self.yt.calls and len(self.yt.calls), 3)  # 来源上限 3：第 4 次请求被原子限流挡下
        self.assertEqual((len(self.comment_opener.calls), steps[("discovery", "")]["status"]), (0, "failed"))
        self.assertNotIn(("comments", "v1"), steps)  # 探测没成功，不排任何评论步骤
        self.assertIn("频率上限", steps[("discovery", "")]["message"])

    def test_comments_share_the_source_hourly_limit_with_discovery(self):
        self._add("v1", "c1", "2026-11-01T10:00:00Z")
        self._schedule(budget_requests="10")
        with contextlib.closing(sqlite3.connect(self.tmp / "wb.sqlite")) as conn, conn:
            conn.execute("UPDATE sources SET rate_limit_per_hour = 7 WHERE source_id = 'youtube-public-api'")  # 探测用 5：4 次 search + 1 次 channels
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        first = self.svc.tick(now=_at(15))[0]
        steps = self._steps(first)
        self.assertEqual(steps[("discovery", "")]["requests"], 5)
        self.assertEqual([steps[("comments", v)]["status"] for v in VIDEOS], ["ok", "ok", "failed"])
        self.assertIn("频率上限", steps[("comments", "v3")]["message"])
        self.assertEqual(steps[("comments", "v3")]["requests"], 0)  # 被限流的请求没有发出
        self.assertEqual(self.svc.store.cursor(self.scout["scout_id"], "comments", "v3"), "")  # 游标不推进
        self.assertEqual(self.svc.store.cursor(self.scout["scout_id"], "comments", "v1"), "2026-11-01T10:00:00Z")
        # 计数只有一份：实际发出的请求 = 探测 5 + 评论 2 = 上限 7，没有被记两次
        self.assertEqual(self._sql("SELECT COUNT(*) FROM source_requests")[0][0], 7)
        self.assertEqual((self.yt.count("search") + self.yt.count("channels"), len(self.comment_opener.calls)), (5, 2))
        second = self.svc.tick(now=_at(30))[0]
        self.assertNotEqual(second["status"], "succeeded")  # 同一小时内的下一次到点：探测也被同一份计数挡下
        self.assertEqual((self.yt.count("search"), len(self.comment_opener.calls)), (4, 2))

    def test_old_video_out_of_latest_results_is_still_checked(self):
        self._add("v3", "c3", "2026-11-01T10:00:00Z")
        self._schedule()
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        first = self.svc.tick(now=_at(15))[0]
        self.assertIn(("comments", "v3"), self._steps(first))
        latest = [k for k in self._videos_stub() if k[1] != "v3"]
        self.svc._videos = lambda scout_id: latest  # 新一轮搜索结果里已经没有 v3
        self._add("v3", "c9", "2026-12-07T11:00:00Z")
        second = self.svc.tick(now=_at(30))[0]
        step = self._steps(second)[("comments", "v3")]
        self.assertEqual((step["status"], step["new_comments"]), ("ok", 1))
        self.assertEqual(self.analyzed.count("v3"), 2)

    def _videos_stub(self):
        return sch.ScheduleService._videos(self.svc, self.scout["scout_id"])

    def test_budget_limits_comment_requests_per_tick(self):
        self._schedule(budget_requests="1")
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        first = self.svc.tick(now=_at(15))[0]
        steps = self._steps(first)
        done = sorted(v for (src, v), s in steps.items() if s["status"] == "ok" and src == "comments")
        skipped = [s for s in steps.values() if s["status"] == "skipped"]
        self.assertEqual((done, len(skipped), first["status"]), (["v1"], 2, "partial"))
        self.assertTrue(all("预算" in s["message"] for s in skipped))
        second = self.svc.tick(now=_at(30))[0]
        done = sorted(v for (src, v), s in self._steps(second).items() if s["status"] == "ok" and src == "comments")
        self.assertEqual(done, ["v2"])  # 没读过的排前面，轮转继续

    # ---- 按周期取新视频、预算封顶、--loop

    def _rearm_youtube(self, **items_by_term):
        """合成接口每个词只回一页；让下一次查询重新有结果，并可替换某词的命中。"""

        self.yt._seen.clear()
        for term, items in items_by_term.items():
            self.yt.pages_by_term[term] = {"items": items}

    def test_each_cycle_fetches_new_videos_within_budget(self):
        self._schedule(budget_requests="2")
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        first = self.svc.tick(now=_at(15))[0]
        self.assertEqual(self.yt.count("search"), 4)
        # 相邻周期搜索结果变了：新视频 v4 出现、v3 消失
        self._rearm_youtube(**{"木工夹具": [_video("v2", "UC-A"), _video("v4", "UC-B")]})
        second = self.svc.tick(now=_at(30))[0]
        self.assertEqual(self.yt.count("search"), 8)  # 没有复用缓存期内的旧快照
        steps = self._steps(second)
        self.assertIn(("comments", "v4"), steps)  # 新视频进入检查
        self.assertIn(("comments", "v3"), steps)  # 旧视频掉出结果仍检查
        sent = [s["requests"] for (src, _), s in steps.items() if src == "comments"]
        self.assertEqual((sum(sent), max(sent), second["status"]), (2, 1, "partial"))  # 评论请求封顶在预算内
        self.assertNotEqual(self._steps(first)[("discovery", "")]["message"], steps[("discovery", "")]["message"])

    def test_page_separates_budget_deferral_from_real_failures(self):
        self.app.scout_schedule = self.svc
        self._schedule(budget_requests="1")
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)

        def html():
            return self.app.get("/schedules", self.host)[2].decode("utf-8")

        def row(run_id):
            page = html()
            table = page[page.index('id="schedule-runs"'):]
            return table[table.index(f"<code>{run_id}</code>"):].split("</tr>")[0]

        # 仅预算延后：1 个视频读完，其余因预算未执行 —— 不是失败
        deferred = self.svc.tick(now=_at(15))[0]
        self.assertEqual(deferred["status"], "partial")  # 存储状态保持兼容
        self.assertIn(BUDGET, row(deferred["run_id"]))
        self.assertIn("继续处理", row(deferred["run_id"]))
        self.assertNotIn("失败", row(deferred["run_id"]))
        last = html()[html().index('id="schedule-list"'):]
        self.assertIn(f"partial · {BUDGET}", last)
        # 「继续处理」走的是重试：只做未执行的视频
        self.now = _at(16)
        self.assertEqual(self._post(f"/schedules/runs/{deferred['run_id']}/retry", {"by": "op"})[0], 303)
        continued = self._runs()[0]
        self.assertEqual((continued["trigger_kind"], continued["retry_of"]), ("retry", deferred["run_id"]))
        self.assertNotIn(("comments", "v1"), self._steps(continued))
        # 真实失败：首个视频读失败，其余因预算未执行 —— 混合情形仍标失败。
        # 三个都设为失败，不依赖轮转后谁排第一
        self.fail_videos = set(VIDEOS)
        self.now = _at(30)
        failed = self.svc.tick()[0]
        self.fail_videos = set()
        self.assertEqual(failed["status"], "partial")
        statuses = [s["status"] for (src, _), s in self._steps(failed).items() if src == "comments"]
        self.assertEqual((statuses.count("failed"), statuses.count("skipped")), (1, 2))
        self.assertIn("部分失败", row(failed["run_id"]))
        self.assertIn("重试失败与未执行的步骤", row(failed["run_id"]))
        self.assertNotIn(BUDGET, row(failed["run_id"]))
        self.assertNotIn("继续处理", row(failed["run_id"]))
        # 暂停导致的跳过：预算足够，余下步骤只因暂停而未执行 —— 不是预算延后
        original = self.comment_svc.fetch_top_level_page

        def pause_after_first(run_id, item_key, video_id, **kwargs):
            res = original(run_id, item_key, video_id, **kwargs)
            self.svc.pause(self.scout["scout_id"], by="op", now=self.now)
            return res

        self._schedule(budget_requests="10")
        self.comment_svc.fetch_top_level_page = pause_after_first
        self.now = _at(45)
        paused = self.svc.tick()[0]
        self.comment_svc.fetch_top_level_page = original
        self.assertEqual(paused["status"], "partial")
        self.assertNotIn(BUDGET, row(paused["run_id"]))
        self.assertIn("部分失败", row(paused["run_id"]))
        # 中断的运行：不是预算延后
        stale = self.svc.store.open_run(run_id="sch-deadbeef0002", scout_id=self.scout["scout_id"],
                                        version_id=self.scout["active_version_id"], trigger_kind="tick", retry_of="",
                                        now=_at(46), owner="process-that-exited")
        self.svc.store.finish_run(stale["run_id"], status="interrupted", requests=0, summary={}, now=_at(46))
        self.assertIn("中断", row(stale["run_id"]))
        self.assertNotIn(BUDGET, row(stale["run_id"]))
        assert_balanced_html(self, html())

    def test_loop_cli_runs_two_rounds_then_exits(self):
        slept = []
        self._schedule()
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        argv = ["--db", str(self.tmp / "wb.sqlite"), "--project", str(PROJECT),
                "--youtube-api-key-file", str(self.key_file), "--loop", "1", "--max-rounds", "2"]
        real = sch.ScheduleService(self.wb, comments=self.comment_svc, clock=lambda: _at(15 + 15 * len(self._runs())))
        unpatched_tick = real.tick

        def tick(_service, now=None):
            self._rearm_youtube()
            return unpatched_tick(now)

        with unittest.mock.patch.object(sch, "_sleep", slept.append), \
                unittest.mock.patch.object(sch.ScheduleService, "tick", tick), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(sch.main(argv), 0)
        self.assertEqual((slept, self.yt.count("search")), ([1], 8))  # 两轮各重新查询，之间睡一次，随后退出
        self.assertEqual([r["status"] for r in self._runs()], ["succeeded", "succeeded"])
        self.assertEqual(len(out.getvalue().strip().splitlines()), 2)
        with unittest.mock.patch.object(sch, "_sleep", slept.append), \
                unittest.mock.patch.object(sch.ScheduleService, "tick", tick), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(sch.main(argv[:6]), 0)  # 默认一次性：只检查一轮，不休眠
        self.assertEqual((slept, self.yt.count("search"), len(out.getvalue().strip().splitlines())), ([1], 12, 1))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            sch.main(argv[:2] + ["--max-rounds", "2"])  # --max-rounds 不能脱离 --loop
        self.assertEqual(raised.exception.code, 2)

    # ---- 失败与恢复

    def test_failed_video_keeps_cursor_and_recovers(self):
        self._add("v1", "c1", "2026-11-01T10:00:00Z")
        self._add("v2", "c2", "2026-11-01T10:00:00Z")
        self._add("v3", "c3", "2026-11-01T10:00:00Z")
        self._schedule()
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        self.fail_videos = {"v2"}
        first = self.svc.tick(now=_at(15))[0]
        steps = self._steps(first)
        self.assertEqual((first["status"], steps[("comments", "v2")]["status"]), ("partial", "failed"))
        self.assertEqual(self.svc.store.cursor(self.scout["scout_id"], "comments", "v2"), "")  # 失败不推游标
        self.assertEqual(self.svc.store.cursor(self.scout["scout_id"], "comments", "v1"), "2026-11-01T10:00:00Z")
        self.assertEqual("v2" in self.analyzed, False)
        self.fail_videos = set()
        second = self.svc.tick(now=_at(30))[0]
        self.assertEqual(second["status"], "succeeded")
        self.assertEqual(self.svc.store.cursor(self.scout["scout_id"], "comments", "v2"), "2026-11-01T10:00:00Z")
        retried = self.svc.retry(first["run_id"], by="op", now=_at(31))
        self.assertEqual((retried["status"], sorted(self._steps(retried))), ("succeeded", [("comments", "v2")]))

    def test_quota_stop_skips_remaining_and_analyze_failure_keeps_cursor(self):
        self._add("v1", "c1", "2026-11-01T10:00:00Z")
        self._schedule()
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        original = self.comment_svc.fetch_top_level_page

        def quota(run_id, item_key, video_id, **kwargs):
            if video_id == "v1":
                raise comments.CommentError("配额用尽", kind="quota_exceeded")
            return original(run_id, item_key, video_id, **kwargs)

        self.comment_svc.fetch_top_level_page = quota
        run = self.svc.tick(now=_at(15))[0]
        steps = self._steps(run)
        self.assertEqual([steps[("comments", v)]["status"] for v in VIDEOS], ["failed", "skipped", "skipped"])
        self.assertIn("配额", steps[("comments", "v2")]["message"])
        self.assertEqual(steps[("comments", "v1")]["requests"], 1)
        self.comment_svc.fetch_top_level_page = original
        # 分析失败：评论已读到，但步骤失败、游标不推进
        self.svc._analyzer = lambda *a: (_ for _ in ()).throw(RuntimeError("识别模块故障"))
        run = self.svc.tick(now=_at(30))[0]
        step = self._steps(run)[("comments", "v1")]
        self.assertEqual((step["status"], step["cursor_after"]), ("failed", ""))
        self.assertEqual(self.svc.store.cursor(self.scout["scout_id"], "comments", "v1"), "")

    # ---- 暂停、撤权、回放、版本变化：零外联

    def test_paused_revoked_replay_and_version_change_make_no_requests(self):
        self._add("v1", "c1", "2026-11-01T10:00:00Z")
        s = self._schedule()
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        self.svc.pause(self.scout["scout_id"], by="op", now=self.now)
        self.assertEqual(self.svc.tick(now=_at(15)), [])
        self.wb.replay_only = True
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        run = self.svc.tick(now=_at(15))[0]
        self.assertEqual((run["status"], run["requests"], self._steps(run)), ("blocked", 0, {}))
        self.wb.replay_only = False
        with contextlib.closing(sqlite3.connect(self.tmp / "wb.sqlite")) as conn, conn:
            conn.execute("UPDATE sources SET usage_policy = 'forbidden' WHERE source_id = 'youtube-public-api'")
        run = self.svc.tick(now=_at(30))[0]
        self.assertEqual((run["status"], run["requests"]), ("failed", 0))
        with contextlib.closing(sqlite3.connect(self.tmp / "wb.sqlite")) as conn, conn:
            conn.execute("UPDATE sources SET usage_policy = 'allowed' WHERE source_id = 'youtube-public-api'")
        with contextlib.closing(sqlite3.connect(self.tmp / "wb.sqlite")) as conn, conn:
            conn.execute("UPDATE scout_schedules SET version_id = 'ver-stale' WHERE scout_id = ?", (self.scout["scout_id"],))
        run = self.svc.tick(now=_at(45))[0]
        self.assertEqual((run["status"], run["requests"]), ("blocked", 0))
        self.assertIn("配置版本", json.loads(run["summary_json"])["note"])
        self.assertEqual((self.yt.count("search"), len(self.comment_opener.calls)), (0, 0))

    def test_pause_during_run_stops_remaining_steps(self):
        self._schedule()
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        original = self.comment_svc.fetch_top_level_page

        def pause_after_first(run_id, item_key, video_id, **kwargs):
            res = original(run_id, item_key, video_id, **kwargs)
            self.svc.pause(self.scout["scout_id"], by="op", now=self.now)
            return res

        self.comment_svc.fetch_top_level_page = pause_after_first
        run = self.svc.tick(now=_at(15))[0]
        steps = self._steps(run)
        self.assertEqual([steps[("comments", v)]["status"] for v in VIDEOS], ["ok", "skipped", "skipped"])
        self.assertEqual((run["status"], len(self.comment_opener.calls)), ("partial", 1))

    # ---- 重复运行不改漏斗（真实识别模块）

    def test_repeat_runs_do_not_change_funnel(self):
        self._add("v1", "c1", "2026-11-01T10:00:00Z", "Where can I buy this fence?")
        self._add("v2", "c2", "2026-11-01T10:00:00Z", "Where can I buy this jig? I need one")
        real = sch.ScheduleService(self.wb, comments=self.comment_svc, clock=lambda: self.now)  # 默认走真实识别模块
        self._schedule()
        real.resume(self.scout["scout_id"], by="op", now=self.now)
        first = real.tick(now=_at(15))[0]
        self.assertEqual(first["status"], "succeeded", json.loads(first["summary_json"]))
        analyses = lambda: self._sql("SELECT analysis_id, decision, status, text FROM pathb_analyses ORDER BY 1")
        demands = lambda: self._sql("SELECT * FROM pathb_demands ORDER BY 1")
        before, demands_before = analyses(), demands()
        self.assertGreaterEqual(len(before), 1)
        second = real.tick(now=_at(30))[0]
        self.assertEqual(second["status"], "succeeded")
        self.assertEqual(analyses(), before)
        self.assertEqual(demands(), demands_before)
        agg_svc = agg.PathBAggregateService(self.wb)
        totals = [agg_svc.aggregate(self.scout["scout_id"], decision="review", now=_at(t))["totals"] for t in (15, 30)]
        self.assertEqual(totals[0], totals[1])
        # 新评论进来后只多出它自己的候选，已有候选不变
        self._add("v1", "c9", "2026-12-07T11:00:00Z", "Where can I buy this jig please")
        third = real.tick(now=_at(45))[0]
        self.assertEqual(third["status"], "succeeded")
        after = analyses()
        self.assertEqual([a for a in after if a in before], before)
        self.assertEqual(len(after), len(before) + 1)
        fourth = real.tick(now=_at(60))[0]
        self.assertEqual(analyses(), after)
        self.assertEqual(demands(), demands_before)

    # ---- Web

    def test_web_page_and_routes(self):
        self._add("v1", "c1", "2026-11-01T10:00:00Z")
        self.app.scout_schedule = self.svc
        status, _, body = self.app.get("/schedules", self.host)
        html = body.decode()
        self.assertEqual(status, 200)
        self.assertIn("定时增量</a>", html)
        assert_balanced_html(self, html)
        form = {"scout_id": self.scout["scout_id"], "timezone": "UTC", "frequency": "interval", "interval_minutes": "15",
                "daily_at": "09:00", "budget_requests": "10", "page_size": "100", "by": "op"}
        self.assertEqual(self._post("/schedules/save", form)[0], 303)
        self.assertEqual(self._post("/schedules/save", {**form, "timezone": "Nope/Nope"})[0], 303)
        html = self.app.get("/schedules?err=" + urllib.parse.quote("时区无效：Nope/Nope"), self.host)[2].decode()
        self.assertIn("时区无效", html)
        self.assertEqual(self._post("/schedules/resume", {"scout_id": self.scout["scout_id"], "by": "op"})[0], 303)
        self.now = _at(15)
        self.assertEqual(self._post("/schedules/tick", {"by": "op"})[0], 303)
        run = self._runs()[0]
        self.assertEqual(run["status"], "succeeded")
        self.fail_videos = {"v2"}
        self.now = _at(30)
        self.assertEqual(self._post("/schedules/tick", {"by": "op"})[0], 303)
        failed = self._runs()[0]
        self.assertEqual(failed["status"], "partial")
        self.fail_videos = set()
        self.assertEqual(self._post(f"/schedules/runs/{failed['run_id']}/retry", {"by": "op"})[0], 303)
        self.assertEqual(self._runs()[0]["trigger_kind"], "retry")
        self.assertEqual(self._post("/schedules/pause", {"scout_id": self.scout["scout_id"], "by": "op"})[0], 303)
        html = self.app.get("/schedules", self.host)[2].decode()
        self.assertIn("已暂停", html)
        self.assertIn('id="schedule-runs"', html)
        self.assertIn("重试失败与未执行的步骤", html)
        self.assertIn("两种额度分开计", html)  # 评论预算与探测额度在页面上分别说明
        self.assertIn("每次执行 ≤ 10 次", html)
        self.assertIn("<th>评论预算</th>", html)
        assert_balanced_html(self, html)


if __name__ == "__main__":
    unittest.main()
