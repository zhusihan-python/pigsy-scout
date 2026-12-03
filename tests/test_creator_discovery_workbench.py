"""路径 B · 工作台运行链路与页面回归：预览=运行、去重、版本变化、权限阻断、登记文件、显式回放、撤权。

与 test_creator_discovery 共用夹具构造；只用随库模拟导出与测试内模拟哨兵，不读 data/，不联网。
"""

import copy
import json
import re
from pathlib import Path
import types
import unittest
from unittest import mock

from pigsy_scout import creator_discovery as d
from pigsy_scout import creator_discovery_ui, web, webviews, workbench
from pigsy_scout.workbench import WorkbenchError, WorkbenchStore
from tests.test_creator_discovery import (ALL_GRANTED, AT, DIY, FIXTURE, ROOT, SECRET, SRC,
                                          Base, _form, by_key, frozen_texts, load_doc, make_export_source, raw_doc, run_filters)

class RunTests(Base):
    def test_preview_and_run_agree_on_hit_keys_and_reasons(self):
        sc = self.scout()
        prev = self.wb.preview_creator_discovery(SRC, DIY, purpose="creator_scouting", evaluated_at=AT)
        run = self.wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual(run["status"], "succeeded", run.get("error_message"))
        self.assertEqual(prev["preview"]["discovery"]["hit_keys"], run["summary"]["discovered_keys"])
        self.assertEqual(prev["preview"]["discovery"]["as_of"], run["summary"]["as_of"])
        self.assertEqual({a["account_key"]: a["reason"] for a in prev["preview"]["discovery"]["accounts"]},
                         {it["item_key"]: it["reason"] for it in run["items"]})

    def test_run_items_are_profile_only_and_hide_unauthorized_display_field(self):
        run = self.wb.start_run(self.scout()["scout_id"], sync=True)
        self.assertEqual(run["summary"]["path_type"], "creator_discovery")
        self.assertEqual((run["summary"]["discovered_accounts"], run["summary"]["duplicates"]), (5, 1))
        self.assertTrue(all(it["profile_only"] for it in run["items"]))
        self.assertTrue(all(it["audience_gender"] is None for it in run["items"]))  # 未授权的受众性别不返回
        self.assertEqual(run["evidence_keys"], [])
        self.assertNotIn('"creator_nationality":"us"', frozen_texts(self.wb))

    def test_repeated_runs_do_not_add_accounts_and_excluded_not_counted(self):
        sc = self.scout()
        for _ in range(3):
            self.wb.start_run(sc["scout_id"], sync=True)
        # 发现数只认命中账号（5）；待核实 6 与排除 6 不计入，重跑不增加
        stats = next(x for x in self.wb.list_scouts() if x["scout_id"] == sc["scout_id"])
        self.assertEqual(stats["discovered_count"], 5)

    def test_threshold_change_is_traceable_across_versions(self):
        sc = self.scout()
        first = self.wb.start_run(sc["scout_id"], sync=True)
        cfg = copy.deepcopy(self.wb.get_version(first["version_id"])["config"])
        cfg["screening"]["creator_discovery"]["growth_min_rate_pct"] = 6
        self.wb.save_scout_version(sc["scout_id"], name=sc["name"], config=cfg, change_note="阈值 5%→6%", create_new_version=True)
        second = self.wb.start_run(sc["scout_id"], sync=True)
        self.assertNotEqual(first["version_id"], second["version_id"])
        lost = set(first["summary"]["discovered_keys"]) - set(second["summary"]["discovered_keys"])
        self.assertEqual(lost, {"youtube:UC-edge-low", "youtube:UC-edge-high"})
        diff = workbench.compare_runs(first, second, self.wb.get_version(first["version_id"]), self.wb.get_version(second["version_id"]))
        self.assertTrue(any(x["field"] == "creator_discovery" for x in diff["config_changes"]))

    def test_forbidden_source_blocked_before_any_file_or_freeze(self):
        sc = self.scout()
        self.wb.update_source(SRC, usage_policy="forbidden")
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("不应打开文件")) as spy:
            run = self.wb.start_run(sc["scout_id"], sync=True)
            prev = self.wb.preview_creator_discovery(SRC, DIY)
        self.assertEqual((run["status"], prev["ok"], spy.call_count), ("blocked", False, 0))
        self.assertEqual(frozen_texts(self.wb), "")

    def test_field_permission_revoked_before_run_blocks_without_touching_file(self):
        sc = self.scout()
        cfg = dict(self.wb.get_source(SRC)["config"])
        cfg["field_permissions"] = {**cfg["field_permissions"], d.GROWTH: d.NOT_GRANTED}
        self.wb.update_source(SRC, config=cfg)
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("不应打开文件")):
            run = self.wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual(run["status"], "blocked")
        self.assertIn("未授权将以下字段用于筛选", run["error_message"])
        self.assertEqual(frozen_texts(self.wb), "")

    def test_queued_run_rereads_authorization_and_skips_processing(self):
        sc = self.scout()
        cfg = dict(self.wb.get_source(SRC)["config"])
        cfg["field_permissions"] = {**cfg["field_permissions"], d.LOCATION: d.NOT_GRANTED}  # 排队后撤回字段权限
        self.wb.update_source(SRC, config=cfg)
        with mock.patch.object(workbench, "_run_creator_discovery", side_effect=AssertionError("撤权后不应处理")):
            blocked = self.wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual((blocked["status"], blocked["auth_check"]["status"]), ("blocked", "field_permission_missing"))

    def test_retry_after_display_permission_revoked_hides_old_value(self):
        self.wb.update_source(SRC, config={**self.wb.get_source(SRC)["config"], "field_permissions": ALL_GRANTED})
        sc = self.scout()
        first = self.wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual(first["status"], "succeeded", first.get("error_message"))
        self.assertIsNotNone(first["items"][0]["audience_gender"])
        cfg = dict(self.wb.get_source(SRC)["config"])
        cfg["field_permissions"] = {**ALL_GRANTED, d.AUDIENCE_GENDER: d.NOT_GRANTED}
        self.wb.update_source(SRC, config=cfg)
        retry = self.wb.retry_run(first["run_id"], sync=True)
        self.assertEqual(retry["status"], "succeeded", retry.get("error_message"))
        self.assertTrue(all(it["audience_gender"] is None for it in retry["items"]))
        self.assertEqual([it["item_key"] for it in retry["items"]], [it["item_key"] for it in first["items"]])


