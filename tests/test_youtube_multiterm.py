"""路径 B · P1 任务 1「多关键词探测」离线测试（全部使用合成响应，不含真实 YouTube 数据）。"""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

from pigsy_scout import web, webstore, workbench, youtube_discovery as yt
from pigsy_scout.youtube_discovery_ui import render_run_block, render_terms_plan_block
from tests.test_webviews import assert_balanced_html


def _resp(payload: dict):
    class _R:
        status = 200

        def read(self):
            return json.dumps(payload).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    return _R()


def _video(vid: str, cid: str, title: str = "") -> dict:
    return {
        "id": {"videoId": vid},
        "snippet": {
            "channelId": cid,
            "title": title or f"video {vid}",
            "publishedAt": "2026-11-20T10:00:00Z",
            "description": "synthetic",
        },
    }


def _channel(cid: str, country: str = "US", subs: str = "50000") -> dict:
    return {
        "id": cid,
        "snippet": {"title": f"Maker {cid}", "customUrl": f"@{cid.lower()}", "country": country},
        "statistics": {"subscriberCount": subs, "hiddenSubscriberCount": False},
    }


class _TermOpener:
    """按 search.list 的 q 参数返回各词的分页；channels.list 按请求的 id 返回合成频道。"""

    def __init__(self, pages_by_term: dict, channels: list[dict]):
        self.pages_by_term = pages_by_term
        self.channels = {c["id"]: c for c in channels}
        self.calls: list[dict] = []
        self._seen: dict[str, int] = {}

    def open(self, req, timeout=20.0):
        parsed = urllib.parse.urlparse(req.full_url)
        params = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        self.calls.append({"path": parsed.path, "params": params})
        if parsed.path.endswith("/search"):
            term = params["q"]
            idx = self._seen.get(term, 0)
            self._seen[term] = idx + 1
            plan = self.pages_by_term[term]
            if isinstance(plan, (dict, BaseException)):
                plan = [plan]
            if idx >= len(plan):
                return _resp({"items": []})
            page = plan[idx]
            if isinstance(page, Exception):
                raise page
            return _resp(page)
        if parsed.path.endswith("/channels"):
            ids = params["id"].split(",")
            return _resp({"items": [self.channels[i] for i in ids if i in self.channels]})
        raise AssertionError(f"unexpected url {req.full_url}")

    def search_terms(self) -> list[str]:
        return [c["params"]["q"] for c in self.calls if c["path"].endswith("/search")]

    def count(self, suffix: str) -> int:
        return sum(1 for c in self.calls if c["path"].endswith(suffix))


def _http_error(code: int = 400, reason: str = "invalidQuery"):
    return urllib.error.HTTPError(
        "https://www.googleapis.com/youtube/v3/search",
        code,
        "Bad Request",
        {},
        __import__("io").BytesIO(
            json.dumps({"error": {"code": code, "message": "Synthetic rejection", "errors": [{"reason": reason}]}}).encode()
        ),
    )


MULTI = {
    "seed_terms": ["woodworking jig", "木工夹具"],
    "expansion_rules": ["{seed} build"],
    "max_pages": 1,
}


class PlanAndNormalizeTests(unittest.TestCase):
    def test_plan_lists_actual_terms_sources_and_budget_offline(self):
        with mock.patch("socket.socket", side_effect=AssertionError("预览不得建立网络连接")):
            plan = yt.plan_terms({**MULTI, "seed_terms": ["Jig", "jig", "shelf"]})
        self.assertEqual(plan["mode"], "multi")
        self.assertEqual([t["term"] for t in plan["terms"]], ["Jig", "shelf", "Jig build", "shelf build"])
        self.assertEqual(plan["duplicates_removed"], 0)
        self.assertEqual(plan["generated_count"], 4)
        self.assertEqual(plan["budget"], {
            "search_requests_max": 4, "channels_requests_max": 4, "requests_max_total": 8, "videos_max": 200,
        })
        self.assertEqual(plan["query_params"]["terms"], ["Jig", "shelf", "Jig build", "shelf build"])

    def test_seed_equal_to_expansion_counts_as_duplicate_with_both_sources(self):
        plan = yt.plan_terms({"seed_terms": ["jig"], "expansion_rules": ["{seed}"], "max_pages": 2})
        self.assertEqual(plan["term_count"], 1)
        self.assertEqual(plan["duplicates_removed"], 1)
        self.assertEqual(plan["terms"][0]["sources"], ["种子词", "规则 {seed}"])
        self.assertEqual(plan["budget"]["requests_max_total"], 4)

    def test_legacy_single_query_plan_keeps_old_params(self):
        plan = yt.plan_terms({"query": "DIY jig", "max_pages": 1})
        self.assertEqual(plan["mode"], "single")
        self.assertEqual(plan["query_params"], {"query": "DIY jig", "max_pages": 1})
        self.assertEqual(plan["budget"]["requests_max_total"], 2)
        norm = yt.normalize_filters({"query": "DIY jig"})
        self.assertEqual(norm["seed_terms"], [])
        self.assertEqual(norm["expansion_rules"], [])

    def test_invalid_configs_rejected(self):
        cases = [
            ({**MULTI, "query": "old"}, "不能同时填写"),
            ({"expansion_rules": ["{seed} build"], "max_pages": 1}, "至少提供一个种子词"),
            ({"seed_terms": ["jig"], "expansion_rules": ["build plans"], "max_pages": 1}, "扩展规则"),
            ({"seed_terms": ["jig"], "expansion_rules": ["{seed} {other}"], "max_pages": 1}, "扩展规则"),
            ({"seed_terms": ["a%d" % i for i in range(9)], "max_pages": 1}, "最多 8 项"),
            ({"max_pages": 1}, "请填写 YouTube 搜索关键词"),
        ]
        for filters, fragment in cases:
            with self.subTest(filters=filters):
                with self.assertRaises(yt.YouTubeConfigError) as cm:
                    yt.plan_terms(filters)
                self.assertIn(fragment, str(cm.exception))
        many = {"seed_terms": ["a%d" % i for i in range(8)], "expansion_rules": ["%d {seed}" % i for i in range(8)], "max_pages": 1}
        with self.assertRaises(yt.YouTubeConfigError) as cm:
            yt.plan_terms(many)
        self.assertIn("超过上限 40", str(cm.exception))


class MultiTermFetchTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._td.name)
        self.key_file = self.tmp_path / "key.txt"
        self.key_file.write_text("SYNTH-KEY\n", encoding="utf-8")

    def tearDown(self):
        self._td.cleanup()

    def _fetch(self, opener, filters=None, **kw):
        return yt.fetch_youtube_public(
            filters or MULTI, key_file=str(self.key_file), opener=opener, queried_at="2026-12-06T10:00:00Z", **kw
        )

    def test_merge_keeps_hit_terms_links_and_times(self):
        opener = _TermOpener(
            {
                "woodworking jig": {"items": [_video("v1", "UC-A"), _video("v2", "UC-A"), _video("v3", "UC-B")]},
                "木工夹具": {"items": [_video("v2", "UC-A"), _video("v4", "UC-C")]},
                "woodworking jig build": {"items": [_video("v3", "UC-B"), _video("v5", "UC-C")]},
                "木工夹具 build": {"items": []},
            },
            [_channel("UC-A"), _channel("UC-B", country="JP"), _channel("UC-C")],
        )
        snap = self._fetch(opener)
        self.assertTrue(snap["complete"])
        self.assertEqual(snap["schema_version"], "youtube-public-v2")
        self.assertEqual(opener.search_terms(), ["woodworking jig", "木工夹具", "woodworking jig build", "木工夹具 build"])
        self.assertEqual(snap["api_calls"], {"search_list": 4, "channels_list": 1})
        self.assertEqual(snap["unique_channels"], 3)
        self.assertEqual(snap["unique_videos"], 5)
        self.assertEqual(snap["cross_term_videos"], 2)
        self.assertEqual(snap["duplicate_video_hits"], 2)
        by_cid = {c["channel_id"]: c for c in snap["channels"]}
        # 同频道不同视频都保留，频道记录命中词并集
        self.assertEqual([v["video_id"] for v in by_cid["UC-A"]["matched_videos"]], ["v1", "v2"])
        self.assertEqual([v["video_id"] for v in by_cid["UC-C"]["matched_videos"]], ["v4", "v5"])
        self.assertEqual(by_cid["UC-A"]["matched_terms"], ["woodworking jig", "木工夹具"])
        self.assertEqual(by_cid["UC-A"]["channel_observed_at"], "2026-12-06T10:00:00Z")
        # 跨词同视频只保留一条，带全部命中词、来源链接与各词观察时间
        v2 = by_cid["UC-A"]["matched_videos"][1]
        self.assertEqual(v2["matched_terms"], ["woodworking jig", "木工夹具"])
        self.assertEqual(v2["observed_at"], {"woodworking jig": "2026-12-06T10:00:00Z", "木工夹具": "2026-12-06T10:00:00Z"})
        self.assertEqual(v2["source_url"], "https://www.youtube.com/watch?v=v2")
        self.assertEqual(v2["source"], "youtube search.list")
        self.assertEqual([t["status"] for t in snap["terms"]], ["ok"] * 4)
        self.assertEqual([t["video_hits"] for t in snap["terms"]], [3, 2, 2, 0])
        res = yt.evaluate_snapshot(snap, {**MULTI, "channel_country": ["US"]})
        self.assertEqual(res["complete"], True)
        self.assertEqual(res["counts"], {"hit": 2, "unknown": 0, "excluded": 1})
        self.assertIn("matched_terms", res["accounts"][0]["matched_videos"][0])

    def test_legacy_snapshot_shape_is_unchanged(self):
        opener = _TermOpener(
            {"DIY jig": {"items": [_video("v1", "UC-A"), _video("v2", "UC-A")]}, "next": {"items": []}},
            [_channel("UC-A")],
        )
        snap = self._fetch(opener, {"query": "DIY jig", "max_pages": 1})
        self.assertEqual(snap["schema_version"], "youtube-public-v1")
        self.assertNotIn("terms", snap)
        self.assertNotIn("complete", snap)
        self.assertEqual(snap["query_params"], {"query": "DIY jig", "max_pages": 1})
        video = snap["channels"][0]["matched_videos"][0]
        self.assertEqual(set(video), {"video_id", "title", "published_at", "url", "description"})
        self.assertNotIn("channel_observed_at", snap["channels"][0])
        self.assertEqual(snap["duplicate_video_hits"], 1)
        self.assertEqual(snap["api_calls"], {"search_list": 1, "channels_list": 1})

    def test_api_error_on_one_term_continues_and_marks_incomplete(self):
        opener = _TermOpener(
            {
                "woodworking jig": {"items": [_video("v1", "UC-A")]},
                "木工夹具": _http_error(400, "invalidQuery"),
                "woodworking jig build": {"items": [_video("v3", "UC-B")]},
                "木工夹具 build": {"items": []},
            },
            [_channel("UC-A"), _channel("UC-B")],
        )
        snap = self._fetch(opener)
        self.assertFalse(snap["complete"])
        self.assertEqual(snap["failed_terms"], ["木工夹具"])
        self.assertEqual(snap["skipped_terms"], [])
        self.assertEqual([t["status"] for t in snap["terms"]], ["ok", "failed", "ok", "ok"])
        self.assertEqual(snap["terms"][1]["kind"], "http_error")
        self.assertEqual(snap["terms"][1]["status_code"], 400)
        self.assertEqual(opener.search_terms(), ["woodworking jig", "木工夹具", "woodworking jig build", "木工夹具 build"])

    def test_quota_exceeded_stops_later_terms_and_channel_requests(self):
        opener = _TermOpener(
            {
                "woodworking jig": {"items": [_video("v1", "UC-A")]},
                "木工夹具": _http_error(403, "quotaExceeded"),
                "woodworking jig build": {"items": [_video("v3", "UC-B")]},
                "木工夹具 build": {"items": [_video("v5", "UC-C")]},
            },
            [_channel("UC-A"), _channel("UC-B"), _channel("UC-C")],
        )
        snap = self._fetch(opener)
        # 命中配额用尽后：后续词的 search.list 与全部 channels.list 都不再发出
        self.assertTrue(snap["channels"][0]["channel_missing"])
        self.assertEqual(opener.search_terms(), ["woodworking jig", "木工夹具"])
        self.assertEqual(opener.count("/channels"), 0)
        self.assertEqual(len(opener.calls), 2)
        failed = snap["terms"][1]
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["kind"], "quota_exceeded")
        self.assertEqual(failed["status_code"], 403)
        self.assertIn("配额已用尽", failed["error"])
        # 未查的词记为「未执行」，不是零命中的成功词
        self.assertEqual([t["status"] for t in snap["terms"]], ["ok", "failed", "skipped", "skipped"])
        self.assertEqual(snap["skipped_terms"], ["woodworking jig build", "木工夹具 build"])
        self.assertEqual([t["term"] for t in snap["terms"] if t["status"] == "ok"], ["woodworking jig"])
        self.assertFalse(snap["complete"])
        self.assertEqual(snap["unique_channels"], 1)

    def test_ordinary_403_is_not_treated_as_quota_stop(self):
        opener = _TermOpener(
            {
                "woodworking jig": {"items": [_video("v1", "UC-A")]},
                "木工夹具": _http_error(403, "forbidden"),
                "woodworking jig build": {"items": []},
                "木工夹具 build": {"items": []},
            },
            [_channel("UC-A")],
        )
        snap = self._fetch(opener)
        self.assertEqual(snap["terms"][1]["kind"], "http_error")
        self.assertEqual(snap["skipped_terms"], [])
        self.assertEqual(opener.search_terms(), ["woodworking jig", "木工夹具", "woodworking jig build", "木工夹具 build"])

    def test_quota_exceeded_on_channels_list_still_raises(self):
        opener = _TermOpener(
            {"woodworking jig": {"items": [_video("v1", "UC-A")]}, "木工夹具": {"items": []},
             "woodworking jig build": {"items": []}, "木工夹具 build": {"items": []}},
            [],
        )
        real_open = opener.open

        def _open(req, timeout=20.0):
            if req.full_url.endswith("/channels") or "/channels?" in req.full_url:
                raise _http_error(403, "quotaExceeded")
            return real_open(req, timeout=timeout)

        opener.open = _open
        with self.assertRaises(yt.YouTubeFetchError) as cm:
            self._fetch(opener)
        self.assertEqual(cm.exception.kind, "quota_exceeded")
        self.assertEqual(opener.search_terms(), ["woodworking jig", "木工夹具", "woodworking jig build", "木工夹具 build"])

    def test_network_error_stops_remaining_terms(self):
        opener = _TermOpener(
            {
                "woodworking jig": {"items": [_video("v1", "UC-A")]},
                "木工夹具": urllib.error.URLError("synthetic offline"),
            },
            [_channel("UC-A")],
        )
        snap = self._fetch(opener)
        self.assertEqual(snap["failed_terms"], ["木工夹具"])
        self.assertEqual(snap["skipped_terms"], ["woodworking jig build", "木工夹具 build"])
        self.assertEqual(opener.search_terms(), ["woodworking jig", "木工夹具"])
        self.assertEqual(snap["unique_channels"], 1)

    def test_legacy_query_still_raises_on_api_error(self):
        opener = _TermOpener({"DIY jig": _http_error(500)}, [])
        with self.assertRaises(yt.YouTubeFetchError) as cm:
            self._fetch(opener, {"query": "DIY jig", "max_pages": 1})
        self.assertEqual(cm.exception.kind, "http_error")

    def test_resume_refetches_only_unfinished_terms_and_keeps_earlier_expiry(self):
        failing = _TermOpener(
            {
                "woodworking jig": {"items": [_video("v1", "UC-A")]},
                "木工夹具": _http_error(400),
                "woodworking jig build": {"items": [_video("v3", "UC-B")]},
                "木工夹具 build": {"items": []},
            },
            [_channel("UC-A"), _channel("UC-B")],
        )
        partial = self._fetch(failing)
        partial["expires_at"] = "2026-12-20T10:00:00Z"
        healed = _TermOpener(
            {
                "木工夹具": {"items": [_video("v1", "UC-A"), _video("v9", "UC-D")]},
            },
            [_channel("UC-A"), _channel("UC-D")],
        )
        resumed = self._fetch(healed, resume_from=partial)
        self.assertEqual(healed.search_terms(), ["木工夹具"])
        # 只为新出现的频道调用 channels.list；已成功词的频道信息沿用原记录
        self.assertEqual(healed.count("/channels"), 1)
        self.assertEqual(healed.calls[-1]["params"]["id"], "UC-D")
        self.assertTrue(resumed["complete"])
        self.assertEqual(resumed["reused_terms"], ["woodworking jig", "woodworking jig build", "木工夹具 build"])
        self.assertEqual(resumed["api_calls"], {"search_list": 1, "channels_list": 1})
        self.assertEqual([c["channel_id"] for c in resumed["channels"]], ["UC-A", "UC-D", "UC-B"])
        v1 = resumed["channels"][0]["matched_videos"][0]
        self.assertEqual(v1["matched_terms"], ["woodworking jig", "木工夹具"])
        self.assertEqual(v1["observed_at"]["woodworking jig"], "2026-12-06T10:00:00Z")
        # 复用的命中来自更早的观察：新快照到期时间不晚于原快照
        self.assertEqual(resumed["expires_at"], "2026-12-20T10:00:00Z")

    def test_resume_rejects_changed_terms_or_complete_snapshot(self):
        opener = _TermOpener(
            {"woodworking jig": {"items": []}, "木工夹具": _http_error(400),
             "woodworking jig build": {"items": []}, "木工夹具 build": {"items": []}},
            [],
        )
        partial = self._fetch(opener)
        with self.assertRaises(yt.YouTubeConfigError):
            self._fetch(opener, {**MULTI, "seed_terms": ["woodworking jig", "其他"]}, resume_from=partial)
        with self.assertRaises(yt.YouTubeConfigError):
            self._fetch(opener, {**MULTI, "max_pages": 2}, resume_from=partial)
        complete = dict(partial, complete=True)
        with self.assertRaises(yt.YouTubeConfigError):
            self._fetch(opener, resume_from=complete)
        with self.assertRaises(yt.YouTubeConfigError):
            self._fetch(opener, {"query": "DIY jig", "max_pages": 1}, resume_from=partial)


class MultiTermWorkbenchTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._td.name)
        self.project_dir = Path(__file__).resolve().parent.parent
        key_file = self.tmp_path / "key.txt"
        key_file.write_text("SYNTH-KEY\n", encoding="utf-8")

        class _Shared(_TermOpener):
            def open(self, req, timeout=20.0):
                return state["opener"].open(req, timeout=timeout)

        state = {"opener": None}
        self._state = state
        self._Shared = _Shared
        self.wb = workbench.WorkbenchStore(
            self.tmp_path / "wb.sqlite", self.project_dir,
            youtube_api_key_file=str(key_file), youtube_opener=_Shared({}, []),
        )
        store = webstore.Store(self.project_dir / "fixtures" / "web-demo", "replay")
        store.startup()
        self.app = web.App(store, workbench=self.wb)
        self.host = "127.0.0.1:8917"
        self.headers = {"Origin": f"http://{self.host}", "Content-Type": "application/x-www-form-urlencoded"}

    def tearDown(self):
        self._td.cleanup()

    def _post(self, path, data):
        return self.app.post(path, self.host, urllib.parse.urlencode(data).encode("utf-8"), self.headers)

    def _form(self, **extra):
        return {
            "path_type": "creator", "name": "多关键词木工夹具", "source_id": "youtube-public-api",
            "purpose": "creator_scouting", "yt_fields_present": "1", "yt_max_pages": "1",
            "yt_seed_terms": "woodworking jig\n木工夹具", "yt_expansion_rules": "{seed} build", **extra,
        }

    def _create(self, **extra):
        status, _, _ = self._post("/scouts", self._form(**extra))
        self.assertEqual(status, 303)
        return self.wb.list_scouts()[0]

    def _use(self, pages_by_term, channels=()):
        self._state["opener"] = _TermOpener(pages_by_term, list(channels))
        return self._state["opener"]

    def _sql(self, query):
        with contextlib.closing(sqlite3.connect(self.tmp_path / "wb.sqlite")) as conn:
            return conn.execute(query).fetchone()[0]

    def test_edit_page_prefills_saved_terms_as_text(self):
        opener = self._use({}, [])
        scout = self._create()
        html = self.app.get(f"/scouts/{scout['scout_id']}/edit", self.host)[2].decode("utf-8")
        seeds = re.search(r'name="yt_seed_terms"[^>]*>(.*?)</textarea>', html, re.S).group(1)
        rules = re.search(r'name="yt_expansion_rules"[^>]*>(.*?)</textarea>', html, re.S).group(1)
        self.assertEqual((seeds, rules), ("woodworking jig\n木工夹具", "{seed} build"))
        self.assertNotIn("{e(", html)  # 回归：扩展规则框曾预填未求值的模板文本
        status, _, body = self._post(f"/scouts/{scout['scout_id']}/preview-youtube-terms", self._form())
        self.assertEqual((status, 'id="youtube-terms-plan"' in body.decode("utf-8")), (200, True))

    def test_offline_terms_preview_makes_no_requests_and_saves_nothing(self):
        opener = self._use({}, [])
        with mock.patch("socket.socket", side_effect=AssertionError("预览不得建立网络连接")):
            status, _, body = self._post("/scouts/preview-youtube-terms", self._form())
        html = body.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn('id="youtube-terms-plan"', html)
        self.assertIn("合计 ≤ <strong>8</strong> 次", html)
        self.assertIn("<code>woodworking jig build</code>", html)
        assert_balanced_html(self, html)
        self.assertEqual(opener.calls, [])
        self.assertEqual(self._sql("SELECT COUNT(*) FROM source_requests"), 0)
        self.assertEqual(self._sql("SELECT COUNT(*) FROM youtube_snapshots"), 0)
        self.assertEqual(self._sql("SELECT COUNT(*) FROM runs"), 0)
        bad_status, _, bad_body = self._post("/scouts/preview-youtube-terms", self._form(yt_query="old"))
        self.assertIn('id="youtube-terms-plan-error"', bad_body.decode("utf-8"))
        self.assertEqual(self._sql("SELECT COUNT(*) FROM source_requests"), 0)

    def test_saved_version_records_terms_and_run_reports_them(self):
        opener = self._use(
            {"woodworking jig": {"items": [_video("v1", "UC-A"), _video("v2", "UC-A")]},
             "木工夹具": {"items": [_video("v2", "UC-A"), _video("v3", "UC-B")]},
             "woodworking jig build": {"items": []}, "木工夹具 build": {"items": []}},
            [_channel("UC-A"), _channel("UC-B")],
        )
        scout = self._create()
        ver = self.wb.get_version(scout["latest_version_id"])
        saved = ver["config"]["screening"]["youtube_discovery"]
        self.assertEqual(saved["seed_terms"], ["woodworking jig", "木工夹具"])
        self.assertEqual(saved["expansion_rules"], ["{seed} build"])
        self.assertEqual(saved["query"], "")
        run = self.wb.start_run(scout["scout_id"], trigger_kind="manual", sync=True)
        self.assertEqual(run["status"], "succeeded", run.get("error_message"))
        self.assertEqual(run["summary"]["multi_term"], True)
        self.assertTrue(run["summary"]["terms_complete"])
        self.assertEqual([t["term"] for t in run["summary"]["terms"]], ["woodworking jig", "木工夹具", "woodworking jig build", "木工夹具 build"])
        self.assertEqual(run["summary"]["cross_term_videos"], 1)
        self.assertEqual(run["summary"]["api_calls"], {"search_list": 4, "channels_list": 1})
        self.assertEqual(run["items"][0]["evidence_count"], 2)
        status, _, body = self.app.get(f"/runs/{run['run_id']}", self.host)
        html = body.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn('id="youtube-run-terms"', html)
        self.assertIn("4 / 4 个词成功", html)
        self.assertIn("命中词：woodworking jig、木工夹具", html)
        self.assertIn("种子词：<strong>woodworking jig、木工夹具</strong>", html)
        assert_balanced_html(self, html)
        self.assertNotIn("btn-youtube-retry-words", html)
        self.assertEqual(len(opener.calls), 5)

    def test_same_input_rerun_reuses_snapshot_without_new_requests(self):
        self._use({"woodworking jig": {"items": [_video("v1", "UC-A")]}, "木工夹具": {"items": []},
                   "woodworking jig build": {"items": []}, "木工夹具 build": {"items": []}}, [_channel("UC-A")])
        scout = self._create()
        run1 = self.wb.start_run(scout["scout_id"], trigger_kind="manual", sync=True)
        calls = len(self._state["opener"].calls)
        run2 = self.wb.start_run(scout["scout_id"], trigger_kind="manual", sync=True)
        self.assertTrue(run2["summary"]["reused_snapshot"])
        self.assertEqual(run2["summary"]["snapshot_id"], run1["summary"]["snapshot_id"])
        self.assertEqual([i["item_key"] for i in run2["items"]], [i["item_key"] for i in run1["items"]])
        self.assertEqual(len(self._state["opener"].calls), calls)
        self.assertEqual(self._sql("SELECT COUNT(*) FROM youtube_snapshots"), 1)

    def test_condition_change_does_not_reuse_old_snapshot_and_is_explained(self):
        self._use({"woodworking jig": {"items": [_video("v1", "UC-A")]}, "木工夹具": {"items": []},
                   "woodworking jig build": {"items": []}, "木工夹具 build": {"items": []},
                   "jig": {"items": [_video("v7", "UC-A")]}, "jig build": {"items": []}},
            [_channel("UC-A")])
        scout = self._create()
        run1 = self.wb.start_run(scout["scout_id"], trigger_kind="manual", sync=True)
        status, _, _ = self._post(f"/scouts/{scout['scout_id']}/versions", {
            **self._form(yt_seed_terms="jig"), "base_version_id": scout["latest_version_id"],
        })
        self.assertEqual(status, 303)
        self.assertNotEqual(self.wb.get_scout(scout["scout_id"])["latest_version_id"], scout["latest_version_id"])
        run2 = self.wb.start_run(scout["scout_id"], trigger_kind="manual", sync=True)
        self.assertEqual(run2["status"], "succeeded", run2.get("error_message"))
        self.assertFalse(run2["summary"]["reused_snapshot"])
        self.assertNotEqual(run2["summary"]["snapshot_id"], run1["summary"]["snapshot_id"])
        self.assertEqual([t["term"] for t in run2["summary"]["terms"]], ["jig", "jig build"])
        self.assertEqual(self._state["opener"].search_terms()[-2:], ["jig", "jig build"])
        compare = workbench.compare_runs(
            run1, run2, self.wb.get_version(run1["version_id"]), self.wb.get_version(run2["version_id"])
        )
        text = json.dumps(compare, ensure_ascii=False)
        changes = [c for c in compare["config_changes"] if c["field"] == "youtube_discovery"]
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["before"]["seed_terms"], ["woodworking jig", "木工夹具"])
        self.assertEqual(changes[0]["after"]["seed_terms"], ["jig"])
        self.assertEqual(changes[0]["label"], "初筛规则 · YouTube 查询与筛选条件")

    def test_partial_failure_is_not_a_list_and_retry_refetches_only_failed_terms(self):
        opener = self._use(
            {"woodworking jig": {"items": [_video("v1", "UC-A")]},
             "木工夹具": _http_error(400, "invalidQuery"),
             "woodworking jig build": {"items": [_video("v3", "UC-B")]},
             "木工夹具 build": {"items": []}},
            [_channel("UC-A"), _channel("UC-B")],
        )
        scout = self._create()
        # 运行线程内的失败落在运行记录上：状态 failed，不产出名单
        failed_by_engine = self.wb.start_run(scout["scout_id"], trigger_kind="manual", sync=True)
        self.assertEqual(failed_by_engine["status"], "failed")
        message = failed_by_engine["error_message"]
        self.assertIn("1 个关键词查询失败（木工夹具）", message)
        self.assertIn("已保留 3 个成功关键词的命中", message)
        failed_run = self.wb.list_runs(scout_id=scout["scout_id"])[0]
        self.assertEqual(failed_run["status"], "failed")
        self.assertEqual((failed_run.get("items") or []), [])
        self.assertEqual(self._sql("SELECT COUNT(*) FROM youtube_snapshots"), 1)
        snap_id = failed_run["input_ref"][len("yt-snap:"):]
        # 未完成快照不能当完整数据：显式重跑被拒绝，普通运行也不复用它
        rejected = self.wb.start_run(
            scout["scout_id"], trigger_kind="manual", input_override=f"yt-snap:{snap_id}", sync=True
        )
        self.assertEqual(rejected["status"], "failed")
        self.assertIn("不完整数据", rejected["error_message"])
        self.assertEqual(rejected.get("items") or [], [])
        self.assertEqual(
            self.wb.find_reusable_youtube_snapshot(
                scout["scout_id"], yt.canonical_query_params(MULTI), source_id="youtube-public-api"
            ),
            None,
        )
        status, _, body = self.app.get(f"/runs/{failed_run['run_id']}", self.host)
        html = body.decode("utf-8")
        self.assertIn('id="youtube-partial-block"', html)
        self.assertIn("id=\"btn-youtube-retry-words\"", html)
        assert_balanced_html(self, html)

        # 页面「重试失败词」：只补查失败的那一个词
        healed = _TermOpener({"木工夹具": {"items": [_video("v1", "UC-A"), _video("v9", "UC-C")]}}, [_channel("UC-C")])
        self._state["opener"] = healed
        status, _, loc = self._post(f"/scouts/{scout['scout_id']}/youtube-retry-words", {"run_id": failed_run["run_id"]})
        self.assertEqual(status, 303)
        retry_run_id = (loc.decode() if isinstance(loc, bytes) else str(loc)).split("/runs/")[1].split("?")[0]
        retried = self.wb.get_run(retry_run_id)
        self.assertEqual(retried["status"], "succeeded", retried.get("error_message"))
        self.assertTrue(retried["summary"]["terms_complete"])
        self.assertEqual(healed.search_terms(), ["木工夹具"])
        self.assertEqual(len(healed.calls), 2)
        self.assertEqual(retried["summary"]["reused_terms"], ["woodworking jig", "woodworking jig build", "木工夹具 build"])
        self.assertEqual(retried["summary"]["api_calls"], {"search_list": 1, "channels_list": 1})
        self.assertEqual(sorted(i["buyer_id"] for i in retried["items"]), ["UC-A", "UC-B", "UC-C"])
        self.assertEqual(self._sql("SELECT COUNT(*) FROM youtube_snapshots"), 2)
        html = self.app.get(f"/runs/{retry_run_id}", self.host)[2].decode("utf-8")
        self.assertIn("沿用续查前的命中与观察时间", html)
        self.assertNotIn("id=\"btn-youtube-retry-words\"", html)
        # 重试成功后再普通运行：复用新的完整快照
        self.assertEqual(opener.count("/search"), 4)

    def test_run_quota_exceeded_fails_without_list_and_retry_only_queries_unfinished(self):
        opener = self._use(
            {"woodworking jig": {"items": [_video("v1", "UC-A")]},
             "木工夹具": _http_error(403, "quotaExceeded"),
             "woodworking jig build": {"items": [_video("v3", "UC-B")]},
             "木工夹具 build": {"items": []}},
            [_channel("UC-A"), _channel("UC-B")],
        )
        scout = self._create()
        run = self.wb.start_run(scout["scout_id"], trigger_kind="manual", sync=True)
        self.assertEqual(run["status"], "failed")
        self.assertIn("1 个关键词查询失败（木工夹具）", run["error_message"])
        self.assertIn("2 个关键词未执行", run["error_message"])
        snap_id = run["input_ref"][len("yt-snap:"):]
        partial = self.wb.get_youtube_snapshot(snap_id)["payload"]
        self.assertEqual(partial["terms"][1]["error"], "配额已用尽，已停止后续关键词与频道详情请求，未执行的词不计为零命中。"
                         + partial["terms"][1]["error"].split("。", 1)[1])
        self.assertIn("配额已用尽", partial["terms"][1]["error"])
        # 占位频道在续查时重新取详情
        self.assertTrue(partial["channels"][0]["channel_missing"])
        # 真实发出的请求：search.list 2 次，channels.list 0 次
        self.assertEqual(opener.search_terms(), ["woodworking jig", "木工夹具"])
        self.assertEqual(opener.count("/channels"), 0)
        self.assertEqual(len(opener.calls), 2)
        self.assertEqual(run.get("items") or [], [])
        html = self.app.get(f"/runs/{run['run_id']}", self.host)[2].decode("utf-8")
        self.assertIn("未执行", html)
        self.assertNotIn("4 / 4 个词成功", html)
        assert_balanced_html(self, html)
        # 续查只补查失败与未执行的 3 个词，已成功的词不再请求
        healed = _TermOpener(
            {"木工夹具": {"items": [_video("v2", "UC-A")]},
             "woodworking jig build": {"items": [_video("v3", "UC-B")]},
             "木工夹具 build": {"items": []}},
            [_channel("UC-A"), _channel("UC-B")],
        )
        self._state["opener"] = healed
        status, _, loc = self._post(
            f"/scouts/{scout['scout_id']}/youtube-retry-words", {"run_id": run["run_id"]}
        )
        self.assertEqual(status, 303)
        retried = self.wb.get_run((loc.decode() if isinstance(loc, bytes) else str(loc)).split("/runs/")[1].split("?")[0])
        self.assertEqual(retried["status"], "succeeded", retried.get("error_message"))
        self.assertEqual(healed.search_terms(), ["木工夹具", "woodworking jig build", "木工夹具 build"])
        self.assertEqual(healed.count("/channels"), 1)
        self.assertEqual(sorted(i["buyer_id"] for i in retried["items"]), ["UC-A", "UC-B"])
        self.assertFalse(any(i["matched_values"]["subscribers_status"] == "not_provided" for i in retried["items"]))
        self.assertEqual(retried["summary"]["reused_terms"], ["woodworking jig"])

    def test_generic_retry_of_partial_failure_resumes_instead_of_rejecting(self):
        self._use(
            {"woodworking jig": {"items": [_video("v1", "UC-A")]}, "木工夹具": _http_error(400),
             "woodworking jig build": {"items": []}, "木工夹具 build": {"items": []}},
            [_channel("UC-A")],
        )
        scout = self._create()
        failed_by_engine = self.wb.start_run(scout["scout_id"], trigger_kind="manual", sync=True)
        self.assertEqual(failed_by_engine["status"], "failed")
        failed_run = self.wb.list_runs(scout_id=scout["scout_id"])[0]
        healed = _TermOpener({"木工夹具": {"items": [_video("v5", "UC-A")]}}, [])
        self._state["opener"] = healed
        retried = self.wb.retry_run(failed_run["run_id"], sync=True)
        self.assertEqual(retried["status"], "succeeded", retried.get("error_message"))
        self.assertEqual(healed.search_terms(), ["木工夹具"])
        self.assertEqual(retried["summary"]["reused_terms"], ["woodworking jig", "woodworking jig build", "木工夹具 build"])

    def test_quota_stop_mid_run_blocks_and_saves_nothing(self):
        opener = self._use(
            {"woodworking jig": {"items": [_video("v1", "UC-A")]}, "木工夹具": {"items": [_video("v2", "UC-B")]},
             "woodworking jig build": {"items": []}, "木工夹具 build": {"items": []}},
            [_channel("UC-A"), _channel("UC-B")],
        )
        scout = self._create()
        self.wb.update_source("youtube-public-api", rate_limit_per_hour=2)
        run = self.wb.start_run(scout["scout_id"], trigger_kind="manual", sync=True)
        self.assertEqual(run["status"], "blocked")
        self.assertEqual(opener.search_terms(), ["woodworking jig", "木工夹具"])
        self.assertEqual(opener.count("/channels"), 0)
        self.assertEqual(self._sql("SELECT COUNT(*) FROM youtube_snapshots"), 0)
        self.assertEqual(self._sql("SELECT COUNT(*) FROM source_requests"), 2)
        self.assertIn("已成功发出 2 次", run["error_message"])
        self.assertIn("search.list 2", run["error_message"])
        self.assertEqual(run["ingest_channel"], "blocked_mid_fetch")
        # 配额恢复后重试：从头查询全部词，不依赖未保存的部分结果
        self.wb.update_source("youtube-public-api", rate_limit_per_hour=60)
        rerun = self.wb.retry_run(run["run_id"], sync=True)
        self.assertEqual(rerun["status"], "succeeded", rerun.get("error_message"))
        self.assertEqual(opener.search_terms(), ["woodworking jig", "木工夹具", "woodworking jig", "木工夹具", "woodworking jig build", "木工夹具 build"])

    def test_plan_block_reports_quota_shortfall(self):
        self.wb.update_source("youtube-public-api", rate_limit_per_hour=6)
        resp = self.wb.plan_youtube_terms("youtube-public-api", filters={**MULTI, "seed_terms": ["a", "b", "c", "d", "e"]})
        self.assertTrue(resp["offline"])
        self.assertFalse(resp["quota"]["covers_budget"])
        self.assertEqual(resp["quota"]["shortfall"], 14)
        html = render_terms_plan_block(resp)
        self.assertIn("缺 14 次", html)
        self.assertEqual(self._sql("SELECT COUNT(*) FROM source_requests"), 0)

    def test_run_block_and_partial_block_render_nothing_for_other_runs(self):
        self.assertEqual(render_run_block({"summary": {}, "connector": "other"}), "")
        self.assertEqual(
            render_run_block({"summary": {}, "connector": yt.CONNECTOR, "input_ref": "https://www.googleapis.com/youtube/v3"}),
            "",
        )


if __name__ == "__main__":
    unittest.main()
