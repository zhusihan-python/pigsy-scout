"""冻结后追加外发与成熟率。仅临时库、合成清单。"""
from datetime import timedelta
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

from pigsy_scout import demand_evidence, demand_pilot as dp, workbench, web, webstore
from tests import test_demand_pilot
from tests.test_demand_evidence import ROOT, ENTERED, _confirmation, _evidence, _write_json
from tests.test_demand_pilot_counts import BOUNDARY, _lead, _manifest, _receipt


class OutboundTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.db = self.base / "db.sqlite"
        self.wb = workbench.WorkbenchStore(self.db, ROOT, extra_roots=(self.base,))
        self.addCleanup(self.wb.close)
        self.conn = dp._connect(self.db)
        self.addCleanup(self.conn.close)
        self.path = _write_json(self.base, "batch", _manifest("batch", "2026-10-30", [
            _lead("a", "910001"), _lead("b", "910002"), _lead("c", "910003")]))
        self.before = dp.import_batch(self.db, self.path, now=BOUNDARY)
        self.file = {"batch_id": "batch", "lead_id": "a", "data_class": "operational",
                     "outbound_receipts": [_receipt("r1")]}

    def append(self, **kwargs):
        return dp.import_lead_evidence(self.db, _write_json(self.base, "out", {**self.file, **kwargs}), now=ENTERED)

    def state(self, at=ENTERED):
        return dp.summarise(self.conn, "batch", as_of=at)

    def test_append_idempotence_and_as_of(self):
        self.assertEqual(self.append()["actions"]["receipt_rows"], 1)
        self.assertEqual(self.append()["actions"]["receipt_rows"], 0)
        self.assertEqual(self.state(ENTERED - timedelta(microseconds=1))["receipts"], 0)
        after = dp.import_batch(self.db, self.path, now=ENTERED)
        for key in ("file_sha256", "buyer_confirmed", "validated", "quote_rate", "confirmation_rate"):
            self.assertEqual(self.before[key], after[key])
        self.assertEqual((after["receipts"], after["contacted_leads"]), (1, 1))
        self.assertEqual(after["contacted_confirmation_rate"]["denominator"], 1)
        self.assertIn("合成外联内容", dp.render_detail(self.db, "batch", "a"))

    def test_future_not_contacted(self):
        self.append(outbound_receipts=[{**_receipt("x"), "sent_at": "2099-01-01T00:00:00Z"}])
        self.assertEqual(self.state()["contacted_leads"], 0)
        self.assertNotIn("合成外联内容", dp.render_detail(self.db, "batch", "a"))

    def test_conflicts_and_invalid_input_roll_back(self):
        self.append()
        for patch in ({"lead_id": "missing"}, {"data_class": "simulated"}, {"events": []},
                      {"outbound_receipts": [_receipt("x")]},
                      {"outbound_receipts": [{**_receipt("x"), "direction": "buyer_confirmation"}]},
                      {"outbound_receipts": [{**_receipt("x"), "recorded_at": "2020-01-01T00:00:00Z"}]},
                      {"outbound_receipts": [{**_receipt("x"), "body": "新的外发"},
                                              {**_receipt("r1"), "body": "改写"}]}):
            with self.subTest(patch=patch), self.assertRaises(demand_evidence.DemandEvidenceError):
                self.append(**patch)
        self.assertEqual(self.state()["receipts"], 1)

    def test_late_confirmation_and_late_recording_are_different(self):
        for lead, at in (("a", BOUNDARY), ("b", BOUNDARY + timedelta(seconds=1))):
            path = _evidence(self.base, lead, "batch", lead, [_confirmation(lead, at.isoformat())])
            dp.import_lead_evidence(self.db, path, now=ENTERED)
        self.assertEqual(self.state(BOUNDARY)["confirmation_rate"]["numerator"], 0)
        self.assertEqual(self.state()["confirmation_rate"], {"numerator": 1, "denominator": 3, "rate": 1 / 3})
        self.assertEqual(self.state()["contacted_confirmation_rate"]["rate"], 1)
        self.assertEqual(self.state()["buyer_confirmed"], 2)
        self.assertEqual(self.state()["quote_rate"]["denominator"], 2)
        self.assertIn("1/3", dp._confirm_cell(self.state()))

    def test_loopback_both_modes(self):
        sim = workbench.WorkbenchStore(dp.create_simulated_db(self.base / "sim.db"), ROOT, extra_roots=(self.base,))
        self.addCleanup(sim.close)
        for wb, mode, wrong in ((self.wb, "operational", "simulated"), (sim, "simulated", "operational")):
            app = web.App(webstore.Store(self.base / mode, "operational"), workbench=wb)
            app.demand_simulation = mode == "simulated"
            url = test_demand_pilot.CliTests._serve(self, app)

            def cli(*args, failed=False):
                proc = subprocess.run([sys.executable, "-m", "pigsy_scout.demand_pilot", "--url", url, *args],
                                      cwd=ROOT, capture_output=True, text=True)
                self.assertEqual(proc.returncode != 0, failed, proc.stderr)
                if not failed:
                    return json.loads(proc.stdout)

            manifest = _write_json(self.base, mode, {**json.loads(self.path.read_text()), "data_class": mode})
            cli("import", "--data-file", str(manifest))
            for entry, expected in ((wrong, None), (mode, 1), (mode, 0), (wrong, None)):
                path = _write_json(self.base, "receipt", {**self.file, "data_class": entry})
                state = cli("import-evidence", "--evidence-file", str(path), failed=entry == wrong)
                if expected is not None:
                    self.assertEqual(state["actions"]["receipt_rows"], expected)
            cli("import", "--data-file", str(manifest))
            batch, = cli("status")["batches"]
            self.assertEqual((batch["receipts"], batch["contacted_leads"], batch["buyer_confirmed"]), (1, 1, 0))
            self.assertEqual(batch["quote_rate"]["denominator"], 0)
