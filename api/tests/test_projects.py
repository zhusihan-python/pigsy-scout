"""M7-A 项目管理的真实 HTTP 验收：隔离可写工作台 + 录制 fixtures + 明确标注的模拟补量，零外联。

覆盖 UI2-M7「A 项目接口与契约」三组条款与 V1-ACCEPTANCE 的 A1、A2、A3、A4、A6：
- 定位与资格（A1、A3）：商机详情的 handover 块、启动资格、按冻结版本的交接字段要求、未验证 / 未精算的拒绝；
- 写入（A2）：同键重放、同键不同内容、版本冲突、并发只生效一次、失败无部分写入、事务外预演被抢先提交时仍重放、
  写入期间并发读不借用写入方的连接、只读拒写、重启后保留、路径不泄露；
- 流转与复盘（A1、A4、A6）：启动 → 交付 → 返工 → 再交付 → 维护 → 回访，实际收支对照冻结估算，未知不记零，
  币种与周期不混算，两项核心指标的输入前后不变。
数据来源：录制样本（find-tender 回放、博主运营输入）与脚本生成的模拟补量；没有真实数据源。
"""

from __future__ import annotations

import contextlib
import http.client
import json
import sqlite3
import threading
import unittest
import unittest.mock
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path

from api import admin as admin_mod
from api import projects as projects_mod
from api.admin import AdminError
from api.app import payload_digest
from api.tests import replay_seed as seed
from api.tests.support import running
from api.tests.test_admin import AdminServer, make_admin_config
from api.tests.test_opportunities import LIST as OPP_LIST, SeededCase, _ago
from api.tests.test_suppliers import SIM_SUPPLIER, _captured_logs, _fingerprint, _secrets
from pigsy_scout import webassess, webfollow
from pigsy_scout import workbench as workbench_mod
from pigsy_scout.webfollow_w5 import HandoverStore, _baseline_section
from pydantic import TypeAdapter

BASE = "/api/v1/admin/projects"
OPERATOR = "测试操作人"
OWNER = "张工"
SCOPE = "首批 120 件（M7 用例）"
PLAN_DATE = "2026-12-28"
ACTION_NAMES = ["start_implementation", "record_delivery", "start_rework", "enter_maintenance",
                "maintenance_checkin", "record_actuals"]
ADAPTER = TypeAdapter(projects_mod.ProjectActionBody)  # 与路由相同的载荷规范化


