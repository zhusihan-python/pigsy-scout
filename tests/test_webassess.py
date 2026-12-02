"""W3.1 / W3.2 收益评估组件、冻结证据解析、W4/W5 商机键对齐与条目嵌入回归测试。

所有测试均在 tempfile.TemporaryDirectory 中建库，绝不写入 data/ 或修改历史运营库。
区分模拟样本（simulated / replay）与本机真实运营记录（operational，只读读取、写入隔离在临时目录）。
"""

from __future__ import annotations

from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit

from pigsy_scout import cli, creator, forum_workbench, ranking, workbench
from pigsy_scout import webassess, webassess_ui, webfollow, webviews

PROJECT_DIR = Path(__file__).resolve().parent.parent
FTS_FIXTURE = PROJECT_DIR / "fixtures" / "fts-2026-11-30.json"
PROC_BASE = PROJECT_DIR / "fixtures" / "m2" / "simulated-procurement-base.json"
CREATOR_BASE = PROJECT_DIR / "fixtures" / "m2" / "simulated-creator-base.json"
CREATOR_RESTOCK = PROJECT_DIR / "fixtures" / "m2" / "simulated-creator-restock.json"
PROC_CONFIG = PROJECT_DIR / "configs" / "rank-procurement.json"
CREATOR_CONFIG = PROJECT_DIR / "configs" / "rank-creator.json"


class FormExtractor(HTMLParser):
    """提取指定 HTML <form> 中浏览器会提交的全部默认字段值（input / select / checkbox）。"""

    def __init__(self, target_action_suffix: str):
        super().__init__()
        self.target = target_action_suffix
        self.in_form = False
        self.cur_select: str | None = None
        self.select_first: str | None = None
        self.select_selected: str | None = None
        self.fields: dict[str, str] = {}
        self.found_action: str | None = None

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "form":
            action = attr.get("action", "")
            if action.endswith(self.target):
                self.in_form = True
                self.found_action = action
        elif self.in_form and tag == "input":
            name = attr.get("name")
            if not name:
                return
            itype = (attr.get("type") or "text").lower()
            if itype == "checkbox":
                if "checked" in attr:
                    self.fields[name] = attr.get("value", "on")
            else:
                self.fields[name] = attr.get("value", "")
        elif self.in_form and tag == "select":
            self.cur_select = attr.get("name")
            self.select_first = None
            self.select_selected = None
        elif self.in_form and tag == "option" and self.cur_select:
            if "disabled" in attr:
                return
            val = attr.get("value", "")
            if self.select_first is None:
                self.select_first = val
            if "selected" in attr:
                self.select_selected = val

    def handle_endtag(self, tag):
        if tag == "select" and self.in_form and self.cur_select:
            val = self.select_selected if self.select_selected is not None else (self.select_first or "")
            self.fields[self.cur_select] = val
            self.cur_select = None
        elif tag == "form" and self.in_form:
            self.in_form = False


def extract_form(html: str, action_suffix: str) -> tuple[str, dict[str, str]]:
    parser = FormExtractor(action_suffix)
    parser.feed(html)
    if parser.found_action is None:
        raise AssertionError(f"未在 HTML 中找到以 {action_suffix!r} 结尾的表单")
    return parser.found_action, parser.fields


def run_cli_json(args: list[str]) -> dict:
    import io
    from contextlib import redirect_stdout, redirect_stderr

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(args)
    if code != 0:
        raise AssertionError(f"CLI exit {code}: {err.getvalue()}")
    return json.loads(out.getvalue())


