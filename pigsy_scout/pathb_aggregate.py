"""路径 B · P1 跨视频需求聚合（A2 / A3 / A5）。

把同一 Scout 下各次运行的 P0 评论候选按产品、用途、规格归组，每次读取现算：

- 只读 `pathb_analyses` 与评论原始表，不写单条需求、不改任何漏斗分母。
- 一条证据 = (video_id, comment_id)。同一评论在不同运行、不同命中词或重跑中重复出现只算一条（转载/重跑不虚增）。
- 独立表达者按评论原始表的作者频道 ID 计数；只有显示名的单列（同名不保证同人），身份未知的单列，不计入独立人数。
- 每条候选先按来源**当前**授权与保留期限复核：撤权或过期的候选不进入聚合，因此结果会随复核自动重算。
- 人工拆分/改组保存为覆盖记录（带理由与操作人），下次计算时生效；可恢复自动归组。
- 每条候选另判读意图（实体购买 / 自制 / 数字资料 / 非需求表达 / 未识别），只看评论本身，按子句给依据；
  没有明确表达就留在「未识别」，不靠上下文补成需求。
- 产品与用途标注依据来源：评论明确表达，或仅在对视频中的对象有需求表达时按视频标题推断；推断单独标注。
  视频标题取自该运行绑定的 YouTube 快照，快照到期或已清理时不推断。
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from . import pathb_analysis as analysis_mod
from datetime import datetime, timedelta, timezone

from . import ocds
from . import value_screen

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS pathb_demand_group_overrides (
    evidence_key     TEXT NOT NULL,
    scout_id         TEXT NOT NULL,
    data_class       TEXT NOT NULL DEFAULT 'operational',
    group_label      TEXT NOT NULL,
    reason           TEXT NOT NULL DEFAULT '',
    by               TEXT NOT NULL DEFAULT '',
    at               TEXT NOT NULL,
    auto_label       TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (scout_id, data_class, evidence_key)
);
CREATE INDEX IF NOT EXISTS idx_pathb_demand_group_overrides_scout
    ON pathb_demand_group_overrides (scout_id, group_label);

CREATE TABLE IF NOT EXISTS pathb_demand_group_lexicons (
    scout_id     TEXT PRIMARY KEY,
    lexicon_json TEXT NOT NULL,
    version      INTEGER NOT NULL,
    updated_at   TEXT NOT NULL,
    updated_by   TEXT NOT NULL DEFAULT ''
);
"""

FACETS = ("product", "use")
FACET_LABELS = {"product": "产品", "use": "用途"}
UNLABELED = "未识别"
UNKNOWN_IDENTITY = "unknown"
DATA_CLASSES = ("operational", "recorded", "simulated")
REPLAY_REASON = "纯回放模式（--replay）不展示真实缓存的评论原文"
ANONYMOUS_DISPLAY = "匿名用户"
MAX_LABEL_LENGTH = 60
MAX_REASON_LENGTH = 300
EXCERPT_LIMIT = 160
OVERRIDE_SPLIT = "split"
OVERRIDE_RESTORE = "restore"
OVERRIDE_ACTIONS = (OVERRIDE_SPLIT, OVERRIDE_RESTORE)
# 转载/复制识别：归一化后达到此长度的相同文本视为同一份表达
COPY_TEXT_MIN_LENGTH = 80

# 意图判读与依据来源
INTENT_PURCHASE = "purchase"
INTENT_DIY = "diy"
INTENT_DIGITAL = "digital"
INTENT_OTHER = "other"
INTENT_UNKNOWN = "unknown"
INTENTS = (INTENT_PURCHASE, INTENT_DIY, INTENT_DIGITAL, INTENT_OTHER, INTENT_UNKNOWN)
INTENT_LABELS = {
    INTENT_PURCHASE: "实体购买意图", INTENT_DIY: "自制意向", INTENT_DIGITAL: "数字资料请求",
    INTENT_OTHER: "非需求表达", INTENT_UNKNOWN: "未识别",
}
BASIS_COMMENT = "comment_explicit"
BASIS_CONTEXT = "video_context"
BASIS_NONE = "none"
BASIS_LABELS = {BASIS_COMMENT: "评论明确表达", BASIS_CONTEXT: "视频上下文推断", BASIS_NONE: "未识别"}
ALTERNATE_EXISTING = "已有商品或已持有"
ALTERNATE_MENTION = "提及但非需求对象"
ALTERNATE_LABELS = {ALTERNATE_EXISTING: "已有商品或已持有，不计为需求对象", ALTERNATE_MENTION: "提及但非需求对象"}
SIGNAL_EXCERPT_LIMIT = 90

_DIMENSION_RE = re.compile(r"\b(\d+(?:\.\d+)?(?:\s*/\s*\d+)?)\s*(mm|cm|m|in|inch|inches|\"|mil)\b", re.I)
_QUANTITY_RE = re.compile(r"\b(\d{1,5})\s*(?:of these|of them|of those|pcs|pieces|units|sets?|packs?|copies)\b", re.I)
_SET_OF_RE = re.compile(r"\bset of (\d{1,4})\b", re.I)

# 关键词按整词匹配：英文关键词不压在更长的单词里（jig 不命中 jigsaw），允许复数 s；中文关键词不受影响
_KEYWORD_EDGE = r"(?<![A-Za-z0-9_]){}(?![A-Za-z0-9_])"


def _keyword_pattern(word: str) -> re.Pattern:
    body = r"\s+".join(re.escape(part) for part in str(word).split())
    return re.compile(_KEYWORD_EDGE.format(body + "(?:s)?"), re.I)