def _key(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _assessments(center, opportunity_key: str, data_class: str) -> list[dict]:
    """这条商机在 W3 里的全部估算记录（基准在前、情景按序，即存储层的顺序）。"""

    return center.assessments.list_assessments(opportunity_key=opportunity_key, data_class=data_class)


def _modelled(records: list[dict]) -> list[dict]:
    return [r for r in records if webassess._metric_snapshot(r)["modelled"]]


def _submit_direct(center, fixture: dict, body: dict) -> dict:
    """不经 HTTP，在同一进程里直接调用写入编排（载荷规范化与摘要同路由）。"""

    payload = ADAPTER.validate_python(body).model_dump()
    return center.submit(fixture["project_id"], payload, digest=payload_digest(payload))


def _counts(db_path: Path, fixture: dict) -> dict:
    """一条商机在交接、交接事件、实际收支与动作登记四张表里的行数。"""

    key, dc = fixture["opportunity_key"], fixture["data_class"]
    pid = projects_mod.ProjectCenter.project_id(dc, key)
    with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
        row = conn.execute("SELECT handover_id FROM webfollow_handovers WHERE opportunity_key = ? AND data_class = ?",
                           (key, dc)).fetchone()
        hid = None if row is None else row[0]
        return {
            "handovers": 0 if hid is None else 1,
            "events": 0 if hid is None else conn.execute(
                "SELECT COUNT(*) FROM webfollow_handover_events WHERE handover_id = ?", (hid,)).fetchone()[0],
            "actuals": 0 if hid is None else conn.execute(
                "SELECT COUNT(*) FROM webfollow_actuals WHERE handover_id = ?", (hid,)).fetchone()[0],
            "actions": conn.execute("SELECT COUNT(*) FROM admin_project_actions WHERE project_id = ?",
                                    (pid,)).fetchone()[0],
        }


class ProjectCase(SeededCase):
    """在 M5 造数之上，经既有业务层预置项目用例要用的商机；每个用例各用一条，互不依赖执行顺序。"""

    procurement = 14
    creator = 12
    prefix = "pigsy-m7-test-"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin_config = make_admin_config(cls.tmp)  # 同一文件重写一遍同样内容：供重启用例保留路径
        cls.projects = cls.admin.projects

    @classmethod
    def seed(cls) -> None:
        super().seed()
        cls.run_ids = [run["run_id"] for run in cls.runs.values()]
        cls.used: set = set()
        cls.fixtures: dict = {}

    # ---------------------------------------------------------------- 造数（只经既有业务层）

    @classmethod
    def _pick(cls, path_type: str | None, want: str) -> tuple[str, str]:
        """按运行顺序找下一个筛选通过、可开验证任务的条目并占用。want：modelled 有已精算的估算；
        scenario 只有情景精算、基准估算未精算；none 没有任何精算的估算。"""

        # 估算挂在商机的规范键与数据类别下：按快照行取，不用运行记录自带的字段
        rows = {(d["run_id"], d["item_key"]): r for r in cls.center._snapshot(admin_mod.read_time()).rows
                for d in r["discoveries"]}
        for run_id in cls.run_ids:
            run = cls.fs.workbench.get_run(run_id)
            if path_type is not None and (run["connector"] == seed.cfg_mod.OPERATOR_CONNECTOR) != (path_type == "creator"):
                continue
            for item in run["items"]:
                if item.get("profile_only") or item["final_outcome"] != "pass" or item["item_key"] in cls.used:
                    continue
                row = rows.get((run_id, item["item_key"]))
                if row is None:
                    continue
                try:
                    cls.fs.prepare_validation_from_run(run_id, item["item_key"])
                except (webfollow.FollowError, workbench_mod.WorkbenchError):
                    continue  # 不可开的条目换下一个
                modelled = _modelled(_assessments(cls.center, row["opportunity_key"], row["data_class"]))
                fits = {"modelled": bool(modelled),
                        "scenario": bool(modelled) and not any(r["scenario_kind"] == "baseline" for r in modelled),
                        "none": not modelled}[want]
                if not fits:
                    continue
                cls.used.add(item["item_key"])
                return run_id, item["item_key"]
        raise LookupError(f"没有可用的 {path_type or '任意路径'} 条目（{want}）")

    @classmethod
    def _remember(cls, name: str, run_id: str, item_key: str, task: dict) -> dict:
        snap = cls.center._snapshot(admin_mod.read_time())
        row = next(r for r in snap.rows if any(d["run_id"] == run_id and d["item_key"] == item_key for d in r["discoveries"]))
        detail = cls.center.detail(cls.center.opportunity_id(row["data_class"], row["lead_key"]))
        cls.fixtures[name] = {"run_id": run_id, "item_key": item_key, "task": task, "detail": detail,
                              "opportunity_id": detail["id"], "opportunity_key": row["opportunity_key"],
                              "data_class": row["data_class"], "project_id": detail["handover"]["project_id"]}
        return cls.fixtures[name]

    @classmethod
    def _validated(cls, name: str, path_type: str | None = "procurement", *, want: str = "modelled") -> dict:
        """已通过验证的商机：买家确认 + 有效报价 + 买家推进（与 M5 的 x1 同一组事件，时间都取当前时刻）。"""

        run_id, item_key = cls._pick(path_type, want)
        task = seed.open_task(cls.fs, run_id, item_key)
        payer = task["payer_keys_list"][0]
        seed.record_event(cls.fs, task, "buyer_confirmation", organization=payer, spec="规格 M7", quantity=120)
        quote = seed.record_event(cls.fs, task, "quote", supplier=SIM_SUPPLIER, spec="规格 M7", quantity=120, unit_price=9.5,
                                  currency="USD", delivery_terms="FOB", moq=100, valid_until=_ago(days=-30))
        creator = path_type == "creator" if path_type else task["kind"] == "demo"
        seed.record_event(cls.fs, task, "advance", organization=payer, quote_event_id=quote["event_id"],
                          action="trial_order" if creator else "sample")
        return cls._remember(name, run_id, item_key, task)

    @classmethod
    def _quoted(cls, name: str) -> dict:
        """买家已确认、有有效报价，但没有买家推进：商机状态同为 verified，靠 validation.state 区分。"""

        run_id, item_key = cls._pick("procurement", "modelled")
        task = seed.open_task(cls.fs, run_id, item_key)
        seed.record_event(cls.fs, task, "buyer_confirmation", organization=task["payer_keys_list"][0], spec="规格 M7", quantity=120)
        seed.record_event(cls.fs, task, "quote", supplier=SIM_SUPPLIER, spec="规格 M7", quantity=120, unit_price=9.5,
                          currency="USD", delivery_terms="FOB", moq=100, valid_until=_ago(days=-30))
        return cls._remember(name, run_id, item_key, task)

    @classmethod
    def _open(cls, name: str) -> dict:
        run_id, item_key = cls._pick("procurement", "modelled")
        return cls._remember(name, run_id, item_key, seed.open_task(cls.fs, run_id, item_key))

    @classmethod
    def _fresh_creator_source(cls, tag: str, *, base: str | None = None) -> tuple[str, Path]:
        """一份换了新 id 的博主模拟输入，登记为新的回放来源，返回 (source_id, 文件路径)。
        同一候选再跑一次只是再次发现已有商机：验证任务仍链接在首次入池的旧运行上，新运行里存的估算也会被
        HandoverStore 按归属拒掉。要让商机首次入池就落在指定版本的运行里，候选与博主 id 都得是新的。
        base 给出时以该夹具为底，否则用 replay_seed 生成的模拟输入。"""

        if base is None:
            generated = seed.write_simulated_inputs(cls.tmp / f"sim-{tag}", procurement=1, creator=cls.creator)
            raw = json.loads(generated["creator"].read_text(encoding="utf-8"))
        else:
            raw = json.loads((seed.REPO / base).read_text(encoding="utf-8"))
        for n, candidate in enumerate(raw["candidates"], 1):
            candidate["candidate_id"] = f"m7{tag}-{candidate['candidate_id']}"
            candidate["creator"]["creator_id"] = f"m7{tag}-{candidate['creator']['creator_id']}"
            candidate["creator"]["handle"] = f"@m7{tag}_creator_{n:03d}"
        path = cls.tmp / f"sim-{tag}" / f"creator-{tag}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
        source_id = f"m7-sim-creator-{tag}"
        cls.wb.create_source(
            source_id=source_id, name=f"M7 模拟博主（{tag}）", connector=seed.cfg_mod.OPERATOR_CONNECTOR,
            access_mode="operator_file", description="M7 用例：脚本生成或改写 id 的合成博主候选，不代表任何真实博主",
            data_scope="合成博主授权与受众信号（模拟）", auth_subject="模拟样本（无真实授权）",
            allowed_purposes=["creator_scouting"], usage_policy="allowed", auth_note=seed.SIM_NOTE,
            rate_limit_per_hour=120, endpoint_or_path=str(path.resolve()))
        return source_id, path

    # ---------------------------------------------------------------- HTTP 辅助

    @classmethod
    def list_data(cls, **params) -> dict:
        query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        status, body = cls.get(f"{BASE}?{query}")
        assert status == 200, body
        return body["data"]

    @classmethod
    def post_action(cls, project_id: str, body: dict) -> tuple[int, dict]:
        return cls.srv.req("POST", f"{BASE}/{project_id}/actions", body)

    def project(self, project_id: str) -> dict:
        status, body = self.get(f"{BASE}/{project_id}")
        self.assertEqual(status, 200, body)
        return body["data"]

    def opp(self, fixture: dict) -> dict:
        """这条商机在 M5 商机中心的详情（含 handover 块）。"""

        status, body = self.get(f"{OPP_LIST}/{fixture['opportunity_id']}")
        self.assertEqual(status, 200, body)
        return body["data"]

    def act(self, fixture: dict, action: str, key: str | None = None, version="current", **fields) -> tuple[int, dict]:
        """提交一个动作。版本默认取该商机当前的项目版本（尚未启动为 0）。"""

        if version == "current":
            status, _ = self.get(f"{BASE}/{fixture['project_id']}")
            version = 0 if status == 404 else self.project(fixture["project_id"])["version"]
        body = {"action": action, "expected_version": version, "idempotency_key": key or _key(action),
                "operator": OPERATOR, **fields}
        return self.post_action(fixture["project_id"], body)

    def start_body(self, fixture: dict, key: str | None = None, **fields) -> dict:
        return {"action": "start_implementation", "expected_version": 0, "idempotency_key": key or _key("start"),
                "operator": OPERATOR, "assessment_id": fixture["detail"]["handover"]["assessment_id"], "owner": OWNER,
                "confirmed_scope": SCOPE, "planned_delivery_date": PLAN_DATE, **fields}

    def start(self, fixture: dict, key: str | None = None, **fields) -> tuple[int, dict]:
        return self.post_action(fixture["project_id"], self.start_body(fixture, key, **fields))

    def started(self, fixture: dict, **fields) -> dict:
        status, body = self.start(fixture, **fields)
        self.assertEqual(status, 200, body)
        return body["data"]["project"]

    def delivered(self, fixture: dict, acceptance: str = "accepted", **fields) -> dict:
        """启动并交付，返回交付后的项目详情。"""

        project = self.started(fixture)
        status, body = self.act(fixture, "record_delivery", **{
            "deliverables": "首批 120 件", "actual_delivery_date": _today(), "acceptance_result": acceptance,
            "acceptance_evidence_ref": "pod://m7-1", **fields})
        self.assertEqual(status, 200, body)
        return body["data"]["project"]

    def baseline_section(self, fixture: dict, scope: str = "primary") -> dict:
        """冻结的实施基准里与该口径对应的成本分解（启动后才有）。"""

        ref = self.projects.hs.get_handover(fixture["opportunity_key"], data_class=fixture["data_class"])["assessment_ref"]
        return _baseline_section(ref, scope=scope)[0]

    def actuals_body(self, fixture: dict, project: dict, scope: str = "primary", key: str | None = None, **override) -> dict:
        """一条与冻结基准同币种、同周期，数值取基准原值的实际收支。"""

        form, section = project["actuals_form"][scope], self.baseline_section(fixture, scope)
        keys = [q["key"] for q in form["quantities"]]
        if scope == "restock":
            quantities = {keys[0]: float(section.get("quantity") or 0)}
        elif "purchase_quantity" in keys:
            made = float(section["quantities"].get("purchase_quantity") or 0)
            sold = min(float(section["quantities"].get("sellable") or 0), made)
            quantities = {"buyer_quantity": float(section["quantities"].get("buyer_quantity") or 0), "sellable": sold,
                          "purchase_quantity": made, "leftover_not_counted": made - sold}
        else:
            made = float(section["quantities"].get("production_quantity") or 0)
            quantities = {"delivered": min(float(section["quantities"].get("delivered") or 0), made), "production_quantity": made}
        return {"action": "record_actuals", "expected_version": project["version"], "idempotency_key": key or _key("actuals"),
                "operator": OPERATOR, "scope": scope, "currency": form["currency"], "period": form["period"],
                "revenue": float(section["revenue"]), "quantities": quantities,
                "items": {i["key"]: float(section["items"][i["key"]]) for i in form["items"]},
                "labor_hours": float(section["labor_hours"]), "evidence_ref": "ledger://m7-1", "note": "对账", **override}

    def assert_refused(self, outcome: tuple[int, dict], status: int, code: str, *fragments: str) -> dict:
        got, body = outcome
        self.assertEqual((got, body.get("error", {}).get("code")), (status, code), body)
        for fragment in fragments:
            self.assertIn(fragment, body["error"]["message"], body)
        return body["error"]

    def assert_untouched(self, fixture: dict, expected: dict) -> None:
        self.assertEqual(_counts(self.wb.db_path, fixture), expected)

    def _parallel(self, calls: list) -> list:
        outcomes, start = [], threading.Barrier(len(calls))

        def run(call):
            start.wait()
            outcomes.append(call())

        threads = [threading.Thread(target=run, args=(call,)) for call in calls]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        return outcomes

    def allowed(self, project: dict) -> dict:
        return {a["action"]: a["allowed"] for a in project["available_actions"]}


# ---------------------------------------------------------------- 定位与资格（A1、A3）


class HandoverHintTest(ProjectCase):
    @classmethod
    def seed(cls) -> None:
        super().seed()
        cls._validated("hint", "procurement", want="scenario")  # 基准估算未精算，过粗排的是一条情景
        cls._validated("started")
        cls._quoted("quoted")
        cls._open("open")
        cls._validated("unestimated", None, want="none")

    def test_eligible_opportunity_points_to_a_usable_estimate_and_its_project(self):
        fixture = self.fixtures["hint"]
        block = self.opp(fixture)["handover"]
        self.assertEqual((block["eligible"], block["reasons"], block["stage"]), (True, [], None), block)
        self.assertRegex(block["project_id"], r"^prj-[0-9a-f]{20}$")
        records = _assessments(self.center, fixture["opportunity_key"], fixture["data_class"])
        self.assertFalse(_modelled([r for r in records if r["scenario_kind"] == "baseline"]))  # 本例确实只有情景精算
        self.assertIn(block["assessment_id"], [r["assessment_id"] for r in _modelled(records)])
        estimate = next(r for r in records if r["assessment_id"] == block["assessment_id"])
        self.assertEqual((estimate["run_id"], estimate["item_key"]),
                         (fixture["task"]["link"]["run_id"], fixture["task"]["link"]["item_key"]))  # W5 的归属核对
        self.assertEqual(block["requirements"]["required"], ["负责人", "实施范围", "计划交付日"])
        self.assertEqual(block["requirements"]["entry_condition"], "验证通过，并已确认实施范围")
        pid = fixture["project_id"]
        status, body = self.get(f"{BASE}/{pid}")  # 尚未启动：能定位，但还没有项目
        self.assertEqual((status, body["error"]["code"]), (404, "project_not_started"))
        status, body = self.start(fixture)  # 按提示的估算启动
        self.assertEqual(status, 200, body)
        after = self.opp(fixture)["handover"]
        self.assertEqual((after["stage"], after["eligible"], after["reasons"], after["assessment_id"], after["requirements"]),
                         ("implementation", False, ["已启动实施"], None, None))
        self.assertEqual(self.list_data()["items"][0]["id"], pid)  # 列表与商机详情是同一个项目 id
        self.assertEqual(self.project(pid)["opportunity"]["opportunity_id"], fixture["opportunity_id"])

    def test_unvalidated_or_unestimated_opportunities_explain_why(self):
        for name in ("quoted", "open"):
            with self.subTest(fixture=name):
                fixture = self.fixtures[name]
                block = self.opp(fixture)["handover"]
                self.assertEqual((block["eligible"], block["stage"]), (False, None))
                self.assertIn("尚未通过验证：需要有效报价与买家推进证据", block["reasons"])
                self.assert_refused(self.start(fixture), 422, "project_action_refused", "尚未通过验证")
                self.assert_untouched(fixture, {"handovers": 0, "events": 0, "actuals": 0, "actions": 0})
        fixture = self.fixtures["unestimated"]  # 已通过验证，但没有任何精算的估算
        block = self.opp(fixture)["handover"]
        self.assertEqual((block["eligible"], block["assessment_id"]), (False, None))
        self.assertEqual(block["reasons"], ["没有已完成的精算估算可作为实施基准"])
        baseline = _assessments(self.center, fixture["opportunity_key"], fixture["data_class"])[0]["assessment_id"]
        self.assert_refused(self.start(fixture, assessment_id=baseline), 422, "project_action_refused", "未完成精算")
        self.assert_untouched(fixture, {"handovers": 0, "events": 0, "actuals": 0, "actions": 0})

    def test_started_opportunity_is_locatable_from_both_sides(self):
        fixture = self.fixtures["started"]
        project = self.started(fixture)
        block = self.opp(fixture)["handover"]
        self.assertEqual((block["project_id"], block["stage"]), (project["id"], "implementation"))
        self.assertEqual(self.project(block["project_id"])["opportunity"],
                         {"opportunity_id": fixture["opportunity_id"], "title": fixture["detail"]["title"],
                          "path_type": "procurement", "data_class": "simulated"})


class EstimateSelectionTest(unittest.TestCase):
    """商机详情建议哪条估算作实施基准：与 HandoverStore.start_implementation 的接受条件同口径。"""

    def setUp(self):
        # 只测挑选规则本身：「是否精算」直接取记录上的标记，不手工拼 W3 的结果结构
        patched = unittest.mock.patch.object(webassess, "_metric_snapshot", lambda record: {"modelled": record["modelled"]})
        patched.start()
        self.addCleanup(patched.stop)

    @staticmethod
    def _record(assessment_id, *, kind="baseline", seq=0, modelled=True, run_id="run-1", item_key="item-1"):
        return {"assessment_id": assessment_id, "scenario_kind": kind, "scenario_seq": seq, "run_id": run_id,
                "item_key": item_key, "modelled": modelled}

    LINK = {"run_id": "run-1", "item_key": "item-1"}

    def test_a_qualifying_baseline_comes_before_scenarios_in_order(self):
        records = [self._record("s2", kind="what_if", seq=2), self._record("s1", kind="what_if", seq=1),
                   self._record("b", seq=0)]
        self.assertEqual(projects_mod.usable_estimates(records, self.LINK), ["b", "s1", "s2"])

    def test_unmodelled_baseline_falls_through_to_a_qualifying_scenario(self):
        records = [self._record("b", modelled=False), self._record("s1", kind="what_if", seq=1),
                   self._record("s0", kind="what_if", seq=1, modelled=False)]
        self.assertEqual(projects_mod.usable_estimates(records, self.LINK), ["s1"])

    def test_estimates_of_another_run_or_item_are_not_suggested(self):
        records = [self._record("other-run", run_id="run-2"), self._record("other-item", item_key="item-2"),
                   self._record("ours", kind="what_if", seq=1), self._record("no-run-recorded", run_id=None)]
        self.assertEqual(projects_mod.usable_estimates(records, self.LINK), ["no-run-recorded", "ours"])

    def test_nothing_qualifies_without_a_modelled_estimate_or_with_a_different_link(self):
        self.assertEqual(projects_mod.usable_estimates([self._record("b", modelled=False)], self.LINK), [])
        self.assertEqual(projects_mod.usable_estimates([self._record("b", run_id="run-9")], self.LINK), [])
        self.assertEqual(projects_mod.usable_estimates([self._record("b", item_key="item-9")], self.LINK), [])


# ---------------------------------------------------------------- 启动实施


class StartTest(ProjectCase):
    @classmethod
    def seed(cls) -> None:
        super().seed()
        cls._validated("start", "procurement", want="scenario")  # 基准估算未精算，过粗排的是一条情景
        cls._validated("wrong")
        cls._validated("twice")

    def test_start_freezes_estimate_and_version_and_records_the_operator(self):
        fixture = self.fixtures["start"]
        run = self.wb.get_run(fixture["run_id"])
        before = self.opp(fixture)["handover"]
        status, body = self.start(fixture, note="首批")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["meta"]["mode"], "admin")
        self.assertEqual(sorted(body["data"]["action"]), ["action", "action_id", "operator", "recorded_at", "replayed"])
        self.assertEqual((body["data"]["action"]["action"], body["data"]["action"]["operator"],
                          body["data"]["action"]["replayed"]), ("start_implementation", OPERATOR, False))
        project = body["data"]["project"]
        self.assertEqual((project["id"], project["stage"], project["stage_label"], project["version"]),
                         (fixture["project_id"], "implementation", "实施中", 1))
        self.assertEqual((project["owner"], project["started_by"], project["confirmed_scope"], project["planned_delivery_date"]),
                         (OWNER, OPERATOR, SCOPE, PLAN_DATE))
        self.assertEqual((project["scout_id"], project["version_id"], project["rework_round"]),
                         (run["scout_id"], run["version_id"], 0))
        self.assertEqual(project["baseline"]["assessment_id"], before["assessment_id"])
        self.assertEqual(project["baseline"]["integrity_ok"], True)
        for name in ("net_low", "net_mid", "net_high", "peak_cash", "roi", "labor_hours"):
            self.assertIn(name, project["baseline"]["summary_metrics"])
        self.assertEqual((project["baseline"]["currency"], project["baseline"]["model_id"]), ("USD", "procurement_batch@1.0.0"))
        followup = workbench_mod.DEFAULT_FOLLOWUP
        self.assertEqual(project["config"], {
            "scout_id": run["scout_id"], "version_id": run["version_id"],
            "implementation_entry_condition": followup["implementation"]["entry_condition"],
            "delivery_entry_condition": followup["delivery"]["entry_condition"],
            "maintenance_entry_condition": followup["maintenance"]["entry_condition"], "followup_config": followup})
        self.assertEqual(project["requirements"]["implementation"], before["requirements"])
        self.assertEqual(sorted(project["requirements"]), ["delivery", "implementation", "maintenance"])
        self.assertEqual([a["action"] for a in project["available_actions"]], ACTION_NAMES)
        self.assertEqual(self.allowed(project), {**dict.fromkeys(ACTION_NAMES, False), "record_delivery": True})
        self.assertEqual([a["reason"] for a in project["available_actions"] if not a["allowed"]],
                         ["已启动实施", "当前阶段为实施中，只有已交付的项目才能启动返工",
                          "当前阶段为实施中，只有已交付的项目才能进入维护",
                          "当前阶段为实施中，只有维护中的项目才能记录回访", "须交付后方可登记实际收支"])
        self.assertEqual(len(project["history"]), 1)
        event = project["history"][0]
        self.assertEqual((event["event_type"], event["recorded_by"], event["occurred_at"]),
                         ("implementation_started", OPERATOR, project["started_at"]))
        self.assertEqual(event["payload"]["assessment_id"], before["assessment_id"])
        self.assertEqual(event["payload"]["field_requirements_snapshot"]["required"],
                         ["负责人", "实施范围", "计划交付日"])
        self.assertEqual(event["payload"]["field_values"],
                         {"负责人": OWNER, "实施范围": SCOPE, "计划交付日": PLAN_DATE})
        self.assertEqual(event["payload"]["note"], "首批")
        self.assertEqual((project["actuals"], project["comparison"]), ([], None))
        form = project["actuals_form"]
        self.assertEqual((sorted(form), form["primary"]["model"]), (["primary"], "procurement"))
        self.assertEqual((form["primary"]["currency"], form["primary"]["period"]),
                         (project["baseline"]["currency"], project["baseline"]["period"]))
        self.assertEqual([i["key"] for i in form["primary"]["items"]],
                         ["purchase_cost", "freight_cost", "packaging_cost", "tax_cost", "sampling_cost", "labor_cost",
                          "other_fixed_cost"])
        self.assertEqual([q["key"] for q in form["primary"]["quantities"]],
                         ["buyer_quantity", "sellable", "purchase_quantity", "leftover_not_counted"])
        self.assertEqual(_counts(self.wb.db_path, fixture), {"handovers": 1, "events": 1, "actuals": 0, "actions": 1})
        status, body = self.get(f"{BASE}/{project['id']}")  # 读回与写回一致
        self.assertEqual(body["data"], project)

    def test_estimate_of_another_opportunity_or_unmodelled_estimate_is_refused(self):
        fixture = self.fixtures["wrong"]
        other = self.fixtures["twice"]
        self.assert_refused(self.start(fixture, assessment_id=other["detail"]["handover"]["assessment_id"]),
                            422, "project_action_refused", "属于商机")
        baseline = _assessments(self.center, fixture["opportunity_key"], fixture["data_class"])[0]["assessment_id"]
        self.assert_refused(self.start(fixture, assessment_id=baseline), 422, "project_action_refused", "未完成精算")
        self.assert_refused(self.start(fixture, assessment_id="asm-unknown"), 422, "project_action_refused", "找不到")
        self.assert_refused(self.start(fixture, field_values={"未配置的字段": "x"}), 422, "project_action_refused",
                            "版本配置之外的字段")
        self.assert_untouched(fixture, {"handovers": 0, "events": 0, "actuals": 0, "actions": 0})
        status, body = self.start(fixture)  # 被拒的尝试不留痕，也不占用这条商机
        self.assertEqual(status, 200, body)

    def test_second_start_under_another_key_conflicts(self):
        fixture = self.fixtures["twice"]
        self.assertEqual(self.start(fixture)[0], 200)
        self.assert_refused(self.start(fixture), 409, "project_already_started")
        self.assert_untouched(fixture, {"handovers": 1, "events": 1, "actuals": 0, "actions": 1})


