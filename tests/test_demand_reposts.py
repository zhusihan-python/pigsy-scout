"""D6 临时工作台。虚构原帖与跨站转载，不连接外部服务。"""
from datetime import datetime, timedelta
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlencode

from pigsy_scout import demand_evidence, demand_pilot as dp, demand_reposts as dr, web, webstore, workbench
from tests.test_demand_evidence import ROOT, ENTERED, _advance, _confirmation, _evidence, _quote, _write_json
from tests import test_demand_pilot
from tests.test_demand_pilot_counts import _add_buyer_receipts, _lead, _manifest, _receipt


class RepostTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.db = self.base / "store.sqlite"
        self.wb = workbench.WorkbenchStore(self.db, ROOT)
        self.addCleanup(self.wb.close)
        self.conn = dp._connect(self.db)
        self.addCleanup(self.conn.close)
        self.post = _lead("post", "910001", [_receipt("out")])
        self.url = self.post["post_url"]
        self.copy = {**_lead("copy", "910002", [_receipt("out")]), "title": self.post["title"],
                     "post_url": "https://other.example.test/request?id=234"}
        self.copy["supply_evidence"][0]["observed_at"] = "2026-10-31"
        self.reason = "转载附原帖链接和完整料号"

    def batch(self, batch, leads, **extra):
        data = {**_manifest(batch, "2026-10-30", leads), **extra}
        return dp.import_batch(self.db, _write_json(self.base, batch, data), now=ENTERED)

    def pair(self):
        self.batch("one", [self.post])
        self.batch("two", [self.copy])

    def events(self, batch, lead, *events):
        path = _evidence(self.base, "ev", batch, lead, events)
        dp.import_lead_evidence(self.db, path, now=ENTERED)

    def change(self, unlink=False):
        return dp.change_repost(self.db, "two", "copy", self.url, self.reason, unlink=unlink)

    def test_cross_batch_replay_undo_and_reimport(self):
        self.copy["receipts"].append({**_receipt("next"), "body": "补问数量"})
        self.pair()
        self.events("one", "post", _confirmation("c0"))
        self.events("two", "copy", _confirmation(), _quote(), _advance())
        before = dp.totals(self.conn)
        self.assertEqual((before["leads"], before["buyer_confirmed"], before["quote_rate"]["denominator"]), (2, 2, 2))
        self.assertEqual(dr.active_links(self.conn), {})
        self.assertFalse(dp._table_exists(self.conn, "demand_repost_log"))
        merged = self.change()["all_batches"]
        self.assertFalse(self.change()["changed"])
        links = dr.active_links(self.conn)
        at = datetime.fromisoformat(links["two", "copy"]["recorded_at"])
        self.assertEqual(dp.totals(self.conn, as_of=at - timedelta(microseconds=1)), before)
        self.assertEqual([merged[k] for k in ("leads", "matured", "buyer_confirmed", "validated", "evidence",
                                              "receipts", "contacted_leads")], [1, 1, 1, 1, 1, 2, 1])
        self.assertEqual(merged["quote_rate"]["denominator"], 1)
        self.assertEqual(merged["quote_rate"]["numerator"], 1)
        self.assertEqual(dp.summarise(self.conn, "two")["leads"], 0)
        self.assertIn("补问数量", dp.render_detail(self.db, "one", "post"))
        self.assertIn("one/post", dp.render_detail(self.db, "two", "copy"))
        self.assertIn("转载已归入", dp.render_batch(self.db, "two"))
        self.assertEqual(self.change(True)["all_batches"], before)
        self.assertFalse(self.change(True)["changed"])
        self.assertEqual(dp.totals(self.conn, as_of=at), merged)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM demand_repost_log").fetchone()[0], 2)

    def test_link_does_not_let_advance_borrow_quote_or_reset_deadline(self):
        self.pair()
        self.events("one", "post", _confirmation("early", at="2026-11-03T00:00:00Z"), _quote())
        self.events("two", "copy", _confirmation())
        self.change()
        for event in (_quote(), _advance()):
            with self.assertRaises(demand_evidence.DemandEvidenceError):
                self.events("two", "copy", event)
        self.assertEqual(dp.totals(self.conn)["quote_rate"]["numerator"], 0)
        # 转载处相隔两天才确认。其本地报价与推进按原帖确认计已超期。
        self.events("two", "copy", _quote("q2"), _advance(quote_event_id="q2"))
        merged = dp.totals(self.conn)
        self.assertEqual(merged["quote_rate"], {
            "numerator": 0, "denominator": 1, "late": 1, "immature": 0, "rate": 0.0})
        self.assertEqual(merged["confirmation_rate"], {"numerator": 1, "denominator": 1, "rate": 1.0})
        self.assertEqual(self.change(True)["all_batches"]["quote_rate"]["numerator"], 1)

    def test_same_batch_forward_reference_undo_survives_reimport(self):
        self.copy.update(original_post_url=self.url, repost_reason=self.reason)
        leads = [self.copy, self.post]
        first = self.batch("two", leads)
        self.assertEqual(first["leads"], 1)
        self.assertEqual(self.batch("two", leads)["leads"], 1)
        self.change(True)
        self.assertEqual(dp.import_batch(self.db, self.base / "two.json")["leads"], 2)
        self.copy["repost_reason"] = "篡改"
        with self.assertRaisesRegex(dp.DemandPilotError, "指纹"):
            self.batch("two", leads)

    def test_bad_declared_targets_rollback_entire_batch(self):
        for fields in ({"repost_reason": self.reason}, {"original_post_url": self.url},
                       {"original_post_url": self.url, "repost_reason": " "},
                       {"original_post_url": self.url, "repost_reason": "字" * 501},
                       {"original_post_url": self.url + "#wrong", "repost_reason": self.reason},
                       {"original_post_url": self.copy["post_url"], "repost_reason": self.reason}):
            with self.subTest(fields=fields), self.assertRaises(dp.DemandPilotError):
                self.batch("two", [self.post, {**self.copy, **fields}])
            self.assertEqual(dp.list_states(self.db), [])

    def test_reject_cycle_chain_and_wrong_target(self):
        self.pair()
        self.batch("third", [_lead("other", "910003")])
        self.change()
        for batch, lead, url in (("one", "post", self.copy["post_url"]),
                                 ("third", "other", self.copy["post_url"]), ("two", "copy", "https://unknown.test")):
            with self.assertRaises(dp.DemandPilotError):
                dp.change_repost(self.db, batch, lead, url, self.reason)
        self.assertEqual(len(dr.active_links(self.conn)), 1)

    def test_refuse_mixed_deadline_later_original_and_wrong_part(self):
        self.batch("one", [self.post])
        self.copy.update(original_post_url=self.url, repost_reason=self.reason)
        for extra in ({"quote_deadline_hours": 48}, {"first_discovered_at": "2026-10-28"}):
            with self.assertRaises(dp.DemandPilotError):
                self.batch("two", [self.copy], **extra)
        self.copy["parts"][0]["part"] = "123"
        with self.assertRaisesRegex(dp.DemandPilotError, "料号"):
            self.batch("two", [self.copy])

    def test_conflicting_confirmation_rollback_before_and_after_link(self):
        self.pair()
        self.events("one", "post", _confirmation("c0"))
        self.change()
        with self.assertRaisesRegex(demand_evidence.DemandEvidenceError, "买家"):
            self.events("two", "copy", _confirmation(quantity=11))
        self.assertEqual(demand_evidence.lead_events(self.conn, "two"), [])
        self.change(True)
        self.events("two", "copy", _confirmation(organization="另一家"))
        with self.assertRaisesRegex(dp.DemandPilotError, "买家"):
            self.change()
        self.assertFalse(dr.active_links(self.conn))

    def test_legacy_confirmation_collision_cannot_hide_original(self):
        self.pair()
        self.events("one", "post", _confirmation())
        _add_buyer_receipts(self.db, [("two", "copy", "c1", "buyer_confirmation")])
        with self.assertRaisesRegex(dp.DemandPilotError, "冲突"):
            self.change()
        self.assertEqual(dp.totals(self.conn)["buyer_confirmed"], 2)

    def test_reject_mixed_mode_and_forged_timestamp(self):
        self.pair()
        with self.assertRaises(dp.DemandPilotError):
            dp.change_repost(self.db, "two", "copy", self.url, self.reason, simulation=True)
        app = web.App(webstore.Store(self.base / "ops", "operational"), workbench=self.wb)
        args = dict(action="link", data_class="operational", batch_id="two", lead_id="copy",
                    original_post_url=self.url, reason=self.reason)
        for fields in ({"data_class": "simulated"}, {"recorded_at": "2026-01-01"}, {"action": "delete"}):
            self.assertEqual(app.post("/demand-pilot/repost", "127.0.0.1:8765",
                                      urlencode({**args, **fields}).encode(), {})[0], 409)
        self.assertFalse(dr.active_links(self.conn))

    def test_simulated_service_accepts_only_simulated_and_replay_refuses(self):
        path = dp.create_simulated_db(self.base / "sim.sqlite")
        wb = workbench.WorkbenchStore(path, ROOT)
        self.addCleanup(wb.close)
        data = _manifest("two", "2026-10-30", [self.copy, self.post])
        data.update(data_class="simulated")
        dp.import_batch(path, _write_json(self.base, "sim", data), simulation=True)
        app = web.App(webstore.Store(self.base / "demo", "operational"), workbench=wb)
        app.demand_simulation = True
        args = dict(action="link", batch_id="two", lead_id="copy", original_post_url=self.url, reason=self.reason)

        def request(service, mode):
            return service.post("/demand-pilot/repost", "127.0.0.1:8765",
                                urlencode(dict(args, data_class=mode)).encode(), {})[0]

        self.assertEqual(request(app, "operational"), 409)
        self.assertEqual(request(app, "simulated"), 200)
        self.assertEqual(dp.list_states(path, simulation=True)[0]["leads"], 1)
        with self.assertRaises(dp.DemandPilotError):
            dp.change_repost(path, "two", "copy", self.url, self.reason, unlink=True)
        replay = workbench.WorkbenchStore(self.base / "replay.sqlite", ROOT, replay_only=True)
        self.addCleanup(replay.close)
        self.assertEqual(request(web.App(app.store, workbench=replay), "operational"), 409)

    def test_disjoint_payer_keys_and_other_batch_is_unaffected(self):
        self.post["payer_keys"] = ["组织甲"]
        self.copy["payer_keys"] = ["组织乙"]
        self.pair()
        with self.assertRaisesRegex(dp.DemandPilotError, "付款方"):
            self.change()
        other = _lead("other", "123456", [_receipt("first"), _receipt("second")])
        other["supply_evidence"] *= 2
        self.batch("third", [other])
        before = dp.summarise(self.conn, "third")
        self.batch("fourth", [_lead("again", "987654")])
        dp.change_repost(self.db, "fourth", "again", self.url, self.reason)
        self.assertEqual(dp.summarise(self.conn, "third"), before)
        self.assertEqual((before["evidence"], before["receipts"]), (2, 2))

    def test_loopback_cli(self):
        self.pair()
        app = web.App(webstore.Store(self.base / "ops", "operational"), workbench=self.wb)
        url = test_demand_pilot.CliTests._serve(self, app)
        for command, count in (("link", 1), ("unlink", 2)):
            proc = subprocess.run([sys.executable, "-m", "pigsy_scout.demand_pilot", command, "--url", url,
                                   "--batch-id", "two", "--lead-id", "copy", "--original-post-url", self.url,
                                   "--reason", self.reason, "--data-class", "operational"],
                                  cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(dp.totals(self.conn)["leads"], count)
