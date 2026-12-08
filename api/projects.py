"""UI 2.0 项目管理（M7-A）：商机的实施 → 交付 → 维护（含返工、回访）与交付后的实际收支复盘。

项目与交接记录一一对应，键为（数据类别, 商机规范键）。阶段流转、启动资格、按冻结版本的证据要求和
实际收支对比全部复用 webfollow_w5.HandoverStore；这里只做契约模型、读模型、定位与写入编排：
- 只经显式管理配置开放，沿用管理前缀的写保护、BEGIN IMMEDIATE 事务、版本冲突（409）与幂等键。
  交接写入与动作登记在同一事务内：失败或冲突不留部分写入。
- 项目动作只写交接、交接事件与实际收支表，不写验证事件，不改变买家确认与限时报价两项指标。
- 实际收支里未知的收入、成本、数量、工时不记零：请求里以 null 表示未知，登记被拒（422）并指出缺哪几项；
  0 只表示确认无此项。币种与周期须同实施基准一致，由 HandoverStore 核对。
- 商机与项目双向定位：项目 id 由（数据类别, 商机规范键）确定；商机详情的 handover 块给出项目 id、
  能否启动实施及原因，项目详情给出商机中心的商机 id。块里建议的估算是 HandoverStore 会接受为实施基准的那一条
  （已精算，且与通过验证的任务同运行、同条目），默认的合格基准在前、情景按序。
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import sqlite3
import uuid
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

from . import admin
from .admin import AdminError
from pigsy_scout import webassess, webfollow
from pigsy_scout.webfollow import FollowError
from pigsy_scout.webfollow_w5 import QTY_KEYS, QTY_LABELS, HandoverStore, _baseline_section

ProjectStage = Literal["implementation", "delivered", "maintenance", "closed"]
AcceptanceResult = Literal["accepted", "accepted_with_notes", "rejected"]
ProjectActionName = Literal["start_implementation", "record_delivery", "start_rework", "enter_maintenance",
                           "maintenance_checkin", "record_actuals"]
ProjectSort = Literal["updated_at", "started_at"]
SortOrder = Literal["asc", "desc"]

STAGE_LABELS = {"implementation": "实施中", "delivered": "已交付", "maintenance": "维护中", "closed": "已完结"}

KEY_DOC = ("幂等标识：同一键只执行一次，重放返回原动作记录（replayed=true）；同键不同内容返回 409。"
           "一次新的意图必须换键")
VERSION_DOC = ("提交方读到的项目版本（详情的 version，为交接事件数；尚未启动实施为 0）；与当前版本不一致"
               "返回 409 version_conflict，请重新读取详情后再操作")
OPERATOR_DOC = "操作人"


# ---------------------------------------------------------------- 契约模型（项目）


class ProjectField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    requirement: Literal["必填", "选填"]


class ProjectRequirements(BaseModel):
    """某个阶段的交接字段要求：已启动的项目按启动时冻结的版本配置，未启动的按当前版本。"""

    model_config = ConfigDict(extra="forbid")

    stage: Literal["implementation", "delivery", "maintenance"]
    fields: list[ProjectField]
    required: list[str]
    optional: list[str]
    entry_condition: str
    next_stage: str


class ProjectOpportunityRef(BaseModel):
    """来源商机在商机中心的引用；商机已不在当前商机中心（如历史记录）时整个字段为 null。"""

    model_config = ConfigDict(extra="forbid")

    opportunity_id: str
    title: str
    path_type: str
    data_class: str


class AdminProject(BaseModel):
    """项目摘要（列表项）。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="稳定 ID，以 prj- 开头，由（数据类别, 商机）确定；商机详情的 handover.project_id 同值")
    stage: ProjectStage
    stage_label: str
    title: str = Field(description="来源商机标题；商机已不在当前商机中心时为空字符串")
    path_type: str | None
    data_class: Literal["operational", "simulated"]
    opportunity_id: str | None = Field(description="商机中心的商机 id，用于跳回商机详情；商机已不在当前中心时为 null")
    scout_id: str
    version_id: str = Field(description="启动实施时冻结的 Scout 版本；后续改版本不影响进行中的项目")
    owner: str
    planned_delivery_date: str
    actual_delivery_date: str | None
    acceptance_result: AcceptanceResult | None
    rework_round: int
    next_followup_at: str | None
    version: int = Field(description="当前版本：交接事件数；动作提交须带")
    started_at: str
    updated_at: str


class ProjectConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scout_id: str
    version_id: str
    implementation_entry_condition: str
    delivery_entry_condition: str
    maintenance_entry_condition: str
    followup_config: dict[str, Any] = Field(description="启动时冻结的版本交接配置（三个阶段的进入条件与字段）")


class ProjectBaseline(BaseModel):
    """实施基准：启动时冻结的 W3 估算摘要（不随之后重算变化）。"""

    model_config = ConfigDict(extra="forbid")

    assessment_id: str | None
    model_id: str | None
    currency: str | None
    period: str | None
    created_at: str | None
    integrity_ok: bool = Field(description="冻结估算的指纹是否仍然一致；不一致时拒绝登记实际收支")
    summary_metrics: dict[str, Any] | None = Field(description="冻结估算的汇总指标（净收益区间、峰值资金占用等）")


class ProjectAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: ProjectActionName
    label: str
    allowed: bool
    reason: str | None = Field(description="不允许的原因；allowed 为 true 时为 null")


class AdminProjectDetail(AdminProject):
    confirmed_scope: str
    deliverables: str | None
    acceptance_note: str | None
    acceptance_evidence_ref: str | None
    maintenance_owner: str | None
    service_note: str | None
    started_by: str | None
    delivered_at: str | None
    delivered_by: str | None
    opportunity: ProjectOpportunityRef | None
    config: ProjectConfig
    requirements: dict[str, ProjectRequirements] = Field(
        description="三个阶段（implementation / delivery / maintenance）的交接字段要求，见 ProjectRequirements")
    baseline: ProjectBaseline
    available_actions: list[ProjectAction] = Field(description="当前可以提交的动作及原因；以提交时的校验为准")
    history: list[dict[str, Any]] = Field(
        description="交接事件时间线（只追加）：event_id、event_type、occurred_at、recorded_by、payload")
    actuals: list[dict[str, Any]] = Field(description="已登记的实际收支（保留历史，新的在前）")
    actuals_form: dict[str, Any] | None = Field(
        description="登记实际收支的表单口径，按 scope（primary / restock）给出 currency、period、items 与 quantities 的键和名称；"
                    "尚未交付时为 null")
    comparison: dict[str, Any] | None = Field(
        description="实际收支对照冻结估算的逐项差异（HandoverStore.compare_actual_vs_estimate 的结果）；尚无实际收支时为 null")


class AdminProjectsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AdminProject]
    total: int
    page: int
    page_size: int


class ProjectActionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_id: str
    action: ProjectActionName
    operator: str
    recorded_at: str
    replayed: bool


class AdminProjectWriteResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: ProjectActionRecord
    project: AdminProjectDetail


# ---------------------------------------------------------------- 契约模型（动作请求）


class ActionBase(BaseModel):
    """动作提交的公共字段。请求体多余字段一律 422。"""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=0, description=VERSION_DOC)
    idempotency_key: str = Field(min_length=1, max_length=128, description=KEY_DOC)
    operator: str = Field(min_length=1, max_length=100, description=OPERATOR_DOC)


class StartImplementationAction(ActionBase):
    """启动实施。资格由 HandoverStore 按提交时刻核对：商机当时已通过验证（有效报价 + 买家推进证据）、
    估算属于该商机与同一数据类别且不晚于启动时刻；任一不满足返回 422 并说明原因。"""

    action: Literal["start_implementation"]
    assessment_id: str = Field(min_length=1, max_length=64,
                               description="实施基准：该商机已完成的精算估算 id（商机详情 assessment.baseline.assessment_id）")
    owner: str = Field(min_length=1, max_length=100, description="实施负责人")
    confirmed_scope: str = Field(min_length=1, max_length=2000, description="双方确认的实施范围")
    planned_delivery_date: str = Field(min_length=1, max_length=40, description="计划交付日")
    note: str = Field(default="", max_length=2000, description="备注")
    field_values: dict[str, str] = Field(
        default_factory=dict,
        description="该 Scout 版本为实施阶段配置的自定义交接字段（字段名 → 填写值）；必填项缺失或字段名未配置返回 422")