# ---------------------------------------------------------------- 按冻结版本检查交接字段


class FrozenVersionTest(ProjectCase):
    """该 Scout 版本为实施、交付两个阶段配置了自定义交接字段；启动后发布不再要求这些字段的新版本。"""

    name = "B 冻结版本"

    @classmethod
    def seed(cls) -> None:
        super().seed()
        followup = workbench_mod.DEFAULT_FOLLOWUP
        custom = {
            "implementation": {**followup["implementation"], "fields": [
                *followup["implementation"]["fields"], {"name": "验收联系人", "requirement": "必填"},
                {"name": "备用联系方式", "requirement": "选填"}]},
            "delivery": {**followup["delivery"], "fields": [
                *followup["delivery"]["fields"], {"name": "买家签收单", "requirement": "必填"}]},
        }
        source_id, _ = cls._fresh_creator_source("frozen")
        run = seed.run_scout(cls.wb, name=cls.name, path_type="creator", source_id=source_id, config=custom)
        seed.save_w3_baselines(cls.center, [run["run_id"]], coarse_pass=999)
        cls.run_ids.insert(0, run["run_id"])  # 本类的商机只取自这次运行
        cls._validated("fields", "creator")
        cls._validated("inflight", "creator")

    def test_start_checks_the_versions_own_fields(self):
        fixture = self.fixtures["fields"]
        self.assertEqual(self.opp(fixture)["handover"]["requirements"]["required"],
                         ["负责人", "实施范围", "计划交付日", "验收联系人"])
        self.assert_refused(self.start(fixture), 422, "project_action_refused", "缺少必填交接字段", "验收联系人")
        self.assert_refused(self.start(fixture, field_values={"验收联系人": "李验收", "未配置的字段": "x"}),
                            422, "project_action_refused", "版本配置之外的字段", "未配置的字段")
        self.assert_untouched(fixture, {"handovers": 0, "events": 0, "actuals": 0, "actions": 0})
        status, body = self.start(fixture, field_values={"验收联系人": "李验收", "备用联系方式": "分机 802"})
        self.assertEqual(status, 200, body)
        project = body["data"]["project"]
        self.assertEqual(project["requirements"]["implementation"]["required"],
                         ["负责人", "实施范围", "计划交付日", "验收联系人"])
        self.assertEqual(project["requirements"]["implementation"]["optional"], ["备用联系方式"])
        self.assertEqual(project["history"][0]["payload"]["field_requirements_snapshot"]["required"],
                         ["负责人", "实施范围", "计划交付日", "验收联系人"])
        self.assertEqual(project["history"][0]["payload"]["field_values"]["验收联系人"], "李验收")

    def test_in_flight_project_keeps_the_frozen_delivery_requirements(self):
        fixture = self.fixtures["inflight"]
        project = self.started(fixture, field_values={"验收联系人": "李验收"})
        version = self.wb.get_version(project["version_id"])
        config = {**version["config"], "delivery": workbench_mod.DEFAULT_FOLLOWUP["delivery"]}
        _, newer = self.wb.save_scout_version(version["scout_id"], name=self.name, config=config,
                                              change_note="交付不再收签收单")
        published = self.wb.get_version(newer["version_id"])["config"]["delivery"]["fields"]
        self.assertNotIn("买家签收单", [f["name"] for f in published])  # 新版本已不再要求，进行中的项目仍按冻结的旧版本
        status, body = self.act(fixture, "record_delivery", deliverables="首批 200 件", actual_delivery_date=_today(),
                                acceptance_result="accepted", acceptance_evidence_ref="pod://m7-frozen")
        self.assert_refused((status, body), 422, "project_action_refused", "缺少必填交接字段", "买家签收单")
        self.assertEqual(self.project(project["id"])["version"], project["version"])
        status, body = self.act(fixture, "record_delivery", deliverables="首批 200 件", actual_delivery_date=_today(),
                                acceptance_result="accepted", acceptance_evidence_ref="pod://m7-frozen",
                                field_values={"买家签收单": "签收单 #7"})
        self.assertEqual(status, 200, body)
        after = body["data"]["project"]
        self.assertEqual(after["requirements"]["delivery"]["required"],
                         ["交付物说明", "实际交付日", "验收结果", "买家签收单"])  # 仍按启动时冻结的版本
        event = after["history"][-1]
        self.assertEqual((event["event_type"], event["payload"]["field_values"]["买家签收单"]),
                         ("delivery_recorded", "签收单 #7"))


