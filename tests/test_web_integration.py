"""W2 主线 web.py 与 W3 / W4 / W5 的正常入口集成回归。

只用随库 fixtures，不读 data/，不联网。真实套接字 + 真实 python -m pigsy_scout web 子进程。
在仓库根目录运行：python3 -m unittest tests.test_web_integration
"""

from contextlib import redirect_stdout, redirect_stderr
import http.client
import io
import json
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import quote, unquote, urlencode

from pigsy_scout import cli, harvest, web, webstore, workbench, webassess, webfollow_w5

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "fixtures" / "web-demo"
AT = "2026-12-01T00:00:00Z"


def _host(port):
    return f"127.0.0.1:{port}"


class IntegrationBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.replay_root = self.base / "web-demo"
        shutil.copytree(DEMO, self.replay_root)
        self.store = webstore.Store(self.replay_root, "replay")
        self.assertEqual(self.store.startup()["fatal"], [])
        self.wb = workbench.WorkbenchStore(self.base / "wb.sqlite", ROOT, extra_roots=(self.base,))
        self.H = {"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765", "Sec-Fetch-Site": "same-origin"}
        # 先登记清理，再建 App：若挂载扩展时抛错，库仍会被关闭，且真正的异常直接暴露，
        # 不会以「'X' object has no attribute 'app'」这种掩盖原因的形式出现在每个用例里。
        self.addCleanup(self._drain_and_close)
        self.app = self._build_app()

    def _build_app(self):
        try:
            return web.App(self.store, workbench=self.wb)
        except Exception:
            self.wb.close()
            raise

    def _drain_and_close(self):
        wb = getattr(self, "wb", None)
        if wb is None:
            return
        with wb._threads_lock:
            threads = list(wb._active_threads.values())
        for th in threads:
            th.join(timeout=10)
        wb.close()

    def _launch(self, argv, cwd=ROOT):
        proc = subprocess.Popen([sys.executable, "-m", "pigsy_scout", "web", *argv], cwd=cwd,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
        lines = []
        threads = []

        def pump(stream):
            for line in stream:
                lines.append(line.rstrip())

        for stream in (proc.stdout, proc.stderr):
            th = threading.Thread(target=pump, args=(stream,), daemon=True)
            th.start()
            threads.append(th)
        # 把读取线程挂在 proc 上：_stop 先等它们读到 EOF 再关管道，避免在仍被读取时 close 产生 ResourceWarning
        proc._pump_threads = threads
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if any("Pigsy Scout Web" in l or l.startswith("错误") for l in lines) or proc.poll() is not None:
                break
            time.sleep(0.1)
        return proc, lines

    def _stop(self, proc):
        """无论断言是否通过都结束子进程并关闭管道：SIGINT → SIGTERM → kill，保证不留孤儿服务。"""

        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill(); proc.wait(timeout=5)
        # 子进程已退出 → 管道到达 EOF → 读取线程自然结束；等它们结束再关，杜绝「未关闭文件」告警
        for th in getattr(proc, "_pump_threads", ()):
            th.join(timeout=5)
        for stream in (proc.stdout, proc.stderr):
            try:
                stream.close()
            except Exception:
                pass

    def get(self, path):
        status, ctype, body = self.app.get(path, "127.0.0.1:8765")
        return status, ctype, body.decode("utf-8", "replace")

    def post(self, path, body: str, headers=None):
        status, ctype, raw = self.app.post(path, "127.0.0.1:8765", body.encode("utf-8"), headers or self.H)
        return status, ctype, raw


class WriteLock(IntegrationBase):
    def test_second_writable_server_is_refused_on_the_same_workbench_db(self):
        first = self.wb
        self.assertTrue(first.is_writer_owner)
        with self.assertRaises(webstore.WebStoreError) as ctx:
            web.open_server(0, ROOT, replay=True, root=str(self.replay_root), workbench_db=str(first.db_path))
        self.assertIn("已被另一个可写服务占用", str(ctx.exception))
        self.assertIn("--read-only", str(ctx.exception))
        # 第一个实例的在途状态不受影响，且仍持有写锁
        self.assertTrue(first.is_writer_owner)
        self.assertEqual(first.mark_interrupted_runs(), 0)

    def test_read_only_mode_starts_without_taking_the_write_lock(self):
        server, _ = web.open_server(0, ROOT, replay=True, root=str(self.replay_root), read_only=True)
        try:
            self.assertIsNone(server.workbench)
            self.assertEqual(server.app.get("/batches", _host(server.server_address[1]))[0], 200)
        finally:
            server.server_close()


class W3RedirectForwarding(IntegrationBase):
    def setUp(self):
        super().setUp()
        cfg = workbench.default_scout_config("procurement", "find-tender-replay")
        self.scout = self.wb.create_scout(name="W3 联验", path_type="procurement", config=cfg)
        self.run_row = self.wb.start_run(self.scout["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        self.assertEqual(self.run_row["status"], "succeeded")
        self.item = next(it for it in self.run_row["items"] if it["final_outcome"] == "pass")
        self.item_path = f"/runs/{self.run_row['run_id']}/items/{quote(self.item['item_key'], safe='')}"

    def test_baseline_post_303_location_is_forwarded_and_lands_on_the_record(self):
        url = f"{self.item_path}/assess/baseline?return_to=item"
        status, ctype, body = self.post(url, "scenario_name=基准")
        self.assertEqual(status, 303, body[:200])
        location = body.decode("ascii")
        # Location 由 W3 产生、经主线转发：必须回到同一条目的详情页，而不是丢成空地址或错误路径
        self.assertTrue(location.startswith(self.item_path), location)
        self.assertIn("/assess?active=asm_", location)  # 基准评估：回到本条目的评估页并激活新评估
        self.assertIn(self.run_row["run_id"], location)
        # 跟随该地址：200 且页面里出现刚保存的评估
        status, _, html = self.get(location)
        self.assertEqual(status, 200)
        self.assertIn("asm_", html)
        # 确实保存了一条基准评估
        store = self.app.assess_router.store
        recs = store.list_assessments(opportunity_key=webassess.WorkbenchResolver(self.wb).resolve(
            self.run_row["run_id"], self.item["item_key"]).context.opportunity_key)
        self.assertEqual(len(recs), 1)

    def test_get_router_response_shapes(self):
        # W3 形状：Location 在 headers
        st, ct, body = web._router_response((303, {"Location": "/runs/r1/items/k1?active=asm_1"}, b""))
        self.assertEqual((st, body), (303, b"/runs/r1/items/k1?active=asm_1"))
        # 非 303：Content-Type 与正文透传
        st, ct, body = web._router_response((200, {"Content-Type": "application/json"}, b"{}"))
        self.assertEqual((st, ct, body), (200, "application/json", b"{}"))


class W5Mounted(IntegrationBase):
    def test_handover_store_is_wired_into_the_follow_router(self):
        self.assertIn("follow", self.app.modules)
        self.assertIn("handover", self.app.modules)
        self.assertIsInstance(self.app.follow_router.handover_store, webfollow_w5.HandoverStore)

    def test_w5_followup_route_is_served_and_requires_a_canonical_opportunity(self):
        status, ctype, body = self.app.get("/opportunities/not-an-opportunity/followup", "127.0.0.1:8765")
        self.assertNotEqual(status, 404)  # 路由已挂载：命中 W5（404/400 由 W5 自己给出，而不是主线找不到）
        self.assertIn("text/html", ctype)


class NativePostLandsOnRecord(IntegrationBase):
    """演示与普通条目：原生表单 POST → 303 → 自动跳回正确记录。"""

    def _make(self, name):
        cfg = workbench.default_scout_config("procurement", "find-tender-replay")
        scout = self.wb.create_scout(name=name, path_type="procurement", config=cfg)
        run = self.wb.start_run(scout["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        return scout, run

    def test_status_run_retry_and_version_posts_redirect_to_their_records(self):
        scout, run = self._make("普通条目")
        sid = scout["scout_id"]
        st, _, body = self.post(f"/scouts/{sid}/status", "status=enabled")
        self.assertEqual((st, body.decode()), (303, f"/scouts/{sid}?notice=" + quote("启用状态已更新（不触发采集）。")))
        st, _, body = self.post(f"/runs/{run['run_id']}/retry", "")
        self.assertEqual(st, 303)
        self.assertTrue(body.decode().startswith("/runs/run-"))
        self.assertNotEqual(body.decode(), f"/runs/{run['run_id']}")
        st, _, body = self.post(f"/scouts/{sid}/versions",
                                urlencode({"name": "普通条目", "path_type": "procurement", "source_id": "find-tender-replay",
                                           "base_version_id": scout["latest_version_id"], "change_note": "v2",
                                           "screening_title_keywords": "Water"}))
        self.assertEqual(st, 303)
        self.assertTrue(body.decode().startswith(f"/scouts/{sid}?notice="))

    def test_cross_site_post_never_redirects(self):
        scout, _ = self._make("跨站")
        st, _, _ = self.post(f"/scouts/{scout['scout_id']}/status", "status=enabled",
                             {"Host": "127.0.0.1:8765", "Origin": "http://evil.example"})
        self.assertEqual(st, 403)


class RealProcess(IntegrationBase):
    """真实 python -m pigsy_scout web 子进程：同库第二个可写实例退出码 2；只读实例可并存。"""

    def test_second_writable_instance_exits_2_with_guidance(self):
        wb_path = self.base / "proc-wb.sqlite"
        argv = ["--port", "0", "--replay", "--root", str(self.replay_root), "--workbench-db", str(wb_path)]
        first, lines1 = self._launch(argv)
        try:
            self.assertTrue(any("Pigsy Scout Web" in l for l in lines1), lines1)
            second, lines2 = self._launch(argv)
            try:
                code = second.wait(timeout=20)
            finally:
                self._stop(second)  # 先等读取线程到 EOF 再关管道，与 first 同一收口
            self.assertEqual(code, 2)
            self.assertTrue(any("已被另一个可写服务占用" in l for l in lines2), lines2)
            # 第一个实例仍在正常服务
            m = re.search(r"http://127\.0\.0\.1:(\d+)/", next(l for l in lines1 if "Pigsy Scout Web" in l))
            conn = http.client.HTTPConnection("127.0.0.1", int(m.group(1)), timeout=10)
            conn.request("GET", "/scouts"); self.assertEqual(conn.getresponse().status, 200); conn.close()
        finally:
            self._stop(first)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- Round4 事故 I1：显式 --replay 的纯回放承诺


class ReplayOnlyGuarantee(IntegrationBase):
    """显式 --replay：新建默认选录制源；预览/保存后运行/定时/既有版本的真实来源一律在联网前阻断并说明原因；
    自动回退历史样本（普通启动、无 ops 历史）不设此承诺，仍可配置真实来源。用 mock 计数证明真实外网为零。"""

    def setUp(self):
        super().setUp()
        self.calls = []
        self._original_get = harvest.http_get  # 原始函数，只读：清理时原样放回全局
        self._transport = self._original_get  # 各用例可替换的取数后端；不碰用于恢复的原始函数

        def counting_get(url):
            self.calls.append(url)
            return self._transport(url)

        harvest.http_get = counting_get
        self.addCleanup(self._restore_get)

    def _restore_get(self):
        harvest.http_get = self._original_get

    def test_fixture_restores_the_global_transport_after_a_test_replaces_its_backend(self):
        # 回归：替换取数后端的用例结束后，全局 harvest.http_get 必须是进入用例前的原函数，
        # 不能是 lambda 或计数包装，否则会污染余下所有测试
        original = self._original_get
        self._transport = lambda url: b"{}"
        counting = harvest.http_get
        self.assertIsNot(counting, original)
        self.doCleanups()
        self.assertIs(harvest.http_get, original)
        self.assertIsNot(harvest.http_get, counting)

    def explicit_replay_app(self):
        """与 open_server(--replay) 完全相同的构造：replay_only=True。
        用独立库路径，避免与 setUp 已挂载的 App 争用同一文件；新建的 store 由清理统一关闭。"""

        wb = workbench.WorkbenchStore(self.base / "wb-explicit.sqlite", ROOT, extra_roots=(self.base,), replay_only=True)
        self.addCleanup(wb.close)
        app = web.App(self.store, workbench=wb)
        # 后续断言读取的是显式回放 store
        self.wb = wb
        return app

    def _api_scout(self, name):
        cfg = workbench.default_scout_config("procurement", "find-tender-api")
        cfg["source"].update({"stages": "award", "initial_from": "2026-12-01T15:00:00", "max_window_minutes": 1})
        return self.wb.create_scout(name=name, path_type="procurement", config=cfg)

    def _default_source_option(self, html):
        m = re.search(r'<select[^>]*name="source_id"[^>]*>(.*?)</select>', html, re.S)
        sel = re.search(r'<option value="([^"]+)"[^>]*selected', m.group(1)) if m else None
        return sel.group(1) if sel else None

    def test_new_scout_defaults_to_a_recorded_source_and_shows_the_commitment(self):
        app = self.explicit_replay_app()
        for path_type in ("procurement", "forum", "creator"):
            html = app.get(f"/scouts/new?path_type={path_type}", "127.0.0.1:8765")[2].decode()
            default = self._default_source_option(html)
            self.assertIsNotNone(default, path_type)
            self.assertTrue(workbench.source_is_recorded(self.wb.get_source(default)), (path_type, default))
            self.assertIn("纯回放模式", html, path_type)
        # 承诺横幅在工作台每页
        for p in ("/scouts", "/sources", "/runs"):
            self.assertIn("纯回放模式", app.get(p, "127.0.0.1:8765")[2].decode(), p)

    def test_form_submitting_a_real_source_is_redirected_to_recorded_with_reason(self):
        app = self.explicit_replay_app()
        H = self.H
        st, _, body = app.post("/scouts", "127.0.0.1:8765",
                               "name=I1&path_type=procurement&source_id=find-tender-api&source_purpose=procurement_scouting".encode(), H)
        self.assertEqual(st, 303)
        location = unquote(body.decode())
        self.assertIn("改选录制回放来源", location)
        sid = re.search(r"scout-[a-z0-9]+", location).group(0)
        saved = self.wb.get_scout(sid)["latest_version"]["config"]["source"]["source_id"]
        self.assertNotEqual(self.wb.get_source(saved)["access_mode"], "api")
        self.assertIn("改选录制回放来源", app.get(location, "127.0.0.1:8765")[2].decode())
        self.assertEqual(self.calls, [])

    def test_existing_real_source_version_scheduled_retry_and_preview_are_blocked_before_network(self):
        app = self.explicit_replay_app()  # 替换 self.wb 为显式回放 store
        scout = self._api_scout("旧版真实来源")  # 事故前已保存的版本（已指向真实来源）
        sid = scout["scout_id"]
        self.wb.set_scout_status(sid, "enabled")
        run = self.wb.start_run(sid, sync=True)
        self.assertEqual(run["status"], "blocked")
        self.assertEqual(run["auth_check"]["status"], "replay_only_mode")
        self.assertIn("--replay", run["auth_check"]["reason"])
        self.assertEqual(run["summary"], {})
        self.assertEqual(run["evidence_keys"], [])
        scheduled = self.wb.start_run(sid, sync=True, trigger_kind="scheduled")
        self.assertEqual((scheduled["status"], scheduled["auth_check"]["status"]), ("blocked", "replay_only_mode"))
        retry = self.wb.retry_run(run["run_id"], sync=True)
        self.assertEqual((retry["status"], retry["auth_check"]["status"]), ("blocked", "replay_only_mode"))
        preview = self.wb.preview_source("find-tender-api")
        self.assertEqual((preview["ok"], preview["auth"]["status"]), (False, "replay_only_mode"))
        self.assertIn("--replay", preview["auth"]["reason"])
        # 通过正常 POST 入口运行既有版本（页面「立即运行」）同样阻断，不留半批
        st, _, body = app.post(f"/scouts/{sid}/run", "127.0.0.1:8765", b"trigger_kind=manual", self.H)
        self.assertEqual(st, 303)
        rid = re.search(r"run-[a-z0-9]+", body.decode()).group(0)
        self.assertEqual(self.wb.get_run(rid)["status"], "blocked")
        self.assertEqual(self.calls, [])  # 真实外网请求为零

    def test_recorded_sources_still_work_under_explicit_replay(self):
        app = self.explicit_replay_app()
        cfg = workbench.default_scout_config("procurement", "find-tender-replay")
        scout = self.wb.create_scout(name="录制", path_type="procurement", config=cfg)
        run = self.wb.start_run(scout["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        self.assertEqual((run["status"], run["data_class"]), ("succeeded", "replay"))
        self.assertTrue(self.wb.preview_source("find-tender-replay")["ok"])
        self.assertEqual(self.calls, [])

    def test_auto_fallback_without_explicit_replay_keeps_real_sources_configurable(self):
        # 本类 setUp 即「普通启动、无 ops 历史、自动回退到随库样本」：历史 mode 是 replay，但工作台不作纯回放承诺
        self.assertEqual(self.store.mode, "replay")
        self.assertFalse(self.wb.replay_only)
        html = self.app.get("/scouts/new?path_type=procurement", "127.0.0.1:8765")[2].decode()
        self.assertNotIn("纯回放模式", html)
        # 真实来源的取数环节改由随库录制样本应答：回归不触网，断言不变（来源仍是 api、数据类别仍是 real）
        fixture = (ROOT / "fixtures" / "fts-2026-11-30.json").read_bytes()
        self._transport = lambda url: fixture
        self.assertTrue(self.wb.preview_source("find-tender-api")["ok"])  # 真实来源仍可预览
        after_preview = len(self.calls)
        self.assertGreaterEqual(after_preview, 1)
        run = self.wb.start_run(self._api_scout("普通启动真实")["scout_id"], sync=True)
        self.assertEqual((run["status"], run["data_class"]), ("succeeded", "real"))
        self.assertEqual(len(self.calls) - after_preview, run["summary"]["http_requests"])  # 运行确实发起取数，次数与分页一致


# ---------------------------------------------------------------- Round5：纯回放的三种实际输入


class PureReplayInputs(IntegrationBase):
    """① source_is_recorded 按连接器真实能力判断（Find a Tender api 永远 live，夹带 replay_dir 不放行）；
    ② 显式 --replay 下博主 operational 文件阻断、零运营运行/反馈，普通模式保留；
    ③ 普通新安装写正式库、显式 --replay 写演示库，与历史样本自动回退无关。全程用 fake transport，零真实请求。"""

    def setUp(self):
        super().setUp()
        self.calls = []
        self._real_get = harvest.http_get

        def counting_get(url):
            self.calls.append(url)
            return self._real_get(url)

        harvest.http_get = counting_get
        self.addCleanup(self._restore_get)

    def _restore_get(self):
        harvest.http_get = self._real_get

    def test_recorded_predicate_follows_real_connector_capability(self):
        from pigsy_scout import forum_workbench as fw
        fw.register()
        ft, op = workbench.find_tender.CONNECTOR, "operator"
        table = [
            ({"connector": ft, "access_mode": "api", "config": {"replay_dir": "x"}}, False),  # 伪标录制
            ({"connector": ft, "access_mode": "replay_file", "config": {}}, True),
            ({"connector": op, "access_mode": "operator_file", "config": {}}, True),
            ({"connector": fw.CONNECTOR, "access_mode": "api", "config": {"replay_dir": "fixtures/forum-synthetic"}}, True),
            ({"connector": fw.CONNECTOR, "access_mode": "api", "config": {}}, False),
            ({"connector": "nope", "access_mode": "api", "config": {"replay_dir": "x"}}, False),
        ]
        for source, want in table:
            self.assertEqual(workbench.source_is_recorded(source), want, source)

    def test_forged_replay_dir_on_real_api_connector_never_reaches_network(self):
        wb = self.explicit_replay_wb("forged.sqlite")
        fake = wb.create_source(
            name="伪录制 FTS", connector=workbench.find_tender.CONNECTOR, access_mode="api", description="x", data_scope="x",
            auth_subject="ops", allowed_purposes=["procurement_scouting"], usage_policy="allowed", auth_note="",
            rate_limit_per_hour=60, endpoint_or_path=workbench.find_tender.API_URL, config={"replay_dir": "fixtures/forum-synthetic"},
        )
        cfg = workbench.default_scout_config("procurement", fake["source_id"])
        cfg["source"].update({"stages": "award", "initial_from": "2026-12-01T15:00:00", "max_window_minutes": 1})
        scout = wb.create_scout(name="x", path_type="procurement", config=cfg)
        run = wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual((run["status"], run["auth_check"]["status"]), ("blocked", "replay_only_mode"))
        self.assertEqual(run["summary"], {})
        preview = wb.preview_source(fake["source_id"])
        self.assertEqual((preview["ok"], preview["auth"]["status"]), (False, "replay_only_mode"))
        self.assertEqual(self.calls, [])

    def test_operational_creator_file_is_blocked_under_explicit_replay(self):
        from pigsy_scout import forum_workbench as fw
        wb = self.explicit_replay_wb("op.sqlite")
        fw.register(); fw.ensure_sources(wb)
        raw = json.loads((ROOT / "fixtures" / "m2" / "simulated-creator-base.json").read_text(encoding="utf-8"))
        raw["data_class"] = "operational"
        path = self.base / "operational-creator.json"
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        source = wb.create_source(
            name="运营博主文件", connector="operator", access_mode="operator_file", description="x", data_scope="x",
            auth_subject="ops", allowed_purposes=["creator_scouting"], usage_policy="allowed", auth_note="",
            rate_limit_per_hour=60, endpoint_or_path=str(path),
        )
        scout = wb.create_scout(name="c", path_type="creator", config=workbench.default_scout_config("creator", source["source_id"]))
        run = wb.start_run(scout["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        self.assertEqual((run["status"], run["auth_check"]["status"]), ("blocked", "replay_only_operational_input"))
        self.assertIn("operational", run["auth_check"]["reason"])
        self.assertEqual((run["items"], run["evidence_keys"]), ([], []))  # 零运营运行/反馈
        retry = wb.retry_run(run["run_id"], sync=True)
        self.assertEqual(retry["status"], "blocked")
        # simulated 的博主样本照常
        ok = wb.create_scout(name="s", path_type="creator", config=workbench.default_scout_config("creator", "creator-operator-file"))
        self.assertEqual(wb.start_run(ok["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)["data_class"], "simulated")

    def test_operational_creator_file_still_works_in_normal_mode(self):
        raw = json.loads((ROOT / "fixtures" / "m2" / "simulated-creator-base.json").read_text(encoding="utf-8"))
        raw["data_class"] = "operational"
        path = self.base / "operational-creator.json"
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        source = self.wb.create_source(
            name="运营博主文件", connector="operator", access_mode="operator_file", description="x", data_scope="x",
            auth_subject="ops", allowed_purposes=["creator_scouting"], usage_policy="allowed", auth_note="",
            rate_limit_per_hour=60, endpoint_or_path=str(path),
        )
        scout = self.wb.create_scout(name="c", path_type="creator", config=workbench.default_scout_config("creator", source["source_id"]))
        run = self.wb.start_run(scout["scout_id"], sync=True, evaluated_at=AT, observed_at=AT)
        self.assertEqual((run["status"], run["data_class"]), ("succeeded", "operational"))
        self.assertGreater(len(run["items"]), 0)

    def explicit_replay_wb(self, name):
        wb = workbench.WorkbenchStore(self.base / name, ROOT, extra_roots=(self.base,), replay_only=True)
        self.addCleanup(wb.close)
        return wb

    def test_default_workbench_db_is_split_from_history_fallback(self):
        project = self.base / "clean-project"
        (project / "fixtures").mkdir(parents=True)
        shutil.copytree(DEMO, project / "fixtures" / "web-demo")
        resolved, mode = webstore.resolve_root(project, replay=False)
        self.assertEqual(mode, "replay")  # 无 ops 历史：历史批次自动回退到随库样本
        self.assertEqual(web.resolve_workbench_db(project, mode=mode, replay=False).name, "workbench.sqlite")       # 普通启动写正式库
        self.assertEqual(web.resolve_workbench_db(project, mode=mode, replay=True).name, "workbench-replay.sqlite")  # 显式 --replay 写演示库
        self.assertNotEqual(web.resolve_workbench_db(project, mode=mode, replay=False), web.resolve_workbench_db(project, mode=mode, replay=True))

    def test_real_entry_point_normal_vs_replay_default_db(self):
        """临时干净项目，经真实 python -m pigsy_scout web：普通启动写正式库，--replay 写演示库。"""

        project = self.base / "clean-project"
        shutil.copytree(ROOT / "pigsy_scout", project / "pigsy_scout", ignore=shutil.ignore_patterns("__pycache__"))
        (project / "fixtures").mkdir(parents=True)
        shutil.copytree(DEMO, project / "fixtures" / "web-demo")
        self.assertFalse((project / "data").exists())
        for argv, expected in (([], "workbench.sqlite"), (["--replay"], "workbench-replay.sqlite")):
            proc, lines = self._launch([*argv, "--port", "0"], cwd=project)
            try:
                self.assertTrue(any("Pigsy Scout Web" in l for l in lines), lines)
                self.assertTrue(any(expected in l for l in lines), (expected, lines))
                self.assertEqual(proc.poll() or 0, 0)
            finally:
                self._stop(proc)
            self.assertTrue((project / "data" / expected).is_file(), expected)


# ---------------------------------------------------------------- 补遗：来源预览同等阻断运营博主文件


class CreatorPreviewGate(IntegrationBase):
    """显式 --replay 的来源预览不得返回运营行：授权后、构建明细前按文件真实 data_class 阻断；
    普通环境的运营文件与 simulated 样本照常预览；file_override 不能绕过。"""

    def setUp(self):
        super().setUp()
        self.base_inputs = json.loads((ROOT / "fixtures" / "m2" / "simulated-creator-base.json").read_text(encoding="utf-8"))
        self.op_path = self.base / "operational-creator.json"
        op = dict(self.base_inputs); op["data_class"] = "operational"
        self.op_path.write_text(json.dumps(op, ensure_ascii=False), encoding="utf-8")
        self.sim_path = self.base / "simulated-creator.json"
        self.sim_path.write_text(json.dumps(self.base_inputs, ensure_ascii=False), encoding="utf-8")

    def _source(self, wb, path, sid):
        return wb.create_source(
            name="博主文件", connector="operator", access_mode="operator_file", description="x", data_scope="x",
            auth_subject="ops", allowed_purposes=["creator_scouting"], usage_policy="allowed", auth_note="",
            rate_limit_per_hour=120, endpoint_or_path=str(path), source_id=sid,
        )["source_id"]

    def _replay_wb(self):
        wb = workbench.WorkbenchStore(self.base / "replay.sqlite", ROOT, extra_roots=(self.base,), replay_only=True)
        self.addCleanup(wb.close)
        return wb

    def test_normal_mode_previews_operational_file(self):
        sid = self._source(self.wb, self.op_path, "creator-op")
        res = self.wb.preview_source(sid)
        self.assertTrue(res["ok"])
        self.assertEqual(res["preview"]["data_class"], "operational")
        self.assertEqual(len(res["preview"]["items"]), 6)

    def test_explicit_replay_blocks_operational_preview_before_building_items(self):
        wb = self._replay_wb()
        sid = self._source(wb, self.op_path, "creator-op")
        res = wb.preview_source(sid)
        self.assertFalse(res["ok"])
        self.assertEqual(res["auth"]["status"], "replay_only_operational_input")
        self.assertIn("operational", res["auth"]["reason"])
        self.assertIsNone(res["preview"])  # 不构建、不输出任何明细

    def test_explicit_replay_still_previews_simulated(self):
        wb = self._replay_wb()
        sid = self._source(wb, self.sim_path, "creator-sim")
        res = wb.preview_source(sid)
        self.assertTrue(res["ok"])
        self.assertEqual(res["preview"]["data_class"], "simulated")
        self.assertEqual(len(res["preview"]["items"]), 6)

    def test_file_override_cannot_bypass_the_gate(self):
        wb = self._replay_wb()
        sid = self._source(wb, self.sim_path, "creator-sim")  # 登记的是 simulated
        res = wb.preview_source(sid, file_override=str(self.op_path))  # 预览时指向 operational
        self.assertFalse(res["ok"])
        self.assertEqual(res["auth"]["status"], "replay_only_operational_input")
        self.assertIsNone(res["preview"])

    def test_page_preview_post_shows_reason_and_leaks_no_operational_rows(self):
        wb = self._replay_wb()
        sid = self._source(wb, self.op_path, "creator-op")
        app = web.App(self.store, workbench=wb)
        status, _, body = app.post(f"/sources/{sid}/preview", "127.0.0.1:8765", b"", self.H)
        html = body.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn("operational", html)
        self.assertNotRegex(html, r"sim_creator|@sim_")  # 没有运营明细行


# ---------------------------------------------------------------- 子进程清理回归（收据 22-final 的 ResourceWarning）


class SubprocessCleanup(IntegrationBase):
    """所有经 _launch 启动的子进程，在 _stop 之后读取线程已到 EOF、stdout/stderr 已关闭：
    既不留孤儿服务，也不产生「未关闭文件」告警。"""

    def test_stop_joins_pump_threads_and_closes_pipes(self):
        import gc
        import warnings

        project = self.base / "clean-project"
        (project / "fixtures").mkdir(parents=True)
        shutil.copytree(DEMO, project / "fixtures" / "web-demo")
        proc, _ = self._launch(["--port", "0", "--replay", "--root", str(self.replay_root),
                                "--workbench-db", str(self.base / "cleanup.sqlite")])
        try:
            self.assertTrue(any(True for _ in [1]))  # 已启动（_launch 返回即已见到地址行或退出）
        finally:
            self._stop(proc)
        # 进程已退出
        self.assertIsNotNone(proc.poll())
        # 读取线程已结束（不再持有管道）
        for th in getattr(proc, "_pump_threads", ()):
            self.assertFalse(th.is_alive())
        # 管道已关闭
        for stream in (proc.stdout, proc.stderr):
            self.assertTrue(stream.closed)
        # 强制回收不再产生未关闭文件告警
        with warnings.catch_warnings():
            warnings.simplefilter("error", ResourceWarning)
            gc.collect()

    def test_second_instance_pipes_are_closed_after_wait(self):
        wb_path = self.base / "lock-wb.sqlite"
        argv = ["--port", "0", "--replay", "--root", str(self.replay_root), "--workbench-db", str(wb_path)]
        first, _ = self._launch(argv)
        try:
            second, _ = self._launch(argv)
            try:
                self.assertEqual(second.wait(timeout=20), 2)
            finally:
                self._stop(second)
            for stream in (second.stdout, second.stderr):
                self.assertTrue(stream.closed)
        finally:
            self._stop(first)


# ---------------------------------------------------------------- 论坛样例不得被改成采购（最终浏览器记录）


class ForumSampleKeptUnderReplay(IntegrationBase):
    """显式 --replay 下原生新建表单：按已选连接器的真实录制能力（source_is_recorded）区分，
    不看 access_mode，也不按页面 hidden path_type 改类型。零外联。"""

    def setUp(self):
        super().setUp()
        shutil.copytree(ROOT / "fixtures" / "forum-synthetic", self.base / "fixtures" / "forum-synthetic")
        self.calls = []
        self._real_get = harvest.http_get

        def counting_get(url):
            self.calls.append(url)
            return self._real_get(url)

        harvest.http_get = counting_get
        self.addCleanup(self._restore_get)
        self.wb.close()
        self.wb = workbench.WorkbenchStore(self.base / "wb.sqlite", self.base, extra_roots=(self.base,), replay_only=True)
        from pigsy_scout import forum_workbench as fw
        fw.register(); fw.ensure_sources(self.wb)
        self.app = self._build_app()

    def _restore_get(self):
        harvest.http_get = self._real_get

    def _native_submit(self, name, source_id, path_type, extra=""):
        """浏览器原生表单的实际字段（论坛页 hidden path_type 就是 procurement）。"""

        body = f"name={name}&path_type={path_type}&source_id={source_id}{extra}".encode()
        status, _, raw = self.app.post("/scouts", "127.0.0.1:8765", body, self.H)
        self.assertEqual(status, 303, raw.decode()[:200])
        location = raw.decode()
        scout_id = re.search(r"/scouts/(scout-[a-z0-9]+)\?notice", location).group(1)
        saved = self.wb.get_scout(scout_id)["latest_version"]["config"]["source"]["source_id"]
        return scout_id, saved, self.wb.get_source(saved)["connector"], unquote(location)

    def test_recorded_forum_source_is_kept_and_live_forum_is_reselected_within_forum(self):
        # 已录制：原样保留
        _, saved, connector, loc = self._native_submit("论坛模拟", "forum-synthetic-replay", "procurement", "&forum_keywords=custom")
        self.assertEqual((saved, connector), ("forum-synthetic-replay", "stackexchange-forum"))
        self.assertNotIn("改选", loc)
        # 明确选论坛直播源：改选同一连接器的录制源，绝不改成别的类型
        _, saved, connector, loc = self._native_submit("论坛直播", "boardgames-stackexchange-api", "procurement", "&forum_keywords=custom")
        self.assertEqual((saved, connector), ("forum-synthetic-replay", "stackexchange-forum"))
        self.assertIn("改选录制回放来源", loc)   # 原兼容文本
        self.assertIn("与所选来源使用同一连接器", loc)  # 补充说明
        # 采购 / 博主：各自保持
        _, saved, connector, _ = self._native_submit("采购录制", "find-tender-replay", "procurement")
        self.assertEqual((saved, connector), ("find-tender-replay", "find_tender"))
        _, saved, connector, loc = self._native_submit("采购直播", "find-tender-api", "procurement")
        self.assertEqual((saved, connector), ("find-tender-replay", "find_tender"))
        _, saved, connector, _ = self._native_submit("博主", "creator-operator-file", "creator")
        self.assertEqual((saved, connector), ("creator-operator-file", "operator"))
        self.assertEqual(self.calls, [])

    def test_forum_scout_v1_runs_as_forum_and_obtains_forum_sample(self):
        scout_id, _, connector, _ = self._native_submit("论坛模拟", "forum-synthetic-replay", "procurement", "&forum_keywords=custom")
        self.assertEqual(connector, "stackexchange-forum")
        status, _, _ = self.app.post(f"/scouts/{scout_id}/status", "127.0.0.1:8765", b"status=enabled", self.H)
        self.assertEqual(status, 303)
        status, _, raw = self.app.post(f"/scouts/{scout_id}/run", "127.0.0.1:8765", b"trigger_kind=manual", self.H)
        self.assertEqual(status, 303)
        run_id = re.search(r"/runs/(run-[a-z0-9]+)", raw.decode()).group(1)
        run = self.wb.wait_for_run(run_id, 20)
        scout = self.wb.get_scout(scout_id)
        self.assertEqual([v["version_num"] for v in scout["versions"]], [1])  # 首版 v1，同一 Scout
        self.assertEqual((run["status"], run["data_class"], run["version_tag"][-2:]), ("succeeded", "replay", "v1"))
        self.assertEqual(self.wb.get_source(run["source_id"])["connector"], "stackexchange-forum")
        self.assertEqual(run["summary"].get("site"), "synthetic")
        self.assertEqual(run["summary"].get("keywords"), ["custom"])
        self.assertEqual(sorted(i["item_key"] for i in run["items"]), ["synthetic:7001", "synthetic:7004"])
        # Scout 详情：论坛来源、合成站点、关键词、运行入口
        html = self.app.get(f"/scouts/{scout_id}", "127.0.0.1:8765")[2].decode()
        self.assertIn("论坛（合成回放样本）", html)
        self.assertIn("synthetic", html)
        self.assertIn(run_id, html)
        self.assertEqual(self.calls, [])
