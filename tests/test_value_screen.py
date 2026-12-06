"""P0 价值筛选回归与验收测试（A2/A3/A4 的筛选环节）。

除一组标注“真实库回放”的用例外，全部输入为人工构造的 simulated 样例，不对应任何真实博主。
真实库回放只读 data/path-b-review/live-copy/workbench.sqlite，库不存在时跳过。
"""

import sqlite3
import unittest
from pathlib import Path

from pigsy_scout import value_screen
from pigsy_scout.value_screen import (
    DECISIONS,
    VERSION,
    ValueScreenError,
    render_card,
    screen,
)

ROOT = Path(__file__).resolve().parent.parent
LIVE_DB = ROOT / "data/path-b-review/live-copy/workbench.sqlite"

KEYS = ("requester", "payer", "existing_supply", "offer", "revenue",
        "gaps", "decision", "reason", "version")

# 构造样例：受众说“想买一个”，除原文外什么都还不知道（simulated）
INTEREST_ONLY = {
    "kind": "buy", "confidence": 0.9, "text": "Take my money, I want one of these!",
    "author_display": "sim-fan", "comment_url": "https://example.invalid/c/1",
}
# 人工补证后的同一条（simulated）：付款方、供给缺口、可交付物、收益依据、授权都有依据
SUPPLEMENTED = {
    "payer": "sim-fan（评论作者，已私信确认）",
    "supply_kind": "gap",
    "deliverable": "台锯治具套装",
    "revenue": "首批 50 套 × 单价 25 USD（供应商口头估价，暂定）",
    "authorization": "allowed",
}


def well_formed(result: dict) -> None:
    assert tuple(result) == KEYS
    for key, value in result.items():
        assert isinstance(value, str), key
        assert value, key
    assert result["decision"] in DECISIONS
    assert result["version"] == VERSION


