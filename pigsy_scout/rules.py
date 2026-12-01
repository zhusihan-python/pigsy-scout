"""M2.1 截止时间硬规则引擎。

针对指定采购轮次（round_id）与标段（lot_id），基于截至评估时点（release_date <= evaluated_at）
已知的有效公告及更正，判断“能否继续准备本轮投标”：
  - pass   ：截止前，允许继续检查其他条件
  - reject ：达到明确截止时刻或已过期，淘汰本轮投标动作（不影响其他标段或后续轮次）
  - verify ：适用范围不明、证据冲突未解、截止时间缺失/被更正删除、或时间精度/时区不足以判定
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
import json
import re

from . import ocds

RULE_TENDER_DEADLINE = "tender_deadline"
SUPPORTED_RULES = (RULE_TENDER_DEADLINE,)

DEFAULT_ROUND = "*"
WHOLE_LOT = "*"

OUTCOME_PASS = "pass"
OUTCOME_REJECT = "reject"
OUTCOME_VERIFY = "verify"

EARLIEST_TZ = timezone(timedelta(hours=14))  # UTC+14:00（最早进入某日/时刻）
LATEST_TZ = timezone(timedelta(hours=-12))   # UTC-12:00（最晚结束某日/时刻）

_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_AWARE_DT_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})$"
)
_NAIVE_DT_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?$"
)


@dataclass(frozen=True)
class EvidenceRef:
    """可追溯的证据引用：精确指向公告、发布时间、入池观察时间、字段路径与原值。"""

    release_id: str
    release_date: str
    observed_at: str
    field_path: str
    raw_value: str | None
    notice_url: str | None
    role: str = "effective"  # effective | deleted_prior | conflict | ambiguous | context

    def to_dict(self) -> dict:
        return {
            "release_id": self.release_id,
            "release_date": self.release_date,
            "observed_at": self.observed_at,
            "field_path": self.field_path,
            "raw_value": self.raw_value,
            "notice_url": self.notice_url,
            "role": self.role,
        }


@dataclass(frozen=True)
class DecisionDraft:
    """一条尚未入库的规则评估结果。"""

    source: str
    ocid: str
    round_id: str
    lot_id: str
    rule_id: str
    rule_version: str
    evaluated_at: str
    outcome: str
    reason_code: str
    reason: str
    deadline_raw: str | None
    deadline_utc: str | None
    evidence_refs: tuple[EvidenceRef, ...]
    has_future_evidence: bool  # 库中存在 observed_at > evaluated_at 或 release_date > evaluated_at 的更晚证据

    def evidence_refs_json(self) -> str:
        return json.dumps([ref.to_dict() for ref in self.evidence_refs], ensure_ascii=False)


@dataclass(frozen=True)
class _ParsedDeadline:
    kind: str  # exact | date_only | naive | invalid
    exact_utc: datetime | None
    earliest_utc: datetime | None
    latest_utc: datetime | None


@dataclass(frozen=True)
class _Signal:
    kind: str  # absent | set | deleted | invalid | ambiguous | conflict
    raw: str | None
    refs: tuple[EvidenceRef, ...]
    note: str = ""
    from_top_level: bool = False


@dataclass
class _LotState:
    kind: str = "missing"  # missing | set | deleted | invalid | ambiguous | conflict
    raw: str | None = None
    refs: tuple[EvidenceRef, ...] = ()
    note: str = ""
    has_own_lot_deadline: bool = False  # 是否曾由标段级 tenderPeriod 独立设定


@dataclass
class _RoundState:
    lotted: bool = False
    lots: dict[str, _LotState] = field(default_factory=lambda: {WHOLE_LOT: _LotState()})


@dataclass(frozen=True)
class _ParsedRelease:
    release_id: str
    release_date_str: str
    release_date_utc: datetime
    observed_at_str: str
    notice_url: str | None
    tender_id: str | None
    explicit_blank_tender_id: bool
    tender_invalid: bool
    top_signal: _Signal
    has_lots_flag: bool
    lots_presence: str  # absent | deleted | invalid | empty | list
    lot_signals: dict[str, list[_Signal]]
    unnamed_lots: bool
    related_lots: tuple[str, object] | None  # None | ("valid", tuple[str,...]) | ("invalid", str)
    touches_deadline: bool


def parse_evaluated_at(text: str) -> datetime:
    """解析带明确时区的评估时点，规范返回 UTC datetime。"""

    if not isinstance(text, str) or not _AWARE_DT_RE.match(text):
        raise ValueError(
            f"评估时点 {text!r} 必须是带时区的 ISO 8601 时间（如 2026-12-11T12:00:00Z）"
        )
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"评估时点 {text!r} 不是合法日期时间") from None
    if moment.tzinfo is None:
        raise ValueError(f"评估时点 {text!r} 缺少时区")
    return moment.astimezone(timezone.utc)


def parse_utc_timestamp(text: str) -> datetime:
    """解析库中已规范为 UTC 的 ISO 8601 时间戳。"""

    return datetime.fromisoformat(text).astimezone(timezone.utc)


def evaluate_process_deadline(
    *,
    source: str,
    ocid: str,
    evidence_rows,
    evaluated_at: datetime,
    rule_version: str,
) -> list[DecisionDraft]:
    """按采购轮次和标段评估一条流程在 evaluated_at 时点的截止时间硬规则。

    “截至评估时点已知”同时要求 observed_at <= evaluated_at 与 release_date <= evaluated_at：
    当时尚未入池的补录或更正（即便其 release_date 更早）以及未来发布的公告均不可污染历史。
    若该流程在 evaluated_at 时点尚无任何已知入池证据，返回空列表。
    """

    evaluated_utc = evaluated_at.astimezone(timezone.utc)
    evaluated_str = ocds.format_utc(evaluated_utc)

    eligible: list[_ParsedRelease] = []
    has_future_evidence = False
    for row in evidence_rows:
        rel_dt = parse_utc_timestamp(row["release_date"])
        obs_dt = parse_utc_timestamp(row["observed_at"])
        if obs_dt > evaluated_utc or rel_dt > evaluated_utc:
            has_future_evidence = True
            continue
        eligible.append(_parse_release_row(row, rel_dt))

    if not eligible:
        return []

    # 按来源时间升序分批；同一微秒时间戳的公告放在同一批以检测并发冲突
    eligible.sort(key=lambda item: (item.release_date_utc, item.release_id))
    batches: list[tuple[datetime, list[_ParsedRelease]]] = []
    for rel in eligible:
        if batches and batches[-1][0] == rel.release_date_utc:
            batches[-1][1].append(rel)
        else:
            batches.append((rel.release_date_utc, [rel]))

    rounds: dict[str, _RoundState] = {}
    round_first_seen: dict[str, EvidenceRef] = {}

    for _batch_time, batch in batches:
        # 按轮次分配本批公告
        by_round: dict[str, list[tuple[_ParsedRelease, bool]]] = defaultdict(list)
        # 先把本批显式出现的 round_id 建出来，避免同批无 tender.id 的公告漏掉本批新建轮次
        batch_named_rounds = {
            rel.tender_id for rel in batch if rel.tender_id is not None
        }
        known_rounds = set(rounds.keys()) | batch_named_rounds

        for rel in batch:
            if rel.tender_invalid:
                targets = sorted(known_rounds) if known_rounds else [DEFAULT_ROUND]
                for rid in targets:
                    rounds.setdefault(rid, _RoundState())
                    by_round[rid].append((rel, True))
                continue

            if rel.explicit_blank_tender_id and rel.touches_deadline:
                targets = sorted(known_rounds) if known_rounds else [DEFAULT_ROUND]
                for rid in targets:
                    rounds.setdefault(rid, _RoundState())
                    by_round[rid].append((rel, True))
                continue

            if rel.tender_id is not None:
                rounds.setdefault(rel.tender_id, _RoundState())
                round_first_seen.setdefault(
                    rel.tender_id,
                    EvidenceRef(
                        release_id=rel.release_id,
                        release_date=rel.release_date_str,
                        observed_at=rel.observed_at_str,
                        field_path="tender.tenderPeriod.endDate",
                        raw_value=None,
                        notice_url=rel.notice_url,
                        role="context",
                    ),
                )
                by_round[rel.tender_id].append((rel, False))
                continue

            # rel.tender_id is None
            if not rel.touches_deadline:
                # 仅非招标/不触及截止信息的公告，且尚无任何轮次时，记入默认轮次
                if not known_rounds:
                    rounds.setdefault(DEFAULT_ROUND, _RoundState())
                    round_first_seen.setdefault(
                        DEFAULT_ROUND,
                        EvidenceRef(
                            release_id=rel.release_id,
                            release_date=rel.release_date_str,
                            observed_at=rel.observed_at_str,
                            field_path="tender.tenderPeriod.endDate",
                            raw_value=None,
                            notice_url=rel.notice_url,
                            role="context",
                        ),
                    )
                    by_round[DEFAULT_ROUND].append((rel, False))
                continue

            if not known_rounds:
                rounds.setdefault(DEFAULT_ROUND, _RoundState())
                known_rounds.add(DEFAULT_ROUND)
                round_first_seen.setdefault(
                    DEFAULT_ROUND,
                    EvidenceRef(
                        release_id=rel.release_id,
                        release_date=rel.release_date_str,
                        observed_at=rel.observed_at_str,
                        field_path="tender.tenderPeriod.endDate",
                        raw_value=None,
                        notice_url=rel.notice_url,
                        role="context",
                    ),
                )
                by_round[DEFAULT_ROUND].append((rel, False))
            elif len(known_rounds) == 1:
                only = next(iter(known_rounds))
                rounds.setdefault(only, _RoundState())
                by_round[only].append((rel, False))
            else:
                # 已有多个采购轮次，但更正未指明 tender.id → 适用轮次不明
                for rid in sorted(known_rounds):
                    rounds.setdefault(rid, _RoundState())
                    by_round[rid].append((rel, True))

        for rid, items in by_round.items():
            _apply_batch_to_round(rounds[rid], items)

    decisions: list[DecisionDraft] = []
    for round_id in sorted(rounds.keys()):
        rstate = rounds[round_id]
        for lot_id in sorted(rstate.lots.keys()):
            lstate = rstate.lots[lot_id]
            refs = lstate.refs
            if not refs and round_id in round_first_seen:
                refs = (round_first_seen[round_id],)
            outcome, reason_code, reason, deadline_raw, deadline_utc = _decide_lot(
                lstate, evaluated_utc
            )
            decisions.append(
                DecisionDraft(
                    source=source,
                    ocid=ocid,
                    round_id=round_id,
                    lot_id=lot_id,
                    rule_id=RULE_TENDER_DEADLINE,
                    rule_version=rule_version,
                    evaluated_at=evaluated_str,
                    outcome=outcome,
                    reason_code=reason_code,
                    reason=reason,
                    deadline_raw=deadline_raw,
                    deadline_utc=deadline_utc,
                    evidence_refs=refs,
                    has_future_evidence=has_future_evidence,
                )
            )
    return decisions


def _apply_batch_to_round(
    state: _RoundState, items: list[tuple[_ParsedRelease, bool]]
) -> None:
    """将同一时间戳下的一批公告应用到单个采购轮次，并检测同时间冲突。"""

    # 先收集本批所有公告中显式提到的标段，若轮次尚未分标但本批引入了有效标段则切换为分标状态
    valid_lot_ids: list[str] = []
    for rel, round_ambiguous in items:
        if not round_ambiguous and rel.lots_presence == "list" and not rel.unnamed_lots:
            for lid in rel.lot_signals:
                if lid not in valid_lot_ids:
                    valid_lot_ids.append(lid)

    prior_whole: _LotState | None = None
    if valid_lot_ids and not state.lotted:
        prior_whole = state.lots.pop(WHOLE_LOT, _LotState())
        state.lotted = True
        for lid in valid_lot_ids:
            state.lots[lid] = (
                _clone_lot_state(prior_whole)
                if prior_whole.kind == "set"
                else _LotState()
            )
    elif valid_lot_ids and state.lotted:
        for lid in valid_lot_ids:
            state.lots.setdefault(lid, _LotState())

    per_lot_updates: dict[str, list[_Signal]] = defaultdict(list)

    for rel, round_ambiguous in items:
        if round_ambiguous:
            ref = _context_ref(rel, "tender.id", rel.top_signal.raw, role="ambiguous")
            note = (
                "公告 tender 结构无效，无法确认适用采购轮次"
                if rel.tender_invalid
                else "存在多个采购轮次或轮次标识缺失，更正未指明适用轮次"
            )
            sig = _Signal("ambiguous", rel.top_signal.raw, (ref,), note=note)
            for lid in state.lots:
                per_lot_updates[lid].append(sig)
            continue

        if rel.lots_presence == "invalid":
            ref = _context_ref(rel, "tender.lots", None, role="ambiguous")
            sig = _Signal("ambiguous", None, (ref,), note="tender.lots 格式无效，无法确认适用标段")
            for lid in state.lots:
                per_lot_updates[lid].append(sig)
            continue

        if rel.lots_presence == "deleted" and (state.lotted or rel.top_signal.kind != "absent"):
            ref = _context_ref(rel, "tender.lots", None, role="ambiguous")
            sig = _Signal("ambiguous", None, (ref,), note="更正清空了 tender.lots，无法确认适用标段")
            for lid in state.lots:
                per_lot_updates[lid].append(sig)
            continue

        if rel.lots_presence == "empty" and state.lotted:
            ref = _context_ref(rel, "tender.lots", "[]", role="ambiguous")
            sig = _Signal("ambiguous", None, (ref,), note="更正将 tender.lots 置空，无法确认适用标段")
            for lid in state.lots:
                per_lot_updates[lid].append(sig)
            continue

        if rel.has_lots_flag and rel.lots_presence != "list" and not state.lotted:
            ref = _context_ref(rel, "tender.hasLots", "true", role="ambiguous")
            sig = _Signal(
                "ambiguous", rel.top_signal.raw, (ref,),
                note="公告标明分标（hasLots=true）但未提供标段列表，无法确认适用标段",
            )
            for lid in state.lots:
                per_lot_updates[lid].append(sig)
            continue

        if rel.lots_presence == "list":
            if rel.unnamed_lots:
                ref = _context_ref(rel, "tender.lots[].id", None, role="ambiguous")
                sig = _Signal("ambiguous", None, (ref,), note="存在缺少有效标段 ID 的标段条目，适用标段不明")
                for lid in state.lots:
                    per_lot_updates[lid].append(sig)
                continue

            for lid, sigs in rel.lot_signals.items():
                resolved_sig = _merge_lot_signals_within_release(sigs)
                if resolved_sig.kind != "absent":
                    per_lot_updates[lid].append(resolved_sig)
                elif rel.top_signal.kind != "absent":
                    existing = state.lots[lid]
                    if existing.has_own_lot_deadline:
                        # 该标段此前有独立标段截止时间，本次只改了顶层 tenderPeriod 未写标段级截止 → 适用不明
                        ref = _retarget_role(rel.top_signal.refs[0], "ambiguous")
                        per_lot_updates[lid].append(
                            _Signal(
                                "ambiguous",
                                rel.top_signal.raw,
                                (ref,) + existing.refs,
                                note=f"标段 {lid} 已有独立截止时间，更正仅修改顶层 tenderPeriod，适用范围不明",
                            )
                        )
                    else:
                        per_lot_updates[lid].append(rel.top_signal)
            continue

        # rel.lots_presence in ("absent", "empty") 且不涉及 hasLots 冲突
        if rel.top_signal.kind == "absent":
            continue

        if not state.lotted:
            if rel.related_lots is not None:
                ref = _context_ref(rel, "tender.amendments[].relatedLots", None, role="ambiguous")
                per_lot_updates[WHOLE_LOT].append(
                    _Signal("ambiguous", rel.top_signal.raw, (ref,), note="未分标流程出现标段定向引用，适用范围不明")
                )
            else:
                per_lot_updates[WHOLE_LOT].append(rel.top_signal)
        else:
            # 已分标轮次，但更正未附 tender.lots
            if rel.related_lots is not None:
                status, payload = rel.related_lots
                if status == "invalid":
                    ref = _context_ref(rel, "tender.amendments[].relatedLots", None, role="ambiguous")
                    sig = _Signal("ambiguous", rel.top_signal.raw, (ref,), note=str(payload))
                    for lid in state.lots:
                        per_lot_updates[lid].append(sig)
                else:
                    target_ids = payload
                    unknown = [tid for tid in target_ids if tid not in state.lots]
                    if unknown:
                        ref = _context_ref(
                            rel,
                            "tender.amendments[].relatedLots",
                            ",".join(unknown),
                            role="ambiguous",
                        )
                        sig = _Signal(
                            "ambiguous",
                            rel.top_signal.raw,
                            (ref,),
                            note=f"更正引用了未知标段：{', '.join(unknown)}",
                        )
                        for lid in state.lots:
                            per_lot_updates[lid].append(sig)
                    else:
                        for tid in target_ids:
                            per_lot_updates[tid].append(rel.top_signal)
            elif len(state.lots) > 1:
                ref = _retarget_role(rel.top_signal.refs[0], "ambiguous")
                sig = _Signal(
                    "ambiguous",
                    rel.top_signal.raw,
                    (ref,),
                    note="存在多个标段，但更正仅给出顶层 tenderPeriod 且未指明适用标段",
                )
                for lid in state.lots:
                    per_lot_updates[lid].append(sig)
            else:
                only_lot = next(iter(state.lots))
                if state.lots[only_lot].has_own_lot_deadline:
                    ref = _retarget_role(rel.top_signal.refs[0], "ambiguous")
                    per_lot_updates[only_lot].append(
                        _Signal(
                            "ambiguous",
                            rel.top_signal.raw,
                            (ref,) + state.lots[only_lot].refs,
                            note=f"标段 {only_lot} 已有独立截止时间，更正仅修改顶层 tenderPeriod，适用范围不明",
                        )
                    )
                else:
                    per_lot_updates[only_lot].append(rel.top_signal)

    # 合并本批同一标段的更新（多条同时刻公告不一致则判冲突）
    for lid, updates in per_lot_updates.items():
        if not updates:
            continue
        _apply_lot_batch_updates(state.lots[lid], updates)


def _merge_lot_signals_within_release(sigs: list[_Signal]) -> _Signal:
    """合并同一条公告中相同 lot.id 出现的多个条目；若截止信号不一致则判冲突。"""

    active = [s for s in sigs if s.kind != "absent"]
    if not active:
        return sigs[0]
    if len(active) == 1:
        return active[0]
    return _combine_concurrent_signals(active, scope_desc="同一公告内重复标段条目")


def _apply_lot_batch_updates(lstate: _LotState, updates: list[_Signal]) -> None:
    if len(updates) == 1:
        combined = updates[0]
    else:
        combined = _combine_concurrent_signals(updates, scope_desc="同一来源时间的并行更正")

    if combined.kind == "set":
        lstate.kind = "set"
        lstate.raw = combined.raw
        lstate.refs = combined.refs
        lstate.note = ""
        if not combined.from_top_level:
            lstate.has_own_lot_deadline = True
    elif combined.kind == "deleted":
        prior = tuple(_retarget_role(r, "deleted_prior") for r in lstate.refs if r.role == "effective")
        lstate.kind = "deleted"
        lstate.raw = None
        lstate.refs = combined.refs + prior
        lstate.note = combined.note or "后续更正删除或清空了投标截止时间，需核实最新截止安排"
    elif combined.kind == "invalid":
        lstate.kind = "invalid"
        lstate.raw = combined.raw
        lstate.refs = combined.refs
        lstate.note = combined.note
    elif combined.kind == "ambiguous":
        lstate.kind = "ambiguous"
        lstate.raw = combined.raw
        lstate.refs = combined.refs
        lstate.note = combined.note
    elif combined.kind == "conflict":
        lstate.kind = "conflict"
        lstate.raw = None
        lstate.refs = combined.refs
        lstate.note = combined.note


def _combine_concurrent_signals(signals: list[_Signal], *, scope_desc: str) -> _Signal:
    """检测同一时刻多条信号是否一致；不一致时产出 conflict 信号并保留全部冲突证据。"""

    all_refs = tuple(ref for sig in signals for ref in sig.refs)
    if any(sig.kind == "conflict" for sig in signals):
        return _Signal(
            "conflict",
            None,
            tuple(_retarget_role(r, "conflict") for r in all_refs),
            note=f"{scope_desc}存在未解决的截止时间冲突，需核实原文",
        )
    if any(sig.kind == "ambiguous" for sig in signals):
        notes = "；".join(dict.fromkeys(sig.note for sig in signals if sig.note))
        return _Signal("ambiguous", None, all_refs, note=notes or "适用范围不明")

    kinds = {sig.kind for sig in signals}
    if kinds == {"deleted"}:
        return _Signal("deleted", None, all_refs, note="多条同时刻更正均删除了截止时间")
    if kinds == {"set"}:
        keys = {_signal_equivalence_key(sig.raw) for sig in signals}
        if len(keys) == 1:
            from_top = all(sig.from_top_level for sig in signals)
            return _Signal("set", signals[0].raw, all_refs, from_top_level=from_top)

    values = [
        f"{sig.refs[0].release_id}:{sig.raw if sig.kind == 'set' else sig.kind}"
        for sig in signals
        if sig.refs
    ]
    return _Signal(
        "conflict",
        None,
        tuple(_retarget_role(r, "conflict") for r in all_refs),
        note=f"{scope_desc}给出的截止信息冲突（{' vs '.join(values)}），需核实有效版本",
    )


def _signal_equivalence_key(raw: str | None) -> tuple[str, str]:
    if raw is None:
        return ("none", "")
    parsed = _parse_deadline(raw)
    if parsed.kind == "exact" and parsed.exact_utc is not None:
        return ("exact", ocds.format_utc(parsed.exact_utc))
    return (parsed.kind, raw)


def _decide_lot(
    lstate: _LotState, evaluated_utc: datetime
) -> tuple[str, str, str, str | None, str | None]:
    if lstate.kind == "missing":
        return (
            OUTCOME_VERIFY,
            "missing_deadline",
            "缺少投标截止时间，需核实公告或标段文件",
            None,
            None,
        )
    if lstate.kind == "deleted":
        return (
            OUTCOME_VERIFY,
            "deadline_deleted",
            lstate.note or "后续更正删除或清空了投标截止时间，需核实最新截止安排",
            None,
            None,
        )
    if lstate.kind == "ambiguous":
        return (
            OUTCOME_VERIFY,
            "ambiguous_scope",
            lstate.note or "适用范围不明，需核实对应轮次与标段",
            lstate.raw,
            None,
        )
    if lstate.kind == "conflict":
        return (
            OUTCOME_VERIFY,
            "conflicting_evidence",
            lstate.note or "截止时间证据冲突未解，需核实有效更正版本",
            None,
            None,
        )
    if lstate.kind == "invalid":
        return (
            OUTCOME_VERIFY,
            "invalid_deadline",
            lstate.note or f"截止时间格式无效（{lstate.raw!r}），需核实原文",
            lstate.raw,
            None,
        )

    assert lstate.kind == "set" and lstate.raw is not None
    parsed = _parse_deadline(lstate.raw)
    if parsed.kind == "invalid":
        return (
            OUTCOME_VERIFY,
            "invalid_deadline",
            f"截止时间格式无法解析（{lstate.raw!r}），需核实公告或标段文件中的准确时间",
            lstate.raw,
            None,
        )

    if parsed.kind == "exact":
        assert parsed.exact_utc is not None
        deadline_utc_str = ocds.format_utc(parsed.exact_utc)
        if evaluated_utc < parsed.exact_utc:
            return (
                OUTCOME_PASS,
                "before_deadline",
                f"评估时点早于明确截止时间 {deadline_utc_str}，可继续检查其他条件",
                lstate.raw,
                deadline_utc_str,
            )
        if evaluated_utc == parsed.exact_utc:
            return (
                OUTCOME_REJECT,
                "at_deadline",
                f"评估时点已达到明确截止时刻 {deadline_utc_str}，淘汰本轮投标",
                lstate.raw,
                deadline_utc_str,
            )
        return (
            OUTCOME_REJECT,
            "past_deadline",
            f"评估时点已超过明确截止时间 {deadline_utc_str}，淘汰本轮投标",
            lstate.raw,
            deadline_utc_str,
        )

    if parsed.kind == "date_only":
        assert parsed.earliest_utc is not None and parsed.latest_utc is not None
        earliest_str = ocds.format_utc(parsed.earliest_utc)
        latest_str = ocds.format_utc(parsed.latest_utc)
        if evaluated_utc < parsed.earliest_utc:
            return (
                OUTCOME_PASS,
                "before_deadline_date_only",
                f"截止字段仅到日精度（{lstate.raw}），但评估时点早于全时区最早可能截止时刻 {earliest_str}",
                lstate.raw,
                None,
            )
        if evaluated_utc >= parsed.latest_utc:
            return (
                OUTCOME_REJECT,
                "past_deadline_date_only",
                f"截止字段仅到日精度（{lstate.raw}），且评估时点已不早于全时区最晚可能截止时刻 {latest_str}，淘汰本轮投标",
                lstate.raw,
                None,
            )
        return (
            OUTCOME_VERIFY,
            "insufficient_precision_date_only",
            f"截止字段只有日期 {lstate.raw}（无具体时刻与时区），时间精度不足以判定，需检查公告或标段文件中的准确时间",
            lstate.raw,
            None,
        )

    # naive datetime（有时刻但缺少时区）
    assert parsed.earliest_utc is not None and parsed.latest_utc is not None
    earliest_str = ocds.format_utc(parsed.earliest_utc)
    latest_str = ocds.format_utc(parsed.latest_utc)
    if evaluated_utc < parsed.earliest_utc:
        return (
            OUTCOME_PASS,
            "before_deadline_naive",
            f"截止时间缺少时区（{lstate.raw}），但评估时点早于全时区最早可能时刻 {earliest_str}",
            lstate.raw,
            None,
        )
    if evaluated_utc >= parsed.latest_utc:
        return (
            OUTCOME_REJECT,
            "past_deadline_naive",
            f"截止时间缺少时区（{lstate.raw}），且评估时点已不早于全时区最晚可能时刻 {latest_str}，淘汰本轮投标",
            lstate.raw,
            None,
        )
    return (
        OUTCOME_VERIFY,
        "missing_timezone",
        f"截止时间 {lstate.raw} 缺少时区，评估时点落入跨时区不确定区间（{earliest_str} – {latest_str}），需核实时区与准确时间",
        lstate.raw,
        None,
    )


def _parse_deadline(raw: str) -> _ParsedDeadline:
    if _DATE_ONLY_RE.match(raw):
        try:
            day = date.fromisoformat(raw)
        except ValueError:
            return _ParsedDeadline("invalid", None, None, None)
        earliest = datetime(day.year, day.month, day.day, 0, 0, tzinfo=EARLIEST_TZ).astimezone(
            timezone.utc
        )
        latest = datetime(day.year, day.month, day.day, 0, 0, tzinfo=LATEST_TZ).astimezone(
            timezone.utc
        ) + timedelta(days=1)
        return _ParsedDeadline("date_only", None, earliest, latest)

    if _AWARE_DT_RE.match(raw):
        try:
            moment = datetime.fromisoformat(raw)
        except ValueError:
            return _ParsedDeadline("invalid", None, None, None)
        if moment.tzinfo is None:
            return _ParsedDeadline("invalid", None, None, None)
        utc = moment.astimezone(timezone.utc)
        return _ParsedDeadline("exact", utc, utc, utc)

    if _NAIVE_DT_RE.match(raw):
        try:
            naive = datetime.fromisoformat(raw)
        except ValueError:
            return _ParsedDeadline("invalid", None, None, None)
        earliest = naive.replace(tzinfo=EARLIEST_TZ).astimezone(timezone.utc)
        latest = naive.replace(tzinfo=LATEST_TZ).astimezone(timezone.utc)
        return _ParsedDeadline("naive", None, earliest, latest)

    return _ParsedDeadline("invalid", None, None, None)


def _parse_release_row(row, rel_dt: datetime) -> _ParsedRelease:
    release_id = row["release_id"]
    release_date_str = row["release_date"]
    observed_at_str = row["observed_at"]
    notice_url = row["notice_url"]
    raw_obj = json.loads(row["raw_json"])

    tender_val = raw_obj.get("tender")
    if tender_val is None:
        tender = {}
        tender_invalid = False
    elif isinstance(tender_val, dict):
        tender = tender_val
        tender_invalid = False
    else:
        tender = {}
        tender_invalid = True

    tender_id, explicit_blank_tender_id = _extract_id(tender, "id")
    top_signal = _extract_period_signal(
        tender,
        field_prefix="tender",
        release_id=release_id,
        release_date=release_date_str,
        observed_at=observed_at_str,
        notice_url=notice_url,
        from_top_level=True,
    )
    has_lots_flag = tender.get("hasLots") is True
    lots_presence, lot_signals, unnamed_lots = _extract_lots(
        tender,
        release_id=release_id,
        release_date=release_date_str,
        observed_at=observed_at_str,
        notice_url=notice_url,
    )
    related_lots = _extract_related_lots(raw_obj, tender)
    touches_deadline = (
        top_signal.kind != "absent"
        or lots_presence in ("deleted", "invalid", "list")
        or (lots_presence == "empty")
        or has_lots_flag
        or related_lots is not None
    )
    return _ParsedRelease(
        release_id=release_id,
        release_date_str=release_date_str,
        release_date_utc=rel_dt,
        observed_at_str=observed_at_str,
        notice_url=notice_url,
        tender_id=tender_id,
        explicit_blank_tender_id=explicit_blank_tender_id,
        tender_invalid=tender_invalid,
        top_signal=top_signal,
        has_lots_flag=has_lots_flag,
        lots_presence=lots_presence,
        lot_signals=lot_signals,
        unnamed_lots=unnamed_lots,
        related_lots=related_lots,
        touches_deadline=touches_deadline,
    )


def _extract_id(obj: dict, key: str) -> tuple[str | None, bool]:
    """返回 (合法非空 ID, 是否显式提供了空/非法 ID)。"""

    if key not in obj:
        return None, False
    val = obj[key]
    if val is None or isinstance(val, bool):
        return None, True
    if isinstance(val, int):
        return str(val), False
    if isinstance(val, str):
        stripped = val.strip()
        if not stripped:
            return None, True
        return stripped, False
    return None, True


def _extract_period_signal(
    container: dict,
    *,
    field_prefix: str,
    release_id: str,
    release_date: str,
    observed_at: str,
    notice_url: str | None,
    from_top_level: bool,
) -> _Signal:
    if "tenderPeriod" not in container:
        return _Signal("absent", None, (), from_top_level=from_top_level)
    period = container["tenderPeriod"]
    path = f"{field_prefix}.tenderPeriod"
    if period is None:
        ref = EvidenceRef(
            release_id, release_date, observed_at, path, None, notice_url, role="effective"
        )
        return _Signal(
            "deleted",
            None,
            (ref,),
            note=f"更正将 {path} 置空（null），删除了原有投标截止时间",
            from_top_level=from_top_level,
        )
    if not isinstance(period, dict):
        ref = EvidenceRef(
            release_id, release_date, observed_at, path, str(period), notice_url, role="effective"
        )
        return _Signal(
            "invalid",
            str(period),
            (ref,),
            note=f"{path} 格式无效（非对象），需核实原文",
            from_top_level=from_top_level,
        )
    if not period:
        ref = EvidenceRef(
            release_id, release_date, observed_at, path, "{}", notice_url, role="effective"
        )
        return _Signal(
            "deleted",
            None,
            (ref,),
            note=f"更正将 {path} 置为空对象，清空了投标截止时间",
            from_top_level=from_top_level,
        )
    if "endDate" not in period:
        return _Signal("absent", None, (), from_top_level=from_top_level)
    end_path = f"{path}.endDate"
    end_val = period["endDate"]
    if end_val is None or (isinstance(end_val, str) and not end_val.strip()):
        ref = EvidenceRef(
            release_id,
            release_date,
            observed_at,
            end_path,
            "" if end_val == "" else None,
            notice_url,
            role="effective",
        )
        return _Signal(
            "deleted",
            None,
            (ref,),
            note=f"更正将 {end_path} 删除或置空，需核实最新截止时间",
            from_top_level=from_top_level,
        )
    if not isinstance(end_val, str):
        ref = EvidenceRef(
            release_id,
            release_date,
            observed_at,
            end_path,
            str(end_val),
            notice_url,
            role="effective",
        )
        return _Signal(
            "invalid",
            str(end_val),
            (ref,),
            note=f"{end_path} 应为日期时间字符串，实际为 {type(end_val).__name__}",
            from_top_level=from_top_level,
        )
    ref = EvidenceRef(
        release_id, release_date, observed_at, end_path, end_val, notice_url, role="effective"
    )
    return _Signal("set", end_val, (ref,), from_top_level=from_top_level)


def _extract_lots(
    tender: dict,
    *,
    release_id: str,
    release_date: str,
    observed_at: str,
    notice_url: str | None,
) -> tuple[str, dict[str, list[_Signal]], bool]:
    if "lots" not in tender:
        return "absent", {}, False
    lots = tender["lots"]
    if lots is None:
        return "deleted", {}, False
    if not isinstance(lots, list):
        return "invalid", {}, False
    if not lots:
        return "empty", {}, False

    lot_signals: dict[str, list[_Signal]] = defaultdict(list)
    unnamed = False
    for index, lot in enumerate(lots):
        if not isinstance(lot, dict):
            unnamed = True
            continue
        lot_id, bad = _extract_id(lot, "id")
        if lot_id is None or bad:
            unnamed = True
            continue
        sig = _extract_period_signal(
            lot,
            field_prefix=f"tender.lots[id={lot_id}]",
            release_id=release_id,
            release_date=release_date,
            observed_at=observed_at,
            notice_url=notice_url,
            from_top_level=False,
        )
        lot_signals[lot_id].append(sig)
    return "list", dict(lot_signals), unnamed


def _extract_related_lots(raw_obj: dict, tender: dict) -> tuple[str, object] | None:
    """从 tender.amendments[].relatedLots 或顶层 relatedLots 提取显式标段定向列表。"""

    found = False
    collected: list[str] = []

    amendments = tender.get("amendments")
    if isinstance(amendments, list):
        for item in amendments:
            if isinstance(item, dict) and "relatedLots" in item:
                found = True
                ok, result = _parse_lot_id_list(item["relatedLots"])
                if not ok:
                    return ("invalid", f"更正中 relatedLots 无效：{result}")
                collected.extend(result)

    if "relatedLots" in tender:
        found = True
        ok, result = _parse_lot_id_list(tender["relatedLots"])
        if not ok:
            return ("invalid", f"tender.relatedLots 无效：{result}")
        collected.extend(result)

    if "relatedLots" in raw_obj:
        found = True
        ok, result = _parse_lot_id_list(raw_obj["relatedLots"])
        if not ok:
            return ("invalid", f"relatedLots 无效：{result}")
        collected.extend(result)

    if not found:
        return None
    deduped = tuple(dict.fromkeys(collected))
    if not deduped:
        return ("invalid", "更正中 relatedLots 为空，无法确认适用标段")
    return ("valid", deduped)


def _parse_lot_id_list(value) -> tuple[bool, list[str] | str]:
    if not isinstance(value, list) or not value:
        return False, "应为非空标段 ID 列表"
    result: list[str] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (str, int)):
            return False, "包含非法标段 ID"
        text = str(item).strip()
        if not text:
            return False, "包含空白标段 ID"
        result.append(text)
    return True, result


def _context_ref(
    rel: _ParsedRelease, field_path: str, raw_value: str | None, *, role: str
) -> EvidenceRef:
    return EvidenceRef(
        release_id=rel.release_id,
        release_date=rel.release_date_str,
        observed_at=rel.observed_at_str,
        field_path=field_path,
        raw_value=raw_value,
        notice_url=rel.notice_url,
        role=role,
    )


def _retarget_role(ref: EvidenceRef, role: str) -> EvidenceRef:
    return EvidenceRef(
        release_id=ref.release_id,
        release_date=ref.release_date,
        observed_at=ref.observed_at,
        field_path=ref.field_path,
        raw_value=ref.raw_value,
        notice_url=ref.notice_url,
        role=role,
    )


def _clone_lot_state(state: _LotState) -> _LotState:
    return _LotState(
        kind=state.kind,
        raw=state.raw,
        refs=state.refs,
        note=state.note,
        has_own_lot_deadline=state.has_own_lot_deadline,
    )