class RecordDeliveryAction(ActionBase):
    action: Literal["record_delivery"]
    deliverables: str = Field(min_length=1, max_length=2000, description="交付物说明")
    actual_delivery_date: str = Field(min_length=1, max_length=40, description="实际交付日")
    acceptance_result: AcceptanceResult = Field(description="验收结果")
    acceptance_evidence_ref: str = Field(min_length=1, max_length=500, description="验收凭据出处")
    acceptance_note: str = Field(default="", max_length=2000, description="验收备注")
    field_values: dict[str, str] = Field(default_factory=dict, description="交付阶段版本自定义交接字段")


class StartReworkAction(ActionBase):
    action: Literal["start_rework"]
    reason: str = Field(min_length=1, max_length=2000, description="拒收原因")
    corrective_plan: str = Field(default="", max_length=2000, description="整改计划")


class EnterMaintenanceAction(ActionBase):
    action: Literal["enter_maintenance"]
    maintenance_owner: str = Field(min_length=1, max_length=100, description="维护责任人")
    next_followup_at: str | None = Field(default=None, max_length=40, description="下次跟进时间")
    service_note: str = Field(default="", max_length=2000, description="复购 / 服务备注")
    field_values: dict[str, str] = Field(default_factory=dict, description="维护阶段版本自定义交接字段")


class MaintenanceCheckinAction(ActionBase):
    action: Literal["maintenance_checkin"]
    note: str = Field(min_length=1, max_length=2000, description="回访记录")
    next_followup_at: str | None = Field(default=None, max_length=40, description="下次跟进时间")


class RecordActualsAction(ActionBase):
    """登记一条实际收支。键以详情 actuals_form 为准：缺项、多项或币种、周期与基准不一致返回 422。"""

    action: Literal["record_actuals"]
    scope: Literal["primary", "restock"] = Field(default="primary", description="primary 整批；restock 仅博主补货情景")
    currency: str = Field(min_length=1, max_length=16, description="币种；须与实施基准一致")
    period: str = Field(min_length=1, max_length=100, description="收益周期；须与实施基准一致")
    revenue: float | None = Field(description="实际收入；未知填 null（登记被拒，不记零）")
    quantities: dict[str, float | None] = Field(description="实际数量；未知填 null（登记被拒，不记零）")
    items: dict[str, float | None] = Field(description="逐项实际成本；未知填 null（登记被拒，不记零）")
    labor_hours: float | None = Field(description="实际人工小时；未知填 null（登记被拒，不记零）")
    labor_hourly_rate: float | None = Field(default=None, description="实际人工时薪；不填则按 人工成本 ÷ 工时 反推")
    peak_cash: float | None = Field(default=None, description="实际峰值资金占用；未知填 null 或不填")
    evidence_ref: str = Field(min_length=1, max_length=500, description="实际收支凭据出处")
    note: str = Field(default="", max_length=2000, description="备注")


ProjectActionBody = Annotated[Union[StartImplementationAction, RecordDeliveryAction, StartReworkAction,
                                    EnterMaintenanceAction, MaintenanceCheckinAction, RecordActualsAction],
                              Field(discriminator="action")]


# ---------------------------------------------------------------- 读模型与写入


def usable_estimates(records: list[dict], link: dict) -> list[str]:
    """HandoverStore 会接受为实施基准的估算 id，默认的合格基准在前、情景按序。

    与 start_implementation 同口径：估算已精算，且与通过验证的任务同运行、同条目（任务链接或估算缺这项时不比）。
    同一需求被发现多次时，别的条目下的估算不在其列：提示了也会被拒。
    """

    ids = []
    for record in sorted(records, key=lambda r: (r["scenario_kind"] != "baseline", r["scenario_seq"])):
        if not webassess._metric_snapshot(record)["modelled"]:
            continue
        if any(link.get(name) and record.get(name) and link[name] != record[name] for name in ("run_id", "item_key")):
            continue
        ids.append(record["assessment_id"])
    return ids