# ---------------------------------------------------------------- 流转与复盘（A1、A4、A6）


class FlowTest(ProjectCase):
    @classmethod
    def seed(cls) -> None:
        super().seed()
        cls._validated("a")
        cls.run_ids.insert(0, cls._restock_run())  # 带补货情景的商机优先
        cls._validated("b", "creator")
        cls._validated("c", "creator")

    @classmethod
    def _restock_run(cls) -> str:
        """用换了新 id 的补货夹具跑一次：sim-creator-a 自带补货假设，基准估算同时冻结首批与补货两套分解。"""

        source_id, path = cls._fresh_creator_source("restock", base="fixtures/m2/simulated-creator-restock.json")
        config = workbench_mod.default_scout_config("creator", source_id)
        config["source"]["operator_file"] = str(path.resolve())
        scout = cls.wb.create_scout(name="B 补货情景", path_type="creator", config=config)
        cls.wb.set_scout_status(scout["scout_id"], "enabled")
        run = cls.wb.start_run(scout["scout_id"], sync=True, evaluated_at=webfollow.utc_now())
        assert run["status"] == "succeeded", run.get("error_message")
        seed.save_w3_baselines(cls.center, [run["run_id"]], coarse_pass=999)
        return run["run_id"]

    def test_path_a_rework_then_maintenance_then_actuals(self):
        fixture = self.fixtures["a"]
        project = self.started(fixture)
        pid, versions = project["id"], [1]
        stages, types = [project["stage"]], ["implementation_started"]

        def step(action, expected_stage, **fields):
            status, body = self.act(fixture, action, **fields)
            self.assertEqual(status, 200, body)
            self.assertEqual(body["data"]["action"]["action"], action)
            project = body["data"]["project"]
            self.assertEqual(project["stage"], expected_stage)
            self.assertEqual(project["version"], versions[-1] + 1)
            versions.append(project["version"])
            stages.append(project["stage"])
            types.append(project["history"][-1]["event_type"])
            return project

        project = step("record_delivery", "delivered", deliverables="首批 120 件", actual_delivery_date=_today(),
                       acceptance_result="rejected", acceptance_evidence_ref="pod://a-1", acceptance_note="包装破损")
        self.assertEqual(project["acceptance_result"], "rejected")
        self.assertEqual(self.allowed(project), {**dict.fromkeys(ACTION_NAMES, False), "start_rework": True,
                                                 "record_actuals": True})
        project = step("start_rework", "implementation", reason="包装破损", corrective_plan="换加固包装")
        self.assertEqual((project["rework_round"], project["acceptance_result"]), (1, "rejected"))
        self.assertEqual(project["history"][-1]["payload"]["reason"], "包装破损")
        self.assertEqual(self.allowed(project)["record_delivery"], True)
        project = step("record_delivery", "delivered", deliverables="首批 120 件（返工后）", actual_delivery_date=_today(),
                       acceptance_result="accepted_with_notes", acceptance_evidence_ref="pod://a-2")
        self.assertEqual((project["acceptance_result"], project["rework_round"]), ("accepted_with_notes", 1))
        self.assertEqual([a["reason"] for a in project["available_actions"] if a["action"] == "enter_maintenance"], [None])
        project = step("enter_maintenance", "maintenance", maintenance_owner="赵维护", next_followup_at="2027-01-27T08:00:00Z",
                       service_note="有复购意向")
        self.assertEqual((project["maintenance_owner"], project["next_followup_at"], project["service_note"]),
                         ("赵维护", "2027-01-27T08:00:00Z", "有复购意向"))
        project = step("maintenance_checkin", "maintenance", note="首次回访：补货 500 件",
                       next_followup_at="2027-02-27T08:00:00Z")
        self.assertEqual((project["next_followup_at"], project["history"][-1]["payload"]["note"]),
                         ("2027-02-27T08:00:00Z", "首次回访：补货 500 件"))
        self.assertEqual(stages, ["implementation", "delivered", "implementation", "delivered", "maintenance", "maintenance"])
        self.assertEqual(types, ["implementation_started", "delivery_recorded", "rework_started", "delivery_recorded",
                                 "maintenance_entered", "maintenance_checkin"])
        self.assertEqual([e["recorded_by"] for e in project["history"]], [OPERATOR] * 6)
        for event in project["history"]:
            self.assertEqual(sorted(event), ["event_id", "event_type", "occurred_at", "payload", "recorded_by"])
        self.assertEqual(self.allowed(project), {**dict.fromkeys(ACTION_NAMES, False), "maintenance_checkin": True,
                                                 "record_actuals": True})
        # 实际收支：运费比基准多 40，其余与基准一致 → 差额能逐项解释
        body = self.actuals_body(fixture, project, key="actuals-a")
        body["items"]["freight_cost"] += 40
        section = self.baseline_section(fixture)
        status, outcome = self.post_action(pid, body)
        self.assertEqual(status, 200, outcome)
        project = outcome["data"]["project"]
        self.assertEqual(project["version"], 7)
        actual = project["actuals"][0]
        self.assertEqual((actual["scope"], actual["currency"], actual["evidence_ref"], actual["recorded_by"]),
                         ("primary", "USD", "ledger://m7-1", OPERATOR))
        self.assertEqual(actual["total_cost"], sum(body["items"].values()))
        self.assertEqual(actual["net"], body["revenue"] - actual["total_cost"])
        self.assertIsNone(actual["peak_cash"])
        comparison = project["comparison"]
        summary = comparison["summary"]
        self.assertEqual((comparison["actual_id"], comparison["scope"], comparison["baseline_integrity_ok"],
                          comparison["reconciliation_ok"]), (actual["actual_id"], "primary", True, True))
        self.assertEqual(summary["estimated_net"], section["net"])
        self.assertEqual(summary["actual_net"], actual["net"])
        self.assertEqual(summary["net_delta"], actual["net"] - section["net"])
        self.assertAlmostEqual(summary["net_delta"], -40, places=6)
        freight = next(line for line in comparison["line_items"] if line["key"] == "freight_cost")
        self.assertEqual((freight["estimated"], freight["actual"], freight["delta"], freight["profit_impact"]),
                         (section["items"]["freight_cost"], body["items"]["freight_cost"], 40, -40))
        self.assertEqual(sorted(comparison["line_items"][0]), ["actual", "delta", "estimated", "key", "kind", "label", "profit_impact"])
        self.assertLessEqual(abs(comparison["explanation"]["residual"]), 1e-4)
        self.assertEqual(project["history"][-1]["event_type"], "actuals_recorded")
        self.assertEqual(_counts(self.wb.db_path, fixture), {"handovers": 1, "events": 7, "actuals": 1, "actions": 7})

    def test_path_b_first_batch_and_restock_are_separate_scopes_with_kept_history(self):
        fixture = self.fixtures["b"]
        project = self.delivered(fixture, deliverables="首批 200 件")
        self.assertEqual(sorted(project["actuals_form"]), ["primary", "restock"])
        restock = project["actuals_form"]["restock"]
        self.assertEqual((restock["model"], [i["key"] for i in restock["items"]], [q["key"] for q in restock["quantities"]]),
                         ("creator", ["production_cost", "fulfillment_cost", "tax_cost", "labor_cost"], ["quantity"]))
        period = f"{restock['period']} · 补货"  # 补货是同周期内的独立情景：周期以基准周期为前缀
        status, body = self.post_action(project["id"], self.actuals_body(fixture, project, "restock", period="另一个周期"))
        self.assert_refused((status, body), 422, "project_action_refused", "补货周期口径不一致")
        status, body = self.post_action(project["id"], self.actuals_body(fixture, project, key="first-batch"))
        self.assertEqual(status, 200, body)
        project = body["data"]["project"]
        status, body = self.post_action(project["id"], self.actuals_body(fixture, project, "restock", key="restock", period=period))
        self.assertEqual(status, 200, body)
        project = body["data"]["project"]
        self.assertEqual([(a["scope"], a["period"]) for a in project["actuals"]],
                         [("restock", period), ("primary", project["baseline"]["period"])])  # 新的在前，历史保留
        self.assertEqual({a["currency"] for a in project["actuals"]}, {project["baseline"]["currency"]})
        self.assertEqual((project["comparison"]["scope"], project["comparison"]["period"]), ("restock", period))
        self.assertEqual([e["event_type"] for e in project["history"]].count("actuals_recorded"), 2)
        self.assertEqual(_counts(self.wb.db_path, fixture), {"handovers": 1, "events": 4, "actuals": 2, "actions": 4})

    def test_project_actions_leave_both_core_metrics_inputs_untouched(self):
        fixture = self.fixtures["c"]
        fingerprint, metrics = _fingerprint(self.wb.db_path), self.metrics()
        project = self.delivered(fixture, acceptance="rejected")
        self.act(fixture, "start_rework", reason="配色偏差")
        self.act(fixture, "record_delivery", deliverables="重做 200 件", actual_delivery_date=_today(),
                 acceptance_result="accepted_with_notes", acceptance_evidence_ref="pod://b-2")
        self.act(fixture, "enter_maintenance", maintenance_owner="赵维护")
        self.post_action(project["id"], self.actuals_body(fixture, self.project(project["id"])))
        self.post_action(project["id"], {**self.actuals_body(fixture, self.project(project["id"])), "revenue": None})  # 被拒
        self.assertEqual(_fingerprint(self.wb.db_path), fingerprint)  # 验证任务与验证事件一行未动
        after = self.metrics()
        self.assertEqual({k: after[k] for k in ("confirmed", "matured", "success", "quote_denominator")},
                         {k: metrics[k] for k in ("confirmed", "matured", "success", "quote_denominator")})


