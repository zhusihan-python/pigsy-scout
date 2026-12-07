"""合成样例的查询口径：不经过 HTTP，直接核对纯函数。"""

from __future__ import annotations

import unittest
from datetime import datetime, timezone

from api import demo


def ids(**query) -> list[str]:
    return [item["id"] for item in demo.list_opportunities(page_size=100, **query)["items"]]


class SampleTest(unittest.TestCase):
    def test_sample_has_at_least_24_rows_with_unique_ids_and_valid_values(self):
        self.assertGreaterEqual(len(demo.OPPORTUNITIES), 24)
        self.assertEqual(len({row["id"] for row in demo.OPPORTUNITIES}), len(demo.OPPORTUNITIES))
        for row in demo.OPPORTUNITIES:
            self.assertEqual(sorted(k for k in row if not k.startswith("_")),
                             ["created_at", "id", "path_type", "status", "summary", "title"])
            self.assertIn(row["path_type"], demo.PATH_TYPES)
            self.assertIn(row["status"], demo.STATUSES)
            self.assertTrue(row["title"] and row["summary"] and row["id"])
        for status in demo.STATUSES:
            self.assertTrue(any(r["status"] == status for r in demo.OPPORTUNITIES), status)
        for path_type in demo.PATH_TYPES:
            self.assertTrue(any(r["path_type"] == path_type for r in demo.OPPORTUNITIES), path_type)

    def test_every_scout_in_sample_is_declared(self):
        declared = {s["id"] for s in demo.SCOUTS}
        self.assertTrue({r["_scout_id"] for r in demo.OPPORTUNITIES} <= declared)


