"""M2.1 截止时间硬规则回归与验收测试。

区分真实样本与模拟样例：
- 真实快照：fixtures/fts-2026-11-30.json 中的三条对照公告（112624-2026、112566-2026、112512-2026）
- 模拟样例：fixtures/m2/simulated-amendment-112512.json 及本测试构造的多标段/多轮次/边界更正包

回放入池统一通过 --observed-at 显式固定观察时点，使测试完全独立于运行机器的当前日期，
同时严格验证与线上一致的“截至评估时点已知”口径（observed_at <= evaluated_at 且 release_date <= evaluated_at）。
"""

import contextlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from pigsy_scout import cli

ROOT = Path(__file__).resolve().parent.parent
SCREEN_CONFIG = str(ROOT / "configs/screen-deadline.json")
REAL_CONFIG = str(ROOT / "configs/replay-real.json")
ONLINE_CONFIG = str(ROOT / "configs/online-tender.json")
SIM_AMEND_112512 = str(ROOT / "fixtures/m2/simulated-amendment-112512.json")

SNAPSHOT_OBSERVED_AT = "2026-11-30T03:00:00Z"
FIXED_AT = "2026-12-11T12:00:00Z"


def cli_output(*argv) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = cli.main(list(argv))
    return code, stdout.getvalue(), stderr.getvalue()


def make_package(releases: list[dict], *, uri="urn:pigsy-scout:simulated:test") -> dict:
    return {
        "uri": uri,
        "version": "1.1",
        "publishedDate": "2026-12-01T00:00:00Z",
        "license": "http://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/",
        "releases": releases,
    }


def query_all(db_path: Path, sql: str, params=()) -> list[sqlite3.Row]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def rows_as_dicts(db_path: Path, sql: str, params=()) -> list[dict]:
    return [dict(row) for row in query_all(db_path, sql, params)]


def schema_version(db_path: Path) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("PRAGMA schema_version").fetchone()[0]
    finally:
        conn.close()


