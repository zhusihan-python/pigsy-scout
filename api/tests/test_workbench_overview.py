"""工作台概览（GET /api/v1/admin/overview）与能力字段 frozen_report 的后端测试。

全部在临时隔离目录与随库样本上运行，零外联、不动运营库与现有服务。覆盖：
- 访问边界：未配置管理 503、非回环 Host 403、写方法 405、空工作台显式零值；
- 能力字段：未配置冻结报告时 frozen_report=false，配置后为 true；配置了冻结报告的实例 /api/v1/overview?mode=real 行为不变；
- 数字复用：探测、商机分组与运行计数与 /api/v1/admin/scouts、/opportunities、/analytics 一致，按来源合计等于去重商机数；
- 需求线索另列：经产品导入入口入池的需求线索可实查、不计入商机；读不了只报原因码且不泄露路径；
- 需求批次报价率：每批次与合计透传核心 list_states 的 quote_rate（2/5、0/0、缺字段、部分缺、不可读、
  契约），全部用合成读数模拟核心，不依赖核心是否已提供该字段；
- 读取时点：本次概览读取的 as_of 转成带时区的 datetime 传给核心 list_states，需求线索读数随之变化；
  没给时点时保持原调用，时点解析不了按读取失败处理；
- 只读：调用前后库指纹不变。
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

from api import export_openapi
from api import workbench_overview as wbo
from api.app import create_app
from api.tests import replay_seed as seed
from api.tests import synthetic
from api.tests.support import Server
from api.tests.test_admin import AdminServer, make_admin_config
from api.tests.test_analytics import _db_fingerprint
from pigsy_scout import demand_evidence, demand_pilot

OVERVIEW = "/api/v1/admin/overview"
# 合成的需求批次报价率，与 V1 指标样例同形。QUOTE_2_5：报价期已满的 5 条已确认需求里 2 条限时成功、1 条超期才推进，
# 另有 1 条报价期未满；QUOTE_1_4：4 条已满里 1 条成功，另有 2 条未满
QUOTE_2_5 = {"numerator": 2, "denominator": 5, "immature": 1, "late": 1, "rate": 0.4}
QUOTE_1_4 = {"numerator": 1, "denominator": 4, "immature": 2, "late": 0, "rate": 0.25}
QUOTE_0_0 = {"numerator": 0, "denominator": 0, "immature": 1, "late": 0, "rate": None}


def lead_state(batch_id: str, **patch) -> dict:
    """合成的需求批次读数（字段与核心 list_states 同形），默认与 QUOTE_2_5 自洽；quote_rate 只在调用方显式给出时才存在"""

    return {
        "batch_id": batch_id, "title": f"合成需求批次 {batch_id}", "leads": 6, "evidence": 12,
        "matured": 6, "immatured": 0, "buyer_confirmed": 6, "validated": 3,
        "observation_end_utc": "2026-12-26T16:00:00Z", **patch,
    }


class WorkbenchOverviewGuardTest(unittest.TestCase):
    def test_without_admin_config_503_and_frozen_report_false(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-wbo-no-admin-") as raw:
            srv = AdminServer(Path(raw), admin_config=None)
            try:
                status, body = srv.req("GET", OVERVIEW)
                self.assertEqual((status, body["error"]["code"]), (503, "admin_not_configured"))
                status, cap = srv.req("GET", "/api/v1/admin/capability")
                self.assertEqual(status, 200)
                self.assertEqual((cap["data"]["write_enabled"], cap["data"]["frozen_report"]), (False, False))
                # 未配置冻结报告的真实概览与指标照原样报错，不退回工作台
                for path in ("/api/v1/overview?mode=real", "/api/v1/metrics?mode=real"):
                    status, body = srv.req("GET", path)
                    self.assertEqual((status, body["error"]["code"]), (503, "real_not_configured"), path)
            finally:
                srv.stop()

    def test_host_405_and_empty_workbench(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-wbo-empty-") as raw:
            srv = AdminServer(Path(raw), make_admin_config(Path(raw)))
            try:
                status, body = srv.req("GET", OVERVIEW, host="evil.example:8801")
                self.assertEqual((status, body["error"]["code"]), (403, "host_not_allowed"))
                srv.token = srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
                for method in ("POST", "PUT", "DELETE"):
                    status, body = srv.req(method, OVERVIEW, {})
                    self.assertEqual((status, body["error"]["code"]), (405, "method_not_allowed"), method)

                status, cap = srv.req("GET", "/api/v1/admin/capability")
                self.assertEqual((cap["data"]["write_enabled"], cap["data"]["frozen_report"]), (True, False))
                status, body = srv.req("GET", OVERVIEW)
                self.assertEqual(status, 200, body)
                self.assertEqual(body["meta"]["mode"], "admin")
                data = body["data"]
                self.assertEqual(data["source_kind"], "workbench")
                self.assertIn("只覆盖工作台条目", data["notice"])
                self.assertIn("暂无数据", data["notice"])
                self.assertEqual((data["scouts"]["total"], data["scouts"]["enabled"], data["scouts"]["items"]), (0, 0, []))
                opp = data["opportunities"]
                self.assertEqual((opp["total"], opp["active"], opp["by_source"], opp["matured"], opp["immatured"]),
                                 (0, 0, [], 0, 0))
                # 状态与路径固定列出全部取值（含 0 条），与商机中心同一分组
                self.assertEqual([group["key"] for group in opp["by_status"]], ["pending", "passed", "rejected", "verified"])
                self.assertEqual([group["key"] for group in opp["by_path_type"]], ["procurement", "creator"])
                self.assertTrue(all(group["total"] == 0 for group in opp["by_status"] + opp["by_path_type"]))
                self.assertEqual(data["demand_leads"]["state"], "none")
                self.assertEqual(data["demand_leads"]["batches"], [])
                self.assertEqual(data["runs"], {"total": 0, "succeeded": 0, "failed": 0, "in_progress": 0})
            finally:
                srv.stop()


class WorkbenchOverviewSeededTest(unittest.TestCase):
    """一个隔离工作台：路径 A、B 各一个模拟来源的探测，需求线索经产品导入入口入池。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-wbo-seeded-")
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.db = cls.tmp / "wb.sqlite"
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp))
        wb = cls.srv.app.state.admin.wb
        wb.extra_roots = (*wb.extra_roots, cls.tmp)
        paths = seed.write_simulated_inputs(cls.tmp / "sim", procurement=3, creator=2)
        seed.register_simulated_sources(wb, paths)
        seed.run_scout(wb, name="概览测试 A 模拟", path_type="procurement", source_id=seed.SIM_PROCUREMENT_SOURCE)
        seed.run_scout(wb, name="概览测试 B 模拟", path_type="creator", source_id=seed.SIM_CREATOR_SOURCE)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    def test_counts_match_accepted_endpoints(self):
        status, body = self.srv.req("GET", OVERVIEW)
        self.assertEqual(status, 200, body)
        data = body["data"]
        self.assertEqual(data["source_kind"], "workbench")
        scouts = self.srv.req("GET", "/api/v1/admin/scouts")[1]["data"]
        self.assertEqual((data["scouts"]["total"], data["scouts"]["enabled"]), (scouts["total"], scouts["enabled"]))
        self.assertEqual([item["scout_id"] for item in data["scouts"]["items"]],
                         [item["scout_id"] for item in scouts["items"]])
        opp = data["opportunities"]
        for group_by, key in (("status", "by_status"), ("path_type", "by_path_type")):
            accepted = self.srv.req("GET", f"/api/v1/admin/opportunities?group_by={group_by}")[1]["data"]
            self.assertEqual(opp[key], accepted["groups"])
            self.assertEqual(sum(group["total"] for group in accepted["groups"]), opp["total"])
        self.assertGreater(opp["total"], 0)
        self.assertEqual(opp["total"], self.srv.req("GET", "/api/v1/admin/opportunities")[1]["data"]["total"])
        # 入池计数按原始来源：去重后每条只归一组，合计等于去重商机数
        self.assertEqual(sum(row["leads"] for row in opp["by_source"]), opp["total"])
        self.assertEqual(opp["matured"] + opp["immatured"], opp["total"])
        self.assertEqual(opp["active"] + sum(group["total"] for group in opp["by_status"] if group["key"] == "rejected"),
                         opp["total"])
        runs = self.srv.req("GET", "/api/v1/admin/analytics")[1]["data"]["scouts"]["summary"]["runs"]
        self.assertEqual(data["runs"], {key: runs[key] for key in ("total", "succeeded", "failed", "in_progress")})
        self.assertEqual(data["runs"]["total"], 2)

    def test_demand_leads_listed_separately_and_not_counted_as_opportunities(self):
        before = self.srv.req("GET", OVERVIEW)[1]["data"]
        self.assertEqual(before["demand_leads"]["state"], "none")
        imported = demand_pilot.import_batch(self.db)  # 随库清单，经产品导入入口
        self.assertEqual((imported["actions"]["batch_created"], imported["actions"]["leads_added"]), (1, 3))
        after = self.srv.req("GET", OVERVIEW)[1]["data"]
        demand = after["demand_leads"]
        self.assertEqual((demand["state"], demand["reason_code"], demand["leads"], len(demand["batches"])),
                         ("ok", None, 3, 1))
        states = demand_pilot.list_states(self.db)
        batch = demand["batches"][0]
        self.assertEqual(batch["batch_id"], states[0]["batch_id"])
        for key in ("leads", "evidence", "matured", "immatured", "buyer_confirmed", "validated", "observation_end_utc"):
            self.assertEqual(batch[key], states[0][key], key)
        self.assertEqual(demand["matured"] + demand["immatured"], demand["leads"])
        # 需求线索与工作台商机分表存放：另列，不计入商机统计
        self.assertEqual(after["opportunities"], before["opportunities"])
        self.assertEqual(after["scouts"], before["scouts"])

    def test_quote_rate_passes_through_what_core_gives(self):
        # 不模拟核心：批次 quote_rate 与核心 list_states 逐字段一致；核心未给该字段时为 null
        batch = self.srv.req("GET", OVERVIEW)[1]["data"]["demand_leads"]["batches"][0]
        core = demand_pilot.list_states(self.db)[0]
        if core.get("quote_rate") is None:
            self.assertIsNone(batch["quote_rate"])
        else:
            self.assertEqual(batch["quote_rate"], {key: core["quote_rate"][key] for key in wbo.QUOTE_RATE_KEYS})

    def test_read_only_and_unavailable_demand_leads_hide_paths(self):
        before = _db_fingerprint(self.db)
        status, body = self.srv.req("GET", OVERVIEW)
        self.assertEqual(status, 200, body)
        self.assertEqual(_db_fingerprint(self.db), before)
        with unittest.mock.patch.object(wbo.demand_pilot, "list_states",
                                        side_effect=sqlite3.OperationalError("unable to open /private/secret/wb.sqlite")):
            status, body = self.srv.req("GET", OVERVIEW)
        self.assertEqual(status, 200, body)
        demand = body["data"]["demand_leads"]
        self.assertEqual((demand["state"], demand["reason_code"], demand["batches"], demand["leads"]),
                         ("unavailable", "demand_leads_unavailable", [], 0))
        self.assertNotIn("/private/secret", json.dumps(body, ensure_ascii=False))

    def test_frozen_report_instance_keeps_original_overview(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-wbo-frozen-") as raw:
            tmp = Path(raw)
            real_dir = tmp / "real"
            real_dir.mkdir()
            snap, batch_db = synthetic.build_batch(
                real_dir, "wbop", cutoff=synthetic.MATURE_CUTOFF, count=5, with_tasks=True
            )
            real_cfg = real_dir / "real.json"
            real_cfg.write_text(json.dumps({
                "batches": [{"id": "wbop", "label": "概览冻结批", "snapshot": snap.name, "db": batch_db.name}],
            }, ensure_ascii=False), encoding="utf-8")
            admin_dir = tmp / "admin"
            admin_dir.mkdir()
            app = create_app(dist_dir=tmp / "dist", real_config=real_cfg,
                             admin_config=make_admin_config(admin_dir))
            server = Server(dist=tmp / "dist", app=app).start()
            try:
                status, _, raw_cap = server.raw("/api/v1/admin/capability")
                cap = json.loads(raw_cap)["data"]
                self.assertEqual((cap["write_enabled"], cap["frozen_report"]), (True, True))
                # 配置了冻结报告：真实概览照旧读冻结批次
                status, _, raw_overview = server.raw("/api/v1/overview?mode=real")
                self.assertEqual(status, 200)
                self.assertEqual([b["batch_id"] for b in json.loads(raw_overview)["data"]["batches"]], ["wbop"])
                # 工作台概览只读工作台，不含冻结批
                status, _, raw_workbench = server.raw(OVERVIEW)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(raw_workbench)["data"]["opportunities"]["total"], 0)
            finally:
                server.stop()


