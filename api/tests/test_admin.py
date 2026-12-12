"""M4-A 管理与调度的真实 HTTP 验收：隔离可写工作台 + 录制 fixtures，零外联。

覆盖完成标准第 2 条：两路径创建到运行、修改条件后的差异、暂停、时区与到期、失败重试、
重复提交、写锁冲突、与冻结库混用拒绝、跨站拒绝（Host / Origin / CSRF / 非 JSON）、
日志脱敏、禁用拒写、中断恢复、M3 兼容。
"""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.parse
from collections import Counter
from http.client import HTTPConnection
from pathlib import Path

from api import admin as admin_mod
from api.admin import Admin, AdminError, sanitize
from api.app import create_app
from api.tests.support import Server
from pigsy_scout import pathb_comments as comments_mod
from pigsy_scout.scout_schedule import ScheduleStore
from pigsy_scout.workbench import WorkbenchStore
from tests.test_pathb_comments import _FakeResponse
from tests.test_youtube_multiterm import _TermOpener, _channel, _video

REPO = Path(__file__).resolve().parent.parent.parent
# 回放基准时间：录制样本的截止硬规则须按固定时点评估，否则随真实日期漂移
# （取值与 tests/test_web_integration.py 的 AT 相同；原因见 LifecycleTest 的路径 A 用例）。
REPLAY_CLOCK = "2026-12-01T00:00:00Z"


def make_admin_config(tmp: Path, *, workbench_db: str = "wb.sqlite", extra: dict | None = None) -> Path:
    cfg = tmp / "admin.json"
    raw = {"workbench_db": workbench_db, "replay_only": True, "tick_interval_seconds": 0}
    raw.update(extra or {})
    cfg.write_text(json.dumps(raw), encoding="utf-8")
    return cfg


