"""路径 B · YouTube 公开只读查询专项测试（全部使用合成夹具，不含真实 YouTube 数据）。"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path

from pigsy_scout import web, webstore, workbench, youtube_discovery as yt


class _FakeResp:
    def __init__(self, payload: dict, status: int = 200):
        self.status = status
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _FakeOpener:
    """按端点返回合成 YouTube v3 响应，并记录每次请求的 URL 与 Header。"""

    def __init__(self, search_pages: list[dict], channels_payload: dict, *, fail_exc=None):
        self.search_pages = list(search_pages)
        self.channels_payload = channels_payload
        self.fail_exc = fail_exc
        self.calls: list[dict] = []
        self._search_idx = 0

    def open(self, req, timeout=20.0):
        url = req.full_url
        headers = {k.lower(): v for k, v in req.header_items()}
        self.calls.append({"url": url, "headers": headers})
        if self.fail_exc is not None:
            raise self.fail_exc
        parsed = urllib.parse.urlparse(url)
        if parsed.path.endswith("/search"):
            idx = min(self._search_idx, len(self.search_pages) - 1)
            self._search_idx += 1
            return _FakeResp(self.search_pages[idx])
        if parsed.path.endswith("/channels"):
            return _FakeResp(self.channels_payload)
        raise AssertionError(f"unexpected url: {url}")


def _sample_opener() -> _FakeOpener:
    search_page = {
        "items": [
            {
                "id": {"videoId": "vid-hit-1"},
                "snippet": {
                    "channelId": "UC-HIT-01",
                    "title": "Synthetic Jig Build #1",
                    "publishedAt": "2026-11-20T10:00:00Z",
                    "description": "Synthetic video 1",
                },
            },
            {
                "id": {"videoId": "vid-hit-2"},
                "snippet": {
                    "channelId": "UC-HIT-01",
                    "title": "Synthetic Jig Build #2",
                    "publishedAt": "2026-11-22T10:00:00Z",
                    "description": "Synthetic video 2",
                },
            },
            {
                "id": {"videoId": "vid-miss-country"},
                "snippet": {
                    "channelId": "UC-NOCRY-02",
                    "title": "No Country Channel Video",
                    "publishedAt": "2026-11-21T10:00:00Z",
                },
            },
            {
                "id": {"videoId": "vid-hidden-sub"},
                "snippet": {
                    "channelId": "UC-HIDSUB-03",
                    "title": "Hidden Sub Channel Video",
                    "publishedAt": "2026-11-21T10:00:00Z",
                },
            },
            {
                "id": {"videoId": "vid-excl-country"},
                "snippet": {
                    "channelId": "UC-JP-04",
                    "title": "JP Channel Video",
                    "publishedAt": "2026-11-21T10:00:00Z",
                },
            },
            {
                "id": {"videoId": "vid-excl-subs"},
                "snippet": {
                    "channelId": "UC-BIG-05",
                    "title": "Big Channel Video",
                    "publishedAt": "2026-11-21T10:00:00Z",
                },
            },
        ]
    }
    channels = {
        "items": [
            {
                "id": "UC-HIT-01",
                "snippet": {"title": "Synthetic Hit Maker", "customUrl": "@synthhit", "country": "US"},
                "statistics": {"subscriberCount": "42000", "hiddenSubscriberCount": False, "videoCount": "120"},
            },
            {
                "id": "UC-NOCRY-02",
                "snippet": {"title": "No Country Maker", "customUrl": "@nocountry"},
                "statistics": {"subscriberCount": "25000", "hiddenSubscriberCount": False},
            },
            {
                "id": "UC-HIDSUB-03",
                "snippet": {"title": "Hidden Sub Maker", "customUrl": "@hiddensub", "country": "US"},
                "statistics": {"hiddenSubscriberCount": True},
            },
            {
                "id": "UC-JP-04",
                "snippet": {"title": "JP Maker", "customUrl": "@jpmaker", "country": "JP"},
                "statistics": {"subscriberCount": "50000", "hiddenSubscriberCount": False},
            },
            {
                "id": "UC-BIG-05",
                "snippet": {"title": "Big Maker", "customUrl": "@bigmaker", "country": "US"},
                "statistics": {"subscriberCount": "250000", "hiddenSubscriberCount": False},
            },
        ]
    }
    return _FakeOpener([search_page], channels)


def _write_key(tmp_path: Path, secret: str = "SYNTH-SECRET-KEY-999") -> str:
    p = tmp_path / "yt_key.txt"
    p.write_text(secret + "\n", encoding="utf-8")
    return str(p)


class YouTubeDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._td.name)
        self.project_dir = Path(__file__).resolve().parent.parent

    def tearDown(self):
        self._td.cleanup()

    def test_fetch_uses_header_key_and_evaluates_three_states(self):
        key_file = _write_key(self.tmp_path, "SYNTH-SECRET-KEY-999")
        opener = _sample_opener()
        snap = yt.fetch_youtube_public(
            {"query": "DIY jig", "channel_country": ["US"], "followers_min": 10000, "followers_max": 100000, "max_pages": 1},
            key_file=key_file,
            opener=opener,
        )
        self.assertEqual(snap["videos_total"], 6)
        self.assertEqual(snap["unique_channels"], 5)
        self.assertEqual(snap["duplicate_video_hits"], 1)
        for call in opener.calls:
            self.assertTrue(call["url"].startswith(yt.OFFICIAL_BASE_URL + "/"))
            self.assertNotIn("SYNTH-SECRET-KEY-999", call["url"])
            self.assertEqual(call["headers"].get("x-goog-api-key"), "SYNTH-SECRET-KEY-999")

        res = yt.evaluate_snapshot(
            snap,
            {"query": "DIY jig", "channel_country": ["US"], "followers_min": 10000, "followers_max": 100000},
        )
        self.assertEqual(res["counts"], {"hit": 1, "unknown": 2, "excluded": 2})
        self.assertEqual(res["breakdown"]["missing_country"], 1)
        self.assertEqual(res["breakdown"]["hidden_subscribers"], 1)
        self.assertEqual(res["breakdown"]["excluded_by_country"], 1)
        self.assertEqual(res["breakdown"]["excluded_by_followers"], 1)
        hit = [a for a in res["accounts"] if a["outcome"] == "hit"][0]
        self.assertEqual(hit["account_id"], "UC-HIT-01")
        self.assertEqual(len(hit["matched_videos"]), 2)
        self.assertEqual(hit["matched_videos"][0]["url"], "https://www.youtube.com/watch?v=vid-hit-1")

    def test_network_error_distinguished_from_empty_and_no_secret_leak(self):
        key_file = _write_key(self.tmp_path, "TOP-SECRET-TOKEN-ABC")
        err_body = io.BytesIO(b'{"error":{"message":"quotaExceeded TOP-SECRET-TOKEN-ABC"}}')
        http_err = urllib.error.HTTPError(
            yt.OFFICIAL_BASE_URL + "/search", 403, "Forbidden", {}, err_body
        )
        with self.assertRaises(yt.YouTubeFetchError) as cm:
            yt.fetch_youtube_public(
                {"query": "DIY jig"},
                key_file=key_file,
                opener=_FakeOpener([], {}, fail_exc=http_err),
            )
        # 403 + quotaExceeded 属配额停止，须与普通 403 区分
        self.assertEqual(cm.exception.kind, "quota_exceeded")
        self.assertEqual(cm.exception.status_code, 403)
        self.assertNotIn("TOP-SECRET-TOKEN-ABC", str(cm.exception))

        empty_opener = _FakeOpener([{"items": []}], {"items": []})
        snap = yt.fetch_youtube_public({"query": "nonexistent xyz"}, key_file=key_file, opener=empty_opener)
        self.assertEqual(snap["videos_total"], 0)
        self.assertEqual(snap["unique_channels"], 0)

    def test_redirect_blocked(self):
        handler = yt._NoRedirectHandler()
        with self.assertRaises(yt.YouTubeFetchError) as cm:
            handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example/")
        self.assertEqual(cm.exception.kind, "redirect_blocked")

    def test_source_rejects_custom_endpoint(self):
        wb = workbench.WorkbenchStore(self.tmp_path / "wb.sqlite", self.project_dir)
        try:
            with self.assertRaisesRegex(workbench.WorkbenchError, "仅允许官方端点"):
                wb.create_source(
                    name="Evil YT",
                    connector="youtube_public_api",
                    access_mode="youtube_data_api",
                    description="",
                    data_scope="",
                    auth_subject="",
                    allowed_purposes=["creator_scouting"],
                    usage_policy="allowed",
                    auth_note="",
                    rate_limit_per_hour=60,
                    endpoint_or_path="https://evil.example/v3",
                )
        finally:
            wb.close()

    def test_replay_mode_blocks_youtube_public_api(self):
        key_file = _write_key(self.tmp_path)
        opener = _sample_opener()
        wb = workbench.WorkbenchStore(
            self.tmp_path / "wb-replay.sqlite",
            self.project_dir,
            replay_only=True,
            youtube_api_key_file=key_file,
            youtube_opener=opener,
        )
        try:
            resp = wb.preview_youtube_discovery(
                "youtube-public-api",
                filters={"query": "DIY jig", "channel_country": ["US"], "followers_min": 10000, "followers_max": 100000},
            )
            self.assertFalse(resp["ok"])
            self.assertEqual(resp["auth"]["status"], "replay_only_mode")
            self.assertEqual(opener.calls, [])
        finally:
            wb.close()

    def test_end_to_end_web_flow_rerun_requery_marks_and_ttl_purge(self):
        key_file = _write_key(self.tmp_path)
        opener = _sample_opener()
        wb = workbench.WorkbenchStore(
            self.tmp_path / "wb.sqlite",
            self.project_dir,
            youtube_api_key_file=key_file,
            youtube_opener=opener,
        )
        store = webstore.Store(self.project_dir / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web.App(store, workbench=wb)
        try:
            host = "127.0.0.1:8906"
            post_headers = {
                "Origin": f"http://{host}",
                "Content-Type": "application/x-www-form-urlencoded",
            }

            def _post(path: str, data: dict):
                raw = urllib.parse.urlencode(data).encode("utf-8")
                return app.post(path, host, raw, post_headers)

            status, _, body = app.get("/scouts/new?path_type=creator", host)
            self.assertEqual(status, 200)
            html = body.decode("utf-8")
            self.assertIn("youtube-public-api", html)
            self.assertIn("youtube-discovery-box", html)

            form = {
                "path_type": "creator",
                "name": "YouTube 木工夹具测试",
                "source_id": "youtube-public-api",
                "purpose": "creator_scouting",
                "yt_fields_present": "1",
                "yt_query": "DIY jig",
                "yt_channel_country": "US",
                "yt_followers_min": "10000",
                "yt_followers_max": "100000",
                "yt_max_pages": "1",
            }
            status, _, body = _post("/scouts/preview-youtube", form)
            self.assertEqual(status, 200)
            preview_html = body.decode("utf-8")
            self.assertIn("youtube-preview-result", preview_html)
            self.assertIn("Synthetic Hit Maker", preview_html)
            self.assertIn("https://www.youtube.com/watch?v=vid-hit-1", preview_html)
            calls_after_preview = len(opener.calls)
            self.assertEqual(calls_after_preview, 2)

            status, _, loc = _post("/scouts", form)
            self.assertEqual(status, 303)
            scout_id = loc.decode("utf-8") if isinstance(loc, bytes) else str(loc)
            # App.post 返回 (status, content_type_or_location, body_or_headers)
            if "/scouts/" not in scout_id:
                scout_id = wb.list_scouts()[0]["scout_id"]
            else:
                scout_id = scout_id.split("/scouts/")[1].split("?")[0]
            self.assertEqual(len(opener.calls), calls_after_preview)

            run1 = wb.start_run(scout_id, trigger_kind="manual", sync=True)
            self.assertEqual(run1["status"], "succeeded")
            self.assertEqual(run1["summary"]["passed"], 1)
            self.assertEqual(run1["summary"]["verify"], 2)
            self.assertEqual(run1["summary"]["rejected"], 2)
            self.assertFalse(run1["summary"]["reused_snapshot"])
            snap_id = run1["summary"]["snapshot_id"]
            calls_after_run1 = len(opener.calls)
            self.assertEqual(calls_after_run1, calls_after_preview + 2)

            status, _, _ = _post(f"/scouts/{scout_id}/youtube-rerun", {"run_id": run1["run_id"]})
            self.assertEqual(status, 303)
            runs_after_rerun = wb.list_runs(scout_id=scout_id)
            run2 = wb.get_run(runs_after_rerun[0]["run_id"])
            self.assertTrue(run2["summary"]["reused_snapshot"])
            self.assertEqual(run2["summary"]["snapshot_id"], snap_id)
            self.assertEqual(run2["summary"]["passed"], run1["summary"]["passed"])
            self.assertEqual(run2["summary"]["unique_channels"], run1["summary"]["unique_channels"])
            self.assertEqual(len(opener.calls), calls_after_run1)

            status, _, _ = _post(f"/scouts/{scout_id}/youtube-requery", {"run_id": run1["run_id"]})
            self.assertEqual(status, 303)
            runs_after_requery = wb.list_runs(scout_id=scout_id)
            run3 = wb.get_run(runs_after_requery[0]["run_id"])
            run3_id = run3["run_id"]
            self.assertFalse(run3["summary"]["reused_snapshot"])
            self.assertNotEqual(run3["summary"]["snapshot_id"], snap_id)
            self.assertEqual(len(opener.calls), calls_after_run1 + 2)

            # 空理由标「值得跟进」须返回 400 而非 500
            status, _, body = _post(
                f"/scouts/{scout_id}/creator-marks",
                {
                    "run_id": run3_id,
                    "account_key": "youtube:UC-HIT-01",
                    "mark_status": "follow_up",
                    "reason": "",
                    "return_to": f"/runs/{run3_id}",
                },
            )
            self.assertEqual(status, 400)
            self.assertIn("填写理由", body.decode("utf-8"))

            status, _, _ = _post(
                f"/scouts/{scout_id}/creator-marks",
                {
                    "run_id": run3_id,
                    "account_key": "youtube:UC-HIT-01",
                    "mark_status": "follow_up",
                    "reason": "命中两条 DIY 夹具实战视频，受众与定制需求高度契合（未联系）",
                    "return_to": f"/runs/{run3_id}",
                },
            )
            self.assertEqual(status, 303)
            status, _, body = app.get(f"/runs/{run3_id}", host)
            self.assertEqual(status, 200)
            run_html = body.decode("utf-8")
            self.assertIn("值得跟进", run_html)
            self.assertIn("命中两条 DIY 夹具实战视频", run_html)
            self.assertIn("缺失订阅", run_html)
            self.assertIn("分项可重叠", run_html)

            purge = wb.purge_expired_youtube_data(now="2099-01-01T00:00:00Z")
            self.assertGreaterEqual(purge["purged_snapshots"], 2)
            self.assertGreaterEqual(purge["purged_runs"], 3)
            purged_run = wb.get_run(run3_id)
            self.assertEqual(purged_run["items"], [])
            self.assertEqual(purged_run["summary"]["youtube_data_purged_at"], "2099-01-01T00:00:00Z")
            marks = wb.get_creator_review_marks(scout_id)
            self.assertEqual(marks["youtube:UC-HIT-01"]["mark_status"], "follow_up")
        finally:
            wb.close()

    def test_edit_preview_preserves_base_version_id(self):
        key_file = _write_key(self.tmp_path)
        opener = _sample_opener()
        wb = workbench.WorkbenchStore(
            self.tmp_path / "wb.sqlite",
            self.project_dir,
            youtube_api_key_file=key_file,
            youtube_opener=opener,
        )
        store = webstore.Store(self.project_dir / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web.App(store, workbench=wb)
        try:
            host = "127.0.0.1:8906"
            post_headers = {"Origin": f"http://{host}", "Content-Type": "application/x-www-form-urlencoded"}
            v1_form = {
                "path_type": "creator",
                "name": "YT 版本测试",
                "source_id": "youtube-public-api",
                "purpose": "creator_scouting",
                "yt_fields_present": "1",
                "yt_query": "DIY jig",
                "yt_channel_country": "US",
                "yt_followers_min": "10000",
                "yt_followers_max": "100000",
                "yt_max_pages": "1",
            }
            status, _, _ = app.post("/scouts", host, urllib.parse.urlencode(v1_form).encode("utf-8"), post_headers)
            self.assertEqual(status, 303)
            scout = wb.list_scouts()[0]
            scout_id = scout["scout_id"]
            v1_id = scout["latest_version_id"]

            # 创建 v2（改关键词）
            v2_form = dict(v1_form, yt_query="DIY organizer", base_version_id=v1_id)
            status, _, _ = app.post(
                f"/scouts/{scout_id}/versions", host, urllib.parse.urlencode(v2_form).encode("utf-8"), post_headers
            )
            self.assertEqual(status, 303)
            scout_after = wb.get_scout(scout_id)
            self.assertNotEqual(scout_after["latest_version_id"], v1_id)

            # 从旧 v1 预览，须保留 base_version_id=v1_id
            preview_form = dict(v1_form, base_version_id=v1_id)
            status, _, body = app.post(
                f"/scouts/{scout_id}/preview-youtube",
                host,
                urllib.parse.urlencode(preview_form).encode("utf-8"),
                post_headers,
            )
            self.assertEqual(status, 200)
            html = body.decode("utf-8")
            self.assertIn(f'name="base_version_id" value="{v1_id}"', html)
        finally:
            wb.close()

    def test_switch_away_from_youtube_clears_invalid_youtube_fields(self):
        wb = workbench.WorkbenchStore(self.tmp_path / "wb.sqlite", self.project_dir)
        store = webstore.Store(self.project_dir / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web.App(store, workbench=wb)
        try:
            host = "127.0.0.1:8906"
            post_headers = {"Origin": f"http://{host}", "Content-Type": "application/x-www-form-urlencoded"}
            # 表单里残留了无效的 yt_max_pages=4，但最终来源是导出文件源
            form = {
                "path_type": "creator",
                "name": "切回导出源测试",
                "source_id": "creator-discovery-simulated",
                "purpose": "creator_scouting",
                "cd_fields_present": "1",
                "cd_enabled": "1",
                "cd_platform": "youtube",
                "cd_followers_min": "10000",
                "cd_followers_max": "100000",
                "yt_fields_present": "1",
                "yt_query": "",
                "yt_max_pages": "4",
            }
            status, _, _ = app.post("/scouts", host, urllib.parse.urlencode(form).encode("utf-8"), post_headers)
            self.assertEqual(status, 303)
            scout = wb.list_scouts()[0]
            ver = wb.get_version(scout["latest_version_id"])
            self.assertNotIn("youtube_discovery", ver["config"]["screening"])
        finally:
            wb.close()

    def test_source_detail_preview_entry_and_missing_query_feedback(self):
        wb = workbench.WorkbenchStore(self.tmp_path / "wb.sqlite", self.project_dir)
        store = webstore.Store(self.project_dir / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web.App(store, workbench=wb)
        try:
            status, _, body = app.get("/sources/youtube-public-api", "127.0.0.1:8906")
            self.assertEqual(status, 200)
            html = body.decode("utf-8")
            self.assertIn("/scouts/new?path_type=creator&source_id=youtube-public-api", html)
            self.assertNotIn('action="/sources/youtube-public-api/preview"', html)
            with self.assertRaisesRegex(workbench.WorkbenchError, "搜索关键词"):
                wb.preview_source("youtube-public-api")
        finally:
            wb.close()

    def test_preview_blocks_forbidden_purpose_with_zero_upstream_calls(self):
        key_file = _write_key(self.tmp_path)
        opener = _sample_opener()
        wb = workbench.WorkbenchStore(
            self.tmp_path / "wb.sqlite",
            self.project_dir,
            youtube_api_key_file=key_file,
            youtube_opener=opener,
        )
        store = webstore.Store(self.project_dir / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web.App(store, workbench=wb)
        try:
            host = "127.0.0.1:8906"
            post_headers = {"Origin": f"http://{host}", "Content-Type": "application/x-www-form-urlencoded"}
            form = {
                "path_type": "creator",
                "name": "禁用用途测试",
                "source_id": "youtube-public-api",
                "source_purpose": "commercial_outreach",
                "yt_fields_present": "1",
                "yt_query": "DIY jig",
            }
            status, _, body = app.post(
                "/scouts/preview-youtube", host, urllib.parse.urlencode(form).encode("utf-8"), post_headers
            )
            self.assertEqual(status, 200)
            self.assertIn("youtube-preview-blocked", body.decode("utf-8"))
            self.assertEqual(opener.calls, [])
        finally:
            wb.close()

    def test_historical_run_buttons_bind_original_v1_even_after_v2_source_switch(self):
        key_file = _write_key(self.tmp_path)
        opener = _sample_opener()
        wb = workbench.WorkbenchStore(
            self.tmp_path / "wb.sqlite",
            self.project_dir,
            youtube_api_key_file=key_file,
            youtube_opener=opener,
        )
        store = webstore.Store(self.project_dir / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web.App(store, workbench=wb)
        try:
            host = "127.0.0.1:8906"
            post_headers = {"Origin": f"http://{host}", "Content-Type": "application/x-www-form-urlencoded"}
            v1_form = {
                "path_type": "creator",
                "name": "历史版本绑定测试",
                "source_id": "youtube-public-api",
                "purpose": "creator_scouting",
                "yt_fields_present": "1",
                "yt_query": "DIY jig",
                "yt_channel_country": "US",
                "yt_followers_min": "10000",
                "yt_followers_max": "100000",
                "yt_max_pages": "1",
            }
            app.post("/scouts", host, urllib.parse.urlencode(v1_form).encode("utf-8"), post_headers)
            scout = wb.list_scouts()[0]
            scout_id = scout["scout_id"]
            v1_id = scout["latest_version_id"]

            # Scout 详情页展示 filters_summary
            status, _, body = app.get(f"/scouts/{scout_id}", host)
            self.assertEqual(status, 200)
            sc_html = body.decode("utf-8")
            self.assertIn("YouTube 关键词", sc_html)
            self.assertIn("DIY jig", sc_html)

            run1 = wb.start_run(scout_id, trigger_kind="manual", sync=True)
            snap1 = run1["summary"]["snapshot_id"]

            # 保存 v2 切换为导出文件来源
            v2_form = {
                "path_type": "creator",
                "name": "历史版本绑定测试",
                "base_version_id": v1_id,
                "source_id": "creator-discovery-simulated",
                "purpose": "creator_scouting",
                "cd_fields_present": "1",
                "cd_enabled": "1",
                "cd_platform": "youtube",
                "cd_followers_min": "10000",
                "cd_followers_max": "100000",
            }
            status, _, _ = app.post(
                f"/scouts/{scout_id}/versions", host, urllib.parse.urlencode(v2_form).encode("utf-8"), post_headers
            )
            self.assertEqual(status, 303)

            # 从 v1 历史运行页点重跑与重新查询，服务端从 run_id 读取原 v1（即使客户端篡改 version_id 也无效）
            status, _, _ = app.post(
                f"/scouts/{scout_id}/youtube-rerun",
                host,
                urllib.parse.urlencode({"run_id": run1["run_id"], "version_id": "ver-tampered"}).encode("utf-8"),
                post_headers,
            )
            self.assertEqual(status, 303)
            run_rerun = wb.get_run(wb.list_runs(scout_id=scout_id)[0]["run_id"])
            self.assertEqual(run_rerun["version_id"], v1_id)
            self.assertEqual(run_rerun["summary"]["filters"]["query"], "DIY jig")

            status, _, _ = app.post(
                f"/scouts/{scout_id}/youtube-requery",
                host,
                urllib.parse.urlencode({"run_id": run1["run_id"], "version_id": "ver-tampered"}).encode("utf-8"),
                post_headers,
            )
            self.assertEqual(status, 303)
            run_requery = wb.get_run(wb.list_runs(scout_id=scout_id)[0]["run_id"])
            self.assertEqual(run_requery["version_id"], v1_id)
            self.assertEqual(run_requery["summary"]["filters"]["query"], "DIY jig")

            # 缺少 run_id 返回 400
            status, _, _ = app.post(
                f"/scouts/{scout_id}/youtube-rerun",
                host,
                urllib.parse.urlencode({"snapshot_id": snap1}).encode("utf-8"),
                post_headers,
            )
            self.assertEqual(status, 400)
        finally:
            wb.close()

    def test_preview_truncation_notice_over_50(self):
        from pigsy_scout import youtube_discovery_ui as yt_ui

        accounts = [
            {
                "account_key": f"youtube:UC-{i:03d}",
                "account_id": f"UC-{i:03d}",
                "platform": "youtube",
                "handle": f"@maker{i}",
                "display_name": f"Maker {i}",
                "profile_url": f"https://www.youtube.com/channel/UC-{i:03d}",
                "outcome": "hit",
                "reason": "ok",
                "checks": [],
                "gaps": [],
                "values": {"channel_country": "US", "followers": 20000, "hidden_subscriber_count": False},
                "matched_videos": [],
            }
            for i in range(55)
        ]
        html = yt_ui.render_preview_block(
            {
                "ok": True,
                "preview": {
                    "result": {
                        "queried_at": "2026-12-03T05:00:00Z",
                        "videos_total": 60,
                        "unique_channels": 55,
                        "duplicate_video_hits": 5,
                        "counts": {"hit": 55, "unknown": 0, "excluded": 0},
                        "breakdown": {},
                        "accounts": accounts,
                    }
                },
            }
        )
        self.assertIn("youtube-preview-truncated", html)
        self.assertIn("已省略其余 5 个", html)


if __name__ == "__main__":
    unittest.main()
