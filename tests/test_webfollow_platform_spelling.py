"""G2 KEY · D8 平台名大小写（领域层）：同一博主同一候选、平台名仅大小写不同的发现是同一条商机。

期望值字面写死，不随实现重算。只测领域规则：纯函数、不带工作台的枚举内核，以及临时库里的验证任务；
输入全部是合成的，不起服务、不读任何真实库。

钉住的规则：
- 线索键（lead_key）里的平台名只统一大小写；范围键（scope_key）保留原写法——博主线批次复盘按它建线索、绑任务。
- 平台名不只是大小写不同、博主不同、候选不同，都仍是不同的商机。
- 统一写法之前的线索键只对这一项发现还原；旧键须与现行线索键只差平台名一段的大小写。
- 任务无论按哪种写法登记，都绑到同一条现行商机；冻结口径的 metrics._task_lead_keys 不变。
"""

from __future__ import annotations

import contextlib
from pathlib import Path
import tempfile
import unittest

from pigsy_scout import config as cfg_mod, metrics, opportunity_identity, validation, webfollow
from tests.test_validation_same_opportunity_task import legacy_task_row

RUN = {"connector": cfg_mod.OPERATOR_CONNECTOR, "data_class": "simulated"}
UNIFIED = '["creator", "sim-platform", "@g2_creator_01", "g2-demand-01"]'
ORIGINAL = '["creator", "Sim-Platform", "@g2_creator_01", "g2-demand-01"]'


def item(platform="Sim-Platform", buyer="@g2_creator_01", candidate="g2-demand-01") -> dict:
    """运营输入条目在运行记录里的样子：平台名在 round_id，博主显示名在 buyer，候选编号是 item_key。"""

    return {"item_key": candidate, "round_id": platform, "buyer": buyer}