class SaveRuleTests(Base):
    def test_save_rejects_filter_on_unauthorized_field(self):
        cfg = workbench.default_scout_config("creator", SRC)
        cfg["screening"]["creator_discovery"] = {**DIY, "creator_nationality": "US"}
        with self.assertRaises(WorkbenchError) as ctx:
            self.wb.create_scout(name="x", path_type="creator", config=cfg)
        self.assertIn("未授权", str(ctx.exception))

    def test_save_rejects_filters_on_legacy_operator_source(self):
        legacy = workbench.default_scout_config("creator", "creator-operator-file")
        with self.assertRaises(WorkbenchError):
            self.wb.create_scout(name="x", path_type="creator", config={**legacy, "screening": {**legacy["screening"], "creator_discovery": DIY}})

    def test_legacy_config_without_filters_saves_and_runs_as_before(self):
        legacy = workbench.default_scout_config("creator", "creator-operator-file")
        plain = self.wb.create_scout(name="旧配置", path_type="creator", config=legacy)
        self.assertNotIn("creator_discovery", self.wb.get_version(plain["latest_version_id"])["config"]["screening"])
        self.assertEqual(self.wb.start_run(plain["scout_id"], sync=True)["status"], "succeeded")


class RegisteredFileTests(Base):
    def setUp(self):
        super().setUp()
        self.sentinel = self.dir / "sentinel.json"
        self.sentinel.write_text(json.dumps({"secret": SECRET}), encoding="utf-8")

    def test_input_override_cannot_read_other_project_file(self):
        sc = self.scout()
        with self.assertRaises(WorkbenchError) as ctx:
            self.wb.start_run(sc["scout_id"], sync=True, input_override=str(self.sentinel))
        self.assertIn("只能读取数据源登记的文件", str(ctx.exception))
        self.assertNotIn(SECRET, frozen_texts(self.wb))

    def test_preview_file_override_is_rejected_before_preview(self):
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("不应打开文件")) as spy:
            with self.assertRaises(WorkbenchError):
                workbench._preview_creator_discovery(self.wb, self.wb.get_source(SRC), filters=DIY, file_override=str(self.sentinel))
        self.assertEqual(spy.call_count, 0)

    def test_platform_mismatch_fails_without_echoing_values(self):
        doc = raw_doc()
        doc["platform"] = "tiktok"
        doc["accounts"][0]["handle"] = SECRET
        path = self.dir / "other-platform.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        make_export_source(self.wb, path, "src-other", platform="youtube")
        with self.assertRaises(WorkbenchError) as ctx:
            self.wb.start_run(self.scout(source_id="src-other")["scout_id"], sync=True)
        self.assertIn("平台 tiktok", str(ctx.exception))
        self.assertNotIn(SECRET, str(ctx.exception))
        self.assertNotIn("UC-hit-01", frozen_texts(self.wb))

    def test_malformed_registered_file_error_does_not_echo_values(self):
        bad = raw_doc()
        bad["accounts"][0]["handle"] = SECRET
        path = self.dir / "bad.json"
        path.write_text(json.dumps({**bad, "accounts": [{**bad["accounts"][0], "followers": -1}]}), encoding="utf-8")
        make_export_source(self.wb, path, "src-bad")
        with self.assertRaises(WorkbenchError) as ctx:
            self.wb.start_run(self.scout(source_id="src-bad")["scout_id"], sync=True)
        self.assertIn("followers 应为非负整数", str(ctx.exception))
        self.assertNotIn(SECRET, str(ctx.exception))
        self.assertEqual(frozen_texts(self.wb), "")


