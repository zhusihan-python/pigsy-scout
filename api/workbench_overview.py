"""工作台概览（只读，仅 GET）：已配置管理工作台、未配置冻结报告的实例，首页的工作概览取这里。

与 /api/v1/overview?mode=real（冻结快照、批次库与运营库）是两种互不回退的来源：冻结报告一经配置，
首页仍读冻结报告；只有能力发现明确 write_enabled=true 且 frozen_report=false 时，首页才读本接口。
数字不另算：探测、商机分组计数与运行计数分别调用 /api/v1/admin/scouts、/opportunities、/analytics
背后的同一方法。需求线索（demand_* 表，旧需求工作台读模型）与工作台商机分表存放，另列且不计入商机统计。
只读：不启动探测、不写库、不输出文件路径或凭据。
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from pigsy_scout import demand_pilot

from . import admin
from .admin import Admin
from .opportunities import ManageGroup

NOTICE = (
    "本实例已配置管理工作台、未配置冻结报告：工作概览读取管理工作台的实时统计。"
    "商机统计只覆盖工作台条目（跨 Scout 去重后的商机），不含需求线索；需求线索来源另列，互不计入。"
    "买家需求确认率与限时有效报价率只按冻结批次复算，这里显示暂无数据，不用工作台条目折算。"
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


class DemandLeadBatch(BaseModel):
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


class DemandLeads(BaseModel):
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


def demand_leads(workbench_db: Path) -> dict:
    """需求线索按批次实查；读不了只报原因码，不退回 0 冒充「没有」。"""

    try:
        states = demand_pilot.list_states(workbench_db)
    except (demand_pilot.DemandPilotError, sqlite3.Error, OSError, ValueError, KeyError):
        # 异常原文可能带本机路径，一律不进响应
        return {"state": "unavailable", "reason_code": "demand_leads_unavailable", "batches": [],
                **dict.fromkeys(DEMAND_TOTAL_KEYS, 0)}
    return {"state": "ok" if states else "none", "reason_code": None,
            "batches": [{**{key: state[key] for key in DEMAND_BATCH_KEYS if key != "title"},
                         "title": admin.sanitize(state["title"])} for state in states],
            **{key: sum(state[key] for state in states) for key in DEMAND_TOTAL_KEYS}}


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
        "demand_leads": demand_leads(state.config.workbench_db),
    }
