"""P0 第1项 · 本地需求识别测试（unittest，合成夹具 + 真实样本只读另报）。"""

from __future__ import annotations

import json
from pathlib import Path
import hashlib
import socket
import tempfile
import unittest
from unittest import mock

from pigsy_scout import intent

ROOT = Path(__file__).resolve().parent.parent
HOLDOUT_A = ROOT / "fixtures" / "intent-holdout.json"
HOLDOUT_B = ROOT / "fixtures" / "intent-holdout-b.json"
HOLDOUT_C = ROOT / "fixtures" / "intent-holdout-c.json"
REAL_LABELS = ROOT / "data" / "p0-intent" / "real-labels.json"
REAL_COMMENTS = ROOT / "data" / "p0-intent" / "real-comments.json"
INITIAL_FINGERPRINT = ROOT / "data" / "p0-intent" / "initial" / "sha256-initial.txt"


def _load(path: Path) -> list[tuple[str, str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [(s[0], s[1]) for s in data["samples"]]


class IntentContractTests(unittest.TestCase):
    def test_fixed_keys_types_and_range(self):
        result = intent.classify("Where can I buy one of these?")
        self.assertEqual(set(result), {"kind", "evidence", "confidence", "reason", "version"})
        self.assertIn(result["kind"], intent.KINDS)
        self.assertIsInstance(result["confidence"], float)
        self.assertTrue(0.0 <= result["confidence"] <= 1.0)
        for key in ("kind", "evidence", "reason", "version"):
            self.assertIsInstance(result[key], str, key)
        self.assertIn(result["kind"], result["reason"])
        self.assertIn("模型", result["reason"])

    def test_non_string_input_does_not_crash(self):
        for text in (None, 123, "", "   ", "!!!", "😀"):
            result = intent.classify(text)
            self.assertIn(result["kind"], intent.KINDS)
            self.assertTrue(0.0 <= result["confidence"] <= 1.0)

    def test_same_input_gives_identical_output(self):
        text = "Please quote 100 pcs of P/N 2N7002, DDP to our Poland plant."
        first = intent.classify(text)
        for _ in range(3):
            intent.classify("随便一条别的评论")
            self.assertEqual(intent.classify(text), first)

    def test_version_is_stable_and_tracks_corpus(self):
        self.assertEqual(intent.version(), intent.version())
        self.assertTrue(intent.version().startswith("intent-mnb-1+"))
        original = intent.TRAIN_PATH
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "train.json"
            data = json.loads(original.read_text(encoding="utf-8"))
            data["samples"].append(["Any chance of spare blades for this?", "shortage"])
            copy.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(intent, "TRAIN_PATH", copy), mock.patch.object(intent, "_VERSION", None):
                changed = intent.version()
        self.assertNotEqual(changed, intent.version())

    def test_no_network_and_no_third_party_imports(self):
        def refuse(*args, **kwargs):
            raise AssertionError("分类过程不得建立网络连接")

        with mock.patch.object(socket, "socket", refuse), mock.patch.object(socket, "create_connection", refuse):
            intent.classify("Where can I buy this? 需要两个。", context="reply")
            intent.model().posteriors(intent.extract_features("求购"))

    def test_entity_group_definition(self):
        self.assertEqual(intent.ENTITY_KINDS, ("buy", "shortage", "quote", "custom"))
        self.assertNotIn("digital", intent.ENTITY_KINDS)
        self.assertNotIn("diy", intent.ENTITY_KINDS)


class FeatureTests(unittest.TestCase):
    def test_english_negation_prefix(self):
        tokens = intent.extract_features("I don't want to buy one, just here for the tips.")
        self.assertIn("not_want", tokens)
        self.assertIn("not_buy", tokens)
        self.assertNotIn("not_just", tokens)

    def test_chinese_negation_marker(self):
        tokens = intent.extract_features("我不是想买，只是问问。")
        self.assertTrue(any(t.startswith("neg_") and "想买" in t for t in tokens))

    def test_url_is_replaced_by_token(self):
        tokens = intent.extract_features("Check it out https://example.com/x?y=1 today")
        self.assertIn("urltoken", tokens)
        self.assertFalse(any("example" in t for t in tokens))

    def test_mixed_language(self):
        tokens = intent.extract_features("Take my money！我要两个。")
        self.assertIn("money", tokens)
        self.assertIn("我要", tokens)


class RuleTests(unittest.TestCase):
    def test_negated_purchase_becomes_other(self):
        for text in (
            "I'm not looking to buy anything, just here for the tips.",
            "我不是想买，只是问问这个角度怎么算的。",
            "No plans to buy one, I make do with scrap.",
        ):
            with self.subTest(text=text):
                result = intent.classify(text)
                self.assertEqual(result["kind"], "other")
                self.assertIn("否定", result["reason"])

    def test_sarcasm_becomes_other(self):
        result = intent.classify("Totally ordering one as soon as I win the lottery.")
        self.assertEqual(result["kind"], "other")
        self.assertIn("反讽", result["reason"])

    def test_seller_post_without_first_person_demand_is_other(self):
        for text in (
            "WTS track saw rails, 3 available, DM me.",
            "现货出售：LM358DR 10 万片，原装，需要的联系。",
        ):
            with self.subTest(text=text):
                result = intent.classify(text)
                self.assertEqual(result["kind"], "other")
                self.assertIn("卖家供货", result["reason"])

    def test_low_confidence_keeps_model_kind_for_digital_and_diy(self):
        """弃判只针对实体类；图纸与 DIY 保留模型判定并标注不确定性。"""
        fake_model = mock.Mock()
        fake_model.top_tokens.return_value = ["plans"]
        posteriors = {k: 0.05 for k in intent.KINDS}
        posteriors["digital"] = 0.45
        fake_model.posteriors.return_value = posteriors
        with mock.patch.object(intent, "model", return_value=fake_model):
            result = intent.classify("Well, any chance of the plans for this odd one?")
        self.assertEqual(result["kind"], "digital")
        self.assertIn("不确定性高", result["reason"])
        posteriors["digital"] = 0.05
        posteriors["buy"] = 0.45
        with mock.patch.object(intent, "model", return_value=fake_model):
            entity = intent.classify("Well, this is an odd one, I might buy it.")
        self.assertEqual(entity["kind"], "other")

    def test_third_party_rule_needs_a_third_party_subject(self):
        build_intent = intent.classify("He needs to put one of those together himself.")
        self.assertNotIn("第三方商品", build_intent["reason"])
        third_party = intent.classify("Incra makes one of these and it's cheaper.")
        self.assertIn("第三方商品", third_party["reason"])

    def test_chinese_irony_and_negation_cues(self):
        self.assertEqual(intent.classify("真棒，我马上去买一打，说着玩的。")["kind"], "other")
        self.assertEqual(intent.classify("没想买，就想知道燕尾榫那块是怎么画的线。")["kind"], "other")

    def test_seller_words_with_first_person_demand_keep_text_judgement(self):
        result = intent.classify("Is this for sale anywhere? I'd like to buy one.")
        self.assertIn(result["kind"], intent.KINDS)
        self.assertNotIn("卖家供货", result["reason"])

    def test_third_party_product_is_other(self):
        result = intent.classify("Use my affiliate link for the clamps: amzn.to/xyz")
        self.assertEqual(result["kind"], "other")
        self.assertIn("第三方商品", result["reason"])

    def test_creator_context_forces_other_unless_first_person_demand(self):
        with_context = intent.classify("Plans are on my Patreon for members.", context="creator")
        self.assertEqual(with_context["kind"], "other")
        self.assertIn("博主自述", with_context["reason"])
        asking = intent.classify("I want to buy one of these!", context="creator")
        self.assertEqual(asking["kind"], "buy")

    def test_seller_context_flag(self):
        result = intent.classify("500 pcs ready to ship, contact us.", context="seller")
        self.assertEqual(result["kind"], "other")
        self.assertIn("卖家身份", result["reason"])

    def test_member_plans_context_is_noted_without_changing_kind(self):
        text = "Are the plans in your Patreon shop?"
        self.assertEqual(intent.classify(text)["kind"], intent.classify(text, context="member_plans")["kind"])
        self.assertIn("已有会员图纸", intent.classify(text, context="member_plans")["reason"])

    def test_digital_object_rule_overrides_entity_kind(self):
        posteriors = {k: 0.01 for k in intent.KINDS}
        posteriors["buy"] = 0.94
        fake = mock.Mock()
        fake.posteriors.return_value = posteriors
        fake.top_tokens.return_value = ["plans"]
        with mock.patch.object(intent, "model", return_value=fake):
            result = intent.classify("Sell the plans on Etsy and I'll buy them today.")
        self.assertEqual(result["kind"], "digital")
        self.assertIn("数字对象", result["reason"])
        with mock.patch.object(intent, "model", return_value=fake):
            physical = intent.classify("Sell the brass one on Etsy and I'll buy it today.")
        self.assertEqual(physical["kind"], "buy")
        self.assertNotIn("数字对象", physical["reason"])

    def test_parent_context_helps_short_text(self):
        alone = intent.classify("I'll take two.")
        with_parent = intent.classify("I'll take two.", context="parent=I have the drawings for sale on my site")
        self.assertIn("被回复原文", with_parent["reason"])
        self.assertNotIn("被回复原文", alone["reason"])

    def test_low_confidence_abstains_to_other_and_is_flagged(self):
        result = intent.classify("First!")
        self.assertEqual(result["kind"], "other")
        self.assertLess(result["confidence"], intent._LOW_CONFIDENCE)
        self.assertIn("不确定性高", result["reason"])
        self.assertEqual(result["reason"].count("不确定性高"), 1)


class HoldoutTests(unittest.TestCase):
    def assert_disjoint_from_train(self, path: Path):
        samples = _load(path)
        train = {intent.normalize(t) for t, _ in _load(intent.TRAIN_PATH)}
        overlap = [t for t, _ in samples if intent.normalize(t) in train]
        self.assertEqual(overlap, [])
        self.assertGreaterEqual(len(samples), 30)
        return samples

    def test_holdout_a_meets_entity_precision_and_recall(self):
        samples = self.assert_disjoint_from_train(HOLDOUT_A)
        report = intent.evaluate(samples)
        entity = report["entity_group"]
        self.assertGreaterEqual(entity["precision"], 0.9)
        self.assertGreaterEqual(entity["recall"], 0.75)
        self.assertEqual(sum(sum(row.values()) for row in report["confusion"].values()), len(samples))

    def test_holdout_b_is_independent_and_covered_categories(self):
        samples_a = _load(HOLDOUT_A)
        samples_b = self.assert_disjoint_from_train(HOLDOUT_B)
        texts_a = {intent.normalize(t) for t, _ in samples_a}
        self.assertEqual([t for t, _ in samples_b if intent.normalize(t) in texts_a], [])
        tags = {s[2] for s in json.loads(HOLDOUT_B.read_text(encoding="utf-8"))["samples"]}
        for tag in ("irony", "third_party", "qty_price", "restock", "member_plans"):
            self.assertIn(tag, tags)
        report = intent.evaluate(samples_b)
        self.assertEqual(len(report["misjudged"]), report["n"] - round(report["accuracy"] * report["n"]))

    def test_holdout_b_meets_entity_precision_and_recall(self):
        samples = _load(HOLDOUT_B)
        entity = intent.evaluate(samples)["entity_group"]
        self.assertGreaterEqual(entity["precision"], 0.9, "盲写留出集 B 实体求购类精确率未达 0.90")
        self.assertGreaterEqual(entity["recall"], 0.75, "盲写留出集 B 实体求购类召回率未达 0.75")

    def test_holdout_c_is_independent_and_has_long_comments(self):
        samples_c = _load(HOLDOUT_C)
        self.assertGreaterEqual(len(samples_c), 30)
        earlier = {intent.normalize(t) for t, _ in _load(HOLDOUT_A) + _load(HOLDOUT_B)}
        self.assertEqual([t for t, _ in samples_c if intent.normalize(t) in earlier], [])
        train = {intent.normalize(t) for t, _ in _load(intent.TRAIN_PATH)}
        self.assertEqual([t for t, _ in samples_c if intent.normalize(t) in train], [])
        tags = [s[2] for s in json.loads(HOLDOUT_C.read_text(encoding="utf-8"))["samples"]]
        self.assertGreaterEqual(tags.count("long"), 10)

    def test_holdout_c_meets_entity_precision_and_recall(self):
        entity = intent.evaluate(_load(HOLDOUT_C))["entity_group"]
        self.assertGreaterEqual(entity["precision"], 0.9, "留出集 C 实体求购类精确率未达 0.90")
        self.assertGreaterEqual(entity["recall"], 0.75, "留出集 C 实体求购类召回率未达 0.75")

    @unittest.skipUnless(INITIAL_FINGERPRINT.exists(), "初版指纹快照不存在")
    def test_holdout_labels_unchanged_since_initial(self):
        """修真实误报时只改训练语料与规则，原始留出标签不得改动。"""
        recorded = {}
        for line in INITIAL_FINGERPRINT.read_text(encoding="utf-8").splitlines():
            digest, _, name = line.partition("  ")
            recorded[name.strip()] = digest
        for path in (HOLDOUT_A, HOLDOUT_B):  # C 写于初版快照之后，由 holdout-c-sha256-before-eval.txt 把关
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), recorded[str(path.relative_to(ROOT))])

    def test_evaluate_reports_misjudgments(self):
        truth = [("Where can I buy this? I need one for my shop.", "buy"), ("Nice work as always.", "other")]
        perfect = intent.evaluate(truth)
        self.assertEqual(perfect["misjudged"], [])
        self.assertEqual((perfect["entity_group"]["precision"], perfect["entity_group"]["recall"]), (1.0, 1.0))
        missed = intent.evaluate([("Nice work as always.", "buy")])
        self.assertEqual(missed["misjudged"][0]["label"], "buy")
        self.assertEqual(missed["entity_group"]["precision"], None)
        false_positive = intent.evaluate([("Where can I buy this? I need one for my shop.", "other")])
        self.assertEqual((false_positive["entity_group"]["precision"], false_positive["entity_group"]["recall"]), (0.0, None))
        zero = intent.evaluate([("Nice work as always.", "other")])
        self.assertIsNone(zero["entity_group"]["recall"])

    def test_cli_exit_code_reports_target(self):
        self.assertEqual(intent.main([]), 0)

    @unittest.skipUnless(REAL_LABELS.exists(), "真实样本标注文件不存在")
    def test_real_samples_are_never_part_of_training(self):
        labels = json.loads(REAL_LABELS.read_text(encoding="utf-8"))["samples"]
        train = {intent.normalize(t) for t, _ in _load(intent.TRAIN_PATH)}
        self.assertEqual([s for s in labels if intent.normalize(s["text"]) in train], [])


