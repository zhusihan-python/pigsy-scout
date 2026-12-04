"""路径 B P1 · YouTube 评论取证专项测试（unittest，合成夹具）。"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import urllib.error
import urllib.parse

from pigsy_scout import config as cfg_mod
from pigsy_scout import pathb_comments as comments
from pigsy_scout import pathb_comments_ui as comments_ui
from pigsy_scout import pathb_demand as demand_mod
from pigsy_scout import web as web_mod
from pigsy_scout import webstore as webstore_mod
from pigsy_scout import workbench as wb_mod


class _FakeResponse:
    def __init__(self, payload: dict, status: int = 200):
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self):
        return self._body

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeOpener:
    def __init__(self, handler):
        self.handler = handler
        self.calls: list[dict] = []

    def open(self, req, timeout=20.0):
        self.calls.append({
            "url": req.full_url,
            "headers": dict(req.header_items()),
            "timeout": timeout,
        })
        return self.handler(req)


def _setup_workbench(tmp_path: Path, *, expires_at="2099-01-01T00:00:00Z", replay_only=False, auth_status="allowed"):
    db_path = tmp_path / "workbench.sqlite"
    project_dir = Path(__file__).resolve().parent.parent
    wb = wb_mod.WorkbenchStore(db_path, project_dir, replay_only=replay_only)
    source_id = "src-yt-test"
    wb.create_source(
        source_id=source_id,
        name="YouTube 公开只读测试源",
        connector=cfg_mod.YOUTUBE_PUBLIC_CONNECTOR,
        access_mode="youtube_data_api",
        description="test",
        data_scope="public",
        auth_subject="YouTube Data API v3",
        allowed_purposes=["creator_public_discovery"],
        usage_policy=auth_status,
        auth_note="YouTube Data API v3 public read-only",
        rate_limit_per_hour=60,
        endpoint_or_path="https://www.googleapis.com/youtube/v3",
    )
    run_id = "run-yt-001"
    item_key = "yt:UCcreator123456"
    video_id = "vidABC12345"
    item = {
        "item_key": item_key,
        "creator_key": item_key,
        "channel_id": "UCcreator123456",
        "display_name": "Worst Workshop",
        "matched_videos": [
            {
                "video_id": video_id,
                "title": "DIY Table Saw Plans",
                "published_at": "2026-11-01T10:00:00Z",
                "url": f"https://www.youtube.com/watch?v={video_id}",
            },
            {
                "video_id": "vidOTHER999",
                "title": "Another Video",
                "published_at": "2026-11-02T10:00:00Z",
                "url": "https://www.youtube.com/watch?v=vidOTHER999",
            },
        ],
    }
    now = "2026-12-03T10:00:00Z"
    # sqlite3 连接的 with 只提交不关闭：closing 负责关闭，后一个 conn 上下文负责提交（先提交后关闭）
    with contextlib.closing(sqlite3.connect(str(db_path))) as conn, conn:
        conn.execute(
            "INSERT INTO scouts (scout_id, name, path_type, status, active_version_id, latest_version_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("scout-b1", "Test Scout B1", "creator", "active", "v1", "v1", now, now),
        )
        conn.execute(
            "INSERT INTO scout_versions (version_id, scout_id, version_num, version_tag, parent_version_id, change_note, config_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("v1", "scout-b1", 1, "v1", None, "init", "{}", now),
        )
        conn.execute(
            """
            INSERT INTO runs (
                run_id, scout_id, version_id, version_tag, source_id, connector, access_mode,
                ingest_channel, data_class, status, trigger_kind, owner_id, window_mode,
                input_sha256, evaluated_at, evaluated_at_mode, observed_at,
                auth_check_json, evidence_keys_json, summary_json, items_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                "scout-b1",
                "v1",
                "v1",
                source_id,
                cfg_mod.YOUTUBE_PUBLIC_CONNECTOR,
                "youtube_data_api",
                "manual",
                "operational",
                "succeeded",
                "manual",
                "operator",
                "latest",
                "sha-test",
                now,
                "manual",
                now,
                json.dumps({"allowed": auth_status == "allowed", "purpose": "creator_public_discovery"}),
                "[]",
                json.dumps({
                    "snapshot_id": "snap-001",
                    "queried_at": now,
                    "expires_at": expires_at,
                }),
                json.dumps([item]),
                now,
            ),
        )
        conn.commit()

    dstore = demand_mod.PathBDemandStore(db_path)
    for did, vid, title in (
        ("dem-111111111111", video_id, "台锯图纸需求"),
        ("dem-222222222222", "vidOTHER999", "另一视频需求"),
    ):
        dstore.insert({
            "demand_id": did,
            "dedupe_key": f"dk-{did}",
            "scout_id": "scout-b1",
            "run_id": run_id,
            "item_key": item_key,
            "video_id": vid,
            "video_url": f"https://www.youtube.com/watch?v={vid}",
            "creator_key": item_key,
            "creator_handle": "Worst Workshop",
            "video_title": "DIY Table Saw Plans",
            "title": title,
            "need_text": "求购图纸或配件",
            "existing_supply": "自制",
            "our_value": "定制",
            "payer": "待核实",
            "deliverable": "一套配件",
            "signal_type": "purchase_request",
            "signal_count": 2,
            "signal_observed_at": "2026-12-03",
            "data_class": "simulated",
            "status": "verify",
            "reason": "测试样例",
            "source_json": json.dumps({"snapshot_id": "snap-001", "expires_at": expires_at}),
            "decision_log_json": "[]",
            "created_at": now,
            "updated_at": now,
            "created_by": "operator",
        })

    key_file = tmp_path / "yt_api_key.txt"
    key_file.write_text("SECRET_TEST_API_KEY_99999\n", encoding="utf-8")
    return wb, key_file, run_id, item_key, video_id


