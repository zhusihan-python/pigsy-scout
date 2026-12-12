"""需求线索运营批次（DEMAND-PILOT.md「工作台交付」）单元回归。

只用随库 fixtures 与临时库，不读 data/ 运营库，不访问外网（仅本机回环套接字）。
在仓库根目录运行：python3 -m unittest tests.test_demand_pilot
"""

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

from pigsy_scout import demand_pilot, web, webstore, workbench

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "fixtures" / "web-demo"
NOW = datetime(2026, 12, 3, 2, 0, tzinfo=timezone.utc)
REPLY_URLS = (
    "https://forum.digikey.com/t/obsolete-lea-6h-0-001/73354/4",
    "https://forum.digikey.com/t/alternative-for-es-led-driver-ld-cu3536af/73990/2",
)
TABLES = ("demand_batches", "demand_leads", "demand_evidence", "demand_receipts",
          "validation_tasks", "validation_events")


def _write(tmp: Path, name: str, data: dict) -> Path:
    path = tmp / name
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _manifest() -> dict:
    return json.loads(demand_pilot.DATA_FILE.read_text(encoding="utf-8"))


def _second_batch() -> dict:
    """与首批无共同原帖、无回执、付款人未知的第二个批次。"""

    lead = json.loads(json.dumps(_manifest()["leads"][0]))
    lead.update(lead_id="other-part-xyz", title="另一条需求", status="manual", payer_keys=[], receipts=[],
                contact=None, post_url="https://forum.digikey.com/t/some-other-request/900001")
    return {"batch_id": "demand-other", "title": "第二批", "data_class": "operational", "record_source": "测试",
            "recorded_at": "2026-12-03", "quote_deadline_hours": 72, "leads": [lead]}


class PostKeyTests(unittest.TestCase):
    def test_same_post_with_other_slug_floor_fragment_or_tracking_is_one_key(self):
        key = demand_pilot.post_key
        base = key("https://forum.digikey.com/t/obsolete-lea-6h-0-001/73354")
        for url in ("https://forum.digikey.com/t/renamed-slug/73354/4",
                    "https://forum.digikey.com/t/obsolete-lea-6h-0-001/73354?utm_source=chat#post-5",
                    "http://www.FORUM.digikey.com/t/obsolete-lea-6h-0-001/73354/",
                    "https://forum.digikey.com/t/73354",            # 无 slug
                    "https://forum.digikey.com/t/73354/4",          # 无 slug，带楼层
                    "https://forum.digikey.com/t/73354/4?u=me#post-4"):
            self.assertEqual(key(url), base, url)
        self.assertNotEqual(key("https://forum.digikey.com/t/73355"), base)
        st = key("https://community.st.com/stm32-mcus-products-25/concern-over-stock-levels-stm32l433rct6p-169499")
        self.assertEqual(key("https://community.st.com/stm32-mcus-products-25/renamed-title-169499/?postid=1#p1"), st)
        se = key("https://electronics.stackexchange.com/questions/713402/difference-between-vid-and-vidr")
        self.assertEqual(key("https://electronics.stackexchange.com/questions/713402"), se)
        self.assertNotEqual(st, base)


class LoadBatchTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)

    def _rejects(self, data: dict) -> str:
        with self.assertRaises(demand_pilot.DemandPilotError) as ctx:
            demand_pilot.load_batch(_write(self.base, "m.json", data))
        return str(ctx.exception)

    def test_real_manifests_load(self):
        first, _ = demand_pilot.load_batch()
        self.assertEqual((first["first_discovered_at"], first["quote_deadline_hours"]), ("2026-12-02", 72))
        self.assertTrue(all(lead["payer_keys"] == [] for lead in first["leads"]))
        self.assertEqual([bool(lead["contact"]) for lead in first["leads"]], [False, True, True])
        self.assertEqual(first["quote_deadline_hours"], 72)

    def test_leads_array_is_not_treated_as_text_and_missing_quote_window_defaults_to_72(self):
        data = _manifest()
        del data["quote_deadline_hours"]
        loaded, _ = demand_pilot.load_batch(_write(self.base, "m.json", data))
        self.assertEqual(len(loaded["leads"]), 3)
        self.assertEqual(loaded["quote_deadline_hours"], 72)
        self.assertIn("清单 leads 必须是数组", self._rejects(dict(data, leads="not-a-list")))

    def test_same_post_twice_in_one_manifest_is_rejected(self):
        data = _second_batch()
        copy = json.loads(json.dumps(data["leads"][0]))
        copy["lead_id"] = "same-post-other-slug"
        copy["post_url"] = "https://forum.digikey.com/t/renamed/900001/2?utm=x#p2"
        self.assertIn("同一原帖", self._rejects(dict(data, leads=data["leads"] + [copy])))

    def test_every_rendered_field_is_required(self):
        cases = {
            "title": lambda d: d["leads"][0].pop("title"),
            "manufacturer": lambda d: d["leads"][0]["parts"][0].pop("manufacturer"),
            "part": lambda d: d["leads"][0]["parts"][1].pop("part"),
            "post_summary": lambda d: d["leads"][0].pop("post_summary"),
            "next_check": lambda d: d["leads"][0].pop("next_check"),
            "receipt_body": lambda d: d["leads"][2]["receipts"][0].pop("body"),
            "receipt_sender": lambda d: d["leads"][1]["receipts"][0].pop("sender"),
            "receipt_time": lambda d: d["leads"][1]["receipts"][0].pop("sent_at"),
            "receipt_naive_time": lambda d: d["leads"][1]["receipts"][0].__setitem__("sent_at", "2026-12-02T15:49:02"),
            "evidence_field": lambda d: d["leads"][0]["supply_evidence"][2].pop("observation"),
            "evidence_scheme": lambda d: d["leads"][0]["supply_evidence"][0].__setitem__("url", "javascript:alert(1)"),
            "class": lambda d: d.__setitem__("data_class", "simulated"),
            "buyer_reply": lambda d: d["leads"][0]["receipts"].append(
                {"receipt_id": "r", "direction": "inbound", "kind": "poster", "sender": "买家",
                 "sent_at": "2026-12-02T16:00:00Z", "recipient": "我方", "url": "https://example.test/r", "body": "要 100 件"}),
            "no_leads": lambda d: d.__setitem__("leads", []),
        }
        for name, break_it in cases.items():
            with self.subTest(name):
                data = _manifest()
                break_it(data)
                with self.assertRaises(demand_pilot.DemandPilotError):
                    demand_pilot.load_batch(_write(self.base, f"{name}.json", data))