class WorkbenchOverviewQuoteRateTest(unittest.TestCase):
    """需求批次报价率透传：核心 list_states 一律用合成读数模拟，结论不依赖核心是否已提供 quote_rate。"""

    def demand(self, **list_states) -> dict:
        with tempfile.TemporaryDirectory(prefix="pigsy-wbo-quote-") as raw:
            srv = AdminServer(Path(raw), make_admin_config(Path(raw)))
            try:
                with unittest.mock.patch.object(wbo.demand_pilot, "list_states", **list_states):
                    status, body = srv.req("GET", OVERVIEW)
                self.assertEqual(status, 200, body)
                return body["data"]["demand_leads"]
            finally:
                srv.stop()

    def test_mature_confirmation_totals_use_weighted_counts(self):
        rate = wbo.demand_pilot.confirmation_rate_block
        one = lead_state("m1", matured=4, confirmation_rate=rate(2, 4), contacted_confirmation_rate=rate(2, 3))
        two = lead_state("m2", matured=96, confirmation_rate=rate(3, 96), contacted_confirmation_rate=rate(3, 7))
        zero = lead_state("m3", matured=0, confirmation_rate=rate(0, 0), contacted_confirmation_rate=rate(0, 0))
        demand = self.demand(return_value=[one, two, zero])
        self.assertEqual(demand["confirmation_rate"], {"numerator": 5, "denominator": 100, "rate": 0.05})
        self.assertEqual(demand["contacted_confirmation_rate"], {"numerator": 5, "denominator": 10, "rate": 0.5})
        self.assertIsNone(demand["batches"][2]["confirmation_rate"]["rate"])
        mixed = self.demand(return_value=[one, lead_state("old")])
        self.assertIsNone(mixed["confirmation_rate"])
        self.assertIsNone(mixed["contacted_confirmation_rate"])
        self.assertEqual(mixed["batches"][0]["confirmation_rate"], rate(2, 4))

    def test_passed_through_per_batch_and_summed_by_numerator_and_denominator(self):
        demand = self.demand(return_value=[lead_state("q-1", quote_rate=QUOTE_2_5), lead_state("q-2", quote_rate=QUOTE_1_4)])
        self.assertEqual([batch["quote_rate"] for batch in demand["batches"]], [QUOTE_2_5, QUOTE_1_4])
        # 合计按分子、分母相加后再算比率（3/9），不平均各批比率（(0.4 + 0.25) / 2 = 0.325）；
        # 比率出核心同一个 rate_block，不在此另写精度
        total = demand["quote_rate"]
        self.assertEqual(total, demand_evidence.rate_block(3, 9, 3, 1))
        self.assertEqual({key: total[key] for key in wbo.QUOTE_COUNT_KEYS},
                         {"numerator": 3, "denominator": 9, "immature": 3, "late": 1})
        self.assertAlmostEqual(total["rate"], 3 / 9, places=6)
        self.assertNotEqual(total["rate"], (QUOTE_2_5["rate"] + QUOTE_1_4["rate"]) / 2)

    def test_zero_denominator_has_no_rate(self):
        demand = self.demand(return_value=[lead_state(
            "q-0", matured=0, immatured=6, buyer_confirmed=1, validated=0, quote_rate=QUOTE_0_0)])
        self.assertEqual(demand["batches"][0]["quote_rate"], QUOTE_0_0)
        self.assertEqual(demand["quote_rate"], QUOTE_0_0)
        self.assertIsNone(demand["quote_rate"]["rate"])

    def test_missing_field_is_null_and_never_filled_in(self):
        # 旧接口缺字段，或核心对旧批次给 None：批次与合计都是 null，不补成 0/0
        demand = self.demand(return_value=[lead_state("q-old"), lead_state("q-none", quote_rate=None)])
        self.assertEqual([batch["quote_rate"] for batch in demand["batches"]], [None, None])
        self.assertIsNone(demand["quote_rate"])
        self.assertNotIn("numerator", json.dumps(demand))

    def test_totals_withhold_when_any_batch_lacks_quote_rate(self):
        demand = self.demand(return_value=[lead_state("q-1", quote_rate=QUOTE_2_5), lead_state("q-old")])
        self.assertEqual([batch["quote_rate"] for batch in demand["batches"]], [QUOTE_2_5, None])
        self.assertIsNone(demand["quote_rate"])

    def test_unavailable_demand_leads_have_no_quote_rate(self):
        demand = self.demand(side_effect=sqlite3.OperationalError("unable to open /private/secret/wb.sqlite"))
        self.assertEqual((demand["state"], demand["reason_code"], demand["quote_rate"]),
                         ("unavailable", "demand_leads_unavailable", None))

    def test_no_batches_sum_to_zero_denominator(self):
        demand = self.demand(return_value=[])
        self.assertEqual((demand["state"], demand["quote_rate"]),
                         ("none", {"numerator": 0, "denominator": 0, "immature": 0, "late": 0, "rate": None}))

    def test_incomplete_quote_rate_reports_reason_code_without_partial_numbers(self):
        # 核心给了 quote_rate 但缺约定字段：按读取失败处理，不拿残缺对象或 0 充数
        broken = {key: value for key, value in QUOTE_2_5.items() if key != "late"}
        demand = self.demand(return_value=[lead_state("q-1", quote_rate=broken)])
        self.assertEqual((demand["state"], demand["reason_code"], demand["batches"], demand["quote_rate"]),
                         ("unavailable", "demand_leads_unavailable", [], None))

    def test_contract_declares_quote_rate(self):
        schemas = json.loads(export_openapi.render())["components"]["schemas"]
        quote = schemas["QuoteRate"]
        self.assertEqual(sorted(quote["properties"]), sorted(wbo.QUOTE_RATE_KEYS))
        self.assertEqual(sorted(quote["required"]), sorted(wbo.QUOTE_RATE_KEYS))
        for key in wbo.QUOTE_COUNT_KEYS:
            self.assertEqual((quote["properties"][key]["type"], quote["properties"][key]["minimum"]), ("integer", 0))
        rate = quote["properties"]["rate"]["anyOf"]
        self.assertEqual([(branch.get("type"), branch.get("minimum"), branch.get("maximum")) for branch in rate],
                         [("number", 0, 1), ("null", None, None)])
        for name in ("DemandLeadBatch", "DemandLeads"):
            self.assertEqual(schemas[name]["properties"]["quote_rate"]["anyOf"],
                             [{"$ref": "#/components/schemas/QuoteRate"}, {"type": "null"}])