class RealDistributionTests(unittest.TestCase):
    """真实评论语义改写负例：普通反馈、历史购买、泛表扬不得成为实体求购候选。"""

    def test_ordinary_feedback_is_not_entity(self):
        for text in (
            "Thanks for the great build, your videos always make my day.",
            "I picked up a new router last year and it's been gathering dust since.",
            "Fantastic work, the finish on that top is superb.",
            "This reminds me of an old comic strip my dad used to read.",
            "I've had my saw for twenty years and it still cuts true.",
            "Hope all is well with you and the family, keep them coming.",
            "你的频道是我见过最接地气的，加油。",
            "这让我想起以前在船厂做木模的日子，做得漂亮。",
        ):
            with self.subTest(text=text):
                self.assertNotIn(intent.classify(text)["kind"], intent.ENTITY_KINDS)

    def test_entity_without_explicit_intent_cue_is_downgraded(self):
        fake_model = mock.Mock()
        posteriors = {k: 0.01 for k in intent.KINDS}
        posteriors["buy"] = 0.94
        fake_model.posteriors.return_value = posteriors
        fake_model.top_tokens.return_value = ["work"]
        with mock.patch.object(intent, "model", return_value=fake_model):
            result = intent.classify("Great work, the finish on that top is superb.")
            kept = intent.classify("Where can I buy one of these?")
        self.assertEqual(result["kind"], "other")
        self.assertIn("明确意图门槛", result["reason"])
        self.assertEqual(kept["kind"], "buy")
        self.assertNotIn("明确意图门槛", kept["reason"])

    def test_gate_accepts_group_level_cues(self):
        for text, kind in (
            ("Quote requested: 12 sets of the jig, shipped to a UK address.", "quote"),
            ("请报单价和货期：风扇护网 1200 个。", "quote"),
            ("Are these back in stock yet? I've been checking every week.", "shortage"),
        ):
            with self.subTest(text=text):
                self.assertEqual(intent.classify(text)["kind"], kind)

    def test_chinese_first_person_demand_is_not_third_party(self):
        result = intent.classify("求购二手台锯靠山，有的请联系我。")
        self.assertEqual(result["kind"], "buy")
        self.assertNotIn("第三方商品", result["reason"])

    @unittest.skipUnless(REAL_LABELS.exists() and REAL_COMMENTS.exists(), "真实样本标注文件不存在")
    def test_real_sample_targets_glm_annotated(self):
        """真实样本上的交付目标。标注人为 GLM（与实现者同一人），不是独立人工标注。"""
        labels = {r["comment_id"]: r["kind"] for r in json.loads(REAL_LABELS.read_text(encoding="utf-8"))["samples"]}
        rows = json.loads(REAL_COMMENTS.read_text(encoding="utf-8"))
        entity_predicted = [r for r in rows if intent.classify(r["text"])["kind"] in intent.ENTITY_KINDS]
        self.assertLessEqual(len(entity_predicted), 2, "真实 348 条实体误报超过 2 条")
        seen, samples = set(), []
        for row in rows:
            key = intent.normalize(row["text"])
            if key not in seen and key.strip():
                seen.add(key)
                samples.append((row["text"], labels[row["comment_id"]]))
        report = intent.evaluate(samples)
        digital, diy = report["per_kind"]["digital"], report["per_kind"]["diy"]
        self.assertGreaterEqual(digital["precision"] or 0, 0.5, "真实 digital 精确率低于 0.50")
        self.assertGreaterEqual(diy["recall"] or 0, 6 / 15, "真实 diy 召回低于 6/15")