# ---- 意图判读：全部针对评论文本的子句 ----
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[.!?;])\s+|\s*\n\s*")
_AUX = (
    "(?:really |definitely |def |finally |just |also |still |currently |now |am |be |been |will |have |to |gonna |"
    "going to |need to |want to |wanna |must |should |can |could |would |catch up with |ll |ve |m |'m |'ll |'ve |"
    "always wanted to |been meaning to |definitely going to )*"
)
_VERB = r"(?:mak(?:e|ing)|build(?:ing)?|creat(?:e|ing)|assembl(?:e|ing)|put together)"
_FIRST_PERSON = r"(?:i|im|i'm|i am|ive|i've|i will|i'll|id|i'd|i would)"
# 自制：第一人称 + 情态/副词 + 制作动词。单独的 make、need 等泛词不构成依据。
_DIY_RE = re.compile(rf"\b{_FIRST_PERSON} {_AUX}{_VERB}\b", re.I)
_DIY_LIST_RE = re.compile(r"\b(?:been (?:meaning|planning|wanting) to (?:make|build|create)|on my ['\"]?to[- ]make)\b", re.I)
_DIY_GO_RE = re.compile(r"\bi\b[^.!?;]{0,30}\bgo (?:make|build)\b", re.I)
# 实体购买：本人想买、愿付钱，或问博主是否出售/接单
_PURCHASE_RE = re.compile(
    r"\b(?:can (?:i|we) (?:pay|buy|purchase|order)|pay you|willing to pay|(?:i|i'd|i would|i will|i'll) "
    r"(?:like to |want to |love to |am interested in )?(?:buy|purchase|order)(?:ing)?|interested in (?:buying|purchasing|ordering)|"
    r"(?:do|does) you (?:do|take|accept|offer) commissions?|(?:do|does) you sell|(?:are|is) (?:these|they|this|it) "
    r"(?:for sale|available|sold)|(?<!not )for sale|where can (?:i|we) (?:buy|get|find)|how much (?:is|are|does|do|would|will)|"
    r"what(?:'s| is) the price|willing to buy|can (?:i|we) (?:buy|purchase|order) (?:one|this|it|these|them|a)|buying one)\b", re.I)
# 已有商品或已持有：推荐在售品、回顾过往购买、已持有的工具。命中时不判为购买，提及的品名不计为需求对象。
_EXISTING_RE = re.compile(
    r"\b(?:(?:i|ive|i've|i have|we) (?:just |already |recently )?(?:bought|purchased|ordered|got (?:this|that|one|the|a|an|mine|it|myself)|"
    r"picked (?:this|one|it) up)|easier to buy|instead of (?:buying|building|making)|impulse buy|(?:makes|sells) a|highly recommend(?:ed)?|"
    r"recommend (?:anyone|it|this|them)|can'?t justify|don'?t (?:buy|need to buy)|not even think about|(?:use|using) my)\b", re.I)
# 数字资料：切割清单、图纸、尺寸、教程
_DIGITAL_RE = re.compile(r"\b(?:cut list|plans?|dimensions?|measurements?|templates?|tutorials?|tut|pdf)\b", re.I)
_DIGITAL_ASK_RE = re.compile(r"\b(?:have|get|send|share|post|link|need|good to have|any chance|can (?:i|you|u)|where|how to)\b", re.I)
# 请博主制作某物：内容点播还是求实物不明，归非需求表达并保留不确定项
_CREATOR_REQUEST_RE = re.compile(r"\b(?:please|pls|plz|pl[s]+|can (?:you|u)|could you|would you)\b[^.!?;]{0,20}\bmake\b", re.I)
_JOKING_RE = re.compile(r"\b(?:lol|lmao|haha+|jk|just kidding)\b|[😂🤣😆😅😉😋]", re.I)
# 制作/购买动词后的宾语：代词（this/one/it…）说明对象指代视频中的东西
_OBJECT_RE = re.compile(
    rf"\b(?:{_VERB}|buy(?:ing)?|purchas(?:e|ing)|order(?:ing)?)\s+(?:me\s+)?(?:an? |the |my |one of |some of |a few of |up )*"
    r"(?:\b(this|that|these|those|it|one|them|something)\b)?\s*([^.!?;]{0,40})", re.I)
# 宾语片段到第一个从属连词/介词为止：「make this as soon as I use my table saw」的宾语是 this，不是台锯
_OBJECT_CUT_RE = re.compile(
    r"\b(?:as|when|if|so|then|before|after|until|because|and|but|or|to|for|with|on|in|at|of|first|next|right|right now|now)\b", re.I)
# 评论发布超过这个天数时，购买意图带「发布已久」不确定项
PURCHASE_STALE_DAYS = 180


class AggregateError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def now_iso() -> str:
    return ocds.format_utc(datetime.now(timezone.utc).replace(microsecond=0))


MAX_RECENT_DAYS = 3650
RECENT_CHOICES = ((0, "发布时间不限"), (30, "近 30 天"), (90, "近 90 天"), (180, "近 180 天"))


def in_recent_window(published_at: str, collected_at: str, days: int) -> bool:
    """评论发布时间是否落在「采集时刻向前 days 天」之内，两端都算在内。

    发布时间或采集时间缺失、无法解析时返回 False：缺时间的证据不冒充近期。
    """

    if not published_at or not collected_at or days <= 0:
        return False
    try:
        published = datetime.fromisoformat(str(published_at).replace("Z", "+00:00"))
        collected = datetime.fromisoformat(str(collected_at).replace("Z", "+00:00"))
    except ValueError:
        return False
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    if collected.tzinfo is None:
        collected = collected.replace(tzinfo=timezone.utc)
    start = collected - timedelta(days=days)
    return start <= published <= collected