def _make_thread(cid, text, *, video_id="vidABC12345", author="Alice", author_ch="UCfan1", total_replies=0, replies=None):
    obj = {
        "id": cid,
        "snippet": {
            "videoId": video_id,
            "totalReplyCount": total_replies,
            "topLevelComment": {
                "id": cid,
                "snippet": {
                    "videoId": video_id,
                    "authorDisplayName": author,
                    "authorChannelId": {"value": author_ch},
                    "textOriginal": text,
                    "likeCount": 5,
                    "publishedAt": "2026-12-01T12:00:00Z",
                },
            },
        },
    }
    if replies is not None:
        obj["replies"] = {"comments": replies}
    return obj


def _make_reply(cid, parent_id, text, *, video_id="vidABC12345", author="Worst Workshop", author_ch="UCcreator123456"):
    return {
        "id": cid,
        "snippet": {
            "videoId": video_id,
            "parentId": parent_id,
            "authorDisplayName": author,
            "authorChannelId": {"value": author_ch},
            "textOriginal": text,
            "likeCount": 3,
            "publishedAt": "2026-12-01T13:00:00Z",
        },
    }


class TestPathBComments(unittest.TestCase):
    def test_pagination_cursor_repeat_first_page_and_cross_video_filter(self):
        with tempfile.TemporaryDirectory() as td:
            wb, key_file, run_id, item_key, video_id = _setup_workbench(Path(td))

            def handler(req):
                url = req.full_url
                self.assertNotIn("SECRET_TEST_API_KEY_99999", url)
                self.assertEqual(req.get_header("X-goog-api-key"), "SECRET_TEST_API_KEY_99999")
                if "commentThreads" in url:
                    if "pageToken=tok-page-2" in url:
                        return _FakeResponse({
                            "items": [
                                _make_thread("c-top-2", "Second page comment", video_id=video_id),
                                _make_thread("c-wrong-vid", "Wrong video comment", video_id="vidOTHER999"),
                            ],
                        })
                    return _FakeResponse({
                        "nextPageToken": "tok-page-2",
                        "pageInfo": {"totalResults": 2},
                        "items": [
                            _make_thread(
                                "c-top-1",
                                "Where can I buy this fence?",
                                video_id=video_id,
                                total_replies=2,
                                replies=[
                                    _make_reply("c-rep-1", "c-top-1", "I only sell plans", video_id=video_id),
                                    _make_reply("c-rep-wrong", "c-other-parent", "Wrong parent", video_id=video_id),
                                ],
                            )
                        ],
                    })
                if "comments?" in url:
                    return _FakeResponse({
                        "items": [
                            _make_reply("c-rep-2", "c-top-1", "Thanks!", video_id=video_id, author="Bob", author_ch="UCfan2"),
                            _make_reply("c-rep-bad-parent", "c-other", "Bad parent", video_id=video_id),
                        ],
                    })
                raise AssertionError(f"Unexpected URL: {url}")

            opener = _FakeOpener(handler)
            svc = comments.PathBCommentService(wb, key_file=str(key_file), opener=opener)

            res1 = svc.fetch_top_level_page(run_id, item_key, video_id)
            self.assertEqual(res1["fetch"]["pages_fetched"], 1)
            self.assertEqual(res1["fetch"]["truncated"], 1)
            self.assertEqual(res1["next_page_token"], "tok-page-2")
            threads = svc.store.list_threads(run_id, video_id)
            self.assertEqual(len(threads), 1)
            self.assertEqual(len(threads[0]["replies"]), 1)
            self.assertEqual(threads[0]["replies"][0]["is_creator_reply"], 1)

            calls_before = len(opener.calls)
            with self.assertRaises(comments.CommentError) as ctx:
                svc.fetch_top_level_page(run_id, item_key, video_id, page_token="forged-final-token")
            self.assertEqual(ctx.exception.kind, "invalid_cursor")
            self.assertEqual(len(opener.calls), calls_before)

            res_repeat = svc.fetch_top_level_page(run_id, item_key, video_id)
            self.assertEqual(res_repeat["fetch"]["pages_fetched"], 1)
            self.assertEqual(res_repeat["fetch"]["next_page_token"], "tok-page-2")
            self.assertEqual(res_repeat["fetch"]["truncated"], 1)

            res2 = svc.fetch_top_level_page(run_id, item_key, video_id, page_token="tok-page-2")
            self.assertEqual(res2["fetch"]["pages_fetched"], 2)
            self.assertEqual(res2["fetch"]["truncated"], 0)
            self.assertIsNotNone(svc.store.get_comment(run_id, video_id, "c-top-2"))
            self.assertIsNone(svc.store.get_comment(run_id, video_id, "c-wrong-vid"))

            rep_res = svc.fetch_replies_page(run_id, item_key, video_id, "c-top-1")
            self.assertEqual(rep_res["fetched_in_page"], 1)
            self.assertIsNotNone(svc.store.get_comment(run_id, video_id, "c-rep-2"))
            self.assertIsNone(svc.store.get_comment(run_id, video_id, "c-rep-bad-parent"))

    def test_cite_idempotent_validation_and_web_routes(self):
        with tempfile.TemporaryDirectory() as td:
            wb, key_file, run_id, item_key, video_id = _setup_workbench(Path(td))
            opener = _FakeOpener(lambda req: _FakeResponse({
                "items": [_make_thread("c-top-1", "Need a custom kit", video_id=video_id)],
            }))
            comments_ui.register()
            project_dir = Path(__file__).resolve().parent.parent
            store = webstore_mod.Store(project_dir / "fixtures" / "web-demo", "replay")
            store.startup()
            app = web_mod.App(store, workbench=wb)
            app.youtube_api_key_file = str(key_file)
            app.pathb_comments = comments.PathBCommentService(wb, key_file=str(key_file), opener=opener)

            host = "127.0.0.1:8940"
            post_headers = {
                "Origin": f"http://{host}",
                "Content-Type": "application/x-www-form-urlencoded",
            }
            status, _, body = app.get(comments_ui.comments_url(run_id, item_key, video_id), host)
            self.assertEqual(status, 200)
            self.assertEqual(len(opener.calls), 0)
            self.assertNotIn("SECRET_TEST_API_KEY_99999", body.decode("utf-8"))

            status, _, _ = app.post(
                "/youtube/comments/fetch",
                host,
                urllib.parse.urlencode({"run_id": run_id, "item_key": item_key, "video_id": video_id}).encode("utf-8"),
                post_headers,
            )
            self.assertEqual(status, 303)
            self.assertEqual(len(opener.calls), 1)

            status, _, _ = app.post(
                "/youtube/comments/cite",
                host,
                urllib.parse.urlencode({
                    "run_id": run_id,
                    "item_key": item_key,
                    "video_id": video_id,
                    "comment_id": "c-top-1",
                    "demand_id": "dem-111111111111",
                    "note": "明确求购信号",
                }).encode("utf-8"),
                post_headers,
            )
            self.assertEqual(status, 303)
            _, created_again = app.pathb_comments.cite_comment(
                run_id, item_key, video_id, "c-top-1", "dem-111111111111", note="重复",
            )
            self.assertFalse(created_again)
            self.assertEqual(len(app.pathb_comments.list_citations_for_demand("dem-111111111111")), 1)

            with self.assertRaises(comments.CommentError) as ctx:
                app.pathb_comments.cite_comment(run_id, item_key, video_id, "c-top-1", "dem-222222222222")
            self.assertEqual(ctx.exception.kind, "demand_mismatch")

            demand = demand_mod.PathBDemandStore(wb.db_path).get("dem-111111111111")
            html = comments_ui.render_demand_citations_section(app, demand)
            self.assertIn("Need a custom kit", html)
            self.assertIn("明确求购信号", html)

    def test_revoked_auth_and_replay_redact_cached_comments_and_block_network(self):
        with tempfile.TemporaryDirectory() as td:
            wb, key_file, run_id, item_key, video_id = _setup_workbench(Path(td))
            opener = _FakeOpener(lambda req: _FakeResponse({
                "items": [_make_thread("c-secret-1", "Cached original text", video_id=video_id, author="RealUser")],
            }))
            svc = comments.PathBCommentService(wb, key_file=str(key_file), opener=opener)
            svc.fetch_top_level_page(run_id, item_key, video_id)
            svc.cite_comment(run_id, item_key, video_id, "c-secret-1", "dem-111111111111", note="ok")
            self.assertEqual(len(opener.calls), 1)

            wb.update_source("src-yt-test", usage_policy="forbidden", auth_note="revoked")
            with self.assertRaises(comments.CommentAuthError):
                svc.fetch_top_level_page(run_id, item_key, video_id)
            self.assertEqual(len(opener.calls), 1)

            state = svc.get_view_state(run_id, item_key, video_id)
            self.assertEqual(state["threads"], [])
            self.assertEqual(state["citations"][0]["text_excerpt"], "")
            self.assertEqual(state["citations"][0]["author_display"], "")
            cits = svc.list_citations_for_demand("dem-111111111111")
            self.assertEqual(cits[0]["text_excerpt"], "")
            self.assertEqual(cits[0]["author_display"], "")
            self.assertTrue(cits[0]["redacted_reason"])

            wb_replay = wb_mod.WorkbenchStore(wb.db_path, Path(__file__).resolve().parent.parent, replay_only=True)
            svc_replay = comments.PathBCommentService(wb_replay, key_file=str(key_file), opener=opener)
            with self.assertRaises(comments.CommentAuthError):
                svc_replay.fetch_top_level_page(run_id, item_key, video_id)
            self.assertEqual(len(opener.calls), 1)
            self.assertEqual(svc_replay.get_view_state(run_id, item_key, video_id)["threads"], [])
            self.assertEqual(svc_replay.list_citations_for_demand("dem-111111111111")[0]["text_excerpt"], "")

    def test_error_states_and_key_sanitization(self):
        with tempfile.TemporaryDirectory() as td:
            wb, key_file, run_id, item_key, video_id = _setup_workbench(Path(td))

            def make_http_err(code, reason, msg):
                payload = json.dumps({"error": {"message": msg, "errors": [{"reason": reason}]}}).encode("utf-8")
                return urllib.error.HTTPError(
                    "https://www.googleapis.com/youtube/v3/commentThreads", code, "err", {}, io.BytesIO(payload)
                )

            cases = [
                (403, "commentsDisabled", "disabled", comments.STATUS_DISABLED),
                (403, "quotaExceeded", "quota exceeded for SECRET_TEST_API_KEY_99999", comments.STATUS_QUOTA),
                (429, "rateLimitExceeded", "too many requests", comments.STATUS_RATE_LIMITED),
                (403, "keyInvalid", "bad key SECRET_TEST_API_KEY_99999", comments.STATUS_UNAUTHORIZED),
            ]
            for code, reason, msg, expected_status in cases:
                def _raise(_req, c=code, r=reason, m=msg):
                    raise make_http_err(c, r, m)

                svc = comments.PathBCommentService(wb, key_file=str(key_file), opener=_FakeOpener(_raise))
                with self.assertRaises(comments.CommentError) as ctx:
                    svc.fetch_top_level_page(run_id, item_key, video_id)
                self.assertNotIn("SECRET_TEST_API_KEY_99999", str(ctx.exception))
                fetch = svc.store.get_fetch(run_id, item_key, video_id)
                self.assertEqual(fetch["status"], expected_status)
                self.assertNotIn("SECRET_TEST_API_KEY_99999", fetch["error_message"])

            svc_empty = comments.PathBCommentService(
                wb, key_file=str(key_file), opener=_FakeOpener(lambda req: _FakeResponse({"items": []})),
            )
            res = svc_empty.fetch_top_level_page(run_id, item_key, video_id)
            self.assertEqual(res["fetch"]["status"], comments.STATUS_EMPTY)

    def test_purge_expired_comments_deletes_api_data(self):
        with tempfile.TemporaryDirectory() as td:
            wb, key_file, run_id, item_key, video_id = _setup_workbench(Path(td), expires_at="2099-01-01T12:00:00Z")
            opener = _FakeOpener(lambda req: _FakeResponse({
                "items": [_make_thread("c-exp-1", "Expiring comment text", video_id=video_id, author="TempUser")],
            }))
            svc = comments.PathBCommentService(wb, key_file=str(key_file), opener=opener)
            svc.fetch_top_level_page(run_id, item_key, video_id, now="2099-01-01T11:00:00Z")
            svc.cite_comment(run_id, item_key, video_id, "c-exp-1", "dem-111111111111", note="audit note", now="2099-01-01T11:05:00Z")

            purged = comments.purge_expired_comments(wb, now="2099-01-01T12:00:01Z")
            self.assertEqual(purged["purged_fetches"], 1)
            self.assertEqual(purged["purged_comments"], 1)
            self.assertEqual(purged["redacted_citations"], 1)

            self.assertIsNone(svc.store.get_comment(run_id, video_id, "c-exp-1"))
            fetch = svc.store.get_fetch(run_id, item_key, video_id)
            self.assertEqual(fetch["status"], comments.STATUS_PURGED)
            self.assertEqual(fetch["purged_at"], "2099-01-01T12:00:01Z")
            cits = svc.store.list_citations(demand_id="dem-111111111111")
            self.assertEqual(len(cits), 1)
            self.assertEqual(cits[0]["author_display"], "")
            self.assertEqual(cits[0]["text_excerpt"], "")
            self.assertEqual(cits[0]["note"], "audit note")
            self.assertEqual(cits[0]["purged_at"], "2099-01-01T12:00:01Z")


if __name__ == "__main__":
    unittest.main()