class ReplayIsolationTests(Base):
    def _replay_with(self, name: str, doc: dict, source_id: str):
        path = self.dir / f"{source_id}.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        replay = WorkbenchStore(self.dir / f"replay-{source_id}.sqlite", ROOT, extra_roots=(self.dir,), replay_only=True)
        self.addCleanup(replay.close)
        make_export_source(replay, path, source_id)
        cfg = workbench.default_scout_config("creator", source_id)
        cfg["screening"]["evaluated_at"] = AT
        cfg["screening"]["creator_discovery"] = DIY
        sc = replay.create_scout(name=name, path_type="creator", config=cfg)
        replay.set_scout_status(sc["scout_id"], "enabled")
        return replay, sc

    def test_operational_export_rejected_before_any_persistence(self):
        doc = raw_doc()
        doc["data_class"] = "operational"
        doc["accounts"][0]["handle"] = SECRET
        replay, sc = self._replay_with("回放下的运营导出", doc, "src-ops")
        run = replay.start_run(sc["scout_id"], sync=True)
        self.assertEqual((run["status"], run["auth_check"]["status"]), ("blocked", "replay_only_operational_input"))
        self.assertEqual(frozen_texts(replay), "")  # 未冻结、未评估

    def test_operational_preview_rejected_before_rate_limit_write(self):
        doc = raw_doc()
        doc["data_class"] = "operational"
        replay, _ = self._replay_with("回放下的运营导出", doc, "src-ops")
        prev = replay.preview_creator_discovery("src-ops", DIY)
        self.assertEqual((prev["ok"], prev["auth"]["status"]), (False, "replay_only_operational_input"))
        with replay._conn() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_requests WHERE source_id='src-ops'").fetchone()[0], 0)

    def test_simulated_export_runs_normally_under_replay(self):
        replay, sc = self._replay_with("回放下的模拟导出", raw_doc(), "src-sim")
        run = replay.start_run(sc["scout_id"], sync=True)
        self.assertEqual(run["status"], "succeeded", run.get("error_message"))
        self.assertEqual(run["summary"]["discovered_accounts"], 5)

    def test_normal_mode_processes_operational_export(self):
        doc = raw_doc()
        doc["data_class"] = "operational"
        path = self.dir / "ops-normal.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        make_export_source(self.wb, path, "src-ops")
        run = self.wb.start_run(self.scout(source_id="src-ops")["scout_id"], sync=True)
        self.assertEqual((run["status"], run["data_class"]), ("succeeded", "operational"))


