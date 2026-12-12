"""W2/W4 页面呈现（pigsy_scout.webviews）组件与回环挂载测试。"""

from __future__ import annotations

from html.parser import HTMLParser
import html as html_lib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit
import urllib.error
import urllib.request

from pigsy_scout import config as cfg_mod, find_tender, forum_workbench, webviews, workbench


PROJECT_DIR = Path(__file__).resolve().parent.parent


class _TagBalanceParser(HTMLParser):
    VOID = {"meta", "link", "img", "input", "br", "hr"}

    def __init__(self):
        super().__init__()
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"mismatch </{tag}> stack={self.stack[-3:]}")
            return
        self.stack.pop()


def assert_balanced_html(testcase: unittest.TestCase, doc: str) -> None:
    parser = _TagBalanceParser()
    parser.feed(doc)
    parser.close()
    testcase.assertEqual(parser.errors, [], f"HTML 标签不匹配：{parser.errors}")
    testcase.assertEqual(parser.stack, [], f"未闭合标签：{parser.stack}")


def _form(mapping: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for k, v in mapping.items():
        if isinstance(v, list):
            out[k] = [str(x) for x in v]
        else:
            out[k] = [str(v)]
    return out


class WebViewsUnitTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        forum_workbench.register()
        self.wb = workbench.WorkbenchStore(self.tmp_dir / "workbench.sqlite", PROJECT_DIR)
        forum_workbench.ensure_sources(self.wb)

    def tearDown(self):
        self._tmp.cleanup()

    def test_overview_empty_and_no_fabricated_numbers(self):
        html = webviews.render_overview(self.wb)
        assert_balanced_html(self, html)
        # 顶栏野猪标志与三项主导航
        self.assertIn("/static/boar.png", html)
        self.assertIn('href="/scouts"', html)
        self.assertIn('href="/sources"', html)
        self.assertIn('href="/batches"', html)
        # 无 W4 数据时有效商机与通过验证必须展示空值「—」，绝不编数字
        self.assertIn('data-kpi="effective"', html)
        self.assertIn('data-kpi="validated"', html)
        self.assertIn("待接入", html)
        self.assertNotIn("示例数据", html)

    def test_overview_with_w4_metrics_and_drilldowns(self):
        sc = self.wb.create_scout(
            name="英国印刷采购",
            path_type="procurement",
            config=workbench.default_scout_config("procurement", "find-tender-replay"),
        )
        # W4 FollowStore.overview_metrics 真实返回形状：stats + drilldown
        metrics = {
            "data_class": "operational",
            "data_class_label": "真实运营",
            "window_days": 30,
            "stats": {
                "total_scouts": 1,
                "active_scouts": 1,
                "discovered": 10,
                "effective": 4,
                "validated": 2,
            },
            "drilldown": {
                "total_scouts": [{"scout_id": sc["scout_id"]}],
                "active_scouts": [{"scout_id": sc["scout_id"]}],
                "discovered": [{"scout_ids": [sc["scout_id"]]} for _ in range(10)],
                "effective": [{"scout_ids": [sc["scout_id"]]} for _ in range(4)],
                "validated": [{"scout_ids": [sc["scout_id"]]} for _ in range(2)],
            },
        }
        html = webviews.render_overview(self.wb, days=30, mode="operational", metrics=metrics)
        assert_balanced_html(self, html)
        self.assertIn("真实运营", html)
        self.assertIn("/overview/drilldown/effective?mode=operational&amp;window_days=30", html)
        self.assertIn("/overview/drilldown/validated?mode=operational&amp;window_days=30", html)
        self.assertIn("英国印刷采购", html)
        self.assertNotIn("待接入", html)

        # 搜索与状态筛选
        html_draft = webviews.render_overview(self.wb, status_filter="enabled")
        self.assertNotIn(sc["scout_id"], html_draft)
        html_q = webviews.render_overview(self.wb, query="印刷")
        self.assertIn(sc["scout_id"], html_q)

    def test_procurement_scout_form_lifecycle_compare_and_evidence(self):
        # 1. 新增页渲染 9 阶段含实施/交付/维护
        new_html = webviews.render_scout_editor(self.wb, path_type="procurement")
        assert_balanced_html(self, new_html)
        for stage_key in webviews.STAGE_ORDER:
            self.assertIn(f'id="stage-{stage_key}"', new_html)
        self.assertIn("人工步骤提示", new_html)

        # 2. 通过真实表单字段创建（含自定义交接字段，无需 JSON）
        parsed = webviews.parse_scout_form(
            _form({
                "name": "英国采购回放测试",
                "path_type": "procurement",
                "source_id": "find-tender-replay",
                "source_purpose": "procurement_scouting",
                "source_replay_file": "fixtures/fts-2026-11-30.json",
                "change_note": "初版回放配置",
                "screening_fields_present": "1",
                "screening_tender_deadline_enabled": "1",
                "screening_evaluated_at": "",
                "screening_title_keywords": "",
                "coarse_pass_min": "0.5",
                "validation_quote_deadline_hours": "72",
                "implementation_entry_condition": "验证通过并签署报价单",
                "implementation_field_name": ["实施负责人", "首批交期", ""],
                "implementation_field_req": ["必填", "选填", "选填"],
            })
        )
        sc = self.wb.create_scout(
            name=parsed["name"],
            path_type=parsed["path_type"],
            config=parsed["config"],
            change_note=parsed["change_note"],
        )
        # 保存不触发运行
        self.assertEqual(self.wb.list_runs(scout_id=sc["scout_id"]), [])
        impl_cfg = sc["latest_version"]["config"]["implementation"]
        self.assertEqual(impl_cfg["entry_condition"], "验证通过并签署报价单")
        self.assertEqual(len(impl_cfg["fields"]), 2)
        self.assertEqual(impl_cfg["fields"][1]["requirement"], "选填")

        # 3. 手动运行 v1
        run_kwargs = webviews.parse_run_form(_form({"trigger_kind": "manual"}))
        run1 = self.wb.start_run(sc["scout_id"], sync=True, **run_kwargs)
        self.assertEqual(run1["status"], "succeeded")

        detail_html = webviews.render_scout_detail(self.wb, sc["scout_id"])
        assert_balanced_html(self, detail_html)
        self.assertIn("验证通过并签署报价单", detail_html)
        self.assertIn(run1["run_id"], detail_html)

        # 4. 编辑已运行版本 → 改一个标题关键词 → 保存生成 v2
        sc_after_run = self.wb.get_scout(sc["scout_id"])
        edit_html = webviews.render_scout_editor(
            self.wb, scout=sc_after_run, version=sc_after_run["latest_version"], stage="screening"
        )
        assert_balanced_html(self, edit_html)
        self.assertIn("自动生成新版本", edit_html)

        parsed_v2 = webviews.parse_scout_form(
            _form({
                "name": "英国采购回放测试",
                "path_type": "procurement",
                "source_id": "find-tender-replay",
                "source_purpose": "procurement_scouting",
                "source_replay_file": "fixtures/fts-2026-11-30.json",
                "base_version_id": sc["latest_version"]["version_id"],
                "change_note": "增加标题关键词过滤",
                "screening_fields_present": "1",
                "screening_tender_deadline_enabled": "1",
                "screening_evaluated_at": "",
                "screening_title_keywords": "Printing",
            }),
            existing_config=sc["latest_version"]["config"],
        )
        sc2, ver2 = self.wb.save_scout_version(
            sc["scout_id"],
            name=parsed_v2["name"],
            config=parsed_v2["config"],
            base_version_id=parsed_v2["base_version_id"],
            change_note=parsed_v2["change_note"],
            create_new_version=parsed_v2["create_new_version"],
        )
        self.assertEqual(ver2["version_num"], 2)

        run2 = self.wb.start_run(sc2["scout_id"], version_id=ver2["version_id"], sync=True)
        self.assertEqual(run2["status"], "succeeded")

        # 5. 运行详情、筛选与证据下钻（带 W3/W4 插槽）
        run_html = webviews.render_run_detail(self.wb, run1["run_id"], outcome_filter="pass")
        assert_balanced_html(self, run_html)
        self.assertIn("中断重试 / 幂等重跑", run_html)
        self.assertGreater(len(run1["items"]), 0)
        first_item = run1["items"][0]
        item_html = webviews.render_run_item_detail(
            self.wb,
            run1["run_id"],
            first_item["item_key"],
            assess_html='<section class="card" id="w3-slot"><h2>W3 收益评估</h2></section>',
            verify_html='<section class="card" id="w4-slot"><h2>W4 验证记录</h2></section>',
        )
        assert_balanced_html(self, item_html)
        self.assertIn("原文 sha256 校验一致", item_html)
        self.assertIn("w3-slot", item_html)
        self.assertIn("w4-slot", item_html)

        # 6. 批次差异对比
        cmp_html = webviews.render_run_compare(self.wb, run_a_id=run1["run_id"], run_b_id=run2["run_id"])
        assert_balanced_html(self, cmp_html)
        self.assertIn("初筛规则 · 标题关键词", cmp_html)
        self.assertIn("Printing", cmp_html)

        # 7. 中断重试记录展示
        retried = self.wb.retry_run(run1["run_id"], sync=True)
        retry_html = webviews.render_run_detail(self.wb, retried["run_id"])
        assert_balanced_html(self, retry_html)
        self.assertIn(run1["run_id"], retry_html)

    def test_creator_path_b_from_form_and_run(self):
        new_html = webviews.render_scout_editor(self.wb, path_type="creator")
        assert_balanced_html(self, new_html)
        self.assertIn("博主定制路径 B", new_html)

        parsed = webviews.parse_scout_form(
            _form({
                "name": "博主定制测试",
                "path_type": "creator",
                "source_id": "creator-operator-file",
                "source_purpose": "creator_scouting",
                "source_operator_file": "fixtures/m2/simulated-creator-base.json",
                "screening_fields_present": "1",
                "screening_creator_auth_gate": "1",
                "coarse_pass_min": "0.5",
                "fine_model_id": "creator_product@1.0.0",
            })
        )
        sc = self.wb.create_scout(
            name=parsed["name"],
            path_type=parsed["path_type"],
            config=parsed["config"],
        )
        run = self.wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual(run["status"], "succeeded")
        self.assertGreater(len(run["items"]), 0)
        run_html = webviews.render_run_detail(self.wb, run["run_id"])
        assert_balanced_html(self, run_html)
        self.assertIn("博主授权运营输入文件", run_html)

    def test_sources_candidate_platforms_forum_fields_and_preview(self):
        # 数据源列表 + 候选平台切换
        src_html = webviews.render_sources(self.wb, platform="amazon-sp-api")
        assert_balanced_html(self, src_html)
        self.assertIn("Find a Tender", src_html)
        self.assertIn("Shopify", src_html)
        self.assertIn("权限说明 · Amazon SP-API", src_html)
        self.assertIn("查看平台官方说明", src_html)

        # 通过按字段表单新增未适配 RSS 论坛数据源（无需 JSON）
        rss_parsed = webviews.parse_source_form(
            _form({
                "name": "未适配社区 RSS",
                "connector": "stackexchange-forum",
                "access_mode": "api",
                "endpoint_or_path": "https://example.invalid/feed.xml",
                "description": "测试待适配提示",
                "data_scope": "公开帖子",
                "usage_policy": "allowed",
                "auth_subject": "公开只读",
                "allowed_purposes": ["forum_scouting"],
                "auth_note": "仅测试未适配",
                "rate_limit_per_hour": "20",
                "forum_mode": "rss",
                "forum_site": "example",
                "forum_url": "https://example.invalid/feed.xml",
                "forum_keywords": "custom, prototype",
            })
        )
        rss_src = self.wb.create_source(**rss_parsed["create"])
        rss_detail = webviews.render_source_detail(self.wb, rss_src["source_id"])
        assert_balanced_html(self, rss_detail)
        self.assertIn("待适配", rss_detail)

        # 合成论坛数据源预览：核验 Stack Exchange 署名、许可、命中依据与原帖外链
        prev_res = self.wb.preview_source("forum-synthetic-replay", purpose="forum_scouting")
        self.assertTrue(prev_res["ok"])
        prev_html = webviews.render_source_detail(
            self.wb, "forum-synthetic-replay", preview_result=prev_res
        )
        assert_balanced_html(self, prev_html)
        self.assertIn("Stack Exchange", prev_html)
        self.assertIn("整窗命中", prev_html)
        self.assertIn("CC BY-SA", prev_html)

        # 论坛 Scout 按字段配置关键词与定时频率并运行
        f_parsed = webviews.parse_scout_form(
            _form({
                "name": "桌游论坛定制需求",
                "path_type": "procurement",
                "source_id": "forum-synthetic-replay",
                "source_purpose": "forum_scouting",
                "forum_keywords": "custom, manufacturer",
                "forum_window_days": "30",
                "forum_min_interval_seconds": "1",
                "forum_max_pages": "2",
                "forum_pagesize": "10",
                "forum_schedule_minutes": "60",
            })
        )
        f_scout = self.wb.create_scout(
            name=f_parsed["name"],
            path_type=f_parsed["path_type"],
            config=f_parsed["config"],
        )
        self.wb.set_scout_status(f_scout["scout_id"], webviews.parse_status_form(_form({"status": "enabled"})))
        f_run = self.wb.start_run(f_scout["scout_id"], trigger_kind="scheduled", sync=True)
        self.assertEqual(f_run["status"], "succeeded")
        self.assertGreater(len(f_run["items"]), 0)
        f_detail = webviews.render_scout_detail(self.wb, f_scout["scout_id"])
        assert_balanced_html(self, f_detail)
        self.assertIn("每 60 分钟", f_detail)

        # 禁止用途数据源：预览与运行页展示阻断原因
        self.wb.update_source("find-tender-replay", usage_policy="forbidden", auth_note="暂停采集中")
        blocked_prev = self.wb.preview_source("find-tender-replay")
        self.assertFalse(blocked_prev["ok"])
        blocked_html = webviews.render_source_detail(
            self.wb, "find-tender-replay", preview_result=blocked_prev
        )
        self.assertIn("预览阻断", blocked_html)
        self.assertIn("暂停采集中", blocked_html)

    def test_default_forms_pass_native_checkvalidity_without_editing_weights(self):
        """r3-01：默认权重 0.35/0.25/0.25/0.15 曾因 min=0.01 step=0.05 触发 stepMismatch，保存无反应。"""

        for path_type, source_id in (("procurement", "find-tender-replay"), ("creator", "creator-operator-file")):
            html = webviews.render_scout_editor(self.wb, path_type=path_type, source_id=source_id)
            for tag, attrs in re.findall(r"<(input)\s([^>]*)>", html):
                if 'type="number"' not in attrs:
                    continue
                a = dict(re.findall(r'([\w-]+)="([^"]*)"', attrs))
                if a.get("value", "") == "":
                    continue  # 选填字段留空原生合法
                val = float(a["value"])
                lo = float(a["min"]) if a.get("min") not in (None, "") else None
                hi = float(a["max"]) if a.get("max") not in (None, "") else None
                if lo is not None:
                    self.assertGreaterEqual(val, lo, f"{path_type} {a.get('name')} 低于 min")
                if hi is not None:
                    self.assertLessEqual(val, hi, f"{path_type} {a.get('name')} 高于 max")
                step = a.get("step", "1")
                if step != "any":
                    self.assertAlmostEqual(((val - (lo or 0)) / float(step)) % 1, 0, places=9,
                                           msg=f"{path_type} {a.get('name')}={val} 不在 step={step} 网格上")
            # 默认值不经手改，直接解析并由 workbench 校验通过
            names = re.findall(r'name="(coarse_w_\w+)" value="([^"]+)"', html)
            self.assertEqual({n for n, _ in names}, {
                "coarse_w_demand_intensity", "coarse_w_payer_identifiability",
                "coarse_w_supply_fit", "coarse_w_verify_cost",
            })
            parsed = webviews.parse_scout_form(_form({
                "name": f"默认权重 {path_type}", "path_type": path_type, "source_id": source_id,
                **{n: v for n, v in names},
            }))
            sc = self.wb.create_scout(name=parsed["name"], path_type=path_type, config=parsed["config"])
            self.assertEqual(sc["latest_version"]["config"]["coarse"]["weights"]["demand_intensity"], 0.35)

    def test_procurement_new_page_defaults_to_find_a_tender_not_forum(self):
        html = webviews.render_scout_editor(self.wb, path_type="procurement")
        selected = re.search(r'<option value="([^"]+)"[^>]*selected', html).group(1)
        self.assertEqual(selected, "find-tender-api")
        forum_html = webviews.render_scout_editor(self.wb, path_type="forum")
        self.assertIn("boardgames-stackexchange-api", re.search(r'<option value="([^"]+)"[^>]*selected', forum_html).group(0))

    def _store_with_roots(self):
        forum_workbench.register()
        return workbench.WorkbenchStore(self.tmp_dir / "wb-roots.sqlite", PROJECT_DIR, extra_roots=(self.tmp_dir,))

    def test_custom_source_prefill_uses_selected_endpoint_not_builtin_fixture(self):
        """自定义来源 A/B：新建页预填所选来源的实际端点，不静默带入内置 fixture；预览与运行指纹均核对为 A。"""

        import hashlib
        import shutil
        from unittest import mock

        # 来源下拉未选来源时默认选中创建最早的采购来源（list_sources 按 created_at、source_id 排序，created_at 是秒级时钟）。
        # 建库与新建 A/B 之间若跨过秒边界，内置的 find-tender-api 会排到 A 之前；把这两步的时钟固定在同一秒，
        # 顺序只由 source_id 决定，不取决于真实时间。
        fixed_second = "2026-01-01T00:00:00Z"
        with mock.patch.object(workbench, "utc_now", return_value=fixed_second):
            wb = self._store_with_roots()
        src_dir = self.tmp_dir / "inputs"
        src_dir.mkdir()
        # 来源 A / B：两个不同的本机 OCDS 回放包
        pkg_a = json.loads((PROJECT_DIR / "fixtures" / "fts-2026-11-30.json").read_text(encoding="utf-8"))
        pkg_b = json.loads(json.dumps(pkg_a))
        pkg_b["releases"] = pkg_b["releases"][:3]
        file_a = src_dir / "source-a.json"
        file_b = src_dir / "来源 B 空格.json"
        file_a.write_text(json.dumps(pkg_a, ensure_ascii=False), encoding="utf-8")
        file_b.write_text(json.dumps(pkg_b, ensure_ascii=False), encoding="utf-8")
        builtin = PROJECT_DIR / "fixtures" / "fts-2026-11-30.json"

        def make_source(sid, name, path):
            return wb.create_source(
                name=name, connector=find_tender.CONNECTOR, access_mode="replay_file", description=name,
                data_scope="本机测试回放包", auth_subject="随库交付的公开公告录制样本（OGL v3.0）",
                allowed_purposes=["procurement_scouting"], usage_policy="allowed", auth_note="测试",
                rate_limit_per_hour=120, endpoint_or_path=str(path),
                source_id=sid,
            )

        with mock.patch.object(workbench, "utc_now", return_value=fixed_second):
            src_a = make_source("custom-a", "自定义来源 A", file_a)
            src_b = make_source("custom-b", "自定义来源 B", file_b)
        # 来源 B 的端点含中文与空格，用于核对 URL 编码后仍能正确解析
        self.assertIn(" ", src_b["endpoint_or_path"])

        # 新建页默认（未指定来源）与显式选择 A / B：预填值均等于所选来源端点，且不含内置 fixture
        for source_id, expected in ((None, None), (src_a["source_id"], str(file_a)), (src_b["source_id"], str(file_b))):
            html = webviews.render_scout_editor(wb, path_type="procurement", source_id=source_id)
            assert_balanced_html(self, html)
            sel = re.search(r'<option value="([^"]+)"[^>]*selected', html).group(1)
            value = html_lib.unescape(re.search(r'id="f-replay-file"[^>]*value="([^"]*)"', html).group(1))
            # 按属性读取选中来源的标签，不依赖属性出现顺序（data-endpoint 可能紧跟 data-source-kind，也可能被其他属性隔开）
            tag = re.search(r'<option value="%s"[^>]*>' % sel, html).group(0)
            self.assertEqual(re.search(r'data-source-kind="([^"]*)"', tag).group(1), "replay_file")
            endpoint = html_lib.unescape(re.search(r'data-endpoint="([^"]*)"', tag).group(1))
            self.assertEqual(value, expected if expected else endpoint)
            self.assertNotIn("fixtures/fts-2026-11-30.json", value)
        self.assertIn("fixtures/fts-2026-11-30.json", str(builtin))  # 对照：内置路径确实存在但未被预填

        # 从页面表单提交（中文/空格路径原样放在表单里）→ workbench 校验后 source.replay_file 指向 A
        parsed = webviews.parse_scout_form(_form({
            "name": "来源 A 验收", "path_type": "procurement", "source_id": "custom-a",
            "source_purpose": "procurement_scouting", "source_replay_file": str(file_a),
            "screening_fields_present": "1", "screening_tender_deadline_enabled": "1",
        }))
        scout = wb.create_scout(name=parsed["name"], path_type="procurement", config=parsed["config"])
        self.assertEqual(scout["latest_version"]["config"]["source"]["replay_file"], str(file_a))

        # 留空提交 → 继承来源端点（同样落到 A，而不是内置 fixture）
        parsed_blank = webviews.parse_scout_form(_form({
            "name": "来源 A 留空继承", "path_type": "procurement", "source_id": "custom-a",
            "source_purpose": "procurement_scouting", "source_replay_file": "",
            "screening_fields_present": "1", "screening_tender_deadline_enabled": "1",
        }))
        scout_blank = wb.create_scout(name="来源 A 留空继承", path_type="procurement", config=parsed_blank["config"])
        self.assertEqual(scout_blank["latest_version"]["config"]["source"]["replay_file"], str(file_a))

        # 预览：不传 file_override → 读来源 A；指纹（条数与首条标识）与 A 文件一致，且与 B 不同
        prev = wb.preview_source("custom-a", **webviews.parse_preview_form({"purpose": ["procurement_scouting"], "file_override": [""]}))
        self.assertTrue(prev["ok"])
        self.assertEqual(prev["preview"]["total"], len(pkg_a["releases"]))
        self.assertEqual(prev["preview"]["source_ref"], str(file_a))
        prev_b = wb.preview_source("custom-b", **webviews.parse_preview_form({"purpose": ["procurement_scouting"], "file_override": [""]}))
        self.assertEqual(prev_b["preview"]["total"], 3)
        prev_html = webviews.render_source_detail(wb, "custom-a", preview_result=prev)
        assert_balanced_html(self, prev_html)

        # 运行：input_ref / input_sha256 等于来源 A 文件；B 的 Scout 指纹不同；内置 fixture 指纹不等于 A
        sha = lambda path: hashlib.sha256(Path(path).read_bytes()).hexdigest()
        run = wb.start_run(scout["scout_id"], **webviews.parse_run_form({"trigger_kind": ["manual"]}), sync=True)
        self.assertEqual(run["status"], "succeeded")
        self.assertEqual(run["input_ref"], str(file_a))
        self.assertEqual(run["input_sha256"], sha(file_a))
        self.assertNotEqual(run["input_sha256"], sha(builtin))

        parsed_b = webviews.parse_scout_form(_form({
            "name": "来源 B 验收", "path_type": "procurement", "source_id": "custom-b",
            "source_purpose": "procurement_scouting", "source_replay_file": src_b["endpoint_or_path"],
            "screening_fields_present": "1", "screening_tender_deadline_enabled": "1",
        }))
        scout_b = wb.create_scout(name="来源 B 验收", path_type="procurement", config=parsed_b["config"])
        run_b = wb.start_run(scout_b["scout_id"], trigger_kind="manual", sync=True)
        self.assertEqual(run_b["status"], "succeeded")
        self.assertEqual(run_b["input_ref"], src_b["endpoint_or_path"])
        self.assertEqual(run_b["input_sha256"], sha(file_b))
        run_html = webviews.render_run_detail(wb, run_b["run_id"])
        assert_balanced_html(self, run_html)
        self.assertIn("来源 B 空格.json", run_html)

    def test_custom_operator_source_prefill_and_fingerprint(self):
        """博主路径：两个本机运营输入来源，新建页预填所选来源文件，运行指纹为所选文件。"""

        import hashlib

        wb = self._store_with_roots()
        base = PROJECT_DIR / "fixtures" / "m2" / "simulated-creator-base.json"
        restock = PROJECT_DIR / "fixtures" / "m2" / "simulated-creator-restock.json"
        self.assertNotEqual(hashlib.sha256(base.read_bytes()).hexdigest(), hashlib.sha256(restock.read_bytes()).hexdigest())
        for sid, path in (("creator-a", base), ("creator-b", restock)):
            wb.create_source(
                name=f"博主输入 {sid}", connector=cfg_mod.OPERATOR_CONNECTOR, access_mode="operator_file", description="测试",
                data_scope="博主授权记录", auth_subject="运营维护的逐条授权出处记录", allowed_purposes=["creator_scouting"],
                usage_policy="allowed", auth_note="测试", rate_limit_per_hour=120,
                endpoint_or_path=str(path.relative_to(PROJECT_DIR)), source_id=sid,
            )
        for sid, path in (("creator-a", base), ("creator-b", restock)):
            html = webviews.render_scout_editor(wb, path_type="creator", source_id=sid)
            assert_balanced_html(self, html)
            value = re.search(r'id="f-op-file"[^>]*value="([^"]*)"', html).group(1)
            self.assertEqual(value, str(path.relative_to(PROJECT_DIR)))
        parsed = webviews.parse_scout_form(_form({
            "name": "博主来源 B", "path_type": "creator", "source_id": "creator-b",
            "source_purpose": "creator_scouting", "source_operator_file": str(restock.relative_to(PROJECT_DIR)),
            "screening_fields_present": "1", "screening_creator_auth_gate": "1",
        }))
        scout = wb.create_scout(name="博主来源 B", path_type="creator", config=parsed["config"])
        run = wb.start_run(scout["scout_id"], trigger_kind="manual", sync=True)
        self.assertEqual(run["status"], "succeeded")
        self.assertEqual(run["input_ref"], str(restock.relative_to(PROJECT_DIR)))
        self.assertEqual(run["input_sha256"], hashlib.sha256(restock.read_bytes()).hexdigest())

    def test_xss_escaping_and_unsafe_url_blocked(self):
        sc = self.wb.create_scout(
            name='<script>alert(1)</script>测试',
            path_type="procurement",
            config=workbench.default_scout_config("procurement", "find-tender-replay"),
        )
        html = webviews.render_overview(self.wb)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertEqual(webviews.safe_external_url("javascript:alert(1)"), "")
        self.assertEqual(webviews.safe_external_url("https://example.com/a"), "https://example.com/a")

    def test_runs_section_keeps_legacy_batches_unmodified(self):
        legacy_html = '<section class="card" id="legacy"><h2>冻结历史批次</h2></section>'
        page = webviews.render_runs_page(self.wb, legacy_batches_html=legacy_html)
        assert_balanced_html(self, page)
        self.assertIn('id="legacy"', page)
        self.assertIn("历史批次未核实 Scout 归属时保持独立展示", page)

    def test_forum_preview_and_item_show_author_license_link_and_source(self):
        """论坛：预览行与商机页按可用字段显示作者、许可、原帖链接与 Stack Exchange 来源；无署名只记未知作者。"""

        self.assertIn("Stack Exchange", forum_workbench.ATTRIBUTION)
        prev = self.wb.preview_source("forum-synthetic-replay", purpose="forum_scouting")
        self.assertTrue(prev["ok"])
        items = prev["preview"]["items"]
        named = [it for it in items if it.get("author_name")]
        self.assertTrue(named)
        self.assertTrue(all(it.get("content_license") for it in items))
        self.assertIn("CC BY-SA 4.0", {it["content_license"] for it in items})
        prev_html = webviews.render_source_detail(self.wb, "forum-synthetic-replay", preview_result=prev)
        assert_balanced_html(self, prev_html)
        table = prev_html[prev_html.index('<table><thead><tr><th>帖子标题（原帖链接）</th>'):]
        table = table[: table.index("</table>")]
        for it in items:
            if it.get("author_name"):
                self.assertIn(f'rel="noopener noreferrer">{it["author_name"]}</a>' if it.get("author_link") else f'<td>{it["author_name"]}</td>', table)
            self.assertIn(it["content_license"], table)
            self.assertIn(f'href="{it["url"]}"', table)
        self.assertIn("来源：Stack Exchange", prev_html)  # attribution 行
        self.assertNotIn("（未署名）", table)

        # 运行条目：商机页显示署名 / 许可 / 来源 / 原帖链接
        parsed = webviews.parse_scout_form(_form({
            "name": "论坛署名", "path_type": "procurement", "source_id": "forum-synthetic-replay",
            "source_purpose": "forum_scouting", "forum_keywords": "custom, manufacturer",
        }))
        sc = self.wb.create_scout(name="论坛署名", path_type="procurement", config=parsed["config"])
        self.wb.set_scout_status(sc["scout_id"], "enabled")
        run = self.wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual(run["status"], "succeeded")
        self.assertGreater(len(run["items"]), 0)
        item = run["items"][0]
        self.assertTrue(item.get("author_name") and item.get("content_license"))
        item_html = webviews.render_run_item_detail(self.wb, run["run_id"], item["item_key"])
        assert_balanced_html(self, item_html)
        self.assertIn(f'<dt>帖子来源</dt><dd>来源：Stack Exchange</dd>', item_html)
        self.assertIn(f'<dt>作者署名</dt><dd><a href="{item["author_link"]}"', item_html)
        self.assertIn(f'<dt>内容许可</dt><dd>{item["content_license"]}</dd>', item_html)
        self.assertIn(f'href="{item["notice_url"]}"', item_html)
        self.assertIn("查看已核验原文</summary>", item_html)

        # 没有署名信息：只记未知作者，不借用买家字段、不编造
        pairs = webviews.forum_attribution_pairs(run, {"author_name": "", "author_link": "", "content_license": ""})
        self.assertIn(("作者署名", '<span class="sub">未知作者</span>'), pairs)
        self.assertIn(("内容许可", "未提供"), pairs)
        self.assertEqual(webviews.forum_attribution_pairs({"connector": "find_tender"}, item), [])
        self.assertIn("作者主页（未提供署名）", webviews.forum_author_html({"author_link": "https://example.invalid/u/1"}))

class MountedHttpFlowTests(unittest.TestCase):
    """验证按 WEB-PLAN 契约挂载到本机回环 HTTP 服务后，GET/POST/303/400 全链路工作。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        forum_workbench.register()
        self.wb = workbench.WorkbenchStore(self.tmp_dir / "workbench.sqlite", PROJECT_DIR)
        forum_workbench.ensure_sources(self.wb)

        wb = self.wb
        static_dir = PROJECT_DIR / "pigsy_scout" / "webstatic"

        class MountHandler(BaseHTTPRequestHandler):
            def _send(self, status: int, ctype: str, body: bytes, location: str = ""):
                self.send_response(status)
                if location:
                    self.send_header("Location", location)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def do_GET(self):
                parts = urlsplit(self.path)
                qs = parse_qs(parts.query, keep_blank_values=True)
                p = parts.path
                if p == "/static/app.css":
                    return self._send(200, "text/css; charset=utf-8", (static_dir / "app.css").read_bytes())
                if p == "/static/app.js":
                    return self._send(200, "application/javascript; charset=utf-8", (static_dir / "app.js").read_bytes())
                if p == "/static/boar.png":
                    return self._send(200, "image/png", (static_dir / "boar.png").read_bytes())
                if p in ("/", "/scouts"):
                    html = webviews.render_overview(
                        wb,
                        days=int(qs.get("days", ["30"])[0]),
                        query=qs.get("q", [""])[0],
                        status_filter=qs.get("status", [""])[0],
                        path_filter=qs.get("path_type", [""])[0],
                    )
                    return self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
                if p == "/scouts/new":
                    html = webviews.render_scout_editor(wb, path_type=qs.get("path_type", ["procurement"])[0])
                    return self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
                if p.startswith("/scouts/") and p.endswith("/edit"):
                    sid = p.split("/")[2]
                    sc = wb.get_scout(sid)
                    ver = wb.get_version(qs["base"][0]) if "base" in qs else sc["latest_version"]
                    html = webviews.render_scout_editor(wb, scout=sc, version=ver)
                    return self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
                if p.startswith("/scouts/"):
                    sid = p.split("/")[2]
                    html = webviews.render_scout_detail(wb, sid, version_id=qs.get("version", [None])[0])
                    return self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
                if p == "/sources":
                    html = webviews.render_sources(wb, platform=qs.get("platform", [""])[0])
                    return self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
                if p.startswith("/sources/"):
                    sid = p.split("/")[2]
                    html = webviews.render_source_detail(wb, sid)
                    return self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
                if p == "/batches":
                    html = webviews.render_runs_page(wb)
                    return self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
                if p == "/runs/compare":
                    html = webviews.render_run_compare(
                        wb, run_a_id=qs.get("run_a", [""])[0], run_b_id=qs.get("run_b", [""])[0]
                    )
                    return self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
                if p.startswith("/runs/") and "/items/" in p:
                    _, _, rid, _, raw_key = p.split("/", 4)
                    html = webviews.render_run_item_detail(wb, rid, unquote(raw_key))
                    return self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
                if p.startswith("/runs/"):
                    rid = p.split("/")[2]
                    html = webviews.render_run_detail(wb, rid, outcome_filter=qs.get("outcome", [""])[0])
                    return self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
                return self._send(404, "text/plain; charset=utf-8", b"not found")

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length).decode("utf-8")
                form = parse_qs(raw, keep_blank_values=True)
                p = urlsplit(self.path).path
                try:
                    if p == "/scouts":
                        parsed = webviews.parse_scout_form(form)
                        sc = wb.create_scout(
                            name=parsed["name"],
                            path_type=parsed["path_type"],
                            config=parsed["config"],
                            change_note=parsed["change_note"],
                        )
                        return self._send(303, "text/plain; charset=utf-8", b"", location=f"/scouts/{sc['scout_id']}")
                    if p.startswith("/scouts/") and p.endswith("/run"):
                        sid = p.split("/")[2]
                        r = wb.start_run(sid, sync=True, **webviews.parse_run_form(form))
                        return self._send(303, "text/plain; charset=utf-8", b"", location=f"/runs/{r['run_id']}")
                    if p.startswith("/sources/") and p.endswith("/preview"):
                        sid = p.split("/")[2]
                        res = wb.preview_source(sid, **webviews.parse_preview_form(form))
                        html = webviews.render_source_detail(wb, sid, preview_result=res, preview_form=form)
                        return self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
                except workbench.WorkbenchError as exc:
                    if p == "/scouts":
                        html = webviews.render_scout_editor(wb, form_values=form, error=str(exc))
                        return self._send(400, "text/html; charset=utf-8", html.encode("utf-8"))
                    return self._send(400, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
                return self._send(404, "text/plain; charset=utf-8", b"not found")

            def log_message(self, format, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), MountHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()

    def _url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def test_post_create_run_preview_and_400_echo(self):
        # 1. 静态资源 200
        for static_path in ("/static/app.css", "/static/app.js", "/static/boar.png"):
            with urllib.request.urlopen(self._url(static_path)) as resp:
                self.assertEqual(resp.status, 200)
                self.assertGreater(len(resp.read()), 0)

        # 2. 空名称提交返回 400 且回显错误
        bad_body = urlencode({"name": "", "path_type": "procurement", "source_id": "find-tender-replay"}).encode()
        req = urllib.request.Request(self._url("/scouts"), data=bad_body, method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req)
        try:
            self.assertEqual(ctx.exception.code, 400)
            err_html = ctx.exception.read().decode("utf-8")
            self.assertIn("Scout 名称不能为空", err_html)
        finally:
            ctx.exception.close()

        # 3. 正常提交创建 Scout → 跟随 303 到详情页
        ok_body = urlencode({
            "name": "HTTP 端到端采购",
            "path_type": "procurement",
            "source_id": "find-tender-replay",
            "source_purpose": "procurement_scouting",
            "source_replay_file": "fixtures/fts-2026-11-30.json",
            "screening_fields_present": "1",
            "screening_tender_deadline_enabled": "1",
        }).encode()
        req2 = urllib.request.Request(self._url("/scouts"), data=ok_body, method="POST")
        with urllib.request.urlopen(req2) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("/scouts/scout-", resp.url)
            detail = resp.read().decode("utf-8")
            self.assertIn("HTTP 端到端采购", detail)
            scout_id = resp.url.rsplit("/", 1)[-1]

        # 4. 触发运行 → 跟随 303 到运行详情页
        run_req = urllib.request.Request(
            self._url(f"/scouts/{scout_id}/run"),
            data=urlencode({"trigger_kind": "manual"}).encode(),
            method="POST",
        )
        with urllib.request.urlopen(run_req) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("/runs/run-", resp.url)
            run_html = resp.read().decode("utf-8")
            self.assertIn("已完成", run_html)

        # 5. 论坛数据源预览 POST
        prev_req = urllib.request.Request(
            self._url("/sources/forum-synthetic-replay/preview"),
            data=urlencode({"purpose": "forum_scouting"}).encode(),
            method="POST",
        )
        with urllib.request.urlopen(prev_req) as resp:
            self.assertEqual(resp.status, 200)
            prev_html = resp.read().decode("utf-8")
            self.assertIn("Stack Exchange", prev_html)


class MainlineMountedTests(unittest.TestCase):
    """经主线 web.open_server() 真实挂载（含 W3/W4/论坛扩展）：验证 webviews 被委托且 W1 历史页不退化。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        from pigsy_scout import web

        self.web = web
        # 隔离工作台库 + 回放演示样本根目录（不触碰 data/ops-* 与正式工作台库）
        self.server, self.store = web.open_server(
            0, PROJECT_DIR, replay=True, workbench_db=self.tmp_dir / "wb-mainline.sqlite"
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()

    def _url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def _get(self, path: str) -> tuple[int, str, dict]:
        req = urllib.request.Request(self._url(path), headers={"Host": f"127.0.0.1:{self.port}"})
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.read().decode("utf-8"), dict(resp.headers)

    def _post(self, path: str, form: dict) -> tuple[int, str, str]:
        body = urlencode(form, doseq=True).encode("utf-8")
        req = urllib.request.Request(
            self._url(path), data=body, method="POST",
            headers={"Host": f"127.0.0.1:{self.port}", "Origin": f"http://127.0.0.1:{self.port}"},
        )
        try:
            resp = urllib.request.urlopen(req)
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, exc.read().decode("utf-8"), exc.headers.get("Location", "")
            finally:
                exc.close()
        with resp:
            return resp.status, resp.read().decode("utf-8"), resp.url

    def test_creator_discovery_demo_page_and_nav_over_real_http(self):
        # 真实进程路由：GET 扩展处理器按 (app, groups, query, form) 四参调用；演示页曾 404（未注册）与 500（参数个数不符）
        status, html, _ = self._get("/creator-discovery")
        self.assertEqual(status, 200)
        assert_balanced_html(self, html)
        self.assertIn("生产接入受阻", html)
        self.assertIn('class="tab is-active" href="/creator-discovery"', html)
        match = re.search(r'href="(/scouts/new\?path_type=creator[^"]*preset=diy-us[^"]*)"', html)
        self.assertIsNotNone(match, "演示页应给出预填新建入口")
        entry_status, entry_html, _ = self._get(match.group(1).replace("&", "&"))
        self.assertEqual(entry_status, 200)
        self.assertIn('id="creator-discovery-box"', entry_html)
        self.assertIn('formaction="/scouts/preview-creator"', entry_html)  # 原生表单提交的预览入口
        list_status, list_html, _ = self._get("/scouts")
        self.assertEqual(list_status, 200)
        self.assertIn('href="/creator-discovery"', list_html)  # 顶部导航在普通页面同样可达
        # 数据源详情页（授权 / 撤回的入口；无表单回显时 form_values 为 None）曾 500
        src_status, src_html, _ = self._get("/sources/creator-discovery-simulated")
        self.assertEqual(src_status, 200)
        assert_balanced_html(self, src_html)
        self.assertIn('id="discovery-source-box"', src_html)
        self.assertIn('name="field_permissions" value="audience_gender"', src_html)
        self.assertIn('name="field_permissions" value="creator_location" checked', src_html)

    def test_mainline_delegates_to_webviews_and_w1_unchanged(self):
        # 首页：由 webviews.render_overview 渲染（含五项 KPI 与新增按钮），顶栏含野猪标志与三项导航
        status, html, _ = self._get("/scouts")
        self.assertEqual(status, 200)
        assert_balanced_html(self, html)
        self.assertIn('id="overview-metrics"', html)
        self.assertIn('id="scout-list"', html)
        self.assertIn("/static/boar.png", html)
        self.assertIn('href="/sources"', html)
        self.assertIn('href="/batches"', html)
        # 无 W4 验证记录时有效商机与通过验证仍为空值「—」而非示例数字
        self.assertNotIn("示例数据", html)

        # W1 历史冻结批次页：样式选择器与 data-batch-row 等既有断言保持不变
        status, batches_html, _ = self._get("/batches")
        self.assertEqual(status, 200)
        assert_balanced_html(self, batches_html)
        self.assertIn('data-batch-row="web-demo"', batches_html)
        self.assertIn('id="workbench-runs"', batches_html)
        self.assertIn("/static/app.css", batches_html)

        # 候选平台、新增页、来源页均可渲染且标签平衡
        for path in ("/sources?platform=shopify", "/sources/new", "/scouts/new", "/scouts/new?path_type=creator",
                     "/scouts/new?path_type=forum", "/runs/compare", "/runs"):
            status, page_html, _ = self._get(path)
            self.assertEqual(status, 200, path)
            assert_balanced_html(self, page_html)

        # 历史批次 POST 仍 405
        status, _, _ = self._post("/batches", {"x": "1"})
        self.assertEqual(status, 405)

    def test_mainline_post_flow_create_run_compare_retry_preview(self):
        # 1. 新增采购 Scout（回放数据源）→ 303 → 详情
        status, body, loc = self._post("/scouts", {
            "name": "主线挂载采购回放",
            "path_type": "procurement",
            "source_id": "find-tender-replay",
            "source_purpose": "procurement_scouting",
            "source_replay_file": "fixtures/fts-2026-11-30.json",
            "screening_fields_present": "1",
            "screening_tender_deadline_enabled": "1",
            "coarse_pass_min": "0.5",
            "validation_quote_deadline_hours": "72",
            "implementation_entry_condition": "验证通过并确认实施范围",
            "implementation_field_name": ["负责人", "实施范围"],
            "implementation_field_req": ["必填", "必填"],
        })
        self.assertEqual(status, 200)  # urllib 跟随 303 后的最终页
        self.assertIn("/scouts/scout-", loc)
        self.assertIn("主线挂载采购回放", body)
        self.assertIn("Scout 已保存为草稿", body)
        scout_id = loc.split("/scouts/")[1].split("?")[0]

        # 2. 空名称 → 400 回显
        status, err_html, _ = self._post("/scouts", {"name": "", "path_type": "procurement", "source_id": "find-tender-replay"})
        self.assertEqual(status, 400)
        self.assertIn("Scout 名称不能为空", err_html)

        # 3. 启用 → 运行（异步）→ 轮询详情页直至完成
        status, _, _ = self._post(f"/scouts/{scout_id}/status", {"status": "enabled"})
        self.assertEqual(status, 200)
        status, _, run_loc = self._post(f"/scouts/{scout_id}/run", {"trigger_kind": "manual"})
        self.assertIn("/runs/run-", run_loc)
        run_id = run_loc.split("/runs/")[1].split("?")[0]
        run_html = ""
        for _ in range(60):
            status, run_html, _ = self._get(f"/runs/{run_id}")
            if "已完成" in run_html or "运行失败" in run_html or "授权阻断" in run_html:
                break
            time.sleep(0.25)
        self.assertIn("已完成", run_html)
        self.assertIn("中断重试", run_html)

        # 4. 筛选：结论=通过 & 搜索
        status, filtered, _ = self._get(f"/runs/{run_id}?outcome=pass&q=")
        self.assertEqual(status, 200)
        self.assertIn('name="outcome"', filtered)

        # 5. 证据下钻（含 W3 插槽）
        m = re.search(r'href="(/runs/' + re.escape(run_id) + r'/items/[^"]+)"', run_html)
        self.assertIsNotNone(m, "运行页应有条目详情链接")
        status, item_html, _ = self._get(m.group(1))
        self.assertEqual(status, 200)
        assert_balanced_html(self, item_html)
        self.assertIn("当批冻结证据", item_html)
        self.assertIn("/follow", item_html)

        # 6. 中断重试 → 新运行记录，重试来源指向原运行
        status, _, retry_loc = self._post(f"/runs/{run_id}/retry", {})
        retry_id = retry_loc.split("/runs/")[1].split("?")[0]
        self.assertNotEqual(retry_id, run_id)
        status, retry_html, _ = self._get(f"/runs/{retry_id}")
        self.assertIn(run_id, retry_html)

        # 7. 编辑保存新版本（已运行版本不可覆盖）
        status, edit_html, _ = self._get(f"/scouts/{scout_id}/edit")
        self.assertIn("自动生成新版本", edit_html)
        m_ver = re.search(r'name="base_version_id" value="([^"]+)"', edit_html)
        status, _, ver_loc = self._post(f"/scouts/{scout_id}/versions", {
            "name": "主线挂载采购回放",
            "path_type": "procurement",
            "source_id": "find-tender-replay",
            "source_purpose": "procurement_scouting",
            "source_replay_file": "fixtures/fts-2026-11-30.json",
            "base_version_id": m_ver.group(1),
            "change_note": "加标题关键词",
            "screening_fields_present": "1",
            "screening_tender_deadline_enabled": "1",
            "screening_title_keywords": "printing",
        })
        self.assertEqual(status, 200)
        self.assertIn("配置已保存", unquote(ver_loc))
        self.assertIn("scout-", ver_loc)

        # 8. 批次差异对比
        status, cmp_html, _ = self._get(f"/runs/compare?run_a={run_id}&run_b={retry_id}")
        self.assertEqual(status, 200)
        assert_balanced_html(self, cmp_html)
        self.assertIn("差异解释", cmp_html)

        # 9. 论坛来源预览（合成回放，不触网）
        status, prev_html, _ = self._post("/sources/forum-synthetic-replay/preview", {"purpose": "forum_scouting"})
        self.assertEqual(status, 200)
        self.assertIn("Stack Exchange", prev_html)
        self.assertIn("CC BY-SA", prev_html)

    def _overview_mode_facts(self, page_html: str) -> dict:
        return {
            "badge": re.search(r'<h2>数据概览</h2>\s*<span class="badge[^"]*">([^<]*)</span>', page_html).group(1),
            "selected": re.search(r'id="overview-mode"[^>]*>.*?<option value="([^"]+)" selected', page_html, re.S).group(1),
            "selected_label": re.search(r'id="overview-mode"[^>]*>.*?<option value="[^"]+" selected>([^<]*)</option>', page_html, re.S).group(1),
            "drill_modes": sorted(set(re.findall(r"/overview/drilldown/\w+\?mode=([a-z]+)", page_html))),
            "hidden_modes": sorted(set(re.findall(r'name="mode" value="([a-z]+)"', page_html))),
            "form_action": re.search(r'<form class="inline-form" method="get" action="([^"]+)">\s*<select id="overview-mode"', page_html).group(1),
        }

    def test_overview_mode_is_consistent_and_switches_both_ways(self):
        """r2-01：徽标、下拉选中项、下钻链接与隐藏域必须同为一个实际生效 mode；两态切换后各自核对。"""

        # 先造一条模拟（回放）运行，使模拟口径有数、运营口径无来源
        status, _, loc = self._post("/scouts", {
            "name": "口径对照", "path_type": "procurement", "source_id": "find-tender-replay",
            "source_purpose": "procurement_scouting", "screening_fields_present": "1", "screening_tender_deadline_enabled": "1",
        })
        self.assertEqual(status, 200)
        scout_id = re.search(r"/scouts/(scout-[0-9a-f]+)", loc).group(1)
        self._post(f"/scouts/{scout_id}/status", {"status": "enabled"})
        _, _, run_loc = self._post(f"/scouts/{scout_id}/run", {"trigger_kind": "manual"})
        run_id = re.search(r"/runs/(run-[0-9a-f]+)", run_loc).group(1)
        for _ in range(60):
            if "已完成" in self._get(f"/runs/{run_id}")[1]:
                break
            time.sleep(0.25)
        # 本服务以 replay 启动：主线 default_mode=simulated，不传 mode 时全部应为 simulated
        facts = self._overview_mode_facts(self._get("/scouts")[1])
        self.assertEqual(facts["badge"], "演示 / 模拟数据")
        self.assertEqual(facts["selected"], "simulated")
        self.assertEqual(facts["drill_modes"], ["simulated"])
        self.assertEqual(facts["hidden_modes"], ["simulated"])
        self.assertEqual(facts["form_action"], "/overview")
        self.assertNotIn("真实运营", self._get("/scouts")[1])
        # 显式切到 operational：徽标、选中项、下钻、隐藏域一并切换，下拉文字与徽标同措辞
        facts_op = self._overview_mode_facts(self._get("/scouts?mode=operational")[1])
        self.assertEqual(facts_op["badge"], "运营数据")
        self.assertEqual(facts_op["selected"], "operational")
        self.assertEqual(facts_op["selected_label"], "运营数据")
        self.assertEqual(facts_op["drill_modes"], ["operational"])
        self.assertEqual(facts_op["hidden_modes"], ["operational"])
        # 再切回 simulated
        facts_sim = self._overview_mode_facts(self._get("/scouts?mode=simulated")[1])
        self.assertEqual(facts_sim["badge"], "演示 / 模拟数据")
        self.assertEqual(facts_sim["drill_modes"], ["simulated"])
        # 列表每行与面板同口径：纯回放库在运营口径下面板五项为 0、每行发现/有效/通过均为 0，
        # 不得回退到模拟运行的历史 discovered_count；切回模拟口径显示实际模拟数。
        def rows(page):
            return {m.group(1): re.findall(r'<td class="num">([^<]*)</td>', m.group(2))
                    for m in re.finditer(r'<tr data-scout-row="([^"]+)">(.*?)</tr>', page, re.S)}
        op_page = self._get("/scouts?mode=operational")[1]
        self.assertEqual(re.findall(r'class="kpi-num[^"]*">([^<]*)<', op_page), ["0", "0", "0", "0", "0"])
        sim_page = self._get("/scouts?mode=simulated")[1]
        self.assertEqual(re.findall(r'class="kpi-num[^"]*">([^<]*)<', sim_page), ["1", "1", "10", "0", "0"])
        op_rows, sim_rows = rows(op_page), rows(sim_page)
        self.assertEqual(set(op_rows), set(sim_rows))  # 两种口径都保留全部 Scout 可查
        self.assertEqual(op_rows[scout_id], ["0", "0", "0"])
        self.assertEqual(sim_rows[scout_id], ["10", "0", "0"])
        # 未接入验证记录：面板后两项与每行三项均记未知「—」，而不是 0 或历史数
        plain = webviews.render_overview(self.server.app.workbench, metrics=None)
        self.assertIn("kpi-num is-empty", plain)
        self.assertEqual(rows(plain)[scout_id], ["—", "—", "—"])

        # 运营可理解的措辞：界面不出现内部代号「W4」
        for path in ("/scouts", "/scouts?mode=operational"):
            self.assertNotIn("W4 验证记录", self._get(path)[1])

    def test_real_forms_encoded_params_and_value_echo(self):
        """真实表单（application/x-www-form-urlencoded，含中文、空格、& = + %）核对编码参数与已填值回显。"""

        # 1. 新增来源：名称/描述含特殊字符，端点含中文与空格 → 303 Location 百分号编码 → 详情页原样回显
        special = "来源 A&B = +100% 中文"
        status, body, loc = self._post("/sources", {
            "name": special, "connector": find_tender.CONNECTOR, "access_mode": "replay_file",
            "endpoint_or_path": "fixtures/fts-2026-11-30.json", "description": "描述 & 描述 = 1+1",
            "data_scope": "范围", "auth_subject": "OGL v3.0", "allowed_purposes": ["procurement_scouting"],
            "usage_policy": "allowed", "auth_note": "备注 %20 & +", "rate_limit_per_hour": "60",
        })
        self.assertEqual(status, 200)
        self.assertIn("?notice=%E6%95%B0", loc)  # 303 Location 中的中文提示已百分号编码
        src_id = unquote(loc).split("/sources/")[1].split("?")[0]
        self.assertRegex(src_id, r"^src-[0-9a-f]+$")
        # 来源 ID 本身按原样编码进路径；再次以百分号编码形式请求也应 200
        status, _, _ = self._get("/sources/" + quote(src_id, safe=""))
        self.assertEqual(status, 200)
        status, detail, _ = self._get(f"/sources/{quote(src_id, safe='')}")
        self.assertEqual(status, 200)
        self.assertIn("来源 A&amp;B = +100% 中文", detail)
        self.assertIn("备注 %20 &amp; +", detail)
        self.assertIn("备注 %20 &amp; +", detail)
        self.assertIn('name="description" value="描述 &amp; 描述 = 1+1"', detail)
        self.assertIn('id="es-endpoint" type="text" name="endpoint_or_path" required value="fixtures/fts-2026-11-30.json"', detail)
        self.assertIn('id="p-file" type="text" name="file_override" value="fixtures/fts-2026-11-30.json"', detail)

        # 2. 非法频率上限 → 400，已填值全部原样回显
        status, err, _ = self._post(f"/sources/{src_id}", {
            "name": special, "connector": find_tender.CONNECTOR, "access_mode": "replay_file",
            "endpoint_or_path": "fixtures/fts-2026-11-30.json", "description": "描述 & 描述 = 1+1",
            "auth_subject": "OGL v3.0", "allowed_purposes": ["procurement_scouting"], "usage_policy": "allowed",
            "auth_note": "备注 %20 & +", "rate_limit_per_hour": "abc",
        })
        self.assertEqual(status, 400)
        self.assertRegex(err, r'id="es-name"[^>]*value="来源 A&amp;B = \+100% 中文"')
        self.assertRegex(err, r'id="es-desc"[^>]*value="描述 &amp; 描述 = 1\+1"')
        self.assertRegex(err, r'id="es-rate"[^>]*value="abc"')
        self.assertRegex(err, r'id="es-note"[^>]*>备注 %20 &amp; \+</textarea>')
        self.assertIn('value="procurement_scouting" checked', err)

        # 3. 用该来源新建 Scout，表单含特殊字符名称与文件路径 → 详情与编辑页回显
        status, body, loc = self._post("/scouts", {
            "name": "采购 A&B +100%", "path_type": "procurement", "source_id": src_id,
            "source_purpose": "procurement_scouting", "source_replay_file": "fixtures/fts-2026-11-30.json",
            "screening_fields_present": "1", "screening_tender_deadline_enabled": "1",
            "implementation_entry_condition": "验证通过 & 确认范围 = 100%",
            "implementation_field_name": ["负责人", "范围 & 数量"],
            "implementation_field_req": ["必填", "选填"],
        })
        self.assertEqual(status, 200)
        scout_id = re.search(r"/scouts/(scout-[0-9a-f]+)", loc).group(1)
        self.assertIn("采购 A&amp;B +100%", body)
        self.assertIn("验证通过 &amp; 确认范围 = 100%", body)
        status, edit, _ = self._get(f"/scouts/{scout_id}/edit?stage=implementation")
        self.assertEqual(status, 200)
        self.assertRegex(edit, r'id="f-scout-name"[^>]*value="采购 A&amp;B \+100%"')
        self.assertRegex(edit, r'id="f-implementation-cond"[^>]*value="验证通过 &amp; 确认范围 = 100%"')
        self.assertRegex(edit, r'name="implementation_field_name" value="负责人"')
        self.assertRegex(edit, r'name="implementation_field_name" value="范围 &amp; 数量"')
        self.assertIn('<option value="选填" selected>选填</option>', edit)

        # 4. 运行 → 运行页筛选参数（中文关键词、结论）编码正确；条目键含 | 与 / 时 URL 正确编码并可打开
        self._post(f"/scouts/{scout_id}/status", {"status": "enabled"})
        status, _, run_loc = self._post(f"/scouts/{scout_id}/run", {"trigger_kind": "manual"})
        run_id = re.search(r"/runs/(run-[0-9a-f]+)", run_loc).group(1)
        run_html = ""
        for _ in range(60):
            run_html = self._get(f"/runs/{run_id}")[1]
            if "已完成" in run_html or "运行失败" in run_html or "授权阻断" in run_html:
                break
            time.sleep(0.25)
        self.assertIn("已完成", run_html)
        hrefs = re.findall(r'href="(/runs/%s/items/[^"]+)"' % re.escape(run_id), run_html)
        self.assertTrue(hrefs)
        self.assertIn("%7C", hrefs[0])  # item_key 中的 | 已百分号编码
        status, item, _ = self._get(hrefs[0])
        self.assertEqual(status, 200)
        assert_balanced_html(self, item)
        self.assertIn("当批冻结证据", item)
        self.assertIn("/follow", item)
        q = quote("印刷 & 包装", safe="")
        status, filtered, _ = self._get(f"/runs/{run_id}?outcome=pass&q={q}")
        self.assertEqual(status, 200)
        self.assertIn('value="印刷 &amp; 包装"', filtered)
        self.assertIn('name="outcome"', filtered)
        # 5. 重试来源与差异对比页的运行 ID 参数
        status, _, retry_loc = self._post(f"/runs/{run_id}/retry", {})
        retry_id = re.search(r"/runs/(run-[0-9a-f]+)", retry_loc).group(1)
        status, cmp_html, _ = self._get(f"/runs/compare?run_a={run_id}&run_b={retry_id}")
        self.assertEqual(status, 200)
        self.assertIn(f'value="{run_id}" selected', cmp_html)

    def test_run_item_links_assess_css_and_keeps_csp_with_business_names(self):
        """r3-10：含收益区块的商机页链入 /static/webassess.css；样式表可取且 CSP 不变；界面只用业务名称。"""

        status, _, loc = self._post("/scouts", {
            "name": "r3-10 样式", "path_type": "procurement", "source_id": "find-tender-replay",
            "source_purpose": "procurement_scouting", "screening_fields_present": "1", "screening_tender_deadline_enabled": "1",
        })
        self.assertEqual(status, 200)
        scout_id = re.search(r"/scouts/(scout-[0-9a-f]+)", loc).group(1)
        self._post(f"/scouts/{scout_id}/status", {"status": "enabled"})
        status, _, run_loc = self._post(f"/scouts/{scout_id}/run", {"trigger_kind": "manual"})
        run_id = re.search(r"/runs/(run-[0-9a-f]+)", run_loc).group(1)
        run_html = ""
        for _ in range(60):
            run_html = self._get(f"/runs/{run_id}")[1]
            if "已完成" in run_html:
                break
            time.sleep(0.25)
        href = re.findall(r'href="(/runs/%s/items/[^"]+)"' % re.escape(run_id), run_html)[0]

        status, item_html, headers = self._get(href)
        self.assertEqual(status, 200)
        assert_balanced_html(self, item_html)
        self.assertIn("收益", re.sub(r"<[^>]+>", " ", item_html))  # 主线已注入收益区块
        self.assertIn('<link rel="stylesheet" href="/static/webassess.css">', item_html)
        self.assertLess(item_html.index("/static/webassess.css"), item_html.index("</head>"))
        self.assertNotIn("<style", item_html)  # 不以内联样式绕过 CSP
        # 样式表本体可取，且商机页 CSP 仍是 style-src 'self'（同源 <link> 即可满足）
        status, css, css_headers = self._get("/static/webassess.css")
        self.assertEqual(status, 200)
        self.assertTrue(css_headers.get("Content-Type", "").startswith("text/css"))
        self.assertIn("style-src 'self'", headers.get("Content-Security-Policy", ""))
        self.assertNotIn("unsafe-inline", headers.get("Content-Security-Policy", ""))
        # 运营页只用业务名称，不出现开发编号；入口仍指向验证与跟进页。
        # 只约束页面自身的头部 / 商机信息 / 证据区（收益与跟进区块由其他模块注入，不计入）。
        own = item_html[: item_html.index('id="frozen-evidence"')]
        self.assertNotRegex(re.sub(r"<[^>]+>", " ", own), r"\bW[345]\b")
        self.assertIn("验证与跟进", own)
        self.assertIn('href="' + href + '/follow"', item_html)



if __name__ == "__main__":
    unittest.main()
