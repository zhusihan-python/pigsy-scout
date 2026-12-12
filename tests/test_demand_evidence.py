"""需求线索的结构化证据导入与限时有效报价率（G2 QUOTE）：固定时点回归。

覆盖 V1 验收样例（2/5）、仅报价、无报价、迟推、未成熟、重复、晚录、跨批、错绑、缺项、时区、边界与旧库，
以及 Codex 两条 review 的边界：镜像回执只认同号的同类事件、未来证据拒绝、更早的矛盾确认拒绝、公共
rate_block、各入口冻结一次时点、历史 as_of 下 buyer_confirmed / validated 不提前计。

只用临时库与合成清单，不读 data/ 运营库，不联网（仅本机回环套接字）。
在仓库根目录运行：python3 -m unittest tests.test_demand_evidence
"""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from urllib.parse import urlencode

from pigsy_scout import demand_evidence, demand_pilot, web, webstore, workbench
from tests.test_demand_pilot_counts import _add_buyer_receipts, _lead, _manifest, _receipt

ROOT = Path(__file__).resolve().parent.parent
ENTERED = datetime(2026, 11, 20, tzinfo=timezone.utc)      # 证据录入时刻（真实时钟由调用方给）
AS_OF = datetime(2026, 12, 1, tzinfo=timezone.utc)
FIRST = "2026-11-05T00:00:00Z"                              # 首次买家确认
DEADLINE = "2026-11-08T00:00:00Z"                           # FIRST + 批次 72 小时
SPEC = "STM32L433RCT6P"
ZERO = {"numerator": 0, "denominator": 0, "immature": 0, "late": 0, "rate": None}


def _write_json(base: Path, name: str, data: dict) -> Path:
    path = base / f"{name}.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _event(event_id: str, kind: str, at: str, **fields) -> dict:
    event = {"event_id": event_id, "data_class": "operational", "type": kind, "at": at, "by": "合成买家采购",
             "role": "buyer", "evidence_ref": f"https://forum.example.test/evidence/{event_id}"}
    return {**event, **{key: value for key, value in fields.items() if value is not None}}


def _confirmation(event_id="c1", at=FIRST, **fields) -> dict:
    return _event(event_id, "buyer_confirmation", at,
                  **{"organization": "合成买家", "spec": SPEC, "quantity": 10, **fields})


def _quote(event_id="q1", at="2026-11-06T00:00:00Z", **fields) -> dict:
    return _event(event_id, "quote", at, **{
        "role": "supplier", "by": "合成供应商", "supplier": "合成供应商", "spec": SPEC, "quantity": 10,
        "unit_price": 2.5, "currency": "USD", "delivery_terms": "DHL 3 天", **fields})


def _advance(event_id="a1", at="2026-11-07T00:00:00Z", **fields) -> dict:
    return _event(event_id, "advance", at, **{
        "organization": "合成买家", "quote_event_id": "q1", "action": "sample", **fields})