class PlatformSpellingKeyTest(unittest.TestCase):
    def test_lead_key_unifies_only_the_platform_spelling(self):
        for platform in ("Sim-Platform", "SIM-PLATFORM", "sim-platform"):
            with self.subTest(platform=platform):
                self.assertEqual(webfollow.canonical_opportunity(RUN, item(platform))["lead_key"], UNIFIED)

    def test_scope_key_keeps_the_original_spelling(self):
        canon = webfollow.canonical_opportunity(RUN, item("Sim-Platform"))
        self.assertEqual(canon["scope_key"], ORIGINAL)
        self.assertEqual(canon["round_id"], "Sim-Platform", "展示用的平台名也是原写法")

    def test_any_other_difference_stays_apart(self):
        base = webfollow.canonical_opportunity(RUN, item())["lead_key"]
        for label, other in (
            ("平台名不同", item(platform="other-platform")),
            ("博主不同", item(buyer="@another_creator")),
            ("候选不同", item(candidate="g2-demand-02")),
            ("平台名不只是大小写不同", item(platform="sim platform")),
        ):
            with self.subTest(label=label):
                self.assertNotEqual(webfollow.canonical_opportunity(RUN, other)["lead_key"], base)

    def test_tender_keys_are_untouched(self):
        run = {"connector": "find_tender", "data_class": "simulated"}
        for item_key, lead_key in (
            ({"ocid": "ocds-a", "round_id": "r1", "lot_id": "LOT-1"}, '["ocds-a", "r1", "LOT-1"]'),
            ({"ocid": "ocds-a"}, '["ocds-a", "*"]'),
        ):
            with self.subTest(item=item_key):
                canon = webfollow.canonical_opportunity(run, item_key)
                self.assertEqual(canon["lead_key"], lead_key)
                self.assertEqual(webfollow.pre_merge_lead_key(run, item_key), lead_key)

    def test_earlier_key_is_this_discovery_in_its_original_spelling(self):
        current = webfollow.canonical_opportunity(RUN, item("Sim-Platform"))["lead_key"]
        earlier = webfollow.pre_merge_lead_key(RUN, item("Sim-Platform"))
        self.assertEqual(earlier, ORIGINAL)
        self.assertNotEqual(earlier, current)
        self.assertTrue(opportunity_identity.is_platform_spelling_of(earlier, current))
        # 原写法就是统一写法：没有更早的键
        self.assertEqual(webfollow.pre_merge_lead_key(RUN, item("sim-platform")), current)
        self.assertIsNone(webfollow.pre_merge_lead_key(None, item()))
        self.assertIsNone(webfollow.pre_merge_lead_key(RUN, None))

    def test_only_an_exact_earlier_spelling_counts(self):
        for earlier in (
            ORIGINAL,
            '["creator", "SIM-PLATFORM", "@g2_creator_01", "g2-demand-01"]',
        ):
            with self.subTest(earlier=earlier):
                self.assertTrue(opportunity_identity.is_platform_spelling_of(earlier, UNIFIED))
        for label, earlier in (
            ("没有变化", UNIFIED),
            ("博主不同", '["creator", "Sim-Platform", "@another_creator", "g2-demand-01"]'),
            ("候选不同", '["creator", "Sim-Platform", "@g2_creator_01", "g2-demand-02"]'),
            ("平台名不同", '["creator", "Other-Platform", "@g2_creator_01", "g2-demand-01"]'),
            ("不只是大小写", '["creator", "sim platform", "@g2_creator_01", "g2-demand-01"]'),
            ("段数不同", '["creator", "Sim-Platform", "@g2_creator_01"]'),
            ("采购键", '["tender", "find_tender", "ocds-a", "r1", "LOT-1"]'),
            ("不是 JSON", "not json"), ("空数组", "[]"), ("空值", None),
        ):
            with self.subTest(label=label):
                self.assertFalse(opportunity_identity.is_platform_spelling_of(earlier, UNIFIED))
        # 现行线索键自己不是统一写法：不认
        self.assertFalse(opportunity_identity.is_platform_spelling_of(
            UNIFIED, '["creator", "SIM-PLATFORM", "@g2_creator_01", "g2-demand-01"]'))

    def test_task_keys_add_the_unified_lead_key_after_the_scope_key(self):
        self.assertEqual(webfollow._lead_keys_for_task({"scope_key": ORIGINAL}, []), [ORIGINAL, UNIFIED])
        for key in (UNIFIED, '["creator", "youtube", "youtube:k", "dem-1"]'):
            with self.subTest(key=key):
                self.assertEqual(webfollow._lead_keys_for_task({"scope_key": key}, []), [key])
        tender = {"scope_key": validation.scope_key("tender", "find_tender", "ocds-a", "r1", "LOT-1")}
        self.assertEqual(webfollow._lead_keys_for_task(tender, []), metrics._task_lead_keys(tender, []))

    def test_frozen_batch_review_task_keys_are_untouched(self):
        """批次复盘按任务范围键的原写法绑定博主线索，那条冻结口径不多认统一写法的键。"""

        self.assertEqual(metrics._task_lead_keys({"scope_key": ORIGINAL}, []), [ORIGINAL])


