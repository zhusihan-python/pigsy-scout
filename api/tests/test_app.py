"""真实 HTTP 核对：契约形状、错误形状、排序分页、汇总一致、静态隔离与旧入口并存。"""

from __future__ import annotations

import argparse
import contextlib
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
import unittest.mock
from pathlib import Path

from api.app import create_app
from api.tests.support import Server
from api.tests.support import running

ERROR_KEYS = {"code", "message", "request_id"}
ITEM_KEYS = {"id", "title", "path_type", "status", "created_at", "summary"}


def is_json(headers: dict) -> bool:
    return headers.get("content-type", "").startswith("application/json")


class AppTestCase(unittest.TestCase):
    """子类按需准备 dist 目录。"""

    DIST = None
    LEGACY_URL = "http://127.0.0.1:8800"

    @classmethod
    def setUpClass(cls):
        cls.server = Server(dist=cls.DIST, legacy_url=cls.LEGACY_URL).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    @classmethod
    def get(cls, path):
        status, headers, body = cls.server.raw(path)
        return status, headers, json.loads(body) if is_json(headers) else body


class NoDistCase(AppTestCase):
    DIST = Path(tempfile.gettempdir()) / "pigsy-ui2-api-dist-does-not-exist"


class BuiltDistCase(AppTestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name)
        dist = root / "dist"
        (dist / "assets").mkdir(parents=True)
        (dist / "index.html").write_text("<!doctype html><title>UI2</title>", encoding="utf-8")
        (dist / "assets" / "app.js").write_text("console.log('ui2')", encoding="utf-8")
        (dist / "assets" / "app.css").write_text("body{color:#14532d}", encoding="utf-8")
        (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
        (root / "secret.txt").write_text("outside dist", encoding="utf-8")
        os.symlink(root / "secret.txt", dist / "assets" / "leak.txt")
        cls.DIST = dist
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._tmp.cleanup()


class HealthTest(NoDistCase):
    def test_health_shape_and_configured_legacy_url(self):
        status, headers, body = self.get("/api/v1/health")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"status": "ok", "version": "v1", "legacy_url": "http://127.0.0.1:8800"})
        self.assertEqual(headers["cache-control"], "no-store")

    def test_legacy_url_override_is_returned(self):
        with running(self.DIST, legacy_url="http://127.0.0.1:8943") as other:
            status, _, body = other.raw("/api/v1/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["legacy_url"], "http://127.0.0.1:8943")


class OverviewTest(NoDistCase):
    def test_overview_shape_and_meta(self):
        status, _, body = self.get("/api/v1/overview?mode=demo")
        self.assertEqual(status, 200)
        self.assertEqual(body["meta"], {"mode": "demo", "as_of": "2026-12-07T02:00:00Z"})
        data = body["data"]
        self.assertEqual(sorted(data), ["active_count", "active_scouts", "funnel", "new_today", "pending_count",
                                        "sources", "tasks", "total_scouts"])
        self.assertEqual(sorted(data["funnel"]), ["entered", "passed", "pending", "rejected", "verified"])
        for source in data["sources"]:
            self.assertEqual(sorted(source), ["name", "status"])
            self.assertIn("合成", source["name"])
        self.assertTrue(data["tasks"])
        for task in data["tasks"]:
            self.assertEqual(sorted(task), ["due_date", "id", "status", "title"])


class OpportunitiesTest(NoDistCase):
    def get_ids(self, query=""):
        status, _, body = self.get(f"/api/v1/opportunities?mode=demo{query}")
        self.assertEqual(status, 200)
        return body, [item["id"] for item in body["data"]["items"]]

    def test_default_page(self):
        body, ids = self.get_ids()
        self.assertEqual(body["meta"], {"mode": "demo", "as_of": "2026-12-07T02:00:00Z"})
        self.assertEqual((body["data"]["total"], body["data"]["page"], body["data"]["page_size"]), (30, 1, 20))
        self.assertEqual(len(ids), 20)
        self.assertEqual(ids[:2], ["demo-opp-001", "demo-opp-002"])
        for item in body["data"]["items"]:
            self.assertEqual(set(item), ITEM_KEYS)
            self.assertRegex(item["created_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_paging_over_http(self):
        _, first = self.get_ids("&page=2&page_size=5")
        _, last_page = self.get_ids("&page=6&page_size=5")
        self.assertEqual(first, [f"demo-opp-{n:03d}" for n in range(6, 11)])
        self.assertEqual(last_page, [f"demo-opp-{n:03d}" for n in range(26, 31)])
        _, beyond = self.get_ids("&page=7&page_size=5")
        self.assertEqual(beyond, [])
        body, out = self.get_ids("&page=99&page_size=5")
        self.assertEqual((out, body["data"]["total"], body["data"]["page"], body["data"]["page_size"]), ([], 30, 99, 5))
        body, edge = self.get_ids("&page=1&page_size=100")
        self.assertEqual((len(edge), body["data"]["page_size"]), (30, 100))

    def test_sort_and_stable_secondary_order(self):
        _, asc = self.get_ids("&sort=title&order=asc&page_size=100")
        _, desc = self.get_ids("&sort=title&order=desc&page_size=100")
        # 标题整体倒序；同名两条（019、020）在两个方向都按 id 升序，所以不逐项等于 asc 的倒置。
        self.assertEqual(len(desc), len(asc))
        self.assertLess(desc.index("demo-opp-020"), desc.index("demo-opp-017"))
        for ids in (asc, desc):
            self.assertLess(ids.index("demo-opp-019"), ids.index("demo-opp-020"))
        _, created_asc = self.get_ids("&order=asc&page_size=100")
        self.assertEqual(created_asc[0], "demo-opp-030")
        self.assertEqual(created_asc[-2:], ["demo-opp-002", "demo-opp-001"])
        self.assertLess(created_asc.index("demo-opp-019"), created_asc.index("demo-opp-020"))

    def test_filters_over_http(self):
        body, ids = self.get_ids("&q=usb-c")
        self.assertEqual(ids, ["demo-opp-001"])
        body, ids = self.get_ids("&path_type=creator&status=pending&active_only=true&today_only=true&page_size=100")
        self.assertEqual(body["data"]["total"], len(ids))
        self.assertEqual(ids, ["demo-opp-004", "demo-opp-006"])
        body, ids = self.get_ids("&path_type=procurement&status=rejected&page_size=100")
        self.assertEqual((body["data"]["total"], ids), (3, ["demo-opp-005", "demo-opp-010", "demo-opp-025"]))
        body, _ = self.get_ids("&active_only=true&page_size=100")
        self.assertEqual(body["data"]["total"], 25)
        body, _ = self.get_ids("&today_only=true&page_size=100")
        self.assertEqual(body["data"]["total"], 6)
        body, _ = self.get_ids("&page_size=100")
        all_rows = {item["id"]: item for item in body["data"]["items"]}
        self.assertEqual({all_rows[row_id]["path_type"] for row_id in ("demo-opp-004", "demo-opp-006")}, {"creator"})

    def test_overview_agrees_with_filtered_totals(self):
        _, _, overview = self.get("/api/v1/overview?mode=demo")
        data = overview["data"]
        funnel = data["funnel"]
        total = lambda query: self.get_ids(f"&page_size=100{query}")[0]["data"]["total"]
        self.assertEqual(data["active_count"], total("&active_only=true"))
        self.assertEqual(data["new_today"], total("&today_only=true"))
        self.assertEqual(data["pending_count"], total("&status=pending"))
        self.assertEqual(funnel["entered"], total(""))
        self.assertEqual(funnel["passed"], total("&status=passed") + total("&status=verified"))
        self.assertEqual(funnel["rejected"], total("&status=rejected"))
        self.assertEqual(funnel["verified"], total("&status=verified"))
        _, _, page = self.get("/api/v1/opportunities?mode=demo&page_size=100")
        self.assertEqual({t["id"] for t in data["tasks"]}, {i["id"] for i in page["data"]["items"] if i["status"] != "rejected"})
        for task in data["tasks"]:
            self.assertEqual(task["title"], {i["id"]: i for i in page["data"]["items"]}[task["id"]]["title"])


class ErrorTest(NoDistCase):
    def assert_error(self, path, status, code, method="GET"):
        raw_status, headers, body = self.server.raw(path, method=method)
        self.assertEqual(raw_status, status, body)
        self.assertTrue(is_json(headers), headers.get("content-type"))
        error = json.loads(body)
        self.assertEqual(set(error), {"error"})
        self.assertEqual(set(error["error"]), ERROR_KEYS)
        self.assertEqual(error["error"]["code"], code)
        self.assertTrue(error["error"]["message"])
        self.assertRegex(error["error"]["request_id"], r"^[0-9a-f]{32}$")
        self.assertEqual(headers["x-request-id"], error["error"]["request_id"])
        return error["error"]

    def test_mode_is_required_and_only_demo_is_allowed(self):
        for path in ("/api/v1/overview", "/api/v1/opportunities"):
            error = self.assert_error(path, 422, "invalid_parameter")
            self.assertIn("mode", error["message"])
        for value in ("live", "operational", "Demo", "true", ""):
            for path in ("/api/v1/overview", "/api/v1/opportunities"):
                self.assert_error(f"{path}?mode={value}", 422, "invalid_parameter")

    def test_unknown_enums(self):
        for query in ("path_type=foo", "status=PASS", "sort=updated_at", "order=sideways"):
            error = self.assert_error(f"/api/v1/opportunities?mode=demo&{query}", 422, "invalid_parameter")
            self.assertTrue(error["message"].startswith(query.split("=")[0] + ":"), error["message"])

    def test_out_of_range_and_malformed_numbers(self):
        for query in ("page=0", "page=-1", "page=1.5", "page=abc", "page=", "page_size=0", "page_size=101", "page_size=-5", "page_size=abc"):
            self.assert_error(f"/api/v1/opportunities?mode=demo&{query}", 422, "invalid_parameter")

    def test_unknown_api_path_is_json_404(self):
        for path in ("/api/v1/nope", "/api/v1/health/extra", "/api/v2/health", "/api/v1/"):
            self.assert_error(path, 404, "not_found")

    def test_write_methods_are_rejected(self):
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            self.assert_error("/api/v1/overview?mode=demo", 405, "method_not_allowed", method=method)
            self.assert_error("/api/v1/opportunities?mode=demo", 405, "method_not_allowed", method=method)

    def test_request_id_differs_between_requests(self):
        first = self.assert_error("/api/v1/nope", 404, "not_found")["request_id"]
        second = self.assert_error("/api/v1/nope", 404, "not_found")["request_id"]
        self.assertNotEqual(first, second)



class StaticIsolationWithoutDistTest(NoDistCase):
    def test_app_and_root_do_not_fall_back_to_html(self):
        for path in ("/", "/app", "/app/", "/app/opportunities", "/app/opportunities?page=2", "/assets/app.js", "/favicon.ico",
                            "/app/assets/app.js", "/app/favicon.svg", "/app/opportunities/demo-opp-001"):
            with self.subTest(path=path):
                status, headers, body = self.server.raw(path)
                self.assertEqual(status, 404)
                self.assertTrue(is_json(headers), headers.get("content-type"))
                self.assertEqual(set(json.loads(body)), {"error"})
                expected = "not_found" if not path.startswith("/app") or "." in path.rsplit("/", 1)[-1] else "static_missing"
                self.assertEqual(json.loads(body)["error"]["code"], expected)
                self.assertNotIn(b"<html", body)

    def test_api_404_is_not_swallowed_by_spa_fallback(self):
        for path in ("/api/v1/health/", "/api/v1/unknown", "/api/static/x"):
            status, headers, body = self.server.raw(path)
            self.assertEqual(status, 404)
            self.assertEqual(set(json.loads(body)), {"error"})


class StaticIsolationWithDistTest(BuiltDistCase):
    def test_deep_links_serve_index_html(self):
        for path in ("/app", "/app/", "/app/opportunities", "/app/opportunities?page=2&status=pending",
                     "/app/opportunities/demo-opp-001", "/app/settings/team", "/app/assets-page", "/app/assetsx", "/app/opportunities/2026"):
            with self.subTest(path=path):
                status, headers, body = self.server.raw(path)
                self.assertEqual(status, 200)
                self.assertEqual(body, b"<!doctype html><title>UI2</title>")
                self.assertTrue(headers["content-type"].startswith("text/html"), headers["content-type"])

    def test_built_assets_are_served_under_the_app_base(self):
        # Vite base=/app/：/app/<文件> 对应 dist/<文件>，带正确的 Content-Type。
        for path, content, media in (("/app/assets/app.js", b"console.log('ui2')", "javascript"),
                                     ("/app/assets/app.css", b"body{color:#14532d}", "text/css"),
                                     ("/app/favicon.svg", b"<svg/>", "svg")):
            with self.subTest(path=path):
                status, headers, body = self.server.raw(path)
                self.assertEqual(status, 200)
                self.assertEqual(body, content)
                self.assertIn(media, headers["content-type"])

    def test_missing_asset_is_json_404_not_the_index_html(self):
        for path in ("/app/assets/missing.js", "/app/assets/app.js.map", "/app/favicon.ico", "/app/assets/../index.html",
                     "/app/assets/leak.txt", "/app/assets/%2e%2e/leak.txt", "/app/assets/missing", "/app/assets/",
                     "/app/assets/nested/deep/missing"):
            with self.subTest(path=path):
                status, headers, body = self.server.raw(path)
                self.assertEqual(status, 404)
                self.assertTrue(is_json(headers), headers.get("content-type"))
                self.assertEqual((set(json.loads(body)), json.loads(body)["error"]["code"]), ({"error"}, "not_found"))
                self.assertNotIn(b"UI2", body)
                self.assertNotIn(b"outside dist", body)

    def test_files_outside_the_app_base_are_not_served(self):
        # dist/assets/app.js 实际存在，但 base=/app/ 时不在 /assets/ 下提供。
        for path in ("/assets/missing.js", "/assets/app.js", "/favicon.ico", "/favicon.svg", "/", "/index.html", "/app-not-app/x"):
            with self.subTest(path=path):
                status, headers, body = self.server.raw(path)
                self.assertEqual(status, 404)
                self.assertEqual((set(json.loads(body)), json.loads(body)["error"]["code"]), ({"error"}, "not_found"))
                self.assertNotIn(b"UI2", body)

    def test_api_404_stays_json_when_dist_exists(self):
        for path in ("/api/v1/health/", "/api/v1/unknown", "/api"):
            status, headers, body = self.server.raw(path)
            self.assertEqual(status, 404)
            self.assertEqual(json.loads(body)["error"]["code"], "not_found")

    def test_path_traversal_is_rejected(self):
        for path in ("/../secret.txt", "/assets/../index.html", "/app/../index.html", "/%2e%2e/secret.txt",
                     "/assets/%2e%2e/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt", "/assets/leak.txt",
                     "/..%5csecret.txt", "/assets/../../api/demo.py"):
            with self.subTest(path=path):
                status, headers, body = self.server.raw(path)
                self.assertEqual(status, 404, body[:80])
                self.assertEqual(set(json.loads(body)), {"error"})
                self.assertNotIn(b"outside dist", body)
                self.assertNotIn(b"OPPORTUNITIES", body)

    def test_write_methods_on_static_are_rejected(self):
        status, headers, body = self.server.raw("/app/opportunities", method="POST")
        self.assertEqual((status, json.loads(body)["error"]["code"]), (405, "method_not_allowed"))


class LoopbackOnlyTest(unittest.TestCase):
    def test_server_socket_binds_127_0_0_1_only(self):
        with running(NoDistCase.DIST) as server:
            self.assertEqual(server.bound_addresses(), [("127.0.0.1", server.port)])
            status, _, body = server.raw("/api/v1/health")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["status"], "ok")


class UnhandledErrorTest(unittest.TestCase):
    def test_unhandled_exception_uses_error_shape(self):
        app = create_app(dist_dir=NoDistCase.DIST)

        @app.get("/api/v1/boom")
        async def boom():
            raise RuntimeError("synthetic failure")

        app.router.routes.insert(0, app.router.routes.pop())  # 排到兜底路由之前才会命中

        with running(NoDistCase.DIST, app=app) as server:
            status, headers, body = server.raw("/api/v1/boom")
        self.assertEqual(status, 500)
        self.assertTrue(is_json(headers))
        error = json.loads(body)["error"]
        self.assertEqual((set(error), error["code"]), (ERROR_KEYS, "internal_error"))
        self.assertNotIn("synthetic failure", body.decode("utf-8"))


class LegacyWebCoexistsTest(unittest.TestCase):
    """旧入口的服务对象与新入口同时监听、互不影响。"""

    def test_legacy_web_and_ui2_api_serve_side_by_side(self):
        from pigsy_scout import web

        legacy, _store = web.open_server(0, Path(web.__file__).resolve().parent.parent, replay=True, read_only=True)
        thread = threading.Thread(target=legacy.serve_forever, daemon=True)
        thread.start()
        try:
            with running(NoDistCase.DIST) as server:
                self.assertEqual(legacy.server_address[0], "127.0.0.1")
                self.assertNotEqual(legacy.server_address[1], server.port)
                conn = http.client.HTTPConnection("127.0.0.1", legacy.server_address[1], timeout=10)
                try:
                    conn.request("GET", "/batches")
                    response = conn.getresponse()
                    legacy_status, legacy_body = response.status, response.read()
                finally:
                    conn.close()
                api_status, _, api_body = server.raw("/api/v1/health")
        finally:
            legacy.shutdown()
            legacy.server_close()
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(legacy_status, 200)
        self.assertIn(b"Pigsy Scout", legacy_body)
        self.assertEqual(api_status, 200)
        self.assertEqual(json.loads(api_body)["legacy_url"], "http://127.0.0.1:8800")


class EntryTest(unittest.TestCase):
    def test_non_loopback_legacy_url_is_rejected(self):
        from api.__main__ import _loopback_legacy_url
        for bad in ("http://127.example.org:8800", "http://localhost:8800", "http://127.0.0.1", "http://127.0.0.1:0",
                    "http://127.0.0.1:70000", "http://127.0.0.1:abc", "http://192.168.1.5:8800", "http://example.com",
                    "ftp://127.0.0.1:8800", "http://127.0.0.1:8800/scouts", "http://127.0.0.1:8800?x=1",
                    "http://user@127.0.0.1:8800", "127.0.0.1:8800", ""):
            with self.subTest(value=bad):
                with self.assertRaises(argparse.ArgumentTypeError):
                    _loopback_legacy_url(bad)
        self.assertEqual(_loopback_legacy_url("http://127.0.0.1:8943/"), "http://127.0.0.1:8943")
        self.assertEqual(_loopback_legacy_url("http://[::1]:8800"), "http://[::1]:8800")

    def test_cli_rejects_bad_legacy_url_before_listening(self):
        from api import __main__ as entry
        with unittest.mock.patch("uvicorn.run") as run, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                entry.main(["--legacy-url", "http://127.example.org:8800"])
        self.assertEqual(raised.exception.code, 2)
        run.assert_not_called()

    def test_main_binds_loopback_and_passes_overrides(self):
        from api import __main__ as entry
        captured = {}

        def capture(app, **kwargs):
            captured.update(kwargs, host_only=True, app=app)

        with unittest.mock.patch("uvicorn.run", side_effect=capture):
            entry.main(["--port", "8765", "--legacy-url", "http://127.0.0.1:8943"])
        self.assertEqual((captured["host"], captured["port"]), ("127.0.0.1", 8765))


if __name__ == "__main__":
    unittest.main()