class WorkbenchOverviewReadTimeTest(unittest.TestCase):
    """需求线索与本次概览读取共用 as_of：admin.read_time() 的 UTC 字符串转成带时区的 datetime 再交核心。
    独立隔离库，随库清单经产品导入入口入池；不模拟核心。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-wbo-asof-")
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.db = cls.tmp / "wb.sqlite"
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp))
        demand_pilot.import_batch(cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    def test_read_time_reaches_core_as_aware_datetime(self):
        seen: dict = {}
        core = demand_pilot.list_states

        def spy(db_path, **kwargs):
            seen.update(kwargs)
            return core(db_path, **kwargs)

        with unittest.mock.patch.object(wbo.admin, "read_time", return_value="2026-12-12T09:00:00Z"), \
                unittest.mock.patch.object(wbo.demand_pilot, "list_states", side_effect=spy):
            status, body = self.srv.req("GET", OVERVIEW)
        self.assertEqual(status, 200, body)
        # 传给核心的是 admin.read_time() 那个时点，已转成带 UTC 时区的 datetime：不是原字符串，也不是 naive 时间
        self.assertEqual(body["meta"]["as_of"], "2026-12-12T09:00:00Z")
        self.assertEqual(seen, {"as_of": datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)})
        self.assertEqual(seen["as_of"].utcoffset(), timedelta(0))

    def test_demand_counts_follow_this_read_time(self):
        # 观察期是否已满按本次读取的 as_of 判定：期满之前全部未满，期满之后全部已满
        leads = demand_pilot.list_states(self.db)[0]["leads"]
        for read_time, expected in (("2000-01-01T00:00:00Z", (0, leads)), ("2100-01-01T00:00:00Z", (leads, 0))):
            with unittest.mock.patch.object(wbo.admin, "read_time", return_value=read_time):
                status, body = self.srv.req("GET", OVERVIEW)
            demand = body["data"]["demand_leads"]
            self.assertEqual((status, demand["state"]), (200, "ok"), read_time)
            self.assertEqual((demand["matured"], demand["immatured"]), expected, read_time)

    def test_without_read_time_core_is_called_as_before(self):
        calls: list = []
        core = demand_pilot.list_states

        def spy(db_path, **kwargs):
            calls.append((db_path, kwargs))
            return core(db_path, **kwargs)

        with unittest.mock.patch.object(wbo.demand_pilot, "list_states", side_effect=spy):
            result = wbo.demand_leads(self.db)
        self.assertEqual(calls, [(self.db, {})])
        self.assertEqual(result["state"], "ok")

    def test_unreadable_read_time_reports_reason_code(self):
        result = wbo.demand_leads(self.db, "昨天")
        self.assertEqual((result["state"], result["reason_code"], result["batches"], result["quote_rate"]),
                         ("unavailable", "demand_leads_unavailable", [], None))


if __name__ == "__main__":
    unittest.main()
