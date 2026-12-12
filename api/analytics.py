"""UI 2.0 工作台只读数据分析（M8-A）：Scout 效能与项目净收益偏差。

只从显式管理配置（--admin-config）指定的工作台读取现状数据，与 M3 /api/v1/metrics 的冻结批次
报告严格分离，不跨库拼接、不启动探测、不写任何业务或管理表、不泄露本地路径或凭据。

- Scout 效能（A1、A2）：按 Scout 与版本分列采集运行、定时增量运行、去重商机与实时验证进度；
  严格区分运行次数与去重商机数；跨 Scout / 跨版本重复发现归属首次入池者（合计等于全局去重商机），
  另列各自触达与跨 Scout 共有数；实时状态明确标明不替代冻结批次成熟率。
- 项目收益（A4）：按冻结 W3 基准估算与同口径同周期最新实际记录计算净收益偏差（实际 − 预估）；
  周期口径参照 webfollow_w5.py:983–990：primary 须与基准周期严格相等，restock 允许以基准周期为前缀；
  同项目同口径按实际完整周期分别取最新一条记录（同秒按 actuals_recorded 事件序号 event_seq）并分组，
  避免不同补货批次相互覆盖；严格按数据性质、币种、实际完整周期、口径（primary 首批/整批 vs restock 补货）分列，
  绝不跨币种或跨周期相加；缺失实际与不可比（含非法周期）单列，所有未知金额严格为 null、不填零。
"""

from __future__ import annotations

import contextlib
import json
import math
import sqlite3
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from pigsy_scout import metrics as metrics_mod
from pigsy_scout import ocds, rules, validation, webfollow
from pigsy_scout.webfollow import FollowError
from pigsy_scout.webfollow_w5 import HandoverStore, _baseline_section

from . import admin
from .admin import AdminError
from .projects import STAGE_LABELS, ProjectCenter

AnalyticsDataClass = Literal["operational", "simulated"]
AnalyticsPathType = Literal["procurement", "creator"]
AnalyticsScope = Literal["primary", "restock"]
VarianceDirection = Literal["above_estimate", "below_estimate", "on_estimate"]
VarianceStatus = Literal["comparable", "missing_actual", "incomparable"]

SCOPE_LABELS: dict[str, str] = {"primary": "首批/整批", "restock": "补货"}
PATH_TYPES = ("procurement", "creator")
RECENT_RUN_LIMIT = 10
OPP_ID_LIMIT = 20

REALTIME_NOTICE = (
    "工作台数据分析读取当前工作台实时状态，不替代冻结批次的买家需求确认率与限时有效报价率；"
    "两类数据各自独立，不跨库拼接。"
)
SCOUT_ATTRIBUTION_RULE = (
    "同一商机按数据性质与需求规范键去重，只计一次；跨 Scout 或跨版本重复发现时，"
    "归属首次入池（first_pooled_at 最早，同刻按主发现运行）的 Scout 与版本（attributed_opportunities，"
    "各 Scout 合计等于全局去重商机数）。另列该 Scout/版本触达的去重商机数（touched_opportunities）"
    "及与其他 Scout 共有的商机数（shared_with_other_scouts），供对照且不直接相加。"
)
TIME_RANGE_RULE = (
    "按运行发生时刻（started_at 优先，缺失取 created_at）筛选运行记录，"
    "按首次入池时刻（first_pooled_at）筛选商机，按启动实施时刻（started_at）筛选项目；"
    "未指定时间范围时统计工作台全部历史记录截至当前读取时刻。"
)
VARIANCE_RULE = (
    "净收益偏差 = 实际净收益 − 冻结预估净收益（正数表示实际高于预估，负数表示实际低于预估）；"
    "primary 须与基准周期严格相等，restock 补货允许以基准周期为前缀；"
    "同一项目、同一口径、同一实际完整周期取最新一条实际记录（同秒按 actuals_recorded 事件序号 event_seq），"
    "避免不同补货批次相互覆盖；"
    "严格按数据性质、币种、实际完整周期、口径（首批/整批 vs 补货）分列汇总，绝不跨币种或跨周期相加；"
    "缺失实际与不可比（含非法周期）单列，所有未知金额保持 null、不填零。"
)


# ---------------------------------------------------------------- 契约模型


class AnalyticsMetric(BaseModel):
    """比率在分母为 0 时为 null，state 为 no_data。"""

    model_config = ConfigDict(extra="forbid")

    numerator: int
    denominator: int
    rate: float | None
    state: Literal["ok", "no_data"]


class AnalyticsAppliedFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data_class: AnalyticsDataClass | None
    scout_id: str | None
    version_id: str | None
    path_type: AnalyticsPathType | None
    currency: str | None = Field(description="仅作用于项目收益模块")
    scope: AnalyticsScope | None = Field(description="仅作用于项目收益模块")
    window_from: str | None
    window_to: str | None


class AnalyticsVersionOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_id: str
    version_num: int
    version_tag: str


class AnalyticsScoutOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scout_id: str
    name: str
    path_type: AnalyticsPathType
    versions: list[AnalyticsVersionOption]


class AnalyticsFilterOptions(BaseModel):
    """筛选前的工作台可选值集合，便于筛选激活时保留下拉选项。"""

    model_config = ConfigDict(extra="forbid")

    data_classes: list[AnalyticsDataClass]
    path_types: list[AnalyticsPathType]
    scouts: list[AnalyticsScoutOption]
    currencies: list[str]
    scopes: list[AnalyticsScope]


class AnalyticsTimeRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["all", "window"]
    window_from: str | None
    window_to: str | None
    as_of: str
    observed_run_from: str | None
    observed_run_to: str | None
    observed_opportunity_from: str | None
    observed_opportunity_to: str | None
    rule: str


class CollectionRunCounts(BaseModel):
    """采集运行（run-*）计数；与去重商机数严格分列。"""

    model_config = ConfigDict(extra="forbid")

    total: int
    succeeded: int
    failed: int
    blocked: int
    in_progress: int
    retried: int = Field(description="通过重试发起的运行次数（retry_of_run_id 非空）")
    success_rate: AnalyticsMetric = Field(description="已结束采集运行中的成功比率（succeeded ÷ (succeeded + failed + blocked)）")
    latest_run_id: str | None
    latest_run_status: str | None
    latest_run_at: str | None
    recent_run_ids: list[str] = Field(description="最近采集运行 id（最多 10 条，新的在前），可回跳运行详情")


class ScheduleRunCounts(BaseModel):
    """定时增量运行（sch-*）计数；与采集运行分开统计。"""

    model_config = ConfigDict(extra="forbid")

    total: int
    succeeded: int
    failed: int = Field(description="失败与进程中断（failed + interrupted）")
    partial: int
    blocked: int
    in_progress: int
    retried: int = Field(description="重试发起的定时增量运行次数（retry_of 非空）")
    recent_run_ids: list[str] = Field(description="最近定时增量运行 id（最多 10 条，新的在前）")


class ValidationProgressCounts(BaseModel):
    """实时验证进度计数（基于归属该项的去重商机，九态互斥完备）；不替代冻结成熟率。"""

    model_config = ConfigDict(extra="forbid")

    total_opportunities: int
    no_task: int
    in_progress: int
    unconfirmed: int
    confirmed_awaiting_quote: int
    confirmed_no_valid_quote: int
    quoted_only: int
    closed: int
    advanced: int
    rejected: int
    expired: int
    withdrawn: int
    buyer_confirmed_live: int = Field(description="实时已有买家确认事件的去重商机数（非冻结成熟率）")


