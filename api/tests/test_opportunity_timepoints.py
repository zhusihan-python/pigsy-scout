"""商机中心逐条进度的历史时点可见性（G2 D11）：固定时点回归。

同一读取时点下，商机中心的逐条进度、状态与批次复盘是同一口径：事件的发生时刻与记录时刻都不晚于读取时点
（含边界）才纳入；晚录的事件要到之后的时点才出现。实时读数（任务状态、时间线、版本）不按读取时点过滤，
用例同时钉住它们不随读取时点变化。

全部在临时隔离目录上运行：录制回放样本加合成事件，零外联、不动试用库与现有服务。运行的真实创建与完成时刻
在隔离库里钉到固定值，事件的发生与记录时刻都显式给出，所以每个读取时点都是绝对时刻，不依赖等待时钟。
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from api.opportunities import _primary
from api.tests import replay_seed as seed
from api.tests.test_admin import AdminServer, make_admin_config
from pigsy_scout import webfollow
from pigsy_scout.workbench import WorkbenchError

POOLED = "2026-11-27T16:00:00Z"  # 首次入池；观察期 336 小时，止于 2026-12-11T16:00:00Z
OPENED = "2026-12-02T00:00:00Z"
NOTHING = "2026-12-02T12:00:00Z"  # 任务已建，三条线索的事件都还不可见
EARLY = "2026-12-05T12:00:00Z"  # 甲的确认、乙的推进已发生但还没录入；丙的确认还没发生
QUOTED = "2026-12-07T00:00:00Z"  # 乙的报价时限（12-06）已过，推进仍未录入
JUST_BEFORE = "2026-12-07T23:59:59Z"
AT_RECORD = "2026-12-08T00:00:00Z"  # 甲的确认恰好在此刻录入（含边界）
AT_OCCUR = "2026-12-09T00:00:00Z"  # 丙的确认恰好在此刻发生（含边界）
AT_ADVANCE = "2026-12-10T00:00:00Z"  # 乙的推进恰好在此刻录入（含边界）
LATE = "2026-12-12T00:00:00Z"  # 观察期已满
POINTS = (NOTHING, LATE, EARLY, AT_ADVANCE, QUOTED, JUST_BEFORE, AT_RECORD, AT_OCCUR, NOTHING)  # 前移后移交错

# 每条线索在每个时点的 (状态, 观察期已满, 已联系, 已确认, 报价状态, 报价分档)
UNSEEN = ("passed", False, False, False, "not_confirmed", None)
CONFIRMED = ("verified", False, True, True, "bucketed", "no_quote")
EXPECTED = {
    # 甲：确认 12-03 发生、12-08 才录入（晚录的确认）
    "a": {NOTHING: UNSEEN, EARLY: UNSEEN, QUOTED: UNSEEN, JUST_BEFORE: UNSEEN,
          AT_RECORD: CONFIRMED, AT_OCCUR: CONFIRMED, AT_ADVANCE: CONFIRMED,
          LATE: ("verified", True, True, True, "bucketed", "no_quote")},
    # 乙：确认、报价按时录入；推进 12-05 发生（时限内）、12-10 才录入（晚录的推进）
    "b": {NOTHING: UNSEEN, EARLY: ("verified", False, True, True, "immature", None),
          QUOTED: ("verified", False, True, True, "bucketed", "only_quote"),
          JUST_BEFORE: ("verified", False, True, True, "bucketed", "only_quote"),
          AT_RECORD: ("verified", False, True, True, "bucketed", "only_quote"),
          AT_OCCUR: ("verified", False, True, True, "bucketed", "only_quote"),
          AT_ADVANCE: ("verified", False, True, True, "bucketed", "success"),
          LATE: ("verified", True, True, True, "bucketed", "success")},
    # 丙：确认 12-03 录入、12-09 才发生（读取时点尚未发生的事件）
    "c": {NOTHING: UNSEEN, EARLY: UNSEEN, QUOTED: UNSEEN, JUST_BEFORE: UNSEEN, AT_RECORD: UNSEEN,
          AT_OCCUR: ("verified", False, True, True, "immature", None),
          AT_ADVANCE: ("verified", False, True, True, "immature", None),
          LATE: ("verified", True, True, True, "bucketed", "no_quote")},
}


class ProgressVisibilityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-d11-timepoints-")
        cls.addClassCleanup(cls._tmp.cleanup)
        tmp = Path(cls._tmp.name).resolve()
        cls.srv = AdminServer(tmp, make_admin_config(tmp))
        cls.addClassCleanup(cls.srv.stop)
        cls.srv.token = cls.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        cls.center, cls.fs = cls.srv.app.state.admin.opportunities, cls.srv.app.state.admin.opportunities.fs
        wb = cls.fs.workbench
        run = seed.run_scout(wb, name="D11 录制回放", path_type="procurement", source_id="find-tender-replay",
                             observed_at=POOLED, evaluated_at="2026-12-01T00:00:00Z")
        cls.run_id = run["run_id"]
        seed.save_w3_baselines(cls.center, [cls.run_id], coarse_pass=len(run["items"]))
        # 运行的真实创建、完成时刻是现在；早于它的读取时点什么都读不到。钉到固定值，下面的时点才都是历史时点
        with sqlite3.connect(str(wb.db_path)) as conn:
            conn.execute("UPDATE runs SET created_at = '2026-12-01T00:00:05Z', started_at = '2026-12-01T00:00:05Z',"
                         " finished_at = '2026-12-01T00:00:10Z' WHERE run_id = ?", (cls.run_id,))
        cls.keys: dict = {}
        cls.lead_keys: dict = {}
        tasks = []
        for row in cls.center._snapshot(NOTHING).rows:
            try:
                tasks.append(seed.open_task(cls.fs, cls.run_id, row["primary_item_key"], opened_at=OPENED,
                                            due_in_days=30))
            except (webfollow.FollowError, WorkbenchError):
                continue  # 受硬规则限制开不了任务的条目换下一个
            cls.keys["abc"[len(tasks) - 1]] = row["primary_item_key"]
            cls.lead_keys["abc"[len(tasks) - 1]] = row["lead_key"]
            if len(tasks) == 3:
                break
        assert len(tasks) == 3, "录制回放里开不出 3 个验证任务"
        a, b, c = tasks
        cls._record(a, "a-confirm", "buyer_confirmation", "2026-12-03T00:00:00Z", "2026-12-08T00:00:00Z",
                    organization=a["payer_keys_list"][0], spec="合成规格", quantity=10)
        cls._record(b, "b-confirm", "buyer_confirmation", "2026-12-03T00:00:00Z", "2026-12-03T00:00:00Z",
                    organization=b["payer_keys_list"][0], spec="合成规格", quantity=10)
        cls._record(b, "b-quote", "quote", "2026-12-04T00:00:00Z", "2026-12-04T00:00:00Z", role="supplier",
                    supplier="合成供应商", spec="合成规格", quantity=10, unit_price=9.5, currency="USD",
                    delivery_terms="FOB")
        cls._record(b, "b-advance", "advance", "2026-12-05T00:00:00Z", "2026-12-10T00:00:00Z",
                    organization=b["payer_keys_list"][0], quote_event_id="b-quote", action="sample")
        cls._record(c, "c-confirm", "buyer_confirmation", "2026-12-09T00:00:00Z", "2026-12-03T00:00:00Z",
                    organization=c["payer_keys_list"][0], spec="合成规格", quantity=10)

    @classmethod
    def _record(cls, task: dict, event_id: str, kind: str, at: str, recorded_at: str, **fields) -> None:
        cls.fs.record_validation_event(task["task_id"], {
            "event_id": event_id, "data_class": task["data_class"], "type": kind, "at": at, "by": "合成买家",
            "role": fields.pop("role", "buyer"), "evidence_ref": f"ref-{event_id}", **fields}, recorded_at=recorded_at)

    def _item(self, as_of: str, name: str) -> dict:
        return next(item for item in self.center.list(as_of=as_of)["items"] if item["item_key"] == self.keys[name])

    @staticmethod
    def _reading(item: dict) -> tuple:
        progress = item["progress"]
        return (item["status"], progress["matured"], progress["contacted"], progress["confirmed"],
                progress["quote_status"], progress["quote_bucket"])

    def _review(self, as_of: str) -> dict:
        """历史批次复盘：产品按同一截止时点复算两条指标，逐条给出成熟、联系、确认与报价分档。"""

        report = self.fs.batch_review_workbench(
            data_class="simulated", observation_hours=336, quote_hours=72, cutoff=as_of,
            pooled_from="2026-01-01T00:00:00Z", pooled_to="2031-01-01T00:00:00Z", run_ids=[self.run_id])["report"]
        return {row["lead_key"]: row for row in report["leads"]}

    def test_expected_visibility_at_each_fixed_point(self):
        # POINTS 首尾都是 NOTHING，中间的次序也打乱：读数只取决于所给的时点本身，前移后移结果不变
        for as_of in POINTS:
            for name in "abc":
                with self.subTest(as_of=as_of, lead=name):
                    self.assertEqual(self._reading(self._item(as_of, name)), EXPECTED[name][as_of])

    def test_progress_matches_batch_review_at_every_fixed_point(self):
        for as_of in POINTS:
            review = self._review(as_of)
            for name in "abc":
                with self.subTest(as_of=as_of, lead=name):
                    row = review[self.lead_keys[name]]
                    self.assertEqual(self._reading(self._item(as_of, name))[1:],
                                     (row["matured"], row["contacted"], row["confirmed"],
                                      row["quote"]["status"], row["quote"].get("bucket")))

    def test_status_agrees_with_progress_confirmation(self):
        for as_of in POINTS:
            for name in "abc":
                with self.subTest(as_of=as_of, lead=name):
                    item = self._item(as_of, name)
                    self.assertEqual(item["status"] == "verified", item["progress"]["confirmed"])

    def test_same_instant_in_another_timezone_reads_the_same(self):
        for name in "abc":
            with self.subTest(lead=name):
                offset = self._item("2026-12-08T08:00:00+08:00", name)  # = 2026-12-08T00:00:00Z
                self.assertEqual((offset["status"], offset["progress"]),
                                 (self._item(AT_RECORD, name)["status"], self._item(AT_RECORD, name)["progress"]))
                detail = self.center.detail(offset["id"], as_of="2026-12-08T08:00:00+08:00")
                self.assertEqual((detail["status"], detail["progress"]), (offset["status"], offset["progress"]))

    def test_realtime_readings_do_not_depend_on_the_cutoff(self):
        """任务状态、时间线与版本是实时读数：不按读取时点过滤。两个时点下进度不同，它们相同。"""

        name = "b"  # 推进在 NOTHING 尚不可见，在 LATE 已可见
        early = self.center.detail(self._item(NOTHING, name)["id"], as_of=NOTHING)
        late = self.center.detail(self._item(LATE, name)["id"], as_of=LATE)
        self.assertEqual((early["progress"]["quote_status"], late["progress"]["quote_bucket"]),
                         ("not_confirmed", "success"))
        for key in ("version", "timeline", "tasks", "validation"):
            self.assertEqual(early[key], late[key], key)

    def test_missing_recorded_time_falls_back_to_occurrence_time(self):
        """缺值约定沿用领域层：事件不带记录时刻时按发生时刻算（webfollow._derive_task_at），不另立规则。"""

        snap = self.center._snapshot(EARLY)
        row = next(r for r in snap.rows if r["primary_item_key"] == self.keys["a"])
        task = snap.tasks[row["task_ids"][0]]
        # 甲的确认在 EARLY 已发生（12-03）、未录入（12-08）：带记录时刻时不可见
        self.assertFalse(self.center._progress(snap, row, _primary(row), [task], 1)[0]["confirmed"])
        stripped = [{key: value for key, value in event.items() if key != "_recorded_at"}
                    for event in snap.events[task["task_id"]]]
        snap.events[task["task_id"]] = stripped
        self.assertTrue(self.center._progress(snap, row, _primary(row), [task], 1)[0]["confirmed"])
        self.assertEqual(len(webfollow._derive_task_at(task, stripped, EARLY)[1]), 1)

    def test_analytics_live_count_agrees_with_status_now(self):
        """分析页的「实时已确认」在当前时点与商机中心的状态同一口径（三条线索的确认此刻都已可见）。"""

        live = self.srv.app.state.admin.analytics.query()["scouts"]["summary"]["validation"]["buyer_confirmed_live"]
        verified = sum(item["status"] == "verified"
                       for item in self.center.list(as_of=webfollow.utc_now())["items"])
        self.assertEqual((live, verified), (3, 3))


if __name__ == "__main__":
    unittest.main()
