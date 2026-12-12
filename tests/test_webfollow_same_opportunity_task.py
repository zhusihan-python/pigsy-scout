"""G2 TASK · 同一商机重复开任务（领域层，A2）：平台名只差大小写的范围键，建任务入口按既有重复任务规则处理。

背景：G2 KEY · D8 把博主线索键里的平台名统一了大小写，范围键保留原写法（博主线批次复盘按它绑任务，是冻结口径）。
同一条商机曾经可以从平台名大小写不同的两项发现各开一份进行中的任务。

期望值字面写死，不随实现重算。只测领域规则：临时库里的建任务入口；输入全部是合成的，不起服务、不读任何真实库。

钉住的规则（同数据类、同分支、同博主、同候选，平台名只差大小写）：
- 已有进行中的任务：再开（无论哪种写法、从哪个入口）都是原来那一条，不新建；被挡下的请求不写任何行。
- 已有办结的任务：与精确范围键同一规则、同一文案，拒绝重开。
- 不同分支、数据类、博主、候选，以及平台名不只是大小写不同的，互不影响；采购范围键不按大小写归并。
- 新建任务的范围键是本次请求的原写法。
- 判重与建任务在同一个写事务内：并发的同类请求在写锁上排队，不会各建一条。
- 建任务入口与规则本体（validation.open_task，CLI 直接调用它）互相认账：哪一边先开，另一边再开都是原来那条。
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from pigsy_scout import config as cfg_mod, validation, webfollow
from tests.test_validation_same_opportunity_task import legacy_task_row

CREATOR, CANDIDATE = "@g2_creator_01", "g2-demand-01"


def creator_key(platform: str, creator: str = CREATOR, candidate: str = CANDIDATE) -> str:
    """博主范围键 ["creator", 平台, 博主, 候选]，与 validation.scope_key 同一写法。"""

    return json.dumps(["creator", platform, creator, candidate], ensure_ascii=False)


UNIFIED = creator_key("sim-platform")
ORIGINAL = creator_key("Sim-Platform")
THIRD = creator_key("SIM-PLATFORM")  # 从没用来开过任务的一种写法
OTHER_PLATFORM = creator_key("sim platform")  # 不只是大小写不同：另一条商机
OTHER_CREATOR = creator_key("Sim-Platform", creator="@g2_creator_02")
OTHER_CANDIDATE = creator_key("Sim-Platform", candidate="g2-demand-02")


class SameOpportunityTaskTest(unittest.TestCase):
    OPENED, DUE = "2026-11-05T00:00:00Z", "2026-11-19T00:00:00Z"

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(prefix="pigsy-task-dedup-")
        self.addCleanup(self._dir.cleanup)
        self.tmp = Path(self._dir.name)
        self.fs = webfollow.FollowStore(self.tmp / "wb.sqlite", project_dir=self.tmp)

    # ---------------------------------------------------------------- 建任务的三种方式

    def args(self, scope_key: str, **overrides) -> dict:
        """建任务入口的入参：数据类 simulated、分支 demo、候选 g2-demand-01，关联线索键取同一范围键。"""

        values = dict(
            entry={"candidate_id": CANDIDATE}, kind="demo", source=cfg_mod.OPERATOR_CONNECTOR,
            data_class="simulated", scope_key=scope_key, payer_keys=["payer-1"], quote_deadline_hours=72,
            model_id="creator@1", rule_id="creator_authorization", rule_version="1.0.0",
            config_path="workbench:scout:version", config_version="v1", inputs_path="", inputs_sha256="0" * 64,
            evaluated_at=self.OPENED, opened_at=self.OPENED, due_at=self.DUE, owner="合成运营", question="合成问题",
        )
        values.update(overrides)
        return {**values, "link_meta": overrides.get("link_meta") or {
            "opportunity_key": f"operator|{values['entry']['candidate_id']}", "lead_key": scope_key,
            "data_class": values["data_class"], "item_key": values["entry"]["candidate_id"]}}

    def open_in_tx(self, scope_key: str, **overrides) -> tuple[int, bool]:
        """商机中心 API 与路径 B 转入用的入口：调用方开启写事务。返回 (任务编号, 是否新建)。"""

        with self.fs._conn() as conn:
            task, created = self.fs.open_validation_task_in_tx(conn, **self.args(scope_key, **overrides))
            return task["task_id"], created

    def open(self, scope_key: str, **overrides) -> tuple[int, bool]:
        """旧工作台运行条目页用的入口（open_validation_from_run 也走它）：入口自管写事务。"""

        task, created = self.fs.open_validation_task(**self.args(scope_key, **overrides))
        return task["task_id"], created

    def open_straight(self, scope_key: str) -> tuple[int, bool]:
        """直接调用规则本体 validation.open_task（CLI 的做法，不经建任务入口）。返回 (任务编号, 是否新建)。"""

        args = self.args(scope_key)
        args.pop("link_meta")
        with self.fs._conn() as conn:
            task, created = validation.open_task(conn, **args, demand_quantity=None, origin={})
            return task["task_id"], created

    def left_before_the_fix(self, task_id: int, scope_key: str) -> int:
        """修复前留下的另一份任务，返回它的编号：那时两种写法算两个范围，同一条商机各开各的。

        现在没有任何产品入口能在同一商机上开出第二份，所以按历史数据的样子直接写任务表并登记关联；
        范围键与关联线索键仍是那两种写法。
        """

        with self.fs._conn() as conn:
            other = legacy_task_row(conn, task_id, scope_key)
            self.fs._save_task_link(other, self.args(scope_key)["link_meta"], conn=conn)
        return other

    def close(self, task_id: int) -> None:
        self.fs.record_validation_event(task_id, {
            "event_id": f"withdraw-{task_id}", "data_class": "simulated", "type": "withdraw",
            "at": "2026-11-06T00:00:00Z", "by": "合成运营", "role": "operator",
            "evidence_ref": "sim://withdraw", "reason": "合成淘汰"})

    # ---------------------------------------------------------------- 读取

    def tasks(self) -> list[tuple]:
        with contextlib.closing(sqlite3.connect(self.fs.db_path)) as conn:
            return conn.execute("SELECT task_id, status, scope_key FROM validation_tasks ORDER BY task_id").fetchall()

    def dump(self) -> str:
        """整库逻辑内容（全部表的逐行转储）。"""

        conn = sqlite3.connect(self.fs.db_path)
        try:
            return "\n".join(conn.iterdump())
        finally:
            conn.close()

    def refused(self, attempt) -> str:
        with self.assertRaises(webfollow.FollowError) as caught:
            attempt()
        return str(caught.exception)

    # ---------------------------------------------------------------- 进行中：返回原来那一条

    def test_another_spelling_of_the_same_opportunity_gets_the_open_task(self):
        first, created = self.open_in_tx(ORIGINAL)
        self.assertTrue(created)
        for entry in (self.open_in_tx, self.open):
            for spelling in (UNIFIED, THIRD, ORIGINAL):
                self.assertEqual(entry(spelling, question="被挡下的另一种写法"), (first, False), (entry, spelling))
        self.assertEqual(self.tasks(), [(first, "open", ORIGINAL)], "始终只有一条任务，范围键是第一次的原写法")

    def test_the_rule_does_not_depend_on_which_spelling_came_first(self):
        first, created = self.open(UNIFIED)
        self.assertTrue(created)
        self.assertEqual(self.open_in_tx(ORIGINAL), (first, False))
        self.assertEqual(self.open(THIRD), (first, False))
        self.assertEqual(self.tasks(), [(first, "open", UNIFIED)])

    def test_a_blocked_attempt_writes_nothing(self):
        self.open_in_tx(ORIGINAL)
        before = self.dump()
        self.assertEqual(self.open_in_tx(UNIFIED, question="被挡下", owner="另一位运营")[1], False)
        self.assertEqual(self.open(THIRD)[1], False)
        self.assertEqual(self.dump(), before, "被挡下的请求不留任务、关联、事件，也不改已有任务")

    # ---------------------------------------------------------------- 办结：与精确键同一规则

    def test_a_closed_task_refuses_the_other_spelling_exactly_like_the_exact_key(self):
        first, _ = self.open_in_tx(ORIGINAL)
        self.close(first)
        exact = self.refused(lambda: self.open_in_tx(ORIGINAL))
        self.assertIn(f"已有办结任务 #{first}", exact)
        for attempt in (lambda: self.open_in_tx(UNIFIED), lambda: self.open(THIRD)):
            self.assertEqual(self.refused(attempt), exact, "同商机的另一种写法：同一规则、同一文案")
        self.assertEqual(self.tasks(), [(first, "closed", ORIGINAL)])

    def test_closing_after_a_blocked_attempt_still_refuses_every_spelling(self):
        first, _ = self.open(UNIFIED)
        self.assertEqual(self.open_in_tx(ORIGINAL)[1], False)
        self.close(first)
        self.assertIn(f"已有办结任务 #{first}", self.refused(lambda: self.open_in_tx(THIRD)))
        self.assertEqual(self.tasks(), [(first, "closed", UNIFIED)])

    # ---------------------------------------------------------------- 不受影响的情形

    def test_other_branch_data_class_creator_candidate_and_platform_are_not_affected(self):
        first, _ = self.open_in_tx(ORIGINAL)  # simulated / demo / @g2_creator_01 / g2-demand-01
        self.assertTrue(first)
        for scope_key, options in (
            (UNIFIED, {"kind": "inquiry"}),  # 另一个分支
            (UNIFIED, {"data_class": "operational"}),  # 另一个数据类
            (OTHER_CREATOR, {}),  # 另一位博主，原写法
            (OTHER_CANDIDATE, {}),  # 另一个候选，原写法
            (OTHER_PLATFORM, {}),  # 平台名不只是大小写不同：另一条商机
        ):
            self.assertTrue(self.open_in_tx(scope_key, **options)[1], (scope_key, options))
        self.assertEqual(len(self.tasks()), 6)
        self.assertEqual(self.tasks()[0], (first, "open", ORIGINAL), "原来那条任务不变")

    def test_tender_scope_keys_are_never_matched_by_letter_case(self):
        lower = validation.scope_key("tender", "find_tender", "ocds-a6-001", "*", "*")
        upper = validation.scope_key("tender", "find_tender", "OCDS-A6-001", "*", "*")
        self.assertNotEqual(self.open_in_tx(lower)[0], self.open_in_tx(upper)[0])

    def test_a_new_task_keeps_the_requested_spelling_of_its_scope_key(self):
        for index, platform in enumerate(("Sim-Platform", "sim-platform", "SIM-PLATFORM"), start=1):
            scope_key = creator_key(platform, candidate=f"g2-demand-0{index}")
            task_id, created = self.open_in_tx(scope_key)
            self.assertTrue(created)
            self.assertEqual(self.tasks()[-1], (task_id, "open", scope_key))

    # ---------------------------------------------------------------- 修复前留下的任务

    def test_tasks_left_by_the_old_behavior_are_returned_not_multiplied(self):
        first, _ = self.open_in_tx(ORIGINAL)
        second = self.left_before_the_fix(first, UNIFIED)  # 修复前留下的另一份进行中任务
        for entry in (self.open_in_tx, self.open):
            self.assertEqual(entry(THIRD), (first, False), "都没有精确匹配时返回最早那一条")
            self.assertEqual(entry(ORIGINAL), (first, False))
            self.assertEqual(entry(UNIFIED), (second, False), "精确匹配仍按原规则")
        self.assertEqual(self.tasks(), [(first, "open", ORIGINAL), (second, "open", UNIFIED)],
                         "历史任务一条不改、一条不删")

    # ---------------------------------------------------------------- 与规则本体同一判定

    def test_the_entries_and_the_rule_body_recognize_each_other_s_tasks(self):
        """直接调用规则本体开的任务（CLI 的做法），对两个建任务入口是「同一商机已有任务」；反过来也一样。"""

        straight, created = self.open_straight(ORIGINAL)
        self.assertTrue(created)
        for entry in (self.open_in_tx, self.open):
            self.assertEqual(entry(UNIFIED), (straight, False))
        via_entry, created = self.open_in_tx(OTHER_CANDIDATE)
        self.assertTrue(created)
        self.assertEqual(self.open_straight(creator_key("sim-platform", candidate="g2-demand-02")),
                         (via_entry, False))
        self.assertEqual(self.tasks(), [(straight, "open", ORIGINAL), (via_entry, "open", OTHER_CANDIDATE)])

    # ---------------------------------------------------------------- 写事务内

    def test_the_check_happens_inside_the_write_transaction(self):
        """第一个建任务持有写锁尚未提交时，第二个同类请求要等它提交后再判重，不能各建一条。"""

        outcome = {}

        def second_request():
            try:
                outcome["result"] = self.open(UNIFIED)
            except Exception as exc:  # 记下来交给主线程断言
                outcome["error"] = exc

        with contextlib.closing(sqlite3.connect(self.fs.db_path, timeout=15.0)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            held, created = self.fs.open_validation_task_in_tx(conn, **self.args(ORIGINAL))  # 尚未提交
            self.assertTrue(created)
            thread = threading.Thread(target=second_request, daemon=True)
            thread.start()
            thread.join(timeout=1.5)
            self.assertTrue(thread.is_alive(), "第二个请求在等写锁：判重不能抢在第一个提交之前")
            conn.commit()
        thread.join(timeout=20)
        self.assertFalse(thread.is_alive(), "第一个提交后第二个应当结束")
        self.assertNotIn("error", outcome, outcome.get("error"))
        self.assertEqual(outcome["result"], (held["task_id"], False))
        self.assertEqual(self.tasks(), [(held["task_id"], "open", ORIGINAL)])


if __name__ == "__main__":
    unittest.main()
