"""契约导出可重复，并与磁盘文件、服务实际返回一致。"""

from __future__ import annotations

import json
import unittest
import unittest.mock

from api import export_openapi
from api.app import create_app
from api.tests.support import running


class ExportTest(unittest.TestCase):
    def test_repeated_export_is_byte_identical(self):
        self.assertEqual(export_openapi.render(), export_openapi.render())

    def test_checked_in_file_matches_current_export(self):
        self.assertEqual(export_openapi.OPENAPI_PATH.read_bytes(), export_openapi.render())

    def test_check_mode_exit_codes(self):
        self.assertEqual(export_openapi.main(["--check"]), 0)
        with unittest.mock.patch.object(export_openapi.Path, "read_bytes", return_value=b"{}"):
            self.assertEqual(export_openapi.main(["--check"]), 1)

    def test_contract_names_get_endpoints_with_required_mode(self):
        contract = json.loads(export_openapi.render())
        self.assertEqual(contract["openapi"], "3.1.0")
        self.assertEqual(contract["info"]["version"], "v1")
        m3_paths = ["/api/v1/health", "/api/v1/metrics", "/api/v1/opportunities",
                    "/api/v1/opportunities/{opportunity_id}", "/api/v1/overview", "/api/v1/scouts"]
        admin_paths = sorted(p for p in contract["paths"] if p.startswith("/api/v1/admin/"))
        self.assertEqual(sorted(p for p in contract["paths"] if not p.startswith("/api/v1/admin/")), m3_paths)
        self.assertEqual(len(admin_paths), 15)
        # M3 只读接口与 admin 读接口只有 GET；写操作在各自端点上（scouts/{id}/runs 同时挂 GET 列表与 POST 手动运行）
        for path in m3_paths:
            self.assertEqual(list(contract["paths"][path]), ["get"], path)
        write_ops = {(path, method) for path in admin_paths for method in contract["paths"][path]}
        self.assertEqual(write_ops, {
            ("/api/v1/admin/capability", "get"),
            ("/api/v1/admin/runs/{run_id}", "get"),
            ("/api/v1/admin/runs/{run_id}/items", "get"),
            ("/api/v1/admin/runs/{run_id}/steps", "get"),
            ("/api/v1/admin/runs/{run_id}/retry", "post"),
            ("/api/v1/admin/scheduler/tick", "post"),
            ("/api/v1/admin/scouts", "get"), ("/api/v1/admin/scouts", "post"),
            ("/api/v1/admin/scouts/{scout_id}", "get"), ("/api/v1/admin/scouts/{scout_id}", "post"),
            ("/api/v1/admin/scouts/{scout_id}/runs", "get"), ("/api/v1/admin/scouts/{scout_id}/runs", "post"),
            ("/api/v1/admin/scouts/{scout_id}/schedule", "get"), ("/api/v1/admin/scouts/{scout_id}/schedule", "put"),
            ("/api/v1/admin/scouts/{scout_id}/schedule/pause", "post"),
            ("/api/v1/admin/scouts/{scout_id}/schedule/resume", "post"),
            ("/api/v1/admin/scouts/{scout_id}/schedule/runs", "get"),
            ("/api/v1/admin/scouts/{scout_id}/status", "post"),
            ("/api/v1/admin/scouts/{scout_id}/versions", "get"),
        })
        for path, operations in contract["paths"].items():
            for method, operation in operations.items():
                responses = operation["responses"]
                self.assertTrue({"200", "404", "422"} <= set(responses), (path, method, sorted(responses)))
                # capability 永远可读（含未配置管理时），不需要 503
                if path not in ("/api/v1/health", "/api/v1/admin/capability"):
                    self.assertIn("503", responses, (path, method))
        for path in ("/api/v1/overview", "/api/v1/opportunities", "/api/v1/opportunities/{opportunity_id}"):
            mode = [p for p in contract["paths"][path]["get"]["parameters"] if p["name"] == "mode"]
            self.assertEqual([(m["in"], m["required"], m["schema"].get("enum")) for m in mode],
                             [("query", True, ["demo", "real"])], path)
        for path in ("/api/v1/scouts", "/api/v1/metrics"):
            mode = [p for p in contract["paths"][path]["get"]["parameters"] if p["name"] == "mode"]
            self.assertEqual([(m["required"], m["schema"].get("const")) for m in mode], [(True, "real")], path)
        params = {p["name"]: p["schema"] for p in contract["paths"]["/api/v1/opportunities"]["get"]["parameters"]}
        self.assertEqual(sorted(params), ["active_only", "batch_id", "mode", "order", "page", "page_size", "path_type",
                                          "q", "sort", "status", "today_only"])
        for name, allowed in (("path_type", ["procurement", "creator"]), ("status", ["pending", "passed", "rejected", "verified"])):
            options = params[name].get("anyOf") or [params[name]]
            self.assertEqual(options[0]["enum"], allowed, name)
            self.assertEqual(options[1]["type"], "null", name)
        self.assertEqual(params["page"]["minimum"], 1)
        self.assertEqual((params["page_size"]["minimum"], params["page_size"]["maximum"]), (1, 100))
        self.assertEqual((params["sort"]["enum"], params["sort"]["default"]), (["created_at", "title"], "created_at"))
        self.assertEqual((params["order"]["enum"], params["order"]["default"]), (["asc", "desc"], "desc"))
        self.assertEqual((params["page"]["default"], params["page_size"]["default"]), (1, 20))
        schemas = contract["components"]["schemas"]
        self.assertEqual(schemas["Health"]["properties"]["version"]["const"], "v1")
        self.assertEqual(schemas["Meta"]["properties"]["mode"]["enum"], ["demo", "real"])
        # 真实模式与演示模式是两套响应：real 必带 data_origin，列表项必带筛选与验证状态
        for name in ("RealOverviewData", "RealOpportunitiesData", "MetricsData"):
            self.assertIn("data_origin", schemas[name]["properties"], name)
        self.assertEqual(schemas["ErrorBody"]["properties"]["error"]["$ref"], "#/components/schemas/ErrorDetail")
        self.assertEqual(sorted(schemas["Opportunity"]["properties"]), ["created_at", "id", "path_type", "status", "summary", "title"])
        self.assertEqual(sorted(schemas["OpportunitiesData"]["properties"]), ["items", "page", "page_size", "total"])
        self.assertEqual(sorted(schemas["OverviewData"]["properties"]), ["active_count", "active_scouts", "funnel", "new_today",
                                                                         "pending_count", "sources", "tasks", "total_scouts"])

    def test_served_openapi_equals_exported_file(self):
        from api.app import FRONTEND_DIST
        with running(FRONTEND_DIST) as server:
            status, headers, body = server.raw("/openapi.json")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), json.loads(export_openapi.render()))
        self.assertEqual(len([r for r in create_app().routes if getattr(r, "path", None) == "/openapi.json"]), 1)
        self.assertEqual(json.loads(body), json.loads(export_openapi.render()))


if __name__ == "__main__":
    unittest.main()
