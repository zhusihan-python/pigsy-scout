"""商机身份（G2 领域拆分）：两类稳定引用的固定输出。

期望值是拆分前代码的实际输出，字面写死，不随实现重算：前缀、字段顺序、编码或截断长度任一变化都会在这里断掉。
同时钉住两个旧入口沿用原有的前缀覆盖方式：类属性 OpportunityCenter.ID_PREFIX 与模块常量 demand_center.ID_PREFIX。
"""

from __future__ import annotations

import unittest
import unittest.mock

from api import demand_center
from api.opportunities import OpportunityCenter
from pigsy_scout import opportunity_identity, webfollow


class StableIdGoldenTest(unittest.TestCase):
    def test_default_prefixes_and_old_values(self):
        self.assertEqual((OpportunityCenter.ID_PREFIX, demand_center.ID_PREFIX), ("wbop-", "dmd-"))
        self.assertEqual(OpportunityCenter.opportunity_id("operational", "k-1"), "wbop-019fd732017af2b97c56")
        self.assertEqual(demand_center.entity_id("i4test-a", "case-with-publisher"), "dmd-ebab3750b7af6821285d")

    def test_chinese_keys_hash_as_utf8(self):
        self.assertEqual(OpportunityCenter.opportunity_id("运营", "采购公告/标段 4"), "wbop-e4b70d0cae7940c42144")
        self.assertEqual(demand_center.entity_id("批次甲", "线索乙"), "dmd-f186cb40689ee603880d")

    def test_class_prefix_override_is_honored(self):
        class CustomCenter(OpportunityCenter):
            ID_PREFIX = "wbop-test-"

        self.assertEqual(CustomCenter.opportunity_id("operational", "k-1"), "wbop-test-019fd732017af2b97c56")
        self.assertEqual(OpportunityCenter.opportunity_id("operational", "k-1"), "wbop-019fd732017af2b97c56")

    def test_module_prefix_override_is_honored(self):
        with unittest.mock.patch.object(demand_center, "ID_PREFIX", "dmd-test-"):
            self.assertEqual(demand_center.entity_id("i4test-a", "case-with-publisher"),
                             "dmd-test-ebab3750b7af6821285d")
        self.assertEqual(demand_center.entity_id("i4test-a", "case-with-publisher"), "dmd-ebab3750b7af6821285d")

    def test_domain_prefix_is_keyword_only(self):
        self.assertEqual(opportunity_identity.workbench_opportunity_id("operational", "k-1", prefix="wbop-test-"),
                         "wbop-test-019fd732017af2b97c56")
        self.assertEqual(opportunity_identity.demand_lead_id("i4test-a", "case-with-publisher", prefix="dmd-test-"),
                         "dmd-test-ebab3750b7af6821285d")
        with self.assertRaises(TypeError):
            opportunity_identity.workbench_opportunity_id("operational", "k-1", "wbop-test-")
        with self.assertRaises(TypeError):
            opportunity_identity.demand_lead_id("i4test-a", "case-with-publisher", "dmd-test-")


class PreMergeReferenceTest(unittest.TestCase):
    """归并前的引用（G2 D1）：只从这项发现自己还原，且只被一个现行商机认领时才成立。

    期望的线索键字面写死：加归并组后公告位置换成规范成员，旧键是公告位置的裸键，轮次与标段原样保留。
    """

    RUN = {"connector": "find_tender", "data_class": "simulated"}
    GROUP = [["find_tender:ocds-a", "find_tender:ocds-b"]]

    def test_pre_merge_key_is_this_item_without_merge_groups(self):
        for item, expected in (
                ({"ocid": "ocds-a", "round_id": "r1", "lot_id": "LOT-1"}, '["ocds-a", "r1", "LOT-1"]'),
                # 乙只在 LOT-2 上有过商机：还原出来的是它自己的键，不带出同组甲的 LOT-1
                ({"ocid": "ocds-b", "round_id": "r1", "lot_id": "LOT-2"}, '["ocds-b", "r1", "LOT-2"]'),
                ({"ocid": "ocds-b", "round_id": "r1"}, '["ocds-b", "*"]'),
                ({"ocid": "ocds-b"}, '["ocds-b", "*"]')):
            with self.subTest(item=item):
                self.assertEqual(webfollow.pre_merge_lead_key(self.RUN, item), expected)
        self.assertIsNone(webfollow.pre_merge_lead_key(None, {"ocid": "ocds-a"}), "运行条目读不到就不还原")
        self.assertIsNone(webfollow.pre_merge_lead_key(self.RUN, None))

    def test_merge_moves_the_key_while_the_old_one_stays_restorable(self):
        item = {"ocid": "ocds-b", "round_id": "r1", "lot_id": "LOT-1"}
        merged = webfollow.canonical_opportunity(self.RUN, item, merge_groups=self.GROUP)["lead_key"]
        self.assertEqual(merged, '["find_tender:ocds-a", "r1", "LOT-1"]')
        old = webfollow.pre_merge_lead_key(self.RUN, item)
        self.assertNotEqual(old, merged)
        self.assertEqual(OpportunityCenter.opportunity_id("simulated", old), "wbop-f7c1a9041931ef942401")
        self.assertEqual(OpportunityCenter.opportunity_id("simulated", merged), "wbop-000c900ee601080460cc")

    def test_only_keys_whose_position_is_a_group_member_need_restoring(self):
        for lead_key, expected in (
                ('["find_tender:ocds-a", "r1", "LOT-1"]', True),
                ('["ocds-a", "r1", "LOT-1"]', False),  # 未归并
                ('["creator", "youtube", "youtube:k", "dem-1"]', False),  # 博主线与路径 B 没有公告位置
                ("not json", False), ("[]", False), ('{"a": 1}', False)):
            with self.subTest(lead_key=lead_key):
                self.assertEqual(opportunity_identity.has_merged_position(lead_key, self.GROUP), expected)
        self.assertFalse(opportunity_identity.has_merged_position('["find_tender:ocds-a", "r1", "LOT-1"]', []))

    def test_old_reference_needs_exactly_one_claimant(self):
        self.assertEqual(opportunity_identity.alias_index({"new-1": ["old-a", "old-b"]}),
                         {"old-a": "new-1", "old-b": "new-1"})
        # old-a 被两条现行商机同时认领（归并前的一条需求归并后拆成两条）：不建立别名
        self.assertEqual(opportunity_identity.alias_index({"new-1": ["old-a"], "new-2": ["old-a", "old-b"]}),
                         {"old-b": "new-2"})
        self.assertEqual(opportunity_identity.alias_index({"new-1": []}), {})