class ScreenTest(unittest.TestCase):
    def test_keys_and_types(self):
        result = screen(INTEREST_ONLY)
        well_formed(result)

    def test_keys_are_exactly_the_nine_specified(self):
        # confidence 是输入约定（0~1 数值），不出现在结果里
        self.assertNotIn("confidence", screen(INTEREST_ONLY))

    def test_deterministic_same_input(self):
        # A2：相同输入重复触发不漂移
        self.assertEqual(screen(INTEREST_ONLY), screen(dict(INTEREST_ONLY)))
        first = screen(INTEREST_ONLY)
        self.assertEqual(first, screen(INTEREST_ONLY))
        self.assertEqual(first, first)

    def test_no_inference_from_text(self):
        # A3：原文写了数量和价格，没有人工补证就不能当真
        result = screen({
            **INTEREST_ONLY,
            "text": "I'd buy 100 at $30 each, you'd make $2000 profit!",
        })
        self.assertEqual(result["decision"], "hold")
        self.assertEqual(result["payer"], "未知")
        self.assertIn("未知", result["revenue"])
        for gap in ("付款方", "供给缺口", "可交付物", "收益依据", "授权依据"):
            self.assertIn(gap, result["gaps"])

    def test_missing_fields_hold(self):
        # A3：实体需求缺付款人或供给缺口 → 待补证
        no_payer = screen({**INTEREST_ONLY, **SUPPLEMENTED, "payer": None})
        self.assertEqual(no_payer["decision"], "hold")
        self.assertEqual(no_payer["payer"], "未知")
        self.assertIn("付款方", no_payer["gaps"])
        no_supply = screen({**INTEREST_ONLY, **SUPPLEMENTED, "supply_kind": "unknown"})
        self.assertEqual(no_supply["decision"], "hold")
        self.assertIn("供给缺口", no_supply["gaps"])
        self.assertEqual(no_supply["existing_supply"], "未知")

    def test_supplement_then_recompute(self):
        # A3：补入证据后重算，两次决定都可分别取回
        before = screen(INTEREST_ONLY)
        after = screen(INTEREST_ONLY, context=SUPPLEMENTED)
        self.assertEqual(before["decision"], "hold")
        self.assertEqual(after["decision"], "review")
        self.assertEqual(after["payer"], SUPPLEMENTED["payer"])
        self.assertEqual(after["gaps"], "无")
        self.assertEqual(after["offer"], SUPPLEMENTED["deliverable"])
        # 补证不改写原信号
        self.assertEqual(screen(INTEREST_ONLY), before)
        self.assertNotIn("payer", INTEREST_ONLY)

    def test_context_supplies_text_and_overrides_signal(self):
        result = screen({"kind": "custom", "confidence": 0.8, "payer": "", **{
            k: v for k, v in SUPPLEMENTED.items() if k != "payer"}},
            context={"text": "Can you make these?", "payer": "sim-buyer"})
        self.assertEqual(result["decision"], "review")
        self.assertEqual(result["payer"], "sim-buyer")
        # context 的空值不覆盖信号里的已知值
        kept = screen({**INTEREST_ONLY, **SUPPLEMENTED}, context={"payer": None, "text": ""})
        self.assertEqual(kept["payer"], SUPPLEMENTED["payer"])
        self.assertEqual(kept["decision"], "review")

    def test_review_requires_deliverable_and_revenue(self):
        # A4：有付款方、可交付物和收益依据才优先复核
        base = {**INTEREST_ONLY, **SUPPLEMENTED}
        self.assertEqual(screen({**base, "deliverable": "无"})["decision"], "hold")
        self.assertEqual(screen({**base, "revenue": "待补"})["decision"], "hold")
        self.assertEqual(screen(base)["decision"], "review")

    def test_unknown_payer_wording(self):
        for wording in ("不明确（视频观众个人）", "未知", "unknown", "无", " ", None):
            with self.subTest(wording=wording):
                result = screen({**INTEREST_ONLY, **SUPPLEMENTED, "payer": wording})
                self.assertEqual(result["payer"], "未知")
                self.assertEqual(result["decision"], "hold")

    def test_forbidden_blocks_everything(self):
        # A3：禁止项停止，补齐其余条件也不进复核
        for kind in ("buy", "quote", "custom", "diy", "digital"):
            with self.subTest(kind=kind):
                result = screen({
                    **INTEREST_ONLY, **SUPPLEMENTED, "kind": kind, "authorization": "forbidden",
                })
                self.assertEqual(result["decision"], "exclude")
                self.assertIn("禁止", result["reason"])

    def test_unknown_authorization_goes_to_supplement_queue(self):
        result = screen({**INTEREST_ONLY, **SUPPLEMENTED, "authorization": "unknown"})
        self.assertEqual(result["decision"], "hold")
        self.assertIn("授权依据", result["gaps"])

    def test_membership_without_our_commission_excluded(self):
        # A3：博主已有会员资料且无我方委托 → 排除；付款方、收益齐全也不改变
        for commission in (None, False):
            with self.subTest(commission=commission):
                result = screen({
                    **INTEREST_ONLY, **SUPPLEMENTED, "supply_kind": "membership",
                    "membership_subject": "product",
                    "our_commission": commission,
                })
                self.assertEqual(result["decision"], "exclude")
                self.assertIn("会员资料", result["reason"])
                self.assertIn("委托", result["reason"])
        # 有我方委托：会员资料不构成排除，仍按其余条件走
        explicit = screen({**INTEREST_ONLY, **SUPPLEMENTED, "our_commission": True,
                           "supply_kind": "membership", "membership_subject": "product"})
        self.assertEqual(explicit["decision"], "review")

    def test_membership_requires_explicit_and_related_evidence(self):
        # 复核反例：原文或描述里的“会员/member/remember”字样不能当会员资料证据
        base = {**INTEREST_ONLY, **SUPPLEMENTED}
        for text in (
            "I remember when these were free for members",
            "The creator has no membership library, nothing like this",
            "没有会员资料，只能自己买板材做",
            "I'm a regular member of the makerspace, want to buy one",
            "Membership perk: early video access, plans are sold separately",
        ):
            with self.subTest(text=text):
                result = screen({**base, "text": text, "existing_supply": text})
                self.assertEqual(result["decision"], "review")
                self.assertNotIn("会员资料已提供该产品", result["reason"])

        # 只给描述、不给枚举：供给未知 → 待补证，不是排除
        described = screen({
            **base, "supply_kind": None,
            "existing_supply": "Instructions.pdf 由博主作为会员福利提供",
        })
        self.assertEqual(described["decision"], "hold")
        self.assertIn("供给缺口", described["gaps"])

        # 会员资料与需求产品无关或关系不明：不排除，待补证
        for subject in ("other", "unknown", None):
            with self.subTest(subject=subject):
                result = screen({**base, "supply_kind": "membership", "membership_subject": subject})
                self.assertEqual(result["decision"], "hold")
                self.assertIn("会员资料与需求产品", result["gaps"])
        with self.assertRaises(ValueError):
            screen({**base, "supply_kind": "membership", "membership_subject": "maybe"})

    def test_satisfied_demand_cannot_review(self):
        # A4：需求已被市售供给满足、没有我方差异价值 → 不能优先复核
        base = {**INTEREST_ONLY, **SUPPLEMENTED, "supply_kind": "market"}
        result = screen(base)
        self.assertEqual(result["decision"], "hold")
        self.assertIn("我方差异价值", result["gaps"])
        self.assertEqual(screen({**base, "our_value": "没有明确的我方可交付付费价值"})["decision"], "hold")
        self.assertEqual(screen({**base, "our_value": "国内同规格价格约为市售六成（运营估算）"})["decision"], "review")
        # 会员资料已覆盖该产品时，补齐其余条件也不能复核
        covered = screen({**base, "supply_kind": "membership", "membership_subject": "product",
                          "our_value": "国内同规格价格约为市售六成（运营估算）"})
        self.assertEqual(covered["decision"], "exclude")
        for supply in ("unknown", None, ""):
            with self.subTest(supply=supply):
                self.assertNotEqual(
                    screen({**INTEREST_ONLY, **SUPPLEMENTED, "supply_kind": supply})["decision"], "review")

    def test_other_kind_excluded(self):
        result = screen({**INTEREST_ONLY, **SUPPLEMENTED, "kind": "other"})
        self.assertEqual(result["decision"], "exclude")

    def test_legacy_signal_type_alias(self):
        result = screen({**INTEREST_ONLY, **SUPPLEMENTED, "kind": "", "signal_type": "purchase_request"})
        self.assertEqual(result["decision"], "review")
        self.assertIn("实体求购", result["reason"])

    def test_low_confidence_holds(self):
        base = {**INTEREST_ONLY, **SUPPLEMENTED}
        self.assertEqual(screen({**base, "confidence": 0.4})["decision"], "hold")
        self.assertIn("分类把握不足", screen({**base, "confidence": 0.4})["gaps"])
        self.assertEqual(screen({**base, "confidence": None})["decision"], "hold")
        self.assertEqual(screen({**base, "confidence": 0})["decision"], "hold")
        self.assertEqual(screen({**base, "confidence": 1})["decision"], "review")
        self.assertEqual(screen({**base, "confidence": 0.5})["decision"], "review")

    def test_requester(self):
        self.assertTrue(screen(INTEREST_ONLY)["requester"].startswith("受众：sim-fan"))
        # 显式声明提出方是博主：取 creator_handle
        creator = screen({**INTEREST_ONLY, **SUPPLEMENTED, "requester_kind": "creator",
                          "creator_handle": "@sim_creator"})
        self.assertTrue(creator["requester"].startswith("博主：@sim_creator"))
        bare = screen({"kind": "buy", "confidence": 0.9})
        self.assertEqual(bare["decision"], "hold")
        self.assertIn("提出方", bare["gaps"])

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            screen("not a dict")
        with self.assertRaises(ValueError):
            screen(INTEREST_ONLY, context="not a dict")
        for bad in ("0.9", 1.5, -0.1, True):
            with self.subTest(confidence=bad), self.assertRaises(ValueError):
                screen({**INTEREST_ONLY, "confidence": bad})
        with self.assertRaises(ValueError):
            screen({**INTEREST_ONLY, "kind": "maybe"})
        with self.assertRaises(ValueError):
            screen({**INTEREST_ONLY, **SUPPLEMENTED, "supply_kind": "cheap"})
        with self.assertRaises(ValueError):
            screen({**INTEREST_ONLY, **SUPPLEMENTED, "authorization": "fine"})
        with self.assertRaises(ValueError):
            screen({**INTEREST_ONLY, **SUPPLEMENTED, "our_commission": "yes"})
        with self.assertRaises(ValueError):
            screen({**INTEREST_ONLY, **SUPPLEMENTED, "payer": ["sim"]})

    def test_real_db_replay_archived_member_plan(self):
        # 真实库回放（operational）：已归档的会员图纸负例，只读
        if not LIVE_DB.exists():
            self.skipTest("真实库副本不存在")
        uri = f"file:{LIVE_DB}?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        con.row_factory = sqlite3.Row
        try:
            rows = con.execute(
                "SELECT * FROM pathb_demands WHERE status = 'archived' AND data_class = 'operational'"
            ).fetchall()
        finally:
            con.close()
        member_rows = [row for row in rows if "会员" in row["existing_supply"]]
        self.assertTrue(member_rows, "真实库里应有已归档的会员图纸负例")
        for row in member_rows:
            # 需求行字段直接喂入；行里没有供给枚举，补两个人工读出的枚举字段（真实行 + 人工补证）
            signal = dict(row)
            result = screen(signal, context={
                "text": signal["need_text"], "supply_kind": "membership", "membership_subject": "product",
            })
            well_formed(result)
            self.assertEqual(result["decision"], "exclude", signal["demand_id"])
            self.assertIn("会员资料", result["reason"])
            # 不补枚举时模块不从文字里认会员资料：只到待补证
            bare = screen(signal, context={"text": signal["need_text"]})
            self.assertEqual(bare["decision"], "hold", signal["demand_id"])