class TestProcurementFrozenBindingCliParityAndEmbeddedFlow(unittest.TestCase):
    """W3.1：采购冻结指纹绑定、未绑定按缺项不默认 explicit_request=True/reported、CLI 一致与条目嵌入闭环。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_dir = Path(self.tmp.name)
        self.wb = workbench.WorkbenchStore(
            self.tmp_dir / "workbench.sqlite",
            PROJECT_DIR,
            extra_roots=(self.tmp_dir,),
        )
        self.assess_store = webassess.AssessmentStore(self.tmp_dir / "workbench.sqlite")
        self.resolver = webassess.WorkbenchResolver(self.wb)
        self.router = webassess_ui.AssessmentRouter(self.assess_store, self.resolver)

        # 复制经济样本到临时目录并经 freeze_procurement_inputs 冻结进 frozen_inputs + 绑定 sha256
        self.proc_copy = self.tmp_dir / "proc-base-copy.json"
        shutil.copy2(PROC_BASE, self.proc_copy)
        frozen_meta = webassess.freeze_procurement_inputs(self.wb, self.proc_copy)

        cfg = workbench.default_scout_config("procurement", "find-tender-replay")
        cfg["screening"]["evaluated_at"] = "2026-12-11T12:00:00Z"
        cfg["fine"]["inputs_file"] = str(self.proc_copy)
        cfg["fine"]["inputs_sha256"] = frozen_meta["inputs_sha256"]
        created = self.wb.create_scout(name="采购收益验证", path_type="procurement", config=cfg)
        self.scout_id = created["scout_id"]
        self.run_row = self.wb.start_run(
            self.scout_id,
            evaluated_at="2026-12-11T12:00:00Z",
            observed_at="2026-11-30T03:00:00Z",
            sync=True,
        )
        self.assertEqual(self.run_row["status"], "succeeded")

    def test_unverified_fine_inputs_file_never_trusted_and_missing_defaults_not_explicit_or_reported(self):
        # 模拟旧版/未绑定 inputs_sha256（或冻结原件缺失且磁盘同名文件已被替换）的采购 Scout：
        # 绝不能拿当前磁盘同名文件当旧报价，必须按缺项处理且不默认 explicit_request=True / reported！
        unfrozen_copy = self.tmp_dir / "unfrozen-proc.json"
        shutil.copy2(PROC_BASE, unfrozen_copy)
        cfg_unfrozen = workbench.default_scout_config("procurement", "find-tender-replay")
        cfg_unfrozen["screening"]["evaluated_at"] = "2026-12-11T12:00:00Z"
        cfg_unfrozen["fine"]["inputs_file"] = str(unfrozen_copy)
        sc = self.wb.create_scout(name="未冻结经济样本采购", path_type="procurement", config=cfg_unfrozen)
        # 去掉版本配置里的 inputs_sha256 模拟未冻结指纹的旧配置
        with self.wb._conn(write=True) as conn:
            row = conn.execute("SELECT config_json FROM scout_versions WHERE version_id = ?", (sc["latest_version_id"],)).fetchone()
            cfg_db = json.loads(row["config_json"])
            cfg_db["fine"].pop("inputs_sha256", None)
            conn.execute(
                "UPDATE scout_versions SET config_json = ? WHERE version_id = ?",
                (json.dumps(cfg_db, ensure_ascii=False), sc["latest_version_id"]),
            )
        run_u = self.wb.start_run(
            sc["scout_id"],
            evaluated_at="2026-12-11T12:00:00Z",
            observed_at="2026-11-30T03:00:00Z",
            sync=True,
        )
        item_key = "ocds-h6vhtk-07c5d0|EDC/2026/4493|*"
        resolved = self.resolver.resolve(run_u["run_id"], item_key)
        self.assertIsNone(resolved.candidate["procurement"])
        self.assertIsNone(resolved.candidate["demand"]["buyer_quantity"])
        # 绝不默认 explicit_request=True 或 basis='reported'
        self.assertFalse(resolved.candidate["demand"]["explicit_request"])
        self.assertEqual(resolved.candidate["demand"]["basis"], "tentative")
        self.assertIn("未绑定", resolved.context.unverified_inputs_note)

        saved = self.assess_store.save_baseline_from_resolved(resolved)
        self.assertEqual(saved["result"]["buyer_confirmation"]["status"], "not_requested")
        self.assertFalse(saved["result"]["executable"])
        self.assertGreaterEqual(len(saved["result"]["missing_items"]), 10)
        _, html = self.router.render_item_detail_slot(run_u["run_id"], item_key)
        self.assertIn('data-unverified-inputs="1"', html)

    def test_frozen_procurement_inputs_survive_disk_replacement_and_match_cli(self):
        # 篡改甚至删除磁盘上的 proc-base-copy.json 后，已冻结到 frozen_inputs 的样本仍精确可用
        self.proc_copy.write_text('{"tampered": true}', encoding="utf-8")

        cli_db = self.tmp_dir / "cli-proc.sqlite"
        import io
        from contextlib import redirect_stdout, redirect_stderr

        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            rc = cli.main([
                "run", "--config", str(PROC_CONFIG), "--db", str(cli_db),
                "--observed-at", "2026-11-30T03:00:00Z",
            ])
        self.assertEqual(rc, 0)
        cli_base = run_cli_json([
            "rank", "--config", str(PROC_CONFIG), "--db", str(cli_db),
            "--at", "2026-12-11T12:00:00Z", "--json",
        ])
        by_cid = {entry["candidate_id"]: entry for entry in cli_base["entries"]}

        mapping = [
            ("sim-road-marking-a", "ocds-h6vhtk-07c5d0|EDC/2026/4493|*", "estimable"),
            ("sim-development-partner-b", "ocds-h6vhtk-07c605|ocds-h6vhtk-07c605|*", "estimable"),
            ("sim-missing-freight-c", "ocds-h6vhtk-07c559|CAV-CP-63184|*", "pending_inputs"),
            ("sim-expired-high-margin-d", "ocds-h6vhtk-07c5ad|SBU-COFAWC-64307-KS-26|*", "gate_rejected"),
            ("sim-verify-scope-e", "ocds-h6vhtk-07c58a|ocds-h6vhtk-07c58a|*", "gate_verify"),
        ]
        for cid, item_key, expected_conclusion in mapping:
            resolved = self.resolver.resolve(self.run_row["run_id"], item_key)
            # 核对 W3 opportunity_key 与 W4 webfollow.canonical_opportunity 完全一致
            canon = webfollow.canonical_opportunity(resolved.run_meta, resolved.item_meta, evidence_rows=resolved.evidence_rows)
            self.assertEqual(resolved.opportunity_key, canon["opportunity_key"])
            self.assertIn(resolved.item_meta["round_id"], resolved.opportunity_key)
            self.assertIn(resolved.item_meta["lot_id"], resolved.opportunity_key)

            saved = self.assess_store.save_baseline_from_resolved(resolved)
            res = saved["result"]
            cli_entry = by_cid[cid]
            self.assertEqual(saved["conclusion"], expected_conclusion, cid)
            self.assertEqual(saved["source_data_class"], "replay")
            self.assertEqual(saved["data_class"], "simulated")
            self.assertEqual(res["gate"]["status"], cli_entry["gate"]["status"], cid)
            self.assertEqual(res["coarse"]["weighted"], cli_entry["coarse"]["weighted"], cid)
            self.assertEqual(res["executable"], cli_entry["executable"], cid)
            if cli_entry["model"] is None:
                self.assertIsNone(res["model"], cid)
            elif cli_entry["model"]["status"] == "modelled":
                self.assertAlmostEqual(res["model"]["scenario_mid"]["net"], cli_entry["model"]["scenario_mid"]["net"], places=6)
                self.assertAlmostEqual(res["model"]["scenario_mid"]["peak_cash"], cli_entry["model"]["scenario_mid"]["peak_cash"], places=6)
                self.assertAlmostEqual(res["model"]["scenario_mid"]["roi"], cli_entry["model"]["scenario_mid"]["roi"], places=6)
            else:
                self.assertEqual(res["model"]["missing"], cli_entry["model"]["missing"])

    def test_embedded_in_webviews_item_detail_full_form_reproduces_1062_to_minus_858_leftover_60(self):
        item_key = "ocds-h6vhtk-07c5d0|EDC/2026/4493|*"

        # 1. 从 webviews.render_run_item_detail 嵌入 W3 槽位渲染完整条目页
        st, assess_slot = self.router.render_item_detail_slot(self.run_row["run_id"], item_key)
        self.assertEqual(st, 200)
        full_page_0 = webviews.render_run_item_detail(
            self.wb, self.run_row["run_id"], item_key, assess_html=assess_slot
        )
        self.assertIn("1,062.00", full_page_0)
        self.assertIn('data-block="compatible-models"', full_page_0)
        self.assertIn('id="f-model_id"', full_page_0)
        self.assertIn('id="f-model_change_reason"', full_page_0)

        # 2. 从嵌入页提取基准保存表单（return_to="item"），POST 后回跳至条目详情页
        action_base, base_fields = extract_form(full_page_0, "/assess/baseline")
        self.assertEqual(base_fields["return_to"], "item")
        st, headers1, _ = self.router.dispatch("POST", action_base, body=urlencode(base_fields).encode("utf-8"))
        self.assertEqual(st, 303)
        loc1 = urlsplit(headers1["Location"])
        self.assertEqual(loc1.path, webassess_ui.run_item_detail_url(self.run_row["run_id"], item_key))
        active1 = parse_qs(loc1.query)["active"][0]

        # 3. 再次嵌入条目详情页，提取完整试算表单字段（模拟浏览器原样提交）
        st, slot1 = self.router.render_item_detail_slot(self.run_row["run_id"], item_key, active_id=active1)
        self.assertEqual(st, 200)
        full_page_1 = webviews.render_run_item_detail(
            self.wb, self.run_row["run_id"], item_key, assess_html=slot1
        )
        action_scen, scen_fields = extract_form(full_page_1, "/assess/scenario")
        self.assertEqual(scen_fields["return_to"], "item")
        self.assertEqual(scen_fields["purchase_quantity_mode"], "auto")
        self.assertEqual(scen_fields["proc.other_fixed_cost"], "0")
        self.assertNotIn("proc.other_fixed_cost_unknown", scen_fields)

        # 只改 MOQ=260 与说明，保留全部预填字段（含 proc.purchase_quantity=200、proc.other_fixed_cost=0）
        scen_fields["scenario_name"] = "MOQ 提至 260"
        scen_fields["edit_source"] = "试算 MOQ 由 100 提至 260"
        scen_fields["proc.supplier_moq"] = "260"

        st, headers2, err_body = self.router.dispatch("POST", action_scen, body=urlencode(scen_fields).encode("utf-8"))
        self.assertEqual(st, 303, err_body.decode("utf-8", errors="replace"))
        loc2 = urlsplit(headers2["Location"])
        self.assertEqual(loc2.path, webassess_ui.run_item_detail_url(self.run_row["run_id"], item_key))
        q2 = parse_qs(loc2.query)
        active2, compare2 = q2["active"][0], q2["compare"][0]

        st, slot2 = self.router.render_item_detail_slot(
            self.run_row["run_id"], item_key, active_id=active2, compare_id=compare2
        )
        self.assertEqual(st, 200)
        full_page_2 = webviews.render_run_item_detail(
            self.wb, self.run_row["run_id"], item_key, assess_html=slot2
        )
        self.assertIn("USD 1,062.00", full_page_2)
        self.assertIn("−USD 858.00", full_page_2)
        self.assertIn("未售余量 60", full_page_2)
        self.assertIn('data-loss-warning="1"', full_page_2)

        # 4. W4 FollowStore 使用同一 canonical opportunity_key + data_class 可直接查到 W3 估算
        follow = webfollow.FollowStore(
            self.tmp_dir / "workbench.sqlite",
            project_dir=PROJECT_DIR,
            workbench=self.wb,
            assessment_store=self.assess_store,
        )
        canon = webfollow.canonical_opportunity(
            self.run_row,
            next(it for it in self.run_row["items"] if it["item_key"] == item_key),
        )
        found_by_w4 = self.assess_store.list_assessments(
            opportunity_key=canon["opportunity_key"],
            data_class=canon["data_class"],
        )
        self.assertEqual(len(found_by_w4), 2)
        ref = self.assess_store.snapshot_ref(found_by_w4[0]["assessment_id"])
        self.assertEqual(ref["opportunity_key"], canon["opportunity_key"])
        self.assertEqual(ref["lead_key"], canon["lead_key"])
        self.assertEqual(ref["run_id"], self.run_row["run_id"])
        self.assertEqual(ref["item_key"], item_key)
        self.assertIsNotNone(follow)

    def test_manual_mode_other_fixed_cost_and_freight_up(self):
        item_key = "ocds-h6vhtk-07c5d0|EDC/2026/4493|*"
        base = self.assess_store.save_baseline_from_resolved(self.resolver.resolve(self.run_row["run_id"], item_key))
        _, slot = self.router.render_item_detail_slot(self.run_row["run_id"], item_key, active_id=base["assessment_id"])
        action_scen, fields = extract_form(slot, "/assess/scenario")

        # 手动 200 + MOQ 260 -> infeasible
        f_m = dict(fields, purchase_quantity_mode="manual", **{"proc.purchase_quantity": "200", "proc.supplier_moq": "260", "edit_source": "手动冲突"})
        st, _, _ = self.router.dispatch("POST", action_scen, body=urlencode(f_m).encode("utf-8"))
        self.assertEqual(st, 303)
        self.assertEqual(self.assess_store.list_assessments(run_id=self.run_row["run_id"], item_key=item_key)[-1]["conclusion"], "infeasible")

        # 空 other_fixed_cost 不误转未知
        f_b = dict(fields, **{"proc.other_fixed_cost": "", "edit_source": "留空验证"})
        st, _, _ = self.router.dispatch("POST", action_scen, body=urlencode(f_b).encode("utf-8"))
        self.assertEqual(st, 303)
        self.assertEqual(self.assess_store.list_assessments(run_id=self.run_row["run_id"], item_key=item_key)[-1]["result"]["model"]["scenario_mid"]["net"], 1062.0)

        # 勾选未知 -> pending_inputs
        f_u = dict(fields, **{"proc.other_fixed_cost": "", "proc.other_fixed_cost_unknown": "1", "edit_source": "标记未知"})
        st, _, _ = self.router.dispatch("POST", action_scen, body=urlencode(f_u).encode("utf-8"))
        self.assertEqual(st, 303)
        self.assertEqual(self.assess_store.list_assessments(run_id=self.run_row["run_id"], item_key=item_key)[-1]["result"]["model"]["missing"], ["other_fixed_cost"])

        # 运费 4 -> 8 -> 净收益 1062 -> 262
        f_fr = dict(fields, **{"proc.freight_per_unit": "8", "proc.freight_low": "6", "proc.freight_high": "11", "edit_source": "运费涨至8"})
        st, _, _ = self.router.dispatch("POST", action_scen, body=urlencode(f_fr).encode("utf-8"))
        self.assertEqual(st, 303)
        self.assertEqual(self.assess_store.list_assessments(run_id=self.run_row["run_id"], item_key=item_key)[-1]["result"]["model"]["scenario_mid"]["net"], 262.0)


class TestForumRejectionAntiForgeryAndFinalOutcome(unittest.TestCase):
    """论坛帖拒绝套用采购模型、服务端防伪造归属、按最终淘汰状态处理。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_dir = Path(self.tmp.name)
        forum_workbench.register()
        self.wb = workbench.WorkbenchStore(self.tmp_dir / "workbench.sqlite", PROJECT_DIR)
        forum_workbench.ensure_sources(self.wb)
        self.assess_store = webassess.AssessmentStore(self.tmp_dir / "workbench.sqlite")
        self.resolver = webassess.WorkbenchResolver(self.wb)
        self.router = webassess_ui.AssessmentRouter(self.assess_store, self.resolver)

    def test_forum_post_never_applies_procurement_model(self):
        cfg = workbench.default_scout_config("procurement", "forum-synthetic-replay")
        cfg["source"]["forum_keywords"] = "custom, prototype"
        cfg["source"]["forum_window_days"] = 30
        sc = self.wb.create_scout(name="论坛试点验证", path_type="procurement", config=cfg)
        run_f = self.wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual(run_f["status"], "succeeded", run_f.get("error_message"))
        self.assertGreater(len(run_f["items"]), 0)
        item_key = run_f["items"][0]["item_key"]

        resolved = self.resolver.resolve(run_f["run_id"], item_key)
        self.assertFalse(resolved.model_supported)
        self.assertIn("stackexchange-forum", resolved.unsupported_reason)

        # 直接保存基准拒绝
        with self.assertRaises(webassess.AssessError):
            self.assess_store.save_baseline_from_resolved(resolved)

        # GET 槽位展示不适用说明 + 两个模型均为不兼容；POST 返回 400
        st, slot = self.router.render_item_detail_slot(run_f["run_id"], item_key)
        self.assertEqual(st, 200)
        self.assertIn('data-unsupported-source="1"', slot)
        self.assertIn("不套用采购供货模型", slot)
        self.assertIn('data-compatible="0"', slot)

        post_url = f"{webassess_ui.run_item_assess_url(run_f['run_id'], item_key)}/baseline"
        st_p, _, _ = self.router.dispatch("POST", post_url, body=b"scenario_name=bad")
        self.assertEqual(st_p, 400)

    def test_final_screening_reject_and_anti_forgery(self):
        cfg_filter = workbench.default_scout_config("procurement", "find-tender-replay")
        cfg_filter["screening"]["evaluated_at"] = "2026-12-11T12:00:00Z"
        cfg_filter["screening"]["exclude_keywords"] = "Road"
        s1 = self.wb.create_scout(name="带排除词采购", path_type="procurement", config=cfg_filter)
        run_filtered = self.wb.start_run(
            s1["scout_id"], evaluated_at="2026-12-11T12:00:00Z", observed_at="2026-11-30T03:00:00Z", sync=True
        )
        item_a = "ocds-h6vhtk-07c5d0|EDC/2026/4493|*"
        item_b = "ocds-h6vhtk-07c605|ocds-h6vhtk-07c605|*"

        resolved_f = self.resolver.resolve(run_filtered["run_id"], item_a)
        saved_f = self.assess_store.save_baseline_from_resolved(resolved_f)
        self.assertEqual(saved_f["conclusion"], "gate_rejected")
        self.assertIsNone(saved_f["result"]["model"])

        # 伪造归属字段 -> 403
        url_a = webassess_ui.run_item_assess_url(run_filtered["run_id"], item_a)
        st, _, _ = self.router.dispatch("POST", f"{url_a}/baseline", body=urlencode({"scout_id": "fake"}).encode("utf-8"))
        self.assertEqual(st, 403)

        # 跨条目派生 -> 403
        url_b = webassess_ui.run_item_assess_url(run_filtered["run_id"], item_b)
        st, _, _ = self.router.dispatch(
            "POST",
            f"{url_b}/scenario",
            body=urlencode({"parent_assessment_id": saved_f["assessment_id"], "edit_source": "跨条目"}).encode("utf-8"),
        )
        self.assertEqual(st, 403)


