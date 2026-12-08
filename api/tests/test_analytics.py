"""M8-A 工作台只读数据分析（GET /api/v1/admin/analytics）后端验收测试。

全部在临时隔离目录 + 录制/合成离线样本上运行，零外联、不动运营库与现有服务。
覆盖：
- 访问边界与隔离：503 未配置、Host 403、写方法 405、422 非法筛选、空库显式 no_data、与 /api/v1/metrics 独立不串库；
- Scout 效能（A1、A2）：按 Scout 与版本统计采集/定时运行成功/失败/重试、去重商机与运行次数分列、
  跨版本与跨 Scout 去重归属、实时验证九态分区、时间范围与各维度筛选、严格只读不写库、路径脱敏；
- 项目净收益偏差（A4）：实际减预估、首批与补货分列、补货周期基准前缀校验与按实际完整周期分批不互相覆盖、
  同批更新（含同秒 event_seq）、非法周期、C2 失败例复现、混币种分列不相加、
  缺失实际与不可比（基准篡改/币种不符/周期不符）单列且未知为 null 不填零、可比样本数与项目回跳定位。
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import tempfile
import unittest
import unittest.mock
import urllib.parse
from pathlib import Path

from api import admin as admin_mod
from api.app import create_app
from api.tests import replay_seed as seed
from api.tests import synthetic
from api.tests.support import Server
from api.tests.test_admin import AdminServer, make_admin_config
from api.tests.test_projects import ProjectCase
from pigsy_scout import webfollow, webfollow_w5, workbench as workbench_mod

ANALYTICS_PATH = "/api/v1/admin/analytics"


def _query(path: str, **params) -> str:
    clean = {k: v for k, v in params.items() if v is not None}
    return f"{path}?{urllib.parse.urlencode(clean)}" if clean else path


def _db_fingerprint(db_path: Path) -> tuple[int, dict[str, int]]:
    """读取 SQLite data_version 与所有业务/管理表行数（只读连接），用于证明接口调用零写入。"""

    with contextlib.closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        data_version = int(conn.execute("PRAGMA data_version").fetchone()[0])
        tables = sorted(
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        )
        counts = {t: int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]) for t in tables}
    return data_version, counts


class AnalyticsGuardAndIsolationTest(unittest.TestCase):
    """访问边界、只读方法约束、422 筛选校验、空工作台、与冻结报告严格独立。"""

    def test_without_admin_config_returns_503_and_error_envelope(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-m8-no-admin-") as raw:
            tmp = Path(raw)
            srv = AdminServer(tmp, admin_config=None)
            try:
                status, body = srv.req("GET", ANALYTICS_PATH)
                self.assertEqual(status, 503)
                self.assertEqual(body["error"]["code"], "admin_not_configured")
                self.assertEqual(sorted(body["error"]), ["code", "message", "request_id"])
                self.assertTrue(body["error"]["request_id"])
                # M3 演示与真实未配置行为不受影响
                self.assertEqual(srv.req("GET", "/api/v1/overview?mode=demo")[0], 200)
                m_status, m_body = srv.req("GET", "/api/v1/metrics?mode=real")
                self.assertEqual((m_status, m_body["error"]["code"]), (503, "real_not_configured"))
            finally:
                srv.stop()

    def test_guard_host_403_write_405_and_empty_workbench(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-m8-empty-") as raw:
            tmp = Path(raw)
            cfg = make_admin_config(tmp)
            srv = AdminServer(tmp, cfg)
            try:
                status, cap = srv.req("GET", "/api/v1/admin/capability")
                self.assertEqual(status, 200)
                srv.token = cap["data"]["csrf_token"]

                # 非回环 Host 拒绝
                status, body = srv.req("GET", ANALYTICS_PATH, host="evil.example:8801")
                self.assertEqual((status, body["error"]["code"]), (403, "host_not_allowed"))

                # 仅 GET，写方法一律 405
                for method in ("POST", "PUT", "DELETE"):
                    status, body = srv.req(method, ANALYTICS_PATH, {})
                    self.assertEqual((status, body["error"]["code"]), (405, "method_not_allowed"), method)

                # 空工作台：显式零值与 no_data，不伪造比率
                status, body = srv.req("GET", ANALYTICS_PATH)
                self.assertEqual(status, 200, body)
                self.assertEqual(body["meta"]["mode"], "admin")
                data = body["data"]
                self.assertEqual(data["source_kind"], "workbench")
                self.assertTrue(data["replay_only"])
                self.assertIn("不替代", data["realtime_notice"])
                self.assertEqual(data["scouts"]["items"], [])
                self.assertEqual(data["scouts"]["summary"]["total_scouts"], 0)
                self.assertEqual(data["scouts"]["summary"]["deduplicated_opportunities"], 0)
                self.assertEqual(data["scouts"]["summary"]["runs"]["success_rate"], {
                    "numerator": 0, "denominator": 0, "rate": None, "state": "no_data",
                })
                self.assertEqual(data["projects"]["groups"], [])
                self.assertEqual(data["projects"]["summary"]["comparable_samples"], 0)
                self.assertEqual(data["projects"]["summary"]["total_projects"], 0)

                # 非法筛选参数一律 422
                for bad_query, code in (
                    (_query(ANALYTICS_PATH, scout_id="no-such-scout"), "scout_unknown"),
                    (_query(ANALYTICS_PATH, version_id="no-such-version"), "version_unknown"),
                    (_query(ANALYTICS_PATH, window_from="2026-12-01"), "invalid_parameter"),
                    (_query(ANALYTICS_PATH, window_from="2026-12-09T00:00:00Z", window_to="2026-12-01T00:00:00Z"),
                     "invalid_parameter"),
                    (_query(ANALYTICS_PATH, data_class="bogus"), "invalid_parameter"),
                    (_query(ANALYTICS_PATH, scope="bogus"), "invalid_parameter"),
                    (_query(ANALYTICS_PATH, path_type="bogus"), "invalid_parameter"),
                ):
                    st, err = srv.req("GET", bad_query)
                    self.assertEqual((st, err["error"]["code"]), (422, code), bad_query)
            finally:
                srv.stop()

    def test_workbench_and_frozen_metrics_are_completely_independent(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-m8-indep-") as raw:
            tmp = Path(raw)
            real_dir = tmp / "real"
            real_dir.mkdir()
            snap, batch_db = synthetic.build_batch(
                real_dir, "m8op", cutoff=synthetic.MATURE_CUTOFF, count=5, with_tasks=True
            )
            real_cfg = real_dir / "real.json"
            real_cfg.write_text(json.dumps({
                "batches": [{"id": "m8op", "label": "M8 冻结批", "snapshot": snap.name, "db": batch_db.name}],
            }, ensure_ascii=False), encoding="utf-8")

            admin_dir = tmp / "admin"
            admin_dir.mkdir()
            admin_cfg = make_admin_config(admin_dir, workbench_db="wb.sqlite")

            app = create_app(dist_dir=tmp / "dist", real_config=real_cfg, admin_config=admin_cfg)
            server = Server(dist=tmp / "dist", app=app).start()
            try:
                # 仅在管理工作台建一个模拟 Scout 并运行一次
                wb = app.state.admin.wb
                run = seed.run_scout(
                    wb, name="独立工作台模拟探测", path_type="procurement",
                    source_id="find-tender-replay", observed_at="2026-12-05T08:00:00Z",
                )
                self.assertEqual(run["status"], "succeeded")

                # 1) 工作台分析只含工作台数据，不含冻结批 m8op
                st_a, raw_a = server.raw(ANALYTICS_PATH)[0], server.raw(ANALYTICS_PATH)[2]
                self.assertEqual(st_a, 200)
                body_a = json.loads(raw_a)
                self.assertEqual(body_a["meta"]["mode"], "admin")
                self.assertEqual(body_a["data"]["source_kind"], "workbench")
                self.assertEqual(body_a["data"]["scouts"]["summary"]["total_scouts"], 1)
                self.assertNotIn("m8op", raw_a.decode("utf-8"))

                # 2) 冻结指标只含冻结批 m8op，不含工作台模拟 Scout
                st_m, _, raw_m = server.raw("/api/v1/metrics?mode=real")
                self.assertEqual(st_m, 200)
                body_m = json.loads(raw_m)
                self.assertEqual(body_m["meta"]["mode"], "real")
                self.assertEqual(body_m["data"]["data_origin"], "operational")
                self.assertEqual([b["batch_id"] for b in body_m["data"]["batches"]], ["m8op"])
                self.assertNotIn("独立工作台模拟探测", raw_m.decode("utf-8"))
                self.assertNotIn(run["run_id"], raw_m.decode("utf-8"))
            finally:
                server.stop()


class ScoutEfficacyTest(unittest.TestCase):
    """A1、A2：Scout 与版本运行成功/失败/重试、去重商机、跨 Scout 归属、实时验证九态、时间范围、只读与脱敏。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-m8-scout-")
        cls.tmp = Path(cls._tmp.name)
        cls.cfg = make_admin_config(cls.tmp)
        cls.srv = AdminServer(cls.tmp, cls.cfg)
        cls.admin = cls.srv.admin
        cls.wb = cls.admin.wb
        cls.center = cls.admin.opportunities
        cls.fs = cls.center.fs

        # Scout A1（路径 A 采购）：v1 成功运行（T1）+ 失败运行 + 重试运行；v2 改规则后重跑同一批（T2 > T1）
        cfg_a1 = workbench_mod.default_scout_config("procurement", "find-tender-replay")
        cls.scout_a1 = cls.wb.create_scout(
            name="采购主探测 A1", path_type="procurement", config=cfg_a1, change_note="v1 初始"
        )
        cls.wb.set_scout_status(cls.scout_a1["scout_id"], "enabled")
        cls.v1_a1 = cls.scout_a1["latest_version_id"]

        # 第一次成功运行（最早入池 T1）
        cls.run_a1_v1_ok = cls.wb.start_run(
            cls.scout_a1["scout_id"], sync=True,
            observed_at="2026-12-01T08:00:00Z", evaluated_at="2026-12-01T08:00:00Z",
        )
        assert cls.run_a1_v1_ok["status"] == "succeeded", cls.run_a1_v1_ok

        # 构造一条失败运行 + 一条由它重试并成功的运行（证明失败与重跑统计且去重商机不翻倍）
        cls.run_a1_v1_fail = cls.wb.start_run(
            cls.scout_a1["scout_id"], sync=True,
            observed_at="2026-12-02T08:00:00Z", evaluated_at="2026-12-02T08:00:00Z",
        )
        with cls.wb._conn() as conn:
            conn.execute(
                "UPDATE runs SET status = 'failed', error_message = '/Users/leak-path/secret.log 网络超时', "
                "items_json = '[]', started_at = '2026-12-02T08:00:00Z', created_at = '2026-12-02T08:00:00Z' "
                "WHERE run_id = ?",
                (cls.run_a1_v1_fail["run_id"],),
            )
            conn.commit()
        cls.run_a1_v1_retry = cls.wb.retry_run(cls.run_a1_v1_fail["run_id"], sync=True)
        assert cls.run_a1_v1_retry["status"] == "succeeded", cls.run_a1_v1_retry
        with cls.wb._conn() as conn:
            conn.execute(
                "UPDATE runs SET started_at = '2026-12-02T09:00:00Z', created_at = '2026-12-02T09:00:00Z', "
                "observed_at = '2026-12-02T09:00:00Z' WHERE run_id = ?",
                (cls.run_a1_v1_retry["run_id"],),
            )
            conn.execute(
                "UPDATE runs SET started_at = '2026-12-01T08:00:00Z', created_at = '2026-12-01T08:00:00Z' "
                "WHERE run_id = ?",
                (cls.run_a1_v1_ok["run_id"],),
            )
            conn.commit()

        # 保存 v2 并运行（跨版本重复发现同一批商机）
        cfg_a1_v2 = json.loads(json.dumps(cfg_a1))
        cfg_a1_v2["screening"] = {**cfg_a1_v2.get("screening", {}), "min_value": 10000}
        sc_a1_updated, ver_a1_v2 = cls.wb.save_scout_version(
            cls.scout_a1["scout_id"], name="采购主探测 A1", config=cfg_a1_v2,
            base_version_id=cls.v1_a1, change_note="v2 提高金额门槛", create_new_version=True,
        )
        cls.v2_a1 = ver_a1_v2["version_id"]
        cls.run_a1_v2_ok = cls.wb.start_run(
            cls.scout_a1["scout_id"], sync=True, version_id=cls.v2_a1,
            observed_at="2026-12-03T08:00:00Z", evaluated_at="2026-12-03T08:00:00Z",
        )
        assert cls.run_a1_v2_ok["status"] == "succeeded", cls.run_a1_v2_ok
        with cls.wb._conn() as conn:
            conn.execute(
                "UPDATE runs SET started_at = '2026-12-03T08:00:00Z', created_at = '2026-12-03T08:00:00Z' "
                "WHERE run_id = ?",
                (cls.run_a1_v2_ok["run_id"],),
            )
            conn.commit()

        # Scout A2（同来源、晚于 A1 入池 → 跨 Scout 重复发现，应全部归属 A1，A2 记 touched & shared）
        cls.scout_a2 = cls.wb.create_scout(
            name="采购复核探测 A2 /Users/leak-scout/private",
            path_type="procurement", config=cfg_a1, change_note="跨 Scout 复核",
        )
        cls.wb.set_scout_status(cls.scout_a2["scout_id"], "enabled")
        cls.v1_a2 = cls.scout_a2["latest_version_id"]
        cls.run_a2_ok = cls.wb.start_run(
            cls.scout_a2["scout_id"], sync=True,
            observed_at="2026-12-04T08:00:00Z", evaluated_at="2026-12-04T08:00:00Z",
        )
        assert cls.run_a2_ok["status"] == "succeeded", cls.run_a2_ok
        with cls.wb._conn() as conn:
            conn.execute(
                "UPDATE runs SET started_at = '2026-12-04T08:00:00Z', created_at = '2026-12-04T08:00:00Z' "
                "WHERE run_id = ?",
                (cls.run_a2_ok["run_id"],),
            )
            conn.commit()

        # Scout B（路径 B 博主定制）+ 定时增量运行（1 失败 + 1 重试成功）
        cfg_b = workbench_mod.default_scout_config("creator", "creator-operator-file")
        cls.scout_b = cls.wb.create_scout(name="博主探测 B", path_type="creator", config=cfg_b, change_note="v1")
        cls.wb.set_scout_status(cls.scout_b["scout_id"], "enabled")
        cls.v1_b = cls.scout_b["latest_version_id"]
        cls.run_b_ok = cls.wb.start_run(
            cls.scout_b["scout_id"], sync=True,
            observed_at="2026-12-05T08:00:00Z", evaluated_at="2026-12-05T08:00:00Z",
        )
        assert cls.run_b_ok["status"] == "succeeded", cls.run_b_ok
        with cls.wb._conn() as conn:
            conn.execute(
                "UPDATE runs SET started_at = '2026-12-05T08:00:00Z', created_at = '2026-12-05T08:00:00Z' "
                "WHERE run_id = ?",
                (cls.run_b_ok["run_id"],),
            )
            conn.execute(
                "INSERT INTO scout_schedule_runs "
                "(run_id, scout_id, version_id, trigger_kind, retry_of, planned_for, started_at, finished_at, "
                "status, requests, summary_json, owner) VALUES "
                "('sch-m8-fail', ?, ?, 'schedule', '', '2026-12-05T09:00:00Z', '2026-12-05T09:00:00Z', "
                "'2026-12-05T09:01:00Z', 'failed', 2, '{}', 'test'), "
                "('sch-m8-retry', ?, ?, 'retry', 'sch-m8-fail', '2026-12-05T09:05:00Z', '2026-12-05T09:05:00Z', "
                "'2026-12-05T09:06:00Z', 'succeeded', 2, '{}', 'test')",
                (cls.scout_b["scout_id"], cls.v1_b, cls.scout_b["scout_id"], cls.v1_b),
            )
            conn.commit()

        # 存 W3 基准以便开启验证任务，并预置多种验证进度（unconfirmed / quoted_only / advanced / rejected / no_task）
        seed.save_w3_baselines(cls.center, [cls.run_a1_v1_ok["run_id"], cls.run_b_ok["run_id"]], coarse_pass=99)
        used_keys: set[str] = set()
        openable_a = []
        for _ in range(2):
            pair = seed.pick_openable(cls.fs, [cls.run_a1_v1_ok["run_id"]], "procurement", exclude=used_keys)
            used_keys.add(pair[1])
            openable_a.append(pair)
        openable_b = []
        for _ in range(2):
            pair = seed.pick_openable(cls.fs, [cls.run_b_ok["run_id"]], "creator", exclude=used_keys)
            used_keys.add(pair[1])
            openable_b.append(pair)

        # A[0]: unconfirmed（仅开任务）
        seed.open_task(cls.fs, *openable_a[0])
        # A[1]: quoted_only（确认 + 有效报价，未推进）
        t_quoted = seed.open_task(cls.fs, *openable_a[1])
        payer_q = t_quoted["payer_keys_list"][0]
        seed.record_event(cls.fs, t_quoted, "buyer_confirmation", organization=payer_q, spec="M8 规格", quantity=100)
        seed.record_event(cls.fs, t_quoted, "quote", supplier="M8 模拟供应商", spec="M8 规格", quantity=100,
                          unit_price=12.0, currency="USD", delivery_terms="FOB", moq=50,
                          valid_until="2027-06-01T00:00:00Z")
        # B[0]: advanced（确认 + 有效报价 + 买家推进）
        t_adv = seed.open_task(cls.fs, *openable_b[0])
        payer_a = t_adv["payer_keys_list"][0]
        seed.record_event(cls.fs, t_adv, "buyer_confirmation", organization=payer_a, spec="M8 定制", quantity=200)
        q_adv = seed.record_event(cls.fs, t_adv, "quote", supplier="M8 模拟供应商", spec="M8 定制", quantity=200,
                                  unit_price=8.0, currency="USD", delivery_terms="EXW", moq=100,
                                  valid_until="2027-06-01T00:00:00Z")
        seed.record_event(cls.fs, t_adv, "advance", organization=payer_a,
                          quote_event_id=q_adv["event_id"], action="trial_order")
        # B[1]: rejected（买家拒绝）
        t_rej = seed.open_task(cls.fs, *openable_b[1])
        payer_r = t_rej["payer_keys_list"][0]
        seed.record_event(cls.fs, t_rej, "reject", organization=payer_r, reason="预算不足")

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    def analytics(self, **params) -> dict:
        status, body = self.srv.req("GET", _query(ANALYTICS_PATH, **params))
        self.assertEqual(status, 200, body)
        return body["data"]

    def test_runs_vs_deduplicated_opportunities_and_cross_scout_attribution(self):
        data = self.analytics()
        summary = data["scouts"]["summary"]
        items = {it["scout_id"]: it for it in data["scouts"]["items"]}
        self.assertEqual(set(items), {self.scout_a1["scout_id"], self.scout_a2["scout_id"], self.scout_b["scout_id"]})

        # 采集运行计数：A1 共 4 次（3 成功、1 失败、1 次重试），A2 共 1 次成功，B 共 1 次成功 → 合计 6 次（5/6）
        a1 = items[self.scout_a1["scout_id"]]
        a2 = items[self.scout_a2["scout_id"]]
        sb = items[self.scout_b["scout_id"]]
        self.assertEqual((a1["runs"]["total"], a1["runs"]["succeeded"], a1["runs"]["failed"], a1["runs"]["retried"]),
                         (4, 3, 1, 1))
        self.assertEqual(a1["runs"]["success_rate"], {"numerator": 3, "denominator": 4, "rate": 0.75, "state": "ok"})
        self.assertEqual((summary["runs"]["total"], summary["runs"]["succeeded"], summary["runs"]["failed"],
                          summary["runs"]["retried"]), (6, 5, 1, 1))
        # 定时增量运行与采集运行分列
        self.assertEqual((sb["schedule_runs"]["total"], sb["schedule_runs"]["succeeded"],
                          sb["schedule_runs"]["failed"], sb["schedule_runs"]["retried"]), (2, 1, 1, 1))
        self.assertEqual(sb["schedule_runs"]["recent_run_ids"], ["sch-m8-retry", "sch-m8-fail"])
        self.assertEqual(summary["schedule_runs"]["total"], 2)

        # 跨 Scout 与跨版本去重归属：各 Scout 归属之和 == 全局去重商机数；A2 归属为 0 但触达与共有可见
        self.assertEqual(sum(it["attributed_opportunities"] for it in items.values()),
                         summary["deduplicated_opportunities"])
        self.assertGreater(a1["attributed_opportunities"], 0)
        self.assertEqual(a2["attributed_opportunities"], 0)
        self.assertEqual(a2["touched_opportunities"], a1["attributed_opportunities"])
        self.assertEqual(a2["shared_with_other_scouts"], a2["touched_opportunities"])
        self.assertEqual(a1["shared_with_other_scouts"], a2["touched_opportunities"])
        self.assertEqual(summary["cross_scout_shared_opportunities"], a2["touched_opportunities"])
        self.assertTrue(a2["shared_opportunity_ids"])

        # 跨版本归属：A1 的 v1 拿全部归属，v2 归属 0 但触达 > 0，且 v1 + v2 == A1 归属
        a1_vers = {v["version_id"]: v for v in a1["versions"]}
        self.assertEqual(set(a1_vers), {self.v1_a1, self.v2_a1})
        self.assertEqual((a1_vers[self.v1_a1]["runs"]["total"], a1_vers[self.v1_a1]["runs"]["failed"],
                          a1_vers[self.v1_a1]["runs"]["retried"]), (3, 1, 1))
        self.assertEqual(a1_vers[self.v2_a1]["runs"]["total"], 1)
        self.assertEqual(a1_vers[self.v1_a1]["attributed_opportunities"], a1["attributed_opportunities"])
        self.assertEqual(a1_vers[self.v2_a1]["attributed_opportunities"], 0)
        self.assertGreater(a1_vers[self.v2_a1]["touched_opportunities"], 0)

        # 可追溯明细标识全部能 200 回跳对应管理详情
        for it in items.values():
            self.assertEqual(self.srv.req("GET", f"/api/v1/admin/scouts/{it['scout_id']}")[0], 200)
            for rid in it["runs"]["recent_run_ids"][:2]:
                self.assertEqual(self.srv.req("GET", f"/api/v1/admin/runs/{rid}")[0], 200)
            for srid in it["schedule_runs"]["recent_run_ids"][:2]:
                self.assertEqual(self.srv.req("GET", f"/api/v1/admin/runs/{srid}")[0], 200)
            for oid in it["opportunity_ids"][:2]:
                self.assertEqual(self.srv.req("GET", f"/api/v1/admin/opportunities/{oid}")[0], 200)
            for soid in it["shared_opportunity_ids"][:2]:
                self.assertEqual(self.srv.req("GET", f"/api/v1/admin/opportunities/{soid}")[0], 200)

    def test_validation_progress_partition_and_realtime_notice(self):
        data = self.analytics()
        summary = data["scouts"]["summary"]
        self.assertIn("不替代", summary["realtime_notice"])
        self.assertIn("attributed_opportunities", summary["attribution_rule"])

        def check_partition(v: dict) -> None:
            self.assertEqual(
                v["unconfirmed"] + v["confirmed_awaiting_quote"] + v["confirmed_no_valid_quote"] + v["quoted_only"],
                v["in_progress"],
            )
            self.assertEqual(v["advanced"] + v["rejected"] + v["expired"] + v["withdrawn"], v["closed"])
            self.assertEqual(v["no_task"] + v["in_progress"] + v["closed"], v["total_opportunities"])

        check_partition(summary["validation"])
        self.assertGreaterEqual(summary["validation"]["unconfirmed"], 1)
        self.assertGreaterEqual(summary["validation"]["quoted_only"], 1)
        self.assertGreaterEqual(summary["validation"]["advanced"], 1)
        self.assertGreaterEqual(summary["validation"]["rejected"], 1)
        self.assertGreaterEqual(summary["validation"]["buyer_confirmed_live"], 2)
        for item in data["scouts"]["items"]:
            check_partition(item["validation"])
            self.assertEqual(item["validation"]["total_opportunities"], item["attributed_opportunities"])
            for ver in item["versions"]:
                check_partition(ver["validation"])
                self.assertEqual(ver["validation"]["total_opportunities"], ver["attributed_opportunities"])

    def test_filters_and_time_range(self):
        # 按路径筛选
        only_b = self.analytics(path_type="creator")
        self.assertEqual([it["scout_id"] for it in only_b["scouts"]["items"]], [self.scout_b["scout_id"]])
        # filter_options 仍保留全部可选 Scout
        self.assertEqual(len(only_b["filter_options"]["scouts"]), 3)

        # 按版本筛选 v2：只返回 A1 且只含 v2（归属 0、触达 > 0、运行 1）
        only_v2 = self.analytics(version_id=self.v2_a1)
        self.assertEqual(len(only_v2["scouts"]["items"]), 1)
        self.assertEqual([v["version_id"] for v in only_v2["scouts"]["items"][0]["versions"]], [self.v2_a1])
        self.assertEqual(only_v2["scouts"]["summary"]["runs"]["total"], 1)
        self.assertEqual(only_v2["scouts"]["summary"]["deduplicated_opportunities"], 0)
        self.assertGreater(only_v2["scouts"]["items"][0]["touched_opportunities"], 0)

        # scout_id 与不属于该 Scout 的 version_id 组合：合法交集为空，返回 200 空结果
        cross_empty = self.analytics(scout_id=self.scout_b["scout_id"], version_id=self.v1_a1)
        self.assertEqual(cross_empty["scouts"]["items"], [])
        self.assertEqual(cross_empty["scouts"]["summary"]["runs"]["total"], 0)
        self.assertEqual(cross_empty["scouts"]["summary"]["deduplicated_opportunities"], 0)

        # 数据性质严格隔离：工作台只有模拟数据，选 operational 必须为空
        only_op = self.analytics(data_class="operational")
        self.assertEqual(only_op["scouts"]["items"], [])
        self.assertEqual(only_op["scouts"]["summary"]["runs"]["total"], 0)
        self.assertEqual(only_op["scouts"]["summary"]["deduplicated_opportunities"], 0)

        # 时间范围筛选：2026-12-05 当天仅含 Scout B 的 1 次采集运行与 2 次定时运行
        day5 = self.analytics(window_from="2026-12-05T00:00:00Z", window_to="2026-12-05T23:59:59Z")
        self.assertEqual(day5["time_range"]["mode"], "window")
        self.assertEqual(day5["scouts"]["summary"]["runs"]["total"], 1)
        self.assertEqual(day5["scouts"]["summary"]["schedule_runs"]["total"], 2)

        # 未来空时间窗：零分母得 no_data，绝不填 0.0
        future = self.analytics(window_from="2028-01-01T00:00:00Z", window_to="2028-01-02T00:00:00Z")
        self.assertEqual(future["scouts"]["summary"]["runs"]["total"], 0)
        self.assertEqual(future["scouts"]["summary"]["runs"]["success_rate"], {
            "numerator": 0, "denominator": 0, "rate": None, "state": "no_data",
        })
        self.assertEqual(future["scouts"]["summary"]["deduplicated_opportunities"], 0)

    def test_strictly_read_only_no_writes_and_sanitizes_paths(self):
        before = _db_fingerprint(self.wb.db_path)
        run_ids_before = [r["run_id"] for r in self.wb.list_runs(limit=-1)]

        status, body = self.srv.req("GET", ANALYTICS_PATH)
        self.assertEqual(status, 200)
        raw = json.dumps(body, ensure_ascii=False)
        self.assertNotIn("/Users/leak-scout", raw)
        self.assertNotIn("/Users/leak-path", raw)
        self.assertNotIn(str(self.tmp), raw)

        # 再带筛选连查多次，验证零写入、无新运行
        for params in ({"path_type": "procurement"}, {"scout_id": self.scout_a1["scout_id"]},
                       {"window_from": "2026-12-01T00:00:00Z", "window_to": "2026-12-06T00:00:00Z"}):
            self.assertEqual(self.srv.req("GET", _query(ANALYTICS_PATH, **params))[0], 200)

        after = _db_fingerprint(self.wb.db_path)
        self.assertEqual(after, before)
        self.assertEqual([r["run_id"] for r in self.wb.list_runs(limit=-1)], run_ids_before)