class ViewTests(Base):
    def setUp(self):
        super().setUp()
        self.app = types.SimpleNamespace(workbench=self.wb)

    def form(self, **over):
        data = {
            "name": "路径 B 表单", "path_type": "creator", "source_id": SRC, "source_purpose": "creator_scouting",
            "screening_fields_present": "1", "screening_evaluated_at": AT,
            "cd_fields_present": "1", "cd_enabled": "1", "cd_platform": "youtube", "cd_category": "DIY",
            "cd_creator_location": "US", "cd_followers_min": "10000", "cd_followers_max": "100000",
            "cd_growth_enabled": "1", "cd_growth_window_days": "30", "cd_growth_min_rate_pct": "5",
        }
        data.update(over)
        return _form(data)

    def test_new_page_lists_registered_export_source_with_permission_hints(self):
        html = webviews.render_scout_editor(self.wb, path_type="creator")
        self.assertIn('value="creator-discovery-simulated"', html)
        self.assertIn('formaction="/scouts/preview-creator"', html)
        self.assertIn("数据源未授权该字段用于筛选", html)
        self.assertIn("以导出观察日为锚", html)
        self.assertEqual(html.count("<form"), 1)  # 预览按钮用 formaction，不嵌套表单
        # 发现类来源的路径不得预填进「运营输入文件」框：切到其他来源再保存时曾带着上一来源的路径被拒
        self.assertEqual(re.search(r'id="f-op-file"[^>]*value="([^"]*)"', html).group(1), "")

    def test_form_parse_then_reopen_shows_saved_conditions(self):
        parsed = webviews.parse_scout_form(self.form())
        sc = self.wb.create_scout(name=parsed["name"], path_type="creator", config=parsed["config"])
        saved = self.wb.get_version(sc["latest_version_id"])["config"]["screening"]["creator_discovery"]
        self.assertEqual(saved["growth_min_rate_pct"], 5.0)  # 保存时规范化
        reopened = webviews.render_scout_editor(self.wb, scout=self.wb.get_scout(sc["scout_id"]), version=sc["latest_version"])
        self.assertIn('name="cd_category" value="diy"', reopened)  # 保存时规范化为小写标签

    def test_preview_endpoint_renders_hits_from_new_and_edit_pages(self):
        status, _, body = creator_discovery_ui._post_preview(self.app, [], {}, self.form())
        self.assertEqual(status, 200)
        self.assertIn("命中 / 待核实 / 排除", body.decode("utf-8"))
        sc = self.wb.create_scout(name="x", path_type="creator", config=webviews.parse_scout_form(self.form())["config"])
        status, _, body = creator_discovery_ui._post_preview(
            self.app, [sc["scout_id"]], {}, self.form(base_version_id=sc["latest_version_id"]))
        self.assertEqual(status, 200)
        self.assertIn('id="creator-preview"', body.decode("utf-8"))

    def test_preview_rejects_non_export_source_with_readable_message(self):
        status, _, body = creator_discovery_ui._post_preview(
            self.app, [], {}, self.form(source_id="creator-operator-file", cd_growth_enabled=""))
        self.assertEqual(status, 200)
        self.assertIn("需要选择「博主发现合规导出」类数据源", body.decode("utf-8"))

    def test_demo_page_and_editor_never_open_source_files(self):
        sentinel = self.dir / "forbidden.json"
        sentinel.write_text(SECRET, encoding="utf-8")
        make_export_source(self.wb, sentinel, "src-forbidden", usage_policy="forbidden")
        make_export_source(self.wb, sentinel, "src-ops")
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("页面渲染不应打开文件")) as spy:
            _, _, demo = creator_discovery_ui._get_demo(self.app, [], {}, {})
            html = webviews.render_scout_editor(self.wb, path_type="creator", source_id="src-ops")
        self.assertEqual(spy.call_count, 0)
        text = demo.decode("utf-8")
        self.assertNotIn(SECRET, text + html)
        self.assertIn("preset=diy-us", text)
        self.assertIn("不打开该文件", text)

    def test_demo_and_preview_routes_are_mounted_on_the_real_app(self):
        # 浏览器取证抓到的缺陷：register() 未被调用、GET 处理器参数个数不符，演示入口与预览曾 404 / 500
        real_app = web.App(None, self.wb, extensions=False)
        status, _, body = real_app.get("/creator-discovery", "127.0.0.1:8897")
        self.assertEqual(status, 200)
        page = body.decode("utf-8")
        self.assertIn("preset=diy-us", page)
        self.assertIn("生产接入受阻", page)
        self.assertIn('href="/creator-discovery"', webviews.render_topbar("creator-discovery"))
        paths = [p.pattern for m, p, _ in real_app.extra_routes if m == "POST"]
        self.assertIn(creator_discovery_ui.NEW_PREVIEW_ROUTE, paths)
        self.assertIn(creator_discovery_ui.EDIT_PREVIEW_ROUTE, paths)
        html = creator_discovery_ui.render_filter_box(
            d.normalize_filters(DIY), self.wb.get_source(SRC), preview_action="/scouts/preview-creator",
            is_discovery_source=True,
        )
        self.assertIn("data-cd-notice style=", html)  # 来源提示始终渲染，由脚本与无脚本状态共同决定显隐
        self.assertIn('data-cd-note="creator_nationality">', html)  # 未授权字段的提示默认可见
        self.assertIn('data-cd-note="category" hidden', html)  # 已授权字段的提示默认隐藏

    def test_source_form_registers_platform_and_field_permissions(self):
        parsed = webviews.parse_source_form(_form({
            "name": "自建导出", "connector": "creator_discovery", "access_mode": d.ACCESS_MODE, "description": "", "data_scope": "",
            "auth_subject": "模拟", "allowed_purposes": ["creator_scouting"], "usage_policy": "allowed", "auth_note": "",
            "rate_limit_per_hour": "10", "endpoint_or_path": str(FIXTURE), "discovery_fields_present": "1",
            "discovery_platform": "youtube", "field_permissions": [d.CATEGORY, d.LOCATION, d.FOLLOWERS, d.GROWTH],
        }))
        perms = parsed["create"]["config"]["field_permissions"]
        self.assertEqual((parsed["create"]["config"]["platform"], perms[d.GROWTH], perms[d.NATIONALITY]),
                         ("youtube", d.GRANTED, d.NOT_GRANTED))
        self.assertEqual(parsed["update"]["config"]["field_permissions"], perms)

    def test_demo_preset_prefills_conditions_and_eval_time(self):
        html = webviews.render_scout_editor(self.wb, path_type="creator", preset=creator_discovery_ui.DEMO_PRESET)
        self.assertIn('name="cd_followers_min" value="10000"', html)
        self.assertIn('name="cd_growth_min_rate_pct" value="5.0"', html)
        self.assertIn('name="screening_evaluated_at" value="2026-12-03T00:00:00Z"', html)



