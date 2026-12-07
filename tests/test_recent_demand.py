"""近期求购扩样离线测试：仅看近几天发布的视频、聚合的近期筛选与证据核对入口（合成数据，零外联）。"""

from __future__ import annotations

import contextlib
import sqlite3
import unittest
from pathlib import Path

from pigsy_scout import pathb_aggregate as agg, web, webstore, youtube_discovery as yt
from tests import test_pathb_aggregate as _agg_tests
from tests.test_pathb_comments import _setup_workbench
from tests.test_youtube_discovery import _sample_opener

HOST = "127.0.0.1"
NOW = "2026-12-06T12:00:00Z"


class PublishedDaysTests(unittest.TestCase):
    def test_unsupported_or_non_integer_days_are_rejected(self):
        for raw in ("0", "-1", "366", "abc", "1.5", True):
            with self.subTest(raw=raw), self.assertRaises(yt.YouTubeConfigError):
                yt.normalize_filters({"query": "jig", "published_days": raw})

    def test_blank_means_unlimited_and_old_snapshot_params_unchanged(self):
        self.assertIsNone(yt.normalize_filters({"query": "jig"})["published_days"])
        self.assertEqual(yt.canonical_query_params({"query": "jig"}), {"query": "jig", "max_pages": 2})
        self.assertNotIn("published_days", yt.canonical_query_params({"query": "jig"}))

    def test_setting_is_bound_into_snapshot_params(self):
        with_days = yt.canonical_query_params({"query": "jig", "published_days": 90})
        self.assertEqual(with_days["published_days"], 90)
        self.assertNotEqual(with_days, yt.canonical_query_params({"query": "jig"}))

    def test_published_after_is_query_time_minus_days_in_utc(self):
        self.assertEqual(yt.published_after({"query": "jig", "published_days": 90}, "2026-12-06T18:26:24Z"),
                         "2026-09-07T18:26:24Z")
        self.assertEqual(yt.published_after({"query": "jig"}, "2026-12-06T18:26:24Z"), "")

    def test_request_carries_published_after_only_when_set(self):
        import tempfile

        def run(filters):
            opener = _sample_opener()
            with tempfile.TemporaryDirectory() as tmp:
                key = Path(tmp) / "key.txt"
                key.write_text("SYNTH-KEY\n")
                yt.fetch_youtube_public(filters, key_file=str(key), opener=opener, queried_at="2026-12-06T18:26:24Z")
            return [c["url"] for c in opener.calls if c["url"].split("?")[0].endswith("/search")]

        self.assertTrue(all("publishedAfter=2026-09-07T18%3A26%3A24Z" in u for u in run({"query": "jig", "published_days": 90})))
        self.assertFalse(any("publishedAfter" in u for u in run({"query": "jig"})))

    def test_edit_form_field_is_parsed_and_rendered(self):
        from pigsy_scout import youtube_discovery_ui as ui

        form = {"yt_fields_present": "1", "yt_query": "jig", "yt_published_days": "90"}
        parsed = ui.parse_filter_form(form)
        self.assertEqual(parsed["published_days"], "90")
        html = ui.render_filter_box({"query": "jig", "published_days": 90}, visible=True, preview_action="/x")
        self.assertIn('name="yt_published_days"', html)
        self.assertIn('value="90"', html)
        self.assertIn("仅看近几天", html)
        self.assertIn(("仅看近几天（视频发布时间）", "90"), ui.filters_summary({"query": "jig", "published_days": 90}))


class RecentWindowTests(unittest.TestCase):
    def test_both_ends_included_and_missing_or_bad_time_is_not_recent(self):
        f = agg.in_recent_window
        self.assertTrue(f("2026-12-06T18:00:00Z", "2026-12-06T18:00:00Z", 90))
        self.assertTrue(f("2026-09-07T18:00:00Z", "2026-12-06T18:00:00Z", 90))
        self.assertFalse(f("2026-09-07T17:59:59Z", "2026-12-06T18:00:00Z", 90))
        self.assertFalse(f("2026-12-06T18:00:01Z", "2026-12-06T18:00:00Z", 90))
        self.assertFalse(f("", "2026-12-06T18:00:00Z", 90))
        self.assertFalse(f("2026-11-01T00:00:00Z", "", 90))
        self.assertFalse(f("yesterday", "2026-12-06T18:00:00Z", 90))
        self.assertFalse(f("2026-11-01T00:00:00Z", "2026-12-06T18:00:00Z", 0))