class ProjectProfitVarianceTest(ProjectCase):
    """A4：项目净收益偏差（实际 − 预估）、首批/补货分列、混币种、同秒 event_seq、缺失与不可比单列、未知不填零。"""

    prefix = "pigsy-m8-prj-"

    @classmethod
    def seed(cls) -> None:
        super().seed()
        # 路径 A（含 USD 与 GBP 两种币种）：
        # a_same_sec（同秒双录可比）、a_gbp_ok（GBP 可比，与 USD 形成双币种可比对照）、
        # a_miss_del（已交付缺实际）、a_miss_impl（实施中缺实际）、a_tamper（基准篡改）、a_cur_mis（币种/周期不符）
        cls._validated("a_same_sec", "procurement")
        cls._validated("a_gbp_ok", "procurement")
        cls._validated("a_miss_del", "procurement")
        cls._validated("a_miss_impl", "procurement")
        cls._validated("a_tamper", "procurement")
        cls._validated("a_cur_mis", "procurement")
        # 路径 B（USD，含补货情景）：b_both 同时录首批与补货；b_miss_restock 只录首批、补货缺失
        cls.run_ids.insert(0, cls._restock_run("b1"))
        cls._validated("b_both", "creator")
        cls.run_ids.insert(0, cls._restock_run("b2"))
        cls._validated("b_miss_restock", "creator")

    @classmethod
    def _restock_run(cls, tag: str) -> str:
        source_id, path = cls._fresh_creator_source(tag, base="fixtures/m2/simulated-creator-restock.json")
        config = workbench_mod.default_scout_config("creator", source_id)
        config["source"]["operator_file"] = str(path.resolve())
        scout = cls.wb.create_scout(name=f"M8 博主补货 {tag}", path_type="creator", config=config)
        cls.wb.set_scout_status(scout["scout_id"], "enabled")
        run = cls.wb.start_run(scout["scout_id"], sync=True, evaluated_at=webfollow.utc_now())
        assert run["status"] == "succeeded", run.get("error_message")
        seed.save_w3_baselines(cls.center, [run["run_id"]], coarse_pass=999)
        return run["run_id"]

    def analytics(self, **params) -> dict:
        status, body = self.get(_query(ANALYTICS_PATH, **params))
        self.assertEqual(status, 200, body)
        return body["data"]

    def test_variance_same_second_restock_mixed_currencies_missing_and_incomparable(self):
        # 1) a_same_sec（USD 单次整批）：同秒登记两条实际收支，第二条 event_seq 更大且收入更高、peak_cash 未知（null）
        f_a1 = self.fixtures["a_same_sec"]
        p_a1 = self.delivered(f_a1)
        sec_a1 = self.baseline_section(f_a1, "primary")
        est_rev_a1 = float(sec_a1["revenue"])
        est_net_a1 = float(sec_a1["net"])
        with unittest.mock.patch.object(webfollow_w5, "utc_now", return_value="2026-12-08T10:00:00Z"):
            # 第一条：实际收入低于预估 500
            st1, b1 = self.post_action(
                f_a1["project_id"],
                self.actuals_body(f_a1, p_a1, "primary", revenue=est_rev_a1 - 500.0, peak_cash=1000.0),
            )
            self.assertEqual(st1, 200, b1)
            # 第二条（同秒，event_seq 更大）：实际收入高于预估 1200，且 peak_cash=None（未知）
            st2, b2 = self.post_action(
                f_a1["project_id"],
                self.actuals_body(f_a1, b1["data"]["project"], "primary",
                                  revenue=est_rev_a1 + 1200.0, peak_cash=None),
            )
            self.assertEqual(st2, 200, b2)
        p_a1_after = b2["data"]["project"]
        latest_a1_id = p_a1_after["actuals"][0]["actual_id"]

        # 2) a_gbp_ok（GBP 单次整批）：实际高于预估 800（验证 GBP 与 USD 两条可比记录绝不跨币种相加）
        f_gbp = self.fixtures["a_gbp_ok"]
        p_gbp = self.delivered(f_gbp)
        sec_gbp = self.baseline_section(f_gbp, "primary")
        st_g, bg = self.post_action(
            f_gbp["project_id"],
            self.actuals_body(f_gbp, p_gbp, "primary", revenue=float(sec_gbp["revenue"]) + 800.0),
        )
        self.assertEqual(st_g, 200, bg)

        # 3) b_both（USD 首批定制）：首批实际低于预估 300，补货实际高于预估 450 → 两者独立并列，且与 USD 单次整批分列
        f_b1 = self.fixtures["b_both"]
        p_b1 = self.delivered(f_b1)
        sec_b1_pri = self.baseline_section(f_b1, "primary")
        sec_b1_res = self.baseline_section(f_b1, "restock")
        st_bp, bp_body = self.post_action(
            f_b1["project_id"],
            self.actuals_body(f_b1, p_b1, "primary", revenue=float(sec_b1_pri["revenue"]) - 300.0),
        )
        self.assertEqual(st_bp, 200, bp_body)
        st_br, br_body = self.post_action(
            f_b1["project_id"],
            self.actuals_body(f_b1, bp_body["data"]["project"], "restock",
                              revenue=float(sec_b1_res["revenue"]) + 450.0),
        )
        self.assertEqual(st_br, 200, br_body)

        # 4) b_miss_restock（USD 首批定制）：只录首批（持平），补货未录（应单列 missing_actual）
        f_b2 = self.fixtures["b_miss_restock"]
        p_b2 = self.delivered(f_b2)
        st_b2p, b2p_body = self.post_action(
            f_b2["project_id"], self.actuals_body(f_b2, p_b2, "primary")
        )
        self.assertEqual(st_b2p, 200, b2p_body)

        # 5) a_miss_del（已交付未录实际）与 a_miss_impl（实施中未交付，带路径测试脱敏）→ 均进 missing_actual
        f_md = self.fixtures["a_miss_del"]
        self.delivered(f_md)
        f_mi = self.fixtures["a_miss_impl"]
        self.started(f_mi, owner="负责人 /Users/leak-owner/doc.pdf")

        # 6) a_tamper（基准摘要被篡改）→ 进 incomparable (baseline_integrity_failed)
        f_tp = self.fixtures["a_tamper"]
        p_tp = self.delivered(f_tp)
        self.assertEqual(
            self.post_action(f_tp["project_id"], self.actuals_body(f_tp, p_tp, "primary"))[0], 200
        )
        self.sql("UPDATE webfollow_handovers SET baseline_digest = 'tampered-digest' WHERE opportunity_key = ?",
                 f_tp["opportunity_key"])

        # 7) a_cur_mis（实际币种被改为与基准不符）→ 进 incomparable (currency_mismatch)
        f_cm = self.fixtures["a_cur_mis"]
        p_cm = self.delivered(f_cm)
        self.assertEqual(
            self.post_action(f_cm["project_id"], self.actuals_body(f_cm, p_cm, "primary"))[0], 200
        )
        self.sql("UPDATE webfollow_actuals SET currency = 'EUR' WHERE opportunity_key = ?", f_cm["opportunity_key"])

        # 查全量分析并验证只读不写 + 路径脱敏
        before = _db_fingerprint(self.wb.db_path)
        data = self.analytics()
        self.assertEqual(_db_fingerprint(self.wb.db_path), before)
        self.assertNotIn("/Users/leak-owner", json.dumps(data, ensure_ascii=False))

        prj = data["projects"]
        summary = prj["summary"]
        # 8 个项目（路径 A 6 个只有 primary，路径 B 2 个各含 primary + restock → 共 10 条目）
        self.assertEqual(summary["total_projects"], 8)
        self.assertEqual(summary["total_entries"], 10)
        # 可比 5 条（a_same_sec, a_gbp_ok, b_both primary, b_both restock, b_miss_restock primary）
        self.assertEqual(summary["comparable_samples"], 5)
        # 缺失实际 3 条（a_miss_del primary, a_miss_impl primary, b_miss_restock restock）
        self.assertEqual(summary["missing_actual_count"], 3)
        # 不可比 2 条（a_tamper primary, a_cur_mis primary）
        self.assertEqual(summary["incomparable_count"], 2)
        # 混币种显式标明（GBP 与 USD），绝不跨币种相加
        self.assertTrue(summary["mixed_currencies"])
        self.assertEqual(set(summary["currencies"]), {"GBP", "USD"})

        comp_by_key = {(e["project_id"], e["scope"]): e for e in prj["comparable"]}
        miss_by_key = {(e["project_id"], e["scope"]): e for e in prj["missing_actual"]}
        inc_by_key = {(e["project_id"], e["scope"]): e for e in prj["incomparable"]}

        # 验证同秒按 event_seq 取第二条（+1200，不是 -500），且 peak_cash 未知不填零
        a1_item = comp_by_key[(f_a1["project_id"], "primary")]
        self.assertEqual(a1_item["actual_id"], latest_a1_id)
        self.assertEqual(a1_item["actuals_count"], 2)
        self.assertEqual(a1_item["actual_recorded_at"], "2026-12-08T10:00:00Z")
        self.assertIsInstance(a1_item["actual_event_seq"], int)
        self.assertAlmostEqual(a1_item["estimated_net"], est_net_a1, places=4)
        self.assertAlmostEqual(a1_item["net_variance"], 1200.0, places=4)
        self.assertEqual(a1_item["direction"], "above_estimate")
        self.assertIsNone(a1_item["actual_peak_cash"])
        self.assertIsNone(a1_item["peak_cash_variance"])

        # 验证 GBP 可比项目单独成组（+800）
        gbp_item = comp_by_key[(f_gbp["project_id"], "primary")]
        self.assertEqual(gbp_item["currency"], "GBP")
        self.assertAlmostEqual(gbp_item["net_variance"], 800.0, places=4)
        self.assertEqual(gbp_item["direction"], "above_estimate")

        # 验证路径 B 首批与补货独立分列、互不覆盖
        b1_pri = comp_by_key[(f_b1["project_id"], "primary")]
        b1_res = comp_by_key[(f_b1["project_id"], "restock")]
        self.assertAlmostEqual(b1_pri["net_variance"], -300.0, places=4)
        self.assertEqual(b1_pri["direction"], "below_estimate")
        self.assertAlmostEqual(b1_res["net_variance"], 450.0, places=4)
        self.assertEqual(b1_res["direction"], "above_estimate")
        b2_pri = comp_by_key[(f_b2["project_id"], "primary")]
        self.assertAlmostEqual(b2_pri["net_variance"], 0.0, places=4)
        self.assertEqual(b2_pri["direction"], "on_estimate")

        # 验证缺失实际单列，所有实际与差额字段为 null，不填 0
        for key, code in (
            ((f_md["project_id"], "primary"), "actual_not_recorded"),
            ((f_mi["project_id"], "primary"), "not_delivered_yet"),
            ((f_b2["project_id"], "restock"), "actual_not_recorded"),
        ):
            item = miss_by_key[key]
            self.assertEqual(item["reason_code"], code)
            for null_field in ("actual_net", "net_variance", "direction", "actual_revenue",
                               "revenue_variance", "actual_total_cost", "total_cost_variance"):
                self.assertIsNone(item[null_field], (key, null_field))

        # 验证不可比单列且带明确原因码，不污染可比汇总
        self.assertEqual(inc_by_key[(f_tp["project_id"], "primary")]["reason_code"], "baseline_integrity_failed")
        self.assertFalse(inc_by_key[(f_tp["project_id"], "primary")]["baseline_integrity_ok"])
        self.assertIsNone(inc_by_key[(f_tp["project_id"], "primary")]["net_variance"])
        self.assertEqual(inc_by_key[(f_cm["project_id"], "primary")]["reason_code"], "currency_mismatch")
        self.assertIsNone(inc_by_key[(f_cm["project_id"], "primary")]["net_variance"])

        # 验证分组严格按 (data_class, currency, period, scope) 分列（4 个独立分组：USD 单次整批、GBP 单次整批、USD 首批、USD 补货）
        groups = {(g["data_class"], g["currency"], g["period"], g["scope"]): g for g in prj["groups"]}
        self.assertEqual(len(groups), 4)

        # 1) USD 单次整批 primary（仅 a_same_sec +1200，不与 GBP +800 或 USD 首批 -300 混算）
        usd_proc = groups[("simulated", a1_item["currency"], a1_item["period"], "primary")]
        self.assertEqual((usd_proc["state"], usd_proc["comparable_samples"]), ("ok", 1))
        self.assertAlmostEqual(usd_proc["net_variance_total"], 1200.0, places=4)
        self.assertEqual(usd_proc["project_ids"], [f_a1["project_id"]])

        # 2) GBP 单次整批 primary（仅 a_gbp_ok +800）
        gbp_proc = groups[("simulated", "GBP", gbp_item["period"], "primary")]
        self.assertEqual((gbp_proc["state"], gbp_proc["comparable_samples"]), ("ok", 1))
        self.assertAlmostEqual(gbp_proc["net_variance_total"], 800.0, places=4)
        self.assertEqual(gbp_proc["project_ids"], [f_gbp["project_id"]])

        # 3) USD 首批定制 primary（2 可比：-300 与 0 → 合计 -300，均值 -150）
        usd_pri = groups[("simulated", "USD", b1_pri["period"], "primary")]
        self.assertEqual((usd_pri["comparable_samples"], usd_pri["below_estimate_count"],
                          usd_pri["on_estimate_count"]), (2, 1, 1))
        self.assertAlmostEqual(usd_pri["net_variance_total"], -300.0, places=4)
        self.assertAlmostEqual(usd_pri["average_net_variance"], -150.0, places=4)
        self.assertEqual(usd_pri["direction"], "below_estimate")

        # 4) USD 首批定制 restock（1 可比 +450、1 缺失，绝不与 primary 混算）
        usd_res = groups[("simulated", "USD", b1_res["period"], "restock")]
        self.assertEqual((usd_res["comparable_samples"], usd_res["missing_actual_count"]), (1, 1))
        self.assertAlmostEqual(usd_res["net_variance_total"], 450.0, places=4)
        self.assertEqual(usd_res["direction"], "above_estimate")

        # 周期不一致：把 a_cur_mis 的实际记录恢复基准币种但篡改周期 → period_mismatch，不污染任何分组
        cm_orig_cur = p_cm["baseline"]["currency"]
        cm_orig_per = p_cm["baseline"]["period"]
        self.sql("UPDATE webfollow_actuals SET currency = ?, period = 'other-period' WHERE opportunity_key = ?",
                 cm_orig_cur, f_cm["opportunity_key"])
        after_pm = self.analytics()["projects"]
        pm_item = next(e for e in after_pm["incomparable"] if e["project_id"] == f_cm["project_id"])
        self.assertEqual(pm_item["reason_code"], "period_mismatch")
        self.assertEqual(pm_item["period"], "other-period")
        self.assertIsNone(pm_item["net_variance"])
        self.assertIsNone(pm_item["direction"])
        self.assertFalse(any(g["period"] == "other-period" for g in after_pm["groups"]))
        self.sql("UPDATE webfollow_actuals SET currency = 'EUR', period = ? WHERE opportunity_key = ?",
                 cm_orig_per, f_cm["opportunity_key"])

        # 原 W3 估算记录被篡改（交接表摘要未变）：同样判不可比（baseline_integrity_failed）
        orig_sha = self.projects.hs.assessment_store.get_assessment(p_gbp["baseline"]["assessment_id"])["snapshot_sha256"]
        self.sql("UPDATE web_assessments SET snapshot_sha256 = 'corrupted-w3-sha' WHERE assessment_id = ?",
                 p_gbp["baseline"]["assessment_id"])
        try:
            after_w3 = self.analytics()["projects"]
            w3_item = next(e for e in after_w3["incomparable"] if e["project_id"] == f_gbp["project_id"])
            self.assertEqual(w3_item["reason_code"], "baseline_integrity_failed")
            self.assertFalse(w3_item["baseline_integrity_ok"])
            self.assertIsNone(w3_item["net_variance"])
        finally:
            self.sql("UPDATE web_assessments SET snapshot_sha256 = ? WHERE assessment_id = ?",
                     orig_sha, p_gbp["baseline"]["assessment_id"])

        # 数据性质隔离：项目均为模拟数据，筛选 operational 必须返回 0 项目、0 分组
        only_op_prj = self.analytics(data_class="operational")["projects"]
        self.assertEqual(only_op_prj["summary"]["total_projects"], 0)
        self.assertEqual(only_op_prj["groups"], [])

        # 所有项目条目均可回跳项目详情与商机详情
        for item in prj["comparable"] + prj["missing_actual"] + prj["incomparable"]:
            self.assertEqual(self.get(f"/api/v1/admin/projects/{item['project_id']}")[0], 200)
            self.assertIsNotNone(item["opportunity_id"])
            self.assertEqual(self.get(f"/api/v1/admin/opportunities/{item['opportunity_id']}")[0], 200)

        # 按币种、口径、时间窗、只含缺失项的筛选验证（无样本分组 state=no_data 且金额全为 null）
        only_restock = self.analytics(scope="restock")
        self.assertEqual(only_restock["projects"]["summary"]["comparable_samples"], 1)
        self.assertEqual(only_restock["projects"]["summary"]["missing_actual_count"], 1)
        self.assertTrue(all(g["scope"] == "restock" for g in only_restock["projects"]["groups"]))

        only_gbp = self.analytics(currency="gbp")  # 大小写不敏感
        self.assertEqual(only_gbp["projects"]["summary"]["currencies"], ["GBP"])
        self.assertFalse(only_gbp["projects"]["summary"]["mixed_currencies"])

        # 未来时间窗排除全部项目
        future_prj = self.analytics(window_from="2028-01-01T00:00:00Z", window_to="2028-01-02T00:00:00Z")["projects"]
        self.assertEqual(future_prj["summary"]["total_projects"], 0)
        self.assertEqual(future_prj["groups"], [])

        # 只筛选 b_miss_restock 的 restock 口径：0 可比 + 1 缺失 → 组为 no_data、金额全 null
        b2_scout = p_b2["scout_id"]
        only_missing_group = self.analytics(scout_id=b2_scout, scope="restock")["projects"]["groups"]
        self.assertEqual(len(only_missing_group), 1)
        g0 = only_missing_group[0]
        self.assertEqual((g0["state"], g0["comparable_samples"], g0["missing_actual_count"]), ("no_data", 0, 1))
        self.assertIsNone(g0["net_variance_total"])
        self.assertIsNone(g0["average_net_variance"])
        self.assertIsNone(g0["direction"])
        self.assertEqual(g0["project_ids"], [])


