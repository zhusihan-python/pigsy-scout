"""W4.1（商机验证闭环）与 W4.2（首页五项指标、下钻、批次复盘与 A6 样例）独立测试套件。

严格使用临时 SQLite 与只读 W1 数据层，绝不修改 data/ops-*、fixtures/ 或其他 worker 模块。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import contextlib
import hashlib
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

from pigsy_scout import webassess, webfollow, webfollow_ui, webstore, workbench
from pigsy_scout.webfollow import FollowError, FollowStore

ROOT = Path(__file__).resolve().parent.parent


def _http(url: str, *, method: str = "GET", data: dict | None = None, headers: dict | None = None):
    body = urlencode(data).encode("utf-8") if data is not None else None
    req = Request(url, data=body, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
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


class W4ValidationAndMetricsTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._dir.name)
        self.db_path = self.tmp / "workbench.sqlite"
        self.wb = workbench.WorkbenchStore(self.db_path, ROOT, extra_roots=(self.tmp,))
        self.w1_demo = webstore.Store(ROOT / "fixtures" / "web-demo", "replay")
        self.assess = webassess.AssessmentStore(self.db_path)
        self.resolver = webassess.WorkbenchResolver(self.wb)
        self.fs = FollowStore(
            self.db_path,
            project_dir=ROOT,
            workbench=self.wb,
            assessment_store=self.assess,
            w1_store=self.w1_demo,
            demo_roots=(self.tmp,),
        )

    def tearDown(self):
        self._dir.cleanup()

    def _fix_clock(self) -> None:
        """把造数时钟固定在 as_of 之前。

        运行记录的 finished_at / created_at 取自 workbench.utc_now 与 webfollow.utc_now；下列用例把 as_of
        写死为 2026-12-02T00:00:00Z，不固定时钟的话，UTC 过了该时刻后新造的运行会落在 as_of 之后而读不到
        （与产品时间过滤无关的测试日期漂移）。只改时钟，as_of 与各断言保持原样。
        """

        ts = "2026-12-01T10:00:00Z"
        for mod in (workbench, webfollow):
            patcher = mock.patch.object(mod, "utc_now", lambda: ts)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _create_and_run_procurement(
        self,
        name: str = "采购回放 Scout",
        *,
        observed_at: str = "2026-12-01T08:00:00Z",
        evaluated_at: str = "2026-12-01T09:00:00Z",
    ) -> tuple[dict, dict]:
        cfg = workbench.default_scout_config("procurement", "find-tender-replay")
        cfg["screening"]["evaluated_at"] = evaluated_at
        scout = self.wb.create_scout(name=name, path_type="procurement", config=cfg)
        run = self.wb.start_run(
            scout["scout_id"],
            observed_at=observed_at,
            evaluated_at=evaluated_at,
            sync=True,
        )
        self.assertEqual(run["status"], "succeeded", msg=run.get("error_message"))
        return scout, run

    def _ensure_w3_coarse_pass(self, run: dict, item: dict, *, store=None) -> dict:
        """为同一 run/item 生成实际 W3 评估：先存基准，再按需用合法试算补齐数量/供给适配/工时使粗排通过。"""

        store = store or self.assess
        resolver = webassess.WorkbenchResolver(self.wb)
        resolved = resolver.resolve(run["run_id"], item["item_key"])
        base = store.save_assessment(
            candidate=resolved.candidate,
            context=resolved.context,
            scenario_kind="baseline",
            scenario_name="基准估算",
            evidence_rows=resolved.evidence_rows,
        )
        if base["result"]["coarse_pass"]:
            return base
        sim_inputs = json.loads((ROOT / "fixtures/m2/simulated-procurement-base.json").read_text(encoding="utf-8"))
        sim_cand = sim_inputs["candidates"][0]
        what_if = store.clone_and_assess(
            base["assessment_id"],
            edits={
                "buyer_quantity": sim_cand["demand"]["buyer_quantity"],
                "supply_fit_category": "adequate",
                "verify_estimated_hours": 6,
                **{k: v for k, v in sim_cand["procurement"].items() if isinstance(v, (int, float))},
            },
            edit_source="test://w3-what-if-for-coarse-pass",
            scenario_name="补齐数量/适配/工时（粗排通过）",
        )
        self.assertTrue(what_if["result"]["coarse_pass"], msg=what_if["conclusion_label"])
        return what_if

    def _create_and_run_creator(
        self,
        name: str = "博主定制 Scout",
        *,
        observed_at: str = "2026-12-01T08:00:00Z",
    ) -> tuple[dict, dict]:
        cfg = workbench.default_scout_config("creator", "creator-operator-file")
        scout = self.wb.create_scout(name=name, path_type="creator", config=cfg)
        run = self.wb.start_run(
            scout["scout_id"],
            observed_at=observed_at,
            evaluated_at="2026-12-01T00:00:00Z",
            sync=True,
        )
        self.assertEqual(run["status"], "succeeded", msg=run.get("error_message"))
        return scout, run

    # ---------------------------------------------------------------- W4.1 商机验证闭环

    def test_w4_1_procurement_inquiry_lifecycle_and_uniqueness(self):
        _, run = self._create_and_run_procurement()
        passed = [it for it in run["items"] if it["final_outcome"] == "pass"]
        rejected = [it for it in run["items"] if it["final_outcome"] != "pass"]
        self.assertTrue(passed)
        self.assertTrue(rejected)

        # 缺实际 W3 评估：拒绝打开，并明确引导先做真实估算（不再用默认粗排分代开）
        with self.assertRaisesRegex(FollowError, "尚无实际 W3 收益评估"):
            self.fs.open_validation_from_run(
                run["run_id"],
                passed[0]["item_key"],
                owner="ops-a",
                question="缺估算",
                opened_at="2026-12-01T10:00:00Z",
                due_at="2026-12-15T10:00:00Z",
            )
        # 硬规则通过但 W3 基准粗排未过（数量/适配/工时缺失）：同样不能开
        resolved = self.resolver.resolve(run["run_id"], passed[0]["item_key"])
        base_only = self.assess.save_assessment(
            candidate=resolved.candidate, context=resolved.context,
            scenario_kind="baseline", scenario_name="基准", evidence_rows=resolved.evidence_rows,
        )
        self.assertFalse(base_only["result"]["coarse_pass"])
        with self.assertRaisesRegex(FollowError, "未过粗排"):
            self.fs.open_validation_from_run(
                run["run_id"],
                passed[0]["item_key"],
                owner="ops-a",
                question="粗排未过",
                opened_at="2026-12-01T10:00:00Z",
                due_at="2026-12-15T10:00:00Z",
            )

        # 未通过初筛门禁的条目：即使有 W3 评估也不可开商业验证任务
        self._ensure_w3_coarse_pass(run, rejected[0])
        with self.assertRaisesRegex(FollowError, "未通过筛选门禁"):
            self.fs.open_validation_from_run(
                run["run_id"],
                rejected[0]["item_key"],
                owner="ops-a",
                question="测试门禁",
                opened_at="2026-12-01T10:00:00Z",
                due_at="2026-12-15T10:00:00Z",
            )

        target = passed[0]
        w3 = self._ensure_w3_coarse_pass(run, target)
        task, created = self.fs.open_validation_from_run(
            run["run_id"],
            target["item_key"],
            owner="ops-a",
            question="核实规格与交付条件",
            opened_at="2026-12-01T10:00:00Z",
            due_at="2026-12-15T10:00:00Z",
            quote_deadline_hours=72,
        )
        self.assertTrue(created)
        self.assertEqual(task["kind"], "inquiry")
        self.assertEqual(task["data_class"], "simulated")
        self.assertEqual(task["model_id"], w3["model_id"])  # 依据的是同 run/item 的实际 W3 评估

        # 幂等去重：重复打开同一商机同分支返回同一未关闭任务
        task_dup, created_dup = self.fs.open_validation_from_run(
            run["run_id"],
            target["item_key"],
            owner="ops-b",
            question="重复触发",
            opened_at="2026-12-01T11:00:00Z",
            due_at="2026-12-15T10:00:00Z",
        )
        self.assertFalse(created_dup)
        self.assertEqual(task_dup["task_id"], task["task_id"])

        buyer = target["buyer"]
        tid = task["task_id"]

        # 1. 陌生组织冒认买家确认 → 拒绝
        with self.assertRaisesRegex(FollowError, "身份.*不符"):
            self.fs.record_validation_event(
                tid,
                {
                    "event_id": "bad-org",
                    "type": "buyer_confirmation",
                    "at": "2026-12-02T09:00:00Z",
                    "by": "stranger",
                    "role": "buyer",
                    "evidence_ref": "mail://bad",
                    "organization": "Unrelated Corp",
                    "spec": "Spec-A",
                    "quantity": 100,
                },
            )

        # 2. 运营数据混入模拟任务 → 拒绝
        with self.assertRaisesRegex(FollowError, "不得混用"):
            self.fs.record_validation_event(
                tid,
                {
                    "event_id": "bad-dc",
                    "data_class": "operational",
                    "type": "buyer_confirmation",
                    "at": "2026-12-02T09:00:00Z",
                    "by": "buyer-1",
                    "role": "buyer",
                    "evidence_ref": "mail://dc",
                    "organization": buyer,
                    "spec": "Spec-A",
                    "quantity": 100,
                },
            )

        # 3. 仅有供应商报价（无确认）仍处于 unconfirmed
        self.fs.record_validation_event(
            tid,
            {
                "event_id": "q-early",
                "type": "quote",
                "at": "2026-12-01T12:00:00Z",
                "by": "sup-1",
                "role": "supplier",
                "evidence_ref": "quote://early",
                "supplier": "Factory A",
                "spec": "Spec-A",
                "quantity": 100,
                "unit_price": 10.0,
                "currency": "USD",
                "delivery_terms": "DDP UK",
            },
            recorded_at="2026-12-01T12:05:00Z",
        )
        self.assertEqual(self.fs.get_task_detail(tid)["derived"]["state"], "unconfirmed")

        # 4. 买家正式确认 → 冻结 72h 报价时限，早于确认的报价标无效 → confirmed_no_valid_quote
        confirm_ev = {
            "event_id": "c-1",
            "type": "buyer_confirmation",
            "at": "2026-12-02T09:00:00Z",
            "by": "lead-1",
            "role": "procurement_lead",
            "evidence_ref": "rfq://001",
            "organization": buyer,
            "spec": "Spec-A",
            "quantity": 100,
        }
        res_c = self.fs.record_validation_event(tid, confirm_ev, recorded_at="2026-12-02T09:10:00Z")
        self.assertEqual(res_c["action"], "recorded")
        # 相同 event_id 同内容重试 → duplicate
        res_c_dup = self.fs.record_validation_event(tid, confirm_ev, recorded_at="2026-12-02T09:11:00Z")
        self.assertEqual(res_c_dup["action"], "duplicate")
        d1 = self.fs.get_task_detail(tid)["derived"]
        self.assertEqual(d1["state"], "confirmed_no_valid_quote")
        self.assertEqual(d1["quote_deadline_at"], "2026-12-05T09:00:00Z")

        # 5. 有效报价 → quoted_only（可与未确认、已推进明确区分）
        self.fs.record_validation_event(
            tid,
            {
                "event_id": "q-valid-1",
                "type": "quote",
                "at": "2026-12-03T10:00:00Z",
                "by": "sup-1",
                "role": "supplier",
                "evidence_ref": "quote://valid-1",
                "supplier": "Factory A",
                "spec": "Spec-A",
                "quantity": 100,
                "unit_price": 9.8,
                "currency": "USD",
                "delivery_terms": "DDP UK",
                "moq": 100,
            },
            recorded_at="2026-12-03T10:05:00Z",
        )
        self.assertEqual(self.fs.get_task_detail(tid)["derived"]["state"], "quoted_only")

        # 6. 针对同一有效报价的买家推进 → advanced，任务关闭
        self.fs.record_validation_event(
            tid,
            {
                "event_id": "adv-1",
                "type": "advance",
                "at": "2026-12-04T15:00:00Z",
                "by": "lead-1",
                "role": "buyer",
                "evidence_ref": "mail://sample-req",
                "organization": buyer,
                "quote_event_id": "q-valid-1",
                "action": "sample",
            },
            recorded_at="2026-12-04T15:05:00Z",
        )
        d2 = self.fs.get_task_detail(tid)["derived"]
        self.assertEqual(d2["state"], "advanced")
        self.assertTrue(d2["advancement_on_time"])

    def test_w4_1_creator_demo_branch_integrity_and_fan_reply_boundary(self):
        _, run = self._create_and_run_creator()
        with self.assertRaisesRegex(FollowError, "尚无实际 W3 收益评估"):
            self.fs.open_validation_from_run(
                run["run_id"], "sim-creator-a", owner="ops-b", question="缺估算",
                opened_at="2026-12-01T10:00:00Z", due_at="2026-12-15T10:00:00Z",
            )
        item_a = next(it for it in run["items"] if it["item_key"] == "sim-creator-a")
        self._ensure_w3_coarse_pass(run, item_a)
        # sim-creator-a 仅有粉丝求购信号，处于 demo 阶段
        with self.assertRaisesRegex(FollowError, "须先完成 Demo"):
            self.fs.open_validation_from_run(
                run["run_id"],
                "sim-creator-a",
                owner="ops-b",
                question="尝试跳过 Demo 直接询价",
                opened_at="2026-12-01T10:00:00Z",
                due_at="2026-12-15T10:00:00Z",
                kind="inquiry",
            )

        task, created = self.fs.open_validation_from_run(
            run["run_id"],
            "sim-creator-a",
            owner="ops-b",
            question="展示定制方案并核实博主意向",
            opened_at="2026-12-01T10:00:00Z",
            due_at="2026-12-15T10:00:00Z",
        )
        self.assertTrue(created)
        self.assertEqual(task["kind"], "demo")

        # 保存受控 Demo 文件并记录 demo 事件
        demo_path = self.fs.save_demo_artifact("creator-demo.md", "# 博主联名定制方案\n首批 500 件\n".encode("utf-8"), task_id=task["task_id"])
        self.fs.record_validation_event(
            task["task_id"],
            {
                "event_id": "demo-1",
                "type": "demo",
                "at": "2026-12-02T10:00:00Z",
                "by": "ops-b",
                "role": "operator",
                "evidence_ref": "demo://creator-a/v1",
                "file": demo_path,
                "title": "博主联名定制方案 v1",
            },
            recorded_at="2026-12-02T10:05:00Z",
        )
        # 粉丝兴趣记为 reply，不能算确认
        self.fs.record_validation_event(
            task["task_id"],
            {
                "event_id": "fan-1",
                "type": "reply",
                "at": "2026-12-03T10:00:00Z",
                "by": "fan-001",
                "role": "audience",
                "evidence_ref": "comment://1",
                "note": "想要同款！",
            },
            recorded_at="2026-12-03T10:05:00Z",
        )
        detail = self.fs.get_task_detail(task["task_id"])
        self.assertEqual(detail["derived"]["state"], "unconfirmed")
        self.assertEqual(len(detail["demos"]), 1)
        self.assertTrue(detail["demos"][0]["openable"])
        self.assertIn("首批 500 件", detail["demos"][0]["content"])

        # 越界文件路径被拒绝
        with self.assertRaisesRegex(FollowError, "越出允许目录范围"):
            self.fs.record_validation_event(
                task["task_id"],
                {
                    "event_id": "demo-escape",
                    "type": "demo",
                    "at": "2026-12-02T12:00:00Z",
                    "by": "ops-b",
                    "role": "operator",
                    "evidence_ref": "demo://escape",
                    "file": "/etc/hosts",
                    "title": "越界测试",
                },
            )

        # 篡改 Demo 文件内容后可检出 SHA-256 不一致
        Path(demo_path).write_text("tampered content", encoding="utf-8")
        dm_after = self.fs.get_demo_content(task["task_id"], "demo-1")
        self.assertFalse(dm_after["openable"])
        self.assertIn("sha256", dm_after["problem"])

    # ---------------------------------------------------------------- W4.2 首页五项指标、去重、隔离与批次复盘

    def test_w4_2_overview_dedup_isolation_and_late_advance_contrast(self):
        # 1. 创建两个演示采购 Scout（命中同一回放公告集），加上一个草稿 Scout（多版本）与一个失败运行 Scout
        s1, r1 = self._create_and_run_procurement("采购 Scout-A", observed_at="2026-12-01T08:00:00Z")
        s2, r2 = self._create_and_run_procurement("采购 Scout-B", observed_at="2026-12-01T09:00:00Z")
        # 运行的 finished_at 取真实时钟，而本用例的快照时点固定为 2026-12-07T00:00Z：真实时间越过它之后，
        # 成功运行会落到窗口外（活跃数变 0）。把完成时刻写成各自的模拟观察时刻（窗口内、真实 UTC 格式），
        # 统计仍走 finished_at 主路径。
        with contextlib.closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("UPDATE runs SET finished_at = observed_at WHERE run_id IN (?, ?)", (r1["run_id"], r2["run_id"]))
        self.assertEqual(
            [self.wb.get_run(r["run_id"]).get("finished_at") for r in (r1, r2)],
            ["2026-12-01T08:00:00Z", "2026-12-01T09:00:00Z"],
        )

        # 给 Scout-A 新增 v2 版本：Scout 总数仍计 1 次
        cfg_a2 = workbench.default_scout_config("procurement", "find-tender-replay")
        cfg_a2["screening"]["title_keywords"] = "road"
        self.wb.save_scout_version(s1["scout_id"], name=s1["name"], config=cfg_a2, change_note="加关键词")

        # 草稿 Scout（从未运行）→ 计入 total_scouts，不计入 active_scouts
        draft_cfg = workbench.default_scout_config("procurement", "find-tender-replay")
        self.wb.create_scout(name="草稿采购 Scout", path_type="procurement", config=draft_cfg)

        # 阻断 / 失败运行 Scout → 不计入 active_scouts
        bad_src = self.wb.create_source(
            name="受限回放来源",
            connector="find_tender",
            access_mode="replay_file",
            description="用于验证阻断运行不计活跃",
            data_scope="test",
            auth_subject="none",
            allowed_purposes=["procurement_scouting"],
            usage_policy="forbidden",
            auth_note="禁止采集",
            rate_limit_per_hour=10,
            endpoint_or_path="fixtures/fts-2026-11-30.json",
        )
        bad_cfg = workbench.default_scout_config("procurement", bad_src["source_id"])
        s_bad = self.wb.create_scout(name="阻断 Scout", path_type="procurement", config=bad_cfg)
        r_bad = self.wb.start_run(s_bad["scout_id"], sync=True)
        self.assertEqual(r_bad["status"], "blocked")

        # 2. 同时创建一个真实 API 草稿 Scout（operational），验证演示与运营严格隔离
        op_cfg = workbench.default_scout_config("procurement", "find-tender-api")
        self.wb.create_scout(name="运营实时 Scout", path_type="procurement", config=op_cfg)

        # 选出 r1 中通过初筛的第一条商机，走完「确认 → 按时有效报价 → 超期推进」
        passed = [it for it in r1["items"] if it["final_outcome"] == "pass"]
        target = passed[0]
        self._ensure_w3_coarse_pass(r1, target)
        task, _ = self.fs.open_validation_from_run(
            r1["run_id"],
            target["item_key"],
            owner="ops-a",
            question="验证超期推进在首页与批次的差异",
            opened_at="2026-12-01T10:00:00Z",
            due_at="2026-12-20T10:00:00Z",
            quote_deadline_hours=72,
        )
        tid = task["task_id"]
        # 确认时刻 12-02 00:00 → 72h 报价截止 12-05 00:00
        self.fs.record_validation_event(
            tid,
            {
                "event_id": "late-c1",
                "type": "buyer_confirmation",
                "at": "2026-12-02T00:00:00Z",
                "by": "buyer",
                "role": "buyer",
                "evidence_ref": "rfq://late",
                "organization": target["buyer"],
                "spec": "Spec-L",
                "quantity": 50,
            },
            recorded_at="2026-12-02T00:01:00Z",
        )
        self.fs.record_validation_event(
            tid,
            {
                "event_id": "late-q1",
                "type": "quote",
                "at": "2026-12-03T00:00:00Z",
                "by": "sup",
                "role": "supplier",
                "evidence_ref": "quote://late",
                "supplier": "Supplier L",
                "spec": "Spec-L",
                "quantity": 50,
                "unit_price": 12.0,
                "currency": "USD",
                "delivery_terms": "DDP UK",
            },
            recorded_at="2026-12-03T00:01:00Z",
        )
        # 买家超期推进（12-06，晚于 12-05 报价时限，但观察期 336h 尚未满！）
        self.fs.record_validation_event(
            tid,
            {
                "event_id": "late-adv1",
                "type": "advance",
                "at": "2026-12-06T12:00:00Z",
                "by": "buyer",
                "role": "buyer",
                "evidence_ref": "mail://late-adv",
                "organization": target["buyer"],
                "quote_event_id": "late-q1",
                "action": "trial_order",
            },
            recorded_at="2026-12-06T12:05:00Z",
        )

        # 3. 检查演示模式首页（as_of = 2026-12-07T00:00:00Z，观察期 336h 未满！）
        ov_sim = self.fs.overview_metrics(data_class="simulated", as_of="2026-12-07T00:00:00Z", window_days=30)
        self.assertEqual(ov_sim["stats"]["total_scouts"], 4)  # Scout-A(2版计1) + Scout-B + 草稿 + 阻断
        self.assertEqual(ov_sim["stats"]["active_scouts"], 2)  # 仅 Scout-A & Scout-B 成功运行
        self.assertEqual(ov_sim["stats"]["discovered"], len(r1["items"]))  # 跨 Scout 去重！不翻倍
        self.assertEqual(ov_sim["cross_scout_dedup_count"], len(r1["items"]))
        # 观察期未满但首页有效与通过验证不依赖成熟期，且含超期推进并标注
        self.assertEqual(ov_sim["stats"]["effective"], 1)
        self.assertEqual(ov_sim["stats"]["validated"], 1)
        self.assertEqual(ov_sim["late_advance_count"], 1)
        self.assertTrue(ov_sim["drilldown"]["validated"][0]["late_advance"])
        for k in webfollow.METRIC_KEYS:
            self.assertEqual(len(ov_sim["drilldown"][k]), ov_sim["stats"][k])

        # 4. 检查运营模式首页：演示数据完全零污染
        ov_op = self.fs.overview_metrics(data_class="operational", as_of="2026-12-07T00:00:00Z", window_days=30)
        self.assertEqual(ov_op["stats"]["total_scouts"], 1)  # 仅运营实时 Scout
        self.assertEqual(ov_op["stats"]["active_scouts"], 0)
        self.assertEqual(ov_op["stats"]["discovered"], 0)
        self.assertEqual(ov_op["stats"]["effective"], 0)
        self.assertEqual(ov_op["stats"]["validated"], 0)

        # 5. 检查工作台批次复盘（沿用成熟期与 72h 报价时限）：
        # (a) 截止 12-07：观察期 336h 未满 → 确认率 0/0；报价时限已满（12-05）→ 限时有效报价率 0/1，超期推进单列 1！
        br_early = self.fs.batch_review_workbench(
            data_class="simulated",
            observation_hours=336,
            quote_hours=72,
            cutoff="2026-12-07T00:00:00Z",
            pooled_from="2026-12-01T00:00:00Z",
            pooled_to="2026-12-01T23:59:59Z",
        )["report"]
        self.assertEqual(br_early["confirmation"]["denominator"], 0)
        self.assertIsNone(br_early["confirmation"]["rate"])
        self.assertEqual(br_early["quote"]["numerator"], 0)
        self.assertEqual(br_early["quote"]["denominator"], 1)
        self.assertEqual(br_early["quote"]["buckets"]["late_advance"], 1)

        # (b) 截止 12-20（观察期 336h 已满）：确认率 1/10，限时有效报价率仍 0/1，超期推进单列 1
        br_matured = self.fs.batch_review_workbench(
            data_class="simulated",
            observation_hours=336,
            quote_hours=72,
            cutoff="2026-12-20T00:00:00Z",
            pooled_from="2026-12-01T00:00:00Z",
            pooled_to="2026-12-01T23:59:59Z",
        )["report"]
        self.assertEqual(br_matured["confirmation"]["numerator"], 1)
        self.assertEqual(br_matured["confirmation"]["denominator"], len(r1["items"]))
        self.assertEqual(br_matured["quote"]["numerator"], 0)
        self.assertEqual(br_matured["quote"]["denominator"], 1)
        self.assertEqual(br_matured["quote"]["buckets"]["late_advance"], 1)

    def test_w4_2_a6_synthetic_and_frozen_snapshots(self):
        a6 = self.fs.batch_review_a6_synthetic()
        br = a6["batch_report"]
        zr = a6["zero_denominator_report"]
        ov = a6["overview_comparison"]

        self.assertEqual(br["confirmation"]["numerator"], 5)
        self.assertEqual(br["confirmation"]["denominator"], 100)
        self.assertEqual(br["contacted_confirmation"]["numerator"], 5)
        self.assertEqual(br["contacted_confirmation"]["denominator"], 10)
        self.assertEqual(br["quote"]["numerator"], 2)
        self.assertEqual(br["quote"]["denominator"], 5)
        self.assertEqual(
            br["quote"]["buckets"],
            {"success": 2, "only_quote": 1, "late_advance": 1, "no_quote": 1},
        )
        # 零分母未到期
        self.assertEqual(zr["confirmation"], {"numerator": 0, "denominator": 0, "rate": None})
        self.assertEqual(zr["quote"]["numerator"], 0)
        self.assertEqual(zr["quote"]["denominator"], 0)
        self.assertIsNone(zr["quote"]["rate"])
        # 首页累计对比：超期推进计入首页通过验证（3 条），与批次限时 2/5 形成明确对照
        self.assertEqual(ov["stats"]["discovered"], 100)
        self.assertEqual(ov["stats"]["effective"], 5)
        self.assertEqual(ov["stats"]["validated"], 3)
        self.assertEqual(ov["late_advance_count"], 1)
        self.assertEqual(ov["cross_scout_dedup_count"], 1)

        # W1 随代码演示批次只读复算
        demo_frozen = self.fs.batch_review_frozen("web-demo")
        self.assertIsNone(demo_frozen["snapshot_difference"])
        self.assertEqual(demo_frozen["report"]["confirmation"]["denominator"], 0)
        self.assertEqual(demo_frozen["report"]["quote"]["denominator"], 0)

        # 如本机存在 data/ops-001 与 ops-002，验证只读复算 3 条与 20 条均为 0/0 且不改文件
        data_root = ROOT / "data"
        if (data_root / "ops-001" / "snapshot-ops-001-final.json").is_file() and (
            data_root / "ops-002" / "snapshot-ops-002-print-cohort-v2.json"
        ).is_file():
            w1_op = webstore.Store(data_root, "operational")
            fs_op = FollowStore(self.db_path, project_dir=ROOT, workbench=self.wb, w1_store=w1_op)
            b1 = fs_op.batch_review_frozen("ops-001")
            b2 = fs_op.batch_review_frozen("ops-002")
            self.assertEqual(b1["report"]["counts"]["leads"], 3)
            self.assertEqual(b1["report"]["confirmation"], {"numerator": 0, "denominator": 0, "rate": None})
            self.assertIsNone(b1["snapshot_difference"])
            self.assertEqual(b2["report"]["counts"]["leads"], 20)
            self.assertEqual(b2["report"]["confirmation"], {"numerator": 0, "denominator": 0, "rate": None})
            self.assertIsNone(b2["snapshot_difference"])

    # ---------------------------------------------------------------- HTTP / UI 端到端闭环

    def test_w4_http_ui_full_flow_and_concurrency(self):
        # as_of 写死为 2026-12-10T00:00:00Z；不固定时钟的话 UTC 过该时刻后两次运行的记录会落在 as_of 之后，
        # 首页窗口读不到它们（下钻与并发读取仍走原路径）
        self._fix_clock()
        _, run = self._create_and_run_procurement("HTTP 采购 Scout")
        passed_item = next(it for it in run["items"] if it["final_outcome"] == "pass")
        _, cr_run = self._create_and_run_creator("HTTP 博主 Scout")

        server = webfollow_ui.open_follow_server(0, self.fs, default_mode="simulated")
        port = server.server_address[1]
        base = f"http://127.0.0.1:{port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # 1. Host 校验拒绝非回环域名；静态资源 200；PUT 返回 405
            st, _, _ = _http(f"{base}/overview", headers={"Host": "evil.example"})
            self.assertEqual(st, 403)
            st, _, _ = _http(f"{base}/static/app.css")
            self.assertEqual(st, 200)
            st, _, _ = _http(f"{base}/overview", method="PUT")
            self.assertEqual(st, 405)

            # 2. 缺 W3 评估：页面给引导、POST 不开任务；补齐 W3 后才可打开 → 确认 → 有效报价 → 买家推进
            item_enc = webfollow_ui._enc(passed_item["item_key"])
            st, _, html = _http(f"{base}/runs/{run['run_id']}/items/{item_enc}/follow")
            self.assertEqual(st, 200)
            self.assertIn("不代替运营执行对外联系", html)
            self.assertIn("先完成真实估算，再打开验证任务", html)
            self.assertIn("/assess", html)
            self.assertNotIn("validation/open", html)

            open_form = {
                "kind": "inquiry",
                "owner": "ops-http",
                "due_at": "2026-12-25T12:00:00Z",
                "opened_at": "2026-12-01T10:00:00Z",
                "quote_deadline_hours": "72",
                "question": "HTTP 端到端询价验证",
            }
            st, hdrs, _ = _http_no_redirect(
                f"{base}/runs/{run['run_id']}/items/{item_enc}/validation/open", method="POST", data=open_form
            )
            self.assertEqual(st, 303)
            self.assertIn("err=", hdrs["Location"])
            self.assertNotIn("/validation/tasks/", hdrs["Location"])
            self.assertEqual(self.fs.list_tasks(status="all"), [])

            self._ensure_w3_coarse_pass(run, passed_item)
            item_a = next(it for it in cr_run["items"] if it["item_key"] == "sim-creator-a")
            self._ensure_w3_coarse_pass(cr_run, item_a)
            st, _, html = _http(f"{base}/runs/{run['run_id']}/items/{item_enc}/follow")
            self.assertIn("validation/open", html)
            self.assertIn("粗排", html)

            st, hdrs, _ = _http_no_redirect(
                f"{base}/runs/{run['run_id']}/items/{item_enc}/validation/open",
                method="POST",
                data=open_form,
            )
            self.assertEqual(st, 303)
            loc = hdrs["Location"]
            self.assertIn("/validation/tasks/", loc)
            task_id = int(loc.split("/validation/tasks/")[1].split("?")[0])

            # 确认
            st, _, _ = _http_no_redirect(
                f"{base}/validation/tasks/{task_id}/events",
                method="POST",
                data={
                    "type": "buyer_confirmation",
                    "event_id": "http-c1",
                    "at": "2026-12-02T08:00:00Z",
                    "recorded_at": "2026-12-02T08:01:00Z",
                    "by": "buyer-http",
                    "role": "buyer",
                    "organization": passed_item["buyer"],
                    "spec": "HTTP-Spec",
                    "quantity": "150",
                    "evidence_ref": "rfq://http-1",
                },
            )
            self.assertEqual(st, 303)
            # 有效报价
            st, _, _ = _http_no_redirect(
                f"{base}/validation/tasks/{task_id}/events",
                method="POST",
                data={
                    "type": "quote",
                    "event_id": "http-q1",
                    "at": "2026-12-03T08:00:00Z",
                    "recorded_at": "2026-12-03T08:01:00Z",
                    "by": "supplier-http",
                    "role": "supplier",
                    "supplier": "HTTP Factory",
                    "spec": "HTTP-Spec",
                    "quantity": "150",
                    "unit_price": "14.5",
                    "currency": "USD",
                    "delivery_terms": "DDP UK",
                    "evidence_ref": "quote://http-1",
                },
            )
            self.assertEqual(st, 303)
            # 推进
            st, _, _ = _http_no_redirect(
                f"{base}/validation/tasks/{task_id}/events",
                method="POST",
                data={
                    "type": "advance",
                    "event_id": "http-adv1",
                    "at": "2026-12-04T08:00:00Z",
                    "recorded_at": "2026-12-04T08:01:00Z",
                    "by": "buyer-http",
                    "role": "buyer",
                    "organization": passed_item["buyer"],
                    "quote_event_id": "http-q1",
                    "action": "sample",
                    "evidence_ref": "mail://http-adv-1",
                },
            )
            self.assertEqual(st, 303)

            # 3. 博主 Demo 分支：在线保存 Demo 内容并回看 SHA-256 校验页
            st, hdrs, _ = _http_no_redirect(
                f"{base}/runs/{cr_run['run_id']}/items/sim-creator-a/validation/open",
                method="POST",
                data={
                    "kind": "demo",
                    "owner": "ops-demo",
                    "due_at": "2026-12-25T12:00:00Z",
                    "opened_at": "2026-12-01T10:00:00Z",
                    "question": "展示博主定制 Demo",
                },
            )
            self.assertEqual(st, 303)
            demo_tid = int(hdrs["Location"].split("/validation/tasks/")[1].split("?")[0])
            st, _, _ = _http_no_redirect(
                f"{base}/validation/tasks/{demo_tid}/events",
                method="POST",
                data={
                    "type": "demo",
                    "event_id": "http-demo-1",
                    "at": "2026-12-02T10:00:00Z",
                    "recorded_at": "2026-12-02T10:01:00Z",
                    "by": "ops-demo",
                    "role": "operator",
                    "title": "博主陶瓷杯方案",
                    "demo_filename": "mug-brief.md",
                    "demo_content": "# 定制陶瓷杯 Demo\n首批 500 只\n",
                    "evidence_ref": "demo://http-mug",
                },
            )
            self.assertEqual(st, 303)
            st, _, demo_html = _http(f"{base}/validation/tasks/{demo_tid}/demo/http-demo-1")
            self.assertEqual(st, 200)
            self.assertIn("SHA-256 核对通过", demo_html)
            self.assertIn("首批 500 只", demo_html)

            # 4. 首页与下钻 + A6 合成复算页
            st, _, ov_html = _http(f"{base}/overview?mode=simulated&window_days=30&as_of=2026-12-10T00:00:00Z")
            self.assertEqual(st, 200)
            self.assertIn("通过验证", ov_html)
            st, _, dd_html = _http(f"{base}/overview/drilldown/validated?mode=simulated&window_days=30&as_of=2026-12-10T00:00:00Z")
            self.assertEqual(st, 200)
            self.assertIn("http-q1", dd_html)
            self.assertIn("http-adv1", dd_html)

            st, _, a6_html = _http(f"{base}/review/a6")
            self.assertEqual(st, 200)
            self.assertIn("5/100（5.0%）", a6_html)
            self.assertIn("5/10（50.0%）", a6_html)
            self.assertIn("2/5（40.0%）", a6_html)
            self.assertIn("超期推进单列 1 条", a6_html)
            self.assertIn("0/0（暂无数据）", a6_html)

            # 5. 工作台批次复算表单 POST
            st, _, rw_html = _http(
                f"{base}/review/workbench",
                method="POST",
                data={
                    "data_class": "simulated",
                    "path_type": "procurement",
                    "observation_hours": "336",
                    "quote_hours": "72",
                    "pooled_from": "2026-12-01T00:00:00Z",
                    "pooled_to": "2026-12-01T23:59:59Z",
                    "cutoff": "2026-12-20T00:00:00Z",
                },
            )
            self.assertEqual(st, 200)
            self.assertIn("工作台批次复算结果", rw_html)

            # 6. 并发读取验证（10 线程并发请求无 SQLite 锁报错）
            urls = [
                f"{base}/overview?mode=simulated&as_of=2026-12-10T00:00:00Z",
                f"{base}/review/a6",
                f"{base}/review/frozen/web-demo",
                f"{base}/validation/tasks/{task_id}",
                f"{base}/validation/tasks/{demo_tid}",
            ] * 2
            with ThreadPoolExecutor(max_workers=8) as pool:
                statuses = [pool.submit(lambda u: _http(u)[0], u) for u in urls]
                self.assertEqual([f.result() for f in statuses], [200] * len(urls))
        finally:
            server.shutdown()
            server.server_close()

    def test_w4_1_reject_expire_withdraw_and_30d_window_boundary(self):
        # 在 2026-12-01 入池运行一次；截至 2027-01-15（45 天后），近 30 天不包含它，近 60 天包含它
        _, old_run = self._create_and_run_procurement(
            "历史窗口 Scout",
            observed_at="2026-12-01T08:00:00Z",
            evaluated_at="2026-12-01T09:00:00Z",
        )
        passed = [it for it in old_run["items"] if it["final_outcome"] == "pass"]
        self.assertGreaterEqual(len(passed), 3)

        ov_30 = self.fs.overview_metrics(data_class="simulated", as_of="2027-01-15T00:00:00Z", window_days=30)
        ov_60 = self.fs.overview_metrics(data_class="simulated", as_of="2027-01-15T00:00:00Z", window_days=60)
        self.assertEqual(ov_30["stats"]["discovered"], 0)
        self.assertEqual(ov_60["stats"]["discovered"], len(old_run["items"]))

        for it in passed[:3]:
            self._ensure_w3_coarse_pass(old_run, it)
        # 任务 1：买家拒绝（reject）
        t_rej, _ = self.fs.open_validation_from_run(
            old_run["run_id"],
            passed[0]["item_key"],
            owner="ops",
            question="确认预算与范围",
            opened_at="2026-12-02T00:00:00Z",
            due_at="2026-12-10T00:00:00Z",
        )
        self.fs.record_validation_event(
            t_rej["task_id"],
            {
                "event_id": "rej-1",
                "type": "reject",
                "at": "2026-12-03T00:00:00Z",
                "by": "buyer",
                "role": "buyer",
                "organization": passed[0]["buyer"],
                "reason": "项目已内部解决",
                "evidence_ref": "mail://rej-1",
            },
            recorded_at="2026-12-03T00:05:00Z",
        )
        self.assertEqual(self.fs.get_task_detail(t_rej["task_id"])["derived"]["state"], "rejected")

        # 任务 2：未到期拒绝 expire，到期后允许 expire
        t_exp, _ = self.fs.open_validation_from_run(
            old_run["run_id"],
            passed[1]["item_key"],
            owner="ops",
            question="跟进回复",
            opened_at="2026-12-02T00:00:00Z",
            due_at="2026-12-10T00:00:00Z",
        )
        with self.assertRaisesRegex(FollowError, "尚未到期"):
            self.fs.record_validation_event(
                t_exp["task_id"],
                {
                    "event_id": "exp-early",
                    "type": "expire",
                    "at": "2026-12-05T00:00:00Z",
                    "by": "ops",
                    "role": "operator",
                    "evidence_ref": "log://early",
                },
            )
        self.fs.record_validation_event(
            t_exp["task_id"],
            {
                "event_id": "exp-ok",
                "type": "expire",
                "at": "2026-12-11T00:00:00Z",
                "by": "ops",
                "role": "operator",
                "reason": "到期未获回复",
                "evidence_ref": "log://exp-ok",
            },
            recorded_at="2026-12-11T00:05:00Z",
        )
        self.assertEqual(self.fs.get_task_detail(t_exp["task_id"])["derived"]["state"], "expired")

        # 任务 3：运营淘汰（withdraw）后不可再建新任务、不可再记非 reply 事件
        t_wd, _ = self.fs.open_validation_from_run(
            old_run["run_id"],
            passed[2]["item_key"],
            owner="ops",
            question="核对交付可行性",
            opened_at="2026-12-02T00:00:00Z",
            due_at="2026-12-10T00:00:00Z",
        )
        self.fs.record_validation_event(
            t_wd["task_id"],
            {
                "event_id": "wd-1",
                "type": "withdraw",
                "at": "2026-12-04T00:00:00Z",
                "by": "ops",
                "role": "operator",
                "reason": "属于现场服务",
                "evidence_ref": "note://wd-1",
            },
            recorded_at="2026-12-04T00:05:00Z",
        )
        self.assertEqual(self.fs.get_task_detail(t_wd["task_id"])["derived"]["state"], "withdrawn")
        with self.assertRaisesRegex(FollowError, "已有办结任务"):
            self.fs.open_validation_from_run(
                old_run["run_id"],
                passed[2]["item_key"],
                owner="ops",
                question="重复开单",
                opened_at="2026-12-05T00:00:00Z",
                due_at="2026-12-10T00:00:00Z",
            )

    def test_w4_review_point_in_time_validation_prevents_future_advance_leak(self):
        # as_of 写死为 2026-12-03T10:00:00Z；不固定时钟的话 UTC 过该时刻后运行记录会落在 as_of 之后
        self._fix_clock()
        _, run = self._create_and_run_procurement("时点验证 Scout")
        target = next(it for it in run["items"] if it["final_outcome"] == "pass")
        canon = webfollow.canonical_opportunity(run, target)
        self._ensure_w3_coarse_pass(run, target)
        task, _ = self.fs.open_validation_from_run(
            run["run_id"],
            target["item_key"],
            owner="ops",
            question="核对时点隔离",
            opened_at="2026-12-01T10:00:00Z",
            due_at="2026-12-20T10:00:00Z",
            quote_deadline_hours=72,
        )
        tid = task["task_id"]
        self.fs.record_validation_event(
            tid,
            {
                "event_id": "pit-c1",
                "type": "buyer_confirmation",
                "at": "2026-12-02T09:00:00Z",
                "by": "buyer",
                "role": "buyer",
                "organization": target["buyer"],
                "spec": "Spec-PIT",
                "quantity": 100,
                "evidence_ref": "rfq://pit",
            },
            recorded_at="2026-12-02T09:05:00Z",
        )
        self.fs.record_validation_event(
            tid,
            {
                "event_id": "pit-q1",
                "type": "quote",
                "at": "2026-12-03T09:00:00Z",
                "by": "sup",
                "role": "supplier",
                "supplier": "Factory PIT",
                "spec": "Spec-PIT",
                "quantity": 100,
                "unit_price": 10.0,
                "currency": "USD",
                "delivery_terms": "DDP UK",
                "evidence_ref": "quote://pit",
            },
            recorded_at="2026-12-03T09:05:00Z",
        )
        # 推进发生在 12-04，但 12-05T12:00Z 才录入系统
        self.fs.record_validation_event(
            tid,
            {
                "event_id": "pit-adv1",
                "type": "advance",
                "at": "2026-12-04T09:00:00Z",
                "by": "buyer",
                "role": "buyer",
                "organization": target["buyer"],
                "quote_event_id": "pit-q1",
                "action": "sample",
                "evidence_ref": "mail://pit-adv",
            },
            recorded_at="2026-12-05T12:00:00Z",
        )

        # 1. 打开任务前：不可见
        v0 = self.fs.get_opportunity_validation(
            canon["opportunity_key"], data_class="simulated", reference_at="2026-12-01T09:00:00Z"
        )
        self.assertEqual(len(v0["tasks"]), 0)
        self.assertFalse(v0["has_confirmed"])
        self.assertFalse(v0["has_validated"])

        # 2. 仅有报价时刻（12-03 10:00）：不能借用未来才发生的推进，且任务状态仍为 open / quoted_only
        v1 = self.fs.get_opportunity_validation(
            canon["opportunity_key"], data_class="simulated", reference_at="2026-12-03T10:00:00Z"
        )
        self.assertTrue(v1["has_confirmed"])
        self.assertFalse(v1["has_validated"])
        self.assertEqual(v1["tasks"][0]["task"]["status"], "open")
        self.assertEqual(v1["tasks"][0]["task"]["outcome"], "pending")
        self.assertEqual(v1["tasks"][0]["derived"]["state"], "quoted_only")

        # 3. 推进已发生（12-04 09:00）但尚未录入（recorded_at=12-05 12:00）：在 12-04 23:59 仍不可见
        v2 = self.fs.get_opportunity_validation(
            canon["opportunity_key"], data_class="simulated", reference_at="2026-12-04T23:59:59Z"
        )
        self.assertFalse(v2["has_validated"])
        self.assertEqual(v2["tasks"][0]["derived"]["state"], "quoted_only")

        # 4. 录入时刻之后（12-05 12:05）：正式通过验证
        v3 = self.fs.get_opportunity_validation(
            canon["opportunity_key"], data_class="simulated", reference_at="2026-12-05T12:05:00Z"
        )
        self.assertTrue(v3["has_validated"])
        self.assertEqual(v3["tasks"][0]["task"]["status"], "closed")
        self.assertEqual(v3["tasks"][0]["derived"]["state"], "advanced")

        # 5. 同日总览（12-03 10:00）同样不提前泄露未来状态
        ov_early = self.fs.overview_metrics(
            data_class="simulated", as_of="2026-12-03T10:00:00Z", window_days=30
        )
        self.assertEqual(ov_early["stats"]["effective"], 1)
        self.assertEqual(ov_early["stats"]["validated"], 0)
        disc_row = next(r for r in ov_early["drilldown"]["discovered"] if r["opportunity_key"] == canon["opportunity_key"])
        self.assertEqual(disc_row["validation_state"], "quoted_only")

    def test_w4_review_cross_version_rerun_procurement_and_creator_independent_pooling(self):
        # A. 采购跨版本重跑：v1 于 12-01 入池，v2 于 12-05 重跑同一公告包
        sc_a, r_a1 = self._create_and_run_procurement(
            "跨版本采购 Scout",
            observed_at="2026-12-01T08:00:00Z",
            evaluated_at="2026-12-01T09:00:00Z",
        )
        cfg_a2 = workbench.default_scout_config("procurement", "find-tender-replay")
        cfg_a2["screening"]["title_keywords"] = ""
        _, ver_a2 = self.wb.save_scout_version(
            sc_a["scout_id"], name=sc_a["name"], config=cfg_a2, change_note="v2 重跑"
        )
        r_a2 = self.wb.start_run(
            sc_a["scout_id"],
            version_id=ver_a2["version_id"],
            observed_at="2026-12-05T08:00:00Z",
            evaluated_at="2026-12-05T09:00:00Z",
            sync=True,
        )
        self.assertEqual(r_a2["status"], "succeeded")

        # 同日报告（12-01 23:59）：观察期未满 → 0/0
        rep_same_day = self.fs.batch_review_workbench(
            data_class="simulated",
            path_type="procurement",
            observation_hours=336,
            quote_hours=72,
            cutoff="2026-12-01T23:59:59Z",
            pooled_from="2026-12-01T00:00:00Z",
            pooled_to="2026-12-10T23:59:59Z",
        )["report"]
        self.assertEqual(rep_same_day["counts"]["leads"], len(r_a1["items"]))
        self.assertEqual(rep_same_day["confirmation"], {"numerator": 0, "denominator": 0, "rate": None})

        # 成熟复盘（12-20）：每条重复公告保留首次入池时刻 12-01T08:00:00Z 与原版本 v1，不被 v2 抢占
        rep_matured = self.fs.batch_review_workbench(
            data_class="simulated",
            path_type="procurement",
            observation_hours=336,
            quote_hours=72,
            cutoff="2026-12-20T00:00:00Z",
            pooled_from="2026-12-01T00:00:00Z",
            pooled_to="2026-12-10T23:59:59Z",
        )["report"]
        self.assertEqual(rep_matured["counts"]["leads"], len(r_a1["items"]))
        self.assertEqual([v["config_version"] for v in rep_matured["by_config_version"]], [r_a1["version_tag"]])
        for ld in rep_matured["leads"]:
            self.assertEqual(ld["first_pooled_at"], "2026-12-01T08:00:00Z")
            self.assertEqual(ld["config_version"], r_a1["version_tag"])

        # B. 博主跨版本新增候选：v1（12-01）有既有候选，v2（12-10）重跑旧候选并新增候选 sim-creator-c
        sc_b, r_b1 = self._create_and_run_creator(
            "跨版本博主 Scout", observed_at="2026-12-01T08:00:00Z"
        )
        base_cr = json.loads((ROOT / "fixtures/m2/simulated-creator-base.json").read_text(encoding="utf-8"))
        new_cand = dict(base_cr["candidates"][0], candidate_id="sim-creator-new-v2")
        v2_file = self.tmp / "creator-v2.json"
        v2_file.write_text(
            json.dumps(dict(base_cr, candidates=base_cr["candidates"] + [new_cand]), ensure_ascii=False),
            encoding="utf-8",
        )
        v2_src = self.wb.create_source(
            name="博主授权输入 v2",
            connector="operator",
            access_mode="operator_file",
            description="跨版本新增博主候选测试源",
            data_scope="simulated",
            auth_subject="simulated",
            allowed_purposes=["creator_scouting"],
            usage_policy="allowed",
            auth_note="测试专用",
            rate_limit_per_hour=60,
            endpoint_or_path=str(v2_file),
        )
        cfg_b2 = workbench.default_scout_config("creator", v2_src["source_id"])
        cfg_b2["source"]["operator_file"] = str(v2_file)
        _, ver_b2 = self.wb.save_scout_version(
            sc_b["scout_id"], name=sc_b["name"], config=cfg_b2, change_note="v2 新增候选"
        )
        r_b2 = self.wb.start_run(
            sc_b["scout_id"],
            version_id=ver_b2["version_id"],
            observed_at="2026-12-10T08:00:00Z",
            evaluated_at="2026-12-10T09:00:00Z",
            sync=True,
        )
        self.assertEqual(r_b2["status"], "succeeded")

        # 截止 12-16（距 12-01 满 336h，距 12-10 仅 144h 未满 336h）
        rep_cr = self.fs.batch_review_workbench(
            data_class="simulated",
            path_type="creator",
            observation_hours=336,
            quote_hours=72,
            cutoff="2026-12-16T00:00:00Z",
            pooled_from="2026-12-01T00:00:00Z",
            pooled_to="2026-12-12T23:59:59Z",
        )["report"]
        leads_by_cid = {ld["lot_id"]: ld for ld in rep_cr["leads"]}
        self.assertEqual(leads_by_cid["sim-creator-a"]["first_pooled_at"], "2026-12-01T08:00:00Z")
        self.assertEqual(leads_by_cid["sim-creator-a"]["config_version"], r_b1["version_tag"])
        self.assertTrue(leads_by_cid["sim-creator-a"]["matured"])
        self.assertEqual(leads_by_cid["sim-creator-new-v2"]["first_pooled_at"], "2026-12-10T08:00:00Z")
        self.assertEqual(leads_by_cid["sim-creator-new-v2"]["config_version"], r_b2["version_tag"])
        self.assertFalse(leads_by_cid["sim-creator-new-v2"]["matured"])
        ver_map = {v["config_version"]: v["leads"] for v in rep_cr["by_config_version"]}
        self.assertEqual(ver_map[r_b1["version_tag"]], len(base_cr["candidates"]))
        self.assertEqual(ver_map[r_b2["version_tag"]], 1)

    def test_w4_review_w2_w3_shared_opportunity_key_and_w1_legacy_mapping(self):
        # 1. W2/W3/W4 同一候选键对齐（采购 + 博主）
        assess_store = webassess.AssessmentStore(self.db_path)
        resolver = webassess.WorkbenchResolver(self.wb)
        fs_with_w3 = FollowStore(
            self.db_path,
            project_dir=ROOT,
            workbench=self.wb,
            assessment_store=assess_store,
            w1_store=self.w1_demo,
        )
        _, run_a = self._create_and_run_procurement("W3 对齐采购")
        item_a = next(it for it in run_a["items"] if it["final_outcome"] == "pass")
        resolved_a = resolver.resolve(run_a["run_id"], item_a["item_key"])
        canon_a = webfollow.canonical_opportunity(run_a, item_a)
        self.assertEqual(canon_a["opportunity_key"], resolved_a.context.opportunity_key)

        _, run_b = self._create_and_run_creator("W3 对齐博主")
        resolved_b = resolver.resolve(run_b["run_id"], "sim-creator-b")
        item_b = next(it for it in run_b["items"] if it["item_key"] == "sim-creator-b")
        canon_b = webfollow.canonical_opportunity(run_b, item_b)
        self.assertEqual(canon_b["opportunity_key"], resolved_b.context.opportunity_key)

        # W3 保存博主估算后，W4 可直接按同一 opportunity_key 读取 W3 门禁与粗排结论
        saved_b = assess_store.save_assessment(
            candidate=resolved_b.candidate,
            context=resolved_b.context,
            scenario_kind="baseline",
            scenario_name="基准估算",
        )
        self.assertEqual(saved_b["opportunity_key"], canon_b["opportunity_key"])
        task_b, created_b = fs_with_w3.open_validation_from_run(
            run_b["run_id"],
            "sim-creator-b",
            owner="ops-b",
            question="W3 对齐后打开询价",
            opened_at="2026-12-01T10:00:00Z",
            due_at="2026-12-15T10:00:00Z",
        )
        self.assertTrue(created_b)
        self.assertEqual(task_b["opportunity_key"], saved_b["opportunity_key"])
        self.assertEqual(task_b["kind"], "inquiry")

        # 2. W1 真实两批（ops-001 / ops-002）：未映射时独立只读可查、不乱推归属；已核实映射时纳入成员
        data_root = ROOT / "data"
        if (data_root / "ops-001" / "snapshot-ops-001-final.json").is_file() and (
            data_root / "ops-002" / "snapshot-ops-002-print-cohort-v2.json"
        ).is_file():
            w1_op = webstore.Store(data_root, "operational")
            fs_op = FollowStore(self.db_path, project_dir=ROOT, workbench=self.wb, w1_store=w1_op)
            listed = {b["batch_id"]: b for b in fs_op.list_frozen_batches()}
            self.assertEqual(listed["ops-001"]["leads"], 3)
            self.assertEqual(listed["ops-002"]["leads"], 20)

            op_cfg = workbench.default_scout_config("procurement", "find-tender-api")
            op_scout = self.wb.create_scout(name="运营采购 Scout", path_type="procurement", config=op_cfg)

            # 未映射前：运营面板不乱推旧批次归属，active_scouts=0、discovered=0
            ov_unmapped = fs_op.overview_metrics(
                data_class="operational", as_of="2026-12-02T00:00:00Z", window_days=30
            )
            self.assertEqual(ov_unmapped["stats"]["total_scouts"], 1)
            self.assertEqual(ov_unmapped["stats"]["active_scouts"], 0)
            self.assertEqual(ov_unmapped["stats"]["discovered"], 0)

            # 仅映射 ops-001（无 verified_run_at）：纳入 3 条可核实成员，但缺成功运行证据不计活跃
            fs_op.set_legacy_batch_mapping("ops-001", op_scout["scout_id"], note="仅归属映射，缺成功运行证据")
            ov_no_run = fs_op.overview_metrics(
                data_class="operational", as_of="2026-12-02T00:00:00Z", window_days=30
            )
            self.assertEqual(ov_no_run["stats"]["active_scouts"], 0)
            self.assertEqual(ov_no_run["stats"]["discovered"], 3)

            # 补入可核实成功运行时刻后：active_scouts=1，discovered 仍只含已映射的 ops-001（3 条），未映射的 ops-002 不被混入
            fs_op.set_legacy_batch_mapping(
                "ops-001",
                op_scout["scout_id"],
                verified_run_at="2026-12-01T12:35:01Z",
                note="已核实 ops-001 成功运行时间",
            )
            ov_mapped = fs_op.overview_metrics(
                data_class="operational", as_of="2026-12-02T00:00:00Z", window_days=30
            )
            self.assertEqual(ov_mapped["stats"]["active_scouts"], 1)
            self.assertEqual(ov_mapped["stats"]["discovered"], 3)

    def test_w4_review_creator_frozen_evidence_only_no_disk_fallback(self):
        """冻结博主候选 verified=False 后不读磁盘同名文件；旧行兼容须用原冻结 input_sha256 核对，否则显示缺项。"""

        import hashlib as _hl
        from unittest import mock

        _, run = self._create_and_run_creator("冻结证据 Scout")
        # 正常：冻结件校验通过
        cand, sha = self.fs._load_creator_candidate_for_run(run, "sim-creator-b")
        self.assertIsNotNone(cand)
        self.assertEqual(cand["candidate_id"], "sim-creator-b")

        # 真实篡改：改坏库里冻结的候选原文（保留原 candidate_sha256），磁盘同名文件完好。
        # 经 workbench.get_run_evidence 复验 → verified=False；此时不得回退读磁盘。
        import sqlite3

        def _tamper_frozen_candidate(raw_json: str) -> None:
            conn = sqlite3.connect(self.db_path)
            try:
                row = conn.execute(
                    "SELECT evidence_keys_json FROM runs WHERE run_id = ?", (run["run_id"],)
                ).fetchone()
                keys = json.loads(row[0])
                for k in keys:
                    if k.get("candidate_id") == "sim-creator-b":
                        k["candidate_raw_json"] = raw_json
                conn.execute(
                    "UPDATE runs SET evidence_keys_json = ? WHERE run_id = ?",
                    (json.dumps(keys, ensure_ascii=False), run["run_id"]),
                )
                conn.commit()
            finally:
                conn.close()

        original_raw = next(
            e["candidate_raw_json"] for e in self.wb.get_run_evidence(run["run_id"], item_key="sim-creator-b")
        )
        _tamper_frozen_candidate(original_raw.replace("sim-creator-b", "sim-creator-TAMPERED"))
        ev_bad = self.wb.get_run_evidence(run["run_id"], item_key="sim-creator-b")[0]
        self.assertFalse(ev_bad["verified"])  # 冻结件确实已校验失败
        cand_bad, sha_bad = self.fs._load_creator_candidate_for_run(run, "sim-creator-b")
        self.assertIsNone(cand_bad)
        self.assertEqual(sha_bad, "")
        with self.assertRaisesRegex(FollowError, "缺少可核对的冻结博主证据"):
            self.fs.open_validation_from_run(
                run["run_id"], "sim-creator-b", owner="ops", question="x",
                opened_at="2026-12-01T10:00:00Z", due_at="2026-12-15T10:00:00Z",
            )
        _tamper_frozen_candidate(original_raw)  # 还原，供后续旧行兼容断言使用

        # 读冻结证据本身抛异常：直接标为缺项，绝不回退去打开原文件路径（即便运行记录带原 SHA）
        real_read_bytes = Path.read_bytes
        opened_paths = []

        def spy_read_bytes(self_path, *a, **k):
            opened_paths.append(str(self_path))
            return real_read_bytes(self_path, *a, **k)

        legacy_like = {**run, "evidence_keys": [], "input_ref": str(self.tmp / "creator-copy.json")}
        legacy_like["input_sha256"] = run.get("input_sha256")
        # 不传 evidence_rows：让 loader 自己去读冻结证据，读的动作抛异常
        with mock.patch.object(self.wb, "get_run_evidence", side_effect=RuntimeError("pool unreadable")), \
                mock.patch.object(Path, "read_bytes", spy_read_bytes):
            cand_exc, sha_exc = self.fs._load_creator_candidate_for_run(legacy_like, "sim-creator-b")
        self.assertIsNone(cand_exc)
        self.assertEqual(sha_exc, "")
        self.assertEqual(opened_paths, [], f"不得打开任何原文件路径，实际 {opened_paths}")
        # 经正式入口 open_validation_from_run：条目无冻结证据、且读冻结证据抛异常 → 标为缺项，不读原文件
        real_item = workbench.WorkbenchStore.get_run_item(self.wb, legacy_like["run_id"], "sim-creator-b")
        no_evidence_bundle = {**real_item, "evidence": []}
        with mock.patch.object(self.wb, "get_run_item", return_value=no_evidence_bundle), \
                mock.patch.object(self.wb, "get_run_evidence", side_effect=RuntimeError("pool unreadable")), \
                mock.patch.object(Path, "read_bytes", spy_read_bytes):
            with self.assertRaisesRegex(FollowError, "缺少可核对的冻结博主证据"):
                self.fs.open_validation_from_run(
                    legacy_like["run_id"], "sim-creator-b", owner="ops", question="x",
                    opened_at="2026-12-01T10:00:00Z", due_at="2026-12-15T10:00:00Z",
                )
        self.assertEqual(opened_paths, [])

        # 旧行兼容：无冻结快照，但运行记录带原冻结 input_sha256。全部用临时目录里的隔离副本，
        # 不覆写仓库 fixture。
        copy = self.tmp / "creator-copy.json"
        copy.write_bytes((ROOT / "fixtures/m2/simulated-creator-base.json").read_bytes())
        legacy_run = {**run, "evidence_keys": [], "input_ref": str(copy)}
        legacy_run["input_sha256"] = run.get("input_sha256")  # 运行登记的原冻结 hash
        self.assertEqual(legacy_run["input_sha256"], _hl.sha256(copy.read_bytes()).hexdigest(), "副本应与原冻结件一致")

        # 内容一致 → 可读；且原件只被打开一次（hash 与解析针对同一份字节，不二次打开可变原件）
        real_open = Path.read_bytes
        opened = []

        def counting_read_bytes(self_path, *a, **k):
            opened.append(str(self_path))
            return real_open(self_path, *a, **k)

        with mock.patch.object(Path, "read_bytes", counting_read_bytes):
            cand_legacy, sha_legacy = self.fs._load_creator_candidate_for_run(
                legacy_run, "sim-creator-b", evidence_rows=[]
            )
        self.assertIsNotNone(cand_legacy)
        self.assertEqual(opened, [str(copy)], f"原件只应打开一次，实际 {opened}")
        self.assertNotIn(str(ROOT / "fixtures/m2/simulated-creator-base.json"), opened)

        # 隔离副本被同名替换（hash 不符）→ 缺项，不读
        copy.write_bytes(copy.read_bytes() + b"\n")
        cand_repl, sha_repl = self.fs._load_creator_candidate_for_run(legacy_run, "sim-creator-b", evidence_rows=[])
        self.assertIsNone(cand_repl)
        self.assertEqual(sha_repl, "")

        # 运行记录缺 input_sha256（无法核对）→ 缺项
        cand_nosha, _ = self.fs._load_creator_candidate_for_run(
            {**legacy_run, "input_sha256": None}, "sim-creator-b", evidence_rows=[]
        )
        self.assertIsNone(cand_nosha)

        # 读取异常 / 解析异常：一律缺项，绝不回退到别的来源
        copy.write_bytes(b"\xff\xfe not utf8")
        cand_bad, _ = self.fs._load_creator_candidate_for_run(legacy_run, "sim-creator-b", evidence_rows=[])
        self.assertIsNone(cand_bad)
        copy.unlink()
        cand_gone, _ = self.fs._load_creator_candidate_for_run(legacy_run, "sim-creator-b", evidence_rows=[])
        self.assertIsNone(cand_gone)
        with mock.patch("pigsy_scout.webfollow.creator_mod.load_inputs", side_effect=RuntimeError("boom")):
            copy.write_bytes((ROOT / "fixtures/m2/simulated-creator-base.json").read_bytes())
            legacy_run["input_sha256"] = _hl.sha256(copy.read_bytes()).hexdigest()
            cand_exc, _ = self.fs._load_creator_candidate_for_run(legacy_run, "sim-creator-b", evidence_rows=[])
            self.assertIsNone(cand_exc)
        self.assertFalse(any(p.name.startswith("webfollow-frozen-") for p in Path(tempfile.gettempdir()).glob("webfollow-frozen-*")),
                         "临时副本应被清理")

    def test_w4_review_event_form_has_no_prefilled_evidence_ref(self):
        """运营事件表单：evidence_ref 空白必填 + placeholder，示范引用不得预填成真实确认。"""

        _, run = self._create_and_run_procurement("表单预填检查 Scout")
        item = next(it for it in run["items"] if it["final_outcome"] == "pass")
        self._ensure_w3_coarse_pass(run, item)
        task, _ = self.fs.open_validation_from_run(
            run["run_id"], item["item_key"], owner="ops", question="x",
            opened_at="2026-12-01T10:00:00Z", due_at="2026-12-15T10:00:00Z",
        )
        html = webfollow_ui.FollowRouter(self.fs)._get_task_detail(task["task_id"], {})[2].decode("utf-8")
        import re

        m = re.search(r'<input name="evidence_ref"([^>]*)>', html)
        self.assertIsNotNone(m, "事件表单应有 evidence_ref 输入")
        attrs = m.group(1)
        self.assertIn("required", attrs)
        self.assertNotIn("value=", attrs)        # 不预填
        self.assertIn("placeholder=", attrs)     # 给提示而非值
        # 任何示范引用都不得以 value 形式出现在事件表单里
        for sample in ("mail://evidence-ref", "rfq://", "quote://", "demo://"):
            self.assertNotIn(f'value="{sample}', html)

    def test_w4_review_banned_source_zeroes_homepage_reads(self):
        """来源用途被禁止后，其历史成功运行不再进入首页活跃/发现/有效/通过；恢复后读数可逆回来。"""

        self._fix_clock()
        scout, run = self._create_and_run_procurement("后禁用源 Scout")
        before = self.fs.overview_metrics(data_class="simulated", as_of="2026-12-02T00:00:00Z")
        self.assertEqual(before["stats"]["active_scouts"], 1)
        self.assertEqual(before["stats"]["discovered"], len(run["items"]))

        self.wb.update_source("find-tender-replay", usage_policy="forbidden")
        banned = self.fs.overview_metrics(data_class="simulated", as_of="2026-12-02T00:00:00Z")
        self.assertEqual(banned["stats"]["total_scouts"], 1)   # Scout 仍存在，计入总数
        for key in ("active_scouts", "discovered", "effective", "validated"):
            self.assertEqual(banned["stats"][key], 0, msg=key)
        self.assertEqual(banned["drilldown"]["discovered"], [])
        self.assertEqual(banned["drilldown"]["active_scouts"], [])
        self.assertEqual(banned["per_scout"][scout["scout_id"]], {"discovered": 0, "effective": 0, "validated": 0})
        # 后续再运行会被阻断，仍不产生读数
        r2 = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual(r2["status"], "blocked")
        self.assertEqual(self.fs.overview_metrics(data_class="simulated", as_of="2026-12-02T00:00:00Z")["stats"]["discovered"], 0)

        self.wb.update_source("find-tender-replay", usage_policy="allowed")
        restored = self.fs.overview_metrics(data_class="simulated", as_of="2026-12-02T00:00:00Z")
        self.assertEqual(restored["stats"]["active_scouts"], 1)
        self.assertEqual(restored["stats"]["discovered"], len(run["items"]))

    def test_w4_review_creator_source_banned_and_no_inferred_data_class(self):
        """禁止/无授权的博主来源首页零读；数据性质只认运行记录与来源登记，不读磁盘文件、不兜底猜测。"""

        self._fix_clock()
        cfg = workbench.default_scout_config("creator", "creator-operator-file")
        # 1. 无运行记录的博主 Scout：不归属任何性质，两个面板都不读取（不读文件 data_class 去猜）
        draft = self.wb.create_scout(name="博主草稿无运行", path_type="creator", config=cfg)
        self.assertEqual(self.fs.overview_metrics(data_class="simulated", as_of="2026-12-02T00:00:00Z")["stats"]["total_scouts"], 0)
        self.assertEqual(self.fs.overview_metrics(data_class="operational", as_of="2026-12-02T00:00:00Z")["stats"]["total_scouts"], 0)

        # 2. 运行后按运行记录归 simulated
        scout, run = self._create_and_run_creator("博主后禁用 Scout")
        before = self.fs.overview_metrics(data_class="simulated", as_of="2026-12-02T00:00:00Z")
        self.assertEqual(before["stats"]["total_scouts"], 1)   # 仅运行过的那个；无运行草稿仍不归属任何性质
        self.assertEqual(before["stats"]["active_scouts"], 1)
        self.assertEqual(before["stats"]["discovered"], len(run["items"]))
        self.assertEqual(self.fs.overview_metrics(data_class="operational", as_of="2026-12-02T00:00:00Z")["stats"]["total_scouts"], 0)

        # 3. 来源用途被禁止 / 缺少授权：历史成功运行不再进入活跃与商机读数
        for policy in ("forbidden", "missing_auth"):
            self.wb.update_source("creator-operator-file", usage_policy=policy)
            ov = self.fs.overview_metrics(data_class="simulated", as_of="2026-12-02T00:00:00Z")
            for key in ("active_scouts", "discovered", "effective", "validated"):
                self.assertEqual(ov["stats"][key], 0, msg=f"{policy}:{key}")
            self.assertEqual(ov["drilldown"]["discovered"], [])
            self.assertEqual(ov["drilldown"]["active_scouts"], [])

        # 4. 来源登记明确声明的性质仍有效（回放 → simulated，api → operational），这是登记事实不是推论
        self.wb.update_source("creator-operator-file", usage_policy="allowed")
        self.wb.create_scout(
            name="API 草稿", path_type="procurement", config=workbench.default_scout_config("procurement", "find-tender-api")
        )
        self.wb.create_scout(
            name="回放草稿", path_type="procurement", config=workbench.default_scout_config("procurement", "find-tender-replay")
        )
        self.assertEqual(self.fs.overview_metrics(data_class="operational", as_of="2026-12-02T00:00:00Z")["stats"]["total_scouts"], 1)
        self.assertEqual(self.fs.overview_metrics(data_class="simulated", as_of="2026-12-02T00:00:00Z")["stats"]["total_scouts"], 2)  # 博主(已运行) + 回放草稿
        self.assertFalse(hasattr(self.fs, "_peek_operator_file_class"))  # 不再有读文件猜性质
        self.assertEqual(draft["scout_id"], draft["scout_id"])

    def test_w4_review_authorization_by_run_purpose_not_policy_only(self):
        """首页按运行用途复用现行授权判定：撤主体 / 仅撤用途 / 恢复 / 零取数与下钻 / 同源其他合法用途仍可工作。"""

        self._fix_clock()
        src = self.wb.get_source("find-tender-replay")
        self.assertEqual(src["usage_policy"], "allowed")
        scout, run = self._create_and_run_procurement("授权判定 Scout")
        n_items = len(run["items"])

        def stats():
            ov = self.fs.overview_metrics(data_class="simulated", as_of="2026-12-02T00:00:00Z")
            return ov["stats"], ov["drilldown"]

        st, dd = stats()
        self.assertEqual((st["active_scouts"], st["discovered"]), (1, n_items))
        self.assertEqual(len(dd["discovered"]), n_items)

        # (a) 撤掉授权主体（policy 仍为 allowed）→ 零读、零下钻
        self.wb.update_source("find-tender-replay", auth_subject="")
        st, dd = stats()
        for key in ("active_scouts", "discovered", "effective", "validated"):
            self.assertEqual(st[key], 0, msg=f"auth_subject cleared: {key}")
        self.assertEqual(dd["discovered"], [])
        self.assertEqual(dd["active_scouts"], [])
        self.assertEqual(st["total_scouts"], 1)  # Scout 仍在总数里

        # (b) 恢复主体，但仅撤掉该 Scout 的用途（allowed_purposes 移除 procurement_scouting）→ 仍零读
        self.wb.update_source("find-tender-replay", auth_subject=src["auth_subject"])
        self.assertEqual(stats()[0]["discovered"], n_items)
        self.wb.update_source("find-tender-replay", allowed_purposes=["creator_scouting"])
        st, dd = stats()
        for key in ("active_scouts", "discovered", "effective", "validated"):
            self.assertEqual(st[key], 0, msg=f"purpose removed: {key}")
        self.assertEqual(dd["discovered"], [])
        self.assertEqual(dd["effective"], [])
        self.assertEqual(dd["validated"], [])

        # (c) 恢复用途 → 读数回来（可逆，不丢历史）
        self.wb.update_source("find-tender-replay", allowed_purposes=src["allowed_purposes"])
        st, dd = stats()
        self.assertEqual((st["active_scouts"], st["discovered"]), (1, n_items))

        # (d) 同一来源下，其他合法用途的运行不受影响：来源同时允许两种用途，博主用途的 Scout 照常读取
        mixed = self.wb.create_source(
            name="多用途来源", connector="find_tender", access_mode="replay_file", description="x", data_scope="x",
            auth_subject="OGL", allowed_purposes=["procurement_scouting", "creator_scouting"], usage_policy="allowed",
            auth_note="x", rate_limit_per_hour=60, endpoint_or_path="fixtures/fts-2026-11-30.json",
        )
        cfg = workbench.default_scout_config("procurement", mixed["source_id"])
        sc2 = self.wb.create_scout(name="多用途采购 Scout", path_type="procurement", config=cfg)
        r2 = self.wb.start_run(
            sc2["scout_id"], observed_at="2026-12-01T08:00:00Z", evaluated_at="2026-12-01T09:00:00Z", sync=True
        )
        self.assertEqual(r2["auth_check"]["purpose"], "procurement_scouting")
        st, _ = stats()
        self.assertEqual(st["discovered"], n_items)  # 同一回放包去重，仍 n_items
        self.assertEqual(st["active_scouts"], 2)
        # 只移除 procurement 用途：该来源的采购运行归零，但 find-tender-replay 来源的另一 Scout 不受影响
        self.wb.update_source(mixed["source_id"], allowed_purposes=["creator_scouting"])
        st, dd = stats()
        self.assertEqual(st["active_scouts"], 1)
        self.assertEqual(st["discovered"], n_items)
        self.assertEqual({d["scout_id"] for row in dd["discovered"] for d in row["discoveries"]}, {scout["scout_id"]})

        # (e) 零取数：撤授权后该 Scout 再运行被阻断，不产生新读数
        self.wb.update_source("find-tender-replay", auth_subject="")
        r3 = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual(r3["status"], "blocked")
        self.assertEqual(stats()[0]["discovered"], 0)

    def test_w4_review_no_run_limit_truncation(self):
        seen_limits = []

        class _RecordingWB:
            def list_runs(self, *, scout_id=None, limit=50):
                seen_limits.append(limit)
                return []

        fs_probe = FollowStore(self.db_path, project_dir=ROOT, workbench=_RecordingWB())
        fs_probe._all_workbench_runs()
        self.assertEqual(seen_limits, [-1])


if __name__ == "__main__":
    unittest.main()
