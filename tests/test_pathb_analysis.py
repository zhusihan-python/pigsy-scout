"""路径 B P0 · 批量分析与集成测试（unittest，合成夹具，零外网）。

识别模块按约定接口用桩（classify → kind/evidence/confidence/reason/version）；价值筛选用桩覆盖流程，
另有一组直接对接真实 value_screen 的集成用例（模块缺失时跳过）。

在仓库根目录运行：python3 -m unittest tests.test_pathb_analysis
"""

from __future__ import annotations

import contextlib
import html
import io
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import types
import unittest
import urllib.error
import urllib.parse
from unittest import mock

from pigsy_scout import config as cfg_mod
from pigsy_scout import forum_workbench as fw
from pigsy_scout import pathb_analysis as analysis
from pigsy_scout import pathb_analysis_ui as ui
from pigsy_scout import pathb_comments as comments
from pigsy_scout import pathb_comments_ui
from pigsy_scout import pathb_demand as demand_mod
from pigsy_scout import web as web_mod
from pigsy_scout import webstore as webstore_mod
from pigsy_scout import workbench as wb_mod
from tests.test_pathb_comments import _FakeOpener, _FakeResponse, _make_reply, _make_thread

PROJECT_DIR = Path(__file__).resolve().parent.parent
ITEM_KEY = "yt:UCcreator123456"
VIDEOS = ("vidAAA11111", "vidBBB22222", "vidCCC33333")
HOST = "127.0.0.1:8950"
POST_HEADERS = {"Origin": f"http://{HOST}", "Content-Type": "application/x-www-form-urlencoded"}


# ---------------------------------------------------------------- 识别与筛选桩


def _stub_intent():
    """关键字桩：只用于验证集成流程，不代表真实识别效果。"""

    def classify(text, *, context=""):
        low = f"{text} {context}".lower()
        for needle, kind in (("buy", "buy"), ("sold out", "shortage"), ("quote", "quote"),
                             ("custom", "custom"), ("plans", "digital"), ("diy", "diy")):
            if needle in low:
                return {"kind": kind, "evidence": text[:40], "confidence": 0.9, "reason": f"桩命中 {needle}",
                        "version": "stub-1"}
        return {"kind": "other", "evidence": text[:40], "confidence": 0.8, "reason": "桩未命中", "version": "stub-1"}

    return types.SimpleNamespace(classify=classify)


def _stub_screen():
    """桩筛选：other 或授权禁止 → 排除；会员资料且无委托 → 排除；六项齐备 → 优先复核；否则待补证。"""

    def screen(signal, *, context=None):
        merged = {**signal, **{k: v for k, v in (context or {}).items() if v not in ("", None)}}
        payer = str(merged.get("payer") or "未知")
        if merged.get("authorization") == "forbidden" or merged.get("kind") == "other":
            decision = "exclude"
        elif (merged.get("supply_kind") == "membership" and merged.get("membership_subject") == "product"
              and merged.get("our_commission") is not True):
            decision = "exclude"
        elif all(str(merged.get(k) or "") for k in ("payer", "deliverable", "revenue")) and payer != "未知":
            decision = "review"
        else:
            decision = "hold"
        values = {k: "未知" for k in ("requester", "payer", "existing_supply", "offer", "revenue", "gaps")}
        values.update({k: str(merged.get(k) or "未知") for k in ("payer", "deliverable", "revenue")})
        return {**values, "decision": decision, "reason": f"桩判定 {decision}", "version": "stub-screen-1"}

    return types.SimpleNamespace(screen=screen, render_card=lambda signal, result: (
        f'<section class="value-card" data-decision="{result["decision"]}"><p>{result["reason"]}</p>'
        f'<blockquote>{html.escape(str(signal.get("text") or ""), quote=True)}</blockquote></section>'
    ))


def _pages(video_id):
    """三个视频各自的第 1 页；A 另有第 2 页。"""

    def thread(cid, text, replies=None):
        return _make_thread(cid, text, video_id=video_id, replies=replies)

    if video_id == VIDEOS[0]:
        return {
            "": {
                "nextPageToken": f"tok-{video_id}-2", "pageInfo": {"totalResults": 5},
                "items": [
                    thread("c-buy", "Where can I buy this fence? <script>alert(1)</script>"),
                    thread("c-archived", "Do you sell plans for this jig?"),
                    thread("c-chat", "Nice video!"),
                    thread("c-creator", "I only sell these plans to members", replies=[
                        _make_reply("c-reply", "c-creator", "Can I buy one? I want to buy it", video_id=video_id),
                    ]),
                ],
            },
            f"tok-{video_id}-2": {"items": [thread("c-p2", "sold out everywhere, need one")]},
        }
    if video_id == VIDEOS[1]:
        return {"": {"items": [thread("c-b1", "please quote 50 units"), thread("c-b2", "cool")]}}
    return {"": {"items": [thread("c-c1", "DIY version works great")]}}


def _opener(fail=None):
    """fail: {(video_id, page_token): (http_status, reason_code)} 模拟接口错误。"""

    def handler(req):
        url = urllib.parse.urlsplit(req.full_url)
        params = urllib.parse.parse_qs(url.query)
        vid, token = params["videoId"][0], params.get("pageToken", [""])[0]
        bad = (fail or {}).get((vid, token))
        if bad:
            raise urllib.error.HTTPError(
                url.geturl(), bad[0], "err", {},
                io.BytesIO(json.dumps({"error": {"errors": [{"reason": bad[1]}], "message": bad[1]}}).encode()),
            )
        return _FakeResponse(_pages(vid)[token])

    return _FakeOpener(handler)


# ---------------------------------------------------------------- 夹具


