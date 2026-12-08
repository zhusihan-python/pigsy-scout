"""W5 单商机交接（W5.1：实施 → 交付 → 维护）与交付后实际收益复盘（W5.2）。

设计约束：
- 每条商机独立流转，互不影响同 Scout 下其他商机，也不阻塞 Scout 继续采集运行。
- 人工启动实施前，必须校验该商机在启动时点（reference_at=started_at）确已通过 W4 验证
  （防止昨日实施借用今天才获推进），且必须绑定一条完成精算的 W3 不可变评估快照引用
  （`webassess.AssessmentStore.snapshot_ref`），完整冻结 `assessment_ref` 与 SHA-256 指纹，
  后续新增试算情景绝不影响当初采用的基准估算。
- W5.2 实际收益对比严格校验同币种、同周期、同数据性质（simulated / operational 不混用），
  逐项还原数量、运费/履约、人工（工时与时薪分解）、采购/生产、包装、税费、打样/设计与
  其他固定费用差异，并做净收益差额勾稽校验。
- 每次 SQLite 操作独立短连接（WAL 模式，写事务 BEGIN IMMEDIATE），兼容 Python 3.11。
"""

from __future__ import annotations

import contextlib
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import sqlite3

from . import webfollow, workbench
from .webfollow import FollowError, FollowStore, _fmt_utc, _parse_utc, new_id, normalize_data_class, utc_now

STAGES = ("implementation", "delivered", "maintenance", "closed")
STAGE_LABELS = {
    "implementation": "实施中",
    "delivered": "已交付",
    "maintenance": "维护中",
    "closed": "已完结",
}
ACCEPTANCE_RESULTS = ("accepted", "accepted_with_notes", "rejected")
ACCEPTANCE_LABELS = {
    "accepted": "验收通过",
    "accepted_with_notes": "附条件验收通过",
    "rejected": "验收未通过",
}

PROCUREMENT_COST_LABELS = {
    "purchase_cost": "采购成本",
    "freight_cost": "跨境运费",
    "packaging_cost": "包装成本",
    "tax_cost": "税费",
    "sampling_cost": "打样成本",
    "labor_cost": "跟单人工成本",
    "other_fixed_cost": "其他固定费用",
}
CREATOR_COST_LABELS = {
    "production_cost": "生产成本",
    "fulfillment_cost": "包装与履约/运费成本",
    "tax_cost": "税费",
    "design_cost": "一次性设计成本",
    "sampling_cost": "一次性打样成本",
    "labor_cost": "跟单人工成本",
    "other_fixed_cost": "其他固定费用",
}
CREATOR_RESTOCK_COST_LABELS = {
    "production_cost": "补货生产成本",
    "fulfillment_cost": "补货履约/运费成本",
    "tax_cost": "补货税费",
    "labor_cost": "补货人工成本",
}

HANDOVER_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS webfollow_handovers (
    handover_id                    TEXT PRIMARY KEY,
    opportunity_key                TEXT NOT NULL,
    data_class                     TEXT NOT NULL CHECK (data_class IN ('operational', 'simulated')),
    scout_id                       TEXT NOT NULL,
    version_id                     TEXT NOT NULL,
    stage                          TEXT NOT NULL CHECK (stage IN ('implementation', 'delivered', 'maintenance', 'closed')),
    owner                          TEXT NOT NULL,
    confirmed_scope                TEXT NOT NULL,
    planned_delivery_date          TEXT NOT NULL,
    implementation_entry_condition TEXT NOT NULL,
    delivery_entry_condition       TEXT NOT NULL,
    maintenance_entry_condition    TEXT NOT NULL,
    followup_config_json           TEXT NOT NULL,
    validation_ref_json            TEXT NOT NULL,
    assessment_id                  TEXT NOT NULL,
    assessment_snapshot_sha256     TEXT NOT NULL,
    baseline_digest                TEXT NOT NULL,
    assessment_ref_json            TEXT NOT NULL,
    started_at                     TEXT NOT NULL,
    started_by                     TEXT NOT NULL,
    rework_round                   INTEGER NOT NULL DEFAULT 0,
    deliverables                   TEXT,
    actual_delivery_date           TEXT,
    acceptance_result              TEXT,
    acceptance_note                TEXT,
    acceptance_evidence_ref        TEXT,
    delivered_at                   TEXT,
    delivered_by                   TEXT,
    maintenance_owner              TEXT,
    next_followup_at               TEXT,
    service_note                   TEXT,
    maintenance_entered_at         TEXT,
    maintenance_by                 TEXT,
    created_at                     TEXT NOT NULL,
    updated_at                     TEXT NOT NULL,
    UNIQUE (opportunity_key, data_class)
);
CREATE INDEX IF NOT EXISTS idx_webfollow_handovers_scout
    ON webfollow_handovers (scout_id, data_class, stage);