class RenderCardTest(unittest.TestCase):
    def test_escapes_all_dynamic_text(self):
        payload = '<script>alert("x")</script>&\''
        signal = {
            **INTEREST_ONLY, **SUPPLEMENTED, "text": payload, "author_display": payload,
            "comment_url": "https://example.invalid/?q=" + payload,
            "demand_id": payload, "comment_id": payload,
        }
        card = render_card(signal, screen(signal))
        self.assertNotIn("<script>", card)
        self.assertIn("&quot;x&quot;", card)
        self.assertIn("&lt;script&gt;", card)
        self.assertIn("data-decision=\"review\"", card)
        self.assertIn("优先复核", card)
        self.assertIn('target="_blank" rel="noopener noreferrer"', card)

    def test_rejects_unsafe_link_schemes(self):
        for url in ("javascript:alert(1)", "data:text/html,x", "javascript:alert(1)".upper()):
            with self.subTest(url=url):
                card = render_card({**INTEREST_ONLY, "comment_url": url}, screen(INTEREST_ONLY))
                self.assertNotIn('href="javascript', card.lower())
                self.assertNotIn("href=", card)

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            render_card(INTEREST_ONLY, {**screen(INTEREST_ONLY), "decision": "maybe"})
        with self.assertRaises(ValueError):
            render_card(None, screen(INTEREST_ONLY))
        with self.assertRaises(ValueError):
            render_card(INTEREST_ONLY, None)

    def test_module_exposes_screen(self):
        self.assertIs(value_screen.screen, screen)


if __name__ == "__main__":
    unittest.main()
