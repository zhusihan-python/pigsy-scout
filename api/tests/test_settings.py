"""M9-A 系统设置与数据源配置后端离线测试。

全部在隔离临时目录与独立回环端口运行，不触碰运营库、既有服务与外网：
1. 守卫与默认只读：未配置 --admin-config 时保留 /health 与 /capability，读写一律 503；
   开放管理后校验 Host / 同源 / CSRF / JSON，/settings 仅 GET；GET 经 ?mode=ro 零写入；
   读取与保存均不触发探测、调度 tick、外联或冻结指标变化。
2. A1 / A3 连接器、授权记录 vs 凭据配置 vs 平台实际验证三态区分，以及采购/博主双路径
   forbidden / missing_auth / allowed 的采集前拦截与受影响 Scout 联动。
3. A2 / A3 幂等创建与编辑（重放不重复创建、同键不同载荷 409）、乐观并发 409、
   失败原子回滚无部分写入、脱敏占位符不可覆盖原配置、拒绝凭据字段/密钥/任意本机路径/
   符号链接逃逸/含凭据 URL 及错误脱敏。
4. A1 / A2 / A6 Scout 调度状态汇总、M4 编辑/暂停/恢复联动、计划启用/实际运行/数据新鲜度/
   服务存活四维分列与异常上报（含失败/中断运行与评论积压），无证据不推断在线。
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import tempfile
import threading
import unittest
import unittest.mock
import urllib.parse
import urllib.request
from pathlib import Path

from api.app import create_app
from api.tests import synthetic
from api.tests.support import Server
from api.tests.test_admin import AdminServer, make_admin_config
from api.tests.test_suppliers import _captured_logs
from pigsy_scout import find_tender, workbench as wb_mod, youtube_discovery as yt_discovery

REPO = Path(__file__).resolve().parent.parent.parent
SETTINGS_PATH = "/api/v1/admin/settings"
SOURCES_PATH = "/api/v1/admin/sources"


def _db_fingerprint(db_path: Path) -> tuple[int, dict[str, int]]:
    """以只读连接读取 SQLite data_version 与全部表行数，证明只读查询零写入。"""

    with contextlib.closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        data_version = int(conn.execute("PRAGMA data_version").fetchone()[0])
        tables = sorted(
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        )
        counts = {t: int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]) for t in tables}
    return data_version, counts


def _forbid_network(*_args, **_kwargs):
    raise AssertionError("M9-A 设置读取或保存触发了意外的外部网络请求")


class SettingsGuardAndIsolationTest(unittest.TestCase):
    """默认只读、访问边界、只读零写入与零副作用（不触发探测/tick/外联/冻结指标变化）。"""

    def test_without_admin_config_preserves_health_capability_and_refuses_503(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-m9-readonly-") as raw:
            tmp = Path(raw)
            srv = AdminServer(tmp, admin_config=None)
            try:
                st, health = srv.req("GET", "/api/v1/health")
                self.assertEqual(st, 200)
                self.assertEqual(health["status"], "ok")
                self.assertEqual(health["version"], "v1")

                st, cap = srv.req("GET", "/api/v1/admin/capability")
                self.assertEqual(st, 200)
                self.assertFalse(cap["data"]["write_enabled"])
                self.assertEqual(cap["data"]["reason_code"], "admin_not_configured")
                self.assertIsNone(cap["data"]["csrf_token"])

                for method, path, body in (
                    ("GET", SETTINGS_PATH, None),
                    ("GET", SOURCES_PATH, None),
                    ("GET", f"{SOURCES_PATH}/find-tender-replay", None),
                    ("POST", SOURCES_PATH, {"name": "x"}),
                    ("POST", f"{SOURCES_PATH}/find-tender-replay", {"expected_version": 1}),
                ):
                    st, payload = srv.req(method, path, body)
                    self.assertEqual((st, payload["error"]["code"]), (503, "admin_not_configured"), (method, path))
                    self.assertEqual(sorted(payload["error"]), ["code", "message", "request_id"])
                    self.assertTrue(payload["error"]["request_id"])
            finally:
                srv.stop()

    def test_write_guards_read_only_methods_and_zero_side_effects_with_real_frozen(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-m9-guards-") as raw:
            tmp = Path(raw)
            real_dir = tmp / "real-data"
            real_dir.mkdir()
            snap, batch_db = synthetic.build_batch(
                real_dir, "m9op", cutoff=synthetic.MATURE_CUTOFF, count=5, with_tasks=True
            )
            real_cfg = real_dir / "real.json"
            real_cfg.write_text(
                json.dumps(
                    {"batches": [{"id": "m9op", "label": "M9 冻结批", "snapshot": snap.name, "db": batch_db.name}]},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            admin_cfg = make_admin_config(tmp, workbench_db="m9-admin.sqlite")
            app = create_app(dist_dir=tmp / "dist", real_config=real_cfg, admin_config=admin_cfg)
            server = Server(dist=tmp / "dist", app=app).start()
            srv = AdminServer.__new__(AdminServer)
            srv.tmp = tmp
            srv.admin_config = admin_cfg
            srv.app = app
            srv.admin = app.state.admin
            srv.server = server
            srv.token = ""
            try:
                st, cap = srv.req("GET", "/api/v1/admin/capability")
                self.assertEqual(st, 200)
                srv.token = cap["data"]["csrf_token"]

                # 先记录冻结指标基线，验证后续设置读写绝不改变历史指标
                st, metrics_before = srv.req("GET", "/api/v1/metrics?mode=real")
                self.assertEqual(st, 200)

                # Host 守卫（读与写）
                for method, path, body in (
                    ("GET", SETTINGS_PATH, None),
                    ("GET", SOURCES_PATH, None),
                    ("POST", SOURCES_PATH, {}),
                ):
                    st, payload = srv.req(method, path, body, host="evil.example:8802")
                    self.assertEqual((st, payload["error"]["code"]), (403, "host_not_allowed"), (method, path))

                # /settings 仅 GET
                for method in ("POST", "PUT", "DELETE"):
                    st, payload = srv.req(method, SETTINGS_PATH, {})
                    self.assertEqual((st, payload["error"]["code"]), (405, "method_not_allowed"), method)

                # 写入 Origin / CSRF / JSON 守卫
                st, payload = srv.req("POST", SOURCES_PATH, {}, headers={"X-CSRF-Token": srv.token, "Origin": ""})
                self.assertEqual((st, payload["error"]["code"]), (403, "origin_required"))
                st, payload = srv.req(
                    "POST", SOURCES_PATH, {}, headers={"X-CSRF-Token": srv.token, "Origin": "http://evil.example"}
                )
                self.assertEqual((st, payload["error"]["code"]), (403, "origin_not_allowed"))
                st, payload = srv.req(
                    "POST", SOURCES_PATH, {}, headers={"Origin": f"http://127.0.0.1:{srv.port}"}
                )
                self.assertEqual((st, payload["error"]["code"]), (403, "csrf_required"))
                st, payload = srv.req(
                    "POST", SOURCES_PATH, {},
                    headers={"Origin": f"http://127.0.0.1:{srv.port}", "X-CSRF-Token": "bad-token"},
                )
                self.assertEqual((st, payload["error"]["code"]), (403, "csrf_invalid"))
                st, payload = srv.req("POST", SOURCES_PATH, {}, media="text/plain")
                self.assertEqual((st, payload["error"]["code"]), (415, "json_required"))

                # 404 未知来源
                for method, body in (("GET", None), ("POST", {
                    "expected_version": 1, "idempotency_key": "k-404", "operator": "ops", "name": "x",
                })):
                    st, payload = srv.req(method, f"{SOURCES_PATH}/src-nonexistent", body)
                    self.assertEqual((st, payload["error"]["code"]), (404, "not_found"), method)

                # 只读读取零写入 + 零外联
                db_path = tmp / "m9-admin.sqlite"
                fp_before = _db_fingerprint(db_path)
                with unittest.mock.patch.object(urllib.request, "urlopen", side_effect=_forbid_network):
                    st, settings_res = srv.req("GET", SETTINGS_PATH)
                    self.assertEqual(st, 200, settings_res)
                    st, sources_res = srv.req("GET", SOURCES_PATH)
                    self.assertEqual(st, 200, sources_res)
                    st, detail_res = srv.req("GET", f"{SOURCES_PATH}/find-tender-replay")
                    self.assertEqual(st, 200, detail_res)
                self.assertEqual(_db_fingerprint(db_path), fp_before)

                # 验证 real_frozen 配置元数据与不触碰冻结指标
                wb_health = settings_res["data"]["health"]["workbench"]
                self.assertTrue(wb_health["real_frozen_configured"])
                self.assertGreaterEqual(wb_health["real_frozen_batch_count"], 1)
                self.assertIsNone(settings_res["data"]["schedules"]["scheduler"]["last_tick_at"])

                # 写入新来源也不触发探测、调度 tick、限流占位或历史指标变化
                with unittest.mock.patch.object(urllib.request, "urlopen", side_effect=_forbid_network):
                    st, created = srv.req("POST", SOURCES_PATH, {
                        "name": "离线新建采购回放",
                        "connector": "find_tender",
                        "access_mode": "replay_file",
                        "description": "测试零副作用",
                        "data_scope": "录制样本",
                        "auth_subject": "UK OGL v3.0 录制测试",
                        "auth_record_ref": "AUTH-2026-ZERO",
                        "allowed_purposes": ["procurement_scouting"],
                        "usage_policy": "allowed",
                        "auth_note": "仅离线回放",
                        "rate_limit_per_hour": 30,
                        "endpoint_or_path": "fixtures/fts-2026-11-30.json",
                        "idempotency_key": "k-zero-side-effect",
                        "operator": "ops-a",
                    })
                    self.assertEqual(st, 200, created)
                _, counts_after = _db_fingerprint(db_path)
                self.assertEqual(counts_after["runs"], 0)
                self.assertEqual(counts_after["scout_schedule_runs"], 0)
                self.assertEqual(counts_after["source_requests"], 0)
                self.assertIsNone(srv.admin.last_tick_at)

                st, metrics_after = srv.req("GET", "/api/v1/metrics?mode=real")
                self.assertEqual(st, 200)
                self.assertEqual(metrics_after["data"], metrics_before["data"])
            finally:
                srv.stop()


class SettingsAuthAndConnectorTest(unittest.TestCase):
    """A1/A3：授权记录 vs 凭据配置 vs 平台验证三态区分，双路径安全配置与采集前拦截。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="pigsy-m9-auth-")
        self.tmp = Path(self._tmp.name)
        self.srv = AdminServer(self.tmp, make_admin_config(self.tmp))
        self.srv.token = self.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]

    def tearDown(self):
        self.srv.stop()
        self._tmp.cleanup()

    def test_distinguishes_auth_record_credential_config_and_live_verification(self):
        with unittest.mock.patch.object(urllib.request, "urlopen", side_effect=_forbid_network):
            st, body = self.srv.req("GET", SETTINGS_PATH)
            self.assertEqual(st, 200, body)
            data = body["data"]

            # 1. Find a Tender 在线源：已授权且无需密钥，但无实测运行证据 -> verification=unknown，live_platform_verified=False
            st, fts_api = self.srv.req("GET", f"{SOURCES_PATH}/find-tender-api")
            self.assertEqual(st, 200)
            f = fts_api["data"]
            self.assertTrue(f["authorization"]["allowed"])
            self.assertFalse(f["authorization"]["pre_collection_intercept"])
            self.assertTrue(f["authorization"]["replay_only_blocked"])
            self.assertEqual(f["credential"]["requirement"], "none")
            self.assertEqual(f["credential"]["status"], "not_required")
            self.assertFalse(f["credential"]["accepts_api_input"])
            self.assertEqual(f["verification"]["status"], "unknown")
            self.assertFalse(f["verification"]["live_platform_verified"])
            self.assertTrue(f["endpoint_fixed"])

            # 2. YouTube 公开只读源：未配置服务端密钥 -> credential=not_configured，verification=unknown
            st, yt_before = self.srv.req("GET", f"{SOURCES_PATH}/youtube-public-api")
            self.assertEqual(st, 200)
            y0 = yt_before["data"]
            self.assertTrue(y0["authorization"]["allowed"])
            self.assertEqual(y0["credential"]["requirement"], "server_api_key_file")
            self.assertEqual(y0["credential"]["status"], "not_configured")
            self.assertFalse(y0["credential"]["accepts_api_input"])
            self.assertIsNotNone(y0["credential"]["next_step"])
            self.assertEqual(y0["verification"]["status"], "unknown")
            self.assertFalse(y0["verification"]["live_platform_verified"])

            # 3. 即使配置了服务端密钥文件，credential=configured 但未实际运行，verification 仍是 unknown，且不泄露密钥与路径
            secret_token = "AIzaSyDummyServerOnlyKey1234567890"
            key_path = self.tmp / "yt-secret-key.txt"
            key_path.write_text(secret_token + "\n", encoding="utf-8")
            self.srv.admin.wb.youtube_api_key_file = str(key_path)
            st, yt_after = self.srv.req("GET", f"{SOURCES_PATH}/youtube-public-api")
            self.assertEqual(st, 200)
            y1 = yt_after["data"]
            self.assertEqual(y1["credential"]["status"], "configured")
            self.assertEqual(y1["verification"]["status"], "unknown")
            self.assertFalse(y1["verification"]["live_platform_verified"])
            serialized = json.dumps(yt_after, ensure_ascii=False)
            self.assertNotIn(secret_token, serialized)
            self.assertNotIn(str(self.tmp), serialized)
            self.assertNotIn("yt-secret-key.txt", serialized)

            # 4. 候选平台（Shopify / Amazon SP-API）在 platforms 矩阵中明确为 pending_integration / unknown
            by_pid = {p["platform_id"]: p for p in data["platforms"]}
            for cand_id in ("shopify", "amazon-sp-api"):
                self.assertIn(cand_id, by_pid)
                self.assertEqual(by_pid[cand_id]["integration_status"], "candidate")
                self.assertEqual(by_pid[cand_id]["authorization_status"], "pending_integration")
                self.assertEqual(by_pid[cand_id]["verification_status"], "unknown")
                self.assertFalse(by_pid[cand_id]["live_platform_verified"])
                self.assertTrue(by_pid[cand_id]["next_step"])

    def test_procurement_and_creator_sources_auth_enforcement_and_affected_scouts(self):
        # 1. 路径 A：禁止采集（forbidden）与缺授权（missing_auth）在采集前拦截
        for policy, expected_auth_status, expected_ver in (
            ("forbidden", "forbidden", "blocked"),
            ("missing_auth", "missing_auth", "pending_authorization"),
        ):
            st, created = self.srv.req("POST", SOURCES_PATH, {
                "name": f"采购-{policy}",
                "connector": "find_tender",
                "access_mode": "replay_file",
                "data_scope": "OCDS 录制包",
                "auth_subject": "" if policy == "missing_auth" else "禁止示例",
                "allowed_purposes": ["procurement_scouting"],
                "usage_policy": policy,
                "auth_note": f"策略为 {policy}",
                "rate_limit_per_hour": 60,
                "endpoint_or_path": "fixtures/fts-2026-11-30.json",
                "idempotency_key": f"k-proc-{policy}",
                "operator": "ops",
            })
            self.assertEqual(st, 200, created)
            src = created["data"]["source"]
            self.assertFalse(src["authorization"]["allowed"])
            self.assertTrue(src["authorization"]["pre_collection_intercept"])
            self.assertEqual(src["authorization"]["status"], expected_auth_status)
            self.assertEqual(src["verification"]["status"], expected_ver)
            self.assertIsNotNone(src["authorization"]["next_step"])

            st, sc = self.srv.req("POST", "/api/v1/admin/scouts", {
                "name": f"采购探测-{policy}",
                "path_type": "procurement",
                "source_id": src["source_id"],
            })
            self.assertEqual(st, 200, sc)
            scout_id = sc["data"]["scout_id"]
            st, run = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {})
            self.assertEqual(st, 200, run)
            done = self.srv.run_to_finish(run["data"]["run_id"])
            self.assertEqual(done["status"], "blocked")
            self.assertEqual(done["auth_status"], expected_auth_status)
            self.assertEqual(done["item_count"], 0)
            self.assertEqual(done["evidence_count"], 0)

        # 2. 路径 A：allowed 但 auth_subject 为空 -> 仍按 missing_auth 拦截
        st, no_subj = self.srv.req("POST", SOURCES_PATH, {
            "name": "采购-缺主体",
            "connector": "find_tender",
            "access_mode": "replay_file",
            "auth_subject": "",
            "allowed_purposes": ["procurement_scouting"],
            "usage_policy": "allowed",
            "rate_limit_per_hour": 60,
            "endpoint_or_path": "fixtures/fts-2026-11-30.json",
            "idempotency_key": "k-proc-no-subj",
            "operator": "ops",
        })
        self.assertEqual(st, 200, no_subj)
        self.assertEqual(no_subj["data"]["source"]["authorization"]["status"], "missing_auth")
        self.assertTrue(no_subj["data"]["source"]["authorization"]["pre_collection_intercept"])

        # 3. 路径 A：合法 allowed 来源 -> 运行成功，verification=local_verified 且 live_platform_verified=False；
        #    随后把该来源改为 forbidden -> 历史运行不受影响，下一次采集立刻在请求前阻断
        st, ok_proc = self.srv.req("POST", SOURCES_PATH, {
            "name": "采购-已授权回放",
            "connector": "find_tender",
            "access_mode": "replay_file",
            "data_scope": "OCDS 10 条录制包",
            "auth_subject": "UK OGL v3.0 授权回放",
            "auth_record_ref": "OGL-2026-001",
            "allowed_purposes": ["procurement_scouting"],
            "usage_policy": "allowed",
            "auth_note": "合规采购回放",
            "rate_limit_per_hour": 60,
            "endpoint_or_path": "fixtures/fts-2026-11-30.json",
            "idempotency_key": "k-proc-ok",
            "operator": "ops",
        })
        self.assertEqual(st, 200, ok_proc)
        src_ok_id = ok_proc["data"]["source"]["source_id"]

        st, sc_ok = self.srv.req("POST", "/api/v1/admin/scouts", {
            "name": "采购探测-正常",
            "path_type": "procurement",
            "source_id": src_ok_id,
        })
        self.assertEqual(st, 200, sc_ok)
        scout_ok_id = sc_ok["data"]["scout_id"]
        st, run1 = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_ok_id}/runs", {})
        self.assertEqual(st, 200, run1)
        done1 = self.srv.run_to_finish(run1["data"]["run_id"])
        self.assertEqual(done1["status"], "succeeded")
        self.assertGreater(done1["item_count"], 0)

        st, detail_after_run = self.srv.req("GET", f"{SOURCES_PATH}/{src_ok_id}")
        self.assertEqual(st, 200)
        d = detail_after_run["data"]
        self.assertEqual(d["verification"]["status"], "local_verified")
        self.assertFalse(d["verification"]["live_platform_verified"])
        self.assertEqual(d["verification"]["evidence_run_id"], done1["run_id"])
        self.assertEqual(d["affected_scout_count"], 1)
        self.assertEqual(d["affected_scouts"][0]["scout_id"], scout_ok_id)
        self.assertTrue(d["affected_scouts"][0]["uses_in_latest"])
        self.assertEqual(d["authorization"]["auth_record_ref"], "OGL-2026-001")

        # 撤权为 forbidden
        st, revoked = self.srv.req("POST", f"{SOURCES_PATH}/{src_ok_id}", {
            "expected_version": 1,
            "idempotency_key": "k-proc-revoke",
            "operator": "ops",
            "usage_policy": "forbidden",
            "auth_note": "合规复核撤权",
        })
        self.assertEqual(st, 200, revoked)
        self.assertEqual(revoked["data"]["source"]["version"], 2)
        self.assertTrue(revoked["data"]["source"]["authorization"]["pre_collection_intercept"])

        # 下一次采集被阻断，历史运行记录完好
        st, run2 = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_ok_id}/runs", {})
        self.assertEqual(st, 200, run2)
        done2 = self.srv.run_to_finish(run2["data"]["run_id"])
        self.assertEqual(done2["status"], "blocked")
        self.assertEqual(done2["auth_status"], "forbidden")
        st, old_run = self.srv.req("GET", f"/api/v1/admin/runs/{done1['run_id']}")
        self.assertEqual((st, old_run["data"]["status"], old_run["data"]["item_count"]), (200, "succeeded", done1["item_count"]))

        # 4. 路径 B：博主发现导出（字段权限配置）与博主运营输入
        st, cd_src = self.srv.req("POST", SOURCES_PATH, {
            "name": "博主发现-自定义权限",
            "connector": "creator_discovery",
            "access_mode": "creator_export_file",
            "data_scope": "YouTube 博主画像导出（模拟）",
            "auth_subject": "博主发现合规导出许可",
            "auth_record_ref": "AUTH-CD-009",
            "allowed_purposes": ["creator_scouting"],
            "usage_policy": "allowed",
            "auth_note": "国籍与性别保持未授权",
            "rate_limit_per_hour": 120,
            "endpoint_or_path": "fixtures/creator-discovery/simulated-youtube.json",
            "config": {
                "platform": "youtube",
                "field_permissions": {
                    "category": "granted",
                    "creator_location": "granted",
                    "followers": "granted",
                    "creator_nationality": "not_granted",
                    "creator_gender": "not_granted",
                },
            },
            "idempotency_key": "k-cd-create",
            "operator": "ops-b",
        })
        self.assertEqual(st, 200, cd_src)
        cd_data = cd_src["data"]["source"]
        self.assertEqual(cd_data["config"]["platform"], "youtube")
        self.assertEqual(cd_data["config"]["field_permissions"]["category"], "granted")
        self.assertEqual(cd_data["config"]["field_permissions"]["creator_nationality"], "not_granted")
        self.assertEqual(cd_data["config"]["field_permissions"]["audience_gender"], "not_granted")

        # 编辑博主发现导出的单个字段权限并清空 auth_record_ref，验证未提交的字段权限保持不变
        st, cd_edited = self.srv.req("POST", f"{SOURCES_PATH}/{cd_data['source_id']}", {
            "expected_version": 1,
            "idempotency_key": "k-cd-edit",
            "operator": "ops-b",
            "clear_auth_record_ref": True,
            "config": {"field_permissions": {"audience_region": "granted"}},
        })
        self.assertEqual(st, 200, cd_edited)
        cd_e = cd_edited["data"]["source"]
        self.assertEqual(cd_e["version"], 2)
        self.assertIsNone(cd_e["authorization"]["auth_record_ref"])
        self.assertEqual(cd_e["config"]["field_permissions"]["category"], "granted")
        self.assertEqual(cd_e["config"]["field_permissions"]["audience_region"], "granted")
        self.assertEqual(cd_e["config"]["field_permissions"]["creator_nationality"], "not_granted")

        # 同时给 clear_auth_record_ref=True 和 auth_record_ref -> 422
        st, conflict_ref = self.srv.req("POST", f"{SOURCES_PATH}/{cd_data['source_id']}", {
            "expected_version": 2,
            "idempotency_key": "k-cd-edit-bad-ref",
            "operator": "ops-b",
            "clear_auth_record_ref": True,
            "auth_record_ref": "AUTH-NEW",
        })
        self.assertEqual((st, conflict_ref["error"]["code"]), (422, "invalid_parameter"))

        # 5. Find a Tender 官方 API 安全配置（允许阶段与分页参数，自动绑定官方 URL）
        st, fts_custom = self.srv.req("POST", SOURCES_PATH, {
            "name": "英国采购-规划阶段",
            "connector": "find_tender",
            "access_mode": "api",
            "data_scope": "planning 阶段公开公告",
            "auth_subject": "UK OGL v3.0",
            "allowed_purposes": ["procurement_scouting"],
            "usage_policy": "allowed",
            "rate_limit_per_hour": 45,
            "config": {"stages": "planning", "page_size": 25, "max_window_minutes": 240},
            "idempotency_key": "k-fts-api-custom",
            "operator": "ops-a",
        })
        self.assertEqual(st, 200, fts_custom)
        self.assertEqual(fts_custom["data"]["source"]["endpoint_or_path"], find_tender.API_URL)
        self.assertEqual(fts_custom["data"]["source"]["config"]["stages"], "planning")
        self.assertEqual(fts_custom["data"]["source"]["config"]["page_size"], 25)

        # 6. 来源列表筛选、排序、分页（含中文关键词 URL 编码检索）
        q_encoded = urllib.parse.quote("博主发现-自定义权限")
        st, filtered = self.srv.req(
            "GET", f"{SOURCES_PATH}?connector=creator_discovery&usage_policy=allowed&purpose=creator_scouting&q={q_encoded}"
        )
        self.assertEqual(st, 200, filtered)
        self.assertEqual(filtered["data"]["total"], 1)
        self.assertEqual(filtered["data"]["items"][0]["source_id"], cd_data["source_id"])

        st, live_only = self.srv.req("GET", f"{SOURCES_PATH}?recorded_only=false")
        self.assertEqual(st, 200)
        self.assertTrue(all(not item["is_recorded"] for item in live_only["data"]["items"]))
        self.assertGreaterEqual(live_only["data"]["total"], 3)


