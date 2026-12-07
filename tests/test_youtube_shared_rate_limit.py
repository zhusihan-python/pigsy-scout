"""UI 2.0 · 任务 B：YouTube 外联共享入口（探测、预览、手动 / 批量 / 定时评论共用来源小时限流）。

离线：隔离库、可控时钟、合成 YouTube 响应，零外联。夹具与工具沿用 tests.test_scout_schedule。

联网保护：本模块导入即安装 tests.offline_guard——只允许连接本机回环地址；网页入口若绕过注入的合成接口，
会在解析主机名时被拦下。每个用例结束时核对本用例期间没有外联尝试。
"""

from __future__ import annotations

import contextlib
import io
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
from pathlib import Path

from pigsy_scout import pathb_analysis, pathb_comments as comments, scout_schedule as sch, web, webstore
from pigsy_scout import workbench as wb_mod
from tests import test_scout_schedule as sched_tests
from tests import offline_guard
from tests.test_pathb_comments import _FakeResponse, _FakeOpener
from tests.test_scout_schedule import _at

offline_guard.install()
SOURCE = "youtube-public-api"


def _thread(video_id, cid, published, *, total_replies=0, replies=None):
       top = {"id": cid, "snippet": {"videoId": video_id, "authorDisplayName": "Bob",
                                     "authorChannelId": {"value": f"UCfan-{cid}"}, "textOriginal": "storage jig please",
                                     "likeCount": 1, "publishedAt": published}}
       thread = {"id": cid, "snippet": {"videoId": video_id, "totalReplyCount": total_replies, "topLevelComment": top}}
       if replies:
           thread["replies"] = {"comments": replies}
       return thread

def _reply(cid, parent_id):
       return {"id": cid, "snippet": {"videoId": "v1", "parentId": parent_id, "authorDisplayName": "Bob",
                                      "authorChannelId": {"value": "UCfan-x"}, "textOriginal": "thanks",
                                      "likeCount": 0, "publishedAt": "2026-10-03T10:00:00Z"}}


