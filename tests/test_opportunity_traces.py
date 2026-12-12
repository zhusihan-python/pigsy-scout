"""共享只读判据 opportunity_traces 的专项测试（G2 LOT · D3 · WIRE）。只用临时合成库，不碰任何产品库。"""

from __future__ import annotations

import contextlib
from pathlib import Path
import sqlite3
import tempfile
import unittest

from pigsy_scout import opportunity_identity, opportunity_traces as traces, workbench

DC = "simulated"
BARE, MERGED, EARLIER, OTHER = '["ocds-w", "*"]', '["find_tender:ocds-w", "*"]', '["ocds-w-old", "*"]', '["other", "*"]'
WHOLE_ITEM = {"item_key": "ocds-w|*|*", "ocid": "ocds-w", "round_id": "*", "lot_id": "*"}

# 可选业务表 → 判据读的列。真实表的列名由 api/tests/test_opportunity_traces_sync.py 用真实落库核对
TABLES = {
    traces.NOTES_TABLE: "entity_id TEXT",
    traces.MATERIALS_TABLE: "scope TEXT, subject TEXT",
    traces.HANDOVER_TABLE: "opportunity_key TEXT, data_class TEXT",
    traces.ASSESSMENTS_TABLE: "opportunity_key TEXT, data_class TEXT",
    traces.ACTIONS_TABLE: "opportunity_id TEXT",
}


def ref(lead_key: str) -> str:
    return opportunity_identity.workbench_opportunity_id(DC, lead_key)


CURRENT, EARLIER_REF, OTHER_REF = ref(BARE), ref(EARLIER), ref(OTHER)
REFS = [CURRENT, EARLIER_REF]  # 现行引用在前，归并前的引用在后
ROW = {"data_class": DC, "lead_key": BARE, "opportunity_key": "find_tender|ocds-w|*|*", "discoveries": []}
SUBJECT = f"{DC}/{BARE}"


class CriterionTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(prefix="pigsy-wire-")
        self.addCleanup(self._dir.cleanup)
        self.dir = Path(self._dir.name)
        self.db = self.dir / "wb.sqlite"

    def create(self, *tables: str) -> None:
        with contextlib.closing(self.connect()) as conn:
            for table in tables:
                conn.execute(f"CREATE TABLE {table} ({TABLES[table]})")
            conn.commit()

    def insert(self, table: str, columns: str, *params: tuple) -> None:
        marks = ", ".join("?" * len(columns.split(",")))
        with contextlib.closing(self.connect()) as conn:
            conn.executemany(f"INSERT INTO {table} ({columns}) VALUES ({marks})", params)
            conn.commit()

    def connect(self, db: Path | None = None) -> sqlite3.Connection:
        return sqlite3.connect(str(db or self.db))

    def check(self, views: traces.TraceViews | None = None, db: Path | None = None) -> bool | None:
        return traces.operator_traces(db or self.db, ROW, refs=REFS, views=views)

    def tables(self) -> list[str]:
        with contextlib.closing(self.connect()) as conn:
            return [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]

    def test_a_database_without_the_optional_tables_has_no_trace_and_gains_none(self):
        self.assertIs(self.check(), False)
        self.assertEqual(self.tables(), [], "只读：没有的表不替它建")

    def test_each_kind_of_trace_is_found_by_its_own_key(self):
        cases = [
            ("核查记录", traces.NOTES_TABLE, "entity_id", (CURRENT,), (OTHER_REF,)),
            ("可信资料", traces.MATERIALS_TABLE, "scope, subject", (traces.OPPORTUNITY_MATERIAL_SCOPE, SUBJECT),
             (traces.OPPORTUNITY_MATERIAL_SCOPE, f"{DC}/{OTHER}")),
            ("项目交接", traces.HANDOVER_TABLE, "opportunity_key, data_class", (ROW["opportunity_key"], DC),
             ("find_tender|other|*|*", DC)),
            ("收益评估", traces.ASSESSMENTS_TABLE, "opportunity_key, data_class", (ROW["opportunity_key"], DC),
             ("find_tender|other|*|*", DC)),
            ("动作登记", traces.ACTIONS_TABLE, "opportunity_id", (CURRENT,), (OTHER_REF,)),
        ]
        for index, (label, table, columns, mine, theirs) in enumerate(cases):
            with self.subTest(trace=label):
                self.db = self.dir / f"case-{index}.sqlite"  # 每类一个空库：别的类留下的痕迹不串进来
                self.create(table)
                self.insert(table, columns, theirs)
                self.assertIs(self.check(), False, f"{label}：别人的记录不算")
                self.insert(table, columns, mine)
                self.assertIs(self.check(), True, f"{label}：按读取时刻看到刚写下的记录")

    def test_traces_left_under_an_earlier_reference_still_count(self):
        for label, table, columns in (("核查记录", traces.NOTES_TABLE, "entity_id"),
                                      ("动作登记", traces.ACTIONS_TABLE, "opportunity_id")):
            with self.subTest(trace=label):
                self.create(table)
                self.insert(table, columns, (EARLIER_REF,))
                self.assertIs(self.check(), True, f"{label}：归并前引用下的记录也算")

    def test_an_unreadable_database_cannot_confirm_absence(self):
        missing = self.dir / "nowhere" / "wb.sqlite"
        self.assertIsNone(self.check(db=missing))
        self.assertFalse(missing.exists(), "只读：读不了的库不替它建")
        garbage = self.dir / "garbage.sqlite"
        garbage.write_bytes(b"this is not a database at all")
        self.assertIsNone(self.check(db=garbage), "库读不出来：无法确认")

    def test_a_table_that_cannot_be_read_is_unconfirmed_not_empty(self):
        with contextlib.closing(self.connect()) as conn:  # 表在、结构不对：真读不出来
            conn.execute(f"CREATE TABLE {traces.NOTES_TABLE} (something_else TEXT)")
            conn.commit()
        self.assertIsNone(self.check(), "实际读取异常算无法确认，不算没有痕迹")

    def test_injected_views_and_table_reads_agree_on_the_same_stored_rows(self):
        def found(table, where, params):
            with contextlib.closing(self.connect()) as conn:
                return conn.execute(f"SELECT 1 FROM {table} WHERE {where}", params).fetchone() is not None

        def handover(row):
            started = found(traces.HANDOVER_TABLE, "opportunity_key = ? AND data_class = ?",
                            (row["opportunity_key"], row["data_class"]))
            return {"project_id": "prj-synthetic", "stage": "implementation" if started else None}

        views = traces.TraceViews(
            notes=lambda opportunity: [{}] * found(traces.NOTES_TABLE, "entity_id = ?", (opportunity,)),
            materials=lambda scope, subject: ({"subject": subject} if found(
                traces.MATERIALS_TABLE, "scope = ? AND subject = ?", (scope, subject)) else None),
            handover=handover)
        stored = [
            (traces.NOTES_TABLE, "entity_id", (CURRENT,)),
            (traces.NOTES_TABLE, "entity_id", (EARLIER_REF,)),
            (traces.MATERIALS_TABLE, "scope, subject", (traces.OPPORTUNITY_MATERIAL_SCOPE, SUBJECT)),
            (traces.HANDOVER_TABLE, "opportunity_key, data_class", (ROW["opportunity_key"], DC)),
            (traces.ASSESSMENTS_TABLE, "opportunity_key, data_class", (ROW["opportunity_key"], DC)),
            (traces.ACTIONS_TABLE, "opportunity_id", (EARLIER_REF,)),
        ]
        self.create(*TABLES)
        self.assertIs(self.check(), False)
        self.assertIs(self.check(views), False)
        for table, columns, params in stored:
            with self.subTest(table=table, params=params):
                self.insert(table, columns, params)
                self.assertIs(self.check(), True, "读表分支")
                self.assertIs(self.check(views), True, "视图分支")

    def test_a_view_decides_its_own_kind_and_a_failed_read_stays_unconfirmed(self):
        asked = []

        def notes(opportunity):
            asked.append(opportunity)
            return [{"note_id": "note-synthetic"}]

        self.assertIs(self.check(traces.TraceViews(notes=notes)), True, "视图说有就有，不去读表")
        self.assertEqual(asked, REFS[:1], "按现行引用先问，答有即止")

        def boom(opportunity):
            raise RuntimeError("读不出来")

        self.assertIsNone(self.check(traces.TraceViews(notes=boom)), "视图读不出来就是无法确认")
        self.assertIsNone(self.check(traces.TraceViews(handover=lambda row: None)), "项目定位块不是字典：无法确认")
        self.create(traces.ACTIONS_TABLE)
        self.insert(traces.ACTIONS_TABLE, "opportunity_id", (CURRENT,))
        nothing = traces.TraceViews(notes=lambda opportunity: [], materials=lambda scope, subject: None,
                                    handover=lambda row: {"stage": None})
        self.assertIs(self.check(nothing), True, "视图都说没有，动作登记读表仍能看到")


class TracedRefsTest(unittest.TestCase):
    def test_the_current_reference_comes_first_and_merged_away_ones_follow(self):
        class Workbench:
            broken = ()

            def get_run(self, run_id):
                if run_id in self.broken:
                    raise workbench.WorkbenchError(f"运行 {run_id} 不存在")
                return {"connector": "find_tender", "items": [WHOLE_ITEM]}

        def row(lead_key, *run_ids):
            return {**ROW, "lead_key": lead_key, "discoveries": [{"run_id": run_id, "item_key": WHOLE_ITEM["item_key"]}
                                                                 for run_id in run_ids]}

        wb = Workbench()
        self.assertEqual(traces.traced_refs(wb, row(BARE, "run-w")), [CURRENT], "没归并过：只有现行引用")
        self.assertEqual(traces.traced_refs(wb, row(MERGED, "run-w")), [ref(MERGED), CURRENT],
                         "归并后的现行引用在前，它归并前用过的裸键引用在后")
        Workbench.broken = ("run-w",)
        self.assertEqual(traces.traced_refs(wb, row(MERGED, "run-w")), [ref(MERGED)], "运行读不到的那项发现无从还原")
        Workbench.broken = ()


if __name__ == "__main__":
    unittest.main()
