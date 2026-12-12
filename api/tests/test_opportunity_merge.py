"""G2 D1 归并后的历史引用（A2、A5、A6）：归并前的商机 id 仍能进入归并后的唯一商机。

隔离可写工作台 + 合成回放包，零外联；样本与预期不对应任何真实买家。两个回放源共用同一个采购连接器，
归并组的成员是「连接器:公告编号」。每组用一对独立的公告，归并组只增不减，所以各用例互不影响。

钉住的规则：
- 精确命中优先；归并前的 id 只在没有任何现行商机用它时，才落到唯一认领它的规范商机。
- 旧 id 只从这条商机自己的发现还原（每项发现在不加归并组时的线索键），不按整组枚举：
  两个成员各只在不同的标段或轮次上有过商机时，不凭空造出从未存在的旧引用。
- 读取只解析，不改写任何既有记录：动作登记行、核查记录、验证事件在 GET 前后逐字相同。
- 归并前记在两条旧商机上的记录仍可见；同名幂等键各查各的；经旧链接的新登记记在规范商机下，重放幂等。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
import tempfile
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from api.app import payload_digest
from api.opportunities import OpportunityCenter
from api.tests import replay_seed as seed
from api.tests.test_admin import AdminServer, make_admin_config
from pigsy_scout import find_tender, webfollow

LIST = "/api/v1/admin/opportunities"
ROUND = "round-d1"
NOTE = "模拟数据：G2 D1 归并回归用合成公告，不对应任何真实买家。"
WRITES = (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE)


def _ago(**span) -> str:
    return (datetime.now(timezone.utc) - timedelta(**span)).strftime("%Y-%m-%dT%H:%M:%SZ")


def release(ocid: str, round_id: str, lots: list[str]) -> dict:
    """一条合成的采购公告记录（OCDS 结构）：tender.id 是轮次，lots 是标段。"""

    return {
        "ocid": ocid, "id": f"rel-{ocid}", "date": "2026-10-30T09:00:00Z", "tag": ["tender"],
        "buyer": {"id": "B-D1", "name": "合成买方 D1"},
        "tender": {
            "id": round_id, "title": f"【合成】D1 需求 {ocid}", "status": "active",
            "mainProcurementCategory": "goods",
            "classification": {"scheme": "CPV", "id": "30000000", "description": "合成分类"},
            "tenderPeriod": {"endDate": "2027-06-30T12:00:00Z"},
            "value": {"amount": 50000, "currency": "GBP"},
            "lots": [{"id": lot, "title": f"标段 {lot}"} for lot in lots],
            "items": [{"id": f"item-{i}", "relatedLot": lot} for i, lot in enumerate(lots)],
        },
    }


def lead_key(*parts: str) -> str:
    return json.dumps(list(parts), ensure_ascii=False)


class MergeReferenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-d1-merge-")
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp))
        cls.srv.token = cls.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        cls.admin = cls.srv.app.state.admin
        cls.wb, cls.center, cls.fs = cls.admin.wb, cls.admin.opportunities, cls.admin.opportunities.fs
        cls.wb.extra_roots = (*cls.wb.extra_roots, cls.tmp)
        cls.runs = {
            "a": cls.run_source("d1-portal-a", [
                release("ocds-d1-m-a", ROUND, ["LOT-1"]), release("ocds-d1-n-a", ROUND, ["LOT-1"]),
                release("ocds-d1-l-a", ROUND, ["LOT-1"]), release("ocds-d1-r-a", "round-x", ["LOT-1"]),
                release("ocds-d1-x-a", ROUND, ["LOT-1"])]),
            "b": cls.run_source("d1-portal-b", [
                release("ocds-d1-m-b", ROUND, ["LOT-1"]), release("ocds-d1-n-b", ROUND, ["LOT-1"]),
                release("ocds-d1-l-b", ROUND, ["LOT-2"]), release("ocds-d1-r-b", "round-y", ["LOT-1"])]),
        }
        seed.save_w3_baselines(cls.center, [run["run_id"] for run in cls.runs.values()], coarse_pass=40)
        keys = {item["item_key"] for item in cls.items()}
        expected = [
            "ocds-d1-m-a|round-d1|LOT-1", "ocds-d1-m-b|round-d1|LOT-1",  # m：轮次与标段一致，归并成一条
            "ocds-d1-n-a|round-d1|LOT-1", "ocds-d1-n-b|round-d1|LOT-1",  # n：同上，另有验证任务与动作
            "ocds-d1-x-a|round-d1|LOT-1",  # 从不归并
            f"ocds-d1-l-a|{ROUND}|LOT-1", f"ocds-d1-l-b|{ROUND}|LOT-2",  # 标段编号不同
            "ocds-d1-r-a|round-x|LOT-1", "ocds-d1-r-b|round-y|LOT-1",  # 轮次不同
        ]
        assert set(expected) <= keys, f"造数缺少预期的条目：{sorted(set(expected) - keys)}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    @classmethod
    def run_source(cls, source_id: str, releases: list[dict]) -> dict:
        path = cls.tmp / "d1" / f"{source_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "uri": f"pigsy-scout://d1-simulated/{source_id}", "version": "1.1",
            "publishedDate": "2026-10-30T09:00:00Z", "publisher": {"name": "Pigsy Scout D1 合成样本（非真实来源）"},
            "releases": releases,
        }, ensure_ascii=False), encoding="utf-8")
        cls.wb.create_source(
            source_id=source_id, name=f"D1 合成回放源 {source_id}", connector=find_tender.CONNECTOR,
            access_mode="replay_file", description=NOTE, data_scope="合成 OCDS 公告（模拟）",
            auth_subject="合成样本（无真实授权）", allowed_purposes=["procurement_scouting"], usage_policy="allowed",
            auth_note=NOTE, rate_limit_per_hour=120, endpoint_or_path=str(path))
        return seed.run_scout(cls.wb, name=f"D1 {source_id}", path_type="procurement", source_id=source_id,
                              observed_at=_ago(days=20), evaluated_at=webfollow.utc_now())

    # ---------------------------------------------------------------- 读写辅助

    @classmethod
    def items(cls) -> list[dict]:
        status, body = cls.srv.req("GET", f"{LIST}?{urllib.parse.urlencode({'page_size': 100})}")
        assert status == 200, body
        return body["data"]["items"]

    @classmethod
    def by_keys(cls, *item_keys: str) -> list[dict]:
        return [item for item in cls.items() if item["item_key"] in item_keys]

    def one(self, item_key: str) -> dict:
        """条目键对应的那一条商机；列表的排序不作假设，也不接受多于一条。"""

        found = self.by_keys(item_key)
        self.assertEqual(len(found), 1, f"{item_key} 应恰有一条商机，实得 {len(found)}")
        return found[0]

    def get(self, opportunity_id: str, suffix: str = "") -> tuple[int, dict]:
        return self.srv.req("GET", f"{LIST}/{opportunity_id}{suffix}")

    def detail(self, opportunity_id: str) -> dict:
        status, body = self.get(opportunity_id)
        self.assertEqual(status, 200, body)
        return body["data"]

    def merge(self, *ocids: str) -> None:
        """加归并组；已在这组里（别的用例先跑过）就不再加。归并组只增不减，各用例各用一对公告。"""

        members = [f"{find_tender.CONNECTOR}:{ocid}" for ocid in ocids]
        grouped = {key for group in self.fs.list_merge_groups() for key in group}
        if not set(members) <= grouped:
            self.fs.add_merge_group(members, note="D1 合成归并")

    def note_body(self, key: str, question: str) -> dict:
        return {"question": question, "result": "partial", "note": "合成明细", "evidence_ref": "d1://note",
                "operator": "D1 运营", "idempotency_key": key}

    def post_note(self, opportunity_id: str, body: dict) -> tuple[int, dict]:
        return self.srv.req("POST", f"{LIST}/{opportunity_id}/notes", body)

    def reply_body(self, task: dict, key: str, version: int, note: str) -> dict:
        return {"action": "reply", "task_id": task["task_id"], "expected_version": version, "idempotency_key": key,
                "operator": "D1 运营", "role": "operator", "recipient": task["payer_keys_list"][0],
                "at": _ago(days=3), "evidence_ref": "d1://email", "note": note}

    def post_action(self, opportunity_id: str, body: dict) -> tuple[int, dict]:
        return self.srv.req("POST", f"{LIST}/{opportunity_id}/actions", body)

    def sql(self, query: str, *params):
        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
            return conn.execute(query, params).fetchall()

    def dump_sha256(self) -> str:
        """整库逻辑内容的指纹（全部表的逐行转储）。"""

        conn = sqlite3.connect(str(self.wb.db_path))
        try:
            return hashlib.sha256("\n".join(conn.iterdump()).encode("utf-8")).hexdigest()
        finally:
            conn.close()

    def ref(self, *parts: str) -> str:
        """按现行公式派生的商机引用；数据类取甲源商机所在的那一类。"""

        return OpportunityCenter.opportunity_id(self.one(f"ocds-d1-x-a|{ROUND}|LOT-1")["data_class"],
                                                lead_key(*parts))

    # ---------------------------------------------------------------- 未归并与不存在的引用

    def test_unmerged_reference_stays_itself_and_unknown_reference_is_404(self):
        live = self.one(f"ocds-d1-x-a|{ROUND}|LOT-1")  # 这条公告不在任何归并组里
        self.assertEqual(self.detail(live["id"])["id"], live["id"])
        self.assertEqual(self.detail(live["id"])["notes"], [])
        for never in (self.ref(f"{find_tender.CONNECTOR}:ocds-d1-x-a", ROUND, "LOT-1"),  # 归并后才有的键
                      self.ref("ocds-d1-never", ROUND, "LOT-1"), "wbop-doesnotexist"):
            with self.subTest(reference=never):
                self.assertEqual(self.get(never)[0], 404)

    # ---------------------------------------------------------------- 跨标段、跨轮次不串联

    def test_old_reference_follows_only_its_own_lot_and_round(self):
        a = self.one(f"ocds-d1-l-a|{ROUND}|LOT-1")
        b = self.one(f"ocds-d1-l-b|{ROUND}|LOT-2")
        x = self.one("ocds-d1-r-a|round-x|LOT-1")
        y = self.one("ocds-d1-r-b|round-y|LOT-1")
        self.merge("ocds-d1-l-a", "ocds-d1-l-b")
        self.merge("ocds-d1-r-a", "ocds-d1-r-b")
        lots = self.by_keys(f"ocds-d1-l-a|{ROUND}|LOT-1", f"ocds-d1-l-b|{ROUND}|LOT-2")
        rounds = self.by_keys("ocds-d1-r-a|round-x|LOT-1", "ocds-d1-r-b|round-y|LOT-1")
        self.assertEqual(len(lots), 2, "标段编号不同，仍是两条商机")
        self.assertEqual(len(rounds), 2, "轮次不同，仍是两条商机")
        for old, now in ((a, f"ocds-d1-l-a|{ROUND}|LOT-1"), (b, f"ocds-d1-l-b|{ROUND}|LOT-2"),
                         (x, f"ocds-d1-r-a|round-x|LOT-1"), (y, f"ocds-d1-r-b|round-y|LOT-1")):
            with self.subTest(old=old["id"]):
                found = self.detail(old["id"])
                self.assertEqual(found["item_key"], now, "旧引用落到自己那个标段 / 轮次的那一条")
                self.assertEqual(found["id"], self.by_keys(now)[0]["id"])
                self.assertNotEqual(found["id"], old["id"], "归并后是新的规范引用")
        # 整组枚举才会造出来的引用：乙只在 LOT-2、甲只在 LOT-1 上有过商机，互换标段的引用从未存在
        for never in (self.ref("ocds-d1-l-b", ROUND, "LOT-1"), self.ref("ocds-d1-l-a", ROUND, "LOT-2"),
                      self.ref("ocds-d1-r-b", "round-x", "LOT-1"), self.ref("ocds-d1-r-a", "round-y", "LOT-1")):
            with self.subTest(reference=never):
                self.assertEqual(self.get(never)[0], 404)

    # ---------------------------------------------------------------- 核查记录：归并前的两条都还在，旧链接可存可回读

    def test_both_old_references_show_both_notes_and_accept_new_saves(self):
        a = self.one(f"ocds-d1-m-a|{ROUND}|LOT-1")
        b = self.one(f"ocds-d1-m-b|{ROUND}|LOT-1")
        for index, (old, question) in enumerate(((a, "甲的核查问题"), (b, "乙的核查问题"))):
            status, body = self.post_note(old["id"], self.note_body(f"d1-note-{index}", question))
            self.assertEqual((status, body["data"]["replayed"]), (200, False), body)
        self.merge("ocds-d1-m-a", "ocds-d1-m-b")

        merged = self.by_keys(f"ocds-d1-m-a|{ROUND}|LOT-1", f"ocds-d1-m-b|{ROUND}|LOT-1")
        self.assertEqual(len(merged), 1, "轮次与标段一致，合成一条")
        current = merged[0]["id"]
        self.assertNotIn(current, {a["id"], b["id"]}, "规范引用不是两个旧引用中的任何一个")
        for reference in (a["id"], b["id"], current):
            with self.subTest(reference=reference):
                found = self.detail(reference)
                self.assertEqual(found["id"], current)
                self.assertEqual(sorted((n["entity_id"], n["question"]) for n in found["notes"]),
                                 sorted([(a["id"], "甲的核查问题"), (b["id"], "乙的核查问题")]),
                                 "记录原样，归属仍是记下时的引用")
                self.assertEqual(found["validation"]["tasks"], 0, "核查不建任务")
                self.assertIs(found["progress"]["confirmed"], False, "核查不升级为买家确认")

        # 归并前经旧链接记下的核查，同一请求重放仍返回原记录
        status, body = self.post_note(a["id"], self.note_body("d1-note-0", "甲的核查问题"))
        self.assertEqual((status, body["data"]["replayed"], body["data"]["note"]["entity_id"]),
                         (200, True, a["id"]), body)
        # 经旧链接存的新核查记在规范商机下，刷新（重新读取）能读到
        status, body = self.post_note(b["id"], self.note_body("d1-note-new", "归并后的新问题"))
        self.assertEqual((status, body["data"]["note"]["entity_id"], body["data"]["opportunity"]["id"]),
                         (200, current, current), body)
        questions = [n["question"] for n in self.detail(b["id"])["notes"]]
        self.assertEqual((questions[0], sorted(questions[1:])),
                         ("归并后的新问题", ["乙的核查问题", "甲的核查问题"]), "最新在前，两条旧记录都还在")
        status, body = self.post_note(b["id"], self.note_body("d1-note-new", "归并后的新问题"))
        self.assertEqual((status, body["data"]["replayed"]), (200, True), body)
        status, body = self.post_note(b["id"], self.note_body("d1-note-new", "换了个问题"))
        self.assertEqual(status, 409, "同键不同内容 409")
        # 规范链接连同两条旧引用下的键一起查；旧链接只查它自己和规范商机，另一条旧商机的同名键互不相干
        status, body = self.post_note(current, self.note_body("d1-note-0", "另一个问题"))
        self.assertEqual(status, 409, body)
        status, body = self.post_note(a["id"], self.note_body("d1-note-1", "甲上用到乙的键名"))
        self.assertEqual((status, body["data"]["note"]["entity_id"]), (200, current), body)
        self.assertEqual(len(self.detail(current)["notes"]), 4)

    def test_notes_of_the_whole_family_are_listed_latest_first(self):
        """归并前后的引用上的核查记录合成一份、最新在前；同一秒的按引用顺序（规范商机在前）。"""

        self.merge("ocds-d1-m-a", "ocds-d1-m-b")
        current = self.by_keys(f"ocds-d1-m-a|{ROUND}|LOT-1", f"ocds-d1-m-b|{ROUND}|LOT-1")[0]["id"]
        snap = self.center._snapshot(_ago(seconds=0))
        family = self.center._family(snap, current)
        self.assertEqual((len(family), family[0]), (3, current), "规范商机加两条归并前的引用")
        old_1, old_2 = family[1], family[2]  # 两条归并前的引用（字典序）
        notes = {current: [("c1", "2026-12-10T00:00:00Z")],
                 old_2: [("n1", "2026-12-10T00:00:00Z")],
                 old_1: [("o2", "2026-12-09T00:00:00Z"), ("o1", "2026-12-08T00:00:00Z")]}
        real = self.center.notes_view
        self.center.notes_view = lambda ref: [
            {"note_id": note_id, "recorded_at": at, "entity_id": ref} for note_id, at in notes.get(ref, [])]
        try:
            for reference in family:
                with self.subTest(reference=reference):
                    found = self.center.detail(reference)
                    self.assertEqual(found["id"], current)
                    self.assertEqual([n["note_id"] for n in found["notes"]], ["c1", "n1", "o2", "o1"])
            self.assertEqual([n["note_id"] for n in self.center.detail(self.one("ocds-d1-x-a|round-d1|LOT-1")["id"])["notes"]],
                             [], "没归并的商机不受影响")
        finally:
            self.center.notes_view = real

    # ---------------------------------------------------------------- 动作登记与验证任务

    def test_pre_merge_actions_tasks_and_same_named_keys_stay_separate(self):
        a = self.one(f"ocds-d1-n-a|{ROUND}|LOT-1")
        b = self.one(f"ocds-d1-n-b|{ROUND}|LOT-1")
        tasks, bodies, first = {}, {}, {}
        for side, item in (("a", a), ("b", b)):
            task = seed.open_task(self.fs, self.runs[side]["run_id"], item["item_key"], opened_at=_ago(days=5))
            body = self.reply_body(task, "d1-same-key", self.detail(item["id"])["version"], f"合成外联 {side}")
            status, saved = self.post_action(item["id"], body)
            self.assertEqual(status, 200, saved)
            tasks[side], bodies[side], first[side] = task, body, saved["data"]["action"]["action_id"]
        self.merge("ocds-d1-n-a", "ocds-d1-n-b")
        current = self.by_keys(f"ocds-d1-n-a|{ROUND}|LOT-1", f"ocds-d1-n-b|{ROUND}|LOT-1")[0]["id"]

        for reference in (a["id"], b["id"], current):
            with self.subTest(reference=reference):
                found = self.detail(reference)
                self.assertEqual(found["id"], current)
                self.assertEqual({t["task_id"] for t in found["tasks"]}, {tasks["a"]["task_id"], tasks["b"]["task_id"]})
                # 登记条目的 action_id 在时间线上挂在对应的事件条目里（登记类条目自身不带）
                self.assertEqual({e["action_id"] for e in found["timeline"] if e["kind"] == "event"},
                                 set(first.values()), "两条登记都连在这条商机的事件上")
                self.assertEqual(found["version"], 2 + 2 + 2, "两条任务 + 两条事件 + 两条登记")

        # 同名幂等键在两条旧商机上分别用过：各条旧链接重放各自的那一条，不多出登记或事件
        for side, item in (("a", a), ("b", b)):
            status, replayed = self.post_action(item["id"], bodies[side])
            self.assertEqual((status, replayed["data"]["action"]["replayed"], replayed["data"]["action"]["action_id"],
                              replayed["data"]["opportunity"]["id"]), (200, True, first[side], current), replayed)
        status, _ = self.post_action(a["id"], bodies["b"])
        self.assertEqual(status, 409, "甲的链接上，这个键已绑定另一种内容")
        status, replayed = self.post_action(current, bodies["b"])
        self.assertEqual((status, replayed["data"]["action"]["action_id"]), (200, first["b"]), "规范链接按内容认出是乙的那次")
        status, _ = self.post_action(current, {**bodies["a"], "note": "第三种内容"})
        self.assertEqual(status, 409, "两条旧登记都是这个键、内容都对不上：不猜，也不新建")
        rows = self.sql("SELECT scope, opportunity_id FROM admin_opportunity_actions WHERE idem_key = 'd1-same-key'"
                        " ORDER BY scope")
        self.assertEqual([(row[0].split("/")[-2], row[1]) for row in rows],
                         [(a["id"], a["id"]), (b["id"], b["id"])], "归并前的登记行原样，读取没有改写归属")

        # 经旧链接提交的新动作记在规范商机下，重放（含换到规范链接的重送）不再执行
        before = self.detail(a["id"])
        body = self.reply_body(tasks["a"], "d1-after-merge", before["version"], "归并后的外联")
        status, saved = self.post_action(a["id"], body)
        self.assertEqual((status, saved["data"]["opportunity"]["id"]), (200, current), saved)
        self.assertEqual(self.sql("SELECT scope, opportunity_id FROM admin_opportunity_actions WHERE idem_key = ?",
                                  "d1-after-merge"), [(self.center._scope(current), current)])
        self.assertEqual(self.detail(b["id"])["version"], before["version"] + 2, "多一条事件、一条登记")
        events = {task["task_id"]: self.sql("SELECT COUNT(*) FROM validation_events WHERE task_id = ?",
                                            task["task_id"])[0][0] for task in tasks.values()}
        for reference in (a["id"], current, b["id"]):
            status, replayed = self.post_action(reference, body)
            self.assertEqual((status, replayed["data"]["action"]["replayed"]), (200, True), replayed)
        for task_id, count in events.items():
            self.assertEqual(self.sql("SELECT COUNT(*) FROM validation_events WHERE task_id = ?",
                                      task_id), [(count,)], "重放不新增事件")

    # ---------------------------------------------------------------- 读取不写库

    def test_reads_leave_the_database_untouched(self):
        self.merge("ocds-d1-m-a", "ocds-d1-m-b")
        current = self.by_keys(f"ocds-d1-m-a|{ROUND}|LOT-1", f"ocds-d1-m-b|{ROUND}|LOT-1")[0]["id"]
        old = self.ref("ocds-d1-m-a", ROUND, "LOT-1")
        real_connect = sqlite3.connect
        attempts: list[tuple] = []

        def guarded(*args, **kwargs):
            conn = real_connect(*args, **kwargs)

            def authorizer(action, arg1, arg2, database, trigger):
                if action in WRITES:
                    attempts.append((action, arg1, arg2))
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            conn.set_authorizer(authorizer)
            return conn

        before = self.dump_sha256()
        with mock.patch.object(sqlite3, "connect", guarded):
            paths = [f"{LIST}?page_size=100", f"{LIST}/{old}", f"{LIST}/{current}", f"{LIST}/wbop-doesnotexist",
                     f"{LIST}/{old}/demos/evt_doesnotexist"]
            statuses = [self.srv.req("GET", path)[0] for path in paths]
            _, row = self.center.locate(old)  # 资源中心关联商机时走的入口
        self.assertEqual(statuses, [200, 200, 200, 404, 404])
        self.assertEqual(row and OpportunityCenter.opportunity_id(row["data_class"], row["lead_key"]), current)
        self.assertEqual(attempts, [], "读取路径没有发起任何写语句")
        self.assertEqual(self.dump_sha256(), before, "GET 前后整库逐字相同")

    # ---------------------------------------------------------------- 歧义与仍是现行的引用：不认领

    def test_reference_claimed_twice_or_still_live_is_not_redirected(self):
        """两个现行商机同时认领的旧引用不解析；仍是现行商机引用的键不重定向。

        现行的采购连接器只有一个，同一裸键的两项发现加归并组后总是一起走，真实数据里造不出「一条拆成两条」；
        这里把归并前的键替换成指定的值，只验证商机中心与 alias_index 对这两种情形的处理。
        """

        from api import opportunities as module

        self.merge("ocds-d1-m-a", "ocds-d1-m-b")
        current = self.by_keys(f"ocds-d1-m-a|{ROUND}|LOT-1", f"ocds-d1-m-b|{ROUND}|LOT-1")[0]["id"]
        live = self.one(f"ocds-d1-x-a|{ROUND}|LOT-1")
        ghost = self.ref("ocds-d1-ghost", ROUND, "LOT-1")
        live_key = self.center.locate(live["id"])[1]["lead_key"]

        @contextlib.contextmanager
        def patched(pre_merge_lead_key):
            """把「这项发现归并前的线索键」换成给定的值，并让每条商机都走还原这一步。"""

            with mock.patch.object(module.opportunity_identity, "has_merged_position", return_value=True), \
                    mock.patch.object(module.webfollow, "pre_merge_lead_key", side_effect=pre_merge_lead_key):
                yield

        def only_merged(run, item):  # 只有归并后的那一条认领：解析到它
            return lead_key("ocds-d1-ghost", ROUND, "LOT-1") if item["ocid"] == "ocds-d1-m-b" else None

        def everywhere(run, item):  # 每条都认领同一个旧引用：不解析
            return lead_key("ocds-d1-ghost", ROUND, "LOT-1")

        def still_live(run, item):  # 「归并前的键」仍是另一条现行商机的引用：精确命中，不重定向
            return live_key

        with patched(only_merged):
            self.assertEqual(self.get(ghost)[1]["data"]["id"], current)
        with patched(everywhere):
            self.assertEqual(self.get(ghost)[0], 404)
        with patched(still_live):
            found = self.detail(live["id"])
            self.assertEqual((found["id"], found["item_key"]), (live["id"], live["item_key"]))

    # ---------------------------------------------------------------- 其他管理组件经 locate / brief 引用商机

    def test_locate_and_brief_resolve_old_reference_for_other_components(self):
        self.merge("ocds-d1-m-a", "ocds-d1-m-b")
        current = self.by_keys(f"ocds-d1-m-a|{ROUND}|LOT-1", f"ocds-d1-m-b|{ROUND}|LOT-1")[0]["id"]
        old = self.ref("ocds-d1-m-a", ROUND, "LOT-1")
        snap, row = self.center.locate(old)
        canonical_snap, canonical_row = self.center.locate(current)
        self.assertEqual(self.center.brief(snap, row), self.center.brief(canonical_snap, canonical_row))
        self.assertEqual(self.center.brief(snap, row)["opportunity_id"], current)
        other_class = next(dc for dc in webfollow.DATA_CLASSES if dc != row["data_class"])
        self.assertEqual(self.get(OpportunityCenter.opportunity_id(other_class, row["lead_key"]))[0], 404,
                         "另一数据类的同名线索键是另一条商机，不串")
        self.assertEqual(self.get(self.ref("ocds-d1-m-a", ROUND, "LOT-9"))[0], 404, "别的标段的旧引用不落到这条商机")


if __name__ == "__main__":
    unittest.main()
