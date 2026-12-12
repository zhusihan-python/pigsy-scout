"""G2 KEY · D8 平台名写法统一后的历史引用（A2、A5、A6）：统一之前派生的商机 id 仍能进入现行商机。

隔离可写工作台 + 合成博主候选（运营输入文件），零外联；样本与预期不对应任何真实博主。
五个运营输入源，候选编号相同：甲、乙把平台名写成 sim-platform，丙写成 Sim-Platform；
丁是另一位博主、同样写成 Sim-Platform；戊把平台名写成另一个名字 Other-Platform。

「修复前」全部经产品的读写入口造出来：把 platform_identity 临时换回不改写的原样（统一写法之前的规则），
在这之下两种写法各是一条商机，照常记核查、开任务、提交动作；换回来相当于修复上线。不手写库里的行。

钉住的规则：
- 同一博主同一候选、平台名仅大小写不同 → 一条商机，发现次数累加；另一位博主、另一个平台名照旧各算各的。
- 修复前的 id 经旧链接进入现行商机：核查记录、任务、动作登记都还在，记录原样。
- 经旧链接保存核查、提交动作：记在现行商机下，重放幂等；读请求不改库。
- 只认精确的旧引用：从没出现过的写法、别的候选的原写法，都不解析。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from api.opportunities import OpportunityCenter
from api.tests import replay_seed as seed
from api.tests.test_admin import AdminServer, make_admin_config
from pigsy_scout import config as cfg_mod, opportunity_identity

LIST = "/api/v1/admin/opportunities"
NOTE = "模拟数据：G2 KEY 平台名写法回归用合成博主候选，不对应任何真实博主。"
WRITES = (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE)
FIRST = ("g2-cr-01", "@g2_creator_01")
SECOND = ("g2-cr-02", "@g2_creator_02")
# 线索键：["creator", 平台, 博主显示名, 候选]
KEY = '["creator", "sim-platform", "@g2_creator_01", "g2-demand-01"]'
KEY_OLD = '["creator", "Sim-Platform", "@g2_creator_01", "g2-demand-01"]'
KEY_OTHER_CREATOR = '["creator", "sim-platform", "@g2_creator_02", "g2-demand-01"]'
KEY_OTHER_CREATOR_OLD = '["creator", "Sim-Platform", "@g2_creator_02", "g2-demand-01"]'
KEY_OTHER_PLATFORM = '["creator", "other-platform", "@g2_creator_01", "g2-demand-01"]'
KEY_OTHER_PLATFORM_OLD = '["creator", "Other-Platform", "@g2_creator_01", "g2-demand-01"]'
KEY_SECOND_CANDIDATE = '["creator", "sim-platform", "@g2_creator_01", "g2-demand-02"]'
KEY_NEVER_SEEN = '["creator", "SIM-PLATFORM", "@g2_creator_01", "g2-demand-01"]'  # 从没有哪个输入用过这种写法
QUESTION_OLD = "修复前经原写法记下的核查"
QUESTION_UNIFIED = "修复前经统一写法记下的核查"


def _ago(**span) -> str:
    return (datetime.now(timezone.utc) - timedelta(**span)).strftime("%Y-%m-%dT%H:%M:%SZ")


def candidate(candidate_id: str, creator: tuple[str, str], platform: str) -> dict:
    """一个合成的博主候选（运营输入文件的条目，结构沿用产品自带合成样例）；数值全是模拟。"""

    creator_id, handle = creator
    return {
        "candidate_id": candidate_id,
        "creator": {"creator_id": creator_id, "handle": handle, "platform": platform},
        "authorization": {"evidence_ref": f"key-auth-{candidate_id}", "signal_collection_usage": "allowed",
                          "commercial_use": "allowed", "basis": "reported", "source": "模拟：合成授权记录"},
        "commitment": {"spec_confirmed": False, "purchase_intent_confirmed": False,
                       "evidence_ref": f"key-commit-{candidate_id}", "basis": "tentative",
                       "source": "模拟：合成沟通记录"},
        "demand": {"audience_signals": [
            {"type": "purchase_request", "count": 3, "evidence_ref": f"key-sig-{candidate_id}",
             "observed_at": "2026-10-20", "basis": "tentative", "source": "模拟：合成评论清单"}],
            "basis": "tentative", "source": "模拟：合成信号清单"},
        "supply_fit": {"category": "strong", "basis": "tentative", "source": "模拟：合成判断"},
        "verify_cost": {"estimated_hours": 6, "basis": "tentative", "source": "模拟：合成估工"},
        "product": {"creator_quantity": 200, "supplier_moq": 100, "creator_price_per_unit": 25,
                    "creator_price_low": 20, "creator_price_high": 30, "unit_production_cost": 9,
                    "fulfillment_per_unit": 4, "fulfillment_low": 3, "fulfillment_high": 6, "tax_rate": 0,
                    "design_cost": 400, "sampling_cost": 150, "ops_labor_hours": 20, "labor_hourly_rate": 15,
                    "other_fixed_cost": 0, "currency": "USD", "basis": "tentative", "source": "模拟：合成估价"},
        "payment": {"collection_days": 30, "terms": "合成：交付后 30 天回款", "basis": "tentative",
                    "source": "模拟：合成付款条件"},
    }


class PlatformSpellingReferenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-key-spelling-")
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp))
        cls.srv.token = cls.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        cls.admin = cls.srv.app.state.admin
        cls.wb, cls.center, cls.fs = cls.admin.wb, cls.admin.opportunities, cls.admin.opportunities.fs
        cls.wb.extra_roots = (*cls.wb.extra_roots, cls.tmp)
        (cls.tmp / "fixtures" / "m2").mkdir(parents=True)
        for name in ("simulated-procurement-base.json", "simulated-creator-base.json"):
            shutil.copyfile(Path(__file__).resolve().parents[2] / "fixtures" / "m2" / name,
                            cls.tmp / "fixtures" / "m2" / name)

        plan = [
            ("in-a", FIRST, "sim-platform", ["g2-demand-01", "g2-demand-02"], "2026-11-01T00:00:00Z"),
            ("in-b", FIRST, "sim-platform", ["g2-demand-01", "g2-demand-02"], "2026-11-03T00:00:00Z"),
            ("in-c", FIRST, "Sim-Platform", ["g2-demand-01"], "2026-11-04T00:00:00Z"),
            ("in-d", SECOND, "Sim-Platform", ["g2-demand-01"], "2026-11-04T00:00:00Z"),
            ("in-e", FIRST, "Other-Platform", ["g2-demand-01"], "2026-11-04T00:00:00Z"),
        ]
        cls.runs = {}
        for source_id, creator_info, platform, candidates, observed in plan:
            path = cls.tmp / f"{source_id}.json"
            path.write_text(json.dumps({
                "data_class": "simulated", "currency": "USD", "note": NOTE,
                "candidates": [candidate(cid, creator_info, platform) for cid in candidates]},
                ensure_ascii=False), encoding="utf-8")
            cls.wb.create_source(
                source_id=source_id, name=f"KEY 合成运营输入 {source_id}", connector=cfg_mod.OPERATOR_CONNECTOR,
                access_mode="operator_file", description=NOTE, data_scope="合成博主候选（模拟）",
                auth_subject="合成样本（无真实授权）", allowed_purposes=["creator_scouting"],
                usage_policy="allowed", auth_note=NOTE, rate_limit_per_hour=120, endpoint_or_path=str(path))
            cls.runs[source_id] = seed.run_scout(
                cls.wb, name=f"KEY {source_id}", path_type="creator", source_id=source_id,
                observed_at=observed, evaluated_at="2026-11-02T00:00:00Z")
        seed.save_w3_baselines(cls.center, [run["run_id"] for run in cls.runs.values()], coarse_pass=40)

        # 修复前：平台名原样进线索键，两种写法是两条商机。记录都经产品的写入口留下。
        with mock.patch.object(opportunity_identity, "platform_identity", lambda platform: platform):
            cls.before = {item["id"] for item in cls.by_keys("g2-demand-01")}
            assert cls.before == {cls.ref(KEY), cls.ref(KEY_OLD), cls.ref(KEY_OTHER_CREATOR_OLD),
                                  cls.ref(KEY_OTHER_PLATFORM_OLD)}, cls.before
            for reference, key, question in ((cls.ref(KEY_OLD), "key-note-old", QUESTION_OLD),
                                             (cls.ref(KEY), "key-note-unified", QUESTION_UNIFIED)):
                status, body = cls.post_note(reference, cls.note_body(key, question))
                assert status == 200, body
            cls.task = seed.open_task(cls.fs, cls.runs["in-c"]["run_id"], "g2-demand-01", opened_at=_ago(days=5))
            cls.legacy_reply = cls.reply_body(cls.task, "key-reply-old",
                                              cls.detail(cls.ref(KEY_OLD))["version"], "修复前经原写法提交的外联")
            status, saved = cls.post_action(cls.ref(KEY_OLD), cls.legacy_reply)
            assert status == 200, saved
            cls.legacy_action = saved["data"]["action"]["action_id"]

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    # ---------------------------------------------------------------- 读写辅助

    @classmethod
    def ref(cls, lead_key: str) -> str:
        return OpportunityCenter.opportunity_id("simulated", lead_key)

    @classmethod
    def items(cls) -> list[dict]:
        status, body = cls.srv.req("GET", f"{LIST}?page_size=100")
        assert status == 200, body
        return body["data"]["items"]

    @classmethod
    def by_keys(cls, *item_keys: str) -> list[dict]:
        return [item for item in cls.items() if item["item_key"] in item_keys]

    @classmethod
    def get(cls, opportunity_id: str) -> tuple[int, dict]:
        return cls.srv.req("GET", f"{LIST}/{opportunity_id}")

    @classmethod
    def detail(cls, opportunity_id: str) -> dict:
        status, body = cls.get(opportunity_id)
        assert status == 200, body
        return body["data"]

    @staticmethod
    def note_body(key: str, question: str) -> dict:
        return {"question": question, "result": "partial", "note": "合成明细", "evidence_ref": "key://note",
                "operator": "KEY 运营", "idempotency_key": key}

    @classmethod
    def post_note(cls, opportunity_id: str, body: dict) -> tuple[int, dict]:
        return cls.srv.req("POST", f"{LIST}/{opportunity_id}/notes", body)

    @staticmethod
    def reply_body(task: dict, key: str, version: int, note: str) -> dict:
        return {"action": "reply", "task_id": task["task_id"], "expected_version": version, "idempotency_key": key,
                "operator": "KEY 运营", "role": "operator", "recipient": task["payer_keys_list"][0],
                "at": _ago(days=3), "evidence_ref": "key://email", "note": note}

    @classmethod
    def post_action(cls, opportunity_id: str, body: dict) -> tuple[int, dict]:
        return cls.srv.req("POST", f"{LIST}/{opportunity_id}/actions", body)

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

    # ---------------------------------------------------------------- 枚举

    def test_two_spellings_become_one_opportunity_and_nothing_else_moves(self):
        rows = {row["id"]: row for row in self.by_keys("g2-demand-01")}
        self.assertEqual(set(rows), {self.ref(KEY), self.ref(KEY_OTHER_CREATOR), self.ref(KEY_OTHER_PLATFORM)},
                         "修复后候选 01 是三条：并成的一条、另一位博主、另一个平台名")
        self.assertEqual(rows[self.ref(KEY)]["discovery_count"], 3, "甲、乙、丙三次发现都在这一条上")
        self.assertEqual({rows[self.ref(KEY_OTHER_CREATOR)]["discovery_count"],
                          rows[self.ref(KEY_OTHER_PLATFORM)]["discovery_count"]}, {1})
        second = self.by_keys("g2-demand-02")
        self.assertEqual(([row["id"] for row in second], second[0]["discovery_count"]),
                         ([self.ref(KEY_SECOND_CANDIDATE)], 2), "另一个候选照旧")

    # ---------------------------------------------------------------- 读取

    def test_old_reference_opens_the_current_opportunity_with_all_records(self):
        current, old = self.ref(KEY), self.ref(KEY_OLD)
        self.assertNotEqual(current, old, "原写法派生的引用不是现行引用")
        for reference in (old, current):
            with self.subTest(reference=reference):
                found = self.detail(reference)
                self.assertEqual(found["id"], current)
                self.assertEqual(sorted((n["entity_id"], n["question"]) for n in found["notes"]),
                                 sorted([(old, QUESTION_OLD), (current, QUESTION_UNIFIED)]),
                                 "两条修复前的核查记录都在，归属仍是记下时的引用")
                self.assertEqual({t["task_id"] for t in found["tasks"]}, {self.task["task_id"]})
                self.assertEqual(found["validation"]["tasks"], 1)
                # 登记条目的 action_id 在时间线上挂在对应的事件条目里（登记类条目自身不带）
                self.assertEqual({e["action_id"] for e in found["timeline"] if e["kind"] == "event"},
                                 {self.legacy_action}, "修复前经原写法提交的外联还在")

    def test_other_creator_and_other_platform_keep_their_own_records(self):
        for label, old, current in (
            ("另一位博主", self.ref(KEY_OTHER_CREATOR_OLD), self.ref(KEY_OTHER_CREATOR)),
            ("另一个平台名", self.ref(KEY_OTHER_PLATFORM_OLD), self.ref(KEY_OTHER_PLATFORM)),
        ):
            with self.subTest(label=label):
                self.assertNotEqual(old, current, "这两种写法派生的引用不同")
                found = self.detail(old)
                self.assertEqual(found["id"], current)
                self.assertEqual(found["notes"], [], "只带着自己的记录，不串到候选 01 那条上")
                self.assertEqual(found["tasks"], [])

    def test_reads_leave_the_database_untouched(self):
        current, old = self.ref(KEY), self.ref(KEY_OLD)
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
            paths = [f"{LIST}?page_size=100", f"{LIST}/{old}", f"{LIST}/{current}",
                     f"{LIST}/{self.ref(KEY_NEVER_SEEN)}"]
            statuses = [self.srv.req("GET", path)[0] for path in paths]
            _, row = self.center.locate(old)  # 资源中心关联商机时走的入口
        self.assertEqual(statuses, [200, 200, 200, 404])
        self.assertEqual(row and OpportunityCenter.opportunity_id(row["data_class"], row["lead_key"]), current)
        self.assertEqual(attempts, [], "读取路径没有发起任何写语句")
        self.assertEqual(self.dump_sha256(), before, "GET 前后整库逐字相同")

    # ---------------------------------------------------------------- 写入

    def test_saving_through_the_old_reference_lands_on_the_current_opportunity(self):
        current, old = self.ref(KEY), self.ref(KEY_OLD)
        # 修复前经旧链接记下的核查，同一请求重放仍返回原记录
        status, body = self.post_note(old, self.note_body("key-note-old", QUESTION_OLD))
        self.assertEqual((status, body["data"]["replayed"], body["data"]["note"]["entity_id"]),
                         (200, True, old), body)
        # 经旧链接存的新核查记在现行商机下
        status, body = self.post_note(old, self.note_body("key-note-new", "修复后经旧链接记下的核查"))
        self.assertEqual((status, body["data"]["replayed"], body["data"]["note"]["entity_id"],
                          body["data"]["opportunity"]["id"]), (200, False, current, current), body)
        expected = sorted([QUESTION_OLD, QUESTION_UNIFIED, "修复后经旧链接记下的核查"])
        for reference in (old, current):
            with self.subTest(reference=reference):
                self.assertEqual(sorted(n["question"] for n in self.detail(reference)["notes"]), expected)
        status, body = self.post_note(old, self.note_body("key-note-new", "修复后经旧链接记下的核查"))
        self.assertEqual((status, body["data"]["replayed"]), (200, True), body)
        status, _ = self.post_note(old, self.note_body("key-note-new", "换了个问题"))
        self.assertEqual(status, 409, "同键不同内容 409")
        status, _ = self.post_note(current, self.note_body("key-note-old", "另一个问题"))
        self.assertEqual(status, 409, "规范链接连同旧引用用过的键一起查")

    def test_task_opened_under_the_old_spelling_stays_bound_for_reads_and_writes(self):
        current, old = self.ref(KEY), self.ref(KEY_OLD)
        self.assertEqual(self.sql("SELECT scope_key FROM validation_tasks WHERE task_id = ?", self.task["task_id"]),
                         [(KEY_OLD,)], "任务的范围键原样")
        self.assertEqual(self.sql("SELECT lead_key FROM webfollow_task_links WHERE task_id = ?",
                                  self.task["task_id"]), [(KEY_OLD,)], "任务关联的线索键原样，读取没有改写")
        self.assertEqual(self.sql("SELECT scope, opportunity_id FROM admin_opportunity_actions WHERE idem_key = ?",
                                  "key-reply-old"), [(self.center._scope(old), old)], "修复前的登记行原样")

        status, replayed = self.post_action(old, self.legacy_reply)
        self.assertEqual((status, replayed["data"]["action"]["replayed"],
                          replayed["data"]["action"]["action_id"], replayed["data"]["opportunity"]["id"]),
                         (200, True, self.legacy_action, current), replayed)
        before = self.detail(old)
        body = self.reply_body(self.task, "key-reply-new", before["version"], "修复后经旧链接提交的外联")
        status, saved = self.post_action(old, body)
        self.assertEqual((status, saved["data"]["opportunity"]["id"]), (200, current), saved)
        self.assertEqual(self.sql("SELECT scope, opportunity_id FROM admin_opportunity_actions WHERE idem_key = ?",
                                  "key-reply-new"), [(self.center._scope(current), current)])
        self.assertEqual(self.detail(current)["version"], before["version"] + 2, "多一条事件、一条登记")
        events = self.sql("SELECT COUNT(*) FROM validation_events WHERE task_id = ?", self.task["task_id"])[0][0]
        for reference in (old, current):
            status, replayed = self.post_action(reference, body)
            self.assertEqual((status, replayed["data"]["action"]["replayed"]), (200, True), replayed)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM validation_events WHERE task_id = ?", self.task["task_id"]),
                         [(events,)], "重放不新增事件")

    # ---------------------------------------------------------------- 只认精确的旧引用

    def test_only_the_exact_earlier_spelling_resolves(self):
        for label, lead_key in (
            ("从没出现过的写法", KEY_NEVER_SEEN),
            ("别的候选的原写法", '["creator", "Sim-Platform", "@g2_creator_01", "g2-demand-02"]'),
            ("不只是大小写不同", '["creator", "sim platform", "@g2_creator_01", "g2-demand-01"]'),
        ):
            with self.subTest(label=label):
                self.assertNotEqual(self.ref(lead_key), self.ref(KEY_OLD))
                status, body = self.get(self.ref(lead_key))
                self.assertEqual(status, 404, body)
        for label, reference in (("别的数据类", OpportunityCenter.opportunity_id("operational", KEY_OLD)),
                                 ("随手拼的引用", "wbop-doesnotexist")):
            with self.subTest(label=label):
                status, body = self.get(reference)
                self.assertEqual(status, 404, body)


if __name__ == "__main__":
    unittest.main()
