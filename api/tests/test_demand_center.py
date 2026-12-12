"""商机中心采购线（I4）：需求线索只读投影与运营内部核查记录的后端测试。

全部在临时隔离目录上运行，零外联、不动试用库与现有服务。覆盖：
- 访问边界：未配置管理 503、非回环 Host 403、显式回放工作台 403；
- 列表与详情：业务标题、来源（站点域名、发布者缺失为 null）、当前判断、依据、当前核查问题、
  原文与带用途链接、追溯（清单只给文件名与 sha256）、回执方向标注；未知线索 404；
- 内部核查：保存后回读、同键重放返回原记录、同键不同内容 409、缺证据出处 / 多余字段 / 非法结果 422；
- 写入失败：库只读时提交失败，不落半条记录，详情可回读；
- 隔离：保存核查前后，线索状态、回执、批次统计、商机 version / 任务 / 事件与各表行数不变；
  需求线索不计入商机统计。
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from api.tests import replay_seed as seed
from api.tests.test_admin import AdminServer, make_admin_config
from api.tests.test_analytics import _db_fingerprint
from pigsy_scout import demand_pilot

DEMAND = "/api/v1/admin/demand-leads"

MANIFEST = {
    "batch_id": "i4test-a",
    "title": "I4 隔离测试 · 采购批次",
    "data_class": "operational",
    "record_source": "I4 隔离测试清单（本文件，临时目录内合成）",
    "recorded_at": "2026-12-09",
    "first_discovered_at": "2026-12-09",
    "quote_deadline_hours": 72,
    "leads": [
        {
            "lead_id": "case-with-publisher",
            "title": "隔离测试线索甲 · 带发布者",
            "status": "manual",
            "posted_at": "2026-11-18T14:28:24Z",
            "post_url": "https://采购公告.example.test/Notice/109342-2026/OCDS/ReleasePackage",
            "author": "某住房管理局",
            "post_summary": "公告已发布；逐项数量与单价未列出，待取得标书后核对。",
            "next_check": "打开定价表，核对逐项规格和预计数量。",
            "parts": [{"part": "钻头", "manufacturer": "未指定", "role": "采购标的"}],
            "related_urls": [
                {"label": "原公告页（浏览器打开）", "url": "https://采购公告.example.test/Notice/109342-2026"},
                {"label": "投标入口（需注册登录）", "url": "https://门户.example.test"},
            ],
            "payer_keys": [],
            "receipts": [],
            "supply_evidence": [
                {"part": "钻头", "channel": "零售参照（测试）", "basis": "当日实页",
                 "observed_at": "2026-12-09", "observation": "市场价参照 £7.39/5 支（测试值）",
                 "url": "https://零售参照.example.test/search"},
            ],
        },
        {
            "lead_id": "case-no-publisher",
            "title": "隔离测试线索乙 · 发布者缺失",
            "status": "manual",
            "posted_at": "2026-11-20T09:00:00Z",
            "post_url": "https://论坛.example.test/t/73354",
            "post_summary": "受众追问制作方法；无图纸与尺寸。",
            "next_check": "核对公开教程能否解答制作与调节问题。",
            "parts": [{"part": "夹具", "manufacturer": "未知", "role": "DIY 标的"}],
            "related_urls": [],
            "payer_keys": [],
            "receipts": [],
            "supply_evidence": [
                {"part": "夹具", "channel": "公开教程（测试）", "basis": "当日索引",
                 "observed_at": "2026-12-09", "observation": "未检索到成品（测试值）",
                 "url": "https://教程.example.test/video"},
            ],
        },
    ],
}

NOTE_BODY = {
    "question": "标段 4 的逐项规格和预计数量是否已取得？",
    "result": "partial",
    "note": "已拿到定价表文件名与版本；行 12–18 有规格，数量列待复核。",
    "evidence_ref": "标书 P1424 定价表 lot4-pricing.xlsx 行 12–18",
    "follow_up": "2026-12-11 复核数量列",
    "operator": "I4 测试运营",
    "idempotency_key": "i4-note-1",
}


def write_manifest(root: Path) -> Path:
    path = root / "i4-leads.json"
    path.write_text(json.dumps(MANIFEST, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


class DemandCenterGuardTest(unittest.TestCase):
    def test_without_admin_config_503(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-i4-no-admin-") as raw:
            srv = AdminServer(Path(raw), admin_config=None)
            try:
                status, body = srv.req("GET", DEMAND)
                self.assertEqual((status, body["error"]["code"]), (503, "admin_not_configured"))
            finally:
                srv.stop()

    def test_host_403_and_replay_403(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-i4-guard-") as raw:
            tmp = Path(raw)
            srv = AdminServer(tmp, make_admin_config(tmp))  # 默认 replay_only=true
            try:
                status, body = srv.req("GET", DEMAND, host="evil.example:8801")
                self.assertEqual((status, body["error"]["code"]), (403, "host_not_allowed"))
                srv.token = srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
                status, body = srv.req("GET", DEMAND)
                self.assertEqual((status, body["error"]["code"]), (403, "replay_only"))
                status, body = srv.req("POST", f"{DEMAND}/dmd-x/notes", {**NOTE_BODY})
                self.assertEqual((status, body["error"]["code"]), (403, "replay_only"))
            finally:
                srv.stop()


class DemandCenterReadTest(unittest.TestCase):
    """正常（非回放）管理工作台：导入一份清单后核对列表与详情投影。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-i4-read-")
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.db = cls.tmp / "wb.sqlite"
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp, extra={"replay_only": False}))
        cls.srv.token = cls.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        cls.manifest = write_manifest(cls.tmp)
        cls.imported = demand_pilot.import_batch(cls.db, cls.manifest)
        # 一条工作台商机，用于核对需求线索不计入商机统计与商机侧核查记录
        wb = cls.srv.app.state.admin.wb
        wb.extra_roots = (*wb.extra_roots, cls.tmp)
        paths = seed.write_simulated_inputs(cls.tmp / "sim", procurement=1, creator=1)
        seed.register_simulated_sources(wb, paths)
        seed.run_scout(wb, name="I4 采购模拟", path_type="procurement", source_id=seed.SIM_PROCUREMENT_SOURCE)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    def test_import_counts_and_list_projection(self):
        self.assertEqual((self.imported["actions"]["batch_created"], self.imported["actions"]["leads_added"]), (1, 2))
        status, body = self.srv.req("GET", DEMAND)
        self.assertEqual(status, 200)
        data = body["data"]
        self.assertEqual((data["total"], len(data["items"])), (2, 2))
        first = next(item for item in data["items"] if item["lead_id"] == "case-with-publisher")
        self.assertTrue(first["id"].startswith("dmd-"))
        self.assertEqual((first["entity_type"], first["path_type"], first["data_class"]),
                         ("demand_lead", "procurement", "operational"))
        self.assertEqual((first["status"], first["status_label"]), ("manual", "待人工跟进"))
        self.assertEqual(first["source_site"], "采购公告.example.test")
        self.assertEqual(first["publisher"], "某住房管理局")
        self.assertEqual(first["next_step"], "打开定价表，核对逐项规格和预计数量。")
        self.assertEqual((first["evidence_count"], first["buyer_confirmed"], first["validated"], first["notes_count"]),
                         (1, False, False, 0))
        states = demand_pilot.list_states(self.db)
        self.assertEqual(first["observation_end_utc"], states[0]["observation_end_utc"])
        self.assertFalse(first["matured"])
        second = next(item for item in data["items"] if item["lead_id"] == "case-no-publisher")
        self.assertIsNone(second["publisher"])  # 缺失状态：发布者未知
        self.assertEqual(second["source_site"], "论坛.example.test")
        # 需求线索不计入商机统计
        status, opp = self.srv.req("GET", "/api/v1/admin/opportunities")
        self.assertEqual(status, 200)
        self.assertEqual(opp["data"]["total"], 1)
        self.assertNotIn("dmd-", json.dumps(opp["data"]["items"]))

    def test_detail_layout_and_trace(self):
        _, listing = self.srv.req("GET", DEMAND)
        entity = next(item["id"] for item in listing["data"]["items"] if item["lead_id"] == "case-with-publisher")
        status, body = self.srv.req("GET", f"{DEMAND}/{entity}")
        self.assertEqual(status, 200)
        d = body["data"]
        self.assertEqual(d["summary"], "公告已发布；逐项数量与单价未列出，待取得标书后核对。")
        self.assertIn("待人工跟进", d["judgment"])
        self.assertIn("尚未外发联系", d["judgment"])
        self.assertIn("观察期未满", d["judgment"])
        self.assertEqual([link["label"] for link in d["links"]],
                         ["原公告页（浏览器打开）", "投标入口（需注册登录）"])
        self.assertEqual(len(d["evidence"]), 1)
        self.assertEqual((d["evidence"][0]["basis"], d["evidence"][0]["observed_at"]), ("当日实页", "2026-12-09"))
        self.assertEqual((d["payer_known"], d["receipts"], d["notes"]), (False, [], []))
        trace = d["trace"]
        self.assertEqual((trace["batch_id"], trace["lead_id"], trace["scout"], trace["run"]),
                         ("i4test-a", "case-with-publisher", None, None))
        self.assertEqual(trace["manifest_file"], self.manifest.name)  # 只给文件名，不带本机路径
        self.assertEqual(len(trace["manifest_sha256"]), 64)
        self.assertEqual(trace["first_discovered_at"], "2026-12-09")

    def test_unknown_lead_404(self):
        status, body = self.srv.req("GET", f"{DEMAND}/dmd-doesnotexist")
        self.assertEqual((status, body["error"]["code"]), (404, "not_found"))
        status, body = self.srv.req("POST", f"{DEMAND}/dmd-doesnotexist/notes", {**NOTE_BODY})
        self.assertEqual((status, body["error"]["code"]), (404, "not_found"))