# ---------------------------------------------------------------- 跳级与缺证据的拒绝（A3）


class RefusalTest(ProjectCase):
    @classmethod
    def seed(cls) -> None:
        super().seed()
        for name in ("skips", "accepted", "rejected", "eligible"):
            cls._validated(name)

    def test_stage_skips_are_refused_without_trace(self):
        fixture = self.fixtures["skips"]
        project = self.started(fixture)
        untouched = {"handovers": 1, "events": 1, "actuals": 0, "actions": 1}
        good = self.actuals_body(fixture, project)
        cases = [
            (self.act(fixture, "start_rework", reason="太早"), "不在已交付阶段"),
            (self.act(fixture, "enter_maintenance", maintenance_owner="赵维护"), "仅已交付商机可进入维护"),
            (self.act(fixture, "maintenance_checkin", note="太早"), "不在维护阶段"),
            (self.post_action(fixture["project_id"], good), "须交付后方可记录实际收益"),
        ]
        for outcome, fragment in cases:
            self.assert_refused(outcome, 422, "project_action_refused", fragment)
        self.assert_untouched(fixture, untouched)
        self.assertEqual({a["action"] for a in project["available_actions"] if a["allowed"]}, {"record_delivery"})
        self.assertEqual(project, self.project(project["id"]))

    def test_accepted_delivery_cannot_be_reworked_or_redelivered(self):
        fixture = self.fixtures["accepted"]
        project = self.delivered(fixture)
        self.assert_refused(self.act(fixture, "start_rework", reason="无"), 422, "project_action_refused", "验收通过，无需整改")
        self.assert_refused(self.act(fixture, "record_delivery", deliverables="再交一次", actual_delivery_date=_today(),
                                     acceptance_result="accepted", acceptance_evidence_ref="pod://x"),
                            422, "project_action_refused", "已验收通过")
        self.assertEqual({a["action"] for a in project["available_actions"] if a["allowed"]}, {"enter_maintenance", "record_actuals"})
        self.assert_untouched(fixture, {"handovers": 1, "events": 2, "actuals": 0, "actions": 2})

    def test_rejected_delivery_cannot_enter_maintenance(self):
        fixture = self.fixtures["rejected"]
        project = self.delivered(fixture, acceptance="rejected")
        self.assert_refused(self.act(fixture, "enter_maintenance", maintenance_owner="赵维护"),
                            422, "project_action_refused", "验收结果为未通过")
        self.assert_untouched(fixture, {"handovers": 1, "events": 2, "actuals": 0, "actions": 2})

    def test_actions_need_a_started_project_and_a_known_id(self):
        fixture = self.fixtures["eligible"]
        self.assert_refused(self.act(fixture, "record_delivery", deliverables="x", actual_delivery_date=_today(),
                                     acceptance_result="accepted", acceptance_evidence_ref="pod://x"),
                            404, "project_not_started", "先在商机中心启动")
        unknown = "prj-" + "0" * 20
        self.assert_refused(self.get(f"{BASE}/{unknown}"), 404, "project_not_found")
        self.assert_refused(self.post_action(unknown, self.start_body(fixture)), 404, "project_not_found")
        self.assert_untouched(fixture, {"handovers": 0, "events": 0, "actuals": 0, "actions": 0})


# ---------------------------------------------------------------- 实际收支：未知不记零、不混算（A4、A6）


class ActualsTest(ProjectCase):
    @classmethod
    def seed(cls) -> None:
        super().seed()
        for name in ("unknown", "invalid", "currency", "scope"):
            cls._validated(name)

    def test_unknown_values_are_refused_and_listed_never_stored_as_zero(self):
        fixture = self.fixtures["unknown"]
        project = self.delivered(fixture)
        good = self.actuals_body(fixture, project)
        untouched = {"handovers": 1, "events": 2, "actuals": 0, "actions": 2}
        cases = [
            ({**good, "revenue": None}, ["实际收入"]),
            ({**good, "labor_hours": None}, ["实际人工小时"]),
            ({**good, "items": {**good["items"], "freight_cost": None}}, ["跨境运费"]),
            ({**good, "quantities": {**good["quantities"], "sellable": None}}, ["可售/交付数量"]),
            ({**good, "items": {k: v for k, v in good["items"].items() if k != "tax_cost"}}, ["税费"]),  # 缺项同样按未知处理
        ]
        for body, labels in cases:
            with self.subTest(labels=labels):
                error = self.assert_refused(self.post_action(project["id"], body), 422, "actuals_unknown", "不能记为零")
                for label in labels:
                    self.assertIn(label, error["message"])
        self.assert_untouched(fixture, untouched)
        zero = {**good, "items": {**good["items"], "other_fixed_cost": 0}, "peak_cash": None}
        status, body = self.post_action(project["id"], zero)  # 0 只表示确认无此项：照常入库，不是未知
        self.assertEqual(status, 200, body)
        actual = body["data"]["project"]["actuals"][0]
        self.assertEqual((actual["items"]["other_fixed_cost"], actual["peak_cash"], actual["roi"]), (0, None, None))
        self.assertEqual(actual["revenue"], good["revenue"])

    def test_negative_non_finite_and_inconsistent_inputs_are_refused(self):
        fixture = self.fixtures["invalid"]
        project = self.delivered(fixture)
        good = self.actuals_body(fixture, project)
        untouched = {"handovers": 1, "events": 2, "actuals": 0, "actions": 2}
        cases = [
            ({**good, "revenue": -1}, "不能为负数"),
            ({**good, "revenue": float("nan")}, "有限数字"),
            ({**good, "labor_hourly_rate": 999}, "人工成本勾稽不一致"),
            ({**good, "items": {**good["items"], "运费加价": 10}}, "成本项"),
            ({**good, "quantities": {**good["quantities"], "pieces": 10}}, "数量字段"),
            ({**good, "quantities": {**good["quantities"], "sellable": good["quantities"]["purchase_quantity"] + 1}}, "大于"),
        ]
        for body, fragment in cases:
            with self.subTest(fragment=fragment):
                self.assert_refused(self.post_action(project["id"], body), 422, "project_action_refused", fragment)
        self.assert_untouched(fixture, untouched)

    def test_currency_and_period_must_match_the_baseline(self):
        fixture = self.fixtures["currency"]
        project = self.delivered(fixture)
        good = self.actuals_body(fixture, project)
        self.assert_refused(self.post_action(project["id"], {**good, "currency": "CNY"}), 422, "project_action_refused", "币种不一致")
        self.assert_refused(self.post_action(project["id"], {**good, "period": "另一个周期"}), 422, "project_action_refused",
                            "周期口径不一致")
        self.assert_untouched(fixture, {"handovers": 1, "events": 2, "actuals": 0, "actions": 2})
        status, body = self.post_action(project["id"], good)
        self.assertEqual(status, 200, body)
        after = body["data"]["project"]
        self.assertEqual((after["actuals"][0]["currency"], after["comparison"]["currency"]),
                         (after["baseline"]["currency"], after["baseline"]["currency"]))

    def test_scope_the_baseline_did_not_model_is_refused_as_422(self):
        fixture = self.fixtures["scope"]  # 采购供货模型只有整批口径
        project = self.delivered(fixture)
        body = {**self.actuals_body(fixture, project), "scope": "restock", "period": "x"}  # 详情里没有补货表单
        status, outcome = self.post_action(project["id"], body)
        self.assert_refused((status, outcome), 422, "project_action_refused", "restock")
        self.assert_untouched(fixture, {"handovers": 1, "events": 2, "actuals": 0, "actions": 2})


# ---------------------------------------------------------------- 基准指纹与已关闭记录


class BaselineIntegrityTest(ProjectCase):
    @classmethod
    def seed(cls) -> None:
        super().seed()
        for name in ("frozen", "original", "missing"):
            cls._validated(name)

    def _disables_registration(self, fixture, project) -> None:
        after = self.project(project["id"])
        self.assertEqual(after["baseline"]["integrity_ok"], False)
        entry = next(a for a in after["available_actions"] if a["action"] == "record_actuals")
        self.assertEqual((entry["allowed"], entry["reason"]), (False, "冻结的基准估算指纹异常，拒绝登记实际收支"))
        self.assert_refused(self.post_action(project["id"], self.actuals_body(fixture, project)), 422, "project_action_refused",
                            "指纹异常")
        self.assert_untouched(fixture, {"handovers": 1, "events": 2, "actuals": 0, "actions": 2})

    def test_tampered_frozen_estimate_disables_registration(self):
        fixture = self.fixtures["frozen"]
        project = self.delivered(fixture)
        self.sql("UPDATE webfollow_handovers SET baseline_digest = ? WHERE opportunity_key = ? AND data_class = ?",
                 "0" * 64, fixture["opportunity_key"], fixture["data_class"])
        self._disables_registration(fixture, project)

    def test_tampered_original_estimate_disables_registration(self):
        fixture = self.fixtures["original"]  # 冻结摘要完好，但 W3 里的原估算记录被改动过
        project = self.delivered(fixture)
        self.sql("UPDATE web_assessments SET scenario_name = scenario_name || '（被改动）' WHERE assessment_id = ?",
                 project["baseline"]["assessment_id"])
        self._disables_registration(fixture, project)

    def test_missing_original_estimate_disables_registration(self):
        fixture = self.fixtures["missing"]
        project = self.delivered(fixture)
        self.sql("DELETE FROM web_assessments WHERE assessment_id = ?", project["baseline"]["assessment_id"])
        self._disables_registration(fixture, project)