def evidence_key(video_id: str, comment_id: str) -> str:
    return hashlib.sha256(f"{video_id}|{comment_id}".encode("utf-8")).hexdigest()[:24]


def empty_lexicon() -> dict:
    return {"product": {}, "use": {}, "version": 0}


def parse_lexicon_text(text: str) -> dict[str, list[str]]:
    """每行「标签: 关键词, 关键词」；标签与关键词去空白，关键词按首次出现去重（大小写不敏感）。"""

    out: dict[str, list[str]] = {}
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        label, sep, words = line.partition(":")
        if not sep:
            label, sep, words = line.partition("：")
        label = label.strip()
        if not sep or not label:
            raise AggregateError(f"词表行格式无效（应为「标签: 关键词, 关键词」）：{line[:60]}")
        if len(label) > MAX_LABEL_LENGTH:
            raise AggregateError(f"标签「{label[:30]}…」长度不能超过 {MAX_LABEL_LENGTH} 字符")
        seen: set[str] = set()
        keywords: list[str] = []
        for word in re.split(r"[,，;；]+", words):
            word = word.strip()
            if not word:
                continue
            if len(word) > 40:
                raise AggregateError(f"关键词「{word[:20]}…」长度不能超过 40 字符")
            if word.casefold() not in seen:
                seen.add(word.casefold())
                keywords.append(word)
        if keywords:
            # 同一标签出现在多行时合并关键词
            merged = out.setdefault(label, [])
            known = {w.casefold() for w in merged}
            merged.extend(w for w in keywords if not (w.casefold() in known or known.add(w.casefold())))
    if len(out) > 40:
        raise AggregateError(f"每类标签最多 40 个（当前 {len(out)} 个）")
    return out


def lexicon_to_text(facet: dict) -> str:
    return "\n".join(f"{label}: {', '.join(words)}" for label, words in facet.items())


def match_facet(text: str, facet: dict) -> tuple[str, list[str]]:
    """返回首个命中的标签及命中的全部关键词；未命中为「未识别」。关键词按整词匹配，子串不算（jig 不命中 jigsaw）。"""

    matched: list[str] = []
    label = UNLABELED
    for candidate, words in facet.items():
        for word in words:
            if _keyword_pattern(word).search(text or ""):
                if label == UNLABELED:
                    label = candidate
                if word not in matched:
                    matched.append(word)
    return label, matched


def best_facet(text: str, facet: dict) -> tuple[str, list[str]]:
    """同 match_facet，但多个标签命中时取关键词最长的那个（细条切割夹具优先于木工夹具）。"""

    hits = [(len(str(w).replace(" ", "")), i, label, str(w))
            for i, (label, words) in enumerate(facet.items()) for w in words if _keyword_pattern(w).search(text or "")]
    if not hits:
        return UNLABELED, []
    hits.sort(key=lambda h: (-h[0], h[1]))
    best = hits[0]
    return best[2], [w for _, _, label, w in sorted(hits, key=lambda h: (h[1], h[3])) if label == best[2]]


def split_clauses(text: str) -> list[str]:
    # 评论里的弯引号（I’m、I’ll）按直引号处理
    return [c.strip() for c in _CLAUSE_SPLIT_RE.split(str(text or "").replace("\u2019", "'")) if c and c.strip()]


def _excerpt(text: str) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= SIGNAL_EXCERPT_LIMIT else text[:SIGNAL_EXCERPT_LIMIT - 1] + "…"


def read_clauses(text: str) -> list[dict]:
    """把评论拆成子句，逐句标出意图规则、是否提及已有商品、制作/购买动词的宾语。"""

    clauses = []
    for index, raw in enumerate(split_clauses(text)):
        rules = []
        if _DIY_RE.search(raw) or _DIY_LIST_RE.search(raw) or _DIY_GO_RE.search(raw):
            rules.append(INTENT_DIY)
        if _PURCHASE_RE.search(raw):
            rules.append(INTENT_PURCHASE)
        if _DIGITAL_RE.search(raw) and _DIGITAL_ASK_RE.search(raw):
            rules.append(INTENT_DIGITAL)
        if _CREATOR_REQUEST_RE.search(raw):
            rules.append("creator_request")
        existing = bool(_EXISTING_RE.search(raw))
        # 同一句里说「买 X 更省事」「与其买」是在推荐在售品，不是本人要买
        if existing and INTENT_PURCHASE in rules:
            rules.remove(INTENT_PURCHASE)
        obj = _OBJECT_RE.search(raw)
        object_chunk, demonstrative = "", ""
        if obj:
            demonstrative = (obj.group(1) or "").lower()
            object_chunk = _OBJECT_CUT_RE.split(obj.group(2) or "", 1)[0].strip()
        clauses.append({"index": index, "text": raw, "rules": rules, "existing": existing,
                        "demand": any(r in (INTENT_PURCHASE, INTENT_DIY, INTENT_DIGITAL) for r in rules),
                        "creator_request": "creator_request" in rules,
                        "object_chunk": object_chunk, "demonstrative": demonstrative})
    return clauses


