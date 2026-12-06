"""P0 第1项 · 本地需求识别。

对 YouTube 评论和论坛原帖做七类意图分类：buy、shortage、quote、custom、digital、diy、other。
分类器为纯标准库实现的多项朴素贝叶斯，训练语料随包发布并在首次调用时确定性重建，不联网、不外发数据。
模型结果再经否定与上下文规则校正。标明模型、理由、原文片段和不确定性。

类别口径：
- buy       想买或已买实物成品（求购、求链接、已下单）
- shortage  缺货、断货、求补货、求现货
- quote     带数量或规格的询价、求报价
- custom    求定做、定制、非标改动
- digital   求图纸、文件、模型、会员图纸
- diy       自己已做、在做或打算做
- other     其余（寒暄、技巧、反讽、第三方商品、卖家供货、博主自述等）

“实体求购类”合计指 buy、shortage、quote、custom 四类。

context 为可选字符串，空白、逗号或分号分隔的标记：creator（发言者是博主本人）、seller（发言者身份为卖家）、
member_plans（已知博主已有会员图纸）、parent=<被回复原文>（短句借助上级评论消歧）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import unicodedata
from pathlib import Path

KINDS = ("buy", "shortage", "quote", "custom", "digital", "diy", "other")
ENTITY_KINDS = ("buy", "shortage", "quote", "custom")
TRAIN_PATH = Path(__file__).resolve().parent / "intent_train.json"
HOLDOUT_PATH = Path(__file__).resolve().parent.parent / "fixtures" / "intent-holdout.json"
MODEL_NAME = "多项朴素贝叶斯 intent-mnb（英文词元加否定前缀、中文字符一至二元组，均匀类先验，拉普拉斯 0.5）"
_ALPHA = 0.5
_LOW_CONFIDENCE = 0.6
_RULE_CONFIDENCE = 0.75
# 模型独自判为 diy 时的最低后验；低于它须有第一人称 DIY 子句支撑。
_DIY_MODEL_MIN_CONFIDENCE = 0.8

_URL_RE = re.compile(r"https?://\S+|www\.\S+|(?:amzn\.to|item\.taobao\.com)/\S*", re.I)
_EN_TOKEN_RE = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_SENTENCE_BREAK_RE = re.compile(r"[.!?;:，。！？；：\n]")
_EN_NEGATORS = {"not", "no", "never", "nothing", "nobody", "without"}
_CJK_NEGATORS = "不没别未勿无莫"
_CJK_NEG_RE = re.compile(r"[" + _CJK_NEGATORS + r"]([\u3400-\u9fff]{1,4})")

# 规则命中片段。卖家、第三方两条仅在文本没有第一人称求购线索时生效。
_SARCASM_RE = re.compile(
    r"said no(?:body| one) ever|as soon as i win|right after i (?:buy|win)|等(?:我)?中彩票|下辈子|开个玩笑|说笑的|说着玩的|说着玩"
)
_SELLER_RE = re.compile(
    r"\bwts\b|for sale\b|wholesale enquir|ready to ship|order on our (?:website|site)|available now in our shop|"
    r"we (?:are a|'re a) factory|we (?:manufacture|stock|sell) (?:these|them)|"
    r"现货(?:供应|出售|直销)|厂家直销|大量现货|低价出|本厂|出售|直销"
)
_THIRD_PARTY_CUE_RE = re.compile(
    r"affiliate|discount code|promo code|my (?:video|channel|review)|link in my|for half the price|"
    r"\b(?:they|incra|festool|bosch|microjig|micro jig|woodpeckers|rockler|harbor freight|home depot) makes? (?:one|a|these|them)\b|"
    r"\bget (?:it|one|them) (?:from|on)\b|\bsells? (?:a|one|these|the same|them)\b|"
    r"\bgot mine from\b|\balready (?:sells|makes|has)\b|一大堆|有同款|同款.{0,8}(?:链接|便宜|只要|仅需|在淘宝)|搜同款|第三方的?"
)
_FIRST_PERSON_RE = re.compile(r"\bi\b|\bi'(?:d|ll|m|ve)\b")
_DEMAND_VERB_RE = re.compile(
    r"\b(?:want|need|buy|bought|order|ordered|take|pay|paid|love|after|rather|looking|grab|missed)\b|"
    r"求购|我(?:想|要|需|收|买)|我要|急用|急需|有卖的吗|谁出"
)
_DIGITAL_OBJECT_RE = re.compile(
    r"\b(?:plans?|drawings?|cut list|templates?|sketchup|cad|stl|dxf|svg|pdf|step file|g-code|files?)\b|"
    r"图纸|装配图|加工图|结构图|示意图|三维图|3d ?图|模型|源文件|文件"
)
_NEGATED_DEMAND_RE = re.compile(
    r"\bnot (?:looking|in the market|planning|going|here) to\b|"
    r"\b(?:don't|do not|won't|would not|never|not) (?:want|need|intend) to (?:buy|order|purchase|get one)\b|"
    r"\bno plans to (?:buy|order|build)\b|\bnot (?:buying|ordering)\b|"
    r"\bi'?d (?:buy|love|take|grab)\b[^.;!?]{0,30}\bbut\b|"
    r"不想买|没想买|不打算买|没打算买|不是求购|不是想买|不需要买|没打算买|不准备买"
)


# 明确意图门槛：模型判为实体求购类时，文本中须出现明确的交易线索词（组内任一类），否则视为模糊项降级。
_INTENT_CUES = {
    "buy": re.compile(
        r"\b(?:buy|buying|bought|order|ordering|ordered|purchase|pay|paying|paid|sell|selling|sale|sold|take|ship|"
        r"shipping|shipped|money|checkout|stock|get|got|pick(?:ed|s)?|have|come back|in for)\b|"
        r"求购|收一个|收购|买|有卖|下单|付款|入手|想要|我要|搞一个|要一个"
    ),
    "shortage": re.compile(
        r"\b(?:stock|restock|restocking|sold out|available|unavailable|discontinued|backorder|waiting list|"
        r"waiting|drop|batch|arrive|coming)\b|补货|到货|现货|缺货|断货|库存|有货|没货|无货|货呢"
    ),
    "quote": re.compile(
        r"\b(?:quote|quotation|quoted|price|pricing|priced|cost|costs|charge|charging|damage|invoice|moq|"
        r"discount|discounts|freight|delivery|lead time|unit)\b|报价|报个价|报.*价|询价|询个价|单价|多少钱|出厂价|交期|货期|含税|运费"
    ),
    "custom": re.compile(
        r"\b(?:custom|customised|customized|customisation|customization|bespoke|commission|personalised|"
        r"personalized|made to order|made to measure|to order|one off|one-off|oem|logo|engraved|engraving|"
        r"make|makes|made|build|built|fit|sized)\b|"
        r"定制|定做|非标|按.*(?:做|加工)|印.*(?:logo|标)|带.*标|代工|OEM"
    ),
}


def _meets_intent_gate(display: str, kind: str) -> bool:
    """文本中出现组内任一实体类的明确交易线索词，即视为达到明确意图门槛。

    按组判断：模型把询价句判成其他实体类属于组内错类，不应被门槛挡掉。
    """
    return any(_INTENT_CUES[cue_kind].search(display) for cue_kind in ENTITY_KINDS)


_CJK_DEMAND_RE = re.compile(r"求购|我(?:想|要|需|收|买)|我要|急用|急需|有卖的吗|谁出|想买|想采购|想拿|想入|想搞|求链接|求个|(?:我|我们)需要")
_PREFERENCE_RE = re.compile(r"\bprefer (?:buying|making|to buy|to make)\b")

# —— 通用语义规则 ——
# 按句切分并保留句末标点。
_SENTENCE_RE = re.compile(r"[^.!?;:，。！？；：\n]+[.!?;:，。！？；：]?")
# 句首疑问开头词。只认句首和问号，句中的间接问句（if you can, I would…）不算询问。
_INQUIRY_OPENER_RE = re.compile(
    r"^(?:any (?:chance|idea)|could (?:you|i|we)|would (?:you|i|these|it)|can (?:you|i|we)|do you|"
    r"does (?:this|it)|is (?:this|it|there)|are (?:these|they|there|any)|have you|has anyone|where (?:can|could|do|did|would|'d|'s)|"
    r"what'?s (?:the )?(?:price|cost|damage)|how much (?:for|would|is|are|do|does)|when (?:will|is|are|do|does)|"
    r"will (?:these|there|you)|looking (?:for|to)|still no restock)|"
    r"^(?:请问|求|请|麻烦|我要|我想|想要|找你们|找(?:师傅|厂家|工厂)|能不能|有没有|哪|多少|什么时候|谁|可以|能做|能帮|能按|这个)"
)
_INQUIRY_ZH_RE = re.compile("吗|呢|能否|可不可以")
# 不带问号也表达购买意向的标记：条件式意向，或指向博主产品的购买陈述。
_CONDITIONAL_INTENT_RE = re.compile(
    r"\bif you ever\b|\bi'?d (?:buy|take|grab|love one|love one)\b|\bi'?m in for\b|\bcount me in\b|\bput me down\b|"
    r"\bready to order\b|\bhappy to pay\b|\bname your price\b|\bi'?ll (?:take(?! (?:it|that)\b)|buy|grab|get|pick)\b|please (?:make|restock|bring)|"
    r"求购|求补货|我想买|我要买|想要一个|我要一个|我出|买单"
)
# 购买陈述：只有购买对象是指示性指代（one、mine、this、数字）或来自博主店铺时，才是对本产品的需求。
# “bought a table saw”“bought a set of microjig clamps” 指名了别的商品，不算。
_PURCHASE_STATEMENT_RE = re.compile(
    r"\b(?:bought|ordered|paid for|paid|purchase[ds]?|pick(?:ed)? (?:up )?(?:\S+ ){0,2}up)\b[^.;!?]{0,14}"
    r"\b(?:one|two|three|four|five|\d+|mine|this|these|it|them|the same|another|a (?:set|pair|couple|kit|copy)(?! of ))\b|"
    r"\b(?:from|through|on) your (?:site|store|shop|page)\b|已下单|已拍|已经买了|刚下单"
)
# 类别专属的交易线索词。组内共用一个词表会把询价句和定制句混在一起，所以按类分列。
_CLASS_CUES = {
    "buy": re.compile(
        r"for sale|on sale|\bbuy(?:ing)?\b|\bbought\b|\border(?:ed|ing)?\b|\btake my money\b|\bcheckout\b|"
        r"ship(?:ped|ping)? to|where (?:can|could|do|did) (?:i|we) (?:get|buy)|哪里.{0,8}(?:卖|买)|有代理|采购|收货|\bin for (?:one|two|a)\b|\bpaid\b|pick(?:ed|s)? (?:up )?(?:\S+ ){0,2}up|\btake (?:one|two|three|four|five|\d+|a |an |the |mine|these|them)\b|"
        r"求购|收一个|收购|出让|我出|买单|买|下单|付款|入手"
    ),
    "shortage": re.compile(
        r"in stock|out of stock|\bstock\b|restock|back ?order|sold out|zero left|will there be more|next batch|\bbatch\b|"
        r"discontinued|waiting list|please make (?:more|enough)|more of these|(?:expect|making|any) more|more coming|"
        r"\bspare\b|\breserve\b|卖光|下一批|"
        r"补货|到货|现货|缺货|断货|库存|有货|没货|无货|货呢"
    ),
    "quote": re.compile(
        r"quote|quotation|\bprice\b|pricing|\bcost\b|your rate|\b(?:fob|cif|ddp|exw)\b|\b(?:units|pcs|pieces)\b|\bcharge\b|charging|discount|invoice|\bmoq\b|freight|lead time|"
        r"how much (?:for|would|is|are|do|does)|报价|报个价|报.{0,3}价|单价|多少钱|出厂价|交期|货期|含税|运费|询价|批发价"
    ),
    "custom": re.compile(
        r"custom|bespoke|commission|personalis|personaliz|made to (?:order|measure)|to fit|\btailor\b|\badapt\b|\bfit my\b|swapped|\bsized\b|"
        r"\btaller\b|\bshorter\b|\bwider\b|\b(?:build|make) (?:me )?(?:a |an |one )?[\w-]+ version|version for me|"
        r"\d+\s?(?:mm|cm)\b[^.?!]{0,20}\b(?:instead|rather|tall|wide|long)|"
        r"定制|定做|非标|按.{0,12}(?:做|加工)|做成|带丝印|尺寸(?:要改|按)|印.{0,6}(?:logo|标)"
    ),
}
# 第一人称 DIY 子句：第一人称作主语，后接制作、实验类动词；或明确的打算做。第二人称请求（could you build）不匹配。
_DIY_EN_RE = re.compile(
    r"\b(?:i|we)\s?(?:'(?:ve|m|d|ll)\s+)?(?:(?:just|also|already|often|usually|always|previously|finally|actually|have|am|"
    r"would|will|should|gotta|gonna|been|be|to|def)\s+)*"
    r"(?:made|make(?! sure| up| it| sense| no| do| my| a| an| the)\b|making|built|build|building|put together|cut|experiment\w*|tinker\w*|"
    r"having a go|starting)\b|"
    r"\b(?:i\s?(?:'m going to|am going to|'m gonna|should|have to|need to|want to|plan to|'d love to|would love to|must)|"
    r"gotta)\s+(?:be\s+)?(?:make|build|put together|have a go|try|add one)\b"
)
# 中文 DIY 子句要求带量词宾语：“做了一个”算，“做了十年木工”不算。
_DIY_ZH_RE = re.compile(r"(?:我|自己)[^。！？，\n]{0,10}(?:做了[一两二三四几半]?[个条只块张套件]|做一个|动手做|照着|打算做|拼了|改了一版|必须做)")
# 图纸请求：既有请求标记，又有图纸或文件对象。只提到图纸而不请求，不算。
_DIGITAL_REQUEST_RE = re.compile(
    r"\?|？|\b(?:where|anywhere|anyplace)\b|"
    r"\b(?:can|could|would|will|do|does|did) (?:i|you|there|these|this|it|they|any)\b|\b(?:have|has) (?:you|i)\b|"
    r"\b(?:is|are|there) (?:there|these|this|it|they|any|plans?|drawings?|files?)\b|"
    r"\bi ?(?:'d|would|happily|really|just|joined|paid|want|need|love)\b|\bwould love\b|\bi'?m in\b|"
    r"\bi'?ll (?:grab|buy|take|get|pick)\b|\bdownload\b|can'?t (?:find|locate|download)|"
    r"\b(?:link|plans?)\b[^.!?]{0,30}\bplease\b|"
    r"please (?:share|send|upload|post|put)|(?<!需)(?<!要)求|想要|要一份|吗|发我|发一份|在哪|哪能|有没有|下载|买|分享|给我一份"
)

def _has_first_person_demand(display: str) -> bool:
    """同一句里既有第一人称代词又有求购动词；中文求购句本身即第一人称。"""
    if _CJK_DEMAND_RE.search(display):
        return True
    return any(
        _FIRST_PERSON_RE.search(piece) and _DEMAND_VERB_RE.search(piece)
        for piece in _SENTENCE_BREAK_RE.split(display)
    )


def _load_samples(path: Path) -> list[tuple[str, str]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    samples = [(str(s[0]), s[1]) for s in data["samples"]]
    bad = [k for _, k in samples if k not in KINDS]
    if bad:
        raise ValueError(f"语料含未知类别：{sorted(set(bad))}")
    return samples


def normalize(text: str) -> str:
    # 弯引号归一为直引号，否则 I’d、don’t 匹配不上 i'd、n't。
    return unicodedata.normalize("NFKC", str(text)).replace("\u2019", "'").replace("\u2018", "'").lower().strip()


# 英文停用词：仅用于证据展示时过滤虚词，不参与特征过滤（去停用词方案经实测否定了）。
_STOPWORDS = frozenset(
    "i a an the you your to for of is are can could would will do does did it its this that in on my me one ones "
    "and or with if any there here what where how when who s t d ll m ve re just".split()
)


def _english_run(run: str) -> list[str]:
    tokens: list[str] = []
    for piece in _SENTENCE_BREAK_RE.split(run):
        negation_left = 0
        for word in _EN_TOKEN_RE.findall(piece):
            if word.endswith("n't"):
                word = "not"
            if word in _EN_NEGATORS:
                negation_left = 3
                tokens.append(word)
                continue
            if negation_left:
                tokens.append("not_" + word)
                negation_left -= 1
            else:
                tokens.append(word)
    return tokens


def _cjk_run(run: str) -> list[str]:
    tokens = list(run)
    tokens += [run[i : i + 2] for i in range(len(run) - 1)]
    tokens += ["neg_" + n for n in _CJK_NEG_RE.findall(run)]
    return tokens


def extract_features(text: str) -> list[str]:
    """返回词元列表。英文词去停用词、带否定前缀；中文含单字、相邻二元组和否定标记；URL 归一为 urltoken。"""
    lowered = _URL_RE.sub(" urltoken ", normalize(text))
    tokens: list[str] = []
    pos = 0
    for match in _CJK_RUN_RE.finditer(lowered):
        tokens += _english_run(lowered[pos : match.start()])
        tokens += _cjk_run(match.group())
        pos = match.end()
    tokens += _english_run(lowered[pos:])
    return tokens


def _display_text(text: str) -> str:
    return " ".join(_URL_RE.sub("urltoken", normalize(text)).split())


class _NaiveBayes:
    """多项朴素贝叶斯。类先验取均匀，避免训练类别数量影响结果。"""

    def __init__(self, samples: list[tuple[str, str]]):
        self.class_token_counts = {k: {} for k in KINDS}
        self.class_total = {k: 0 for k in KINDS}
        vocab: set[str] = set()
        for text, kind in samples:
            for token in extract_features(text):
                vocab.add(token)
                counts = self.class_token_counts[kind]
                counts[token] = counts.get(token, 0) + 1
                self.class_total[kind] += 1
        self.vocabulary_size = len(vocab)
        self._log_likelihood = {}
        self._log_default = {}
        for k in KINDS:
            counts = self.class_token_counts[k]
            denom = self.class_total[k] + _ALPHA * (len(vocab) + 1)
            self._log_likelihood[k] = {t: math.log((c + _ALPHA) / denom) for t, c in counts.items()}
            self._log_default[k] = math.log(_ALPHA / denom)

    def posteriors(self, tokens: list[str]) -> dict[str, float]:
        """返回各类后验概率，和为 1。"""
        scores = {}
        for k in KINDS:
            likelihood = self._log_likelihood[k]
            default = self._log_default[k]
            scores[k] = sum(likelihood.get(t, default) for t in tokens) - math.log(len(KINDS))
        peak = max(scores.values())
        exps = {k: math.exp(v - peak) for k, v in scores.items()}
        total = sum(exps.values())
        return {k: v / total for k, v in exps.items()}

    def top_tokens(self, tokens: list[str], kind: str, limit: int = 3) -> list[str]:
        """对指定类别贡献最大的已出现词元。"""
        likelihood = self._log_likelihood[kind]
        default = self._log_default[kind]
        ranked = sorted(set(tokens), key=lambda t: (-(likelihood.get(t, default) - default), t))
        return ranked[:limit]


_MODEL: _NaiveBayes | None = None
_VERSION: str | None = None


def model() -> _NaiveBayes:
    """返回按当前语料重建的模型实例。"""
    global _MODEL
    if _MODEL is None:
        _MODEL = _NaiveBayes(_load_samples(TRAIN_PATH))
    return _MODEL


def version() -> str:
    """模型版本：名称加训练语料与规则参数的指纹。任一变化则版本变化。"""
    global _VERSION
    if _VERSION is None:
        payload = {
            "train_sha256": hashlib.sha256(TRAIN_PATH.read_bytes()).hexdigest(),
            "alpha": _ALPHA,
            "features": "en-word+negation,cjk-char1-2+negation,url-token",
            "rules": [
                _SARCASM_RE.pattern,
                _SELLER_RE.pattern,
                _THIRD_PARTY_CUE_RE.pattern,
                _FIRST_PERSON_RE.pattern,
                _DEMAND_VERB_RE.pattern,
                _DIGITAL_OBJECT_RE.pattern,
                "abstain_to_other_below_low_confidence",
                _INQUIRY_OPENER_RE.pattern,
                _INQUIRY_ZH_RE.pattern,
                _CONDITIONAL_INTENT_RE.pattern,
                _PURCHASE_STATEMENT_RE.pattern,
                _DIGITAL_REQUEST_RE.pattern,
                _DIY_EN_RE.pattern,
                _DIY_SUBJECTLESS_RE.pattern,
                _DIY_ZH_RE.pattern,
                _PREFERENCE_RE.pattern,
                "seller_rule_skips_questions",
            ]
            + [c.pattern for c in _CLASS_CUES.values()] + [
                "explicit_intent_gate:" + "|".join(k + "=" + _INTENT_CUES[k].pattern for k in ENTITY_KINDS),
                _NEGATED_DEMAND_RE.pattern,
            ],
            "low_confidence": _LOW_CONFIDENCE,
            "rule_confidence": _RULE_CONFIDENCE,
        }
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
        _VERSION = "intent-mnb-1+" + digest[:12]
    return _VERSION


def _parse_context(context: str) -> tuple[set[str], str]:
    flags: set[str] = set()
    parent = ""
    for part in re.split(r"[;\n]", str(context or "")):
        part = part.strip()
        if not part:
            continue
        if part.lower().startswith("parent="):
            parent = part[7:].strip()
        else:
            flags.update(p for p in re.split(r"[\s,]+", part) if p)
    return flags, parent


def _is_short(lowered: str) -> bool:
    cjk_chars = sum(len(m.group()) for m in _CJK_RUN_RE.finditer(lowered))
    return len(_EN_TOKEN_RE.findall(lowered)) <= 5 and cjk_chars <= 6


def _excerpt(display: str, cue: str, width: int = 40) -> str:
    """取命中片段在文本中的位置附近的原文。短片段向两侧各带约 8 个字符。"""
    pos = display.find(cue)
    if pos < 0:
        return cue
    pad = width // 5 if len(cue) < 4 else width // 3
    start = max(0, pos - pad)
    end = min(len(display), pos + len(cue) + pad)
    return display[start:end].strip()


def _rule_hit(display: str) -> tuple[str, str] | None:
    """返回 (规则名, 命中片段)；未命中返回 None。"""
    first_person = _has_first_person_demand(display)
    for name, pattern in (("否定", _NEGATED_DEMAND_RE), ("反讽", _SARCASM_RE), ("偏好陈述", _PREFERENCE_RE)):
        match = pattern.search(display)
        if match:
            return name, match.group()
    if not first_person:
        for name, pattern in (("卖家供货", _SELLER_RE), ("第三方商品", _THIRD_PARTY_CUE_RE)):
            # 供货陈述是陈述句。“…are these for sale?” 是在问能不能买，不能当成卖家帖。
            match = None
            for sentence in _SENTENCE_RE.findall(display):
                found = pattern.search(sentence)
                if found and not _is_question(sentence):
                    match = found
                    break
            if match:
                return name, match.group()
    return None


def _is_question(sentence: str) -> bool:
    """问句：以问号结尾，或句首是疑问开头词，或含中文疑问语气词。"""
    stripped = sentence.strip()
    return (
        stripped.endswith(("?", "？"))
        or bool(_INQUIRY_OPENER_RE.search(stripped))
        or bool(_INQUIRY_ZH_RE.search(stripped))
    )


# 英文评论常省略主语：“Been tinkering with the same idea”“Gonna make myself one”。
# 只认句首的进行体、完成体和 going to；句首的原形（Build one for…）是对别人的请求，不算。
_DIY_SUBJECTLESS_RE = re.compile(
    r"^\s*(?:been|gonna|making|made|built|building|starting|started|experimenting|tinkering|put together|having a go)\b"
)


def _diy_clause(display: str) -> str:
    """返回命中的第一人称 DIY 子句；没有则返回空串。问句里的“能帮我做一个吗”是请求，不算。"""
    for sentence in _SENTENCE_RE.findall(display):
        if _is_question(sentence):
            continue
        match = _DIY_EN_RE.search(sentence) or _DIY_ZH_RE.search(sentence) or _DIY_SUBJECTLESS_RE.search(sentence)
        if match:
            return match.group()
    return ""


def _is_digital_request(display: str) -> bool:
    return bool(_DIGITAL_OBJECT_RE.search(display)) and bool(_DIGITAL_REQUEST_RE.search(display))


def _inquiry_fallback(display: str, posteriors: dict[str, float]) -> str:
    """意向询问的回退，没有则返回空串。

    两种情形：问句里出现某一类的专属线索词（线索词须与问句同句）；或不带问号但表达了购买意向
    （条件式意向，或指向博主产品的购买陈述）。多个类别命中时取模型后验最高的那一类。
    """
    matched: set[str] = set()
    for sentence in _SENTENCE_RE.findall(display):
        if _is_question(sentence):
            entity_here = [k for k in ENTITY_KINDS if _CLASS_CUES[k].search(sentence)]
            matched.update(entity_here)
            # 图纸只是附带提及（询价、定制时“图纸见附件”）时不判 digital。
            if _DIGITAL_OBJECT_RE.search(sentence) and not entity_here:
                matched.add("digital")
    if _CONDITIONAL_INTENT_RE.search(display) or _PURCHASE_STATEMENT_RE.search(display):
        entity_here = [k for k in ENTITY_KINDS if _CLASS_CUES[k].search(display)]
        matched.update(entity_here)
        # 条件式购买意向（count me in、put me down、I'd buy…）本身表达的是想买。
        if not matched and _CONDITIONAL_INTENT_RE.search(display):
            matched.add("buy")
    if _is_digital_request(display) and not any(k in matched for k in ENTITY_KINDS):
        matched.add("digital")
    return max(matched, key=lambda k: (posteriors[k], k)) if matched else ""


def classify(text: str, *, context: str = "") -> dict:
    """对一条评论或原帖分类。返回固定键 kind、evidence、confidence、reason、version。

    confidence 为 0 到 1 的数值：模型判定取后验概率，规则改判取固定值 0.75。
    其余四个值均为字符串。
    """
    display = _display_text(text)
    flags, parent = _parse_context(context)
    nb = model()
    tokens = extract_features(text)
    with_parent = bool(parent) and _is_short(display)
    if with_parent:
        tokens = tokens + extract_features(parent)
    posteriors = nb.posteriors(tokens)
    kind = model_kind = max(posteriors, key=posteriors.get)
    confidence = posteriors[kind]
    ranked = sorted(posteriors.items(), key=lambda kv: (-kv[1], kv[0]))
    runner_up, runner_up_p = ranked[1]
    notes: list[str] = []
    rule_name = rule_cue = ""

    first_person = _has_first_person_demand(display)
    if flags & {"creator", "seller"} and not first_person:
        kind, confidence = "other", _RULE_CONFIDENCE
        rule_name = "博主自述" if "creator" in flags else "卖家身份"
        notes.append(f"上下文规则「{rule_name}」：发言者是供给方，文本无第一人称求购线索，判为 other")
    else:
        hit = _rule_hit(display)
        if hit:
            rule_name, rule_cue = hit
            if rule_name == "偏好陈述":
                kind, confidence = "other", _RULE_CONFIDENCE
                notes.append("偏好陈述不是求购，判为 other")
            elif rule_name == "否定":
                if kind in ENTITY_KINDS or kind == "digital":
                    kind, confidence = "other", _RULE_CONFIDENCE
                    notes.append("求购表达被否定，判为 other")
            else:
                kind, confidence = "other", _RULE_CONFIDENCE
                notes.append(f"命中{rule_name}规则，不构成买家需求，判为 other")
    diy_cue = ""
    if not rule_name:
        diy_cue = _diy_clause(display)
        if diy_cue and kind != "diy":
            kind, confidence = "diy", _RULE_CONFIDENCE
            rule_name, rule_cue = "DIY 子句", diy_cue
            notes.append(f"命中 DIY 子句规则：第一人称自述制作（「{diy_cue}」），判为 diy")
        elif kind == "diy" and diy_cue:
            notes.append(f"含第一人称 DIY 子句「{diy_cue.strip()}」")
        elif kind == "diy" and not diy_cue and confidence < _DIY_MODEL_MIN_CONFIDENCE:
            kind = "other"
            notes.append("模型判 diy，但没有第一人称 DIY 子句支撑且置信不高，判为 other")
    if kind == "digital" and not _is_digital_request(display):
        kind = "other"
        notes.append("提及图纸或文件但没有请求意图，判为 other")
    if kind in ENTITY_KINDS and rule_name != "否定":
        match = _DIGITAL_OBJECT_RE.search(display)
        # 图纸只是附带提及（询价、定制时“图纸见附件 / 图纸我有”）时，求购对象仍是实体件，不改判。
        if match and not (_CLASS_CUES["quote"].search(display) or _CLASS_CUES["custom"].search(display)):
            rule_name, rule_cue = "数字对象", match.group()
            notes.append(f"命中数字对象规则：求购对象是图纸或文件（「{match.group()}」），由 {kind} 改判 digital")
            kind = "digital"
    if kind in ENTITY_KINDS:
        voiced = _meets_intent_gate(display, kind)
        if not voiced:
            notes.append(f"未达明确意图门槛：模型判 {model_kind}，但文本里没有任何明确的交易线索词，模糊项降级为 other")
            kind = "other"
    if kind == "digital" and not _is_digital_request(display):
        kind = "other"
        notes.append("提及图纸或文件但没有请求意图，判为 other")
    if confidence < _LOW_CONFIDENCE:
        # 弃判只针对实体求购类：与门槛一起控制实体误报。图纸、DIY 保留模型判定，仅标注不确定性。
        if kind in ENTITY_KINDS:
            kind = "other"
            notes.append(f"后验 {confidence:.2f} 低于 {_LOW_CONFIDENCE}，不确定性高，不产出实体候选，需人工核实")
        else:
            notes.append(f"后验 {confidence:.2f} 低于 {_LOW_CONFIDENCE}，不确定性高，需人工核实")
    if kind == "other" and not rule_name:
        fallback = _inquiry_fallback(display, posteriors)
        if fallback:
            kind, confidence = fallback, _RULE_CONFIDENCE
            rule_name = "意向询问"
            notes.append(f"命中意向询问规则：问句或购买陈述里带有 {fallback} 的专属线索词，判为 {fallback}")
    if flags & {"creator", "seller"} and first_person:
        notes.append("发言者标记为供给方，但文本含第一人称求购线索，按文本判定")
    if "member_plans" in flags and kind == "digital":
        notes.append("上下文：已知博主已有会员图纸，供给已存在，是否排除交价值筛选")

    cues = [c for c in nb.top_tokens(tokens, kind, limit=6) if not c.startswith("not_") and c not in _STOPWORDS]
    cues = cues[:3] or ["（无有效词元）"]
    excerpts: list[str] = []
    for cue in cues:
        if cue not in display:
            cue = cue[4:] if cue.startswith("not_") else cue
        excerpt = _excerpt(display, cue)
        if excerpt not in excerpts:
            excerpts.append(excerpt)
    evidence = "模型特征：" + "、".join(f"「{e}」" for e in excerpts)
    if rule_cue:
        evidence += f"｜规则「{rule_name}」命中：「{_excerpt(display, rule_cue)}」"
    reason_bits = [
        f"模型：{MODEL_NAME}",
        f"模型判定 {model_kind}（后验 {posteriors[model_kind]:.2f}），"
        f"次优 {runner_up}（{runner_up_p:.2f}）；最终 {kind}（置信 {confidence:.2f}）",
    ]
    if with_parent:
        reason_bits.append("文本过短，已并入被回复原文的特征")
    return {
        "kind": kind,
        "evidence": evidence,
        "confidence": round(min(max(confidence, 0.0), 1.0), 4),
        "reason": "；".join(reason_bits + notes),
        "version": version(),
    }


def _pr(truth: list[str], pred: list[str], kinds: tuple[str, ...]) -> tuple[float | None, float | None]:
    """kinds 作为一组的精确率和召回率。组内错类（如 buy 判成 quote）算命中。"""
    predicted = [p in kinds for p in pred]
    actual = [t in kinds for t in truth]
    tp = sum(1 for a, p in zip(actual, predicted) if a and p)
    precision = tp / sum(predicted) if any(predicted) else None
    recall = tp / sum(actual) if any(actual) else None
    return precision, recall


def evaluate(samples: list[tuple[str, str]], *, contexts: list[str] | None = None) -> dict:
    """在标注样本上评估。返回逐类与实体组合计指标、混淆矩阵和误判清单。"""
    contexts = contexts or [""] * len(samples)
    truth = [k for _, k in samples]
    pred = [classify(t, context=c)["kind"] for (t, _), c in zip(samples, contexts)]
    confusion = {t: {p: sum(1 for a, b in zip(truth, pred) if a == t and b == p) for p in KINDS} for t in KINDS}
    per_kind = {}
    for kind in KINDS:
        precision, recall = _pr(truth, pred, (kind,))
        per_kind[kind] = {"support": truth.count(kind), "precision": precision, "recall": recall}
    entity_precision, entity_recall = _pr(truth, pred, ENTITY_KINDS)
    strict_tp = sum(1 for a, b in zip(truth, pred) if a == b)
    return {
        "version": version(),
        "n": len(samples),
        "accuracy": strict_tp / len(samples) if samples else None,
        "entity_group": {
            "kinds": list(ENTITY_KINDS),
            "support": sum(1 for t in truth if t in ENTITY_KINDS),
            "precision": entity_precision,
            "recall": entity_recall,
        },
        "per_kind": per_kind,
        "confusion": confusion,
        "misjudged": [
            {"text": t, "label": a, "pred": b, "confidence": classify(t, context=c)["confidence"]}
            for (t, a), b, c in zip(samples, pred, contexts)
            if a != b
        ],
    }


def _round_values(value):
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, dict):
        return {k: _round_values(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_round_values(v) for v in value]
    return value


def evaluate_holdout(path: Path = HOLDOUT_PATH) -> dict:
    """在留出集上评估，并校验条数与训练集无交集。"""
    samples = _load_samples(path)
    train_texts = {normalize(t) for t, _ in _load_samples(TRAIN_PATH)}
    overlaps = [t for t, _ in samples if normalize(t) in train_texts]
    if len(samples) < 30:
        raise ValueError(f"留出集不足 30 条：{len(samples)}")
    if overlaps:
        raise ValueError(f"留出集与训练集有 {len(overlaps)} 条交集")
    result = evaluate(samples)
    result.update({"holdout_path": str(path), "holdout_n": len(samples), "overlap_with_train": overlaps})
    return _round_values(result)


def _format_report(report: dict) -> str:
    entity = report["entity_group"]
    lines = [
        f"版本 {report['version']}",
        f"样本 {report['n']}，整体准确率 {report['accuracy']:.3f}",
        "实体求购类（buy/shortage/quote/custom 合计，支持 {support}）：精确率 {precision}，召回率 {recall}".format(
            support=entity["support"],
            precision="None" if entity["precision"] is None else f"{entity['precision']:.3f}",
            recall="None" if entity["recall"] is None else f"{entity['recall']:.3f}",
        ),
        "逐类：",
    ]
    for kind, m in report["per_kind"].items():
        fmt = lambda v: "None" if v is None else f"{v:.3f}"
        lines.append(
            f"  {kind:9s} 支持 {m['support']:3d}  精确率 {fmt(m['precision'])}  召回率 {fmt(m['recall'])}"
        )
    lines.append("混淆矩阵（行=标注，列=预测）：")
    lines.append("          " + " ".join(f"{k[:6]:>6s}" for k in KINDS))
    for t in KINDS:
        lines.append(f"  {t:8s} " + " ".join(f"{report['confusion'][t][p]:>6d}" for p in KINDS))
    lines.append(f"误判 {len(report['misjudged'])} 条：")
    for row in report["misjudged"]:
        lines.append(
            f"  [{row['label']}→{row['pred']}] 置信 {row['confidence']:.2f} {row['text'][:110]}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """命令行：评估留出集，可写入 JSON 报告。"""
    parser = argparse.ArgumentParser(description="本地需求识别评估")
    parser.add_argument("--holdout", default=str(HOLDOUT_PATH))
    parser.add_argument("--json-out", default="")
    args = parser.parse_args(argv)
    report = evaluate_holdout(Path(args.holdout))
    text = _format_report(report)
    print(text)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    entity = report["entity_group"]
    ok = (entity["precision"] or 0) >= 0.9 and (entity["recall"] or 0) >= 0.75
    print("目标 精确率≥0.90 且 召回率≥0.75：", "达到" if ok else "未达到")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