class MaturityTests(unittest.TestCase):
    """发现时间只有北京时间日期：当天结束（次日 00:00 +08:00）再满 14 × 24h 才成熟。"""

    def test_boundary_is_beijing_end_of_day_plus_fourteen_days(self):
        boundary = demand_pilot.maturity_boundary("2026-12-02")
        self.assertEqual(boundary, datetime(2026, 12, 16, 16, 0, tzinfo=timezone.utc))
        self.assertEqual(boundary.astimezone(demand_pilot.BEIJING).strftime("%Y-%m-%d %H:%M"), "2026-12-17 00:00")
        # 2026-12-02 当天结束是 12-02 16:00Z；再加 14 天。不是 12-02 00:00Z + 14 天（12-16 00:00Z）
        self.assertNotEqual(boundary, datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc))

    def test_state_counts(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Path(tmp.name) / "ops.sqlite"
        workbench.WorkbenchStore(db, ROOT).close()
        demand_pilot.import_batch(db, now=NOW)
        conn = demand_pilot._connect(db)
        self.addCleanup(conn.close)
        state = demand_pilot.summarise(conn, "demand-pilot-20261202", as_of=NOW)
        self.assertEqual((state["matured"], state["immatured"], state["leads"]), (0, 3, 3))
        self.assertIn("2026-12-17 00:00:00+0800", state["observation_end"])
        one_second_before = datetime(2026, 12, 16, 15, 59, 59, tzinfo=timezone.utc)
        at_boundary = datetime(2026, 12, 16, 16, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(demand_pilot.summarise(conn, "demand-pilot-20261202", as_of=one_second_before)["matured"], 0)
        self.assertEqual(demand_pilot.summarise(conn, "demand-pilot-20261202", as_of=at_boundary)["matured"], 3)
        # 以北京时间 12-17 00:00 给出的同时刻，结果相同；不带时区的输入按 UTC 理解
        self.assertEqual(demand_pilot.summarise(
            conn, "demand-pilot-20261202", as_of=datetime(2026, 12, 17, 0, 0, tzinfo=demand_pilot.BEIJING))["matured"], 3)
        self.assertEqual(demand_pilot.summarise(
            conn, "demand-pilot-20261202", as_of=datetime(2026, 12, 16, 15, 59, 59))["matured"], 0)


class ImportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.wb = workbench.WorkbenchStore(self.base / "ops.sqlite", ROOT)
        self.addCleanup(self.wb.close)
        self.db = self.base / "ops.sqlite"

    def _counts(self):
        with closing(sqlite3.connect(self.db)) as conn:
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            return {t: (conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] if t in names else 0)
                    for t in TABLES}

    def test_two_batches_import_twice_keep_independent_counts(self):
        other = _write(self.base, "other.json", _second_batch())
        demand_pilot.import_batch(self.db, now=NOW)
        demand_pilot.import_batch(self.db, other, now=NOW)
        first = self._counts()
        again = demand_pilot.import_batch(self.db, now=NOW)
        demand_pilot.import_batch(self.db, other, now=NOW)
        self.assertEqual(self._counts(), first)
        self.assertEqual(first, {
            "demand_batches": 2, "demand_leads": 4, "demand_evidence": 24 + 8, "demand_receipts": 2,
            "validation_tasks": 0, "validation_events": 0,
        })
        self.assertEqual(again["actions"], {"batch_created": 0, "leads_added": 0, "evidence_rows": 24,
                                            "receipt_rows": 2})
        states = demand_pilot.list_states(self.db, as_of=NOW)
        self.assertEqual([(s["batch_id"], s["leads"], s["receipts"]) for s in states],
                         [("demand-pilot-20261202", 3, 2), ("demand-other", 1, 0)])
        self.assertEqual(again["all_batches"], {
            "batches": 2, "leads": 4, "evidence": 32, "receipts": 2, "buyer_confirmed": 0, "validated": 0,
            "contacted_leads": 2, "matured": 0, "immatured": 4,
            "confirmation_rate": {"numerator": 0, "denominator": 0, "rate": None},
            "contacted_confirmation_rate": {"numerator": 0, "denominator": 0, "rate": None},
            "quote_rate": {"numerator": 0, "denominator": 0, "immature": 0, "late": 0, "rate": None}})

    def test_import_creates_no_tasks_events_or_confirmations(self):
        demand_pilot.import_batch(self.db, now=NOW)
        counts = self._counts()
        self.assertEqual((counts["validation_tasks"], counts["validation_events"]), (0, 0))
        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute("SELECT direction, recipient_role, sender, sent_at FROM demand_receipts"
                                " ORDER BY sent_at").fetchall()
            stored = [json.loads(r[0]) for r in conn.execute("SELECT data_json FROM demand_leads")]
        self.assertEqual([r[0] for r in rows], ["outbound", "outbound"])
        self.assertEqual([r[1] for r in rows], ["relay", "poster"])
        self.assertEqual([r[3] for r in rows], ["2026-12-02T15:48:13Z", "2026-12-02T15:49:02Z"])
        self.assertTrue(all(r[2] for r in rows))
        self.assertTrue(all(lead["payer_keys"] == [] for lead in stored))
        self.assertEqual({(lead["author"], lead["contact"]) for lead in stored}, {
            ("ST 社区原帖作者（未署名，试产设备开发者）", None),
            ("Jimmy（DigiKey TechForum 原帖作者）", "Jimmy（DigiKey TechForum 原帖作者）"),
            ("Brian（DigiKey 工作人员，转述客户需求）", "Brian（DigiKey 工作人员，转述客户需求）")})

    def test_changed_manifest_under_same_batch_id_is_refused_before_any_write(self):
        demand_pilot.import_batch(self.db, now=NOW)
        before = self._counts()
        data = _manifest()
        data["leads"][0]["title"] = "改过的标题"
        with self.assertRaises(demand_pilot.DemandPilotError):
            demand_pilot.import_batch(self.db, _write(self.base, "edited.json", data), now=NOW)
        replaced = dict(data, leads=_second_batch()["leads"])      # 换光 lead_id，仍是同一 batch_id
        with self.assertRaises(demand_pilot.DemandPilotError):
            demand_pilot.import_batch(self.db, _write(self.base, "replaced.json", replaced), now=NOW)
        self.assertEqual(self._counts(), before)

    def test_same_post_in_another_batch_rolls_the_whole_batch_back(self):
        demand_pilot.import_batch(self.db, now=NOW)
        before = self._counts()
        other = _second_batch()
        other["leads"].append(dict(json.loads(json.dumps(_manifest()["leads"][1])), lead_id="ublox-duplicate"))
        other["leads"][-1]["post_url"] = "https://forum.digikey.com/t/73354/4?utm_source=x#p4"   # 无 slug 带楼层
        other["leads"].append(dict(json.loads(json.dumps(_manifest()["leads"][2])), lead_id="led-duplicate"))
        with self.assertRaises(demand_pilot.DemandPilotError) as ctx:
            demand_pilot.import_batch(self.db, _write(self.base, "clash.json", other), now=NOW)
        self.assertIn("ublox-duplicate", str(ctx.exception))
        self.assertIn("整批回滚", str(ctx.exception))
        self.assertEqual(self._counts(), before)                    # 连不撞键的 other-part-xyz 也没进库

    def test_uninitialized_and_procurement_history_databases_are_refused(self):
        empty = self.base / "empty.sqlite"
        empty.touch()
        history = self.base / "ops-003.sqlite"
        with closing(sqlite3.connect(history)) as conn:
            conn.execute("CREATE TABLE evidence (id TEXT)")
        for target in (empty, history, self.base / "missing.sqlite"):
            with self.subTest(target.name), self.assertRaises(demand_pilot.DemandPilotError):
                demand_pilot.import_batch(target, now=NOW)

    def test_bad_manifest_from_database_level_leaves_nothing(self):
        data = _manifest()
        data["batch_id"] = "demand-broken"
        del data["leads"][-1]["parts"][0]["manufacturer"]
        with self.assertRaises(demand_pilot.DemandPilotError):
            demand_pilot.import_batch(self.db, _write(self.base, "broken.json", data), now=NOW)
        self.assertEqual(self._counts()["demand_batches"], 0)
        self.assertEqual(demand_pilot.list_states(self.db), [])


class _AppBase(unittest.TestCase):
    def _build(self, *, replay_only: bool):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        # 历史批次数据是回放样本：普通服务在 data/ 缺历史批次时会自动回退成这种展示（app.store.mode == replay）
        shutil.copytree(DEMO, base / "web-demo")
        store = webstore.Store(base / "web-demo", "replay")
        self.assertEqual(store.startup()["fatal"], [])
        wb = workbench.WorkbenchStore(base / "ops.sqlite", ROOT, extra_roots=(base,), replay_only=replay_only)
        self.addCleanup(wb.close)
        return web.App(store, workbench=wb)

    def _get(self, app, path):
        status, ctype, body = app.get(path, "127.0.0.1:8765")
        return status, ctype, body.decode("utf-8")

    def _post_import(self, app, data_file):
        status, ctype, body = app.post("/demand-pilot/import", "127.0.0.1:8765",
                                       urlencode_bytes({"data_file": str(data_file)}), {})
        return status, ctype, json.loads(body.decode("utf-8"))


def urlencode_bytes(form: dict) -> bytes:
    from urllib.parse import urlencode

    return urlencode(form).encode("utf-8")


class NormalServiceTests(_AppBase):
    """普通服务：即使历史批次页面自动回退成回放样本（store.mode == replay），只要不是显式 --replay 就照常。"""

    def setUp(self):
        self.app = self._build(replay_only=False)

    def test_navigation_tab_present_on_normal_entry(self):
        status, _, html = self._get(self.app, "/scouts")
        self.assertEqual(status, 200)
        self.assertIn('<a class="tab" href="/demand-pilot">需求线索</a>', html)

    def test_import_endpoint_is_idempotent_and_status_returns_json(self):
        first = _manifest()
        self.assertEqual(self._counts(), 0)
        status, ctype, state = self._post_import(self.app, demand_pilot.DATA_FILE)
        self.assertEqual((status, ctype.split(";")[0]), (200, "application/json"))
        self.assertEqual((state["leads"], state["receipts"], state["buyer_confirmed"], state["validated"]), (3, 2, 0, 0))
        status, _, state = self._post_import(self.app, demand_pilot.DATA_FILE)
        self.assertEqual(state["actions"]["leads_added"], 0)
        self.assertEqual(self._counts(), 30)                       # 1 批 + 3 线索 + 24 证据 + 2 回执

        status, ctype, body = self._get(self.app, "/demand-pilot?format=json")
        self.assertEqual((status, ctype.split(";")[0]), (200, "application/json"))
        batches = json.loads(body)["batches"]
        self.assertEqual([(b["batch_id"], b["leads"], b["receipts"]) for b in batches],
                         [("demand-pilot-20261202", 3, 2)])
        self.assertEqual(batches[0]["matured"], 0)
        self.assertTrue(first)                                     # 清单变量仍可用于后续断言

    def test_manifest_outside_project_is_refused(self):
        outside = Path(self._tmp_outside()) / "leads.json"
        shutil.copy(demand_pilot.DATA_FILE, outside)
        status, _, payload = self._post_import(self.app, outside)
        self.assertEqual((status, payload["ok"]), (409, False))
        self.assertIn("项目目录内", payload["error"])

    def _tmp_outside(self) -> str:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return tmp.name

    def _counts(self):
        with closing(sqlite3.connect(self.app.workbench.db_path)) as conn:
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            return sum(conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                       for t in TABLES[:4] if t in names)

    def test_index_links_both_batches_with_independent_counts(self):
        self._post_import(self.app, demand_pilot.DATA_FILE)
        # 清单须在项目目录或工作台登记的额外根目录内：用工作台库所在的测试目录
        other = _write(self.app.workbench.db_path.parent, "other.json", _second_batch())
        status, _, payload = self._post_import(self.app, other)
        self.assertEqual((status, payload["leads"]), (200, 1))
        status, ctype, html = self._get(self.app, "/demand-pilot")
        self.assertEqual((status, ctype), (200, "text/html; charset=utf-8"))
        self.assertIn('class="tab is-active" href="/demand-pilot"', html)
        self.assertIn('data-demand-batch="demand-pilot-20261202"', html)
        self.assertIn('data-demand-batch="demand-other"', html)
        self.assertIn('href="/demand-pilot/demand-pilot-20261202"', html)
        self.assertIn('href="/demand-pilot/demand-other"', html)
        for key, value in (("leads", 4), ("receipts", 2), ("buyer_confirmed", 0), ("validated", 0)):
            self.assertIn(f'id="demand-total-{key}">{value}<', html)
        self.assertIn("观察期已满 0 条，未满 4 条；未满不给确认率", html)
        self.assertIn('<td class="mono">2026-12-17 00:00:00+0800</td>', html)
        self.assertNotIn("%<", html.split('id="demand-total-buyer_confirmed"')[1].split("</div>")[0])
        self.assertNotIn("尚未导入", html)
        self.assertIsNone(re.search(r">\d+/\d+<", html))         # 没有任何 x/y 形式的比率

    def test_batch_page_lists_leads_with_statuses(self):
        self._post_import(self.app, demand_pilot.DATA_FILE)
        status, _, html = self._get(self.app, "/demand-pilot/demand-pilot-20261202")
        self.assertEqual(status, 200)
        self.assertEqual(html.count('data-demand-lead="demand-pilot-20261202/'), 3)
        self.assertIn('href="/demand-pilot/demand-pilot-20261202/ublox-lea-6h-0-001"', html)
        self.assertIn("72 小时", html)
        self.assertIn("2026-12-02", html)
        self.assertIn('data-post-key="forum.digikey.com/t/73354"', html)
        for label in ("待人工跟进", "已联系发帖人", "已联系转述人"):
            self.assertIn(label, html)
        with self.assertRaises(web.NotFound):                     # 未导入的批次不开页
            self._get(self.app, "/demand-pilot/demand-other")
        # 没有 author / contact 字段的清单（次批）：批次页与详情页照常渲染，作者显示未知
        bare = _second_batch()
        for lead in bare["leads"]:
            lead.pop("author", None)
            lead.pop("contact", None)
        other = _write(self.app.workbench.db_path.parent, "bare.json", bare)
        status, _, payload = self._post_import(self.app, other)
        self.assertEqual((status, payload["leads"]), (200, 1))
        status, _, html = self._get(self.app, "/demand-pilot/demand-other")
        self.assertEqual(status, 200)
        self.assertEqual(html.count('data-demand-lead="demand-other/'), 1)
        self.assertIn("未知</span>", html)
        status, _, html = self._get(self.app, "/demand-pilot/demand-other/other-part-xyz")
        self.assertEqual((status, "<dt>作者</dt><dd>未知</dd>" in html), (200, True))
        self.assertIn("<dt>联系人</dt><dd>尚未联系</dd>", html)

    def test_lead_details_show_parts_posts_channels_and_outbound_receipts(self):
        self._post_import(self.app, demand_pilot.DATA_FILE)
        expected = {
            "st-stm32l433rct6p": (("STM32L433RCT6P", "STM32L443RCT6", "STM32L433RCT6"), 8, 0),
            "ublox-lea-6h-0-001": (("LEA-6H-0-001", "MAX-M10S-00B"), 5, 1),
            "led-ld-cu3536af": (("LD-CU3536AF", "APC-12-350", "LC12-0350P-120-C"), 11, 1),
        }
        all_html = ""
        for lead_id, (parts, evidence, receipts) in expected.items():
            status, _, html = self._get(self.app, f"/demand-pilot/demand-pilot-20261202/{lead_id}")
            self.assertEqual(status, 200, lead_id)
            all_html += html
            for part in parts:
                self.assertIn(part, html)
            self.assertIn(f"共 {evidence} 条", html)
            self.assertEqual(html.count('data-demand-evidence="'), evidence)
            self.assertEqual(html.count('data-demand-receipt="'), receipts)
            self.assertIn("未确认（无买家来向确认）", html)
            self.assertIn("未建询价任务", html)
            self.assertIn("观察期止（北京时间，保守）", html)
            self.assertIn("2026-12-17 00:00+0800", html)
        self.assertEqual(all_html.count("Jimmy（DigiKey TechForum 原帖作者）</dd>"), 2)   # 作者、联系人各一
        self.assertIn("<dt>作者</dt><dd>ST 社区原帖作者（未署名，试产设备开发者）</dd>", all_html)
        self.assertIn("<dt>联系人</dt><dd>尚未联系</dd>", all_html)
        for url in REPLY_URLS:
            self.assertIn(f'href="{url}"', all_html)
        # 三个详情页各有一个「我方外发回执」卡片标题，两条回执各带一个徽标
        self.assertEqual(all_html.count("我方外发"), 5)
        self.assertIn("联系角色 · 转述人", all_html)
        self.assertIn("联系角色 · 发帖人", all_html)

    def test_lead_is_not_visible_under_another_batch_and_unknown_is_404(self):
        self._post_import(self.app, demand_pilot.DATA_FILE)
        for path in ("/demand-pilot/demand-pilot-20261203/ublox-lea-6h-0-001",
                     "/demand-pilot/demand-pilot-20261202/does-not-exist",
                     "/demand-pilot/does-not-exist"):
            with self.subTest(path), self.assertRaises(web.NotFound):
                self._get(self.app, path)

    def test_page_for_database_without_batch_reports_not_imported(self):
        html = demand_pilot.render_index(Path(self.app.workbench.db_path).with_name("missing.sqlite"), "")
        self.assertIn("尚未导入", html)
        self.assertNotIn('data-demand-batch="', html)


class ReplayServiceTests(_AppBase):
    """显式 --replay（wb.replay_only）：不列运营线索，拒绝导入，库文件名无关。"""

    def test_pages_show_notice_even_if_database_already_holds_leads(self):
        app = self._build(replay_only=True)
        demand_pilot.import_batch(app.workbench.db_path, now=NOW)       # 绕过服务直接写库，模拟自定义文件名的回放库
        self.assertEqual(len(demand_pilot.list_states(app.workbench.db_path)), 1)
        for path in ("/demand-pilot", "/demand-pilot/demand-pilot-20261202",
                     "/demand-pilot/demand-pilot-20261202/ublox-lea-6h-0-001"):
            status, _, html = self._get(app, path)
            self.assertEqual(status, 200)
            self.assertIn("不展示运营线索", html)
            self.assertNotIn('data-demand-batch=', html)
            self.assertNotIn("LEA-6H-0-001", html)
            self.assertNotIn(REPLY_URLS[0], html)

    def test_import_endpoint_refuses_replay_workbench_regardless_of_file_name(self):
        app = self._build(replay_only=True)
        status, _, payload = self._post_import(app, demand_pilot.DATA_FILE)
        self.assertEqual((status, payload["ok"]), (409, False))
        self.assertIn("--replay", payload["error"])
        self.assertEqual(demand_pilot.list_states(app.workbench.db_path), [])


class CliTests(unittest.TestCase):
    """真实回环套接字 + 子进程 CLI：status 返回 JSON，import 走运行中的普通工作台。"""

    def _serve(self, app):
        server = web.Server(0, app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{port}"

    def test_status_json_and_idempotent_import_through_running_service(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        wb = workbench.WorkbenchStore(base / "ops.sqlite", ROOT, extra_roots=(base,))
        self.addCleanup(wb.close)
        app = web.App(webstore.Store(base / "ops-root", "operational"), workbench=wb)
        url = self._serve(app)
        host = url.rsplit(":", 1)[1]

        def cli(*args):
            return subprocess.run([sys.executable, "-m", "pigsy_scout.demand_pilot", *args],
                                  cwd=ROOT, capture_output=True, text=True)

        proc = cli("status", "--url", url)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"batches": []})
        for _ in range(2):
            proc = cli("import", "--url", url)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            state = json.loads(proc.stdout)
        self.assertEqual((state["leads"], state["receipts"], state["buyer_confirmed"], state["validated"]), (3, 2, 0, 0))
        self.assertEqual(state["actions"]["leads_added"], 0)
        proc = cli("status", "--url", url)
        self.assertEqual([(b["batch_id"], b["leads"], b["receipts"]) for b in json.loads(proc.stdout)["batches"]],
                         [("demand-pilot-20261202", 3, 2)])
        proc = cli("import", "--url", f"http://example.com:{host}")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("回环", proc.stderr)


if __name__ == "__main__":
    unittest.main()
