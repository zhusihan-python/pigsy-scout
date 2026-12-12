"""契约导出可重复，并与磁盘文件、服务实际返回一致；M3 只读契约与 M5 商机中心契约的关键形状在此钉住。"""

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
        self.assertEqual(len(admin_paths), 35)
        # M3 只读接口与 admin 读接口只有 GET；写操作在各自端点上（scouts/{id}/runs 同时挂 GET 列表与 POST 手动运行）
        for path in m3_paths:
            self.assertEqual(list(contract["paths"][path]), ["get"], path)
        write_ops = {(path, method) for path in admin_paths for method in contract["paths"][path]}
        self.assertEqual(write_ops, {
            ("/api/v1/admin/analytics", "get"),
            ("/api/v1/admin/capability", "get"),
            # 工作台概览：只读，仅在「已配置工作台、无冻结报告」时被首页选用
            ("/api/v1/admin/overview", "get"),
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
            # M5 商机中心：列表与详情只读；动作是唯一的业务写入口；Demo 文本只读
            ("/api/v1/admin/opportunities", "get"),
            ("/api/v1/admin/opportunities/{opportunity_id}", "get"),
            ("/api/v1/admin/opportunities/{opportunity_id}/actions", "post"),
            ("/api/v1/admin/opportunities/{opportunity_id}/demos/{event_id}", "get"),
            # I4 采购线：需求线索列表与详情只读；内部核查记录是两条线共用的写入口
            ("/api/v1/admin/demand-leads", "get"),
            ("/api/v1/admin/demand-leads/{lead_entity_id}", "get"),
            ("/api/v1/admin/demand-leads/{lead_entity_id}/notes", "post"),
            ("/api/v1/admin/opportunities/{opportunity_id}/notes", "post"),
            # M6 资源中心：列表与详情只读；建档、编辑、联系记录追加与报价关联是写入口
            ("/api/v1/admin/suppliers", "get"), ("/api/v1/admin/suppliers", "post"),
            ("/api/v1/admin/suppliers/{supplier_id}", "get"), ("/api/v1/admin/suppliers/{supplier_id}", "post"),
            ("/api/v1/admin/suppliers/{supplier_id}/contacts", "post"),
            ("/api/v1/admin/suppliers/{supplier_id}/quotes", "post"),
            # M7 项目管理：列表与详情只读；六种动作共用唯一的写入口
            ("/api/v1/admin/projects", "get"),
            ("/api/v1/admin/projects/{project_id}", "get"),
            ("/api/v1/admin/projects/{project_id}/actions", "post"),
            # M9 系统设置：只读设置摘要仅 GET；数据源列表、详情与新建、编辑分开
            ("/api/v1/admin/settings", "get"),
            ("/api/v1/admin/sources", "get"), ("/api/v1/admin/sources", "post"),
            ("/api/v1/admin/sources/{source_id}", "get"), ("/api/v1/admin/sources/{source_id}", "post"),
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

    def test_manage_opportunity_contract(self):
        """M5 商机中心：沿用 M3 的列表参数与分页排序约束，动作请求体是按 action 区分的 9 个具名模型。"""

        contract = json.loads(export_openapi.render())
        schemas = contract["components"]["schemas"]
        m3 = {p["name"]: p for p in contract["paths"]["/api/v1/opportunities"]["get"]["parameters"]}
        manage_path = "/api/v1/admin/opportunities"
        manage = {p["name"]: p for p in contract["paths"][manage_path]["get"]["parameters"]}

        def shape(parameter: dict) -> dict:
            """去掉说明文字（两处语义不同，文字理应不同），只比类型、可空、默认值与取值范围。"""

            def without_text(node: dict) -> dict:
                return {k: v for k, v in node.items() if k not in ("description", "title")}

            return {**without_text(parameter), "schema": without_text(parameter["schema"])}

        # 共用的参数与 M3 同形（类型、可空、默认值、取值范围都相同，只差说明文字）；没有 mode
        shared = ("q", "path_type", "status", "today_only", "active_only", "batch_id", "page", "page_size",
                  "sort", "order")
        for name in shared:
            self.assertEqual(shape(manage[name]), shape(m3[name]), name)
        self.assertEqual(sorted(manage), sorted((*shared, "scout_id", "data_class", "source", "config_version",
                                                 "group_by", "group")))
        self.assertEqual(manage["group_by"]["schema"]["anyOf"][0]["enum"],
                         ["status", "path_type", "scout_id", "data_class"])
        self.assertEqual(manage["data_class"]["schema"]["anyOf"][0]["enum"], ["operational", "simulated"])
        for name in ("scout_id", "source", "config_version", "group"):
            self.assertEqual(manage[name]["schema"]["anyOf"][1]["type"], "null", name)
        list_parameters = contract["paths"][manage_path]["get"]["parameters"]
        self.assertEqual([p["name"] for p in list_parameters if p.get("required")], [])  # 全部选填

        actions = contract["paths"][manage_path + "/{opportunity_id}/actions"]["post"]
        self.assertIn("409", actions["responses"])  # version_conflict / idempotency_payload_mismatch
        body = actions["requestBody"]["content"]["application/json"]["schema"]
        members = [ref["$ref"].rsplit("/", 1)[1] for ref in body["oneOf"]]
        expected = {"open_task": "OpenTaskAction", "buyer_confirmation": "BuyerConfirmationAction",
                    "quote": "QuoteAction", "advance": "AdvanceAction", "reply": "ReplyAction",
                    "reject": "RejectAction", "expire": "ExpireAction", "withdraw": "WithdrawAction",
                    "demo": "DemoAction"}
        self.assertEqual(sorted(members), sorted(expected.values()))
        self.assertEqual(body["discriminator"]["propertyName"], "action")
        self.assertEqual({k: v.rsplit("/", 1)[1] for k, v in body["discriminator"]["mapping"].items()}, expected)
        self.assertEqual(schemas["ManageAction"]["properties"]["action"]["enum"], list(expected))
        common = {"expected_version", "idempotency_key", "operator"}
        for action, model in expected.items():
            schema = schemas[model]
            self.assertEqual(schema["properties"]["action"]["const"], action, model)
            self.assertEqual(schema["properties"]["expected_version"]["minimum"], 0, model)  # 从未操作为 0
            self.assertIs(schema["additionalProperties"], False, model)  # 多余字段一律 422
            self.assertLessEqual(common | {"action"}, set(schema["required"]), model)
            if action != "open_task":
                self.assertLessEqual({"task_id", "role", "evidence_ref"}, set(schema["required"]), model)  # 证据出处必填
        for model in ("RejectAction", "WithdrawAction"):
            self.assertIn("reason", schemas[model]["required"], model)  # 关闭任务须说明理由
        self.assertEqual(schemas["DemoAction"]["properties"]["content"]["maxLength"], 200000)
        self.assertEqual(schemas["AdvanceAction"]["properties"]["next_step"]["enum"],
                         ["sample", "trial_order", "contract"])

        # 商机模型：M3 列表项的同名字段都在，另有来源、批次与当前参考口径
        m3_item = schemas["Opportunity"]["properties"]
        item = schemas["ManageOpportunity"]["properties"]
        for name, definition in m3_item.items():
            theirs = {k: v for k, v in definition.items() if k != "description"}
            mine = {k: v for k, v in item[name].items() if k != "description"}
            self.assertEqual({k: mine[k] for k in theirs}, theirs, name)  # M3 的约束原样保留，管理模型只会更严
        self.assertEqual(sorted(set(item) - set(m3_item)),
                         ["batch_id", "batch_label", "buyer", "config_version", "data_class", "discovery_count",
                          "evidence_count", "item_key", "material", "progress", "scout_id", "scout_name",
                          "screening", "source", "thumbnail", "validation"])
        self.assertEqual(item["thumbnail"]["anyOf"][1]["type"], "null")
        detail = schemas["ManageOpportunityDetail"]["properties"]
        self.assertLessEqual(set(item), set(detail))
        self.assertEqual(sorted(set(detail) - set(item)),
                         ["actions", "assessment", "decisions", "discoveries", "evidence", "handover", "metrics_reason",
                          "missing", "notes", "related_records", "scouts", "tasks", "timeline", "version"])
        # D2/D6 两个管理详情共用关联记录。列表保持原契约，详情新增字段对旧响应可选。
        self.assertNotIn("related_records", schemas["DemandLeadItem"]["properties"])
        for model in ("ManageOpportunityDetail", "DemandLeadDetail"):
            field = schemas[model]["properties"]["related_records"]
            self.assertNotIn("related_records", schemas[model]["required"])
            self.assertEqual(field["type"], "array")
            self.assertEqual(field["items"], {"$ref": "#/components/schemas/RelatedRecord"})
        record = schemas["RelatedRecord"]
        self.assertIs(record["additionalProperties"], False)
        self.assertEqual(set(record["properties"]), {"id", "title", "kind", "reason"})
        self.assertEqual(set(record["required"]), set(record["properties"]))
        for definition in record["properties"].values():
            self.assertEqual(definition["type"], "string")
        self.assertEqual(record["properties"]["kind"]["enum"], ["opportunity", "demand", "original", "repost"])
        for name, block in (("evidence", "ManageEvidenceBlock"), ("decisions", "ManageDecisionBlock"),
                            ("assessment", "ManageAssessmentBlock")):
            self.assertEqual(detail[name], {"$ref": f"#/components/schemas/{block}"}, name)
        item_path = manage_path + "/{opportunity_id}"
        for method, path, envelope in (("get", manage_path, "ManageOpportunities"),
                                       ("get", item_path, "ManageOpportunityDetailEnvelope"),
                                       ("post", item_path + "/actions", "ManageActionResultEnvelope"),
                                       ("get", item_path + "/demos/{event_id}", "ManageDemoEnvelope")):
            self.assertEqual(contract["paths"][path][method]["responses"]["200"]
                             ["content"]["application/json"]["schema"]["$ref"],
                             f"#/components/schemas/{envelope}", path)
        self.assertEqual(schemas["ManageActionRecord"]["properties"]["replayed"]["type"], "boolean")
        self.assertEqual(schemas["ManageDemoContent"]["required"],
                         ["task_id", "event_id", "title", "recorded_at", "openable", "problem", "content"])

    def test_m8_analytics_contract(self):
        """M8-A 数据分析契约：工作台只读 /api/v1/admin/analytics 仅 GET，冻结 /api/v1/metrics 保留 M3 并追加转化与来源质量。"""

        contract = json.loads(export_openapi.render())
        schemas = contract["components"]["schemas"]
        analytics_path = "/api/v1/admin/analytics"
        self.assertEqual(list(contract["paths"][analytics_path]), ["get"])
        op = contract["paths"][analytics_path]["get"]
        params = {p["name"]: p for p in op["parameters"]}
        self.assertEqual(sorted(params), [
            "currency", "data_class", "path_type", "scope", "scout_id", "version_id", "window_from", "window_to",
        ])
        self.assertEqual([p["name"] for p in op["parameters"] if p.get("required")], [])
        self.assertEqual(params["data_class"]["schema"]["anyOf"][0]["enum"], ["operational", "simulated"])
        self.assertEqual(params["path_type"]["schema"]["anyOf"][0]["enum"], ["procurement", "creator"])
        self.assertEqual(params["scope"]["schema"]["anyOf"][0]["enum"], ["primary", "restock"])
        self.assertTrue({"200", "403", "404", "422", "503"} <= set(op["responses"]))
        self.assertEqual(
            op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"],
            "#/components/schemas/AdminAnalyticsEnvelope",
        )
        # 工作台分析响应顶层模型与所有子模型禁止多余字段，无宽松字典
        for name in (
            "AdminAnalyticsData", "AnalyticsAppliedFilters", "AnalyticsFilterOptions", "AnalyticsTimeRange",
            "CollectionRunCounts", "ScheduleRunCounts", "ValidationProgressCounts",
            "ScoutVersionEfficacy", "ScoutEfficacyItem", "ScoutEfficacySummary", "ScoutEfficacyBlock",
            "ProjectVarianceItem", "ProjectVarianceGroup", "ProjectProfitSummary", "ProjectProfitBlock",
        ):
            self.assertIs(schemas[name].get("additionalProperties"), False, name)
        self.assertEqual(schemas["AdminAnalyticsData"]["properties"]["source_kind"]["const"], "workbench")
        self.assertEqual(
            schemas["ProjectVarianceItem"]["properties"]["status"]["enum"],
            ["comparable", "missing_actual", "incomparable"],
        )
        # M3 冻结指标保留原字段并追加 conversion / source_quality / filter_options / applied_filters / attribution_rule
        metrics_props = schemas["MetricsData"]["properties"]
        self.assertLessEqual(
            {"data_origin", "as_of", "batches", "total", "by_source", "by_config_version", "unavailable",
             "applied_filters", "filter_options", "attribution_rule", "conversion", "source_quality"},
            set(metrics_props),
        )
        self.assertEqual(
            schemas["ConversionStage"]["properties"]["key"]["enum"],
            ["pooled", "buyer_confirmed", "valid_quote", "timely_advance"],
        )

    def test_m9_settings_contract(self):
        """M9-A 系统设置契约：只读设置摘要仅 GET，来源列表/详情与新建/编辑分开，全部模型禁止多余字段与宽松字典。"""

        contract = json.loads(export_openapi.render())
        schemas = contract["components"]["schemas"]
        self.assertEqual(list(contract["paths"]["/api/v1/admin/settings"]), ["get"])
        self.assertEqual(sorted(contract["paths"]["/api/v1/admin/sources"]), ["get", "post"])
        self.assertEqual(sorted(contract["paths"]["/api/v1/admin/sources/{source_id}"]), ["get", "post"])

        for path, method, envelope in (
            ("/api/v1/admin/settings", "get", "AdminSettingsEnvelope"),
            ("/api/v1/admin/sources", "get", "AdminSourcesEnvelope"),
            ("/api/v1/admin/sources/{source_id}", "get", "AdminSourceDetailEnvelope"),
            ("/api/v1/admin/sources", "post", "AdminSourceWriteResultEnvelope"),
            ("/api/v1/admin/sources/{source_id}", "post", "AdminSourceWriteResultEnvelope"),
        ):
            op = contract["paths"][path][method]
            self.assertTrue({"200", "403", "404", "422", "503"} <= set(op["responses"]), (path, method))
            if method == "post":
                self.assertIn("409", op["responses"], (path, method))
            self.assertEqual(
                op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"],
                f"#/components/schemas/{envelope}",
                (path, method),
            )

        # 来源列表筛选参数全部选填且有界
        src_params = {p["name"]: p for p in contract["paths"]["/api/v1/admin/sources"]["get"]["parameters"]}
        self.assertEqual(
            sorted(src_params),
            ["access_mode", "connector", "order", "page", "page_size", "purpose", "q", "recorded_only", "sort", "usage_policy"],
        )
        self.assertEqual([p["name"] for p in src_params.values() if p.get("required")], [])

        # 全部 M9 响应与请求模型禁止多余字段
        for name in (
            "AdminSettingsData", "SettingsCatalog", "SettingsSourcesSummary", "PlatformAuthOverview",
            "SettingsSchedulesBlock", "SettingsSchedulerLoop", "SettingsScheduleCounts", "SettingsScheduleItem",
            "SettingsHealthBlock", "ServiceLivenessView", "WorkbenchBoundaryView", "DataFreshnessView",
            "ExternalPlatformHealthView", "HealthAnomaliesView", "AdminSourcesData", "AdminSourceItem",
            "AdminSourceDetail", "SourceAuthorizationState", "SourceCredentialState", "SourceVerificationState",
            "SourceRateLimitState", "SourceConfigView", "SourceConfigInput", "FieldPermissionsView",
            "FieldPermissionsInput", "SourceCreateBody", "SourceEditBody", "AdminSourceWrite", "AdminSourceWriteResult",
        ):
            self.assertIs(schemas[name].get("additionalProperties"), False, name)

        self.assertEqual(schemas["SourceCredentialState"]["properties"]["accepts_api_input"]["const"], False)
        self.assertEqual(schemas["ServiceLivenessView"]["properties"]["legacy_status"]["const"], "unknown")
        self.assertEqual(schemas["ExternalPlatformHealthView"]["properties"]["live_probe_performed"]["const"], False)
        self.assertLessEqual(
            {"name", "connector", "access_mode", "usage_policy", "rate_limit_per_hour", "idempotency_key", "operator"},
            set(schemas["SourceCreateBody"]["required"]),
        )
        self.assertLessEqual(
            {"expected_version", "idempotency_key", "operator"},
            set(schemas["SourceEditBody"]["required"]),
        )
        self.assertEqual(schemas["SourceEditBody"]["properties"]["expected_version"]["minimum"], 1)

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
