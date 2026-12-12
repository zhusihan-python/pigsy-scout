"""需求线索计数的各读取口径（G2 D5）：工作概览、商机中心的需求线索列表与详情、内部核查。

summarise / totals 按线索去重后，其余读数必须给出同一个数：工作概览的批次行与合计、需求线索列表里
「买家确认」「通过验证」为真的行数。详情仍逐张列出回执（去重只发生在计数上）；内部核查记录
（包括结果为「已核实」的）不算买家确认。

全部在临时隔离目录上运行：合成清单经产品导入入口写入，买家来向回执直接写隔离库（没有产品入口），
零外联、不动试用库与现有服务。
"""

from __future__ import annotations

import contextlib
import json
import tempfile
import unittest
from pathlib import Path

from api.tests.test_admin import AdminServer, make_admin_config
from pigsy_scout import demand_pilot
from tests.test_demand_pilot_counts import _add_buyer_receipts, _lead, _manifest, _receipt

DEMAND = "/api/v1/admin/demand-leads"
OVERVIEW = "/api/v1/admin/overview"
STATE_KEYS = ("leads", "evidence", "matured", "immatured", "buyer_confirmed", "validated")
NOTE = {
    "question": "规格与数量是否已核实？",
    "result": "verified",
    "note": "已核对定价表。",
    "evidence_ref": "标书 P1424 定价表",
    "follow_up": "无",
    "operator": "G2 D5 测试运营",
    "idempotency_key": "g5-note-1",
}


class DemandCountReadingsTest(unittest.TestCase):
    """正常（非回放）管理工作台：两批各有一条叫 lead-a 的线索，甲批 lead-a 有重复的确认与推进回执。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-d5-readings-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp, extra={"replay_only": False}))
        cls.addClassCleanup(cls.srv.stop)
        cls.srv.token = cls.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        cls.db = cls.tmp / "wb.sqlite"
        demand_pilot.import_batch(cls.db, cls._write("a.json", _manifest("g5-a", "2026-10-30", [
            _lead("lead-a", "910001", [_receipt("rc-out-1"), _receipt("rc-out-2")]),
            _lead("lead-b", "910002"),
        ])))
        demand_pilot.import_batch(cls.db, cls._write("b.json", _manifest("g5-b", "2026-11-05", [
            _lead("lead-a", "920001"),
            _lead("lead-d", "920002"),
        ])))
        _add_buyer_receipts(cls.db, [
            ("g5-a", "lead-a", "rc-c1", "buyer_confirmation"), ("g5-a", "lead-a", "rc-c2", "buyer_confirmation"),
            ("g5-a", "lead-a", "rc-v1", "buyer_advance"),
            ("g5-b", "lead-a", "rc-c3", "buyer_confirmation"),
        ])

    @staticmethod
    def _write(name: str, data: dict) -> Path:
        path = DemandCountReadingsTest.tmp / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def _states(self) -> dict:
        return {state["batch_id"]: state for state in demand_pilot.list_states(self.db)}

    def _items(self) -> list[dict]:
        status, body = self.srv.req("GET", DEMAND)
        self.assertEqual(status, 200, body)
        return body["data"]["items"]

    @staticmethod
    def _at(items: list[dict], batch_id: str, lead_id: str) -> dict:
        return next(item for item in items if (item["batch_id"], item["lead_id"]) == (batch_id, lead_id))

    def test_overview_batches_and_totals_match_summarise_and_totals(self):
        status, body = self.srv.req("GET", OVERVIEW)
        self.assertEqual(status, 200, body)
        demand = body["data"]["demand_leads"]
        states = self._states()
        self.assertEqual(demand["state"], "ok")
        self.assertEqual({row["batch_id"] for row in demand["batches"]}, {"g5-a", "g5-b"})
        for row in demand["batches"]:
            for key in STATE_KEYS:
                self.assertEqual(row[key], states[row["batch_id"]][key], (row["batch_id"], key))
        with contextlib.closing(demand_pilot._connect(self.db)) as conn:
            totals = demand_pilot.totals(conn)
        for key in STATE_KEYS:
            self.assertEqual(demand[key], totals[key], key)
        # 跨批同名的 lead-a 各算一次：确认 1 + 1，推进 1 + 0
        self.assertEqual((demand["leads"], demand["buyer_confirmed"], demand["validated"]), (4, 2, 1))

    def test_list_rows_marked_confirmed_match_lead_counts(self):
        marks: dict = {}
        for item in self._items():
            counted = marks.setdefault(item["batch_id"], [0, 0, 0])
            counted[0] += 1
            counted[1] += item["buyer_confirmed"]
            counted[2] += item["validated"]
        states = self._states()
        self.assertEqual(set(marks), set(states))
        for batch_id, (leads, confirmed, validated) in marks.items():
            self.assertEqual((leads, confirmed, validated),
                             (states[batch_id]["leads"], states[batch_id]["buyer_confirmed"],
                              states[batch_id]["validated"]), batch_id)

    def test_detail_keeps_every_receipt_and_notes_are_not_confirmation(self):
        items = self._items()
        detail = self.srv.req("GET", f"{DEMAND}/{self._at(items, 'g5-a', 'lead-a')['id']}")[1]["data"]
        self.assertEqual((detail["buyer_confirmed"], detail["validated"]), (True, True))
        self.assertEqual(sorted(r["receipt_id"] for r in detail["receipts"]),
                         ["rc-c1", "rc-c2", "rc-out-1", "rc-out-2", "rc-v1"])
        self.assertIn("已取得买家来向确认", detail["judgment"])
        # 内部核查（结果「已核实」）不算买家确认：lead-b 没有买家来向回执，核查前后批次计数不变
        target = self._at(items, "g5-a", "lead-b")
        before = self._states()
        status, body = self.srv.req("POST", f"{DEMAND}/{target['id']}/notes", NOTE)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["note"]["result_label"], "已核实")
        self.assertEqual(self._states(), before)
        row = self._at(self._items(), "g5-a", "lead-b")
        self.assertEqual((row["buyer_confirmed"], row["validated"], row["notes_count"]), (False, False, 1))


if __name__ == "__main__":
    unittest.main()
