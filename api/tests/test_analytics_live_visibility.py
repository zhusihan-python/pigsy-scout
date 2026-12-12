"""分析页「实时已确认」按读取时点过滤未来的确认（G2 · A6）：固定时钟回归。

GET /api/v1/admin/analytics 的 buyer_confirmed_live 是去重商机数：截至读取时点已有买家确认事件的商机数。
它和商机中心的状态、逐条进度走同一条领域层可见性规则（webfollow._derive_task_at）：确认的发生时刻与
记录时刻都不晚于读取时点（含边界）才计入；晚录的确认要到录入之后才出现，尚未发生的确认不计。
它仍是实时读数：不看观察期是否成熟，观察期满后才发生的确认照样计入，不替代冻结批次的买家需求确认率。
九态分区 validation_state 走同一条规则：读取时点尚不可见的确认不会让商机提前进入「待报价」等已确认各态，
这些商机保持未确认。选任务的规则与商机中心相同：优先第一条此刻仍 open 的任务，否则最后一条，没有任务是 no_task。
所有事件都已可见时，分区与商机中心逐条相同。

全部在临时隔离目录上运行：合成回放包加合成事件，零外联、不动试用库与现有服务。读取时钟打桩固定
（admin.read_time），运行、任务与事件的发生、录入时刻都显式给出，每个读取时点都是绝对时刻，不依赖等待时钟。
"""

from __future__ import annotations

import collections
import json
import sqlite3
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from api import admin as admin_mod
from api.tests import replay_seed as seed
from api.tests.test_admin import AdminServer, make_admin_config
from pigsy_scout import find_tender

ANALYTICS_PATH = "/api/v1/admin/analytics"
LIST_PATH = "/api/v1/admin/opportunities"
ROUND, LOT = "round-live", "LOT-1"
NOTE = "模拟数据：分析页未来确认回归用合成公告，不对应任何真实买家。"

POOLED = "2026-11-27T16:00:00Z"  # 首次入池；观察期 336 小时，止于 2026-12-11T16:00:00Z
OPENED = "2026-12-02T00:00:00Z"  # 任务开设时刻
OCCURRED = "2026-12-03T00:00:00Z"  # 当场录入的确认的发生时刻
NOTHING = "2026-12-02T12:00:00Z"  # 任务已建，所有确认都还不可见
EARLY = "2026-12-05T12:00:00Z"  # 当场录入的确认已可见；晚录的还没录入，其余的还没发生
BEFORE_RECORD = "2026-12-07T23:59:59Z"
AT_RECORD = "2026-12-08T00:00:00Z"  # 晚录的确认恰好在此刻录入；己的确认恰好在此刻发生并录入（含边界）
BEFORE_OCCUR = "2026-12-08T23:59:59Z"
AT_OCCUR = "2026-12-09T00:00:00Z"  # 丙与戊的确认恰好在此刻发生（含边界）
LATE = "2026-12-12T00:00:00Z"  # 观察期已满
AFTER = "2026-12-14T00:00:00Z"  # 辛的确认在观察期满之后才发生
POINTS = (NOTHING, AT_OCCUR, EARLY, AFTER, AT_RECORD, NOTHING, BEFORE_RECORD, LATE, BEFORE_OCCUR)  # 前移后移交错

# OCIDS：公告编号 → 名字。丁、戊同轮同标段，各开一个任务后归并成一条挂两个任务的商机
OCIDS = {"a": "live-a", "b": "live-b", "c": "live-c", "d": "live-d", "e": "live-e", "f": "live-f",
         "g": "live-g", "h": "live-h"}

# 每条商机的买家确认从哪个读取时点起可见（None：没有任何确认）
VISIBLE_FROM = {
    # 甲：确认 12-03 发生、当场录入（正常确认）
    "a": EARLY,
    # 乙：确认 12-03 发生、12-08 才录入（晚录的确认：录入之前不计）
    "b": AT_RECORD,
    # 丙：确认 12-09 才发生、12-03 已录入（读取时点尚未发生的事件不计）
    "c": AT_OCCUR,
    # 丁、戊归并成的商机：丁的确认正常，戊的确认 12-09 才发生。同一商机只计一次
    "de": EARLY,
    # 己：用北京时间写法录入，恰在 12-08T00:00:00Z 发生并录入（含边界）
    "f": AT_RECORD,
    # 庚：开了任务，没有任何确认
    "g": None,
    # 辛：确认在观察期满（12-11T16:00Z）之后才发生。实时读数照样计入，不看成熟与否
    "h": AFTER,
}
VISIBLE_TOTALS = {point: sum(start is not None and start <= point for start in VISIBLE_FROM.values())
                  for point in POINTS}