class SharedRateLimitTests(unittest.TestCase):
    # 复用调度用例的隔离环境：一个已启用的 YouTube Scout 与可控的合成接口
    setUp = sched_tests.ScheduleTests.setUp
    tearDown = sched_tests.ScheduleTests.tearDown
    _use_youtube = sched_tests.ScheduleTests._use_youtube
    _comment_handler = sched_tests.ScheduleTests._comment_handler  # 调度增量用（按时间序）
    _post = sched_tests.ScheduleTests._post
    _add = sched_tests.ScheduleTests._add
    _schedule = sched_tests.ScheduleTests._schedule
    _steps = sched_tests.ScheduleTests._steps
    _runs = sched_tests.ScheduleTests._runs
    _sql = sched_tests.ScheduleTests._sql

    def setUp(self):
        offline_guard.reset_attempts()
        sched_tests.ScheduleTests.setUp(self)

    def tearDown(self):
        try:
            self.assertEqual(offline_guard.attempts, [], "本用例试图访问非本机地址，已被离线保护拦下")
        finally:
            sched_tests.ScheduleTests.tearDown(self)

    def _limit(self, per_hour: int) -> None:
        self.wb.update_source(SOURCE, rate_limit_per_hour=per_hour)

    def _used(self, kind: str | None = None) -> int:
        if kind is None:
            return self._sql("SELECT COUNT(*) FROM source_requests")[0][0]
        return self._sql(f"SELECT COUNT(*) FROM source_requests WHERE trigger_kind = '{kind}'")[0][0]

    def _sent(self) -> int:
        return len(self.yt.calls) + len(self.comment_opener.calls)

    def _discover(self) -> None:
        """先完成一次定时运行（探测 5 次 + 评论 3 次），之后才有可取证的成功来源运行。"""
        if not self._runs():
            self._schedule()
            self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
            run = self.svc.tick(now=_at(15))[0]
            self.assertEqual(run["status"], "succeeded", run)
            self.assertEqual(self._used(), self._sent())

    def _locate(self, video_id: str) -> tuple[str, str]:
        self._discover()
        run_id, item_key = self.svc._locate(self.scout["scout_id"], video_id)
        self.assertTrue(run_id and item_key)
        return run_id, item_key

    def _fetch_form(self, run_id: str, item_key: str, video_id: str, **extra) -> dict:
        return {"run_id": run_id, "item_key": item_key, "video_id": video_id, "max_results": "100",
                "order": "relevance", **extra}

    # ---- 并发争最后额度

    def test_concurrent_callers_contend_for_last_slot_and_only_one_is_charged(self):
        self._limit(1)
        kinds = ("manual", "scheduled", "preview", "batch")
        barrier = threading.Barrier(12)
        results: list[tuple[str, bool]] = []
        lock = threading.Lock()

        def contend(index: int):
            kind = kinds[index % len(kinds)]
            gate = wb_mod.make_youtube_request_gate(self.wb, SOURCE, "creator_scouting", kind)
            barrier.wait(timeout=30)
            try:
                gate("commentThreads", "https://www.googleapis.com/youtube/v3/commentThreads")
                outcome = (kind, True)
            except wb_mod._RateLimitBlocked:
                outcome = (kind, False)
            with lock:
                results.append(outcome)

        threads = [threading.Thread(target=contend, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertEqual(len(results), 12)
        winners = [r for r in results if r[1]]
        self.assertEqual(len(winners), 1)  # 12 个并发调用方恰好一个拿到唯一的 1 次
        self.assertEqual(sum(1 for r in results if not r[1]), 11)
        self.assertEqual(self._sql("SELECT trigger_kind FROM source_requests"), [(winners[0][0],)])
        self.assertEqual(self.wb.check_rate_limit(SOURCE, 1)["used_last_hour"], 1)

    # ---- 手动取证：顶层与回复分页都受限，被限流不推进游标
    #
    # 合成接口：commentThreads 第 1 页含 2 条顶层评论（c1 带内嵌回复 r1、共 2 条回复）与下一页令牌 p2；
    # comments 第 1 页返回 r2 与下一页令牌 rp2，第 2 页返回 r3 到末尾。

    def _manual_handler(self, req):
        params = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(req.full_url).query).items()}
        if params.get("order", "relevance") not in comments.ALLOWED_ORDERS:
            raise AssertionError(f"unexpected order {params}")
        if "commentThreads" in req.full_url:
            if "pageToken" in params:
                if params["pageToken"] != "p2":
                    raise AssertionError(f"unexpected pageToken {params}")
                return _FakeResponse({"items": [_thread("v1", "c3", "2026-10-01T10:00:00Z")]})
            return _FakeResponse({"items": [
                _thread("v1", "c2", "2026-10-02T10:00:00Z"),
                _thread("v1", "c1", "2026-10-01T10:00:00Z", total_replies=2, replies=[_reply("r1", "c1")]),
            ], "nextPageToken": "p2"})
        if "comments" in req.full_url:
            if params.get("pageToken") == "rp2":
                return _FakeResponse({"items": [_reply("r3", "c1")]})
            if "pageToken" in params:
                raise AssertionError(f"unexpected pageToken {params}")
            return _FakeResponse({"items": [_reply("r2", "c1")], "nextPageToken": "rp2"})
        raise AssertionError(f"unexpected url {req.full_url}")

    def _use_manual_api(self) -> None:
        self.comment_opener.handler = self._manual_handler

    def test_manual_top_level_and_reply_pages_share_limit_and_keep_cursor(self):
        run_id, item_key = self._locate("v1")
        self._use_manual_api()
        first = self.comment_svc.fetch_top_level_page(run_id, item_key, "v1", max_results=2, now=self.now)
        self.assertEqual((self._used("manual"), first["next_page_token"]), (1, "p2"))
        before = self.comment_svc.store.get_fetch(run_id, item_key, "v1")
        parent = self.comment_svc.store.get_comment(run_id, "v1", "c1")
        self.assertEqual(parent["reply_count_hint"], 2)  # 线程提示有 2 条回复，回复接口尚未读取
        self._limit(self._used() + 2)
        rep = self.comment_svc.fetch_replies_page(run_id, item_key, "v1", "c1", max_results=1, now=self.now)
        self.assertEqual((rep["next_page_token"], self._used("manual")), ("rp2", 2))
        last = self.comment_svc.fetch_replies_page(run_id, item_key, "v1", "c1", max_results=1, page_token="rp2", now=self.now)
        self.assertEqual((last["next_page_token"], self._used("manual")), ("", 3))
        # 额度用尽：顶层下一页、回复下一页（令牌伪造或沿用旧令牌）都被挡下，请求未发出，游标停在原处
        sent = self._sent()
        with self.assertRaises(comments.CommentError) as ctx:
            self.comment_svc.fetch_top_level_page(run_id, item_key, "v1", max_results=2, page_token="p2", now=self.now)
        self.assertEqual(ctx.exception.kind, "rate_limited")
        with self.assertRaises(comments.CommentError) as ctx:
            self.comment_svc.fetch_replies_page(run_id, item_key, "v1", "c2", max_results=1, now=self.now)
        self.assertEqual(ctx.exception.kind, "rate_limited")
        after = self.comment_svc.store.get_fetch(run_id, item_key, "v1")
        self.assertEqual((after["pages_fetched"], after["next_page_token"]),
                         (before["pages_fetched"], before["next_page_token"]))
        self.assertEqual(self.comment_svc.store.get_fetch(run_id, item_key, "v1")["pages_fetched"],
                         before["pages_fetched"])
        self.assertEqual((self._sent(), self._used("manual")), (sent, 3))
        self.assertIsNone(self.comment_svc.store.get_comment(run_id, "v1", "c3"))
        self.assertEqual(self.comment_svc.store.get_comment(run_id, "v1", "c2")["replies_fetched_count"], 0)

    def test_manual_reply_page_is_limited_when_no_quota_remains(self):
        run_id, item_key = self._locate("v1")
        self._use_manual_api()
        self.comment_svc.fetch_top_level_page(run_id, item_key, "v1", max_results=2, now=self.now)
        self._limit(self._used())
        sent = self._sent()
        with self.assertRaises(comments.CommentError) as ctx:
            self.comment_svc.fetch_replies_page(run_id, item_key, "v1", "c1", now=self.now)
        self.assertEqual(ctx.exception.kind, "rate_limited")
        self.assertEqual((self._sent(), self._used()), (sent, sent))

    def test_web_entry_without_injected_api_cannot_reach_the_network(self):
        """复现 2026-12-07 的误发路径：网页入口自建评论服务、拿工作台密钥文件、用真实打开器，经系统回环代理发出。
        离线保护必须在解析主机名前拦下，并把异常一路抛出 POST，不被网页入口吞成普通的读取失败。"""
        run_id, item_key = self._locate("v1")
        self.assertIsNone(getattr(self.app, "pathb_comments", None))  # 与误发时相同：没有注入合成实例
        used, sent = self._used(), self._sent()
        with self.assertRaises(offline_guard.ExternalNetworkBlocked):
            self._post("/youtube/comments/fetch", self._fetch_form(run_id, item_key, "v1", order="time"))
        self.assertEqual(offline_guard.attempts, ["resolve www.googleapis.com:443"])  # 未解析、未发包
        self.assertEqual(self._sent(), sent)
        # 计数多了 1：共享入口放行在前、打开器被离线保护挡下在后。拦住请求的是测试保护，不是产品逻辑；
        # 真实运行时这一次请求会发出并计 1 次，与设计一致。所以网页用例必须注入合成接口（见下一个用例）。
        self.assertEqual(self._used(), used + 1)
        offline_guard.reset_attempts()  # 这一次拦截是本用例的预期结果

    def test_normal_entry_post_is_limited(self):
        run_id, item_key = self._locate("v1")
        self._use_manual_api()
        self.app.pathb_comments = self.comment_svc  # 网页入口使用合成接口实例，零外联
        form = self._fetch_form(run_id, item_key, "v1", order="time")
        status, _, body = self._post("/youtube/comments/fetch", form)
        self.assertEqual(status, 303, body)
        self.assertEqual(self._used("manual"), 1)
        self._limit(self._used())
        sent = self._sent()
        for path, extra in (("/youtube/comments/fetch", {}),
                            ("/youtube/comments/replies", {"parent_id": "c1"})):
            status, _, body = self._post(path, {**form, **extra})
            self.assertEqual(status, 303, body)  # 正常入口被限流：带原因跳回取证页，未发出请求
        self.assertEqual((self._sent(), self._used()), (sent, sent))

    # ---- 批量取证：来源标记为 batch，与手动 / 定时共用同一份计数

    def test_batch_fetch_is_tagged_batch_and_stops_at_limit_without_advancing(self):
        run_id, item_key = self._locate("v1")
        self._use_manual_api()
        svc = pathb_analysis.PathBAnalysisService(self.wb, comment_svc=self.comment_svc)
        batch = {"batch_id": "bat-shared-limit", "run_id": run_id, "pages_budget": 3}
        self.comment_svc.fetch_top_level_page(
            run_id, item_key, "v1", max_results=2, order="relevance", trigger_kind="batch", now=self.now)
        self.assertEqual(self._used("batch"), 1)
        self._limit(self._used())
        sent = self._sent()
        result = svc._process_video(batch, "v1", item_key, now_iso=self.now)
        # 预算 3 页已读 1 页：第 2 页被限流，未发出，已读页数仍是 1
        self.assertEqual((result["requests"], result["cached_pages"], result["error_kind"]), (0, 1, "rate_limited"))
        self.assertEqual(self._sent(), sent)
        self.assertEqual(self.comment_svc.store.get_fetch(run_id, item_key, "v1")["pages_fetched"], 1)
        self.assertEqual(self._used("batch"), 1)

    # ---- 自定义回调只是观察，不能替代门禁

    def test_custom_before_request_cannot_bypass_gate(self):
        run_id, item_key = self._locate("v1")
        self._use_manual_api()
        seen: list[str] = []
        self._limit(self._used())  # 额度已满：传入「什么都不做」的回调也必须被挡下
        sent = self._sent()
        with self.assertRaises(comments.CommentError) as ctx:
            self.comment_svc.fetch_top_level_page(
                run_id, item_key, "v1", now=self.now, before_request=lambda endpoint, url: seen.append(endpoint))
        self.assertEqual((ctx.exception.kind, seen, self._sent(), self._used()), ("rate_limited", ["commentThreads"], sent, sent))
        self._limit(self._used() + 1)
        self.comment_svc.fetch_top_level_page(
            run_id, item_key, "v1", now=self.now, before_request=lambda endpoint, url: seen.append(endpoint))
        self.assertEqual((seen, self._used("manual"), self._sent()), (["commentThreads"] * 2, 1, sent + 1))
        # 观察回调抛出：请求没有发出，也不扣费
        def broken(_endpoint, _url):
            raise RuntimeError("观察回调故障")

        sent = self._sent()
        with self.assertRaises(RuntimeError):
            self.comment_svc.fetch_top_level_page(run_id, item_key, "v1", now=self.now, before_request=broken)
        self.assertEqual((self._sent(), self._used()), (sent, sent))

    # ---- 零扣费：回放、缓存快照、撤权；失败请求只计一次

    def test_replay_mode_blocks_before_charging(self):
        run_id, item_key = self._locate("v1")
        self._use_manual_api()
        self.wb.replay_only = True
        try:
            sent = self._sent()
            with self.assertRaises(comments.CommentAuthError) as ctx:
                self.comment_svc.fetch_top_level_page(run_id, item_key, "v1", now=self.now)
            self.assertEqual((ctx.exception.kind, self._sent(), self._used()), ("replay_blocked", sent, sent))
        finally:
            self.wb.replay_only = False

    def test_cached_snapshot_run_charges_nothing(self):
        self._discover()
        version_id = self.scout["active_version_id"]
        used = self._used()
        run = self.wb.start_run(self.scout["scout_id"], version_id=version_id, sync=True)
        self.assertEqual(run["status"], "succeeded", run)
        self.assertTrue(run["summary"]["reused_snapshot"])
        self.assertEqual(self._used(), used)

    def test_revoked_source_blocks_before_charging_even_mid_pagination(self):
        run_id, item_key = self._locate("v1")
        self._use_manual_api()
        for i in range(5):
            self._add("v1", f"c{i}", f"2026-11-0{i + 1}T10:00:00Z")
        with contextlib.closing(sqlite3.connect(self.tmp / "wb.sqlite")) as conn, conn:
            conn.execute("UPDATE sources SET usage_policy = 'forbidden' WHERE source_id = ?", (SOURCE,))
        sent = self._sent()
        with self.assertRaises(comments.CommentError) as ctx:
            self.comment_svc.fetch_top_level_page(run_id, item_key, "v1", max_results=2, now=self.now)
        self.assertEqual(ctx.exception.kind, "unauthorized")
        self.assertEqual((self._sent(), self._used()), (sent, sent))

    def test_failed_upstream_request_is_counted_exactly_once(self):
        run_id, item_key = self._locate("v1")
        self._use_manual_api()
        real = self.comment_opener.handler
        used = self._used()

        def failing(req):
            raise urllib.error.HTTPError(req.full_url, 500, "Internal Server Error", {}, io.BytesIO(b"{}"))

        self.comment_opener.handler = failing
        try:
            with self.assertRaises(comments.CommentError) as ctx:
                self.comment_svc.fetch_top_level_page(run_id, item_key, "v1", now=self.now)
        finally:
            self.comment_opener.handler = real
        self.assertEqual(ctx.exception.kind, "http_error")
        self.assertEqual((self._used(), self._sent()), (used + 1, used + 1))

    # ---- 限流不推进游标；窗口到期后恢复

    def test_scheduled_block_keeps_cursor_and_recovers_when_window_expires(self):
        self._schedule()
        self._limit(1)
        self.svc.resume(self.scout["scout_id"], by="op", now=self.now)
        run = self.svc.tick(now=_at(15))[0]
        steps = self._steps(run)
        self.assertEqual((steps[("discovery", "")]["status"], self._used(), self._sent()), ("failed", 1, 1))
        self.assertEqual(self.svc.store.cursor(self.scout["scout_id"], "discovery", ""), "")
        with contextlib.closing(sqlite3.connect(self.tmp / "wb.sqlite")) as conn, conn:
            conn.execute("UPDATE source_requests SET requested_at = '2026-12-07T10:00:00Z'")
        self._limit(600)
        recovered = self.svc.tick(now=_at(30))[0]
        self.assertEqual(recovered["status"], "succeeded", recovered)
        self.assertEqual(self.svc.store.cursor(self.scout["scout_id"], "discovery", ""), _at(30))
        self.assertEqual(self._used(), self._sent())  # 窗口已过：旧记录不再占用，计数 = 实际发出数


if __name__ == "__main__":
    unittest.main()
