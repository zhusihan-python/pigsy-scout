"""M2.3 博主定制产品排序（路径 B）回归与验收测试。

全部输入为标明 simulated 的运营夹具（fixtures/m2/simulated-creator-*.json），
不对应任何真实博主；本路径不读取招标证据库（用例用不存在的 --db 路径证明）。
"""

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from pigsy_scout import cli
from pigsy_scout.config import ConfigError, load

ROOT = Path(__file__).resolve().parent.parent
B_CONFIG = str(ROOT / "configs/rank-creator.json")
A_CONFIG = str(ROOT / "configs/rank-procurement.json")
FIX = ROOT / "fixtures/m2"
BASE = str(FIX / "simulated-creator-base.json")
FULFILLMENT_UP = str(FIX / "simulated-creator-fulfillment-up.json")
QUANTITY_UP = str(FIX / "simulated-creator-quantity-up.json")
RESTOCK = str(FIX / "simulated-creator-restock.json")
A_BASE = str(FIX / "simulated-procurement-base.json")

FIXED_AT = "2026-12-11T12:00:00Z"
# 补货夹具（simulated-creator-restock.json）里 A 的补货假设
RESTOCK_A = {
    "enabled": True, "quantity": 800, "creator_price_per_unit": 24, "unit_production_cost": 8.5,
    "fulfillment_per_unit": 3.5, "tax_rate": 0, "ops_labor_hours": 8, "labor_hourly_rate": 15,
    "basis": "tentative", "source": "模拟：补货假设",
}
# 路径 B 是 operator_file 配置：没有数据库，也不允许传 --db


def cli_output(*argv):
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = cli.main(list(argv))
    return code, stdout.getvalue(), stderr.getvalue()


def mutate(base: str, change) -> dict:
    data = json.loads(Path(base).read_text(encoding="utf-8"))
    change(data)
    return data


def candidate(data: dict, index: int = 0) -> dict:
    return data["candidates"][index]