class ClosedProjectTest(ProjectCase):
    """历史关闭记录：经业务层启动并交付后，阶段被直接写成 closed，带一条业务层现在不会写出的 closed 事件。"""

    @classmethod
    def seed(cls) -> None:
        super().seed()
        fixture = cls._validated("closed")
        run = cls.wb.get_run(fixture["run_id"])
        estimate = _modelled(_assessments(cls.center, fixture["opportunity_key"], fixture["data_class"]))[0]["assessment_id"]
        store = HandoverStore(cls.wb.db_path, follow_store=cls.fs, assessment_store=cls.center.assessments, workbench=cls.wb)
        handover = store.start_implementation(
            fixture["opportunity_key"], data_class=fixture["data_class"], scout_id=run["scout_id"], version_id=run["version_id"],
            owner="旧负责人", confirmed_scope="历史记录：首批 120 件", planned_delivery_date=_today(), assessment_id=estimate,
            recorded_by="历史脚本")
        store.record_delivery(
            fixture["opportunity_key"], data_class=fixture["data_class"], deliverables="历史记录：首批交付", actual_delivery_date=_today(),
            acceptance_result="accepted", acceptance_evidence_ref="pod://legacy", recorded_by="历史脚本")
        with contextlib.closing(sqlite3.connect(str(cls.wb.db_path))) as conn:
            conn.execute("UPDATE webfollow_handovers SET stage = 'closed' WHERE handover_id = ?", (handover["handover_id"],))
            conn.execute(
                "INSERT INTO webfollow_handover_events (event_id, handover_id, event_type, occurred_at, recorded_by, payload_json) "
                "VALUES (?, ?, 'closed', ?, '历史脚本', ?)",
                ("hevt-m7-closed", handover["handover_id"], webfollow.utc_now(), json.dumps({"note": "历史关闭（造数时直接写入）"})))
            conn.commit()

    def test_closed_record_is_readable_and_accepts_no_action(self):
        fixture = self.fixtures["closed"]
        project = self.project(fixture["project_id"])
        self.assertEqual((project["stage"], project["stage_label"], project["version"]), ("closed", "已完结", 3))
        self.assertEqual([e["event_type"] for e in project["history"]],
                         ["implementation_started", "delivery_recorded", "closed"])
        self.assertEqual({a["allowed"] for a in project["available_actions"]}, {False})
        self.assertEqual({a["reason"] for a in project["available_actions"]}, {"项目已完结，不再接受动作"})
        self.assertEqual(self.opp(fixture)["handover"]["stage"], "closed")
        untouched = {"handovers": 1, "events": 3, "actuals": 0, "actions": 0}
        good = self.actuals_body(fixture, project)
        bodies = [
            self.start_body(fixture),
            {"action": "record_delivery", "deliverables": "x", "actual_delivery_date": _today(), "acceptance_result": "accepted",
             "acceptance_evidence_ref": "pod://x"},
            {"action": "start_rework", "reason": "x"},
            {"action": "enter_maintenance", "maintenance_owner": "赵维护"},
            {"action": "maintenance_checkin", "note": "x"},
            {k: v for k, v in good.items() if k not in ("expected_version", "idempotency_key", "operator")},
        ]
        for action, fields in zip(ACTION_NAMES, bodies):
            with self.subTest(action=action):
                body = {"expected_version": project["version"], "idempotency_key": _key("closed"), "operator": OPERATOR, **fields}
                outcome = self.post_action(fixture["project_id"], body)
                if action == "start_implementation":  # 已启动过的项目（含已完结）再次启动：契约里是 409
                    self.assert_refused(outcome, 409, "project_already_started")
                else:
                    self.assert_refused(outcome, 422, "project_action_refused", "项目已完结")
        self.assert_untouched(fixture, untouched)


# ---------------------------------------------------------------- 幂等、冲突与并发（A2）


class IdempotencyTest(ProjectCase):
    @classmethod
    def seed(cls) -> None:
        super().seed()
        for name in ("replay", "fresh", "checkin", "reusable"):
            cls._validated(name)

    def test_same_key_replays_and_a_different_payload_conflicts(self):
        fixture = self.fixtures["replay"]
        body = self.start_body(fixture, key="replay-start")
        status, first = self.post_action(fixture["project_id"], body)
        self.assertEqual(status, 200, first)
        status, second = self.post_action(fixture["project_id"], body)
        self.assertEqual(status, 200, second)
        self.assertEqual((first["data"]["action"]["replayed"], second["data"]["action"]["replayed"]), (False, True))
        self.assertEqual(first["data"]["action"]["action_id"], second["data"]["action"]["action_id"])
        self.assertEqual(first["data"]["action"]["recorded_at"], second["data"]["action"]["recorded_at"])
        self.assert_refused(self.post_action(fixture["project_id"], {**body, "owner": "另一位负责人"}),
                            409, "idempotency_payload_mismatch")
        self.assert_untouched(fixture, {"handovers": 1, "events": 1, "actuals": 0, "actions": 1})

    def test_replay_returns_the_project_as_it_is_now(self):
        fixture = self.fixtures["fresh"]
        body = self.start_body(fixture, key="replay-fresh")
        self.assertEqual(self.post_action(fixture["project_id"], body)[0], 200)
        self.assertEqual(self.act(fixture, "record_delivery", deliverables="首批 120 件", actual_delivery_date=_today(),
                                  acceptance_result="accepted", acceptance_evidence_ref="pod://x")[0], 200)
        status, body = self.post_action(fixture["project_id"], body)
        self.assertEqual((status, body["data"]["action"]["replayed"]), (200, True))
        self.assertEqual((body["data"]["project"]["stage"], body["data"]["project"]["version"]), ("delivered", 2))
        self.assert_untouched(fixture, {"handovers": 1, "events": 2, "actuals": 0, "actions": 2})

    def test_non_start_actions_replay_as_well(self):
        fixture = self.fixtures["checkin"]
        project = self.delivered(fixture)
        self.assertEqual(self.act(fixture, "enter_maintenance", maintenance_owner="赵维护")[0], 200)
        fields = {"note": "回访", "next_followup_at": "2027-03-01T08:00:00Z"}
        version = self.project(project["id"])["version"]  # 重放须原样重发：版本也和第一次相同
        self.assertEqual(self.act(fixture, "maintenance_checkin", key="replay-checkin", version=version, **fields)[0], 200)
        status, replay = self.act(fixture, "maintenance_checkin", key="replay-checkin", version=version, **fields)
        self.assertEqual((status, replay["data"]["action"]["replayed"]), (200, True))
        self.assertEqual(len(self.project(project["id"])["history"]), 4)
        self.assertEqual(self.project(project["id"])["next_followup_at"], "2027-03-01T08:00:00Z")

    def test_store_refusal_inside_the_transaction_leaves_no_trace_and_the_key_is_reusable(self):
        fixture = self.fixtures["reusable"]
        project = self.started(fixture)
        key = "retry-after-store-refusal"
        self.assert_refused(self.act(fixture, "enter_maintenance", key=key, maintenance_owner="赵维护"),
                            422, "project_action_refused", "仅已交付商机可进入维护")
        self.assert_untouched(fixture, {"handovers": 1, "events": 1, "actuals": 0, "actions": 1})
        self.assertEqual(self.project(project["id"])["version"], 1)
        status, body = self.act(fixture, "record_delivery", key=key, deliverables="首批 120 件", actual_delivery_date=_today(),
                                acceptance_result="accepted", acceptance_evidence_ref="pod://x")
        self.assertEqual((status, body["data"]["action"]["replayed"]), (200, False))  # 被拒的键没有被占用


class ConflictTest(ProjectCase):
    @classmethod
    def seed(cls) -> None:
        super().seed()
        for name in ("stale", "same", "starts", "edits"):
            cls._validated(name)

    def test_stale_version_conflicts_until_the_detail_is_reread(self):
        fixture = self.fixtures["stale"]
        project = self.started(fixture)
        fields = dict(deliverables="首批 120 件", actual_delivery_date=_today(), acceptance_result="accepted",
                      acceptance_evidence_ref="pod://x")
        self.assertEqual(self.act(fixture, "record_delivery", version=1, key="deliver-1", **fields)[0], 200)
        error = self.assert_refused(self.act(fixture, "record_delivery", version=1, key="deliver-2", **fields),
                                    409, "version_conflict", "项目已是版本 2（提交基于 1）", "重新读取详情")
        self.assertEqual(self.project(project["id"])["version"], 2)
        self.assertEqual(error["code"], "version_conflict")
        status, body = self.act(fixture, "record_delivery", version=2, key="deliver-2", **fields)
        self.assert_refused((status, body), 422, "project_action_refused", "已验收通过")  # 版本对了，轮到业务规则说话
        self.assert_untouched(fixture, {"handovers": 1, "events": 2, "actuals": 0, "actions": 2})

    def test_concurrent_same_key_start_executes_once(self):
        fixture = self.fixtures["same"]
        body = self.start_body(fixture, key="concurrent-start")
        outcomes = self._parallel([lambda: self.post_action(fixture["project_id"], body) for _ in range(8)])
        self.assertEqual([status for status, _ in outcomes], [200] * 8, outcomes)
        self.assertEqual(sorted(b["data"]["action"]["replayed"] for _, b in outcomes), [False] + [True] * 7)
        self.assertEqual(len({b["data"]["action"]["action_id"] for _, b in outcomes}), 1)
        self.assert_untouched(fixture, {"handovers": 1, "events": 1, "actuals": 0, "actions": 1})

    def test_concurrent_starts_with_different_keys_create_one_project(self):
        fixture = self.fixtures["starts"]
        outcomes = self._parallel([lambda n=n: self.start(fixture, key=f"start-{n}") for n in range(6)])
        self.assertEqual(sorted(status for status, _ in outcomes), [200] + [409] * 5, outcomes)
        self.assertEqual({body["error"]["code"] for status, body in outcomes if status == 409}, {"project_already_started"})
        self.assert_untouched(fixture, {"handovers": 1, "events": 1, "actuals": 0, "actions": 1})

    def test_concurrent_actions_on_one_version_have_a_single_winner(self):
        fixture = self.fixtures["edits"]
        project = self.delivered(fixture)
        self.assertEqual(self.act(fixture, "enter_maintenance", maintenance_owner="赵维护")[0], 200)
        project = self.project(project["id"])
        outcomes = self._parallel([lambda n=n: self.act(fixture, "maintenance_checkin", key=f"checkin-{n}", version=project["version"],
                                                        note=f"第 {n} 份回访") for n in range(6)])
        self.assertEqual(sorted(status for status, _ in outcomes), [200] + [409] * 5, outcomes)
        self.assertEqual({body["error"]["code"] for status, body in outcomes if status == 409}, {"version_conflict"})
        after = self.project(project["id"])
        self.assertEqual(after["version"], project["version"] + 1)
        self.assertRegex(after["history"][-1]["payload"]["note"], r"^第 \d 份回访$")