class GenericSemanticRuleTests(unittest.TestCase):
    """通用语义规则：意向询问、购买陈述、卖方规则、长句 DIY 子句、图纸请求。"""

    def test_inquiry_with_class_cue_recovers_abstained_entity(self):
        cases = (
            ("Would these ship to New Zealand if I bought a pair?", "buy"),
            ("Any chance these are for sale as a finished unit? Mine would need to reach Ireland.", "buy"),
            ("Is there anywhere I can get hold of the drawings for this one?", "digital"),
        )
        for text, kind in cases:
            with self.subTest(text=text):
                result = intent.classify(text)
                self.assertEqual(result["kind"], kind)
                self.assertTrue("意向询问" in result["reason"] or result["confidence"] >= intent._LOW_CONFIDENCE)

    def test_indirect_question_is_not_an_inquiry(self):
        for text in (
            "I know you probably can't control the ads popping up, but if you can I would reduce them.",
            "You have no idea how much this information has helped me, I'm new to woodworking.",
            "Do you have a t-track extension for your table saw? Longer stuff needs enough purchase on the rail.",
        ):
            with self.subTest(text=text):
                self.assertNotIn(intent.classify(text)["kind"], intent.ENTITY_KINDS)

    def test_purchase_statement_needs_a_deictic_object(self):
        self.assertEqual(intent.classify("Just ordered one from your site, can't wait for it to arrive.")["kind"], "buy")
        self.assertEqual(intent.classify("Picked a set up through your store yesterday, looking forward to it.")["kind"], "buy")
        for text in (
            "I just bought a table saw. I was ready to make too many jigs.",
            "I just bought a set of microjig clamps.",
        ):
            with self.subTest(text=text):
                self.assertNotIn(intent.classify(text)["kind"], intent.ENTITY_KINDS)

    def test_seller_rule_ignores_questions_but_keeps_statements(self):
        self.assertNotIn("卖家供货", intent.classify("Are these for sale as a finished unit?")["reason"])
        self.assertNotIn("卖家供货", intent.classify("Is this for sale anywhere? I'd like to buy one.")["reason"])
        self.assertIn("卖家供货", intent.classify("INCRA already has this for sale and it works so well.")["reason"])
        self.assertIn("卖家供货", intent.classify("For sale: two unused crosscut sleds, $40 each plus shipping.")["reason"])

    def test_seller_negation_is_not_demand(self):
        for text in ("These aren't on sale anywhere, I only wanted to show the method.", "I'm not selling these, just wanted to share the idea."):
            with self.subTest(text=text):
                self.assertNotIn(intent.classify(text)["kind"], intent.ENTITY_KINDS)

    def test_diy_clause_in_long_comment(self):
        for text in (
            "Fantastic video. I cut the parts for mine this afternoon, assembly at the weekend.",
            "Brilliant. Been tinkering with the same idea on my own saw for a while now.",
            "Love the build. Gonna make myself one this weekend.",
        ):
            with self.subTest(text=text):
                result = intent.classify(text)
                self.assertEqual(result["kind"], "diy")
                self.assertIn("DIY 子句", result["reason"])

    def test_diy_clause_ignores_requests_and_rhetorical_questions(self):
        self.assertNotIn("DIY 子句", intent.classify("Could you make me one of these in oak?")["reason"])
        self.assertNotIn("DIY 子句", intent.classify("能帮我定做一个加长的刀架吗？常规款太短了。")["reason"])
        self.assertNotIn("DIY 子句", intent.classify("LOL, the day I have to make a lot of septagons, I'll be ready?")["reason"])

    def test_digital_needs_a_request(self):
        self.assertEqual(intent.classify("Do you have the plans written up anywhere for the jig?")["kind"], "digital")
        self.assertEqual(intent.classify("I’d really like to get hold of the plans so I can make one.")["kind"], "digital")
        for text in (
            "Micro jig has plans for the same thing",
            "I wish I had plans. If you want a little detail, drop me an email and I'll do my best!",
            "They are the bestagons.",
            "Where's the tweezer?",
        ):
            with self.subTest(text=text):
                self.assertNotEqual(intent.classify(text)["kind"], "digital")

    def test_curly_apostrophes_are_normalized(self):
        self.assertEqual(intent.normalize("I’d love one"), "i'd love one")
        self.assertIn("not_want", intent.extract_features("I don’t want to buy one."))


if __name__ == "__main__":
    unittest.main()