def read_intent(text: str, *, published_at: str = "", now: str = "") -> dict:
    """按子句判读意图并给出依据。多种表达并存时取 实体购买 > 自制 > 数字资料 > 非需求表达；无依据即「未识别」。"""

    clauses = read_clauses(text)
    signals: list[dict] = []
    for clause in clauses:
        for rule in clause["rules"]:
            label = "请博主制作（内容或实物不明）" if rule == "creator_request" else INTENT_LABELS[rule]
            signals.append({"rule": rule, "label": label, "clause": _excerpt(clause["text"])})
        if clause["existing"]:
            signals.append({"rule": "existing_product", "label": "提及已有商品或已持有", "clause": _excerpt(clause["text"])})
    found = [i for i in INTENTS if any(r == i for c in clauses for r in c["rules"])]
    if found:
        intent = found[0]
    elif any(c["existing"] or c["creator_request"] for c in clauses):
        intent = INTENT_OTHER
    else:
        intent = INTENT_UNKNOWN
    uncertainties: list[str] = []
    if intent == INTENT_PURCHASE:
        purchase_clauses = [c["text"] for c in clauses if INTENT_PURCHASE in c["rules"]]
        if any(_JOKING_RE.search(c) for c in purchase_clauses):
            uncertainties.append("带调侃语气，未必是认真的购买请求")
        # 购买的对象只是「one / this」这类指代，具体是什么要靠视频上下文
        if any(c["demonstrative"] and not c["object_chunk"].strip() for c in clauses if INTENT_PURCHASE in c["rules"]):
            uncertainties.append("购买对象用「one / this」指代，具体产品需结合视频核实")
        if published_at and now:
            try:
                age_days = (datetime.fromisoformat(now.replace("Z", "+00:00"))
                            - datetime.fromisoformat(published_at.replace("Z", "+00:00"))).days
            except ValueError:
                age_days = None
            if age_days is not None and age_days > PURCHASE_STALE_DAYS:
                uncertainties.append(f"评论发布已超过 {PURCHASE_STALE_DAYS} 天（{age_days} 天），当前是否仍有效未知")
    existing = any(c["existing"] for c in clauses)
    return {"intent": intent, "signals": signals, "uncertainties": uncertainties, "existing_product": existing,
            # 对象靠指代或 unspecified 时，才允许用视频标题推断
            "contextual": any(c["demand"] or c["creator_request"] for c in clauses)}


def select_facet(clauses: list[dict], facet: dict, *, video_title: str, contextual: bool) -> dict:
    """选出一个标签并说明依据来源。

    1. 需求子句里制作/购买动词后的宾语；
    2. 其余子句里的提及——有需求表达时跳过已有商品子句（已持有的工具不是需求对象），没有需求表达时照常取；
    3. 视频标题——仅当评论对视频中的对象有需求表达而评论里没有可用提及；
    4. 都没有则未识别。
    """

    def hit(text: str) -> tuple[str, list[str]]:
        return best_facet(text, facet) if text else (UNLABELED, [])

    alternates: list[dict] = []
    context_label, context_words = hit(video_title) if contextual else (UNLABELED, [])
    # 已有商品子句里的品名先全部记下：后面无论从哪一步选中，这些都不会被当成需求对象
    if contextual:
        for clause in clauses:
            if clause["existing"]:
                label, words = hit(clause["text"])
                if label != UNLABELED and (label, ALTERNATE_EXISTING) not in {(a["label"], a["note"]) for a in alternates}:
                    alternates.append({"label": label, "words": words, "note": ALTERNATE_EXISTING})
    for clause in clauses:
        if clause["demand"]:
            # 「making the mitre saw jig」宾语写了名字；「building this jig」虽带名词，仍以评论里的词为准
            label, words = hit(clause["object_chunk"])
            if label != UNLABELED:
                return {"label": label, "words": words, "basis": BASIS_COMMENT, "alternates": alternates,
                        "context_label": context_label, "context_words": context_words}
    for clause in clauses:
        if clause["demand"] and not clause["existing"]:
            label, words = hit(clause["text"])
            if label != UNLABELED:
                return {"label": label, "words": words, "basis": BASIS_COMMENT, "alternates": alternates,
                        "context_label": context_label, "context_words": context_words}
    for clause in clauses:
        label, words = hit(clause["text"])
        if label == UNLABELED:
            continue
        if clause["existing"] and contextual:
            continue
        return {"label": label, "words": words, "basis": BASIS_COMMENT, "alternates": alternates,
                "context_label": context_label, "context_words": context_words}
    if context_label != UNLABELED:
        return {"label": context_label, "words": context_words, "basis": BASIS_CONTEXT, "alternates": alternates,
                "context_label": context_label, "context_words": context_words}
    return {"label": UNLABELED, "words": [], "basis": BASIS_NONE, "alternates": alternates,
            "context_label": context_label, "context_words": context_words}


def extract_specs(text: str) -> list[str]:
    tokens = [f"{a.replace(' ', '')} {b.lower()}" for a, b in _DIMENSION_RE.findall(text or "")]
    tokens += [f"qty {n}" for n in _QUANTITY_RE.findall(text or "")]
    tokens += [f"set of {n}" for n in _SET_OF_RE.findall(text or "")]
    return sorted(set(tokens))


