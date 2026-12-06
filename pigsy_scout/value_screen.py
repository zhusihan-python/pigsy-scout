"""P0 价值筛选（路径 B，A2/A3/A4 的筛选环节）。

数据边界：
- `screen(signal, *, context=None)` 只读、无副作用、不连网、不写库。同一输入必得同一输出（A2 重跑不漂移）。
- `signal` 是宽松字典：可承接识别模块 `classify()` 的输出（kind / confidence / evidence / text）、
  评论行和 `pathb_demands` 行的字段。`context` 是可选字典，含原文 `text` 以及同名的
  人工补证字段；同名字段以 `context` 的非空值为准，用于补证后重算（A3）。
- 结果固定 9 个键：requester、payer、existing_supply、offer、revenue、gaps、decision、reason、
  version，值均为中文字符串；decision 为 review（优先复核）、hold（待补证）、exclude（排除）。
  `confidence` 只是输入约定：0~1 数值，不在结果里。

不推断原则：
- 仅有兴趣时付款方未知；数量、利润、授权一律不从原文推断，只采信人工补证字段。
- 现有供给与会员资料同样不从原文猜：只认显式枚举字段。原文或描述里出现“会员”“member”
  “remember”等字样，不构成会员资料存在的依据（否定句、普通会员、无关资料都会误伤）。
- 缺项写进 gaps，不猜。禁止项（授权 forbidden）直接 exclude，补证前阻断后续商业动作。

判定顺序（先命中先返回）：
1. 授权明确禁止 → exclude。
2. 博主会员资料明确存在、对象就是需求产品，且没有我方委托 → exclude（需求已由博主满足）。
3. 识别为 other（无需求迹象）→ exclude。
4. 需求已被现有供给满足且没有我方差异价值，或缺少授权、付款方、供给缺口、可交付物、
   收益依据、提出方，或分类把握不足 → hold。
5. 其余 → review。需求已被满足时不可能 review。
"""

import html

VERSION = "1.0.0"

DECISIONS = ("review", "hold", "exclude")
DECISION_LABELS = {"review": "优先复核", "hold": "待补证", "exclude": "排除"}

# 识别类别 → (是否实体需求, 中文名)。purchase_request 是博主排序输入文件里的旧称。
KINDS = {
    "buy": (True, "实体求购"),
    "shortage": (True, "缺货求购"),
    "quote": (True, "询价"),
    "custom": (True, "定制需求"),
    "diy": (True, "DIY 自制需求"),
    "digital": (False, "数字资料需求"),
    "other": (False, "无明确需求"),
    "purchase_request": (True, "实体求购"),
}
SUPPLY_KINDS = ("gap", "market", "membership", "unknown")
SUPPLY_LABELS = {
    "gap": "无现有供给，存在供给缺口",
    "market": "已有市售供给，需求已被满足",
    "membership": "博主会员资料已提供该产品",
    "unknown": "未知",
}
# 仅当 supply_kind=membership 时读取：会员资料与需求产品的关系
MEMBERSHIP_SUBJECTS = ("product", "other", "unknown")
AUTHORIZATIONS = ("allowed", "forbidden", "unknown")
REQUESTER_KINDS = ("audience", "creator", "unknown")
REQUESTER_LABELS = {"audience": "受众", "creator": "博主", "unknown": "未知"}
# 低于此值不进优先复核：分类本身没把握时先补证
LOW_CONFIDENCE = 0.5

# 列出的键才参与判定；其余键（如 comment_url）只在卡片里展示
KIND_KEYS = ("kind", "signal_type")
UNKNOWN_PREFIXES = (
    "未知", "不明", "待定", "待补", "无", "unknown", "n/a", "none", "tbd",
)


class ValueScreenError(ValueError):
    """signal 或 context 类型不合规。"""