class FileSwapTests(Base):
    """文件轮替：同一次读取的字节用于分类、脱敏与冻结；重试按实际冻结输入核对当前授权。"""

    def _ops_doc(self) -> dict:
        doc = raw_doc()
        doc["data_class"] = "operational"
        for account in doc["accounts"]:
            account["handle"] = SECRET
        return doc

    def test_replay_precheck_and_freeze_use_the_same_single_read(self):
        path = self.dir / "swap.json"
        path.write_text(json.dumps(raw_doc()), encoding="utf-8")
        replay = WorkbenchStore(self.dir / "swap.sqlite", ROOT, extra_roots=(self.dir,), replay_only=True)
        self.addCleanup(replay.close)
        make_export_source(replay, path, "src-swap")
        cfg = workbench.default_scout_config("creator", "src-swap")
        cfg["screening"]["evaluated_at"] = AT
        cfg["screening"]["creator_discovery"] = DIY
        sc = replay.create_scout(name="轮替", path_type="creator", config=cfg)
        replay.set_scout_status(sc["scout_id"], "enabled")
        sim_text = path.read_text(encoding="utf-8")
        ops_text = json.dumps(self._ops_doc())
        reads = [sim_text, ops_text]  # 第一次读到模拟样本，之后文件被换成运营导出
        real_read = Path.read_text

        def swapped(self_path, *args, **kwargs):
            return reads.pop(0) if reads else real_read(self_path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", swapped):
            run = replay.start_run(sc["scout_id"], sync=True)
        self.assertEqual(run["status"], "succeeded", run.get("error_message"))  # 按第一次读到的模拟样本处理
        self.assertEqual(run["data_class"], "simulated")
        self.assertNotIn(SECRET, frozen_texts(replay))  # 轮替后的运营内容未被读取、未冻结

    def test_normal_mode_reads_registered_export_once(self):
        sc = self.scout()
        with mock.patch.object(Path, "read_text", autospec=True, side_effect=Path.read_text) as spy:
            run = self.wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual(run["status"], "succeeded", run.get("error_message"))
        self.assertEqual(spy.call_count, 1)

    def test_retry_checks_current_authorization_on_frozen_input(self):
        self.wb.update_source(SRC, config={**self.wb.get_source(SRC)["config"], "field_permissions": ALL_GRANTED})
        sc = self.scout()
        first = self.wb.start_run(sc["scout_id"], sync=True)
        cfg = dict(self.wb.get_source(SRC)["config"])
        cfg["field_permissions"] = {**ALL_GRANTED, d.LOCATION: d.NOT_GRANTED}
        self.wb.update_source(SRC, config=cfg)
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("重试不应重读磁盘")):
            retry = self.wb.retry_run(first["run_id"], sync=True)
        self.assertEqual(retry["status"], "blocked")
        self.assertEqual(retry["auth_check"]["status"], "field_permission_missing")