class DemandCenterNoteTest(unittest.TestCase):
    """内部核查记录：保存、回读、幂等重放、内容冲突、参数校验与写入失败。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-i4-note-")
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.db = cls.tmp / "wb.sqlite"
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp, extra={"replay_only": False}))
        cls.srv.token = cls.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        cls.manifest = write_manifest(cls.tmp)
        demand_pilot.import_batch(cls.db, cls.manifest)
        # 一条工作台商机：隔离用例要核对商机统计与 version 不被核查记录改变
        wb = cls.srv.app.state.admin.wb
        wb.extra_roots = (*wb.extra_roots, cls.tmp)
        paths = seed.write_simulated_inputs(cls.tmp / "sim", procurement=1, creator=0)
        seed.register_simulated_sources(wb, paths)
        seed.run_scout(wb, name="I4 隔离采购模拟", path_type="procurement", source_id=seed.SIM_PROCUREMENT_SOURCE)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    def _entity(self, lead_id: str = "case-with-publisher") -> str:
        _, listing = self.srv.req("GET", DEMAND)
        return next(item["id"] for item in listing["data"]["items"] if item["lead_id"] == lead_id)

    def _lead_state(self) -> dict:
        """线索业务状态与批次统计（不含核查记录表）：核查记录不得改变这里的任何值。"""
        _, listing = self.srv.req("GET", DEMAND)
        item = next(item for item in listing["data"]["items"] if item["lead_id"] == "case-with-publisher")
        state = demand_pilot.list_states(self.db)[0]
        return {**{k: item[k] for k in ("status", "status_label", "evidence_count", "buyer_confirmed",
                                        "validated", "matured", "notes_count")},
                "totals": {k: state[k] for k in ("leads", "evidence", "receipts", "buyer_confirmed",
                                                 "validated", "matured", "immatured")}}

    def test_save_readback_replay_conflict_and_validation(self):
        entity = self._entity()
        before = self._lead_state()
        before_notes = len(self.srv.req("GET", f"{DEMAND}/{entity}")[1]["data"]["notes"])
        status, body = self.srv.req("POST", f"{DEMAND}/{entity}/notes", {**NOTE_BODY})
        self.assertEqual(status, 200, body)
        saved = body["data"]
        self.assertEqual((saved["replayed"], saved["note"]["entity_type"], saved["note"]["entity_id"]),
                         (False, "demand_lead", entity))
        self.assertEqual(saved["note"]["result_label"], "部分核实")
        self.assertEqual(len(saved["lead"]["notes"]), before_notes + 1)
        self.assertEqual(saved["lead"]["notes"][0]["note_id"], saved["note"]["note_id"])
        # 回读：详情里能看到同一条记录
        _, detail = self.srv.req("GET", f"{DEMAND}/{entity}")
        self.assertIn(saved["note"]["note_id"], [n["note_id"] for n in detail["data"]["notes"]])
        # 线索状态与统计不变；notes_count 属于核查记录本身，允许 +1
        after = self._lead_state()
        self.assertEqual({k: v for k, v in after.items() if k != "notes_count"},
                         {k: v for k, v in before.items() if k != "notes_count"})
        self.assertEqual(after["notes_count"], before["notes_count"] + 1)
        # 同键同内容：幂等重放，不新增记录
        status, body = self.srv.req("POST", f"{DEMAND}/{entity}/notes", {**NOTE_BODY})
        self.assertEqual((status, body["data"]["replayed"], body["data"]["note"]["note_id"]),
                         (200, True, saved["note"]["note_id"]))
        self.assertEqual(len(body["data"]["lead"]["notes"]), before_notes + 1)
        # 同键不同内容：409，不新增记录
        status, body = self.srv.req("POST", f"{DEMAND}/{entity}/notes", {**NOTE_BODY, "question": "另一个问题？"})
        self.assertEqual((status, body["error"]["code"]), (409, "idempotency_payload_mismatch"))
        _, detail = self.srv.req("GET", f"{DEMAND}/{entity}")
        self.assertEqual(len(detail["data"]["notes"]), before_notes + 1)
        # 参数校验：缺证据出处、多余字段、非法结果枚举都 422，库里不新增
        bad_bodies = (
            {k: v for k, v in NOTE_BODY.items() if k != "evidence_ref"},
            {**NOTE_BODY, "idempotency_key": "i4-bad-extra", "extra_field": True},
            {**NOTE_BODY, "idempotency_key": "i4-bad-result", "result": "archived"},
            {**NOTE_BODY, "idempotency_key": "i4-bad-empty", "evidence_ref": ""},
        )
        for bad in bad_bodies:
            status, body = self.srv.req("POST", f"{DEMAND}/{entity}/notes", bad)
            self.assertEqual(status, 422, bad)
        _, detail = self.srv.req("GET", f"{DEMAND}/{entity}")
        self.assertEqual(len(detail["data"]["notes"]), before_notes + 1)

    def test_write_failure_leaves_no_partial_record(self):
        entity = self._entity("case-no-publisher")
        before = self.srv.req("GET", f"{DEMAND}/{entity}")[1]["data"]
        self.assertEqual(before["notes"], [])
        self.db.chmod(0o444)  # 库只读：写入必然失败
        try:
            status, body = self.srv.req("POST", f"{DEMAND}/{entity}/notes", {**NOTE_BODY})
            self.assertEqual(status, 500, body)
        finally:
            self.db.chmod(0o644)
        # 详情仍可回读，且没有任何半条记录
        status, detail = self.srv.req("GET", f"{DEMAND}/{entity}")
        self.assertEqual((status, detail["data"]["notes"]), (200, []))
        _, listing = self.srv.req("GET", DEMAND)
        self.assertEqual(listing["data"]["total"], 2)

    def test_isolation_of_business_tables_and_opportunity_version(self):
        """保存核查前后：各业务表行数不变（只增核查记录一行）；需求线索经导入后商机统计与 version 不变。"""
        entity = self._entity()
        _, opp = self.srv.req("GET", "/api/v1/admin/opportunities")
        self.assertEqual(opp["data"]["total"], 1)
        wbop = opp["data"]["items"][0]["id"]
        before_detail = self.srv.req("GET", f"/api/v1/admin/opportunities/{wbop}")[1]["data"]
        before_counts = dict(_db_fingerprint(self.db)[1])
        status, body = self.srv.req("POST", f"{DEMAND}/{entity}/notes",
                                    {**NOTE_BODY, "idempotency_key": f"i4-iso-{entity}"})
        self.assertEqual(status, 200, body)
        after_counts = dict(_db_fingerprint(self.db)[1])
        self.assertEqual(after_counts.pop("admin_verification_notes") - before_counts.pop("admin_verification_notes"), 1)
        self.assertEqual(after_counts, before_counts)
        # 重复导入同一清单：不增加线索、批次或商机；商机 version 与证据计数不变
        demand_pilot.import_batch(self.db, self.manifest)
        _, listing = self.srv.req("GET", DEMAND)
        self.assertEqual(listing["data"]["total"], 2)
        after_detail = self.srv.req("GET", f"/api/v1/admin/opportunities/{wbop}")[1]["data"]
        _, opp2 = self.srv.req("GET", "/api/v1/admin/opportunities")
        self.assertEqual(opp2["data"]["total"], 1)
        for key in ("version", "evidence_count", "validation", "progress", "status"):
            self.assertEqual(after_detail[key], before_detail[key], key)


class OpportunityNoteTest(unittest.TestCase):
    """商机侧（博主线）核查记录：与采购线同一存储；不改变 version 与既有动作口径。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-i4-wbop-")
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.db = cls.tmp / "wb.sqlite"
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp, extra={"replay_only": False}))
        cls.srv.token = cls.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        wb = cls.srv.app.state.admin.wb
        wb.extra_roots = (*wb.extra_roots, cls.tmp)
        paths = seed.write_simulated_inputs(cls.tmp / "sim", procurement=1, creator=1)
        seed.register_simulated_sources(wb, paths)
        seed.run_scout(wb, name="I4 博主模拟", path_type="creator", source_id=seed.SIM_CREATOR_SOURCE)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    def test_note_on_opportunity_keeps_version_and_business_counts(self):
        _, opp = self.srv.req("GET", "/api/v1/admin/opportunities")
        self.assertGreater(opp["data"]["total"], 0)
        entity = opp["data"]["items"][0]["id"]
        before = self.srv.req("GET", f"/api/v1/admin/opportunities/{entity}")[1]["data"]
        self.assertEqual(before["notes"], [])
        payload = {**NOTE_BODY, "question": "博主公开内容能否解答制作与调节问题？",
                   "idempotency_key": "i4-wbop-note-1"}
        status, body = self.srv.req("POST", f"/api/v1/admin/opportunities/{entity}/notes", payload)
        self.assertEqual(status, 200, body)
        self.assertEqual((body["data"]["replayed"], body["data"]["note"]["entity_type"]), (False, "workbench_opportunity"))
        after = body["data"]["opportunity"]
        self.assertEqual(len(after["notes"]), 1)
        # version、验证、进度与统计逐字段不变：核查记录不改变任何业务口径
        for key in ("version", "status", "validation", "progress", "evidence_count", "discovery_count",
                    "screening", "tasks", "timeline", "actions", "metrics_reason"):
            self.assertEqual(after[key], before[key], key)
        # 幂等重放与冲突
        status, body = self.srv.req("POST", f"/api/v1/admin/opportunities/{entity}/notes", payload)
        self.assertEqual((status, body["data"]["replayed"]), (200, True))
        status, body = self.srv.req("POST", f"/api/v1/admin/opportunities/{entity}/notes",
                                    {**payload, "question": "另一个问题？"})
        self.assertEqual((status, body["error"]["code"]), (409, "idempotency_payload_mismatch"))
        status, body = self.srv.req("POST", "/api/v1/admin/opportunities/wbop-notexist/notes", payload)
        self.assertEqual((status, body["error"]["code"]), (404, "not_found"))


if __name__ == "__main__":
    unittest.main()
