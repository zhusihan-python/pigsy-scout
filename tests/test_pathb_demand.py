"""路径 B · 单条需求复核：建立、去重、归档不进 KPI、收益估算与幂等转入验证（合成 YouTube 响应）。"""

from __future__ import annotations

import json
import re
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import urllib.parse

from pigsy_scout import pathb_demand, pathb_demand_ui, web, webstore, workbench
from tests.test_youtube_discovery import _sample_opener, _write_key

HOST = "127.0.0.1:8931"
HEADERS = {"Origin": f"http://{HOST}", "Content-Type": "application/x-www-form-urlencoded"}


def _one(raw, default=""):
    if isinstance(raw, (list, tuple)):
        return raw[0] if raw else default
    return default if raw is None else str(raw)


def _fresh_app(tmp: Path):
    """独立的合成 YouTube 运行环境（每次一套新库），返回 (wb, app, run_id)。"""

    wb = workbench.WorkbenchStore(
        tmp / "wb.sqlite", Path(__file__).resolve().parent.parent,
        youtube_api_key_file=_write_key(tmp), youtube_opener=_sample_opener(),
    )
    store = webstore.Store(Path(__file__).resolve().parent.parent / "fixtures" / "web-demo", "replay")
    store.startup()
    app = web.App(store, workbench=wb)
    raw = urllib.parse.urlencode({
        "path_type": "creator", "name": "并发测试", "source_id": "youtube-public-api",
        "purpose": "creator_scouting", "yt_fields_present": "1", "yt_query": "DIY jig",
        "yt_channel_country": "US", "yt_followers_min": "10000", "yt_followers_max": "100000", "yt_max_pages": "1",
    }).encode("utf-8")
    assert app.post("/scouts", HOST, raw, HEADERS)[0] == 303
    run = wb.start_run(wb.list_scouts()[0]["scout_id"], trigger_kind="manual", sync=True)
    return wb, app, run["run_id"]