class TestCreatorFrozenEvidenceWithoutDiskAndCliParity(unittest.TestCase):
    """W3.2：博主严格读 get_run_evidence 冻结候选与授权，即使磁盘原文件被替换或删除仍可打开与复查。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_dir = Path(self.tmp.name)
        self.creator_copy = self.tmp_dir / "creator-base-copy.json"
        shutil.copy2(CREATOR_BASE, self.creator_copy)

        self.wb = workbench.WorkbenchStore(
            self.tmp_dir / "workbench.sqlite",
            PROJECT_DIR,
            extra_roots=(self.tmp_dir,),
        )
        self.assess_store = webassess.AssessmentStore(self.tmp_dir / "workbench.sqlite")
        self.resolver = webassess.WorkbenchResolver(self.wb)
        self.router = webassess_ui.AssessmentRouter(self.assess_store, self.resolver)

        src = self.wb.create_source(
            name="临时博主运营文件",
            connector="operator",
            access_mode="operator_file",
            description="临时目录测试用博主运营输入",
            data_scope="博主受众信号与首批假设",
            auth_subject="模拟测试授权",
            allowed_purposes=["creator_scouting"],
            usage_policy="allowed",
            auth_note="仅用于验证原文件替换/删除后仍可复查冻结证据",
            rate_limit_per_hour=60,
            endpoint_or_path=str(self.creator_copy),
        )
        cfg = workbench.default_scout_config("creator", src["source_id"])
        cfg["source"]["operator_file"] = str(self.creator_copy)
        cfg["fine"]["inputs_file"] = str(self.creator_copy)
        cfg["screening"]["evaluated_at"] = "2026-12-11T12:00:00Z"
        created = self.wb.create_scout(name="博主定制收益验证", path_type="creator", config=cfg)
        self.run_row = self.wb.start_run(
            created["scout_id"],
            evaluated_at="2026-12-11T12:00:00Z",
            observed_at="2026-11-30T03:00:00Z",
            sync=True,
        )
        self.assertEqual(self.run_row["status"], "succeeded")

    def test_creator_uses_verified_frozen_evidence_even_after_disk_file_replaced_or_deleted(self):
        # 1. 先保存一个情景，然后直接替换并最终删除磁盘原文件！
        url_a = webassess_ui.run_item_assess_url(self.run_row["run_id"], "sim-creator-a")
        st, hdrs, _ = self.router.dispatch("POST", f"{url_a}/baseline", body=urlencode({"scenario_name": "博主首批基准"}).encode("utf-8"))
        self.assertEqual(st, 303)
        base_id = parse_qs(urlsplit(hdrs["Location"]).query)["active"][0]

        # 替换磁盘文件为破坏内容 -> 仍从 W2 冻结 evidence 打开已存情景与新解析！
        self.creator_copy.write_text('{"corrupted": true}', encoding="utf-8")
        st_rep, _, body_rep = self.router.dispatch("GET", url_a, f"active={base_id}")
        self.assertEqual(st_rep, 200)
        self.assertIn("USD 2,750.00", body_rep.decode("utf-8"))

        # 直接删除磁盘文件 -> 仍可正常打开并走完 6 条候选与 CLI 逐项一致核对！
        self.creator_copy.unlink()

        cli_base = run_cli_json([
            "rank", "--config", str(CREATOR_CONFIG), "--at", "2026-12-11T12:00:00Z", "--json",
        ])
        by_cid = {entry["candidate_id"]: entry for entry in cli_base["entries"]}
        expected = {
            "sim-creator-a": ("estimable", "demo"),
            "sim-creator-b": ("estimable", "inquiry"),
            "sim-creator-forbidden-c": ("gate_blocked", "blocked"),
            "sim-creator-unknown-d": ("gate_verify", "verify"),
            "sim-creator-missing-cost-e": ("pending_inputs", "demo"),
            "sim-creator-no-signal-f": ("no_demand", "no_demand"),
        }
        for cid, (exp_concl, exp_stage) in expected.items():
            resolved = self.resolver.resolve(self.run_row["run_id"], cid)
            canon = webfollow.canonical_opportunity(
                resolved.run_meta, resolved.item_meta, evidence_rows=resolved.evidence_rows, creator_candidate=resolved.candidate
            )
            self.assertEqual(resolved.opportunity_key, canon["opportunity_key"])
            self.assertIn(cid, resolved.opportunity_key)

            saved = self.assess_store.save_baseline_from_resolved(resolved)
            res = saved["result"]
            cli_entry = by_cid[cid]
            self.assertEqual(saved["conclusion"], exp_concl, cid)
            self.assertEqual(res["stage"], exp_stage, cid)
            self.assertEqual(res["gate"]["status"], cli_entry["gate"]["status"], cid)
            if cli_entry["model"] is None:
                self.assertIsNone(res["model"], cid)
            elif cli_entry["model"]["status"] == "modelled":
                self.assertAlmostEqual(res["model"]["scenario_mid"]["net"], cli_entry["model"]["scenario_mid"]["net"], places=6)
            else:
                self.assertEqual(res["model"]["missing"], cli_entry["model"]["missing"])

    def test_creator_restock_form_matches_cli_without_repeating_one_time_costs(self):
        # 同样在删除磁盘原文件后，通过嵌入表单开启补货试算！
        self.creator_copy.unlink()
        cli_restock = run_cli_json([
            "rank", "--config", str(CREATOR_CONFIG), "--at", "2026-12-11T12:00:00Z",
            "--inputs", str(CREATOR_RESTOCK), "--json",
        ])
        cli_a = next(e for e in cli_restock["entries"] if e["candidate_id"] == "sim-creator-a")

        url_a = webassess_ui.run_item_assess_url(self.run_row["run_id"], "sim-creator-a")
        st, hdrs1, _ = self.router.dispatch("POST", f"{url_a}/baseline", body=urlencode({"scenario_name": "首批基准"}).encode("utf-8"))
        self.assertEqual(st, 303)
        loc1 = urlsplit(hdrs1["Location"])
        st, _, body1 = self.router.dispatch("GET", loc1.path, loc1.query)
        self.assertEqual(st, 200)

        action_scen, fields = extract_form(body1.decode("utf-8"), "/assess/scenario")
        fields.update({
            "scenario_name": "开启 800 件补货",
            "edit_source": "模拟补货假设（不重复设计打样）",
            "restock.enabled": "1",
            "restock.quantity": "800",
            "restock.creator_price_per_unit": "24",
            "restock.unit_production_cost": "8.5",
            "restock.fulfillment_per_unit": "3.5",
            "restock.tax_rate": "0",
            "restock.ops_labor_hours": "8",
            "restock.labor_hourly_rate": "15",
        })
        st, _, err = self.router.dispatch("POST", action_scen, body=urlencode(fields).encode("utf-8"))
        self.assertEqual(st, 303, err.decode("utf-8", errors="replace"))
        hist = self.assess_store.list_assessments(run_id=self.run_row["run_id"], item_key="sim-creator-a")
        rm = hist[-1]["result"]["model"]
        self.assertEqual(rm["scenario_mid"]["net"], 2750.0)
        self.assertFalse(rm["restock"]["one_time_costs_repeated"])
        self.assertEqual(rm["restock"]["net"], cli_a["model"]["restock"]["net"])
        self.assertEqual(rm["with_restock"]["scenario_mid"]["net"], cli_a["model"]["with_restock"]["scenario_mid"]["net"])

    def test_creator_tampered_frozen_evidence_in_run_rejected(self):
        # 若运行冻结的 evidence_keys 自身哈希被破坏，绝不回退读磁盘
        conn = sqlite3.connect(str(self.tmp_dir / "workbench.sqlite"))
        try:
            row = conn.execute("SELECT evidence_keys_json FROM runs WHERE run_id = ?", (self.run_row["run_id"],)).fetchone()
            ev_keys = json.loads(row[0])
            ev_keys[0]["authorization_sha256"] = "0" * 64
            conn.execute(
                "UPDATE runs SET evidence_keys_json = ? WHERE run_id = ?",
                (json.dumps(ev_keys, ensure_ascii=False), self.run_row["run_id"]),
            )
            conn.commit()
        finally:
            conn.close()
        with self.assertRaisesRegex(webassess.AssessError, "拒绝重读磁盘"):
            self.resolver.resolve(self.run_row["run_id"], "sim-creator-a")


class TestEvidenceDegradationModelSwitchQuantityIsolationAndRealOps(unittest.TestCase):
    """缺 buyer_id/无原文降级、兼容模型切换与改选理由、数量隔离、比较校验与本机真实运营只读核实。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_dir = Path(self.tmp.name)
        self.assess_store = webassess.AssessmentStore(self.tmp_dir / "assess.sqlite")
        self.cand_a = ranking.load_inputs(str(PROC_BASE))["candidates"][0]
        self.cand_creator_a = creator.load_inputs(str(CREATOR_BASE))["candidates"][0]
        pkg = json.loads(FTS_FIXTURE.read_text(encoding="utf-8"))
        self.release_a = next(r for r in pkg["releases"] if r["ocid"] == self.cand_a["ocid"])
        self.raw_a = json.dumps(self.release_a, ensure_ascii=False)

    def _ctx(self, *, opp_key="tender:ocds-h6vhtk-07c5d0:EDC/2026/4493:*", currency="USD", period=None, source_dc="replay", data_class="simulated"):
        return webassess.AssessmentContext(
            opportunity_key=opp_key,
            scout_id="scout-1",
            scout_version="v1",
            run_id="run-1",
            item_key="ocds-h6vhtk-07c5d0|EDC/2026/4493|*",
            source_data_class=source_dc,
            data_class=data_class,
            default_model_id=webassess.PROCUREMENT_MODEL_ID,
            currency=currency,
            evaluated_at="2026-12-11T12:00:00Z",
            source_connector="find_tender",
            period=period,
        )

    def test_degradation_and_quantity_isolation_and_comparison_validation(self):
        rel_no_bid = json.loads(self.raw_a)
        rel_no_bid["buyer"] = {"name": "East Dunbartonshire Council"}
        ev_no_bid = [{
            "source": "find_tender",
            "ocid": self.cand_a["ocid"],
            "release_id": self.release_a["id"],
            "release_date": self.release_a["date"],
            "observed_at": "2026-11-30T03:00:00Z",
            "buyer_name": "East Dunbartonshire Council",
            "raw_json": json.dumps(rel_no_bid),
            "verified": True,
        }]
        res_ok = webassess.evaluate_procurement(self.cand_a, context=self._ctx(), evidence_rows=ev_no_bid)
        self.assertEqual(res_ok["coarse"]["scores"]["payer_identifiability"], 0.6)

        ev_bad = [{**ev_no_bid[0], "raw_json": None, "verified": False}]
        res_bad = webassess.evaluate_procurement(self.cand_a, context=self._ctx(), evidence_rows=ev_bad)
        self.assertEqual(res_bad["conclusion"], "gate_verify")
        self.assertTrue(res_bad["evidence_degraded"])
        self.assertIsNone(res_bad["model"])

        # 情景数量编辑绝不改写原始 RFQ 与买家确认
        base = self.assess_store.save_assessment(candidate=self.cand_a, context=self._ctx(), evidence_rows=ev_no_bid)
        orig_demand = dict(base["candidate"]["demand"])
        orig_confirm = dict(base["result"]["buyer_confirmation"])
        scen = self.assess_store.clone_and_assess(
            base["assessment_id"],
            {"buyer_quantity": 300.0, "purchase_quantity": None},
            scenario_name="扩量试算",
            edit_source="试算 300 件",
        )
        self.assertEqual(scen["candidate"]["demand"], orig_demand)
        self.assertEqual(scen["result"]["buyer_confirmation"], orig_confirm)
        self.assertEqual(scen["scenario_assumptions"]["buyer_quantity"]["value"], 300.0)

        # 比较四要素强校验（不同标段即不同 opportunity_key）
        lot2 = self.assess_store.save_assessment(
            candidate=self.cand_a,
            context=self._ctx(opp_key="tender:ocds-h6vhtk-07c5d0:EDC/2026/4493:2"),
            evidence_rows=ev_no_bid,
        )
        gbp = self.assess_store.save_assessment(candidate=self.cand_a, context=self._ctx(currency="GBP"), evidence_rows=ev_no_bid)
        per = self.assess_store.save_assessment(candidate=self.cand_a, context=self._ctx(period="年度"), evidence_rows=ev_no_bid)
        real = self.assess_store.save_assessment(candidate=self.cand_a, context=self._ctx(source_dc="real"), evidence_rows=ev_no_bid)
        for other in (lot2, gbp, per, real):
            with self.assertRaises(webassess.AssessError):
                self.assess_store.compare_assessments(base["assessment_id"], other["assessment_id"])

    def test_compatible_model_switch_requires_reason_and_renders_reason(self):
        # Scout 默认模型为采购模型，但按实际交易方式改选兼容的博主定制模型（合法博主候选不含 ocid/round_id/lot_id）
        ctx = webassess.AssessmentContext(
            opportunity_key="operator|sim-creator-a",
            scout_id="scout-1",
            scout_version="v1",
            run_id="run-1",
            item_key="sim-creator-a",
            source_data_class="simulated",
            data_class="simulated",
            default_model_id=webassess.PROCUREMENT_MODEL_ID,
            currency="USD",
            evaluated_at="2026-12-11T12:00:00Z",
            source_connector="operator",
        )
        # 缺改选原因拒绝
        with self.assertRaisesRegex(webassess.AssessError, "改选原因"):
            self.assess_store.save_assessment(
                candidate=self.cand_creator_a,
                context=ctx,
                model_id=webassess.CREATOR_MODEL_ID,
                model_change_reason="",
            )
        # 填写改选原因后成功保存并显式展示改选理由与兼容模型列表
        saved = self.assess_store.save_assessment(
            candidate=self.cand_creator_a,
            context=ctx,
            model_id=webassess.CREATOR_MODEL_ID,
            model_change_reason="实际交易方式转为博主定制首批",
        )
        self.assertEqual(saved["model_id"], webassess.CREATOR_MODEL_ID)
        self.assertEqual(saved["model_change_reason"], "实际交易方式转为博主定制首批")
        compat = webassess.compatible_models(self.cand_creator_a, source_connector="operator")
        html = webassess_ui.render_assessment_section(saved, history=[saved], compatible=compat)
        self.assertIn('data-block="compatible-models"', html)
        self.assertIn('data-model-change-reason="1"', html)
        self.assertIn("实际交易方式转为博主定制首批", html)

    def test_local_real_operational_missing_inputs_and_distinct_lot_keys(self):
        ops_inputs_path = PROJECT_DIR / "data" / "ops-001" / "inputs-operational.json"
        ops_db_path = PROJECT_DIR / "data" / "ops-001" / "ops-001.sqlite"
        if not (ops_inputs_path.is_file() and ops_db_path.is_file()):
            self.skipTest("干净仓库不含本机 data/ops-001，跳过真实运营记录检查")

        loaded = ranking.load_inputs(str(ops_inputs_path))
        lot1, lot2 = loaded["candidates"][0], loaded["candidates"][1]
        conn = sqlite3.connect(f"{ops_db_path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            ev_rows = conn.execute(
                "SELECT * FROM evidence WHERE source = 'find_tender' AND ocid = ?",
                (lot1["ocid"],),
            ).fetchall()
        finally:
            conn.close()

        keys = []
        for lot_cand in (lot1, lot2):
            canon = webfollow.canonical_opportunity(
                {"connector": "find_tender", "data_class": "real"},
                {
                    "ocid": lot_cand["ocid"],
                    "round_id": lot_cand["round_id"],
                    "lot_id": lot_cand["lot_id"],
                    "item_key": f"{lot_cand['ocid']}|{lot_cand['round_id']}|{lot_cand['lot_id']}",
                },
            )
            keys.append(canon["opportunity_key"])
            ctx = webassess.AssessmentContext(
                opportunity_key=canon["opportunity_key"],
                scout_id="ops-001",
                scout_version="ops-001-1",
                lead_key=canon["lead_key"],
                scope_key=canon["scope_key"],
                round_id=lot_cand["round_id"],
                lot_id=lot_cand["lot_id"],
                source_data_class="real",
                data_class="operational",
                default_model_id=webassess.PROCUREMENT_MODEL_ID,
                currency=loaded["currency"],
                evaluated_at="2026-12-01T12:36:00Z",
                source_connector="find_tender",
            )
            saved = self.assess_store.save_assessment(candidate=lot_cand, context=ctx, evidence_rows=ev_rows)
            self.assertEqual(saved["conclusion"], "pending_inputs")
            self.assertEqual(saved["result"]["model"]["status"], "pending_inputs")
            self.assertFalse(saved["result"]["executable"])
        # 同一 OCID 两个标段严格区分 opportunity_key
        self.assertNotEqual(keys[0], keys[1])
        self.assertTrue(keys[0].endswith("|1"))
        self.assertTrue(keys[1].endswith("|2"))


if __name__ == "__main__":
    unittest.main()
