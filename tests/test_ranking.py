"""M2.2 跨境小批量采购排序回归与验收测试。

真实样本与模拟样例严格区分：
- 真实快照：fixtures/fts-2026-11-30.json（硬规则门禁、付款方证据、公告预算背景）
- 模拟输入：fixtures/m2/simulated-procurement-*.json（标明 simulated 的运营假设）
"""

import contextlib
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from pigsy_scout import cli, ranking
from pigsy_scout.config import ConfigError, load

ROOT = Path(__file__).resolve().parent.parent
RANK_CONFIG = str(ROOT / "configs/rank-procurement.json")
BASE_INPUTS = str(ROOT / "fixtures/m2/simulated-procurement-base.json")
FREIGHT_UP_INPUTS = str(ROOT / "fixtures/m2/simulated-procurement-freight-up.json")
MOQ_UP_INPUTS = str(ROOT / "fixtures/m2/simulated-procurement-moq-up.json")

SNAPSHOT_OBSERVED_AT = "2026-11-30T03:00:00Z"
FIXED_AT = "2026-12-11T12:00:00Z"


def cli_output(*argv):
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = cli.main(list(argv))
    return code, stdout.getvalue(), stderr.getvalue()


class RankingAcceptance(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._dir.name)
        self.db = self.tmp / "rank.sqlite"
        code, out, err = cli_output(
            "run", "--config", RANK_CONFIG, "--db", str(self.db),
            "--observed-at", SNAPSHOT_OBSERVED_AT,
        )
        assert code == 0, err

    def tearDown(self):
        self._dir.cleanup()

    def rank_json(self, *extra) -> dict:
        code, out, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--json", *extra,
        )
        self.assertEqual(code, 0, msg=f"stderr={err}")
        return json.loads(out)

    def write_inputs(self, name: str, mutate) -> str:
        data = json.loads(Path(BASE_INPUTS).read_text(encoding="utf-8"))
        mutate(data)
        path = self.tmp / f"{name}.json"
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(path)

    def rank_with(self, inputs_path=None, config=RANK_CONFIG, text: str | None = None):
        """经正常 CLI 入口执行 rank；inputs_path 与 text 二选一（text 为原始文件内容）。"""

        if text is not None:
            inputs_path = str(self.tmp / "raw-inputs.json")
            Path(inputs_path).write_text(text, encoding="utf-8")
        argv = ["rank", "--config", config, "--db", str(self.db), "--at", FIXED_AT, "--json"]
        if inputs_path:
            argv += ["--inputs", inputs_path]
        return cli_output(*argv)

    def assert_refused(self, code: int, err: str, *fragments: str) -> None:
        """非法输入必须是 exit 2 的结构化错误，且不得带 traceback。"""

        self.assertEqual(code, 2, msg=f"stderr={err}")
        self.assertNotIn("Traceback", err)
        for fragment in fragments:
            self.assertIn(fragment, err)

    def entry_of(self, result: dict, candidate_id: str) -> dict:
        return next(e for e in result["entries"] if e["candidate_id"] == candidate_id)

    # ---- 贯通：门禁、粗排、模型、排序 ----

    def test_e2e_gate_coarse_model_and_order(self):
        result = self.rank_json()
        by_id = {e["candidate_id"]: e for e in result["entries"]}

        # 硬规则门禁：正确来源/流程/轮次/标段，评估时点重算
        self.assertEqual(by_id["sim-road-marking-a"]["gate"]["status"], "pass")
        self.assertEqual(by_id["sim-road-marking-a"]["gate"]["reason_code"], "before_deadline")
        self.assertEqual(by_id["sim-development-partner-b"]["gate"]["status"], "pass")
        # 过期与待核实不可混入推荐
        self.assertEqual(by_id["sim-expired-high-margin-d"]["gate"]["status"], "reject")
        self.assertFalse(by_id["sim-expired-high-margin-d"]["executable"])
        self.assertEqual(by_id["sim-verify-scope-e"]["gate"]["status"], "verify")
        self.assertFalse(by_id["sim-verify-scope-e"]["executable"])

        # 粗排四维分数与理由存在
        coarse = by_id["sim-road-marking-a"]["coarse"]
        self.assertEqual(
            set(coarse["scores"]),
            {"demand_intensity", "payer_identifiability", "supply_fit", "verify_cost"},
        )
        self.assertTrue(all(coarse["reasons"][d] for d in coarse["reasons"]))
        # 付款方可识别性来自真实入池证据
        self.assertEqual(coarse["scores"]["payer_identifiability"], 1.0)

        # 模型：缺运费的候选只给待补项；不可执行者不进推荐组
        model_c = by_id["sim-missing-freight-c"]["model"]
        self.assertEqual(model_c["status"], "pending_inputs")
        self.assertEqual(model_c["missing"], ["freight_per_unit"])
        self.assertIsNone(by_id["sim-missing-freight-c"]["model"].get("scenario_mid"))
        self.assertFalse(by_id["sim-missing-freight-c"]["executable"])

        # 有模型的候选：按 ROI 中位降序，且优先于无模型候选
        recommended = [e for e in result["entries"] if e["executable"]]
        modelled = [e for e in recommended if e["model"]["status"] == "modelled"]
        rois = [e["model"]["scenario_mid"]["roi"] for e in modelled]
        self.assertEqual(rois, sorted(rois, reverse=True))
        self.assertEqual(
            [e["candidate_id"] for e in modelled],
            ["sim-road-marking-a", "sim-development-partner-b"],
        )

        # 可信度：全部关键输入为暂定 → low；口径与出处存在
        self.assertEqual(modelled[0]["model"]["confidence"], "low")
        self.assertEqual(modelled[0]["model"]["basis_label"], "暂定")
        self.assertTrue(modelled[0]["model"]["source"])

        # 未售余量不计收入：基线两条无余量
        for entry in modelled:
            self.assertEqual(entry["model"]["quantity"]["leftover_not_counted"], 0)

    def test_announcement_budget_never_used_as_revenue(self):
        """公告预算（07c5d0 为 5000 万 GBP）不得充当收入：模型收入只来自模拟售价。"""

        result = self.rank_json()
        entry = next(
            e for e in result["entries"] if e["candidate_id"] == "sim-road-marking-a"
        )
        model = entry["model"]
        qty = model["quantity"]
        expected_revenue = qty["sellable"] * model["scenario_mid"]["sell_price_per_unit"]
        self.assertAlmostEqual(model["scenario_mid"]["revenue"], expected_revenue)
        self.assertLess(model["scenario_mid"]["revenue"], 50000)  # 远小于公告预算

    def test_rank_is_read_only_and_does_not_touch_screening_tables(self):
        self.rank_json()
        conn = sqlite3.connect(self.db)
        try:
            names = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        finally:
            conn.close()
        self.assertNotIn("rule_decisions", names)
        self.assertNotIn("verification_tasks", names)

    # ---- 稳定性与可复算 ----

    def test_same_input_rerun_is_byte_identical(self):
        argv = (
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--json",
        )
        code1, out1, _ = cli_output(*argv)
        code2, out2, _ = cli_output(*argv)
        self.assertEqual(code1, code2, 0)
        self.assertEqual(out1, out2)

    def test_output_traces_to_config_inputs_and_evidence(self):
        result = self.rank_json()
        self.assertEqual(result["config_version"], "m2.2-rank-1")
        self.assertEqual(result["model_id"], "procurement_batch@1.0.0")
        self.assertEqual(result["rule_version"], "1.0.0")
        self.assertEqual(result["evaluated_at"], FIXED_AT)
        self.assertEqual(result["weights"]["demand_intensity"], 0.35)
        self.assertEqual(len(result["inputs_sha256"]), 64)
        for entry in result["entries"]:
            if entry["gate"]["status"] == "pass":
                self.assertTrue(entry["gate"]["evidence_refs"])
                ref = entry["gate"]["evidence_refs"][0]
                self.assertIn("release_id", ref)
                self.assertIn("observed_at", ref)

    # ---- 敏感性对照 ----

    def test_freight_increase_changes_numbers_and_flips_order(self):
        base = self.rank_json("--inputs", BASE_INPUTS)
        up = self.rank_json("--inputs", FREIGHT_UP_INPUTS)
        base_by = {e["candidate_id"]: e for e in base["entries"]}
        up_by = {e["candidate_id"]: e for e in up["entries"]}
        a_base = base_by["sim-road-marking-a"]["model"]["scenario_mid"]
        a_up = up_by["sim-road-marking-a"]["model"]["scenario_mid"]
        self.assertEqual(a_base["freight_per_unit"], 4.0)
        self.assertEqual(a_up["freight_per_unit"], 8.0)
        self.assertLess(a_up["net"], a_base["net"])
        # 基线 A 排第一；运费上涨后 A 跌到 B 之后
        base_order = [
            e["candidate_id"] for e in base["entries"] if e["executable"]
        ][:2]
        up_order = [e["candidate_id"] for e in up["entries"] if e["executable"]][:2]
        self.assertEqual(base_order[0], "sim-road-marking-a")
        self.assertEqual(up_order[0], "sim-development-partner-b")
        self.assertEqual(up_order[1], "sim-road-marking-a")

    def test_moq_increase_creates_leftover_and_negative_net(self):
        base = self.rank_json("--inputs", BASE_INPUTS)
        moq = self.rank_json("--inputs", MOQ_UP_INPUTS)
        base_a = next(
            e for e in base["entries"] if e["candidate_id"] == "sim-road-marking-a"
        )["model"]
        moq_a = next(
            e for e in moq["entries"] if e["candidate_id"] == "sim-road-marking-a"
        )["model"]
        self.assertEqual(base_a["quantity"]["leftover_not_counted"], 0)
        self.assertEqual(moq_a["quantity"]["supplier_moq"], 260)
        self.assertEqual(moq_a["quantity"]["purchase_quantity"], 260)  # 缺省 max(B, M)
        self.assertEqual(moq_a["quantity"]["sellable"], 200)
        self.assertEqual(moq_a["quantity"]["leftover_not_counted"], 60)
        self.assertIn("不计收入", moq_a["quantity"]["note"])
        self.assertLess(moq_a["scenario_mid"]["net"], base_a["scenario_mid"]["net"])
        self.assertLess(moq_a["scenario_mid"]["roi"], base_a["scenario_mid"]["roi"])

    # ---- 权重可配 ----

    def test_weight_change_is_visible_in_coarse_scores(self):
        cfg = json.loads(Path(RANK_CONFIG).read_text(encoding="utf-8"))
        cfg["ranking"]["weights"] = {
            "demand_intensity": 1.0,
            "payer_identifiability": 1.0,
            "supply_fit": 0.1,
            "verify_cost": 0.1,
        }
        path = self.tmp / "weights.json"
        path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        code, out, err = cli_output(
            "rank", "--config", str(path), "--db", str(self.db),
            "--at", FIXED_AT, "--json",
        )
        self.assertEqual(code, 0, msg=err)
        result = json.loads(out)
        base_result = self.rank_json()
        self.assertEqual(result["weights"]["verify_cost"], 0.1)
        entry = next(
            e for e in result["entries"] if e["candidate_id"] == "sim-road-marking-a"
        )
        base_entry = next(
            e for e in base_result["entries"] if e["candidate_id"] == "sim-road-marking-a"
        )
        self.assertNotEqual(entry["coarse"]["weighted"], base_entry["coarse"]["weighted"])

    # ---- 输入校验 ----

    def test_non_simulated_inputs_are_refused(self):
        path = self.write_inputs(
            "not-simulated",
            lambda d: d.update({"data_class": "real"}),
        )
        code, out, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--inputs", path,
        )
        self.assertEqual(code, 2)
        self.assertIn("simulated", err)

    def test_currency_mismatch_is_refused(self):
        def mutate(d):
            d["candidates"][0]["procurement"]["currency"] = "EUR"
        path = self.write_inputs("bad-currency", mutate)
        code, _, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--inputs", path,
        )
        self.assertEqual(code, 2)
        self.assertIn("币种", err)

    def test_duplicate_candidate_id_is_refused(self):
        def mutate(d):
            d["candidates"].append(dict(d["candidates"][0]))
        path = self.write_inputs("dup", mutate)
        code, _, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--inputs", path,
        )
        self.assertEqual(code, 2)
        self.assertIn("重复", err)

    def test_missing_basis_or_source_is_refused(self):
        def mutate(d):
            del d["candidates"][0]["demand"]["basis"]
        path = self.write_inputs("no-basis", mutate)
        code, _, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--inputs", path,
        )
        self.assertEqual(code, 2)
        self.assertIn("basis", err)

    def test_scope_mismatch_candidate_is_excluded(self):
        def mutate(d):
            d["candidates"] = [d["candidates"][2]]
            d["candidates"][0]["round_id"] = "WRONG-ROUND"
        path = self.write_inputs("wrong-round", mutate)
        code, out, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--json", "--inputs", path,
        )
        self.assertEqual(code, 0, msg=err)
        result = json.loads(out)
        self.assertFalse(result["entries"][0]["executable"])
        self.assertEqual(result["entries"][0]["gate"]["status"], "scope_mismatch")

    def test_negative_mid_net_stays_ranked_with_loss_warning(self):
        """净收益中位 < 0 的候选仍按同口径 ROI 排序，人读输出带明确亏损提示。"""

        moq = self.rank_json("--inputs", MOQ_UP_INPUTS)
        entry = next(
            e for e in moq["entries"] if e["candidate_id"] == "sim-road-marking-a"
        )
        # 中位净收益为负：仍是可估算候选（executive=按 ROI 排序），无硬性利润门槛
        self.assertLess(entry["model"]["scenario_mid"]["net"], 0)
        self.assertTrue(entry["executable"])
        order = [e["candidate_id"] for e in moq["entries"] if e["executable"]]
        self.assertEqual(order, ["sim-development-partner-b", "sim-road-marking-a"])
        # 人读输出：分组标题为中性"可估算候选（按 ROI 排序）"，且含亏损提示
        code, text, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--inputs", MOQ_UP_INPUTS,
        )
        self.assertEqual(code, 0, msg=err)
        self.assertIn("可估算候选（按 ROI 排序", text)
        self.assertNotIn("可执行整批获利推荐", text)
        self.assertIn("亏损提示", text)
        self.assertIn("USD -858.00", text)
        # 无亏损场景不出现提示
        _, base_text, _ = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT,
        )
        self.assertNotIn("亏损提示", base_text)

    def test_ocid_filter(self):
        result = self.rank_json("--ocid", "ocds-h6vhtk-07c5d0")
        self.assertEqual(len(result["entries"]), 1)
        self.assertEqual(result["entries"][0]["candidate_id"], "sim-road-marking-a")

    def test_missing_deadline_rule_in_config_is_refused(self):
        cfg = json.loads(Path(RANK_CONFIG).read_text(encoding="utf-8"))
        del cfg["screening"]
        path = self.tmp / "no-screening.json"
        path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        code, _, err = cli_output(
            "rank", "--config", str(path), "--db", str(self.db), "--at", FIXED_AT,
        )
        self.assertEqual(code, 2)
        self.assertIn("tender_deadline", err)

    def test_unknown_ocid_in_inputs_is_excluded_not_fatal(self):
        def mutate(d):
            d["candidates"][0]["ocid"] = "ocds-h6vhtk-000000"
        path = self.write_inputs("unknown-ocid", mutate)
        code, out, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--json", "--inputs", path,
        )
        self.assertEqual(code, 0, msg=err)
        result = json.loads(out)
        entry = next(
            e for e in result["entries"] if e["candidate_id"] == "sim-road-marking-a"
        )
        self.assertEqual(entry["gate"]["status"], "unknown_ocid")
        self.assertFalse(entry["executable"])

    # ---- 纯函数模型数学 ----

    def test_batch_model_math_ranges_and_roi_denominator(self):
        candidate = {
            "candidate_id": "x",
            "ocid": "o",
            "round_id": "r",
            "lot_id": "*",
            "demand": {"buyer_quantity": 100, "explicit_request": True},
            "supply_fit": {"category": "strong"},
            "verify_cost": {"estimated_hours": 2},
            "procurement": {
                "supplier_moq": 60,
                "purchase_quantity": 120,
                "sell_price_per_unit": 10.0,
                "sell_price_low": 9.0,
                "sell_price_high": 12.0,
                "unit_purchase_cost": 5.0,
                "packaging_per_unit": 1.0,
                "freight_per_unit": 2.0,
                "freight_low": 1.0,
                "freight_high": 3.0,
                "tax_rate": 0.10,
                "sampling_cost": 100.0,
                "ops_labor_hours": 10,
                "labor_hourly_rate": 5.0,
                "other_fixed_cost": 50.0,
                "basis": "historical",
                "source": "测试",
            },
        }
        model = ranking.batch_model(candidate, "USD")
        # 可售 = min(100, 120) = 100；余量 20 不计收入
        self.assertEqual(model["quantity"]["sellable"], 100)
        self.assertEqual(model["quantity"]["leftover_not_counted"], 20)
        mid = model["scenario_mid"]
        # 收入 100×10=1000；成本 = 采购 120×5 + 运费 120×2 + 包装 100×1 + 税 0.1×1000
        #        + 打样 100 + 人工 10×5 + 其他 50 = 1240（峰值现金同值）
        self.assertAlmostEqual(mid["revenue"], 1000.0)
        self.assertAlmostEqual(mid["total_cost"], 1240.0)
        self.assertAlmostEqual(mid["net"], -240.0)
        self.assertAlmostEqual(mid["roi"], -240.0 / 1240.0)
        # 低 = 价低 + 运费高；高 = 价高 + 运费低
        self.assertAlmostEqual(model["scenario_low"]["net"], 900.0 - 1350.0)
        self.assertAlmostEqual(model["scenario_high"]["net"], 1200.0 - 1140.0)
        self.assertEqual(
            model["roi_denominator"].startswith("峰值现金占用"), True
        )
        # 关键输入 0 个暂定 → 可信度高
        self.assertEqual(model["confidence"], "high")

    def test_batch_model_procurement_null_is_pending(self):
        candidate = {
            "candidate_id": "x",
            "ocid": "o",
            "round_id": "r",
            "lot_id": "*",
            "demand": {"buyer_quantity": 10, "explicit_request": True},
            "supply_fit": {"category": "strong"},
            "verify_cost": {"estimated_hours": 2},
            "procurement": None,
        }
        model = ranking.batch_model(candidate, "USD")
        self.assertEqual(model["status"], "pending_inputs")
        expected = [k for k in ranking.REQUIRED_KEYS if k != "buyer_quantity"]
        self.assertEqual(model["missing"], expected)

    def test_unknown_moq_is_pending_not_treated_as_satisfied(self):
        candidate = {
            "candidate_id": "x",
            "ocid": "o",
            "round_id": "r",
            "lot_id": "*",
            "demand": {"buyer_quantity": 100, "explicit_request": True},
            "supply_fit": {"category": "strong"},
            "verify_cost": {"estimated_hours": 2},
            "procurement": {
                "supplier_moq": None,
                "sell_price_per_unit": 10.0,
                "unit_purchase_cost": 5.0,
                "freight_per_unit": 1.0,
                "packaging_per_unit": 1.0,
                "tax_rate": 0.0,
                "sampling_cost": 0.0,
                "ops_labor_hours": 1,
                "labor_hourly_rate": 1.0,
                "basis": "tentative",
                "source": "测试",
            },
        }
        model = ranking.batch_model(candidate, "USD")
        self.assertEqual(model["status"], "pending_inputs")
        self.assertEqual(model["missing"], ["supplier_moq"])
        self.assertIn("MOQ 未知不得视为已满足", model["note"])

    def test_purchase_below_moq_or_buyer_quantity_is_infeasible(self):
        base = {
            "candidate_id": "x",
            "ocid": "o",
            "round_id": "r",
            "lot_id": "*",
            "demand": {"buyer_quantity": 100, "explicit_request": True},
            "supply_fit": {"category": "strong"},
            "verify_cost": {"estimated_hours": 2},
            "procurement": {
                "supplier_moq": 150,
                "purchase_quantity": 120,
                "sell_price_per_unit": 10.0,
                "unit_purchase_cost": 5.0,
                "freight_per_unit": 1.0,
                "packaging_per_unit": 1.0,
                "tax_rate": 0.0,
                "sampling_cost": 0.0,
                "ops_labor_hours": 1,
                "labor_hourly_rate": 1.0,
                "basis": "tentative",
                "source": "测试",
            },
        }
        model = ranking.batch_model(base, "USD")
        self.assertEqual(model["status"], "infeasible")
        self.assertIn("MOQ", model["reason"])
        below_buyer = dict(base)
        below_buyer["procurement"] = dict(base["procurement"], supplier_moq=50, purchase_quantity=80)
        model = ranking.batch_model(below_buyer, "USD")
        self.assertEqual(model["status"], "infeasible")
        self.assertIn("不足以履约", model["reason"])

    def test_zero_denominator_roi_is_none_and_not_executable(self):
        candidate = {
            "candidate_id": "x",
            "ocid": "o",
            "round_id": "r",
            "lot_id": "*",
            "demand": {"buyer_quantity": 100, "explicit_request": True},
            "supply_fit": {"category": "strong"},
            "verify_cost": {"estimated_hours": 2},
            "procurement": {
                "supplier_moq": 100,
                "sell_price_per_unit": 10.0,
                "unit_purchase_cost": 0.0,
                "freight_per_unit": 0.0,
                "packaging_per_unit": 0.0,
                "tax_rate": 0.0,
                "sampling_cost": 0.0,
                "ops_labor_hours": 0,
                "labor_hourly_rate": 0.0,
                "basis": "tentative",
                "source": "测试",
            },
        }
        model = ranking.batch_model(candidate, "USD")
        self.assertEqual(model["status"], "modelled")
        self.assertIsNone(model["scenario_mid"]["roi"])
        self.assertFalse(model["peak_cash_positive"])

    def test_coarse_fail_is_not_modelled(self):
        def mutate(d):
            cand = d["candidates"][0]
            cand["supply_fit"]["category"] = "unmapped"
            cand["demand"]["buyer_quantity"] = None
            cand["demand"]["explicit_request"] = False
            cand["verify_cost"]["estimated_hours"] = 20
        path = self.write_inputs("coarse-fail", mutate)
        code, out, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--json", "--inputs", path,
        )
        self.assertEqual(code, 0, msg=err)
        result = json.loads(out)
        entry = next(
            e for e in result["entries"] if e["candidate_id"] == "sim-road-marking-a"
        )
        self.assertEqual(entry["gate"]["status"], "pass")
        self.assertFalse(entry["coarse_pass"])
        self.assertIsNone(entry["model"])
        self.assertFalse(entry["executable"])

    def test_operational_data_class_is_accepted_and_preserved(self):
        path = self.write_inputs(
            "operational", lambda d: d.update({"data_class": "operational"}),
        )
        code, out, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--json", "--inputs", path,
        )
        self.assertEqual(code, 0, msg=err)
        result = json.loads(out)
        self.assertEqual(result["data_class"], "operational")
        self.assertEqual(result["data_class_label"], "运营录入")
        code, text, _ = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--inputs", path,
        )
        self.assertEqual(code, 0)
        self.assertIn("运营录入", text)

    def test_item_basis_overrides_drive_confidence(self):
        candidate = {
            "candidate_id": "x",
            "ocid": "o",
            "round_id": "r",
            "lot_id": "*",
            "demand": {"buyer_quantity": 100, "explicit_request": True,
                       "basis": "reported", "source": "买家实报"},
            "supply_fit": {"category": "strong"},
            "verify_cost": {"estimated_hours": 2},
            "procurement": {
                "supplier_moq": 100,
                "sell_price_per_unit": 10.0,
                "unit_purchase_cost": 5.0,
                "freight_per_unit": 1.0,
                "packaging_per_unit": 1.0,
                "tax_rate": 0.0,
                "sampling_cost": 0.0,
                "ops_labor_hours": 1,
                "labor_hourly_rate": 1.0,
                "basis": "tentative",
                "source": "节级缺省出处",
                "item_basis": {
                    "sell_price_per_unit": "reported",
                    "unit_purchase_cost": "reported",
                    "supplier_moq": "reported",
                },
                "item_source": {"sell_price_per_unit": "供应商实报单价"},
            },
        }
        model = ranking.batch_model(candidate, "USD")
        # 10 个关键输入：buyer_quantity(demand reported)、supplier_moq、售价、采购成本为 reported，
        # 其余 6 项节级缺省 tentative → 6 项 → low
        self.assertEqual(model["confidence"], "low")
        detail = model["confidence_detail"]
        self.assertEqual(detail["tentative_count"], 6)
        self.assertEqual(len(detail["basis_by_key"]["reported"]), 4)
        self.assertIn("buyer_quantity", detail["basis_by_key"]["reported"])
        self.assertEqual(model["item_source"]["sell_price_per_unit"], "供应商实报单价")
        # 全部键级覆盖为 reported → 高
        candidate["procurement"]["item_basis"] = {
            k: "reported" for k in ranking.REQUIRED_KEYS if k != "buyer_quantity"
        }
        self.assertEqual(ranking.batch_model(candidate, "USD")["confidence"], "high")

    def test_non_finite_numbers_are_refused(self):
        raw = Path(BASE_INPUTS).read_text(encoding="utf-8").replace(
            '"sell_price_per_unit": 45.0', '"sell_price_per_unit": NaN', 1
        )
        path = self.tmp / "nan.json"
        path.write_text(raw, encoding="utf-8")
        code, _, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--inputs", str(path),
        )
        self.assertEqual(code, 2)
        self.assertIn("有限数", err)

    def test_reversed_range_is_refused(self):
        def mutate(d):
            d["candidates"][0]["procurement"]["sell_price_low"] = 60.0
        path = self.write_inputs("reversed", mutate)
        code, _, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--inputs", path,
        )
        self.assertEqual(code, 2)
        self.assertIn("区间反转", err)

    def test_invalid_tax_rate_is_refused(self):
        def mutate(d):
            d["candidates"][0]["procurement"]["tax_rate"] = 1.5
        path = self.write_inputs("bad-tax", mutate)
        code, _, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--inputs", path,
        )
        self.assertEqual(code, 2)
        self.assertIn("tax_rate", err)

    def test_unknown_item_basis_key_is_refused(self):
        def mutate(d):
            d["candidates"][0]["procurement"]["item_basis"] = {"not_a_key": "reported"}
        path = self.write_inputs("bad-item-basis", mutate)
        code, _, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", FIXED_AT, "--inputs", path,
        )
        self.assertEqual(code, 2)
        self.assertIn("未知键", err)

    def test_title_only_from_evidence_known_at_evaluation_time(self):
        """历史回放：评估时点之后才入池的公告标题不得泄漏。"""

        early = {
            "ocid": "ocds-h6vhtk-aaaaaa",
            "id": "sim-early-1",
            "date": "2026-11-20T00:00:00Z",
            "tag": ["tender"],
            "buyer": {"id": "GB-TEST-1", "name": "早期买家"},
            "tender": {
                "id": "SIM-ROUND-1",
                "title": "早期已知标的",
                "status": "active",
                "tenderPeriod": {"endDate": "2027-06-01T12:00:00Z"},
                "value": {"amount": 10000, "currency": "GBP"},
            },
        }
        future = {
            "ocid": "ocds-h6vhtk-aaaaaa",
            "id": "sim-future-1",
            "date": "2026-12-20T00:00:00Z",
            "tag": ["tenderUpdate"],
            "buyer": {"id": "GB-TEST-1", "name": "早期买家"},
            "tender": {
                "id": "SIM-ROUND-1",
                "title": "未来才入池的更正标题",
                "status": "active",
                "tenderPeriod": {"endDate": "2027-06-01T12:00:00Z"},
            },
        }
        pkg_path = self.tmp / "title-pkg.json"
        pkg_path.write_text(
            json.dumps({
                "uri": "urn:pigsy-scout:simulated:title-test",
                "version": "1.1",
                "publishedDate": "2026-12-20T00:00:00Z",
                "license": "https://oeml.example/license",
                "releases": [early],
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        code, _, err = cli_output(
            "run", "--config", RANK_CONFIG, "--db", str(self.db),
            "--input", str(pkg_path), "--observed-at", "2026-11-25T00:00:00Z",
        )
        self.assertEqual(code, 0, msg=err)
        pkg_path.write_text(
            json.dumps({
                "uri": "urn:pigsy-scout:simulated:title-test",
                "version": "1.1",
                "publishedDate": "2026-12-20T00:00:00Z",
                "license": "https://oeml.example/license",
                "releases": [future],
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        code, _, err = cli_output(
            "run", "--config", RANK_CONFIG, "--db", str(self.db),
            "--input", str(pkg_path), "--observed-at", "2026-12-20T00:00:00Z",
        )
        self.assertEqual(code, 0, msg=err)

        def mutate(d):
            d["candidates"] = [{
                "candidate_id": "sim-title",
                "ocid": "ocds-h6vhtk-aaaaaa",
                "round_id": "SIM-ROUND-1",
                "lot_id": "*",
                "demand": {"buyer_quantity": 10, "explicit_request": True,
                           "basis": "tentative", "source": "模拟"},
                "supply_fit": {"category": "strong", "basis": "tentative", "source": "模拟"},
                "verify_cost": {"estimated_hours": 2, "basis": "tentative", "source": "模拟"},
                "procurement": None,
            }]
        inputs_path = self.write_inputs("title-cand", mutate)
        code, out, err = cli_output(
            "rank", "--config", RANK_CONFIG, "--db", str(self.db),
            "--at", "2026-12-11T12:00:00Z", "--json", "--inputs", inputs_path,
        )
        self.assertEqual(code, 0, msg=err)
        entry = json.loads(out)["entries"][0]
        self.assertEqual(entry["title"], "早期已知标的")

    def test_confidence_buckets(self):
        def make(basis):
            return {
                "demand": {"buyer_quantity": 10, "explicit_request": True},
                "procurement": {
                    "supplier_moq": 10,
                    "sell_price_per_unit": 10.0,                    "unit_purchase_cost": 5.0,
                    "freight_per_unit": 1.0,
                    "packaging_per_unit": 1.0,
                    "tax_rate": 0.0,
                    "sampling_cost": 0.0,
                    "ops_labor_hours": 1,
                    "labor_hourly_rate": 1.0,
                    "basis": basis,
                    "source": "测试",
                },
            }
        self.assertEqual(ranking.batch_model(make("reported"), "USD")["confidence"], "high")
        self.assertEqual(ranking.batch_model(make("historical"), "USD")["confidence"], "high")
        self.assertEqual(ranking.batch_model(make("tentative"), "USD")["confidence"], "low")

    # ---- 输入边界：显式 null、缺字段、错型、溢出（均经正常 CLI 入口） ----

    def test_explicit_null_range_endpoints_fall_back_to_point_estimate(self):
        """sell_price_low/high、freight_low/high 显式 null → 回退点估计，区间端点退化为点估计。"""

        # base：low −248（低售价×高运费）/ mid 1062 / high 2172（高售价×低运费）
        expected = {
            "sell_price_low": (662.0, 1062.0, 2172.0),    # 下限售价回退 45
            "sell_price_high": (-248.0, 1062.0, 1262.0),  # 上限售价回退 45
            "freight_low": (-248.0, 1062.0, 1972.0),      # 低运费回退 4.0
            "freight_high": (152.0, 1062.0, 2172.0),      # 高运费回退 4.0
        }
        for key, (low, mid, high) in expected.items():
            with self.subTest(key=key):
                path = self.write_inputs(
                    f"null-{key}", lambda d, k=key: d["candidates"][0]["procurement"].__setitem__(k, None)
                )
                code, out, err = self.rank_with(path)
                self.assertEqual(code, 0, msg=f"stderr={err}")
                self.assertNotIn("Traceback", err)
                entry = self.entry_of(json.loads(out), "sim-road-marking-a")
                model = entry["model"]
                self.assertEqual(model["status"], "modelled")
                self.assertTrue(entry["executable"])
                self.assertEqual(model["scenario_low"]["net"], low)
                self.assertEqual(model["scenario_mid"]["net"], mid)
                self.assertEqual(model["scenario_high"]["net"], high)

    def test_explicit_null_other_fixed_cost_is_pending_but_zero_is_known(self):
        """other_fixed_cost 显式 null = 额外费用未知 → 待补；显式 0 = 已知为零。"""

        def mutate(d, value):
            d["candidates"][0]["procurement"]["other_fixed_cost"] = value

        path = self.write_inputs("other-null", lambda d: mutate(d, None))
        code, out, err = self.rank_with(path)
        self.assertEqual(code, 0, msg=err)
        entry = self.entry_of(json.loads(out), "sim-road-marking-a")
        self.assertEqual(entry["model"]["status"], "pending_inputs")
        self.assertEqual(entry["model"]["missing"], ["other_fixed_cost"])
        self.assertIsNone(entry["model"].get("scenario_mid"))
        self.assertFalse(entry["executable"])

        for value, net in ((0, 1062.0), (123.0, 939.0)):
            with self.subTest(value=value):
                path = self.write_inputs("other-value", lambda d, v=value: mutate(d, v))
                code, out, err = self.rank_with(path)
                self.assertEqual(code, 0, msg=err)
                entry = self.entry_of(json.loads(out), "sim-road-marking-a")
                self.assertEqual(entry["model"]["status"], "modelled")
                self.assertEqual(entry["model"]["scenario_mid"]["net"], net)

    def test_missing_explicit_request_is_refused(self):
        path = self.write_inputs("no-explicit", lambda d: d["candidates"][0]["demand"].pop("explicit_request"))
        code, _, err = self.rank_with(path)
        self.assert_refused(code, err, "demand 缺少字段：explicit_request")

    def test_estimated_hours_wrong_type_or_negative_is_refused(self):
        for value, fragment in ((("3"), "estimated_hours 应为数字或 null"), (-3, "不应为负数")):
            with self.subTest(value=value):
                path = self.write_inputs(
                    "bad-hours",
                    lambda d, v=value: d["candidates"][0]["verify_cost"].__setitem__("estimated_hours", v),
                )
                code, _, err = self.rank_with(path)
                self.assert_refused(code, err, fragment)
        # null 仍是合法的“未知”：核实成本按中性 0.5 计，不报错
        path = self.write_inputs(
            "null-hours", lambda d: d["candidates"][0]["verify_cost"].__setitem__("estimated_hours", None)
        )
        code, out, err = self.rank_with(path)
        self.assertEqual(code, 0, msg=err)
        entry = self.entry_of(json.loads(out), "sim-road-marking-a")
        self.assertEqual(entry["coarse"]["scores"]["verify_cost"], 0.5)

    def test_category_must_be_non_empty_string(self):
        for value in (["strong"], "", 3):
            with self.subTest(value=value):
                path = self.write_inputs(
                    "bad-category",
                    lambda d, v=value: d["candidates"][0]["supply_fit"].__setitem__("category", v),
                )
                code, _, err = self.rank_with(path)
                self.assert_refused(code, err, "supply_fit.category 应为非空字符串")

    def test_procurement_buyer_quantity_must_match_demand(self):
        """买家数量单一来源 demand.buyer_quantity；采购区重复给出且不一致 → 拒绝，不静默忽略。"""

        def both(d, procurement_qty, demand_qty=200):
            d["candidates"][0]["procurement"]["buyer_quantity"] = procurement_qty
            d["candidates"][0]["demand"]["buyer_quantity"] = demand_qty

        for procurement_qty, demand_qty in ((999, 200), (None, 200), (200, None), (200.0, None)):
            with self.subTest(procurement_qty=procurement_qty, demand_qty=demand_qty):
                path = self.write_inputs(
                    "dup-qty", lambda d, p=procurement_qty, b=demand_qty: both(d, p, b)
                )
                code, _, err = self.rank_with(path)
                self.assert_refused(code, err, "procurement.buyer_quantity", "不一致")
        # 一致时接受，且模型仍用 demand 的 200
        path = self.write_inputs("same-qty", lambda d: both(d, 200))
        code, out, err = self.rank_with(path)
        self.assertEqual(code, 0, msg=err)
        entry = self.entry_of(json.loads(out), "sim-road-marking-a")
        self.assertEqual(entry["model"]["quantity"]["buyer_quantity"], 200.0)
        self.assertEqual(entry["model"]["scenario_mid"]["net"], 1062.0)

    def test_config_weights_must_be_finite(self):
        cfg = json.loads(Path(RANK_CONFIG).read_text(encoding="utf-8"))
        cfg_text = json.dumps(cfg, indent=2)
        weight_line = re.compile(r'("demand_intensity"|"payer_identifiability"|"supply_fit"|"verify_cost"): [0-9.]+')
        cases = {
            "nan": ('"demand_intensity": NaN', [0.35]),
            "inf": ('"demand_intensity": Infinity', [0.35]),
            # 四维各自有限，但之和溢出为 inf
            "sum-overflow": (None, None),
        }
        for name, (replacement, remaining) in cases.items():
            with self.subTest(case=name):
                text = cfg_text
                if replacement is None:
                    text = weight_line.sub(r"\1: 1e308", text)
                else:
                    text = text.replace('"demand_intensity": 0.35', replacement)
                self.assertNotEqual(text, cfg_text)  # 确认替换真的发生
                cfg_path = self.tmp / f"weights-{name}.json"
                cfg_path.write_text(text, encoding="utf-8")
                code, out, err = self.rank_with(config=str(cfg_path))
                fragment = "四维之和不是有限数" if replacement is None else "weights"
                self.assert_refused(code, err, fragment)
                self.assertNotIn("NaN", out)
                self.assertNotIn("Infinity", out)

    def test_finite_inputs_overflowing_are_refused_not_nan_or_inf(self):
        """输入各自有限，但相乘溢出 → exit 2，不输出 NaN/Inf。"""

        def mutate(d):
            d["candidates"][0]["demand"]["buyer_quantity"] = 1e200
            d["candidates"][0]["procurement"].update(
                supplier_moq=1, purchase_quantity=1e200, sell_price_per_unit=1e300,
                sell_price_low=None, sell_price_high=None, unit_purchase_cost=0.0,
                freight_per_unit=0.0, freight_low=None, freight_high=None,
                packaging_per_unit=0.0, tax_rate=0.0, sampling_cost=0.0,
                ops_labor_hours=0, labor_hourly_rate=0.0,
            )
            # 其余候选不参与，避免它们的模型数字干扰断言
            d["candidates"] = d["candidates"][:1]
        path = self.write_inputs("overflow", mutate)
        code, out, err = self.rank_with(path)
        self.assert_refused(code, err, "净收益模型计算溢出")
        self.assertNotIn("NaN", out)
        self.assertNotIn("Infinity", out)

    # ---- 配置校验 ----

    def test_config_ranking_section_validation(self):
        config = load(RANK_CONFIG)
        self.assertEqual(config.ranking.coarse_pass_min, 0.5)
        with self.assertRaises(ConfigError):
            load(str(self.tmp / "nonexistent.json"))

    def test_config_non_finite_supply_score_and_coarse_min_are_refused(self):
        cfg = json.loads(Path(RANK_CONFIG).read_text(encoding="utf-8"))
        for name, old, new in (
            ("score-nan", '"strong": 1.0', '"strong": NaN'),
            ("score-inf", '"strong": 1.0', '"strong": Infinity'),
            ("min-nan", '"coarse_pass_min": 0.5', '"coarse_pass_min": NaN'),
            ("min-inf", '"coarse_pass_min": 0.5', '"coarse_pass_min": Infinity'),
        ):
            with self.subTest(case=name):
                text = json.dumps(cfg, indent=2)
                self.assertIn(old, text)
                cfg_path = self.tmp / f"{name}.json"
                cfg_path.write_text(text.replace(old, new), encoding="utf-8")
                code, _, err = self.rank_with(config=str(cfg_path))
                self.assert_refused(code, err, "应为 0–1 的数字")


if __name__ == "__main__":
    unittest.main()
