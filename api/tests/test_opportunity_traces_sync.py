"""各入口的整包计数同步（G2 LOT · D3 · WIRE）。

同一份合成数据（同连接器、同公告、同轮次：两个标段 + 一条整份公告）下，这些入口必须同口径——
全部标段覆盖且无操作时计 2，补核查记录或有任务后整包回来计 3：
领域工作台直接构造的商机中心（recompute.py:305 与部分测试的构造方式）、商机中心（组合根注入视图）、
UI 2.0 工作概览、旧首页 /scouts 与 W4.2 /overview（旧服务的 FollowStore）。
只用隔离临时库与回环服务；公告全部是合成的，不对应任何真实买家。
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock
import urllib.parse
import urllib.request

from api import admin
from api.business_materials import BusinessMaterials
from api.opportunities import OpportunityCenter
from api.tests.test_admin import AdminServer, make_admin_config
from api.verification_notes import VerificationNotes
from pigsy_scout import (find_tender, opportunity_traces, validation, web, webassess, webfollow, webfollow_ui,
                         workbench)

REPO = Path(__file__).resolve().parents[2]
CONNECTOR = find_tender.CONNECTOR
LIST, UI2_OVERVIEW = "/api/v1/admin/opportunities", "/api/v1/admin/overview"
ROUND, LOTS = "round-wire", ("LOT-1", "LOT-2")
NOTE = "模拟数据：G2 WIRE 判据同步用合成公告，不对应任何真实买家。"
CLEAN, PLAIN, TASK = "ocds-wire-clean", "ocds-wire-plain", "ocds-wire-task"
ALIAS_A, ALIAS_B = "ocds-wire-a", "ocds-wire-b"
MATERIAL, HANDOVER, ESTIMATE, ACTION = "ocds-wire-material", "ocds-wire-handover", "ocds-wire-estimate", "ocds-wire-action"
NOTICES = (CLEAN, PLAIN, TASK, ALIAS_A, ALIAS_B, MATERIAL, HANDOVER, ESTIMATE, ACTION)
WINDOW = 3650
NOTE_BODY = {"question": "整包是否就是这两个标段？", "result": "partial", "note": "合成明细",
             "evidence_ref": "wire://note", "operator": "WIRE 运营"}


def key(*parts: str) -> str:
    return json.dumps(list(parts), ensure_ascii=False)


def release(ocid: str) -> dict:
    """一条合成的采购公告记录（OCDS 结构）：tender.id 是轮次，lots 是两个标段。"""

    return {
        "ocid": ocid, "id": f"rel-{ocid}", "date": "2026-10-30T09:00:00Z", "tag": ["tender"],
        "buyer": {"id": "B-WIRE", "name": "合成买方 WIRE"},
        "tender": {
            "id": ROUND, "title": f"【合成】WIRE 需求 {ocid}", "status": "active",
            "mainProcurementCategory": "goods",
            "classification": {"scheme": "CPV", "id": "30000000", "description": "合成分类"},
            "tenderPeriod": {"endDate": "2027-06-30T12:00:00Z"},
            "value": {"amount": 50000, "currency": "GBP"},
            "lots": [{"id": lot, "title": f"标段 {lot}"} for lot in LOTS],
            "items": [{"id": f"item-{i}", "relatedLot": lot} for i, lot in enumerate(LOTS)],
        },
    }


def lots_only(ocid: str) -> tuple[list[str], bool]:
    """计 2：只有两个标段，整包只在旁路清单。"""

    return [key(ocid, ROUND, lot) for lot in LOTS], True


def with_whole(ocid: str) -> tuple[list[str], bool]:
    """计 3：整包与两个标段都计。"""

    return sorted([key(ocid, "*"), *[key(ocid, ROUND, lot) for lot in LOTS]]), False


def tally(counted: set[str], side: set[str], position: str) -> tuple[list[str], bool]:
    """这条公告位置计了几条（线索键），以及整包是否只列在旁路清单。"""

    return sorted(k for k in counted if json.loads(k)[0] == position), key(position, "*") in side


def overview_of(fs: webfollow.FollowStore) -> dict:
    """装着合成标段的那个数据类的首页指标（宽窗口）。"""

    for data_class in webfollow.DATA_CLASSES:
        overview = fs.overview_metrics(data_class=data_class, window_days=WINDOW)
        if overview["stats"]["discovered"]:
            return overview
    raise AssertionError("合成标段不在任何数据类里")


def seed_shape(wb, directory: Path) -> dict:
    """两个回放源装同一批合成公告：按标段的 Scout 识别出两个标段，关截止规则的 Scout 另给出整份公告条目。"""

    for name in ("lots", "whole"):
        path = directory / "wire" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "uri": f"pigsy-scout://wire-simulated/{name}", "version": "1.1",
            "publishedDate": "2026-10-30T09:00:00Z", "publisher": {"name": "WIRE 合成样本（非真实来源）"},
            "releases": [release(ocid) for ocid in NOTICES]}, ensure_ascii=False), encoding="utf-8")
        wb.create_source(
            source_id=f"wire-{name}", name=f"WIRE 合成回放源 {name}", connector=CONNECTOR,
            access_mode="replay_file", description=NOTE, data_scope="合成 OCDS 公告（模拟）",
            auth_subject="合成样本（无真实授权）", allowed_purposes=["procurement_scouting"], usage_policy="allowed",
            auth_note=NOTE, rate_limit_per_hour=120, endpoint_or_path=str(path))
    runs = {}
    for index, name in enumerate(("lots", "whole")):
        config = workbench.default_scout_config("procurement", f"wire-{name}")
        if name == "whole":
            config["screening"]["tender_deadline_enabled"] = False
        scout = wb.create_scout(name=f"WIRE {'按标段' if name == 'lots' else '截止规则关闭'}",
                                path_type="procurement", config=config)
        wb.set_scout_status(scout["scout_id"], "enabled")
        run = wb.start_run(scout["scout_id"], observed_at=f"2026-11-0{index + 1}T08:00:00Z",
                           evaluated_at=webfollow.utc_now(), sync=True)
        assert run["status"] == "succeeded", run.get("error_message")
        runs[name] = run
    return runs


def insert_full(db_path, table: str, **values) -> None:
    """往真实表里落一行：没给的非空列填合成值，JSON 列填 {}。只用于没有简便可信写入口的两张表。"""

    with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
        info = conn.execute(f"PRAGMA table_info({table})").fetchall()
        names = [row[1] for row in info if ((row[3] and row[4] is None) or row[5])
                 and not (row[5] and row[2].upper() == "INTEGER")]  # 自增主键由 SQLite 分配
        assert names, f"{table} 不存在：先用它自己的建表入口把表建起来"
        conn.execute(
            f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
            [values.get(name, "{}" if name.endswith("_json") else "synthetic") for name in names])
        conn.commit()


def open_task_on_whole(fs: webfollow.FollowStore, ocid: str, data_class: str) -> int:
    """经领域层给整包条目登记一个验证任务（已记录数据的形状：任务关联的线索键是整包自己的键）。"""

    meta = {"opportunity_key": f"{CONNECTOR}|{ocid}|*|*", "lead_key": key(ocid, "*"), "data_class": data_class,
            "item_key": f"{ocid}|*|*", "title": "合成公告", "buyer_display": "合成买方"}
    at = "2026-11-03T08:00:00Z"
    with fs._conn() as conn:
        task, created = fs.open_validation_task_in_tx(
            conn, entry={"candidate_id": f"{ocid}|*|*"}, kind="inquiry", source=CONNECTOR,
            data_class=data_class, scope_key=validation.scope_key("tender", CONNECTOR, ocid, "*", "*"),
            payer_keys=["payer-1"], quote_deadline_hours=72, model_id="ranking@1", rule_id="tender_deadline",
            rule_version="1.0.0", config_path="workbench:scout:version", config_version="v1", inputs_path="",
            inputs_sha256="0" * 64, evaluated_at=at, opened_at=at, due_at="2026-12-20T08:00:00Z",
            owner="合成运营", question="合成问题", link_meta=meta)
    assert created, "整包上没有重复建任务"
    return task["task_id"]


def get(base: str, path: str) -> tuple[int, str]:
    with urllib.request.urlopen(base + path, timeout=15) as resp:
        return resp.status, resp.read().decode("utf-8", errors="replace")


def kpi_number(page: str, name: str) -> str:
    """旧首页五项指标里某一项显示的数字（KPI 格子里的数值）。"""

    start = page.index(f'data-kpi="{name}"')
    return re.search(r">(\d+)<", page[start:start + 400]).group(1)


AS_OF = "2026-12-12T00:00:00Z"


def overview_panel_at_fixed_time(fs: webfollow.FollowStore) -> tuple[str, str]:
    """W4.2 概览页的地址与它应当呈现的面板。页面每张卡片的链接都带统计时点，整段比较必须钉住同一个时点。"""

    overview = fs.overview_metrics(data_class=overview_of(fs)["data_class"], as_of=AS_OF, window_days=WINDOW)
    path = f"/overview?mode=simulated&window_days={WINDOW}&as_of={urllib.parse.quote(AS_OF, safe='')}"
    return path, webfollow_ui.render_overview_panel(overview)


class OldServer:
    """旧服务的真实启动入口（回环、临时端口），和 tests/test_webfollow_normal_entry.py 同一做法。"""

    def __init__(self, db_path: Path):
        self.server, _ = web.open_server(0, REPO, replay=True, workbench_db=db_path)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def store(self) -> webfollow.FollowStore:
        return self.server.app.follow_router.follow_store

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        with contextlib.suppress(Exception):
            self.server.app.workbench.close()


class Surfaces(unittest.TestCase):
    """各入口对每条公告的计数。center 是带注入视图的商机中心，bare 是直接构造的，homepage 是旧首页口径的实例。"""

    wb = None
    center: OpportunityCenter | None = None
    bare: OpportunityCenter | None = None
    homepage: webfollow.FollowStore | None = None

    @staticmethod
    def snapshot(center: OpportunityCenter) -> tuple[set[str], set[str]]:
        snap = center._snapshot(admin.read_time())
        return {row["lead_key"] for row in snap.rows}, {row["lead_key"] for row in snap.not_counted}

    def tallies(self, position: str) -> dict[str, tuple[list[str], bool]]:
        overview = overview_of(self.homepage)
        out = {"旧首页与W4.2": tally({row["lead_key"] for row in overview["drilldown"]["discovered"]},
                                   {row["lead_key"] for row in overview["whole_notice_not_counted"]}, position)}
        for name, center in (("商机中心", self.center), ("领域工作台", self.bare)):
            if center is not None:
                out[name] = tally(*self.snapshot(center), position)
        return out

    def assertCounted(self, position: str, expected: tuple[list[str], bool]) -> None:
        tallies = self.tallies(position)
        self.assertEqual(tallies, {name: expected for name in tallies})


class OldWorkbenchTest(Surfaces):
    """旧服务正常入口自己建的库：从没有管理 API（旧库）。旧首页与 W4.2 读的 FollowStore 由组合根接入判据。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-wire-old-")
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.old = OldServer(cls.tmp / "workbench.sqlite")
        cls.wb, cls.homepage = cls.old.server.app.workbench, cls.old.store
        with contextlib.closing(sqlite3.connect(str(cls.wb.db_path))) as conn:
            cls.tables_before_center = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
        cls.wb.extra_roots = (*cls.wb.extra_roots, cls.tmp)
        cls.runs = seed_shape(cls.wb, cls.tmp)
        cls.bare = OpportunityCenter(cls.wb)  # 复算（recompute.py:305）的构造方式：不带外部注入

    @classmethod
    def tearDownClass(cls):
        cls.old.close()
        cls._tmp.cleanup()

    def test_00_old_homepage_and_w42_count_two_on_an_old_database(self):  # 00：排在任何写操作之前
        self.assertFalse([name for name in self.tables_before_center if name.startswith("admin_")],
                         "旧库：一张管理表都没有")
        self.assertIsNotNone(self.homepage.operator_traces_view, "组合根给旧首页与 W4.2 的实例接了判据")
        self.assertEqual((self.bare.notes_view, self.bare.materials_view, self.bare.handover_view), (None, None, None))
        self.assertIs(self.bare.fs.operator_traces_view.__self__, self.bare)
        for ocid in NOTICES:
            self.assertCounted(ocid, lots_only(ocid))
        overview = overview_of(self.homepage)
        status, page = get(self.old.base, "/scouts?mode=simulated&window_days=3650")
        self.assertEqual((status, "待接入" in page), (200, False))
        self.assertEqual(kpi_number(page, "discovered"), str(overview["stats"]["discovered"]),
                         "旧首页「发现商机」显示的就是这个实例的数")
        path, expected_panel = overview_panel_at_fixed_time(self.homepage)
        status, panel = get(self.old.base, path)
        self.assertEqual(status, 200)
        self.assertIn(expected_panel, panel, "W4.2 概览页面就是这个实例的指标")

    def test_the_first_note_ever_brings_the_whole_notice_back(self):
        self.assertCounted(PLAIN, lots_only(PLAIN))
        whole_id = self.bare.opportunity_id(overview_of(self.homepage)["data_class"], key(PLAIN, "*"))
        notes = VerificationNotes(self.wb.db_path)
        self.assertEqual(notes.list(whole_id), [], "表还没建：读不到记录")
        notes.append("workbench_opportunity", whole_id, {**NOTE_BODY, "idempotency_key": "wire-old-note"},
                     digest="0" * 64, recorded_at="2026-12-01T08:00:00Z")
        self.assertCounted(PLAIN, with_whole(PLAIN))
        for ocid in (CLEAN, ALIAS_A):  # 没碰过的公告不受影响（TASK 另有任务用例）
            self.assertCounted(ocid, lots_only(ocid))
        path, expected_panel = overview_panel_at_fixed_time(self.homepage)
        status, panel = get(self.old.base, path)
        self.assertIn(expected_panel, panel)
        status, page = get(self.old.base, "/scouts?mode=simulated&window_days=3650")
        self.assertEqual(kpi_number(page, "discovered"), str(overview_of(self.homepage)["stats"]["discovered"]),
                         "旧首页的发现商机数跟着多出整包这一条")

    def test_a_task_on_the_whole_notice_keeps_it_counted(self):
        self.assertCounted(TASK, lots_only(TASK))
        open_task_on_whole(self.homepage, TASK, overview_of(self.homepage)["data_class"])
        self.assertCounted(TASK, with_whole(TASK))

    def test_a_failed_read_keeps_the_whole_notice_counted(self):
        self.assertCounted(CLEAN, lots_only(CLEAN))
        with mock.patch.object(opportunity_traces, "_traced", side_effect=sqlite3.OperationalError("disk I/O error")):
            self.assertCounted(CLEAN, with_whole(CLEAN))
        self.assertCounted(CLEAN, lots_only(CLEAN))