class ForwardAtomicityTests(unittest.TestCase):
    """forward 与归档 / 编辑串行化：同一 SQLite 事务，崩溃可恢复，同一提交重试幂等。"""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.wb, self.app, self.run_id = _fresh_app(self.tmp)
        self.svc = pathb_demand_ui._service(self.app)

    def tearDown(self):
        self.wb.close()
        self._td.cleanup()

    def _demand(self, **extra):
        form = {
            "run_id": self.run_id, "item_key": "youtube:UC-HIT-01", "video_id": "vid-hit-1", "title": "并发需求",
            "need_text": "受众想要量产版夹具", "existing_supply": "自制", "our_value": "批量加工", "payer": "@synthetic",
            "deliverable": "夹具 300 套", "signal_type": "diy", "signal_count": "1", "signal_observed_at": "2026-11-20",
            "reason": "先估算再决定", "simulated": "1",
        }
        form.update(extra)
        return self.svc.create(form)[0]

    def _model_form(self, **extra):
        data = {
            "m_creator_quantity": "300", "m_supplier_moq": "100", "m_creator_price_per_unit": "25",
            "m_verify_hours": "6", "m_supply_fit": "strong", "m_collection_days": "30",
            "commercial_use": "allowed", "commercial_evidence": "模拟：与博主的邮件记录 sim-mail-01",
        }
        data.update(extra)
        return data

    def _task_count(self):
        return len(self.app.follow_router.follow_store.list_tasks(status="all"))

    def test_concurrent_archive_and_forward_never_leaves_half_state(self):
        for round_no in range(6):
            with self.subTest(round=round_no):
                d = self._demand(title=f"并发需求 {round_no}")
                self.svc.assess(d["demand_id"], self._model_form())
                page_version = self.svc.demands.get(d["demand_id"])["version"]
                barrier = threading.Barrier(8)
                outcomes: list = []

                def attempt(action):
                    barrier.wait()
                    try:
                        if action == "archive":
                            self.svc.archive(d["demand_id"], "并发归档", expected_version=page_version)
                        else:
                            self.svc.forward(d["demand_id"], owner="ops", question="并发转入？",
                                             expected_version=page_version)
                        outcomes.append((action, "ok"))
                    except pathb_demand.DemandStale:
                        outcomes.append((action, "stale"))
                    except pathb_demand.DemandError as exc:
                        # 排队后读到最新行：归档已先提交，转入被拒（提示“已归档”而非“版本过期”）
                        outcomes.append((action, "rejected" if "已归档" in str(exc) else repr(exc)))
                    except Exception as exc:  # noqa: BLE001 - 任何其他异常都算失败
                        outcomes.append((action, repr(exc)))

                threads = [threading.Thread(target=attempt, args=("archive" if i % 2 else "forward",))
                           for i in range(8)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                self.assertEqual([o for o in outcomes if o[1] not in ("ok", "stale", "rejected")], [], outcomes)
                final = self.svc.demands.get(d["demand_id"])
                tasks = [t for t in self.app.follow_router.follow_store.list_tasks(status="all")
                         if (t.get("link") or {}).get("item_key") == "youtube:UC-HIT-01"
                         and (t.get("link") or {}).get("title") == f"并发需求 {round_no}"]
                if final["status"] == "archived":
                    self.assertEqual(tasks, [], f"已归档的需求不得留有任务：{outcomes}")
                    self.assertIsNone(final["task_id"])
                    self.assertEqual(final["reason"], "并发归档")
                else:
                    self.assertEqual(final["status"], "forwarded", outcomes)
                    self.assertEqual(len(tasks), 1, outcomes)
                    self.assertEqual(tasks[0]["task_id"], final["task_id"])
                self.assertLessEqual(sum(1 for o in outcomes if o[1] == "ok"), 2, outcomes)

    def test_concurrent_edit_and_forward_use_latest_assessment(self):
        d = self._demand()
        self.svc.assess(d["demand_id"], self._model_form())
        page_version = self.svc.demands.get(d["demand_id"])["version"]
        barrier = threading.Barrier(2)
        outcomes: list = []

        def attempt(action):
            barrier.wait()
            try:
                if action == "edit":
                    self.svc.edit(d["demand_id"], {
                        "need_text": "改写后的需求", "existing_supply": "自制", "our_value": "批量加工", "payer": "@synthetic",
                        "deliverable": "夹具 900 套", "reason": "先估算再决定", "signal_type": "diy", "signal_count": "2",
                        "signal_observed_at": "2026-11-20", "version": str(page_version),
                    })
                else:
                    self.svc.forward(d["demand_id"], owner="ops", question="并发转入？", expected_version=page_version)
                outcomes.append((action, "ok"))
            except pathb_demand.DemandStale:
                outcomes.append((action, "stale"))
            except pathb_demand.DemandError as exc:
                outcomes.append((action, str(exc)))

        threads = [threading.Thread(target=attempt, args=(a,)) for a in ("edit", "forward")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        final = self.svc.demands.get(d["demand_id"])
        if any(o == ("edit", "ok") for o in outcomes):
            # 编辑生效：旧估算失效，不能凭它转入
            self.assertNotEqual(final["status"], "forwarded", outcomes)
            self.assertIsNone(final["assessment_id"])
            self.assertEqual(self._task_count(), 0)
        else:
            self.assertEqual(final["status"], "forwarded", outcomes)
            self.assertEqual(self._task_count(), 1)



class PathBDemandTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.project_dir = Path(__file__).resolve().parent.parent
        self.opener = _sample_opener()
        self.wb = workbench.WorkbenchStore(
            self.tmp / "wb.sqlite", self.project_dir,
            youtube_api_key_file=_write_key(self.tmp), youtube_opener=self.opener,
        )
        store = webstore.Store(self.project_dir / "fixtures" / "web-demo", "replay")
        store.startup()
        self.app = web.App(store, workbench=self.wb)
        self.svc = pathb_demand_ui._service(self.app)
        status, _, _ = self.post("/scouts", {
            "path_type": "creator", "name": "单条需求复核测试", "source_id": "youtube-public-api",
            "purpose": "creator_scouting", "yt_fields_present": "1", "yt_query": "DIY jig",
            "yt_channel_country": "US", "yt_followers_min": "10000", "yt_followers_max": "100000", "yt_max_pages": "1",
        })
        self.assertEqual(status, 303)
        self.scout_id = self.wb.list_scouts()[0]["scout_id"]
        self.run = self.wb.start_run(self.scout_id, trigger_kind="manual", sync=True)
        self.assertEqual(self.run["status"], "succeeded")
        self.run_id = self.run["run_id"]
        self.item_key = "youtube:UC-HIT-01"

    def tearDown(self):
        self.wb.close()
        self._td.cleanup()

    def post(self, path: str, data: dict):
        raw = urllib.parse.urlencode(data, doseq=True).encode("utf-8")
        return self.app.post(path, HOST, raw, HEADERS)

    def form(self, video_id="vid-hit-1", title="T 夹具", **extra) -> dict:
        data = {
            "run_id": self.run_id, "item_key": self.item_key, "video_id": video_id, "title": title,
            "need_text": "受众想要量产版 T 夹具", "existing_supply": "自制或市售金属夹具",
            "our_value": "提供批量加工的硬木版本", "payer": "@synthetic_hit_maker", "deliverable": "T 夹具 300 套",
            "signal_type": "purchase_request", "signal_count": "3", "signal_observed_at": "2026-11-20",
            "reason": "视频 2:10 处受众留言求购；先待核实",
        }
        data.update(extra)
        return data

    def model_form(self, **extra) -> dict:
        data = {
            "m_creator_quantity": "300", "m_supplier_moq": "100", "m_creator_price_per_unit": "25",
            "m_verify_hours": "6", "m_supply_fit": "strong", "m_collection_days": "30", "reason": "x",
            "commercial_use": "allowed", "commercial_evidence": "模拟：与博主的邮件记录 sim-mail-01",
        }
        data.update(extra)
        return data

    def task_count(self) -> int:
        return len(self.app.follow_router.follow_store.list_tasks(status="all"))

    # ------------------------------------------------------------ P0

    def test_create_is_idempotent_and_same_creator_demands_are_independent(self):
        d1, created = self.svc.create(self.form())
        self.assertTrue(created)
        self.assertEqual(d1["status"], "verify")
        self.assertEqual(d1["data_class"], "operational")
        again, created2 = self.svc.create(self.form())
        self.assertFalse(created2)
        self.assertEqual(again["demand_id"], d1["demand_id"])
        # 同一博主、同一视频、不同产品 → 独立需求
        d2, created3 = self.svc.create(self.form(title="推杆比例尺"))
        self.assertTrue(created3)
        self.assertNotEqual(d2["demand_id"], d1["demand_id"])
        # 同一博主、不同视频 → 独立需求
        d3, _ = self.svc.create(self.form(video_id="vid-hit-2", title="T 夹具"))
        self.assertNotEqual(d3["demand_id"], d1["demand_id"])
        self.assertEqual(len(self.svc.demands.list()), 3)
        self.assertEqual(d1["source"]["snapshot_id"], self.run["summary"]["snapshot_id"])
        self.assertEqual(d1["decision_log"][0]["action"], "create")

    def test_create_rejects_unmatched_video_and_missing_fields(self):
        with self.assertRaisesRegex(pathb_demand.DemandError, "没有"):
            self.svc.create(self.form(video_id="vid-not-in-item"))
        for missing in ("need_text", "existing_supply", "our_value", "reason", "payer"):
            form = self.form()
            form[missing] = ""
            with self.assertRaises(pathb_demand.DemandError, msg=missing):
                self.svc.create(form)
        with self.assertRaises(pathb_demand.DemandError):
            self.svc.create(self.form(signal_observed_at="2026/11/20"))

    def test_archive_keeps_reason_and_never_enters_followup_or_kpi(self):
        follow = self.app.follow_router.follow_store
        before = follow.overview_metrics(data_class="operational")["stats"]
        d, _ = self.svc.create(self.form())
        with self.assertRaisesRegex(pathb_demand.DemandError, "归档必须填写原因"):
            self.svc.archive(d["demand_id"], "")
        archived = self.svc.archive(d["demand_id"], "仅会员可下载的图纸，无付费需求迹象")
        self.assertEqual(archived["status"], "archived")
        self.assertEqual(archived["reason"], "仅会员可下载的图纸，无付费需求迹象")
        self.assertEqual(archived["decision_log"][-1]["action"], "archive")
        # 幂等：同理由重复归档不新增日志
        self.svc.archive(d["demand_id"], "仅会员可下载的图纸，无付费需求迹象")
        self.assertEqual(len(self.svc.demands.get(d["demand_id"])["decision_log"]), 2)
        self.assertEqual(self.svc.demands.list(status="verify"), [])
        self.assertEqual(self.task_count(), 0)
        self.assertEqual(follow.list_tasks(status="all"), [])
        self.assertEqual(self.app.assess_router.store.list_assessments(), [])
        after = follow.overview_metrics(data_class="operational")["stats"]
        self.assertEqual(before, after)
        with self.assertRaises(pathb_demand.DemandError):
            self.svc.assess(d["demand_id"], self.model_form())
        reopened = self.svc.reopen(d["demand_id"], "发现新的求购评论")
        self.assertEqual(reopened["status"], "verify")
        with self.assertRaises(pathb_demand.DemandError):
            self.svc.reopen(d["demand_id"], "再次恢复")

    def test_forward_requires_assessment_then_is_idempotent(self):
        d, _ = self.svc.create(self.form(simulated="1"))
        self.assertEqual(d["data_class"], "simulated")
        with self.assertRaisesRegex(pathb_demand.DemandError, "收益估算"):
            self.svc.forward(d["demand_id"], owner="ops", question="是否愿意付费？")
        assessed = self.svc.assess(d["demand_id"], self.model_form())
        self.assertTrue(assessed["assessment_id"])
        assessment = self.app.assess_router.store.get_assessment(assessed["assessment_id"])
        self.assertEqual(assessment["data_class"], "simulated")
        self.assertEqual(assessment["result"]["gate"]["status"], "pass")
        self.assertTrue(assessment["result"]["coarse_pass"], assessment["result"]["coarse"])
        self.assertEqual(assessment["result"]["stage"], "demo")
        self.assertFalse(assessment["candidate"]["commitment"]["purchase_intent_confirmed"])
        # 公开评论不是买家确认：需求信号出处不得写成确认
        for block in (assessment["candidate"]["commitment"], assessment["candidate"]["demand"]):
            self.assertTrue(block["source"].startswith("模拟："))

        forwarded, created = self.svc.forward(d["demand_id"], owner="ops", question="受众是否愿意付费？")
        self.assertTrue(created)
        self.assertEqual(forwarded["status"], "forwarded")
        self.assertIsNotNone(forwarded["task_id"])
        again, created2 = self.svc.forward(d["demand_id"], owner="ops", question="受众是否愿意付费？")
        self.assertFalse(created2)
        self.assertEqual(again["task_id"], forwarded["task_id"])
        self.assertEqual(self.task_count(), 1)
        self.assertEqual(len(self.app.assess_router.store.list_assessments()), 1)
        task = self.app.follow_router.follow_store.get_task(forwarded["task_id"])
        self.assertEqual(task["kind"], "demo")
        self.assertEqual(task["data_class"], "simulated")
        self.assertEqual(task["outcome"], "pending")
        self.assertEqual(task["opportunity_key"], forwarded["opportunity_key"])
        self.assertEqual(task["link"]["item_key"], self.item_key)
        self.assertEqual(task["link"]["run_id"], self.run_id)
        with self.assertRaises(pathb_demand.DemandError):
            self.svc.archive(d["demand_id"], "转入后不能在此归档")

    def test_collection_licence_is_not_commercial_licence(self):
        d, _ = self.svc.create(self.form())
        # 数据源只登记了采集用途；运营未逐条登记商业评估授权 → 门禁待核实，不能转入
        assessed = self.svc.assess(d["demand_id"], self.model_form(commercial_use="unknown", commercial_evidence=""))
        assessment = self.app.assess_router.store.get_assessment(assessed["assessment_id"])
        self.assertEqual(assessment["result"]["gate"]["status"], "verify")
        with self.assertRaisesRegex(pathb_demand.DemandError, "门禁"):
            self.svc.forward(d["demand_id"], owner="ops", question="是否允许？")
        # 登记为允许但未填出处 → 仍按不明处理
        assessed = self.svc.assess(d["demand_id"], self.model_form(commercial_evidence=""))
        self.assertEqual(
            self.app.assess_router.store.get_assessment(assessed["assessment_id"])["result"]["gate"]["status"], "verify")
        # 数据源当前采集授权被撤回 → 估算门禁阻断，且转入按当前配置复核后拒绝
        assessed = self.svc.assess(d["demand_id"], self.model_form())
        self.assertEqual(
            self.app.assess_router.store.get_assessment(assessed["assessment_id"])["result"]["gate"]["status"], "pass")
        self.wb.update_source("youtube-public-api", usage_policy="forbidden")
        assessed = self.svc.assess(d["demand_id"], self.model_form())
        self.assertEqual(
            self.app.assess_router.store.get_assessment(assessed["assessment_id"])["result"]["gate"]["status"], "blocked")
        self.assertEqual(self.task_count(), 0)
        self.assertEqual(self.svc.demands.get(d["demand_id"])["status"], "verify")

    def test_final_screening_comes_from_run_record(self):
        # 该候选在运行记录里的真实结论是待核实（缺频道国家）：估算门禁随之为待核实，不能转入
        d, _ = self.svc.create(self.form(video_id="vid-miss-country", item_key="youtube:UC-NOCRY-02", simulated="1"))
        assessed = self.svc.assess(d["demand_id"], self.model_form())
        assessment = self.app.assess_router.store.get_assessment(assessed["assessment_id"])
        self.assertEqual(assessment["result"]["gate"]["status"], "verify")
        self.assertEqual(assessment["context"]["final_screening"]["final_outcome"], "verify")
        with self.assertRaisesRegex(pathb_demand.DemandError, "门禁"):
            self.svc.forward(d["demand_id"], owner="ops", question="是否允许？")

    def test_edit_and_concurrency_token(self):
        d, _ = self.svc.create(self.form())
        edited = self.svc.edit(d["demand_id"], {**self.form(), "version": str(d["version"]), "our_value": "更新的价值"})
        self.assertEqual(edited["our_value"], "更新的价值")
        self.assertEqual(edited["status"], "verify")
        self.assertEqual(edited["decision_log"][-1]["action"], "edit")
        with self.assertRaises(pathb_demand.DemandStale):
            self.svc.archive(d["demand_id"], "旧页面提交", expected_version=d["version"])
        archived = self.svc.archive(d["demand_id"], "旧页面刷新后提交", expected_version=edited["version"])
        self.assertEqual(archived["reason"], "旧页面刷新后提交")
        self.assertEqual(len(archived["decision_log"]), 3)

    def test_dashboard_counts_forwarded_once_and_archived_zero(self):
        follow = self.app.follow_router.follow_store
        archived, _ = self.svc.create(self.form(simulated="1"))
        self.svc.archive(archived["demand_id"], "无付费需求")
        pending, _ = self.svc.create(self.form(title="推杆比例尺", simulated="1"))
        self.assertEqual(follow.overview_metrics(data_class="simulated")["stats"]["discovered"], 0)

        d, _ = self.svc.create(self.form(title="T 夹具套件", simulated="1"))
        self.svc.assess(d["demand_id"], self.model_form())
        page_version = self.svc.demands.get(d["demand_id"])["version"]  # 运营在估算后的页面上点击转入
        results: list = []
        errors: list = []

        def worker():
            try:
                results.append(self.svc.forward(d["demand_id"], owner="ops", question="愿意付费吗？",
                                                expected_version=page_version))
            except Exception as exc:  # noqa: BLE001 - 并发落败方允许被拒
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(errors), 0, errors)
        # 创建标记归谁取决于谁先提交行更新；不变量是至多一次创建、且只对应一个任务
        self.assertLessEqual(sum(1 for _, created in results if created), 1, results)
        self.assertEqual(len({r[0]["task_id"] for r in results}), 1)
        self.assertEqual(self.task_count(), 1)
        final = self.svc.demands.get(d["demand_id"])
        self.assertEqual(final["status"], "forwarded")
        self.assertEqual(len([x for x in final["decision_log"] if x["action"] == "forward"]), 1)

        ov = follow.overview_metrics(data_class="simulated")
        self.assertEqual(ov["stats"]["discovered"], 1)
        self.assertEqual(ov["stats"]["effective"], 0)  # 转入不是买家确认
        row = ov["drilldown"]["discovered"][0]
        self.assertEqual(row["lead_key"], pathb_demand.demand_scope_key(final))
        self.assertEqual(row["task_ids"], [final["task_id"]])
        self.assertEqual(follow.overview_metrics(data_class="operational")["stats"]["discovered"], 0)
        self.assertIsNone(pending["task_id"])

    def test_expired_snapshot_really_purges_api_text(self):
        d, _ = self.svc.create(self.form(simulated="1"))
        self.svc.assess(d["demand_id"], self.model_form())
        self.wb.purge_expired_youtube_data(now="2099-01-01T00:00:00Z")
        report = self.svc.purge_expired(now="2099-01-01T00:00:00Z")
        self.assertEqual(report["purged"], 1)
        raw = sqlite3.connect(self.tmp / "wb.sqlite")
        try:
            row = raw.execute("SELECT creator_handle, video_title, source_json, api_purged_at, need_text FROM pathb_demands").fetchone()
        finally:
            raw.close()
        self.assertEqual(row[0], "")
        self.assertEqual(row[1], "")
        self.assertNotIn("DIY jig", row[2])
        self.assertEqual(row[3], "2099-01-01T00:00:00Z")
        self.assertEqual(row[4], d["need_text"])  # 运营笔记保留
        self.assertEqual(self.svc.purge_expired(now="2099-01-01T00:00:00Z")["purged"], 0)
        # 接口文本从未写入收益模型：候选只用标识
        saved = self.app.assess_router.store.list_assessments()[0]["candidate"]
        self.assertEqual(saved["creator"]["handle"], self.item_key)
        self.assertNotIn("Synthetic", json.dumps(saved, ensure_ascii=False))
        with self.assertRaisesRegex(pathb_demand.DemandError, "到期"):
            self.svc.create(self.form(title="清理后新建"))
        with self.assertRaisesRegex(pathb_demand.DemandError, "到期"):
            self.svc.assess(d["demand_id"], self.model_form())

    def test_simulated_and_real_never_share_dedupe_key(self):
        real, _ = self.svc.create(self.form())
        sim, created = self.svc.create(self.form(simulated="1"))
        self.assertTrue(created)
        self.assertNotEqual(sim["demand_id"], real["demand_id"])
        self.assertEqual({real["data_class"], sim["data_class"]}, {"operational", "simulated"})

    def test_same_forward_submit_retried_after_commit_is_idempotent(self):
        d, _ = self.svc.create(self.form(simulated="1"))
        self.svc.assess(d["demand_id"], self.model_form())
        page_version = self.svc.demands.get(d["demand_id"])["version"]
        first, created = self.svc.forward(d["demand_id"], owner="ops", question="愿意付费吗？",
                                          expected_version=page_version)
        self.assertTrue(created)
        # 同一提交重试：带旧版本号（已过期）与不带版本号都返回原任务，不重建
        retry, created2 = self.svc.forward(d["demand_id"], owner="ops", question="愿意付费吗？",
                                           expected_version=page_version)
        self.assertEqual((retry["task_id"], created2), (first["task_id"], False))
        retry2, created3 = self.svc.forward(d["demand_id"], owner="ops", question="愿意付费吗？")
        self.assertEqual((retry2["task_id"], created3), (first["task_id"], False))
        self.assertEqual(self.task_count(), 1)
        self.assertEqual(len([x for x in retry2["decision_log"] if x["action"] == "forward"]), 1)
        task = self.app.follow_router.follow_store.get_task(first["task_id"])
        self.assertEqual(task["link"]["opportunity_key"], first["opportunity_key"])

    def test_forward_is_crash_atomic_between_task_and_demand(self):
        d, _ = self.svc.create(self.form(simulated="1"))
        self.svc.assess(d["demand_id"], self.model_form())
        page_version = self.svc.demands.get(d["demand_id"])["version"]
        real = self.svc.follow_store.open_validation_task_in_tx

        def crash_after_task(conn, **kwargs):
            real(conn, **kwargs)
            raise RuntimeError("simulated crash after task insert")

        self.svc.follow_store.open_validation_task_in_tx = crash_after_task
        with self.assertRaisesRegex(pathb_demand.DemandError, "simulated crash"):
            self.svc.forward(d["demand_id"], owner="ops", question="愿意付费吗？", expected_version=page_version)
        self.svc.follow_store.open_validation_task_in_tx = real
        # 任务与需求行同成同败：崩溃后既无任务，需求仍在待核实且版本未变
        self.assertEqual(self.task_count(), 0)
        after = self.svc.demands.get(d["demand_id"])
        self.assertEqual((after["status"], after["version"]), ("verify", page_version))
        conn = sqlite3.connect(self.tmp / "wb.sqlite")
        try:
            links = conn.execute("SELECT COUNT(*) FROM webfollow_task_links").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(links, 0)
        # 恢复后用同一提交重试即可完成
        done, created = self.svc.forward(d["demand_id"], owner="ops", question="愿意付费吗？",
                                         expected_version=page_version)
        self.assertTrue(created)
        self.assertEqual(self.task_count(), 1)

    def test_edit_invalidates_previous_assessment(self):
        d, _ = self.svc.create(self.form(simulated="1"))
        assessed = self.svc.assess(d["demand_id"], self.model_form())
        self.assertTrue(assessed["assessment_id"])
        edited = self.svc.edit(d["demand_id"], {**self.form(), "version": str(assessed["version"]),
                                                "deliverable": "T 夹具 500 套"})
        self.assertIsNone(edited["assessment_id"])
        self.assertIn("失效", edited["decision_log"][-1]["reason"])
        with self.assertRaisesRegex(pathb_demand.DemandError, "收益估算"):
            self.svc.forward(d["demand_id"], owner="ops", question="愿意付费吗？",
                             expected_version=edited["version"])
        self.assertEqual(self.task_count(), 0)
        page = self.app.get(f"/demands/{d['demand_id']}", HOST)[2].decode("utf-8")
        self.assertNotIn('id="demand-forward"', page)  # 页面不再提供凭旧估算转入的入口
        reassessed = self.svc.assess(d["demand_id"], self.model_form())
        self.assertNotEqual(reassessed["assessment_id"], assessed["assessment_id"])
        done, created = self.svc.forward(d["demand_id"], owner="ops", question="愿意付费吗？",
                                         expected_version=reassessed["version"])
        self.assertTrue(created)

    def _forwarded_sim(self):
        d, _ = self.svc.create(self.form(simulated="1"))
        self.svc.assess(d["demand_id"], self.model_form())
        return self.svc.forward(d["demand_id"], owner="ops", question="愿意付费吗？",
                                expected_version=self.svc.demands.get(d["demand_id"])["version"])[0]

    def test_backlinks_from_assessment_and_task_to_demand(self):
        d = self._forwarded_sim()
        status, _, body = self.app.get(f"/assessments/{d['assessment_id']}", HOST)
        self.assertEqual(status, 200)
        page = body.decode("utf-8")
        self.assertIn('id="demand-backlink"', page)
        self.assertIn(f'href="/demands/{d["demand_id"]}"', page)
        status, _, body = self.app.get(f"/validation/tasks/{d['task_id']}", HOST)
        self.assertEqual(status, 200)
        self.assertIn(f'href="/demands/{d["demand_id"]}"', body.decode("utf-8"))
        # 无关估算 / 任务不显示回链
        self.assertEqual(pathb_demand.backlink_html(self.tmp / "wb.sqlite", opportunity_key="nope|x"), "")
        self.assertEqual(pathb_demand.backlink_html(self.tmp / "wb.sqlite", task_id=999999), "")

    def test_workbench_purge_hook_clears_demand_api_text(self):
        d, _ = self.svc.create(self.form(simulated="1"))
        hooks = self.wb.youtube_purge_hooks
        self.assertTrue(any(h.__name__ == "purge_expired" for h in hooks))
        self.wb.purge_expired_youtube_data(now="2099-01-01T00:00:00Z")
        self.assertEqual(self.wb.run_youtube_purge_hooks(), [])
        shown = self.svc.demands.get(d["demand_id"])
        self.assertTrue(shown["api_purged_at"])  # 无需手动调用需求侧清理
        self.assertEqual(shown["creator_handle"], "")
        self.assertNotIn("Synthetic", shown["video_title"])
        self.assertEqual(shown["need_text"], d["need_text"])

    # ------------------------------------------------------------ 正常入口

    def test_normal_entry_pages_and_posts(self):
        item_url = f"/runs/{self.run_id}/items/{urllib.parse.quote(self.item_key, safe='')}"
        status, _, body = self.app.get(item_url, HOST)
        self.assertEqual(status, 200)
        html = body.decode("utf-8")
        self.assertIn("id=\"demand-entry-links\"", html)
        self.assertIn(f"/demands/new?run_id={self.run_id}", html)
        self.assertIn("vid-hit-1", html)

        status, _, body = self.app.get(
            f"/demands/new?run_id={self.run_id}&item_key={urllib.parse.quote(self.item_key, safe='')}&video_id=vid-hit-1", HOST)
        self.assertEqual(status, 200)
        self.assertIn('id="demand-new"', body.decode("utf-8"))
        status, _, body = self.app.get("/demands/new", HOST)
        self.assertEqual(status, 200)
        self.assertIn("run_id、item_key 与 video_id", body.decode("utf-8"))

        status, _, loc = self.post("/demands", self.form(simulated="1"))
        self.assertEqual(status, 303)
        demand_id = _one(loc).split("/demands/")[1].split("?")[0]
        status, _, body = self.app.get(f"/demands/{demand_id}", HOST)
        self.assertEqual(status, 200)
        detail = body.decode("utf-8")
        self.assertIn("id=\"demand-archive-form\"", detail)
        self.assertIn("模拟案例", detail)
        self.assertIn("路径 B · 单条需求", detail)

        status, _, loc = self.post(f"/demands/{demand_id}/archive", {"reason": ""})
        self.assertEqual(status, 303)
        self.assertIn("err=", _one(loc))
        token = self.svc.demands.get(demand_id)["version"]
        status, _, loc = self.post(f"/demands/{demand_id}/archive", {"reason": "无付费迹象", "version": "999"})
        self.assertIn("err=", _one(loc))
        self.assertEqual(self.svc.demands.get(demand_id)["status"], "verify")
        self.assertIn(f'name="version" value="{token}"', detail)
        self.assertIn('id="demand-edit"', detail)
        # 每个写操作表单都带版本令牌；缺令牌的提交被拒
        forms = re.findall(r'<form method="post" action="/demands/[^"]+"[^>]*>', detail)
        self.assertGreaterEqual(len(forms), 4, forms)
        for form_tag in forms:
            action = re.search(r'action="([^"]+)"', form_tag).group(1)
            self.assertIn(f'action="{action}"', detail.split(form_tag)[0] + form_tag)
        self.assertEqual(detail.count(f'name="version" value="{token}"'), len(forms), (forms, token))
        status, _, loc = self.post(f"/demands/{demand_id}/note", {"reason": "缺令牌的备注"})
        self.assertIn("err=", _one(loc))
        self.assertNotEqual(self.svc.demands.get(demand_id)["reason"], "缺令牌的备注")
        status, _, loc = self.post(f"/demands/{demand_id}/archive", {"reason": "无付费迹象", "version": token})
        self.assertEqual(status, 303)
        status, _, body = self.app.get(f"/demands/{demand_id}", HOST)
        self.assertIn("已归档", body.decode("utf-8"))

        status, _, body = self.app.get("/demands?status=archived", HOST)
        self.assertEqual(status, 200)
        queue = body.decode("utf-8")
        self.assertIn(f'data-demand-row="{demand_id}"', queue)
        status, _, body = self.app.get("/demands?status=verify", HOST)
        self.assertNotIn(f'data-demand-row="{demand_id}"', body.decode("utf-8"))

        # 跨站写入被拒
        raw = urllib.parse.urlencode(self.form(title="跨站")).encode()
        status, _, _ = self.app.post("/demands", HOST, raw, {**HEADERS, "Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(len(self.svc.demands.list()), 1)

    def test_normal_entry_assess_and_forward(self):
        status, _, loc = self.post("/demands", self.form(simulated="1"))
        demand_id = _one(loc).split("/demands/")[1].split("?")[0]
        status, _, body = self.app.get(f"/demands/{demand_id}", HOST)
        html = body.decode("utf-8")
        self.assertIn('id="demand-assess"', html)
        self.assertNotIn('id="demand-forward"', html)  # 未估算前无转入入口
        status, _, loc = self.post(f"/demands/{demand_id}/assess", dict(self.model_form(), version="abc"))
        self.assertIn("err=", _one(loc))  # 缺有效版本号：拒绝
        status, _, loc = self.post(f"/demands/{demand_id}/assess",
                                   dict(self.model_form(), version=str(self.svc.demands.get(demand_id)["version"])))
        self.assertEqual(status, 303, _one(loc))
        self.assertNotIn("err=", _one(loc))
        status, _, body = self.app.get(f"/demands/{demand_id}", HOST)
        html = body.decode("utf-8")
        self.assertIn('id="demand-forward"', html)
        self.assertIn("creator_product", html)
        self.assertIn('name="commercial_use"', html)
        status, _, loc = self.post(f"/demands/{demand_id}/forward", {
            "owner": "ops", "question": "愿意付费吗？", "due_in_days": "5",
            "version": str(self.svc.demands.get(demand_id)["version"])})
        self.assertEqual(status, 303)
        self.assertNotIn("err=", _one(loc))
        d = self.svc.demands.get(demand_id)
        status, _, body = self.app.get(f"/validation/tasks/{d['task_id']}", HOST)
        self.assertEqual(status, 200)
        self.assertIn(self.item_key, body.decode("utf-8"))
        self.assertEqual(self.app.follow_router.follow_store.get_task(d["task_id"])["link"]["title"], d["title"])

    # ------------------------------------------------------------ 展示与回放边界

    # assess 的表单由 self.model_form() 现取（见用例内）
    _WRITE_ACTIONS = (
        ("edit", {"need_text": "回放下改写", "signal_type": "purchase_request", "signal_count": "2",
                  "signal_observed_at": "2026-11-20", "reason": "回放改写"}),
        ("note", {"reason": "回放下备注"}), ("archive", {"reason": "回放下归档"}), ("reopen", {"reason": "回放下恢复"}),
        ("assess", {}), ("forward", {"owner": "ops", "question": "?", "due_in_days": "5"}),
    )

    def test_replay_mode_hides_real_demands_and_refuses_every_write(self):
        real, _ = self.svc.create(self.form(title="真实来源需求"))
        sim, _ = self.svc.create(self.form(video_id="vid-hit-2", title="模拟需求", simulated="1"))
        self.assertEqual((real["data_class"], sim["data_class"]), ("operational", "simulated"))
        handle = real["creator_handle"]
        self.assertTrue(handle and real["video_title"])
        before = self.svc.demands.get(real["demand_id"])
        # 同一个含真实记录的库被 --replay 指到
        self.wb.replay_only = True
        replay_app = web.App(self.app.store, workbench=self.wb)

        def replay_post(path: str, data: dict):
            return replay_app.post(path, HOST, urllib.parse.urlencode(data).encode("utf-8"), HEADERS)

        status, _, body = replay_app.get("/demands", HOST)
        self.assertEqual(status, 200)
        queue = body.decode("utf-8")
        self.assertNotIn(f'data-demand-row="{real["demand_id"]}"', queue)
        self.assertNotIn("真实来源需求", queue)
        self.assertNotIn(handle, queue)
        self.assertNotIn(real["video_title"], queue)
        status, _, body = replay_app.get("/demands?status=verify", HOST)
        self.assertNotIn("真实来源需求", body.decode("utf-8"))
        status, _, body = replay_app.get(f"/demands/{real['demand_id']}", HOST)
        self.assertEqual(status, 200)
        detail = body.decode("utf-8")
        self.assertIn("记录不存在", detail)
        for text in (handle, real["video_title"], real["title"], real["need_text"], real["reason"]):
            self.assertNotIn(text, detail)

        for action, extra in self._WRITE_ACTIONS:
            if action == "assess":
                extra = self.model_form()
            with self.subTest(action=action):
                status, _, loc = replay_post(
                    f"/demands/{real['demand_id']}/{action}", dict(extra, version=str(before["version"])))
                self.assertEqual(status, 303)
                self.assertIn("err=", _one(loc))
                self.assertIn("回放", urllib.parse.unquote(_one(loc)))
        status, _, body = replay_post("/demands", self.form(title="回放下新建"))
        self.assertEqual(status, 200)  # 既有行为：来源不可核对时回到表单页并说明原因
        self.assertIn("回放", body.decode("utf-8"))
        self.assertEqual(self.svc.demands.get(real["demand_id"]), before)
        self.assertEqual(len(self.svc.demands.list()), 2)
        self.assertEqual(self.task_count(), 0)

        # 模拟样例在回放下保留用于演示，但缓存的接口原文同样不展示；本地运营信息可追溯
        masked = self.svc.for_display(sim)
        self.assertEqual(masked["creator_handle"], "")
        self.assertEqual(masked["video_title"], "")
        self.assertNotIn("query", masked["source"])
        self.assertEqual(masked["need_text"], sim["need_text"])
        status, _, body = replay_app.get("/demands", HOST)
        queue = body.decode("utf-8")
        self.assertIn(f'data-demand-row="{sim["demand_id"]}"', queue)
        self.assertIn("模拟需求", queue)
        self.assertNotIn(sim["creator_handle"], queue)
        self.assertNotIn(sim["video_title"], queue)
        status, _, body = replay_app.get(f"/demands/{sim['demand_id']}", HOST)
        detail = body.decode("utf-8")
        self.assertIn("id=\"demand-detail\"", detail)
        self.assertIn(sim["title"], detail)
        self.assertIn(sim["reason"], detail)
        self.assertIn("纯回放模式", detail)
        self.assertNotIn(sim["creator_handle"], detail)
        self.assertNotIn(sim["video_title"], detail)
        self.assertNotIn("DIY jig", detail)

    def test_revoked_source_authorization_withholds_cached_api_text(self):
        demand, _ = self.svc.create(self.form(title="授权撤回后的需求"))
        self.assertIn(demand["creator_handle"], self.app.get(f"/demands/{demand['demand_id']}", HOST)[2].decode())
        self.wb.update_source("youtube-public-api", usage_policy="forbidden")
        self.assertTrue(self.wb.get_run(self.run_id)["summary"]["auth_blocked"])

        for path in ("/demands", f"/demands/{demand['demand_id']}"):
            with self.subTest(path=path):
                status, _, body = self.app.get(path, HOST)
                self.assertEqual(status, 200)
                html = body.decode("utf-8")
                for text in (demand["creator_handle"], demand["video_title"], "DIY jig"):
                    self.assertNotIn(text, html)
                self.assertIn("来源授权已撤回", html)
                if path != "/demands":
                    self.assertIn("接口原文不展示", html)
                self.assertIn(demand["title"], html)  # 本地运营信息照常可追溯
                self.assertIn(demand["item_key"], html)
        detail = self.app.get(f"/demands/{demand['demand_id']}", HOST)[2].decode()
        self.assertIn(demand["need_text"], detail)
        self.assertIn(demand["reason"], detail)
        self.assertIn(demand["video_id"], detail)
        # 读取时屏蔽，不删库：授权恢复后原文重新可见
        raw = sqlite3.connect(self.tmp / "wb.sqlite")
        try:
            row = raw.execute("SELECT creator_handle, video_title, api_purged_at FROM pathb_demands").fetchone()
        finally:
            raw.close()
        self.assertEqual(row, (demand["creator_handle"], demand["video_title"], None))
        self.wb.update_source("youtube-public-api", usage_policy="allowed")
        self.assertFalse(self.wb.get_run(self.run_id)["summary"].get("auth_blocked"))
        self.assertIn(demand["creator_handle"], self.app.get(f"/demands/{demand['demand_id']}", HOST)[2].decode())

    def test_number_rejects_nan_and_infinity(self):
        for raw in ("nan", "NaN", "inf", "-Infinity", "1e999"):
            with self.subTest(raw=raw), self.assertRaisesRegex(pathb_demand.DemandError, "有限"):
                pathb_demand._number(raw, "单件生产成本")
        self.assertEqual(pathb_demand._number("1,250.5", "数量"), 1250.5)
        self.assertEqual(pathb_demand._number("1e3", "数量"), 1000.0)
        self.assertEqual(pathb_demand._number("", "数量"), None)
        with self.assertRaisesRegex(pathb_demand.DemandError, "须为"):  # 整数路径同样拒绝
            self.svc.create(self.form(signal_count="nan"))
        self.assertEqual(self.svc.demands.list(), [])


if __name__ == "__main__":
    unittest.main()