class SettingsWriteSafetyTest(unittest.TestCase):
    """A2/A3：幂等重试、409 冲突、失败无部分写入、脱敏占位保护、越界/密钥/凭据 URL 拒绝与错误脱敏。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="pigsy-m9-safety-")
        self.tmp = Path(self._tmp.name)
        self.srv = AdminServer(self.tmp, make_admin_config(self.tmp))
        self.srv.token = self.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]

    def tearDown(self):
        self.srv.stop()
        self._tmp.cleanup()

    def test_idempotent_create_edit_version_conflict_and_atomic_rollback(self):
        base_payload = {
            "name": "幂等测试来源",
            "connector": "operator",
            "access_mode": "operator_file",
            "description": "路径 B 授权输入",
            "data_scope": "受众信号",
            "auth_subject": "博主授权记录 #1",
            "auth_record_ref": "AUTH-B-001",
            "allowed_purposes": ["creator_scouting"],
            "usage_policy": "allowed",
            "auth_note": "初始说明",
            "rate_limit_per_hour": 100,
            "endpoint_or_path": "fixtures/m2/simulated-creator-base.json",
            "idempotency_key": "k-idem-create-1",
            "operator": "ops",
        }
        st1, res1 = self.srv.req("POST", SOURCES_PATH, base_payload)
        self.assertEqual(st1, 200, res1)
        self.assertFalse(res1["data"]["write"]["replayed"])
        sid = res1["data"]["source"]["source_id"]
        total_after_first = self.srv.req("GET", SOURCES_PATH)[1]["data"]["total"]

        # 相同键与相同载荷重放 -> 不重复创建
        st2, res2 = self.srv.req("POST", SOURCES_PATH, base_payload)
        self.assertEqual(st2, 200, res2)
        self.assertTrue(res2["data"]["write"]["replayed"])
        self.assertEqual(res2["data"]["source"]["source_id"], sid)
        self.assertEqual(res2["data"]["write"]["record_id"], res1["data"]["write"]["record_id"])
        self.assertEqual(self.srv.req("GET", SOURCES_PATH)[1]["data"]["total"], total_after_first)

        # 同键不同载荷 -> 409 idempotency_payload_mismatch
        st3, res3 = self.srv.req("POST", SOURCES_PATH, {**base_payload, "rate_limit_per_hour": 99})
        self.assertEqual((st3, res3["error"]["code"]), (409, "idempotency_payload_mismatch"))
        self.assertEqual(self.srv.req("GET", SOURCES_PATH)[1]["data"]["total"], total_after_first)

        # 正常编辑 v1 -> v2
        edit_payload = {
            "expected_version": 1,
            "idempotency_key": "k-idem-edit-1",
            "operator": "ops",
            "rate_limit_per_hour": 80,
            "auth_note": "已更新说明",
        }
        st4, res4 = self.srv.req("POST", f"{SOURCES_PATH}/{sid}", edit_payload)
        self.assertEqual(st4, 200, res4)
        self.assertFalse(res4["data"]["write"]["replayed"])
        self.assertEqual(res4["data"]["source"]["version"], 2)
        self.assertEqual(res4["data"]["source"]["rate_limit"]["limit_per_hour"], 80)

        # 编辑重放（仍带旧 expected_version=1 与同键同载荷）-> 幂等返回 replayed=True，不二次加版本
        st5, res5 = self.srv.req("POST", f"{SOURCES_PATH}/{sid}", edit_payload)
        self.assertEqual(st5, 200, res5)
        self.assertTrue(res5["data"]["write"]["replayed"])
        self.assertEqual(res5["data"]["source"]["version"], 2)

        # 过期编辑（新键 + 旧 expected_version=1）-> 409 version_conflict，数据不变
        st6, res6 = self.srv.req("POST", f"{SOURCES_PATH}/{sid}", {
            "expected_version": 1,
            "idempotency_key": "k-stale-edit",
            "operator": "ops",
            "name": "过期覆盖不应生效",
        })
        self.assertEqual((st6, res6["error"]["code"]), (409, "version_conflict"))
        cur = self.srv.req("GET", f"{SOURCES_PATH}/{sid}")[1]["data"]
        self.assertEqual((cur["name"], cur["version"]), ("幂等测试来源", 2))

        # 失败原子回滚：合法 name 变更 + 非法路径引用 -> 422 且 name / version / updated_at 均不部分写入
        before_fail = cur
        st7, res7 = self.srv.req("POST", f"{SOURCES_PATH}/{sid}", {
            "expected_version": 2,
            "idempotency_key": "k-atomic-fail",
            "operator": "ops",
            "name": "不应部分写入的名称",
            "endpoint_or_path": "../escape-secret.json",
        })
        self.assertEqual((st7, res7["error"]["code"]), (422, "config_path_not_allowed"))
        self.assertNotIn("escape-secret", res7["error"]["message"])
        after_fail = self.srv.req("GET", f"{SOURCES_PATH}/{sid}")[1]["data"]
        self.assertEqual(after_fail["name"], before_fail["name"])
        self.assertEqual(after_fail["version"], before_fail["version"])
        self.assertEqual(after_fail["updated_at"], before_fail["updated_at"])
        self.assertEqual(after_fail["endpoint_or_path"], before_fail["endpoint_or_path"])

        # 真并发编辑冲突：两个线程同时以 expected_version=2 提交不同键 -> 恰好一个 200，一个 409 version_conflict
        barrier = threading.Barrier(2)
        results: list[tuple[int, dict]] = []
        lock = threading.Lock()

        def worker(idx: int) -> None:
            barrier.wait(timeout=5)
            res = self.srv.req("POST", f"{SOURCES_PATH}/{sid}", {
                "expected_version": 2,
                "idempotency_key": f"k-race-{idx}",
                "operator": f"ops-{idx}",
                "rate_limit_per_hour": 60 + idx,
            })
            with lock:
                results.append(res)

        threads = [threading.Thread(target=worker, args=(i,)) for i in (1, 2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
        statuses = sorted(r[0] for r in results)
        self.assertEqual(statuses, [200, 409], results)
        conflict = next(r[1] for r in results if r[0] == 409)
        self.assertEqual(conflict["error"]["code"], "version_conflict")
        final_src = self.srv.req("GET", f"{SOURCES_PATH}/{sid}")[1]["data"]
        self.assertEqual(final_src["version"], 3)

    def test_masked_placeholder_cannot_overwrite_original_config(self):
        # 模拟库内已有含本机绝对路径、遗留凭据键与含凭据 URL 的旧来源行
        db_path = self.tmp / "wb.sqlite"
        secret_file = self.tmp / "legacy-secret-source.json"
        secret_file.write_text("{}", encoding="utf-8")
        raw_ep = str(secret_file.resolve())
        raw_note = "旧记录含 https://alice:topsecretpass@example.com/hook?api_key=RAWKEY999"
        with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
            conn.execute(
                """
                INSERT INTO sources (
                    source_id, name, connector, access_mode, description, data_scope,
                    auth_subject, allowed_purposes, usage_policy, auth_note,
                    rate_limit_per_hour, endpoint_or_path, config_json, status,
                    created_at, updated_at
                ) VALUES (?, ?, 'operator', 'operator_file', '旧来源', '样本',
                    '授权主体', '["creator_scouting"]', 'allowed', ?,
                    50, ?, '{"api_key":"sk-legacy-secret-123456"}', 'ready',
                    '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')
                """,
                ("src-legacy-masked", "遗留脱敏来源", raw_note, raw_ep),
            )
            conn.commit()

        # 读取时自动脱敏并标记 masked_fields，不泄露绝对路径、密码与遗留 api_key
        st, detail = self.srv.req("GET", f"{SOURCES_PATH}/src-legacy-masked")
        self.assertEqual(st, 200, detail)
        text_dump = json.dumps(detail, ensure_ascii=False)
        self.assertNotIn(str(self.tmp), text_dump)
        self.assertNotIn("topsecretpass", text_dump)
        self.assertNotIn("RAWKEY999", text_dump)
        self.assertNotIn("sk-legacy-secret", text_dump)
        d = detail["data"]
        self.assertTrue(d["endpoint_masked"])
        self.assertIn("endpoint_or_path", d["masked_fields"])
        self.assertIn("auth_note", d["masked_fields"])
        self.assertIn("config.api_key", d["masked_fields"])

        # 提交脱敏占位文本试图覆盖原配置 -> 一律 422 masked_placeholder_not_allowed，库内原值保持不变
        for idx, bad_patch in enumerate(
            [
                {"endpoint_or_path": d["endpoint_or_path"]},
                {"endpoint_or_path": "[REDACTED]"},
                {"endpoint_or_path": "***"},
                {"auth_note": "••••••"},
                {"auth_subject": "[已脱敏]"},
            ]
        ):
            st, err = self.srv.req("POST", f"{SOURCES_PATH}/src-legacy-masked", {
                "expected_version": 1,
                "idempotency_key": f"k-mask-reject-{idx}",
                "operator": "ops",
                **bad_patch,
            })
            self.assertEqual((st, err["error"]["code"]), (422, "masked_placeholder_not_allowed"), bad_patch)

        # 省略被脱敏字段、仅修改 rate_limit_per_hour -> 成功且原 endpoint_or_path / auth_note / config 原样保留
        st, ok_edit = self.srv.req("POST", f"{SOURCES_PATH}/src-legacy-masked", {
            "expected_version": 1,
            "idempotency_key": "k-mask-safe-edit",
            "operator": "ops",
            "rate_limit_per_hour": 77,
        })
        self.assertEqual(st, 200, ok_edit)
        self.assertEqual(ok_edit["data"]["source"]["version"], 2)
        self.assertEqual(ok_edit["data"]["source"]["rate_limit"]["limit_per_hour"], 77)
        with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
            row = conn.execute(
                "SELECT endpoint_or_path, auth_note, rate_limit_per_hour FROM sources WHERE source_id = ?",
                ("src-legacy-masked",),
            ).fetchone()
        self.assertEqual(row[0], raw_ep)
        self.assertEqual(row[1], raw_note)
        self.assertEqual(row[2], 77)

    def test_rejects_secrets_disallowed_fields_arbitrary_paths_symlinks_and_cred_urls(self):
        # 1. 额外顶层或嵌套凭据键 -> 422 且不回显键名或密钥值
        for body in (
            {
                "name": "坏请求-顶层密钥",
                "connector": "find_tender",
                "access_mode": "replay_file",
                "usage_policy": "allowed",
                "rate_limit_per_hour": 60,
                "endpoint_or_path": "fixtures/fts-2026-11-30.json",
                "idempotency_key": "k-bad-top",
                "operator": "ops",
                "api_key": "sk-topsecret-value-999",
            },
            {
                "name": "坏请求-嵌套密钥",
                "connector": "youtube_public_api",
                "access_mode": yt_discovery.ACCESS_MODE,
                "usage_policy": "allowed",
                "rate_limit_per_hour": 60,
                "config": {"platform": "youtube", "api_key": "sk-nested-value-888"},
                "idempotency_key": "k-bad-nested",
                "operator": "ops",
            },
        ):
            st, err = self.srv.req("POST", SOURCES_PATH, body)
            self.assertEqual(st, 422, err)
            msg = err["error"]["message"]
            self.assertNotIn("api_key", msg)
            self.assertNotIn("sk-", msg)

        # 2. 任意本机绝对路径、上级跳转、file://、盘符、越界符号链接
        outside = self.tmp / "outside-secret.json"
        outside.write_text("{}", encoding="utf-8")
        # 构造单独的允许目录 project_dir + 目录内指向外部的符号链接，确保不污染仓库目录
        isolated_proj = self.tmp / "proj"
        isolated_proj.mkdir()
        link_path = isolated_proj / "escape-link.json"
        os.symlink(outside, link_path)
        self.srv.admin.wb.project_dir = isolated_proj
        try:
            for idx, bad_ref in enumerate(
                [
                    "/etc/passwd",
                    str(outside),
                    "../outside-secret.json",
                    "sub/../../outside-secret.json",
                    "file:///etc/passwd",
                    "C:\\Windows\\win.ini",
                    "escape-link.json",
                ]
            ):
                st, err = self.srv.req("POST", SOURCES_PATH, {
                    "name": f"越界路径-{idx}",
                    "connector": "find_tender",
                    "access_mode": "replay_file",
                    "usage_policy": "allowed",
                    "rate_limit_per_hour": 60,
                    "endpoint_or_path": bad_ref,
                    "idempotency_key": f"k-bad-path-{idx}",
                    "operator": "ops",
                })
                self.assertEqual(st, 422, (bad_ref, err))
                self.assertIn(err["error"]["code"], ("config_path_not_allowed", "path_outside_allowed_dir"))
                self.assertNotIn("outside-secret", err["error"]["message"])
                self.assertNotIn("/etc/passwd", err["error"]["message"])
                self.assertNotIn("escape-link", err["error"]["message"])
        finally:
            self.srv.admin.wb.project_dir = REPO

        # 3. 含凭据 URL、非官方端点、正文携带密钥、未注册连接器、跨连接器非法配置项
        for idx, payload in enumerate(
            [
                {
                    "name": "凭据URL-FTS",
                    "connector": "find_tender",
                    "access_mode": "api",
                    "usage_policy": "allowed",
                    "rate_limit_per_hour": 60,
                    "endpoint_or_path": "https://user:superpass777@www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages",
                    "idempotency_key": "k-cred-url-1",
                    "operator": "ops",
                },
                {
                    "name": "非官方端点-YT",
                    "connector": "youtube_public_api",
                    "access_mode": yt_discovery.ACCESS_MODE,
                    "usage_policy": "allowed",
                    "rate_limit_per_hour": 60,
                    "endpoint_or_path": "https://evil.example/youtube/v3",
                    "idempotency_key": "k-bad-ep-yt",
                    "operator": "ops",
                },
                {
                    "name": "查询参数密钥-YT",
                    "connector": "youtube_public_api",
                    "access_mode": yt_discovery.ACCESS_MODE,
                    "usage_policy": "allowed",
                    "rate_limit_per_hour": 60,
                    "endpoint_or_path": "https://www.googleapis.com/youtube/v3?key=AIzaSyLeakSecretKey1234567890",
                    "idempotency_key": "k-query-key-yt",
                    "operator": "ops",
                },
                {
                    "name": "正文带令牌",
                    "connector": "find_tender",
                    "access_mode": "replay_file",
                    "usage_policy": "allowed",
                    "auth_note": "Authorization: Bearer supersecrettoken987654321",
                    "rate_limit_per_hour": 60,
                    "endpoint_or_path": "fixtures/fts-2026-11-30.json",
                    "idempotency_key": "k-bearer-note",
                    "operator": "ops",
                },
                {
                    "name": "非HTTP凭据URL",
                    "connector": "find_tender",
                    "access_mode": "replay_file",
                    "usage_policy": "allowed",
                    "auth_note": "同步至 postgres://dbadmin:superpass777@db.internal/prod",
                    "rate_limit_per_hour": 60,
                    "endpoint_or_path": "fixtures/fts-2026-11-30.json",
                    "idempotency_key": "k-pg-cred",
                    "operator": "ops",
                },
                {
                    "name": "授权引用含绝对路径",
                    "connector": "find_tender",
                    "access_mode": "replay_file",
                    "usage_policy": "allowed",
                    "auth_record_ref": "/Users/alice/private/auth.pdf",
                    "rate_limit_per_hour": 60,
                    "endpoint_or_path": "fixtures/fts-2026-11-30.json",
                    "idempotency_key": "k-abs-auth-ref",
                    "operator": "ops",
                },
                {
                    "name": "未知连接器",
                    "connector": "custom_unregistered",
                    "access_mode": "api",
                    "usage_policy": "allowed",
                    "rate_limit_per_hour": 60,
                    "endpoint_or_path": "https://example.com/api",
                    "idempotency_key": "k-bad-conn",
                    "operator": "ops",
                },
                {
                    "name": "跨连接器配置项",
                    "connector": "operator",
                    "access_mode": "operator_file",
                    "usage_policy": "allowed",
                    "rate_limit_per_hour": 60,
                    "endpoint_or_path": "fixtures/m2/simulated-creator-base.json",
                    "config": {"stages": "tender"},
                    "idempotency_key": "k-bad-cfg-key",
                    "operator": "ops",
                },
            ]
        ):
            st, err = self.srv.req("POST", SOURCES_PATH, payload)
            self.assertEqual(st, 422, (idx, err))
            msg = err["error"]["message"]
            for secret in ("superpass777", "AIzaSyLeakSecret", "supersecrettoken", "evil.example"):
                self.assertNotIn(secret, msg)


class SettingsScheduleAndHealthTest(unittest.TestCase):
    """A1/A2/A6：调度状态汇总、M4 复用与四维健康状态（计划启用 / 实际运行 / 数据新鲜度 / 服务存活）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="pigsy-m9-sched-")
        self.tmp = Path(self._tmp.name)
        self.srv = AdminServer(self.tmp, make_admin_config(self.tmp))
        self.srv.token = self.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]

    def tearDown(self):
        self.srv.stop()
        self._tmp.cleanup()

    def test_schedule_summary_m4_reuse_anomalies_and_four_health_dimensions(self):
        # 创建路径 A 与路径 B 两个 Scout
        st, sc_a = self.srv.req("POST", "/api/v1/admin/scouts", {
            "name": "采购定时样本", "path_type": "procurement", "source_id": "find-tender-replay",
        })
        self.assertEqual(st, 200, sc_a)
        sid_a = sc_a["data"]["scout_id"]

        st, sc_b = self.srv.req("POST", "/api/v1/admin/scouts", {
            "name": "博主定时样本", "path_type": "creator", "source_id": "creator-operator-file",
        })
        self.assertEqual(st, 200, sc_b)
        sid_b = sc_b["data"]["scout_id"]

        # 启用 Scout A 后复用 M4 接口配置定时计划（新计划默认 paused，需 resume 启用），
        # 再把 Scout A 切回 draft 验证「计划启用但 Scout 停用」异常
        self.assertEqual(
            self.srv.req("POST", f"/api/v1/admin/scouts/{sid_a}/status", {"status": "enabled"})[0], 200
        )
        st, sched = self.srv.req("PUT", f"/api/v1/admin/scouts/{sid_a}/schedule", {
            "timezone": "Asia/Shanghai",
            "frequency": "interval",
            "interval_minutes": 30,
            "budget_requests": 10,
            "page_size": 50,
            "operator": "ops",
        })
        self.assertEqual(st, 200, sched)
        self.assertFalse(sched["data"]["schedule"]["enabled"])
        self.assertEqual(
            self.srv.req("POST", f"/api/v1/admin/scouts/{sid_a}/schedule/resume", {"operator": "ops"})[0], 200
        )
        self.assertEqual(
            self.srv.req("POST", f"/api/v1/admin/scouts/{sid_a}/status", {"status": "draft"})[0], 200
        )

        with unittest.mock.patch.object(urllib.request, "urlopen", side_effect=_forbid_network):
            st, res = self.srv.req("GET", SETTINGS_PATH)
        self.assertEqual(st, 200, res)
        data = res["data"]

        # 四维分列校验：服务存活=ok、旧入口=unknown、无运行记录 -> freshness=no_runs_yet、外联探测=False
        health = data["health"]
        self.assertEqual(health["service"]["api_status"], "ok")
        self.assertEqual(health["service"]["legacy_status"], "unknown")
        self.assertEqual(health["data_freshness"]["status"], "no_runs_yet")
        self.assertIsNone(health["data_freshness"]["latest_collection_run_at"])
        self.assertFalse(health["external_platforms"]["live_probe_performed"])

        # 调度汇总：计划启用=1，实际运行=0；同时捕获 draft Scout 与自动循环关闭两个异常
        s_counts = data["schedules"]["counts"]
        self.assertEqual(s_counts["total_scouts"], 2)
        self.assertEqual(s_counts["configured_schedules"], 1)
        self.assertEqual(s_counts["schedule_enabled"], 1)
        self.assertEqual(s_counts["currently_running"], 0)
        by_sid = {item["scout_id"]: item for item in data["schedules"]["items"]}
        item_a = by_sid[sid_a]
        self.assertTrue(item_a["schedule_enabled"])
        self.assertFalse(item_a["actually_running"])
        self.assertEqual(item_a["freshness_status"], "no_runs")
        self.assertFalse(item_a["m4_actions"]["can_edit_schedule"])
        self.assertTrue(item_a["m4_actions"]["can_pause"])
        self.assertFalse(item_a["m4_actions"]["can_resume"])
        self.assertFalse(by_sid[sid_b]["m4_actions"]["can_edit_schedule"])
        codes_a = {a["code"] for a in item_a["anomalies"]}
        self.assertIn("schedule_enabled_but_scout_disabled", codes_a)
        self.assertIn("schedule_enabled_but_loop_disabled", codes_a)

        # 复用 M4 暂停再恢复
        self.assertEqual(
            self.srv.req("POST", f"/api/v1/admin/scouts/{sid_a}/schedule/pause", {"operator": "ops"})[0], 200
        )
        paused_data = self.srv.req("GET", SETTINGS_PATH)[1]["data"]
        self.assertEqual(paused_data["schedules"]["counts"]["schedule_enabled"], 0)
        self.assertEqual(paused_data["schedules"]["counts"]["schedule_paused"], 1)
        paused_a = next(i for i in paused_data["schedules"]["items"] if i["scout_id"] == sid_a)
        self.assertFalse(paused_a["schedule_enabled"])
        self.assertTrue(paused_a["m4_actions"]["can_resume"])
        self.assertFalse(paused_a["m4_actions"]["can_pause"])

        self.assertEqual(
            self.srv.req("POST", f"/api/v1/admin/scouts/{sid_a}/status", {"status": "enabled"})[0], 200
        )
        self.assertEqual(
            self.srv.req("POST", f"/api/v1/admin/scouts/{sid_a}/schedule/resume", {"operator": "ops"})[0], 200
        )

        # 手动运行路径 A -> 数据新鲜度变为 has_data / recorded_succeeded，但外部平台仍未探活
        st, run_a = self.srv.req("POST", f"/api/v1/admin/scouts/{sid_a}/runs", {})
        self.assertEqual(st, 200, run_a)
        done_a = self.srv.run_to_finish(run_a["data"]["run_id"])
        self.assertEqual(done_a["status"], "succeeded")

        # 注入一条中断的定时运行记录与 1 条评论积压，验证异常汇总可见且路径已脱敏
        db_path = self.tmp / "wb.sqlite"
        with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
            conn.execute(
                """
                INSERT INTO scout_schedule_runs (
                    run_id, scout_id, version_id, trigger_kind, retry_of, planned_for,
                    started_at, finished_at, status, requests, summary_json, owner
                ) VALUES ('sch-interrupted-1', ?, ?, 'scheduled', '', '2026-12-08T01:00:00Z',
                    '2026-12-08T01:00:01Z', '2026-12-08T01:00:09Z', 'interrupted', 1,
                    ?, 'old-owner')
                """,
                (sid_a, sc_a["data"]["version"]["version_id"], json.dumps({"note": f"在 {self.tmp}/x 中断"})),
            )
            conn.execute(
                """
                INSERT INTO scout_schedule_steps (
                    run_id, scout_id, source, video_id, status, message, at
                ) VALUES ('sch-interrupted-1', ?, 'comments', 'vid-1', 'failed', '超时', '2026-12-08T01:00:05Z')
                """,
                (sid_a,),
            )
            conn.execute(
                """
                INSERT INTO scout_schedule_backlog (scout_id, video_id, token, run_id, at)
                VALUES (?, 'vid-1', 'tok-next', 'sch-interrupted-1', '2026-12-08T01:00:05Z')
                """,
                (sid_a,),
            )
            conn.commit()

        # 同时把绑定的 find-tender-replay 改为 forbidden，验证受影响来源异常与调度拦截异常
        st, rev = self.srv.req("POST", f"{SOURCES_PATH}/find-tender-replay", {
            "expected_version": 1,
            "idempotency_key": "k-revoke-replay-sched",
            "operator": "ops",
            "usage_policy": "forbidden",
        })
        self.assertEqual(st, 200, rev)

        st, final = self.srv.req("GET", SETTINGS_PATH)
        self.assertEqual(st, 200, final)
        final_dump = json.dumps(final, ensure_ascii=False)
        self.assertNotIn(str(self.tmp), final_dump)

        fd = final["data"]
        self.assertEqual(fd["health"]["data_freshness"]["status"], "has_data")
        self.assertIsNotNone(fd["health"]["data_freshness"]["latest_succeeded_collection_at"])
        self.assertEqual(fd["health"]["anomalies"]["interrupted_schedule_runs"], 1)
        self.assertEqual(fd["health"]["anomalies"]["failed_or_partial_schedule_runs"], 1)

        final_a = next(i for i in fd["schedules"]["items"] if i["scout_id"] == sid_a)
        self.assertEqual(final_a["last_schedule_run"]["run_id"], "sch-interrupted-1")
        self.assertEqual(final_a["last_schedule_run"]["failed_steps"], 1)
        self.assertEqual(final_a["last_schedule_run"]["failed_sources"], ["comments"])
        self.assertEqual(final_a["backlog_videos"], 1)
        self.assertEqual(final_a["freshness_status"], "last_run_unsuccessful")
        final_codes = {a["code"] for a in final_a["anomalies"]}
        self.assertIn("last_schedule_run_anomaly", final_codes)
        self.assertIn("schedule_backlog_pending", final_codes)
        self.assertIn("schedule_enabled_but_source_blocked", final_codes)
        global_codes = {a["code"] for a in fd["health"]["anomalies"]["items"]}
        self.assertIn("affected_source_unauthorized", global_codes)


