"""W4 / W5 正常入口跨页复验：从 `pigsy_scout.web.open_server`（与 `python3 -m pigsy_scout web` 同一入口）
起真实服务，经主线路由走「首页指标 → 商机详情 → W3 估算引导 → 开询价 → 录事件 → 下钻/复盘 →
W5 实施 → 交付 → 维护 → 实际收益复盘」。

使用临时工作台库与随库交付的回放样本（simulated），不改 data/ops-*；不代替运营执行任何外联。
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pigsy_scout import web, webassess, webfollow, workbench

ROOT = Path(__file__).resolve().parent.parent
SIM_PROC = json.loads((ROOT / "fixtures/m2/simulated-procurement-base.json").read_text(encoding="utf-8"))["candidates"][0]


def _req(base: str, path: str, *, method: str = "GET", data: dict | None = None, follow: bool | None = None):
    """POST 默认不跟随重定向（要看 303 的 Location 做断言）；GET 默认跟随。"""

    if follow is None:
        follow = data is None
    body = urlencode(data).encode("utf-8") if data is not None else None
    req = Request(base + path, data=body, method=method)
    headers = {"Host": base.split("//", 1)[1], "Origin": base, "Sec-Fetch-Site": "same-origin"}
    for k, v in headers.items():
        req.add_header(k, v)
    if data is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")

    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, hdrs, newurl):
            return None

    opener = urllib.request.build_opener(NoRedirect) if not follow else urllib.request.build_opener()
    try:
        with opener.open(req, timeout=15) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        try:
            return exc.code, dict(exc.headers), exc.read().decode("utf-8", errors="replace")
        finally:
            exc.close()


class NormalEntryCrossPage(unittest.TestCase):
    """经主线正常入口的跨页复验（simulated 回放）。"""

    def setUp(self):
        clock_patcher = mock.patch("pigsy_scout.webassess._utc_now", return_value="2026-12-02T08:00:00Z")
        clock_patcher.start()
        self.addCleanup(clock_patcher.stop)
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._dir.name)
        self.server, self.store = web.open_server(
            0, ROOT, replay=True, workbench_db=self.tmp / "workbench.sqlite"
        )
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.app = self.server.app
        self.wb = self.app.workbench
        self.fs = self.app.follow_router.follow_store
        self.hs = self.app.follow_router.handover_store
        self.assess = self.app.assess_router.store
        self.assertIsNotNone(self.hs, "主线未挂载 HandoverStore")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self._dir.cleanup()

    def _run_procurement(self) -> tuple[dict, dict]:
        cfg = workbench.default_scout_config("procurement", "find-tender-replay")
        scout = self.wb.create_scout(name="正常入口采购 Scout", path_type="procurement", config=cfg)
        run = self.wb.start_run(
            scout["scout_id"], observed_at="2026-12-01T08:00:00Z", evaluated_at="2026-12-01T09:00:00Z", sync=True
        )
        self.assertEqual(run["status"], "succeeded", msg=run.get("error_message"))
        return scout, run

    def test_normal_entry_full_chain(self):
        scout, run = self._run_procurement()
        item = next(it for it in run["items"] if it["final_outcome"] == "pass")
        ik = webfollow_ui_enc = __import__("urllib.parse", fromlist=["quote"]).quote(item["item_key"], safe="")
        item_url = f"/runs/{run['run_id']}/items/{ik}"

        # 1. 首页：五项指标来自 W4（非空值），下钻链接由主线 webviews 消费 W4 的 drilldowns
        st, _, html = _req(self.base, "/scouts?mode=simulated")
        self.assertEqual(st, 200)
        self.assertIn("Scout 总数", html)
        self.assertIn("通过验证", html)
        self.assertNotIn("待接入", html)
        self.assertIn("/overview/drilldown/validated", html)

        # 2. 主线商机详情：预留 W4 入口（/follow）可达
        st, _, html = _req(self.base, item_url)
        self.assertEqual(st, 200)
        self.assertIn(f"{item_url}/follow", html)

        # 3. /follow：缺 W3 → 只有引导，不开表单
        st, _, html = _req(self.base, f"{item_url}/follow")
        self.assertEqual(st, 200)
        self.assertIn("先完成真实估算，再打开验证任务", html)
        self.assertIn(f"{item_url}/assess", html)
        self.assertNotIn("validation/open", html)
        st, hdrs, _ = _req(
            self.base, f"{item_url}/validation/open", method="POST",
            data={"kind": "inquiry", "owner": "ops", "due_at": "2026-12-25T12:00:00Z",
                  "opened_at": "2026-12-01T10:00:00Z", "question": "x"},
        )
        self.assertEqual(st, 303)
        self.assertIn("err=", hdrs["Location"])

        # 4. W3：经主线真实路由保存基准（粗排未过）→ 再按合法试算补齐使粗排通过
        st, hdrs, _ = _req(self.base, f"{item_url}/assess/baseline", method="POST", data={"scenario_name": "基准估算"})
        self.assertEqual(st, 303)
        self.assertIn("/assess?active=asm_", hdrs["Location"])
        base_list = self.assess.list_assessments(opportunity_key=None, run_id=run["run_id"])
        self.assertEqual(len(base_list), 1)
        self.assertFalse(base_list[0]["result"]["coarse_pass"])
        w3 = self.assess.clone_and_assess(
            base_list[0]["assessment_id"],
            edits={
                "buyer_quantity": SIM_PROC["demand"]["buyer_quantity"], "supply_fit_category": "adequate",
                "verify_estimated_hours": 6,
                **{k: v for k, v in SIM_PROC["procurement"].items() if isinstance(v, (int, float))},
            },
            edit_source="normal-entry://what-if", scenario_name="补齐数量/适配/工时",
        )
        self.assertTrue(w3["result"]["coarse_pass"])

        # 5. /follow：现在可开 → 主线 POST 开询价 → 任务页
        st, _, html = _req(self.base, f"{item_url}/follow")
        self.assertIn("validation/open", html)
        self.assertIn("粗排", html)
        st, hdrs, _ = _req(
            self.base, f"{item_url}/validation/open", method="POST",
            data={"kind": "inquiry", "owner": "ops", "due_at": "2026-12-25T12:00:00Z",
                  "opened_at": "2026-12-01T10:00:00Z", "quote_deadline_hours": "72", "question": "正常入口询价"},
        )
        self.assertEqual(st, 303)
        task_id = int(hdrs["Location"].split("/validation/tasks/")[1].split("?")[0])
        task = self.fs.get_task(task_id)
        self.assertEqual(task["model_id"], w3["model_id"])

        # 6. 事件：确认 → 有效报价 → 推进（时间均早于现在）
        canon = webfollow.canonical_opportunity(run, item)
        for ev in (
            {"type": "buyer_confirmation", "event_id": "ne-c", "at": "2026-12-01T10:30:00Z", "recorded_at": "2026-12-01T10:31:00Z",
             "by": "buyer", "role": "buyer", "organization": item["buyer"], "spec": "NE-Spec", "quantity": "200",
             "evidence_ref": "rfq://ne"},
            {"type": "quote", "event_id": "ne-q", "at": "2026-12-01T11:00:00Z", "recorded_at": "2026-12-01T11:01:00Z",
             "by": "sup", "role": "supplier", "supplier": "Sim Factory", "spec": "NE-Spec", "quantity": "200",
             "unit_price": "12", "currency": "USD", "delivery_terms": "DDP UK", "evidence_ref": "quote://ne"},
            {"type": "advance", "event_id": "ne-adv", "at": "2026-12-01T11:30:00Z", "recorded_at": "2026-12-01T11:31:00Z",
             "by": "buyer", "role": "buyer", "organization": item["buyer"], "quote_event_id": "ne-q",
             "action": "trial_order", "evidence_ref": "mail://ne-adv"},
        ):
            st, hdrs, _ = _req(self.base, f"/validation/tasks/{task_id}/events", method="POST", data=ev)
            self.assertEqual(st, 303, msg=hdrs.get("Location"))
            self.assertIn("msg=", hdrs["Location"])
        st, _, html = _req(self.base, f"/validation/tasks/{task_id}")
        self.assertIn("买家愿推进", html)
        self.assertIn("ne-q", html)

        # 7. 首页下钻 / 复盘：指标反映通过验证；A6 与冻结批次页面可达
        st, _, html = _req(self.base, "/overview/drilldown/validated?mode=simulated")
        self.assertEqual(st, 200)
        self.assertIn("ne-adv", html)
        st, _, html = _req(self.base, "/review/a6")
        self.assertEqual(st, 200)
        self.assertIn("5/100（5.0%）", html)
        self.assertIn("2/5（40.0%）", html)
        st, _, html = _req(self.base, "/review/frozen/web-demo")
        self.assertEqual(st, 200)
        self.assertIn("冻结成员明细", html)

        # 8. W5：实施（经主线 POST，带同源头）→ 交付 → 维护 → 实际收益 → 复盘
        opp = __import__("urllib.parse", fromlist=["quote"]).quote(canon["opportunity_key"], safe="")
        form = {"data_class": "simulated", "scout_id": scout["scout_id"], "version_id": run["version_id"],
                "owner": "ops-deliv", "confirmed_scope": "首批 200 件", "planned_delivery_date": "2026-12-28",
                "assessment_id": w3["assessment_id"], "recorded_by": "ops-lead", "at": "2026-12-02T09:00:00Z"}
        st, hdrs, _ = _req(self.base, f"/opportunities/{opp}/implementation/start", method="POST", data=form)
        self.assertEqual(st, 303)
        self.assertIn("msg=", hdrs["Location"], msg=hdrs["Location"])
        st, hdrs, _ = _req(
            self.base, f"/opportunities/{opp}/delivery/record", method="POST",
            data={"data_class": "simulated", "deliverables": "200 件", "actual_delivery_date": "2026-12-20",
                  "acceptance_result": "accepted", "acceptance_evidence_ref": "pod://ne-1",
                  "recorded_by": "ops-deliv", "at": "2026-12-20T16:00:00Z"},
        )
        self.assertIn("msg=", hdrs["Location"], msg=hdrs["Location"])
        st, hdrs, _ = _req(
            self.base, f"/opportunities/{opp}/maintenance/enter", method="POST",
            data={"data_class": "simulated", "maintenance_owner": "ops-account",
                  "next_followup_at": "2027-01-15T09:00:00Z", "service_note": "跟进复购",
                  "recorded_by": "ops-lead", "at": "2026-12-21T09:00:00Z"},
        )
        self.assertIn("msg=", hdrs["Location"], msg=hdrs["Location"])
        bd = w3["result"]["cost_breakdown"]
        act = dict(bd["items"])
        act["freight_cost"] = bd["items"]["freight_cost"] + 260.0
        st, hdrs, _ = _req(
            self.base, f"/opportunities/{opp}/actuals/record", method="POST",
            data={
                "data_class": "simulated", "scope": "primary", "currency": w3["currency"], "period": w3["period"],
                "revenue": str(bd["revenue"] + 400), "labor_hours": str(bd["labor_hours"]),
                "evidence_ref": "ledger://ne-actual", "recorded_by": "ops-fin",
                "qty.buyer_quantity": str(bd["quantities"]["buyer_quantity"]),
                "qty.sellable": str(bd["quantities"]["sellable"]),
                "qty.purchase_quantity": str(bd["quantities"]["purchase_quantity"]),
                "qty.leftover_not_counted": str(bd["quantities"]["leftover_not_counted"]),
                **{f"item.{k}": str(v) for k, v in act.items()},
            },
        )
        self.assertIn("msg=", hdrs["Location"], msg=hdrs["Location"])

        # 9. 跟进页：验收凭据、冻结指纹、逐项差额、归因解释
        st, _, html = _req(self.base, f"/opportunities/{opp}/followup?data_class=simulated")
        self.assertEqual(st, 200)
        self.assertIn("pod://ne-1", html)
        self.assertIn(w3["snapshot_sha256"][:16], html)
        self.assertIn("逐项勾稽一致", html)
        self.assertIn("差额已全部解释", html)
        self.assertIn("跨境运费", html)
        # 运行商机整合页同样可见
        st, _, html = _req(self.base, f"{item_url}/follow")
        self.assertIn("维护中", html)
        self.assertIn("实际收益 vs 实施时采用估算", html)

    def test_normal_entry_authorization_revoked_zeroes_homepage_and_drilldown(self):
        """正式入口：撤掉授权主体（policy 仍 allowed）后，首页与下钻对历史成功运行零读；恢复后读数回来。"""

        scout, run = self._run_procurement()
        n_items = len([it for it in run["items"]])
        src = self.wb.get_source("find-tender-replay")

        def read():
            st, _, home = _req(self.base, "/scouts?mode=simulated")
            self.assertEqual(st, 200)
            st2, _, dd = _req(self.base, "/overview/drilldown/discovered?mode=simulated")
            self.assertEqual(st2, 200)
            return home, dd

        home, dd = read()
        self.assertIn("kpi-num", home)
        self.assertNotIn("共 0 条", dd)

        self.wb.update_source("find-tender-replay", auth_subject="")
        home, dd = read()
        self.assertIn("共 0 条", dd)           # 下钻零读
        self.assertIn("暂无记录", dd)
        ov = self.fs.overview_metrics(data_class="simulated")
        self.assertEqual(ov["stats"]["discovered"], 0)
        self.assertEqual(ov["stats"]["active_scouts"], 0)
        self.assertEqual(ov["stats"]["total_scouts"], 1)  # Scout 仍计入总数

        # 该 Scout 再运行被阻断（零取数）
        r2 = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual(r2["status"], "blocked")
        self.assertEqual(self.fs.overview_metrics(data_class="simulated")["stats"]["discovered"], 0)

        self.wb.update_source("find-tender-replay", auth_subject=src["auth_subject"])
        home, dd = read()
        self.assertNotIn("共 0 条", dd)
        self.assertEqual(self.fs.overview_metrics(data_class="simulated")["stats"]["discovered"], n_items)


if __name__ == "__main__":
    unittest.main()