class ScoutVersionEfficacy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scout_id: str
    version_id: str
    version_num: int | None
    version_tag: str
    created_at: str | None
    runs: CollectionRunCounts
    schedule_runs: ScheduleRunCounts
    attributed_opportunities: int = Field(description="首次入池归属该版本的去重商机数")
    touched_opportunities: int = Field(description="该版本至少发现过一次的去重商机数（重跑不重复计）")
    shared_with_other_scouts: int = Field(description="该版本触达的商机中同时被其他 Scout 发现的去重商机数")
    validation: ValidationProgressCounts
    opportunity_ids: list[str] = Field(description="归属该版本的商机 id（最多 20 条，用于回跳商机中心）")
    opportunity_ids_total: int
    opportunity_ids_truncated: bool
    shared_opportunity_ids: list[str] = Field(description="跨 Scout 共有的商机 id（最多 20 条）")


class ScoutEfficacyItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scout_id: str
    name: str
    path_type: AnalyticsPathType
    scout_status: str
    data_classes: list[AnalyticsDataClass]
    active_version_id: str | None
    latest_version_id: str | None
    runs: CollectionRunCounts
    schedule_runs: ScheduleRunCounts
    attributed_opportunities: int = Field(description="首次入池归属该 Scout 的去重商机数；各 Scout 合计等于全局去重商机数")
    touched_opportunities: int = Field(description="该 Scout 至少发现过一次的去重商机数（重跑不重复计）")
    shared_with_other_scouts: int = Field(description="该 Scout 触达的商机中同时被其他 Scout 发现的去重商机数")
    validation: ValidationProgressCounts
    opportunity_ids: list[str] = Field(description="归属该 Scout 的商机 id（最多 20 条）")
    opportunity_ids_total: int
    opportunity_ids_truncated: bool
    shared_opportunity_ids: list[str] = Field(description="跨 Scout 共有的商机 id（最多 20 条）")
    versions: list[ScoutVersionEfficacy]


class ScoutEfficacySummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_scouts: int
    scouts_with_runs: int
    runs: CollectionRunCounts
    schedule_runs: ScheduleRunCounts
    deduplicated_opportunities: int = Field(description="筛选范围内的全局去重商机数，与运行次数分开展示")
    cross_scout_shared_opportunities: int = Field(description="被两个及以上 Scout 共同发现的去重商机数")
    validation: ValidationProgressCounts
    attribution_rule: str
    realtime_notice: str


class ScoutEfficacyBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: ScoutEfficacySummary
    items: list[ScoutEfficacyItem]


class ProjectVarianceItem(BaseModel):
    """单条（项目 × 口径）的净收益偏差或缺失/不可比记录；未知金额严格为 null，不填零。"""

    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(description="项目管理 id（prj-*），用于回跳项目详情")
    opportunity_id: str | None = Field(description="商机中心 id（wbop-*）；历史商机不在中心时为 null")
    title: str
    path_type: AnalyticsPathType | None
    data_class: AnalyticsDataClass
    stage: str
    stage_label: str
    scout_id: str
    scout_name: str
    version_id: str
    version_tag: str | None
    owner: str
    assessment_id: str | None
    model_id: str | None
    started_at: str
    delivered_at: str | None
    updated_at: str
    scope: AnalyticsScope
    scope_label: str
    status: VarianceStatus
    reason_code: str | None
    reason: str | None
    currency: str | None
    period: str | None
    baseline_integrity_ok: bool
    reconciliation_ok: bool | None
    actual_id: str | None
    actual_recorded_at: str | None
    actual_event_seq: int | None = Field(description="最新实际记录对应的 actuals_recorded 事件序号（同秒定序依据）")
    actuals_count: int = Field(description="该项目本口径累计登记的实际记录条数；只以最新一条算偏差")
    estimated_net: float | None
    actual_net: float | None
    net_variance: float | None = Field(description="实际净收益 − 冻结预估净收益；缺失或不可比时为 null")
    direction: VarianceDirection | None
    estimated_revenue: float | None
    actual_revenue: float | None
    revenue_variance: float | None
    estimated_total_cost: float | None
    actual_total_cost: float | None
    total_cost_variance: float | None
    estimated_labor_hours: float | None
    actual_labor_hours: float | None
    labor_hours_variance: float | None
    estimated_peak_cash: float | None
    actual_peak_cash: float | None
    peak_cash_variance: float | None
    estimated_roi: float | None
    actual_roi: float | None


class ProjectVarianceGroup(BaseModel):
    """严格按（数据性质, 币种, 周期, 口径）分列的净收益偏差汇总；无样本时金额为 null、state 为 no_data。"""

    model_config = ConfigDict(extra="forbid")

    data_class: AnalyticsDataClass
    currency: str
    period: str
    scope: AnalyticsScope
    scope_label: str
    state: Literal["ok", "no_data"]
    comparable_samples: int
    missing_actual_count: int
    incomparable_count: int
    estimated_net_total: float | None
    actual_net_total: float | None
    net_variance_total: float | None
    average_net_variance: float | None
    direction: VarianceDirection | None
    estimated_revenue_total: float | None
    actual_revenue_total: float | None
    revenue_variance_total: float | None
    estimated_total_cost_total: float | None
    actual_total_cost_total: float | None
    total_cost_variance_total: float | None
    above_estimate_count: int
    below_estimate_count: int
    on_estimate_count: int
    project_ids: list[str]


class ProjectProfitSummary(BaseModel):
    """项目收益汇总计数；不跨币种、不跨周期、不跨口径相加金额。"""

    model_config = ConfigDict(extra="forbid")

    total_projects: int
    total_entries: int
    comparable_samples: int
    missing_actual_count: int
    incomparable_count: int
    group_count: int
    currencies: list[str]
    mixed_currencies: bool
    variance_rule: str


class ProjectProfitBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: ProjectProfitSummary
    groups: list[ProjectVarianceGroup]
    comparable: list[ProjectVarianceItem]
    missing_actual: list[ProjectVarianceItem]
    incomparable: list[ProjectVarianceItem]


class AdminAnalyticsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_kind: Literal["workbench"]
    replay_only: bool
    realtime_notice: str
    applied_filters: AnalyticsAppliedFilters
    filter_options: AnalyticsFilterOptions
    time_range: AnalyticsTimeRange
    scouts: ScoutEfficacyBlock
    projects: ProjectProfitBlock


# ---------------------------------------------------------------- 辅助函数


def _metric(numerator: int, denominator: int) -> dict:
    return {
        "numerator": numerator,
        "denominator": denominator,
        "rate": metrics_mod._rate(numerator, denominator),
        "state": "no_data" if denominator == 0 else "ok",
    }