def release(ocid: str) -> dict:
    """一条合成的采购公告记录（OCDS 结构），结构同 D1 归并回归的样本。"""

    return {
        "ocid": ocid, "id": f"rel-{ocid}", "date": "2026-11-20T09:00:00Z", "tag": ["tender"],
        "buyer": {"id": "B-LIVE", "name": "合成买方"},
        "tender": {
            "id": ROUND, "title": f"【合成】需求 {ocid}", "status": "active",
            "mainProcurementCategory": "goods",
            "classification": {"scheme": "CPV", "id": "30000000", "description": "合成分类"},
            "tenderPeriod": {"endDate": "2027-06-30T12:00:00Z"},
            "value": {"amount": 50000, "currency": "GBP"},
            "lots": [{"id": LOT, "title": f"标段 {LOT}"}],
            "items": [{"id": "item-0", "relatedLot": LOT}],
        },
    }


class AnalyticsLiveConfirmationVisibilityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-live-visibility-")
        cls.addClassCleanup(cls._tmp.cleanup)
        tmp = Path(cls._tmp.name).resolve()
        cls.srv = AdminServer(tmp, make_admin_config(tmp))
        cls.addClassCleanup(cls.srv.stop)
        cls.center = cls.srv.app.state.admin.opportunities
        cls.fs = cls.center.fs
        wb = cls.fs.workbench
        wb.extra_roots = (*wb.extra_roots, tmp)

        source_id = "live-synthetic"
        path = tmp / "live" / f"{source_id}.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({
            "uri": f"pigsy-scout://live-simulated/{source_id}", "version": "1.1",
            "publishedDate": "2026-11-20T09:00:00Z", "publisher": {"name": "Pigsy Scout 合成样本（非真实来源）"},
            "releases": [release(ocid) for ocid in OCIDS.values()],
        }, ensure_ascii=False), encoding="utf-8")
        wb.create_source(
            source_id=source_id, name="分析页未来确认合成回放源", connector=find_tender.CONNECTOR,
            access_mode="replay_file", description=NOTE, data_scope="合成 OCDS 公告（模拟）",
            auth_subject="合成样本（无真实授权）", allowed_purposes=["procurement_scouting"], usage_policy="allowed",
            auth_note=NOTE, rate_limit_per_hour=120, endpoint_or_path=str(path))
        run = seed.run_scout(wb, name="分析页未来确认", path_type="procurement", source_id=source_id,
                             observed_at=POOLED, evaluated_at="2026-12-01T00:00:00Z")
        cls.run_id = run["run_id"]
        seed.save_w3_baselines(cls.center, [cls.run_id], coarse_pass=len(run["items"]))
        # 运行的真实创建、完成时刻是现在；早于它的读取时点什么都读不到。钉到固定值，下面的时点才都是历史时点
        with sqlite3.connect(str(wb.db_path)) as conn:
            conn.execute("UPDATE runs SET created_at = '2026-12-01T00:00:05Z', started_at = '2026-12-01T00:00:05Z',"
                         " finished_at = '2026-12-01T00:00:10Z' WHERE run_id = ?", (cls.run_id,))

        cls.tasks = {name: seed.open_task(cls.fs, cls.run_id, f"{ocid}|{ROUND}|{LOT}", opened_at=OPENED,
                                          due_in_days=30) for name, ocid in OCIDS.items()}
        cls.names = {task["task_id"]: name for name, task in cls.tasks.items()}
        # 丁、戊此时是两条商机，各有一个任务；归并后是一条挂两个任务的商机
        cls.fs.add_merge_group([f"{find_tender.CONNECTOR}:{OCIDS[name]}" for name in "de"], note="合成归并")

        cls._record("a", OCCURRED, OCCURRED)
        cls._record("b", OCCURRED, AT_RECORD)
        cls._record("c", AT_OCCUR, OCCURRED)
        cls._record("d", OCCURRED, OCCURRED)
        cls._record("e", AT_OCCUR, OCCURRED)
        cls._record("f", "2026-12-08T08:00:00+08:00", "2026-12-08T08:00:00+08:00")
        cls._record("h", "2026-12-13T00:00:00Z", "2026-12-13T00:00:00Z")

        cls.ids = {cls._members(row): cls.center.opportunity_id(row["data_class"], row["lead_key"])
                   for row in cls.center._snapshot(LATE).rows}
        assert sorted(cls.ids) == sorted(VISIBLE_FROM), f"夹具造出的商机与预期不符：{sorted(cls.ids)}"

    @classmethod
    def _record(cls, name: str, at: str, recorded_at: str) -> None:
        """给这条商机的任务记一条买家确认，发生与录入时刻都显式给出。"""

        task = cls.tasks[name]
        cls.fs.record_validation_event(task["task_id"], {
            "event_id": f"{name}-confirm", "data_class": task["data_class"], "type": "buyer_confirmation",
            "at": at, "by": "合成买家", "role": "buyer", "evidence_ref": f"ref-{name}",
            "organization": task["payer_keys_list"][0], "spec": "合成规格", "quantity": 10,
        }, recorded_at=recorded_at)

    @classmethod
    def _members(cls, row: dict) -> str:
        """这条商机挂着哪几条公告的任务（按名字排序连起来）；归并成的商机是 "de"。"""

        return "".join(sorted(cls.names.get(task_id, "?") for task_id in row["task_ids"]))

    def _analytics(self, as_of: str) -> dict:
        """读取时钟钉在 as_of，经正常入口读分析页。"""

        with mock.patch.object(admin_mod, "read_time", return_value=as_of):
            status, body = self.srv.req("GET", ANALYTICS_PATH)
        self.assertEqual(status, 200, body)
        return body["data"]

    @staticmethod
    def _live_counts(data: dict) -> list[int]:
        """汇总、各 Scout、各版本的「实时已确认」。"""

        scouts = data["scouts"]
        return [scouts["summary"]["validation"]["buyer_confirmed_live"],
                *(item["validation"]["buyer_confirmed_live"] for item in scouts["items"]),
                *(ver["validation"]["buyer_confirmed_live"] for item in scouts["items"] for ver in item["versions"])]

    def _assert_live(self, data: dict, expected: int) -> None:
        """汇总、各 Scout、各版本三层都是 expected；层数固定为 3，防止某一层为空时空过。"""

        counts = self._live_counts(data)
        self.assertEqual(len(counts), 3)
        self.assertEqual(counts, [expected] * 3)

    def _members_name(self, opportunity_id: str) -> str:
        return next(name for name, oid in self.ids.items() if oid == opportunity_id)

    def _center(self, as_of: str) -> dict[str, dict]:
        """同一读取时钟下，商机中心的列表项，按商机名字归位。"""

        with mock.patch.object(admin_mod, "read_time", return_value=as_of):
            status, body = self.srv.req("GET", f"{LIST_PATH}?{urllib.parse.urlencode({'page_size': 100})}")
        self.assertEqual(status, 200, body)
        return {self._members_name(item["id"]): item for item in body["data"]["items"]}

    def _verified(self, as_of: str) -> set[str]:
        """同一读取时钟下，商机中心状态为已验证（verified）的商机名字。"""

        return {name for name, item in self._center(as_of).items() if item["status"] == "verified"}

    def test_live_count_at_each_fixed_point(self):
        # POINTS 首尾都是 NOTHING，中间的次序也打乱：读数只取决于所给的时点本身，前移后移结果不变
        for as_of in POINTS:
            with self.subTest(as_of=as_of):
                data = self._analytics(as_of)
                self.assertEqual(data["time_range"]["as_of"], as_of, "读数应取自所给的时点")
                self._assert_live(data, VISIBLE_TOTALS[as_of])

    def test_agrees_with_opportunity_center_at_every_fixed_point(self):
        """与商机中心同一口径：每个时点的「实时已确认」恰等于状态为已验证的商机数，且是同一批商机。"""

        for as_of in POINTS:
            with self.subTest(as_of=as_of):
                verified = self._verified(as_of)
                self.assertEqual(verified, {name for name, start in VISIBLE_FROM.items()
                                            if start is not None and start <= as_of})
                self._assert_live(self._analytics(as_of), len(verified))

    def test_same_opportunity_with_normal_and_future_confirmations_counts_once(self):
        """丁、戊归并成的商机挂两个任务：丁的确认正常，戊的确认 12-09 才发生。"""

        # 戊的确认发生之前，这条商机只因丁的确认计入一次，不因库里有两条确认事件计成两次
        self.assertIn("de", self._verified(EARLY))
        self._assert_live(self._analytics(EARLY), 2)
        # 戊的确认发生后仍是同一条商机：不新增计数
        self.assertEqual(self._verified(AT_OCCUR), {"a", "b", "c", "de", "f"})
        self._assert_live(self._analytics(AT_OCCUR), 5)
        # 两条确认都晚于读取时点时，这条商机不计
        self.assertNotIn("de", self._verified(NOTHING))

    def test_read_time_in_another_timezone_reads_the_same(self):
        offset = "2026-12-08T08:00:00+08:00"  # = 2026-12-08T00:00:00Z
        self.assertEqual(self._live_counts(self._analytics(offset)), self._live_counts(self._analytics(AT_RECORD)))
        self.assertEqual(self._verified(offset), self._verified(AT_RECORD))

    def test_stays_a_live_count_not_a_maturity_rate(self):
        """实时读数，不是成熟率：观察期未满时的确认照样计入；观察期满后才发生的确认（辛）也计入。"""

        early = self._center(EARLY)
        self.assertFalse(early["a"]["progress"]["matured"], "甲的观察期此刻未满")
        self._assert_live(self._analytics(EARLY), 2)

        after = self._center(AFTER)
        self.assertTrue(after["h"]["progress"]["matured"], "辛的确认发生在观察期满之后")
        self.assertIn("h", {name for name, item in after.items() if item["status"] == "verified"})
        self._assert_live(self._analytics(AFTER), 6)

    def _awaiting(self, as_of: str) -> tuple[int, int]:
        """汇总里（待报价，未确认）的商机数。"""

        v = self._analytics(as_of)["scouts"]["summary"]["validation"]
        return v["confirmed_awaiting_quote"], v["unconfirmed"]

    def test_invisible_confirmation_does_not_enter_awaiting_quote(self):
        """同一页两处读数同一口径：读取时点尚不可见的确认不会让商机提前进入「待报价」，这些商机保持未确认。"""

        # 库里 6 条商机带确认事件。EARLY 只有甲和归并那条（丁的确认）的确认可见，其余 5 条保持未确认
        self.assertEqual(self._awaiting(EARLY), (2, 5))
        # 晚录的乙、恰好此刻可见的己：12-07T23:59:59Z 仍未确认，12-08T00:00:00Z 起进入待报价（含边界）
        self.assertEqual((self._awaiting(BEFORE_RECORD), self._awaiting(AT_RECORD)), ((2, 5), (4, 3)))
        # 尚未发生的丙、戊：12-08T23:59:59Z 仍未确认，12-09T00:00:00Z 起进入待报价（含边界）。
        # 辛要等到 12-14 才可见，庚没有确认，所以未确认是 2
        self.assertEqual((self._awaiting(BEFORE_OCCUR), self._awaiting(AT_OCCUR)), ((4, 3), (5, 2)))

    def test_partition_unchanged_when_no_confirmation_is_in_the_future(self):
        """所有事件都已可见时（AFTER），分区与商机中心现有的选法逐条相同，不因这次修复改变。"""

        v = self._analytics(AFTER)["scouts"]["summary"]["validation"]
        snap = self.center._snapshot(AFTER)
        center = collections.Counter(
            self.center._validation(snap, self.center._tasks_of(snap, row))["state"] for row in snap.rows)
        self.assertEqual({state: v[state] for state in center}, dict(center))
        # 庚没有确认，始终是未确认
        self.assertEqual((v["confirmed_awaiting_quote"], v["unconfirmed"]), (6, 1))


if __name__ == "__main__":
    unittest.main()
