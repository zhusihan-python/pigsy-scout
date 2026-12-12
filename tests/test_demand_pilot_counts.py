"""需求线索批次的确认与推进计数（G2 D5）：固定时点回归。

计数单位是去重后的「一个潜在买家的一项需求」：批次内以 lead_id 分别去重买家确认与推进；跨批同名
（lead_id 相同、原帖不同）各批独立统计。我方外发仍是回执行数（receipts）与去重线索数（contacted_leads），
语义不变；内部核查不算确认；成熟边界与「未满不给确认率」不变。

只用临时库与合成清单，不读 data/ 运营库，不联网。买家来向回执没有产品写入入口（G2 D4），
用例直接写隔离库，只为核对读模型的计数口径。
在仓库根目录运行：python3 -m unittest tests.test_demand_pilot_counts
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from pigsy_scout import demand_pilot, workbench

ROOT = Path(__file__).resolve().parent.parent
# 发现日 2026-10-30 只有北京时间日期：次日 00:00 再满 14 天 = 2026-11-14 00:00 +08:00
BEFORE = datetime(2026, 11, 13, 15, 59, 59, tzinfo=timezone.utc)
BOUNDARY = datetime(2026, 11, 13, 16, 0, 0, tzinfo=timezone.utc)
AFTER = datetime(2026, 11, 20, 0, 0, 0, tzinfo=timezone.utc)


def _receipt(receipt_id: str) -> dict:
    """我方外发回执：清单里唯一能写的方向。"""

    return {"receipt_id": receipt_id, "direction": "outbound", "kind": "poster", "sender": "合成运营",
            "recipient": "合成发帖人", "sent_at": "2026-11-02T09:00:00Z", "url": "https://forum.example.test/t/910001/2",
            "body": "合成外联内容", "result": ""}


def _lead(lead_id: str, post: str, receipts=()) -> dict:
    return {
        "lead_id": lead_id, "title": f"合成需求 {lead_id}", "status": "manual", "posted_at": "2026-10-29T10:00:00Z",
        "post_url": f"https://forum.example.test/t/{post}", "post_summary": "合成摘要", "next_check": "核对规格与数量",
        "parts": [{"part": "STM32L433RCT6P", "manufacturer": "ST", "role": "采购标的"}], "related_urls": [],
        "payer_keys": [], "receipts": list(receipts),
        "supply_evidence": [{"part": "STM32L433RCT6P", "channel": "合成渠道", "basis": "当日实页",
                             "observed_at": "2026-10-30", "observation": "合成观察",
                             "url": "https://example.test/stock"}],
    }


def _manifest(batch_id: str, first_discovered_at: str, leads: list[dict]) -> dict:
    return {"batch_id": batch_id, "title": f"合成批次 {batch_id}", "data_class": "operational",
            "record_source": "G2 D5 合成清单", "recorded_at": first_discovered_at,
            "first_discovered_at": first_discovered_at, "quote_deadline_hours": 72, "leads": leads}


def _add_buyer_receipts(db: Path, rows: list[tuple[str, str, str, str]]) -> None:
    """直接写隔离库（产品没有买家来向回执的入口）：rows = (批次, 线索, 回执号, 方向)。"""

    with sqlite3.connect(str(db)) as conn:
        conn.executemany(
            "INSERT INTO demand_receipts (batch_id, lead_id, receipt_id, direction, recipient_role, recipient,"
            " sent_at, sender, url, body, result) VALUES (?, ?, ?, ?, 'poster', '合成发帖人',"
            " '2026-11-05T00:00:00Z', '合成买家', 'https://forum.example.test/t/910001/3', '合成买家来向内容', '')",
            rows)


class CountByLeadTests(unittest.TestCase):
    """三批：甲批 3 条线索，乙批 2 条，丙批 1 条。甲、乙两批各有一条叫 lead-a 的线索（原帖不同）。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-d5-counts-")
        cls.addClassCleanup(cls._tmp.cleanup)
        base = Path(cls._tmp.name)
        cls.db = base / "ops.sqlite"
        workbench.WorkbenchStore(cls.db, ROOT).close()
        cls.imported = demand_pilot.import_batch(cls.db, cls._write(base, "a.json", _manifest("g5-a", "2026-10-30", [
            _lead("lead-a", "910001", [_receipt("rc-out-1")]),
            _lead("lead-b", "910002", [_receipt("rc-out-2"), _receipt("rc-out-3")]),
            _lead("lead-c", "910003"),
        ])), now=AFTER)
        demand_pilot.import_batch(cls.db, cls._write(base, "b.json", _manifest("g5-b", "2026-11-05", [
            _lead("lead-a", "920001"),
            _lead("lead-d", "920002"),
        ])), now=AFTER)
        demand_pilot.import_batch(cls.db, cls._write(base, "c.json", _manifest("g5-c", "2026-10-30", [
            _lead("lead-e", "930001"),
        ])), now=AFTER)
        _add_buyer_receipts(cls.db, [
            # 甲批 lead-a：确认、推进各两张回执（同一条线索的重复回执）
            ("g5-a", "lead-a", "rc-c1", "buyer_confirmation"), ("g5-a", "lead-a", "rc-c2", "buyer_confirmation"),
            ("g5-a", "lead-a", "rc-v1", "buyer_advance"), ("g5-a", "lead-a", "rc-v2", "buyer_advance"),
            # 甲批 lead-c：只有推进，没有确认
            ("g5-a", "lead-c", "rc-v3", "buyer_advance"),
            # 乙批 lead-a（与甲批同名，另一条线索）：一张确认
            ("g5-b", "lead-a", "rc-c3", "buyer_confirmation"),
        ])
        cls.conn = demand_pilot._connect(cls.db)
        cls.addClassCleanup(cls.conn.close)

    @staticmethod
    def _write(base: Path, name: str, data: dict) -> Path:
        path = base / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def _totals(self, as_of: datetime) -> dict:
        return demand_pilot.totals(self.conn, as_of=as_of)

    def test_duplicates_count_once_per_lead_and_batches_stay_independent(self):
        first = demand_pilot.summarise(self.conn, "g5-a", as_of=AFTER)
        second = demand_pilot.summarise(self.conn, "g5-b", as_of=AFTER)
        third = demand_pilot.summarise(self.conn, "g5-c", as_of=AFTER)
        # 买家确认、通过验证按线索去重：甲批两张确认回执是同一条线索；推进的是 lead-a 与 lead-c 两条
        self.assertEqual((first["leads"], first["buyer_confirmed"], first["validated"]), (3, 1, 2))
        self.assertEqual((second["leads"], second["buyer_confirmed"], second["validated"]), (2, 1, 0))
        self.assertEqual((third["leads"], third["buyer_confirmed"], third["validated"]), (1, 0, 0))
        # 我方外发：回执行数与去重线索数，语义不变
        self.assertEqual((first["receipts"], first["contacted_leads"]), (3, 2))
        self.assertEqual((second["receipts"], second["contacted_leads"]), (0, 0))
        # 跨批同名的 lead-a 各算一次：确认 1 + 1 + 0，推进 2 + 0 + 0；乙批（发现日 11-05）此时还没满
        # 报价率与观察期无关：两批各有一条只留确认回执的 lead-a，首次确认 11-05 + 72 小时早已到期，各进 1 个分母；
        # 旧推进回执绑不到有效报价，不产生分子
        legacy_only = {"numerator": 0, "denominator": 2, "immature": 0, "late": 0, "rate": 0.0}
        expected = {"batches": 3, "leads": 6, "evidence": 6, "receipts": 3, "buyer_confirmed": 2, "validated": 2,
                    "contacted_leads": 2, "matured": 4, "immatured": 2, "quote_rate": legacy_only}
        self.assertEqual(self._totals(BOUNDARY), {**expected,
            "confirmation_rate": {"numerator": 1, "denominator": 4, "rate": 1 / 4},
            "contacted_confirmation_rate": {"numerator": 1, "denominator": 3, "rate": 1 / 3}})
        self.assertEqual(self._totals(AFTER), {**expected,
            "confirmation_rate": {"numerator": 2, "denominator": 6, "rate": 2 / 6},
            "contacted_confirmation_rate": {"numerator": 2, "denominator": 4, "rate": 2 / 4}, "matured": 6, "immatured": 0})
        self.assertEqual(self.imported["all_batches"]["buyer_confirmed"], 0)  # 导入时不写买家来向回执

    def test_totals_equal_sum_of_listed_states(self):
        states = demand_pilot.list_states(self.db, as_of=AFTER)
        keys = ("leads", "evidence", "receipts", "buyer_confirmed", "validated", "contacted_leads", "matured",
                "immatured")
        self.assertEqual(self._totals(AFTER), {"batches": len(states),
                                               "confirmation_rate": demand_pilot.confirmation_rate_block(2, 6),
                                               "contacted_confirmation_rate": demand_pilot.confirmation_rate_block(2, 4),
                                               "quote_rate": demand_pilot.rate_block(
                                                   *(sum(state["quote_rate"][key] for state in states)
                                                     for key in demand_pilot.QUOTE_KEYS)),
                                               **{key: sum(state[key] for state in states) for key in keys}})

    def test_fixed_points_around_maturity_and_timezone_equivalence(self):
        # 成熟前 1 秒：全部未满，不给确认率（分母为 0）
        before = demand_pilot.summarise(self.conn, "g5-a", as_of=BEFORE)
        self.assertEqual((before["matured"], before["immatured"], before["buyer_confirmed"]), (0, 3, 1))
        self.assertEqual(demand_pilot._confirm_cell(before),
                         '1 条<br><span class="sub">观察期未满 3 条，不给确认率</span>')
        # 边界（含）：UTC 与北京时间的写法是同一时刻，读数相同
        at_boundary = demand_pilot.summarise(self.conn, "g5-a", as_of=BOUNDARY)
        same_instant = demand_pilot.summarise(self.conn, "g5-a", as_of=BOUNDARY.astimezone(demand_pilot.BEIJING))
        self.assertEqual(at_boundary, same_instant)
        self.assertEqual((at_boundary["matured"], at_boundary["immatured"]), (3, 0))
        self.assertEqual(at_boundary["observation_end_utc"], "2026-11-13T16:00:00Z")
        self.assertEqual(demand_pilot._confirm_cell(at_boundary), '1/3<br><span class="sub">观察期已满 3 条</span>')
        # 时点后移再前移：只有成熟与否随时点变，各计数不变
        after = demand_pilot.summarise(self.conn, "g5-a", as_of=AFTER)
        self.assertEqual({k: v for k, v in after.items() if k not in ("matured", "immatured", "confirmation_rate", "contacted_confirmation_rate")},
                         {k: v for k, v in before.items() if k not in ("matured", "immatured", "confirmation_rate", "contacted_confirmation_rate")})
        self.assertEqual((after["matured"], after["immatured"]), (3, 0))
        self.assertEqual(demand_pilot.summarise(self.conn, "g5-a", as_of=BEFORE), before)

    def test_zero_denominator_and_zero_numerator(self):
        # 乙批在甲批成熟的时点还没满：已有 1 条确认，但不给比率
        early = demand_pilot.summarise(self.conn, "g5-b", as_of=BOUNDARY)
        self.assertEqual((early["matured"], early["immatured"], early["buyer_confirmed"]), (0, 2, 1))
        self.assertIsNone(re.match(r"\d+/\d+<br>", demand_pilot._confirm_cell(early)))
        # 丙批已满且没有确认：分子为 0
        quiet = demand_pilot.summarise(self.conn, "g5-c", as_of=BOUNDARY)
        self.assertEqual((quiet["matured"], quiet["buyer_confirmed"]), (1, 0))
        self.assertEqual(demand_pilot._confirm_cell(quiet), '0/1<br><span class="sub">观察期已满 1 条</span>')

    def test_pages_show_lead_counts_and_keep_every_receipt(self):
        index = demand_pilot.render_index(self.db)
        self.assertIn('id="demand-total-buyer_confirmed">2<', index)
        self.assertIn('id="demand-total-validated">2<', index)
        self.assertIn('id="demand-total-receipts">3<', index)
        batch = demand_pilot.render_batch(self.db, "g5-a")
        self.assertIn("买家确认 1 · 通过验证 2", batch)
        self.assertEqual(batch.count('badge-green">已确认</span>'), 1)
        self.assertEqual(batch.count('badge-green">通过</span>'), 2)
        detail = demand_pilot.render_detail(self.db, "g5-a", "lead-a")
        self.assertIn('badge-green">已确认</span>', detail)
        self.assertIn('badge-green">通过</span>', detail)
        # 两张确认、两张推进回执都还在详情里：去重只发生在计数上
        for receipt_id in ("rc-c1", "rc-c2", "rc-v1", "rc-v2"):
            self.assertIn(f'data-demand-receipt="{receipt_id}"', detail)


if __name__ == "__main__":
    unittest.main()
