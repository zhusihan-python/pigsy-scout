"""G2 LOT · D3 整份公告条目与标段条目并存（商机中心，A2、A6）：确认被同来源、同公告、同轮次标段覆盖、且没有
操作痕迹的整包不计入统计，但旧链接仍能定位它、继续写核查。

隔离可写工作台 + 合成回放包，零外联；样本与预期不对应任何真实买家。三个回放源共用同一个采购连接器（find_tender）：
「按标段」的 Scout 开着截止规则、按标段出条目；「关规则」的 Scout 关掉截止规则、每份公告只出一条 ocid|*|*。
每条规则用自己的公告，用例之间互不影响；归并组只增不减，只用一对公告。

钉住的规则：
- 确认覆盖且没有操作痕迹的整包不进列表、不进快照行，留在快照的旁路清单里并带覆盖依据。
- 旧链接照常：详情 200，locate 得到它自己的行，核查记录写得进去且同键重放幂等；写下痕迹后它下一次读取回到统计。
- 有操作痕迹（收益评估、任务、可信资料、项目交接、动作登记）的整包原样保留为独立项，任务留在整包上，不转给标段。
- 在整包上开任务的门禁与改动前相同：这份公告已有按标段的规则评估时照旧拒绝（scope_mismatch），不落任务与登记。
- 只有整包、标段未全部识别、组合根没注入痕迹视图，这三种情形都不排除。
- 归并前的引用仍能定位到归并后的那条整包；不存在的引用还是 404。
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import urllib.parse
from unittest import mock

from api import admin
from api.opportunities import OpportunityCenter
from api.tests import replay_seed as seed
from api.tests.test_admin import AdminServer, make_admin_config
from pigsy_scout import find_tender, validation, webassess, webfollow, workbench

REPO = Path(__file__).resolve().parents[2]
LIST = "/api/v1/admin/opportunities"
ROUND = "round-lot"
NOTE = "模拟数据：G2 LOT 标段去重回归用合成公告，不对应任何真实买家。"
LOTS = ("LOT-1", "LOT-2")
PARTIAL, ONLY, OTHER = "ocds-lot-partial", "ocds-lot-only", "ocds-lot-y"
COVERED = ("ocds-lot-a", "ocds-lot-b", "ocds-lot-c", "ocds-lot-d", "ocds-lot-e", "ocds-lot-f", "ocds-lot-g",
           "ocds-lot-x")
# (公告编号, 标段) → 公告记录。三个回放源：按标段的 Scout 读 lots 与 extra；关规则的 Scout 读 whole 与 extra。
FILES = {
    "lots": [(ocid, LOTS) for ocid in (*COVERED, PARTIAL)],
    "whole": [(ocid, LOTS) for ocid in COVERED] + [(PARTIAL, (*LOTS, "LOT-3")), (ONLY, LOTS)],
    "extra": [(OTHER, LOTS)],
}


def _ago(**span) -> str:
    return (datetime.now(timezone.utc) - timedelta(**span)).strftime("%Y-%m-%dT%H:%M:%SZ")


def release(ocid: str, lots: tuple[str, ...]) -> dict:
    """一条合成的采购公告记录（OCDS 结构）：tender.id 是轮次，lots 是标段。"""

    return {
        "ocid": ocid, "id": f"rel-{ocid}", "date": "2026-10-30T09:00:00Z", "tag": ["tender"],
        "buyer": {"id": "B-LOT", "name": "合成买方 LOT"},
        "tender": {
            "id": ROUND, "title": f"【合成】LOT 需求 {ocid}", "status": "active",
            "mainProcurementCategory": "goods",
            "classification": {"scheme": "CPV", "id": "30000000", "description": "合成分类"},
            "tenderPeriod": {"endDate": "2027-06-30T12:00:00Z"},
            "value": {"amount": 50000, "currency": "GBP"},
            "lots": [{"id": lot, "title": f"标段 {lot}"} for lot in lots],
            "items": [{"id": f"item-{i}", "relatedLot": lot} for i, lot in enumerate(lots)],
        },
    }


def key(*parts: str) -> str:
    return json.dumps(list(parts), ensure_ascii=False)


class WholeNoticeCountingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-lot-")
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp))
        cls.srv.token = cls.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        cls.admin = cls.srv.app.state.admin
        cls.wb, cls.center, cls.fs = cls.admin.wb, cls.admin.opportunities, cls.admin.opportunities.fs
        cls.wb.extra_roots = (*cls.wb.extra_roots, cls.tmp)
        for name, notices in FILES.items():
            path = cls.tmp / "lot" / f"{name}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({
                "uri": f"pigsy-scout://lot-simulated/{name}", "version": "1.1",
                "publishedDate": "2026-10-30T09:00:00Z", "publisher": {"name": "Pigsy Scout LOT 合成样本（非真实来源）"},
                "releases": [release(ocid, lots) for ocid, lots in notices],
            }, ensure_ascii=False), encoding="utf-8")
            cls.wb.create_source(
                source_id=f"lot-{name}", name=f"LOT 合成回放源 {name}", connector=find_tender.CONNECTOR,
                access_mode="replay_file", description=NOTE, data_scope="合成 OCDS 公告（模拟）",
                auth_subject="合成样本（无真实授权）", allowed_purposes=["procurement_scouting"], usage_policy="allowed",
                auth_note=NOTE, rate_limit_per_hour=120, endpoint_or_path=str(path))
        lot_cfg = {name: workbench.default_scout_config("procurement", f"lot-{name}") for name in ("lots", "extra")}
        whole_cfg = {name: workbench.default_scout_config("procurement", f"lot-{name}") for name in ("whole", "extra")}
        for cfg in whole_cfg.values():
            cfg["screening"]["tender_deadline_enabled"] = False
        cls.lot_runs = [seed.run_scout(cls.wb, name="LOT 按标段", path_type="procurement", source_id=f"lot-{name}",
                                       config=cfg, observed_at=_ago(days=20 - index), evaluated_at=webfollow.utc_now())
                        for index, (name, cfg) in enumerate(lot_cfg.items())]
        cls.whole_runs = [seed.run_scout(cls.wb, name="LOT 截止规则关闭", path_type="procurement", source_id=f"lot-{name}",
                                         config=cfg, observed_at=_ago(days=10 - index), evaluated_at=webfollow.utc_now())
                          for index, (name, cfg) in enumerate(whole_cfg.items())]
        cls.dc = cls.items()[0]["data_class"]

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    # ---------------------------------------------------------------- 读写辅助

    @classmethod
    def items(cls) -> list[dict]:
        status, body = cls.srv.req("GET", f"{LIST}?{urllib.parse.urlencode({'page_size': 100})}")
        assert status == 200, body
        return body["data"]["items"]

    @classmethod
    def of(cls, ocid: str) -> list[str]:
        """这条公告在列表里的条目键，排序后给出。"""

        return sorted(item["item_key"] for item in cls.items() if item["item_key"].startswith(f"{ocid}|"))

    def ref(self, *parts: str) -> str:
        return OpportunityCenter.opportunity_id(self.dc, key(*parts))

    def whole(self, ocid: str) -> str:
        return self.ref(ocid, "*")

    def snapshot(self):
        return self.center._snapshot(admin.read_time())

    @staticmethod
    def counted(snap) -> set[str]:
        return {row["lead_key"] for row in snap.rows}

    @staticmethod
    def side_listed(snap) -> set[str]:
        return {row["lead_key"] for row in snap.not_counted}

    def detail(self, opportunity_id: str) -> dict:
        status, body = self.srv.req("GET", f"{LIST}/{opportunity_id}")
        self.assertEqual(status, 200, body)
        return body["data"]

    def sql(self, query: str, *params):
        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
            return conn.execute(query, params).fetchall()

    def assess(self, run_id: str, item_key: str) -> dict:
        """给这一个运行条目存 W3 基准评估，必要时再补一个使粗排通过的试算（同 tests/test_webfollow.py 的做法）。"""

        resolver = webassess.WorkbenchResolver(self.wb)
        resolved = resolver.resolve(run_id, item_key)
        base = self.center.assessments.save_assessment(
            candidate=resolved.candidate, context=resolved.context, scenario_kind="baseline",
            scenario_name="基准估算", evidence_rows=resolved.evidence_rows)
        if base["result"]["coarse_pass"]:
            return base
        cand = json.loads((REPO / "fixtures/m2/simulated-procurement-base.json").read_text(encoding="utf-8"))["candidates"][0]
        what_if = self.center.assessments.clone_and_assess(
            base["assessment_id"],
            edits={"buyer_quantity": cand["demand"]["buyer_quantity"], "supply_fit_category": "adequate",
                   "verify_estimated_hours": 6, **{k: v for k, v in cand["procurement"].items()
                                                   if isinstance(v, (int, float))}},
            edit_source="test://lot-what-if-for-coarse-pass", scenario_name="补齐数量/适配/工时（粗排通过）")
        self.assertTrue(what_if["result"]["coarse_pass"], msg=what_if["conclusion_label"])
        return what_if

    # ---------------------------------------------------------------- 覆盖与计数

    def test_covered_whole_notice_without_traces_is_not_counted_but_still_locatable(self):
        ocid = "ocds-lot-a"
        self.assertEqual(self.of(ocid), [f"{ocid}|{ROUND}|LOT-1", f"{ocid}|{ROUND}|LOT-2"], "列表里只有两个标段")
        snap = self.snapshot()
        whole_key = key(ocid, "*")
        self.assertNotIn(whole_key, self.counted(snap))
        row = next(row for row in snap.not_counted if row["lead_key"] == whole_key)
        cover = row["whole_cover"]
        self.assertEqual({name: cover[name] for name in ("round_id", "lot_ids", "cover_by")},
                         {"round_id": ROUND, "lot_ids": list(LOTS),
                          "cover_by": [key(ocid, ROUND, lot) for lot in LOTS]},
                         "旁路清单带着覆盖依据：哪一轮、哪些标段、分别是哪几条线索")
        self.assertEqual([(ref[0], ref[1]) for ref in cover["evidence"]], [(ocid, f"rel-{ocid}")])
        self.assertTrue(all(len(ref[2]) == 64 for ref in cover["evidence"]), "证据带原文哈希")
        whole_id = self.whole(ocid)
        found = self.detail(whole_id)
        self.assertEqual((found["id"], found["item_key"], found["notes"], found["tasks"]),
                         (whole_id, f"{ocid}|*|*", [], []), "旧链接打开的是它自己的详情")
        _, located = self.center.locate(whole_id)
        self.assertEqual(located["lead_key"], whole_key, "locate 得到它自己的行")
        for never in (self.ref(ocid, ROUND, "LOT-9"), self.whole("ocds-lot-never"), "wbop-doesnotexist"):
            with self.subTest(reference=never):
                self.assertEqual(self.srv.req("GET", f"{LIST}/{never}")[0], 404)

    def test_whole_only_and_partly_covered_notices_are_counted(self):
        self.assertEqual(self.of(ONLY), [f"{ONLY}|*|*"], "只有整包：照常计一条")
        self.assertEqual(self.of(PARTIAL), [f"{PARTIAL}|*|*", f"{PARTIAL}|{ROUND}|LOT-1", f"{PARTIAL}|{ROUND}|LOT-2"],
                         "证据里三个标段、只识别出两个：整包不算被覆盖，三条都计")
        self.assertFalse(self.side_listed(self.snapshot()) & {key(ONLY, "*"), key(PARTIAL, "*")})

    # ---------------------------------------------------------------- 旧链接写核查

    def test_note_written_from_the_old_link_brings_the_whole_notice_back(self):
        ocid = "ocds-lot-a"
        whole_id, whole_key = self.whole(ocid), key(ocid, "*")
        self.assertNotIn(whole_id, {item["id"] for item in self.items()})
        body = {"question": "整包是否就是这两个标段？", "result": "partial", "note": "合成明细",
                "evidence_ref": "lot://note", "operator": "LOT 运营", "idempotency_key": "lot-note-a"}
        status, first = self.srv.req("POST", f"{LIST}/{whole_id}/notes", body)
        self.assertEqual(status, 200, first)
        self.assertEqual((first["data"]["replayed"], first["data"]["opportunity"]["id"]), (False, whole_id))
        status, again = self.srv.req("POST", f"{LIST}/{whole_id}/notes", body)
        self.assertEqual((status, again["data"]["replayed"]), (200, True), "同键重放幂等")
        self.assertEqual(again["data"]["note"]["note_id"], first["data"]["note"]["note_id"])
        self.assertEqual(self.of(ocid), [f"{ocid}|*|*", f"{ocid}|{ROUND}|LOT-1", f"{ocid}|{ROUND}|LOT-2"],
                         "留下核查记录后，整包回到列表，成为独立项")
        found = self.detail(whole_id)
        self.assertEqual([(note["note_id"], note["entity_id"]) for note in found["notes"]],
                         [(first["data"]["note"]["note_id"], whole_id)], "记录记在它自己的引用下")
        snap = self.snapshot()
        self.assertIn(whole_key, self.counted(snap))
        self.assertNotIn(whole_key, self.side_listed(snap))
        for lot in LOTS:  # 标段条目不受影响
            item = self.detail(self.ref(ocid, ROUND, lot))
            self.assertEqual((item["notes"], item["validation"]["tasks"]), ([], 0))

    # ---------------------------------------------------------------- 有痕迹的整包原样保留

    def test_estimate_alone_brings_the_whole_notice_back_and_the_task_gate_is_unchanged(self):
        ocid = "ocds-lot-b"
        whole_id, whole_key = self.whole(ocid), key(ocid, "*")
        self.assertNotIn(whole_id, {item["id"] for item in self.items()}, "还没有任何痕迹")
        self.assess(self.whole_runs[0]["run_id"], f"{ocid}|*|*")  # 存下收益评估本身就是一条操作痕迹
        snap = self.snapshot()
        self.assertIn(whole_key, self.counted(snap))
        self.assertNotIn(whole_key, self.side_listed(snap))
        self.assertIn(whole_id, {item["id"] for item in self.items()})
        # 整包上开任务的门禁与改动前相同：这份公告已有按标段的规则评估，整包范围 (*, *) 不匹配，照旧拒绝
        status, body = self.srv.req("POST", f"{LIST}/{whole_id}/actions", {
            "action": "open_task", "expected_version": 0, "idempotency_key": "lot-open-b", "operator": "LOT 运营",
            "question": "整包询价是否针对这两个标段？", "due_at": _ago(days=-30)})
        self.assertEqual((status, body["error"]["code"]), (422, "action_not_allowed"), body)
        self.assertIn("scope_mismatch", body["error"]["message"])
        self.assertEqual(self.detail(whole_id)["tasks"], [], "不落任务")
        self.assertEqual(self.sql("SELECT COUNT(*) FROM admin_opportunity_actions WHERE opportunity_id = ?", whole_id),
                         [(0,)], "不落动作登记")

    def test_a_task_already_on_the_whole_notice_keeps_it_counted_and_stays_there(self):
        ocid = "ocds-lot-g"
        whole_id, whole_key = self.whole(ocid), key(ocid, "*")
        meta = {"opportunity_key": f"{find_tender.CONNECTOR}|{ocid}|*|*", "lead_key": whole_key,
                "data_class": self.dc, "item_key": f"{ocid}|*|*", "title": "合成公告", "buyer_display": "合成买方"}
        with self.fs._conn() as conn:  # 既有数据的形状：任务经领域层登记，关联线索键是整包自己的键
            task, created = self.fs.open_validation_task_in_tx(
                conn, entry={"candidate_id": f"{ocid}|*|*"}, kind="inquiry", source=find_tender.CONNECTOR,
                data_class=self.dc, scope_key=validation.scope_key("tender", find_tender.CONNECTOR, ocid, "*", "*"),
                payer_keys=["payer-1"], quote_deadline_hours=72, model_id="ranking@1", rule_id="tender_deadline",
                rule_version="1.0.0", config_path="workbench:scout:version", config_version="v1", inputs_path="",
                inputs_sha256="0" * 64, evaluated_at=_ago(days=8), opened_at=_ago(days=8), due_at=_ago(days=-6),
                owner="合成运营", question="合成问题", link_meta=meta)
        self.assertTrue(created)
        snap = self.snapshot()
        self.assertIn(whole_key, self.counted(snap), "有任务的整包保留为独立项")
        self.assertNotIn(whole_key, self.side_listed(snap))
        found = self.detail(whole_id)
        self.assertEqual([task_view["task_id"] for task_view in found["tasks"]], [task["task_id"]], "任务留在整包上")
        self.assertEqual(self.sql("SELECT lead_key FROM webfollow_task_links WHERE task_id = ?", task["task_id"]),
                         [(whole_key,)], "关联的线索键是整包自己的键")
        self.assertEqual(found["validation"]["tasks"], 1)
        for lot in LOTS:
            self.assertEqual(self.detail(self.ref(ocid, ROUND, lot))["validation"]["tasks"], 0, "不转给任何一个标段")

    def test_business_material_keeps_the_whole_notice_counted(self):
        ocid, whole_key = "ocds-lot-c", key("ocds-lot-c", "*")
        real = self.center.materials_view
        subject = f"{self.dc}/{whole_key}"

        def material(scope, current):
            return {"scope": scope, "subject": current} if current == subject else real(scope, current)

        with mock.patch.object(self.center, "materials_view", material):
            snap = self.snapshot()
        self.assertIn(whole_key, self.counted(snap))
        self.assertNotIn(whole_key, self.side_listed(snap))

    def test_project_handover_keeps_the_whole_notice_counted(self):
        whole_key = key("ocds-lot-d", "*")
        real = self.center.handover_view
        started = {"project_id": "prj-synthetic", "stage": "implementation", "eligible": False,
                   "reasons": ["已启动实施"], "assessment_id": None, "requirements": None}

        def handover(row):
            return started if row["lead_key"] == whole_key else real(row)

        with mock.patch.object(self.center, "handover_view", handover):
            snap = self.snapshot()
        self.assertIn(whole_key, self.counted(snap))
        self.assertNotIn(whole_key, self.side_listed(snap))

    def test_action_log_keeps_the_whole_notice_counted(self):
        ocid, whole_id, whole_key = "ocds-lot-e", self.whole("ocds-lot-e"), key("ocds-lot-e", "*")
        self.assertNotIn(whole_id, {item["id"] for item in self.items()})
        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
            conn.execute(
                "INSERT INTO admin_opportunity_actions (scope, idem_key, digest, opportunity_id, action_id, action, "
                "task_id, event_id, operator, reason, recorded_at, result_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f"{admin.ADMIN_PREFIX}/opportunities/{whole_id}/actions", "lot-log-e", "0" * 64, whole_id,
                 "act-synthetic", "open_task", None, None, "LOT 运营", "", _ago(days=1), "{}"))
            conn.commit()
        snap = self.snapshot()
        self.assertIn(whole_key, self.counted(snap))
        self.assertEqual(self.detail(whole_id)["version"], 1, "登记仍挂在它自己的引用下")

    # ---------------------------------------------------------------- 保守与归并

    def test_without_the_injected_trace_views_nothing_is_excluded(self):
        whole_key = key("ocds-lot-f", "*")
        with mock.patch.object(self.center, "notes_view", None):
            snap = self.snapshot()
        self.assertEqual(snap.not_counted, [], "看不到核查记录就无法确认无痕迹，一条也不排除")
        self.assertIn(whole_key, self.counted(snap))

    def test_earlier_references_still_reach_a_merged_whole_notice(self):
        x, y = "ocds-lot-x", OTHER
        self.fs.add_merge_group([f"{find_tender.CONNECTOR}:{x}", f"{find_tender.CONNECTOR}:{y}"], note="LOT 合成归并")
        merged = key(f"{find_tender.CONNECTOR}:{x}", "*")
        snap = self.snapshot()
        self.assertIn(merged, self.side_listed(snap))
        self.assertNotIn(merged, self.counted(snap))
        current = self.ref(f"{find_tender.CONNECTOR}:{x}", "*")
        for old in (self.whole(x), self.whole(y)):
            with self.subTest(earlier=old):
                _, row = self.center.locate(old)
                self.assertEqual(row["lead_key"], merged)
                found = self.detail(old)
                self.assertEqual((found["id"], found["item_key"]), (current, f"{x}|*|*"))

    def test_overview_store_counts_as_before_until_wired_then_agrees_with_the_center(self):
        whole_key = key("ocds-lot-f", "*")
        self.assertIs(self.center.fs.operator_traces_view.__self__, self.center, "商机中心自己的实例在构造时接好")
        store = webfollow.FollowStore(self.wb.db_path, workbench=self.wb,
                                      assessment_store=webassess.AssessmentStore(self.wb.db_path))
        before = store.overview_metrics(data_class=self.dc, window_days=3650)
        self.assertIn(whole_key, {row["lead_key"] for row in before["drilldown"]["discovered"]})
        self.assertEqual(before["whole_notice_not_counted"], [], "没注入视图的实例照旧计数")
        store.operator_traces_view = self.center.operator_traces  # 组合根注入（另派接线）
        after = store.overview_metrics(data_class=self.dc, window_days=3650)
        self.assertNotIn(whole_key, {row["lead_key"] for row in after["drilldown"]["discovered"]})
        self.assertIn(whole_key, [row["lead_key"] for row in after["whole_notice_not_counted"]])
        self.assertEqual(after["stats"]["discovered"],
                         self.center.fs.overview_metrics(data_class=self.dc, window_days=3650)["stats"]["discovered"])


if __name__ == "__main__":
    unittest.main()