class _ProjectHandover(HandoverStore):
    """连接改接：bound_to(conn) 给出一次写入专用的副本，副本里 HandoverStore 自管的连接换成这一条事务连接。

    阶段流转、实际收支写入与动作登记因此落在同一事务里（提交或回滚都一起）；仓库自身的校验和写入原样复用。
    共享实例从不被改动：并发的请求各用各的事务连接，读取始终走存储层自己新建的连接。
    """

    def __init__(self, *args, **kwargs) -> None:
        self._borrowed: sqlite3.Connection | None = None  # 须先于父类构造：父类建表时已走 _conn
        super().__init__(*args, **kwargs)

    @contextlib.contextmanager
    def bound_to(self, conn: sqlite3.Connection):
        store = copy.copy(self)  # 浅拷贝：不重新建表，只换连接
        store._borrowed = conn
        yield store

    @contextlib.contextmanager
    def _conn(self, *, write: bool = False):
        if self._borrowed is not None:
            yield self._borrowed
            return
        with super()._conn(write=write) as conn:
            yield conn


class _Replay(Exception):
    """事务内发现同键记录已存在（并发或先到的请求已提交）：交回重放路径，不执行。"""

    def __init__(self, row: dict) -> None:
        super().__init__("replay")
        self.row = row


def _primary(row: dict) -> dict:
    return next(d for d in row["discoveries"]
                if d["run_id"] == row["primary_run_id"] and d["item_key"] == row["primary_item_key"])


