"""工作台概览（只读，仅 GET）：已配置管理工作台、未配置冻结报告的实例，首页的工作概览取这里。

与 /api/v1/overview?mode=real（冻结快照、批次库与运营库）是两种互不回退的来源：冻结报告一经配置，
首页仍读冻结报告；只有能力发现明确 write_enabled=true 且 frozen_report=false 时，首页才读本接口。
数字不另算：探测、商机分组计数与运行计数分别调用 /api/v1/admin/scouts、/opportunities、/analytics
背后的同一方法。需求线索（demand_* 表，旧需求工作台读模型）与工作台商机分表存放，另列且不计入商机统计，
与商机计数共用本次读取的 as_of。
需求批次的限时有效报价率取 demand_pilot 的同一份复算，独立于冻结报告：核心没给 quote_rate（旧接口缺字段）时
为 null，这里不补算；合计的比率复用 demand_evidence.rate_block，与批次同一处计算。只读：不启动探测、不写库、
不输出文件路径或凭据。
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from pigsy_scout import demand_evidence, demand_pilot

from . import admin
from .admin import Admin
from .opportunities import ManageGroup

NOTICE = (
    "本实例已配置管理工作台、未配置冻结报告：工作概览读取管理工作台的实时统计。"
    "商机统计只覆盖工作台条目（跨 Scout 去重后的商机），不含需求线索；需求线索来源另列，互不计入。"
    "需求线索按成熟批次统计买家需求确认率，分母为零时显示暂无数据。"
    "需求线索的限时有效报价率按需求批次复算，列在需求线索来源内。"
)
DataOrigin = Literal["operational", "simulated", "mixed"]
PathType = Literal["procurement", "creator"]
DataClass = Literal["operational", "simulated"]
SCOUT_KEYS = ("scout_id", "name", "path_type", "scout_status", "last_run_status", "discovered_count")
POOLED_KEYS = ("path_type", "source", "scout_id", "data_class")
RUN_KEYS = ("total", "succeeded", "failed", "in_progress")
DEMAND_BATCH_KEYS = ("batch_id", "title", "leads", "evidence", "matured", "immatured", "buyer_confirmed",
                     "validated", "observation_end_utc")
DEMAND_TOTAL_KEYS = ("leads", "evidence", "matured", "immatured", "buyer_confirmed", "validated")
QUOTE_COUNT_KEYS = ("numerator", "denominator", "immature", "late")
QUOTE_RATE_KEYS = (*QUOTE_COUNT_KEYS, "rate")


class WorkbenchScout(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scout_id: str
    name: str
    path_type: PathType
    scout_status: str
    last_run_status: str
    discovered_count: int | None = Field(description="该 Scout 去重后的累计发现条目数；旧记录没有时为 null")


class WorkbenchScouts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    enabled: int
    items: list[WorkbenchScout]


class PooledBySource(BaseModel):
    """入池计数按原始来源：跨 Scout 去重后的商机按首次入池的路径、来源连接器、Scout 与数据性质归组，每条只计一次。"""

    model_config = ConfigDict(extra="forbid")

    path_type: PathType
    source: str = Field(description="来源连接器（首次入池）")
    scout_id: str = Field(description="首次入池所属 Scout")
    data_class: DataClass
    leads: int


class WorkbenchOpportunities(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int = Field(description="跨 Scout 去重后的商机数，与 /api/v1/admin/opportunities 的 total 一致")
    active: int = Field(description="未淘汰的商机数（不含 rejected）")
    by_status: list[ManageGroup]
    by_path_type: list[ManageGroup]
    by_source: list[PooledBySource]
    matured: int = Field(description="观察期（336 小时）已满的工作台条目数；实时口径，不是冻结批次的成熟分母")
    immatured: int


class WorkbenchRuns(BaseModel):
    """采集运行计数，取自 /api/v1/admin/analytics 的同一份汇总；运行次数与去重商机数分列。"""

    model_config = ConfigDict(extra="forbid")

    total: int
    succeeded: int
    failed: int
    in_progress: int


class QuoteRate(BaseModel):
    """需求批次的限时有效报价率：取 demand_pilot 的同一份复算，这里只透传，不另算。"""

    model_config = ConfigDict(extra="forbid")

    numerator: int = Field(ge=0, description="报价时限内同时取得有效报价与买家推进的需求数")
    denominator: int = Field(ge=0, description="报价时限已满的已确认需求数")
    immature: int = Field(ge=0, description="报价期未满的需求数")
    late: int = Field(ge=0, description="超期才取得有效报价关联推进且未成功的成熟需求数")
    rate: float | None = Field(ge=0, le=1, description="numerator ÷ denominator；分母为 0 时为 null")


class DemandConfirmationRate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    numerator: int = Field(ge=0, description="分母中在观察期内取得买家确认的线索数")
    denominator: int = Field(ge=0, description="观察期已满的全部或已联系线索数")
    rate: float | None = Field(ge=0, le=1, description="分母为零时为 null")


class DemandRates(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_rate: DemandConfirmationRate | None = Field(default=None, description="成熟需求线索的买家需求确认率")
    contacted_confirmation_rate: DemandConfirmationRate | None = Field(default=None, description="成熟已联系线索中的确认率")


class DemandLeadBatch(DemandRates):
    model_config = ConfigDict(extra="forbid")

    batch_id: str
    title: str
    leads: int
    evidence: int
    matured: int
    immatured: int
    buyer_confirmed: int
    validated: int
    observation_end_utc: str
    quote_rate: QuoteRate | None = Field(
        default=None, description="该需求批次的限时有效报价率；需求批次未给出时为 null，不补算")


class DemandLeads(DemandRates):
    """需求线索来源（demand_* 表，旧需求工作台读模型）：与工作台商机分表存放，不计入商机统计。"""

    model_config = ConfigDict(extra="forbid")

    state: Literal["ok", "none", "unavailable"] = Field(
        description="ok 有需求线索批次；none 工作台库没有需求线索批次；unavailable 读取失败，只给原因码")
    reason_code: str | None
    batches: list[DemandLeadBatch]
    leads: int
    evidence: int
    matured: int
    immatured: int
    buyer_confirmed: int
    validated: int
    quote_rate: QuoteRate | None = Field(
        default=None,
        description="各需求批次按分子、分母相加后的合计，不平均各批比率；有批次未给出或读取失败时为 null")


class WorkbenchOverviewData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_kind: Literal["workbench"]
    data_origin: DataOrigin = Field(description="工作台商机的数据性质，与商机中心同口径")
    replay_only: bool
    notice: str
    scouts: WorkbenchScouts
    opportunities: WorkbenchOpportunities
    runs: WorkbenchRuns
    demand_leads: DemandLeads


def _quote_rate(state: dict) -> dict | None:
    """核心给的 quote_rate 只投影约定的五个字段；没给（旧接口缺字段）时为 None，这里不补算。"""

    raw = state.get("quote_rate")
    return None if raw is None else {key: raw[key] for key in QUOTE_RATE_KEYS}


def _quote_total(rates: list[dict | None]) -> dict | None:
    """各批次按分子、分母相加后交给核心 rate_block 出比率，不平均各批比率，精度与批次一致；
    有批次没给时合计不给，不拿部分批次冒充全部。"""

    if any(rate is None for rate in rates):
        return None
    return demand_evidence.rate_block(**{key: sum(rate[key] for rate in rates) for key in QUOTE_COUNT_KEYS})


CONFIRMATION_KEYS = ("confirmation_rate", "contacted_confirmation_rate")


def _confirmation_total(states: list[dict], key: str) -> dict | None:
    """只有所有批次均已提供对应读数时才汇总，不能用当前 buyer_confirmed 反算。"""
    if not states or any(state.get(key) is None for state in states):
        return None
    return demand_pilot.confirmation_rate_block(
        sum(state[key]["numerator"] for state in states),
        sum(state[key]["denominator"] for state in states),
    )


def demand_leads(workbench_db: Path, as_of: str | None = None) -> dict:
    """需求线索按批次实查；给了读取时点就与本次概览的商机计数共用同一个 as_of。
    读不了只报原因码，不退回 0 冒充「没有」。"""

    try:
        # 没给读取时点时保持原调用。给了就按 api 层同一写法转成带时区的 UTC 时刻：核心只收 datetime，
        # 不能把 admin.read_time() 的字符串或 naive 时间直接传过去
        states = (demand_pilot.list_states(workbench_db) if as_of is None else demand_pilot.list_states(
            workbench_db, as_of=datetime.fromisoformat(as_of.replace("Z", "+00:00"))))
        rates = [_quote_rate(state) for state in states]
        confirmations = {key: _confirmation_total(states, key) for key in CONFIRMATION_KEYS}
    except (demand_pilot.DemandPilotError, sqlite3.Error, OSError, ValueError, KeyError):
        # 异常原文可能带本机路径，一律不进响应
        return {"state": "unavailable", "reason_code": "demand_leads_unavailable", "batches": [],
                **dict.fromkeys(DEMAND_TOTAL_KEYS, 0), "quote_rate": None,
                **dict.fromkeys(CONFIRMATION_KEYS)}
    return {"state": "ok" if states else "none", "reason_code": None,
            "batches": [{**{key: state[key] for key in DEMAND_BATCH_KEYS if key != "title"},
                         **{key: state.get(key) for key in CONFIRMATION_KEYS},
                         "title": admin.sanitize(state["title"]), "quote_rate": rate}
                        for state, rate in zip(states, rates)],
            **{key: sum(state[key] for state in states) for key in DEMAND_TOTAL_KEYS},
            "quote_rate": _quote_total(rates), **confirmations}


def build(state: Admin) -> dict:
    """探测、商机与运行计数都取自已验收的同一方法；需求线索另列。只读，绝不触发探测或写库。"""

    as_of = admin.read_time()
    scouts = state.scouts()
    by_status = state.opportunities.list(as_of=as_of, group_by="status")
    by_path_type = state.opportunities.list(as_of=as_of, group_by="path_type")
    items = by_status["items"]
    pooled: Counter[tuple, int] = Counter(
        tuple(item[key] for key in POOLED_KEYS) for item in items)
    runs = state.analytics.query()["scouts"]["summary"]["runs"]
    matured = sum(1 for item in items if item["progress"]["matured"])
    return {
        "source_kind": "workbench", "data_origin": by_status["data_origin"],
        "replay_only": bool(state.wb.replay_only), "notice": NOTICE,
        "scouts": {"total": scouts["total"], "enabled": scouts["enabled"],
                   "items": [{key: item[key] for key in SCOUT_KEYS} for item in scouts["items"]]},
        "opportunities": {
            "total": len(items), "active": sum(1 for item in items if item["status"] != "rejected"),
            "by_status": by_status["groups"], "by_path_type": by_path_type["groups"],
            "by_source": [dict(zip(POOLED_KEYS, key), leads=count) for key, count in sorted(pooled.items())],
            "matured": matured, "immatured": len(items) - matured,
        },
        "runs": {key: runs[key] for key in RUN_KEYS},
        "demand_leads": demand_leads(state.config.workbench_db, as_of),
    }