def _setup(tmp_path: Path, *, replay_only=False, expires_at="2099-01-01T00:00:00Z", fail=None):
    db_path = tmp_path / "workbench.sqlite"
    wb = wb_mod.WorkbenchStore(db_path, PROJECT_DIR, replay_only=replay_only)
    wb.create_source(
        source_id="src-yt-test", name="YouTube 公开只读测试源", connector=cfg_mod.YOUTUBE_PUBLIC_CONNECTOR,
        access_mode="youtube_data_api", description="test", data_scope="public", auth_subject="YouTube Data API v3",
        allowed_purposes=["creator_public_discovery"], usage_policy="allowed",
        auth_note="YouTube Data API v3 public read-only", rate_limit_per_hour=60,
        endpoint_or_path="https://www.googleapis.com/youtube/v3",
    )
    item = {
        "item_key": ITEM_KEY, "creator_key": ITEM_KEY, "channel_id": "UCcreator123456", "display_name": "Fixture",
        "buyer": "@fixture", "reason": "fixture", "final_outcome": "pass",
        "final_outcome": "pass", "matched_videos": [
            {"video_id": v, "title": f"Title {v}", "published_at": "2026-11-01T10:00:00Z",
             "url": f"https://www.youtube.com/watch?v={v}"} for v in VIDEOS
        ],
    }
    now = "2026-12-06T10:00:00Z"
    with contextlib.closing(sqlite3.connect(str(db_path))) as conn, conn:
        conn.execute(
            "INSERT INTO scouts (scout_id, name, path_type, status, active_version_id, latest_version_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ("scout-b1", "Test Scout B1", "creator", "active", "v1", "v1", now, now),
        )
        conn.execute(
            "INSERT INTO scout_versions (version_id, scout_id, version_num, version_tag, parent_version_id, change_note, config_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ("v1", "scout-b1", 1, "v1", None, "init", "{}", now),
        )
        for run_id in ("run-yt-001", "run-yt-002"):
            conn.execute(
                """
                INSERT INTO runs (
                    run_id, scout_id, version_id, version_tag, source_id, connector, access_mode,
                    ingest_channel, data_class, status, trigger_kind, owner_id, window_mode,
                    input_sha256, evaluated_at, evaluated_at_mode, observed_at,
                    auth_check_json, evidence_keys_json, summary_json, items_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, "scout-b1", "v1", "v1", "src-yt-test", cfg_mod.YOUTUBE_PUBLIC_CONNECTOR,
                 "youtube_data_api", "manual", "operational", "succeeded", "manual", "operator", "latest", "sha-test",
                 now, "manual", now,
                 json.dumps({"allowed": True, "purpose": "creator_public_discovery"}), "[]",
                 json.dumps({"path_type": "youtube_discovery", "snapshot_id": "snap-001", "queried_at": now,
                             "expires_at": expires_at}),
                 json.dumps([item]), now),
            )
    demands = demand_mod.PathBDemandStore(db_path)
    for did, vid, title, status in (
        ("dem-verify000001", VIDEOS[0], "围栏求购", "verify"),
        ("dem-archived0001", VIDEOS[0], "会员图纸", "archived"),
        ("dem-other0000001", VIDEOS[1], "另一视频需求", "verify"),
    ):
        demands.insert({
            "demand_id": did, "dedupe_key": f"dk-{did}", "scout_id": "scout-b1", "run_id": "run-yt-001",
            "item_key": ITEM_KEY, "video_id": vid, "video_url": f"https://www.youtube.com/watch?v={vid}",
            "creator_key": ITEM_KEY, "creator_handle": "Fixture", "video_title": f"Title {vid}", "title": title,
            "need_text": "x", "existing_supply": "", "our_value": "", "payer": "待核实", "deliverable": "",
            "signal_type": "purchase_request", "signal_count": 1, "signal_observed_at": "2026-12-03",
            "data_class": "operational", "status": status, "reason": "fixture",
            "source_json": json.dumps({"snapshot_id": "snap-001", "expires_at": expires_at}),
            "decision_log_json": "[]", "created_at": now, "updated_at": now, "created_by": "operator",
        })
    key_file = tmp_path / "yt_api_key.txt"
    key_file.write_text("SECRET_TEST_API_KEY_99999\n", encoding="utf-8")
    comment_svc = comments.PathBCommentService(
        wb, key_file=str(key_file), opener=_opener(fail),
    )
    # 让已归档需求上「已经有」一条引用：c-archived 已读并挂入 dem-archived0001
    comment_svc.fetch_top_level_page("run-yt-001", ITEM_KEY, VIDEOS[0], now="2026-12-06T09:00:00Z")
    comment_svc.cite_comment("run-yt-001", ITEM_KEY, VIDEOS[0], "c-archived", "dem-archived0001", now=now)
    svc = analysis.PathBAnalysisService(wb, comment_svc=comment_svc)
    return types.SimpleNamespace(wb=wb, db_path=db_path, key_file=key_file, comment_svc=comment_svc, svc=svc,
                                 run_id="run-yt-001")


def _patch_stubs():
    intent, screen = _stub_intent(), _stub_screen()
    return [mock.patch.object(analysis, "intent_module", staticmethod(lambda: intent)),
            mock.patch.object(analysis, "screen_module", staticmethod(lambda: screen))]


def _form(run_id="run-yt-001", videos=VIDEOS[:2], pages="1"):
    return {"run_id": run_id, "pages": pages,
            "video": [analysis.encode_target(ITEM_KEY, v) for v in videos]}


class _PatchedCase(unittest.TestCase):
    def setUp(self):
        self.patches = _patch_stubs()
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fx = _setup(Path(self._tmp.name))


# ---------------------------------------------------------------- 批量：去重、并发、中断、部分失败


class TestBatch(_PatchedCase):
    def test_submit_reads_budget_pages_and_creates_one_candidate_set(self):
        fx = self.fx
        batch, created, busy = fx.svc.submit(_form(pages="1"), now="2026-12-06T10:00:00Z")
        self.assertEqual((created, busy, batch["status"]), (True, False, analysis.BATCH_DONE))
        # 预算 1 页 × 2 个视频 = 最多 2 次请求；密钥只走请求头
        self.assertEqual(len(fx.comment_svc.opener.calls), 2)
        self.assertTrue(all("SECRET_TEST_API_KEY" not in c["url"] for c in fx.comment_svc.opener.calls))
        rows = fx.svc.store.list_analyses(run_id=fx.run_id)
        # A：c-buy、c-creator(上下文含 buy)、c-reply、c-archived(归档引用)；B：c-b1。c-chat / c-b2 是 other，不入库
        self.assertEqual(sorted(r["comment_id"] for r in rows), ["c-archived", "c-b1", "c-buy", "c-creator", "c-reply"])
        self.assertEqual(sum(1 for r in rows if r["status"] == analysis.STATUS_ARCHIVED_CITED), 1)
        self.assertEqual(batch["summary"]["hits"], 4)
        self.assertEqual([v["status"] for v in batch["videos"]], ["done", "done"])

    def test_resubmit_same_selection_is_idempotent_and_prefers_cached_data(self):
        fx = self.fx
        first, created, _ = fx.svc.submit(_form(pages="1"))
        self.assertTrue(created)
        before = len(fx.comment_svc.opener.calls)
        second, created, busy = fx.svc.submit(_form(pages="1"))
        self.assertEqual((created, busy, second["batch_id"]), (False, False, first["batch_id"]))
        # 已读页数达到预算：零请求，候选仍是同一批
        self.assertEqual(len(fx.comment_svc.opener.calls), before)
        self.assertEqual(second["summary"]["requests"], 0)
        self.assertEqual(len(fx.svc.store.list_analyses(run_id=fx.run_id)), 5)
        self.assertEqual(len(fx.svc.store.list_batches(run_id=fx.run_id)), 1)

    def test_larger_budget_continues_from_stored_cursor(self):
        fx = self.fx
        fx.svc.submit(_form(videos=VIDEOS[:1], pages="1"))
        fx.svc.submit(_form(videos=VIDEOS[:1], pages="2"))
        tokens = [urllib.parse.parse_qs(urllib.parse.urlsplit(c["url"]).query).get("pageToken", [""])[0]
                  for c in fx.comment_svc.opener.calls]
        self.assertEqual(tokens, ["", f"tok-{VIDEOS[0]}-2"])
        self.assertIn("c-p2", [r["comment_id"] for r in fx.svc.store.list_analyses(run_id=fx.run_id)])

    def test_concurrent_duplicate_submissions_produce_one_batch(self):
        fx = self.fx
        results, threads = [], []
        barrier = threading.Barrier(4)

        def worker():
            barrier.wait()
            results.append(fx.svc.submit(_form(pages="1")))

        for _ in range(4):
            t = threading.Thread(target=worker)
            t.start()
            threads.append(t)
        for t in threads:
            t.join()
        self.assertEqual(len({r[0]["batch_id"] for r in results}), 1)
        self.assertEqual(sum(1 for r in results if r[1]), 1)          # 只新建一条批次
        self.assertLessEqual(len(fx.comment_svc.opener.calls), 2)     # 没有重复请求接口
        self.assertEqual(len(fx.svc.store.list_analyses(run_id=fx.run_id)), 5)

    def test_interrupted_processing_resumes_without_duplicates_or_extra_requests(self):
        fx = self.fx
        seen = []

        def fault(batch_id, video_id):
            seen.append(video_id)
            raise RuntimeError("模拟处理中断")

        with self.assertRaises(RuntimeError):
            fx.svc.submit(_form(pages="1"), fault=fault)
        batch = fx.svc.store.get_batch(seen and fx.svc.store.list_batches(run_id=fx.run_id)[0]["batch_id"])
        self.assertEqual(batch["status"], analysis.BATCH_INTERRUPTED)
        after_fault = len(fx.comment_svc.opener.calls)
        batch = fx.svc.retry(batch["batch_id"])
        self.assertEqual(batch["status"], analysis.BATCH_DONE)
        self.assertEqual(len(fx.comment_svc.opener.calls), 2)         # 已读的视频不重复请求
        self.assertGreaterEqual(len(fx.comment_svc.opener.calls), after_fault)
        self.assertEqual(len(fx.svc.store.list_analyses(run_id=fx.run_id)), 5)
        self.assertEqual(len(fx.svc.store.list_batches(run_id=fx.run_id)), 1)

    def test_partial_failure_then_retry_only_reruns_failed_video(self):
        with tempfile.TemporaryDirectory() as td:
            fx = _setup(Path(td), fail={(VIDEOS[1], ""): (500, "backendError")})
            batch, _, _ = fx.svc.submit(_form(pages="1"))
            self.assertEqual(batch["status"], analysis.BATCH_PARTIAL)
            states = {v["video_id"]: v for v in batch["videos"]}
            self.assertEqual(states[VIDEOS[0]]["status"], analysis.VIDEO_DONE)
            self.assertEqual((states[VIDEOS[1]]["status"], states[VIDEOS[1]]["error_kind"]),
                             (analysis.VIDEO_FAILED, "http_error"))
            before = len(fx.svc.store.list_analyses(run_id=fx.run_id))
            calls = len(fx.comment_svc.opener.calls)
            batch = fx.svc.retry(batch["batch_id"])
            self.assertEqual(batch["videos"][1]["status"], analysis.VIDEO_FAILED)   # 接口仍报错
            self.assertEqual(len(fx.comment_svc.opener.calls), calls + 1)           # 只重试失败的视频
            self.assertEqual(len(fx.svc.store.list_analyses(run_id=fx.run_id)), before)

    def test_closed_comments_are_not_requested_again_on_retry(self):
        with tempfile.TemporaryDirectory() as td:
            fx = _setup(Path(td), fail={(VIDEOS[1], ""): (403, "commentsDisabled")})
            batch, _, _ = fx.svc.submit(_form(pages="1"))
            self.assertEqual(batch["videos"][1]["error_kind"], "comments_disabled")
            calls = len(fx.comment_svc.opener.calls)
            fx.svc.retry(batch["batch_id"])
            self.assertEqual(len(fx.comment_svc.opener.calls), calls)

    def test_quota_exhaustion_stops_remaining_videos(self):
        with tempfile.TemporaryDirectory() as td:
            fx = _setup(Path(td), fail={(VIDEOS[1], ""): (403, "quotaExceeded")})
            batch, _, _ = fx.svc.submit(_form(videos=VIDEOS))
            states = {v["video_id"]: v for v in batch["videos"]}
            self.assertEqual(states[VIDEOS[0]]["status"], analysis.VIDEO_DONE)
            self.assertEqual(states[VIDEOS[1]]["error_kind"], "quota_exceeded")
            self.assertEqual(states[VIDEOS[2]]["status"], analysis.VIDEO_SKIPPED)
            self.assertEqual(len(fx.comment_svc.opener.calls), 2)
            self.assertEqual(batch["status"], analysis.BATCH_PARTIAL)

    def test_selection_limits_and_validation(self):
        fx = self.fx
        with self.assertRaises(analysis.AnalysisError):
            fx.svc.submit({**_form(), "video": []})
        with self.assertRaises(analysis.AnalysisError):
            fx.svc.submit(_form(pages="9"))
        with self.assertRaises(analysis.AnalysisError):
            fx.svc.submit({**_form(), "video": [analysis.encode_target(ITEM_KEY, "vidNOTAHIT000")]})
        with self.assertRaises(analysis.AnalysisError):
            fx.svc.submit({**_form(), "video": [analysis.encode_target("yt:UCother0000000", VIDEOS[0])]})
        self.assertEqual(len(fx.comment_svc.opener.calls), 1)  # 只有夹具预读的那一次

    def test_missing_analysis_modules_record_not_ready_without_candidates(self):
        with tempfile.TemporaryDirectory() as td:
            fx = _setup(Path(td))
            with mock.patch.object(analysis, "intent_module", staticmethod(lambda: None)):
                batch, _, _ = fx.svc.submit(_form(videos=VIDEOS[:1]))
            self.assertEqual(batch["videos"][0]["status"], analysis.VIDEO_FAILED)
            self.assertIn("未就绪", batch["videos"][0]["error_message"])
            self.assertEqual(fx.svc.store.list_analyses(run_id=fx.run_id), [])


# ---------------------------------------------------------------- 运行内可见、跨运行隔离、归档引用


class TestIsolationAndArchived(_PatchedCase):
    def test_same_video_in_another_run_is_a_separate_candidate_and_not_visible(self):
        fx = self.fx
        a_rows = fx.svc.store.list_analyses(run_id=fx.run_id)
        fx.svc.submit(_form(run_id="run-yt-002", videos=VIDEOS[:1], pages="1"))
        b_rows = fx.svc.store.list_analyses(run_id="run-yt-002")
        self.assertTrue(b_rows)
        self.assertTrue({r["analysis_id"] for r in a_rows}.isdisjoint({r["analysis_id"] for r in b_rows}))
        self.assertEqual({r["run_id"] for r in b_rows}, {"run-yt-002"})
        self.assertEqual(len(fx.svc.store.list_analyses(run_id=fx.run_id)), len(a_rows))  # A 的队列不变
        # B 运行的候选不能关联到 A 运行的需求：跨运行关联会混用来源
        b = next(r for r in b_rows if r["comment_id"] == "c-buy")
        with self.assertRaises(analysis.AnalysisError) as ctx:
            fx.svc.link(b["analysis_id"], "dem-verify000001")
        self.assertEqual(ctx.exception.kind, "demand_mismatch")

    def test_comment_already_cited_on_archived_demand_is_not_reopened(self):
        fx = self.fx
        fx.svc.submit(_form(videos=VIDEOS[:1]))
        row = fx.svc.store.find_analysis(analysis.KIND_YOUTUBE, fx.run_id, VIDEOS[0], "c-archived")
        self.assertEqual(row["status"], analysis.STATUS_ARCHIVED_CITED)
        self.assertEqual(row["demand_id"], "dem-archived0001")
        self.assertTrue(row["citation_id"])
        self.assertNotIn(row["analysis_id"], [a["analysis_id"] for a in fx.svc.list_visible(run_id=fx.run_id)])
        self.assertIn(row["analysis_id"], [a["analysis_id"] for a in fx.svc.list_visible(run_id=fx.run_id, include_archived=True)])
        citations_before = len(fx.comment_svc.store.list_citations(video_id=VIDEOS[0]))
        for call in (lambda: fx.svc.link(row["analysis_id"], "dem-verify000001"),
                     lambda: fx.svc.rescreen(row["analysis_id"], {"payer": "运营"})):
            with self.assertRaises(analysis.AnalysisError) as ctx:
                call()
            self.assertEqual(ctx.exception.kind, "archived")
        self.assertEqual(len(fx.comment_svc.store.list_citations(video_id=VIDEOS[0])), citations_before)
        self.assertEqual(fx.svc.demands.get("dem-archived0001")["status"], demand_mod.STATUS_ARCHIVED)

    def test_link_writes_one_citation_and_never_touches_demand_state(self):
        fx = self.fx
        fx.svc.submit(_form(videos=VIDEOS[:1]))
        row = fx.svc.store.find_analysis(analysis.KIND_YOUTUBE, fx.run_id, VIDEOS[0], "c-buy")
        self.assertEqual([d["demand_id"] for d in fx.svc.linkable_demands(row)], ["dem-verify000001"])
        saved, created = fx.svc.link(row["analysis_id"], "dem-verify000001", note="求购围栏")
        self.assertEqual((saved["status"], created), (analysis.STATUS_LINKED, True))
        again, created = fx.svc.link(row["analysis_id"], "dem-verify000001")
        self.assertEqual((again["citation_id"], created), (saved["citation_id"], False))
        citations = fx.comment_svc.store.list_citations(video_id=VIDEOS[0], demand_id="dem-verify000001")
        self.assertEqual(len(citations), 1)
        demand = fx.svc.demands.get("dem-verify000001")
        self.assertEqual((demand["status"], demand["task_id"]), (demand_mod.STATUS_VERIFY, None))

    def test_archived_demand_is_refused_for_linking(self):
        fx = self.fx
        fx.svc.submit(_form(videos=VIDEOS[:1]))
        row = fx.svc.store.find_analysis(analysis.KIND_YOUTUBE, fx.run_id, VIDEOS[0], "c-buy")
        with self.assertRaises(analysis.AnalysisError) as ctx:
            fx.svc.link(row["analysis_id"], "dem-archived0001")
        self.assertEqual(ctx.exception.kind, "archived")


# ---------------------------------------------------------------- 补证重算、授权、回放、到期


class TestRescreenAndBoundaries(_PatchedCase):
    def _row(self, comment_id="c-buy"):
        self.fx.svc.submit(_form(videos=VIDEOS[:1]))
        return self.fx.svc.store.find_analysis(analysis.KIND_YOUTUBE, self.fx.run_id, VIDEOS[0], comment_id)

    def test_rescreen_records_every_decision(self):
        fx = self.fx
        row = self._row()
        self.assertEqual(row["decision"], "hold")
        saved = fx.svc.rescreen(row["analysis_id"], {"payer": "评论者本人", "deliverable": "围栏一套"}, now="2026-12-06T11:00:00Z")
        self.assertEqual((saved["decision"], len(saved["supplements"])), ("hold", 1))
        saved = fx.svc.rescreen(row["analysis_id"], {"revenue": "50 美元，评论者自述"}, now="2026-12-06T12:00:00Z")
        self.assertEqual((saved["decision"], len(saved["supplements"])), ("review", 2))
        self.assertEqual([h["decision"] for h in saved["supplements"]], ["hold", "review"])
        self.assertEqual([h["at"] for h in saved["supplements"]], ["2026-12-06T11:00:00Z", "2026-12-06T12:00:00Z"])
        self.assertEqual(saved["intent"]["kind"], "buy")  # 补证不改写识别结论
        with self.assertRaises(analysis.AnalysisError):
            fx.svc.rescreen(row["analysis_id"], {"supply_kind": "nonsense"})

    def test_reanalysis_keeps_manual_supplements(self):
        fx = self.fx
        row = self._row()
        fx.svc.rescreen(row["analysis_id"], {"authorization": "forbidden"})
        fx.svc.submit(_form(videos=VIDEOS[:1], pages="1"))
        row = fx.svc.store.get_analysis(row["analysis_id"])
        self.assertEqual((row["decision"], len(row["supplements"])), ("exclude", 1))

    def test_revoked_authorization_withholds_text_and_blocks_submit(self):
        fx = self.fx
        row = self._row()
        self.assertIn("<script>", fx.svc.store.get_analysis(row["analysis_id"])["text"])
        fx.wb.update_source("src-yt-test", usage_policy="forbidden")
        shown = fx.svc.for_display(fx.svc.store.get_analysis(row["analysis_id"]))
        self.assertEqual((shown["text"], shown["signal"]["text"]), ("", ""))
        self.assertTrue(shown["withheld"])
        self.assertEqual(shown["decision"], "hold")
        with self.assertRaises(analysis.AnalysisError) as ctx:
            fx.svc.submit(_form(videos=VIDEOS[:2]))
        self.assertEqual(ctx.exception.kind, "unauthorized")

    def test_replay_mode_hides_operational_candidates_and_refuses_writes(self):
        fx = self.fx
        row = self._row()
        wb2 = wb_mod.WorkbenchStore(fx.db_path, PROJECT_DIR, replay_only=True, claim_writer=False)
        svc2 = analysis.PathBAnalysisService(wb2)
        self.assertEqual(svc2.list_visible(), [])
        with self.assertRaises(analysis.AnalysisError):
            svc2._get_checked(row["analysis_id"])
        with self.assertRaises(analysis.AnalysisError) as ctx:
            svc2.submit(_form(videos=VIDEOS[:2]))
        self.assertEqual(ctx.exception.kind, "replay_blocked")

    def test_expired_snapshot_purges_stored_api_text(self):
        with tempfile.TemporaryDirectory() as td:
            fx = _setup(Path(td))
            fx.svc.submit(_form(videos=VIDEOS[:1]))
            ids = [r["analysis_id"] for r in fx.svc.store.list_analyses(run_id=fx.run_id)]
            self._set_expiry(fx, "2026-12-06T09:30:00Z")
            self.assertEqual(fx.svc.purge_expired(now="2026-12-06T10:00:00Z")["purged_analyses"], len(ids))
            rows = fx.svc.store.list_analyses(run_id=fx.run_id)
            self.assertTrue(all(r["text"] == "" and r["author_display"] == "" and r["purged_at"] for r in rows))
            self.assertTrue(all(r["signal"]["text"] == "" for r in rows))
            self.assertTrue(rows[0]["decision"])  # 判定、标识与补证保留

    @staticmethod
    def _set_expiry(fx, expires_at):
        with contextlib.closing(sqlite3.connect(str(fx.db_path))) as conn, conn:
            conn.execute("UPDATE runs SET summary_json = ?", (json.dumps({
                "path_type": "youtube_discovery", "snapshot_id": "snap-001", "expires_at": expires_at}),))

    def test_expired_snapshot_cannot_submit(self):
        with tempfile.TemporaryDirectory() as td:
            fx = _setup(Path(td))
            self._set_expiry(fx, "2026-12-06T09:30:00Z")
            with self.assertRaises(analysis.AnalysisError) as ctx:
                fx.svc.submit(_form(videos=VIDEOS[:2]), now="2026-12-06T10:00:00Z")
            self.assertEqual(ctx.exception.kind, "expired")
            self.assertEqual(fx.svc.store.list_batches(), [])


# ---------------------------------------------------------------- 真实 value_screen 集成


class TestWithValueScreen(unittest.TestCase):
    def setUp(self):
        if analysis.screen_module() is None:
            self.skipTest("value_screen 模块未就绪")
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        p = mock.patch.object(analysis, "intent_module", staticmethod(lambda: _stub_intent()))
        p.start()
        self.addCleanup(p.stop)
        self.fx = _setup(Path(self._tmp.name))

    def test_supplement_enums_match_value_screen(self):
        real = analysis.screen_module()
        for key, allowed in analysis.SCREEN_ENUMS.items():
            with self.subTest(key=key):
                self.assertEqual(tuple(a[0] for a in {k: v for k, _, v in analysis.SUPPLEMENT_CHOICES}[key]), allowed)
                self.assertEqual(set(allowed), set(getattr(real, {
                    "supply_kind": "SUPPLY_KINDS", "membership_subject": "MEMBERSHIP_SUBJECTS",
                    "authorization": "AUTHORIZATIONS", "requester_kind": "REQUESTER_KINDS",
                }[key])))

    def test_membership_plans_excluded_only_with_product_subject_and_no_commission(self):
        fx = self.fx
        fx.svc.submit(_form(videos=VIDEOS[:1]))
        row = fx.svc.store.find_analysis(analysis.KIND_YOUTUBE, fx.run_id, VIDEOS[0], "c-buy")
        hold = fx.svc.rescreen(row["analysis_id"], {"supply_kind": "membership"})
        self.assertEqual(hold["decision"], "hold")
        excluded = fx.svc.rescreen(row["analysis_id"], {"supply_kind": "membership", "membership_subject": "product"})
        self.assertEqual(excluded["decision"], "exclude")
        commissioned = fx.svc.rescreen(row["analysis_id"], {
            "supply_kind": "membership", "membership_subject": "product", "our_commission": "1",
            "requester_kind": "audience", "authorization": "allowed", "payer": "评论者",
            "deliverable": "图纸", "revenue": "10 美元",
        })
        self.assertEqual(commissioned["decision"], "review")
        self.assertEqual(len(commissioned["supplements"]), 3)
        other = fx.svc.store.find_analysis(analysis.KIND_YOUTUBE, fx.run_id, VIDEOS[0], "c-reply")
        unrelated = fx.svc.rescreen(other["analysis_id"], {"supply_kind": "membership", "membership_subject": "other"})
        self.assertEqual(unrelated["decision"], "hold")  # 会员资料与该产品无关：不排除，待补证


class TestWithRealModules(unittest.TestCase):
    """直接对接真实的 intent 与 value_screen：验证接口约定与「机器不填付款方」的缺省结果。"""

    def setUp(self):
        if analysis.intent_module() is None or analysis.screen_module() is None:
            self.skipTest("intent 或 value_screen 模块未就绪")
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fx = _setup(Path(self._tmp.name))

    def test_real_classifier_and_screen_end_to_end(self):
        fx = self.fx
        batch, _, _ = fx.svc.submit(_form(videos=VIDEOS[:2], pages="2"))
        rows = {r["comment_id"]: r for r in fx.svc.store.list_analyses(run_id=fx.run_id)}
        self.assertEqual(batch["summary"]["errors"], 0, batch["videos"][0]["error_message"])
        self.assertEqual(rows["c-b1"]["intent"]["kind"], "quote")
        self.assertIn("c-p2", rows)                                   # 第 2 页按预算读到
        for row in rows.values():
            self.assertEqual(sorted(row["intent"]), ["confidence", "evidence", "kind", "reason", "version"])
            self.assertTrue(0.0 <= row["intent"]["confidence"] <= 1.0)
            self.assertNotEqual(row["intent"]["kind"], "other")
            if row["status"] != analysis.STATUS_ARCHIVED_CITED:
                # 机器不填付款方、可交付物、收益依据与授权：缺省只能是待补证
                self.assertEqual(row["decision"], "hold", row["comment_id"])
                self.assertIn("付款方", row["screen"]["gaps"])


# ---------------------------------------------------------------- 论坛分析卡


class TestForum(unittest.TestCase):
    def setUp(self):
        self.patches = _patch_stubs()
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        for name in ("forum-synthetic", "forum-synthetic-electronics", "forum-synthetic-engineering"):
            shutil.copytree(PROJECT_DIR / "fixtures" / name, root / "fixtures" / name)
        fw.register()
        self.wb = wb_mod.WorkbenchStore(root / "data" / "workbench.sqlite", root)
        fw.ensure_sources(self.wb)
        scout = self.wb.create_scout(
            name="论坛", path_type="forum",
            config={"source": {"source_id": "forum-synthetic-replay",
                               "forum_keywords": "custom, manufacturer"}},
        )
        self.wb.set_scout_status(scout["scout_id"], "enabled")
        self.run = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual(self.run["status"], "succeeded", self.run["error_message"])
        self.svc = analysis.PathBAnalysisService(self.wb)

    def test_forum_entry_uses_same_card_and_saves_only_after_supplement(self):
        item_key = "synthetic:7001"
        view = self.svc.analyze_forum(self.run["run_id"], item_key)
        self.assertFalse(view["module_missing"])
        self.assertEqual(view["data_class"], "simulated")
        self.assertIsNone(view["stored"])
        self.assertEqual(self.svc.store.get_analysis(view["analysis_id"]), None)   # 查看不写库
        saved = self.svc.rescreen_forum(self.run["run_id"], item_key, {"payer": "发帖人", "deliverable": "定制件", "revenue": "20 件订单意向"})
        self.assertEqual(saved["source_kind"], analysis.KIND_FORUM)
        self.assertEqual(saved["decision"], "review")
        self.assertIn(saved["analysis_id"], [a["analysis_id"] for a in self.svc.list_visible()])
        view = self.svc.analyze_forum(self.run["run_id"], item_key)
        self.assertEqual((view["screen"]["decision"], len(view["history"])), ("review", 1))
        with self.assertRaises(analysis.AnalysisError):
            self.svc.link(saved["analysis_id"], "dem-x")

    def test_forum_rescreen_stores_same_decision_as_card(self):
        """补证齐备但不选提出方：落库判定须与页面重算一致（队列与卡片不能一个是待补证一个是优先复核）。

        本类其余用例用的是桩模块；这条必须用真实 value_screen，桩不会因为缺识别类别而判待补证。
        """
        for p in self.patches:
            p.stop()
        self.assertIsNone(self.svc.store.get_analysis(analysis.analysis_id_for(analysis.KIND_FORUM, self.run["run_id"], "", "synthetic:7004")))
        for item_key in ("synthetic:7001", "synthetic:7004"):
            with self.subTest(item_key=item_key):
                saved = self.svc.rescreen_forum(
                    self.run["run_id"], item_key,
                    {"payer": "发帖人", "deliverable": "定制件", "revenue": "20 件", "authorization": "allowed", "supply_kind": "gap"})
                view = self.svc.analyze_forum(self.run["run_id"], item_key)
                row = self.svc.store.get_analysis(saved["analysis_id"])
                self.assertEqual(row["decision"], view["screen"]["decision"])
                queue = [a for a in self.svc.list_visible() if a["analysis_id"] == saved["analysis_id"]]
                self.assertEqual([a["decision"] for a in queue], [view["screen"]["decision"]])

    def test_forum_card_pages_over_http(self):
        ui.register()
        pathb_comments_ui.register()
        store = webstore_mod.Store(PROJECT_DIR / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web_mod.App(store, workbench=self.wb)
        run_id = self.run["run_id"]
        status, _, body = app.get(f"/runs/{run_id}", HOST)
        self.assertEqual(status, 200)
        self.assertIn('id="analysis-forum-block"', body.decode())
        url = f"/analysis/forum?run_id={run_id}&item_key=synthetic%3A7001"
        status, _, body = app.get(url, HOST)
        page = body.decode()
        self.assertEqual(status, 200, page[-300:])
        self.assertIn('class="value-card"', page)
        self.assertIn("查看原帖", page)
        self.assertIn('action="/analysis/forum/rescreen"', page)
        payload = urllib.parse.urlencode({"run_id": run_id, "item_key": "synthetic:7001", "payer": "发帖人",
                                          "deliverable": "定制件", "revenue": "10 件"}).encode()
        status, _, body = app.post("/analysis/forum/rescreen", HOST, payload, POST_HEADERS)
        self.assertEqual(status, 303)
        status, _, body = app.get(url, HOST)
        self.assertIn('data-decision="review"', body.decode())
        status, _, body = app.get(f"/analysis?run_id={run_id}", HOST)
        self.assertEqual(body.decode().count('data-analysis-row='), 1)

    def test_forum_entry_rejects_other_connectors_and_unknown_items(self):
        with self.assertRaises(analysis.AnalysisError):
            self.svc.analyze_forum(self.run["run_id"], "synthetic:9999")
        self.fx = _setup(Path(self._tmp.name) / "yt")
        with self.assertRaises(analysis.AnalysisError):
            self.svc.analyze_forum(self.fx.run_id, ITEM_KEY)


# ---------------------------------------------------------------- 正常 Web 入口


class TestWebEntry(_PatchedCase):
    def _app(self):
        ui.register()
        pathb_comments_ui.register()
        store = webstore_mod.Store(PROJECT_DIR / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web_mod.App(store, workbench=self.fx.wb)
        app.youtube_api_key_file = str(self.fx.key_file)
        app.pathb_comments = self.fx.comment_svc
        app.pathb_analysis = self.fx.svc
        return app

    def _post(self, app, path, form):
        body = urllib.parse.urlencode(form, doseq=True).encode("utf-8")
        return app.post(path, HOST, body, POST_HEADERS)

    def test_run_page_queue_batch_and_candidate_pages_over_http(self):
        app = self._app()
        status, _, body = app.get(f"/runs/{self.fx.run_id}", HOST)
        html = body.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn('id="analysis-batch-form"', html)
        self.assertEqual(html.count('name="video"'), 3)
        self.assertIn("一次最多选择", html)
        self.assertNotIn("SECRET_TEST_API_KEY", html)

        status, _, body = self._post(app, "/analysis/batches", _form(pages="1"))
        self.assertEqual(status, 303)
        location = body.decode("utf-8")
        self.assertTrue(location.startswith("/analysis/batches/bat-"), location)

        status, _, body = app.get(location, HOST)
        self.assertEqual(status, 200)
        page = body.decode("utf-8")
        self.assertIn('id="analysis-batch-progress"', page)
        self.assertIn("2 个视频", page)
        self.assertIn("请求上限 / 实际", page)
        self.assertNotIn("<script>alert(1)</script>", page)

        status, _, body = app.get("/analysis?run_id=run-yt-001", HOST)
        self.assertEqual(status, 200)
        queue = body.decode("utf-8")
        self.assertIn('data-analysis-row="ana-', queue)
        self.assertNotIn("<script>alert(1)</script>", queue)
        self.assertNotIn("javascript:", queue)
        self.assertIn("&lt;script&gt;", queue)
        self.assertNotIn(archived_id := self.fx.svc.store.find_analysis(
            analysis.KIND_YOUTUBE, self.fx.run_id, VIDEOS[0], "c-archived")["analysis_id"], queue)

        row = self.fx.svc.store.find_analysis(analysis.KIND_YOUTUBE, self.fx.run_id, VIDEOS[0], "c-buy")
        status, _, body = app.get(f"/analysis/candidates/{row['analysis_id']}", HOST)
        self.assertEqual(status, 200)
        detail = body.decode("utf-8")
        self.assertIn('data-decision="hold"', detail)
        self.assertIn("查看原帖", detail)
        self.assertNotIn("<script>alert(1)</script>", detail)
        self.assertIn("转入已有单条需求并关联引用", detail)
        self.assertNotIn('action="/demands/', detail)  # 没有归档 / 恢复 / 确认入口

        status, _, body = self._post(app, f"/analysis/candidates/{row['analysis_id']}/link",
                                     {"demand_id": "dem-archived0001"})
        self.assertEqual(status, 303)
        self.assertIn("err=", body.decode("utf-8"))
        status, _, body = self._post(app, f"/analysis/candidates/{row['analysis_id']}/link",
                                     {"demand_id": "dem-verify000001", "note": "x"})
        self.assertIn("msg=", body.decode("utf-8"))
        status, _, body = self._post(app, f"/analysis/candidates/{row['analysis_id']}/rescreen",
                                     {"payer": "p", "deliverable": "d", "revenue": "r"})
        self.assertEqual(status, 303)
        status, _, body = app.get(f"/analysis/candidates/{row['analysis_id']}", HOST)
        self.assertIn('data-decision="review"', body.decode("utf-8"))
        # 补证到「优先复核」后进入既有新建需求页（带预填）；需求确认建立后回到候选页，再确认挂引用
        href = f"/demands/new?run_id={self.fx.run_id}&item_key={urllib.parse.quote(ITEM_KEY, safe='')}" \
            f"&video_id={VIDEOS[0]}&analysis_id={row['analysis_id']}"
        status, _, body = app.get(href, HOST)
        new_page = body.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn(f'name="analysis_id" value="{row["analysis_id"]}"', new_page)
        self.assertIn('value="d"', new_page)                 # 交付物来自人工补证（本用例补的是 d）
        self.assertIn("来自批量分析候选", new_page)
        citations = len(self.fx.comment_svc.store.list_citations(video_id=VIDEOS[0]))
        new_form = {"run_id": self.fx.run_id, "item_key": ITEM_KEY, "video_id": VIDEOS[0],
                    "analysis_id": row["analysis_id"], "title": "批量候选新建", "need_text": "求购围栏",
                    "existing_supply": "x", "our_value": "y", "payer": "评论者", "deliverable": "围栏一套",
                    "reason": "z", "signal_type": "purchase_request", "signal_count": "1",
                    "signal_observed_at": "2026-12-01", "simulated": "1"}
        status, _, body = self._post(app, "/demands", new_form)
        self.assertEqual(status, 303)
        self.assertEqual(len(self.fx.comment_svc.store.list_citations(video_id=VIDEOS[0])), citations)  # 不自动挂引用
        new_demand = self.fx.svc.demands.find_by_dedupe(
            demand_mod.dedupe_key("scout-b1", ITEM_KEY, VIDEOS[0], "批量候选新建", "simulated"))
        self.assertIsNotNone(new_demand)
        status, _, body = self._post(app, f"/analysis/candidates/{row['analysis_id']}/link",
                                     {"demand_id": new_demand["demand_id"]})
        self.assertEqual(status, 303)
        # 数据性质不同（模拟需求 × 真实候选）：拒绝挂引用
        self.assertIn("err=", body.decode("utf-8"))
        self.assertIn("数据性质不同", urllib.parse.unquote(body.decode("utf-8")))
        self.assertEqual(len(self.fx.comment_svc.store.list_citations(video_id=VIDEOS[0])), citations)

        archived = self.fx.svc.store.find_analysis(analysis.KIND_YOUTUBE, self.fx.run_id, VIDEOS[0], "c-archived")
        status, _, body = app.get(f"/analysis/candidates/{archived['analysis_id']}", HOST)
        page = body.decode("utf-8")
        self.assertIn("已有归档引用，不再新建", page)
        self.assertNotIn("/rescreen", page)
        status, _, body = self._post(app, f"/analysis/candidates/{archived['analysis_id']}/rescreen", {"payer": "p"})
        self.assertEqual(status, 303)
        self.assertIn("err=", body.decode("utf-8"))

    def test_cross_site_post_is_refused(self):
        app = self._app()
        body = urllib.parse.urlencode(_form(), doseq=True).encode("utf-8")
        status, _, _ = app.post("/analysis/batches", HOST, body, {**POST_HEADERS, "Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(self.fx.svc.store.list_batches(), [])

    def test_without_workbench_nothing_mounts(self):
        store = webstore_mod.Store(PROJECT_DIR / "fixtures" / "web-demo", "replay")
        store.startup()
        with self.assertRaises(web_mod.NotFound):
            web_mod.App(store, workbench=None).get("/analysis", HOST)