def _evidence(base: Path, name: str, batch_id, lead_id, events) -> Path:
    return _write_json(base, name, {"batch_id": batch_id, "lead_id": lead_id, "events": events})


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-quote-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.base = Path(cls._tmp.name)
        cls.db = cls.base / "ops.sqlite"
        workbench.WorkbenchStore(cls.db, ROOT).close()
        cls.conn = demand_pilot._connect(cls.db)
        cls.addClassCleanup(cls.conn.close)

    @classmethod
    def _batch(cls, name, batch_id, leads, now=ENTERED):
        demand_pilot.import_batch(cls.db, _write_json(cls.base, name, _manifest(batch_id, "2026-10-30", leads)), now=now)

    @classmethod
    def _import(cls, name, batch_id, lead_id, events, now=ENTERED):
        return demand_pilot.import_lead_evidence(cls.db, _evidence(cls.base, name, batch_id, lead_id, events), now=now)

    def _lead_outcome(self, batch_id, lead_id, as_of=AS_OF, hours=72):
        receipts = self.conn.execute(
            "SELECT * FROM demand_receipts WHERE batch_id = ? AND lead_id = ?", (batch_id, lead_id)).fetchall()
        return demand_evidence.lead_outcome(
            [r for r in receipts if r["direction"] == "buyer_confirmation"],
            demand_evidence.lead_events(self.conn, batch_id, lead_id), hours=hours, as_of=as_of)

    def _snapshot(self):
        names = [r[0] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'demand_%' ORDER BY name")]
        return ({name: self.conn.execute(f"SELECT count(*) FROM {name}").fetchone()[0] for name in names},
                demand_pilot.totals(self.conn, as_of=AS_OF))


class SampleTests(_Base):
    """V1 验收样例：5 条已确认线索的报价时限已满——2 条按时成功、1 条仅报价、1 条超期推进、1 条无报价；
    另有 1 条只有报价、没有确认。事件发生在 11-05 至 11-08，11-20 录入。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manifest = _write_json(cls.base, "v1", _manifest("q-v1", "2026-10-30", [
            _lead("lead-ok-1", "910001", [_receipt("out-1")]),
            _lead("lead-ok-2", "910002"), _lead("lead-quote-only", "910003"), _lead("lead-late", "910004"),
            _lead("lead-none", "910005"), _lead("lead-unconfirmed", "910006"),
        ]))
        demand_pilot.import_batch(cls.db, cls.manifest, now=ENTERED)
        cls.files = {
            "lead-ok-1": [_confirmation("c-1"), _quote("q-1"), _advance("a-1", quote_event_id="q-1")],
            "lead-ok-2": [_confirmation("c-2"), _quote("q-2"),
                          _advance("a-2", "2026-11-07T12:00:00Z", quote_event_id="q-2")],
            "lead-quote-only": [_confirmation("c-3"), _quote("q-3")],
            "lead-late": [_confirmation("c-4"), _quote("q-4"),
                          _advance("a-4", "2026-11-08T00:00:01Z", quote_event_id="q-4")],
            "lead-none": [_confirmation("c-5")],
            "lead-unconfirmed": [_quote("q-6")],
        }
        cls.results = {lead: cls._import(f"v1-{no}", "q-v1", lead, events)
                       for no, (lead, events) in enumerate(cls.files.items())}

    def test_v1_sample_is_two_of_five(self):
        state = demand_pilot.summarise(self.conn, "q-v1", as_of=AS_OF)
        self.assertEqual(state["quote_rate"], {"numerator": 2, "denominator": 5, "immature": 0, "late": 1, "rate": 0.4})
        self.assertEqual(list(state["quote_rate"]), ["numerator", "denominator", "immature", "late", "rate"])
        self.assertTrue(all(type(state["quote_rate"][key]) is int and state["quote_rate"][key] >= 0
                            for key in demand_pilot.QUOTE_KEYS))
        # 确认 5 条（只有报价的不算）、推进 3 条；镜像回执不是外联，外联仍只有清单里的 1 张
        self.assertEqual((state["buyer_confirmed"], state["validated"], state["receipts"], state["contacted_leads"]),
                         (5, 3, 1, 1))
        self.assertEqual(self.results["lead-ok-1"]["actions"], {"events_added": 3, "events_duplicate": 0})
        self.assertEqual(self.results["lead-ok-1"]["quote_rate"]["numerator"], 1)
        self.assertIn("quote_rate", self.results["lead-ok-1"]["all_batches"])

    def test_each_lead_lands_in_one_bucket(self):
        buckets = {lead: self._lead_outcome("q-v1", lead) for lead in self.files}
        self.assertEqual({lead: outcome["bucket"] or outcome["status"] for lead, outcome in buckets.items()}, {
            "lead-ok-1": "success", "lead-ok-2": "success", "lead-quote-only": "only_quote",
            "lead-late": "late_advance", "lead-none": "no_quote", "lead-unconfirmed": "not_confirmed"})
        self.assertEqual((buckets["lead-ok-1"]["first_confirmed_at"], buckets["lead-ok-1"]["quote_deadline_at"]),
                         (FIRST, DEADLINE))

    def test_totals_and_listed_states_carry_the_public_rate_block(self):
        listed = demand_pilot.list_states(self.db, as_of=AS_OF)
        self.assertEqual([state["quote_rate"] for state in listed],
                         [{"numerator": 2, "denominator": 5, "immature": 0, "late": 1, "rate": 0.4}])
        self.assertEqual(demand_pilot.totals(self.conn, as_of=AS_OF)["quote_rate"], demand_pilot.rate_block(2, 5, 0, 1))
        self.assertIs(demand_pilot.rate_block, demand_evidence.rate_block)
        self.assertEqual(demand_pilot.rate_block(0, 0), ZERO)
        self.assertEqual(demand_pilot.rate_block(1, 3, 2, 4),
                         {"numerator": 1, "denominator": 3, "immature": 2, "late": 4, "rate": 0.333333})

    def test_reimport_is_idempotent_and_keeps_the_first_entry_time(self):
        before = self._snapshot()
        for no, (lead, events) in enumerate(self.files.items()):
            again = self._import(f"again-{no}", "q-v1", lead, events, now=AS_OF)
            self.assertEqual(again["actions"], {"events_added": 0, "events_duplicate": len(events)})
        self.assertEqual(self._snapshot(), before)
        self.assertEqual({r[0] for r in self.conn.execute("SELECT recorded_at FROM demand_lead_events")},
                         {"2026-11-20T00:00:00Z"})

    def test_same_event_id_with_other_content_is_refused(self):
        before = self._snapshot()
        with self.assertRaises(demand_evidence.DemandEvidenceError) as ctx:
            self._import("changed", "q-v1", "lead-none", [_confirmation("c-5", quantity=99)])
        self.assertIn("内容不同", str(ctx.exception))
        self.assertEqual(self._snapshot(), before)

    def test_late_recorded_events_count_only_from_their_entry_time(self):
        early = datetime(2026, 11, 10, tzinfo=timezone.utc)
        state = demand_pilot.summarise(self.conn, "q-v1", as_of=early)
        # 事件早已发生，但 11-20 才录入：11-10 的读数里既不进报价率，也不提前算作已确认 / 已通过
        self.assertEqual((state["quote_rate"], state["buyer_confirmed"], state["validated"]), (ZERO, 0, 0))
        before_entry = demand_pilot.summarise(self.conn, "q-v1", as_of=ENTERED - timedelta(seconds=1))
        self.assertEqual((before_entry["buyer_confirmed"], before_entry["quote_rate"]["denominator"]), (0, 0))
        at_entry = demand_pilot.summarise(self.conn, "q-v1", as_of=ENTERED)       # 录入时刻含边界
        self.assertEqual((at_entry["buyer_confirmed"], at_entry["validated"], at_entry["quote_rate"]["numerator"]),
                         (5, 3, 2))

    def test_each_reader_freezes_one_instant_per_call(self):
        # 入口不传 as_of 时只取一次当前时点；向下传的是这个时点，不再各取各的 now
        real, taken = demand_pilot._as_utc, []

        def clock(as_of=None):
            if as_of is None:
                taken.append(as_of)
            return real(as_of)

        readers = (lambda: demand_pilot.totals(self.conn), lambda: demand_pilot.list_states(self.db),
                   lambda: demand_pilot.summarise(self.conn, "q-v1"))
        for reader in readers:
            taken.clear()
            with mock.patch.object(demand_pilot, "_as_utc", clock):
                reader()
            self.assertEqual(len(taken), 1)

    def test_mirrored_receipts_are_buyer_records_not_outreach(self):
        rows = self.conn.execute(
            "SELECT lead_id, receipt_id, direction, recipient_role, sent_at, url, sender, recipient, body, result"
            " FROM demand_receipts WHERE batch_id = 'q-v1' ORDER BY receipt_id").fetchall()
        self.assertEqual([r["receipt_id"] for r in rows if r["direction"] == "outbound"], ["out-1"])
        events = {e["event_id"]: e for e in demand_evidence.lead_events(self.conn, "q-v1") if e["type"] != "quote"}
        mirrors = [r for r in rows if r["direction"] != "outbound"]
        self.assertEqual({r["receipt_id"] for r in mirrors}, set(events))
        self.assertEqual(len(mirrors), 8)                                   # 5 张确认 + 3 张推进
        for row in mirrors:
            event = events[row["receipt_id"]]
            self.assertEqual((row["lead_id"], row["direction"], row["sent_at"], row["url"]),
                             (event["lead_id"], demand_evidence.RECEIPT_DIRECTION[event["type"]], event["at"],
                              event["evidence_ref"]))
            # 发件方是证据提供方本身，不带去向：需求中心把 sender 与 recipient 分列展示，带去向会显示成
            # 「…→ 我方（运营） → 我方（运营）」。这里按事件直接写出预期，不经 party 的展示文字
            self.assertEqual(row["sender"], f"{event['organization']}（{event['by']}）")
            self.assertEqual((row["recipient"], row["body"], row["result"]),
                             ("我方（运营）", demand_evidence.describe(event), ""))
        self.assertEqual({r["recipient_role"] for r in mirrors}, {"buyer"})

    def test_manifest_stays_outbound_only_and_leaves_evidence_alone(self):
        data = json.loads(self.manifest.read_text(encoding="utf-8"))
        data["batch_id"] = "q-manifest"
        data["leads"] = [_lead("lead-m", "910777", [dict(_receipt("m-1"), kind="buyer")])]
        with self.assertRaises(demand_pilot.DemandPilotError):
            demand_pilot.import_batch(self.db, _write_json(self.base, "manifest-buyer", data), now=ENTERED)
        before = self._snapshot()
        demand_pilot.import_batch(self.db, self.manifest, now=AS_OF)       # 清单复导：哈希冻结照旧，证据不动
        self.assertEqual(self._snapshot(), before)


class BoundaryTests(_Base):
    """时限含边界、未成熟、时区、多张确认 / 报价 / 推进，以及跨批独立与按分子分母合计。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._batch("edge", "q-edge", [_lead("lead-edge-ok", "920001"), _lead("lead-edge-quote", "920003")],
                   now=datetime(2026, 11, 8, tzinfo=timezone.utc))
        cls._import("edge-ok", "q-edge", "lead-edge-ok", [
            _confirmation("c-ok"), _quote("q-ok"), _advance("a-ok", at=DEADLINE, quote_event_id="q-ok")],
            now=datetime(2026, 11, 8, tzinfo=timezone.utc))
        # 晚 1 秒的推进只能在那 1 秒之后录入：另成一批
        late_entry = datetime(2026, 11, 8, 0, 0, 1, tzinfo=timezone.utc)
        cls._batch("late-edge", "q-late-edge", [_lead("lead-edge-late", "920002")], now=late_entry)
        cls._import("edge-late", "q-late-edge", "lead-edge-late", [
            _confirmation("c-late"), _quote("q-late"),
            _advance("a-late", at="2026-11-08T00:00:01Z", quote_event_id="q-late")], now=late_entry)
        cls._import("edge-quote", "q-edge", "lead-edge-quote", [_confirmation("c-quote"), _quote("q-quote", at=DEADLINE)],
                    now=datetime(2026, 11, 8, tzinfo=timezone.utc))
        cls._batch("imm", "q-imm", [_lead("lead-imm", "930001")], now=datetime(2026, 11, 7, tzinfo=timezone.utc))
        cls._import("imm", "q-imm", "lead-imm", [_confirmation(), _quote(), _advance()], now=datetime(2026, 11, 7, tzinfo=timezone.utc))
        cls._batch("tz", "q-tz", [_lead("lead-tz-ok", "940001"), _lead("lead-tz-late", "940002")])
        cls._import("tz-ok", "q-tz", "lead-tz-ok", [
            _confirmation("c-tz-ok", at="2026-11-05T08:00:00+08:00"), _quote("q-tz-ok", at="2026-11-06T16:30:00+08:00"),
            _advance("a-tz-ok", at="2026-11-08T08:00:00+08:00", quote_event_id="q-tz-ok")])                     # 北京时间 08:00 正是期限那一刻
        cls._import("tz-late", "q-tz", "lead-tz-late", [
            _confirmation("c-tz-late", at="2026-11-05T08:00:00+08:00"), _quote("q-tz-late", at="2026-11-06T16:30:00+08:00"),
            _advance("a-tz-late", at="2026-11-08T08:00:01+08:00", quote_event_id="q-tz-late")])
        cls._batch("multi", "q-multi", [_lead("lead-multi", "950001")])
        cls._import("multi", "q-multi", "lead-multi", [
            _confirmation("m-c1"), _confirmation("m-c2", "2026-11-06T00:00:00Z"), _quote("m-q1"),
            _quote("m-q2", "2026-11-07T00:00:00Z"), _advance("m-a1", "2026-11-07T12:00:00Z", quote_event_id="m-q1"),
            _advance("m-a2", "2026-11-09T00:00:00Z", quote_event_id="m-q2", action="contract")])
        cls._batch("x1", "q-x1", [_lead("lead-shared", "960001"), _lead("lead-only-x1", "960002")])
        cls._batch("x2", "q-x2", [_lead("lead-shared", "970001")])
        cls._import("x1-shared", "q-x1", "lead-shared", [_confirmation("x-c"), _quote("x-q"), _advance("x-a", quote_event_id="x-q")])
        cls._import("x2-shared", "q-x2", "lead-shared", [_confirmation("x-c2", quantity=7)])

    def test_deadline_is_inclusive_for_quote_and_advance(self):
        at_deadline = datetime(2026, 11, 8, tzinfo=timezone.utc)
        state = demand_pilot.summarise(self.conn, "q-edge", as_of=at_deadline)
        # 推进与报价恰在期限那一刻：都算按时
        self.assertEqual(state["quote_rate"], {"numerator": 1, "denominator": 2, "immature": 0, "late": 0, "rate": 0.5})
        self.assertEqual({lead: self._lead_outcome("q-edge", lead, as_of=at_deadline)["bucket"] for lead in
                          ("lead-edge-ok", "lead-edge-quote")},
                         {"lead-edge-ok": "success", "lead-edge-quote": "only_quote"})
        # 录入时刻就是期限那一刻：早 1 秒 时证据尚未录入，什么都不计
        self.assertEqual(demand_pilot.summarise(
            self.conn, "q-edge", as_of=at_deadline - timedelta(seconds=1))["quote_rate"], ZERO)
        # 晚 1 秒的推进是超期推进：只在它发生（也是录入）之后出现，记入分母与超期，不进分子
        self.assertEqual(demand_pilot.summarise(self.conn, "q-late-edge", as_of=at_deadline)["quote_rate"], ZERO)
        one_late = demand_pilot.summarise(self.conn, "q-late-edge", as_of=at_deadline + timedelta(seconds=1))
        self.assertEqual(one_late["quote_rate"],
                         {"numerator": 0, "denominator": 1, "immature": 0, "late": 1, "rate": 0.0})
        self.assertEqual(self._lead_outcome(
            "q-late-edge", "lead-edge-late", as_of=at_deadline + timedelta(seconds=1))["bucket"], "late_advance")

    def test_confirmed_but_before_deadline_is_immature(self):
        before = demand_pilot.summarise(self.conn, "q-imm", as_of=datetime(2026, 11, 7, 23, 59, 59, tzinfo=timezone.utc))
        self.assertEqual(before["quote_rate"], {"numerator": 0, "denominator": 0, "immature": 1, "late": 0, "rate": None})
        self.assertEqual((before["buyer_confirmed"], before["validated"]), (1, 1))
        at_deadline = demand_pilot.summarise(self.conn, "q-imm", as_of=datetime(2026, 11, 8, tzinfo=timezone.utc))
        self.assertEqual((at_deadline["quote_rate"]["numerator"], at_deadline["quote_rate"]["immature"]), (1, 0))

    def test_offsets_are_the_same_instant_and_readers_accept_any_zone(self):
        stored = demand_evidence.lead_events(self.conn, "q-tz", "lead-tz-ok")
        self.assertEqual([event["occurred_at"] for event in stored],
                         ["2026-11-05T00:00:00Z", "2026-11-06T08:30:00Z", "2026-11-08T00:00:00Z"])
        self.assertEqual({lead: self._lead_outcome("q-tz", lead)["bucket"] for lead in ("lead-tz-ok", "lead-tz-late")},
                         {"lead-tz-ok": "success", "lead-tz-late": "late_advance"})
        self.assertEqual(self._lead_outcome("q-tz", "lead-tz-ok")["quote_deadline_at"], DEADLINE)
        beijing = demand_pilot.summarise(self.conn, "q-tz", as_of=AS_OF.astimezone(demand_pilot.BEIJING))
        self.assertEqual(beijing, demand_pilot.summarise(self.conn, "q-tz", as_of=AS_OF))

    def test_many_confirmations_quotes_and_advances_count_the_lead_once(self):
        state = demand_pilot.summarise(self.conn, "q-multi", as_of=AS_OF)
        self.assertEqual(state["quote_rate"], {"numerator": 1, "denominator": 1, "immature": 0, "late": 0, "rate": 1.0})
        self.assertEqual((state["buyer_confirmed"], state["validated"]), (1, 1))    # 超期的那次推进不把线索降级
        self.assertEqual(self._lead_outcome("q-multi", "lead-multi")["quote_deadline_at"], DEADLINE)

    def test_batches_are_independent_and_totals_add_numerators_and_denominators(self):
        self.assertEqual(self._lead_outcome("q-x1", "lead-shared")["bucket"], "success")
        self.assertEqual(self._lead_outcome("q-x2", "lead-shared")["bucket"], "no_quote")   # 另一条同名线索：只有确认
        self.assertEqual(self._lead_outcome("q-x1", "lead-only-x1")["status"], "not_confirmed")
        self.assertEqual([state["quote_rate"] for state in demand_pilot.list_states(self.db, as_of=AS_OF)
                          if state["batch_id"].startswith("q-x")],
                         [{"numerator": 1, "denominator": 1, "immature": 0, "late": 0, "rate": 1.0},
                          {"numerator": 0, "denominator": 1, "immature": 0, "late": 0, "rate": 0.0}])
        # 边界批 1/2、到期批 1/1：合计 2/3，不是两个比率 0.5 与 1.0 的平均
        total = demand_pilot.totals(self.conn, as_of=datetime(2026, 11, 8, tzinfo=timezone.utc))["quote_rate"]
        self.assertEqual((total["numerator"], total["denominator"], total["rate"]), (2, 3, 0.666667))
        self.assertEqual(total, demand_pilot.rate_block(1 + 1, 2 + 1, 0, 0))


class RejectTests(_Base):
    """任何一条不合格，整份文件回滚；库内不留半条事件或镜像回执。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._batch("reject", "q-reject", [_lead(f"lead-{x}", f"91000{i + 1}") for i, x in enumerate("abcdefg")])
        for lead, tag in (("lead-a", "a"), ("lead-b", "b"), ("lead-d", "d")):
            cls._import(f"base-{tag}", "q-reject", lead, [_confirmation(f"c-{tag}"), _quote(f"q-{tag}")])
        cls._import("base-d-advance", "q-reject", "lead-d", [_advance("a-d", quote_event_id="q-d")])
        # lead-e：确认 11-06、报价 11-07、推进 11-09，期限 11-09，按时
        cls._import("base-e", "q-reject", "lead-e", [
            _confirmation("c-e", "2026-11-06T00:00:00Z"), _quote("q-e", "2026-11-07T00:00:00Z"),
            _advance("a-e", "2026-11-09T00:00:00Z", quote_event_id="q-e")])
        cls._batch("other", "q-other", [_lead("lead-x", "980001")])

    def _refused(self, name, batch_id, lead_id, events, now=ENTERED, text=""):
        before = self._snapshot()
        with self.assertRaises(demand_evidence.DemandEvidenceError) as ctx:
            self._import(name, batch_id, lead_id, events, now=now)
        self.assertIn(text, str(ctx.exception))
        self.assertEqual(self._snapshot(), before)

    def test_advance_needs_a_quote_of_the_same_lead_that_covers_the_confirmation(self):
        late = "2026-11-07T00:00:00Z"
        cases = {
            "quantity": [_quote("bad", quantity=25), _advance("bad-a", late, quote_event_id="bad")],
            "spec": [_quote("bad", spec="STM32F103C8T6"), _advance("bad-a", late, quote_event_id="bad")],
            "price": [_quote("bad", unit_price=None), _advance("bad-a", late, quote_event_id="bad")],
            "currency": [_quote("bad", currency=None), _advance("bad-a", late, quote_event_id="bad")],
            "delivery": [_quote("bad", delivery_terms=None), _advance("bad-a", late, quote_event_id="bad")],
            "moq": [_quote("bad", moq=50), _advance("bad-a", late, quote_event_id="bad")],
            "valid_until": [_quote("bad", valid_until="2026-11-06T06:00:00Z"), _advance("bad-a", late, quote_event_id="bad")],
            "quote-first": [_quote("bad", "2026-11-04T00:00:00Z"), _advance("bad-a", late, quote_event_id="bad")],
            "order": [_quote("bad", "2026-11-07T12:00:00Z"), _advance("bad-a", "2026-11-07T06:00:00Z", quote_event_id="bad")],
            "buyer": [_quote("bad"), _advance("bad-a", late, quote_event_id="bad", organization="别家")],
        }
        expected = {"quantity": "数量与已确认数量 10 不符", "spec": "规格与买家确认不符", "price": "缺价格",
                    "currency": "缺币种", "delivery": "缺交付条款", "moq": "起订量 MOQ 50 高于已确认数量 10",
                    "valid_until": "报价已过有效期", "quote-first": "报价早于买家确认时刻", "order": "早于报价",
                    "buyer": "买家不一致"}
        for name, events in cases.items():
            self._refused(f"gap-{name}", "q-reject", "lead-a", events, text=expected[name])

    def test_missing_items_are_kept_as_evidence_but_never_make_a_success(self):
        # 缺价格、币种、交付条款的报价可以留档，但不是有效报价：线索留在分母，不产生分子
        self._batch("weak", "q-weak", [_lead("lead-weak", "918001"), _lead("lead-strong", "918002")])
        self._import("weak", "q-weak", "lead-weak", [
            _confirmation("w-c"), _quote("q-weak", unit_price=None, currency=None, delivery_terms=None)])
        self._import("strong", "q-weak", "lead-strong", [_confirmation("w-c2"), _quote("q-good")])
        state = demand_pilot.summarise(self.conn, "q-weak", as_of=AS_OF)
        self.assertEqual((state["quote_rate"]["numerator"], state["quote_rate"]["denominator"]), (0, 2))
        self.assertEqual({lead: self._lead_outcome("q-weak", lead)["bucket"] for lead in ("lead-weak", "lead-strong")},
                         {"lead-weak": "no_quote", "lead-strong": "only_quote"})
        self._refused("weak-advance", "q-weak", "lead-weak", [_advance("weak-a", quote_event_id="q-weak")],
                      text="缺价格")

    def test_misbinding_is_refused(self):
        self._refused("cross-quote", "q-reject", "lead-a", [_advance("x-a", quote_event_id="q-b")],
                      text="不是线索 q-reject/lead-a 的报价")
        self._refused("unknown-quote", "q-reject", "lead-a", [_advance("x-a", quote_event_id="nope")],
                      text="不是线索 q-reject/lead-a 内的报价事件")
        self._refused("no-confirmation", "q-reject", "lead-c", [_advance("x-a", quote_event_id="q-a")],
                      text="尚无买家确认事件")
        self._refused("event-of-other-lead", "q-reject", "lead-b", [_quote("q-a")], text="已属于 q-reject/lead-a")
        self._refused("unknown-batch", "q-nope", "lead-a", [_confirmation()], text="批次 q-nope 不存在")
        self._refused("lead-of-other-batch", "q-reject", "lead-x", [_confirmation()], text="该线索属于批次 q-other")
        self._refused("unknown-lead", "q-reject", "lead-nobody", [_confirmation()], text="不存在")

    def test_event_after_the_entry_time_is_refused(self):
        self._refused("future", "q-reject", "lead-c", [_quote("future-q", "2026-11-20T00:00:01Z")],
                      text="尚未发生的证据不能录入")
        self._import("at-entry", "q-reject", "lead-c", [_quote("edge-q", "2026-11-20T00:00:00Z")])    # 恰在录入时刻：可以

    def test_earlier_contradictory_confirmation_cannot_undo_an_advance(self):
        self.assertEqual(self._lead_outcome("q-reject", "lead-d")["bucket"], "success")
        self._refused("contradictory", "q-reject", "lead-d", [_confirmation("c-early", "2026-11-04T00:00:00Z", quantity=99)],
                      text="早于已有确认 c-d")
        self.assertEqual(self._lead_outcome("q-reject", "lead-d")["bucket"], "success")
        # 内容相同的更早确认只是把期限前移：推进恰好落在新的期限上，仍成立
        self._import("consistent", "q-reject", "lead-d", [_confirmation("c-early", "2026-11-04T00:00:00Z")])
        self.assertEqual(self._lead_outcome("q-reject", "lead-d")["bucket"], "success")
        self.assertEqual(self._lead_outcome("q-reject", "lead-d")["quote_deadline_at"], "2026-11-07T00:00:00Z")
        # 推进晚于前移后的期限：记为超期推进，推进记录还在，不删除
        self._import("consistent-e", "q-reject", "lead-e", [_confirmation("c-early-e", "2026-11-05T00:00:00Z")])
        outcome = self._lead_outcome("q-reject", "lead-e")
        self.assertEqual((outcome["bucket"], outcome["quote_deadline_at"]), ("late_advance", "2026-11-08T00:00:00Z"))
        flags = demand_evidence.lead_flags(
            self.conn.execute("SELECT * FROM demand_receipts WHERE batch_id = 'q-reject'").fetchall(),
            demand_evidence.lead_events(self.conn, "q-reject"), as_of=AS_OF)
        self.assertTrue(flags["lead-e"]["advanced"])

    def test_file_level_rules(self):
        bad = _confirmation("bad")
        cases = {
            "recorded_at": ([dict(bad, recorded_at="2026-11-01T00:00:00Z")], "有未知字段"),
            "type": ([_event("bad", "reply", FIRST)], "只接受"),
            "operator": ([dict(bad, role="operator")], "须由买家或采购负责人提供"),
            "audience": ([dict(bad, role="audience")], "须由买家或采购负责人提供"),
            "link": ([dict(bad, evidence_ref="邮件导出 #12")], "http(s)"),
            "simulated": ([dict(bad, data_class="simulated")], "不得混用"),
            "duplicate": ([dict(bad), dict(bad, at="2026-11-06T00:00:00Z")], "在文件内重复"),
            "empty": ([], "非空数组"),
            "evidence_ref": ([{k: v for k, v in bad.items() if k != "evidence_ref"}], "缺少字段"),
        }
        for name, (events, text) in cases.items():
            self._refused(f"file-{name}", "q-reject", "lead-c", events, text=text)
        for name, data in (("top-level", {"batch_id": "q-reject", "lead_id": "lead-c", "events": [bad], "note": "x"}),
                           ("missing", {"batch_id": "q-reject", "events": [bad]}),
                           ("id", {"batch_id": "Q_Reject", "lead_id": "lead-c", "events": [bad]})):
            path = _write_json(self.base, f"file-{name}", data)
            with self.subTest(name), self.assertRaises(demand_evidence.DemandEvidenceError):
                demand_evidence.load_evidence(path)
        (self.base / "not-json.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(demand_evidence.DemandEvidenceError):
            demand_evidence.load_evidence(self.base / "not-json.json")

    def test_one_bad_event_rolls_back_the_whole_file(self):
        self._refused("half", "q-reject", "lead-f", [_quote("ok-q"), _advance("bad-a", quote_event_id="q-a")],
                      text="尚无买家确认事件")
        self.assertEqual(demand_evidence.lead_events(self.conn, "q-reject", "lead-f"), [])

    def test_mirror_never_rewrites_an_existing_receipt(self):
        fresh = self.base / "fresh.sqlite"
        workbench.WorkbenchStore(fresh, ROOT).close()
        demand_pilot.import_batch(fresh, _write_json(self.base, "mirror", _manifest("q-mirror", "2026-10-30", [
            _lead("lead-g", "919001", [_receipt("g-1")])])), now=ENTERED)
        with self.assertRaises(demand_evidence.DemandEvidenceError) as ctx:
            demand_pilot.import_lead_evidence(fresh, _evidence(self.base, "mirror", "q-mirror", "lead-g", [_confirmation("g-1")]), now=ENTERED)
        self.assertIn("回执 g-1 已存在且内容不同", str(ctx.exception))
        with sqlite3.connect(str(fresh)) as conn:
            self.assertEqual(conn.execute("SELECT direction FROM demand_receipts WHERE receipt_id = 'g-1'").fetchone()[0], "outbound")
            self.assertEqual(conn.execute("SELECT count(*) FROM sqlite_master WHERE name = 'demand_lead_events'").fetchone()[0], 0)


class _LegacyBase(_Base):
    """旧库：没有事件表，只有清单与我方外发；买家来向回执是过去直接写库的（当时没有产品入口）。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._batch("old", "q-old", [_lead("old-a", "990001", [_receipt("old-out-1")]), _lead("old-b", "990002"),
                                    _lead("old-c", "990003")])
        _add_buyer_receipts(cls.db, [
            ("q-old", "old-a", "rc-c", "buyer_confirmation"), ("q-old", "old-a", "rc-v", "buyer_advance"),
            ("q-old", "old-b", "rc-v2", "buyer_advance"),          # 只有推进，没有确认
        ])
        with sqlite3.connect(str(cls.db)) as conn:                  # 这条确认发生在 11-25
            conn.execute(
                "INSERT INTO demand_receipts (batch_id, lead_id, receipt_id, direction, recipient_role, recipient,"
                " sent_at, sender, url, body, result) VALUES ('q-old', 'old-c', 'rc-late', 'buyer_confirmation',"
                " 'poster', '合成发帖人', '2026-11-25T00:00:00Z', '合成买家',"
                " 'https://forum.example.test/t/990003/3', '合成买家来向内容', '')")


class LegacyTests(_LegacyBase):
    def test_old_database_reads_without_writing_and_without_the_events_table(self):
        tables = lambda: {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertNotIn("demand_lead_events", tables())
        state = demand_pilot.summarise(self.conn, "q-old", as_of=AS_OF)
        # 旧确认按可得时刻保留分母；旧推进绑不到有效报价，不能据此判成功
        self.assertEqual(state["quote_rate"], {"numerator": 0, "denominator": 2, "immature": 0, "late": 0, "rate": 0.0})
        self.assertEqual((state["buyer_confirmed"], state["validated"], state["receipts"]), (2, 2, 1))
        self.assertEqual(len(demand_pilot.list_states(self.db, as_of=AS_OF)), 1)
        self.assertIn("quote_rate", demand_pilot.totals(self.conn, as_of=AS_OF))
        self.assertNotIn("demand_lead_events", tables())
        conn = sqlite3.connect(f"file:{self.db}?mode=ro", uri=True)             # 只读打开也照常读
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        self.assertEqual(demand_pilot.summarise(conn, "q-old", as_of=AS_OF)["quote_rate"]["denominator"], 2)

    def test_legacy_receipts_follow_their_available_time(self):
        before = datetime(2026, 11, 4, tzinfo=timezone.utc)
        state = demand_pilot.summarise(self.conn, "q-old", as_of=before)
        self.assertEqual((state["quote_rate"], state["buyer_confirmed"], state["validated"]), (ZERO, 0, 0))
        at_sent = demand_pilot.summarise(self.conn, "q-old", as_of=datetime(2026, 11, 5, tzinfo=timezone.utc))
        # 11-05 的确认已算；它的报价时限（11-08）还没到，所以是「时限未满」；11-25 的那条此时还不算
        self.assertEqual((at_sent["buyer_confirmed"], at_sent["validated"], at_sent["quote_rate"]["immature"],
                          at_sent["quote_rate"]["denominator"]), (1, 2, 1, 0))
        html = demand_pilot.render_detail(self.db, "q-old", "old-a")
        self.assertIn("录入时间未记录", html)                              # 不假造录入时间
        self.assertNotIn("录入时刻", html)


class LegacyAdoptionTests(_LegacyBase):
    """旧确认之后补结构化证据：旧回执留在分母里，新链可以成立，同一条线索只计一次。"""

    def test_quote_event_named_like_a_legacy_confirmation_does_not_swallow_it(self):
        self._import("same-name", "q-old", "old-a", [_quote("rc-c")])
        state = demand_pilot.summarise(self.conn, "q-old", as_of=AS_OF)
        self.assertEqual((state["quote_rate"]["denominator"], state["buyer_confirmed"]), (2, 2))
        self.assertEqual(self._lead_outcome("q-old", "old-a")["bucket"], "no_quote")   # 没有结构化确认，报价无从判有效

    def test_structured_confirmation_joins_a_legacy_one_without_double_counting(self):
        self._import("structured", "q-old", "old-a", [
            _confirmation("rc-c2", FIRST), _quote("old-q"), _advance("old-a2", quote_event_id="old-q")])
        state = demand_pilot.summarise(self.conn, "q-old", as_of=AS_OF)
        self.assertEqual((state["quote_rate"]["numerator"], state["quote_rate"]["denominator"]), (1, 2))
        self.assertEqual((state["buyer_confirmed"], state["validated"]), (2, 2))


class QuoteWindowTextTests(_Base):
    """批次页「报价窗」：零分母也写出分子、分母与「暂无数据」并说明原因（V1 对无成熟样本的要求）；
    有已满样本时给 1 位小数的百分比，不再写容易误解的「不给比率」。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._batch("q-window", "q-window", [_lead("window-outbound-only", "955001", [_receipt("window-out-1")])])

    def _window(self, numerator, denominator, **counts) -> str:
        state = {"quote_rate": demand_pilot.rate_block(numerator, denominator, **counts), "quote_deadline_hours": 72}
        return demand_pilot._quote_window(state)

    def test_batch_page_without_buyer_confirmation_shows_zero_over_zero(self):
        html = demand_pilot.render_batch(self.db, "q-window")              # 只有我方外发回执的批次
        self.assertIn("本批尚无买家确认，未起算", html)                    # 保留未起算的原因
        self.assertIn("限时有效报价率 0/0 · 暂无数据", html)
        self.assertNotIn("不给比率", html)

    def test_confirmed_but_none_matured_shows_zero_over_zero(self):
        text = self._window(0, 0, immature=2)
        self.assertIn("时限未满 2 条", text)
        self.assertIn("限时有效报价率 0/0 · 暂无数据", text)

    def test_matured_sample_gives_one_decimal_rate(self):
        text = self._window(2, 5, immature=1, late=1)
        self.assertIn("时限已满 5 条，其中按时 2 条、超期推进 1 条", text)
        self.assertIn("时限未满 1 条", text)
        self.assertIn("限时有效报价率 2/5（40.0%）", text)
        self.assertNotIn("不给比率", text)
        self.assertNotIn("暂无数据", text)


class ServiceTests(unittest.TestCase):
    """普通服务上的正常入口：POST 路由、页面与 CLI；显式 --replay 拒绝。"""

    def _build(self, *, replay_only=False):
        tmp = tempfile.TemporaryDirectory(prefix="pigsy-quote-service-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        shutil.copytree(ROOT / "fixtures" / "web-demo", self.base / "web-demo")
        store = webstore.Store(self.base / "web-demo", "replay")
        self.assertEqual(store.startup()["fatal"], [])
        wb = workbench.WorkbenchStore(self.base / "ops.sqlite", ROOT, extra_roots=(self.base,), replay_only=replay_only)
        self.addCleanup(wb.close)
        return web.App(store, workbench=wb)

    def _post(self, app, path, form):
        status, ctype, body = app.post(path, "127.0.0.1:8765", urlencode(form).encode("utf-8"), {})
        return status, ctype.split(";")[0], json.loads(body.decode("utf-8"))

    def _get(self, app, path):
        status, _, body = app.get(path, "127.0.0.1:8765")
        return status, body.decode("utf-8")

    def _seed(self, app):
        """经正常入口导入一份只有 1 条线索的合成清单，返回该线索的证据文件。"""
        manifest = _write_json(self.base, "service", _manifest("q-service", "2026-10-30", [_lead("lead-s", "910091")]))
        self.assertEqual(self._post(app, "/demand-pilot/import", {"data_file": str(manifest)})[0], 200)
        return _evidence(self.base, "service-evidence", "q-service", "lead-s", [_confirmation(), _quote(), _advance()])

    def _post_evidence(self, app, path):
        return self._post(app, "/demand-pilot/import-evidence", {"evidence_file": str(path)})

    def test_evidence_import_is_idempotent_and_status_reports_the_quote_rate(self):
        app = self._build()
        path = self._seed(app)
        rate = {"numerator": 1, "denominator": 1, "immature": 0, "late": 0, "rate": 1.0}
        status, ctype, state = self._post_evidence(app, path)
        self.assertEqual((status, ctype, state["actions"], state["quote_rate"]),
                         (200, "application/json", {"events_added": 3, "events_duplicate": 0}, rate))
        status, _, again = self._post_evidence(app, path)
        self.assertEqual((status, again["actions"], again["quote_rate"]),
                         (200, {"events_added": 0, "events_duplicate": 3}, rate))
        status, body = self._get(app, "/demand-pilot?format=json")
        self.assertEqual(json.loads(body)["batches"][0]["quote_rate"], rate)

    def test_pages_show_the_quote_rate_and_buyer_evidence_without_counting_outreach(self):
        app = self._build()
        self._post_evidence(app, self._seed(app))
        status, batch = self._get(app, "/demand-pilot/q-service")
        self.assertEqual(status, 200)
        self.assertIn("限时有效报价率 1/1（100.0%）", batch)                  # 1 位小数的百分比
        self.assertNotIn("本批尚无买家确认", batch)
        self.assertNotIn("不给比率", batch)
        status, detail = self._get(app, "/demand-pilot/q-service/lead-s")
        self.assertEqual(status, 200)
        self.assertEqual(detail.count('<li data-demand-event='), 3)           # 确认、报价、推进各一条
        self.assertIn("买家来向证据", detail)
        self.assertIn("按时成功", detail)
        self.assertRegex(detail, r'录入时刻 <span class="mono">\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z')   # 真实时钟
        # 镜像回执不进「我方外发回执」，只经事件行显示一次：外联是 0 条，通过验证是 1 条
        self.assertIn("共 0 条；是我方发出的联系", detail)
        self.assertNotIn('data-demand-receipt="c1"', detail)
        self.assertNotIn('data-demand-receipt="a1"', detail)
        _, index = self._get(app, "/demand-pilot")
        self.assertIn('id="demand-total-receipts">0<', index)
        self.assertIn('id="demand-total-validated">1<', index)

    def test_replay_workbench_and_files_outside_the_project_are_refused(self):
        app = self._build()
        db = app.workbench.db_path
        path = self._seed(app)
        outside = tempfile.TemporaryDirectory(prefix="pigsy-quote-outside-")
        self.addCleanup(outside.cleanup)
        stray = _evidence(Path(outside.name), "stray", "q-service", "lead-s", [_confirmation()])
        self.assertEqual(self._post_evidence(app, stray)[:2], (409, "application/json"))
        status, _, body = self._post(app, "/demand-pilot/import-evidence", {})
        self.assertEqual((status, body["error"]), (409, "需要且只需要一个 evidence_file"))
        replay = self._build(replay_only=True)
        status, _, body = self._post(replay, "/demand-pilot/import-evidence", {"evidence_file": str(path)})
        self.assertEqual(status, 409)
        self.assertIn("--replay", body["error"])
        with sqlite3.connect(str(db)) as conn:                                # 被拒绝的导入一行都没写
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM sqlite_master WHERE name = 'demand_lead_events'").fetchone()[0], 0)

    def test_cli_import_evidence_through_the_running_service(self):
        app = self._build()
        path = self._seed(app)
        server = web.Server(0, app)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_address[1]}"
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def cli(*args):
            return subprocess.run([sys.executable, "-m", "pigsy_scout.demand_pilot", *args],
                                  cwd=ROOT, capture_output=True, text=True)

        proc = cli("import-evidence", "--url", url, "--evidence-file", str(path))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["quote_rate"]["rate"], 1.0)
        for _ in range(2):                                                     # 重复执行不增加任何计数
            proc = cli("import-evidence", "--url", url, "--evidence-file", str(path))
            self.assertEqual((proc.returncode, json.loads(proc.stdout)["actions"]["events_added"]), (0, 0))
        proc = cli("status", "--url", url)
        self.assertEqual(json.loads(proc.stdout)["batches"][0]["quote_rate"]["numerator"], 1)
        proc = cli("import-evidence", "--url", url)                            # 缺 --evidence-file：退出码 2
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