def normalize_text(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", str(text or "").casefold())


def mark_copies(members: list[dict]) -> int:
    """标注跨视频复制：不同视频里归一化后相同（或长文包含另一条长文）的文本，只保留最早一条为原始表达。

    返回被标为复制的条数；被标者 is_copy=True 并带 copy_of（原始证据键）。作者不同也不另计表达者。
    """

    long_texts = [(m, normalize_text(m["text"])) for m in members]
    long_texts = [(m, t) for m, t in long_texts if len(t) >= COPY_TEXT_MIN_LENGTH]
    long_texts.sort(key=lambda mt: (mt[0].get("published_at") or "", mt[0]["evidence_key"]))
    primaries: list[tuple[dict, str]] = []
    copied = 0
    for member, text in long_texts:
        primary = next((pm for pm, pt in primaries if text == pt or text in pt or pt in text), None)
        if primary is not None:
            member["is_copy"] = True
            member["copy_of"] = primary["evidence_key"]
            copied += 1
        else:
            primaries.append((member, text))
    return copied


def identity_class(author_channel_id: str, author_display: str) -> tuple[str, str]:
    """返回（身份类别, 身份键）：channel 有稳定作者频道 ID；name 仅显示名；unknown 身份未知。"""

    cid = str(author_channel_id or "").strip()
    if cid:
        return "channel", f"channel:{cid}"
    display = str(author_display or "").strip()
    if display and display != ANONYMOUS_DISPLAY:
        return "name", f"name:{display.casefold()}"
    return UNKNOWN_IDENTITY, UNKNOWN_IDENTITY


class PathBAggregateStore:
    """覆盖记录与词表（与 workbench.sqlite 同库，独立表，短连接）。"""

    def __init__(self, db_path):
        self.db_path = Path(db_path).resolve()
        with self._conn() as conn:
            conn.executescript(SCHEMA_SQL)
            # 旧版主键只有 evidence_key：不同 Scout 的同一评论会互相覆盖。重建为三列联合主键
            cols = [r[1] for r in conn.execute("PRAGMA table_info(pathb_demand_group_overrides)")]
            pk_cols = [r[1] for r in conn.execute("PRAGMA table_info(pathb_demand_group_overrides)") if r[5]]
            if "data_class" not in cols or set(pk_cols) != {"scout_id", "data_class", "evidence_key"}:
                conn.execute("ALTER TABLE pathb_demand_group_overrides RENAME TO pathb_demand_group_overrides_old")
                conn.executescript(SCHEMA_SQL)
                if "data_class" in cols:
                    conn.execute(
                        "INSERT OR IGNORE INTO pathb_demand_group_overrides "
                        "(evidence_key, scout_id, data_class, group_label, reason, by, at, auto_label) "
                        "SELECT evidence_key, scout_id, data_class, group_label, reason, by, at, auto_label "
                        "FROM pathb_demand_group_overrides_old"
                    )
                else:
                    conn.execute(
                        "INSERT OR IGNORE INTO pathb_demand_group_overrides "
                        "(evidence_key, scout_id, data_class, group_label, reason, by, at, auto_label) "
                        "SELECT evidence_key, scout_id, 'operational', group_label, reason, by, at, auto_label "
                        "FROM pathb_demand_group_overrides_old"
                    )
                conn.execute("DROP TABLE pathb_demand_group_overrides_old")

    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    @contextmanager
    def _conn(self):
        # sqlite3 连接的 with 只提交不关闭：closing 负责关闭，内层 with 负责提交
        with closing(self._connect()) as conn, conn:
            yield conn

    def list_overrides(self, scout_id: str, data_class: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM pathb_demand_group_overrides WHERE scout_id = ? AND data_class = ? "
                "ORDER BY at, evidence_key",
                (scout_id, data_class),
            ).fetchall()
        return [dict(r) for r in rows]

    def set_override(self, *, evidence_key: str, scout_id: str, data_class: str, group_label: str, reason: str,
                     by: str, auto_label: str, at: str) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO pathb_demand_group_overrides
                    (evidence_key, scout_id, data_class, group_label, reason, by, at, auto_label)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(scout_id, data_class, evidence_key) DO UPDATE SET
                    group_label = excluded.group_label, reason = excluded.reason, by = excluded.by,
                    at = excluded.at, auto_label = excluded.auto_label
                """,
                (evidence_key, scout_id, data_class, group_label, reason, by, at, auto_label),
            )

    def clear_override(self, scout_id: str, data_class: str, evidence_key: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM pathb_demand_group_overrides "
                "WHERE scout_id = ? AND data_class = ? AND evidence_key = ?",
                (scout_id, data_class, evidence_key),
            )

    def get_lexicon(self, scout_id: str) -> dict:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT lexicon_json FROM pathb_demand_group_lexicons WHERE scout_id = ?", (scout_id,)
            ).fetchone()
        if row is None:
            return empty_lexicon()
        try:
            data = json.loads(row["lexicon_json"])
        except ValueError:
            return empty_lexicon()
        out = empty_lexicon()
        for facet in FACETS:
            out[facet] = {str(k): [str(w) for w in v] for k, v in (data.get(facet) or {}).items()}
        out["version"] = int(data.get("version") or 1)
        return out

    def save_lexicon(self, scout_id: str, product: dict, use: dict, *, by: str, at: str) -> dict:
        current = self.get_lexicon(scout_id)
        lexicon = {"product": product, "use": use, "version": int(current.get("version") or 0) + 1}
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO pathb_demand_group_lexicons (scout_id, lexicon_json, version, updated_at, updated_by)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(scout_id) DO UPDATE SET
                    lexicon_json = excluded.lexicon_json, version = excluded.version,
                    updated_at = excluded.updated_at, updated_by = excluded.updated_by
                """,
                (scout_id, json.dumps(lexicon, ensure_ascii=False, sort_keys=True), lexicon["version"], at, by),
            )
        return lexicon

    def author_channel_id(self, video_id: str, comment_id: str) -> str:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT author_channel_id FROM pathb_comment_items WHERE video_id = ? AND comment_id = ? "
                "AND author_channel_id != '' ORDER BY fetched_at DESC LIMIT 1",
                (video_id, comment_id),
            ).fetchone()
        return str(row["author_channel_id"]) if row else ""