class RecentFilterTests(unittest.TestCase):
    # 只借用夹具方法，不继承用例，避免把聚合套件重复跑一遍
    setUp = _agg_tests.AggregateTests.setUp
    tearDown = _agg_tests.AggregateTests.tearDown
    _add_run = _agg_tests.AggregateTests._add_run
    _add = _agg_tests.AggregateTests._add
    _lexicon = _agg_tests.AggregateTests._lexicon

    def _set_times(self, comment, published, analyzed=NOW):
        with contextlib.closing(sqlite3.connect(self.wb.db_path)) as conn, conn:
            conn.execute("UPDATE pathb_analyses SET signal_json=? WHERE comment_id=?",
                         ('{"published_at": "%s"}' % published, comment))
            conn.execute("UPDATE pathb_analyses SET analyzed_at=? WHERE comment_id=?", (analyzed, comment))

    def test_recent_filter_keeps_only_in_window_and_reports_counts(self):
        for n, cid in enumerate(("UC-A", "UC-B", "UC-C", "UC-D"), 1):
            self._add(f"v{n}", f"c{n}", "Where can I buy a storage jig?", cid=cid)
        self._set_times("c1", "2026-11-20T10:00:00Z")
        self._set_times("c2", "2026-09-07T12:00:00Z")   # 恰好 90 天，含边界
        self._set_times("c3", "2026-09-07T11:59:59Z")   # 早一天
        self._set_times("c4", "")                        # 缺发布时间
        full = self.svc.aggregate("scout-b1", now=NOW)
        self.assertEqual(full["totals"]["evidence"], 4)
        self.assertEqual(full["recent_filter"], 0)
        recent = self.svc.aggregate("scout-b1", now=NOW, recent_days=90)
        self.assertEqual([m["comment_id"] for g in recent["groups"] for m in g["members"]], ["c1", "c2"])
        self.assertEqual((recent["recent_before"], recent["recent_missing_time"]), (4, 1))
        # 意图与近期两个筛选可以叠加；分布仍按筛选前统计
        both = self.svc.aggregate("scout-b1", now=NOW, intent="purchase", recent_days=90)
        self.assertEqual(both["totals"]["evidence"], 2)
        self.assertEqual(both["by_intent"]["purchase"], full["by_intent"]["purchase"])

    def test_invalid_recent_days_is_rejected(self):
        for raw in (-1, "90", True, 3651):
            with self.subTest(raw=raw), self.assertRaises(agg.AggregateError):
                self.svc.aggregate("scout-b1", now=NOW, recent_days=raw)

    def test_page_has_recent_select_notice_and_evidence_links(self):
        self._add("v1", "c1", "storage jig please", cid="UC-A")
        self._add("v2", "c2", "storage jig please", cid="UC-B")
        self._set_times("c2", "2026-01-01T10:00:00Z")
        store = webstore.Store(Path(__file__).resolve().parents[1] / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web.App(store, workbench=self.wb)
        html = app.get("/pathb/aggregate?scout_id=scout-b1", HOST)[2].decode("utf-8")
        self.assertIn('name="recent_days"', html)
        self.assertNotIn('id="aggregate-recent-filter"', html)
        html = app.get("/pathb/aggregate?scout_id=scout-b1&recent_days=90", HOST)[2].decode("utf-8")
        self.assertIn('id="aggregate-recent-filter"', html)
        self.assertIn("向前 90 天内", html)
        self.assertIn("筛选前 2 条", html)
        self.assertIn('href="https://y.example/c/c1"', html)
        self.assertIn("发布 2026-11-20", html)
        self.assertNotIn('href="https://y.example/c/c2"', html)
        self.assertIn('<option value="90" selected>', html)
        status, _, body = app.get("/pathb/aggregate?scout_id=scout-b1&recent_days=45", HOST)
        self.assertEqual(status, 200)
        self.assertIn("近期筛选取值无效", body.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
