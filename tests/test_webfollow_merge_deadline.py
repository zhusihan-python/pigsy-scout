"""不同来源的两个任务归并后不重启时钟。仅使用内存合成记录。"""
import json
import unittest
from unittest.mock import MagicMock, patch

from pigsy_scout import webfollow, validation


POOL = "2026-10-01T00:00:00Z"
FIRST = "2026-10-02T00:00:00Z"
SECOND = "2026-10-03T00:00:00Z"
END = "2026-10-05T00:00:00Z"
LATE = "2026-10-05T00:00:01Z"
NOW = "2026-10-20T00:00:00Z"


class MergeDeadlineTest(unittest.TestCase):
    def check(self, advance_at, *, late, single=False):
        groups = [["fts:a", "fts:b"]]
        key = json.dumps(["fts:a", "R", "L"])
        lead = dict(first_pooled_at=POOL, sources=["fts"], scout_ids=["S"], scout_names={},
                    title="test", buyer="Buyer", opportunity_key="op", discoveries=[],
                    primary_run_id="r", primary_item_key="i")
        tasks = [dict(task_id=i, scope_key=json.dumps(["tender", "fts", name, "R", "L"]),
                      data_class="simulated", opened_at=POOL, due_at=NOW, quote_deadline_hours=72 if i == 1 else 96)
                 for i, name in enumerate(("a", "b"), 1)]
        if single:
            tasks = tasks[:1]
        confirm = dict(type="buyer_confirmation", role="buyer", organization="Buyer", spec="S",
                       quantity=10, evidence_ref="test://rfq")
        events = {
            1: [dict(confirm, event_id="c1", at=SECOND),
                dict(type="quote", event_id="q", at="2026-10-04T00:00:00Z", supplier="Supplier",
                     spec="S", quantity=10, unit_price=5, currency="USD", delivery_terms="DDP",
                     evidence_ref="test://quote"),
                dict(type="advance", event_id="adv", at=advance_at, quote_event_id="q",
                     action="trial_order", evidence_ref="test://advance")],
            2: [dict(confirm, event_id="c2", at=FIRST)],
        }
        fs = MagicMock()
        fs.list_merge_groups.return_value = groups
        fs._enrich_task.side_effect = lambda t: dict(t, opportunity_key="op", lead_key=key)
        overview = webfollow.FollowStore._compute_overview_from_records(
            fs, data_class="simulated", as_of=NOW, window_from=POOL, scouts=[], active_scout_records=[],
            discoveries_by_lead={key: lead}, tasks=tasks, events_by_task=events, merge_groups=groups)
        with patch.object(validation, "list_tasks", return_value=tasks), patch.object(
                validation, "task_events", side_effect=lambda conn, tid: events[tid]):
            detail = webfollow.FollowStore.get_opportunity_validation(
                fs, "op", data_class="simulated", reference_at=NOW, lead_key=key)
        row, = overview["drilldown"]["effective"]
        self.assertEqual(overview["late_advance_count"], int(late))
        self.assertEqual(row["validation"], detail["validation_passed"])
        self.assertEqual(row["confirmation"], detail["confirmation"])
        self.assertEqual(row["confirmation"]["at"], SECOND if single else FIRST)
        self.assertEqual(row["validation"]["quote_deadline_at"], "2026-10-06T00:00:00Z" if single else END)
        self.assertEqual(row["validation"]["on_time"], not late)
        self.assertEqual(row["validation"]["task_id"], 1)
        self.assertEqual(detail["tasks"][0]["derived"]["quote_deadline_at"], "2026-10-06T00:00:00Z")

    def test_merged_late(self):
        self.check(LATE, late=True)

    def test_merged_at_boundary(self):
        self.check(END, late=False)

    def test_single_task_unchanged(self):
        self.check(LATE, late=False, single=True)