class DeadlineRuleAcceptance(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._dir.name)

    def tearDown(self):
        self._dir.cleanup()

    def run_ok(self, *argv) -> str:
        code, out, err = cli_output(*argv)
        self.assertEqual(code, 0, msg=f"argv={argv!r}\nstderr={err}")
        self.assertEqual(err, "")
        return out

    def write_pkg(self, name: str, releases: list[dict]) -> str:
        path = self.tmp / f"{name}.json"
        path.write_text(
            json.dumps(make_package(releases, uri=f"urn:pigsy-scout:simulated:{name}")),
            encoding="utf-8",
        )
        return str(path)

    def test_m2_real_snapshot_three_notices_and_simulated_amendment_lifecycle(self):
        """M2.md 人工预期逐项比对 + 核实任务幂等 + 模拟补证重算 + 保留两次决定。"""

        db = self.tmp / "m2-real.sqlite"
        # 正常 M1 入口入池真实快照，并显式固定观察时点（独立于机器当前日期）
        self.run_ok(
            "run", "--config", SCREEN_CONFIG, "--db", str(db),
            "--observed-at", SNAPSHOT_OBSERVED_AT,
        )

        # 固定回放时点 2026-12-11T12:00:00Z
        out1 = self.run_ok("screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", FIXED_AT)
        self.assertIn("评估 10 项（通过 8 / 淘汰本轮投标 1 / 待核实 1）", out1)

        by_ocid = {
            row["ocid"]: row
            for row in query_all(db, "SELECT * FROM rule_decisions")
        }
        # 112624-2026: 2027-01-13T12:00:00Z → 通过
        d_pass = by_ocid["ocds-h6vhtk-07c5d0"]
        self.assertEqual(d_pass["outcome"], "pass")
        self.assertEqual(d_pass["reason_code"], "before_deadline")
        self.assertEqual(d_pass["round_id"], "EDC/2026/4493")
        self.assertEqual(d_pass["lot_id"], "*")
        self.assertEqual(d_pass["deadline_utc"], "2027-01-13T12:00:00Z")
        self.assertEqual(d_pass["rule_version"], "1.0.0")
        pass_ref = json.loads(d_pass["evidence_refs"])[0]
        self.assertEqual(pass_ref["release_id"], "112624-2026")
        self.assertEqual(pass_ref["observed_at"], SNAPSHOT_OBSERVED_AT)

        # 112566-2026: status=active, 2026-11-28T16:00:00Z → 淘汰本轮投标
        d_reject = by_ocid["ocds-h6vhtk-07c5ad"]
        self.assertEqual(d_reject["outcome"], "reject")
        self.assertEqual(d_reject["reason_code"], "past_deadline")
        self.assertEqual(d_reject["round_id"], "SBU-COFAWC-64307-KS-26")
        self.assertEqual(d_reject["deadline_utc"], "2026-11-28T16:00:00Z")
        self.assertEqual(json.loads(d_reject["evidence_refs"])[0]["release_id"], "112566-2026")

        # 112512-2026: 2026-12-11（日精度）→ 待核实，新建 1 条开放核实任务
        d_verify = by_ocid["ocds-h6vhtk-07c58a"]
        self.assertEqual(d_verify["outcome"], "verify")
        self.assertEqual(d_verify["reason_code"], "insufficient_precision_date_only")
        self.assertEqual(d_verify["deadline_raw"], "2026-12-11")
        self.assertIsNone(d_verify["deadline_utc"])
        self.assertEqual(json.loads(d_verify["evidence_refs"])[0]["release_id"], "112512-2026")

        tasks1 = query_all(db, "SELECT * FROM verification_tasks")
        self.assertEqual(len(tasks1), 1)
        self.assertEqual(tasks1[0]["ocid"], "ocds-h6vhtk-07c58a")
        self.assertEqual(tasks1[0]["status"], "open")
        self.assertEqual(tasks1[0]["created_decision_id"], d_verify["decision_id"])

        # 重复运行不得重复派发核实任务，也不产生冗余重复决定
        out2 = self.run_ok("screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", FIXED_AT)
        self.assertIn("新增决定 0 条", out2)
        self.assertIn("本次新建 0 / 关闭 0", out2)
        self.assertEqual(len(query_all(db, "SELECT * FROM verification_tasks")), 1)
        self.assertEqual(len(query_all(db, "SELECT * FROM rule_decisions")), 10)

        # 补入标明为模拟的更正公告（观察时点 2026-12-11T12:00:00Z，截止 17:00:00Z）并重算
        self.run_ok(
            "run", "--config", SCREEN_CONFIG, "--db", str(db),
            "--input", SIM_AMEND_112512, "--observed-at", FIXED_AT,
        )
        out3 = self.run_ok("screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", FIXED_AT)
        self.assertIn("评估 10 项（通过 9 / 淘汰本轮投标 1 / 待核实 0）", out3)
        self.assertIn("新增决定 1 条", out3)
        self.assertIn("本次新建 0 / 关闭 1", out3)

        # 检查保留两次决定及各自证据链
        history = query_all(
            db,
            "SELECT * FROM rule_decisions WHERE ocid = 'ocds-h6vhtk-07c58a' ORDER BY decision_id ASC",
        )
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["outcome"], "verify")
        self.assertEqual(json.loads(history[0]["evidence_refs"])[0]["release_id"], "112512-2026")
        self.assertEqual(history[1]["outcome"], "pass")
        self.assertEqual(history[1]["deadline_utc"], "2026-12-11T17:00:00Z")
        self.assertEqual(
            json.loads(history[1]["evidence_refs"])[0]["release_id"], "simulated-112512-2026-a1"
        )

        # 检查原核实任务被正确关闭并关联两次决定
        tasks2 = query_all(db, "SELECT * FROM verification_tasks")
        self.assertEqual(len(tasks2), 1)
        self.assertEqual(tasks2[0]["status"], "resolved")
        self.assertEqual(tasks2[0]["created_decision_id"], history[0]["decision_id"])
        self.assertEqual(tasks2[0]["resolved_decision_id"], history[1]["decision_id"])

        # CLI 查看决定历史与任务队列
        dec_out = self.run_ok(
            "decisions", "--config", SCREEN_CONFIG, "--db", str(db), "--ocid", "ocds-h6vhtk-07c58a"
        )
        self.assertIn("[当前]", dec_out)
        self.assertIn("[历史]", dec_out)
        self.assertIn("112512-2026", dec_out)
        self.assertIn("simulated-112512-2026-a1", dec_out)

        open_out = self.run_ok("tasks", "--config", SCREEN_CONFIG, "--db", str(db))
        self.assertIn("库内未关闭 0 条 / 已关闭 1 条", open_out)
        all_out = self.run_ok("tasks", "--config", SCREEN_CONFIG, "--db", str(db), "--status", "all")
        self.assertIn("[已解决]", all_out)

    def test_late_backfill_with_earlier_release_date_cannot_pollute_historical_replay(self):
        """发布日期早于 T1、但入池观察时间晚于 T1 的补录/更正，不得进入 T1 历史回放，
        且回放（无论是否带 --replay）不得污染既有两次决定或当前核实任务。"""

        db = self.tmp / "bitemporal.sqlite"

        # 方向 1：T1 时为待核实（open），T_obs > T1 补录更早 release_date 的更正，T2 时转为通过（resolved）
        self.run_ok(
            "run", "--config", SCREEN_CONFIG, "--db", str(db),
            "--observed-at", SNAPSHOT_OBSERVED_AT,
        )
        # T1 = 2026-12-11T12:00:00Z：首次评估 → verify，创建任务 #1
        self.run_ok(
            "screen", "--config", SCREEN_CONFIG, "--db", str(db),
            "--ocid", "ocds-h6vhtk-07c58a", "--at", "2026-12-11T12:00:00Z",
        )
        # 补录在 15:00:00Z 才入池，但其 release_date 是 10 天前的 2026-12-01T10:00:00Z
        self.run_ok(
            "run", "--config", SCREEN_CONFIG, "--db", str(db),
            "--input", SIM_AMEND_112512, "--observed-at", "2026-12-11T15:00:00Z",
        )
        # T2 = 2026-12-11T15:05:00Z：补录已入池 → pass，保留两次决定，关闭任务 #1
        self.run_ok(
            "screen", "--config", SCREEN_CONFIG, "--db", str(db),
            "--ocid", "ocds-h6vhtk-07c58a", "--at", "2026-12-11T15:05:00Z",
        )

        decisions_before = rows_as_dicts(
            db, "SELECT * FROM rule_decisions WHERE ocid = 'ocds-h6vhtk-07c58a' ORDER BY decision_id"
        )
        tasks_before = rows_as_dicts(
            db, "SELECT * FROM verification_tasks WHERE ocid = 'ocds-h6vhtk-07c58a' ORDER BY task_id"
        )
        self.assertEqual([d["outcome"] for d in decisions_before], ["verify", "pass"])
        self.assertEqual(len(tasks_before), 1)
        self.assertEqual(tasks_before[0]["status"], "resolved")
        self.assertEqual(tasks_before[0]["created_decision_id"], decisions_before[0]["decision_id"])
        self.assertEqual(tasks_before[0]["resolved_decision_id"], decisions_before[1]["decision_id"])

        # 回放 T1（12:00:00Z）以及补录入池前 1 秒（14:59:59Z），分别测不带 --replay 与带 --replay：
        # 补录虽然 release_date=12-01 <= 12-11，但 observed_at=15:00 > 评估时点，必须被排除！
        for replay_at in ("2026-12-11T12:00:00Z", "2026-12-11T14:59:59Z"):
            for extra in ((), ("--replay",)):
                with self.subTest(replay_at=replay_at, extra=extra):
                    out = self.run_ok(
                        "screen", "--config", SCREEN_CONFIG, "--db", str(db),
                        "--ocid", "ocds-h6vhtk-07c58a", "--at", replay_at, *extra,
                    )
                    self.assertIn("结果            待核实（insufficient_precision_date_only）", out)
                    self.assertIn("112512-2026", out)
                    self.assertNotIn("simulated-112512-2026-a1", out)
                    self.assertIn("新增决定 0 条", out)
                    self.assertEqual(
                        rows_as_dicts(
                            db,
                            "SELECT * FROM rule_decisions WHERE ocid = 'ocds-h6vhtk-07c58a' ORDER BY decision_id",
                        ),
                        decisions_before,
                    )
                    self.assertEqual(
                        rows_as_dicts(
                            db,
                            "SELECT * FROM verification_tasks WHERE ocid = 'ocds-h6vhtk-07c58a' ORDER BY task_id",
                        ),
                        tasks_before,
                    )

        # 方向 2：T1 时为通过，T_obs > T1 补录更早 release_date 的删除更正，T2 时转为待核实（open 任务）
        pkg_pass = self.write_pkg(
            "bf-pass",
            [
                {
                    "ocid": "ocds-late-delete",
                    "id": "ld-1",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2027-01-13T12:00:00Z"}},
                }
            ],
        )
        pkg_late_del = self.write_pkg(
            "bf-del",
            [
                {
                    "ocid": "ocds-late-delete",
                    "id": "ld-2",
                    "date": "2026-12-01T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": None}},
                }
            ],
        )
        self.run_ok(
            "run", "--config", SCREEN_CONFIG, "--db", str(db),
            "--input", pkg_pass, "--observed-at", SNAPSHOT_OBSERVED_AT,
        )
        self.run_ok(
            "screen", "--config", SCREEN_CONFIG, "--db", str(db),
            "--ocid", "ocds-late-delete", "--at", "2026-12-11T12:00:00Z",
        )
        # 删除更正直到 15:00:00Z 才入池（但 release_date 是 12-01）
        self.run_ok(
            "run", "--config", SCREEN_CONFIG, "--db", str(db),
            "--input", pkg_late_del, "--observed-at", "2026-12-11T15:00:00Z",
        )
        self.run_ok(
            "screen", "--config", SCREEN_CONFIG, "--db", str(db),
            "--ocid", "ocds-late-delete", "--at", "2026-12-11T15:05:00Z",
        )

        del_decs_before = rows_as_dicts(
            db, "SELECT * FROM rule_decisions WHERE ocid = 'ocds-late-delete' ORDER BY decision_id"
        )
        del_tasks_before = rows_as_dicts(
            db, "SELECT * FROM verification_tasks WHERE ocid = 'ocds-late-delete' ORDER BY task_id"
        )
        self.assertEqual([d["outcome"] for d in del_decs_before], ["pass", "verify"])
        self.assertEqual(len(del_tasks_before), 1)
        self.assertEqual(del_tasks_before[0]["status"], "open")

        # 回放 T1（12:00:00Z）：不得看到 15:00 才入池的删除更正（应返回 pass），
        # 且绝不可关闭 T2 的开放核实任务或向 rule_decisions 写入回放行！
        for extra in ((), ("--replay",)):
            out = self.run_ok(
                "screen", "--config", SCREEN_CONFIG, "--db", str(db),
                "--ocid", "ocds-late-delete", "--at", "2026-12-11T12:00:00Z", *extra,
            )
            self.assertIn("结果            通过（before_deadline）", out)
            self.assertNotIn("ld-2", out)
            self.assertEqual(
                rows_as_dicts(
                    db, "SELECT * FROM rule_decisions WHERE ocid = 'ocds-late-delete' ORDER BY decision_id"
                ),
                del_decs_before,
            )
            self.assertEqual(
                rows_as_dicts(
                    db, "SELECT * FROM verification_tasks WHERE ocid = 'ocds-late-delete' ORDER BY task_id"
                ),
                del_tasks_before,
            )

    def test_verify_to_reject_and_reopen_new_task_cycle(self):
        """补证后转为淘汰并关闭任务；若后续更正再删除截止时间，新开独立核实任务并保留旧任务记录。"""

        db = self.tmp / "reopen.sqlite"
        p1 = self.write_pkg(
            "cyc1",
            [
                {
                    "ocid": "ocds-cycle",
                    "id": "r1",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2026-12-11"}},
                }
            ],
        )
        p2 = self.write_pkg(
            "cyc2",
            [
                {
                    "ocid": "ocds-cycle",
                    "id": "r2",
                    "date": "2026-12-01T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2026-12-11T10:00:00Z"}},
                }
            ],
        )
        p3 = self.write_pkg(
            "cyc3",
            [
                {
                    "ocid": "ocds-cycle",
                    "id": "r3",
                    "date": "2026-12-02T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": ""}},
                }
            ],
        )
        self.run_ok("run", "--config", SCREEN_CONFIG, "--db", str(db), "--input", p1, "--observed-at", SNAPSHOT_OBSERVED_AT)
        self.run_ok("screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", FIXED_AT)
        self.run_ok("run", "--config", SCREEN_CONFIG, "--db", str(db), "--input", p2, "--observed-at", "2026-12-01T12:00:00Z")
        self.run_ok("screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", FIXED_AT)
        self.run_ok("run", "--config", SCREEN_CONFIG, "--db", str(db), "--input", p3, "--observed-at", "2026-12-02T12:00:00Z")
        self.run_ok("screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", FIXED_AT)

        decs = query_all(db, "SELECT * FROM rule_decisions ORDER BY decision_id")
        self.assertEqual([d["outcome"] for d in decs], ["verify", "reject", "verify"])
        tasks = query_all(db, "SELECT * FROM verification_tasks ORDER BY task_id")
        self.assertEqual(len(tasks), 2)
        self.assertEqual(tasks[0]["status"], "resolved")
        self.assertEqual(tasks[0]["resolved_decision_id"], decs[1]["decision_id"])
        self.assertEqual(tasks[1]["status"], "open")
        self.assertEqual(tasks[1]["created_decision_id"], decs[2]["decision_id"])

        dec_out = self.run_ok(
            "decisions", "--config", SCREEN_CONFIG, "--db", str(db), "--ocid", "ocds-cycle"
        )
        self.assertIn("共 3 条规则决定", dec_out)
        task_out = self.run_ok(
            "tasks", "--config", SCREEN_CONFIG, "--db", str(db), "--ocid", "ocds-cycle"
        )
        self.assertIn("任务 #2 [待处理]", task_out)
        self.assertNotIn("任务 #1 [已解决]", task_out)

    def test_exact_equality_and_timezone_boundaries(self):
        """截止相等淘汰、跨时区精确比较、无时区时间戳与日精度边界。"""

        db = self.tmp / "tz.sqlite"
        pkg = self.write_pkg(
            "tz-cases",
            [
                {
                    "ocid": "ocds-tz-eq-utc",
                    "id": "rel-eq-utc",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2026-12-11T12:00:00Z"}},
                },
                {
                    "ocid": "ocds-tz-eq-offset",
                    "id": "rel-eq-offset",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2026-12-11T13:00:00+01:00"}},
                },
                {
                    "ocid": "ocds-tz-pass-offset",
                    "id": "rel-pass-offset",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2026-12-11T07:00:01-05:00"}},
                },
                {
                    "ocid": "ocds-tz-micro-pass",
                    "id": "rel-micro-pass",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {
                        "id": "R1",
                        "tenderPeriod": {"endDate": "2026-12-11T12:00:00.000001Z"},
                    },
                },
                {
                    "ocid": "ocds-tz-naive",
                    "id": "rel-naive",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2026-12-11T12:00:00"}},
                },
                {
                    "ocid": "ocds-tz-date-only",
                    "id": "rel-date-only",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2026-12-11"}},
                },
                {
                    "ocid": "ocds-tz-missing",
                    "id": "rel-missing",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {"id": "R1", "title": "No deadline"},
                },
            ],
        )
        self.run_ok(
            "run", "--config", SCREEN_CONFIG, "--db", str(db),
            "--input", pkg, "--observed-at", SNAPSHOT_OBSERVED_AT,
        )
        # 用东八区传入等价的 2026-12-11T12:00:00Z
        self.run_ok(
            "screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", "2026-12-11T20:00:00+08:00"
        )
        rows = {
            r["ocid"]: (r["outcome"], r["reason_code"], r["deadline_utc"])
            for r in query_all(db, "SELECT * FROM rule_decisions")
        }
        self.assertEqual(rows["ocds-tz-eq-utc"], ("reject", "at_deadline", "2026-12-11T12:00:00Z"))
        self.assertEqual(rows["ocds-tz-eq-offset"], ("reject", "at_deadline", "2026-12-11T12:00:00Z"))
        self.assertEqual(rows["ocds-tz-pass-offset"], ("pass", "before_deadline", "2026-12-11T12:00:01Z"))
        self.assertEqual(
            rows["ocds-tz-micro-pass"], ("pass", "before_deadline", "2026-12-11T12:00:00.000001Z")
        )
        self.assertEqual(rows["ocds-tz-naive"], ("verify", "missing_timezone", None))
        self.assertEqual(rows["ocds-tz-date-only"], ("verify", "insufficient_precision_date_only", None))
        self.assertEqual(rows["ocds-tz-missing"], ("verify", "missing_deadline", None))

        # 日精度全时区边界（2026-12-11 对应 [2026-12-10T10:00:00Z, 2026-12-12T12:00:00Z)）
        for at, expected in [
            ("2026-12-10T09:59:59Z", "pass"),
            ("2026-12-10T10:00:00Z", "verify"),
            ("2026-12-12T11:59:59Z", "verify"),
            ("2026-12-12T12:00:00Z", "reject"),
        ]:
            with self.subTest(date_only_at=at):
                out = self.run_ok(
                    "screen", "--config", SCREEN_CONFIG, "--db", str(db),
                    "--ocid", "ocds-tz-date-only", "--at", at, "--replay",
                )
                label = {"pass": "通过", "reject": "淘汰本轮投标", "verify": "待核实"}[expected]
                self.assertIn(f"结果            {label}", out)

        # 无时区时间戳边界（2026-12-11T12:00:00 对应 [2026-12-10T22:00:00Z, 2026-12-12T00:00:00Z)）
        for at, expected in [
            ("2026-12-10T21:59:59Z", "pass"),
            ("2026-12-10T22:00:00Z", "verify"),
            ("2026-12-11T23:59:59Z", "verify"),
            ("2026-12-12T00:00:00Z", "reject"),
        ]:
            with self.subTest(naive_at=at):
                out = self.run_ok(
                    "screen", "--config", SCREEN_CONFIG, "--db", str(db),
                    "--ocid", "ocds-tz-naive", "--at", at, "--replay",
                )
                label = {"pass": "通过", "reject": "淘汰本轮投标", "verify": "待核实"}[expected]
                self.assertIn(f"结果            {label}", out)

    def test_lot_and_round_isolation_and_out_of_order_ingestion(self):
        """按标段与采购轮次独立生效：关闭一标段/一轮次不影响其他标段或后续轮次；乱序入池结果一致。"""

        db = self.tmp / "lots-rounds.sqlite"
        # 故意先入库较晚的第二轮和标段更正，再入库较早的初始公告（均在 FIXED_AT 之前入池）
        later_pkg = self.write_pkg(
            "later",
            [
                {
                    "ocid": "ocds-multi",
                    "id": "rel-r1-lot3-fix",
                    "date": "2026-12-02T10:00:00Z",
                    "tender": {
                        "id": "ROUND-1",
                        "lots": [
                            {"id": "LOT-3", "tenderPeriod": {"endDate": "2026-12-20T12:00:00Z"}}
                        ],
                    },
                },
                {
                    "ocid": "ocds-multi",
                    "id": "rel-r2-open",
                    "date": "2026-12-03T10:00:00Z",
                    "tender": {
                        "id": "ROUND-2",
                        "tenderPeriod": {"endDate": "2027-02-01T12:00:00Z"},
                    },
                },
            ],
        )
        initial_pkg = self.write_pkg(
            "initial",
            [
                {
                    "ocid": "ocds-multi",
                    "id": "rel-r1-init",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {
                        "id": "ROUND-1",
                        "lots": [
                            {"id": "LOT-1", "tenderPeriod": {"endDate": "2026-11-30T12:00:00Z"}},
                            {"id": "LOT-2", "tenderPeriod": {"endDate": "2027-01-10T12:00:00Z"}},
                            {"id": "LOT-3", "tenderPeriod": {"endDate": "2026-12-11"}},
                        ],
                    },
                }
            ],
        )
        self.run_ok("run", "--config", SCREEN_CONFIG, "--db", str(db), "--input", later_pkg, "--observed-at", "2026-12-04T08:00:00Z")
        self.run_ok("run", "--config", SCREEN_CONFIG, "--db", str(db), "--input", initial_pkg, "--observed-at", "2026-12-04T09:00:00Z")
        self.run_ok("screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", FIXED_AT)

        scoped = {
            (r["round_id"], r["lot_id"]): r["outcome"]
            for r in query_all(db, "SELECT * FROM rule_decisions")
        }
        self.assertEqual(
            scoped,
            {
                ("ROUND-1", "LOT-1"): "reject",
                ("ROUND-1", "LOT-2"): "pass",
                ("ROUND-1", "LOT-3"): "pass",
                ("ROUND-2", "*"): "pass",
            },
        )
        self.assertEqual(len(query_all(db, "SELECT * FROM verification_tasks")), 0)

    def test_ambiguous_scope_cases_and_related_lots_targeting(self):
        """适用范围不明进待核实：多标段顶层更正、未知 relatedLots、无 ID 标段、多轮次无 tender.id、hasLots 无标段。"""

        db = self.tmp / "ambiguous.sqlite"
        pkg = self.write_pkg(
            "ambiguous-init",
            [
                {
                    "ocid": "ocds-amb-multilot",
                    "id": "a1",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {
                        "id": "R1",
                        "lots": [
                            {"id": "L1", "tenderPeriod": {"endDate": "2027-01-10T12:00:00Z"}},
                            {"id": "L2", "tenderPeriod": {"endDate": "2027-01-15T12:00:00Z"}},
                        ],
                    },
                },
                {
                    "ocid": "ocds-amb-multilot",
                    "id": "a2",
                    "date": "2026-12-01T10:00:00Z",
                    "tender": {
                        "id": "R1",
                        "tenderPeriod": {"endDate": "2027-02-01T12:00:00Z"},
                    },
                },
                {
                    "ocid": "ocds-targeted-lot",
                    "id": "t1",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {
                        "id": "R1",
                        "lots": [
                            {"id": "L1", "tenderPeriod": {"endDate": "2026-11-28T12:00:00Z"}},
                            {"id": "L2", "tenderPeriod": {"endDate": "2026-11-28T12:00:00Z"}},
                        ],
                    },
                },
                {
                    "ocid": "ocds-targeted-lot",
                    "id": "t2",
                    "date": "2026-12-01T10:00:00Z",
                    "tender": {
                        "id": "R1",
                        "tenderPeriod": {"endDate": "2027-02-01T12:00:00Z"},
                        "amendments": [{"id": "am1", "relatedLots": ["L1"]}],
                    },
                },
                {
                    "ocid": "ocds-unnamed-lot",
                    "id": "u1",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {
                        "id": "R1",
                        "lots": [{"title": "Missing ID", "tenderPeriod": {"endDate": "2027-01-10T12:00:00Z"}}],
                    },
                },
                {
                    "ocid": "ocds-haslots-missing",
                    "id": "h1",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {
                        "id": "R1",
                        "hasLots": True,
                        "tenderPeriod": {"endDate": "2027-01-10T12:00:00Z"},
                    },
                },
                {
                    "ocid": "ocds-amb-round",
                    "id": "mr1",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2027-01-10T12:00:00Z"}},
                },
                {
                    "ocid": "ocds-amb-round",
                    "id": "mr2",
                    "date": "2026-11-28T10:00:00Z",
                    "tender": {"id": "R2", "tenderPeriod": {"endDate": "2027-01-20T12:00:00Z"}},
                },
                {
                    "ocid": "ocds-amb-round",
                    "id": "mr3",
                    "date": "2026-12-01T10:00:00Z",
                    "tender": {"tenderPeriod": {"endDate": "2027-03-01T12:00:00Z"}},
                },
            ],
        )
        self.run_ok("run", "--config", SCREEN_CONFIG, "--db", str(db), "--input", pkg, "--observed-at", "2026-12-01T12:00:00Z")
        self.run_ok("screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", FIXED_AT)

        rows = {
            (r["ocid"], r["round_id"], r["lot_id"]): (r["outcome"], r["reason_code"])
            for r in query_all(db, "SELECT * FROM rule_decisions")
        }
        self.assertEqual(rows[("ocds-amb-multilot", "R1", "L1")], ("verify", "ambiguous_scope"))
        self.assertEqual(rows[("ocds-amb-multilot", "R1", "L2")], ("verify", "ambiguous_scope"))
        self.assertEqual(rows[("ocds-targeted-lot", "R1", "L1")], ("pass", "before_deadline"))
        self.assertEqual(rows[("ocds-targeted-lot", "R1", "L2")], ("reject", "past_deadline"))
        self.assertEqual(rows[("ocds-unnamed-lot", "R1", "*")], ("verify", "ambiguous_scope"))
        self.assertEqual(rows[("ocds-haslots-missing", "R1", "*")], ("verify", "ambiguous_scope"))
        self.assertEqual(rows[("ocds-amb-round", "R1", "*")], ("verify", "ambiguous_scope"))
        self.assertEqual(rows[("ocds-amb-round", "R2", "*")], ("verify", "ambiguous_scope"))

        clarify = self.write_pkg(
            "clarify",
            [
                {
                    "ocid": "ocds-amb-multilot",
                    "id": "a3",
                    "date": "2026-12-02T10:00:00Z",
                    "tender": {
                        "id": "R1",
                        "lots": [
                            {"id": "L1", "tenderPeriod": {"endDate": "2027-02-01T12:00:00Z"}},
                            {"id": "L2", "tenderPeriod": {"endDate": "2026-12-01T12:00:00Z"}},
                        ],
                    },
                }
            ],
        )
        self.run_ok("run", "--config", SCREEN_CONFIG, "--db", str(db), "--input", clarify, "--observed-at", "2026-12-02T12:00:00Z")
        self.run_ok("screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", FIXED_AT, "--ocid", "ocds-amb-multilot")
        resolved = {
            r["lot_id"]: r["status"]
            for r in query_all(
                db, "SELECT * FROM verification_tasks WHERE ocid = 'ocds-amb-multilot'"
            )
        }
        self.assertEqual(resolved, {"L1": "resolved", "L2": "resolved"})

    def test_haslots_placeholder_task_closes_when_lots_supplied_and_isolates_replay(self):
        """同一采购轮次由 hasLots=true 未给标段补齐为明确标段且各有准确截止后：
        1) 该轮次原 * 开放任务自动收尾，无悬挂旧任务；
        2) 初次 * 决定仍可在 decisions 中查到且退为 [历史]，新标段决定为 [当前]；
        3) 同流程其他轮次与其它流程的 * 开放任务不被误关；
        4) 回放更早时点（无论是否带 --replay）与现行决定、任务完全隔离。"""

        db = self.tmp / "haslots-resolve.sqlite"
        # 初始包：
        # - ocds-lots-flow 的 R1：hasLots=true 但未给标段 → 占位 * 开放任务
        # - ocds-lots-flow 的 R2：同流程另一轮次，同样 hasLots=true 未给标段 → 不应被 R1 补齐误关
        # - ocds-other-star：另一流程的整包日精度待核实 → 不应被误关
        init_pkg = self.write_pkg(
            "haslots-init",
            [
                {
                    "ocid": "ocds-lots-flow",
                    "id": "hl-r1-1",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {
                        "id": "R1",
                        "hasLots": True,
                        "tenderPeriod": {"endDate": "2027-01-10T12:00:00Z"},
                    },
                },
                {
                    "ocid": "ocds-lots-flow",
                    "id": "hl-r2-1",
                    "date": "2026-11-27T11:00:00Z",
                    "tender": {
                        "id": "R2",
                        "hasLots": True,
                        "tenderPeriod": {"endDate": "2027-01-15T12:00:00Z"},
                    },
                },
                {
                    "ocid": "ocds-other-star",
                    "id": "os-1",
                    "date": "2026-11-27T12:00:00Z",
                    "tender": {
                        "id": "R1",
                        "tenderPeriod": {"endDate": "2026-12-11"},
                    },
                },
            ],
        )
        self.run_ok(
            "run", "--config", SCREEN_CONFIG, "--db", str(db),
            "--input", init_pkg, "--observed-at", SNAPSHOT_OBSERVED_AT,
        )
        # T1 = 2026-12-11T12:00:00Z：三条均为 * 开放任务
        out_t1 = self.run_ok("screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", FIXED_AT)
        self.assertIn("本次新建 3 / 关闭 0　当前库内未关闭 3 / 已关闭 0", out_t1)

        # 补齐 ocds-lots-flow 轮次 R1 的明确标段 L1（通过）与 L2（淘汰），观察时点 15:00:00Z
        supply_pkg = self.write_pkg(
            "haslots-supply-r1",
            [
                {
                    "ocid": "ocds-lots-flow",
                    "id": "hl-r1-2",
                    "date": "2026-12-01T10:00:00Z",
                    "tender": {
                        "id": "R1",
                        "hasLots": True,
                        "lots": [
                            {"id": "L1", "tenderPeriod": {"endDate": "2027-01-10T12:00:00Z"}},
                            {"id": "L2", "tenderPeriod": {"endDate": "2026-11-28T16:00:00Z"}},
                        ],
                    },
                }
            ],
        )
        self.run_ok(
            "run", "--config", SCREEN_CONFIG, "--db", str(db),
            "--input", supply_pkg, "--observed-at", "2026-12-11T15:00:00Z",
        )

        # T2 = 2026-12-11T15:05:00Z：全库重算，只应关闭 R1 的占位 * 任务，其余两条 * 保持 open
        out_t2 = self.run_ok(
            "screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", "2026-12-11T15:05:00Z"
        )
        self.assertIn("本次新建 0 / 关闭 1　当前库内未关闭 2 / 已关闭 1", out_t2)
        self.assertIn("关闭被替代的占位核实任务", out_t2)

        # 原样重跑 T2 幂等
        out_t2_repeat = self.run_ok(
            "screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", "2026-12-11T15:05:00Z"
        )
        self.assertIn("新增决定 0 条", out_t2_repeat)
        self.assertIn("本次新建 0 / 关闭 0　当前库内未关闭 2 / 已关闭 1", out_t2_repeat)

        # 检查任务表：仅 (ocds-lots-flow, R1, *) 已解决；R2 与 ocds-other-star 均保持 open
        tasks_by_key = {
            (r["ocid"], r["round_id"], r["lot_id"]): r
            for r in query_all(db, "SELECT * FROM verification_tasks")
        }
        self.assertEqual(tasks_by_key[("ocds-lots-flow", "R1", "*")]["status"], "resolved")
        self.assertIsNotNone(tasks_by_key[("ocds-lots-flow", "R1", "*")]["resolved_decision_id"])
        self.assertEqual(tasks_by_key[("ocds-lots-flow", "R2", "*")]["status"], "open")
        self.assertEqual(tasks_by_key[("ocds-other-star", "R1", "*")]["status"], "open")

        # 通过实际 CLI tasks 命令确认 R1 无悬挂开放任务，且 R2 仍在开放队列
        open_cli = self.run_ok(
            "tasks", "--config", SCREEN_CONFIG, "--db", str(db),
            "--status", "open", "--ocid", "ocds-lots-flow",
        )
        self.assertIn("轮次 R2　标段 整包", open_cli)
        self.assertNotIn("轮次 R1", open_cli)

        # 通过实际 CLI decisions 命令确认 R1 初次 * 决定仍可查且为 [历史]，L1/L2 为 [当前]
        dec_cli = self.run_ok(
            "decisions", "--config", SCREEN_CONFIG, "--db", str(db), "--ocid", "ocds-lots-flow"
        )
        self.assertIn("[历史] 决定 #", dec_cli)
        self.assertIn("轮次 R1　标段 整包", dec_cli)
        self.assertIn("hl-r1-1", dec_cli)
        self.assertIn("轮次 R1　标段 L1", dec_cli)
        self.assertIn("轮次 R1　标段 L2", dec_cli)

        # 精确核对 current_live_decision_ids：R1 的 * 不再是当前，R1/L1、R1/L2 与 R2/* 均为当前
        decs_t2 = rows_as_dicts(
            db, "SELECT * FROM rule_decisions WHERE ocid = 'ocds-lots-flow' ORDER BY decision_id"
        )
        tasks_t2 = rows_as_dicts(db, "SELECT * FROM verification_tasks ORDER BY task_id")
        r1_decs = [d for d in decs_t2 if d["round_id"] == "R1"]
        self.assertEqual(
            [(d["lot_id"], d["outcome"]) for d in r1_decs],
            [("*", "verify"), ("L1", "pass"), ("L2", "reject")],
        )

        # 历史回放 T1（12:00:00Z，早于 hl-r1-2 入池 15:00:00Z），分别测不带与带 --replay：
        # 必须仍看到 R1 为占位 * 待核实，且绝不新增决定、绝不重开 R1 已关闭的 * 任务！
        for extra in ((), ("--replay",)):
            with self.subTest(replay_extra=extra):
                hist_out = self.run_ok(
                    "screen", "--config", SCREEN_CONFIG, "--db", str(db),
                    "--ocid", "ocds-lots-flow", "--at", FIXED_AT, *extra,
                )
                self.assertIn("轮次 R1　标段 整包", hist_out)
                self.assertIn("待核实（ambiguous_scope）", hist_out)
                self.assertNotIn("hl-r1-2", hist_out)
                self.assertIn("新增决定 0 条", hist_out)
                self.assertEqual(
                    rows_as_dicts(
                        db,
                        "SELECT * FROM rule_decisions WHERE ocid = 'ocds-lots-flow' ORDER BY decision_id",
                    ),
                    decs_t2,
                )
                self.assertEqual(
                    rows_as_dicts(db, "SELECT * FROM verification_tasks ORDER BY task_id"),
                    tasks_t2,
                )

    def test_deleted_and_conflicting_amendments(self):
        """删除截止时间的更正不得沿用旧值；同时间冲突更正进待核实，后续明确更正可解开。"""

        db = self.tmp / "del-conflict.sqlite"
        pkg = self.write_pkg(
            "del-conflict",
            [
                {
                    "ocid": "ocds-del-null",
                    "id": "d1",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2027-01-13T12:00:00Z"}},
                },
                {
                    "ocid": "ocds-del-null",
                    "id": "d2",
                    "date": "2026-12-01T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": None}},
                },
                {
                    "ocid": "ocds-del-null",
                    "id": "d3",
                    "date": "2026-12-02T10:00:00Z",
                    "tender": {"id": "R1", "title": "Title updated only"},
                },
                {
                    "ocid": "ocds-del-lot",
                    "id": "dl1",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {
                        "id": "R1",
                        "lots": [
                            {"id": "L1", "tenderPeriod": {"endDate": "2027-01-13T12:00:00Z"}},
                            {"id": "L2", "tenderPeriod": {"endDate": "2027-01-13T12:00:00Z"}},
                        ],
                    },
                },
                {
                    "ocid": "ocds-del-lot",
                    "id": "dl2",
                    "date": "2026-12-01T10:00:00Z",
                    "tender": {
                        "id": "R1",
                        "lots": [{"id": "L1", "tenderPeriod": None}],
                    },
                },
                {
                    "ocid": "ocds-conflict-same-ts",
                    "id": "c1",
                    "date": "2026-12-01T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2027-01-10T12:00:00Z"}},
                },
                {
                    "ocid": "ocds-conflict-same-ts",
                    "id": "c2",
                    "date": "2026-12-01T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2027-01-20T12:00:00Z"}},
                },
                {
                    "ocid": "ocds-agree-same-ts",
                    "id": "ag1",
                    "date": "2026-12-01T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2027-01-10T12:00:00Z"}},
                },
                {
                    "ocid": "ocds-agree-same-ts",
                    "id": "ag2",
                    "date": "2026-12-01T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2027-01-10T13:00:00+01:00"}},
                },
                {
                    "ocid": "ocds-dup-lot",
                    "id": "dup1",
                    "date": "2026-12-01T10:00:00Z",
                    "tender": {
                        "id": "R1",
                        "lots": [
                            {"id": "L1", "tenderPeriod": {"endDate": "2027-01-10T12:00:00Z"}},
                            {"id": "L1", "tenderPeriod": {"endDate": "2027-01-15T12:00:00Z"}},
                        ],
                    },
                },
            ],
        )
        self.run_ok("run", "--config", SCREEN_CONFIG, "--db", str(db), "--input", pkg, "--observed-at", "2026-12-02T12:00:00Z")
        self.run_ok("screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", FIXED_AT)

        rows = {
            (r["ocid"], r["lot_id"]): r
            for r in query_all(db, "SELECT * FROM rule_decisions")
        }
        del_row = rows[("ocds-del-null", "*")]
        self.assertEqual((del_row["outcome"], del_row["reason_code"]), ("verify", "deadline_deleted"))
        del_refs = json.loads(del_row["evidence_refs"])
        self.assertEqual([ref["release_id"] for ref in del_refs], ["d2", "d1"])
        self.assertEqual(del_refs[1]["role"], "deleted_prior")

        self.assertEqual(rows[("ocds-del-lot", "L1")]["reason_code"], "deadline_deleted")
        self.assertEqual(rows[("ocds-del-lot", "L2")]["outcome"], "pass")

        conf_row = rows[("ocds-conflict-same-ts", "*")]
        self.assertEqual((conf_row["outcome"], conf_row["reason_code"]), ("verify", "conflicting_evidence"))
        self.assertEqual(
            sorted(ref["release_id"] for ref in json.loads(conf_row["evidence_refs"])),
            ["c1", "c2"],
        )

        self.assertEqual(rows[("ocds-agree-same-ts", "*")]["outcome"], "pass")
        self.assertEqual(rows[("ocds-dup-lot", "L1")]["reason_code"], "conflicting_evidence")

        resolve_pkg = self.write_pkg(
            "resolve-conflict",
            [
                {
                    "ocid": "ocds-conflict-same-ts",
                    "id": "c3",
                    "date": "2026-12-03T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2027-01-25T12:00:00Z"}},
                }
            ],
        )
        self.run_ok("run", "--config", SCREEN_CONFIG, "--db", str(db), "--input", resolve_pkg, "--observed-at", "2026-12-03T12:00:00Z")
        self.run_ok(
            "screen", "--config", SCREEN_CONFIG, "--db", str(db),
            "--at", FIXED_AT, "--ocid", "ocds-conflict-same-ts",
        )
        task = query_all(
            db, "SELECT * FROM verification_tasks WHERE ocid = 'ocds-conflict-same-ts'"
        )[0]
        self.assertEqual(task["status"], "resolved")
        decs = query_all(
            db,
            "SELECT * FROM rule_decisions WHERE ocid = 'ocds-conflict-same-ts' ORDER BY decision_id",
        )
        self.assertEqual([d["outcome"] for d in decs], ["verify", "pass"])

    def test_historical_replay_blocks_future_evidence_and_protects_current_tasks(self):
        """历史回放既不被未来发布/未来入池证据污染，也不污染现行决定与核实任务；过早时点跳过。"""

        db = self.tmp / "replay-isolation.sqlite"
        pkg_a1 = self.write_pkg(
            "hist-a1",
            [
                {
                    "ocid": "ocds-hist-resolved",
                    "id": "ha1",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2026-12-11"}},
                }
            ],
        )
        pkg_a2 = self.write_pkg(
            "hist-a2",
            [
                {
                    "ocid": "ocds-hist-resolved",
                    "id": "ha2",
                    "date": "2026-12-11T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2026-12-11T17:00:00Z"}},
                }
            ],
        )
        pkg_b = self.write_pkg(
            "hist-b",
            [
                {
                    "ocid": "ocds-hist-open",
                    "id": "hb1",
                    "date": "2026-11-27T10:00:00Z",
                    "tender": {"id": "R1", "tenderPeriod": {"endDate": "2026-12-11"}},
                }
            ],
        )
        self.run_ok("run", "--config", SCREEN_CONFIG, "--db", str(db), "--input", pkg_a1, "--observed-at", SNAPSHOT_OBSERVED_AT)
        self.run_ok("run", "--config", SCREEN_CONFIG, "--db", str(db), "--input", pkg_b, "--observed-at", SNAPSHOT_OBSERVED_AT)
        self.run_ok("screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", FIXED_AT)
        self.assertEqual(len(query_all(db, "SELECT * FROM verification_tasks WHERE status = 'open'")), 2)

        self.run_ok("run", "--config", SCREEN_CONFIG, "--db", str(db), "--input", pkg_a2, "--observed-at", "2026-12-11T10:05:00Z")
        self.run_ok("screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", FIXED_AT)

        decs_before = rows_as_dicts(db, "SELECT * FROM rule_decisions ORDER BY decision_id")
        tasks_before = rows_as_dicts(db, "SELECT * FROM verification_tasks ORDER BY task_id")

        # 1) 回放 A 到 12-11T09:00Z（补证 ha2 尚未发布也尚未入池）
        out_a_hist = self.run_ok(
            "screen", "--config", SCREEN_CONFIG, "--db", str(db),
            "--ocid", "ocds-hist-resolved", "--at", "2026-12-11T09:00:00Z",
        )
        self.assertIn("结果            待核实（insufficient_precision_date_only）", out_a_hist)
        self.assertIn("ha1", out_a_hist)
        self.assertNotIn("ha2", out_a_hist)
        self.assertIn("历史回放（不改当前任务）", out_a_hist)

        # 2) 回放 B 到 11-30T12:00Z（彼时为 pass，不得关闭 T2 的 open 任务）
        out_b_hist = self.run_ok(
            "screen", "--config", SCREEN_CONFIG, "--db", str(db),
            "--ocid", "ocds-hist-open", "--at", "2026-11-30T12:00:00Z",
        )
        self.assertIn("结果            通过（before_deadline_date_only）", out_b_hist)
        self.assertIn("历史回放（不改当前任务）", out_b_hist)

        # 现行决定与核实任务均零改动
        self.assertEqual(rows_as_dicts(db, "SELECT * FROM rule_decisions ORDER BY decision_id"), decs_before)
        self.assertEqual(rows_as_dicts(db, "SELECT * FROM verification_tasks ORDER BY task_id"), tasks_before)

        # 3) 评估时点早于入池观察时间（即便晚于 release_date 11-27，但在 observed_at 11-30T03:00Z 之前）→ 跳过
        out_unobserved = self.run_ok(
            "screen", "--config", SCREEN_CONFIG, "--db", str(db),
            "--ocid", "ocds-hist-resolved", "--at", "2026-11-29T12:00:00Z", "--replay",
        )
        self.assertIn("跳过 1 条流程：截至评估时点尚无已知入池证据", out_unobserved)

    def test_backward_compatibility_and_validation(self):
        """M1 旧入口与配置完全兼容；只读命令和 --replay 不写库；--observed-at 仅限回放配置；非法配置/参数退出码 2。"""

        db = self.tmp / "compat.sqlite"
        self.run_ok("run", "--config", REAL_CONFIG, "--db", str(db), "--observed-at", SNAPSHOT_OBSERVED_AT)
        ver_before = schema_version(db)

        self.run_ok("list", "--config", REAL_CONFIG, "--db", str(db))
        self.run_ok("tasks", "--config", REAL_CONFIG, "--db", str(db))
        self.run_ok("decisions", "--config", REAL_CONFIG, "--db", str(db))
        self.run_ok(
            "screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", FIXED_AT, "--replay"
        )
        self.assertEqual(schema_version(db), ver_before)

        # 在线配置拒绝 --observed-at（exit 2，不改库）
        code, out, err = cli_output(
            "run", "--config", ONLINE_CONFIG, "--db", str(db), "--observed-at", SNAPSHOT_OBSERVED_AT
        )
        self.assertEqual((code, out), (2, ""))
        self.assertIn("--observed-at", err)
        self.assertEqual(schema_version(db), ver_before)

        # 无时区 --observed-at 报配置错（exit 2，不建库）
        bad_obs_db = self.tmp / "bad-obs.sqlite"
        code, out, err = cli_output(
            "run", "--config", REAL_CONFIG, "--db", str(bad_obs_db), "--observed-at", "2026-11-30T03:00:00"
        )
        self.assertEqual((code, out), (2, ""))
        self.assertIn("时区", err)
        self.assertFalse(bad_obs_db.exists())

        # 旧配置缺少 screening 段时，screen 报配置错（exit 2）且不写库
        code, out, err = cli_output("screen", "--config", REAL_CONFIG, "--db", str(db), "--at", FIXED_AT)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("缺少 screening", err)
        self.assertEqual(schema_version(db), ver_before)

        # 不带时区的 --at 报配置错（exit 2）
        code, out, err = cli_output(
            "screen", "--config", SCREEN_CONFIG, "--db", str(db), "--at", "2026-12-11T12:00:00"
        )
        self.assertEqual((code, out), (2, ""))
        self.assertIn("时区", err)

        base_cfg = json.loads(Path(SCREEN_CONFIG).read_text(encoding="utf-8"))
        bad_configs = {
            "unknown_rule": {
                **base_cfg,
                "screening": {"rules": [{"id": "bogus_rule", "version": "1.0.0"}]},
            },
            "duplicate_rule": {
                **base_cfg,
                "screening": {
                    "rules": [
                        {"id": "tender_deadline", "version": "1.0.0"},
                        {"id": "tender_deadline", "version": "2.0.0"},
                    ]
                },
            },
            "all_disabled": {
                **base_cfg,
                "screening": {
                    "rules": [{"id": "tender_deadline", "version": "1.0.0", "enabled": False}]
                },
            },
            "bad_enabled_type": {
                **base_cfg,
                "screening": {
                    "rules": [{"id": "tender_deadline", "version": "1.0.0", "enabled": "yes"}]
                },
            },
        }
        for name, content in bad_configs.items():
            with self.subTest(name):
                cfg_path = self.tmp / f"{name}.json"
                cfg_path.write_text(json.dumps(content), encoding="utf-8")
                code, out, err = cli_output("screen", "--config", str(cfg_path), "--db", str(db))
                self.assertEqual((code, out), (2, ""))
                self.assertIn("错误：", err)

        code, out, err = cli_output(
            "screen", "--config", SCREEN_CONFIG, "--db", str(db), "--ocid", "ocds-missing"
        )
        self.assertEqual((code, out), (1, ""))
        self.assertIn("未找到流程", err)

        missing_db = self.tmp / "nonexistent.sqlite"
        for cmd in ("screen", "tasks", "decisions"):
            code, out, err = cli_output(cmd, "--config", SCREEN_CONFIG, "--db", str(missing_db))
            self.assertEqual((code, out), (2, ""))
            self.assertFalse(missing_db.exists())


if __name__ == "__main__":
    unittest.main()