class FinalRevisionTests(Base):
    """终审修订：重试不读现有导出、delay 后重读授权、历史运行按当前授权投影、地区留空、画像统计、comparable 缺省。"""

    def test_replay_retry_with_frozen_sha_does_not_open_current_export(self):
        path = self.dir / "moved.json"
        path.write_text(json.dumps(raw_doc()), encoding="utf-8")
        replay = WorkbenchStore(self.dir / "retry.sqlite", ROOT, extra_roots=(self.dir,), replay_only=True)
        self.addCleanup(replay.close)
        make_export_source(replay, path, "src-move")
        cfg = workbench.default_scout_config("creator", "src-move")
        cfg["screening"]["evaluated_at"] = AT
        cfg["screening"]["creator_discovery"] = DIY
        sc = replay.create_scout(name="移走后重试", path_type="creator", config=cfg)
        replay.set_scout_status(sc["scout_id"], "enabled")
        first = replay.start_run(sc["scout_id"], sync=True)
        path.unlink()  # 文件已移走
        with mock.patch.object(Path, "read_text", autospec=True, side_effect=AssertionError("重试不应打开导出")):
            retry = replay.retry_run(first["run_id"], sync=True)
        self.assertEqual(retry["status"], "succeeded", retry.get("error_message"))
        self.assertEqual(retry["summary"]["discovered_keys"], first["summary"]["discovered_keys"])

    def test_execute_rereads_source_after_delay(self):
        sc = self.scout()
        queued = self.wb.start_run(sc["scout_id"], sync=False, delay_seconds=0.6)
        cfg = dict(self.wb.get_source(SRC)["config"])
        cfg["field_permissions"] = {**cfg["field_permissions"], d.CATEGORY: d.NOT_GRANTED}
        self.wb.update_source(SRC, config=cfg)
        run = self.wb.wait_for_run(queued["run_id"], timeout=10)
        self.assertEqual((run["status"], run["auth_check"]["status"]), ("blocked", "field_permission_missing"))

    def _run_with_everything_granted(self):
        self.wb.update_source(SRC, config={**self.wb.get_source(SRC)["config"], "field_permissions": ALL_GRANTED})
        sc = self.scout()
        return sc, self.wb.start_run(sc["scout_id"], sync=True)

    def test_history_hides_revoked_display_field(self):
        sc, run = self._run_with_everything_granted()
        self.assertIn("女 62%", webviews.render_run_item_detail(self.wb, run["run_id"], run["items"][0]["item_key"]))
        cfg = dict(self.wb.get_source(SRC)["config"])
        cfg["field_permissions"] = {**ALL_GRANTED, d.AUDIENCE_GENDER: d.NOT_GRANTED}
        self.wb.update_source(SRC, config=cfg)
        again = self.wb.get_run(run["run_id"])
        self.assertTrue(all(it["audience_gender"] is None for it in again["items"]))
        page = webviews.render_run_item_detail(self.wb, run["run_id"], run["items"][0]["item_key"])
        self.assertNotIn("女 62%", page)
        self.assertIn("受众性别分布", page)

    def test_history_hides_revoked_filter_reasons_but_freeze_stays_traceable(self):
        sc, run = self._run_with_everything_granted()
        first_handle = run["items"][0]["buyer"]
        first_key = run["items"][0]["item_key"]
        cfg = dict(self.wb.get_source(SRC)["config"])
        cfg["field_permissions"] = {**ALL_GRANTED, d.LOCATION: d.NOT_GRANTED}
        self.wb.update_source(SRC, config=cfg)
        again = self.wb.get_run(run["run_id"])
        self.assertEqual(again["items"], [])
        self.assertTrue(again["summary"]["auth_blocked"])
        self.assertIsNone(again["summary"]["filters"])
        self.assertEqual(again["summary"]["discovered_keys"], [])
        self.assertIsNone(again["summary"]["passed"])
        self.assertNotIn("items_json", again)
        self.assertNotIn("summary_json", again)
        dumped = json.dumps(again, ensure_ascii=False)
        self.assertNotIn(first_handle, dumped)
        self.assertNotIn(first_key, dumped)
        self.assertNotIn("US 命中", dumped)
        detail = webviews.render_run_detail(self.wb, run["run_id"])
        self.assertIn("授权阻断摘要", detail)
        self.assertNotIn(first_handle, detail)
        self.assertNotIn(first_key, detail)
        self.assertNotIn("US 命中", detail)
        with self.assertRaises(WorkbenchError):
            self.wb.get_run_item(run["run_id"], first_key)
        self.assertIn("creator_location", frozen_texts(self.wb))  # 冻结归档原件未删除，可追溯

    def test_history_hidden_when_source_purpose_withdrawn(self):
        sc, run = self._run_with_everything_granted()
        first_handle = run["items"][0]["buyer"]
        first_key = run["items"][0]["item_key"]
        self.wb.update_source(SRC, allowed_purposes=["forum_scouting"])
        again = self.wb.get_run(run["run_id"])
        self.assertEqual(again["items"], [])
        self.assertTrue(again["summary"]["auth_blocked"])
        self.assertNotIn("items_json", again)
        dumped = json.dumps(again, ensure_ascii=False)
        self.assertNotIn(first_handle, dumped)
        self.assertNotIn(first_key, dumped)
        detail = webviews.render_run_detail(self.wb, run["run_id"])
        self.assertIn("授权阻断摘要", detail)
        self.assertNotIn(first_handle, detail)
        self.assertNotIn(first_key, detail)
        sc_row = next(x for x in self.wb.list_scouts() if x["scout_id"] == sc["scout_id"])
        self.assertEqual(sc_row["discovered_count"], 0)
        self.assertTrue(sc_row["profile_stats"]["auth_blocked"])
        cmp_html = webviews.render_run_compare(self.wb, run_a_id=run["run_id"], run_b_id=run["run_id"])
        self.assertIn("compare-auth-blocked", cmp_html)
        self.assertNotIn(first_handle, cmp_html)
        self.assertNotIn(first_key, cmp_html)

    def test_blank_region_means_no_filter_and_missing_value_is_unknown(self):
        self.assertEqual(d.normalize_filters({**DIY, "creator_location": "  "})["creator_location"], [])
        self.assertEqual(by_key(run_filters({**DIY, "creator_location": ""}))["UC-no-loc"]["outcome"], d.HIT)
        acc = by_key(run_filters(DIY))["UC-no-loc"]
        self.assertEqual(acc["outcome"], d.UNKNOWN)
        self.assertIn("缺少「博主所在地」", acc["reason"])

    def test_profile_stats_are_not_opportunities(self):
        sc = self.scout()
        run = self.wb.start_run(sc["scout_id"], sync=True)
        stats = next(x for x in self.wb.list_scouts() if x["scout_id"] == sc["scout_id"])
        self.assertEqual(stats["discovered_count"], 5)
        self.assertEqual(stats["profile_stats"]["hit"], 5)
        self.assertEqual(stats["profile_stats"]["verify"], 6)
        self.assertEqual(stats["profile_stats"]["excluded"], 6)
        self.assertEqual(stats["profile_stats"]["opportunities"], 0)
        self.assertEqual(stats["profile_stats"]["latest"]["hit"], 5)
        self.assertEqual(stats["profile_stats"]["latest"]["run_id"], run["run_id"])
        page = webviews.render_scout_detail(self.wb, sc["scout_id"])
        self.assertIn("命中账号（本次 / 累计）", page)
        self.assertIn("待核实账号（本次 / 累计）", page)
        self.assertIn("画像带来的商机", page)
        self.assertNotIn("发现商机", page)

    def test_profile_stats_reverse_threshold_6pct_to_5pct_matches_discovered_count(self):
        sc = self.scout({**DIY, "growth_min_rate_pct": 6.0})
        run1 = self.wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual((run1["summary"]["passed"], run1["summary"]["verify"], run1["summary"]["rejected"]), (3, 6, 8))
        cfg2 = json.loads(json.dumps(self.wb.get_scout(sc["scout_id"])["latest_version"]["config"]))
        cfg2["screening"]["creator_discovery"] = {**DIY, "growth_min_rate_pct": 5.0}
        self.wb.save_scout_version(sc["scout_id"], name="反向降阈值", config=cfg2, change_note="降至5%", create_new_version=True)
        run2 = self.wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual((run2["summary"]["passed"], run2["summary"]["verify"], run2["summary"]["rejected"]), (5, 6, 6))
        row = next(x for x in self.wb.list_scouts() if x["scout_id"] == sc["scout_id"])
        ps = row["profile_stats"]
        self.assertEqual(row["discovered_count"], 5)
        self.assertEqual((ps["hit"], ps["verify"], ps["excluded"]), (5, 6, 6))
        self.assertEqual((ps["latest"]["hit"], ps["latest"]["verify"], ps["latest"]["excluded"]), (5, 6, 6))

    def test_profile_stats_forward_threshold_5pct_to_6pct_splits_latest_and_cumulative(self):
        sc = self.scout({**DIY, "growth_min_rate_pct": 5.0})
        self.wb.start_run(sc["scout_id"], sync=True)
        cfg2 = json.loads(json.dumps(self.wb.get_scout(sc["scout_id"])["latest_version"]["config"]))
        cfg2["screening"]["creator_discovery"] = {**DIY, "growth_min_rate_pct": 6.0}
        self.wb.save_scout_version(sc["scout_id"], name="提高阈值", config=cfg2, change_note="提至6%", create_new_version=True)
        self.wb.start_run(sc["scout_id"], sync=True)
        row = next(x for x in self.wb.list_scouts() if x["scout_id"] == sc["scout_id"])
        ps = row["profile_stats"]
        self.assertEqual(row["discovered_count"], 5)
        self.assertEqual((ps["hit"], ps["verify"], ps["excluded"]), (5, 6, 6))
        self.assertEqual((ps["latest"]["hit"], ps["latest"]["verify"], ps["latest"]["excluded"]), (3, 6, 8))
        page = webviews.render_scout_detail(self.wb, sc["scout_id"])
        self.assertIn("3 / 5", page)

    def test_profile_stats_cumulative_verify_and_hit_do_not_overlap(self):
        sc = self.scout(DIY)  # UC-no-loc is verify
        self.wb.start_run(sc["scout_id"], sync=True)
        cfg2 = json.loads(json.dumps(self.wb.get_scout(sc["scout_id"])["latest_version"]["config"]))
        cfg2["screening"]["creator_discovery"] = {**DIY, "creator_location": []}  # UC-no-loc becomes pass
        self.wb.save_scout_version(sc["scout_id"], name="放开地区", config=cfg2, change_note="不限地区", create_new_version=True)
        run2 = self.wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual(run2["summary"]["passed"], 7)  # UC-no-loc + UC-ca-wrong become pass? Wait: check union invariant
        row = next(x for x in self.wb.list_scouts() if x["scout_id"] == sc["scout_id"])
        ps = row["profile_stats"]
        self.assertEqual(ps["hit"], row["discovered_count"])
        self.assertEqual(ps["hit"] + ps["verify"] + ps["excluded"], 17)
        self.assertLess(ps["verify"], 6)  # UC-no-loc moved from verify into hit, never counted in both

    def test_decode_run_omits_raw_json_columns_and_compare_blocks_on_revocation(self):
        sc, run1 = self._run_with_everything_granted()
        first_handle = run1["items"][0]["buyer"]
        first_key = run1["items"][0]["item_key"]
        for raw_col in ("items_json", "summary_json", "evidence_keys_json", "auth_check_json"):
            self.assertNotIn(raw_col, run1)
        cfg2 = json.loads(json.dumps(self.wb.get_scout(sc["scout_id"])["latest_version"]["config"]))
        cfg2["screening"]["creator_discovery"] = {**DIY, "growth_min_rate_pct": 6.0}
        self.wb.save_scout_version(sc["scout_id"], name="对比撤权", config=cfg2, change_note="6%", create_new_version=True)
        run2 = self.wb.start_run(sc["scout_id"], sync=True)

        # 撤回参与筛选的字段 creator_location
        cfg_src = dict(self.wb.get_source(SRC)["config"])
        cfg_src["field_permissions"] = {**ALL_GRANTED, d.LOCATION: d.NOT_GRANTED}
        self.wb.update_source(SRC, config=cfg_src)

        r1 = self.wb.get_run(run1["run_id"])
        r2 = self.wb.get_run(run2["run_id"])
        v1 = self.wb.get_version(r1["version_id"])
        v2 = self.wb.get_version(r2["version_id"])
        diff = workbench.compare_runs(r1, r2, v1, v2)
        self.assertTrue(diff["auth_blocked"])
        self.assertEqual(diff["changed_items"], [])
        self.assertEqual(diff["added_items"], [])
        self.assertEqual(diff["removed_items"], [])
        self.assertEqual(diff["config_changes"], [])
        cmp_html = webviews.render_run_compare(self.wb, run_a_id=r1["run_id"], run_b_id=r2["run_id"])
        self.assertIn("compare-auth-blocked", cmp_html)
        self.assertNotIn(first_handle, cmp_html)
        self.assertNotIn(first_key, cmp_html)

    def test_missing_comparable_flag_is_unknown_not_assumed(self):
        raw = raw_doc()
        del raw["accounts"][0]["growth_windows"][0]["comparable"]  # 缺省：不能当作可比
        res = d.evaluate_accounts(d.redact(d.parse_export(json.dumps(raw)), ALL_GRANTED), d.normalize_filters(DIY), AT)
        acc = res["accounts"][0]
        self.assertEqual(acc["outcome"], d.UNKNOWN)
        self.assertIn("口径不可比", acc["reason"])
        self.assertNotIn("25%", acc["reason"])