def _text(value) -> str:
    """把标量转成去首尾空白的字符串；None 记为空。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (str, int, float)):
        return str(value).strip()
    raise ValueScreenError(f"字段应为字符串或数值，实际为 {type(value).__name__}")


def _known(value) -> bool:
    text = _text(value)
    return bool(text) and not text.lower().startswith(UNKNOWN_PREFIXES)


def _known_value(value) -> bool:
    """我方差异价值：真实需求行常用“没有明确的我方可交付付费价值”表述，也算未知。"""
    return _known(value) and not _text(value).startswith("没有")


def _pick(signal: dict, *keys, default=""):
    """按顺序取第一个非空值。"""
    for key in keys:
        if key in signal and signal[key] is not None and signal[key] != "":
            return signal[key]
    return default


def _one_of(value, allowed: tuple, name: str) -> str:
    text = _text(value)
    if text in allowed:
        return text
    if not text:
        return allowed[-1]
    raise ValueScreenError(f"{name} 应为 {' / '.join(allowed)} 之一，实际为 {text!r}")


def _confidence(value) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueScreenError(f"confidence 应为 0~1 数值，实际为 {value!r}")
    value = float(value)
    if not 0.0 <= value <= 1.0:
        raise ValueScreenError(f"confidence 应在 0~1 之间，实际为 {value!r}")
    return value


def screen(signal, *, context=None) -> dict:
    """对单条需求信号做商业价值筛选，返回固定 9 键的中文字符串字典。"""

    if not isinstance(signal, dict):
        raise ValueScreenError("signal 应为字典")
    if context is None:
        context = {}
    if not isinstance(context, dict):
        raise ValueScreenError("context 应为字典")

    merged = dict(signal)
    for key, value in context.items():
        if value is None or value == "":
            continue
        merged[key] = value

    def finish(decision: str, reason: str, *, gaps: str) -> dict:
        result = {
            "requester": requester_text,
            "payer": payer,
            "existing_supply": existing_supply,
            "offer": offer,
            "revenue": revenue,
            "gaps": gaps,
            "decision": decision,
            "reason": reason,
            "version": VERSION,
        }
        for key, value in result.items():
            if not isinstance(value, str):  # 防御：约定是全字符串
                raise ValueScreenError(f"{key} 应为字符串")
        return result

    # ---- 提出方
    requester_kind = _one_of(merged.get("requester_kind"), REQUESTER_KINDS, "requester_kind")
    requester = _text(_pick(merged, "requester", "creator_handle", "author_display"))
    if requester_kind == "unknown":
        # 只认显式的博主委托标记；否则原文作者是受众
        if merged.get("creator_request") is True:
            requester_kind = "creator"
        elif _known(merged.get("text")):
            requester_kind = "audience"
    requester_label = REQUESTER_LABELS[requester_kind]
    requester_text = f"{requester_label}：{requester}" if requester else f"{requester_label}：身份未知"

    # ---- 付款方、供给、可交付物、收益依据：只采信已知值，不推断
    payer_raw = _text(_pick(merged, "payer", default="未知"))
    payer = payer_raw if _known(payer_raw) else "未知"
    supply_kind = _one_of(merged.get("supply_kind"), SUPPLY_KINDS, "supply_kind")
    subject = _one_of(merged.get("membership_subject"), MEMBERSHIP_SUBJECTS, "membership_subject")
    existing_supply = _text(merged.get("existing_supply"))
    if not _known(existing_supply):
        existing_supply = SUPPLY_LABELS[supply_kind]
    commission = merged.get("our_commission")
    if commission not in (None, True, False):
        raise ValueScreenError("our_commission 应为 True / False / None")
    our_value = _text(_pick(merged, "our_value", default=""))
    deliverable = _text(_pick(merged, "deliverable", "offer", default="未知"))
    offer = deliverable if _known(deliverable) else "未知"
    revenue_raw = _text(_pick(merged, "revenue", default=""))
    revenue = revenue_raw if _known(revenue_raw) else "未知：仅有兴趣，未提供数量、单价或利润依据"
    authorization = _one_of(merged.get("authorization"), AUTHORIZATIONS, "authorization")
    confidence = _confidence(merged.get("confidence"))

    # ---- 1. 禁止项
    if authorization == "forbidden":
        return finish(
            "exclude", "授权记录明确禁止使用该信号：排除并阻断后续商业动作",
            gaps="无（禁止项优先，不因补证改变）",
        )

    # ---- 2. 博主会员资料明确覆盖该产品，且无我方委托
    if supply_kind == "membership" and commission is not True and subject == "product":
        return finish(
            "exclude", "需求产品由博主会员资料提供，未见我方委托：受众可直接从博主处获得，没有采购缺口",
            gaps="无（会员资料由博主提供，无我方委托即排除）",
        )

    # ---- 3. 无需求迹象
    kind = _text(_pick(merged, *KIND_KEYS))
    if kind and kind not in KINDS:
        raise ValueScreenError(f"kind 应为 {' / '.join(KINDS)} 之一，实际为 {kind!r}")
    if kind == "other":
        return finish(
            "exclude", "识别为无明确需求迹象：没有可跟的采购或定制请求",
            gaps="无（无需求迹象，不进入补证）",
        )

    # ---- 4/5. 缺项与优先复核
    gaps = []
    if not kind:
        gaps.append("识别类别")
    if requester_kind == "unknown":
        gaps.append("提出方")
    if authorization != "allowed":
        gaps.append("授权依据")
    if not _known(payer_raw):
        gaps.append("付款方")
    # 供给：只有明确的供给缺口才能进复核；已被满足的须有我方差异价值
    if supply_kind == "unknown":
        gaps.append("供给缺口")
    elif supply_kind == "market" and not _known_value(our_value):
        gaps.append("我方差异价值（需求已被市售供给满足）")
    elif supply_kind == "membership" and commission is not True:
        gaps.append("供给缺口（会员资料与需求产品的关系不明或无关）")
    if not _known(deliverable):
        gaps.append("可交付物")
    if not _known(revenue_raw):
        gaps.append("收益依据")
    if confidence is None:
        gaps.append("分类把握")
    elif confidence < LOW_CONFIDENCE:
        gaps.append("分类把握不足")
    gaps_text = "；".join(gaps) if gaps else "无"
    if gaps:
        reason = "关键条件不明，待补证后再重算：" + "、".join(gaps)
        return finish("hold", reason, gaps=gaps_text)
    kind_label = KINDS[kind][1]
    return finish(
        "review",
        f"{kind_label}；付款方、可交付物和收益依据齐备，供给情况为{SUPPLY_LABELS[supply_kind]}：优先安排复核",
        gaps=gaps_text,
    )


def render_card(signal, result) -> str:
    """把一条信号和筛选结果渲染成分析卡 HTML；所有动态文本严格转义。"""

    if not isinstance(signal, dict) or not isinstance(result, dict):
        raise ValueScreenError("signal 和 result 应为字典")
    decision = result.get("decision")
    if decision not in DECISIONS:
        raise ValueScreenError(f"decision 应为 {' / '.join(DECISIONS)} 之一，实际为 {decision!r}")

    def e(value) -> str:
        return html.escape(str(value), quote=True)

    rows = [
        ("提出方", result["requester"]),
        ("付款方", result["payer"]),
        ("现有供给", result["existing_supply"]),
        ("可交付物", result["offer"]),
        ("收益依据", result["revenue"]),
        ("待补项", result["gaps"]),
    ]
    links = []
    for label, key in (("原帖", "comment_url"), ("视频", "video_url"), ("证据", "evidence_ref")):
        url = signal.get(key)
        # 只放行 http(s) 链接，防止 javascript: 等伪协议进入 href
        if isinstance(url, str) and url.startswith(("http://", "https://")):
            links.append(f'<a href="{e(url)}" target="_blank" rel="noopener noreferrer">{label}</a>')
    cells = "".join(f"<dt>{label}</dt><dd>{e(value)}</dd>" for label, value in rows)
    text = signal.get("text")
    quote = f"<blockquote>{e(text)}</blockquote>" if isinstance(text, str) and text.strip() else ""
    source = "".join(f'<span class="value-card-source">{e(label)}：{e(value)}</span>'
                     for label, value in (("信号ID", "demand_id"), ("评论ID", "comment_id"))
                     if isinstance(signal.get(value), str) and signal[value])
    confidence = signal.get("confidence")
    confidence_note = ""
    if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) and 0 <= confidence <= 1:
        confidence_note = f'<span class="value-card-source">分类把握：{confidence:.2f}</span>'
    return (
        f'<section class="value-card" data-decision="{decision}">'
        f'<h3>价值筛选：<span class="value-card-badge">{e(DECISION_LABELS[decision])}</span></h3>'
        f"{quote}<dl>{cells}</dl>"
        f'<p class="value-card-reason">{e(result["reason"])}</p>'
        f'<footer>{source}{confidence_note}'
        f'<span class="value-card-source">规则版本：{e(result["version"])}</span></footer>'
        f'<nav class="value-card-links">{"".join(links)}</nav>'
        "</section>"
    )
