"""G2 TASK 续 · 同一商机重复开任务（规则本体与 CLI，A2）：平台名只差大小写的范围键按既有重复任务规则处理。

背景：D8 把同一商机的判重放在建任务入口（webfollow），规则本体 validation.open_task 仍只按精确范围键判重。直接调用
规则本体的 CLI `validation open` 不经过入口，同一条商机仍可以从平台名大小写不同的两份输入各开一份进行中的任务。

期望值字面写死，不随实现重算。临时库 + 产品自带的合成博主输入（只改平台名大小写）；不起服务、不读任何真实库、不外联。

钉住的规则（同数据类、同分支、同博主、同候选，平台名只差大小写）：
- 已有进行中的任务：再开（任一写法）都是原来那一条，不新建；被挡下的请求不写任何行。
- 已有办结的任务：与精确范围键同一规则、同一文案，拒绝重开。
- 不同分支、数据类、博主、候选，以及平台名不只是大小写不同的，互不影响；采购范围键不按大小写归并。
- 新建任务的范围键是本次请求的原写法；修复前留下的多份任务照旧回读、一条不改。
- 判重与建任务在同一个写事务内：拿不到写锁的同类请求不会读到「无任务」后另建一条。
"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

from pigsy_scout import cli, store, validation
from pigsy_scout import config as cfg_mod

ROOT = Path(__file__).resolve().parent.parent
B_CONFIG = str(ROOT / "configs/validate-creator.json")
BASE = ROOT / "fixtures/m2/simulated-creator-base.json"
FIX = ROOT / "fixtures/m3"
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


def task_args(scope_key: str, **overrides) -> dict:
    """validation.open_task 的全部入参：数据类 simulated、分支 demo、候选 g2-demand-01。"""

    values = dict(
        entry={"candidate_id": CANDIDATE}, kind="demo", source=cfg_mod.OPERATOR_CONNECTOR,
        data_class="simulated", scope_key=scope_key, payer_keys=["payer-1"], quote_deadline_hours=72,
        model_id="creator@1", rule_id="creator_authorization", rule_version="1.0.0",
        config_path="workbench:scout:version", config_version="v1", inputs_path="", inputs_sha256="0" * 64,
        evaluated_at="2026-11-05T00:00:00Z", opened_at="2026-11-05T00:00:00Z", due_at="2026-11-19T00:00:00Z",
        owner="合成运营", question="合成问题", demand_quantity=None, origin={},
    )
    values.update(overrides)
    return values


def legacy_task_row(conn, task_id: int, scope_key: str) -> int:
    """按修复前留下的样子补一条任务，返回它的编号。

    那时平台名只差大小写的两种写法算两个范围，同一条商机各开各的。现在没有任何产品入口能在同一商机上开出第二份，
    所以这里绕开全部入口直接写任务表：其余各列照抄那条任务，只换范围键。任务关联（如有）由调用方自己登记。
    """

    columns = [row[1] for row in conn.execute("PRAGMA table_info(validation_tasks)")
               if row[1] not in ("task_id", "scope_key")]
    cursor = conn.execute(
        f"INSERT INTO validation_tasks ({', '.join([*columns, 'scope_key'])}) "
        f"SELECT {', '.join(columns)}, ? FROM validation_tasks WHERE task_id = ?", (scope_key, task_id))
    return cursor.lastrowid


class OpenTaskRuleTest(unittest.TestCase):
    """规则本体 validation.open_task：CLI 与其他直接调用方走的路径，写事务由它自己管。"""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(prefix="pigsy-task-rule-dedup-")
        self.addCleanup(self._dir.cleanup)
        self.db = str(Path(self._dir.name) / "tasks.sqlite")

    # ---------------------------------------------------------------- 辅助

    def connect(self, **options):
        conn = sqlite3.connect(self.db, **options)
        conn.row_factory = sqlite3.Row
        return conn

    def open(self, scope_key: str, **overrides) -> tuple[int, bool]:
        """像 CLI 那样每次用一个新连接建任务，返回 (任务编号, 是否新建)。"""

        with contextlib.closing(self.connect()) as conn:
            task, created = validation.open_task(conn, **task_args(scope_key, **overrides))
            return task["task_id"], created

    def close(self, task_id: int) -> None:
        with contextlib.closing(self.connect()) as conn:
            validation.record_event(conn, task_id=task_id, recorded_at="2026-11-06T00:00:00Z", event={
                "event_id": f"withdraw-{task_id}", "data_class": "simulated", "type": "withdraw",
                "at": "2026-11-06T00:00:00Z", "by": "合成运营", "role": "operator",
                "evidence_ref": "sim://withdraw", "reason": "合成淘汰"})

    def tasks(self) -> list[tuple]:
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(
                "SELECT task_id, status, scope_key FROM validation_tasks ORDER BY task_id").fetchall()

    def dump(self) -> str:
        """整库逻辑内容（全部表的逐行转储）。"""

        conn = sqlite3.connect(self.db)
        try:
            return "\n".join(conn.iterdump())
        finally:
            conn.close()

    def refused(self, scope_key: str) -> str:
        with self.assertRaises(validation.ValidationError) as caught:
            self.open(scope_key)
        return str(caught.exception)

    # ---------------------------------------------------------------- 进行中：返回原来那一条

    def test_another_spelling_of_the_same_opportunity_gets_the_open_task(self):
        first, created = self.open(ORIGINAL)
        self.assertTrue(created)
        for spelling in (UNIFIED, THIRD, ORIGINAL):
            self.assertEqual(self.open(spelling, question="被挡下的另一种写法"), (first, False), spelling)
        self.assertEqual(self.tasks(), [(first, "open", ORIGINAL)], "始终只有一条任务，范围键是第一次的原写法")

    def test_the_rule_does_not_depend_on_which_spelling_came_first(self):
        first, created = self.open(UNIFIED)
        self.assertTrue(created)
        self.assertEqual(self.open(ORIGINAL), (first, False))
        self.assertEqual(self.open(THIRD), (first, False))
        self.assertEqual(self.tasks(), [(first, "open", UNIFIED)])

    def test_a_blocked_attempt_writes_nothing(self):
        self.open(ORIGINAL)
        before = self.dump()
        self.assertEqual(self.open(UNIFIED, question="被挡下", owner="另一位运营")[1], False)
        self.assertEqual(self.open(THIRD)[1], False)
        self.assertEqual(self.dump(), before, "被挡下的请求不留任务、事件，也不改已有任务")

    # ---------------------------------------------------------------- 办结：与精确键同一规则

    def test_a_closed_task_refuses_the_other_spelling_exactly_like_the_exact_key(self):
        first, _ = self.open(ORIGINAL)
        self.close(first)
        exact = self.refused(ORIGINAL)
        self.assertIn(f"已有办结任务 #{first}", exact)
        for spelling in (UNIFIED, THIRD):
            self.assertEqual(self.refused(spelling), exact, "同商机的另一种写法：同一规则、同一文案")
        self.assertEqual(self.tasks(), [(first, "closed", ORIGINAL)])

    # ---------------------------------------------------------------- 不受影响的情形

    def test_other_branch_data_class_creator_candidate_and_platform_are_not_affected(self):
        first, _ = self.open(ORIGINAL)  # simulated / demo / @g2_creator_01 / g2-demand-01
        for scope_key, options in (
            (UNIFIED, {"kind": "inquiry"}),  # 另一个分支
            (UNIFIED, {"data_class": "operational"}),  # 另一个数据类
            (OTHER_CREATOR, {}),  # 另一位博主，原写法
            (OTHER_CANDIDATE, {}),  # 另一个候选，原写法
            (OTHER_PLATFORM, {}),  # 平台名不只是大小写不同：另一条商机
        ):
            self.assertTrue(self.open(scope_key, **options)[1], (scope_key, options))
        self.assertEqual(len(self.tasks()), 6)
        self.assertEqual(self.tasks()[0], (first, "open", ORIGINAL), "原来那条任务不变")

    def test_tender_scope_keys_are_never_matched_by_letter_case(self):
        lower = validation.scope_key("tender", "find_tender", "ocds-a6-001", "*", "*")
        upper = validation.scope_key("tender", "find_tender", "OCDS-A6-001", "*", "*")
        self.assertNotEqual(self.open(lower)[0], self.open(upper)[0])

    def test_a_new_task_keeps_the_requested_spelling_of_its_scope_key(self):
        for index, platform in enumerate(("Sim-Platform", "sim-platform", "SIM-PLATFORM"), start=1):
            scope_key = creator_key(platform, candidate=f"g2-demand-0{index}")
            task_id, created = self.open(scope_key)
            self.assertTrue(created)
            self.assertEqual(self.tasks()[-1], (task_id, "open", scope_key))

    # ---------------------------------------------------------------- 修复前留下的任务

    def test_tasks_left_by_the_old_behavior_are_returned_not_multiplied(self):
        first, _ = self.open(ORIGINAL)
        with contextlib.closing(self.connect()) as conn:
            second = legacy_task_row(conn, first, UNIFIED)  # 修复前留下的另一份进行中任务
            conn.commit()
        for spelling in (THIRD, ORIGINAL):
            self.assertEqual(self.open(spelling), (first, False), "都没有精确匹配时返回最早那一条")
        self.assertEqual(self.open(UNIFIED), (second, False), "精确匹配仍按原规则")
        self.assertEqual(self.tasks(), [(first, "open", ORIGINAL), (second, "open", UNIFIED)],
                         "历史任务一条不改、一条不删")

    # ---------------------------------------------------------------- 写事务内

    def test_the_check_happens_inside_the_write_transaction(self):
        """连接 1 建了任务还没提交时，连接 2 的同类请求要等它提交；等到后读到的是连接 1 建的那条，不能各建一条。"""

        outcome = {}

        def second_request():
            try:
                outcome["result"] = self.open(UNIFIED)
            except Exception as exc:  # 记下来交给主线程断言
                outcome["error"] = exc

        conn1 = sqlite3.connect(self.db, isolation_level=None)
        conn1.row_factory = sqlite3.Row
        try:
            conn1.execute("BEGIN IMMEDIATE")
            held, created = validation.open_task(conn1, **task_args(ORIGINAL))  # 加入连接 1 的事务，尚未提交
            self.assertTrue(created)
            thread = threading.Thread(target=second_request, daemon=True)
            thread.start()
            thread.join(timeout=1.5)
            self.assertTrue(thread.is_alive(), "第二个请求在等写锁：判重不能抢在第一个提交之前")
            conn1.commit()
        finally:
            conn1.close()
        thread.join(timeout=20)
        self.assertFalse(thread.is_alive(), "第一个提交后第二个应当结束")
        self.assertNotIn("error", outcome, outcome.get("error"))
        self.assertEqual(outcome["result"], (held["task_id"], False))
        self.assertEqual(self.tasks(), [(held["task_id"], "open", ORIGINAL)])


def cli_output(*argv):
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = cli.main(list(argv))
    return code, stdout.getvalue(), stderr.getvalue()


class CliSameOpportunityTaskTest(unittest.TestCase):
    """CLI `validation open` 直接调用规则本体：同一候选、平台名只差大小写的两份输入开的是同一任务。"""

    LOWER, UPPER = "sim-platform", "Sim-Platform"
    CANDIDATE = "sim-creator-b"  # 合成输入里博主已确认的那个候选
    OPEN, DUE = "2026-12-11T12:00:00Z", "2026-12-20T12:00:00Z"

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(prefix="pigsy-task-cli-dedup-")
        self.addCleanup(self._dir.cleanup)
        self.tmp = Path(self._dir.name)
        self.db = str(self.tmp / "b.sqlite")
        self.inputs = {spelling: self.write_inputs(spelling, name=f"inputs-{index}")
                       for index, spelling in enumerate((self.LOWER, self.UPPER))}

    # ---------------------------------------------------------------- 辅助

    def write_inputs(self, platform: str, candidates: list[dict] | None = None, *, name: str) -> str:
        """合成博主输入的一份副本：平台名换成指定写法，写到临时目录里单独的文件。不写回产品自带的样例文件。"""

        raw = json.loads(BASE.read_text(encoding="utf-8"))
        candidates = candidates if candidates is not None else raw["candidates"]
        respelled = [dict(cand, creator=dict(cand["creator"], platform=platform)) for cand in candidates]
        path = self.tmp / f"{name}.json"
        path.write_text(json.dumps(dict(raw, candidates=respelled), ensure_ascii=False), encoding="utf-8")
        return str(path)

    def open_argv(self, inputs: str, candidate: str = CANDIDATE) -> list[str]:
        return ["validation", "open", "--config", B_CONFIG, "--db", self.db, "--candidate", candidate,
                "--inputs", inputs, "--owner", "合成运营", "--question", "合成问题", "--due", self.DUE,
                "--at", self.OPEN]

    def open(self, inputs: str, candidate: str = CANDIDATE) -> tuple[int, str, str]:
        return cli_output(*self.open_argv(inputs, candidate))

    def open_id(self, inputs: str, candidate: str = CANDIDATE) -> int:
        code, out, err = self.open(inputs, candidate)
        self.assertEqual(code, 0, msg=err)
        return int(out.split("任务 #")[1].split("：")[0])

    def record(self, task: int, name: str) -> None:
        code, out, err = cli_output("validation", "record", "--config", B_CONFIG, "--db", self.db,
                                    "--task", str(task), "--file", str(FIX / f"{name}.json"))
        self.assertEqual(code, 0, msg=err)

    def tasks(self) -> list[tuple]:
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute(
                "SELECT task_id, status, scope_key FROM validation_tasks ORDER BY task_id").fetchall()
        finally:
            conn.close()

    def scope(self, platform: str, candidate: str = CANDIDATE) -> str:
        return validation.scope_key("creator", platform, "sim-cr-002", candidate)

    # ---------------------------------------------------------------- 用例

    def test_another_spelling_of_the_same_candidate_gets_the_open_task(self):
        first = self.open_id(self.inputs[self.LOWER])
        code, out, err = self.open(self.inputs[self.UPPER])
        self.assertEqual(code, 0, msg=err)
        self.assertIn(f"已有未关闭任务 #{first}", out)
        self.assertNotIn("已新建", out)
        self.assertEqual(self.tasks(), [(first, "open", self.scope(self.LOWER))], "只有一条任务，范围键是第一次的原写法")

    def test_the_rule_does_not_depend_on_which_spelling_came_first(self):
        first = self.open_id(self.inputs[self.UPPER])
        code, out, err = self.open(self.inputs[self.LOWER])
        self.assertEqual(code, 0, msg=err)
        self.assertIn(f"已有未关闭任务 #{first}", out)
        self.assertEqual(self.tasks(), [(first, "open", self.scope(self.UPPER))])

    def test_a_closed_task_refuses_the_other_spelling_exactly_like_the_exact_key(self):
        first = self.open_id(self.inputs[self.LOWER])
        for name in ("b2-confirm", "b2-quote", "b2-advance"):
            self.record(first, name)
        exact = cli_output(*self.open_argv(self.inputs[self.LOWER]))
        self.assertEqual(exact[0], 2, msg=exact[1])
        self.assertIn(f"已有办结任务 #{first}", exact[2])
        self.assertIn("不重复创建", exact[2])
        self.assertNotIn("Traceback", exact[2])
        variant = self.open(self.inputs[self.UPPER])
        self.assertEqual(variant, exact, "同商机的另一种写法：同一规则、同一文案")
        self.assertEqual(self.tasks(), [(first, "closed", self.scope(self.LOWER))])

    def test_another_candidate_or_creator_under_the_variant_spelling_gets_its_own_task(self):
        self.open_id(self.inputs[self.LOWER])
        raw = json.loads(BASE.read_text(encoding="utf-8"))
        mug = raw["candidates"][1]  # sim-creator-b
        other_candidate = dict(mug, candidate_id="sim-creator-b-yoga-mat")  # 同一博主的另一项需求
        other_creator = dict(mug, candidate_id="sim-creator-b-other-creator",
                             creator=dict(mug["creator"], creator_id="sim-cr-other", handle="@sim_other"))
        variant = self.write_inputs(self.UPPER, [mug, other_candidate, other_creator], name="variant")
        second = self.open_id(variant, other_candidate["candidate_id"])
        third = self.open_id(variant, other_creator["candidate_id"])
        self.assertEqual(self.tasks(), [
            (1, "open", self.scope(self.LOWER)),
            (second, "open", self.scope(self.UPPER, other_candidate["candidate_id"])),
            (third, "open", validation.scope_key("creator", self.UPPER, "sim-cr-other",
                                                 other_creator["candidate_id"])),
        ])

    def test_concurrent_cli_opens_with_the_two_spellings_create_one_task(self):
        """两个进程各按一种写法同时建任务：一个新建，另一个拿到它建的那条；库里只有一条。"""

        store.connect(self.db).close()  # 先把库建好：这里比的是建任务的判重，不是两个进程同时初始化一个新库
        procs = [subprocess.Popen([sys.executable, "-m", "pigsy_scout", *self.open_argv(self.inputs[spelling])],
                                  cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for spelling in (self.LOWER, self.UPPER)]
        outs = [proc.communicate() for proc in procs]
        for (out, err), proc in zip(outs, procs):
            self.assertEqual(proc.returncode, 0, msg=err)
            self.assertNotIn("Traceback", err)
        self.assertEqual(sum("已新建" in out for out, _ in outs), 1)
        self.assertEqual(sum("已有未关闭任务" in out for out, _ in outs), 1)
        self.assertEqual(len(self.tasks()), 1)


if __name__ == "__main__":
    unittest.main()