class RestockPeriodAnalyticsTest(ProjectCase):
    """M8-A3：补货周期基准前缀校验、两批补货互不覆盖、同批更新（含同秒 event_seq）、非法周期与 C2 失败例复现。"""

    prefix = "pigsy-m8-a3-rst-"

    @classmethod
    def seed(cls) -> None:
        super().seed()
        # 路径 A（用于验证 primary 即使带基准前缀后缀也必须判 period_mismatch）
        cls._validated("a_pri_illegal", "procurement")
        # 路径 B（含补货情景）：b_c2 复现 C2 失败例并扩展两批补货、同批更新与非法补货周期；b_peer 同期第 1 批用于跨项目分组汇聚
        cls.run_ids.insert(0, cls._restock_run("c2"))
        cls._validated("b_c2", "creator")
        cls.run_ids.insert(0, cls._restock_run("peer"))
        cls._validated("b_peer", "creator")

    @classmethod
    def _restock_run(cls, tag: str) -> str:
        source_id, path = cls._fresh_creator_source(tag, base="fixtures/m2/simulated-creator-restock.json")
        config = workbench_mod.default_scout_config("creator", source_id)
        config["source"]["operator_file"] = str(path.resolve())
        scout = cls.wb.create_scout(name=f"M8-A3 补货 {tag}", path_type="creator", config=config)
        cls.wb.set_scout_status(scout["scout_id"], "enabled")
        run = cls.wb.start_run(scout["scout_id"], sync=True, evaluated_at=webfollow.utc_now())
        assert run["status"] == "succeeded", run.get("error_message")
        seed.save_w3_baselines(cls.center, [run["run_id"]], coarse_pass=999)
        return run["run_id"]

    def analytics(self, **params) -> dict:
        status, body = self.get(_query(ANALYTICS_PATH, **params))
        self.assertEqual(status, 200, body)
        return body["data"]

    def test_c2_restock_case_multiple_batches_same_batch_update_and_illegal_periods(self):
        # ------------------------------------------------------------
        # 1) C2 失败例精确复现（M8_B_RESTOCK）：
        #    primary 录基准周期（+450），restock 录「基准周期 · 补货第1批」（production_cost + 200 → 净偏差 -200）
        # ------------------------------------------------------------
        f_c2 = self.fixtures["b_c2"]
        p_c2 = self.delivered(f_c2)
        base_period = p_c2["baseline"]["period"]
        batch1_period = f"{base_period} · 补货第1批"
        batch2_period = f"{base_period} · 补货第2批"
        sec_pri = self.baseline_section(f_c2, "primary")
        sec_res = self.baseline_section(f_c2, "restock")

        st, body = self.post_action(
            f_c2["project_id"],
            self.actuals_body(f_c2, p_c2, "primary", revenue=float(sec_pri["revenue"]) + 450.0),
        )
        self.assertEqual(st, 200, body)
        res_items_neg200 = {k: float(v) for k, v in sec_res["items"].items()}
        res_items_neg200["production_cost"] += 200.0
        with unittest.mock.patch.object(webfollow_w5, "utc_now", return_value="2026-12-08T08:45:00Z"):
            st, body = self.post_action(
                f_c2["project_id"],
                self.actuals_body(
                    f_c2, body["data"]["project"], "restock",
                    period=batch1_period, items=res_items_neg200,
                ),
            )
        self.assertEqual(st, 200, body)
        p_c2_after_b1 = body["data"]["project"]
        c2_b1_first_id = next(a["actual_id"] for a in p_c2_after_b1["actuals"] if a["period"] == batch1_period)

        d_c2 = self.analytics()
        p_block = d_c2["projects"]
        self.assertIn("前缀", p_block["summary"]["variance_rule"])
        self.assertIn("实际完整周期", p_block["summary"]["variance_rule"])
        self.assertEqual(p_block["summary"]["total_projects"], 1)
        self.assertEqual(p_block["summary"]["total_entries"], 2)
        self.assertEqual(p_block["summary"]["comparable_samples"], 2)
        self.assertEqual(p_block["summary"]["incomparable_count"], 0)

        comp_c2 = {(e["project_id"], e["scope"], e["period"]): e for e in p_block["comparable"]}
        pri_row = comp_c2[(f_c2["project_id"], "primary", base_period)]
        rst_row = comp_c2[(f_c2["project_id"], "restock", batch1_period)]
        self.assertNotEqual(pri_row["period"], rst_row["period"])
        self.assertAlmostEqual(pri_row["net_variance"], 450.0, places=4)
        self.assertEqual(pri_row["direction"], "above_estimate")
        self.assertAlmostEqual(rst_row["net_variance"], -200.0, places=4)
        self.assertEqual(rst_row["direction"], "below_estimate")
        self.assertEqual((rst_row["actual_id"], rst_row["actuals_count"]), (c2_b1_first_id, 1))

        groups_c2 = {(g["currency"], g["period"], g["scope"]): g for g in p_block["groups"]}
        self.assertIn(("USD", base_period, "primary"), groups_c2)
        self.assertIn(("USD", batch1_period, "restock"), groups_c2)
        g_b1 = groups_c2[("USD", batch1_period, "restock")]
        self.assertEqual((g_b1["state"], g_b1["comparable_samples"], g_b1["direction"]), ("ok", 1, "below_estimate"))
        self.assertAlmostEqual(g_b1["net_variance_total"], -200.0, places=4)
        self.assertEqual(g_b1["project_ids"], [f_c2["project_id"]])

        # C2 失败项 A13：scope=restock 与时间窗筛选须返回该可比补货记录
        only_rst = self.analytics(scope="restock")["projects"]
        self.assertEqual(len(only_rst["comparable"]), 1)
        self.assertEqual(only_rst["comparable"][0]["period"], batch1_period)
        self.assertAlmostEqual(only_rst["comparable"][0]["net_variance"], -200.0, places=4)
        win_c2 = self.analytics(window_from="2020-01-01T00:00:00Z", window_to="2030-01-01T00:00:00Z")["projects"]
        self.assertEqual(win_c2["summary"]["comparable_samples"], 2)

        # ------------------------------------------------------------
        # 2) 两批补货（同一项目第 1 批 + 第 2 批互不覆盖）+ 另一项目第 1 批按完整周期汇聚
        # ------------------------------------------------------------
        with unittest.mock.patch.object(webfollow_w5, "utc_now", return_value="2026-12-08T08:50:00Z"):
            st, body = self.post_action(
                f_c2["project_id"],
                self.actuals_body(
                    f_c2, p_c2_after_b1, "restock",
                    period=batch2_period, revenue=float(sec_res["revenue"]) + 320.0,
                ),
            )
        self.assertEqual(st, 200, body)
        p_c2_after_b2 = body["data"]["project"]
        c2_b2_id = next(a["actual_id"] for a in p_c2_after_b2["actuals"] if a["period"] == batch2_period)

        f_peer = self.fixtures["b_peer"]
        p_peer = self.delivered(f_peer)
        sec_peer_res = self.baseline_section(f_peer, "restock")
        st, body = self.post_action(
            f_peer["project_id"],
            self.actuals_body(f_peer, p_peer, "primary"),
        )
        self.assertEqual(st, 200, body)
        st, body = self.post_action(
            f_peer["project_id"],
            self.actuals_body(
                f_peer, body["data"]["project"], "restock",
                period=batch1_period, revenue=float(sec_peer_res["revenue"]) + 150.0,
            ),
        )
        self.assertEqual(st, 200, body)

        d_two = self.analytics()["projects"]
        self.assertEqual(d_two["summary"]["total_projects"], 2)
        # f_c2 占 3 条（primary + 补货第1批 + 补货第2批），f_peer 占 2 条（primary + 补货第1批）
        self.assertEqual(d_two["summary"]["total_entries"], 5)
        self.assertEqual(d_two["summary"]["comparable_samples"], 5)
        comp_two = {(e["project_id"], e["scope"], e["period"]): e for e in d_two["comparable"]}
        self.assertAlmostEqual(comp_two[(f_c2["project_id"], "restock", batch1_period)]["net_variance"], -200.0, places=4)
        self.assertAlmostEqual(comp_two[(f_c2["project_id"], "restock", batch2_period)]["net_variance"], 320.0, places=4)
        self.assertEqual(comp_two[(f_c2["project_id"], "restock", batch2_period)]["actual_id"], c2_b2_id)
        self.assertAlmostEqual(comp_two[(f_peer["project_id"], "restock", batch1_period)]["net_variance"], 150.0, places=4)

        groups_two = {(g["currency"], g["period"], g["scope"]): g for g in d_two["groups"]}
        g_two_b1 = groups_two[("USD", batch1_period, "restock")]
        g_two_b2 = groups_two[("USD", batch2_period, "restock")]
        self.assertEqual(g_two_b1["comparable_samples"], 2)
        self.assertAlmostEqual(g_two_b1["net_variance_total"], -50.0, places=4)  # -200 + 150
        self.assertEqual(g_two_b1["project_ids"], sorted([f_c2["project_id"], f_peer["project_id"]]))
        self.assertEqual(g_two_b2["comparable_samples"], 1)
        self.assertAlmostEqual(g_two_b2["net_variance_total"], 320.0, places=4)
        self.assertEqual(g_two_b2["project_ids"], [f_c2["project_id"]])

        # ------------------------------------------------------------
        # 3) 同批更新（同一补货批次内同秒连续登记两次，按 event_seq 取最新；第 2 批完全不受影响）
        # ------------------------------------------------------------
        with unittest.mock.patch.object(webfollow_w5, "utc_now", return_value="2026-12-08T09:00:00Z"):
            st1, upd1 = self.post_action(
                f_c2["project_id"],
                self.actuals_body(
                    f_c2, p_c2_after_b2, "restock",
                    period=batch1_period, revenue=float(sec_res["revenue"]) - 500.0,
                ),
            )
            self.assertEqual(st1, 200, upd1)
            st2, upd2 = self.post_action(
                f_c2["project_id"],
                self.actuals_body(
                    f_c2, upd1["data"]["project"], "restock",
                    period=batch1_period, revenue=float(sec_res["revenue"]) + 180.0,
                ),
            )
            self.assertEqual(st2, 200, upd2)
        p_c2_after_upd = upd2["data"]["project"]
        c2_b1_latest_id = next(a["actual_id"] for a in p_c2_after_upd["actuals"] if a["period"] == batch1_period)
        self.assertNotEqual(c2_b1_latest_id, c2_b1_first_id)

        d_upd = self.analytics()["projects"]
        comp_upd = {(e["project_id"], e["scope"], e["period"]): e for e in d_upd["comparable"]}
        b1_after = comp_upd[(f_c2["project_id"], "restock", batch1_period)]
        b2_after = comp_upd[(f_c2["project_id"], "restock", batch2_period)]
        # 第 1 批累计 3 次登记，按同秒 event_seq 取最新一条（+180）
        self.assertEqual((b1_after["actual_id"], b1_after["actuals_count"]), (c2_b1_latest_id, 3))
        self.assertEqual(b1_after["actual_recorded_at"], "2026-12-08T09:00:00Z")
        self.assertIsInstance(b1_after["actual_event_seq"], int)
        self.assertAlmostEqual(b1_after["net_variance"], 180.0, places=4)
        self.assertEqual(b1_after["direction"], "above_estimate")
        # 第 2 批保持不变
        self.assertEqual((b2_after["actual_id"], b2_after["actuals_count"]), (c2_b2_id, 1))
        self.assertAlmostEqual(b2_after["net_variance"], 320.0, places=4)
        # 第 1 批汇总组同步更新为 180 + 150 = 330
        g_upd_b1 = {(g["currency"], g["period"], g["scope"]): g for g in d_upd["groups"]}[("USD", batch1_period, "restock")]
        self.assertAlmostEqual(g_upd_b1["net_variance_total"], 330.0, places=4)

        # ------------------------------------------------------------
        # 4) 非法周期全边界：
        #    - primary 带基准周期后缀（如「单次整批 · 补货第1批」）→ period_mismatch
        #    - restock 不以基准周期为前缀 / 空周期 / 同时币种不符+非法周期 → 均不建垃圾分组，且不干扰合法补货批次
        # ------------------------------------------------------------
        # 4a) primary 带基准周期前缀后缀（必须严格相等，不允许后缀）
        f_pri_bad = self.fixtures["a_pri_illegal"]
        p_pri_bad = self.delivered(f_pri_bad)
        pri_base_period = p_pri_bad["baseline"]["period"]
        pri_suffix_period = f"{pri_base_period} · 补货第1批"
        self.assertEqual(
            self.post_action(f_pri_bad["project_id"], self.actuals_body(f_pri_bad, p_pri_bad, "primary"))[0], 200
        )
        self.sql("UPDATE webfollow_actuals SET period = ? WHERE opportunity_key = ?",
                 pri_suffix_period, f_pri_bad["opportunity_key"])

        # 4b) 在 f_c2 上再录一条合法补货后篡改为无基准前缀的非法周期、以及一条篡改为空周期、以及一条同时改币种+非法周期
        p_cur = p_c2_after_upd
        illegal_ids: dict[str, str] = {}
        for label, bad_period, bad_currency in (
            ("no_prefix", "其他周期 · 补货第1批", None),
            ("empty_period", "", None),
            ("bad_cur_and_period", "非法双错周期", "EUR"),
        ):
            st_x, bx = self.post_action(
                f_c2["project_id"],
                self.actuals_body(f_c2, p_cur, "restock", period=f"{base_period} · 临时-{label}"),
            )
            self.assertEqual(st_x, 200, bx)
            p_cur = bx["data"]["project"]
            aid = next(a["actual_id"] for a in p_cur["actuals"] if a["period"] == f"{base_period} · 临时-{label}")
            illegal_ids[label] = aid
            if bad_currency is not None:
                self.sql("UPDATE webfollow_actuals SET period = ?, currency = ? WHERE actual_id = ?",
                         bad_period, bad_currency, aid)
            else:
                self.sql("UPDATE webfollow_actuals SET period = ? WHERE actual_id = ?", bad_period, aid)

        before_fp = _db_fingerprint(self.wb.db_path)
        d_ill = self.analytics()["projects"]
        self.assertEqual(_db_fingerprint(self.wb.db_path), before_fp)

        # 原本 5 条合法可比条目全部完好保留，未被非法记录覆盖
        self.assertEqual(d_ill["summary"]["comparable_samples"], 5)
        self.assertEqual(d_ill["summary"]["incomparable_count"], 4)
        inc_by_aid = {e["actual_id"]: e for e in d_ill["incomparable"]}

        # primary 带后缀 → period_mismatch
        pri_bad_row = next(e for e in d_ill["incomparable"] if e["project_id"] == f_pri_bad["project_id"])
        self.assertEqual(pri_bad_row["reason_code"], "period_mismatch")
        self.assertEqual(pri_bad_row["period"], pri_suffix_period)
        self.assertIsNone(pri_bad_row["net_variance"])
        self.assertIsNone(pri_bad_row["direction"])

        # restock 无前缀 → period_mismatch
        no_pre_row = inc_by_aid[illegal_ids["no_prefix"]]
        self.assertEqual(no_pre_row["reason_code"], "period_mismatch")
        self.assertEqual(no_pre_row["period"], "其他周期 · 补货第1批")
        self.assertIn("前缀", no_pre_row["reason"])
        self.assertIsNone(no_pre_row["net_variance"])

        # restock 空周期 → period_mismatch 且 period=None
        empty_row = inc_by_aid[illegal_ids["empty_period"]]
        self.assertEqual(empty_row["reason_code"], "period_mismatch")
        self.assertIsNone(empty_row["period"])
        self.assertIsNone(empty_row["net_variance"])

        # restock 币种与周期双错 → currency_mismatch 且绝不凭空建「非法双错周期」组
        both_bad_row = inc_by_aid[illegal_ids["bad_cur_and_period"]]
        self.assertEqual(both_bad_row["reason_code"], "currency_mismatch")
        self.assertEqual(both_bad_row["period"], "非法双错周期")
        self.assertIsNone(both_bad_row["net_variance"])

        # groups 中绝不能出现任何非法周期分组
        group_periods = {g["period"] for g in d_ill["groups"]}
        for forbidden in (pri_suffix_period, "其他周期 · 补货第1批", "非法双错周期", ""):
            self.assertNotIn(forbidden, group_periods)


if __name__ == "__main__":
    unittest.main()
