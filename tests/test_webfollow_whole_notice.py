"""G2 LOT · D3 整份公告条目与标段条目并存（领域层）：确认被同来源、同公告、同轮次标段覆盖、且没有操作痕迹的整包
不计入统计。

期望值字面写死，不随实现重算。只测领域规则：两个纯函数、用桩工作台喂证据原文的覆盖判定，以及不带工作台的
枚举内核（任务存临时库）；输入全部是合成的，不起服务、不读任何真实库。

钉住的规则：
- 覆盖只认整包自己的发现与它冻结的证据原文：轮次取 tender.id 且全部证据同一轮次，标段取 tender.lots[].id
  且非空、每一个都有同连接器同轮次的标段线索。
- 无法确认覆盖就不返回它：证据原文不可得、跨轮次、标段未全部有线索、连接器不同、没有标段、发现所属运行读不到。
- 枚举只在「确认覆盖 + 没有绑定任务 + 视图确认没有操作痕迹」时把整包移出统计，另行带出。没注入视图、视图说
  无法确认或有痕迹、整包带着任务，都照常计入。任务按线索键绑定，不会转到标段条目上。
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from pigsy_scout import validation, webfollow, workbench

CONNECTOR = "find_tender"
AS_OF, FROM = "2026-11-20T00:00:00Z", "2026-01-01T00:00:00Z"
WHOLE = '["ocds-w", "*"]'
LOT_1 = '["ocds-w", "round-w", "LOT-1"]'
LOT_2 = '["ocds-w", "round-w", "LOT-2"]'
LOT_3 = '["ocds-w", "round-w", "LOT-3"]'
WHOLE_ITEM = "ocds-w|*|*"
COVER = {"round_id": "round-w", "lot_ids": ["LOT-1", "LOT-2"], "cover_by": [LOT_1, LOT_2],
         "evidence": [["ocds-w", "rel-w", "sha-rel-w"]]}


def raw(round_id: str, lots: list[str]) -> str:
    """一条合成的公告记录原文：tender.id 是轮次，lots 是标段。"""

    return json.dumps({"ocid": "ocds-w", "id": "rel-w", "tender": {
        "id": round_id, "lots": [{"id": lot} for lot in lots]}})


def evidence(release_id: str, raw_json: str | None) -> dict:
    return {"ocid": "ocds-w", "release_id": release_id, "raw_json": raw_json, "raw_sha256": f"sha-{release_id}"}


def discovery(run_id: str, item_key: str, connector: str = CONNECTOR) -> dict:
    return {"scout_id": "scout-a", "scout_name": "合成 Scout", "version_id": "v1", "version_tag": "v1",
            "run_id": run_id, "item_key": item_key, "source_id": "src", "connector": connector,
            "source_data_class": "simulated", "ingest_channel": "", "observed_at": "2026-11-01T00:00:00Z",
            "final_outcome": "pass"}


def lead(lead_key: str, *discoveries: dict) -> dict:
    return {"lead_key": lead_key, "opportunity_key": f"{CONNECTOR}|{discoveries[0]['item_key']}",
            "title": "合成公告", "buyer": "合成买方", "first_pooled_at": "2026-11-01T00:00:00Z",
            "sources": {CONNECTOR}, "scout_ids": {"scout-a"}, "scout_names": {"scout-a": "合成 Scout"},
            "discoveries": list(discoveries), "primary_run_id": discoveries[0]["run_id"],
            "primary_item_key": discoveries[0]["item_key"]}


def item_key_of(lead_key: str) -> str:
    return "|".join(json.loads(lead_key))


class StubWorkbench:
    """只实现覆盖判定用到的两个读取；运行记录读不到时抛产品里同一个错误类型。"""

    def __init__(self, runs: dict, evidence_rows: dict):
        self.runs, self.evidence_rows = runs, evidence_rows

    def get_run(self, run_id: str) -> dict:
        if run_id not in self.runs:
            raise workbench.WorkbenchError(f"运行 {run_id} 不存在")
        return self.runs[run_id]

    def get_run_evidence(self, run_id: str, *, item_key: str | None = None) -> list[dict]:
        return self.evidence_rows.get((run_id, item_key), [])


class KeyShapeTest(unittest.TestCase):
    def test_only_the_two_part_tender_key_is_a_whole_notice(self):
        self.assertEqual(webfollow._whole_notice_parts(WHOLE), ["ocds-w", "*"])
        self.assertEqual(webfollow._whole_notice_parts('["find_tender:ocds-w", "*"]'), ["find_tender:ocds-w", "*"])
        for label, key in (
            ("标段键三段", LOT_1), ("第二段不是 *", '["ocds-w", "r"]'),
            ("博主键四段", '["creator", "sim", "@c", "d1"]'), ("不是 JSON", "ocds-w"), ("空数组", "[]"),
            ("公告位置为空", '["", "*"]'), ("空值", None), ("数字", 7),
        ):
            with self.subTest(label=label):
                self.assertIsNone(webfollow._whole_notice_parts(key))

    def test_round_and_lots_come_from_the_raw_release(self):
        self.assertEqual(webfollow._round_lots_from_raw(raw("round-w", ["LOT-2", "LOT-1", "LOT-1"])),
                         ("round-w", ["LOT-1", "LOT-2"]))
        for label, text in (
            ("没有原文", None), ("空串", "  "), ("不是 JSON", "{"), ("没有 tender", '{"ocid": "ocds-w"}'),
            ("tender 不是对象", '{"tender": []}'), ("没有轮次号", '{"tender": {"lots": [{"id": "LOT-1"}]}}'),
            ("轮次号是空白", '{"tender": {"id": "  ", "lots": []}}'),
        ):
            with self.subTest(label=label):
                self.assertIsNone(webfollow._round_lots_from_raw(text))
        self.assertEqual(webfollow._round_lots_from_raw(raw("round-w", [])), ("round-w", []))


class CoverageTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(prefix="pigsy-lot-")
        self.addCleanup(self._dir.cleanup)
        self.fs = webfollow.FollowStore(Path(self._dir.name) / "wb.sqlite", project_dir=self._dir.name)
        self.runs = {"run-w": {"items": [{"item_key": WHOLE_ITEM, "ocid": "ocds-w", "round_id": "*", "lot_id": "*"}]}}
        self.rows = {("run-w", WHOLE_ITEM): [evidence("rel-w", raw("round-w", ["LOT-1", "LOT-2"]))]}
        self.fs.workbench = StubWorkbench(self.runs, self.rows)

    def leads(self, *lot_keys: str, lot_connector: str = CONNECTOR) -> dict[str, dict]:
        out = {WHOLE: lead(WHOLE, discovery("run-w", WHOLE_ITEM))}
        for key in lot_keys:
            out[key] = lead(key, discovery("run-lot", item_key_of(key), lot_connector))
        return out

    def test_covered_when_every_lot_in_the_evidence_has_a_same_source_same_round_lead(self):
        self.assertEqual(self.fs.whole_notice_coverage(self.leads(LOT_1, LOT_2)), {WHOLE: COVER})

    def test_a_correction_release_of_the_same_round_stays_one_round(self):
        self.rows[("run-w", WHOLE_ITEM)] = [evidence("rel-1", raw("round-w", ["LOT-1"])),
                                            evidence("rel-2", raw("round-w", ["LOT-1", "LOT-2"]))]
        report = self.fs.whole_notice_coverage(self.leads(LOT_1, LOT_2))[WHOLE]
        self.assertEqual((report["round_id"], report["lot_ids"]), ("round-w", ["LOT-1", "LOT-2"]))
        self.assertEqual([ref[1] for ref in report["evidence"]], ["rel-1", "rel-2"])

    def test_not_confirmed_unless_every_lot_has_its_own_lead(self):
        for label, lots in (("只有一个标段线索", (LOT_1,)), ("多出线索也没用", (LOT_1, LOT_3)), ("没有标段线索", ())):
            with self.subTest(label=label):
                self.assertEqual(self.fs.whole_notice_coverage(self.leads(*lots)), {})

    def test_round_is_taken_from_the_evidence_not_guessed(self):
        cases = {
            "标段线索在别的轮次": dict(leads=('["ocds-w", "round-other", "LOT-1"]',
                                              '["ocds-w", "round-other", "LOT-2"]')),
            "证据跨两个轮次": dict(rows=[evidence("rel-1", raw("round-w", ["LOT-1"])),
                                         evidence("rel-2", raw("round-x", ["LOT-2"]))]),
            "条目自己记的轮次与证据不一致": dict(item={"item_key": WHOLE_ITEM, "ocid": "ocds-w", "round_id": "round-x",
                                                  "lot_id": "*"}),
        }
        for label, case in cases.items():
            with self.subTest(label=label):
                self.rows[("run-w", WHOLE_ITEM)] = case.get("rows", [evidence("rel-w", raw("round-w", ["LOT-1", "LOT-2"]))])
                self.runs["run-w"] = {"items": [case.get("item", {"item_key": WHOLE_ITEM, "ocid": "ocds-w",
                                                                  "round_id": "*", "lot_id": "*"})]}
                self.assertEqual(self.fs.whole_notice_coverage(self.leads(*case.get("leads", (LOT_1, LOT_2)))), {})

    def test_lots_from_another_connector_do_not_cover(self):
        self.assertEqual(self.fs.whole_notice_coverage(self.leads(LOT_1, LOT_2, lot_connector="other_source")), {})
        # 同一连接器下来源登记不同不算另一个来源：线索键与范围键用的都是连接器
        merged = self.leads(LOT_1, LOT_2)
        for key in (LOT_1, LOT_2):
            merged[key]["discoveries"][0]["source_id"] = "another-registration"
        self.assertEqual(self.fs.whole_notice_coverage(merged), {WHOLE: COVER})

    def test_unreadable_evidence_or_run_is_not_confirmed(self):
        cases = {
            "原文缺失": dict(rows=[evidence("rel-w", None)]),
            "没有证据": dict(rows=[]),
            "公告没有标段": dict(rows=[evidence("rel-w", raw("round-w", []))]),
            "运行读不到": dict(discovery=discovery("legacy:batch-1", WHOLE_ITEM)),
            "运行里没有这个条目": dict(items=[]),
        }
        for label, case in cases.items():
            with self.subTest(label=label):
                self.rows[("run-w", WHOLE_ITEM)] = case.get("rows", [evidence("rel-w", raw("round-w", ["LOT-1", "LOT-2"]))])
                if "items" in case:
                    self.runs["run-w"] = {"items": case["items"]}
                leads = self.leads(LOT_1, LOT_2)
                leads[WHOLE] = lead(WHOLE, case.get("discovery", discovery("run-w", WHOLE_ITEM)))
                self.assertEqual(self.fs.whole_notice_coverage(leads), {})

    def test_one_uncovered_discovery_keeps_the_whole_lead(self):
        leads = self.leads(LOT_1, LOT_2)
        leads[WHOLE]["discoveries"].append(discovery("run-w2", WHOLE_ITEM))
        self.assertEqual(self.fs.whole_notice_coverage(leads), {})  # 第二项发现的证据读不到

    def test_only_whole_notice_keys_are_examined(self):
        leads = self.leads(LOT_1, LOT_2)
        leads['["creator", "sim", "@c", "d1"]'] = lead('["creator", "sim", "@c", "d1"]', discovery("run-c", "d1"))
        self.assertEqual(list(self.fs.whole_notice_coverage(leads)), [WHOLE])

    def test_without_a_workbench_nothing_is_covered(self):
        self.fs.workbench = None
        self.assertEqual(self.fs.whole_notice_coverage(self.leads(LOT_1, LOT_2)), {})


class CountingTest(unittest.TestCase):
    """枚举内核：整包在什么条件下移出统计；任务始终留在整包自己的线索键上。"""

    OPENED, DUE = "2026-11-05T00:00:00Z", "2026-11-19T00:00:00Z"

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(prefix="pigsy-lot-count-")
        self.addCleanup(self._dir.cleanup)
        self.fs = webfollow.FollowStore(Path(self._dir.name) / "wb.sqlite", project_dir=self._dir.name)

    def open_task(self, scope_parts: tuple[str, ...], lead_key: str) -> int:
        meta = {"opportunity_key": f"{CONNECTOR}|{item_key_of(lead_key)}", "lead_key": lead_key, "data_class": "simulated",
                "item_key": item_key_of(lead_key), "title": "合成公告", "buyer_display": "合成买方"}
        with self.fs._conn() as conn:
            task, _ = self.fs.open_validation_task_in_tx(
                conn, entry={"candidate_id": item_key_of(lead_key)}, kind="inquiry", source=CONNECTOR,
                data_class="simulated", scope_key=validation.scope_key("tender", CONNECTOR, *scope_parts),
                payer_keys=["payer-1"], quote_deadline_hours=72, model_id="ranking@1", rule_id="tender_deadline",
                rule_version="1.0.0", config_path="workbench:scout:version", config_version="v1", inputs_path="",
                inputs_sha256="0" * 64, evaluated_at=self.OPENED, opened_at=self.OPENED, due_at=self.DUE,
                owner="合成运营", question="合成问题", link_meta=meta)
            return task["task_id"]

    def tasks(self) -> list[dict]:
        with self.fs._conn() as conn:
            return [self.fs._enrich_task(task) for task in validation.list_tasks(conn, status="all")]

    def overview(self, tasks: list[dict], **kwargs) -> dict:
        leads = {WHOLE: lead(WHOLE, discovery("run-w", WHOLE_ITEM)),
                 LOT_1: lead(LOT_1, discovery("run-lot", item_key_of(LOT_1))),
                 LOT_2: lead(LOT_2, discovery("run-lot", item_key_of(LOT_2)))}
        return self.fs._compute_overview_from_records(
            data_class="simulated", as_of=AS_OF, window_from=FROM, scouts=[{"scout_id": "scout-a"}],
            active_scout_records=[], discoveries_by_lead=leads, tasks=tasks,
            events_by_task={task["task_id"]: [] for task in tasks}, merge_groups=[], **kwargs)

    @staticmethod
    def counted(overview: dict) -> list[str]:
        return [row["lead_key"] for row in overview["drilldown"]["discovered"]]

    def test_covered_untraced_whole_notice_leaves_every_count_and_is_passed_out_separately(self):
        seen = []
        overview = self.overview([], whole_cover={WHOLE: COVER}, operator_traces_view=lambda row: seen.append(row) or False)
        self.assertEqual(self.counted(overview), [LOT_1, LOT_2])
        self.assertEqual(overview["stats"], {"total_scouts": 1, "active_scouts": 0, "discovered": 2, "effective": 0,
                                             "validated": 0})
        self.assertEqual(overview["per_scout"], {"scout-a": {"discovered": 2, "effective": 0, "validated": 0}})
        excluded = overview["whole_notice_not_counted"]
        self.assertEqual([row["lead_key"] for row in excluded], [WHOLE])
        self.assertEqual(excluded[0]["whole_cover"], COVER, "带出覆盖依据，供旧链接定位与复核")
        self.assertEqual((excluded[0]["task_ids"], excluded[0]["primary_item_key"]), ([], WHOLE_ITEM))
        self.assertEqual([row["lead_key"] for row in overview["drilldown"]["effective"]], [])
        # 视图拿到的是这条商机在枚举里的整行，外加数据类
        self.assertEqual(len(seen), 1)
        self.assertEqual({key: seen[0][key] for key in ("lead_key", "data_class", "opportunity_key", "task_ids")},
                         {"lead_key": WHOLE, "data_class": "simulated",
                          "opportunity_key": f"{CONNECTOR}|{WHOLE_ITEM}", "task_ids": []})
        self.assertEqual(seen[0]["discoveries"][0]["item_key"], WHOLE_ITEM)
        self.assertEqual(seen[0]["whole_cover"], COVER)

    def test_counted_unless_traces_are_confirmed_absent(self):
        def boom(_row):
            raise RuntimeError("痕迹存储读不到")

        for label, kwargs in (
            ("没注入视图", {"whole_cover": {WHOLE: COVER}}),
            ("视图说有痕迹", {"whole_cover": {WHOLE: COVER}, "operator_traces_view": lambda row: True}),
            ("视图说无法确认", {"whole_cover": {WHOLE: COVER}, "operator_traces_view": lambda row: None}),
            ("视图读不出来", {"whole_cover": {WHOLE: COVER}, "operator_traces_view": boom}),
            ("没确认覆盖", {"operator_traces_view": lambda row: False}),
        ):
            with self.subTest(label=label):
                overview = self.overview([], **kwargs)
                self.assertEqual(self.counted(overview), [WHOLE, LOT_1, LOT_2], "按线索键排序，整包在前")
                self.assertEqual(overview["stats"]["discovered"], 3)
                self.assertEqual(overview["whole_notice_not_counted"], [])
        # 确认了覆盖但留在统计里的整包带着覆盖依据，没有被确认覆盖的行没有这个键
        retained = self.overview([], whole_cover={WHOLE: COVER})["drilldown"]["discovered"]
        self.assertEqual([row.get("whole_cover") for row in retained], [COVER, None, None])

    def test_a_task_on_the_whole_notice_keeps_it_counted_and_stays_there(self):
        task_id = self.open_task(("ocds-w", "*", "*"), WHOLE)
        overview = self.overview(self.tasks(), whole_cover={WHOLE: COVER}, operator_traces_view=lambda row: False)
        rows = {row["lead_key"]: row for row in overview["drilldown"]["discovered"]}
        self.assertEqual(set(rows), {LOT_1, LOT_2, WHOLE})
        self.assertEqual(rows[WHOLE]["task_ids"], [task_id], "整包的任务留在整包上，整包照常计入")
        self.assertEqual((rows[LOT_1]["task_ids"], rows[LOT_2]["task_ids"]), ([], []), "不转给任何一个标段")
        self.assertEqual(overview["whole_notice_not_counted"], [])

    def test_callers_that_pass_nothing_get_the_former_result_plus_an_empty_side_list(self):
        overview = self.overview([])
        self.assertEqual(self.counted(overview), [WHOLE, LOT_1, LOT_2], "按线索键排序，整包在前")
        self.assertEqual(overview["whole_notice_not_counted"], [])
        self.assertFalse(any("whole_cover" in row for row in overview["drilldown"]["discovered"]))

    def test_store_without_an_injected_view_excludes_nothing(self):
        self.assertIsNone(webfollow.FollowStore.operator_traces_view)
        self.assertIsNone(self.fs.operator_traces_view, "未注入即无法确认")


if __name__ == "__main__":
    unittest.main()
