"""真实数据只读接入（M3-A）。

只从启动时显式指定的本地配置读取三类来源：冻结快照（指标）、批次库（标题、买方、筛选决定）、
运营库（探测、调度、运行记录）。请求不能指定路径。

- 数据库一律以 `mode=ro&immutable=1` 打开：不建表、不迁移、不产生 -wal / -shm / -journal。
- 指标全部由 `pigsy_scout.metrics` 对快照复算，截止时间取快照内冻结的值，不看当前时间。
- 任何来源不可用都给出原因码，不退回样例，也不用 0 冒充。
- 不输出公告原文、任务负责人、付款方键、事件 payload、文件路径或密钥。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from pigsy_scout import metrics

from . import demo

PATH_TYPE = "procurement"
BATCH_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
ID_TAIL = 12

# 错误码 → 固定文案。异常原文可能带本机路径，一律不进响应。
REASONS = {
    "real_not_configured": "未提供真实数据配置：启动服务时需用 --real-config 指定",
    "config_unreadable": "真实数据配置无法读取或格式不正确",
    "batch_unknown": "指定的批次不存在",
    "snapshot_unreadable": "批次快照无法读取或格式不正确",
    "snapshot_mismatch": "批次快照的复算结果与冻结时保存的报告不一致",
    "snapshot_not_operational": "批次快照不是经核对的运营数据（模拟、回放或缺少证据白名单），不能用于真实模式",
    "snapshot_db_mismatch": "批次快照与批次库对不上：证据原文或验证任务已变化",
    "batch_db_unreadable": "批次库无法读取",
    "workbench_unreadable": "运营库无法读取",
    "real_unavailable": "真实数据当前不可用",
}


class RealError(Exception):
    """真实数据不可用；message 只会是 REASONS 里的固定文案。"""

    def __init__(self, code: str, status_code: int = 503) -> None:
        super().__init__(REASONS[code])
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True)
class BatchSource:
    batch_id: str
    label: str
    snapshot: Path
    db: Path


@dataclass(frozen=True)
class RealSources:
    workbench_db: Path | None
    batches: tuple[BatchSource, ...]

    def batch_ids(self) -> set[str]:
        return {batch.batch_id for batch in self.batches}


def load_sources(config_path: Path | None) -> RealSources | None:
    """读取本地配置。相对路径按配置文件所在目录解析；未提供配置时返回 None。"""

    if config_path is None:
        return None
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
        base = config_path.resolve().parent
        batches = []
        for item in raw["batches"]:
            batch_id = item["id"]
            if not isinstance(batch_id, str) or not BATCH_ID.match(batch_id):
                raise ValueError("batch id")
            batches.append(BatchSource(
                batch_id=batch_id, label=str(item.get("label") or batch_id),
                snapshot=(base / item["snapshot"]).resolve(), db=(base / item["db"]).resolve(),
            ))
        if not batches or len({b.batch_id for b in batches}) != len(batches):
            raise ValueError("batches")
        workbench = raw.get("workbench_db")
        return RealSources(workbench_db=None if workbench is None else (base / workbench).resolve(),
                           batches=tuple(batches))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RealError("config_unreadable") from None


@dataclass
class Batch:
    source: BatchSource
    cutoff: str
    data_class: str
    params: dict
    bundle: dict
    report: dict
    notices: dict[str, tuple[str | None, str | None]]
    decisions: list[dict]

    @property
    def leads(self) -> list[dict]:
        return self.report["leads"]

    @property
    def tasks_by_id(self) -> dict[int, dict]:
        return {task["task_id"]: task for task in self.bundle["tasks"]}

    @property
    def origin(self) -> str:
        return "operational" if self.data_class == "operational" else "simulated"

    def state(self) -> dict:
        return {"batch_id": self.source.batch_id, "label": self.source.label, "status": "ok", "reason_code": None,
                "reason": None, "cutoff": self.cutoff, "leads": len(self.leads)}


@dataclass
class RealData:
    batches: list[Batch]
    states: list[dict]
    rows: list[tuple[Batch, dict]]
    merged: int
    as_of: str
    all_rows: list[tuple[Batch, dict]]
    demand_sources: dict[str, set[str]]
    merged_by_key: dict[str, int]

    @property
    def data_origin(self) -> str:
        return "operational" if all(batch.origin == "operational" for batch in self.batches) else "simulated"


def _open_ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    query = "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name = ?"
    return conn.execute(query, (name,)).fetchone() is not None


def _load_batch(source: BatchSource) -> Batch | str:
    """读快照并复算，再从批次库取公告标题、买方和筛选决定；不可用时只返回原因码。"""

    try:
        snapshot = json.loads(source.snapshot.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "snapshot_unreadable"
    # 真实模式只认经核对的运营数据：模拟或回放的清单、缺少证据白名单或结构不明的快照一律拒绝
    try:
        bundle = snapshot["bundle"]
        operational = bundle["data_class"] == "operational" and bundle["evidence_list"] is not None
    except (KeyError, TypeError):
        return "snapshot_unreadable"
    if not operational:
        return "snapshot_not_operational"
    try:
        report, mismatch = metrics.load_snapshot(str(source.snapshot))
    except metrics.MetricsError:
        return "snapshot_unreadable"
    if mismatch is not None:
        return "snapshot_mismatch"
    cutoff = bundle["cutoff"]
    try:
        with contextlib.closing(_open_ro(source.db)) as conn:
            if not _table_exists(conn, "process_current"):
                return "batch_db_unreadable"
            notices = {row[0]: (row[1], row[2]) for row in
                       conn.execute("SELECT ocid, title, buyer_name FROM process_current")}
            if not _matches_database(conn, bundle):
                return "snapshot_db_mismatch"
            decisions = []
            if _table_exists(conn, "rule_decisions"):
                # 只取冻结截止前已记录的决定；截止后补筛的不混入冻结的口径
                decisions = [dict(zip(DECISION_FIELDS, row)) for row in conn.execute(
                    "SELECT ocid, round_id, lot_id, outcome, rule_id, rule_version, config_version, evaluated_at, "
                    "recorded_at, reason_code, decision_id FROM rule_decisions "
                    "WHERE recorded_at <= ? AND evaluated_at <= ? ORDER BY decision_id", (cutoff, cutoff))]
    except sqlite3.Error:
        return "batch_db_unreadable"
    params = {key: snapshot[key] for key in ("observation_hours", "quote_hours", "pooled_from", "pooled_to")}
    return Batch(source=source, cutoff=bundle["cutoff"], data_class=bundle["data_class"], params=params,
                 bundle=bundle, report=report, notices=notices, decisions=decisions)


def _matches_database(conn: sqlite3.Connection, bundle: dict) -> bool:
    """快照里的每条证据在库里原文未变，且截止前开设的运营任务集合相同。"""

    stored = {(row[0], row[1], row[2]): row[3] for row in
              conn.execute("SELECT source, ocid, release_id, raw_json FROM evidence")}
    for row in bundle["evidence"]:
        raw = stored.get((row[0], row[1], row[2]))
        if raw is None or hashlib.sha256(raw.encode("utf-8")).hexdigest() != row[7]:
            return False
    opened = {row[0] for row in conn.execute(
        "SELECT task_id FROM validation_tasks WHERE data_class = 'operational' AND opened_at <= ?",
        (bundle["cutoff"],))} if _table_exists(conn, "validation_tasks") else set()
    return opened == {task["task_id"] for task in bundle["tasks"]}


DECISION_FIELDS = ("ocid", "round_id", "lot_id", "outcome", "rule_id", "rule_version", "config_version",
                   "evaluated_at", "recorded_at", "reason_code", "decision_id")


def load(sources: RealSources | None, *, batch_id: str | None = None, source: str | None = None,
         config_version: str | None = None) -> RealData:
    """加载并复算全部批次，再按条件筛选线索。没有任何可用批次时抛 RealError，不返回空壳数字。"""

    if sources is None:
        raise RealError("real_not_configured")
    if batch_id is not None and batch_id not in sources.batch_ids():
        raise RealError("batch_unknown", 422)
    batches, states = [], []
    for item in sources.batches:
        loaded = _load_batch(item)
        states.append(loaded.state() if isinstance(loaded, Batch) else {
            "batch_id": item.batch_id, "label": item.label, "status": "unavailable", "reason_code": loaded,
            "reason": REASONS[loaded], "cutoff": None, "leads": None})
        if isinstance(loaded, Batch):
            batches.append(loaded)
    if not batches:
        # 有配置但一个批次都读不出来，与「未配置」区分开
        raise RealError("real_unavailable")
    all_rows, merged, demand_sources, merged_by_key = _dedupe_details(batches)
    rows = list(all_rows)
    if batch_id is not None:
        rows = [pair for pair in rows if pair[0].source.batch_id == batch_id]
    if source is not None:
        rows = [pair for pair in rows if pair[1]["source"] == source]
    if config_version is not None:
        rows = [pair for pair in rows if pair[1]["config_version"] == config_version]
    as_of = max(batch.cutoff for batch in batches)
    return RealData(batches=batches, states=states, rows=rows, merged=merged, as_of=as_of,
                    all_rows=all_rows, demand_sources=demand_sources, merged_by_key=merged_by_key)


def _lead_sources(batch: Batch, lead: dict) -> set[str]:
    """该线索在当前批次截止前有实际证据支持的去重来源集合，不凭映射别名推断。"""

    ocids = set(lead.get("ocids") or ([lead["ocid"]] if lead.get("ocid") else []))
    bundle = getattr(batch, "bundle", None) or {}
    cutoff = getattr(batch, "cutoff", None)
    sources = {
        row[0]
        for row in bundle.get("evidence") or []
        if row[1] in ocids and (not cutoff or not row[4] or row[4] <= cutoff)
    }
    if lead.get("source"):
        sources.add(lead["source"])
    return sources


def _dedupe_details(
    batches: list[Batch],
) -> tuple[list[tuple[Batch, dict]], int, dict[str, set[str]], dict[str, int]]:
    """跨批同一需求只计一次：按 OCID + 轮次 + 标段 归并（同一公告的不同标段是不同需求），
    归属首次入池最早的批次（同刻按批次 id）。"""

    groups: dict[str, list[tuple[Batch, dict]]] = {}
    for batch in batches:
        for lead in batch.leads:
            key = demand_key(lead) or f"{batch.source.batch_id}:{lead['lead_key']}"
            groups.setdefault(key, []).append((batch, lead))
    merged_by_key = {key: len(group) - 1 for key, group in groups.items()}
    merged = sum(merged_by_key.values())
    demand_sources = {
        key: set().union(*(_lead_sources(b, l) for b, l in group))
        for key, group in groups.items()
    }
    picked = [min(group, key=lambda pair: (pair[1]["first_pooled_at"], pair[0].source.batch_id))
              for _, group in sorted(groups.items())]
    return picked, merged, demand_sources, merged_by_key


def _dedupe(batches: list[Batch]) -> tuple[list[tuple[Batch, dict]], int]:
    picked, merged, _, _ = _dedupe_details(batches)
    return picked, merged


def demand_key(lead: dict) -> str | None:
    """需求的跨批归并键：公告、轮次、标段。没有公告的线索（如博主路径）不参与归并。"""

    if not lead["ocid"]:
        return None
    return json.dumps([lead["ocid"], lead.get("round_id"), lead["lot_id"]], ensure_ascii=False)


def opportunity_id(batch_id: str, lead_key: str) -> str:
    return f"{batch_id}-{hashlib.sha256(lead_key.encode('utf-8')).hexdigest()[:ID_TAIL]}"


SCREEN_LABELS = {"pass": "通过", "verify": "待核实", "reject": "淘汰"}
VALIDATION_LABELS = {"pending": "已关闭", "advanced": "买家推进", "rejected": "买家拒绝", "expired": "超时",
                     "withdrawn": "运营关闭"}


def _own_decisions(batch: Batch, lead: dict) -> list[dict]:
    """该线索轮次与标段的决定；标段未经证据核对的线索按 OCID 取。"""

    return [d for d in batch.decisions if d["ocid"] == lead["ocid"] and (
        not lead["lot_verified"] or (d["round_id"], d["lot_id"]) == (lead["round_id"], lead["lot_id"]))]


def _screening(own: list[dict]) -> dict:
    """最新一条决定；没有决定时 outcome 为 None（不是通过）。"""

    latest = max(own, key=lambda d: d["decision_id"], default=None)
    if latest is None:
        return {"outcome": None, "rule_id": None, "rule_version": None, "evaluated_at": None}
    return {"outcome": latest["outcome"], "rule_id": latest["rule_id"],
            "rule_version": latest["rule_version"], "evaluated_at": latest["evaluated_at"]}


def _validation(lead: dict, tasks_by_id: dict[int, dict]) -> tuple[dict, list[dict]]:
    tasks = sorted((tasks_by_id[i] for i in lead["task_ids"] if i in tasks_by_id), key=lambda t: t["task_id"])
    opened = [t for t in tasks if t["status"] == "open"]
    outcome = opened[0]["outcome"] if opened else (tasks[-1]["outcome"] if tasks else None)
    return {"tasks": len(tasks), "open": len(opened), "outcome": outcome}, tasks


def lead_status(lead: dict, screening: dict) -> str:
    """列表、漏斗、下钻共用的状态；筛选通过不等于买家确认。"""

    if lead["confirmed"]:
        return "verified"
    if screening["outcome"] == "reject":
        return "rejected"
    if screening["outcome"] == "pass":
        return "passed"
    return "pending"


def _summary(lead: dict, screening: dict, validation: dict) -> str:
    screen = SCREEN_LABELS[screening["outcome"]] if screening["outcome"] else "无筛选记录"
    if not validation["tasks"]:
        task = "无验证任务"
    elif validation["open"]:
        task = f"验证 {validation['open']} 项进行中"
    else:
        task = VALIDATION_LABELS[validation["outcome"]]
    period = "观察期已满" if lead["matured"] else "观察期未满"
    return f"证据 {lead['evidence_count']} 条 · 筛选 {screen} · {task} · {period}"


def build_item(batch: Batch, lead: dict) -> dict:
    title, buyer = batch.notices.get(lead["ocid"], (None, None))
    screening = _screening(_own_decisions(batch, lead))
    validation, _ = _validation(lead, batch.tasks_by_id)
    return {
        "id": opportunity_id(batch.source.batch_id, lead["lead_key"]),
        "title": title or "公告无标题",
        "path_type": PATH_TYPE,
        "status": lead_status(lead, screening),
        "created_at": lead["first_pooled_at"],
        "summary": _summary(lead, screening, validation),
        "batch_id": batch.source.batch_id,
        "batch_label": batch.source.label,
        "source": lead["source"],
        "config_version": lead["config_version"],
        "buyer": buyer,
        "screening": screening,
        "validation": validation,
        "progress": {
            "matured": lead["matured"], "contacted": lead["contacted"], "confirmed": lead["confirmed"],
            "window_end": lead["window_end"], "quote_status": lead["quote"]["status"],
            "quote_bucket": lead["quote"].get("bucket"),
        },
        "evidence_count": lead["evidence_count"],
    }


def items(data: RealData) -> list[dict]:
    """去重后的全部线索 → 列表项；列表、汇总、下钻都从这里取。"""

    return [build_item(batch, lead) for batch, lead in data.rows]


def find(data: RealData, opportunity: str) -> tuple[Batch, dict] | None:
    for batch, lead in data.rows:
        if opportunity_id(batch.source.batch_id, lead["lead_key"]) == opportunity:
            return batch, lead
    return None


def detail(data: RealData, opportunity: str) -> dict | None:
    found = find(data, opportunity)
    if found is None:
        return None
    batch, lead = found
    _, tasks = _validation(lead, batch.tasks_by_id)
    return {
        **build_item(batch, lead),
        "cutoff": batch.cutoff,
        "evidence": [
            {"release_id": row[2], "release_date": row[3], "observed_at": row[4], "config_version": row[5],
             "lot_ids": list(row[8])}
            for row in batch.bundle["evidence"] if row[1] == lead["ocid"]
        ],
        "tasks": [
            {"task_id": task["task_id"], "kind": task["kind"], "status": task["status"], "outcome": task["outcome"],
             "opened_at": task["opened_at"], "closed_at": task["closed_at"], "due_at": task["due_at"],
             "quote_deadline_hours": task["quote_deadline_hours"]}
            for task in tasks
        ],
        "decisions": [
            {key: d[key] for key in ("outcome", "rule_id", "rule_version", "config_version", "evaluated_at",
                                     "recorded_at", "reason_code")}
            for d in reversed(_own_decisions(batch, lead))
        ],
        "quote": {"status": lead["quote"]["status"], "bucket": lead["quote"].get("bucket"),
                  "quote_deadline_at": lead["quote"].get("quote_deadline_at")},
        "metrics_reason": lead["reason"],
    }


def read_time() -> str:
    """运营库是现状数据、不是冻结快照，所以 scouts 的 as_of 是读取时刻（UTC）。"""

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))

    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def overview(data: RealData, sources: RealSources | None) -> dict:
    """汇总一律基于去重后的全部线索，与 opportunities 各筛选的 total 口径一致。"""

    rows = items(data)
    count = lambda predicate: sum(1 for row in rows if predicate(row))
    tasks = []
    for batch in data.batches:
        for lead in batch.leads:
            for task_id in sorted(lead["task_ids"]):
                task = batch.tasks_by_id.get(task_id)
                if task is not None:
                    tasks.append({"id": opportunity_id(batch.source.batch_id, lead["lead_key"]),
                                  "title": batch.notices.get(lead["ocid"], (None, None))[0] or "公告无标题",
                                  "due_date": task["due_at"],
                                  "status": "open" if task["status"] == "open" else "done"})
    page = {
        "active_scouts": None,
        "total_scouts": None,
        "active_count": count(lambda row: row["status"] != "rejected"),
        "new_today": count(lambda row: demo.is_today(row["created_at"], parse(data.as_of))),
        "pending_count": count(lambda row: row["status"] == "pending"),
        "sources": [{"name": state["label"], "status": "ok" if state["status"] == "ok" else "error"}
                    for state in data.states],
        "tasks": tasks,
        "funnel": {
            "entered": len(rows),
            "passed": count(lambda row: row["status"] in ("passed", "verified")),
            "pending": count(lambda row: row["status"] == "pending"),
            "rejected": count(lambda row: row["status"] == "rejected"),
            "verified": count(lambda row: row["status"] == "verified"),
        },
        "batches": data.states,
        "leads": len(rows),
        "data_origin": data.data_origin,
    }
    try:
        found = scouts(sources)
    except RealError as exc:
        page.update(scouts_state="unavailable", scouts_reason_code=exc.code)
    else:
        page.update(active_scouts=found["enabled"], total_scouts=found["total"], scouts_state="ok",
                    scouts_reason_code=None)
        page["sources"].append({"name": "工作台调度", "status": "ok"})
    return page


SCHEDULE_FIELDS = ("enabled", "timezone", "frequency", "interval_minutes", "daily_at", "next_run_at", "state")
RUN_FIELDS = ("run_id", "status", "trigger_kind", "started_at", "finished_at", "requests")


def scouts(sources: RealSources | None) -> dict:
    """探测的配置启用、最近一次运行和下次计划分开展示；没有记录就是未知（None 或 unknown）。"""

    if sources is None:
        raise RealError("real_not_configured")
    if sources.workbench_db is None:
        raise RealError("workbench_unreadable")
    try:
        with contextlib.closing(_open_ro(sources.workbench_db)) as conn:
            # 只有探测表必须存在；调度、运行、步骤是后来才加的表，旧库里没有就按「无记录」处理
            if not _table_exists(conn, "scouts"):
                raise RealError("workbench_unreadable")
            versions = {row[0]: {"version_id": row[0], "version_num": row[1], "version_tag": row[2]} for row in
                        conn.execute("SELECT version_id, version_num, version_tag FROM scout_versions")} \
                if _table_exists(conn, "scout_versions") else {}
            schedules = {row[0]: dict(zip(SCHEDULE_FIELDS, row[1:])) for row in conn.execute(
                "SELECT scout_id, enabled, timezone, frequency, interval_minutes, daily_at, next_run_at, state "
                "FROM scout_schedules")} if _table_exists(conn, "scout_schedules") else {}
            last_runs: dict[str, dict] = {}
            if _table_exists(conn, "scout_schedule_runs"):
                for row in conn.execute(
                    "SELECT run_id, scout_id, status, trigger_kind, started_at, finished_at, requests "
                    "FROM scout_schedule_runs ORDER BY scout_id, started_at DESC, run_id"
                ):
                    last_runs.setdefault(row[1], dict(zip(RUN_FIELDS, (row[0], *row[2:]))))
            failures: dict[str, list[tuple[str, int]]] = {}
            if _table_exists(conn, "scout_schedule_steps"):
                for run_id, name, total in conn.execute(
                    "SELECT run_id, source, COUNT(*) FROM scout_schedule_steps WHERE status = 'failed' "
                    "GROUP BY run_id, source"
                ):
                    failures.setdefault(run_id, []).append((name, total))
            found = [
                {"scout_id": row[0], "name": row[1], "path_type": row[2], "scout_status": row[3],
                 "version": versions.get(row[4])}
                for row in conn.execute("SELECT scout_id, name, path_type, status, active_version_id FROM scouts "
                                        "ORDER BY created_at, scout_id")
            ]
    except sqlite3.Error:
        raise RealError("workbench_unreadable") from None
    items = []
    for item in found:
        schedule = schedules.get(item["scout_id"])
        run = last_runs.get(item["scout_id"])
        failed = failures.get(run["run_id"], []) if run else []
        items.append({
            **item,
            "config_enabled": None if schedule is None else bool(schedule["enabled"]),
            "next_run_at": schedule["next_run_at"] if schedule is not None and schedule["next_run_at"] else None,
            "frequency": None if schedule is None else {
                "timezone": schedule["timezone"], "frequency": schedule["frequency"],
                "interval_minutes": schedule["interval_minutes"], "daily_at": schedule["daily_at"] or None},
            "schedule_state": schedule["state"] if schedule is not None else None,
            "last_run": None if run is None else {
                **run, "finished_at": run["finished_at"] or None,
                "failure": {"failed_steps": sum(total for _, total in failed),
                            "sources": sorted({name for name, _ in failed})}},
            "last_run_status": "unknown" if run is None else run["status"],
        })
    return {"state": "ok", "reason_code": None, "total": len(items),
            "enabled": sum(1 for item in items if item["config_enabled"] is True), "items": items}


def metric(numerator: int, denominator: int) -> dict:
    """分子、分母、比率和状态；分母为 0 时比率是 None，状态是 no_data。"""

    return {"numerator": numerator, "denominator": denominator, "rate": metrics._rate(numerator, denominator),
            "state": "no_data" if denominator == 0 else "ok"}


def _counts(counts: dict) -> dict:
    """指标块的计数字段：immature 是观察期未满的线索数，quote.immature 是报价时限未满的需求数。"""

    return {"leads": counts["leads"], "matured": counts["matured"], "immature": counts["immatured"],
            "contacted": counts["contacted"], "contacted_confirmed": counts["contacted_confirmed"],
            "confirmed": counts["confirmed"], "quote_confirmed": counts["quote_confirmed"],
            "quote_immature": counts["quote_immature"]}


def _tally(rows: list[dict]) -> dict:
    """对线索逐条计数，口径与 metrics.evaluate 的合计一致（测试逐项核对）。"""

    counts = metrics._empty_counts()
    for row in rows:
        metrics._tally(counts, row)
    return counts


def _block(counts: dict) -> dict:
    return {
        **_counts(counts),
        "confirmation": metric(counts["confirmed"], counts["matured"]),
        "contacted_confirmation": metric(counts["contacted_confirmed"], counts["contacted"]),
        "quote": {**metric(counts["success"], counts["quote_denominator"]),
                  "buckets": {bucket: counts[bucket] for bucket in metrics.BUCKETS},
                  "immature": counts["quote_immature"]},
    }


def _from_report(report: dict) -> dict:
    """批次自身的数字直接取 metrics.evaluate 的报告，不在这里另算。"""

    counts = report["counts"]
    confirmation, contacted, quote = report["confirmation"], report["contacted_confirmation"], report["quote"]
    return {
        **_counts(counts),
        "confirmation": {**confirmation, "state": "no_data" if confirmation["denominator"] == 0 else "ok"},
        "contacted_confirmation": {**contacted, "state": "no_data" if contacted["denominator"] == 0 else "ok"},
        "quote": {**quote, "immature": counts["quote_immature"],
                  "state": "no_data" if quote["denominator"] == 0 else "ok"},
    }


def _groups(key: str, rows: list[dict]) -> list[dict]:
    return [{key: value, **_block(_tally([row for row in rows if row[key] == value]))}
            for value in sorted({row[key] for row in rows})]


CONVERSION_OPP_LIMIT = 50
SOURCE_OPP_LIMIT = 20
ATTRIBUTION_RULE = (
    "同批跨来源按公告 OCID 与显式归并映射去重，归属最早观察到的来源（同刻按来源名与公告版本）；"
    "跨批按公告 + 轮次 + 标段去重，归属首次入池最早的批次（同刻按批次 ID）；"
    "汇总一律按去重后线索重算，不平均各批或各来源比率。"
)
CONVERSION_EVIDENCE_BASIS = (
    "仅展示冻结快照有证据支持的四个阶段（去重入池、买家确认、限时有效报价、有效报价且按时推进）；"
    "筛选与排序不计入本转化链，筛选通过不等于买家确认。"
)


def _conversion_block(counts: dict, *, multi_source_leads: int, cross_batch_merged: int,
                      opportunity_ids: list[str]) -> dict:
    """基于去重线索逐条计数构造证据支持的四阶段转化块；成熟分母、未成熟、超期、仅报价分列。"""

    quote_matured = counts["quote_denominator"]
    valid_quote = counts["success"] + counts["late_advance"] + counts["only_quote"]
    confirmation = metric(counts["confirmed"], counts["matured"])
    valid_quote_rate = metric(valid_quote, quote_matured)
    quote_rate = metric(counts["success"], quote_matured)
    stages = [
        {
            "key": "pooled", "label": "去重入池", "count": counts["leads"],
            "denominator": None, "rate": None, "state": "ok" if counts["leads"] > 0 else "no_data",
            "matured": counts["matured"], "immature": counts["immatured"],
            "late_advance": None, "only_quote": None, "no_quote": None,
            "note": "去重后的潜在需求总数；未满观察期线索不进入确认率分母",
        },
        {
            "key": "buyer_confirmed", "label": "买家确认", "count": counts["confirmed"],
            "denominator": counts["matured"], "rate": confirmation["rate"], "state": confirmation["state"],
            "matured": counts["matured"], "immature": counts["immatured"],
            "late_advance": None, "only_quote": None, "no_quote": None,
            "note": "观察期内取得买家明确确认数 ÷ 观察期已满线索数；已联系确认率另列",
        },
        {
            "key": "valid_quote", "label": "限时有效报价", "count": valid_quote,
            "denominator": quote_matured, "rate": valid_quote_rate["rate"], "state": valid_quote_rate["state"],
            "matured": quote_matured, "immature": counts["quote_immature"],
            "late_advance": counts["late_advance"], "only_quote": counts["only_quote"],
            "no_quote": counts["no_quote"],
            "note": "报价时限已满的已确认需求中，时限内拿到有效报价的需求数（含按时推进、超期推进与仅报价）",
        },
        {
            "key": "timely_advance", "label": "有效报价且按时推进", "count": counts["success"],
            "denominator": quote_matured, "rate": quote_rate["rate"], "state": quote_rate["state"],
            "matured": quote_matured, "immature": counts["quote_immature"],
            "late_advance": counts["late_advance"], "only_quote": counts["only_quote"],
            "no_quote": counts["no_quote"],
            "note": "时限内同时满足有效报价与买家推进的需求数 ÷ 报价时限已满的已确认需求数；超期推进与仅报价单列",
        },
    ]
    return {
        "evidence_basis": CONVERSION_EVIDENCE_BASIS,
        "leads": counts["leads"],
        "matured": counts["matured"],
        "immature": counts["immatured"],
        "contacted": counts["contacted"],
        "contacted_confirmed": counts["contacted_confirmed"],
        "confirmed": counts["confirmed"],
        "quote_confirmed": counts["quote_confirmed"],
        "quote_matured": quote_matured,
        "quote_immature": counts["quote_immature"],
        "valid_quote": valid_quote,
        "timely_advance": counts["success"],
        "late_advance": counts["late_advance"],
        "only_quote": counts["only_quote"],
        "no_quote": counts["no_quote"],
        "multi_source_leads": multi_source_leads,
        "cross_batch_merged": cross_batch_merged,
        "valid_quote_rate": valid_quote_rate,
        "stages": stages,
        "opportunity_ids": opportunity_ids[:CONVERSION_OPP_LIMIT],
        "opportunity_ids_total": len(opportunity_ids),
        "opportunity_ids_truncated": len(opportunity_ids) > CONVERSION_OPP_LIMIT,
    }


def _source_quality(pairs: list[tuple[Batch, dict]], *, canonical_id, is_multi_source) -> list[dict]:
    """按来源归属汇总来源质量；每条来源基于去重后线索重算，不平均百分比，并给出可回跳标识。"""

    grouped: dict[str, list[tuple[Batch, dict]]] = {}
    for pair in pairs:
        grouped.setdefault(pair[1]["source"], []).append(pair)
    out = []
    for src in sorted(grouped):
        sub = grouped[src]
        counts = _tally([lead for _, lead in sub])
        quote_matured = counts["quote_denominator"]
        valid_quote = counts["success"] + counts["late_advance"] + counts["only_quote"]
        opp_ids = sorted({canonical_id(batch, lead) for batch, lead in sub})
        out.append({
            "source": src,
            **_block(counts),
            "quote_matured": quote_matured,
            "valid_quote": valid_quote,
            "timely_advance": counts["success"],
            "late_advance": counts["late_advance"],
            "only_quote": counts["only_quote"],
            "no_quote": counts["no_quote"],
            "multi_source_leads": sum(1 for batch, lead in sub if is_multi_source(batch, lead)),
            "valid_quote_rate": metric(valid_quote, quote_matured),
            "batch_ids": sorted({batch.source.batch_id for batch, _ in sub}),
            "config_versions": sorted({lead["config_version"] for _, lead in sub}),
            "opportunity_ids": opp_ids[:SOURCE_OPP_LIMIT],
            "opportunity_ids_total": len(opp_ids),
            "opportunity_ids_truncated": len(opp_ids) > SOURCE_OPP_LIMIT,
        })
    return out


def metrics_report(data: RealData, *, batch_id: str | None = None, source: str | None = None,
                   config_version: str | None = None) -> dict:
    # 按配置顺序列批次；没有 batch_id 时只列在当前筛选下仍有线索的批次
    batches = []
    for batch in data.batches:
        if batch_id is not None and batch.source.batch_id != batch_id:
            continue
        if batch_id is None and not any(b is batch for b, _ in data.rows):
            continue
        batches.append({
            "batch_id": batch.source.batch_id, "label": batch.source.label, "cutoff": batch.cutoff,
            "data_class": batch.data_class, "data_origin": batch.origin,
            "source_connector": batch.bundle["config"]["connector"], **batch.params,
            **_from_report(batch.report),
            "by_source": _groups("source", batch.leads), "by_config_version": _groups("config_version", batch.leads),
        })
    # 合计是所选需求去重后的逐条计数。单看一个批次时就是该批自己的线索（批内不归并），
    # 与该批的冻结报告一致；跨批重复的需求在全局列表里只归入池最早的批次。
    scoped_pairs = list(data.rows)
    if batch_id is not None:
        scoped_pairs = [
            (batch, lead)
            for batch in data.batches if batch.source.batch_id == batch_id
            for lead in batch.leads
            if (source is None or lead["source"] == source)
            and (config_version is None or lead["config_version"] == config_version)
        ]
    rows = [lead for _, lead in scoped_pairs]
    counts = _tally(rows)
    total = _block(counts)
    cross_batch_merged = (
        0 if batch_id is not None else sum(
            data.merged_by_key.get(demand_key(lead) or f"{batch.source.batch_id}:{lead['lead_key']}", 0)
            for batch, lead in scoped_pairs
        )
    )
    total.update(batches=len(batches), cross_batch_merged=cross_batch_merged,
                 attribution="按公告 + 轮次 + 标段去重，归属首次入池最早的批次")
    canonical_by_key = {
        (demand_key(lead) or f"{batch.source.batch_id}:{lead['lead_key']}"):
            opportunity_id(batch.source.batch_id, lead["lead_key"])
        for batch, lead in data.all_rows
    }

    def canonical_id(batch: Batch, lead: dict) -> str:
        key = demand_key(lead) or f"{batch.source.batch_id}:{lead['lead_key']}"
        return canonical_by_key.get(key, opportunity_id(batch.source.batch_id, lead["lead_key"]))

    def is_multi_source(batch: Batch, lead: dict) -> bool:
        if batch_id is None:
            key = demand_key(lead) or f"{batch.source.batch_id}:{lead['lead_key']}"
            return len(data.demand_sources.get(key, _lead_sources(batch, lead))) > 1
        return len(_lead_sources(batch, lead)) > 1

    opp_ids = sorted({canonical_id(batch, lead) for batch, lead in scoped_pairs})
    multi_source = sum(1 for batch, lead in scoped_pairs if is_multi_source(batch, lead))
    all_batch_leads = [lead for b in data.batches for lead in b.leads]
    filter_options = {
        "batches": [{"batch_id": b.source.batch_id, "label": b.source.label, "cutoff": b.cutoff}
                    for b in data.batches],
        "sources": sorted({lead["source"] for lead in all_batch_leads}),
        "config_versions": sorted({lead["config_version"] for lead in all_batch_leads}),
    }
    as_of = batches[0]["cutoff"] if batch_id is not None and batches else data.as_of
    return {
        "data_origin": data.data_origin, "as_of": as_of, "batches": batches, "total": total,
        "by_source": _groups("source", rows), "by_config_version": _groups("config_version", rows),
        "unavailable": [state for state in data.states if state["status"] != "ok"],
        "applied_filters": {"batch_id": batch_id, "source": source, "config_version": config_version},
        "filter_options": filter_options,
        "attribution_rule": ATTRIBUTION_RULE,
        "conversion": _conversion_block(counts, multi_source_leads=multi_source,
                                        cross_batch_merged=cross_batch_merged, opportunity_ids=opp_ids),
        "source_quality": _source_quality(scoped_pairs, canonical_id=canonical_id,
                                          is_multi_source=is_multi_source),
    }