class ReplayRaceTest(ProjectCase):
    """事务外的定位与预演开始之前，同键的另一个请求已经提交：必须按重放返回，不能报成拒绝。"""

    @classmethod
    def seed(cls) -> None:
        super().seed()
        for name in ("start", "other", "body", "genuine"):
            cls._validated(name)
        cls._quoted("quoted")

    def _race(self, fixture, body, competing):
        """第一次幂等查找确实未命中；在它返回之后、事务开始之前，另一个同键请求先提交。不靠线程时序。"""

        real = self.projects._lookup
        seen = {"lookups": 0, "committed": None, "injecting": False}

        def racing_lookup(scope, key):
            prior = real(scope, key)
            seen["lookups"] += 1
            if prior is None and not seen["injecting"]:
                seen["injecting"] = True  # 先置位：抢先的那个请求自己也会查一次，不能再注入
                seen["committed"] = competing()  # 同一进程内直接调用，先后关系确定，不靠线程时序
            return prior  # 仍是查找那一刻的结果：未命中

        with unittest.mock.patch.object(self.projects, "_lookup", racing_lookup):
            outcome = self.post_action(fixture["project_id"], body)
        return outcome, seen

    def test_same_key_same_body_still_replays_after_a_competing_commit(self):
        fixture = self.fixtures["start"]
        body = self.start_body(fixture, key="race-start")
        outcome, seen = self._race(fixture, body, lambda: _submit_direct(self.projects, fixture, body))
        self.assertEqual(seen["lookups"], 3)  # 外层第一次未命中、抢先的请求自己查的一次、外层被拒后复查命中
        committed = seen["committed"]
        self.assertEqual((committed["action"]["replayed"], committed["project"]["version"]), (False, 1))
        self.assertEqual(outcome[0], 200, outcome[1])
        self.assertEqual(outcome[1]["data"]["action"], {**{k: committed["action"][k] for k in ("action_id", "action", "operator", "recorded_at")},
                                                        "replayed": True})
        self.assert_untouched(fixture, {"handovers": 1, "events": 1, "actuals": 0, "actions": 1})

    def test_same_key_different_body_after_a_competing_commit_is_a_payload_mismatch(self):
        fixture = self.fixtures["body"]
        body = self.start_body(fixture, key="race-body", owner="后来的负责人")
        competing = self.start_body(fixture, key="race-body")
        outcome, _ = self._race(fixture, body, lambda: _submit_direct(self.projects, fixture, competing))
        self.assert_refused(outcome, 409, "idempotency_payload_mismatch")
        self.assert_untouched(fixture, {"handovers": 1, "events": 1, "actuals": 0, "actions": 1})

    def test_non_start_action_replays_the_same_way(self):
        fixture = self.fixtures["other"]
        project = self.delivered(fixture)
        self.assertEqual(self.act(fixture, "enter_maintenance", maintenance_owner="赵维护")[0], 200)
        project = self.project(project["id"])
        fields = {"expected_version": project["version"], "idempotency_key": "race-checkin", "operator": OPERATOR,
                  "note": "回访", "next_followup_at": "2027-03-01T08:00:00Z"}
        outcome, seen = self._race(fixture, {"action": "maintenance_checkin", **fields},
                                   lambda: _submit_direct(self.projects, fixture, {"action": "maintenance_checkin", **fields}))
        self.assertIsNotNone(seen["committed"])
        self.assertEqual(outcome[0], 200, outcome[1])
        self.assertEqual((outcome[1]["data"]["action"]["replayed"], outcome[1]["data"]["project"]["version"]),
                         (True, project["version"] + 1))
        self.assert_untouched(fixture, {"handovers": 1, "events": 4, "actuals": 0, "actions": 4})

    def test_a_different_key_is_still_refused_and_a_genuine_refusal_stays(self):
        fixture = self.fixtures["genuine"]
        body = self.start_body(fixture, key="race-other-key")
        outcome, seen = self._race(fixture, body, lambda: _submit_direct(self.projects, fixture, self.start_body(fixture, key="race-first")))
        self.assert_refused(outcome, 409, "project_already_started")  # 不是重放：另一个键已经把项目启动了
        self.assert_untouched(fixture, {"handovers": 1, "events": 1, "actuals": 0, "actions": 1})
        self.assert_refused(self.start(self.fixtures["quoted"]), 422, "project_action_refused", "尚未通过验证")


class WriteIsolationTest(ProjectCase):
    """写入进行中，另一个线程读：读走自己的连接，看不到未提交的启动，也不会碰到写入方的事务连接。"""

    @classmethod
    def seed(cls) -> None:
        super().seed()
        cls._validated("iso")

    def test_reads_during_a_write_use_their_own_connections(self):
        fixture = self.fixtures["iso"]
        original = HandoverStore.start_implementation
        entered, release = threading.Event(), threading.Event()
        results: list = []

        def blocked(store, *args, **kwargs):
            done = original(store, *args, **kwargs)  # 交接行与事件已写入本事务，尚未提交
            entered.set()
            release.wait(30)
            return done

        def read(label, call):
            try:
                results.append((label, "ok", call()))
            except AdminError as exc:
                results.append((label, "refused", exc.status_code, exc.code))
            except Exception as exc:  # noqa: BLE001 - 把任何意外异常原样带给断言
                results.append((label, "error", type(exc).__name__, str(exc)[:120]))

        body = self.start_body(fixture)
        with unittest.mock.patch.object(HandoverStore, "start_implementation", blocked):
            writer = threading.Thread(target=lambda: results.append(("writer", _submit_direct(self.projects, fixture, body))))
            writer.start()
            try:
                self.assertTrue(entered.wait(30))
                pid = fixture["project_id"]
                row = next(r for r in self.center._snapshot(admin_mod.read_time()).rows
                           if r["opportunity_key"] == fixture["opportunity_key"])
                readers = [threading.Thread(target=read, args=call) for call in (
                    ("detail", lambda: self.projects.detail(pid)),
                    ("list", lambda: self.projects.list(stage=None, q=None, data_class=None, page=1, page_size=20,
                                                        sort="updated_at", order="desc")["total"]),
                    ("handover", lambda: self.projects.opportunity_handover(row)["stage"]),
                )]
                for reader in readers:
                    reader.start()
                for reader in readers:
                    reader.join(30)
            finally:
                release.set()
                writer.join(60)
        self.assertFalse(writer.is_alive())
        self.assertEqual(sorted(r[:2] for r in results if r[0] != "writer"),
                         [("detail", "refused"), ("handover", "ok"), ("list", "ok")])
        refused = next(r for r in results if r[0] == "detail")
        self.assertEqual(refused[2:], (404, "project_not_started"))  # 未提交的启动对别的连接不可见
        self.assertEqual(next(r for r in results if r[0] == "list")[2], 0)
        self.assertIsNone(next(r for r in results if r[0] == "handover")[2])
        self.assertIsNone(self.projects.hs._borrowed)  # 共享的读取实例从未被改
        self.assertEqual(self.project(pid)["stage"], "implementation")



# ---------------------------------------------------------------- 失败无部分写入（A2）


class AtomicityTest(ProjectCase):
    @classmethod
    def seed(cls) -> None:
        super().seed()
        for name in ("start", "actuals"):
            cls._validated(name)

    def test_failed_registration_rolls_back_the_start(self):
        fixture = self.fixtures["start"]
        body = self.start_body(fixture, key="retry-after-failure")
        self.sql("CREATE TRIGGER m7_fail BEFORE INSERT ON admin_project_actions "
                 "BEGIN SELECT RAISE(ABORT, 'm7 注入'); END")
        try:
            status, outcome = self.post_action(fixture["project_id"], body)
            self.assertEqual((status, outcome["error"]["code"]), (500, "internal_error"), outcome)
            self.assert_untouched(fixture, {"handovers": 0, "events": 0, "actuals": 0, "actions": 0})
            self.assertNotIn("m7 注入", json.dumps(outcome, ensure_ascii=False))
        finally:
            self.sql("DROP TRIGGER m7_fail")
        status, outcome = self.post_action(fixture["project_id"], body)
        self.assertEqual(status, 200, outcome)
        self.assertEqual(outcome["data"]["action"]["replayed"], False)  # 同一个键可以重试
        self.assert_untouched(fixture, {"handovers": 1, "events": 1, "actuals": 0, "actions": 1})

    def test_failed_registration_rolls_back_the_actuals(self):
        fixture = self.fixtures["actuals"]
        project = self.delivered(fixture)
        body = self.actuals_body(fixture, project, key="retry-actuals")
        self.sql("CREATE TRIGGER m7_fail BEFORE INSERT ON admin_project_actions "
                 "BEGIN SELECT RAISE(ABORT, 'm7 注入'); END")
        try:
            status, outcome = self.post_action(project["id"], body)
            self.assertEqual((status, outcome["error"]["code"]), (500, "internal_error"), outcome)
            self.assert_untouched(fixture, {"handovers": 1, "events": 2, "actuals": 0, "actions": 2})
        finally:
            self.sql("DROP TRIGGER m7_fail")
        status, outcome = self.post_action(project["id"], body)
        self.assertEqual(status, 200, outcome)
        self.assert_untouched(fixture, {"handovers": 1, "events": 3, "actuals": 1, "actions": 3})


# ---------------------------------------------------------------- 列表