class ProjectCenter:
    """一个管理工作台的项目管理：读模型、定位与动作写入。"""

    ID_PREFIX = "prj-"
    ACTIONS_SQL = (
        "CREATE TABLE IF NOT EXISTS admin_project_actions ("
        "scope TEXT NOT NULL, idem_key TEXT NOT NULL, digest TEXT NOT NULL, project_id TEXT NOT NULL,"
        "action_id TEXT NOT NULL, action TEXT NOT NULL, operator TEXT NOT NULL,"
        "recorded_at TEXT NOT NULL, result_json TEXT NOT NULL,"
        "PRIMARY KEY (scope, idem_key))"
    )
    ACTION_LABELS = {"start_implementation": "启动实施", "record_delivery": "记录交付", "start_rework": "启动返工",
                     "enter_maintenance": "进入维护", "maintenance_checkin": "记录回访",
                     "record_actuals": "登记实际收支"}
    STAGE_KEYS = ("implementation", "delivery", "maintenance")

    def __init__(self, wb, opportunities) -> None:
        self.wb = wb
        self.opp = opportunities
        self.fs = opportunities.fs
        self.hs = _ProjectHandover(wb.db_path, follow_store=self.fs, assessment_store=opportunities.assessments,
                                   workbench=wb)
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(self.ACTIONS_SQL)
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.wb.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    @classmethod
    def project_id(cls, data_class: str, opportunity_key: str) -> str:
        return cls.ID_PREFIX + hashlib.sha256(f"{data_class}\n{opportunity_key}".encode("utf-8")).hexdigest()[:20]

    @staticmethod
    def _scope(project_id: str) -> str:
        return f"{admin.ADMIN_PREFIX}/projects/{project_id}/actions"

    # ------------------------------------------------------------ 读取：定位与读模型

    def _resolve(self, project_id: str) -> tuple:
        """商机中心快照、项目 id 对应的交接记录（尚未启动为 None）与它在商机中心的行（已不在中心为 None）。

        两者都没有时 404：项目 id 只能来自商机详情的 handover 块或项目列表。
        """
        snap = self.opp._snapshot(admin.read_time())
        for handover in self.hs.list_handovers():
            if self.project_id(handover["data_class"], handover["opportunity_key"]) == project_id:
                row = next((r for r in snap.rows if r["data_class"] == handover["data_class"]
                            and r["opportunity_key"] == handover["opportunity_key"]), None)
                return snap, handover, row
        row = next((r for r in snap.rows
                    if self.project_id(r["data_class"], r["opportunity_key"]) == project_id), None)
        if row is None:
            raise AdminError(404, "project_not_found", "项目不存在")
        return snap, None, row

    def opportunity_handover(self, row: dict) -> dict:
        """商机详情里的项目定位块：有没有项目、现在能否启动实施、不能的原因与实施阶段的字段要求。

        只是读取时的提示；提交时 HandoverStore 按提交时刻重新核对。
        """
        dc, key = row["data_class"], row["opportunity_key"]
        found = {"project_id": self.project_id(dc, key)}
        handover = self.hs.get_handover(key, data_class=dc)
        if handover is not None:
            return {**found, "stage": handover["stage"], "eligible": False, "reasons": ["已启动实施"],
                    "assessment_id": None, "requirements": None}
        reasons = []
        validation = self.fs.get_opportunity_validation(key, data_class=dc)
        if not validation["has_validated"]:
            reasons.append("尚未通过验证：需要有效报价与买家推进证据")
        passed = validation.get("validation_passed") or {}
        task = next((t["task"] for t in validation.get("tasks", []) if t["task"]["task_id"] == passed.get("task_id")),
                    None)
        # 实施基准须与通过验证的任务同运行、同条目；尚未验证时任务会链接在首次入池的发现上
        link = (task or {}).get("link") or {"run_id": row.get("primary_run_id"), "item_key": row.get("primary_item_key")}
        estimates = usable_estimates(self.opp.assessments.list_assessments(opportunity_key=key, data_class=dc), link)
        assessment_id = estimates[0] if estimates else None
        if assessment_id is None:
            reasons.append("没有已完成的精算估算可作为实施基准")
        version_id = _primary(row).get("version_id")
        requirements = None
        if not version_id:
            reasons.append("来源运行没有配置版本，无法按版本检查交接要求")
        else:
            requirements = self.hs.stage_requirements(version_id, "implementation")
        return {**found, "stage": None, "eligible": not reasons, "reasons": reasons,
                "assessment_id": assessment_id, "requirements": requirements}

    def list(self, *, stage=None, q=None, data_class=None, page: int, page_size: int, sort: str, order: str) -> dict:
        handovers = self.hs.list_handovers(stage=stage, data_class=data_class)
        items = []
        if handovers:
            snap = self.opp._snapshot(admin.read_time())
            wanted = {(h["data_class"], h["opportunity_key"]) for h in handovers}
            briefs = {(r["data_class"], r["opportunity_key"]): self.opp.brief(snap, r) for r in snap.rows
                      if (r["data_class"], r["opportunity_key"]) in wanted}
            items = [(h, self._summary(h, briefs.get((h["data_class"], h["opportunity_key"])))) for h in handovers]
        if q and q.strip():
            needle = q.strip().casefold()
            items = [(h, i) for h, i in items if needle in " ".join(
                str(value or "") for value in (i["title"], h["owner"], h["confirmed_scope"],
                                               h["maintenance_owner"])).casefold()]
        items = [i for _, i in items]
        items.sort(key=lambda i: i["id"])
        items.sort(key=lambda i: i[sort], reverse=order == "desc")
        start = (page - 1) * page_size
        return admin.sanitize_config_output(  # 标题、负责人、日期等自由文本与详情同等脱敏
            {"items": items[start:start + page_size], "total": len(items), "page": page, "page_size": page_size})

    def _summary(self, h: dict, brief: dict | None) -> dict:
        return {
            "id": self.project_id(h["data_class"], h["opportunity_key"]),
            "stage": h["stage"], "stage_label": STAGE_LABELS.get(h["stage"], h["stage"]),
            "title": brief["title"] if brief else "",
            "path_type": brief["path_type"] if brief else None,
            "data_class": h["data_class"],
            "opportunity_id": brief["opportunity_id"] if brief else None,
            "scout_id": h["scout_id"], "version_id": h["version_id"],
            "owner": h["owner"], "planned_delivery_date": h["planned_delivery_date"],
            "actual_delivery_date": h["actual_delivery_date"], "acceptance_result": h["acceptance_result"],
            "rework_round": h["rework_round"], "next_followup_at": h["next_followup_at"],
            "version": len(h["events"]), "started_at": h["started_at"], "updated_at": h["updated_at"],
        }

    def _actions(self, h: dict, baseline_ok: bool) -> list[dict]:
        stage, acc, label = h["stage"], h["acceptance_result"], h["stage_label"]

        def entry(action: str, allowed: bool, why: str) -> dict:
            return {"action": action, "label": self.ACTION_LABELS[action], "allowed": allowed,
                    "reason": None if allowed else why}

        if stage == "closed":
            return [entry(action, False, "项目已完结，不再接受动作") for action in self.ACTION_LABELS]
        rows = [entry("start_implementation", False, "已启动实施"),
                entry("record_delivery", stage == "implementation", f"当前阶段为{label}，只有实施中的项目才能记录交付")]
        if stage == "delivered":
            rows.append(entry("start_rework", acc in ("rejected", "accepted_with_notes"),
                              "验收已通过，无需返工" if acc == "accepted" else "尚无验收结果"))
            rows.append(entry("enter_maintenance", acc in ("accepted", "accepted_with_notes"),
                              "验收未通过，须先返工并重新交付" if acc == "rejected" else "尚无验收结果"))
        else:
            why = f"当前阶段为{label}，只有已交付的项目才能"
            rows.append(entry("start_rework", False, why + "启动返工"))
            rows.append(entry("enter_maintenance", False, why + "进入维护"))
        rows.append(entry("maintenance_checkin", stage == "maintenance",
                          f"当前阶段为{label}，只有维护中的项目才能记录回访"))
        rows.append(entry("record_actuals", stage in ("delivered", "maintenance") and baseline_ok,
                          "须交付后方可登记实际收支" if stage == "implementation"
                          else "冻结的基准估算指纹异常，拒绝登记实际收支" if not baseline_ok else ""))
        return rows

    def _baseline_ok(self, h: dict) -> bool:
        """实施基准是否仍可信：冻结摘要一致，且 W3 里的原估算记录还在、指纹没被改动。
        与 HandoverStore.compare_actual_vs_estimate 判 baseline_integrity_ok 同口径。"""

        if not h["baseline_integrity_ok"]:
            return False
        original = self.hs.assessment_store.get_assessment(h["assessment_id"])
        return (original is not None and original["integrity_ok"]
                and original["snapshot_sha256"] == h["assessment_snapshot_sha256"])

    def _actuals_form(self, h: dict) -> dict | None:
        """按基准估算给出各口径（整批 / 补货）的表单键；基准未建模的口径不出现。"""
        ref = h["assessment_ref"]
        form = {}
        for scope in ("primary", "restock"):
            try:
                _, labels, is_creator = _baseline_section(ref, scope=scope)
            except FollowError:
                continue
            model = "creator" if is_creator else "procurement"
            form[scope] = {
                "currency": ref["currency"], "period": ref["period"], "model": model,
                "items": [{"key": key, "label": labels[key]} for key in labels],
                "quantities": [{"key": key, "label": QTY_LABELS[key]}
                               for key in QTY_KEYS[(model, scope)]],
            }
        return form or None

    def detail(self, project_id: str) -> dict:
        snap, handover, row = self._resolve(project_id)
        if handover is None:
            raise AdminError(404, "project_not_started", "项目尚未启动实施")
        dc, key = handover["data_class"], handover["opportunity_key"]
        brief = self.opp.brief(snap, row) if row is not None else None
        frozen = handover["followup_config"]
        ref = handover["assessment_ref"]
        try:
            comparison = self.hs.compare_actual_vs_estimate(key, data_class=dc)
        except FollowError:
            comparison = None
        baseline_ok = self._baseline_ok(handover)
        return admin.sanitize_config_output({
            **self._summary(handover, brief),
            "opportunity": brief,
            "confirmed_scope": handover["confirmed_scope"],
            "deliverables": handover["deliverables"],
            "acceptance_note": handover["acceptance_note"],
            "acceptance_evidence_ref": handover["acceptance_evidence_ref"],
            "maintenance_owner": handover["maintenance_owner"],
            "service_note": handover["service_note"],
            "started_by": handover["started_by"], "delivered_at": handover["delivered_at"],
            "delivered_by": handover["delivered_by"],
            "config": {"scout_id": handover["scout_id"], "version_id": handover["version_id"],
                       "implementation_entry_condition": handover["implementation_entry_condition"],
                       "delivery_entry_condition": handover["delivery_entry_condition"],
                       "maintenance_entry_condition": handover["maintenance_entry_condition"],
                       "followup_config": frozen},
            "requirements": {stage: HandoverStore._requirements_from_cfg(frozen, stage)
                             for stage in self.STAGE_KEYS},
            "baseline": {"assessment_id": ref.get("assessment_id"), "model_id": ref.get("model_id"),
                         "currency": ref.get("currency"), "period": ref.get("period"),
                         "created_at": ref.get("created_at"),
                         "integrity_ok": baseline_ok,
                         "summary_metrics": ref.get("summary_metrics")},
            "available_actions": self._actions(handover, baseline_ok),
            "history": [{"event_id": e["event_id"], "event_type": e["event_type"],
                         "occurred_at": e["occurred_at"], "recorded_by": e["recorded_by"], "payload": e["payload"]}
                        for e in handover["events"]],
            "actuals": self.hs.list_actuals(key, data_class=dc),
            "actuals_form": self._actuals_form(handover),
            "comparison": comparison,
        })

    # ------------------------------------------------------------ 写入（经写保护中间件）

    def submit(self, project_id: str, body: dict, *, digest: str) -> dict:
        """校验并执行一个动作。版本核对、交接写入与动作登记在同一事务内；同键重放返回原记录。"""

        key = body["idempotency_key"]
        scope = self._scope(project_id)
        prior = self._lookup(scope, key)
        if prior is not None:
            return self._replay(prior, digest)
        recorded_at = webfollow.utc_now()
        try:
            snap, handover, row = self._resolve(project_id)
            action = body["action"]
            if action == "start_implementation":
                if handover is not None or row is None:
                    raise AdminError(409, "project_already_started", "项目已启动实施：读取项目详情后继续")
                args = self._plan_start(row, body)
            else:
                if handover is None:
                    raise AdminError(404, "project_not_started", "项目尚未启动实施：先在商机中心启动")
                args = self._plan(handover, body)
        except AdminError:
            # 事务外的定位与预演按它读到的状态拒绝，而这段时间里同键的请求可能已经提交（如先一步启动了项目）：
            # 那是重放而不是拒绝。复查一次，已登记就交回重放路径，没有登记才照常拒绝。
            prior = self._lookup(scope, key)
            if prior is None:
                raise
            return self._replay(prior, digest)
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                found = conn.execute("SELECT * FROM admin_project_actions WHERE scope = ? AND idem_key = ?",
                                     (scope, key)).fetchone()
                if found is not None:
                    raise _Replay(dict(found))
                if action == "start_implementation":
                    started = conn.execute(
                        "SELECT 1 FROM webfollow_handovers WHERE opportunity_key = ? AND data_class = ?",
                        (row["opportunity_key"], row["data_class"])).fetchone()
                    if started is not None:  # 快照之后别的请求已启动
                        raise AdminError(409, "project_already_started", "项目已启动实施：读取项目详情后继续")
                current = 0 if handover is None else conn.execute(
                    "SELECT COUNT(*) FROM webfollow_handover_events WHERE handover_id = ?",
                    (handover["handover_id"],)).fetchone()[0]
                if current != body["expected_version"]:
                    raise AdminError(409, "version_conflict",
                                     f"项目已是版本 {current}（提交基于 {body['expected_version']}）："
                                     "请重新读取详情后再操作")
                with self.hs.bound_to(conn) as store:
                    self._perform(store, action, args)
                record = {"action_id": "pact-" + uuid.uuid4().hex[:12], "action": action,
                          "operator": body["operator"], "recorded_at": recorded_at}
                conn.execute(
                    "INSERT INTO admin_project_actions (scope, idem_key, digest, project_id, action_id, action, "
                    "operator, recorded_at, result_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (scope, key, digest, project_id, record["action_id"], action, record["operator"],
                     recorded_at, json.dumps(record, ensure_ascii=False, sort_keys=True)))
                conn.commit()
            except _Replay as replay:
                conn.rollback()
                return self._replay(replay.row, digest)
            except Exception:
                conn.rollback()
                raise
        return admin.sanitize_config_output(
            {"action": {**record, "replayed": False}, "project": self.detail(project_id)})

    def _plan_start(self, row: dict, body: dict) -> dict:
        primary = _primary(row)
        version_id = primary.get("version_id")
        if not version_id:
            raise AdminError(422, "project_version_missing", "来源运行没有配置版本，无法按版本检查交接要求")
        return {"_key": row["opportunity_key"], "_dc": row["data_class"], "scout_id": primary["scout_id"],
                "version_id": version_id, "recorded_by": body["operator"],  # 谁提交的记谁，负责人另存 owner
                **{name: body[name] for name in ("assessment_id", "owner", "confirmed_scope",
                                                 "planned_delivery_date", "note", "field_values")}}

    def _plan(self, h: dict, body: dict) -> dict:
        if h["stage"] == "closed":
            raise AdminError(422, "project_action_refused", "项目已完结，不再接受动作")
        names = {
            "record_delivery": ("deliverables", "actual_delivery_date", "acceptance_result",
                                "acceptance_evidence_ref", "acceptance_note", "field_values"),
            "start_rework": ("reason", "corrective_plan"),
            "enter_maintenance": ("maintenance_owner", "next_followup_at", "service_note", "field_values"),
            "maintenance_checkin": ("note", "next_followup_at"),
            "record_actuals": ("scope", "currency", "period", "revenue", "quantities", "items", "labor_hours",
                               "labor_hourly_rate", "peak_cash", "evidence_ref", "note"),
        }[body["action"]]
        args = {name: body[name] for name in names}
        if body["action"] == "record_actuals":
            if not self._baseline_ok(h):
                raise AdminError(422, "project_action_refused", "冻结的基准估算指纹异常，拒绝登记实际收支")
            try:  # 基准没有建模这个口径（采购只有整批；博主补货须估算里带补货情景）：沿用 HandoverStore 的拒绝原因
                _baseline_section(h["assessment_ref"], scope=args["scope"])
            except FollowError as exc:
                raise AdminError(422, "project_action_refused",
                                 admin.sanitize(str(exc)) or "实施基准没有该口径") from None
            form = self._actuals_form(h)[args["scope"]]
            # 未知的收支不记零：以 null 表示未知，这里拒绝并列出缺项；0 只表示确认无此项
            labelled = ([("实际收入", args["revenue"]), ("实际人工小时", args["labor_hours"])]
                        + [(item["label"], args["items"].get(item["key"])) for item in form["items"]]
                        + [(qty["label"], args["quantities"].get(qty["key"])) for qty in form["quantities"]])
            unknown = [label for label, value in labelled if value is None]
            if unknown:
                raise AdminError(422, "actuals_unknown",
                                 "未知的收支不能记为零，补齐凭据后再登记：" + "、".join(unknown))
        return {"_key": h["opportunity_key"], "_dc": h["data_class"], "recorded_by": body["operator"], **args}

    def _perform(self, store: _ProjectHandover, action: str, args: dict) -> None:
        """交给绑定在当前事务上的 HandoverStore 执行；其拒绝原因原样带出，内部路径脱敏。"""
        key, dc = args.pop("_key"), args.pop("_dc")
        calls = {"start_implementation": store.start_implementation,
                 "record_delivery": store.record_delivery, "start_rework": store.start_rework,
                 "enter_maintenance": store.enter_maintenance,
                 "maintenance_checkin": store.record_maintenance_checkin,
                 "record_actuals": store.record_actuals}
        try:
            calls[action](key, data_class=dc, **args)
        except FollowError as exc:
            raise AdminError(422, "project_action_refused",
                             admin.sanitize(str(exc)) or "项目动作被拒绝") from None

    def _lookup(self, scope: str, key: str) -> dict | None:
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM admin_project_actions WHERE scope = ? AND idem_key = ?",
                               (scope, key)).fetchone()
        return dict(row) if row else None

    def _replay(self, prior: dict, digest: str) -> dict:
        if prior["digest"] != digest:
            raise AdminError(409, "idempotency_payload_mismatch",
                             "Idempotency-Key 已绑定另一种请求内容：换新键提交")
        return admin.sanitize_config_output(
            {"action": {**json.loads(prior["result_json"]), "replayed": True},
             "project": self.detail(prior["project_id"])})