class AdminSurfacesTest(Surfaces):
    """管理 API 建的库：商机中心带组合根注入的视图；直接构造的商机中心与旧首页口径的实例读同一张库。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-wire-admin-")
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp))
        cls.srv.token = cls.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        cls.admin = cls.srv.app.state.admin
        cls.wb, cls.center = cls.admin.wb, cls.admin.opportunities
        cls.wb.extra_roots = (*cls.wb.extra_roots, cls.tmp)
        cls.runs = seed_shape(cls.wb, cls.tmp)
        cls.bare = OpportunityCenter(cls.wb)  # recompute.py:305 与部分测试的构造方式
        cls.homepage = webfollow.FollowStore(cls.wb.db_path, workbench=cls.wb,
                                             assessment_store=webassess.AssessmentStore(cls.wb.db_path))
        cls.homepage.operator_traces_view = opportunity_traces.table_view(cls.wb.db_path, cls.wb)  # 同 pigsy_scout/web.py

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    def dc(self) -> str:
        return overview_of(self.center.fs)["data_class"]

    def ref(self, *parts: str) -> str:
        return self.center.opportunity_id(self.dc(), key(*parts))

    def whole_row(self, position: str) -> dict:
        """这条公告的整包行，带上数据类（与商机中心快照里的行同一形状）。"""

        overview = overview_of(self.center.fs)
        for row in (*overview["drilldown"]["discovered"], *overview["whole_notice_not_counted"]):
            if row["lead_key"] == key(position, "*"):
                return {**row, "data_class": overview["data_class"]}
        raise AssertionError(f"{position} 的整包行不在指标里")

    def branches(self, row: dict) -> tuple[bool | None, bool | None, bool | None]:
        """同一行经三种读法的结论：注入视图的商机中心、共享判据直接读表、直接构造的商机中心。"""

        refs = [self.center.opportunity_id(row["data_class"], row["lead_key"]), *self.center._earlier_refs(row)]
        return (self.center.operator_traces(row),
                opportunity_traces.operator_traces(self.wb.db_path, row, refs=refs),
                self.bare.operator_traces(row))

    def items(self) -> list[dict]:
        status, body = self.srv.req("GET", f"{LIST}?{urllib.parse.urlencode({'page_size': 100})}")
        self.assertEqual(status, 200, body)
        return body["data"]["items"]

    def assert_ui2_overview_counts_what_the_center_lists(self) -> None:
        status, body = self.srv.req("GET", UI2_OVERVIEW)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["opportunities"]["total"], len(self.items()), "UI 2.0 工作概览与商机中心列表")
        self.assertEqual(body["data"]["opportunities"]["total"], len(self.snapshot(self.center)[0]))

    def test_00_every_surface_counts_two_while_nothing_was_done(self):  # 00：排在任何写操作之前
        self.assertIs(self.center.fs.operator_traces_view.__self__, self.center, "商机中心自己的实例在构造时接好")
        self.assertEqual((self.bare.notes_view, self.bare.materials_view, self.bare.handover_view), (None, None, None))
        for ocid in NOTICES:
            self.assertCounted(ocid, lots_only(ocid))
            self.assertEqual(sorted(item["item_key"] for item in self.items() if item["item_key"].startswith(f"{ocid}|")),
                             [f"{ocid}|{ROUND}|{lot}" for lot in LOTS], f"{ocid}：列表里只有两个标段")
        self.assert_ui2_overview_counts_what_the_center_lists()
        self.assertEqual(self.branches(self.whole_row(CLEAN)), (False, False, False), "无操作：三种读法都确认没有痕迹")

    def test_a_note_written_through_the_center_brings_the_whole_back_on_every_surface(self):
        self.assertCounted(PLAIN, lots_only(PLAIN))
        whole_id = self.ref(PLAIN, "*")
        status, body = self.srv.req("POST", f"{LIST}/{whole_id}/notes", {**NOTE_BODY, "idempotency_key": "wire-note"})
        self.assertEqual(status, 200, body)
        self.assertCounted(PLAIN, with_whole(PLAIN))
        self.assertEqual(sorted(item["item_key"] for item in self.items() if item["item_key"].startswith(f"{PLAIN}|")),
                         [f"{PLAIN}|*|*", *[f"{PLAIN}|{ROUND}|{lot}" for lot in LOTS]])
        self.assert_ui2_overview_counts_what_the_center_lists()
        self.assertEqual(self.branches(self.whole_row(PLAIN)), (True, True, True), "落库之后：视图与读表两种读法一致")

    def test_a_trace_left_before_a_merge_is_still_seen_under_the_old_reference(self):
        merged = f"{CONNECTOR}:{ALIAS_A}"
        self.assertCounted(ALIAS_A, lots_only(ALIAS_A))
        self.assertCounted(ALIAS_B, lots_only(ALIAS_B))
        status, body = self.srv.req("POST", f"{LIST}/{self.ref(ALIAS_B, '*')}/notes",
                                    {**NOTE_BODY, "idempotency_key": "wire-note-old"})
        self.assertEqual(status, 200, body)
        self.assertCounted(ALIAS_B, with_whole(ALIAS_B))  # 还没归并：带痕迹的整包照常计
        self.center.fs.add_merge_group([f"{CONNECTOR}:{ALIAS_A}", f"{CONNECTOR}:{ALIAS_B}"], note="WIRE 合成归并")
        self.assertCounted(merged, with_whole(merged))  # 归并后：痕迹留在旧引用下，三个入口都看得到
        row = self.whole_row(merged)
        self.assertIn(self.ref(ALIAS_B, "*"), self.center._earlier_refs(row), "记下核查记录时的引用成了归并前引用")
        self.assertEqual(opportunity_traces.traced_refs(self.wb, row),
                         [self.ref(merged, "*"), *self.center._earlier_refs(row)],
                         "共享判据枚举的引用与商机中心同一份")
        self.assertEqual(self.branches(row), (True, True, True))
        self.assert_ui2_overview_counts_what_the_center_lists()

    def test_each_kind_of_stored_trace_reads_the_same_through_views_and_through_tables(self):
        dc, db = self.dc(), self.wb.db_path
        material = f"{dc}/{key(MATERIAL, '*')}"
        BusinessMaterials(db).ensure_schema()  # 这张表在装载第一份清单前并不存在：先按它自己的 DDL 建起来
        insert_full(db, "admin_business_materials", scope="workbench_opportunity", subject=material,
                    payload_json=json.dumps({"scope": "workbench_opportunity", "subject": material}))
        insert_full(db, "webfollow_handovers", handover_id="ho-synthetic", stage="implementation", data_class=dc,
                    opportunity_key=f"{CONNECTOR}|{HANDOVER}|*|*")
        resolved = webassess.WorkbenchResolver(self.wb).resolve(self.runs["whole"]["run_id"], f"{ESTIMATE}|*|*")
        self.center.assessments.save_assessment(
            candidate=resolved.candidate, context=resolved.context, scenario_kind="baseline",
            scenario_name="基准估算", evidence_rows=resolved.evidence_rows)
        action_id = self.ref(ACTION, "*")
        with contextlib.closing(sqlite3.connect(str(db))) as conn:
            conn.execute(
                "INSERT INTO admin_opportunity_actions (scope, idem_key, digest, opportunity_id, action_id, action, "
                "task_id, event_id, operator, reason, recorded_at, result_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f"{admin.ADMIN_PREFIX}/opportunities/{action_id}/actions", "wire-action", "0" * 64, action_id,
                 "act-synthetic", "open_task", None, None, "WIRE 运营", "", "2026-12-01T08:00:00Z", "{}"))
            conn.commit()
        for ocid, label in ((MATERIAL, "可信资料"), (HANDOVER, "项目交接"), (ESTIMATE, "收益评估"), (ACTION, "动作登记")):
            with self.subTest(trace=label):
                self.assertCounted(ocid, with_whole(ocid))
                self.assertEqual(self.branches(self.whole_row(ocid)), (True, True, True))
        for ocid in (CLEAN, TASK):
            self.assertCounted(ocid, lots_only(ocid))

    def test_a_failed_read_cannot_confirm_absence_so_the_whole_notice_stays_counted(self):
        self.assertCounted(CLEAN, lots_only(CLEAN))
        with mock.patch.object(opportunity_traces, "_traced", side_effect=sqlite3.OperationalError("disk I/O error")):
            self.assertCounted(CLEAN, with_whole(CLEAN))
            self.assertEqual(self.branches(self.whole_row(CLEAN)), (None, None, None), "读不出来：无法确认")

        def unreadable(opportunity):
            raise RuntimeError("读不出来")

        with mock.patch.object(self.center, "notes_view", unreadable):
            self.assertIsNone(self.center.operator_traces(self.whole_row(CLEAN)), "视图读不出来：无法确认")
        self.assertCounted(CLEAN, lots_only(CLEAN))

    def test_the_old_server_entry_shows_what_the_center_counts(self):
        expected = overview_of(self.center.fs)
        copy = self.tmp / "for-old-server.sqlite"
        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as source:
            with contextlib.closing(sqlite3.connect(str(copy))) as target:
                source.backup(target)
        old = OldServer(copy)
        try:
            shown = overview_of(old.store)
            self.assertEqual(shown["stats"]["discovered"], expected["stats"]["discovered"], "旧首页口径与商机中心同一份计数")
            self.assertEqual(sorted(row["lead_key"] for row in shown["whole_notice_not_counted"]),
                             sorted(row["lead_key"] for row in expected["whole_notice_not_counted"]))
            status, _ = get(old.base, "/scouts?mode=simulated&window_days=3650")
            self.assertEqual(status, 200)
            path, expected_panel = overview_panel_at_fixed_time(old.store)
            status, panel = get(old.base, path)
            self.assertEqual(status, 200)
            self.assertIn(expected_panel, panel)
        finally:
            old.close()


if __name__ == "__main__":
    unittest.main()