class ListTest(ProjectCase):
    @classmethod
    def seed(cls) -> None:
        super().seed()
        for name in ("a", "b", "c", "masked"):
            cls._validated(name)

    def _three_projects(self) -> dict:
        self.started(self.fixtures["a"], owner="李实施", confirmed_scope="Car Mount 首批 120 件")
        self.started(self.fixtures["b"], confirmed_scope="博主联名马克杯 200 件")
        self.act(self.fixtures["b"], "record_delivery", deliverables="首批 200 件", actual_delivery_date=_today(),
                 acceptance_result="accepted", acceptance_evidence_ref="pod://b")
        self.started(self.fixtures["c"])
        self.act(self.fixtures["c"], "record_delivery", deliverables="首批", actual_delivery_date=_today(),
                 acceptance_result="accepted", acceptance_evidence_ref="pod://c")
        self.act(self.fixtures["c"], "enter_maintenance", maintenance_owner="赵维护")
        return {name: self.fixtures[name]["project_id"] for name in "abc"}

    def test_stage_keyword_pagination_and_sort(self):
        ids = self._three_projects()

        def mine(items):  # 另一个用例已先启动了「脱敏」商机；这里只看本用例的三个项目
            return [i["id"] for i in items if i["id"] in ids.values()]

        self.assertEqual(mine(self.list_data(stage="implementation")["items"]), [ids["a"]])
        self.assertEqual(mine(self.list_data(stage="maintenance")["items"]), [ids["c"]])
        self.assertEqual(mine(self.list_data(stage="closed")["items"]), [])
        for needle, expected in (("马克杯", ["b"]), ("李实施", ["a"]), ("赵维护", ["c"]), (" car mount ", ["a"]),
                                 ("首批", ["a", "c"]), ("李实施 马克杯", [])):  # 关键词整串匹配，不是分词
            with self.subTest(q=needle):
                self.assertEqual(sorted(mine(self.list_data(q=needle)["items"])), sorted(ids[n] for n in expected))
        all_items = self.list_data(page_size=100)["items"]
        self.assertEqual(len(all_items), all_items and self.list_data(page_size=100)["total"])
        paged = [i for page in (1, 2, 3, 4) for i in self.list_data(page=page, page_size=2)["items"]]
        self.assertEqual([i["id"] for i in paged], [i["id"] for i in all_items])  # 稳定分页，不重不漏
        self.assertEqual(self.list_data(page=99, page_size=2)["items"], [])
        self.assertEqual(mine(self.list_data(sort="started_at", order="asc", page_size=100)["items"]),
                         self._order(ids.values(), "started_at"))
        expected = self._order(ids.values(), "updated_at", reverse=True)
        listed = self.list_data(page_size=100)["items"]
        self.assertEqual(mine(listed), expected)
        self.assertEqual([(i["id"], i["stage_label"]) for i in listed if i["id"] in expected],
                         [(pid, self.project(pid)["stage_label"]) for pid in expected])

    def _order(self, pids, field, *, reverse=False) -> list:
        """列表的排序规则：先按 id 升序，再稳定地按字段排；并列项仍按 id 升序。"""

        return sorted(sorted(pids), key=lambda pid: self.project(pid)[field], reverse=reverse)

    def test_free_text_in_the_list_is_masked_like_the_detail(self):
        fixture = self.fixtures["masked"]
        secrets = _secrets()
        self.assertEqual(self.start(fixture, owner=f"李实施（图纸 {secrets['path']}）")[0], 200)
        status, listed = self.get(f"{BASE}?q={urllib.parse.quote('李实施')}")
        self.assertEqual((status, listed["data"]["total"]), (200, 1))
        item, detail = listed["data"]["items"][0], self.project(fixture["project_id"])
        self.assertNotIn(secrets["path"], json.dumps(listed, ensure_ascii=False))
        self.assertIn("[路径]", detail["owner"])
        self.assertEqual({k: item[k] for k in item if k in detail}, {k: detail[k] for k in item if k in detail})  # 与详情逐字段一致

    def test_bounds_and_invalid_parameters(self):
        for query in ("page=0", "page_size=101", "page_size=0", "stage=unknown", "sort=title", "order=sideways",
                      "q=" + "x" * 201):
            with self.subTest(query=query):
                status, body = self.get(f"{BASE}?{query}")
                self.assertEqual((status, body["error"]["code"]), (422, "invalid_parameter"), body)
        status, body = self.get(f"{BASE}/" + "p" * 65)
        self.assertEqual((status, body["error"]["code"]), (422, "invalid_parameter"))
        status, body = self.get(f"{BASE}?page=1&page_size=1&sort=started_at&order=asc&stage=delivered")
        self.assertEqual((status, body["data"]), (200, {"items": [], "total": 0, "page": 1, "page_size": 1}))


# ---------------------------------------------------------------- 守卫、只读与泄露


class GuardAndLeakTest(ProjectCase):
    @classmethod
    def seed(cls) -> None:
        super().seed()
        cls._validated("guard")
        cls._quoted("leak")

    def assert_clean(self, body, secrets: dict) -> None:
        text = json.dumps(body, ensure_ascii=False)
        for label, value in secrets.items():
            self.assertNotIn(value, text, label)

    def test_write_guards_and_host_check(self):
        fixture = self.fixtures["guard"]
        payload = self.start_body(fixture, key="guard-key")
        same = f"http://127.0.0.1:{self.srv.port}"
        cases = [({"X-CSRF-Token": self.srv.token, "Origin": "http://evil.example"}, 403, "origin_not_allowed"),
                 ({"X-CSRF-Token": self.srv.token, "Origin": ""}, 403, "origin_required"),
                 ({"Origin": same}, 403, "csrf_required"),
                 ({"Origin": same, "X-CSRF-Token": "wrong"}, 403, "csrf_invalid")]
        for headers, status, code in cases:
            with self.subTest(code=code):
                got, body = self.srv.req("POST", f"{BASE}/{fixture['project_id']}/actions", payload, headers=headers)
                self.assertEqual((got, body["error"]["code"]), (status, code), body)
        got, body = self.srv.req("POST", f"{BASE}/{fixture['project_id']}/actions", payload, host="evil.example")
        self.assertEqual((got, body["error"]["code"]), (403, "host_not_allowed"))
        for path in (BASE, f"{BASE}/{fixture['project_id']}"):
            got, body = self.srv.req("GET", path, host="evil.example")  # 读接口同样查 Host
            self.assertEqual((got, body["error"]["code"]), (403, "host_not_allowed"), path)
        got, _, raw = self.srv.server.raw(f"{BASE}/{fixture['project_id']}/actions", "POST", headers={"Host": "evil.example"})
        self.assertEqual(got, 403)
        got, body = self.srv.req("POST", f"{BASE}/{fixture['project_id']}/actions", payload, media="text/plain")
        self.assertEqual((got, body["error"]["code"]), (415, "json_required"))
        self.assertEqual(self.list_data()["total"], 0)

    def test_read_only_server_refuses_projects_and_public_api_never_exposes_them(self):
        with running(self.tmp / "dist") as plain:  # 未配置管理：纯只读服务
            payload = json.dumps(self.start_body(self.fixtures["guard"])).encode("utf-8")
            for method, path in (("GET", BASE), ("GET", f"{BASE}/prj-0"), ("POST", f"{BASE}/prj-0/actions")):
                with self.subTest(method=method, path=path):
                    conn = http.client.HTTPConnection("127.0.0.1", plain.port, timeout=10)
                    try:
                        conn.request(method, path, body=payload if method == "POST" else None,
                                     headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{plain.port}"})
                        response = conn.getresponse()
                        raw = response.read()
                        self.assertEqual(response.status, 503, raw[:200])
                        self.assertEqual(json.loads(raw)["error"]["code"], "admin_not_configured")
                    finally:
                        conn.close()
            status, _, raw = plain.raw("/api/v1/projects")
            self.assertEqual(status, 404)
            for path in ("/api/v1/opportunities?mode=demo", "/api/v1/overview?mode=demo"):
                status, _, raw = plain.raw(path)
                self.assertEqual(status, 200, path)
                for key in ("admin/projects", "prj-", "started_by", "confirmed_scope"):
                    self.assertNotIn(key, raw.decode("utf-8"), key)

    def test_validation_errors_echo_neither_values_nor_unknown_field_names(self):
        secrets = _secrets()
        fixture = self.fixtures["guard"]
        pid = fixture["project_id"]
        good = self.start_body(fixture)
        with _captured_logs() as captured:
            cases = [
                (self.post_action(pid, {**good, secrets["email"]: "x"}), 422, "invalid_parameter"),
                (self.post_action(pid, {**good, "confirmed_scope": secrets["email"] * 90}), 422, "invalid_parameter"),
                (self.post_action(pid, {**good, "idempotency_key": secrets["key"] * 6}), 422, "invalid_parameter"),
                (self.post_action(pid, {**good, "expected_version": -1}), 422, "invalid_parameter"),
                (self.post_action(pid, {**good, "action": "close_project"}), 422, "invalid_parameter"),
                (self.post_action(pid, {**good, "action": "record_actuals", "revenue": "很多"}), 422, "invalid_parameter"),
                (self.post_action(pid, {**good, "action": "record_delivery", "acceptance_result": "so_so",
                                        "deliverables": "x", "actual_delivery_date": _today(), "acceptance_evidence_ref": "pod://x"}),
                 422, "invalid_parameter"),
                (self.get(f"{BASE}/{secrets['key'] * 3}"), 422, "invalid_parameter"),
            ]
            for index, (outcome, status, code) in enumerate(cases):
                with self.subTest(case=index):
                    self.assert_refused(outcome, status, code)
                    self.assert_clean(outcome[1], secrets)
            logs = "\n".join(captured)
            self.assertNotIn("Exception in ASGI application", logs)
            for label, value in secrets.items():
                self.assertNotIn(value, logs, label)
        self.assertEqual(self.list_data()["total"], 0)

    def test_refusals_and_logs_keep_no_paths(self):
        secrets = _secrets()
        with _captured_logs() as captured:
            self.assert_refused(self.start(self.fixtures["leak"], confirmed_scope=f"图纸 {secrets['path']}"),
                                422, "project_action_refused", "尚未通过验证")
        self.assertNotIn("Exception in ASGI application", "\n".join(captured))
        captured_text = "\n".join(captured)
        for label, value in secrets.items():
            self.assertNotIn(value, captured_text, label)


class PersistenceTest(ProjectCase):
    @classmethod
    def seed(cls) -> None:
        super().seed()
        cls._validated("keep")

    def test_projects_actuals_and_idempotency_survive_a_restart(self):
        fixture = self.fixtures["keep"]
        body = self.start_body(fixture, key="persist-start")
        status, first = self.post_action(fixture["project_id"], body)
        self.assertEqual(status, 200, first)
        project = first["data"]["project"]
        status, outcome = self.act(fixture, "record_delivery", deliverables="首批 120 件", actual_delivery_date=_today(),
                                   acceptance_result="accepted", acceptance_evidence_ref="pod://keep")
        self.assertEqual(status, 200, outcome)
        project = outcome["data"]["project"]
        status, outcome = self.post_action(project["id"], self.actuals_body(fixture, project, key="persist-actuals"))
        self.assertEqual(status, 200, outcome)
        before, counts = outcome["data"]["project"], _counts(self.wb.db_path, fixture)
        self.srv.stop()
        type(self).srv = AdminServer(self.tmp, self.admin_config)  # 同一配置、同一隔离库，重新启动
        self.srv.token = self.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        self.assertEqual(self.project(fixture["project_id"]), before)
        self.assertEqual([i["id"] for i in self.list_data()["items"]], [fixture["project_id"]])
        status, replay = self.post_action(fixture["project_id"], body)
        self.assertEqual((status, replay["data"]["action"]["replayed"], replay["data"]["action"]["action_id"]),
                         (200, True, first["data"]["action"]["action_id"]))
        status, outcome = self.act(fixture, "enter_maintenance", maintenance_owner="赵维护")
        self.assertEqual((status, outcome["data"]["project"]["stage"]), (200, "maintenance"))  # 新实例照常可写
        self.assertEqual(_counts(self.wb.db_path, fixture), {**counts, "events": counts["events"] + 1, "actions": counts["actions"] + 1})


if __name__ == "__main__":
    unittest.main()