class PathBAggregateService:
    def __init__(self, wb, *, analysis_svc=None, store=None):
        self.wb = wb
        self.analysis = analysis_svc or analysis_mod.PathBAnalysisService(wb)
        self.store = store or PathBAggregateStore(wb.db_path)

    def _scout(self, scout_id: str) -> dict:
        try:
            return self.wb.get_scout(scout_id)
        except Exception:
            raise AggregateError("Scout 不存在") from None

    def _video_titles(self, scout_id: str, run: dict, now: str | None) -> dict[str, str]:
        """该运行绑定的 YouTube 快照里的视频标题。快照不属于本 Scout、已清理、已过期或无法解析时不返回。"""

        snapshot_id = str((run.get("summary") or {}).get("snapshot_id") or "")
        if not snapshot_id:
            return {}
        try:
            with self.store._conn() as conn:
                row = conn.execute(
                    "SELECT scout_id, expires_at, purged_at, payload_json FROM youtube_snapshots WHERE snapshot_id = ?",
                    (snapshot_id,),
                ).fetchone()
        except sqlite3.OperationalError:
            return {}
        if row is None or row["scout_id"] != scout_id or row["purged_at"] or not row["payload_json"]:
            return {}
        at = now or now_iso()
        if not (str(row["expires_at"]) > at):
            return {}
        try:
            payload = json.loads(row["payload_json"])
        except ValueError:
            return {}
        titles = {}
        for channel in payload.get("channels") or []:
            for video in channel.get("matched_videos") or []:
                if video.get("video_id") and video.get("title"):
                    titles[str(video["video_id"])] = html.unescape(str(video["title"]))
        return titles

    def _member(self, row: dict, lexicon: dict, override: dict | None, video_title: str, now: str | None) -> dict:
        text = str(row.get("text") or "")
        signal = row.get("signal") or {}
        reading = read_intent(text, published_at=str(signal.get("published_at") or ""), now=now or now_iso())
        clauses = read_clauses(text)
        chosen_product = select_facet(clauses, lexicon.get("product") or {}, video_title=video_title,
                                      contextual=reading["contextual"])
        chosen_use = select_facet(clauses, lexicon.get("use") or {}, video_title=video_title,
                                  contextual=reading["contextual"])
        product, matched_product = chosen_product["label"], chosen_product["words"]
        use, matched_use = chosen_use["label"], chosen_use["words"]
        auto_product = product
        if override:
            product = override["group_label"]
        specs = extract_specs(text)
        id_class, identity_key = identity_class(
            self.store.author_channel_id(row["video_id"], row["comment_id"]), row.get("author_display") or ""
        )
        return {
            "evidence_key": evidence_key(row["video_id"], row["comment_id"]),
            "analysis_id": row["analysis_id"],
            "video_id": row["video_id"],
            "comment_id": row["comment_id"],
            "video_channel": str(row.get("item_key") or ""),
            "video_url": row.get("video_url") or "",
            "evidence_url": row.get("evidence_url") or "",
            "author_display": row.get("author_display") or "",
            "identity_class": id_class,
            "identity_key": identity_key,
            "excerpt": text[:EXCERPT_LIMIT],
            "text": text,
            "is_copy": False,
            "copy_of": "",
            "published_at": str(signal.get("published_at") or ""),
            "analyzed_at": row.get("analyzed_at") or "",
            "expires_at": row.get("expires_at") or "",
            "product": product,
            "use": use,
            "matched_product": matched_product,
            "matched_use": matched_use,
            "product_basis": chosen_product["basis"],
            "use_basis": chosen_use["basis"],
            "product_alternates": chosen_product["alternates"],
            "context_product": chosen_product["context_label"],
            "context_use": chosen_use["context_label"],
            "video_title": video_title if reading["contextual"] else "",
            # 评论想推断上下文但快照不可用：不推断，单列出来
            "context_unavailable": bool(reading["contextual"] and not video_title),
            "intent": reading["intent"],
            "intent_label": INTENT_LABELS[reading["intent"]],
            "intent_signals": reading["signals"],
            "uncertainties": reading["uncertainties"],
            "existing_product": reading["existing_product"],
            "specs": specs,
            "spec_signature": "；".join(specs),
            "override": dict(override) if override else None,
            "auto_product": auto_product,
            "run_ids": [],
        }

    def aggregate(self, scout_id: str, *, data_class: str = "operational", decision: str = "review",
                  now: str | None = None, intent: str = "", recent_days: int = 0) -> dict:
        """现算需求组。授权、期限、词表、覆盖记录或候选有变化，下一次调用即体现。

        `intent` 非空时只保留该意图的证据；意图分布按筛选前的全部可见证据统计。
        `recent_days` 大于 0 时只保留发布时间在「采集时刻（入池时间）向前 N 天」内的证据；发布时间缺失的不算近期。
        """

        if decision not in value_screen.DECISIONS:
            raise AggregateError("候选结论取值无效")
        if intent and intent not in INTENTS:
            raise AggregateError("意图筛选取值无效")
        if isinstance(recent_days, bool) or not isinstance(recent_days, int) or not 0 <= recent_days <= MAX_RECENT_DAYS:
            raise AggregateError("近期筛选天数无效")
        scout = self._scout(scout_id)
        lexicon = self.store.get_lexicon(scout_id)
        overrides = {o["evidence_key"]: o for o in self.store.list_overrides(scout_id, data_class)}
        replay_only = bool(getattr(self.wb, "replay_only", False))
        runs = [r for r in self.wb.list_runs(scout_id=scout_id, limit=200)
                if r.get("connector") == "youtube_public_api"]

        excluded_access: dict[str, int] = {}
        skipped_decision = 0
        skipped_class = 0
        skipped_archived = 0
        seen: dict[str, dict] = {}
        duplicates: list[dict] = []
        titles_by_run: dict[str, dict[str, str]] = {}

        for run in runs:
            for row in self.analysis.store.list_analyses(run_id=run["run_id"], source_kind=analysis_mod.KIND_YOUTUBE):
                if row.get("data_class") != data_class:
                    skipped_class += 1
                    continue
                if replay_only and data_class == "operational":
                    excluded_access[REPLAY_REASON] = excluded_access.get(REPLAY_REASON, 0) + 1
                    continue
                if row.get("decision") != decision:
                    skipped_decision += 1
                    continue
                # 已有归档引用的候选不进入聚合（与 P0 队列口径一致）
                if row.get("status") not in analysis_mod.OPEN_STATUSES:
                    skipped_archived += 1
                    continue
                reason = self.analysis.text_access_reason(row, now=now)
                if reason:
                    excluded_access[reason] = excluded_access.get(reason, 0) + 1
                    continue
                key = evidence_key(row["video_id"], row["comment_id"])
                if key in seen:
                    seen[key]["run_ids"].append(run["run_id"])
                    duplicates.append({"evidence_key": key, "run_id": run["run_id"], "video_id": row["video_id"]})
                    continue
                if run["run_id"] not in titles_by_run:
                    titles_by_run[run["run_id"]] = self._video_titles(scout_id, run, now)
                seen[key] = self._member(
                    row, lexicon, overrides.get(key),
                    titles_by_run[run["run_id"]].get(row["video_id"], ""), now,
                )
                seen[key]["run_ids"] = [run["run_id"]]

        all_members = list(seen.values())
        by_intent = {i: sum(1 for m in all_members if m["intent"] == i) for i in INTENTS}
        by_basis = {b: {f: sum(1 for m in all_members if m[f"{f}_basis"] == b) for f in FACETS}
                    for b in (BASIS_COMMENT, BASIS_CONTEXT, BASIS_NONE)}
        context_unavailable = sum(1 for m in all_members if m["context_unavailable"])
        # 转载标注要在筛选前做全量比较，筛选后的视图才不会把被筛掉的原始表达漏掉
        copied_count = mark_copies(all_members)
        members = [m for m in all_members if not intent or m["intent"] == intent]
        recent_before = len(members)
        for member in members:
            # 入池时间即该评论的采集时刻（读取与判读在同一步完成）
            member["collected_at"] = member["analyzed_at"]
            member["recent"] = in_recent_window(member["published_at"], member["collected_at"], recent_days) if recent_days else None
        members = [m for m in members if not recent_days or m["recent"]]
        for member in members:
            member.pop("text", None)

        def _independent(group: list[dict]) -> list[dict]:
            return [m for m in group if not m["is_copy"]]

        buckets: dict[tuple[str, str], list[dict]] = {}
        for member in members:
            buckets.setdefault((member["product"], member["use"]), []).append(member)

        groups: list[dict] = []
        for (product, use), group_members in buckets.items():
            by_spec: dict[str, list[dict]] = {}
            for member in group_members:
                by_spec.setdefault(member["spec_signature"], []).append(member)
            subgroups = [
                {"spec": signature or "规格未提及", "members": by_spec[signature], "evidence_count": len(by_spec[signature])}
                for signature in sorted(by_spec, key=lambda sig: (sig == "", sig))
            ]
            groups.append({
                "group_id": hashlib.sha256(f"{scout_id}|{product}|{use}".encode()).hexdigest()[:16],
                "product": product,
                "use": use,
                "evidence_count": len(group_members),
                "video_count": len({m["video_id"] for m in group_members}),
                "video_channel_count": len({m["video_channel"] for m in group_members}),
                "expressers": len(
                    {m["identity_key"] for m in _independent(group_members) if m["identity_class"] == "channel"}
                ),
                "copies": sum(1 for m in group_members if m["is_copy"]),
                "name_only": sorted(
                    {m["author_display"] for m in _independent(group_members) if m["identity_class"] == "name"}
                ),
                "unknown_identity": sum(1 for m in group_members if m["identity_class"] == UNKNOWN_IDENTITY),
                "spec_subgroups": subgroups,
                "spec_conflict": sum(1 for sig in by_spec if sig) > 1,
                "basis": sorted({w for m in group_members for w in m["matched_product"] + m["matched_use"]}),
                "by_intent": {i: sum(1 for m in group_members if m["intent"] == i) for i in INTENTS},
                "purchase_count": sum(1 for m in group_members if m["intent"] == INTENT_PURCHASE),
                "product_basis": {b: sum(1 for m in group_members if m["product_basis"] == b)
                                  for b in (BASIS_COMMENT, BASIS_CONTEXT, BASIS_NONE)},
                "context_unavailable": sum(1 for m in group_members if m["context_unavailable"]),
                "manual_count": sum(1 for m in group_members if m["override"]),
                "members": sorted(
                    group_members,
                    key=lambda m: (m["is_copy"], m["identity_class"] != "channel", m["author_display"], m["video_id"]),
                ),
            })
        # 表达实体购买意图的组排前，其余沿用原顺序
        groups.sort(key=lambda g: (-g["purchase_count"], -g["expressers"], -g["evidence_count"], g["product"], g["use"]))
        return {
            "scout_id": scout_id,
            "scout_name": scout.get("name") or scout_id,
            "data_class": data_class,
            "decision": decision,
            "decision_label": value_screen.DECISION_LABELS[decision],
            "generated_at": now or now_iso(),
            "lexicon": lexicon,
            "lexicon_version": int(lexicon.get("version") or 0),
            "lexicon_empty": not any(lexicon.get(f) for f in FACETS),
            "runs_covered": [r["run_id"] for r in runs],
            "override_count": len(overrides),
            "copies": copied_count,
            "override_applied": sum(1 for m in members if m["override"]),
            "duplicates": duplicates,
            "intent_filter": intent,
            "intent_filter_label": INTENT_LABELS[intent] if intent else "",
            "recent_filter": recent_days,
            "recent_before": recent_before,
            "recent_missing_time": sum(1 for m in all_members if not m["published_at"]),
            "by_intent": by_intent,
            "by_basis": by_basis,
            "context_unavailable": context_unavailable,
            "evidence_before_filter": len(all_members),
            "excluded": {"by_decision": skipped_decision, "other_data_class": skipped_class,
                         "archived": skipped_archived, "access": excluded_access},
            "groups": groups,
            "totals": {
                "evidence": len(members),
                "videos": len({m["video_id"] for m in members}),
                "video_channels": len({m["video_channel"] for m in members}),
                "expressers": len({m["identity_key"] for m in members if not m["is_copy"] and m["identity_class"] == "channel"}),
                "name_only": len({m["identity_key"] for m in members if not m["is_copy"] and m["identity_class"] == "name"}),
                "copies": copied_count,
                "unknown_identity": sum(1 for m in members if m["identity_class"] == UNKNOWN_IDENTITY),
                "groups": len(groups),
                "spec_conflicts": sum(1 for g in groups if g["spec_conflict"]),
            },
            "funnel_untouched": True,
        }

    def _visible_member(self, scout_id: str, data_class: str, evidence_key_value: str, *, now=None) -> dict:
        """按 Scout、数据类别与证据键定位当前可见的证据；不可见（撤权、过期、回放模式、不存在）即拒绝。

        页面可按结论切换视图，证据在任一结论视图里可见即可操作；只按默认视图找会把「待补证」「排除」
        里的证据误判为不可见。
        """

        if data_class not in DATA_CLASSES:
            raise AggregateError("数据类别取值无效")
        self._scout(scout_id)
        member = None
        for decision in value_screen.DECISIONS:
            view = self.aggregate(scout_id, data_class=data_class, decision=decision, now=now)
            member = next((m for g in view["groups"] for m in g["members"] if m["evidence_key"] == evidence_key_value), None)
            if member is not None:
                break
        if member is None:
            raise AggregateError("该证据不在当前 Scout、当前数据类别的聚合结果中（可能已撤权、过期、不存在或处于回放模式）")
        return member

    def split(self, scout_id: str, evidence_key_value: str, *, group_label: str, reason: str, by: str,
              data_class: str = "operational", now: str | None = None) -> dict:
        """人工拆分/改组：把一条证据移到指定产品组，记录理由；按 Scout、数据类别、证据键隔离保存。"""

        member = self._visible_member(scout_id, data_class, evidence_key_value, now=now)
        label = str(group_label or "").strip()
        if not label or len(label) > MAX_LABEL_LENGTH:
            raise AggregateError(f"请填写 1–{MAX_LABEL_LENGTH} 字符的目标组名称")
        reason = str(reason or "").strip()
        if not reason:
            raise AggregateError("拆分或改组必须填写理由")
        operator = str(by or "").strip()
        if not operator:
            raise AggregateError("请填写操作人")
        self.store.set_override(
            evidence_key=evidence_key_value, scout_id=scout_id, data_class=data_class, group_label=label,
            reason=reason[:MAX_REASON_LENGTH], by=operator, auto_label=member["auto_product"], at=now or now_iso(),
        )
        return self.aggregate(scout_id, data_class=data_class, now=now)

    def restore(self, scout_id: str, evidence_key_value: str, *, data_class: str = "operational",
                now: str | None = None) -> dict:
        """撤销人工改组：只删当前 Scout、当前数据类别下的记录，且证据须当前可见。"""

        member = self._visible_member(scout_id, data_class, evidence_key_value, now=now)
        if not member.get("override"):
            raise AggregateError("该证据在当前 Scout、当前数据类别下没有人工改组记录")
        self.store.clear_override(scout_id, data_class, evidence_key_value)
        return self.aggregate(scout_id, data_class=data_class, now=now)

    def save_lexicon(self, scout_id: str, product_text: str, use_text: str, *, by: str, now: str | None = None) -> dict:
        self._scout(scout_id)
        product = parse_lexicon_text(product_text)
        use = parse_lexicon_text(use_text)
        if not product and not use:
            raise AggregateError("产品词表与用途词表至少填写一项")
        self.store.save_lexicon(scout_id, product, use, by=str(by or "").strip() or "运营", at=now or now_iso())
        return self.store.get_lexicon(scout_id)