class SettingsM9A2RegressionTest(unittest.TestCase):
    """M9-A2 退回 4 项专项回归：
    1. 禁止编辑换平台/文件/来源身份沿用授权与字段权限，明确报错建议新建；
    2. 旧 WorkbenchStore.update_source 同秒变更禁采让过期 M9 保存 409，兼顾旧库，不影响运行结果写入；
    3. 空或部分 config 不能丢旧隐藏键或既有字段权限；
    4. URL 片段 #access_token=abc123 及敏感键值、绝对路径读写脱敏与拒写，并联查错误日志。
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="pigsy-m9-a2-")
        self.tmp = Path(self._tmp.name)
        self.srv = AdminServer(self.tmp, make_admin_config(self.tmp))
        self.srv.token = self.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]

    def tearDown(self):
        self.srv.stop()
        self._tmp.cleanup()

    def test_1_edit_forbids_changing_platform_file_or_source_identity(self):
        # 准备隔离允许目录内的两份不同合法导出/回放文件，证明即使目标文件本身合法也禁止编辑更换
        proj = self.tmp / "proj"
        (proj / "exports").mkdir(parents=True)
        (proj / "exports" / "yt-a.json").write_text("{}", encoding="utf-8")
        (proj / "exports" / "yt-b.json").write_text("{}", encoding="utf-8")
        (proj / "exports" / "proc-a.json").write_text("{}", encoding="utf-8")
        (proj / "exports" / "proc-b.json").write_text("{}", encoding="utf-8")
        (proj / "exports" / "op-a.json").write_text("{}", encoding="utf-8")
        (proj / "exports" / "op-b.json").write_text("{}", encoding="utf-8")
        (proj / "forum-a").mkdir(parents=True)
        (proj / "forum-b").mkdir(parents=True)

        self.srv.admin.wb.project_dir = proj
        try:
            # 1a. creator_discovery：禁止换平台、禁止换导出文件，允许同身份编辑字段权限与元数据
            st, cd = self.srv.req("POST", SOURCES_PATH, {
                "name": "博主导出-A",
                "connector": "creator_discovery",
                "access_mode": "creator_export_file",
                "auth_subject": "YouTube 博主导出许可",
                "auth_record_ref": "AUTH-YT-01",
                "allowed_purposes": ["creator_scouting"],
                "usage_policy": "allowed",
                "rate_limit_per_hour": 60,
                "endpoint_or_path": "exports/yt-a.json",
                "config": {
                    "platform": "youtube",
                    "field_permissions": {"category": "granted", "followers": "granted"},
                },
                "idempotency_key": "k-id-cd-create",
                "operator": "ops",
            })
            self.assertEqual(st, 200, cd)
            cd_id = cd["data"]["source"]["source_id"]

            # 尝试换平台 youtube -> tiktok（并同时改名和改字段权限，验证原子回滚且绝不沿用授权/字段权限）
            st, err_plat = self.srv.req("POST", f"{SOURCES_PATH}/{cd_id}", {
                "expected_version": 1,
                "idempotency_key": "k-id-cd-swap-platform",
                "operator": "ops",
                "name": "不应生效的改名",
                "config": {"platform": "tiktok", "field_permissions": {"audience_region": "granted"}},
            })
            self.assertEqual((st, err_plat["error"]["code"]), (422, "source_identity_immutable"), err_plat)
            self.assertIn("新建", err_plat["error"]["message"])

            # 尝试换绑定文件 exports/yt-a.json -> exports/yt-b.json
            st, err_file = self.srv.req("POST", f"{SOURCES_PATH}/{cd_id}", {
                "expected_version": 1,
                "idempotency_key": "k-id-cd-swap-file",
                "operator": "ops",
                "endpoint_or_path": "exports/yt-b.json",
            })
            self.assertEqual((st, err_file["error"]["code"]), (422, "source_identity_immutable"), err_file)
            self.assertIn("新建", err_file["error"]["message"])

            # 尝试用等价但不同字面路径替换（./exports/yt-a.json）同样拒绝，保持来源绑定精确一致
            st, err_dot = self.srv.req("POST", f"{SOURCES_PATH}/{cd_id}", {
                "expected_version": 1,
                "idempotency_key": "k-id-cd-dot-file",
                "operator": "ops",
                "endpoint_or_path": "./exports/yt-a.json",
            })
            self.assertEqual((st, err_dot["error"]["code"]), (422, "source_identity_immutable"), err_dot)

            # 核对被拒后库内版本、名称、平台、文件、字段权限零变化
            cur_cd = self.srv.req("GET", f"{SOURCES_PATH}/{cd_id}")[1]["data"]
            self.assertEqual(cur_cd["version"], 1)
            self.assertEqual(cur_cd["name"], "博主导出-A")
            self.assertEqual(cur_cd["endpoint_or_path"], "exports/yt-a.json")
            self.assertEqual(cur_cd["config"]["platform"], "youtube")
            self.assertEqual(cur_cd["config"]["field_permissions"]["category"], "granted")
            self.assertEqual(cur_cd["config"]["field_permissions"]["audience_region"], "not_granted")

            # 同身份（原平台 + 原文件字面值）编辑元数据与字段权限正常通过（兼容前端编辑载荷）
            st, ok_same = self.srv.req("POST", f"{SOURCES_PATH}/{cd_id}", {
                "expected_version": 1,
                "idempotency_key": "k-id-cd-same-ok",
                "operator": "ops",
                "endpoint_or_path": "exports/yt-a.json",
                "config": {"platform": "youtube", "field_permissions": {"audience_region": "granted"}},
                "rate_limit_per_hour": 80,
            })
            self.assertEqual(st, 200, ok_same)
            self.assertEqual(ok_same["data"]["source"]["version"], 2)
            self.assertEqual(ok_same["data"]["source"]["config"]["field_permissions"]["audience_region"], "granted")

            # 1b. find_tender (replay_file) 与 operator (operator_file)：禁止编辑换文件
            for tag, conn_id, mode, f1, f2, purp in (
                ("proc", "find_tender", "replay_file", "exports/proc-a.json", "exports/proc-b.json", "procurement_scouting"),
                ("op", "operator", "operator_file", "exports/op-a.json", "exports/op-b.json", "creator_scouting"),
            ):
                st, created = self.srv.req("POST", SOURCES_PATH, {
                    "name": f"文件源-{tag}",
                    "connector": conn_id,
                    "access_mode": mode,
                    "auth_subject": "授权记录",
                    "allowed_purposes": [purp],
                    "usage_policy": "allowed",
                    "rate_limit_per_hour": 50,
                    "endpoint_or_path": f1,
                    "idempotency_key": f"k-id-{tag}-create",
                    "operator": "ops",
                })
                self.assertEqual(st, 200, created)
                sid = created["data"]["source"]["source_id"]
                st, err = self.srv.req("POST", f"{SOURCES_PATH}/{sid}", {
                    "expected_version": 1,
                    "idempotency_key": f"k-id-{tag}-swap",
                    "operator": "ops",
                    "endpoint_or_path": f2,
                })
                self.assertEqual((st, err["error"]["code"]), (422, "source_identity_immutable"), (tag, err))
                self.assertIn("新建", err["error"]["message"])
                after = self.srv.req("GET", f"{SOURCES_PATH}/{sid}")[1]["data"]
                self.assertEqual((after["version"], after["endpoint_or_path"]), (1, f1))

            # 1c. youtube_public_api：禁止换平台
            st, err_yt = self.srv.req("POST", f"{SOURCES_PATH}/youtube-public-api", {
                "expected_version": 1,
                "idempotency_key": "k-id-yt-swap-plat",
                "operator": "ops",
                "config": {"platform": "instagram"},
            })
            self.assertEqual((st, err_yt["error"]["code"]), (422, "source_identity_immutable"), err_yt)
            self.assertIn("新建", err_yt["error"]["message"])

            # 1d. stackexchange-forum（临时注册扩展连接器）：禁止换端点或站点/模式/网址/回放目录，允许改运行参数
            fake_forum_spec = {
                "id": "stackexchange-forum",
                "label": "Stack Exchange 公开论坛",
                "access_modes": ["api"],
                "recorded_access_modes": (),
                "default_purpose": "forum_scouting",
            }
            with unittest.mock.patch.dict(wb_mod.CONNECTORS, {"stackexchange-forum": fake_forum_spec}):
                st, f_src = self.srv.req("POST", SOURCES_PATH, {
                    "name": "论坛源-A",
                    "connector": "stackexchange-forum",
                    "access_mode": "api",
                    "auth_subject": "CC BY-SA 公开条款",
                    "allowed_purposes": ["forum_scouting"],
                    "usage_policy": "allowed",
                    "rate_limit_per_hour": 30,
                    "endpoint_or_path": "https://api.stackexchange.com/2.3/questions",
                    "config": {
                        "mode": "api",
                        "site": "electronics",
                        "url": "https://api.stackexchange.com/2.3/questions",
                        "replay_dir": "forum-a",
                        "window_days": 7,
                    },
                    "idempotency_key": "k-id-forum-create",
                    "operator": "ops",
                })
                self.assertEqual(st, 200, f_src)
                fid = f_src["data"]["source"]["source_id"]
                for idx, bad_change in enumerate((
                    {"endpoint_or_path": "https://api.stackexchange.com/2.3/search"},
                    {"config": {"site": "woodworking"}},
                    {"config": {"url": "https://api.stackexchange.com/2.3/search"}},
                    {"config": {"mode": "replay"}},
                    {"config": {"replay_dir": "forum-b"}},
                )):
                    st, ferr = self.srv.req("POST", f"{SOURCES_PATH}/{fid}", {
                        "expected_version": 1,
                        "idempotency_key": f"k-id-forum-bad-{idx}",
                        "operator": "ops",
                        **bad_change,
                    })
                    self.assertEqual((st, ferr["error"]["code"]), (422, "source_identity_immutable"), (bad_change, ferr))
                # 仅调整运行参数 window_days 不改变来源身份，正常成功
                st, f_ok = self.srv.req("POST", f"{SOURCES_PATH}/{fid}", {
                    "expected_version": 1,
                    "idempotency_key": "k-id-forum-ok-window",
                    "operator": "ops",
                    "config": {"window_days": 14},
                })
                self.assertEqual(st, 200, f_ok)
                self.assertEqual(f_ok["data"]["source"]["config"]["window_days"], 14)
        finally:
            self.srv.admin.wb.project_dir = REPO

    def test_2_legacy_update_source_same_second_conflict_legacy_db_and_run_result_safety(self):
        # 2a. 同秒变更禁采（冻结 utc_now 精确同一秒）-> 过期 M9 保存必须 409，不得把禁采改回允许
        frozen_ts = "2026-12-08T10:11:12Z"
        with unittest.mock.patch.object(wb_mod, "utc_now", return_value=frozen_ts):
            st, created = self.srv.req("POST", SOURCES_PATH, {
                "name": "同秒并发测试源",
                "connector": "find_tender",
                "access_mode": "replay_file",
                "auth_subject": "UK OGL v3.0",
                "auth_record_ref": "AUTH-SAME-SEC",
                "allowed_purposes": ["procurement_scouting"],
                "usage_policy": "allowed",
                "rate_limit_per_hour": 60,
                "endpoint_or_path": "fixtures/fts-2026-11-30.json",
                "idempotency_key": "k-same-sec-create",
                "operator": "ops",
            })
            self.assertEqual(st, 200, created)
            sid = created["data"]["source"]["source_id"]
            self.assertEqual(created["data"]["source"]["version"], 1)
            self.assertEqual(created["data"]["source"]["updated_at"], frozen_ts)

            # 同一秒内旧 WorkbenchStore.update_source 改为禁采（updated_at 字符串完全相同！）
            updated_legacy = self.srv.admin.wb.update_source(sid, usage_policy="forbidden", auth_note="旧入口同秒禁采")
            self.assertEqual(updated_legacy["updated_at"], frozen_ts)
            self.assertEqual(updated_legacy["usage_policy"], "forbidden")

            # 过期 M9 请求（带 expected_version=1）试图保存 -> 必须 409 version_conflict，且禁采未被覆盖
            st, stale = self.srv.req("POST", f"{SOURCES_PATH}/{sid}", {
                "expected_version": 1,
                "idempotency_key": "k-same-sec-stale",
                "operator": "ops",
                "usage_policy": "allowed",
                "rate_limit_per_hour": 90,
            })
            self.assertEqual((st, stale["error"]["code"]), (409, "version_conflict"), stale)

            # 刷新详情看到最新 version=2、禁采状态与保留的 auth_record_ref
            st, refreshed = self.srv.req("GET", f"{SOURCES_PATH}/{sid}")
            self.assertEqual(st, 200, refreshed)
            rd = refreshed["data"]
            self.assertEqual(rd["version"], 2)
            self.assertEqual(rd["authorization"]["usage_policy"], "forbidden")
            self.assertTrue(rd["authorization"]["pre_collection_intercept"])
            self.assertEqual(rd["authorization"]["auth_record_ref"], "AUTH-SAME-SEC")
            self.assertIsNone(rd["updated_by"])

            # 刷新后使用新版本 expected_version=2 可正常保存
            st, ok_after = self.srv.req("POST", f"{SOURCES_PATH}/{sid}", {
                "expected_version": 2,
                "idempotency_key": "k-same-sec-fresh",
                "operator": "ops-2",
                "auth_note": "确认维持禁采",
            })
            self.assertEqual(st, 200, ok_after)
            self.assertEqual(ok_after["data"]["source"]["version"], 3)
            self.assertEqual(ok_after["data"]["source"]["authorization"]["usage_policy"], "forbidden")

        # 2b. 不影响运行结果写入：执行真实离线采集（成功与阻断各一次）写入 last_run_at / last_result_summary，
        #     不递增 version，不导致已打开的 M9 保存误报 409
        st, run_src = self.srv.req("POST", SOURCES_PATH, {
            "name": "运行结果不冲突源",
            "connector": "find_tender",
            "access_mode": "replay_file",
            "auth_subject": "UK OGL v3.0",
            "allowed_purposes": ["procurement_scouting"],
            "usage_policy": "allowed",
            "rate_limit_per_hour": 60,
            "endpoint_or_path": "fixtures/fts-2026-11-30.json",
            "idempotency_key": "k-run-safe-create",
            "operator": "ops",
        })
        self.assertEqual(st, 200, run_src)
        rsid = run_src["data"]["source"]["source_id"]
        self.assertEqual(run_src["data"]["source"]["version"], 1)

        st, sc = self.srv.req("POST", "/api/v1/admin/scouts", {
            "name": "运行结果不冲突探测",
            "path_type": "procurement",
            "source_id": rsid,
        })
        self.assertEqual(st, 200, sc)
        scout_id = sc["data"]["scout_id"]
        st, run_start = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {})
        self.assertEqual(st, 200, run_start)
        done = self.srv.run_to_finish(run_start["data"]["run_id"])
        self.assertEqual(done["status"], "succeeded")

        after_run = self.srv.req("GET", f"{SOURCES_PATH}/{rsid}")[1]["data"]
        self.assertIsNotNone(after_run["last_run_at"])
        self.assertIsNotNone(after_run["last_result_summary"])
        self.assertEqual(after_run["version"], 1)

        # 用运行前拿到的 expected_version=1 正常保存（无误报 409），且保留运行结果摘要
        st, edit_ok = self.srv.req("POST", f"{SOURCES_PATH}/{rsid}", {
            "expected_version": 1,
            "idempotency_key": "k-run-safe-edit",
            "operator": "ops",
            "rate_limit_per_hour": 55,
        })
        self.assertEqual(st, 200, edit_ok)
        self.assertEqual(edit_ok["data"]["source"]["version"], 2)
        self.assertEqual(edit_ok["data"]["source"]["last_run_at"], after_run["last_run_at"])
        self.assertEqual(edit_ok["data"]["source"]["last_result_summary"], after_run["last_result_summary"])

        # 2c. 兼顾两类旧库：
        #     (i) 纯旧 WorkbenchStore 库（无 admin_source_meta 表和触发器）
        #     (ii) M9-A1 旧 5 列 admin_source_meta 表（缺 source_digest 列且无触发器）
        #     (iii) 停服离线无触发器篡改后的重启检测
        with tempfile.TemporaryDirectory(prefix="pigsy-m9-a2-legacy-") as raw:
            ltmp = Path(raw)
            legacy_db = ltmp / "legacy.sqlite"
            old_wb = wb_mod.WorkbenchStore(legacy_db, REPO, replay_only=True)
            try:
                old_src = old_wb.create_source(
                    name="旧库原生来源",
                    connector="find_tender",
                    access_mode="replay_file",
                    description="旧库无 meta 行",
                    data_scope="录制包",
                    auth_subject="UK OGL v3.0",
                    allowed_purposes=["procurement_scouting"],
                    usage_policy="allowed",
                    auth_note="初始",
                    rate_limit_per_hour=60,
                    endpoint_or_path="fixtures/fts-2026-11-30.json",
                )
                old_m9a1_src = old_wb.create_source(
                    name="M9-A1旧表来源",
                    connector="find_tender",
                    access_mode="replay_file",
                    description="旧 5 列 admin_source_meta",
                    data_scope="录制包",
                    auth_subject="UK OGL v3.0",
                    allowed_purposes=["procurement_scouting"],
                    usage_policy="allowed",
                    auth_note="初始",
                    rate_limit_per_hour=60,
                    endpoint_or_path="fixtures/fts-2026-11-30.json",
                )
            finally:
                old_wb.close()

            # 注入 M9-A1 旧版 5 列 admin_source_meta（缺 source_digest、无触发器）
            with contextlib.closing(sqlite3.connect(str(legacy_db))) as conn:
                conn.execute(
                    "CREATE TABLE admin_source_meta ("
                    "source_id TEXT PRIMARY KEY, version INTEGER NOT NULL DEFAULT 1, "
                    "auth_record_ref TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL, "
                    "updated_by TEXT NOT NULL DEFAULT '')"
                )
                conn.execute(
                    "INSERT INTO admin_source_meta (source_id, version, auth_record_ref, updated_at, updated_by) "
                    "VALUES (?, 3, 'AUTH-OLD-V3', ?, 'ops-old')",
                    (old_m9a1_src["source_id"], old_m9a1_src["updated_at"]),
                )
                conn.commit()

            cfg = make_admin_config(ltmp, workbench_db="legacy.sqlite")
            lsrv = AdminServer(ltmp, cfg)
            try:
                lsrv.token = lsrv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
                # 验证旧表升级后保留原版本与 auth_record_ref
                d_native = lsrv.req("GET", f"{SOURCES_PATH}/{old_src['source_id']}")[1]["data"]
                d_m9a1 = lsrv.req("GET", f"{SOURCES_PATH}/{old_m9a1_src['source_id']}")[1]["data"]
                self.assertEqual(d_native["version"], 1)
                self.assertEqual(d_m9a1["version"], 3)
                self.assertEqual(d_m9a1["authorization"]["auth_record_ref"], "AUTH-OLD-V3")

                # 同一秒旧 WorkbenchStore.update_source 对两类来源变更禁采 -> 过期 M9 均 409
                with unittest.mock.patch.object(wb_mod, "utc_now", return_value=old_src["updated_at"]):
                    lsrv.admin.wb.update_source(old_src["source_id"], usage_policy="forbidden")
                    lsrv.admin.wb.update_source(old_m9a1_src["source_id"], usage_policy="forbidden")

                st1, e1 = lsrv.req("POST", f"{SOURCES_PATH}/{old_src['source_id']}", {
                    "expected_version": 1,
                    "idempotency_key": "k-leg-stale-1",
                    "operator": "ops",
                    "usage_policy": "allowed",
                })
                self.assertEqual((st1, e1["error"]["code"]), (409, "version_conflict"), e1)

                st2, e2 = lsrv.req("POST", f"{SOURCES_PATH}/{old_m9a1_src['source_id']}", {
                    "expected_version": 3,
                    "idempotency_key": "k-leg-stale-2",
                    "operator": "ops",
                    "usage_policy": "allowed",
                })
                self.assertEqual((st2, e2["error"]["code"]), (409, "version_conflict"), e2)

                # 先经 M9 写入一次（生成 source_digest），再模拟停服无触发器篡改并重启 -> 仍 409
                st3, saved = lsrv.req("POST", f"{SOURCES_PATH}/{old_src['source_id']}", {
                    "expected_version": 2,
                    "idempotency_key": "k-leg-save-v3",
                    "operator": "ops",
                    "usage_policy": "allowed",
                })
                self.assertEqual(st3, 200, saved)
                self.assertEqual(saved["data"]["source"]["version"], 3)
            finally:
                lsrv.stop()

            # 模拟停服间隙无触发器直接改库为禁采（且同时间戳）
            with contextlib.closing(sqlite3.connect(str(legacy_db))) as conn:
                conn.execute("DROP TRIGGER IF EXISTS trg_admin_source_meta_bump")
                conn.execute(
                    "UPDATE sources SET usage_policy = 'forbidden' WHERE source_id = ?",
                    (old_src["source_id"],),
                )
                conn.commit()

            lsrv2 = AdminServer(ltmp, cfg)
            try:
                lsrv2.token = lsrv2.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
                st4, e4 = lsrv2.req("POST", f"{SOURCES_PATH}/{old_src['source_id']}", {
                    "expected_version": 3,
                    "idempotency_key": "k-leg-offline-stale",
                    "operator": "ops",
                    "usage_policy": "allowed",
                })
                self.assertEqual((st4, e4["error"]["code"]), (409, "version_conflict"), e4)
                after_restart = lsrv2.req("GET", f"{SOURCES_PATH}/{old_src['source_id']}")[1]["data"]
                self.assertEqual(after_restart["version"], 4)
                self.assertEqual(after_restart["authorization"]["usage_policy"], "forbidden")
            finally:
                lsrv2.stop()

    def test_3_empty_or_partial_config_preserves_hidden_keys_and_field_permissions(self):
        db_path = self.tmp / "wb.sqlite"
        with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
            # 1. operator_file 含遗留隐藏键与凭据键
            conn.execute(
                """
                INSERT INTO sources (
                    source_id, name, connector, access_mode, description, data_scope,
                    auth_subject, allowed_purposes, usage_policy, auth_note,
                    rate_limit_per_hour, endpoint_or_path, config_json, status,
                    created_at, updated_at
                ) VALUES (
                    'src-hidden-op', '含隐藏键运营源', 'operator', 'operator_file', 'desc', 'scope',
                    '授权主体', '["creator_scouting"]', 'allowed', 'ok',
                    50, 'fixtures/m2/simulated-creator-base.json',
                    '{"legacy_hidden":"keep-op","api_key":"sk-legacy-op-hidden-123456"}',
                    'ready', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z'
                )
                """
            )
            # 2. find_tender api 含自定义配置与隐藏键
            conn.execute(
                """
                INSERT INTO sources (
                    source_id, name, connector, access_mode, description, data_scope,
                    auth_subject, allowed_purposes, usage_policy, auth_note,
                    rate_limit_per_hour, endpoint_or_path, config_json, status,
                    created_at, updated_at
                ) VALUES (
                    'src-hidden-fts', '含隐藏键采购API', 'find_tender', 'api', 'desc', 'scope',
                    'UK OGL v3.0', '["procurement_scouting"]', 'allowed', 'ok',
                    60, ?,
                    '{"stages":"planning","page_size":15,"max_window_minutes":300,"legacy_cursor":"cur-777"}',
                    'ready', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z'
                )
                """,
                (find_tender.API_URL,),
            )
            # 3. creator_discovery 含隐藏键 + 既有字段权限 + 扩展权限键
            conn.execute(
                """
                INSERT INTO sources (
                    source_id, name, connector, access_mode, description, data_scope,
                    auth_subject, allowed_purposes, usage_policy, auth_note,
                    rate_limit_per_hour, endpoint_or_path, config_json, status,
                    created_at, updated_at
                ) VALUES (
                    'src-hidden-cd', '含隐藏键博主导出', 'creator_discovery', 'creator_export_file', 'desc', 'scope',
                    '合规导出许可', '["creator_scouting"]', 'allowed', 'ok',
                    80, 'fixtures/creator-discovery/simulated-youtube.json',
                    '{"platform":"youtube","legacy_export_ver":"v0","field_permissions":{"category":"granted","followers":"granted","creator_location":"granted","legacy_perm":"granted"}}',
                    'ready', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z'
                )
                """
            )
            # 4. youtube_public_api 含隐藏键
            conn.execute(
                "UPDATE sources SET config_json = '{\"platform\":\"youtube\",\"legacy_quota_tag\":\"q-keep\"}' "
                "WHERE source_id = 'youtube-public-api'"
            )
            conn.commit()

        def read_raw_cfg(sid: str) -> dict:
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                raw = conn.execute("SELECT config_json FROM sources WHERE source_id = ?", (sid,)).fetchone()[0]
            return json.loads(raw)

        # (a) operator_file 提交空 config: {} -> 保留所有旧隐藏键且响应不泄露凭据
        st, r_op = self.srv.req("POST", f"{SOURCES_PATH}/src-hidden-op", {
            "expected_version": 1,
            "idempotency_key": "k-cfg-op-empty",
            "operator": "ops",
            "config": {},
        })
        self.assertEqual(st, 200, r_op)
        self.assertNotIn("sk-legacy-op-hidden", json.dumps(r_op, ensure_ascii=False))
        self.assertEqual(
            read_raw_cfg("src-hidden-op"),
            {"legacy_hidden": "keep-op", "api_key": "sk-legacy-op-hidden-123456"},
        )

        # (b) find_tender api 提交空 config: {} 再提交部分 config: {"page_size": 30} -> 均保留 legacy_cursor 与未提及键
        st, r_fts1 = self.srv.req("POST", f"{SOURCES_PATH}/src-hidden-fts", {
            "expected_version": 1,
            "idempotency_key": "k-cfg-fts-empty",
            "operator": "ops",
            "config": {},
        })
        self.assertEqual(st, 200, r_fts1)
        self.assertEqual(
            read_raw_cfg("src-hidden-fts"),
            {"stages": "planning", "page_size": 15, "max_window_minutes": 300, "legacy_cursor": "cur-777"},
        )
        st, r_fts2 = self.srv.req("POST", f"{SOURCES_PATH}/src-hidden-fts", {
            "expected_version": 2,
            "idempotency_key": "k-cfg-fts-partial",
            "operator": "ops",
            "config": {"page_size": 30},
        })
        self.assertEqual(st, 200, r_fts2)
        self.assertEqual(
            read_raw_cfg("src-hidden-fts"),
            {"stages": "planning", "page_size": 30, "max_window_minutes": 300, "legacy_cursor": "cur-777"},
        )

        # (c) creator_discovery 依次提交：空 config {}、部分 config {"platform": "youtube"}、
        #     空 field_permissions {}、部分 field_permissions {"audience_region": "granted"} -> 全程保留旧隐藏键与既有字段权限
        for ver, key, cfg_patch in (
            (1, "k-cfg-cd-1", {}),
            (2, "k-cfg-cd-2", {"platform": "youtube"}),
            (3, "k-cfg-cd-3", {"field_permissions": {}}),
            (4, "k-cfg-cd-4", {"field_permissions": {"audience_region": "granted"}}),
        ):
            st, r_cd = self.srv.req("POST", f"{SOURCES_PATH}/src-hidden-cd", {
                "expected_version": ver,
                "idempotency_key": key,
                "operator": "ops",
                "config": cfg_patch,
            })
            self.assertEqual(st, 200, (key, r_cd))
            raw_cd = read_raw_cfg("src-hidden-cd")
            self.assertEqual(raw_cd["platform"], "youtube", key)
            self.assertEqual(raw_cd["legacy_export_ver"], "v0", key)
            perms = raw_cd["field_permissions"]
            self.assertEqual(perms["category"], "granted", key)
            self.assertEqual(perms["followers"], "granted", key)
            self.assertEqual(perms["creator_location"], "granted", key)
            self.assertEqual(perms["legacy_perm"], "granted", key)
            if ver == 4:
                self.assertEqual(perms["audience_region"], "granted")

        # (d) youtube_public_api 提交空 config {} 与同平台 {"platform": "youtube"} -> 保留旧隐藏键
        yt_ver = self.srv.req("GET", f"{SOURCES_PATH}/youtube-public-api")[1]["data"]["version"]
        for offset, cfg_patch in enumerate(({}, {"platform": "youtube"})):
            st, r_yt = self.srv.req("POST", f"{SOURCES_PATH}/youtube-public-api", {
                "expected_version": yt_ver + offset,
                "idempotency_key": f"k-cfg-yt-{offset}",
                "operator": "ops",
                "config": cfg_patch,
            })
            self.assertEqual(st, 200, r_yt)
            self.assertEqual(
                read_raw_cfg("youtube-public-api"),
                {"platform": "youtube", "legacy_quota_tag": "q-keep"},
            )

    def test_4_url_fragment_sensitive_kv_abs_paths_read_write_and_error_logs(self):
        # 探针集合：含显式要求的 #access_token=abc123、敏感键值、多类本机绝对路径
        frag_secret = "abc123"
        kv_secret = "raw_secret_val_98765"
        pwd_secret = "hunter2_secret_pass"
        bearer_secret = "shorttok9988"
        custom_abs = "/custom_vault/sub/secret_export.json"
        home_abs = "~/private_vault/key.pem"
        win_abs = r"C:\Users\alice\vault\token.txt"
        tmp_abs = str((self.tmp / "leak-probe-dir" / "cred.json").resolve())
        probes = (
            frag_secret,
            kv_secret,
            pwd_secret,
            bearer_secret,
            custom_abs,
            home_abs,
            win_abs,
            tmp_abs,
            "/Users/alice/private/secret.pdf",
            "/etc/passwd",
        )

        # 1. 读脱敏：向旧库直接写入含 URL 片段、敏感键值、各类绝对路径的来源行，
        #    检查 GET /sources、GET /sources/{id}、GET /settings 全部脱敏且登记 masked_fields
        db_path = self.tmp / "wb.sqlite"
        with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
            conn.execute(
                """
                INSERT INTO sources (
                    source_id, name, connector, access_mode, description, data_scope,
                    auth_subject, allowed_purposes, usage_policy, auth_note,
                    rate_limit_per_hour, endpoint_or_path, config_json, status,
                    last_result_summary, created_at, updated_at
                ) VALUES (
                    'src-frag-leak', ?, 'operator', 'operator_file', ?, ?,
                    ?, '["creator_scouting"]', 'allowed', ?,
                    50, ?, '{"platform":"youtube"}', 'ready',
                    ?, '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z'
                )
                """,
                (
                    f"名称含 {custom_abs}",
                    f"回调 https://example.com/cb#access_token={frag_secret}&state=ok 与 #access_token={frag_secret}",
                    f"目录 {win_abs} 和 {home_abs}",
                    f"api_key={kv_secret} password={pwd_secret}",
                    f"Authorization: Bearer {bearer_secret}；参见 https://example.com/app#/cb?access_token={frag_secret}",
                    f"https://example.com/hook#access_token={frag_secret}",
                    f"上次读取 {tmp_abs} 失败（client_secret={kv_secret}）",
                ),
            )
            conn.commit()

        with _captured_logs() as captured:
            for path in (SOURCES_PATH, f"{SOURCES_PATH}/src-frag-leak", SETTINGS_PATH):
                st, res = self.srv.req("GET", path)
                self.assertEqual(st, 200, (path, res))
                dumped = json.dumps(res, ensure_ascii=False)
                for p in probes:
                    self.assertNotIn(p, dumped, (path, p))

            detail = self.srv.req("GET", f"{SOURCES_PATH}/src-frag-leak")[1]["data"]
            self.assertTrue(detail["endpoint_masked"])
            self.assertIn("#access_token=[已脱敏]", detail["endpoint_or_path"])
            self.assertIn("#access_token=[已脱敏]", detail["description"])
            for field in ("name", "description", "data_scope", "auth_subject", "auth_note", "endpoint_or_path"):
                self.assertIn(field, detail["masked_fields"])

            # 2. 写拒绝（新建 + 编辑 + Pydantic 422 校验错误）：全量拒写且错误响应与日志均不泄露任何探针
            base_create = {
                "name": "合法基础来源",
                "connector": "find_tender",
                "access_mode": "replay_file",
                "description": "正常描述（采购/博主，2026/12/08）",
                "data_scope": "OCDS 录制包",
                "auth_subject": "UK OGL v3.0",
                "allowed_purposes": ["procurement_scouting"],
                "usage_policy": "allowed",
                "auth_note": "正常说明",
                "rate_limit_per_hour": 60,
                "endpoint_or_path": "fixtures/fts-2026-11-30.json",
                "operator": "ops",
            }
            bad_creates = [
                ("url_frag_note", {"auth_note": f"https://example.com/cb#access_token={frag_secret}"}),
                ("spa_frag_desc", {"description": f"https://example.com/app#/cb?access_token={frag_secret}&ok=1"}),
                ("bare_frag_note", {"auth_note": f"回调片段 #access_token={frag_secret}"}),
                ("kv_api_key", {"description": f"配置 api_key={kv_secret}"}),
                ("kv_password", {"auth_note": f"password: {pwd_secret}"}),
                ("kv_client_secret", {"data_scope": f'"client_secret": "{kv_secret}"'}),
                ("short_bearer", {"auth_subject": f"Authorization: Bearer {bearer_secret}"}),
                ("abs_users_note", {"auth_note": "文件位于 /Users/alice/private/secret.pdf"}),
                ("abs_etc_desc", {"description": "读取 /etc/passwd"}),
                ("abs_custom_scope", {"data_scope": f"路径：{custom_abs}"}),
                ("abs_home_name", {"name": f"来源 {home_abs}"}),
                ("abs_win_subj", {"auth_subject": f"目录 {win_abs}"}),
                ("abs_tmp_op", {"operator": f"ops {tmp_abs}"}),
                ("abs_in_auth_ref", {"auth_record_ref": f"合同见 /Users/alice/private/secret.pdf"}),
                ("frag_in_fts_ep", {
                    "access_mode": "api",
                    "endpoint_or_path": f"{find_tender.API_URL}#access_token={frag_secret}",
                }),
                # Pydantic extra_forbidden 与长度校验错误（键名与值含探针）
                ("extra_frag_key", {f"#access_token={frag_secret}": "x"}),
                ("extra_abs_key", {custom_abs: kv_secret}),
                ("oversize_frag_val", {"auth_record_ref": (f"#access_token={frag_secret}" * 15)}),
            ]
            for tag, patch in bad_creates:
                payload = {**base_create, "idempotency_key": f"k-bad-4-{tag}", **patch}
                st, err = self.srv.req("POST", SOURCES_PATH, payload)
                self.assertEqual(st, 422, (tag, err))
                err_dump = json.dumps(err, ensure_ascii=False)
                for p in probes:
                    self.assertNotIn(p, err_dump, (tag, p, err_dump))

            # 编辑路径同样拒写（URL 片段、敏感键值、绝对路径）
            st, clean_src = self.srv.req("POST", SOURCES_PATH, {
                **base_create,
                "idempotency_key": "k-clean-4-create",
            })
            self.assertEqual(st, 200, clean_src)
            clean_id = clean_src["data"]["source"]["source_id"]

            for idx, patch in enumerate((
                {"auth_note": f"https://example.com/cb#access_token={frag_secret}"},
                {"description": f"api_key={kv_secret}"},
                {"data_scope": f"备份 {custom_abs}"},
                {"auth_record_ref": f"https://example.com/cb#access_token={frag_secret}"},
            )):
                st, err = self.srv.req("POST", f"{SOURCES_PATH}/{clean_id}", {
                    "expected_version": 1,
                    "idempotency_key": f"k-clean-4-bad-edit-{idx}",
                    "operator": "ops",
                    **patch,
                })
                self.assertEqual(st, 422, (idx, err))
                err_dump = json.dumps(err, ensure_ascii=False)
                for p in probes:
                    self.assertNotIn(p, err_dump, (idx, p, err_dump))

            # 含敏感探针的超长 source_id 路径校验错误同样不泄密、不写异常日志
            st, err_path = self.srv.req("GET", f"{SOURCES_PATH}/{'a' * 50}{frag_secret}{kv_secret}")
            self.assertEqual(st, 422, err_path)
            self.assertNotIn(frag_secret, json.dumps(err_path, ensure_ascii=False))
            self.assertNotIn(kv_secret, json.dumps(err_path, ensure_ascii=False))

            # 联查全部错误日志（root + uvicorn + uvicorn.error + uvicorn.access）
            logs_text = "\n".join(captured)
            self.assertNotIn("Exception in ASGI application", logs_text)
            for p in probes:
                self.assertNotIn(p, logs_text, p)


if __name__ == "__main__":
    unittest.main()
