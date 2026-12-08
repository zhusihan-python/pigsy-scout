"""W5.1（单商机实施→交付→维护独立推进）与 W5.2（同币种同周期实际收益对比 W3 不可变估算）独立测试。

完整串联 W2 WorkbenchStore → W3 AssessmentStore.snapshot_ref → W4 FollowStore → W5 HandoverStore，
严格使用临时 SQLite 与明确标明 simulated 的事件，绝不修改 data/ops-*、fixtures/ 或其他 worker 模块。
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pigsy_scout import webassess, webfollow, webfollow_ui, webfollow_w5, workbench
from pigsy_scout.webfollow import FollowError, FollowStore
from pigsy_scout.webfollow_w5 import HandoverStore

ROOT = Path(__file__).resolve().parent.parent


def _http(url: str, *, method: str = "GET", data: dict | None = None):
    body = urlencode(data).encode("utf-8") if data is not None else None
    req = Request(url, data=body, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urlopen(req, timeout=10) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        try:
            return exc.code, dict(exc.headers), exc.read().decode("utf-8", errors="replace")
        finally:
            exc.close()


def _http_no_redirect(url: str, *, method: str = "GET", data: dict | None = None):
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(NoRedirect)
    body = urlencode(data).encode("utf-8") if data is not None else None
    req = Request(url, data=body, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with opener.open(req, timeout=10) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        try:
            return exc.code, dict(exc.headers), exc.read().decode("utf-8", errors="replace")
        finally:
            exc.close()


class W5HandoverAndProfitReviewTests(unittest.TestCase):
    def setUp(self):
        clock_patcher = mock.patch("pigsy_scout.webassess._utc_now", return_value="2026-12-02T08:00:00Z")
        clock_patcher.start()
        self.addCleanup(clock_patcher.stop)
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._dir.name)
        self.db_path = self.tmp / "workbench.sqlite"
        self.wb = workbench.WorkbenchStore(self.db_path, ROOT, extra_roots=(self.tmp,))
        self.assess = webassess.AssessmentStore(self.db_path)
        self.resolver = webassess.WorkbenchResolver(self.wb)
        self.fs = FollowStore(
            self.db_path,
            project_dir=ROOT,
            workbench=self.wb,
            assessment_store=self.assess,
            demo_roots=(self.tmp,),
        )
        self.hs = HandoverStore(
            self.db_path,
            follow_store=self.fs,
            assessment_store=self.assess,
            workbench=self.wb,
        )

    def tearDown(self):
        self._dir.cleanup()

    def _run_procurement(self, name: str = "W5 采购 Scout") -> tuple[dict, dict]:
        cfg = workbench.default_scout_config("procurement", "find-tender-replay")
        cfg["implementation"]["entry_condition"] = "自定义准入：验证通过且财务复核 MOQ 与资金占用"
        scout = self.wb.create_scout(name=name, path_type="procurement", config=cfg)
        run = self.wb.start_run(
            scout["scout_id"],
            observed_at="2026-12-01T08:00:00Z",
            evaluated_at="2026-12-01T09:00:00Z",
            sync=True,
        )
        self.assertEqual(run["status"], "succeeded", msg=run.get("error_message"))
        return scout, run

    def _validate_item(
        self,
        run: dict,
        item: dict,
        *,
        prefix: str,
        confirm_at: str = "2026-12-02T09:00:00Z",
        quote_at: str = "2026-12-03T09:00:00Z",
        advance_at: str = "2026-12-04T09:00:00Z",
        advance_recorded_at: str = "2026-12-04T09:05:00Z",
        do_advance: bool = True,
    ) -> dict:
        task, _ = self.fs.open_validation_from_run(
            run["run_id"],
            item["item_key"],
            owner="ops-w5",
            question="W5 前置验证",
            opened_at="2026-12-01T10:00:00Z",
            due_at="2026-12-20T10:00:00Z",
            quote_deadline_hours=72,
        )
        tid = task["task_id"]
        org = item["buyer"]
        self.fs.record_validation_event(
            tid,
            {
                "event_id": f"{prefix}-c",
                "type": "buyer_confirmation",
                "at": confirm_at,
                "by": "buyer",
                "role": "buyer",
                "organization": org,
                "spec": f"Spec-{prefix}",
                "quantity": 200,
                "evidence_ref": f"rfq://{prefix}",
            },
            recorded_at=confirm_at,
        )
        self.fs.record_validation_event(
            tid,
            {
                "event_id": f"{prefix}-q",
                "type": "quote",
                "at": quote_at,
                "by": "supplier",
                "role": "supplier",
                "supplier": "Sim Factory",
                "spec": f"Spec-{prefix}",
                "quantity": 200,
                "unit_price": 12.0,
                "currency": "USD",
                "delivery_terms": "DDP UK",
                "moq": 100,
                "evidence_ref": f"quote://{prefix}",
            },
            recorded_at=quote_at,
        )
        if do_advance:
            self.fs.record_validation_event(
                tid,
                {
                    "event_id": f"{prefix}-adv",
                    "type": "advance",
                    "at": advance_at,
                    "by": "buyer",
                    "role": "buyer",
                    "organization": org,
                    "quote_event_id": f"{prefix}-q",
                    "action": "trial_order",
                    "evidence_ref": f"mail://{prefix}-adv",
                },
                recorded_at=advance_recorded_at,
            )
        return task

    def _save_modelled_procurement_assessment(self, run: dict, item: dict) -> dict:
        """基于 fixtures/m2/simulated-procurement-base.json 的采购基准参数保存 W3 评估（净收益 1,062 USD）。"""

        resolved = self.resolver.resolve(run["run_id"], item["item_key"])
        sim_inputs = json.loads(
            (ROOT / "fixtures/m2/simulated-procurement-base.json").read_text(encoding="utf-8")
        )
        sim_cand = sim_inputs["candidates"][0]
        cand = dict(resolved.candidate)
        cand["demand"] = dict(sim_cand["demand"])
        cand["supply_fit"] = dict(sim_cand["supply_fit"])
        cand["verify_cost"] = dict(sim_cand["verify_cost"])
        cand["procurement"] = dict(sim_cand["procurement"])
        ctx = webassess.AssessmentContext(
            **{
                **resolved.context.to_dict(),
                "currency": "USD",
                "ranking_config": resolved.context.resolved_ranking_config(webassess.PROCUREMENT_MODEL_ID),
            }
        )
        # 从 resolved.context 替换 currency 为 USD 以复用模拟基准样例
        ctx = webassess.AssessmentContext.from_dict(
            {**resolved.context.to_dict(), "currency": "USD"}
        )
        return self.assess.save_assessment(
            candidate=cand,
            context=ctx,
            scenario_kind="baseline",
            scenario_name="实施采用基准（MOQ 100）",
            evidence_rows=resolved.evidence_rows,
        )

    # ---------------------------------------------------------------- W5.1 & W5.2 采购端到端

    def test_w5_procurement_independent_progression_immutability_and_variance(self):
        scout, run = self._run_procurement()
        passed = [it for it in run["items"] if it["final_outcome"] == "pass"]
        self.assertGreaterEqual(len(passed), 2)
        item_stay_val = passed[0]  # 商机 1：留在验证（仅报价，未推进）
        item_deliver = passed[1]   # 商机 2：验证通过 → 实施 → 交付 → 维护 → 收益复盘
        canon_1 = webfollow.canonical_opportunity(run, item_stay_val)
        canon_2 = webfollow.canonical_opportunity(run, item_deliver)

        # 先做 W3 实际估算（粗排通过，基准净收益 1,062 USD），再打开验证
        base_asm = self._save_modelled_procurement_assessment(run, item_deliver)
        self.assertEqual(base_asm["opportunity_key"], canon_2["opportunity_key"])
        self.assertAlmostEqual(base_asm["result"]["model"]["scenario_mid"]["net"], 1062.0, places=2)
        asm_1 = self._save_modelled_procurement_assessment(run, item_stay_val)

        self._validate_item(run, item_stay_val, prefix="opp1", do_advance=False)
        self._validate_item(
            run,
            item_deliver,
            prefix="opp2",
            advance_at="2026-12-04T09:00:00Z",
            advance_recorded_at="2026-12-05T12:00:00Z",
        )
        canon_1 = webfollow.canonical_opportunity(run, item_stay_val)
        canon_2 = webfollow.canonical_opportunity(run, item_deliver)

        # 门禁 1：商机 1 未通过验证（仅报价，未推进），拒绝启动实施
        with self.assertRaisesRegex(FollowError, "尚未通过验证"):
            self.hs.start_implementation(
                canon_1["opportunity_key"],
                data_class="simulated",
                scout_id=scout["scout_id"],
                version_id=run["version_id"],
                owner="ops-deliv",
                confirmed_scope="尝试未验证启动",
                planned_delivery_date="2026-12-28",
                assessment_id=asm_1["assessment_id"],
                at="2026-12-06T00:00:00Z",
            )

        # 门禁 2：昨日启动实施不能借用今天才录入的推进（advance recorded_at = 12-05T12:00Z）
        with self.assertRaisesRegex(FollowError, "尚未通过验证"):
            self.hs.start_implementation(
                canon_2["opportunity_key"],
                data_class="simulated",
                scout_id=scout["scout_id"],
                version_id=run["version_id"],
                owner="ops-deliv",
                confirmed_scope="昨日抢跑实施",
                planned_delivery_date="2026-12-28",
                assessment_id=base_asm["assessment_id"],
                at="2026-12-04T15:00:00Z",
            )

        # 门禁 3：跨商机引用其他商机的估算 → 拒绝
        with self.assertRaisesRegex(FollowError, "属于商机"):
            self.hs.start_implementation(
                canon_2["opportunity_key"],
                data_class="simulated",
                scout_id=scout["scout_id"],
                version_id=run["version_id"],
                owner="ops-deliv",
                confirmed_scope="错引估算",
                planned_delivery_date="2026-12-28",
                assessment_id=asm_1["assessment_id"],
                at="2026-12-06T00:00:00Z",
            )

        # 正式人工启动商机 2 实施
        hnd = self.hs.start_implementation(
            canon_2["opportunity_key"],
            data_class="simulated",
            scout_id=scout["scout_id"],
            version_id=run["version_id"],
            owner="ops-deliv",
            confirmed_scope="首批 200 件 DDP UK 交付",
            planned_delivery_date="2026-12-28",
            assessment_id=base_asm["assessment_id"],
            recorded_by="ops-lead",
            at="2026-12-06T09:00:00Z",
        )
        self.assertEqual(hnd["stage"], "implementation")
        self.assertEqual(hnd["implementation_entry_condition"], "自定义准入：验证通过且财务复核 MOQ 与资金占用")
        self.assertEqual(hnd["assessment_snapshot_sha256"], base_asm["snapshot_sha256"])
        self.assertTrue(hnd["baseline_integrity_ok"])

        # 后续在 W3 新增 what_if 情景（MOQ 100→260，净收益降为 −858 USD）：绝不影响已冻结的实施基准！
        what_if = self.assess.clone_and_assess(
            base_asm["assessment_id"],
            edits={"supplier_moq": 260, "purchase_quantity": None},
            edit_source="sim://moq-up-after-start",
            scenario_name="实施后试算（MOQ 260）",
        )
        self.assertAlmostEqual(what_if["result"]["model"]["scenario_mid"]["net"], -858.0, places=2)

        # 交付前不可录实际收益
        with self.assertRaisesRegex(FollowError, "须交付后"):
            self.hs.record_actuals(
                canon_2["opportunity_key"],
                data_class="simulated",
                currency="USD",
                period=base_asm["period"],
                revenue=5000.0,
                quantities={"buyer_quantity": 200, "sellable": 200, "purchase_quantity": 200, "leftover_not_counted": 0},
                items=base_asm["result"]["cost_breakdown"]["items"],
                labor_hours=10.0,
                recorded_by="ops-fin",
                evidence_ref="ledger://early",
            )

        # 记录交付与验收凭据
        hnd = self.hs.record_delivery(
            canon_2["opportunity_key"],
            data_class="simulated",
            deliverables="200 件成品 + 质检报告 + 清关单据",
            actual_delivery_date="2026-12-27",
            acceptance_result="accepted",
            acceptance_evidence_ref="pod://sim-uk-20261227",
            recorded_by="ops-deliv",
            at="2026-12-27T16:00:00Z",
            acceptance_note="买家签收无损",
        )
        self.assertEqual(hnd["stage"], "delivered")
        self.assertEqual(hnd["acceptance_evidence_ref"], "pod://sim-uk-20261227")

        # 同一 Scout 下：商机 1 仍在验证（无交接记录），商机 2 已交付，Scout 仍可继续新采集运行！
        self.assertIsNone(self.hs.get_handover(canon_1["opportunity_key"], data_class="simulated"))
        run_next = self.wb.start_run(
            scout["scout_id"],
            observed_at="2026-12-28T08:00:00Z",
            evaluated_at="2026-12-28T09:00:00Z",
            sync=True,
        )
        self.assertEqual(run_next["status"], "succeeded")

        # 进入维护并记录一次跟进
        hnd = self.hs.enter_maintenance(
            canon_2["opportunity_key"],
            data_class="simulated",
            maintenance_owner="ops-account",
            next_followup_at="2027-01-20T09:00:00Z",
            service_note="预计 Q1 复购 300 件",
            recorded_by="ops-lead",
            at="2026-12-28T10:00:00Z",
        )
        self.assertEqual(hnd["stage"], "maintenance")
        self.assertEqual(hnd["maintenance_owner"], "ops-account")
        hnd = self.hs.record_maintenance_checkin(
            canon_2["opportunity_key"],
            data_class="simulated",
            recorded_by="ops-account",
            note="买家反馈使用良好，预约下月复购询价",
            next_followup_at="2027-02-01T09:00:00Z",
            at="2027-01-20T10:00:00Z",
        )
        self.assertEqual(hnd["next_followup_at"], "2027-02-01T09:00:00Z")

        # W5.2 币种/周期不匹配拒绝
        est_bd = base_asm["result"]["cost_breakdown"]
        with self.assertRaisesRegex(FollowError, "币种不一致"):
            self.hs.record_actuals(
                canon_2["opportunity_key"],
                data_class="simulated",
                currency="GBP",
                period=base_asm["period"],
                revenue=est_bd["revenue"],
                quantities={"buyer_quantity": 200, "sellable": 200, "purchase_quantity": 200, "leftover_not_counted": 0},
                items=est_bd["items"],
                labor_hours=est_bd["labor_hours"],
                recorded_by="ops-fin",
                evidence_ref="ledger://wrong-ccy",
            )
        with self.assertRaisesRegex(FollowError, "周期口径不一致"):
            self.hs.record_actuals(
                canon_2["opportunity_key"],
                data_class="simulated",
                currency="USD",
                period="年度汇总（错误口径）",
                revenue=est_bd["revenue"],
                quantities={"buyer_quantity": 200, "sellable": 200, "purchase_quantity": 200, "leftover_not_counted": 0},
                items=est_bd["items"],
                labor_hours=est_bd["labor_hours"],
                recorded_by="ops-fin",
                evidence_ref="ledger://wrong-period",
            )

        # W5.2 录入实际收益（故意制造数量、运费、人工差异）：
        # 基准：sellable=200, purchase=200, freight=400(2/件), labor=12h*45=540, net=1062
        # 实际：sellable=210, purchase=220(余量10), freight=660(3/件, +260), labor=18h*50=900(+360)
        act_items = dict(est_bd["items"])
        act_items["purchase_cost"] = est_bd["items"]["purchase_cost"] + 300.0
        act_items["freight_cost"] = est_bd["items"]["freight_cost"] + 260.0
        act_items["labor_cost"] = 900.0
        act_rev = est_bd["revenue"] + 400.0
        self.hs.record_actuals(
            canon_2["opportunity_key"],
            data_class="simulated",
            currency="USD",
            period=base_asm["period"],
            revenue=act_rev,
            quantities={"buyer_quantity": 200, "sellable": 210, "purchase_quantity": 220, "leftover_not_counted": 10},
            items=act_items,
            labor_hours=18.0,
            labor_hourly_rate=50.0,
            peak_cash=est_bd["peak_cash"] + 500.0,
            recorded_by="ops-fin",
            evidence_ref="ledger://sim-final-001",
            at="2026-12-29T10:00:00Z",
        )

        cmp = self.hs.compare_actual_vs_estimate(canon_2["opportunity_key"], data_class="simulated")
        self.assertTrue(cmp["baseline_integrity_ok"])
        self.assertTrue(cmp["reconciliation_ok"])
        self.assertEqual(cmp["newer_scenarios_count"], 1)  # 后续 MOQ 260 试算未篡改基准！
        self.assertAlmostEqual(cmp["summary"]["estimated_net"], 1062.0, places=2)
        self.assertEqual(cmp["currency"], "USD")
        self.assertEqual(cmp["period"], base_asm["period"])

        q_map = {q["key"]: q for q in cmp["quantity_variances"]}
        self.assertEqual(q_map["sellable"]["delta"], 10.0)
        self.assertEqual(q_map["purchase_quantity"]["delta"], 20.0)
        # 余量：基准 0 → 实际 10（多买未售、不计收入），单独可见
        self.assertEqual(q_map["leftover_not_counted"]["delta"], 10.0)
        self.assertAlmostEqual(cmp["freight_variance"]["cost_delta"], 260.0, places=2)
        self.assertAlmostEqual(
            cmp["freight_variance"]["quantity_effect"] + cmp["freight_variance"]["rate_effect"],
            260.0,
            places=2,
        )
        self.assertEqual(cmp["labor_variance"]["hours_delta"], 18.0 - est_bd["labor_hours"])
        self.assertAlmostEqual(
            cmp["labor_variance"]["hours_effect"] + cmp["labor_variance"]["rate_effect"],
            cmp["labor_variance"]["cost_delta"],
            places=2,
        )
        # 实际差额可解释：量效 + 率效 + 固定/税费 = 净收益差额，残差为 0
        exp = cmp["explanation"]
        self.assertTrue(exp["fully_explained"])
        self.assertAlmostEqual(
            exp["volume_effect"] + exp["rate_effect"] + exp["fixed_and_tax_delta"] + exp["residual"],
            cmp["summary"]["net_delta"],
            places=4,
        )
        self.assertEqual({a["key"] for a in exp["items"]}, {"revenue", "purchase_cost", "freight_cost", "packaging_cost", "labor_cost"})
        for a in exp["items"]:
            self.assertAlmostEqual(a["volume_effect"] + a["rate_effect"], a["total"], places=4)

        # 余量不计收入：可售 > 采购 被拒绝；余量 ≠ 采购−可售 被拒绝
        good_qty = {"buyer_quantity": 200, "sellable": 210, "purchase_quantity": 220, "leftover_not_counted": 10}
        with self.assertRaisesRegex(FollowError, "未售余量不计收入"):
            self.hs.record_actuals(
                canon_2["opportunity_key"], data_class="simulated", currency="USD", period=base_asm["period"],
                revenue=act_rev, quantities={**good_qty, "sellable": 230}, items=act_items, labor_hours=18.0,
                recorded_by="ops-fin", evidence_ref="ledger://bad-sold",
            )
        with self.assertRaisesRegex(FollowError, "未售余量应等于"):
            self.hs.record_actuals(
                canon_2["opportunity_key"], data_class="simulated", currency="USD", period=base_asm["period"],
                revenue=act_rev, quantities={**good_qty, "leftover_not_counted": 5}, items=act_items, labor_hours=18.0,
                recorded_by="ops-fin", evidence_ref="ledger://bad-leftover",
            )

        # 实施前已存在且归属一致（各用一条全新商机验证，避免在已有交接的商机上绕路）
        def fresh_opp(item, prefix, *, base_at):
            asm = self._save_modelled_procurement_assessment(run, item)
            self._validate_item(
                run, item, prefix=prefix,
                confirm_at=f"{base_at}T10:30:00Z", quote_at=f"{base_at}T11:00:00Z",
                advance_at=f"{base_at}T11:30:00Z", advance_recorded_at=f"{base_at}T11:35:00Z",
            )
            return webfollow.canonical_opportunity(run, item), asm

        # (a) 事后才创建的估算不能冒充当初依据：商机已验证，但估算 12-08 才建、实施写 12-06
        canon_a, asm_a = fresh_opp(passed[2], "gate-a", base_at="2026-12-02")
        late = self.assess.clone_and_assess(
            asm_a["assessment_id"], edits={"verify_estimated_hours": 7},
            edit_source="sim://late", scenario_name="事后补的估算", created_at="2026-12-08T00:00:00Z",
        )
        with self.assertRaisesRegex(FollowError, "启动前已存在"):
            self.hs.start_implementation(
                canon_a["opportunity_key"], data_class="simulated", scout_id=scout["scout_id"],
                version_id=run["version_id"], owner="x", confirmed_scope="x", planned_delivery_date="2026-12-28",
                assessment_id=late["assessment_id"], at="2026-12-06T09:00:00Z",
            )

        # (b) 归属不一致：商机 1 的估算不能用于商机 2（共同 canonical key 不同）
        with self.assertRaisesRegex(FollowError, "属于商机"):
            self.hs.start_implementation(
                canon_2["opportunity_key"], data_class="simulated", scout_id=scout["scout_id"],
                version_id=run["version_id"], owner="x", confirmed_scope="x", planned_delivery_date="2026-12-28",
                assessment_id=asm_1["assessment_id"], at="2026-12-06T09:00:00Z",
            )

        # (c) 同商机 canonical key、但估算来自另一次运行：不能作为本 run 验证任务的实施基准
        canon_c, asm_c = fresh_opp(passed[3], "gate-c", base_at="2026-12-02")
        run_again = self.wb.start_run(
            scout["scout_id"], observed_at="2026-12-03T08:00:00Z", evaluated_at="2026-12-03T09:00:00Z", sync=True
        )
        asm_other_run = self._save_modelled_procurement_assessment(run_again, passed[3])
        self.assertEqual(asm_other_run["opportunity_key"], canon_c["opportunity_key"])  # 同 canonical key
        self.assertEqual(asm_other_run["run_id"], run_again["run_id"])
        with self.assertRaisesRegex(FollowError, "与验证任务 .* 的运行 .* 不一致"):
            self.hs.start_implementation(
                canon_c["opportunity_key"], data_class="simulated", scout_id=scout["scout_id"],
                version_id=run["version_id"], owner="x", confirmed_scope="x", planned_delivery_date="2026-12-28",
                assessment_id=asm_other_run["assessment_id"], at="2026-12-06T09:00:00Z",
            )

        # 拒收后整改：商机 2 先「拒收」→ 回到实施记录整改 → 再次交付验收通过 → 进入维护
        hnd = self.hs.get_handover(canon_2["opportunity_key"], data_class="simulated")
        # 商机 2 已在维护；用商机 c 走拒收→整改流程
        self.hs.start_implementation(
            canon_c["opportunity_key"], data_class="simulated", scout_id=scout["scout_id"],
            version_id=run["version_id"], owner="ops-deliv", confirmed_scope="首批 200 件",
            planned_delivery_date="2026-12-28", assessment_id=asm_c["assessment_id"], at="2026-12-06T09:00:00Z",
        )
        self.hs.record_delivery(
            canon_c["opportunity_key"], data_class="simulated", deliverables="200 件",
            actual_delivery_date="2026-12-20", acceptance_result="rejected",
            acceptance_evidence_ref="pod://reject-1", recorded_by="ops-deliv", at="2026-12-20T16:00:00Z",
            acceptance_note="包装破损 30 件",
        )
        with self.assertRaisesRegex(FollowError, "验收结果为未通过"):
            self.hs.enter_maintenance(canon_c["opportunity_key"], data_class="simulated", maintenance_owner="x")
        hnd = self.hs.start_rework(
            canon_c["opportunity_key"], data_class="simulated", reason="包装破损 30 件",
            corrective_plan="更换纸箱并加固托盘", recorded_by="ops-deliv", at="2026-12-21T09:00:00Z",
        )
        self.assertEqual(hnd["stage"], "implementation")
        self.assertEqual(hnd["rework_round"], 1)
        hnd = self.hs.record_delivery(
            canon_c["opportunity_key"], data_class="simulated", deliverables="200 件（整改后）",
            actual_delivery_date="2026-12-24", acceptance_result="accepted",
            acceptance_evidence_ref="pod://accept-2", recorded_by="ops-deliv", at="2026-12-24T16:00:00Z",
        )
        self.assertEqual(hnd["stage"], "delivered")
        self.assertEqual(hnd["acceptance_evidence_ref"], "pod://accept-2")
        # 已验收通过：不能再整改、不能再交付
        with self.assertRaisesRegex(FollowError, "无需整改"):
            self.hs.start_rework(canon_c["opportunity_key"], data_class="simulated", reason="x", recorded_by="x")
        with self.assertRaisesRegex(FollowError, "已验收通过"):
            self.hs.record_delivery(
                canon_c["opportunity_key"], data_class="simulated", deliverables="x", actual_delivery_date="2026-12-25",
                acceptance_result="accepted", acceptance_evidence_ref="x", recorded_by="x",
            )
        # 事件时间线只追加、可审计：启动 → 交付(拒收) → 整改 → 交付(通过)
        types = [e["event_type"] for e in hnd["events"]]
        self.assertEqual(types, ["implementation_started", "delivery_recorded", "rework_started", "delivery_recorded"])
        self.assertEqual(json.loads(hnd["events"][1]["payload_json"])["rework_round"], 0)
        self.assertEqual(json.loads(hnd["events"][3]["payload_json"])["rework_round"], 1)
        hnd = self.hs.enter_maintenance(
            canon_c["opportunity_key"], data_class="simulated", maintenance_owner="ops-account", at="2026-12-25T09:00:00Z"
        )
        self.assertEqual(hnd["stage"], "maintenance")

    # ---------------------------------------------------------------- W5 博主定制 + HTTP 端到端串联

    def test_w5_creator_full_chain_and_http_ui(self):
        # 1. W2 运行博主定制 Scout（带首批 + 补货样例，新建对应数据源以遵守来源文件绑定约束）
        restock_src = self.wb.create_source(
            name="博主首批+补货样本源",
            connector="operator",
            access_mode="operator_file",
            description="带补货情景的模拟博主输入",
            data_scope="simulated",
            auth_subject="simulated",
            allowed_purposes=["creator_scouting"],
            usage_policy="allowed",
            auth_note="测试专用",
            rate_limit_per_hour=60,
            endpoint_or_path="fixtures/m2/simulated-creator-restock.json",
        )
        cfg = workbench.default_scout_config("creator", restock_src["source_id"])
        cfg["source"]["operator_file"] = "fixtures/m2/simulated-creator-restock.json"
        scout = self.wb.create_scout(name="W5 博主定制 Scout", path_type="creator", config=cfg)
        run = self.wb.start_run(
            scout["scout_id"],
            observed_at="2026-12-01T08:00:00Z",
            evaluated_at="2026-12-01T09:00:00Z",
            sync=True,
        )
        self.assertEqual(run["status"], "succeeded")

        # 2. W3 保存博主评估（sim-creator-b，含首批与补货）
        resolved = self.resolver.resolve(run["run_id"], "sim-creator-b")
        asm = self.assess.save_assessment(
            candidate=resolved.candidate,
            context=resolved.context,
            scenario_kind="baseline",
            scenario_name="博主基准估算",
        )
        opp_key = asm["opportunity_key"]
        self.assertTrue(asm["result"]["coarse_pass"], msg=asm["conclusion_label"])

        # 3. W4 完成博主询价验证（确认 → 有效报价 → 买家推进，均早于当前 UTC 时刻）
        item_b = next(it for it in run["items"] if it["item_key"] == "sim-creator-b")
        self._validate_item(
            run,
            item_b,
            prefix="crb",
            confirm_at="2026-12-01T10:30:00Z",
            quote_at="2026-12-01T11:00:00Z",
            advance_at="2026-12-01T11:30:00Z",
            advance_recorded_at="2026-12-01T11:35:00Z",
        )

        # 4. 经真实回环 HTTP 服务走完 W5 实施 → 交付 → 维护 → 实际收益录入与对比
        server = webfollow_ui.open_follow_server(
            0, self.fs, handover_store=self.hs, default_mode="simulated"
        )
        port = server.server_address[1]
        base = f"http://127.0.0.1:{port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            opp_enc = webfollow_ui._enc(opp_key)
            # 启动实施
            st, hdrs, _ = _http_no_redirect(
                f"{base}/opportunities/{opp_enc}/implementation/start",
                method="POST",
                data={
                    "data_class": "simulated",
                    "scout_id": scout["scout_id"],
                    "version_id": run["version_id"],
                    "owner": "ops-creator-deliv",
                    "confirmed_scope": "博主联名首批 500 件交付",
                    "planned_delivery_date": "2026-12-28",
                    "assessment_id": asm["assessment_id"],
                    "recorded_by": "ops-lead",
                },
            )
            self.assertEqual(st, 303)
            self.assertIn("msg=", hdrs["Location"])

            # 记录交付
            st, hdrs, _ = _http_no_redirect(
                f"{base}/opportunities/{opp_enc}/delivery/record",
                method="POST",
                data={
                    "data_class": "simulated",
                    "deliverables": "首批 500 件定制产品 + 包装验收单",
                    "actual_delivery_date": "2026-12-27",
                    "acceptance_result": "accepted",
                    "acceptance_evidence_ref": "pod://creator-b-001",
                    "recorded_by": "ops-creator-deliv",
                },
            )
            self.assertEqual(st, 303)
            self.assertIn("msg=", hdrs["Location"])

            # 进入维护
            st, hdrs, _ = _http_no_redirect(
                f"{base}/opportunities/{opp_enc}/maintenance/enter",
                method="POST",
                data={
                    "data_class": "simulated",
                    "maintenance_owner": "ops-creator-am",
                    "next_followup_at": "2027-01-15T09:00:00Z",
                    "service_note": "跟进二次补货",
                    "recorded_by": "ops-lead",
                },
            )
            self.assertEqual(st, 303)

            # 录入实际收益（首批口径，履约与人工略增）
            fb = asm["result"]["cost_breakdown"]["first_batch"]
            st, hdrs, _ = _http_no_redirect(
                f"{base}/opportunities/{opp_enc}/actuals/record",
                method="POST",
                data={
                    "data_class": "simulated",
                    "currency": asm["currency"],
                    "period": asm["period"],
                    "revenue": str(fb["revenue"]),
                    "labor_hours": str(fb["labor_hours"] + 4.0),
                    "labor_hourly_rate": str(fb["unit_rates"]["labor_hourly_rate"]),
                    "evidence_ref": "ledger://creator-b-actual-1",
                    "recorded_by": "ops-fin",
                    "qty.delivered": str(fb["quantities"]["delivered"]),
                    "qty.production_quantity": str(fb["quantities"]["production_quantity"]),
                    "item.production_cost": str(fb["items"]["production_cost"]),
                    "item.fulfillment_cost": str(fb["items"]["fulfillment_cost"] + 120.0),
                    "item.tax_cost": str(fb["items"]["tax_cost"]),
                    "item.design_cost": str(fb["items"]["design_cost"]),
                    "item.sampling_cost": str(fb["items"]["sampling_cost"]),
                    "item.labor_cost": str(
                        (fb["labor_hours"] + 4.0) * fb["unit_rates"]["labor_hourly_rate"]
                    ),
                    "item.other_fixed_cost": str(fb["items"]["other_fixed_cost"]),
                },
            )
            self.assertEqual(st, 303)
            self.assertIn("msg=", hdrs["Location"])

            # 打开商机跟进详情页与运行商机整合页，验证验收凭据、冻结指纹、逐项差额与勾稽一致
            st, _, html = _http(f"{base}/opportunities/{opp_enc}/followup?data_class=simulated")
            self.assertEqual(st, 200)
            self.assertIn("pod://creator-b-001", html)
            self.assertIn(asm["snapshot_sha256"][:16], html)
            self.assertIn("基准指纹完好", html)
            self.assertIn("逐项勾稽一致", html)

            st, _, run_item_html = _http(f"{base}/runs/{run['run_id']}/items/sim-creator-b/follow")
            self.assertEqual(st, 200)
            self.assertIn("W5 实施、交付、维护与实际收益复盘", run_item_html)
            self.assertIn("维护中", run_item_html)
        finally:
            server.shutdown()
            server.server_close()

    def test_w5_creator_restock_scope_independent_from_first_batch(self):
        """首批/补货：补货情景随 W3 基准一并冻结，交付后按 restock 口径独立录入与对比，一次性设计/打样不重复计入。"""

        restock_src = self.wb.create_source(
            name="博主补货样本源", connector="operator", access_mode="operator_file",
            description="带补货情景的模拟博主输入", data_scope="simulated", auth_subject="simulated",
            allowed_purposes=["creator_scouting"], usage_policy="allowed", auth_note="测试专用",
            rate_limit_per_hour=60, endpoint_or_path="fixtures/m2/simulated-creator-restock.json",
        )
        cfg = workbench.default_scout_config("creator", restock_src["source_id"])
        cfg["source"]["operator_file"] = "fixtures/m2/simulated-creator-restock.json"
        scout = self.wb.create_scout(name="W5 补货 Scout", path_type="creator", config=cfg)
        run = self.wb.start_run(
            scout["scout_id"], observed_at="2026-12-01T08:00:00Z", evaluated_at="2026-12-01T09:00:00Z", sync=True
        )
        # W3：样本 sim-creator-a 自带补货假设，基准估算同时冻结首批与补货两套分解
        resolved = self.resolver.resolve(run["run_id"], "sim-creator-a")
        asm = self.assess.save_assessment(
            candidate=resolved.candidate, context=resolved.context, scenario_kind="baseline", scenario_name="首批 + 补货基准"
        )
        self.assertTrue(asm["result"]["coarse_pass"])
        rs = asm["result"]["cost_breakdown"]["restock"]
        fb = asm["result"]["cost_breakdown"]["first_batch"]
        self.assertIsNotNone(rs)
        self.assertEqual(set(rs["items"]), {"production_cost", "fulfillment_cost", "tax_cost", "labor_cost"})
        self.assertFalse(rs["one_time_costs_repeated"])
        for one_time in ("design_cost", "sampling_cost"):
            self.assertIn(one_time, fb["items"])   # 首批计一次性费用
            self.assertNotIn(one_time, rs["items"])  # 补货不重复计
        opp_key = asm["opportunity_key"]

        # W4：a 仅有粉丝信号 → Demo 分支；博主明确规格后确认 → 报价 → 推进
        task, _ = self.fs.open_validation_from_run(
            run["run_id"], "sim-creator-a", owner="ops", question="补货链路验证",
            opened_at="2026-12-01T10:00:00Z", due_at="2026-12-20T10:00:00Z",
        )
        self.assertEqual(task["kind"], "demo")
        org = json.loads(task["payer_keys"])[0]
        for ev in (
            {"event_id": "rsa-c", "type": "buyer_confirmation", "at": "2026-12-01T10:30:00Z", "by": "creator", "role": "buyer",
             "organization": org, "spec": "联名马克杯", "quantity": 500, "evidence_ref": "dm://spec"},
            {"event_id": "rsa-q", "type": "quote", "at": "2026-12-01T11:00:00Z", "by": "factory", "role": "supplier",
             "supplier": "Sim Factory", "spec": "联名马克杯", "quantity": 500, "unit_price": 9.0, "currency": "USD",
             "delivery_terms": "DDP", "evidence_ref": "quote://rsa"},
            {"event_id": "rsa-adv", "type": "advance", "at": "2026-12-01T11:30:00Z", "by": "creator", "role": "buyer",
             "organization": org, "quote_event_id": "rsa-q", "action": "trial_order", "evidence_ref": "dm://adv"},
        ):
            self.fs.record_validation_event(task["task_id"], ev, recorded_at=ev["at"])

        # W5：实施 → 交付 → 首批实际（与基准一致）→ 补货实际（独立 scope，数量 +100、人工 +2h）
        self.hs.start_implementation(
            opp_key, data_class="simulated", scout_id=scout["scout_id"], version_id=run["version_id"],
            owner="ops", confirmed_scope="首批 500 件 + 补货 800 件", planned_delivery_date="2026-12-28",
            assessment_id=asm["assessment_id"], at="2026-12-02T09:00:00Z",
        )
        self.hs.record_delivery(
            opp_key, data_class="simulated", deliverables="首批 500 件", actual_delivery_date="2026-12-20",
            acceptance_result="accepted", acceptance_evidence_ref="pod://rs-1", recorded_by="ops", at="2026-12-20T16:00:00Z",
        )
        self.hs.record_actuals(
            opp_key, data_class="simulated", currency=asm["currency"], period=asm["period"],
            revenue=fb["revenue"],
            quantities={"delivered": fb["quantities"]["delivered"], "production_quantity": fb["quantities"]["production_quantity"]},
            items=fb["items"], labor_hours=fb["labor_hours"],
            recorded_by="ops-fin", evidence_ref="ledger://rs-first", at="2026-12-21T10:00:00Z",
        )
        act_r_items = dict(rs["items"])
        act_r_items["production_cost"] = rs["items"]["production_cost"] + 100 * 8.5
        act_r_items["labor_cost"] = (rs["labor_hours"] + 2) * rs["labor_hourly_rate"]
        self.hs.record_actuals(
            opp_key, data_class="simulated", scope="restock", currency=asm["currency"], period=f"{asm['period']} · 补货",
            revenue=rs["revenue"] + 100 * 24, quantities={"quantity": rs["quantity"] + 100},
            items=act_r_items, labor_hours=rs["labor_hours"] + 2, labor_hourly_rate=rs["labor_hourly_rate"],
            recorded_by="ops-fin", evidence_ref="ledger://rs-restock", at="2026-12-21T11:00:00Z",
        )
        actuals = self.hs.list_actuals(opp_key, data_class="simulated")
        self.assertEqual(sorted(a["scope"] for a in actuals), ["primary", "restock"])

        restock_actual = next(a for a in actuals if a["scope"] == "restock")
        cmp_r = self.hs.compare_actual_vs_estimate(opp_key, data_class="simulated", actual_id=restock_actual["actual_id"])
        self.assertEqual(cmp_r["scope"], "restock")
        self.assertEqual([q["key"] for q in cmp_r["quantity_variances"]], ["quantity"])
        self.assertEqual(cmp_r["quantity_variances"][0]["delta"], 100.0)
        self.assertEqual({i["key"] for i in cmp_r["line_items"]}, {"revenue", "production_cost", "fulfillment_cost", "tax_cost", "labor_cost"})
        self.assertTrue(cmp_r["reconciliation_ok"])
        self.assertTrue(cmp_r["explanation"]["fully_explained"])

        # 首批口径不受补货实际影响；两套口径分别呈现
        primary = next(a for a in actuals if a["scope"] == "primary")
        cmp_p = self.hs.compare_actual_vs_estimate(opp_key, data_class="simulated", actual_id=primary["actual_id"])
        self.assertEqual(cmp_p["scope"], "primary")
        self.assertAlmostEqual(cmp_p["summary"]["net_delta"], 0.0, places=6)

    def test_w5_procurement_rejects_restock_scope(self):
        """采购供货模型只有整批口径：restock 录入被拒，首批/补货拆分只适用于博主模型。"""

        scout, run = self._run_procurement()
        item = next(it for it in run["items"] if it["final_outcome"] == "pass")
        asm = self._save_modelled_procurement_assessment(run, item)
        self._validate_item(
            run, item, prefix="prs", confirm_at="2026-12-01T10:30:00Z", quote_at="2026-12-01T11:00:00Z",
            advance_at="2026-12-01T11:30:00Z", advance_recorded_at="2026-12-01T11:35:00Z",
        )
        canon = webfollow.canonical_opportunity(run, item)
        self.hs.start_implementation(
            canon["opportunity_key"], data_class="simulated", scout_id=scout["scout_id"], version_id=run["version_id"],
            owner="ops", confirmed_scope="x", planned_delivery_date="2026-12-28", assessment_id=asm["assessment_id"],
            at="2026-12-02T09:00:00Z",
        )
        self.hs.record_delivery(
            canon["opportunity_key"], data_class="simulated", deliverables="x", actual_delivery_date="2026-12-20",
            acceptance_result="accepted", acceptance_evidence_ref="pod://x", recorded_by="ops", at="2026-12-20T16:00:00Z",
        )
        with self.assertRaisesRegex(FollowError, "仅支持 primary"):
            self.hs.record_actuals(
                canon["opportunity_key"], data_class="simulated", scope="restock", currency="USD", period="x",
                revenue=1, quantities={"quantity": 1},
                items={"production_cost": 1, "fulfillment_cost": 1, "tax_cost": 0, "labor_cost": 0},
                labor_hours=0, recorded_by="x", evidence_ref="x",
            )
    def test_w5_version_custom_required_fields_block_and_audit(self):
        """每个 Scout 版本的自定义交接字段：阶段表单可填、缺失阻断、保存可审计；改版本不影响进行中的交接。"""

        cfg = workbench.default_scout_config("procurement", "find-tender-replay")
        cfg["implementation"]["fields"] = [
            {"name": "负责人", "requirement": "必填"},
            {"name": "实施范围", "requirement": "必填"},
            {"name": "计划交付日", "requirement": "必填"},
            {"name": "财务复核单号", "requirement": "必填"},
            {"name": "备注", "requirement": "选填"},
        ]
        cfg["implementation"]["entry_condition"] = "验证通过且财务已复核 MOQ 与资金占用"
        cfg["delivery"]["fields"] = [
            {"name": "交付物说明", "requirement": "必填"},
            {"name": "验收结果", "requirement": "必填"},
            {"name": "物流追踪号", "requirement": "必填"},
        ]
        cfg["maintenance"]["fields"] = [{"name": "维护责任人", "requirement": "必填"}, {"name": "复购意向", "requirement": "必填"}]
        scout = self.wb.create_scout(name="自定义交接字段 Scout", path_type="procurement", config=cfg)
        run = self.wb.start_run(
            scout["scout_id"], observed_at="2026-12-01T08:00:00Z", evaluated_at="2026-12-01T09:00:00Z", sync=True
        )
        item = next(it for it in run["items"] if it["final_outcome"] == "pass")
        asm = self._save_modelled_procurement_assessment(run, item)
        self._validate_item(
            run, item, prefix="cfa", confirm_at="2026-12-01T10:30:00Z", quote_at="2026-12-01T11:00:00Z",
            advance_at="2026-12-01T11:30:00Z", advance_recorded_at="2026-12-01T11:35:00Z",
        )
        canon = webfollow.canonical_opportunity(run, item)
        opp = canon["opportunity_key"]

        # 阶段字段要求按版本配置解析：内置 3 项 + 自定义必填 1 项 + 选填 1 项
        req_impl = self.hs.stage_requirements(run["version_id"], "implementation")
        self.assertEqual(req_impl["required"], ["负责人", "实施范围", "计划交付日", "财务复核单号"])
        self.assertEqual(req_impl["optional"], ["备注"])
        self.assertEqual(req_impl["entry_condition"], "验证通过且财务已复核 MOQ 与资金占用")

        common = dict(
            data_class="simulated", scout_id=scout["scout_id"], version_id=run["version_id"],
            owner="ops-deliv", confirmed_scope="首批 200 件", planned_delivery_date="2026-12-28",
            assessment_id=asm["assessment_id"],
        )
        # 缺自定义必填 → 阻断（内置同名 3 项由结构化入参自动映射，不需要在表单重复填）
        with self.assertRaisesRegex(FollowError, "缺少必填交接字段：财务复核单号"):
            self.hs.start_implementation(opp, at="2026-12-02T09:00:00Z", **common)
        # 版本配置之外的字段 → 拒绝（不悄悄丢弃）
        with self.assertRaisesRegex(FollowError, "版本配置之外的字段：不存在的字段"):
            self.hs.start_implementation(
                opp, at="2026-12-02T09:00:00Z", **common,
                field_values={"财务复核单号": "FR-2026-001", "不存在的字段": "x"},
            )
        # 填齐 → 通过；事件 payload 可审计到「当时的字段要求快照 + 实际填写值」
        hnd = self.hs.start_implementation(
            opp, at="2026-12-02T09:00:00Z", **common,
            field_values={"财务复核单号": "FR-2026-001", "备注": "首批走海运"},
        )
        self.assertEqual(hnd["implementation_entry_condition"], "验证通过且财务已复核 MOQ 与资金占用")
        started = json.loads(hnd["events"][0]["payload_json"])
        self.assertEqual(started["field_values"]["财务复核单号"], "FR-2026-001")
        self.assertEqual(started["field_values"]["负责人"], "ops-deliv")        # 自动映射
        self.assertEqual(started["field_values"]["实施范围"], "首批 200 件")      # 自动映射
        self.assertEqual(started["field_values"]["计划交付日"], "2026-12-28")     # 自动映射
        self.assertEqual(started["field_requirements_snapshot"]["required"], req_impl["required"])
        self.assertEqual(started["field_requirements_snapshot"]["entry_condition"], req_impl["entry_condition"])

        # 改版本：把实施必填换成别的字段。进行中的交接仍按启动时冻结的配置校验交付阶段
        cfg2 = workbench.default_scout_config("procurement", "find-tender-replay")
        cfg2["delivery"]["fields"] = [{"name": "交付物说明", "requirement": "必填"}, {"name": "验收结果", "requirement": "必填"}]
        cfg2["delivery"]["entry_condition"] = "v2：不再要求物流追踪号"
        self.wb.save_scout_version(scout["scout_id"], name=scout["name"], config=cfg2, change_note="v2 放宽交付字段")
        # 交付缺 v1 的必填「物流追踪号」→ 仍阻断（按冻结配置，不受 v2 影响）
        with self.assertRaisesRegex(FollowError, "缺少必填交接字段：物流追踪号"):
            self.hs.record_delivery(
                opp, data_class="simulated", deliverables="200 件", actual_delivery_date="2026-12-20",
                acceptance_result="accepted", acceptance_evidence_ref="pod://cfa-1", recorded_by="ops-deliv",
                at="2026-12-20T16:00:00Z",
            )
        hnd = self.hs.record_delivery(
            opp, data_class="simulated", deliverables="200 件", actual_delivery_date="2026-12-20",
            acceptance_result="accepted", acceptance_evidence_ref="pod://cfa-1", recorded_by="ops-deliv",
            at="2026-12-20T16:00:00Z", field_values={"物流追踪号": "SF123456"},
        )
        delivered = json.loads(hnd["events"][1]["payload_json"])
        self.assertEqual(delivered["field_values"]["物流追踪号"], "SF123456")
        self.assertEqual(delivered["field_values"]["验收结果"], "accepted（验收通过）")
        self.assertIn("物流追踪号", delivered["field_requirements_snapshot"]["required"])

        # 维护阶段缺自定义必填「复购意向」→ 阻断；填齐 → 通过
        with self.assertRaisesRegex(FollowError, "缺少必填交接字段：复购意向"):
            self.hs.enter_maintenance(
                opp, data_class="simulated", maintenance_owner="ops-account", at="2026-12-21T09:00:00Z"
            )
        hnd = self.hs.enter_maintenance(
            opp, data_class="simulated", maintenance_owner="ops-account", at="2026-12-21T09:00:00Z",
            field_values={"复购意向": "Q1 预计复购 300 件"},
        )
        self.assertEqual(hnd["stage"], "maintenance")
        self.assertEqual(json.loads(hnd["events"][2]["payload_json"])["field_values"]["复购意向"], "Q1 预计复购 300 件")

        # 页面：商机详情的阶段表单确实渲染了版本自定义字段（必填带 required），不重复渲染内置同名字段
        server = webfollow_ui.open_follow_server(0, self.fs, handover_store=self.hs, default_mode="simulated")
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # 用另一条已验证商机渲染「启动实施」表单
            item2 = [it for it in run["items"] if it["final_outcome"] == "pass"][1]
            asm2 = self._save_modelled_procurement_assessment(run, item2)
            self._validate_item(
                run, item2, prefix="cfb", confirm_at="2026-12-01T10:30:00Z", quote_at="2026-12-01T11:00:00Z",
                advance_at="2026-12-01T11:30:00Z", advance_recorded_at="2026-12-01T11:35:00Z",
            )
            canon2 = webfollow.canonical_opportunity(run, item2)
            st, _, html = _http(
                f"http://127.0.0.1:{port}/runs/{run['run_id']}/items/{webfollow_ui._enc(item2['item_key'])}/follow"
            )
            self.assertEqual(st, 200)
            self.assertIn('name="field.财务复核单号" required', html)
            self.assertIn("（选填）", html)
            self.assertIn("进入条件：验证通过且财务已复核 MOQ 与资金占用", html)
            self.assertNotIn('name="field.负责人"', html)  # 内置同名不重复
            # 提交时漏填 → 回显阻断原因；带上字段 → 成功
            st, hdrs, _ = _http_no_redirect(
                f"http://127.0.0.1:{port}/opportunities/{webfollow_ui._enc(canon2['opportunity_key'])}/implementation/start",
                method="POST",
                data={"data_class": "simulated", "scout_id": scout["scout_id"], "version_id": run["version_id"],
                      "owner": "ops", "confirmed_scope": "x", "planned_delivery_date": "2026-12-28",
                      "assessment_id": asm2["assessment_id"], "at": "2026-12-03T09:00:00Z"},
            )
            self.assertIn("err=", hdrs["Location"])
            self.assertIn("%E8%B4%A2%E5%8A%A1%E5%A4%8D%E6%A0%B8%E5%8D%95%E5%8F%B7", hdrs["Location"])  # 财务复核单号
            st, hdrs, _ = _http_no_redirect(
                f"http://127.0.0.1:{port}/opportunities/{webfollow_ui._enc(canon2['opportunity_key'])}/implementation/start",
                method="POST",
                data={"data_class": "simulated", "scout_id": scout["scout_id"], "version_id": run["version_id"],
                      "owner": "ops", "confirmed_scope": "x", "planned_delivery_date": "2026-12-28",
                      "assessment_id": asm2["assessment_id"], "at": "2026-12-03T09:00:00Z",
                      "field.财务复核单号": "FR-2026-002"},
            )
            self.assertIn("msg=", hdrs["Location"])
        finally:
            server.shutdown()
            server.server_close()

    def test_w5_final_round_same_opportunity_get_history_timeline_and_guards(self):
        """末轮合并：同一条商机经正常 GET 验证 actual_id 历史（两个 scope）、拒收/复验时间线、自定义字段可见，
        以及人工勾稽阻断、表单无硬编码事实、选填→必填去重、余量相同差 0。"""

        import re

        # 版本配置：实施阶段同时声明「财务复核单号」选填与必填（去重后应为必填）
        cfg = workbench.default_scout_config("procurement", "find-tender-replay")
        cfg["implementation"]["fields"] = [
            {"name": "负责人", "requirement": "必填"},
            {"name": "实施范围", "requirement": "必填"},
            {"name": "计划交付日", "requirement": "必填"},
            {"name": "财务复核单号", "requirement": "选填"},
            {"name": "财务复核单号", "requirement": "必填"},
        ]
        cfg["validation"]["default_owner"] = "ops-team"
        scout = self.wb.create_scout(name="末轮合并 Scout", path_type="procurement", config=cfg)
        run = self.wb.start_run(
            scout["scout_id"], observed_at="2026-12-01T08:00:00Z", evaluated_at="2026-12-01T09:00:00Z", sync=True
        )
        req = self.hs.stage_requirements(run["version_id"], "implementation")
        self.assertEqual(req["required"], ["负责人", "实施范围", "计划交付日", "财务复核单号"])  # 选填→必填 按必填
        self.assertEqual(req["optional"], [])

        # 博主商机（自带补货）：首批 + 补货两个 scope 的 actuals
        restock_src = self.wb.create_source(
            name="末轮补货样本源", connector="operator", access_mode="operator_file", description="x", data_scope="x",
            auth_subject="x", allowed_purposes=["creator_scouting"], usage_policy="allowed", auth_note="x",
            rate_limit_per_hour=60, endpoint_or_path="fixtures/m2/simulated-creator-restock.json",
        )
        cfg_b = workbench.default_scout_config("creator", restock_src["source_id"])
        cfg_b["source"]["operator_file"] = "fixtures/m2/simulated-creator-restock.json"
        cfg_b["implementation"]["fields"] = [
            {"name": "负责人", "requirement": "必填"}, {"name": "实施范围", "requirement": "必填"},
            {"name": "计划交付日", "requirement": "必填"}, {"name": "财务复核单号", "requirement": "必填"},
        ]
        cfg_b["delivery"]["fields"] = [
            {"name": "交付物说明", "requirement": "必填"}, {"name": "实际交付日", "requirement": "必填"},
            {"name": "验收结果", "requirement": "必填"}, {"name": "质检报告编号", "requirement": "必填"},
        ]
        scout_b = self.wb.create_scout(name="末轮博主 Scout", path_type="creator", config=cfg_b)
        run_b = self.wb.start_run(
            scout_b["scout_id"], observed_at="2026-12-01T08:00:00Z", evaluated_at="2026-12-01T09:00:00Z", sync=True
        )
        resolved = self.resolver.resolve(run_b["run_id"], "sim-creator-a")
        asm = self.assess.save_assessment(
            candidate=resolved.candidate, context=resolved.context, scenario_kind="baseline", scenario_name="首批+补货基准"
        )
        opp = asm["opportunity_key"]
        fb = asm["result"]["cost_breakdown"]["first_batch"]
        rs = asm["result"]["cost_breakdown"]["restock"]
        task, _ = self.fs.open_validation_from_run(
            run_b["run_id"], "sim-creator-a", owner="ops", question="x",
            opened_at="2026-12-01T10:00:00Z", due_at="2026-12-20T10:00:00Z",
        )
        org = json.loads(task["payer_keys"])[0]
        for ev in (
            {"event_id": "fin-c", "type": "buyer_confirmation", "at": "2026-12-01T10:30:00Z", "by": "c", "role": "buyer",
             "organization": org, "spec": "马克杯", "quantity": 500, "evidence_ref": "dm://s"},
            {"event_id": "fin-q", "type": "quote", "at": "2026-12-01T11:00:00Z", "by": "f", "role": "supplier",
             "supplier": "F", "spec": "马克杯", "quantity": 500, "unit_price": 9.0, "currency": "USD",
             "delivery_terms": "DDP", "evidence_ref": "q://x"},
            {"event_id": "fin-a", "type": "advance", "at": "2026-12-01T11:30:00Z", "by": "c", "role": "buyer",
             "organization": org, "quote_event_id": "fin-q", "action": "trial_order", "evidence_ref": "dm://a"},
        ):
            self.fs.record_validation_event(task["task_id"], ev, recorded_at=ev["at"])

        # 实施（带自定义必填「财务复核单号」）
        self.hs.start_implementation(
            opp, data_class="simulated", scout_id=scout_b["scout_id"], version_id=run_b["version_id"],
            owner="ops-team", confirmed_scope="首批 500 + 补货 800", planned_delivery_date="2026-12-28",
            assessment_id=asm["assessment_id"], at="2026-12-02T09:00:00Z",
            field_values={"财务复核单号": "FR-9001"},
        )
        # 拒收 → 整改 → 复验通过
        self.hs.record_delivery(
            opp, data_class="simulated", deliverables="首批 500 件", actual_delivery_date="2026-12-20",
            acceptance_result="rejected", acceptance_evidence_ref="pod://rej-1", recorded_by="ops-d",
            at="2026-12-20T16:00:00Z", acceptance_note="包装破损 30 件", field_values={"质检报告编号": "QC-001（不合格）"},
        )
        self.hs.start_rework(
            opp, data_class="simulated", reason="包装破损 30 件", corrective_plan="更换纸箱加固托盘",
            recorded_by="ops-d", at="2026-12-21T09:00:00Z",
        )
        self.hs.record_delivery(
            opp, data_class="simulated", deliverables="首批 500 件（整改后）", actual_delivery_date="2026-12-24",
            acceptance_result="accepted", acceptance_evidence_ref="pod://acc-2", recorded_by="ops-d",
            at="2026-12-24T16:00:00Z", field_values={"质检报告编号": "QC-002（合格）"},
        )
        # 首批实际：人工 12h × 16.5 = 198，与基准人工一致 → 余量/人工差 0
        self.hs.record_actuals(
            opp, data_class="simulated", currency=asm["currency"], period=asm["period"], revenue=fb["revenue"],
            quantities={"delivered": fb["quantities"]["delivered"], "production_quantity": fb["quantities"]["production_quantity"]},
            items=fb["items"], labor_hours=fb["labor_hours"], labor_hourly_rate=fb["unit_rates"]["labor_hourly_rate"],
            recorded_by="ops-f", evidence_ref="ledger://fin-first", at="2026-12-25T10:00:00Z",
        )
        # 补货实际：数量与基准相同（余量/数量差 0），人工多 2h 且金额按 工时×时薪 勾稽一致
        act_r = dict(rs["items"])
        act_r["labor_cost"] = (rs["labor_hours"] + 2) * rs["labor_hourly_rate"]
        self.hs.record_actuals(
            opp, data_class="simulated", scope="restock", currency=asm["currency"], period=f"{asm['period']} · 补货",
            revenue=rs["revenue"], quantities={"quantity": rs["quantity"]}, items=act_r,
            labor_hours=rs["labor_hours"] + 2, labor_hourly_rate=rs["labor_hourly_rate"],
            recorded_by="ops-f", evidence_ref="ledger://fin-restock", at="2026-12-25T11:00:00Z",
        )
        actuals = self.hs.list_actuals(opp, data_class="simulated")
        self.assertEqual(sorted(a["scope"] for a in actuals), ["primary", "restock"])
        first_id = next(a["actual_id"] for a in actuals if a["scope"] == "primary")
        restock_id = next(a["actual_id"] for a in actuals if a["scope"] == "restock")

        # 实际与预计相同时差额为 0：首批（数量、成本全部与基准一致）与补货（数量相同）均不得出现非零残差
        cmp_first = self.hs.compare_actual_vs_estimate(opp, data_class="simulated", actual_id=first_id)
        self.assertAlmostEqual(cmp_first["summary"]["net_delta"], 0.0, places=6)
        for q in cmp_first["quantity_variances"]:
            self.assertAlmostEqual(q["delta"], 0.0, places=6, msg=q["key"])
        self.assertAlmostEqual(cmp_first["explanation"]["residual"], 0.0, places=6)
        cmp_restock = self.hs.compare_actual_vs_estimate(opp, data_class="simulated", actual_id=restock_id)
        self.assertEqual(cmp_restock["quantity_variances"][0]["delta"], 0.0)        # 补货数量 = 基准
        self.assertAlmostEqual(cmp_restock["explanation"]["residual"], 0.0, places=6)
        self.assertAlmostEqual(cmp_restock["labor_variance"]["cost_delta"], 2 * rs["labor_hourly_rate"], places=6)  # 仅人工多 2h

        # 人工勾稽矛盾（88 ≠ 12 × 16.5 = 198）→ 阻断并提示校对/拆其他成本
        with self.assertRaisesRegex(FollowError, "人工成本勾稽不一致.*88.*12.*16\.5.*198"):
            self.hs.record_actuals(
                opp, data_class="simulated", currency=asm["currency"], period=asm["period"], revenue=fb["revenue"],
                quantities={"delivered": fb["quantities"]["delivered"], "production_quantity": fb["quantities"]["production_quantity"]},
                items={**fb["items"], "labor_cost": 88.0}, labor_hours=12.0, labor_hourly_rate=16.5,
                recorded_by="ops-f", evidence_ref="ledger://bad",
            )
        # 差额拆到「其他固定费用」、人工金额按 工时×时薪 勾稽填（与基准一致）→ 可入库，解释完整且不出现虚假解释率
        other = fb["items"].get("other_fixed_cost", 0.0)
        est_hours, est_rate = fb["labor_hours"], fb["unit_rates"]["labor_hourly_rate"]
        self.hs.record_actuals(
            opp, data_class="simulated", currency=asm["currency"], period=asm["period"], revenue=fb["revenue"],
            quantities={"delivered": fb["quantities"]["delivered"], "production_quantity": fb["quantities"]["production_quantity"]},
            items={**fb["items"], "labor_cost": est_hours * est_rate, "other_fixed_cost": other + 10.0},
            labor_hours=est_hours, labor_hourly_rate=est_rate, recorded_by="ops-f", evidence_ref="ledger://split",
            at="2026-12-26T10:00:00Z",
        )
        split = next(a for a in self.hs.list_actuals(opp, data_class="simulated") if a["evidence_ref"] == "ledger://split")
        cmp_split = self.hs.compare_actual_vs_estimate(opp, data_class="simulated", actual_id=split["actual_id"])
        self.assertTrue(cmp_split["reconciliation_ok"])
        self.assertTrue(cmp_split["explanation"]["fully_explained"])
        self.assertAlmostEqual(cmp_split["labor_variance"]["cost_delta"], 0.0, places=6)
        self.assertLessEqual(abs(cmp_split["explanation"]["explained_ratio"]), 1.0 + 1e-9)

        # 归属校验：别的商机的 actual_id 不可用于本商机
        scout_p, run_p = self._run_procurement()
        item_p = next(it for it in run_p["items"] if it["final_outcome"] == "pass")
        asm_p = self._save_modelled_procurement_assessment(run_p, item_p)
        self._validate_item(
            run_p, item_p, prefix="othr", confirm_at="2026-12-01T10:30:00Z", quote_at="2026-12-01T11:00:00Z",
            advance_at="2026-12-01T11:30:00Z", advance_recorded_at="2026-12-01T11:35:00Z",
        )
        canon_p = webfollow.canonical_opportunity(run_p, item_p)
        self.hs.start_implementation(
            canon_p["opportunity_key"], data_class="simulated", scout_id=scout_p["scout_id"],
            version_id=run_p["version_id"], owner="x", confirmed_scope="x", planned_delivery_date="2026-12-28",
            assessment_id=asm_p["assessment_id"], at="2026-12-02T09:00:00Z",
        )
        self.hs.record_delivery(
            canon_p["opportunity_key"], data_class="simulated", deliverables="x", actual_delivery_date="2026-12-20",
            acceptance_result="accepted", acceptance_evidence_ref="pod://p", recorded_by="x", at="2026-12-20T16:00:00Z",
        )
        bd_p = asm_p["result"]["cost_breakdown"]
        self.hs.record_actuals(
            canon_p["opportunity_key"], data_class="simulated", currency="USD", period=asm_p["period"], revenue=bd_p["revenue"],
            quantities={"buyer_quantity": 200, "sellable": 200, "purchase_quantity": 200, "leftover_not_counted": 0},
            items=bd_p["items"], labor_hours=bd_p["labor_hours"], recorded_by="x", evidence_ref="ledger://p",
        )
        other_actual = self.hs.list_actuals(canon_p["opportunity_key"], data_class="simulated")[0]
        with self.assertRaisesRegex(FollowError, "不属于商机"):
            self.hs.compare_actual_vs_estimate(opp, data_class="simulated", actual_id=other_actual["actual_id"])

        # ---- 正常 GET：两个入口（商机跟进页、运行商机页）均可见历史、时间线、自定义字段；可切 actual_id
        server = webfollow_ui.open_follow_server(0, self.fs, handover_store=self.hs, default_mode="simulated")
        base = f"http://127.0.0.1:{server.server_address[1]}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            opp_enc = webfollow_ui._enc(opp)
            follow_urls = [
                f"{base}/opportunities/{opp_enc}/followup?data_class=simulated",
                f"{base}/runs/{run_b['run_id']}/items/sim-creator-a/follow",
            ]
            for url in follow_urls:
                st, _, html = _http(url)
                self.assertEqual(st, 200, msg=url)
                # 历史：3 笔实际收益（首批、补货、拆分）全部列出，含周期/凭据/口径
                self.assertIn("实际收益记录（全部）", html)
                self.assertIn("ledger://fin-first", html)
                self.assertIn("ledger://fin-restock", html)
                self.assertIn("ledger://split", html)
                self.assertIn("补货", html)
                for aid in (first_id, restock_id):
                    self.assertIn(aid, html)
                # 时间线：实施（含财务复核单号）→ 交付拒收（理由/凭据/质检报告）→ 整改 → 复验通过
                self.assertIn("交接时间线", html)
                self.assertIn("FR-9001", html)
                self.assertIn("rejected", html)
                self.assertIn("包装破损 30 件", html)
                self.assertIn("pod://rej-1", html)
                self.assertIn("QC-001（不合格）", html)
                self.assertIn("更换纸箱加固托盘", html)
                self.assertIn("pod://acc-2", html)
                self.assertIn("QC-002（合格）", html)
                self.assertIn("第 1 轮", html)
                self.assertIn("第 2 轮", html)
                self.assertIn("当时必填字段：负责人、实施范围、计划交付日、财务复核单号", html)
                # 表单：不预填事实；负责人来自 Scout 配置（博主 Scout 未配 default_owner 则为空）；日期以今天为下限
                for pat in ('value="2026-12-27"', 'value="2026-12-28"', 'value="2027-01-15', 'value="ops-delivery"',
                            'value="ops-lead"', 'value="ops-account"', '按买家确认规格与有效报价执行首批交付',
                            '首单验收完成，跟进二次复购', 'value="ops-user"', 'value="mail://evidence-ref"'):
                    self.assertNotIn(pat, html)
                m = re.search(r'<input name="maintenance_owner"([^>]*)>', html)
                self.assertIsNotNone(m)
                self.assertNotIn("value=", m.group(1))
                self.assertIn("required", m.group(1))
                self.assertIn(f'min="{webfollow.utc_now()[:10]}', html)

            # 切换 actual_id：查看补货那一笔 → 对比区显示补货口径；越界 id → 回显错误
            sep = "&" if "?" in follow_urls[0] else "?"
            st, _, html = _http(f"{follow_urls[0]}{sep}actual_id={restock_id}")
            self.assertEqual(st, 200)
            self.assertIn("补货数量", html)
            self.assertIn("当前查看", html)
            st, _, html = _http(f"{follow_urls[0]}{sep}actual_id={other_actual['actual_id']}")
            self.assertEqual(st, 200)
            self.assertIn("不属于商机", html)   # 越界：错误可见，不静默

            # 商机跟进页（实施表单）负责人带入 Scout 配置 default_owner
            item_p_enc = webfollow_ui._enc(item_p["item_key"])
            # 采购 Scout 配了 default_owner=ops-team：未启动实施的表单应带入
            # （opp_p 已启动实施，这里用运行商机页检查另一条未启动商机）
            item_p2 = [it for it in run_p["items"] if it["final_outcome"] == "pass"][1]
            self._save_modelled_procurement_assessment(run_p, item_p2)
            self._validate_item(
                run_p, item_p2, prefix="owr", confirm_at="2026-12-01T10:30:00Z", quote_at="2026-12-01T11:00:00Z",
                advance_at="2026-12-01T11:30:00Z", advance_recorded_at="2026-12-01T11:35:00Z",
            )
            st, _, html = _http(f"{base}/runs/{run_p['run_id']}/items/{webfollow_ui._enc(item_p2['item_key'])}/follow")
            self.assertEqual(st, 200)
            m = re.search(r'<input name="owner"([^>]*)>', html)
            self.assertIn('value="ops-team"', m.group(1))   # 来自 Scout 配置，非虚构
            self.assertNotIn('value="ops-delivery"', html)
        finally:
            server.shutdown()
            server.server_close()

    def test_w5_regression_zero_hours_with_labor_cost_is_blocked(self):
        """定点回归：0 工时、时薪空、人工成本 30 不得入库（否则基准 8h×15=120 会显示贡献 120 与 133% 解释率）。"""

        scout, run = self._run_procurement()
        item = next(it for it in run["items"] if it["final_outcome"] == "pass")
        asm = self._save_modelled_procurement_assessment(run, item)
        self._validate_item(
            run, item, prefix="zh", confirm_at="2026-12-01T10:30:00Z", quote_at="2026-12-01T11:00:00Z",
            advance_at="2026-12-01T11:30:00Z", advance_recorded_at="2026-12-01T11:35:00Z",
        )
        canon = webfollow.canonical_opportunity(run, item)
        opp = canon["opportunity_key"]
        self.hs.start_implementation(
            opp, data_class="simulated", scout_id=scout["scout_id"], version_id=run["version_id"],
            owner="x", confirmed_scope="x", planned_delivery_date="2026-12-28", assessment_id=asm["assessment_id"],
            at="2026-12-02T09:00:00Z",
        )
        self.hs.record_delivery(
            opp, data_class="simulated", deliverables="x", actual_delivery_date="2026-12-20",
            acceptance_result="accepted", acceptance_evidence_ref="pod://zh", recorded_by="x", at="2026-12-20T16:00:00Z",
        )
        bd = asm["result"]["cost_breakdown"]
        self.assertEqual((bd["labor_hours"], bd["unit_rates"]["labor_hourly_rate"]), (12.0, 6.5))  # 基准 12h×6.5
        qty = {"buyer_quantity": 200, "sellable": 200, "purchase_quantity": 200, "leftover_not_counted": 0}

        def try_record(items, hours, rate=None):
            return self.hs.record_actuals(
                opp, data_class="simulated", currency="USD", period=asm["period"], revenue=bd["revenue"],
                quantities=qty, items=items, labor_hours=hours, labor_hourly_rate=rate,
                recorded_by="x", evidence_ref="ledger://zh",
            )

        # 矛盾输入：0 工时 + 时薪空 + 人工成本 30 → 阻断，并清楚说明如何归因
        with self.assertRaisesRegex(FollowError, "人工小时为 0.*人工成本为 30.*其他固定费用"):
            try_record({**bd["items"], "labor_cost": 30.0}, 0.0, None)
        self.assertEqual(self.hs.list_actuals(opp, data_class="simulated"), [])  # 未入库

        # 同样矛盾：0 工时 + 给了时薪 + 有成本 → 阻断（勾稽 0 ≠ 30）
        with self.assertRaisesRegex(FollowError, "人工成本勾稽不一致"):
            try_record({**bd["items"], "labor_cost": 30.0}, 0.0, 15.0)

        # 正确归因：非工时计价的人工支出放进其他固定费用、人工成本 0 → 可入库且解释完整
        self.hs.record_actuals(
            opp, data_class="simulated", currency="USD", period=asm["period"], revenue=bd["revenue"], quantities=qty,
            items={**bd["items"], "labor_cost": 0.0, "other_fixed_cost": bd["items"]["other_fixed_cost"] + 30.0},
            labor_hours=0.0, recorded_by="x", evidence_ref="ledger://zh-split",
        )
        cmp = self.hs.compare_actual_vs_estimate(opp, data_class="simulated")
        exp = cmp["explanation"]
        self.assertTrue(exp["fully_explained"])
        self.assertAlmostEqual(exp["residual"], 0.0, places=6)
        # 人工少花 78（基准 12h×6.5）→ 对净收益 +78；拆出的 30 是成本 → 对净收益 −30；合计 +48，残差 0
        self.assertAlmostEqual(cmp["labor_variance"]["cost_delta"], -bd["items"]["labor_cost"], places=6)
        self.assertAlmostEqual(-cmp["labor_variance"]["cost_delta"], 78.0, places=6)
        self.assertAlmostEqual(exp["fixed_and_tax_delta"], -30.0, places=6)
        self.assertAlmostEqual(
            exp["volume_effect"] + exp["rate_effect"] + exp["fixed_and_tax_delta"] + exp["residual"],
            cmp["summary"]["net_delta"], places=4,
        )
        self.assertAlmostEqual(cmp["summary"]["net_delta"], bd["items"]["labor_cost"] - 30.0, places=6)  # +48
        self.assertLessEqual(abs(exp["explained_ratio"]), 1.0 + 1e-9)

    # ---------------------------------------------------------------- 同一秒内连续登记的顺序（M7-C4 R28 / R29 / R32）

    def _pin_same_second(self, actual_ids: list[str], at: str):
        """登记走默认时钟并钉在同一秒，actual_id 按给定顺序出现。

        复现 HTTP 连续登记：时刻取 utc_now()（只到秒），actual_id 随机，其字典序与登记先后无关。
        """

        real_new_id = webfollow_w5.new_id
        given = iter(actual_ids)
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch("pigsy_scout.webfollow_w5.utc_now", return_value=at))
        stack.enter_context(mock.patch.object(
            webfollow_w5, "new_id",
            new=lambda prefix: next(given) if prefix == "act" else real_new_id(prefix),
        ))
        return stack

    def _delivered_procurement(self, *, prefix: str) -> tuple[dict, str]:
        """采购路径：已验证 → 已启动实施 → 已交付，可登记实际收益；返回 (基准评估, 商机规范键)。"""

        scout, run = self._run_procurement()
        item = next(it for it in run["items"] if it["final_outcome"] == "pass")
        asm = self._save_modelled_procurement_assessment(run, item)
        self._validate_item(
            run, item, prefix=prefix, confirm_at="2026-12-01T10:30:00Z", quote_at="2026-12-01T11:00:00Z",
            advance_at="2026-12-01T11:30:00Z", advance_recorded_at="2026-12-01T11:35:00Z",
        )
        opp = webfollow.canonical_opportunity(run, item)["opportunity_key"]
        self.hs.start_implementation(
            opp, data_class="simulated", scout_id=scout["scout_id"], version_id=run["version_id"],
            owner="ops", confirmed_scope="200 件 DDP UK", planned_delivery_date="2026-12-28",
            assessment_id=asm["assessment_id"], at="2026-12-02T09:00:00Z",
        )
        self.hs.record_delivery(
            opp, data_class="simulated", deliverables="200 件", actual_delivery_date="2026-12-20",
            acceptance_result="accepted", acceptance_evidence_ref=f"pod://{prefix}", recorded_by="ops",
            at="2026-12-20T16:00:00Z",
        )
        return asm, opp

    def _delivered_creator_with_restock(self) -> tuple[dict, str]:
        """博主路径：基准估算同时冻结首批与补货；已验证 → 已启动实施 → 已交付。返回 (评估, 商机规范键)。"""

        restock_src = self.wb.create_source(
            name="同秒登记补货样本源", connector="operator", access_mode="operator_file",
            description="带补货情景的模拟博主输入", data_scope="simulated", auth_subject="simulated",
            allowed_purposes=["creator_scouting"], usage_policy="allowed", auth_note="测试专用",
            rate_limit_per_hour=60, endpoint_or_path="fixtures/m2/simulated-creator-restock.json",
        )
        cfg = workbench.default_scout_config("creator", restock_src["source_id"])
        cfg["source"]["operator_file"] = "fixtures/m2/simulated-creator-restock.json"
        scout = self.wb.create_scout(name="W5 同秒登记 Scout", path_type="creator", config=cfg)
        run = self.wb.start_run(
            scout["scout_id"], observed_at="2026-12-01T08:00:00Z", evaluated_at="2026-12-01T09:00:00Z", sync=True
        )
        resolved = self.resolver.resolve(run["run_id"], "sim-creator-a")
        asm = self.assess.save_assessment(
            candidate=resolved.candidate, context=resolved.context, scenario_kind="baseline", scenario_name="首批 + 补货基准"
        )
        opp_key = asm["opportunity_key"]
        task, _ = self.fs.open_validation_from_run(
            run["run_id"], "sim-creator-a", owner="ops", question="同秒登记链路验证",
            opened_at="2026-12-01T10:00:00Z", due_at="2026-12-20T10:00:00Z",
        )
        org = json.loads(task["payer_keys"])[0]
        for ev in (
            {"event_id": "ssc-c", "type": "buyer_confirmation", "at": "2026-12-01T10:30:00Z", "by": "creator", "role": "buyer",
             "organization": org, "spec": "联名马克杯", "quantity": 500, "evidence_ref": "dm://spec"},
            {"event_id": "ssc-q", "type": "quote", "at": "2026-12-01T11:00:00Z", "by": "factory", "role": "supplier",
             "supplier": "Sim Factory", "spec": "联名马克杯", "quantity": 500, "unit_price": 9.0, "currency": "USD",
             "delivery_terms": "DDP", "evidence_ref": "quote://ssc"},
            {"event_id": "ssc-adv", "type": "advance", "at": "2026-12-01T11:30:00Z", "by": "creator", "role": "buyer",
             "organization": org, "quote_event_id": "ssc-q", "action": "trial_order", "evidence_ref": "dm://adv"},
        ):
            self.fs.record_validation_event(task["task_id"], ev, recorded_at=ev["at"])
        self.hs.start_implementation(
            opp_key, data_class="simulated", scout_id=scout["scout_id"], version_id=run["version_id"],
            owner="ops", confirmed_scope="首批 500 件 + 补货", planned_delivery_date="2026-12-28",
            assessment_id=asm["assessment_id"], at="2026-12-02T09:00:00Z",
        )
        self.hs.record_delivery(
            opp_key, data_class="simulated", deliverables="首批 500 件", actual_delivery_date="2026-12-20",
            acceptance_result="accepted", acceptance_evidence_ref="pod://ssc", recorded_by="ops", at="2026-12-20T16:00:00Z",
        )
        return asm, opp_key

    def test_w5_same_second_consecutive_actuals_follow_insertion_order(self):
        """定点回归（M7-C4 R28 / R29）：同一秒内连续登记两条，历史新的在前，默认对照取后登记的一条。

        recorded_at 只到秒、actual_id 是随机串；这里让先登记的 ID 字典序更大，按 ID 排序会得到相反的顺序。
        """

        asm, opp = self._delivered_procurement(prefix="ss")
        bd = asm["result"]["cost_breakdown"]
        qty = {"buyer_quantity": 200, "sellable": 200, "purchase_quantity": 200, "leftover_not_counted": 0}

        def record(ref: str, revenue: float) -> dict:
            return self.hs.record_actuals(
                opp, data_class="simulated", currency="USD", period=asm["period"], revenue=revenue,
                quantities=qty, items=bd["items"], labor_hours=bd["labor_hours"],
                recorded_by="ops-fin", evidence_ref=ref,
            )

        with self._pin_same_second(["act_f000000000000", "act_000000000000"], "2026-12-29T10:00:00Z"):
            first = record("ledger://ss-first", bd["revenue"])
            second = record("ledger://ss-second", bd["revenue"] + 400.0)
        # 前提成立：两条登记在同一秒，ID 顺序与登记先后相反
        self.assertEqual([a["recorded_at"] for a in (first, second)], ["2026-12-29T10:00:00Z"] * 2)
        self.assertGreater(first["actual_id"], second["actual_id"])

        newest_first = ["ledger://ss-second", "ledger://ss-first"]
        self.assertEqual([a["evidence_ref"] for a in self.hs.list_actuals(opp, data_class="simulated")], newest_first)

        # 默认对照 = 后登记的一条；指定另一条时实际值取自那一条
        cmp = self.hs.compare_actual_vs_estimate(opp, data_class="simulated")
        self.assertEqual((cmp["actual_id"], cmp["actual_evidence_ref"]), (second["actual_id"], "ledger://ss-second"))
        self.assertAlmostEqual(cmp["summary"]["actual_revenue"], bd["revenue"] + 400.0, places=6)
        cmp_first = self.hs.compare_actual_vs_estimate(opp, data_class="simulated", actual_id=first["actual_id"])
        self.assertEqual(cmp_first["actual_id"], first["actual_id"])
        self.assertAlmostEqual(cmp_first["summary"]["actual_revenue"], bd["revenue"], places=6)

        # 事件按插入顺序（旧的在前），与实际收支的登记先后一致
        events = self.hs.get_handover(opp, data_class="simulated")["events"]
        self.assertEqual(
            [e["event_type"] for e in events],
            ["implementation_started", "delivery_recorded", "actuals_recorded", "actuals_recorded"],
        )
        self.assertEqual([e["payload"]["actual_id"] for e in events[2:]], [first["actual_id"], second["actual_id"]])

        # 重开库后顺序不变（不依赖内存状态），重复读取结果相同
        reopened = HandoverStore(self.db_path, follow_store=self.fs, assessment_store=self.assess, workbench=self.wb)
        for _ in range(2):
            self.assertEqual([a["evidence_ref"] for a in reopened.list_actuals(opp, data_class="simulated")], newest_first)
            self.assertEqual(reopened.compare_actual_vs_estimate(opp, data_class="simulated")["actual_id"], second["actual_id"])

    def test_w5_same_second_restock_and_first_batch_kept_apart_in_order(self):
        """定点回归（M7-C4 R32）：首批、补货在同一秒内连续登记，历史按登记先后；默认对照取最后登记的口径，各口径不串。"""

        asm, opp_key = self._delivered_creator_with_restock()
        fb = asm["result"]["cost_breakdown"]["first_batch"]
        rs = asm["result"]["cost_breakdown"]["restock"]

        def record_primary(ref: str, revenue: float) -> dict:
            return self.hs.record_actuals(
                opp_key, data_class="simulated", currency=asm["currency"], period=asm["period"], revenue=revenue,
                quantities={"delivered": fb["quantities"]["delivered"], "production_quantity": fb["quantities"]["production_quantity"]},
                items=fb["items"], labor_hours=fb["labor_hours"], recorded_by="ops-fin", evidence_ref=ref,
            )

        # 首批 → 补货 → 首批更正，三次都落在同一秒，ID 逐次变小
        with self._pin_same_second(["act_f000000000000", "act_500000000000", "act_000000000000"], "2026-12-21T10:00:00Z"):
            p1 = record_primary("ledger://ss-first", fb["revenue"])
            restock = self.hs.record_actuals(
                opp_key, data_class="simulated", scope="restock", currency=asm["currency"], period=f"{asm['period']} · 补货",
                revenue=rs["revenue"], quantities={"quantity": rs["quantity"]}, items=rs["items"],
                labor_hours=rs["labor_hours"], recorded_by="ops-fin", evidence_ref="ledger://ss-restock",
            )
            p2 = record_primary("ledger://ss-first-corrected", fb["revenue"] + 300.0)

        actuals = self.hs.list_actuals(opp_key, data_class="simulated")
        self.assertEqual(len({a["recorded_at"] for a in actuals}), 1)
        self.assertEqual(
            [(a["scope"], a["evidence_ref"]) for a in actuals],
            [("primary", "ledger://ss-first-corrected"), ("restock", "ledger://ss-restock"), ("primary", "ledger://ss-first")],
        )

        # 默认对照 = 最后登记的那条（首批口径），实际值取自它
        cmp = self.hs.compare_actual_vs_estimate(opp_key, data_class="simulated")
        self.assertEqual((cmp["scope"], cmp["actual_id"]), ("primary", p2["actual_id"]))
        self.assertAlmostEqual(cmp["summary"]["actual_revenue"], fb["revenue"] + 300.0, places=6)
        self.assertAlmostEqual(cmp["summary"]["net_delta"], 300.0, places=6)

        # 补货那条按补货口径单独对照：只比补货的四项成本
        cmp_r = self.hs.compare_actual_vs_estimate(opp_key, data_class="simulated", actual_id=restock["actual_id"])
        self.assertEqual((cmp_r["scope"], cmp_r["period"]), ("restock", f"{asm['period']} · 补货"))
        self.assertEqual(
            [i["key"] for i in cmp_r["line_items"]], ["revenue", "production_cost", "fulfillment_cost", "tax_cost", "labor_cost"]
        )
        self.assertAlmostEqual(cmp_r["summary"]["net_delta"], 0.0, places=6)

        # 最早登记的那条仍在，指定它时按首批口径对照，不受后两条影响
        cmp_p1 = self.hs.compare_actual_vs_estimate(opp_key, data_class="simulated", actual_id=p1["actual_id"])
        self.assertEqual((cmp_p1["scope"], cmp_p1["actual_evidence_ref"]), ("primary", "ledger://ss-first"))
        self.assertAlmostEqual(cmp_p1["summary"]["net_delta"], 0.0, places=6)

        # 事件：启动 → 交付 → 三次登记，顺序与登记先后一致
        events = self.hs.get_handover(opp_key, data_class="simulated")["events"]
        self.assertEqual(
            [e["event_type"] for e in events],
            ["implementation_started", "delivery_recorded", "actuals_recorded", "actuals_recorded", "actuals_recorded"],
        )
        self.assertEqual(
            [e["payload"]["actual_id"] for e in events[2:]], [p1["actual_id"], restock["actual_id"], p2["actual_id"]]
        )

    def test_w5_actuals_order_across_seconds_and_without_registration_event(self):
        """插入顺序只在同一秒内定先后；跨秒仍按登记时刻。没有登记事件的记录不丢，同秒内排在有事件的之后。"""

        asm, opp = self._delivered_procurement(prefix="so")
        bd = asm["result"]["cost_breakdown"]
        qty = {"buyer_quantity": 200, "sellable": 200, "purchase_quantity": 200, "leftover_not_counted": 0}

        def record(ref: str, at: str) -> dict:
            return self.hs.record_actuals(
                opp, data_class="simulated", currency="USD", period=asm["period"], revenue=bd["revenue"],
                quantities=qty, items=bd["items"], labor_hours=bd["labor_hours"],
                recorded_by="ops-fin", evidence_ref=ref, at=at,
            )

        # 先登记的时刻反而更晚：跨秒由登记时刻决定，后登记的那条不因“插入更晚”排到前面
        later_time = record("ledger://so-later-time", "2026-12-29T10:00:05Z")
        record("ledger://so-earlier-time", "2026-12-29T10:00:00Z")

        # 不是经 record_actuals 写入的记录（没有 actuals_recorded 事件），与上面较晚的那条同一秒
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO webfollow_actuals (actual_id, handover_id, opportunity_key, data_class, scope, currency, period,"
                " revenue, quantities_json, items_json, labor_hours, total_cost, net, recorded_by, evidence_ref, note,"
                " recorded_at, actual_sha256) VALUES (?, ?, ?, 'simulated', 'primary', 'USD', ?, 0, '{}', '{}', 0, 0, 0,"
                " 'ops-fin', ?, '', ?, 'untracked')",
                ("act_800000000000", later_time["handover_id"], opp, asm["period"], "ledger://so-untracked",
                 later_time["recorded_at"]),
            )

        self.assertEqual(
            [a["evidence_ref"] for a in self.hs.list_actuals(opp, data_class="simulated")],
            ["ledger://so-later-time", "ledger://so-untracked", "ledger://so-earlier-time"],
        )


if __name__ == "__main__":
    unittest.main()