class BeijingDayTest(unittest.TestCase):
    def test_today_is_the_beijing_calendar_day_of_as_of(self):
        self.assertEqual(demo.beijing_today().isoformat(), "2026-12-07")

    def test_day_boundary_is_16h_utc(self):
        # 北京 12 月 7 日 00:30 与 12 月 6 日 23:30 只差一小时，却分属两天。
        self.assertTrue(demo.is_today("2026-12-06T16:00:00Z"))
        self.assertTrue(demo.is_today("2026-12-07T01:59:59Z"))
        self.assertFalse(demo.is_today("2026-12-06T15:59:59Z"))
        self.assertFalse(demo.is_today("2026-12-07T16:00:00Z"))
        self.assertFalse(demo.is_today("2026-12-08T02:00:00Z"))

    def test_other_as_of_moves_the_window(self):
        earlier = datetime(2026, 12, 6, 2, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(demo.beijing_today(earlier).isoformat(), "2026-12-06")
        self.assertEqual(sum(1 for r in demo.OPPORTUNITIES if demo.is_today(r["created_at"], earlier)), 10)
        self.assertEqual(sum(1 for r in demo.OPPORTUNITIES if demo.is_today(r["created_at"])), 6)


class SortingTest(unittest.TestCase):
    def test_created_at_ties_break_by_id_ascending_in_both_orders(self):
        # 019 与 020 入池时间相同、标题相同。
        for order in ("asc", "desc"):
            order_ids = ids(order=order)
            self.assertLess(order_ids.index("demo-opp-019"), order_ids.index("demo-opp-020"), order)

    def test_created_at_orders_match_parsed_timestamps(self):
        stamp = lambda i: i["created_at"]
        asc = demo.list_opportunities(page_size=100, order="asc")["items"]
        desc = demo.list_opportunities(page_size=100, order="desc")["items"]
        self.assertEqual([stamp(i) for i in asc], sorted(stamp(i) for i in demo.OPPORTUNITIES))
        self.assertEqual([stamp(i) for i in desc], sorted((stamp(i) for i in demo.OPPORTUNITIES), reverse=True))

    def test_title_sort_is_case_sensitive_code_point_order(self):
        titles = [i["title"] for i in demo.list_opportunities(page_size=100, sort="title", order="asc")["items"]]
        self.assertEqual(titles, sorted(titles))
        flipped = demo.list_opportunities(page_size=100, sort="title", order="desc")["items"]
        self.assertEqual([i["title"] for i in flipped], titles[::-1])

    def test_title_ties_break_by_id(self):
        got = ids(sort="title", order="desc")
        self.assertLess(got.index("demo-opp-019"), got.index("demo-opp-020"))


class FilterTest(unittest.TestCase):
    def test_filters_combine_and_total_counts_matches(self):
        got = demo.list_opportunities(path_type="creator", status="pending", active_only=True, today_only=True, page_size=100)
        self.assertTrue(got["items"])
        for item in got["items"]:
            self.assertEqual((item["path_type"], item["status"]), ("creator", "pending"))
        self.assertEqual(got["total"], len(got["items"]))

    def test_q_is_case_insensitive_and_matches_title_or_summary(self):
        self.assertEqual(ids(q="usb-c"), ["demo-opp-001"])
        self.assertEqual(ids(q=" 树莓派 "), ["demo-opp-019", "demo-opp-020"])
        self.assertEqual(ids(q="diy"), ids(q="DIY"))
        self.assertEqual(ids(q="diy"), ["demo-opp-004", "demo-opp-008", "demo-opp-017", "demo-opp-019", "demo-opp-020", "demo-opp-024", "demo-opp-028"])
        self.assertEqual(ids(q="暂定假设"), ["demo-opp-003", "demo-opp-008"])
        self.assertEqual(ids(q="不存在的关键词"), [])

    def test_blank_q_matches_everything(self):
        self.assertEqual(demo.list_opportunities(q="   ")["total"], len(demo.OPPORTUNITIES))


class PagingTest(unittest.TestCase):
    def test_pages_partition_the_whole_list_in_order(self):
        whole = ids()
        paged = [item for page in (1, 2, 3) for item in demo.list_opportunities(page=page, page_size=10)["items"]]
        self.assertEqual([i["id"] for i in paged], whole)
        last = demo.list_opportunities(page=3, page_size=10)
        self.assertEqual((last["total"], last["page"], last["page_size"], len(last["items"])), (30, 3, 10, 10))
        self.assertEqual(whole[20:], [i["id"] for i in last["items"]])

    def test_out_of_range_page_is_empty_and_keeps_total(self):
        for page in (4, 5, 10_000):
            got = demo.list_opportunities(page=page, page_size=10)
            self.assertEqual((got["items"], got["total"], got["page"], got["page_size"]), ([], 30, page, 10), page)

    def test_page_size_100_holds_everything(self):
        got = demo.list_opportunities(page=2, page_size=100)
        self.assertEqual((got["items"], got["total"], got["page"]), ([], 30, 2))


class OverviewTest(unittest.TestCase):
    def test_overview_agrees_with_opportunity_totals(self):
        data = demo.overview()
        total = lambda **q: demo.list_opportunities(page_size=100, **q)["total"]
        self.assertEqual(data["active_count"], total(active_only=True))
        self.assertEqual(data["new_today"], total(today_only=True))
        self.assertEqual(data["pending_count"], total(status="pending"))
        funnel = data["funnel"]
        self.assertEqual(funnel, {
            "entered": total(), "passed": total(status="passed") + total(status="verified"),
            "pending": total(status="pending"), "rejected": total(status="rejected"), "verified": total(status="verified"),
        })
        self.assertEqual(funnel["passed"] + funnel["pending"] + funnel["rejected"], funnel["entered"])
        self.assertEqual(funnel["entered"] - funnel["rejected"], data["active_count"])

    def test_tasks_derive_from_non_rejected_opportunities(self):
        data = demo.overview()
        known = {r["id"] for r in demo.OPPORTUNITIES if r["status"] != "rejected"}
        self.assertEqual({t["id"] for t in data["tasks"]}, known)
        self.assertEqual(len(data["tasks"]), len(known))
        self.assertEqual(sum(1 for t in data["tasks"] if t["status"] == "open"), data["pending_count"])
        for task in data["tasks"]:
            self.assertEqual(sorted(task), ["due_date", "id", "status", "title"])

    def test_scouts_and_sources(self):
        data = demo.overview()
        self.assertEqual((data["active_scouts"], data["total_scouts"]), (4, 5))
        self.assertEqual([s["status"] for s in data["sources"]], ["ok", "degraded", "ok"])


if __name__ == "__main__":
    unittest.main()