class TaskBindingTest(unittest.TestCase):
    """枚举内核给任务找商机：修复前登记的任务（范围键与关联线索键都是原写法）与修复后登记的任务落到同一条。"""

    OPENED, DUE, AS_OF = "2026-11-05T00:00:00Z", "2026-11-19T00:00:00Z", "2026-11-10T00:00:00Z"
    OTHER = '["creator", "sim-platform", "@another_creator", "g2-demand-01"]'
    OTHER_ORIGINAL = '["creator", "Sim-Platform", "@another_creator", "g2-demand-01"]'
    SECOND = '["creator", "sim-platform", "@g2_creator_01", "g2-demand-02"]'

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(prefix="pigsy-key-spelling-")
        self.addCleanup(self._dir.cleanup)
        self.tmp = Path(self._dir.name)
        self.fs = webfollow.FollowStore(self.tmp / "wb.sqlite", project_dir=self.tmp)

    def task_args(self, scope_key: str, lead_key: str) -> dict:
        """建任务入口的入参；关联的线索键由调用方给定。"""

        meta = {"opportunity_key": "operator|g2-demand-01", "lead_key": lead_key, "data_class": "simulated",
                "item_key": "g2-demand-01", "title": "合成候选", "buyer_display": "@g2_creator_01"}
        return dict(entry={"candidate_id": "g2-demand-01"}, kind="demo", source=cfg_mod.OPERATOR_CONNECTOR,
                    data_class="simulated", scope_key=scope_key, payer_keys=["payer-1"], quote_deadline_hours=72,
                    model_id="creator@1", rule_id="creator_authorization", rule_version="1.0.0",
                    config_path="workbench:scout:version", config_version="v1", inputs_path="", inputs_sha256="0" * 64,
                    evaluated_at=self.OPENED, opened_at=self.OPENED, due_at=self.DUE, owner="合成运营",
                    question="合成问题", link_meta=meta)

    def open_task(self, scope_key: str, lead_key: str) -> tuple[int, bool]:
        """经产品的建任务入口登记一个任务及其关联线索键；返回 (任务编号, 是否新建)。"""

        with self.fs._conn() as conn:
            task, created = self.fs.open_validation_task_in_tx(conn, **self.task_args(scope_key, lead_key))
            return task["task_id"], created

    def open_task_as_before_the_fix(self, task_id: int, scope_key: str, lead_key: str) -> int:
        """修复前留下的另一份任务，返回任务编号：那时两种写法算两个范围，同一条商机各开各的。

        建任务入口与规则本体（validation.open_task）现在都会在同一商机上判重（G2 TASK），同一条商机开不出第二份；
        所以按历史数据的样子照抄那条任务直接写任务表并登记关联。范围键与关联线索键仍分别是那两种写法。
        """

        with self.fs._conn() as conn:
            task = legacy_task_row(conn, task_id, scope_key)
            self.fs._save_task_link(task, self.task_args(scope_key, lead_key)["link_meta"], conn=conn)
        return task

    @staticmethod
    def lead(lead_key: str) -> dict:
        return {"lead_key": lead_key, "opportunity_key": "operator|g2-demand-01", "title": "合成候选",
                "buyer": "@g2_creator_01", "first_pooled_at": "2026-11-01T00:00:00Z", "sources": {cfg_mod.OPERATOR_CONNECTOR},
                "scout_ids": {"scout-a"}, "scout_names": {"scout-a": "合成 Scout"}, "discoveries": [],
                "primary_run_id": "run-a", "primary_item_key": "g2-demand-01"}

    def test_tasks_registered_under_either_spelling_bind_to_the_one_opportunity(self):
        legacy, created = self.open_task(ORIGINAL, ORIGINAL)  # 修复前：两种键都是原写法
        self.assertTrue(created)
        lowered = self.open_task_as_before_the_fix(legacy, UNIFIED, UNIFIED)  # 一直就是统一写法；修复前是另一个范围
        other, created = self.open_task(self.OTHER_ORIGINAL, self.OTHER_ORIGINAL)  # 另一位博主，写法同样变过
        self.assertTrue(created)
        # 范围键不统一写法：同一范围再开任务是原来那一条，关联的线索键不被改写
        self.assertEqual(self.open_task(ORIGINAL, UNIFIED), (legacy, False))
        with self.fs._conn() as conn:
            tasks = [self.fs._enrich_task(task) for task in validation.list_tasks(conn, status="all")]
        self.assertEqual({task["task_id"]: task["link"]["lead_key"] for task in tasks},
                         {legacy: ORIGINAL, lowered: UNIFIED, other: self.OTHER_ORIGINAL})

        overview = self.fs._compute_overview_from_records(
            data_class="simulated", as_of=self.AS_OF, window_from="2026-01-01T00:00:00Z", scouts=[],
            active_scout_records=[], discoveries_by_lead={
                UNIFIED: self.lead(UNIFIED), self.SECOND: self.lead(self.SECOND), self.OTHER: self.lead(self.OTHER)},
            tasks=tasks, events_by_task={task["task_id"]: [] for task in tasks}, merge_groups=[])
        rows = {row["lead_key"]: row for row in overview["drilldown"]["discovered"]}
        self.assertEqual(set(rows), {self.OTHER, self.SECOND, UNIFIED}, "三条线索，不多出原写法的那条")
        self.assertEqual(sorted(rows[UNIFIED]["task_ids"]), sorted((legacy, lowered)),
                         "修复前登记的任务仍在这条商机上，统一写法那边的任务也在")
        self.assertEqual(rows[self.OTHER]["task_ids"], [other], "别的博主的任务不串过来")
        self.assertEqual(rows[self.SECOND]["task_ids"], [], "别的候选的任务不串过来")
        self.assertEqual(overview["stats"]["discovered"], 3)


if __name__ == "__main__":
    unittest.main()