CREATE TABLE IF NOT EXISTS webfollow_handover_events (
    event_seq     INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id      TEXT NOT NULL UNIQUE,
    handover_id   TEXT NOT NULL REFERENCES webfollow_handovers(handover_id),
    event_type    TEXT NOT NULL,
    occurred_at   TEXT NOT NULL,
    recorded_by   TEXT NOT NULL,
    payload_json  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_webfollow_handover_events_hid
    ON webfollow_handover_events (handover_id, event_seq);

CREATE TABLE IF NOT EXISTS webfollow_actuals (
    actual_id         TEXT PRIMARY KEY,
    handover_id       TEXT NOT NULL REFERENCES webfollow_handovers(handover_id),
    opportunity_key   TEXT NOT NULL,
    data_class        TEXT NOT NULL CHECK (data_class IN ('operational', 'simulated')),
    scope             TEXT NOT NULL CHECK (scope IN ('primary', 'restock')),
    currency          TEXT NOT NULL,
    period            TEXT NOT NULL,
    revenue           REAL NOT NULL,
    quantities_json   TEXT NOT NULL,
    items_json        TEXT NOT NULL,
    labor_hours       REAL NOT NULL,
    labor_hourly_rate REAL,
    peak_cash         REAL,
    total_cost        REAL NOT NULL,
    net               REAL NOT NULL,
    roi               REAL,
    recorded_by       TEXT NOT NULL,
    evidence_ref      TEXT NOT NULL,
    note              TEXT NOT NULL,
    recorded_at       TEXT NOT NULL,
    actual_sha256     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_webfollow_actuals_hid
    ON webfollow_actuals (handover_id, recorded_at DESC);
"""


def _canonical_sha256(obj) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _non_empty(value: str | None, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise FollowError(f"{label}不能为空")
    return value.strip()


def _non_neg_number(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise FollowError(f"{label}必须为有限数字")
    if value < 0:
        raise FollowError(f"{label}不能为负数")
    return float(value)


# 各口径下实际收益必须填写的数量键（与 W3 cost_breakdown.quantities 的实际键名对齐）
QTY_KEYS = {
    ("procurement", "primary"): ("buyer_quantity", "sellable", "purchase_quantity", "leftover_not_counted"),
    ("creator", "primary"): ("delivered", "production_quantity"),
    ("creator", "restock"): ("quantity",),
}
QTY_LABELS = {
    "buyer_quantity": "买家数量",
    "sellable": "可售/交付数量",
    "purchase_quantity": "采购数量",
    "leftover_not_counted": "未售余量（不计收入）",
    "delivered": "交付数量",
    "production_quantity": "生产数量",
    "quantity": "补货数量",
}


def _model_kind(assessment_ref: dict) -> str:
    return "creator" if str(assessment_ref.get("model_id") or "").startswith("creator_product") else "procurement"


def _baseline_section(assessment_ref: dict, scope: str = "primary") -> tuple[dict, dict[str, str], bool]:
    """从 W3 snapshot_ref 提取与实际收益同一口径的基准成本分解、项目名称表与模型类型。

    余量：采购基准的 quantities.leftover_not_counted 是「多买但未售、不计收入」的库存，基准净收益已不含其收入；
    实际录入同样单列 leftover_not_counted，不计收入，只在数量差异里展示。
    补货：博主估算的 restock 分解不含一次性设计/打样（不重复计入），实际按同口径只填四项。
    """

    model_id = str(assessment_ref.get("model_id") or "")
    bd = assessment_ref.get("cost_breakdown")
    if not isinstance(bd, dict):
        raise FollowError("冻结的 W3 估算快照缺少 cost_breakdown，无法逐项对比")
    is_creator = model_id.startswith("creator_product")
    if is_creator:
        if scope == "restock":
            sec = bd.get("restock")
            if not isinstance(sec, dict):
                raise FollowError("所采用的博主估算未包含补货情景（restock），无法按补货口径对比")
            return sec, CREATOR_RESTOCK_COST_LABELS, True
        sec = bd.get("first_batch")
        if not isinstance(sec, dict):
            raise FollowError("冻结的博主估算快照缺少 first_batch 成本分解")
        return sec, CREATOR_COST_LABELS, True
    if scope != "primary":
        raise FollowError("采购供货模型仅支持 primary 整批口径，不支持 restock")
    return bd, PROCUREMENT_COST_LABELS, False


class HandoverStore:
    """W5.1 单商机交接状态机与 W5.2 交付实际收益复盘存储层。"""

    def __init__(
        self,
        db_path: str | Path,
        *,
        follow_store: FollowStore,
        assessment_store=None,
        workbench=None,
    ):
        self.db_path = Path(db_path).resolve()
        self.follow_store = follow_store
        self.assessment_store = assessment_store or follow_store.assessment_store
        self.workbench = workbench or follow_store.workbench
        self._ensure_initialized()

    @contextlib.contextmanager
    def _conn(self, *, write: bool = False):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _ensure_initialized(self) -> None:
        with self._conn() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(HANDOVER_SCHEMA_SQL)

    def _followup_config_for(self, version_id: str | None) -> dict:
        default_cfg = deepcopy(workbench.DEFAULT_FOLLOWUP)
        if not version_id or self.workbench is None:
            return default_cfg
        try:
            ver = self.workbench.get_version(version_id)
            cfg = ver.get("config") or {}
            for stage_key in ("implementation", "delivery", "maintenance"):
                if isinstance(cfg.get(stage_key), dict):
                    default_cfg[stage_key] = deepcopy(cfg[stage_key])
        except Exception:
            pass
        return default_cfg

    def stage_requirements(self, version_id: str | None, stage: str) -> dict:
        """按 Scout 版本配置返回该阶段的交接字段要求：{required: [name], optional: [name], fields: [...], entry_condition}。

        字段名去首尾空白；同一阶段内重名以先出现者为准（必填优先）。无版本或读取失败时回退默认配置。
        """

        return self._requirements_from_cfg(self._followup_config_for(version_id), stage)

    @classmethod
    def _requirements_from_cfg(cls, followup_cfg: dict, stage: str) -> dict:
        cfg = (followup_cfg or {}).get(stage) or {}
        seen: dict[str, str] = {}  # 保留首次出现顺序；同名去重取最严格（任一声明为必填即必填）
        for f in cfg.get("fields") or []:
            name = str((f or {}).get("name") or "").strip()
            if not name:
                continue
            req = "选填" if str((f or {}).get("requirement") or "").strip() == "选填" else "必填"
            if name in seen and seen[name] == "必填":
                continue
            seen[name] = req
        fields = [{"name": n, "requirement": r} for n, r in seen.items()]
        required = [f["name"] for f in fields if f["requirement"] == "必填"]
        optional = [f["name"] for f in fields if f["requirement"] == "选填"]
        return {
            "stage": stage,
            "fields": fields,
            "required": required,
            "optional": optional,
            "entry_condition": cfg.get("entry_condition") or "",
            "next_stage": cfg.get("next_stage") or "",
        }

    # 结构化入参名 → 版本配置里的默认字段名。与这些同名的字段由系统自动映射，表单不必重复填写
    BUILTIN_ARG_TO_FIELD = {
        "implementation": {
            "owner": "负责人", "confirmed_scope": "实施范围", "planned_delivery_date": "计划交付日",
        },
        "delivery": {
            "deliverables": "交付物说明", "actual_delivery_date": "实际交付日", "acceptance_result": "验收结果",
        },
        "maintenance": {"maintenance_owner": "维护责任人", "next_followup_at": "下次跟进时间", "service_note": "复购/服务备注"},
    }

    @staticmethod
    def _check_field_values(requirements: dict, field_values: dict | None, builtin: dict | None = None) -> dict:
        """校验阶段表单填写：必填缺失阻断；未知字段名拒绝（不悄悄丢弃）；返回去空白后的规范值。

        `builtin` 是结构化入参（键为入参名），按 BUILTIN_ARG_TO_FIELD 映射到版本配置里的同名字段；
        其余（版本自定义的）字段来自 field_values。
        """

        if field_values is not None and not isinstance(field_values, dict):
            raise FollowError("交接字段填写须为对象")
        arg_to_field = HandoverStore.BUILTIN_ARG_TO_FIELD.get(requirements["stage"], {})
        mapped = {arg_to_field[k]: v for k, v in (builtin or {}).items() if k in arg_to_field}
        raw = {**mapped, **(field_values or {})}
        allowed = {f["name"] for f in requirements["fields"]}
        custom_submitted = set((field_values or {}).keys())
        unknown = sorted(custom_submitted - allowed)
        if unknown:
            raise FollowError(
                f"阶段「{requirements['stage']}」包含版本配置之外的字段：{', '.join(unknown)}"
            )
        norm = {}
        for name in allowed:
            v = raw.get(name)
            text = v.strip() if isinstance(v, str) else v
            if text in ("", None):
                continue
            norm[name] = text
        missing = [n for n in requirements["required"] if n not in norm]
        if missing:
            raise FollowError(
                f"阶段「{requirements['stage']}」缺少必填交接字段：{', '.join(missing)}（来自该 Scout 版本的交接要求）"
            )
        return norm

    def _decode_handover(self, row: sqlite3.Row, events: list[dict] | None = None) -> dict:
        ref = json.loads(row["assessment_ref_json"])
        recomputed_digest = _canonical_sha256(ref)
        d = dict(row)
        d["stage_label"] = STAGE_LABELS.get(row["stage"], row["stage"])
        d["acceptance_label"] = (
            ACCEPTANCE_LABELS.get(row["acceptance_result"], row["acceptance_result"])
            if row["acceptance_result"]
            else None
        )
        d["followup_config"] = json.loads(row["followup_config_json"])
        d["validation_ref"] = json.loads(row["validation_ref_json"])
        d["assessment_ref"] = ref
        d["baseline_integrity_ok"] = recomputed_digest == row["baseline_digest"]
        if events is not None:
            d["events"] = events
        return d

    def _handover_events(self, conn: sqlite3.Connection, handover_id: str) -> list[dict]:
        rows = conn.execute(
            "SELECT * FROM webfollow_handover_events WHERE handover_id = ? ORDER BY event_seq ASC",
            (handover_id,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["payload"] = json.loads(r["payload_json"])
            out.append(d)
        return out

    def get_handover(self, opportunity_key: str, *, data_class: str) -> dict | None:
        dc = normalize_data_class(data_class)
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM webfollow_handovers WHERE opportunity_key = ? AND data_class = ?",
                (opportunity_key, dc),
            ).fetchone()
            if row is None:
                return None
            events = self._handover_events(conn, row["handover_id"])
            return self._decode_handover(row, events=events)

    def list_handovers(
        self,
        *,
        scout_id: str | None = None,
        data_class: str | None = None,
        stage: str | None = None,
    ) -> list[dict]:
        clauses = []
        params = []
        if scout_id is not None:
            clauses.append("scout_id = ?")
            params.append(scout_id)
        if data_class is not None:
            clauses.append("data_class = ?")
            params.append(normalize_data_class(data_class))
        if stage is not None:
            clauses.append("stage = ?")
            params.append(stage)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM webfollow_handovers{where} ORDER BY created_at ASC, handover_id ASC",
                params,
            ).fetchall()
            return [self._decode_handover(r, events=self._handover_events(conn, r["handover_id"])) for r in rows]

    # ---------------------------------------------------------------- W5.1 实施 → 交付 → 维护

    def start_implementation(
        self,
        opportunity_key: str,
        *,
        data_class: str,
        scout_id: str,
        version_id: str,
        owner: str,
        confirmed_scope: str,
        planned_delivery_date: str,
        assessment_id: str | None = None,
        assessment_ref: dict | None = None,
        recorded_by: str | None = None,
        at: str | None = None,
        note: str = "",
        field_values: dict | None = None,
    ) -> dict:
        """人工启动单条商机实施：核验当时已通过验证，冻结 W3 估算引用与指纹及交接进入条件。

        该 Scout 版本配置的必填交接字段缺失即阻断；填写值与当时的字段要求快照一起写入事件（可审计）。
        """

        opp_key = _non_empty(opportunity_key, "opportunity_key")
        dc = normalize_data_class(data_class)
        sid = _non_empty(scout_id, "scout_id")
        vid = _non_empty(version_id, "version_id")
        owner_v = _non_empty(owner, "实施负责人")
        scope_v = _non_empty(confirmed_scope, "双方确认的实施范围")
        plan_date = _non_empty(planned_delivery_date, "计划交付日")
        actor = (recorded_by or owner_v).strip()
        started_ts = _fmt_utc(at) if at else utc_now()

        # 关键门禁：按 started_ts 时点校验验证通过状态，防止昨日实施借用之后才获推进
        val_state = self.follow_store.get_opportunity_validation(
            opp_key, data_class=dc, reference_at=started_ts
        )
        if not val_state["has_validated"]:
            raise FollowError(
                f"商机 {opp_key} 在 {started_ts} 尚未通过验证（无当时可见的有效报价与买家推进证据），不能启动实施"
            )

        # 获取并核验不可变 W3 估算引用
        if assessment_ref is not None:
            ref = deepcopy(assessment_ref)
        elif assessment_id:
            if self.assessment_store is None:
                raise FollowError("未绑定 W3 AssessmentStore，无法按 assessment_id 读取估算快照")
            try:
                ref = self.assessment_store.snapshot_ref(assessment_id.strip())
            except Exception as exc:
                raise FollowError(f"读取 W3 估算快照失败：{exc}") from None
        else:
            raise FollowError("启动实施必须引用一条已完成精算的 W3 估算（assessment_id 或 assessment_ref）")

        if not isinstance(ref, dict) or ref.get("ref_format") != "pigsy-scout-assessment-ref/1":
            raise FollowError("W3 估算引用格式不合法（须为 pigsy-scout-assessment-ref/1）")
        if normalize_data_class(ref.get("data_class")) != dc:
            raise FollowError(
                f"W3 估算数据性质 {ref.get('data_class')!r} 与当前交接 {dc!r} 不一致：模拟与运营不得混用"
            )
        if ref.get("opportunity_key") != opp_key:
            raise FollowError(
                f"W3 估算 {ref.get('assessment_id')} 属于商机 {ref.get('opportunity_key')!r}，"
                f"不能用于商机 {opp_key!r}"
            )
        # 归属一致：须与通过验证的任务属于同一 run/item（共同 canonical key 之外再核对运行与条目）
        vref = val_state.get("validation_passed") or {}
        vtask = next(
            (t["task"] for t in val_state.get("tasks", []) if t["task"]["task_id"] == vref.get("task_id")), None
        )
        if vtask is not None:
            link = vtask.get("link") or {}
            if link.get("run_id") and ref.get("run_id") and link["run_id"] != ref["run_id"]:
                raise FollowError(
                    f"W3 估算 {ref.get('assessment_id')} 属于运行 {ref['run_id']!r}，"
                    f"与验证任务 #{vref['task_id']} 的运行 {link['run_id']!r} 不一致，不能作为该商机的实施基准"
                )
            if link.get("item_key") and ref.get("item_key") and link["item_key"] != ref["item_key"]:
                raise FollowError(
                    f"W3 估算 {ref.get('assessment_id')} 属于条目 {ref['item_key']!r}，"
                    f"与验证任务 #{vref['task_id']} 的条目 {link['item_key']!r} 不一致，不能作为该商机的实施基准"
                )
        # 实施前已存在：估算创建时刻不得晚于实施启动时刻（不能事后补估算冒充当初依据）
        ref_created = ref.get("created_at")
        if ref_created and _parse_utc(_fmt_utc(ref_created)) > _parse_utc(started_ts):
            raise FollowError(
                f"W3 估算 {ref.get('assessment_id')} 创建于 {ref_created}，晚于实施启动时刻 {started_ts}："
                "实施基准必须是启动前已存在的估算"
            )
        if not ref.get("summary_metrics") or not ref.get("cost_breakdown"):
            raise FollowError(
                f"W3 估算 {ref.get('assessment_id')} 未完成精算（结论：{ref.get('conclusion_label') or ref.get('conclusion')}），"
                "不能作为实施基准估算"
            )

        followup_cfg = self._followup_config_for(vid)
        impl_req = self.stage_requirements(vid, "implementation")
        norm_fields = self._check_field_values(
            impl_req, field_values,
            builtin={
                "owner": owner_v, "confirmed_scope": scope_v, "planned_delivery_date": plan_date,
                "note": (note or "").strip(),
            },
        )
        impl_cond = str((followup_cfg.get("implementation") or {}).get("entry_condition") or "验证通过，并已确认实施范围")
        deliv_cond = str((followup_cfg.get("delivery") or {}).get("entry_condition") or "实施完成，准备向买家或博主交付验收")
        maint_cond = str((followup_cfg.get("maintenance") or {}).get("entry_condition") or "已完成首单交付，存在复购或持续服务需求")

        handover_id = new_id("hnd")
        baseline_digest = _canonical_sha256(ref)
        now = utc_now()
        val_ref = dict(val_state["validation_passed"])

        with self._conn(write=True) as conn:
            existing = conn.execute(
                "SELECT handover_id, stage FROM webfollow_handovers WHERE opportunity_key = ? AND data_class = ?",
                (opp_key, dc),
            ).fetchone()
            if existing is not None:
                raise FollowError(
                    f"商机 {opp_key} 已有交接记录 {existing['handover_id']}（当前阶段：{STAGE_LABELS.get(existing['stage'], existing['stage'])}），不能重复启动实施"
                )
            conn.execute(
                """
                INSERT INTO webfollow_handovers (
                    handover_id, opportunity_key, data_class, scout_id, version_id, stage,
                    owner, confirmed_scope, planned_delivery_date,
                    implementation_entry_condition, delivery_entry_condition, maintenance_entry_condition,
                    followup_config_json, validation_ref_json,
                    assessment_id, assessment_snapshot_sha256, baseline_digest, assessment_ref_json,
                    started_at, started_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'implementation', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    handover_id,
                    opp_key,
                    dc,
                    sid,
                    vid,
                    owner_v,
                    scope_v,
                    plan_date,
                    impl_cond,
                    deliv_cond,
                    maint_cond,
                    json.dumps(followup_cfg, ensure_ascii=False, sort_keys=True),
                    json.dumps(val_ref, ensure_ascii=False, sort_keys=True),
                    ref["assessment_id"],
                    ref["snapshot_sha256"],
                    baseline_digest,
                    json.dumps(ref, ensure_ascii=False, sort_keys=True),
                    started_ts,
                    actor,
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO webfollow_handover_events (
                    event_id, handover_id, event_type, occurred_at, recorded_by, payload_json
                ) VALUES (?, ?, 'implementation_started', ?, ?, ?)
                """,
                (
                    new_id("hevt"),
                    handover_id,
                    started_ts,
                    actor,
                    json.dumps(
                        {
                            "owner": owner_v,
                            "confirmed_scope": scope_v,
                            "planned_delivery_date": plan_date,
                            "assessment_id": ref["assessment_id"],
                            "assessment_snapshot_sha256": ref["snapshot_sha256"],
                            "note": (note or "").strip(),
                            # 审计：当时该版本的交接字段要求 + 实际填写值
                            "field_requirements_snapshot": {
                                "required": impl_req["required"],
                                "optional": impl_req["optional"],
                                "fields": impl_req["fields"],
                                "entry_condition": impl_req["entry_condition"],
                            },
                            "field_values": norm_fields,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                ),
            )
        return self.get_handover(opp_key, data_class=dc)

    def record_delivery(
        self,
        opportunity_key: str,
        *,
        data_class: str,
        deliverables: str,
        actual_delivery_date: str,
        acceptance_result: str,
        acceptance_evidence_ref: str,
        recorded_by: str,
        at: str | None = None,
        acceptance_note: str = "",
        field_values: dict | None = None,
    ) -> dict:
        """记录交付物、实际交付日期与验收凭据，将商机由 implementation 推进至 delivered（含版本自定义必填字段校验）。"""

        opp_key = _non_empty(opportunity_key, "opportunity_key")
        dc = normalize_data_class(data_class)
        deliv_v = _non_empty(deliverables, "交付物说明")
        date_v = _non_empty(actual_delivery_date, "实际交付日")
        acc_v = _non_empty(acceptance_result, "验收结果")
        if acc_v not in ACCEPTANCE_RESULTS:
            raise FollowError(f"验收结果须为 {' / '.join(ACCEPTANCE_RESULTS)} 之一，实际为 {acc_v!r}")
        ev_ref = _non_empty(acceptance_evidence_ref, "验收凭据引用")
        actor = _non_empty(recorded_by, "记录人")
        deliv_ts = _fmt_utc(at) if at else utc_now()
        now = utc_now()

        with self._conn(write=True) as conn:
            row = conn.execute(
                "SELECT * FROM webfollow_handovers WHERE opportunity_key = ? AND data_class = ?",
                (opp_key, dc),
            ).fetchone()
            if row is None:
                raise FollowError(f"商机 {opp_key} 尚未启动实施，不能记录交付")
            # 交接字段按「实施启动时冻结的该版本配置」校验，保证后续改版本不影响进行中的交接口径
            frozen_cfg = json.loads(row["followup_config_json"])
            deliv_req = self._requirements_from_cfg(frozen_cfg, "delivery")
            norm_fields = self._check_field_values(
                deliv_req, field_values,
                builtin={
                    "deliverables": deliv_v, "actual_delivery_date": date_v,
                    "acceptance_result": f"{acc_v}（{ACCEPTANCE_LABELS[acc_v]}）",
                },
            )
            if row["stage"] not in ("implementation", "delivered"):
                raise FollowError(
                    f"商机 {opp_key} 当前阶段为 {STAGE_LABELS.get(row['stage'], row['stage'])}，仅实施中可记录交付"
                )
            if row["stage"] == "delivered" and row["acceptance_result"] == "accepted":
                raise FollowError("该商机交付已验收通过；如需再次交付请按复购另行处理")
            if _parse_utc(deliv_ts) < _parse_utc(row["started_at"]):
                raise FollowError(f"交付记录时刻 {deliv_ts} 早于实施启动时刻 {row['started_at']}")
            conn.execute(
                """
                UPDATE webfollow_handovers
                SET stage = 'delivered',
                    deliverables = ?,
                    actual_delivery_date = ?,
                    acceptance_result = ?,
                    acceptance_note = ?,
                    acceptance_evidence_ref = ?,
                    delivered_at = ?,
                    delivered_by = ?,
                    updated_at = ?
                WHERE handover_id = ?
                """,
                (
                    deliv_v,
                    date_v,
                    acc_v,
                    (acceptance_note or "").strip(),
                    ev_ref,
                    deliv_ts,
                    actor,
                    now,
                    row["handover_id"],
                ),
            )
            conn.execute(
                """
                INSERT INTO webfollow_handover_events (
                    event_id, handover_id, event_type, occurred_at, recorded_by, payload_json
                ) VALUES (?, ?, 'delivery_recorded', ?, ?, ?)
                """,
                (
                    new_id("hevt"),
                    row["handover_id"],
                    deliv_ts,
                    actor,
                    json.dumps(
                        {
                            "deliverables": deliv_v,
                            "actual_delivery_date": date_v,
                            "acceptance_result": acc_v,
                            "acceptance_evidence_ref": ev_ref,
                            "acceptance_note": (acceptance_note or "").strip(),
                            "rework_round": int(row["rework_round"] or 0),
                            "field_requirements_snapshot": {
                                "required": deliv_req["required"],
                                "optional": deliv_req["optional"],
                                "fields": deliv_req["fields"],
                                "entry_condition": deliv_req["entry_condition"],
                            },
                            "field_values": norm_fields,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                ),
            )
        return self.get_handover(opp_key, data_class=dc)

    def start_rework(
        self,
        opportunity_key: str,
        *,
        data_class: str,
        reason: str,
        recorded_by: str,
        at: str | None = None,
        corrective_plan: str = "",
    ) -> dict:
        """交付验收未通过后回到实施做整改：记录拒收原因与整改计划，后续可再次交付（事件只追加、可审计）。"""

        opp_key = _non_empty(opportunity_key, "opportunity_key")
        dc = normalize_data_class(data_class)
        reason_v = _non_empty(reason, "拒收/整改原因")
        actor = _non_empty(recorded_by, "记录人")
        ts = _fmt_utc(at) if at else utc_now()
        now = utc_now()
        with self._conn(write=True) as conn:
            row = conn.execute(
                "SELECT * FROM webfollow_handovers WHERE opportunity_key = ? AND data_class = ?",
                (opp_key, dc),
            ).fetchone()
            if row is None or row["stage"] != "delivered":
                raise FollowError(f"商机 {opp_key} 当前不在已交付阶段，不能启动整改")
            if row["acceptance_result"] == "accepted":
                raise FollowError("该商机交付已验收通过，无需整改")
            if _parse_utc(ts) < _parse_utc(row["delivered_at"]):
                raise FollowError(f"整改时刻 {ts} 早于交付时刻 {row['delivered_at']}")
            rework_round = int(row["rework_round"] or 0) + 1
            conn.execute(
                """
                UPDATE webfollow_handovers
                SET stage = 'implementation',
                    rework_round = ?,
                    updated_at = ?
                WHERE handover_id = ?
                """,
                (rework_round, now, row["handover_id"]),
            )
            conn.execute(
                """
                INSERT INTO webfollow_handover_events (
                    event_id, handover_id, event_type, occurred_at, recorded_by, payload_json
                ) VALUES (?, ?, 'rework_started', ?, ?, ?)
                """,
                (
                    new_id("hevt"),
                    row["handover_id"],
                    ts,
                    actor,
                    json.dumps(
                        {
                            "rework_round": rework_round,
                            "reason": reason_v,
                            "corrective_plan": (corrective_plan or "").strip(),
                            "rejected_delivery_ref": row["acceptance_evidence_ref"],
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                ),
            )
        return self.get_handover(opp_key, data_class=dc)

    def enter_maintenance(
        self,
        opportunity_key: str,
        *,
        data_class: str,
        maintenance_owner: str,
        next_followup_at: str | None = None,
        service_note: str = "",
        recorded_by: str | None = None,
        at: str | None = None,
        field_values: dict | None = None,
    ) -> dict:
        """交付验收通过后，有后续服务或复购跟进时人工进入维护阶段（含版本自定义必填字段校验）。"""

        opp_key = _non_empty(opportunity_key, "opportunity_key")
        dc = normalize_data_class(data_class)
        m_owner = _non_empty(maintenance_owner, "维护责任人")
        next_ts = _fmt_utc(next_followup_at) if (isinstance(next_followup_at, str) and next_followup_at.strip()) else None
        actor = (recorded_by or m_owner).strip()
        entered_ts = _fmt_utc(at) if at else utc_now()
        now = utc_now()

        with self._conn(write=True) as conn:
            row = conn.execute(
                "SELECT * FROM webfollow_handovers WHERE opportunity_key = ? AND data_class = ?",
                (opp_key, dc),
            ).fetchone()
            if row is None:
                raise FollowError(f"商机 {opp_key} 尚未启动实施")
            if row["stage"] != "delivered":
                raise FollowError(
                    f"商机 {opp_key} 当前阶段为 {STAGE_LABELS.get(row['stage'], row['stage'])}，仅已交付商机可进入维护"
                )
            if row["acceptance_result"] == "rejected":
                raise FollowError("交付验收结果为未通过（rejected），不能直接进入维护阶段")
            frozen_cfg = json.loads(row["followup_config_json"])
            maint_req = self._requirements_from_cfg(frozen_cfg, "maintenance")
            norm_fields = self._check_field_values(
                maint_req, field_values,
                builtin={
                    "maintenance_owner": m_owner, "next_followup_at": next_ts,
                    "service_note": (service_note or "").strip(),
                },
            )
            if _parse_utc(entered_ts) < _parse_utc(row["delivered_at"]):
                raise FollowError(f"进入维护时刻 {entered_ts} 早于交付时刻 {row['delivered_at']}")
            conn.execute(
                """
                UPDATE webfollow_handovers
                SET stage = 'maintenance',
                    maintenance_owner = ?,
                    next_followup_at = ?,
                    service_note = ?,
                    maintenance_entered_at = ?,
                    maintenance_by = ?,
                    updated_at = ?
                WHERE handover_id = ?
                """,
                (
                    m_owner,
                    next_ts,
                    (service_note or "").strip(),
                    entered_ts,
                    actor,
                    now,
                    row["handover_id"],
                ),
            )
            conn.execute(
                """
                INSERT INTO webfollow_handover_events (
                    event_id, handover_id, event_type, occurred_at, recorded_by, payload_json
                ) VALUES (?, ?, 'maintenance_entered', ?, ?, ?)
                """,
                (
                    new_id("hevt"),
                    row["handover_id"],
                    entered_ts,
                    actor,
                    json.dumps(
                        {
                            "maintenance_owner": m_owner,
                            "next_followup_at": next_ts,
                            "service_note": (service_note or "").strip(),
                            "field_requirements_snapshot": {
                                "required": maint_req["required"],
                                "optional": maint_req["optional"],
                                "fields": maint_req["fields"],
                                "entry_condition": maint_req["entry_condition"],
                            },
                            "field_values": norm_fields,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                ),
            )
        return self.get_handover(opp_key, data_class=dc)

    def record_maintenance_checkin(
        self,
        opportunity_key: str,
        *,
        data_class: str,
        recorded_by: str,
        note: str,
        next_followup_at: str | None = None,
        at: str | None = None,
    ) -> dict:
        """记录维护阶段跟进日志并可更新下次跟进时间（只追加事件）。"""

        opp_key = _non_empty(opportunity_key, "opportunity_key")
        dc = normalize_data_class(data_class)
        actor = _non_empty(recorded_by, "记录人")
        note_v = _non_empty(note, "跟进说明")
        next_ts = _fmt_utc(next_followup_at) if (isinstance(next_followup_at, str) and next_followup_at.strip()) else None
        ts = _fmt_utc(at) if at else utc_now()
        now = utc_now()

        with self._conn(write=True) as conn:
            row = conn.execute(
                "SELECT * FROM webfollow_handovers WHERE opportunity_key = ? AND data_class = ?",
                (opp_key, dc),
            ).fetchone()
            if row is None or row["stage"] != "maintenance":
                raise FollowError(f"商机 {opp_key} 不在维护阶段，不能记录维护跟进")
            if next_ts is not None:
                conn.execute(
                    "UPDATE webfollow_handovers SET next_followup_at = ?, updated_at = ? WHERE handover_id = ?",
                    (next_ts, now, row["handover_id"]),
                )
            conn.execute(
                """
                INSERT INTO webfollow_handover_events (
                    event_id, handover_id, event_type, occurred_at, recorded_by, payload_json
                ) VALUES (?, ?, 'maintenance_checkin', ?, ?, ?)
                """,
                (
                    new_id("hevt"),
                    row["handover_id"],
                    ts,
                    actor,
                    json.dumps({"note": note_v, "next_followup_at": next_ts}, ensure_ascii=False, sort_keys=True),
                ),
            )
        return self.get_handover(opp_key, data_class=dc)

    # ---------------------------------------------------------------- W5.2 交付实际收益与估算逐项对比

    def record_actuals(
        self,
        opportunity_key: str,
        *,
        data_class: str,
        currency: str,
        period: str,
        revenue: float,
        quantities: dict[str, float],
        items: dict[str, float],
        labor_hours: float,
        labor_hourly_rate: float | None = None,
        peak_cash: float | None = None,
        recorded_by: str = "",
        evidence_ref: str = "",
        at: str | None = None,
        note: str = "",
        scope: str = "primary",
    ) -> dict:
        """交付后记录实际收入、逐项成本、数量与人工小时，严格核对同币种与同周期。"""

        opp_key = _non_empty(opportunity_key, "opportunity_key")
        dc = normalize_data_class(data_class)
        cur = _non_empty(currency, "币种")
        per = _non_empty(period, "收益周期")
        actor = _non_empty(recorded_by, "记录人")
        ev_ref = _non_empty(evidence_ref, "实际收支凭据引用")
        if scope not in ("primary", "restock"):
            raise FollowError(f"scope 须为 primary / restock，实际为 {scope!r}")

        handover = self.get_handover(opp_key, data_class=dc)
        if handover is None:
            raise FollowError(f"商机 {opp_key} 尚未启动实施与交付，不能记录实际收益")
        if handover["stage"] not in ("delivered", "maintenance", "closed"):
            raise FollowError(
                f"商机 {opp_key} 当前阶段为 {handover['stage_label']}，须交付后方可记录实际收益"
            )
        if not handover["baseline_integrity_ok"]:
            raise FollowError("冻结的基准估算指纹异常，拒绝写入实际对比")

        ref = handover["assessment_ref"]
        # 先确认该模型是否支持此口径（采购只有整批；博主补货须基准里已建模），再做币种/周期校验
        base_sec, cost_labels, is_creator = _baseline_section(ref, scope=scope)
        if cur != ref["currency"]:
            raise FollowError(
                f"币种不一致：实施基准估算为 {ref['currency']}，实际录入为 {cur}；须按同一币种对比"
            )
        if scope == "primary" and per != ref["period"]:
            raise FollowError(
                f"周期口径不一致：实施基准估算为 {ref['period']!r}，实际录入为 {per!r}；须按同一周期对比"
            )
        if scope == "restock" and not per.startswith(ref["period"]):
            # 补货是同周期内的独立情景：周期须以基准周期为前缀（如「首批定制周期 · 补货」），不另起完全不同的周期
            raise FollowError(
                f"补货周期口径不一致：须以基准周期 {ref['period']!r} 为前缀，实际录入为 {per!r}"
            )

        expected_item_keys = set(cost_labels.keys())
        if not isinstance(items, dict):
            raise FollowError("items 必须为字典对象")
        missing_items = sorted(expected_item_keys - set(items.keys()))
        unknown_items = sorted(set(items.keys()) - expected_item_keys)
        if missing_items:
            raise FollowError(f"缺少实际成本项：{', '.join(missing_items)}")
        if unknown_items:
            raise FollowError(f"包含与基准模型口径不符的成本项：{', '.join(unknown_items)}")

        norm_items = {k: _non_neg_number(items[k], cost_labels[k]) for k in sorted(expected_item_keys)}
        rev_val = _non_neg_number(revenue, "实际收入")
        hours_val = _non_neg_number(labor_hours, "实际人工小时")
        if labor_hourly_rate is not None:
            rate_val = _non_neg_number(labor_hourly_rate, "实际人工时薪")
            # 勾稽：人工成本必须等于 工时 × 时薪。不一致说明工时/时薪/金额三者有其一填错，或存在未拆出的其他人工支出。
            # 此时阻断而不是带着矛盾入库（否则差额归因会把误差算进「率效」并给出虚假的解释率）。
            implied = round(hours_val * rate_val, 6)
            if abs(norm_items["labor_cost"] - implied) > 0.005:
                diff = norm_items["labor_cost"] - implied
                raise FollowError(
                    f"人工成本勾稽不一致：实际人工成本 {norm_items['labor_cost']:g} ≠ 工时 {hours_val:g} × 时薪 {rate_val:g} = {implied:g}"
                    f"（相差 {diff:+g}）。请校对三者；若差额是其他实际支出（如加班费、外包人工），"
                    "请把它计入「其他固定费用」而不是留在人工成本里，系统才能如实解释差额。"
                )
        else:
            # 未填时薪：按 金额 ÷ 工时 反推。但「0 工时却有成本」无法反推，是矛盾输入：
            # 若不加阻断，归因会把整笔成本当作「率效」并给出虚假的解释率。
            if hours_val <= 0 and norm_items["labor_cost"] > 0:
                raise FollowError(
                    f"人工成本勾稽不一致：实际人工小时为 0，但人工成本为 {norm_items['labor_cost']:g}。"
                    "请填写真实工时；若这笔支出不是按工时计的人工（如外包加工费），"
                    "请把它计入「其他固定费用」并把人工成本填 0。"
                )
            rate_val = round(norm_items["labor_cost"] / hours_val, 6) if hours_val > 0 else 0.0
        peak_val = _non_neg_number(peak_cash, "实际峰值资金占用") if peak_cash is not None else None

        if not isinstance(quantities, dict):
            raise FollowError("quantities 必须为字典对象")
        req_qty_keys = QTY_KEYS[("creator" if is_creator else "procurement", scope)]
        unknown_q = sorted(set(quantities.keys()) - set(req_qty_keys))
        if unknown_q:
            raise FollowError(f"包含与基准口径不符的数量字段：{', '.join(unknown_q)}")
        missing_q = [k for k in req_qty_keys if k not in quantities]
        if missing_q:
            raise FollowError(f"缺少实际数量字段：{', '.join(QTY_LABELS[k] for k in missing_q)}")
        norm_qty = {k: _non_neg_number(quantities[k], QTY_LABELS[k]) for k in req_qty_keys}
        if scope == "primary":
            # 未售余量不计收入：交付/可售量不能超过实际采购/生产量
            sold_key, made_key = ("delivered", "production_quantity") if is_creator else ("sellable", "purchase_quantity")
            if norm_qty[sold_key] > norm_qty[made_key]:
                raise FollowError(f"{QTY_LABELS[sold_key]}大于{QTY_LABELS[made_key]}：未售余量不计收入，请核对实际数量")
            if not is_creator and norm_qty["leftover_not_counted"] != norm_qty["purchase_quantity"] - norm_qty["sellable"]:
                raise FollowError("未售余量应等于 采购数量 − 可售数量")

        total_cost = sum(norm_items.values())
        net = rev_val - total_cost
        roi = (net / peak_val) if (peak_val is not None and peak_val > 0) else None
        rec_ts = _fmt_utc(at) if at else utc_now()
        actual_id = new_id("act")
        payload_for_sha = {
            "actual_id": actual_id,
            "handover_id": handover["handover_id"],
            "opportunity_key": opp_key,
            "data_class": dc,
            "scope": scope,
            "currency": cur,
            "period": per,
            "revenue": rev_val,
            "quantities": norm_qty,
            "items": norm_items,
            "labor_hours": hours_val,
            "labor_hourly_rate": rate_val,
            "peak_cash": peak_val,
            "total_cost": total_cost,
            "net": net,
            "recorded_by": actor,
            "evidence_ref": ev_ref,
            "recorded_at": rec_ts,
        }
        actual_sha = _canonical_sha256(payload_for_sha)

        with self._conn(write=True) as conn:
            conn.execute(
                """
                INSERT INTO webfollow_actuals (
                    actual_id, handover_id, opportunity_key, data_class, scope, currency, period,
                    revenue, quantities_json, items_json, labor_hours, labor_hourly_rate, peak_cash,
                    total_cost, net, roi, recorded_by, evidence_ref, note, recorded_at, actual_sha256
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    actual_id,
                    handover["handover_id"],
                    opp_key,
                    dc,
                    scope,
                    cur,
                    per,
                    rev_val,
                    json.dumps(norm_qty, ensure_ascii=False, sort_keys=True),
                    json.dumps(norm_items, ensure_ascii=False, sort_keys=True),
                    hours_val,
                    rate_val,
                    peak_val,
                    total_cost,
                    net,
                    roi,
                    actor,
                    ev_ref,
                    (note or "").strip(),
                    rec_ts,
                    actual_sha,
                ),
            )
            conn.execute(
                """
                INSERT INTO webfollow_handover_events (
                    event_id, handover_id, event_type, occurred_at, recorded_by, payload_json
                ) VALUES (?, ?, 'actuals_recorded', ?, ?, ?)
                """,
                (
                    new_id("hevt"),
                    handover["handover_id"],
                    rec_ts,
                    actor,
                    json.dumps(
                        {
                            "actual_id": actual_id,
                            "currency": cur,
                            "period": per,
                            "revenue": rev_val,
                            "total_cost": total_cost,
                            "net": net,
                            "evidence_ref": ev_ref,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                ),
            )
        return self.get_actual(actual_id)

    def _decode_actual(self, row: sqlite3.Row) -> dict:
        d = dict(row)
        d["quantities"] = json.loads(row["quantities_json"])
        d["items"] = json.loads(row["items_json"])
        return d

    def get_actual(self, actual_id: str) -> dict:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM webfollow_actuals WHERE actual_id = ?", (actual_id,)
            ).fetchone()
        if row is None:
            raise FollowError(f"找不到实际收益记录：{actual_id}")
        return self._decode_actual(row)

    def _actuals_insertion_seq(self, conn: sqlite3.Connection, handover_ids: list[str]) -> dict[str, int]:
        """{actual_id: 其登记事件的序号}，即真实插入顺序；只含经 record_actuals 写入的记录（事件与记录同一事务写入）。"""

        if not handover_ids:
            return {}
        marks = ",".join("?" for _ in handover_ids)
        rows = conn.execute(
            "SELECT event_seq, payload_json FROM webfollow_handover_events"
            f" WHERE handover_id IN ({marks}) AND event_type = 'actuals_recorded'",
            handover_ids,
        ).fetchall()
        seq = {}
        for r in rows:
            actual_id = json.loads(r["payload_json"]).get("actual_id")
            if actual_id:
                seq[actual_id] = int(r["event_seq"])
        return seq

    def list_actuals(self, opportunity_key: str, *, data_class: str) -> list[dict]:
        """实际收益历史，新的在前。

        recorded_at 只到秒，同一秒内连续登记的时刻并列；actual_id 是随机串，不能用来定先后。
        同秒内按真实插入顺序排，即各记录 actuals_recorded 事件的序号。
        """

        dc = normalize_data_class(data_class)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM webfollow_actuals WHERE opportunity_key = ? AND data_class = ?"
                " ORDER BY recorded_at DESC, actual_id DESC",
                (opportunity_key, dc),
            ).fetchall()
            seq = self._actuals_insertion_seq(conn, sorted({r["handover_id"] for r in rows}))
            # 没有登记事件的记录（非经 record_actuals 写入）无从得知插入顺序：同秒内排在有事件的之后，彼此保持原顺序
            rows = sorted(rows, key=lambda r: (r["recorded_at"], seq.get(r["actual_id"], -1)), reverse=True)
        return [self._decode_actual(r) for r in rows]

    def compare_actual_vs_estimate(
        self,
        opportunity_key: str,
        *,
        data_class: str,
        actual_id: str | None = None,
    ) -> dict:
        """按同币种同周期逐项对比实际收益与实施启动时冻结的 W3 基准估算。"""

        dc = normalize_data_class(data_class)
        handover = self.get_handover(opportunity_key, data_class=dc)
        if handover is None:
            raise FollowError(f"商机 {opportunity_key} 尚无实施交接记录")

        if actual_id is not None:
            actual = self.get_actual(actual_id)
            # 严格归属：记录必须属于同一商机（handover_id）且同一数据性质，不得跨商机/跨性质借用
            if actual["handover_id"] != handover["handover_id"] or actual["opportunity_key"] != opportunity_key:
                raise FollowError(f"实际收益记录 {actual_id} 不属于商机 {opportunity_key}")
            if normalize_data_class(actual["data_class"]) != dc:
                raise FollowError(
                    f"实际收益记录 {actual_id} 数据性质为 {actual['data_class']!r}，与商机 {dc!r} 不一致：不得混用"
                )
        else:
            actuals = self.list_actuals(opportunity_key, data_class=dc)
            if not actuals:
                raise FollowError(f"商机 {opportunity_key} 尚未录入交付实际收益")
            actual = actuals[0]

        ref = handover["assessment_ref"]
        scope = actual["scope"]
        base_sec, cost_labels, is_creator = _baseline_section(ref, scope=scope)

        # 双重校验基准不可变性：1) 本地冻结摘要；2) 如挂载 W3 仓库，核对原估算记录指纹仍一致
        baseline_ok = bool(handover["baseline_integrity_ok"])
        newer_scenarios_count = 0
        if self.assessment_store is not None:
            orig_asm = self.assessment_store.get_assessment(ref["assessment_id"])
            if orig_asm is None or not orig_asm["integrity_ok"] or orig_asm["snapshot_sha256"] != handover["assessment_snapshot_sha256"]:
                baseline_ok = False
            all_asms = self.assessment_store.list_assessments(opportunity_key=opportunity_key, data_class=dc)
            newer_scenarios_count = sum(
                1 for a in all_asms if a["scenario_seq"] > int(ref.get("scenario_seq") or 0)
            )

        # 数量差异
        qty_variances = []
        est_qty = base_sec.get("quantities") if scope == "primary" else {"quantity": base_sec.get("quantity")}
        for qk in QTY_KEYS[("creator" if is_creator else "procurement", scope)]:
            qlabel = QTY_LABELS[qk]
            est_q = float((est_qty or {}).get(qk, 0.0))
            act_q = float(actual["quantities"].get(qk, 0.0))
            qty_variances.append(
                {
                    "key": qk,
                    "label": qlabel,
                    "estimated": est_q,
                    "actual": act_q,
                    "delta": act_q - est_q,
                }
            )

        # 收支逐项对比与净收益影响
        est_rev = float(base_sec["revenue"])
        act_rev = float(actual["revenue"])
        rev_delta = act_rev - est_rev
        line_items = [
            {
                "key": "revenue",
                "label": "收入",
                "kind": "revenue",
                "estimated": est_rev,
                "actual": act_rev,
                "delta": rev_delta,
                "profit_impact": rev_delta,
            }
        ]
        est_items = base_sec["items"]
        for ck, clabel in cost_labels.items():
            est_c = float(est_items[ck])
            act_c = float(actual["items"][ck])
            delta_c = act_c - est_c
            line_items.append(
                {
                    "key": ck,
                    "label": clabel,
                    "kind": "cost",
                    "estimated": est_c,
                    "actual": act_c,
                    "delta": delta_c,
                    "profit_impact": -delta_c,
                }
            )

        # 人工专门分解（工时差异 + 时薪差异）
        est_hours = float(base_sec["labor_hours"])
        act_hours = float(actual["labor_hours"])
        est_rate = float(
            (base_sec.get("unit_rates") or {}).get("labor_hourly_rate")
            if scope == "primary"
            else base_sec.get("labor_hourly_rate", 0.0)
        )
        act_rate = float(actual["labor_hourly_rate"] or 0.0)
        est_labor_cost = float(est_items["labor_cost"])
        act_labor_cost = float(actual["items"]["labor_cost"])
        hours_effect = (act_hours - est_hours) * est_rate
        rate_effect = act_hours * (act_rate - est_rate)
        labor_variance = {
            "estimated_hours": est_hours,
            "actual_hours": act_hours,
            "hours_delta": act_hours - est_hours,
            "estimated_rate": est_rate,
            "actual_rate": act_rate,
            "rate_delta": act_rate - est_rate,
            "estimated_cost": est_labor_cost,
            "actual_cost": act_labor_cost,
            "cost_delta": act_labor_cost - est_labor_cost,
            "hours_effect": hours_effect,
            "rate_effect": rate_effect,
        }

        # 运费 / 履约专门分解（数量差异 + 单件运费/履约费率差异）
        freight_key = "fulfillment_cost" if is_creator else "freight_cost"
        unit_freight_key = "fulfillment_per_unit" if is_creator else "freight_per_unit"
        qty_driver_key = (
            "quantity" if (is_creator and scope == "restock")
            else ("delivered" if is_creator else "purchase_quantity")
        )
        est_f_cost = float(est_items[freight_key])
        act_f_cost = float(actual["items"][freight_key])
        est_f_qty = float((est_qty or {}).get(qty_driver_key, 0.0))
        act_f_qty = float(actual["quantities"].get(qty_driver_key, 0.0))
        est_f_rate = float((base_sec.get("unit_rates") or {}).get(unit_freight_key, est_f_cost / est_f_qty if est_f_qty else 0.0))
        act_f_rate = (act_f_cost / act_f_qty) if act_f_qty > 0 else 0.0
        freight_variance = {
            "cost_key": freight_key,
            "label": cost_labels[freight_key],
            "estimated_cost": est_f_cost,
            "actual_cost": act_f_cost,
            "cost_delta": act_f_cost - est_f_cost,
            "estimated_unit_rate": est_f_rate,
            "actual_unit_rate": act_f_rate,
            "unit_rate_delta": act_f_rate - est_f_rate,
            "quantity_effect": (act_f_qty - est_f_qty) * est_f_rate,
            "rate_effect": act_f_qty * (act_f_rate - est_f_rate),
        }

        est_total_cost = float(base_sec["total_cost"])
        act_total_cost = float(actual["total_cost"])
        est_net = float(base_sec["net"])
        act_net = float(actual["net"])
        net_delta = act_net - est_net
        impact_sum = sum(line["profit_impact"] for line in line_items)
        reconciliation_ok = abs(impact_sum - net_delta) < 1e-6

        # ---- 可解释性：把净收益差额拆成「量效」「率效」「一次性/固定项」三类归因，并说明剩余未分配
        est_rates = base_sec.get("unit_rates") or {}
        sold_key = "quantity" if scope == "restock" else ("delivered" if is_creator else "sellable")
        made_key = "quantity" if scope == "restock" else ("production_quantity" if is_creator else "purchase_quantity")
        est_sold, act_sold = float((est_qty or {}).get(sold_key, 0.0)), float(actual["quantities"].get(sold_key, 0.0))
        est_made, act_made = float((est_qty or {}).get(made_key, 0.0)), float(actual["quantities"].get(made_key, 0.0))

        def volume_rate_split(label, kind, est_amt, act_amt, est_qty_, act_qty_, est_unit_rate):
            """量效 = Δ量 × 估计单价；率效 = 实际量 × Δ单价。无估计单价时退化为整体差额（归为未分配）。"""
            if est_qty_ <= 0 and act_qty_ <= 0:
                return None
            if est_qty_ > 0 and est_unit_rate is None:
                est_unit_rate = est_amt / est_qty_
            if est_unit_rate is None:
                return None
            act_unit_rate = (act_amt / act_qty_) if act_qty_ > 0 else 0.0
            volume = (act_qty_ - est_qty_) * est_unit_rate
            rate = act_qty_ * (act_unit_rate - est_unit_rate)
            return {
                "key": kind, "label": label, "is_cost": kind != "revenue",
                "volume_effect": (-volume if kind != "revenue" else volume),
                "rate_effect": (-rate if kind != "revenue" else rate),
                "total": (-(act_amt - est_amt)) if kind != "revenue" else (act_amt - est_amt),
            }

        attribution = []
        price_key = "creator_price_per_unit" if is_creator else "sell_price_per_unit"
        rv = volume_rate_split("收入", "revenue", est_rev, act_rev, est_sold, act_sold, est_rates.get(price_key))
        if rv:
            attribution.append(rv)
        core_key = "production_cost" if is_creator else "purchase_cost"
        core_rate = est_rates.get("unit_production_cost" if is_creator else "unit_purchase_cost")
        cv = volume_rate_split(cost_labels[core_key], core_key, float(est_items[core_key]), float(actual["items"][core_key]),
                               est_made, act_made, core_rate)
        if cv:
            attribution.append(cv)
        fv = volume_rate_split(cost_labels[freight_key], freight_key, est_f_cost, act_f_cost, est_f_qty, act_f_qty, est_f_rate)
        if fv:
            attribution.append(fv)
        pack_key = "fulfillment_cost" if is_creator else "packaging_cost"
        if not is_creator:
            pv = volume_rate_split(cost_labels["packaging_cost"], "packaging_cost",
                                   float(est_items["packaging_cost"]), float(actual["items"]["packaging_cost"]),
                                   est_sold, act_sold, est_rates.get("packaging_per_unit"))
            if pv:
                attribution.append(pv)
        attribution.append(
            {
                "key": "labor_cost", "label": cost_labels["labor_cost"], "is_cost": True,
                "volume_effect": -labor_variance["hours_effect"], "rate_effect": -labor_variance["rate_effect"],
                "total": -labor_variance["cost_delta"],
            }
        )
        volume_total = sum(a["volume_effect"] for a in attribution)
        rate_total = sum(a["rate_effect"] for a in attribution)
        # 一次性 / 固定项（税费、打样、设计、其他）整体归为「固定与税费差额」，不再细分
        split_keys = {"revenue", core_key, freight_key, "labor_cost"} | (set() if is_creator else {"packaging_cost"})
        fixed_delta = sum(
            line["profit_impact"] for line in line_items if line["key"] not in split_keys
        )
        explained = volume_total + rate_total + fixed_delta
        residual = net_delta - explained
        explanation = {
            "volume_effect": volume_total,
            "rate_effect": rate_total,
            "fixed_and_tax_delta": fixed_delta,
            "residual": residual,
            "explained_ratio": (abs(explained) / abs(net_delta)) if abs(net_delta) > 1e-9 else (1.0 if abs(residual) <= 1e-6 else 0.0),
            "fully_explained": abs(residual) <= 1e-4,
            "items": attribution,
            "basis": "量效 = Δ数量 × 估算单价；率效 = 实际数量 × Δ单价；人工 = 工时效应 + 时薪效应；其余为固定与税费整体差额",
        }

        return {
            "handover_id": handover["handover_id"],
            "opportunity_key": opportunity_key,
            "data_class": dc,
            "scope": scope,
            "currency": actual["currency"],
            "period": actual["period"],
            "model_id": ref["model_id"],
            "assessment_id": ref["assessment_id"],
            "assessment_snapshot_sha256": handover["assessment_snapshot_sha256"],
            "baseline_digest": handover["baseline_digest"],
            "baseline_integrity_ok": baseline_ok,
            "newer_scenarios_count": newer_scenarios_count,
            "actual_id": actual["actual_id"],
            "actual_evidence_ref": actual["evidence_ref"],
            "quantity_variances": qty_variances,
            "line_items": line_items,
            "labor_variance": labor_variance,
            "freight_variance": freight_variance,
            "summary": {
                "estimated_revenue": est_rev,
                "actual_revenue": act_rev,
                "revenue_delta": rev_delta,
                "estimated_total_cost": est_total_cost,
                "actual_total_cost": act_total_cost,
                "total_cost_delta": act_total_cost - est_total_cost,
                "estimated_net": est_net,
                "actual_net": act_net,
                "net_delta": net_delta,
                "estimated_peak_cash": base_sec.get("peak_cash"),
                "actual_peak_cash": actual.get("peak_cash"),
                "estimated_roi": base_sec.get("roi"),
                "actual_roi": actual.get("roi"),
            },
            "reconciliation_ok": reconciliation_ok,
            "explanation": explanation,
        }