def _finite(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if math.isfinite(val) else None


def _r6(value: float | None) -> float | None:
    return None if value is None else round(value, 6)


def _diff(actual: float | None, estimated: float | None) -> float | None:
    if actual is None or estimated is None:
        return None
    return round(actual - estimated, 6)


def _direction(variance: float | None) -> str | None:
    if variance is None:
        return None
    if variance > 1e-9:
        return "above_estimate"
    if variance < -1e-9:
        return "below_estimate"
    return "on_estimate"


def _norm_period(value) -> str | None:
    return str(value or "").strip() or None


def _period_matches(scope: str, ref_period: str, act_period: str | None) -> bool:
    """周期口径校验（与 pigsy_scout.webfollow_w5.HandoverStore.record_actuals 一致）：
    primary 须与基准周期严格相等；restock 允许以基准周期为前缀（如「首批定制 · 补货第1批」）。
    """

    if not act_period:
        return False
    if scope == "primary":
        return act_period == ref_period
    if scope == "restock":
        return act_period.startswith(ref_period)
    return False


def _parse_bound(text: str | None, name: str) -> tuple[datetime | None, str | None]:
    if text is None:
        return None, None
    try:
        dt = rules.parse_evaluated_at(text)
    except ValueError as exc:
        raise AdminError(422, "invalid_parameter", f"{name}：{exc}") from None
    return dt, ocds.format_utc(dt)


def _in_window(ts: str | None, from_dt: datetime | None, to_dt: datetime | None) -> bool:
    if from_dt is None and to_dt is None:
        return True
    if not ts:
        return False
    try:
        moment = rules.parse_utc_timestamp(ts)
    except ValueError:
        return False
    if from_dt is not None and moment < from_dt:
        return False
    if to_dt is not None and moment > to_dt:
        return False
    return True


def _run_timestamp(run: dict) -> str:
    return str(run.get("started_at") or run.get("created_at") or "")


def _collection_counts(runs: list[dict]) -> dict:
    ordered = sorted(runs, key=lambda r: (_run_timestamp(r), r["run_id"]), reverse=True)
    succeeded = sum(1 for r in ordered if r["status"] == "succeeded")
    failed = sum(1 for r in ordered if r["status"] == "failed")
    blocked = sum(1 for r in ordered if r["status"] == "blocked")
    in_progress = sum(1 for r in ordered if r["status"] in ("queued", "running"))
    retried = sum(1 for r in ordered if r.get("retry_of_run_id"))
    latest = ordered[0] if ordered else None
    return {
        "total": len(ordered),
        "succeeded": succeeded,
        "failed": failed,
        "blocked": blocked,
        "in_progress": in_progress,
        "retried": retried,
        "success_rate": _metric(succeeded, succeeded + failed + blocked),
        "latest_run_id": latest["run_id"] if latest else None,
        "latest_run_status": latest["status"] if latest else None,
        "latest_run_at": _run_timestamp(latest) or None if latest else None,
        "recent_run_ids": [r["run_id"] for r in ordered[:RECENT_RUN_LIMIT]],
    }


def _schedule_counts(runs: list[dict]) -> dict:
    ordered = sorted(runs, key=lambda r: (str(r.get("started_at") or ""), r["run_id"]), reverse=True)
    return {
        "total": len(ordered),
        "succeeded": sum(1 for r in ordered if r["status"] == "succeeded"),
        "failed": sum(1 for r in ordered if r["status"] in ("failed", "interrupted")),
        "partial": sum(1 for r in ordered if r["status"] == "partial"),
        "blocked": sum(1 for r in ordered if r["status"] == "blocked"),
        "in_progress": sum(1 for r in ordered if r["status"] == "running"),
        "retried": sum(1 for r in ordered if r.get("retry_of")),
        "recent_run_ids": [r["run_id"] for r in ordered[:RECENT_RUN_LIMIT]],
    }


def _validation_counts(entries: list[dict]) -> dict:
    counts = {
        "no_task": 0,
        "unconfirmed": 0,
        "confirmed_awaiting_quote": 0,
        "confirmed_no_valid_quote": 0,
        "quoted_only": 0,
        "advanced": 0,
        "rejected": 0,
        "expired": 0,
        "withdrawn": 0,
    }
    confirmed_live = 0
    for entry in entries:
        state = entry["validation_state"]
        if state in counts:
            counts[state] += 1
        else:
            counts["unconfirmed"] += 1
        if entry["buyer_confirmed_live"]:
            confirmed_live += 1
    in_progress = (
        counts["unconfirmed"]
        + counts["confirmed_awaiting_quote"]
        + counts["confirmed_no_valid_quote"]
        + counts["quoted_only"]
    )
    closed = counts["advanced"] + counts["rejected"] + counts["expired"] + counts["withdrawn"]
    return {
        "total_opportunities": len(entries),
        "no_task": counts["no_task"],
        "in_progress": in_progress,
        "unconfirmed": counts["unconfirmed"],
        "confirmed_awaiting_quote": counts["confirmed_awaiting_quote"],
        "confirmed_no_valid_quote": counts["confirmed_no_valid_quote"],
        "quoted_only": counts["quoted_only"],
        "closed": closed,
        "advanced": counts["advanced"],
        "rejected": counts["rejected"],
        "expired": counts["expired"],
        "withdrawn": counts["withdrawn"],
        "buyer_confirmed_live": confirmed_live,
    }


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone() is not None


# ---------------------------------------------------------------- 只读分析中心


class AnalyticsCenter:
    """管理工作台的只读数据分析：Scout 效能与项目净收益偏差。绝不写库、绝不触发探测。"""

    def __init__(self, wb, opportunities, projects: ProjectCenter, schedule_store) -> None:
        self.wb = wb
        self.opp = opportunities
        self.projects = projects
        self.schedule_store = schedule_store

    def _connect_ro(self) -> sqlite3.Connection:
        conn = sqlite3.connect(f"{self.wb.db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _all_schedule_runs(self) -> list[dict]:
        with contextlib.closing(self._connect_ro()) as conn:
            if not _has_table(conn, "scout_schedule_runs"):
                return []
            rows = conn.execute(
                "SELECT run_id, scout_id, version_id, trigger_kind, retry_of, planned_for, "
                "started_at, finished_at, status, requests "
                "FROM scout_schedule_runs ORDER BY started_at DESC, run_id DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def _actuals_event_seq(self, handover_ids: list[str]) -> dict[str, int]:
        if not handover_ids:
            return {}
        marks = ",".join("?" for _ in handover_ids)
        with contextlib.closing(self._connect_ro()) as conn:
            if not _has_table(conn, "webfollow_handover_events"):
                return {}
            rows = conn.execute(
                f"SELECT event_seq, payload_json FROM webfollow_handover_events "
                f"WHERE handover_id IN ({marks}) AND event_type = 'actuals_recorded'",
                handover_ids,
            ).fetchall()
        seq: dict[str, int] = {}
        for row in rows:
            try:
                actual_id = json.loads(row["payload_json"]).get("actual_id")
            except (TypeError, ValueError):
                actual_id = None
            if actual_id:
                seq[str(actual_id)] = int(row["event_seq"])
        return seq

    def _infer_version_classes(self, scouts_detail: dict[str, dict], runs: list[dict],
                               sources_by_id: dict[str, dict]) -> dict[str, set[str]]:
        """每个版本归属的数据性质集合（先看采集运行事实，再看版本登记数据源的 access_mode）。"""

        classes: dict[str, set[str]] = {}
        for run in runs:
            classes.setdefault(run["version_id"], set()).add(webfollow.normalize_data_class(run["data_class"]))
        for detail in scouts_detail.values():
            for ver in detail.get("versions") or []:
                vid = ver["version_id"]
                src_id = ((ver.get("config") or {}).get("source") or {}).get("source_id")
                src = sources_by_id.get(src_id) if src_id else None
                mode = (src or {}).get("access_mode")
                if mode == "replay_file":
                    classes.setdefault(vid, set()).add("simulated")
                elif mode in ("api", "youtube_data_api"):
                    classes.setdefault(vid, set()).add("operational")
        return classes

    def query(
        self,
        *,
        data_class: str | None = None,
        scout_id: str | None = None,
        version_id: str | None = None,
        path_type: str | None = None,
        currency: str | None = None,
        scope: str | None = None,
        window_from: str | None = None,
        window_to: str | None = None,
    ) -> dict:
        as_of = admin.read_time()
        from_dt, from_norm = _parse_bound(window_from, "window_from")
        to_dt, to_norm = _parse_bound(window_to, "window_to")
        if from_dt is not None and to_dt is not None and from_dt > to_dt:
            raise AdminError(422, "invalid_parameter", "window_from 不能晚于 window_to")

        # 读取工作台全部基础只读视图
        raw_scouts = [sc for sc in self.wb.list_scouts() if sc.get("path_type") in PATH_TYPES]
        scouts_detail: dict[str, dict] = {}
        all_versions: dict[str, dict] = {}
        for sc in raw_scouts:
            detail = self.wb.get_scout(sc["scout_id"])
            scouts_detail[sc["scout_id"]] = detail
            for ver in detail.get("versions") or []:
                all_versions[ver["version_id"]] = {**ver, "scout_id": sc["scout_id"]}

        if scout_id is not None and scout_id not in scouts_detail:
            raise AdminError(422, "scout_unknown", "指定的 Scout 不存在")
        if version_id is not None and version_id not in all_versions:
            raise AdminError(422, "version_unknown", "指定的 Scout 版本不存在")

        sources_by_id = {s["source_id"]: s for s in self.wb.list_sources()}
        all_runs = self.wb.list_runs(limit=-1)
        runs_by_id = {r["run_id"]: r for r in all_runs}
        all_schedule_runs = self._all_schedule_runs()
        snap = self.opp._snapshot(as_of)
        all_handovers = self.projects.hs.list_handovers()
        event_seq_map = self._actuals_event_seq([h["handover_id"] for h in all_handovers])

        version_classes = self._infer_version_classes(scouts_detail, all_runs, sources_by_id)
        scout_classes: dict[str, set[str]] = {}
        for sid, detail in scouts_detail.items():
            cls_set: set[str] = set()
            for ver in detail.get("versions") or []:
                cls_set |= version_classes.get(ver["version_id"], set())
            for r in all_runs:
                if r["scout_id"] == sid:
                    cls_set.add(webfollow.normalize_data_class(r["data_class"]))
            scout_classes[sid] = cls_set

        # 组装全部去重商机条目（只算一次，供 Scout 效能与项目定位复用）
        opp_entries = self._build_opportunity_entries(snap, runs_by_id, all_versions)
        for entry in opp_entries:
            scout_classes.setdefault(entry["primary_scout_id"], set()).add(entry["data_class"])

        # 预建全部项目条目（供筛选选项与项目模块复用）
        opp_briefs = {
            (row["data_class"], row["opportunity_key"]): self.opp.brief(snap, row)
            for row in snap.rows
        }
        all_project_entries = self._build_project_entries(
            all_handovers, opp_briefs, scouts_detail, all_versions, event_seq_map
        )

        # 筛选前可选项
        present_dc = {
            *(webfollow.normalize_data_class(r["data_class"]) for r in all_runs),
            *(e["data_class"] for e in opp_entries),
            *(h["data_class"] for h in all_handovers),
            *(c for cs in scout_classes.values() for c in cs),
        }
        present_currencies = sorted({e["currency"] for e, _ in all_project_entries if e["currency"]})
        present_scopes = [s for s in ("primary", "restock") if any(e["scope"] == s for e, _ in all_project_entries)]
        filter_options = {
            "data_classes": [dc for dc in ("operational", "simulated") if dc in present_dc],
            "path_types": [pt for pt in PATH_TYPES if any(d["path_type"] == pt for d in scouts_detail.values())],
            "scouts": [
                {
                    "scout_id": sid,
                    "name": scouts_detail[sid]["name"],
                    "path_type": scouts_detail[sid]["path_type"],
                    "versions": [
                        {"version_id": v["version_id"], "version_num": v["version_num"], "version_tag": v["version_tag"]}
                        for v in sorted(scouts_detail[sid].get("versions") or [],
                                        key=lambda v: v["version_num"], reverse=True)
                    ],
                }
                for sid in sorted(scouts_detail)
            ],
            "currencies": present_currencies,
            "scopes": present_scopes,
        }

        # --- Scout 效能块 ---
        scouts_block, observed_runs, observed_opps = self._build_scouts_block(
            scouts_detail=scouts_detail,
            scout_classes=scout_classes,
            version_classes=version_classes,
            all_versions=all_versions,
            all_runs=all_runs,
            all_schedule_runs=all_schedule_runs,
            opp_entries=opp_entries,
            data_class=data_class,
            scout_id=scout_id,
            version_id=version_id,
            path_type=path_type,
            from_dt=from_dt,
            to_dt=to_dt,
        )

        # --- 项目收益块 ---
        projects_block = self._build_projects_block(
            all_project_entries,
            data_class=data_class,
            scout_id=scout_id,
            version_id=version_id,
            path_type=path_type,
            currency=currency,
            scope=scope,
            from_dt=from_dt,
            to_dt=to_dt,
        )

        time_range = {
            "mode": "window" if (from_dt is not None or to_dt is not None) else "all",
            "window_from": from_norm,
            "window_to": to_norm,
            "as_of": as_of,
            "observed_run_from": min(observed_runs) if observed_runs else None,
            "observed_run_to": max(observed_runs) if observed_runs else None,
            "observed_opportunity_from": min(observed_opps) if observed_opps else None,
            "observed_opportunity_to": max(observed_opps) if observed_opps else None,
            "rule": TIME_RANGE_RULE,
        }
        applied_filters = {
            "data_class": data_class,
            "scout_id": scout_id,
            "version_id": version_id,
            "path_type": path_type,
            "currency": currency.strip().upper() if currency and currency.strip() else None,
            "scope": scope,
            "window_from": from_norm,
            "window_to": to_norm,
        }
        return admin.sanitize_config_output({
            "source_kind": "workbench",
            "replay_only": bool(self.wb.replay_only),
            "realtime_notice": REALTIME_NOTICE,
            "applied_filters": applied_filters,
            "filter_options": filter_options,
            "time_range": time_range,
            "scouts": scouts_block,
            "projects": projects_block,
        })

    # ------------------------------------------------------------ Scout 效能构建

    def _resolve_disc_version(self, disc: dict, runs_by_id: dict[str, dict],
                              all_versions: dict[str, dict]) -> tuple[str, str]:
        vid = str(disc.get("version_id") or "")
        vtag = str(disc.get("version_tag") or "")
        if not vid and disc.get("run_id") in runs_by_id:
            run = runs_by_id[disc["run_id"]]
            vid = str(run.get("version_id") or "")
            vtag = vtag or str(run.get("version_tag") or "")
        if vid in all_versions and not vtag:
            vtag = str(all_versions[vid].get("version_tag") or "")
        return vid or "(unversioned)", vtag or vid or "未记录版本"

    @staticmethod
    def _validation_state(visible: list[tuple[dict, list[dict], dict]]) -> str:
        """读取时点可见的验证状态。选任务的规则与商机中心的 _validation 相同：优先第一条此刻仍 open 的
        任务，否则最后一条；open 与状态都取还原到读取时点的结果。没有任务是 no_task。"""

        if not visible:
            return "no_task"
        opened = [derived for task, _, derived in visible if task["status"] == "open"]
        return (opened[0] if opened else visible[-1][2])["state"]

    def _build_opportunity_entries(self, snap, runs_by_id: dict[str, dict],
                                   all_versions: dict[str, dict]) -> list[dict]:
        """每个去重商机一条。buyer_confirmed_live 与 validation_state 走同一条领域层可见性规则
        （webfollow._derive_task_at，与商机中心的状态、逐条进度相同）：事件的发生时刻与记录时刻都不晚于
        快照读取时点（含边界）才纳入，晚录的事件到之后的时点才出现，读取时点尚不可见的确认不会让商机
        提前进入已确认各态。每个任务只还原一次，两处读数共用。buyer_confirmed_live 是实时读数，不看
        观察期是否成熟。
        """
        entries = []
        for row in snap.rows:
            primary = next(
                d for d in row["discoveries"]
                if d["run_id"] == row["primary_run_id"] and d["item_key"] == row["primary_item_key"]
            )
            tasks = self.opp._tasks_of(snap, row)
            visible = [webfollow._derive_task_at(t, snap.events.get(t["task_id"], []), snap.as_of)
                       for t in tasks]
            buyer_confirmed_live = any(
                validation.confirmation_of(vis_events) is not None for _, vis_events, _ in visible
            )
            p_vid, p_vtag = self._resolve_disc_version(primary, runs_by_id, all_versions)
            touched_scouts = sorted({d["scout_id"] for d in row["discoveries"] if d.get("scout_id")})
            touched_versions: set[tuple[str, str]] = set()
            for disc in row["discoveries"]:
                if disc.get("scout_id"):
                    d_vid, _ = self._resolve_disc_version(disc, runs_by_id, all_versions)
                    touched_versions.add((disc["scout_id"], d_vid))
            entries.append({
                "opportunity_id": self.opp.opportunity_id(row["data_class"], row["lead_key"]),
                "data_class": row["data_class"],
                "path_type": self.opp._path_type(primary),
                "first_pooled_at": row["first_pooled_at"],
                "primary_scout_id": primary["scout_id"],
                "primary_version_id": p_vid,
                "primary_version_tag": p_vtag,
                "touched_scouts": touched_scouts,
                "touched_versions": touched_versions,
                "shared_across_scouts": len(touched_scouts) > 1,
                "validation_state": self._validation_state(visible),
                "buyer_confirmed_live": buyer_confirmed_live,
            })
        return entries

    def _build_scouts_block(
        self,
        *,
        scouts_detail: dict[str, dict],
        scout_classes: dict[str, set[str]],
        version_classes: dict[str, set[str]],
        all_versions: dict[str, dict],
        all_runs: list[dict],
        all_schedule_runs: list[dict],
        opp_entries: list[dict],
        data_class: str | None,
        scout_id: str | None,
        version_id: str | None,
        path_type: str | None,
        from_dt: datetime | None,
        to_dt: datetime | None,
    ) -> tuple[dict, list[str], list[str]]:
        # 筛选 Scout 集合
        target_sids = []
        for sid in sorted(scouts_detail):
            detail = scouts_detail[sid]
            if scout_id is not None and sid != scout_id:
                continue
            if path_type is not None and detail["path_type"] != path_type:
                continue
            if version_id is not None and all_versions[version_id]["scout_id"] != sid:
                continue
            if data_class is not None and data_class not in scout_classes.get(sid, set()):
                continue
            target_sids.append(sid)
        target_sid_set = set(target_sids)

        # 筛选采集运行
        filtered_runs = []
        for run in all_runs:
            if run["scout_id"] not in target_sid_set:
                continue
            if version_id is not None and run["version_id"] != version_id:
                continue
            if data_class is not None and webfollow.normalize_data_class(run["data_class"]) != data_class:
                continue
            if not _in_window(_run_timestamp(run), from_dt, to_dt):
                continue
            filtered_runs.append(run)

        # 筛选定时增量运行
        filtered_sch_runs = []
        for srun in all_schedule_runs:
            if srun["scout_id"] not in target_sid_set:
                continue
            if version_id is not None and srun["version_id"] != version_id:
                continue
            if data_class is not None:
                v_classes = version_classes.get(srun["version_id"]) or scout_classes.get(srun["scout_id"], set())
                if data_class not in v_classes:
                    continue
            if not _in_window(srun.get("started_at"), from_dt, to_dt):
                continue
            filtered_sch_runs.append(srun)

        # 筛选商机（时间范围、数据性质、路径；再按目标 Scout/版本归属与触达分开统计）
        scoped_opps = [
            e for e in opp_entries
            if (data_class is None or e["data_class"] == data_class)
            and (path_type is None or e["path_type"] == path_type)
            and _in_window(e["first_pooled_at"], from_dt, to_dt)
        ]

        # 全局汇总以「首次入池归属落在当前筛选 Scout/版本集合内」的去重商机为准，保证各行 attributed 之和等于汇总
        summary_opps = [
            e for e in scoped_opps
            if e["primary_scout_id"] in target_sid_set
            and (version_id is None or e["primary_version_id"] == version_id)
        ]

        items = []
        for sid in target_sids:
            detail = scouts_detail[sid]
            s_runs = [r for r in filtered_runs if r["scout_id"] == sid]
            s_sch = [r for r in filtered_sch_runs if r["scout_id"] == sid]
            s_attr = [
                e for e in scoped_opps
                if e["primary_scout_id"] == sid
                and (version_id is None or e["primary_version_id"] == version_id)
            ]
            s_touched = [
                e for e in scoped_opps
                if sid in e["touched_scouts"]
                and (version_id is None or (sid, version_id) in e["touched_versions"])
            ]
            s_shared = [e for e in s_touched if e["shared_across_scouts"]]

            # 版本清单：该 Scout 的版本（若指定 version_id 则只含该版本），并兼容未归入版本表的历史/未记录版本
            ver_map = {v["version_id"]: v for v in detail.get("versions") or []}
            vids: set[str] = set()
            if version_id is not None:
                if version_id in ver_map:
                    vids.add(version_id)
            else:
                vids.update(ver_map)
                vids.update(r["version_id"] for r in s_runs)
                vids.update(r["version_id"] for r in s_sch if r.get("version_id"))
                vids.update(e["primary_version_id"] for e in s_attr)
                vids.update(vid for sc_i, vid in (tv for e in s_touched for tv in e["touched_versions"]) if sc_i == sid)

            version_rows = []
            for vid in sorted(
                vids,
                key=lambda k: (ver_map[k]["version_num"] if k in ver_map else -1, k),
                reverse=True,
            ):
                vmeta = ver_map.get(vid)
                v_runs = [r for r in s_runs if r["version_id"] == vid]
                v_sch = [r for r in s_sch if r["version_id"] == vid]
                v_attr = [e for e in s_attr if e["primary_version_id"] == vid]
                v_touched = [e for e in s_touched if (sid, vid) in e["touched_versions"]]
                v_shared = [e for e in v_touched if e["shared_across_scouts"]]
                v_attr_ids = sorted(e["opportunity_id"] for e in v_attr)
                v_shared_ids = sorted(e["opportunity_id"] for e in v_shared)
                v_tag = (
                    vmeta["version_tag"] if vmeta is not None
                    else (v_runs[0]["version_tag"] if v_runs else ("未记录版本" if vid == "(unversioned)" else vid))
                )
                version_rows.append({
                    "scout_id": sid,
                    "version_id": vid,
                    "version_num": vmeta["version_num"] if vmeta is not None else None,
                    "version_tag": v_tag,
                    "created_at": vmeta["created_at"] if vmeta is not None else None,
                    "runs": _collection_counts(v_runs),
                    "schedule_runs": _schedule_counts(v_sch),
                    "attributed_opportunities": len(v_attr),
                    "touched_opportunities": len(v_touched),
                    "shared_with_other_scouts": len(v_shared),
                    "validation": _validation_counts(v_attr),
                    "opportunity_ids": v_attr_ids[:OPP_ID_LIMIT],
                    "opportunity_ids_total": len(v_attr_ids),
                    "opportunity_ids_truncated": len(v_attr_ids) > OPP_ID_LIMIT,
                    "shared_opportunity_ids": v_shared_ids[:OPP_ID_LIMIT],
                })

            s_attr_ids = sorted(e["opportunity_id"] for e in s_attr)
            s_shared_ids = sorted(e["opportunity_id"] for e in s_shared)
            s_dc = ([data_class] if data_class is not None
                    else [dc for dc in ("operational", "simulated") if dc in scout_classes.get(sid, set())])
            items.append({
                "scout_id": sid,
                "name": detail["name"],
                "path_type": detail["path_type"],
                "scout_status": detail["status"],
                "data_classes": s_dc,
                "active_version_id": detail.get("active_version_id"),
                "latest_version_id": detail.get("latest_version_id"),
                "runs": _collection_counts(s_runs),
                "schedule_runs": _schedule_counts(s_sch),
                "attributed_opportunities": len(s_attr),
                "touched_opportunities": len(s_touched),
                "shared_with_other_scouts": len(s_shared),
                "validation": _validation_counts(s_attr),
                "opportunity_ids": s_attr_ids[:OPP_ID_LIMIT],
                "opportunity_ids_total": len(s_attr_ids),
                "opportunity_ids_truncated": len(s_attr_ids) > OPP_ID_LIMIT,
                "shared_opportunity_ids": s_shared_ids[:OPP_ID_LIMIT],
                "versions": version_rows,
            })

        summary = {
            "total_scouts": len(items),
            "scouts_with_runs": sum(1 for item in items if item["runs"]["total"] > 0 or item["schedule_runs"]["total"] > 0),
            "runs": _collection_counts(filtered_runs),
            "schedule_runs": _schedule_counts(filtered_sch_runs),
            "deduplicated_opportunities": len(summary_opps),
            "cross_scout_shared_opportunities": sum(1 for e in summary_opps if e["shared_across_scouts"]),
            "validation": _validation_counts(summary_opps),
            "attribution_rule": SCOUT_ATTRIBUTION_RULE,
            "realtime_notice": REALTIME_NOTICE,
        }
        observed_runs = [ts for ts in ([_run_timestamp(r) for r in filtered_runs]
                                       + [str(r.get("started_at") or "") for r in filtered_sch_runs]) if ts]
        observed_opps = [e["first_pooled_at"] for e in summary_opps if e.get("first_pooled_at")]
        return {"summary": summary, "items": items}, observed_runs, observed_opps

    # ------------------------------------------------------------ 项目净收益偏差构建

    def _build_project_entries(
        self,
        handovers: list[dict],
        opp_briefs: dict[tuple[str, str], dict],
        scouts_detail: dict[str, dict],
        all_versions: dict[str, dict],
        event_seq_map: dict[str, int],
    ) -> list[tuple[dict, bool]]:
        entries: list[tuple[dict, bool]] = []
        for h in handovers:
            dc = h["data_class"]
            key = h["opportunity_key"]
            pid = ProjectCenter.project_id(dc, key)
            brief = opp_briefs.get((dc, key))
            ref = h.get("assessment_ref") or {}
            model_id = str(ref.get("model_id") or "") or None
            path_type = (
                brief["path_type"] if brief is not None
                else ("creator" if (model_id or "").startswith("creator_product")
                      else ("procurement" if model_id else None))
            )
            if path_type not in PATH_TYPES:
                path_type = None
            scout_name = (scouts_detail.get(h["scout_id"]) or {}).get("name") or h["scout_id"]
            version_tag = (all_versions.get(h["version_id"]) or {}).get("version_tag")
            baseline_ok = self.projects._baseline_ok(h)
            actuals = self.projects.hs.list_actuals(key, data_class=dc)

            # 枚举该项目涉及的所有口径：基准已建模的口径 ∪ 实际收支里出现的口径（至少保留 primary）
            baseline_scopes: dict[str, dict] = {}
            for cand_scope in ("primary", "restock"):
                try:
                    sec, _, _ = _baseline_section(ref, scope=cand_scope)
                    baseline_scopes[cand_scope] = sec
                except FollowError:
                    continue
            actual_scopes = {a["scope"] for a in actuals if a.get("scope") in ("primary", "restock")}
            scopes = [s for s in ("primary", "restock") if s in baseline_scopes or s in actual_scopes]
            if not scopes:
                scopes = ["primary"]

            base_meta = {
                "project_id": pid,
                "opportunity_id": brief["opportunity_id"] if brief else None,
                "title": brief["title"] if brief else "",
                "path_type": path_type,
                "data_class": dc,
                "stage": h["stage"],
                "stage_label": STAGE_LABELS.get(h["stage"], h["stage"]),
                "scout_id": h["scout_id"],
                "scout_name": scout_name,
                "version_id": h["version_id"],
                "version_tag": version_tag,
                "owner": h["owner"],
                "assessment_id": h.get("assessment_id"),
                "model_id": model_id,
                "started_at": h["started_at"],
                "delivered_at": h.get("delivered_at"),
                "updated_at": h["updated_at"],
                "baseline_integrity_ok": baseline_ok,
            }

            for sc_name in scopes:
                sc_actuals = [a for a in actuals if a.get("scope") == sc_name]
                if not sc_actuals:
                    entries.append(self._evaluate_project_scope(
                        h=h,
                        base_meta=base_meta,
                        ref=ref,
                        scope=sc_name,
                        base_sec=baseline_scopes.get(sc_name),
                        baseline_ok=baseline_ok,
                        latest=None,
                        actuals_count=0,
                        event_seq_map=event_seq_map,
                    ))
                    continue
                # 按实际完整周期分桶（list_actuals 已按 recorded_at、event_seq 倒序，最新在前），
                # 使同一项目不同补货批次分别保留最新记录并独立分组，避免相互覆盖；同批次多次更新只取最新一条
                by_period: dict[str | None, list[dict]] = {}
                for act in sc_actuals:
                    by_period.setdefault(_norm_period(act.get("period")), []).append(act)
                for period_actuals in by_period.values():
                    entries.append(self._evaluate_project_scope(
                        h=h,
                        base_meta=base_meta,
                        ref=ref,
                        scope=sc_name,
                        base_sec=baseline_scopes.get(sc_name),
                        baseline_ok=baseline_ok,
                        latest=period_actuals[0],
                        actuals_count=len(period_actuals),
                        event_seq_map=event_seq_map,
                    ))
        return entries

    def _evaluate_project_scope(
        self,
        *,
        h: dict,
        base_meta: dict,
        ref: dict,
        scope: str,
        base_sec: dict | None,
        baseline_ok: bool,
        latest: dict | None,
        actuals_count: int,
        event_seq_map: dict[str, int],
    ) -> tuple[dict, bool]:
        ref_currency = str(ref.get("currency") or "").strip() or None
        ref_period = _norm_period(ref.get("period"))
        act_period = _norm_period(latest.get("period")) if latest is not None else None
        period_valid = (
            ref_period is not None
            and (latest is None or _period_matches(scope, ref_period, act_period))
        )
        can_bucket = bool(ref_currency and period_valid)
        est_net = _finite((base_sec or {}).get("net"))
        est_rev = _finite((base_sec or {}).get("revenue"))
        est_cost = _finite((base_sec or {}).get("total_cost"))
        est_hours = _finite((base_sec or {}).get("labor_hours"))
        est_peak = _finite((base_sec or {}).get("peak_cash"))
        est_roi = _finite((base_sec or {}).get("roi"))

        row = {
            **base_meta,
            "scope": scope,
            "scope_label": SCOPE_LABELS[scope],
            "status": "incomparable",
            "reason_code": None,
            "reason": None,
            "currency": ref_currency,
            "period": act_period if latest is not None else ref_period,
            "reconciliation_ok": None,
            "actual_id": latest["actual_id"] if latest else None,
            "actual_recorded_at": latest["recorded_at"] if latest else None,
            "actual_event_seq": event_seq_map.get(latest["actual_id"]) if latest else None,
            "actuals_count": actuals_count,
            "estimated_net": _r6(est_net),
            "actual_net": None,
            "net_variance": None,
            "direction": None,
            "estimated_revenue": _r6(est_rev),
            "actual_revenue": None,
            "revenue_variance": None,
            "estimated_total_cost": _r6(est_cost),
            "actual_total_cost": None,
            "total_cost_variance": None,
            "estimated_labor_hours": _r6(est_hours),
            "actual_labor_hours": None,
            "labor_hours_variance": None,
            "estimated_peak_cash": _r6(est_peak),
            "actual_peak_cash": None,
            "peak_cash_variance": None,
            "estimated_roi": _r6(est_roi),
            "actual_roi": None,
        }

        if not baseline_ok:
            row["reason_code"] = "baseline_integrity_failed"
            row["reason"] = "冻结基准估算指纹异常或原估算记录已变动，不可比"
            return row, can_bucket
        if base_sec is None:
            row["reason_code"] = "baseline_scope_missing"
            row["reason"] = f"冻结基准估算未建模 {SCOPE_LABELS[scope]} 口径，不可比"
            return row, can_bucket
        if ref_currency is None or ref_period is None:
            row["reason_code"] = "baseline_unit_missing"
            row["reason"] = "冻结基准缺少币种或收益周期，不可比"
            return row, False
        if est_net is None or est_rev is None or est_cost is None:
            row["reason_code"] = "unknown_estimate"
            row["reason"] = "冻结基准估算金额缺失，未知不填零，不可比"
            return row, can_bucket

        if latest is None:
            row["status"] = "missing_actual"
            if h["stage"] == "implementation":
                row["reason_code"] = "not_delivered_yet"
                row["reason"] = "项目尚在实施中，尚未交付，暂无实际收支记录"
            elif scope == "restock":
                row["reason_code"] = "actual_not_recorded"
                row["reason"] = "已建模补货情景，尚未登记补货实际收支"
            else:
                row["reason_code"] = "actual_not_recorded"
                row["reason"] = "尚未登记该口径的实际收支记录"
            return row, can_bucket

        act_currency = str(latest.get("currency") or "").strip() or None
        if act_currency != ref_currency:
            row["reason_code"] = "currency_mismatch"
            row["reason"] = f"币种不一致（基准 {ref_currency}，实际 {act_currency or '未知'}），不可比"
            return row, can_bucket
        if not _period_matches(scope, ref_period, act_period):
            row["reason_code"] = "period_mismatch"
            if scope == "restock":
                row["reason"] = (
                    f"补货周期口径不一致（须以基准周期 {ref_period} 为前缀，实际 {act_period or '未知'}），不可比"
                )
            else:
                row["reason"] = f"收益周期不一致（基准 {ref_period}，实际 {act_period or '未知'}），不可比"
            return row, False

        try:
            comp = self.projects.hs.compare_actual_vs_estimate(
                h["opportunity_key"], data_class=h["data_class"], actual_id=latest["actual_id"]
            )
        except FollowError as exc:
            row["reason_code"] = "comparison_failed"
            row["reason"] = admin.sanitize(str(exc)) or "实际与冻结基准对比失败，不可比"
            return row, can_bucket

        if not comp.get("baseline_integrity_ok"):
            row["baseline_integrity_ok"] = False
            row["reason_code"] = "baseline_integrity_failed"
            row["reason"] = "冻结基准估算指纹异常或原估算记录已变动，不可比"
            return row, can_bucket
        reconciliation_ok = bool(comp.get("reconciliation_ok"))
        row["reconciliation_ok"] = reconciliation_ok
        if not reconciliation_ok:
            row["reason_code"] = "reconciliation_failed"
            row["reason"] = "逐项收支差异与净收益差额勾稽不一致，不可比"
            return row, can_bucket

        summary = comp.get("summary") or {}
        c_est_net = _finite(summary.get("estimated_net"))
        c_act_net = _finite(summary.get("actual_net"))
        c_est_rev = _finite(summary.get("estimated_revenue"))
        c_act_rev = _finite(summary.get("actual_revenue"))
        c_est_cost = _finite(summary.get("estimated_total_cost"))
        c_act_cost = _finite(summary.get("actual_total_cost"))
        if None in (c_est_net, c_act_net, c_est_rev, c_act_rev, c_est_cost, c_act_cost):
            row["reason_code"] = "unknown_amount"
            row["reason"] = "预估或实际金额存在未知项，未知不填零，不可比"
            return row, can_bucket

        labor = comp.get("labor_variance") or {}
        c_est_hours = _finite(labor.get("estimated_hours"))
        c_act_hours = _finite(labor.get("actual_hours"))
        c_est_peak = _finite(summary.get("estimated_peak_cash"))
        c_act_peak = _finite(summary.get("actual_peak_cash"))
        c_est_roi = _finite(summary.get("estimated_roi"))
        c_act_roi = _finite(summary.get("actual_roi"))

        net_var = _diff(c_act_net, c_est_net)
        row.update({
            "status": "comparable",
            "reason_code": None,
            "reason": None,
            "estimated_net": _r6(c_est_net),
            "actual_net": _r6(c_act_net),
            "net_variance": net_var,
            "direction": _direction(net_var),
            "estimated_revenue": _r6(c_est_rev),
            "actual_revenue": _r6(c_act_rev),
            "revenue_variance": _diff(c_act_rev, c_est_rev),
            "estimated_total_cost": _r6(c_est_cost),
            "actual_total_cost": _r6(c_act_cost),
            "total_cost_variance": _diff(c_act_cost, c_est_cost),
            "estimated_labor_hours": _r6(c_est_hours),
            "actual_labor_hours": _r6(c_act_hours),
            "labor_hours_variance": _diff(c_act_hours, c_est_hours),
            "estimated_peak_cash": _r6(c_est_peak),
            "actual_peak_cash": _r6(c_act_peak),
            "peak_cash_variance": _diff(c_act_peak, c_est_peak),
            "estimated_roi": _r6(c_est_roi),
            "actual_roi": _r6(c_act_roi),
        })
        return row, True

    def _build_projects_block(
        self,
        all_entries: list[tuple[dict, bool]],
        *,
        data_class: str | None,
        scout_id: str | None,
        version_id: str | None,
        path_type: str | None,
        currency: str | None,
        scope: str | None,
        from_dt: datetime | None,
        to_dt: datetime | None,
    ) -> dict:
        cur_filter = currency.strip().upper() if currency and currency.strip() else None
        filtered = [
            (e, can_bucket) for e, can_bucket in all_entries
            if (data_class is None or e["data_class"] == data_class)
            and (scout_id is None or e["scout_id"] == scout_id)
            and (version_id is None or e["version_id"] == version_id)
            and (path_type is None or e["path_type"] == path_type)
            and (scope is None or e["scope"] == scope)
            and (cur_filter is None or (e["currency"] or "").upper() == cur_filter)
            and _in_window(e["started_at"], from_dt, to_dt)
        ]
        entries = [e for e, _ in filtered]

        comparable = sorted(
            (e for e in entries if e["status"] == "comparable"),
            key=lambda e: (e["actual_recorded_at"] or "", e["actual_event_seq"] or -1,
                           e["project_id"], e["scope"], e["period"] or ""),
            reverse=True,
        )
        missing_actual = sorted(
            (e for e in entries if e["status"] == "missing_actual"),
            key=lambda e: (e["updated_at"], e["project_id"], e["scope"], e["period"] or ""),
            reverse=True,
        )
        incomparable = sorted(
            (e for e in entries if e["status"] == "incomparable"),
            key=lambda e: (e["updated_at"], e["project_id"], e["scope"], e["period"] or ""),
            reverse=True,
        )

        # 严格按（数据性质, 币种, 实际完整周期, 口径）分组；缺币种/周期或非法周期的不可比项只进 incomparable，不污染任何分组
        buckets: dict[tuple[str, str, str, str], list[dict]] = {}
        for entry, can_bucket in filtered:
            if can_bucket and entry["currency"] and entry["period"]:
                gkey = (entry["data_class"], entry["currency"], entry["period"], entry["scope"])
                buckets.setdefault(gkey, []).append(entry)

        groups = []
        for gkey in sorted(buckets, key=lambda k: (k[0], k[1], k[2], 0 if k[3] == "primary" else 1)):
            dc, cur, per, sc_name = gkey
            sub = buckets[gkey]
            comp_sub = [e for e in sub if e["status"] == "comparable"]
            miss_sub = [e for e in sub if e["status"] == "missing_actual"]
            inc_sub = [e for e in sub if e["status"] == "incomparable"]
            if comp_sub:
                est_net_sum = round(sum(e["estimated_net"] for e in comp_sub), 6)
                act_net_sum = round(sum(e["actual_net"] for e in comp_sub), 6)
                net_var_sum = round(act_net_sum - est_net_sum, 6)
                avg_var = round(net_var_sum / len(comp_sub), 6)
                est_rev_sum = round(sum(e["estimated_revenue"] for e in comp_sub), 6)
                act_rev_sum = round(sum(e["actual_revenue"] for e in comp_sub), 6)
                rev_var_sum = round(act_rev_sum - est_rev_sum, 6)
                est_cost_sum = round(sum(e["estimated_total_cost"] for e in comp_sub), 6)
                act_cost_sum = round(sum(e["actual_total_cost"] for e in comp_sub), 6)
                cost_var_sum = round(act_cost_sum - est_cost_sum, 6)
                groups.append({
                    "data_class": dc,
                    "currency": cur,
                    "period": per,
                    "scope": sc_name,
                    "scope_label": SCOPE_LABELS[sc_name],
                    "state": "ok",
                    "comparable_samples": len(comp_sub),
                    "missing_actual_count": len(miss_sub),
                    "incomparable_count": len(inc_sub),
                    "estimated_net_total": est_net_sum,
                    "actual_net_total": act_net_sum,
                    "net_variance_total": net_var_sum,
                    "average_net_variance": avg_var,
                    "direction": _direction(net_var_sum),
                    "estimated_revenue_total": est_rev_sum,
                    "actual_revenue_total": act_rev_sum,
                    "revenue_variance_total": rev_var_sum,
                    "estimated_total_cost_total": est_cost_sum,
                    "actual_total_cost_total": act_cost_sum,
                    "total_cost_variance_total": cost_var_sum,
                    "above_estimate_count": sum(1 for e in comp_sub if e["direction"] == "above_estimate"),
                    "below_estimate_count": sum(1 for e in comp_sub if e["direction"] == "below_estimate"),
                    "on_estimate_count": sum(1 for e in comp_sub if e["direction"] == "on_estimate"),
                    "project_ids": sorted({e["project_id"] for e in comp_sub}),
                })
            else:
                groups.append({
                    "data_class": dc,
                    "currency": cur,
                    "period": per,
                    "scope": sc_name,
                    "scope_label": SCOPE_LABELS[sc_name],
                    "state": "no_data",
                    "comparable_samples": 0,
                    "missing_actual_count": len(miss_sub),
                    "incomparable_count": len(inc_sub),
                    "estimated_net_total": None,
                    "actual_net_total": None,
                    "net_variance_total": None,
                    "average_net_variance": None,
                    "direction": None,
                    "estimated_revenue_total": None,
                    "actual_revenue_total": None,
                    "revenue_variance_total": None,
                    "estimated_total_cost_total": None,
                    "actual_total_cost_total": None,
                    "total_cost_variance_total": None,
                    "above_estimate_count": 0,
                    "below_estimate_count": 0,
                    "on_estimate_count": 0,
                    "project_ids": [],
                })

        currencies = sorted({e["currency"] for e in entries if e["currency"]})
        summary = {
            "total_projects": len({e["project_id"] for e in entries}),
            "total_entries": len(entries),
            "comparable_samples": len(comparable),
            "missing_actual_count": len(missing_actual),
            "incomparable_count": len(incomparable),
            "group_count": len(groups),
            "currencies": currencies,
            "mixed_currencies": len(currencies) > 1,
            "variance_rule": VARIANCE_RULE,
        }
        return {
            "summary": summary,
            "groups": groups,
            "comparable": comparable,
            "missing_actual": missing_actual,
            "incomparable": incomparable,
        }