class CreatorRankingAcceptance(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._dir.name)

    def tearDown(self):
        self._dir.cleanup()

    def rank_with(self, *extra, config=B_CONFIG, db=None):
        argv = ["rank", "--config", config, "--at", FIXED_AT, "--json"]
        if db is not None:
            argv += ["--db", db]
        return cli_output(*argv, *extra)

    def rank_json(self, inputs: str | None = None, config: str = B_CONFIG) -> dict:
        extra = ("--inputs", inputs) if inputs else ()
        code, out, err = self.rank_with(*extra, config=config)
        self.assertEqual(code, 0, msg=f"stderr={err}")
        return json.loads(out)

    def rank_data(self, data: dict, name: str = "variant"):
        path = self.tmp / f"{name}.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        code, out, err = self.rank_with("--inputs", str(path))
        self.assertEqual(code, 0, msg=f"stderr={err}")
        return json.loads(out)

    def _dump(self, data: dict) -> str:
        path = self.tmp / "variant.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return str(path)

    def write_text(self, text: str) -> str:
        path = self.tmp / "raw.json"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def assert_refused(self, code: int, err: str, *fragments: str) -> None:
        self.assertEqual(code, 2, msg=f"stderr={err}")
        self.assertNotIn("Traceback", err)
        for fragment in fragments:
            self.assertIn(fragment, err)

    def assert_refused_data(self, data: dict, *fragments: str, config: str = B_CONFIG) -> None:
        path = self.tmp / "refused.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        code, out, err = self.rank_with("--inputs", str(path), config=config)
        self.assert_refused(code, err, *fragments)

    @staticmethod
    def entry_of(result: dict, candidate_id: str) -> dict:
        return next(e for e in result["entries"] if e["candidate_id"] == candidate_id)

    # ---- 贯通：门禁 → 粗排 → 首批模型 → 排序（手算对照） ----

    def test_e2e_hand_calculated_numbers_without_database(self):
        result = self.rank_json(BASE)
        self.assertEqual(result["model_id"], "creator_product@1.0.0")
        self.assertEqual(result["data_class"], "simulated")
        self.assertEqual(result["currency"], "USD")
        self.assertNotIn("nan", json.dumps(result).lower())
        for entry in result["entries"]:
            # 不借用招标证据：候选没有 OCID / 轮次 / 标段
            for key in ("ocid", "round_id", "lot_id", "title"):
                self.assertNotIn(key, entry)

        a = self.entry_of(result, "sim-creator-a")
        self.assertEqual(a["gate"]["status"], "pass")
        self.assertEqual(a["gate"]["evidence_ref"], "sim-auth-sim-creator-a")
        # 手算：收入 300×25=7500；成本 300×9 + 300×4 + 0 + 400 + 150 + 20×15 + 0 = 4750
        model = a["model"]
        self.assertEqual(model["scenario_mid"]["revenue"], 7500.0)
        self.assertEqual(model["scenario_mid"]["total_cost"], 4750.0)
        self.assertEqual(model["scenario_mid"]["net"], 2750.0)
        self.assertAlmostEqual(model["scenario_mid"]["roi"], 2750 / 4750)
        self.assertEqual(model["scenario_mid"]["peak_cash"], 4750.0)
        # 低：售价 20、履约 6 → 6000 − (2700 + 1800 + 850) = 650；高：售价 30、履约 3 → 9000 − 4450
        self.assertEqual(model["scenario_low"]["net"], 650.0)
        self.assertEqual(model["scenario_high"]["net"], 4550.0)
        self.assertEqual(model["labor_cost"], 300.0)
        self.assertEqual(model["confidence"], "low")  # 全部关键输入为 tentative
        self.assertEqual(model["restock"]["status"], "off")
        self.assertNotIn("with_restock", model)
        # 回款假设原样可追溯
        self.assertEqual(model["collection_assumption"]["collection_days_after_delivery"], 30)
        self.assertIn("30 天", model["collection_assumption"]["terms"])

        b = self.entry_of(result, "sim-creator-b")
        # 手算：收入 500×18=9000；成本 3500 + 1500 + 600 + 200 + 450 + 100 = 6350
        self.assertEqual(b["model"]["scenario_mid"]["net"], 2650.0)
        self.assertAlmostEqual(b["model"]["scenario_mid"]["roi"], 2650 / 6350)

        # 排序按首批 ROI 中位降序：A(0.579) → B(0.417)
        self.assertEqual(
            [e["candidate_id"] for e in result["entries"] if e["executable"]],
            ["sim-creator-a", "sim-creator-b"],
        )

    def test_only_fan_interest_stays_in_demo_stage(self):
        result = self.rank_json(BASE)
        a = self.entry_of(result, "sim-creator-a")
        self.assertEqual(a["stage"], "demo")
        self.assertIn("Demo", a["next_step"])
        self.assertFalse(candidate(json.loads(Path(BASE).read_text(encoding="utf-8")))["commitment"]["spec_confirmed"])
        b = self.entry_of(result, "sim-creator-b")
        self.assertEqual(b["stage"], "inquiry")
        self.assertIn("询价", b["next_step"])
        # 规格已定但未确认采购意愿仍是待验证
        data = mutate(BASE, lambda d: candidate(d, 1)["commitment"].update(purchase_intent_confirmed=False))
        self.assertEqual(self.entry_of(self.rank_data(data), "sim-creator-b")["stage"], "demo")

    def test_forbidden_usage_is_blocked_and_unknown_is_verify(self):
        result = self.rank_json(BASE)
        c = self.entry_of(result, "sim-creator-forbidden-c")
        self.assertEqual(c["gate"]["status"], "blocked")
        self.assertEqual(c["gate"]["reason_code"], "commercial_use_forbidden")
        self.assertIsNone(c["model"])  # 阻断：不精算，不进入任何推荐组
        self.assertFalse(c["executable"])
        d = self.entry_of(result, "sim-creator-unknown-d")
        self.assertEqual(d["gate"]["status"], "verify")
        self.assertEqual(d["gate"]["reason_code"], "signal_collection_usage_unknown")
        self.assertIsNone(d["model"])
        # 被拦下的候选排在可估算与待补候选之后；待核实先于禁止
        self.assertEqual([e["candidate_id"] for e in result["entries"][-2:]],
                         ["sim-creator-unknown-d", "sim-creator-forbidden-c"])

    def test_signal_collection_forbidden_and_tentative_authorization(self):
        data = mutate(BASE, lambda d: candidate(d)["authorization"].update(signal_collection_usage="forbidden"))
        gate = self.entry_of(self.rank_data(data), "sim-creator-a")["gate"]
        self.assertEqual((gate["status"], gate["reason_code"]), ("blocked", "signal_collection_usage_forbidden"))
        data = mutate(BASE, lambda d: candidate(d)["authorization"].update(basis="tentative"))
        gate = self.entry_of(self.rank_data(data), "sim-creator-a")["gate"]
        self.assertEqual((gate["status"], gate["reason_code"]), ("verify", "authorization_tentative"))
        data = mutate(BASE, lambda d: candidate(d)["authorization"].update(commercial_use="unknown"))
        gate = self.entry_of(self.rank_data(data), "sim-creator-a")["gate"]
        self.assertEqual((gate["status"], gate["reason_code"]), ("verify", "commercial_use_unknown"))

    def test_missing_cost_lists_pending_without_roi(self):
        e = self.entry_of(self.rank_json(BASE), "sim-creator-missing-cost-e")
        self.assertEqual(e["gate"]["status"], "pass")
        self.assertTrue(e["coarse_pass"])
        self.assertEqual(e["model"]["status"], "pending_inputs")
        self.assertEqual(e["model"]["missing"], ["design_cost"])
        self.assertNotIn("scenario_mid", e["model"])
        self.assertFalse(e["executable"])

    # ---- A4：改变运费 / 批量后可从输入解释 ----

    def test_fulfillment_increase_lowers_net_and_flips_order(self):
        base, up = self.rank_json(BASE), self.rank_json(FULFILLMENT_UP)
        a_base = self.entry_of(base, "sim-creator-a")["model"]["scenario_mid"]
        a_up = self.entry_of(up, "sim-creator-a")["model"]["scenario_mid"]
        # 履约 4→8：成本 +300×4=1200，收入不变
        self.assertEqual(a_up["revenue"], a_base["revenue"])
        self.assertEqual(a_up["total_cost"], a_base["total_cost"] + 1200.0)
        self.assertEqual(a_up["net"], a_base["net"] - 1200.0)
        self.assertAlmostEqual(a_up["roi"], 1550 / 5950)
        self.assertEqual(a_up["peak_cash"], 5950.0)
        self.assertEqual(
            [e["candidate_id"] for e in up["entries"] if e["executable"]],
            ["sim-creator-b", "sim-creator-a"],
        )
        # 其他候选不受影响
        b_base = self.entry_of(base, "sim-creator-b")
        self.assertEqual(b_base, self.entry_of(up, "sim-creator-b"))

    def test_quantity_increase_scales_revenue_and_cost(self):
        base, up = self.rank_json(BASE), self.rank_json(QUANTITY_UP)
        a_up = self.entry_of(up, "sim-creator-a")["model"]
        # 首批 300→600：收入 15000；成本 5400 + 2400 + 850 = 8650
        self.assertEqual(a_up["scenario_mid"]["revenue"], 15000.0)
        self.assertEqual(a_up["scenario_mid"]["total_cost"], 8650.0)
        self.assertEqual(a_up["scenario_mid"]["net"], 6350.0)
        self.assertEqual(a_up["quantity"]["production_quantity"], 600.0)
        self.assertEqual(self.entry_of(up, "sim-creator-b"), self.entry_of(base, "sim-creator-b"))

    # ---- 补货：独立可选情景 ----

    def test_restock_is_independent_and_does_not_change_first_batch_or_order(self):
        base, restock = self.rank_json(BASE), self.rank_json(RESTOCK)
        a_base = self.entry_of(base, "sim-creator-a")["model"]
        a_restock = self.entry_of(restock, "sim-creator-a")["model"]
        for key in ("scenario_low", "scenario_mid", "scenario_high", "quantity", "peak_cash_positive"):
            self.assertEqual(a_restock[key], a_base[key], key)
        # 首批与初始排序逐条一致
        self.assertEqual(
            [(e["candidate_id"], e["executable"]) for e in base["entries"]],
            [(e["candidate_id"], e["executable"]) for e in restock["entries"]],
        )
        self.assertEqual(
            [e["candidate_id"] for e in restock["entries"] if e["executable"]],
            ["sim-creator-a", "sim-creator-b"],
        )
        # 手算：生产 800×8.5 + 履约 800×3.5 + 税 0 + 跟单人工 8×15 = 9720，不重复设计/打样等一次性成本
        rest = a_restock["restock"]
        self.assertEqual(rest["status"], "modelled")
        self.assertEqual(rest["revenue"], 19200.0)
        self.assertEqual(rest["production_cost"], 6800.0)
        self.assertEqual(rest["fulfillment_cost"], 2800.0)
        self.assertEqual(rest["tax"], 0.0)
        self.assertEqual(rest["labor_cost"], 120.0)
        self.assertEqual(rest["total_cost"], 9720.0)
        self.assertEqual(rest["net"], 9480.0)
        self.assertFalse(rest["one_time_costs_repeated"])
        self.assertEqual(rest["confidence"], "low")  # 补货自己的口径，7 项全为 tentative
        self.assertTrue(rest["source"])
        combined = a_restock["with_restock"]
        self.assertEqual(combined["scenario_mid"]["net"], 2750.0 + 9480.0)
        self.assertEqual(combined["scenario_mid"]["peak_cash"], 4750.0 + 9720.0)
        self.assertAlmostEqual(combined["scenario_mid"]["roi"], 12230 / 14470)
        # 排序键仍是首批 ROI：A 的位置不变
        self.assertEqual([e["candidate_id"] for e in restock["entries"][:2]],
                         [e["candidate_id"] for e in base["entries"][:2]])

    def test_restock_missing_item_only_pends_restock(self):
        def change(d):
            candidate(d)["restock"] = {
                **{**RESTOCK_A, "quantity": None, "source": "模拟：补货缺数量"},
            }
        data = mutate(BASE, change)
        entry = self.entry_of(self.rank_data(data), "sim-creator-a")
        self.assertTrue(entry["executable"])
        self.assertEqual(entry["model"]["scenario_mid"]["net"], 2750.0)
        self.assertEqual(entry["model"]["restock"]["status"], "pending_inputs")
        self.assertEqual(entry["model"]["restock"]["missing"], ["quantity"])
        self.assertNotIn("with_restock", entry["model"])
        self.assertEqual([e["candidate_id"] for e in self.rank_data(mutate(BASE, change))["entries"][:2]],
                         ["sim-creator-a", "sim-creator-b"])

    def test_restock_disabled_or_below_moq(self):
        def with_restock(quantity):
            def change(d):
                candidate(d)["restock"] = {
                    **RESTOCK_A, "enabled": quantity is not None, "quantity": quantity,
                }
            return change
        off = self.entry_of(self.rank_data(mutate(BASE, with_restock(None))), "sim-creator-a")["model"]["restock"]
        self.assertEqual(off["status"], "off")
        low = self.entry_of(self.rank_data(mutate(BASE, with_restock(50))), "sim-creator-a")["model"]
        self.assertEqual(low["restock"]["status"], "infeasible")
        self.assertEqual(low["scenario_mid"]["net"], 2750.0)
        self.assertNotIn("with_restock", low)

    # ---- 亏损 / 零成本 ----

    def test_negative_mid_net_stays_ranked_as_loss(self):
        data = mutate(BASE, lambda d: candidate(d)["product"].update(
            creator_price_per_unit=10, creator_price_low=10, creator_price_high=30,
        ))
        code, out, err = self.rank_with("--inputs", self._dump(data))
        self.assertEqual(code, 0, msg=err)
        result = json.loads(out)
        entry = self.entry_of(result, "sim-creator-a")
        self.assertTrue(entry["executable"])
        self.assertEqual(entry["model"]["scenario_mid"]["net"], 300 * 10 - 4750.0)
        self.assertLess(entry["model"]["scenario_mid"]["net"], 0)
        self.assertLess(entry["model"]["scenario_mid"]["roi"], 0)
        text = cli_output("rank", "--config", B_CONFIG, "--at", FIXED_AT,
                          "--inputs", self._dump(data))[1]
        self.assertIn("亏损提示", text)

    def test_zero_cost_gives_undefined_roi_not_zero(self):
        def change(d):
            candidate(d)["product"].update(
                creator_price_per_unit=25, creator_price_low=25, creator_price_high=30,
                unit_production_cost=0, fulfillment_per_unit=0, fulfillment_low=0, fulfillment_high=0,
                design_cost=0, sampling_cost=0, ops_labor_hours=0, labor_hourly_rate=0, other_fixed_cost=0,
            )
        entry = self.entry_of(self.rank_data(mutate(BASE, change)), "sim-creator-a")
        model = entry["model"]
        self.assertEqual(model["status"], "modelled")
        self.assertEqual(model["scenario_mid"]["peak_cash"], 0.0)
        self.assertIsNone(model["scenario_mid"]["roi"])
        self.assertFalse(model["peak_cash_positive"])
        self.assertFalse(entry["executable"])
        result = self.rank_data(mutate(BASE, change))
        self.assertNotIn("sim-creator-a", [e["candidate_id"] for e in result["entries"] if e["executable"]])
        # 其他候选的排序不受影响
        self.assertEqual([e["candidate_id"] for e in result["entries"] if e["executable"]], ["sim-creator-b"])

    def test_production_below_creator_quantity_or_moq_is_infeasible(self):
        data = mutate(BASE, lambda d: candidate(d)["product"].update(production_quantity=200))
        entry = self.entry_of(self.rank_data(data), "sim-creator-a")
        self.assertEqual(entry["model"]["status"], "infeasible")
        self.assertFalse(entry["executable"])
        data = mutate(BASE, lambda d: candidate(d)["product"].update(production_quantity=80))
        entry = self.entry_of(self.rank_data(data), "sim-creator-a")
        self.assertEqual(entry["model"]["status"], "infeasible")

    def test_moq_above_quantity_creates_leftover_not_counted(self):
        data = mutate(BASE, lambda d: candidate(d)["product"].update(supplier_moq=500))
        model = self.entry_of(self.rank_data(data), "sim-creator-a")["model"]
        self.assertEqual(model["quantity"]["production_quantity"], 500.0)
        self.assertEqual(model["quantity"]["delivered"], 300.0)
        self.assertEqual(model["quantity"]["leftover_not_counted"], 200.0)
        self.assertEqual(model["scenario_mid"]["revenue"], 7500.0)  # 余量不计收入
        self.assertEqual(model["scenario_mid"]["total_cost"], 500 * 9 + 300 * 4 + 850)

    # ---- 粉丝零售价不混入 ----

    def test_fan_retail_price_key_is_refused_and_notes_do_not_change_revenue(self):
        self.assert_refused_data(
            mutate(BASE, lambda d: candidate(d)["product"].update(fan_retail_price_per_unit=60)),
            "product", "fan_retail_price_per_unit",
        )
        self.assert_refused_data(
            mutate(BASE, lambda d: candidate(d)["demand"].update(audience_retail_price=60)),
            "demand", "audience_retail_price",
        )
        self.assert_refused_data(
            mutate(BASE, lambda d: candidate(d)["demand"]["audience_signals"][0].update(retail_price=60)),
            "audience_signals[1]", "retail_price",
        )
        # 文字说明里出现粉丝零售价不影响数字：收入只来自 creator_price_per_unit
        data = mutate(BASE, lambda d: candidate(d)["product"].update(note="粉丝零售价约 USD 60"))
        self.assertEqual(self.entry_of(self.rank_data(data), "sim-creator-a")["model"]["scenario_mid"]["revenue"], 7500.0)

    # ---- 可复算与只读 ----

    def test_same_input_rerun_is_byte_identical_and_uses_config_default_inputs(self):
        first = self.rank_with()
        second = self.rank_with()
        self.assertEqual(first, second)
        self.assertEqual(first[0], 0, msg=first[2])
        explicit = self.rank_with("--inputs", BASE)
        # 两者只差 inputs_path（配置相对路径 vs 显式绝对路径），其余逐字节一致
        strip = lambda out: "\n".join(l for l in out.splitlines() if '"inputs_path"' not in l)
        self.assertEqual(strip(first[1]), strip(explicit[1]))

    def test_output_traces_to_config_and_inputs(self):
        result = self.rank_json()
        config = load(B_CONFIG)
        self.assertEqual(result["config_version"], config.version)
        self.assertEqual(result["inputs_path"], config.operator_file)  # 运营文件即默认输入
        self.assertIsNone(config.database)
        self.assertEqual(result["evaluated_at"], FIXED_AT)
        self.assertEqual(result["rule_id"], "creator_signal_authorization")
        self.assertEqual(result["rule_version"], "1.0.0")
        self.assertEqual(result["weights"], config.ranking.weights)
        self.assertEqual(len(result["inputs_sha256"]), 64)
        for entry in result["entries"]:
            self.assertTrue(entry["gate"]["evidence_ref"])
            if entry["model"] and entry["model"]["status"] == "modelled":
                self.assertTrue(entry["model"]["source"])
        self.assertIn("未读取招标证据库", result["evidence_source"])

    def test_terminal_report_mentions_stage_demo_reference_and_restock(self):
        text = cli_output("rank", "--config", B_CONFIG, "--at", FIXED_AT)[1]
        self.assertIn("博主定制产品排序", text)
        self.assertIn("待验证（仅粉丝兴趣）", text)
        self.assertIn("是否制作 Demo 的参考", text)
        self.assertIn("可进入询价", text)
        self.assertIn("禁止（来源/用途不允许）", text)
        self.assertIn("不含粉丝零售价", text)
        self.assertIn("回款假设", text)
        text = cli_output("rank", "--config", B_CONFIG, "--at", FIXED_AT,
                          "--inputs", RESTOCK)[1]
        self.assertIn("补货情景", text)
        self.assertIn("不参与排序", text)

    # ---- 非法输入：exit 2 的结构化错误，无 traceback ----

    def test_ocid_filter_and_a_inputs_are_refused_for_creator_model(self):
        code, out, err = self.rank_with("--ocid", "ocds-any")
        self.assert_refused(code, err, "--ocid")
        code, out, err = self.rank_with("--inputs", A_BASE)
        self.assert_refused(code, err, "creator")
        # 反向：A 模型拒绝 B 夹具，A 配置仍是采购模型
        code, out, err = self.rank_with("--inputs", BASE, config=A_CONFIG)
        self.assert_refused(code, err, "ocid")
        self.assertEqual(load(A_CONFIG).ranking.model_id, "procurement_batch@1.0.0")
        self.assertEqual(load(B_CONFIG).ranking.model_id, "creator_product@1.0.0")

    def test_unknown_model_id_and_missing_ranking_section_are_refused(self):
        raw = json.loads(Path(B_CONFIG).read_text(encoding="utf-8"))
        raw["ranking"]["model_id"] = "creator_product@0.9.0"
        path = self.tmp / "bad-model.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        code, out, err = self.rank_with(config=str(path))
        self.assert_refused(code, err, "model_id", "creator_product@1.0.0")
        del raw["ranking"]
        path = self.tmp / "no-ranking.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        code, out, err = self.rank_with(config=str(path))
        self.assert_refused(code, err, "ranking")

    def test_data_class_and_file_level_validation(self):
        base = Path(BASE).read_text(encoding="utf-8")
        code, out, err = self.rank_with("--inputs", self.write_text("{not json"))
        self.assert_refused(code, err, "JSON")
        code, out, err = self.rank_with("--inputs", self.write_text("[]"))
        self.assert_refused(code, err, "JSON 对象")
        code, out, err = self.rank_with("--inputs", self.write_text(json.dumps({"data_class": "simulated"})))
        self.assert_refused(code, err, "currency")
        self.assert_refused_data(mutate(BASE, lambda d: d.pop("data_class")), "data_class")
        self.assert_refused_data(mutate(BASE, lambda d: d.update(currency="EUR")), "currency", "EUR")
        self.assert_refused_data(mutate(BASE, lambda d: d.update(candidates=[])), "candidates")
        self.assert_refused_data(mutate(BASE, lambda d: d["candidates"].append(candidate(d))), "candidate_id")
        code, out, err = self.rank_with("--inputs", str(self.tmp / "missing.json"))
        self.assert_refused(code, err, "missing.json")

    def test_candidate_field_validation(self):
        cases = (
            (lambda d: candidate(d).pop("commitment"), "commitment"),
            (lambda d: candidate(d).pop("product"), "product"),
            (lambda d: candidate(d).pop("payment"), "payment"),
            (lambda d: candidate(d).pop("authorization"), "authorization"),
            (lambda d: candidate(d).update(ocid="ocds-h6vhtk-07c5d0"), "ocid"),
            (lambda d: candidate(d)["authorization"].update(signal_collection_usage="maybe"), "signal_collection_usage"),
            (lambda d: candidate(d)["authorization"].pop("evidence_ref"), "evidence_ref"),
            (lambda d: candidate(d)["authorization"].update(basis="guess"), "basis"),
            (lambda d: candidate(d)["authorization"].pop("source"), "source"),
            (lambda d: candidate(d)["commitment"].update(spec_confirmed="yes"), "spec_confirmed"),
            (lambda d: candidate(d)["creator"].pop("handle"), "handle"),
            (lambda d: candidate(d)["demand"].update(audience_signals={}), "audience_signals"),
            (lambda d: candidate(d)["demand"]["audience_signals"][0].update(type="like"), "type"),
            (lambda d: candidate(d)["demand"]["audience_signals"][0].update(count=0), "count"),
            (lambda d: candidate(d)["demand"]["audience_signals"][0].update(count=2.5), "count"),
            (lambda d: candidate(d)["demand"]["audience_signals"][0].update(count=True), "count"),
            (lambda d: candidate(d)["demand"]["audience_signals"][0].pop("evidence_ref"), "evidence_ref"),
            (lambda d: candidate(d)["demand"]["audience_signals"][0].pop("basis"), "basis"),
            (lambda d: candidate(d)["supply_fit"].update(category=[]), "category"),
            (lambda d: candidate(d)["verify_cost"].update(estimated_hours=-1), "estimated_hours"),
            (lambda d: candidate(d)["verify_cost"].update(estimated_hours="3"), "estimated_hours"),
            (lambda d: candidate(d)["payment"].update(collection_days=-1), "collection_days"),
            (lambda d: candidate(d)["payment"].update(collection_days=1.5), "collection_days"),
            (lambda d: candidate(d)["payment"].pop("terms"), "terms"),
        )
        for index, (change, fragment) in enumerate(cases):
            with self.subTest(case=index):
                self.assert_refused_data(mutate(BASE, change), fragment)

    def test_product_field_validation(self):
        cases = (
            ({"creator_quantity": -1}, "creator_quantity"),
            ({"creator_quantity": 0}, "creator_quantity"),
            ({"creator_price_low": 30, "creator_price_per_unit": 25, "creator_price_high": 20}, "区间反转"),
            ({"fulfillment_low": 5, "fulfillment_per_unit": 4}, "区间反转"),
            ({"tax_rate": 1.5}, "tax_rate"),
            ({"design_cost": -1}, "design_cost"),
            ({"unit_production_cost": float("nan")}, "有限数"),
            ({"creator_price_per_unit": float("inf")}, "有限数"),
            ({"creator_price_per_unit": "25"}, "数字或 null"),
            ({"creator_price_per_unit": True}, "数字或 null"),
            ({"currency": "EUR"}, "币种"),
            ({"production_quantity": -5}, "production_quantity"),
            ({"item_basis": {"creator_price_per_unit": "guess"}}, "item_basis"),
            ({"item_basis": {"fan_retail_price_per_unit": "reported"}}, "item_basis"),
            ({"item_source": {"creator_price_per_unit": ""}}, "item_source"),
            ({"creator_quantity": 1e308}, "溢出"),
        )
        for index, (change, fragment) in enumerate(cases):
            with self.subTest(case=index):
                self.assert_refused_data(mutate(BASE, lambda d, c=change: candidate(d)["product"].update(c)), fragment)
        data = mutate(BASE, lambda d: candidate(d)["product"].update(supplier_moq=None))
        entry = self.entry_of(self.rank_data(data), "sim-creator-a")
        self.assertEqual(entry["model"]["status"], "pending_inputs")
        self.assertEqual(entry["model"]["missing"], ["supplier_moq"])
        self.assertIn("MOQ 未知不得视为已满足", entry["model"]["note"])
        # other_fixed_cost 缺省或 null 都是待补；显式 0 才是已知为零
        data = mutate(BASE, lambda d: candidate(d)["product"].pop("other_fixed_cost"))
        self.assert_refused_data(data, "other_fixed_cost")
        data = mutate(BASE, lambda d: candidate(d)["product"].update(other_fixed_cost=None))
        self.assertEqual(self.entry_of(self.rank_data(data), "sim-creator-a")["model"]["missing"], ["other_fixed_cost"])

    def test_restock_field_validation(self):
        cases = (
            ({"enabled": "yes"}, "enabled"),
            ({"enabled": None}, "enabled"),
            ({"creator_price_per_unit": -1}, "creator_price_per_unit"),
            ({"unit_production_cost": float("nan")}, "有限数"),
            ({"one_time_design_cost": 400}, "one_time_design_cost"),
            ({"basis": "guess"}, "basis"),
            ({"tax_rate": 1.5}, "tax_rate"),
            ({"ops_labor_hours": -1}, "ops_labor_hours"),
            ({"labor_hourly_rate": "15"}, "数字或 null"),
            ({"design_cost": 400}, "design_cost"),
            ({"item_basis": {"design_cost": "reported"}}, "item_basis"),
        )
        for index, (change, fragment) in enumerate(cases):
            with self.subTest(case=index):
                def change_fn(d, c=change):
                    candidate(d)["restock"] = {**RESTOCK_A, "source": "模拟：补货校验", **c}
                self.assert_refused_data(mutate(BASE, change_fn), fragment)
        data = mutate(BASE, lambda d: candidate(d).update(restock={"enabled": False}))
        self.assert_refused_data(data, "restock", "quantity")

    def test_null_range_endpoints_fall_back_to_point_estimate(self):
        data = mutate(BASE, lambda d: candidate(d)["product"].update(creator_price_low=None, fulfillment_high=None))
        model = self.entry_of(self.rank_data(data), "sim-creator-a")["model"]
        self.assertEqual(model["scenario_low"]["net"], 7500.0 - (2700 + 1200 + 850))
        self.assertEqual(model["scenario_high"]["net"], 4550.0)

    def test_item_basis_overrides_drive_confidence(self):
        def change(d):
            product = candidate(d)["product"]
            product["basis"] = "reported"
            product["item_basis"] = {
                "creator_price_per_unit": "historical", "unit_production_cost": "tentative",
            }
            candidate(d)["payment"]["basis"] = "reported"
        model = self.entry_of(self.rank_data(mutate(BASE, change)), "sim-creator-a")["model"]
        self.assertEqual(model["confidence"], "medium")  # 只有 1 项 tentative
        self.assertEqual(model["confidence_detail"]["tentative_count"], 1)
        self.assertEqual(model["confidence_detail"]["basis_by_key"]["tentative"], ["unit_production_cost"])

    def test_coarse_fail_is_not_modelled(self):
        data = mutate(BASE, lambda d: candidate(d).update(
            demand={**candidate(d)["demand"], "audience_signals": []},
            supply_fit={**candidate(d)["supply_fit"], "category": "unknown-category"},
            verify_cost={**candidate(d)["verify_cost"], "estimated_hours": 40},
        ))
        entry = self.entry_of(self.rank_data(data), "sim-creator-a")
        self.assertFalse(entry["coarse_pass"])
        self.assertIsNone(entry["model"])
        self.assertFalse(entry["executable"])


    # ---- 审查反例：动作口径、确认口径、时间边界、补货成本范围 ----

    def test_blocked_and_verify_only_stop_or_verify_never_demo_or_inquiry(self):
        result = self.rank_json(BASE)
        blocked = self.entry_of(result, "sim-creator-forbidden-c")
        self.assertEqual(blocked["stage"], "blocked")
        self.assertIn("停止", blocked["next_step"])
        verify = self.entry_of(result, "sim-creator-unknown-d")
        self.assertEqual(verify["stage"], "verify")
        self.assertIn("核实", verify["next_step"])
        for entry, word in ((blocked, "停止"), (verify, "核实")):
            # 明确写出不做 Demo、不询价；没有生成 Demo 任务 / 进入询价的动作句
            self.assertIn("不做 Demo、不询价", entry["next_step"])
            self.assertNotIn("生成展示方案", entry["next_step"])
            self.assertNotIn("可进入询价", entry["next_step"])
            self.assertIsNone(entry["model"])
        # 即使博主已确认，门禁未过也不给询价动作
        data = mutate(BASE, lambda d: candidate(d, 1)["authorization"].update(commercial_use="forbidden"))
        entry = self.entry_of(self.rank_data(data), "sim-creator-b")
        self.assertEqual(entry["stage"], "blocked")
        self.assertNotIn("可进入询价", entry["next_step"])
        text = cli_output("rank", "--config", B_CONFIG, "--at", FIXED_AT)[1]
        self.assertIn("已停止（授权禁止）：停止：", text)
        self.assertIn("待核实（授权未明）：核实：", text)
        self.assertIn("不做 Demo、不询价", text)

    def test_tentative_commitment_is_not_creator_confirmed(self):
        data = mutate(BASE, lambda d: candidate(d, 1)["commitment"].update(
            spec_confirmed=True, purchase_intent_confirmed=True, basis="tentative",
        ))
        entry = self.entry_of(self.rank_data(data), "sim-creator-b")
        self.assertEqual(entry["stage"], "demo")
        self.assertIn("不能视为博主已确认", entry["next_step"])
        self.assertNotIn("可进入询价", entry["next_step"])
        self.assertEqual(entry["coarse"]["scores"]["demand_intensity"], 0.5)  # 意愿未确认，只得信号 0.5
        # reported / historical 的沟通记录才算已确认
        for basis, label in (("reported", "实报"), ("historical", "历史")):
            data = mutate(BASE, lambda d, b=basis: candidate(d, 1)["commitment"].update(
                spec_confirmed=True, purchase_intent_confirmed=True, basis=b,
            ))
            entry = self.entry_of(self.rank_data(data), "sim-creator-b")
            self.assertEqual(entry["stage"], "inquiry")
            self.assertEqual(entry["coarse"]["scores"]["demand_intensity"], 1.0)
            self.assertIn(f"沟通记录口径：{label}", " ".join(entry["coarse"]["reasons"]["demand_intensity"]))
        text = cli_output("rank", "--config", B_CONFIG, "--at", FIXED_AT,
                          "--inputs", self._dump(data))[1]
        self.assertIn("可进入询价：博主已明确规格与采购意愿", text)

    def test_future_signals_are_not_counted_and_boundary_is_recorded(self):
        future = {"type": "purchase_request", "count": 40, "evidence_ref": "sim-sig-future",
                  "observed_at": "2026-12-20T10:00:00Z", "basis": "tentative", "source": "模拟：未来信号"}
        data = mutate(BASE, lambda d: candidate(d)["demand"]["audience_signals"].append(future))
        entry = self.entry_of(self.rank_data(data), "sim-creator-a")
        self.assertEqual(entry["signal_count"], 17)  # 12 + 5，未来的 40 条不计入
        self.assertEqual(entry["coarse"]["scores"]["demand_intensity"], 0.5)
        self.assertEqual(entry["signals_not_counted"], [
            {"evidence_ref": "sim-sig-future", "observed_at": "2026-12-20T10:00:00Z",
             "reason": "观察时点晚于评估时点，未计入"}
        ])
        result = self.rank_data(data)
        self.assertIn("不晚于评估时点", result["signal_time_boundary"])
        self.assertEqual(result["evaluated_at"], FIXED_AT)
        self.assertIn("晚于评估时点，未计入", " ".join(entry["coarse"]["reasons"]["demand_intensity"]))
        # 同一输入在更晚的评估时点：未来信号变为已观察到
        code, out, err = cli_output("rank", "--config", B_CONFIG, "--at", "2026-12-21T00:00:00Z",
                                    "--json", "--inputs", self._dump(data))
        self.assertEqual(code, 0, msg=err)
        late = self.entry_of(json.loads(out), "sim-creator-a")
        self.assertEqual(late["signal_count"], 57)
        self.assertEqual(late["signals_not_counted"], [])
        text = cli_output("rank", "--config", B_CONFIG, "--at", FIXED_AT,
                          "--inputs", self._dump(data))[1]
        self.assertIn("[未计入] 信号 sim-sig-future", text)
        self.assertIn("信号时间边界", text)

    def test_signal_time_boundary_day_precision_and_invalid_times(self):
        # 日精度按当天 23:59:59Z：评估时点 12-11 12:00 时，12-11 的信号尚未“已观察到”
        def with_day(day):
            return lambda d: candidate(d)["demand"]["audience_signals"][0].update(observed_at=day)
        self.assertEqual(self.entry_of(self.rank_data(mutate(BASE, with_day("2026-12-11"))), "sim-creator-a")["signal_count"], 5)
        self.assertEqual(self.entry_of(self.rank_data(mutate(BASE, with_day("2026-12-10"))), "sim-creator-a")["signal_count"], 17)
        # 恰好等于评估时点：计入
        self.assertEqual(self.entry_of(self.rank_data(mutate(BASE, with_day("2026-12-11T12:00:00Z"))), "sim-creator-a")["signal_count"], 17)
        # 非法时间：输入错误 exit 2
        for bad in ("2026-13-45", "yesterday", "2026-11-25T10:00:00", "", "20261125", 1764000000, None):
            with self.subTest(bad=bad):
                code, out, err = self.rank_with("--inputs", self._dump(mutate(BASE, with_day(bad))))
                self.assert_refused(code, err, "observed_at")
        code, out, err = self.rank_with("--inputs", self._dump(mutate(
            BASE, lambda d: candidate(d)["demand"]["audience_signals"][0].pop("observed_at"))))
        self.assert_refused(code, err, "observed_at")
        # --at 本身非法
        code, out, err = cli_output("rank", "--config", B_CONFIG, "--at", "2026-12-11", "--json")
        self.assert_refused(code, err)

    def test_restock_covers_tax_fulfillment_and_labor_or_pends(self):
        base = self.entry_of(self.rank_json(RESTOCK), "sim-creator-a")["model"]
        rest = base["restock"]
        # 正数税费 5%：税 = 0.05 × 19200 = 960，净收益 9480 − 960 = 8520
        data = mutate(RESTOCK, lambda d: candidate(d)["restock"].update(tax_rate=0.05))
        taxed = self.entry_of(self.rank_data(data), "sim-creator-a")["model"]
        self.assertEqual(taxed["restock"]["tax"], 960.0)
        self.assertEqual(taxed["restock"]["total_cost"], 10680.0)
        self.assertEqual(taxed["restock"]["net"], 8520.0)
        self.assertAlmostEqual(taxed["restock"]["roi"], 8520 / 10680)
        self.assertEqual(taxed["with_restock"]["scenario_mid"]["net"], 2750.0 + 8520.0)
        self.assertEqual(taxed["with_restock"]["scenario_mid"]["peak_cash"], 4750.0 + 10680.0)
        # 跟单人工 8→40 小时：+32×15 = 480
        data = mutate(RESTOCK, lambda d: candidate(d)["restock"].update(ops_labor_hours=40))
        labored = self.entry_of(self.rank_data(data), "sim-creator-a")["model"]
        self.assertEqual(labored["restock"]["labor_cost"], 600.0)
        self.assertEqual(labored["restock"]["net"], 9480.0 - 480.0)
        # 履约上涨同样进入补货成本
        data = mutate(RESTOCK, lambda d: candidate(d)["restock"].update(fulfillment_per_unit=5.5))
        self.assertEqual(self.entry_of(self.rank_data(data), "sim-creator-a")["model"]["restock"]["net"], 9480.0 - 1600.0)
        # 补货数字变化不改变首批与排序
        for model in (taxed, labored):
            for key in ("scenario_low", "scenario_mid", "scenario_high"):
                self.assertEqual(model[key], base[key])
        # 缺税费或跟单人工：补货待补，首批不受影响
        for key in ("tax_rate", "ops_labor_hours", "labor_hourly_rate", "fulfillment_per_unit"):
            with self.subTest(key=key):
                data = mutate(RESTOCK, lambda d, k=key: candidate(d)["restock"].update({k: None}))
                entry = self.entry_of(self.rank_data(data), "sim-creator-a")
                self.assertEqual(entry["model"]["restock"]["status"], "pending_inputs")
                self.assertEqual(entry["model"]["restock"]["missing"], [key])
                self.assertTrue(entry["executable"])
                self.assertEqual(entry["model"]["scenario_mid"]["net"], 2750.0)
                self.assertNotIn("with_restock", entry["model"])
        # 补货假设与出处独立于首批：键级出处保留在输出里
        self.assertEqual(rest["item_source"], {"ops_labor_hours": "模拟：补货跟单估工 8 小时"})
        self.assertIn("不含设计、打样", rest["cost_scope"])


    # ---- 审查轮次 2：来源表示与需求证据 ----

    def test_operator_file_config_has_no_tender_source_or_database(self):
        config = load(B_CONFIG)
        self.assertEqual(config.connector, "operator")
        self.assertEqual(config.operator_file, "fixtures/m2/simulated-creator-base.json")
        self.assertIsNone(config.replay_file)
        self.assertIsNone(config.api)
        self.assertIsNone(config.database)
        self.assertIsNone(config.screening)
        raw = json.loads(Path(B_CONFIG).read_text(encoding="utf-8"))
        self.assertEqual(set(raw), {"version", "source", "ranking"})
        self.assertEqual(set(raw["source"]), {"connector", "operator_file"})
        # A 配置完全不变：回放来源 + 数据库
        a = load(A_CONFIG)
        self.assertIsNotNone(a.replay_file)
        self.assertEqual(a.database, "data/fts-real.sqlite")
        self.assertIsNone(a.operator_file)

    def test_pool_commands_refuse_operator_file_config_with_clear_message(self):
        for argv in (
            ["run"], ["list"], ["show", "ocds-any"], ["screen"], ["tasks"], ["decisions"],
            ["run", "--input", "fixtures/m2/simulated-creator-base.json"],
        ):
            with self.subTest(command=argv[0]):
                code, out, err = cli_output(*argv, "--config", B_CONFIG)
                self.assert_refused(code, err, "operator_file", argv[0], "不适用于它")
        # rank 不需要 --db；传了明确拒绝
        code, out, err = self.rank_with(db="/nonexistent/x.sqlite")
        self.assert_refused(code, err, "--db", "不适用")

    def test_config_source_must_match_ranking_model(self):
        raw = json.loads(Path(B_CONFIG).read_text(encoding="utf-8"))

        def write(mutate):
            data = json.loads(json.dumps(raw))
            mutate(data)
            path = self.tmp / "cfg.json"
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return str(path)

        cases = (
            (lambda d: d.update(database="data/unused.sqlite"), "database"),
            (lambda d: d["source"].update(replay_file="fixtures/fts-2026-11-30.json"), "replay_file"),
            (lambda d: d["source"].pop("operator_file"), "operator_file"),
            (lambda d: d["source"].update(connector="find_tender"), "connector"),  # 来源与模型不符
            (lambda d: d["ranking"].update(model_id="procurement_batch@1.0.0"), "procurement_batch"),
            (lambda d: d.update(screening={"rules": [{"id": "tender_deadline", "version": "1.0.0"}]}), "screening"),
        )
        for index, (mutate, fragment) in enumerate(cases):
            with self.subTest(case=index):
                code, out, err = self.rank_with(config=write(mutate))
                self.assert_refused(code, err, fragment)
        # A 配置缺少 database 仍是错误
        a = json.loads(Path(A_CONFIG).read_text(encoding="utf-8"))
        del a["database"]
        path = self.tmp / "a-nodb.json"
        path.write_text(json.dumps(a), encoding="utf-8")
        code, out, err = cli_output("rank", "--config", str(path), "--at", FIXED_AT, "--json")
        self.assert_refused(code, err, "database")

    def test_no_signal_and_no_creator_confirmation_is_not_estimated(self):
        result = self.rank_json(BASE)
        entry = self.entry_of(result, "sim-creator-no-signal-f")
        self.assertTrue(entry["no_demand_evidence"])
        self.assertEqual(entry["signal_count"], 0)
        self.assertEqual(entry["gate"]["status"], "pass")
        self.assertTrue(entry["coarse_pass"])  # 仅靠身份与供给适配确实过了粗排线
        self.assertGreater(entry["coarse"]["weighted"], 0.5)
        self.assertEqual(entry["coarse"]["scores"]["demand_intensity"], 0.0)
        self.assertIsNone(entry["model"])
        self.assertFalse(entry["executable"])
        self.assertEqual(entry["stage"], "no_demand")
        self.assertIn("补信号", entry["next_step"])
        self.assertNotIn("生成展示方案", entry["next_step"])
        # 排在可估算与待补候选之后，与被拦下的候选同组
        order = [e["candidate_id"] for e in result["entries"]]
        self.assertGreater(order.index("sim-creator-no-signal-f"), order.index("sim-creator-missing-cost-e"))
        self.assertNotIn("sim-creator-no-signal-f", [e["candidate_id"] for e in result["entries"] if e["executable"]])
        text = cli_output("rank", "--config", B_CONFIG, "--at", FIXED_AT)[1]
        self.assertIn("缺需求证据（待补信号）：补信号：", text)
        self.assertIn("模型　不估算：没有需求证据", text)
        self.assertNotIn("sim-creator-no-signal-f", text.split("未进入推荐")[0])
        # 仅未来信号同样算没有需求证据
        data = mutate(BASE, lambda d: candidate(d)["demand"].update(audience_signals=[
            {"type": "purchase_request", "count": 40, "evidence_ref": "sim-sig-future",
             "observed_at": "2026-12-20T10:00:00Z", "basis": "tentative", "source": "模拟"},
        ]))
        self.assertTrue(self.entry_of(self.rank_data(data), "sim-creator-a")["no_demand_evidence"])
        # 两项 commitment=true 但暂定：仍不算需求证据
        data = mutate(BASE, lambda d: candidate(d)["demand"].update(audience_signals=[]))
        data = mutate(BASE, lambda d: (candidate(d)["demand"].update(audience_signals=[]),
                                       candidate(d)["commitment"].update(spec_confirmed=True, purchase_intent_confirmed=True)))
        entry = self.entry_of(self.rank_data(data), "sim-creator-a")
        self.assertTrue(entry["no_demand_evidence"])
        self.assertIsNone(entry["model"])

    def test_non_tentative_creator_confirmation_with_zero_signals_goes_to_inquiry(self):
        data = mutate(BASE, lambda d: candidate(d, 1)["demand"].update(audience_signals=[]))
        entry = self.entry_of(self.rank_data(data), "sim-creator-b")
        self.assertFalse(entry["no_demand_evidence"])
        self.assertEqual(entry["signal_count"], 0)
        self.assertEqual(entry["stage"], "inquiry")
        self.assertIn("可进入询价", entry["next_step"])
        self.assertEqual(entry["model"]["status"], "modelled")
        self.assertEqual(entry["model"]["scenario_mid"]["net"], 2650.0)
        self.assertTrue(entry["executable"])
        self.assertEqual(entry["coarse"]["scores"]["demand_intensity"], 0.5)  # 只得博主确认的 0.5


if __name__ == "__main__":
    unittest.main()