class AdminServer:
    """一个独立服务与隔离库；捕获 capability token 供写请求使用。"""

    def __init__(self, tmp: Path, admin_config: Path | None = None):
        self.tmp = tmp
        self.admin_config = admin_config
        self.app = create_app(dist_dir=tmp / "dist", admin_config=admin_config)
        self.admin: Admin | None = self.app.state.admin
        self.token = ""
        self.server = Server(dist=tmp / "dist", app=self.app).start()

    def stop(self) -> None:
        self.server.stop()

    @property
    def port(self) -> int:
        return self.server.port

    def req(self, method: str, path: str, body: object | None = None, *, headers: dict | None = None,
            host: str | None = None, media: str | None = None) -> tuple[int, dict]:
        # 显式给 headers（含 {}）时不再注入默认 token：用于守卫用例
        h = {"X-CSRF-Token": self.token} if headers is None else dict(headers)
        # 写请求默认补同源 Origin（浏览器同源 POST 本就携带）；调用方显式给 Origin/Referer 时不注入
        if method in ("POST", "PUT", "PATCH", "DELETE") and not any(
                k.lower() in ("origin", "referer") for k in h):
            h["Origin"] = f"http://127.0.0.1:{self.port}"
        if host is not None:
            h["Host"] = host
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            h["Content-Type"] = media or "application/json"
        elif media:
            h["Content-Type"] = media
        conn = HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request(method, path, body=data, headers=h)
            response = conn.getresponse()
            payload = response.read()
            parsed = json.loads(payload) if payload[:1] == b"{" else payload[:200].decode(errors="replace")
            return response.status, parsed
        finally:
            conn.close()

    def auth_headers(self) -> dict:
        return {"X-CSRF-Token": self.token}

    def run_to_finish(self, run_id: str, *, timeout: float = 30.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status, body = self.req("GET", f"/api/v1/admin/runs/{run_id}")
            if status == 200 and body["data"]["status"] not in ("queued", "running"):
                return body["data"]
            time.sleep(0.05)
        raise AssertionError(f"运行 {run_id} 未在 {timeout}s 内结束")

    def outcomes(self, run_id: str) -> dict:
        _, body = self.req("GET", f"/api/v1/admin/runs/{run_id}/items")
        return dict(Counter(item["final_outcome"] for item in body["data"]["items"]
                            if item["final_outcome"] is not None))


class AdminTestCase(unittest.TestCase):
    """起一个带管理配置的服务；tearDown 关闭并清理隔离目录。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-m4-test-")
        tmp = Path(cls._tmp.name)
        cls.cfg = make_admin_config(tmp)
        cls.srv = AdminServer(tmp, cls.cfg)
        cls.tmp = tmp
        status, body = cls.srv.req("GET", "/api/v1/admin/capability")
        assert status == 200 and body["data"]["write_enabled"], body
        cls.srv.token = body["data"]["csrf_token"]

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    def create_scout(self, name: str, path_type: str, source_id: str, config: dict | None = None,
                     *, enabled: bool = True) -> dict:
        status, body = self.srv.req("POST", "/api/v1/admin/scouts", {
            "name": name, "path_type": path_type, "source_id": source_id, "config": config or {},
        }, headers=self.srv.auth_headers())
        self.assertEqual(status, 200, body)
        data = body["data"]
        if enabled:
            status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{data['scout_id']}/status",
                                        {"status": "enabled"}, headers=self.srv.auth_headers())
            self.assertEqual(status, 200, body)
            data = body["data"]
        return data


class CapabilityAndStartupTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="pigsy-m4-cap-")
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_without_admin_config_writes_are_refused_and_capability_explains(self):
        srv = AdminServer(self.tmp, None)
        try:
            status, body = srv.req("GET", "/api/v1/admin/capability")
            self.assertEqual(status, 200)
            self.assertEqual(body["data"]["write_enabled"], False)
            self.assertEqual(body["data"]["reason_code"], "admin_not_configured")
            self.assertIsNone(body["data"]["csrf_token"])
            self.assertEqual(body["data"]["scheduler"]["state"], "disabled")
            for method, path in (("POST", "/api/v1/admin/scouts"),
                                 ("PUT", "/api/v1/admin/scouts/x/schedule"),
                                 ("POST", "/api/v1/admin/scheduler/tick")):
                status, body = srv.req(method, path, {"name": "x"})
                self.assertEqual((status, body["error"]["code"]), (503, "admin_not_configured"), body)
                self.assertTrue(body["error"]["message"])
            status, body = srv.req("GET", "/api/v1/admin/scouts")
            self.assertEqual((status, body["error"]["code"]), (503, "admin_not_configured"))
        finally:
            srv.stop()

    def test_unreadable_admin_config_reports_reason(self):
        bad = self.tmp / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        with self.assertRaises(AdminError) as ctx:
            create_app(dist_dir=self.tmp / "dist", admin_config=bad)
        self.assertEqual(ctx.exception.code, "admin_config_unreadable")

    def test_admin_db_must_not_overlap_frozen_sources(self):
        (self.tmp / "frozen.sqlite").write_bytes(b"")
        real_cfg = self.tmp / "real.json"
        real_cfg.write_text(json.dumps({"batches": [
            {"id": "ops-x", "label": "X", "snapshot": "snap.json", "db": "frozen.sqlite"}],
            "workbench_db": "ops-wb.sqlite"}), encoding="utf-8")
        (self.tmp / "snap.json").write_text("{}", encoding="utf-8")
        cfg = make_admin_config(self.tmp, workbench_db="frozen.sqlite")
        with self.assertRaises(AdminError) as ctx:
            create_app(dist_dir=self.tmp / "dist", real_config=real_cfg, admin_config=cfg)
        self.assertEqual(ctx.exception.code, "admin_db_conflict")

    def test_second_writable_instance_is_refused_while_first_holds_the_lock(self):
        cfg = make_admin_config(self.tmp)
        holder = WorkbenchStore(self.tmp / "wb.sqlite", REPO, replay_only=True)
        try:
            self.assertTrue(holder.is_writer_owner)
            with self.assertRaises(AdminError) as ctx:
                create_app(dist_dir=self.tmp / "dist", admin_config=cfg)
            self.assertEqual(ctx.exception.code, "admin_write_lock_busy")
        finally:
            holder.close()


class WriteGuardTest(AdminTestCase):
    def test_missing_token(self):
        status, body = self.srv.req("POST", "/api/v1/admin/scouts",
                                    {"name": "x", "path_type": "procurement", "source_id": "find-tender-replay"},
                                    headers={})
        self.assertEqual((status, body["error"]["code"]), (403, "csrf_required"))

    def test_wrong_token(self):
        status, body = self.srv.req("POST", "/api/v1/admin/scouts",
                                    {"name": "x", "path_type": "procurement", "source_id": "find-tender-replay"},
                                    headers={"X-CSRF-Token": "wrong"})
        self.assertEqual((status, body["error"]["code"]), (403, "csrf_invalid"))

    def test_cross_site_origin(self):
        status, body = self.srv.req("POST", "/api/v1/admin/scouts", {"name": "x"},
                                    headers={**self.srv.auth_headers(), "Origin": "http://evil.example:9"})
        self.assertEqual((status, body["error"]["code"]), (403, "origin_not_allowed"))

    def test_cross_site_referer_is_rejected_too(self):
        status, body = self.srv.req("POST", "/api/v1/admin/scouts", {"name": "x"},
                                    headers={**self.srv.auth_headers(),
                                             "Referer": f"http://evil.example:{self.srv.port}/app"})
        self.assertEqual((status, body["error"]["code"]), (403, "origin_not_allowed"))

    def test_same_origin_referer_with_path_is_accepted(self):
        scout = self.create_scout("同源 Referer", "procurement", "find-tender-replay")
        status, body = self.srv.req("PUT", f"/api/v1/admin/scouts/{scout['scout_id']}/schedule",
                                    {"timezone": "UTC", "frequency": "interval", "interval_minutes": 15,
                                     "budget_requests": 5, "page_size": 50, "operator": "ops"},
                                    headers={**self.srv.auth_headers(),
                                             "Referer": f"http://127.0.0.1:{self.srv.port}/app/scouts"})
        self.assertEqual(status, 200, body)

    def test_origin_scheme_and_port_are_strict(self):
        cases = (
            (f"https://127.0.0.1:{self.srv.port}", "scheme 不同（https 对 http 服务）"),
            ("http://127.0.0.1", "端口缺省不同"),
            (f"http://localhost:{self.srv.port}", "主机不同（localhost ≠ 127.0.0.1）"),
            ("http://127.0.0.1:99999", "端口越界"),
            ("http://[::1:8800", "畸形地址"),
            ("null", "沙箱 Origin"),
            ("ftp://127.0.0.1:8800", "scheme 非 http/https"),
        )
        for origin, label in cases:
            status, body = self.srv.req("POST", "/api/v1/admin/scouts", {"name": "x"},
                                        headers={**self.srv.auth_headers(), "Origin": origin})
            self.assertEqual((status, body["error"]["code"]), (403, "origin_not_allowed"), label)

    def test_missing_origin_and_referer_is_rejected_for_writes(self):
        status, body = self.srv.req("POST", "/api/v1/admin/scouts",
                                    {"name": "x", "path_type": "procurement", "source_id": "find-tender-replay"},
                                    headers={"Origin": ""})  # 显式空 Origin：模拟无浏览器头的直连客户端
        self.assertEqual((status, body["error"]["code"]), (403, "origin_required"), body)
        self.assertIn("Origin", body["error"]["message"])
        status, body = self.srv.req("POST", "/api/v1/admin/scouts",
                                    {"name": "x", "path_type": "procurement", "source_id": "find-tender-replay"},
                                    headers={"Referer": ""})
        self.assertEqual((status, body["error"]["code"]), (403, "origin_required"), body)
        # 读取不受此约束
        status, _ = self.srv.req("GET", "/api/v1/admin/capability", headers={})
        self.assertEqual(status, 200)

    def test_malformed_host_header_is_rejected_even_for_gets(self):
        status, body = self.srv.req("GET", "/api/v1/admin/capability", host="internal.example")
        self.assertEqual((status, body["error"]["code"]), (403, "host_not_allowed"))
        status, body = self.srv.req("GET", "/api/v1/admin/scouts", host="127.0.0.1:abc")
        self.assertEqual((status, body["error"]["code"]), (403, "host_not_allowed"))
        status, body = self.srv.req("GET", "/api/v1/admin/capability", host="")
        self.assertEqual((status, body["error"]["code"]), (403, "host_not_allowed"))

    def test_forged_host(self):
        status, body = self.srv.req("POST", "/api/v1/admin/scouts", {"name": "x"},
                                    headers=self.srv.auth_headers(), host="internal.example")
        self.assertEqual((status, body["error"]["code"]), (403, "host_not_allowed"))

    def test_form_encoding_is_not_accepted(self):
        status, body = self.srv.req("POST", "/api/v1/admin/scouts", {"name": "x"},
                                    headers=self.srv.auth_headers(), media="application/x-www-form-urlencoded")
        self.assertEqual((status, body["error"]["code"]), (415, "json_required"))

    def test_unknown_request_fields_are_rejected(self):
        status, body = self.srv.req("POST", "/api/v1/admin/scouts",
                                    {"name": "x", "path_type": "procurement", "source_id": "find-tender-replay",
                                     "endpoint_or_path": "/etc/passwd"},
                                    headers=self.srv.auth_headers())
        self.assertEqual((status, body["error"]["code"]), (422, "invalid_parameter"))

    def test_get_endpoints_do_not_require_csrf(self):
        status, _ = self.srv.req("GET", "/api/v1/admin/scouts", headers={})
        self.assertEqual(status, 200)


class LifecycleTest(AdminTestCase):
    """路径 A（采购回放）与路径 B（博主运营输入）创建到运行、条件差异、版本冲突与重试。"""

    # 样本 fixtures/fts-2026-11-30.json 里截止日 2026-12-11（仅日期）的公告，按真实日期评估时会在
    # 2026-12-10T10:00Z–2026-12-12T12:00Z 落为待核实，2027-01-14T12:00Z 起全部过期。管理接口的运行请求
    # 只能指定评估时点、不能指定观察时点（只固定前者会得到 0 条），所以在进程内固定回放时钟。
    @unittest.mock.patch("pigsy_scout.workbench.utc_now", new=lambda: REPLAY_CLOCK)
    def test_path_a_create_run_edit_and_difference(self):
        scout = self.create_scout("A 路径验收", "procurement", "find-tender-replay", enabled=False)
        self.assertEqual(scout["scout_status"], "draft")
        self.assertEqual(scout["versions"][0]["version_num"], 1)
        self.assertFalse(scout["versions"][0]["run_count"])

        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout['scout_id']}/status",
                                    {"status": "enabled"}, headers=self.srv.auth_headers())
        self.assertEqual(body["data"]["scout_status"], "enabled")

        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout['scout_id']}/runs", {},
                                    headers=self.srv.auth_headers())
        self.assertEqual(status, 200)
        first = body["data"]
        self.assertEqual(first["kind"], "collection")
        self.assertEqual(first["trigger_kind"], "manual")
        done = self.srv.run_to_finish(first["run_id"])
        self.assertEqual(done["status"], "succeeded", done)
        self.assertEqual(done["evaluated_at"], REPLAY_CLOCK)  # 回放时钟已固定：观察时点与评估时点对齐
        v1_outcomes = self.srv.outcomes(done["run_id"])
        self.assertGreater(done["item_count"], 0)
        self.assertEqual(v1_outcomes.get("pass", 0) + v1_outcomes.get("reject", 0), done["item_count"])

        latest = self.srv.req("GET", f"/api/v1/admin/scouts/{scout['scout_id']}/versions")[1]["data"]["items"][0]
        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout['scout_id']}", {
            "name": scout["name"],
            "config": {"screening": {"title_keywords": "zzz 关键词不命中"}},
            "base_version_id": latest["version_id"], "change_note": "收紧关键词",
        }, headers=self.srv.auth_headers())
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["versions"][0]["version_num"], 2)
        self.assertNotEqual(body["data"]["active_version_id"], latest["version_id"])

        status, conflict = self.srv.req("POST", f"/api/v1/admin/scouts/{scout['scout_id']}", {
            "name": scout["name"], "config": {}, "base_version_id": latest["version_id"],
        }, headers=self.srv.auth_headers())
        self.assertEqual((status, conflict["error"]["code"]), (409, "version_conflict"))
        self.assertIn(latest["version_id"], conflict["error"]["message"])

        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout['scout_id']}/runs", {},
                                    headers=self.srv.auth_headers())
        second = self.srv.run_to_finish(body["data"]["run_id"])
        self.assertEqual(second["status"], "succeeded")
        v2_outcomes = self.srv.outcomes(second["run_id"])
        self.assertNotEqual(v1_outcomes, v2_outcomes, (v1_outcomes, v2_outcomes))
        self.assertEqual(v2_outcomes.get("reject"), second["item_count"])
        self.assertEqual(second["version_id"], body["data"]["version_id"])

    def test_path_b_creator_run(self):
        scout = self.create_scout("B 路径验收", "creator", "creator-operator-file")
        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout['scout_id']}/runs", {},
                                    headers=self.srv.auth_headers())
        done = self.srv.run_to_finish(body["data"]["run_id"])
        self.assertEqual(done["status"], "succeeded", done)
        self.assertGreater(done["item_count"], 0)
        _, body = self.srv.req("GET", f"/api/v1/admin/runs/{done['run_id']}/items")
        self.assertTrue(all(item["item_key"] for item in body["data"]["items"]))

    def test_edit_with_non_default_config_keeps_custom_fields(self):
        """四审回归：只改 screening 时，其它段的自定义配置必须原样保留（不能回落默认值）。"""

        scout = self.create_scout("非默认配置保留", "procurement", "find-tender-replay", config={
            "screening": {"title_keywords": "kw-v1"},
            "coarse": {"weights": {"demand_intensity": 0.9, "payer_identifiability": 0.04,
                                   "supply_fit": 0.03, "verify_cost": 0.03}, "coarse_pass_min": 0.7},
            "validation": {"quote_deadline_hours": 48, "default_owner": "custom-team"},
        })
        latest = scout["versions"][0]["version_id"]
        v1 = scout["versions"][0]["config"]
        self.assertEqual(v1["coarse"]["weights"]["demand_intensity"], 0.9)
        self.assertEqual(v1["validation"]["quote_deadline_hours"], 48)
        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout['scout_id']}", {
            "name": scout["name"],
            "config": {"screening": {"title_keywords": "kw-v2"}},
            "base_version_id": latest, "change_note": "只改关键词",
        }, headers=self.srv.auth_headers())
        self.assertEqual(status, 200, body)
        v2 = body["data"]["versions"][0]["config"]
        self.assertEqual(body["data"]["versions"][0]["version_num"], 2)
        self.assertEqual(v2["screening"]["title_keywords"], "kw-v2")
        self.assertEqual(v2["coarse"]["weights"]["demand_intensity"], 0.9)  # 自定义权重保留
        self.assertEqual(v2["coarse"]["coarse_pass_min"], 0.7)
        self.assertEqual(v2["validation"]["quote_deadline_hours"], 48)
        self.assertEqual(v2["validation"]["default_owner"], "custom-team")
        self.assertEqual(v2["source"]["source_id"], "find-tender-replay")

    def test_edit_switching_source_drops_old_source_files(self):
        """四审：切来源不得沿用旧来源的文件字段；校验器按新来源回写。"""

        scout = self.create_scout("切来源回归", "procurement", "find-tender-replay")
        v1 = scout["versions"][0]["config"]
        self.assertEqual(v1["source"].get("replay_file"), "fixtures/fts-2026-11-30.json")
        latest = scout["versions"][0]["version_id"]
        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout['scout_id']}", {
            "name": scout["name"],
            "config": {},  # 不带任何文件字段：也不得从旧版本沿用
            "source_id": "find-tender-api",
            "base_version_id": latest, "change_note": "切到在线来源",
        }, headers=self.srv.auth_headers())
        self.assertEqual(status, 200, body)
        v2 = body["data"]["versions"][0]["config"]
        self.assertEqual(v2["source"]["source_id"], "find-tender-api")
        self.assertFalse(v2["source"].get("replay_file"))  # 旧来源的回放文件不沿用（api 模式下为空值）
        # 仅保存，不运行（find-tender-api 是在线来源）：配置合法即通过校验器

    def test_edit_without_base_version_id_is_rejected(self):
        """四审：base_version_id 缺省不得静默覆盖——必须显式拒绝。"""

        scout = self.create_scout("缺 base 拒绝", "procurement", "find-tender-replay")
        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout['scout_id']}", {
            "name": scout["name"], "config": {"screening": {"title_keywords": "x"}},
        }, headers=self.srv.auth_headers())
        self.assertEqual((status, body["error"]["code"]), (422, "invalid_parameter"), body)
        self.assertIn("base_version_id", body["error"]["message"])
        # 最新版本未被动过
        _, detail = self.srv.req("GET", f"/api/v1/admin/scouts/{scout['scout_id']}")
        self.assertEqual(len(detail["data"]["versions"]), 1)

    def test_retry_reuses_inputs_without_new_collection(self):
        scout = self.create_scout("重试验收", "procurement", "find-tender-replay")
        run = self.srv.req("POST", f"/api/v1/admin/scouts/{scout['scout_id']}/runs", {},
                           headers=self.srv.auth_headers())[1]["data"]
        done = self.srv.run_to_finish(run["run_id"])
        status, body = self.srv.req("POST", f"/api/v1/admin/runs/{done['run_id']}/retry", {},
                                    headers=self.srv.auth_headers())
        self.assertEqual(status, 200)
        retried = self.srv.run_to_finish(body["data"]["run_id"])
        self.assertEqual(retried["status"], "succeeded")
        self.assertEqual(retried["retry_of_run_id"], done["run_id"])
        self.assertEqual(retried["version_id"], done["version_id"])
        self.assertEqual(retried["item_count"], done["item_count"])
        self.assertEqual(self.srv.outcomes(retried["run_id"]), self.srv.outcomes(done["run_id"]))

    def test_duplicate_submission_returns_409_with_existing_run(self):
        scout = self.create_scout("重复提交验收", "procurement", "find-tender-replay")
        admin_state = self.srv.admin
        assert admin_state is not None
        started, release = threading.Event(), threading.Event()
        original = admin_state.wb._execute_run

        def slow_run(run_id, **kwargs):
            started.set()
            release.wait(timeout=10)
            return original(run_id, **kwargs)

        admin_state.wb._execute_run = slow_run
        try:
            first = self.srv.req("POST", f"/api/v1/admin/scouts/{scout['scout_id']}/runs", {},
                                 headers=self.srv.auth_headers())[1]["data"]
            self.assertTrue(started.wait(timeout=10), "运行线程未启动")
            status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout['scout_id']}/runs", {},
                                        headers=self.srv.auth_headers())
            self.assertEqual((status, body["error"]["code"]), (409, "run_in_progress"), body)
            self.assertIn(first["run_id"], body["error"]["message"])
        finally:
            release.set()
            admin_state.wb._execute_run = original
        done = self.srv.run_to_finish(first["run_id"])
        self.assertEqual(done["status"], "succeeded")
        # 运行结束后可再次提交
        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout['scout_id']}/runs", {},
                                    headers=self.srv.auth_headers())
        self.assertEqual(status, 200)

    def test_unknown_scout_is_404(self):
        status, body = self.srv.req("GET", "/api/v1/admin/scouts/scout-not-exist")
        self.assertEqual((status, body["error"]["code"]), (404, "not_found"))
        status, body = self.srv.req("POST", "/api/v1/admin/runs/run-not-exist/retry", {},
                                    headers=self.srv.auth_headers())
        self.assertEqual((status, body["error"]["code"]), (404, "not_found"))


class ScheduleTest(AdminTestCase):
    """调度读写、暂停、时区与到期、重复到点只跑一次、中断恢复。"""

    def _prepare(self, name: str) -> str:
        scout = self.create_scout(name, "procurement", "find-tender-replay")
        return scout["scout_id"]

    def test_schedule_requires_enabled_scout(self):
        scout = self.create_scout("调度需先启用", "procurement", "find-tender-replay", enabled=False)
        status, body = self.srv.req("PUT", f"/api/v1/admin/scouts/{scout['scout_id']}/schedule",
                                    {"timezone": "Asia/Shanghai", "frequency": "interval",
                                     "interval_minutes": 60, "budget_requests": 5, "page_size": 50,
                                     "operator": "ops"}, headers=self.srv.auth_headers())
        self.assertEqual((status, body["error"]["code"]), (422, "invalid_parameter"))
        self.assertIn("启用", body["error"]["message"])

    def test_timezone_daily_schedule_and_due_execution(self):
        scout_id = self._prepare("时区与到期")
        status, body = self.srv.req("PUT", f"/api/v1/admin/scouts/{scout_id}/schedule",
                                    {"timezone": "Asia/Shanghai", "frequency": "daily", "daily_at": "09:00",
                                     "budget_requests": 5, "page_size": 50, "operator": "ops"},
                                    headers=self.srv.auth_headers())
        self.assertEqual(status, 200, body)
        schedule = body["data"]["schedule"]
        self.assertFalse(schedule["enabled"])
        self.assertEqual(schedule["daily_at"], "09:00")
        self.assertEqual(schedule["timezone"], "Asia/Shanghai")
        self.assertTrue(schedule["next_run_at"])  # 保存即产生下次计划；但「仅保存计划」不是已运行
        self.assertEqual(schedule["state"], "idle")

        status, body = self.srv.req("POST", "/api/v1/admin/scheduler/tick", {}, headers=self.srv.auth_headers())
        self.assertEqual((status, body["data"]["executed"]), (200, 0))  # 暂停中且未到点：不执行、不算已运行

        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/schedule/resume",
                                    {"operator": "ops"}, headers=self.srv.auth_headers())
        self.assertTrue(body["data"]["schedule"]["enabled"])

        # 时间快进：把下次执行种到过去（隔离库直写），tick 应执行一次且只一次
        store = ScheduleStore(self.tmp / "wb.sqlite")
        store.set_state(scout_id, enabled=1, next_run_at="2026-12-01T01:00:00+00:00",
                        now="2026-12-07T12:00:00+00:00", by="test")
        status, body = self.srv.req("POST", "/api/v1/admin/scheduler/tick", {}, headers=self.srv.auth_headers())
        self.assertEqual(body["data"]["executed"], 1, body)
        increment = body["data"]["runs"][0]
        self.assertEqual(increment["scout_id"], scout_id)
        self.assertEqual(increment["trigger_kind"], "tick")
        done = self.srv.req("GET", f"/api/v1/admin/runs/{increment['run_id']}")[1]["data"]
        self.assertIn(done["status"], ("succeeded", "partial", "blocked", "failed"))
        nxt = store.get(scout_id)["next_run_at"]
        self.assertGreater(nxt, "2026-12-07T12:00:00+00:00")  # 已按频率推进，不补跑错过的次数

        status, body = self.srv.req("POST", "/api/v1/admin/scheduler/tick", {}, headers=self.srv.auth_headers())
        self.assertEqual(body["data"]["executed"], 0)  # 同一到点不重复执行

        status, body = self.srv.req("GET", f"/api/v1/admin/scouts/{scout_id}/schedule/runs")
        self.assertEqual(len(body["data"]["items"]), 1)

    def test_paused_schedule_does_not_run_even_when_due(self):
        scout_id = self._prepare("暂停阻断到期")
        self.srv.req("PUT", f"/api/v1/admin/scouts/{scout_id}/schedule",
                     {"timezone": "UTC", "frequency": "interval", "interval_minutes": 15,
                      "budget_requests": 5, "page_size": 50, "operator": "ops"},
                     headers=self.srv.auth_headers())
        self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/schedule/resume", {"operator": "ops"},
                     headers=self.srv.auth_headers())
        self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/schedule/pause", {"operator": "ops"},
                     headers=self.srv.auth_headers())
        store = ScheduleStore(self.tmp / "wb.sqlite")
        store.set_state(scout_id, enabled=0, next_run_at="2026-12-01T00:00:00+00:00",
                        now="2026-12-07T12:00:00+00:00", by="test")
        status, body = self.srv.req("POST", "/api/v1/admin/scheduler/tick", {}, headers=self.srv.auth_headers())
        self.assertEqual(body["data"]["executed"], 0)
        runs = self.srv.req("GET", f"/api/v1/admin/scouts/{scout_id}/schedule/runs")[1]["data"]["items"]
        self.assertEqual(runs, [])  # 暂停中的到点不产生任何「已运行」记录

    def _blocked_increment(self, name: str) -> tuple[str, ScheduleStore]:
        """保存调度 → 停用 Scout → 到期 tick：回放工作台按承诺阻断增量（不外联、无步骤、不可重试）。"""

        scout = self.create_scout(name, "procurement", "find-tender-replay")
        scout_id = scout["scout_id"]
        status, body = self.srv.req("PUT", f"/api/v1/admin/scouts/{scout_id}/schedule",
                                    {"timezone": "UTC", "frequency": "interval", "interval_minutes": 15,
                                     "budget_requests": 5, "page_size": 50, "operator": "ops"},
                                    headers=self.srv.auth_headers())
        self.assertEqual(status, 200, body)  # 保存调度要求 Scout 处于启用状态
        status, _ = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/status", {"status": "draft"},
                                 headers=self.srv.auth_headers())
        self.assertEqual(status, 200)
        store = ScheduleStore(self.tmp / "wb.sqlite")
        store.set_state(scout_id, enabled=1, next_run_at="2026-12-01T00:00:00+00:00",
                        now="2026-12-07T12:00:00+00:00", by="test")
        status, body = self.srv.req("POST", "/api/v1/admin/scheduler/tick", {}, headers=self.srv.auth_headers())
        self.assertEqual(body["data"]["executed"], 1)
        increment = body["data"]["runs"][0]
        self.assertEqual(increment["status"], "blocked")  # 回放模式不执行定时增量：未发起任何请求
        self.assertEqual(increment["failure"], {"failed_steps": 0, "sources": []})
        self.assertIn("回放", increment["note"])
        return scout_id, store

    def test_disabled_scout_blocks_scheduled_run_but_manual_still_allowed(self):
        scout_id, _store = self._blocked_increment("停用 Scout 调度阻断")
        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {},
                                    headers=self.srv.auth_headers())
        self.assertEqual(status, 200)  # 人工试跑不受门禁限制（既有页面设计）
        done = self.srv.run_to_finish(body["data"]["run_id"])
        self.assertEqual(done["status"], "succeeded")

    def test_increment_retry_rules(self):
        """无可重做步骤的运行拒绝重试；有失败步骤的运行可重试且记录 retry_of。"""

        scout_id, store = self._blocked_increment("增量重试规则")
        blocked_runs = self.srv.req("GET", f"/api/v1/admin/scouts/{scout_id}/schedule/runs")[1]["data"]["items"]
        run_id = blocked_runs[0]["run_id"]
        status, body = self.srv.req("POST", f"/api/v1/admin/runs/{run_id}/retry", {},
                                    headers=self.srv.auth_headers())
        self.assertEqual((status, body["error"]["code"]), (422, "invalid_parameter"))
        self.assertIn("没有需要重试的步骤", body["error"]["message"])

        # 直写一条已结束、带失败步骤的运行（模拟录制数据）：API 只做接线，执行语义由 scout_schedule 套件覆盖
        seeded = store.open_run(run_id="sch-seeded000000", scout_id=scout_id,
                                version_id=blocked_runs[0]["version_id"], trigger_kind="tick", retry_of="",
                                now="2026-12-07T11:30:00+00:00", owner="seed")
        store.add_step({"run_id": seeded["run_id"], "scout_id": scout_id, "source": "discovery", "video_id": "",
                        "status": "failed", "message": "seeded failure", "at": seeded["started_at"]})
        store.finish_run(seeded["run_id"], status="failed", requests=0, summary={}, now="2026-12-07T11:30:01+00:00")
        status, retry = self.srv.req("POST", f"/api/v1/admin/runs/{seeded['run_id']}/retry", {},
                                     headers=self.srv.auth_headers())
        self.assertEqual(status, 200, retry)
        self.assertEqual(retry["data"]["retry_of"], seeded["run_id"])
        self.assertNotEqual(retry["data"]["run_id"], seeded["run_id"])
        detail = self.srv.req("GET", f"/api/v1/admin/runs/{retry['data']['run_id']}")[1]["data"]
        self.assertEqual(detail["kind"], "increment")
        self.assertEqual(detail["status"], "blocked")  # 回放工作台：重试同样不发起请求

    def test_interrupted_run_is_marked_and_cursor_flow_continues(self):
        scout_id = self._prepare("中断恢复")
        self.srv.req("PUT", f"/api/v1/admin/scouts/{scout_id}/schedule",
                     {"timezone": "UTC", "frequency": "interval", "interval_minutes": 15,
                      "budget_requests": 5, "page_size": 50, "operator": "ops"},
                     headers=self.srv.auth_headers())
        store = ScheduleStore(self.tmp / "wb.sqlite")
        # 其他执行者遗留的 running 记录 + 到期计划
        legacy = store.open_run(run_id="sch-legacy000000", scout_id=scout_id, version_id="ver-legacy",
                                trigger_kind="tick", retry_of="", now="2026-12-07T11:00:00+00:00",
                                owner="other-process")
        store.set_state(scout_id, enabled=1, next_run_at="2026-12-01T00:00:00+00:00",
                        now="2026-12-07T12:00:00+00:00", by="test")
        status, body = self.srv.req("POST", "/api/v1/admin/scheduler/tick", {}, headers=self.srv.auth_headers())
        self.assertEqual(body["data"]["executed"], 1)
        recovered = store.get_run("sch-legacy000000")
        self.assertEqual(recovered["status"], "interrupted")  # 下一次 tick 标为中断，游标不动
        self.assertEqual(store.get(scout_id)["state"], "idle")


class IdempotencyTest(AdminTestCase):
    """退回项 2：Idempotency-Key 原子幂等；在途扫描全量；中断恢复与并发复核。"""

    def _make_scout(self, name: str) -> str:
        scout = self.create_scout(name, "procurement", "find-tender-replay")
        return scout["scout_id"]

    def test_key_replays_finished_run_without_reexecution(self):
        scout_id = self._make_scout("幂等重放")
        headers = {**self.srv.auth_headers(), "Idempotency-Key": "intent-001"}
        first = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {}, headers=headers)[1]["data"]
        done = self.srv.run_to_finish(first["run_id"])
        self.assertEqual(done["status"], "succeeded")
        runs_after_first = self.srv.req("GET", f"/api/v1/admin/scouts/{scout_id}/runs")[1]["data"]["total_recent"]

        replay = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {}, headers=headers)[1]["data"]
        self.assertEqual(replay["run_id"], first["run_id"])  # 同键：返回原运行（且已是终态）
        self.assertEqual(replay["status"], "succeeded")
        runs_after_replay = self.srv.req("GET", f"/api/v1/admin/scouts/{scout_id}/runs")[1]["data"]["total_recent"]
        self.assertEqual(runs_after_first, runs_after_replay)  # 没有再次执行

    def test_key_replays_while_original_still_running(self):
        scout_id = self._make_scout("幂等在途")
        admin_state = self.srv.admin
        started, release = threading.Event(), threading.Event()
        original = admin_state.wb._execute_run

        def slow_run(run_id, **kwargs):
            started.set()
            release.wait(timeout=10)
            return original(run_id, **kwargs)

        admin_state.wb._execute_run = slow_run
        try:
            headers = {**self.srv.auth_headers(), "Idempotency-Key": "intent-inflight"}
            first = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {}, headers=headers)[1]["data"]
            self.assertTrue(started.wait(timeout=10))
            replay = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {}, headers=headers)[1]["data"]
            self.assertEqual(replay["run_id"], first["run_id"])  # 在途时同键也是重放，不是 409、不是新运行
        finally:
            release.set()
            admin_state.wb._execute_run = original
        self.srv.run_to_finish(first["run_id"])

    def test_retry_honors_idempotency_key(self):
        scout_id = self._make_scout("幂等重试")
        run = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {},
                           headers=self.srv.auth_headers())[1]["data"]
        done = self.srv.run_to_finish(run["run_id"])
        headers = {**self.srv.auth_headers(), "Idempotency-Key": "retry-intent-1"}
        first_retry = self.srv.req("POST", f"/api/v1/admin/runs/{done['run_id']}/retry", {}, headers=headers)[1]["data"]
        retried = self.srv.run_to_finish(first_retry["run_id"])
        self.assertEqual(retried["status"], "succeeded")
        replay = self.srv.req("POST", f"/api/v1/admin/runs/{done['run_id']}/retry", {}, headers=headers)[1]["data"]
        self.assertEqual(replay["run_id"], first_retry["run_id"])  # 重放同一重试，不再多跑一次
        runs = self.srv.req("GET", f"/api/v1/admin/scouts/{scout_id}/runs")[1]["data"]["total_recent"]
        self.assertEqual(runs, 2)

    def test_same_key_different_payload_is_409(self):
        scout_id = self._make_scout("摘要绑定")
        first = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {},
                             headers={**self.srv.auth_headers(), "Idempotency-Key": "intent-digest"})[1]["data"]
        self.srv.run_to_finish(first["run_id"])
        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs",
                                    {"evaluated_at": "2026-12-07T00:00:00Z"},
                                    headers={**self.srv.auth_headers(), "Idempotency-Key": "intent-digest"})
        self.assertEqual((status, body["error"]["code"]), (409, "idempotency_payload_mismatch"), body)
        runs = self.srv.req("GET", f"/api/v1/admin/scouts/{scout_id}/runs")[1]["data"]["total_recent"]
        self.assertEqual(runs, 1)  # 拒绝且未产生新运行

    def test_fault_injection_crash_before_start_completes_exactly_once(self):
        """故障注入：占位已持久化、进程在 start_run 之前中断。重放同一键补执行一次，绝不双跑。"""

        from api.app import payload_digest
        from api.app import RunCreateBody
        scout_id = self._make_scout("注入：启动前中断")
        scope = f"/api/v1/admin/scouts/{scout_id}/runs"
        digest = payload_digest(RunCreateBody().model_dump())
        self.assertTrue(self.srv.admin.idempotency.place(scope, "intent-crash-early", digest, scout_id))
        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {},
                                    headers={**self.srv.auth_headers(), "Idempotency-Key": "intent-crash-early"})
        self.assertEqual(status, 200, body)
        first = body["data"]
        done = self.srv.run_to_finish(first["run_id"])
        self.assertEqual(done["status"], "succeeded")
        # 再重放：仍返回同一运行，总数保持 1
        replay = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {},
                              headers={**self.srv.auth_headers(), "Idempotency-Key": "intent-crash-early"})[1]["data"]
        self.assertEqual(replay["run_id"], first["run_id"])
        runs = self.srv.req("GET", f"/api/v1/admin/scouts/{scout_id}/runs")[1]["data"]["total_recent"]
        self.assertEqual(runs, 1)

    def test_fault_injection_crash_after_start_binds_the_existing_run(self):
        """故障注入：start_run 已落库、绑定前中断。重放按占位时刻窗口找到该运行并绑定，不再启动新的。"""

        scout_id = self._make_scout("注入：启动后中断")
        scope = f"/api/v1/admin/scouts/{scout_id}/runs"
        from api.app import payload_digest, RunCreateBody
        self.assertTrue(self.srv.admin.idempotency.place(scope, "intent-crash-late",
                                                         payload_digest(RunCreateBody().model_dump()), scout_id))
        orphan = self.srv.admin.wb.start_run(scout_id, sync=False, trigger_kind="manual")  # 绕过 API：模拟绑定前中断
        done = self.srv.run_to_finish(orphan["run_id"])
        self.assertEqual(done["status"], "succeeded")
        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {},
                                    headers={**self.srv.auth_headers(), "Idempotency-Key": "intent-crash-late"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["run_id"], orphan["run_id"])  # 自愈绑定既有运行
        runs = self.srv.req("GET", f"/api/v1/admin/scouts/{scout_id}/runs")[1]["data"]["total_recent"]
        self.assertEqual(runs, 1)  # 没有第二个运行

    def test_fault_injection_pending_placeholder_survives_restart_without_duplicate(self):
        """故障注入：pending 占位跨重启仍解析唯一结局（不重复启动、给出可核对状态）。"""

        import sqlite3 as _sq
        from api.app import payload_digest
        scout_id = self._make_scout("注入：占位跨重启")
        from api.app import payload_digest, RunCreateBody
        scope = f"/api/v1/admin/scouts/{scout_id}/runs"
        self.assertTrue(self.srv.admin.idempotency.place(scope, "intent-restart",
                                                         payload_digest(RunCreateBody().model_dump()), scout_id))
        self.srv.stop()
        restarted = AdminServer(self.tmp, self.cfg)
        type(self).srv = restarted
        status, body = restarted.req("GET", "/api/v1/admin/capability")
        restarted.token = body["data"]["csrf_token"]
        status, body = restarted.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {},
                                     headers={**restarted.auth_headers(), "Idempotency-Key": "intent-restart"})
        self.assertEqual(status, 200, body)
        first = body["data"]
        restarted.run_to_finish(first["run_id"])
        replay = restarted.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {},
                               headers={**restarted.auth_headers(), "Idempotency-Key": "intent-restart"})[1]["data"]
        self.assertEqual(replay["run_id"], first["run_id"])
        with _sq.connect(self.tmp / "wb.sqlite") as conn:
            total = conn.execute("SELECT COUNT(*) FROM runs WHERE scout_id = ?", (scout_id,)).fetchone()[0]
            state = conn.execute(
                "SELECT state, run_id FROM admin_idempotency WHERE idem_key = 'intent-restart'").fetchone()
        self.assertEqual(total, 1)  # 跨重启不重复启动
        self.assertEqual((state[0], state[1]), ("started", first["run_id"]))  # 占位状态可核对

    def test_fault_injection_sch_retry_crash_before_bind_binds_not_reexecutes(self):
        """终审注入：sch- 重试在「schedule.retry 已启动、绑定前」中断。重放按 scout_schedule_runs.retry_of
        窗口找到该次增量并绑定，绝不再次执行（查错表会把它当成零条而重复跑）。"""

        from api.app import payload_digest
        blocked = ScheduleTest._blocked_increment  # 借用「调度保存→停用→到期 tick」夹具（同为 AdminTestCase 实例）
        scout_id, store = blocked(self, "注入：sch 重试绑定前中断")
        version_id = self.srv.req("GET", f"/api/v1/admin/scouts/{scout_id}")[1]["data"]["active_version_id"]
        # 直写一条已结束、带失败步骤的增量运行（回放工作台的 tick 运行无步骤、不可重试）
        seeded = store.open_run(run_id="sch-seedfail00000", scout_id=scout_id, version_id=version_id,
                                trigger_kind="tick", retry_of="", now="2026-12-07T11:30:00+00:00", owner="seed")
        store.add_step({"run_id": seeded["run_id"], "scout_id": scout_id, "source": "discovery", "video_id": "",
                        "status": "failed", "message": "seeded failure", "at": seeded["started_at"]})
        store.finish_run(seeded["run_id"], status="failed", requests=0, summary={},
                         now="2026-12-07T11:30:01+00:00")
        failed_id = seeded["run_id"]
        scope = "/api/v1/admin/runs/retry"
        digest = payload_digest({"run_id": failed_id})
        self.assertTrue(self.srv.admin.idempotency.place(scope, "sch-crash", digest, scout_id))
        # 模拟绑定前中断：绕过 API 直接启动重试（只写 scout_schedule_runs.retry_of，不写 runs.retry_of_run_id）
        retried = self.srv.admin.schedule.retry(failed_id, by="seed")
        self.assertEqual(retried["retry_of"], failed_id)
        # 同键重放：必须绑定到已有重试，不得再次执行
        status, body = self.srv.req("POST", f"/api/v1/admin/runs/{failed_id}/retry", {},
                                    headers={**self.srv.auth_headers(), "Idempotency-Key": "sch-crash"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["run_id"], retried["run_id"])
        # 校验 kind 与唯一性：sch- 的重试在 scout_schedule_runs 里恰一条，绑定 kind 为 increment
        import sqlite3 as _sq
        with _sq.connect(self.tmp / "wb.sqlite") as conn:
            count = conn.execute("SELECT COUNT(*) FROM scout_schedule_runs WHERE retry_of = ?",
                                 (failed_id,)).fetchone()[0]
            row = conn.execute("SELECT kind, state FROM admin_idempotency WHERE idem_key = 'sch-crash'").fetchone()
        self.assertEqual(count, 1)
        self.assertEqual(row, ("increment", "started"))

    def test_lost_place_race_returns_409_and_never_executes(self):
        """终审：place 竞争失败（占位归属未定）→ 409，不得补执行。"""

        import sqlite3 as _sq
        from unittest import mock
        from api.app import payload_digest, RunCreateBody
        scout_id = self._make_scout("注入：占位竞争失败")
        scope = f"/api/v1/admin/scouts/{scout_id}/runs"
        digest = payload_digest(RunCreateBody().model_dump())
        # 预置占位，并让处理流程的第一次 lookup 看不见它（模拟与并发请求的竞争时序）；其后恢复真实读取
        self.assertTrue(self.srv.admin.idempotency.place(scope, "race-key", digest, scout_id))
        real_lookup = self.srv.admin.idempotency.lookup
        calls = {"n": 0}

        def first_lookup_invisible(s, k):
            calls["n"] += 1
            return None if calls["n"] == 1 else real_lookup(s, k)

        with mock.patch.object(self.srv.admin.idempotency, "lookup", side_effect=first_lookup_invisible):
            status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {},
                                        headers={**self.srv.auth_headers(), "Idempotency-Key": "race-key"})
        self.assertEqual((status, body["error"]["code"]), (409, "idempotency_in_flight"), body)
        self.assertIn("pending", body["error"]["message"])
        with _sq.connect(self.tmp / "wb.sqlite") as conn:
            total = conn.execute("SELECT COUNT(*) FROM runs WHERE scout_id = ?", (scout_id,)).fetchone()[0]
        self.assertEqual(total, 0)  # 竞争失败绝不启动运行
        # 竞争者消失后（恢复正常 lookup），同键重放按崩溃遗留自愈：补执行恰一次
        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {},
                                    headers={**self.srv.auth_headers(), "Idempotency-Key": "race-key"})
        self.assertEqual(status, 200, body)
        done = self.srv.run_to_finish(body["data"]["run_id"])
        self.assertEqual(done["status"], "succeeded")
        with _sq.connect(self.tmp / "wb.sqlite") as conn:
            total = conn.execute("SELECT COUNT(*) FROM runs WHERE scout_id = ?", (scout_id,)).fetchone()[0]
        self.assertEqual(total, 1)

    def test_collection_retry_binds_kind_collection(self):
        """终审：普通（run-）重试的绑定 kind 是 collection，不是 increment。"""

        from api.app import payload_digest
        scout_id = self._make_scout("kind 断言")
        run = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {},
                           headers=self.srv.auth_headers())[1]["data"]
        done = self.srv.run_to_finish(run["run_id"])
        status, body = self.srv.req("POST", f"/api/v1/admin/runs/{done['run_id']}/retry", {},
                                    headers={**self.srv.auth_headers(), "Idempotency-Key": "kind-check"})
        self.assertEqual(status, 200, body)
        import sqlite3 as _sq
        with _sq.connect(self.tmp / "wb.sqlite") as conn:
            row = conn.execute("SELECT kind FROM admin_idempotency WHERE idem_key = 'kind-check'").fetchone()
        self.assertEqual(row[0], "collection")

    def test_same_key_on_different_scouts_is_independent(self):
        scout_a = self._make_scout("幂等作用域 A")
        scout_b = self._make_scout("幂等作用域 B")
        run_a = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_a}/runs", {},
                             headers={**self.srv.auth_headers(), "Idempotency-Key": "shared-key"})[1]["data"]
        run_b = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_b}/runs", {},
                             headers={**self.srv.auth_headers(), "Idempotency-Key": "shared-key"})[1]["data"]
        self.assertNotEqual(run_a["run_id"], run_b["run_id"])  # scope 按端点隔离，互不重放

    def test_in_progress_scan_is_not_limited_to_recent_20(self):
        scout_id = self._make_scout("全量在途扫描")
        _, detail = self.srv.req("GET", f"/api/v1/admin/scouts/{scout_id}")
        version_id = detail["data"]["active_version_id"]
        # 直插一条「更早」的在途运行（其他执行者持有），再塞 25 条已结束的把最近的挤下去
        import sqlite3 as _sq
        with _sq.connect(self.tmp / "wb.sqlite") as conn:
            now = "2026-12-07T12:00:00Z"
            conn.execute(
                "INSERT INTO runs (run_id, scout_id, version_id, version_tag, source_id, connector, access_mode,"
                " ingest_channel, data_class, status, trigger_kind, owner_id, window_mode, evaluated_at,"
                " evaluated_at_mode, observed_at, auth_check_json, evidence_keys_json, summary_json, items_json,"
                " created_at) VALUES ('run-stale-running0000', ?, ?, 'v', 'find-tender-replay', 'find_tender',"
                " 'replay_file', 'find_tender_replay', 'replay', 'running', 'manual', 'other-owner', 'file', ?,"
                " 'runtime_frozen', ?, '{}', '[]', '{}', '[]', ?)",
                (scout_id, version_id, now, now, now))
            for i in range(25):
                conn.execute(
                    "INSERT INTO runs (run_id, scout_id, version_id, version_tag, source_id, connector, access_mode,"
                    " ingest_channel, data_class, status, trigger_kind, owner_id, window_mode, evaluated_at,"
                    " evaluated_at_mode, observed_at, auth_check_json, evidence_keys_json, summary_json, items_json,"
                    " created_at) VALUES (?, ?, ?, 'v', 'find-tender-replay', 'find_tender', 'replay_file',"
                    " 'find_tender_replay', 'replay', 'succeeded', 'manual', 'x', 'file', ?, 'runtime_frozen', ?,"
                    " '{}', '[]', '{}', '[]', ?)",
                    (f"run-bulk-{i:03d}", scout_id, version_id, now, now, f"2026-12-07T{12:02d}:59:{i:02d}Z"))
        status, body = self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {},
                                    headers=self.srv.auth_headers())
        self.assertEqual((status, body["error"]["code"]), (409, "run_in_progress"), body)
        self.assertIn("run-stale-running0000", body["error"]["message"])

    def test_restart_marks_foreign_running_runs_interrupted_then_accepts_new_runs(self):
        scout_id = self._make_scout("中断恢复重启")
        import sqlite3 as _sq
        _, detail = self.srv.req("GET", f"/api/v1/admin/scouts/{scout_id}")
        version_id = detail["data"]["active_version_id"]
        with _sq.connect(self.tmp / "wb.sqlite") as conn:
            now = "2026-12-07T12:00:00Z"
            conn.execute(
                "INSERT INTO runs (run_id, scout_id, version_id, version_tag, source_id, connector, access_mode,"
                " ingest_channel, data_class, status, trigger_kind, owner_id, window_mode, evaluated_at,"
                " evaluated_at_mode, observed_at, auth_check_json, evidence_keys_json, summary_json, items_json,"
                " created_at) VALUES ('run-dead-process0000', ?, ?, 'v', 'find-tender-replay', 'find_tender',"
                " 'replay_file', 'find_tender_replay', 'replay', 'running', 'manual', 'pid-dead', 'file', ?,"
                " 'runtime_frozen', ?, '{}', '[]', '{}', '[]', ?)",
                (scout_id, version_id, now, now, now))
        self.srv.stop()  # 模拟服务重启：上一进程持有者已死
        restarted = AdminServer(self.tmp, self.cfg)
        type(self).srv = restarted  # 之后与 tearDownClass 统一用重启后的实例
        status, body = restarted.req("GET", "/api/v1/admin/capability")
        restarted.token = body["data"]["csrf_token"]
        row = _sq.connect(self.tmp / "wb.sqlite").execute(
            "SELECT status FROM runs WHERE run_id = 'run-dead-process0000'").fetchone()
        self.assertEqual(row[0], "failed")  # 启动时把前任遗留的在途标为失败（游标/证据不动，引擎保证）
        status, body = restarted.req("POST", f"/api/v1/admin/scouts/{scout_id}/runs", {},
                                     headers=restarted.auth_headers())
        self.assertEqual(status, 200, body)
        done = restarted.run_to_finish(body["data"]["run_id"])
        self.assertEqual(done["status"], "succeeded")


class ScheduleExecutionTest(unittest.TestCase):
    """退回项 3（D5）：隔离假 opener 在管理层证明定时到期成功、暂停无执行、失败重试与去重。零外联。"""

    T0 = "2026-12-07T12:00:00Z"

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-m4-d5-")
        tmp = Path(cls._tmp.name)
        key_file = tmp / "key.txt"
        key_file.write_text("SYNTH-KEY\n", encoding="utf-8")
        cls.tmp = tmp

        # 共享假 opener：search/channels 走分页计划（多页同内容：每个用例的 yt-requery 都能看到同一批视频），
        # commentThreads 按视频返回合成线程（可注入失败）
        cls.videos = ("v1", "v2")
        page = {"items": [_video("v1", "UC-A"), _video("v2", "UC-A")]}
        cls.search = _TermOpener(
            {"woodworking jig": [dict(page) for _ in range(12)]},
            [_channel("UC-A")])
        cls.feed = {"v1": {}, "v2": {}}
        cls.fail_videos: set[str] = set()

        def comment_handler(req):
            params = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(req.full_url).query).items()}
            video_id = params["videoId"]
            if video_id in cls.fail_videos:
                raise comments_mod.CommentError("合成读取失败", kind="http_error")
            items = sorted(cls.feed[video_id].values(),
                           key=lambda t: t["snippet"]["topLevelComment"]["snippet"]["publishedAt"], reverse=True)
            return _FakeResponse({"items": items})

        class _Shared:
            def open(self, req, timeout=20.0):
                path = urllib.parse.urlparse(req.full_url).path
                if path.endswith("commentThreads"):
                    return comment_handler(req)
                return cls.search.open(req, timeout=timeout)

        cls.shared = _Shared()
        real_cls = admin_mod.WorkbenchStore

        def factory(db, project, *, replay_only):
            return real_cls(db, project, replay_only=replay_only, youtube_api_key_file=str(key_file),
                            youtube_opener=cls.shared)

        cls._patcher = unittest.mock.patch.object(admin_mod, "WorkbenchStore", factory)
        cls._patcher.start()
        # 专用实例：replay_only=false 让定时增量真实执行，离线性由假 opener 保证（factory 注入，零外联）
        cfg = make_admin_config(tmp, extra={"tick_interval_seconds": 0, "replay_only": False})
        cls.srv = AdminServer(tmp, cfg)
        status, body = cls.srv.req("GET", "/api/v1/admin/capability")
        cls.srv.token = body["data"]["csrf_token"]
        # 评论与探测共用来源每小时计数：放宽以支持多轮用例
        import sqlite3 as _sq
        with _sq.connect(tmp / "wb.sqlite") as conn:
            conn.execute("UPDATE sources SET rate_limit_per_hour = 600 WHERE source_id = 'youtube-public-api'")

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._patcher.stop()
        cls._tmp.cleanup()

    @classmethod
    def _add_comment(cls, video_id: str, cid: str, published: str):
        cls.feed[video_id][cid] = {"id": cid, "snippet": {"videoId": video_id, "totalReplyCount": 0,
                                                          "topLevelComment": {"id": cid, "snippet": {
                                                              "videoId": video_id, "authorDisplayName": "Bob",
                                                              "authorChannelId": {"value": f"UC-{cid}"},
                                                              "textOriginal": "storage jig please",
                                                              "likeCount": 1, "publishedAt": published}}}}

    @classmethod
    def _prepare(cls) -> str:
        status, body = cls.srv.req("POST", "/api/v1/admin/scouts", {
            "name": f"D5 定时 {cls.T0[11:16]}", "path_type": "creator", "source_id": "youtube-public-api",
            "config": {"screening": {"youtube_discovery": {"seed_terms": "woodworking jig", "max_pages": 1}}},
        }, headers=cls.srv.auth_headers())
        assert status == 200, body
        scout_id = body["data"]["scout_id"]
        status, body = cls.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/status", {"status": "enabled"},
                                   headers=cls.srv.auth_headers())
        assert status == 200, body
        status, body = cls.srv.req("PUT", f"/api/v1/admin/scouts/{scout_id}/schedule",
                                   {"timezone": "UTC", "frequency": "interval", "interval_minutes": 15,
                                    "budget_requests": 10, "page_size": 100, "operator": "ops"},
                                   headers=cls.srv.auth_headers())
        assert status == 200, body
        cls.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/schedule/resume", {"operator": "ops"},
                    headers=cls.srv.auth_headers())
        cls._add_comment("v1", "c1", "2026-12-01T10:00:00Z")
        cls._add_comment("v2", "c2", "2026-12-01T11:00:00Z")
        return scout_id

    @classmethod
    def _seed_due(cls, scout_id: str):
        store = ScheduleStore(cls.tmp / "wb.sqlite")
        store.set_state(scout_id, enabled=1, next_run_at="2026-12-01T00:00:00+00:00",
                        now="2026-12-07T12:00:00+00:00", by="test")
        return store

    def test_due_execution_succeeds_end_to_end(self):
        scout_id = self._prepare()
        store = self._seed_due(scout_id)
        status, body = self.srv.req("POST", "/api/v1/admin/scheduler/tick", {}, headers=self.srv.auth_headers())
        self.assertEqual(body["data"]["executed"], 1, body)
        increment = body["data"]["runs"][0]
        self.assertEqual(increment["status"], "succeeded", increment)  # 到期真实执行成功（假 opener，零外联）
        self.assertGreater(increment["requests"], 0)
        detail = self.srv.req("GET", f"/api/v1/admin/runs/{increment['run_id']}")[1]["data"]
        statuses = {step["status"] for step in detail["steps"]}
        self.assertEqual(statuses, {"ok"})
        sources = sorted({(s["source"], s["video_id"]) for s in detail["steps"]})
        self.assertEqual(sources, [("comments", "v1"), ("comments", "v2"), ("discovery", "")])
        from datetime import datetime, timezone
        nxt = datetime.fromisoformat(store.get(scout_id)["next_run_at"].replace("Z", "+00:00"))
        self.assertGreater(nxt, datetime.now(timezone.utc))  # 已按真实时刻推进到未来

    def test_paused_schedule_executes_nothing_even_when_due(self):
        scout_id = self._prepare()
        self._seed_due(scout_id)
        self.srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/schedule/pause", {"operator": "ops"},
                     headers=self.srv.auth_headers())
        status, body = self.srv.req("POST", "/api/v1/admin/scheduler/tick", {}, headers=self.srv.auth_headers())
        self.assertEqual(body["data"]["executed"], 0)
        runs = self.srv.req("GET", f"/api/v1/admin/scouts/{scout_id}/schedule/runs")[1]["data"]["items"]
        self.assertEqual(runs, [])  # 暂停不可绕过：没有运行记录，也没有任何外联

    def test_failure_then_retry_only_redoes_failed_steps(self):
        scout_id = self._prepare()
        self.fail_videos.add("v2")
        self._seed_due(scout_id)
        body = self.srv.req("POST", "/api/v1/admin/scheduler/tick", {}, headers=self.srv.auth_headers())[1]
        increment = body["data"]["runs"][0]
        self.assertEqual(increment["status"], "partial", increment)  # v1 成功、v2 失败
        self.assertEqual(increment["failure"]["sources"], ["comments"])
        self.fail_videos.clear()

        status, retry = self.srv.req("POST", f"/api/v1/admin/runs/{increment['run_id']}/retry", {},
                                     headers=self.srv.auth_headers())
        self.assertEqual(status, 200, retry)
        self.assertEqual(retry["data"]["retry_of"], increment["run_id"])
        detail = self.srv.req("GET", f"/api/v1/admin/runs/{retry['data']['run_id']}")[1]["data"]
        redone = [(s["source"], s["video_id"]) for s in detail["steps"]]
        self.assertEqual(redone, [("comments", "v2")])  # 只重做失败步骤：探测与 v1 不重跑
        self.assertEqual({s["status"] for s in detail["steps"]}, {"ok"})

    def test_second_run_does_not_duplicate_comments(self):
        scout_id = self._prepare()
        store = self._seed_due(scout_id)
        first = self.srv.req("POST", "/api/v1/admin/scheduler/tick", {}, headers=self.srv.auth_headers())[1]
        self.assertEqual(first["data"]["runs"][0]["status"], "succeeded")
        import sqlite3 as _sq
        with _sq.connect(self.tmp / "wb.sqlite") as conn:
            candidates_before = conn.execute("SELECT COUNT(*) FROM pathb_analyses").fetchone()[0]
        # 时间推进、同一批评论没有变化：第二次到期执行不得产生新候选（按运行+视频+评论幂等）
        self._seed_due(scout_id)
        second = self.srv.req("POST", "/api/v1/admin/scheduler/tick", {}, headers=self.srv.auth_headers())[1]
        self.assertEqual(second["data"]["runs"][0]["status"], "succeeded")
        with _sq.connect(self.tmp / "wb.sqlite") as conn:
            candidates_after = conn.execute("SELECT COUNT(*) FROM pathb_analyses").fetchone()[0]
        self.assertEqual(candidates_before, candidates_after)


class SanitizationAndContractTest(AdminTestCase):
    def test_sanitize_strips_absolute_paths(self):
        text = "输入文件不存在：/var/folders/xx/T/pigsy-secret/evil.json（请检查）"
        out = sanitize(text)
        self.assertNotIn("pigsy-secret", out)
        self.assertIn("[路径]", out)
        self.assertIn("（请检查）", out)

    def test_path_controlled_config_errors_do_not_leak_paths(self):
        status, body = self.srv.req("POST", "/api/v1/admin/scouts", {
            "name": "路径脱敏", "path_type": "creator", "source_id": "creator-operator-file",
            "config": {"source": {"operator_file": f"/tmp/pigsy-m4-secret-{id(self)}/evil.json"}},
        }, headers=self.srv.auth_headers())
        self.assertEqual(status, 422)
        self.assertNotIn("pigsy-m4-secret", body["error"]["message"])
        self.assertEqual(body["error"]["code"], "config_path_not_allowed")
        # 嵌套字段同样拒绝；错误信息也不含提交的路径
        for bad in ({"screening": {"nested": {"api_key": "sk-secret"}}},
                    {"fine": {"inputs_file": "fixtures/../secret.json"}},
                    {"source": {"operator_file": "file:///etc/passwd"}},
                    {"fine": {"inputs_file": "https://evil.example/x.json"}}):
            status, body = self.srv.req("POST", "/api/v1/admin/scouts", {
                "name": "嵌套拒绝", "path_type": "creator", "source_id": "creator-operator-file",
                "config": bad,
            }, headers=self.srv.auth_headers())
            self.assertEqual(status, 422, bad)
            self.assertIn(body["error"]["code"], ("config_field_not_allowed", "config_path_not_allowed"), body)
            self.assertNotIn("sk-secret", body["error"]["message"])
            self.assertNotIn("evil.example", body["error"]["message"])

    def test_returned_config_is_sanitized_and_stays_clean(self):
        scout = self.create_scout("返回配置脱敏", "procurement", "find-tender-replay", enabled=False)
        _, body = self.srv.req("GET", f"/api/v1/admin/scouts/{scout['scout_id']}/versions")
        config = body["data"]["items"][0]["config"]
        self.assertNotIn("api_key", json.dumps(config))
        for absolute in ("/Users/", "/tmp/", "/Volumes/", "/var/folders/"):
            self.assertNotIn(absolute, json.dumps(config), absolute)

    def test_error_responses_keep_unified_shape(self):
        for path, method, body in (("/api/v1/admin/scouts/scout-x", "GET", None),
                                   ("/api/v1/admin/scouts/scout-x", "POST",
                                    {"name": "x", "config": {}, "base_version_id": "ver-x"}),
                                   ("/api/v1/admin/runs/run-x", "GET", None)):
            status, payload = self.srv.req(method, path, body, headers=self.srv.auth_headers())
            self.assertEqual(status, 404)
            self.assertEqual(sorted(payload["error"]), ["code", "message", "request_id"])
            self.assertEqual(payload["error"]["code"], "not_found")

    def test_m3_routes_are_untouched(self):
        status, body = self.srv.req("GET", "/api/v1/overview?mode=demo")
        self.assertEqual(status, 200)
        self.assertEqual(body["meta"]["mode"], "demo")
        self.assertEqual(body["data"]["total_scouts"], 5)
        status, body = self.srv.req("GET", "/api/v1/opportunities?mode=demo&page_size=1")
        self.assertEqual(body["data"]["total"], 30)
        status, body = self.srv.req("GET", "/api/v1/scouts?mode=real")
        # 未配置 real：503 固定原因，不退回样例
        self.assertEqual((status, body["error"]["code"]), (503, "real_not_configured"))
        # M3 只读接口不接受写方法（admin 路由之外仍是 GET-only）
        status, body = self.srv.req("POST", "/api/v1/overview?mode=demo", {}, headers=self.srv.auth_headers())
        self.assertEqual((status, body["error"]["code"]), (405, "method_not_allowed"))

    def test_contract_export_is_reproducible_and_contains_admin(self):
        import subprocess
        result = subprocess.run(
            ["uv", "run", "--frozen", "--project", "api", "python", "-m", "api.export_openapi", "--check"],
            capture_output=True, text=True, cwd=REPO, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        spec = json.loads((REPO / "api" / "openapi.json").read_text(encoding="utf-8"))
        admin_paths = [p for p in spec["paths"] if p.startswith("/api/v1/admin/")]
        # M4 的 15 个 + M5 商机中心 4 个（列表、详情、动作、Demo 文本）+ M6 资源中心 4 个（集合、详情、联系、报价）
        # + M7 项目管理 3 个（列表、详情、动作）+ M8 工作台数据分析 1 个（只读）+ M9 系统设置 3 个（设置摘要、来源集合、来源详情）
        # + 工作台概览 1 个（只读；已配置工作台、未配置冻结报告时首页选用）
        # + I4 采购线 3 个（需求线索列表、详情、核查记录）+ 商机内部核查记录 1 个
        self.assertEqual(len(admin_paths), 35)
        m3_paths = [p for p in spec["paths"] if not p.startswith("/api/v1/admin/")]
        self.assertEqual(sorted(m3_paths), [
            "/api/v1/health", "/api/v1/metrics", "/api/v1/opportunities",
            "/api/v1/opportunities/{opportunity_id}", "/api/v1/overview", "/api/v1/scouts"])
        write_ops = [f"{m} {p}" for p in admin_paths for m in spec["paths"][p] if m in ("post", "put")]
        # M4 的 9 个 + M5 的商机动作提交 + M6 的建档、编辑、联系记录追加、报价关联 + M7 的项目动作提交 + M9 的来源新建与编辑
        # + I4 的两条核查记录写入口（需求线索与商机各一个）
        self.assertEqual(len(write_ops), 19)


class BackgroundLoopTest(unittest.TestCase):
    def test_tick_interval_loop_executes_due_tasks_and_capability_reports_it(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-m4-loop-") as raw:
            tmp = Path(raw)
            cfg = make_admin_config(tmp, extra={"tick_interval_seconds": 1})
            srv = AdminServer(tmp, cfg)
            try:
                status, body = srv.req("GET", "/api/v1/admin/capability")
                srv.token = body["data"]["csrf_token"]
                cap = body["data"]
                self.assertTrue(cap["scheduler"]["automatic"])
                self.assertEqual(cap["scheduler"]["interval_seconds"], 1)
                self.assertEqual(cap["scheduler"]["state"], "running")
                status, scout = srv.req("POST", "/api/v1/admin/scouts", {
                    "name": "循环验收", "path_type": "procurement", "source_id": "find-tender-replay"},
                    headers=srv.auth_headers())
                scout_id = scout["data"]["scout_id"]
                srv.req("POST", f"/api/v1/admin/scouts/{scout_id}/status", {"status": "enabled"},
                        headers=srv.auth_headers())
                srv.req("PUT", f"/api/v1/admin/scouts/{scout_id}/schedule",
                        {"timezone": "UTC", "frequency": "interval", "interval_minutes": 15,
                         "budget_requests": 5, "page_size": 50, "operator": "ops"}, headers=srv.auth_headers())
                store = ScheduleStore(tmp / "wb.sqlite")
                store.set_state(scout_id, enabled=1, next_run_at="2026-12-01T00:00:00+00:00",
                                now="2026-12-07T12:00:00+00:00", by="test")
                deadline = time.monotonic() + 10
                executed = None
                while time.monotonic() < deadline:
                    items = srv.req("GET", f"/api/v1/admin/scouts/{scout_id}/schedule/runs")[1]["data"]["items"]
                    # 计划运行记录先以 running 落库，执行完才改成终态：读到 running 说明还在执行，等到终态再断言
                    if items and items[0]["status"] != "running":
                        executed = items[0]
                        break
                    time.sleep(0.2)
                self.assertIsNotNone(executed, "后台循环未在 10s 内执行到点计划")
                self.assertIn(executed["status"], ("succeeded", "partial", "blocked", "failed"))
            finally:
                srv.stop()


if __name__ == "__main__":
    unittest.main()
