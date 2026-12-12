"""G2 D2/D6，纯临时工作台。运营类正例经 fetch_fn 注入合成公告，不联网。"""

import contextlib
import json
import sqlite3
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from api import admin
from api.demand_center import DemandLeadDetail, entity_id
from api.opportunities import ManageOpportunityDetail
from api.record_links import NOTICE
from api.tests import replay_seed as seed
from api.tests.test_demand_center import MANIFEST, NOTE_BODY
from pigsy_scout import demand_evidence, demand_pilot, find_tender, workbench

RID = "109999-2026"
URL = find_tender.NOTICE_URL + RID
BATCH = MANIFEST["batch_id"]
LEAD = MANIFEST["leads"][0]["lead_id"]
REF = entity_id(BATCH, LEAD)
COPY = entity_id(BATCH, "mirror")


class DemandLinksTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "wb.sqlite"
        self.app = admin.Admin(admin.AdminConfig(self.db, admin.REPO_ROOT, False, 0))
        self.addCleanup(self.app.shutdown)
        self.wb = self.app.wb
        self.wb.extra_roots = (*self.wb.extra_roots, self.root)
        self.center = self.app.opportunities
        self.demand = self.app.demand
        self.paths = seed.write_simulated_inputs(self.root / "samples", procurement=1, creator=1)
        self.pkg = json.loads(self.paths["procurement"].read_text())
        self.release = self.pkg["releases"][0]
        self.release["id"] = RID
        self.release["tender"]["lots"] = [{"id": "LOT-1"}]

    def collect(self, *, replay=False):
        if replay:
            self.paths["procurement"].write_text(json.dumps(self.pkg))
            seed.register_simulated_sources(self.wb, self.paths)
            seed.run_scout(self.wb, name="D2", path_type="procurement", source_id=seed.SIM_PROCUREMENT_SOURCE)
        else:
            cfg = workbench.default_scout_config("procurement", "find-tender-api")
            scout = self.wb.create_scout(name="D2", path_type="procurement", config=cfg)
            self.wb.set_scout_status(scout["scout_id"], "enabled")
            result = self.wb.start_run(scout["scout_id"], sync=True, fetch_fn=lambda _: json.dumps(self.pkg).encode(),
                                       window_from="2026-12-05T09:00:00", window_to="2026-12-05T09:30:00")
            self.assertEqual(result["status"], "succeeded", result["error_message"])
        rows = self.center._snapshot(admin.read_time()).rows
        return [self.center.opportunity_id(row["data_class"], row["lead_key"]) for row in rows]

    def import_leads(self, *urls):
        leads = [{**MANIFEST["leads"][0], "post_url": url, "lead_id": name}
                 for name, url in zip((LEAD, "mirror", "another", "third", "fourth"), urls)]
        path = self.root / "manifest.json"
        path.write_text(json.dumps({**MANIFEST, "leads": leads}))
        demand_pilot.import_batch(self.db, path)

    def test_mutual_navigation_and_historical_note(self):
        self.import_leads(URL)
        self.assertEqual(self.demand.list()["total"], 1)
        self.demand.save_note(REF, NOTE_BODY, digest="a", recorded_at=admin.read_time())
        ref, = self.collect()
        self.assertEqual(self.demand.list()["total"], 0)
        saved = self.demand.save_note(REF, {**NOTE_BODY, "idempotency_key": "b"}, digest="b",
                                      recorded_at=admin.read_time())
        detail = DemandLeadDetail.model_validate(saved["lead"])
        self.assertEqual([r.id for r in detail.related_records], [ref])
        self.assertEqual(len(detail.notes), 2)
        self.assertFalse(detail.buyer_confirmed)
        opportunity = ManageOpportunityDetail.model_validate(self.center.detail(ref))
        self.assertEqual([r.id for r in opportunity.related_records], [REF])
        self.assertFalse(opportunity.progress.confirmed)
        self.assertEqual(opportunity.notes, [])
        self.assertEqual(opportunity.version, 0)
        with patch.object(demand_pilot, "guard_operational_read", side_effect=demand_pilot.DemandPilotError("blocked")):
            self.assertEqual(self.center.detail(ref)["related_records"], [])

    def test_simulated_cannot_claim_operational(self):
        self.import_leads(URL)
        ref, = self.collect(replay=True)
        self.assertEqual(self.demand.list()["total"], 1)
        self.assertEqual(self.demand.detail(REF)["related_records"], [])
        self.assertEqual(self.center.detail(ref)["related_records"], [])

    def test_multilot_is_ambiguous(self):
        self.release["tender"]["lots"].append({"id": "LOT-2"})
        self.import_leads(URL)
        refs = self.collect()
        self.assertEqual(len(refs), 2)
        self.assertEqual(self.demand.list()["total"], 1)
        for ref in refs:
            self.assertEqual(self.center.detail(ref)["related_records"], [])

    def test_unsafe_or_different_url_never_matches(self):
        ref, = self.collect()
        for url in (URL + "?lot=1", URL + "#LOT-1", URL.replace("Notice", "notice"),
                    "https://www.find-tender.service.gov.uk/"):
            self.assertIsNone(NOTICE.fullmatch(url))
        self.import_leads(URL.replace("2026", "2025"), URL + "?lot=1", URL + "#LOT-1",
                          URL.replace("Notice", "notice"), "https://www.find-tender.service.gov.uk/")
        self.assertEqual(self.demand.list()["total"], 5)
        self.assertEqual(self.center.detail(ref)["related_records"], [])

    def test_announcements_keep_lot_and_drop_only_tracking(self):
        key = demand_pilot.post_key
        self.assertEqual(key(URL + "/?utm_source=a"), key(URL + "?utm_source=b"))
        self.assertEqual(key(URL + "?utm_source=a&Lot=A%2FB&fbclid=c#Top"), key(URL + "?Lot=A%2FB#Top"))
        self.assertNotEqual(key(URL + "?Lot=A"), key(URL + "?lot=a"))
        self.assertNotEqual(key(URL + "#A"), key(URL + "#B"))
        self.assertNotEqual(key(URL), key(URL.replace("Notice", "notice")))

    def test_old_year_only_key_and_reimport(self):
        self.import_leads(URL)
        path = self.root / "manifest.json"
        old_key = "find-tender.service.gov.uk/notice/2026"
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            lead = json.loads(conn.execute("SELECT data_json FROM demand_leads").fetchone()[0])
            raw = json.dumps({**lead, "post_key": old_key}, ensure_ascii=False, sort_keys=True)
            conn.execute("UPDATE demand_leads SET post_key=?,data_json=?", (old_key, raw))
            conn.commit()
            other = self.root / "second.json"
            doc = json.loads(path.read_text())
            doc["batch_id"] = "second"
            other.write_text(json.dumps(doc))
            with self.assertRaisesRegex(demand_pilot.DemandPilotError, "同一原帖"):
                demand_pilot.import_batch(self.db, other)
            doc["leads"][0]["post_url"] = URL + "/?utm_source=feed&gclid=abc"
            other.write_text(json.dumps(doc))
            with self.assertRaisesRegex(demand_pilot.DemandPilotError, "同一原帖"):
                demand_pilot.import_batch(self.db, other)
            doc["leads"][0]["post_url"] = find_tender.NOTICE_URL + "109998-2026"
            other.write_text(json.dumps(doc))
            demand_pilot.import_batch(self.db, other)
            demand_pilot.import_batch(self.db, path)
            self.assertEqual(self.demand.list()["total"], 2)
            self.assertEqual(conn.execute("SELECT post_key,data_json FROM demand_leads WHERE batch_id=?",
                                          (BATCH,)).fetchone(), (old_key, raw))

    def test_duplicate_candidates_or_unverified_evidence_never_claim_a_lead(self):
        self.import_leads(URL)
        self.collect()
        snap = self.center._snapshot(admin.read_time())
        snap.rows.append({**snap.rows[0], "lead_key": "other"})
        self.assertEqual(self.center.notice_matches({URL}, snap), {})
        with patch.object(self.wb, "get_run_evidence", return_value=[{"release_id": RID, "verified": False}]):
            self.assertEqual(self.demand.list()["total"], 1)

    def test_unavailable_evidence_does_not_hide_records(self):
        self.import_leads(URL)
        ref, = self.collect()
        with patch.object(self.wb, "get_run_evidence", side_effect=workbench.WorkbenchError("missing")):
            self.assertEqual(self.demand.list()["total"], 1)
            self.assertEqual(self.demand.detail(REF)["related_records"], [])
            self.assertEqual(self.center.detail(ref)["related_records"], [])

    def test_future_receipts_and_mirrors_are_not_shown_on_original_or_repost(self):
        self.import_leads(URL, "https://forum.example.test/t/2")
        demand_pilot.change_repost(self.db, BATCH, "mirror", URL, "转载注明原公告")
        past, future = "2020-01-01T00:00:00Z", "2099-01-01T00:00:00Z"
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            for sql in demand_evidence.SCHEMA_STATEMENTS:
                conn.execute(sql)
            conn.executemany(
                "INSERT INTO demand_receipts (batch_id,lead_id,receipt_id,direction,recipient_role,recipient,"
                " sent_at,sender,url,body,result) VALUES (?, 'mirror', ?, ?, 'poster', 'test', ?, 'test', ?, 'test', '')",
                [(BATCH, "legacy", "buyer_advance", future, URL), (BATCH, "mirror-event", "buyer_confirmation", past, URL)])
            event = {"event_id": "mirror-event", "type": "buyer_confirmation", "at": past}
            conn.execute("INSERT INTO demand_lead_events VALUES (?, 'mirror', 'mirror-event', 'buyer_confirmation', ?, ?, ?)",
                         (BATCH, past, future, json.dumps(event)))
            conn.commit()
            for detail in (self.demand.list()["items"][0], self.demand.detail(REF), self.demand.detail(COPY)):
                self.assertFalse(detail["buyer_confirmed"] or detail["validated"])
                self.assertEqual(detail.get("receipts", []), [])
                self.assertNotIn("已取得买家", detail.get("judgment", ""))
            conn.execute("UPDATE demand_lead_events SET recorded_at=?", (past,))
            conn.commit()
            self.assertTrue(self.demand.detail(REF)["buyer_confirmed"])
            self.assertEqual(len(self.demand.detail(REF)["receipts"]), 1)

    def test_repost_unlink_and_notes(self):
        self.import_leads(URL, "https://forum.example.test/t/2")
        self.demand.save_note(COPY, NOTE_BODY, digest="a", recorded_at=admin.read_time())
        self.assertEqual(self.demand.list()["total"], 2)
        demand_pilot.change_repost(self.db, BATCH, "mirror", URL, "转载注明原公告")
        item, = self.demand.list()["items"]
        self.assertEqual((item["id"], item["notes_count"], item["evidence_count"]), (REF, 1, 1))
        original = self.demand.detail(REF)
        self.assertEqual(len(original["evidence"]), 1)
        self.assertEqual(original["notes"][0]["entity_id"], COPY)
        self.assertEqual(original["related_records"][0]["id"], COPY)
        self.assertEqual(self.demand.detail(COPY)["related_records"][0]["id"], REF)
        self.assertFalse(original["buyer_confirmed"])
        demand_pilot.change_repost(self.db, BATCH, "mirror", URL, "撤销转载", unlink=True)
        self.assertEqual(self.demand.list()["total"], 2)
        self.assertEqual(self.demand.detail(REF)["notes"], [])
        self.assertEqual(len(self.demand.detail(COPY)["notes"]), 1)
