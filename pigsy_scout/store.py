"""SQLite 入池与查询。

粒度：一个来源 + OCID 是一条采购流程，一个 release ID 是一条公告证据。
同一公告重复到达只保留首次观察；当前状态取来源时间最新的公告，
所以旧页重放不会盖掉较新的状态。

整批入池在一个事务里完成：提交前进程中断则一行都不留下，重试等于重新入池。
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import os
import sqlite3

# evidence 表是唯一的事实来源；process_current 视图由它推导每条流程的当前状态。
TABLE_SQL = """
CREATE TABLE IF NOT EXISTS evidence (
    source            TEXT NOT NULL,
    ocid              TEXT NOT NULL,
    release_id        TEXT NOT NULL,
    release_date      TEXT NOT NULL,
    observed_at       TEXT NOT NULL,
    config_version    TEXT NOT NULL,
    package_uri       TEXT,
    license           TEXT,
    buyer_id          TEXT,
    buyer_name        TEXT,
    tender_id         TEXT,
    title             TEXT,
    tender_status     TEXT,
    amount            REAL,
    currency          TEXT,
    tender_period_end TEXT,
    notice_url        TEXT,
    raw_json          TEXT NOT NULL,
    PRIMARY KEY (source, ocid, release_id)
);
CREATE INDEX IF NOT EXISTS evidence_by_process
    ON evidence (source, ocid, release_date);
"""

# 来源时间的排序键。入库时间都由 ocds.format_utc 产出，形如 2026-11-27T13:50:06Z 或
# 2026-11-27T13:50:06.000001Z。给整秒值补足 6 位小数后是定宽文本，字典序就是精确到
# 微秒的时间序。不能用 julianday 等时间函数：SQLite 只看小数秒的前三位。
RELEASE_KEY = (
    "CASE WHEN instr(release_date, '.') THEN release_date"
    " ELSE substr(release_date, 1, 19) || '.000000Z' END"
)

VIEW_SQL = f"""CREATE VIEW process_current AS
SELECT e.*,
       (SELECT MIN(observed_at) FROM evidence x
        WHERE x.source = e.source AND x.ocid = e.ocid) AS first_seen_at,
       (SELECT COUNT(*) FROM evidence x
        WHERE x.source = e.source AND x.ocid = e.ocid) AS evidence_count
FROM evidence e
WHERE e.release_id = (
    SELECT x.release_id FROM evidence x
    WHERE x.source = e.source AND x.ocid = e.ocid
    ORDER BY {RELEASE_KEY} DESC, x.release_id DESC
    LIMIT 1
)"""

INSERT_EVIDENCE = """
INSERT OR IGNORE INTO evidence (
    source, ocid, release_id, release_date, observed_at, config_version,
    package_uri, license, buyer_id, buyer_name, tender_id, title, tender_status,
    amount, currency, tender_period_end, notice_url, raw_json
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

# 在线采集的进度，按筛选范围（来源、接口、阶段）各记一行：范围不同的配置互不推进对方的上界。
# updated_to 是采到末页的最远窗口上界，下一轮原样作为 updatedFrom 发回。
# 上界只前进不回退：同一范围的并发轮次逆序提交时，较短窗口的后提交不会盖掉较远的记录。
# 只在在线采集写入时建表；回放和读命令不碰它。
HARVEST_PROGRESS_SQL = """
CREATE TABLE IF NOT EXISTS harvest_progress (
    connector      TEXT NOT NULL,
    api            TEXT NOT NULL,
    stages         TEXT NOT NULL,
    updated_to     TEXT NOT NULL,
    config_version TEXT NOT NULL,
    completed_at   TEXT NOT NULL,
    PRIMARY KEY (connector, api, stages)
)
"""


def connect(path: str, *, create: bool = True) -> sqlite3.Connection:
    """打开本地库并确保表结构存在。

    create=False 用于只读命令：库文件必须已存在，否则路径写错时会悄悄建出一个空库。
    """

    if not create and not os.path.exists(path):
        raise FileNotFoundError(f"库文件不存在：{path}")
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(TABLE_SQL)
    _ensure_view(conn)
    conn.commit()
    return conn


def _ensure_view(conn: sqlite3.Connection) -> None:
    """视图定义随代码走。

    旧版本代码生成的库里是旧定义，例如按 julianday 排序。重新打开时发现定义不同就替换；
    定义相同则不写库，只读命令不会无故改动数据库。
    """

    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'view' AND name = 'process_current'"
    ).fetchone()
    if row is None or " ".join(row[0].split()) != " ".join(VIEW_SQL.split()):
        conn.execute("DROP VIEW IF EXISTS process_current")
        conn.execute(VIEW_SQL)


def ingest(
    conn: sqlite3.Connection, records, *, observed_at: str, config_version: str, commit=True
):
    """整批写入，返回（新增证据数, 已存在数）。

    新增数取本连接实际插入的行数（total_changes 前后之差）：只统计本连接，
    其他连接并发写入不会让它虚高；INSERT OR IGNORE 跳过的行不算变更。
    commit=False 时留给调用方提交，在线采集用它把推进进度放进同一事务。
    """

    if not records:
        return 0, 0
    rows = [
        (
            record.source, record.ocid, record.release_id, record.release_date,
            observed_at, config_version, record.package_uri, record.license,
            record.buyer_id, record.buyer_name, record.tender_id, record.title,
            record.tender_status, record.amount, record.currency,
            record.tender_period_end, record.notice_url, record.raw_json,
        )
        for record in records
    ]
    baseline = conn.total_changes
    conn.executemany(INSERT_EVIDENCE, rows)
    inserted = conn.total_changes - baseline
    if commit:
        conn.commit()
    return inserted, len(records) - inserted


def read_progress(conn: sqlite3.Connection, connector: str, api: str, stages: str):
    """返回该范围已完成的时间上界；还没有进度表或没有这一行时返回 None。"""

    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'harvest_progress'"
    ).fetchone()
    if exists is None:
        return None
    row = conn.execute(
        "SELECT updated_to FROM harvest_progress WHERE connector = ? AND api = ? AND stages = ?",
        (connector, api, stages),
    ).fetchone()
    return None if row is None else row[0]


def complete_window(
    conn: sqlite3.Connection,
    connector: str,
    api: str,
    stages: str,
    *,
    updated_to: str,
    config_version: str,
    completed_at: str,
) -> None:
    """记下这个范围已完整采到 updated_to。不提交，由调用方与入池一起提交。

    updated_to 是定宽的伦敦墙钟文本，字典序就是时间序。已有更远的上界时不改这一行：
    元数据跟着较远的成功记录走，较短窗口的后提交不会让进度回退。
    """

    conn.execute(HARVEST_PROGRESS_SQL)
    conn.execute(
        """
        INSERT INTO harvest_progress (connector, api, stages, updated_to, config_version, completed_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (connector, api, stages) DO UPDATE SET
            updated_to = excluded.updated_to,
            config_version = excluded.config_version,
            completed_at = excluded.completed_at
        WHERE excluded.updated_to > harvest_progress.updated_to
        """,
        (connector, api, stages, updated_to, config_version, completed_at),
    )


def counts(conn: sqlite3.Connection):
    """返回（流程数, 证据数）。"""

    row = conn.execute(
        "SELECT (SELECT COUNT(*) FROM process_current), (SELECT COUNT(*) FROM evidence)"
    ).fetchone()
    return row[0], row[1]


# 筛选决定（只追加，不覆盖历史）与核实任务（同范围+规则最多一条未关闭任务）。
# 只在首次写入筛选结果时建表；M1 命令与只读查询不碰这两张表。
SCREENING_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS rule_decisions (
    decision_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    source          TEXT NOT NULL,
    ocid            TEXT NOT NULL,
    round_id        TEXT NOT NULL,
    lot_id          TEXT NOT NULL,
    rule_id         TEXT NOT NULL,
    rule_version    TEXT NOT NULL,
    config_version  TEXT NOT NULL,
    evaluated_at    TEXT NOT NULL,
    recorded_at     TEXT NOT NULL,
    outcome         TEXT NOT NULL CHECK (outcome IN ('pass', 'reject', 'verify')),
    reason_code     TEXT NOT NULL,
    reason          TEXT NOT NULL,
    deadline_raw    TEXT,
    deadline_utc    TEXT,
    evidence_refs   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS rule_decisions_by_scope
    ON rule_decisions (source, ocid, round_id, lot_id, rule_id, evaluated_at, decision_id);

CREATE TABLE IF NOT EXISTS verification_tasks (
    task_id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source               TEXT NOT NULL,
    ocid                 TEXT NOT NULL,
    round_id             TEXT NOT NULL,
    lot_id               TEXT NOT NULL,
    rule_id              TEXT NOT NULL,
    status               TEXT NOT NULL CHECK (status IN ('open', 'resolved')),
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL,
    created_decision_id  INTEGER NOT NULL REFERENCES rule_decisions(decision_id),
    latest_decision_id   INTEGER NOT NULL REFERENCES rule_decisions(decision_id),
    resolved_decision_id INTEGER REFERENCES rule_decisions(decision_id),
    synced_evaluated_at  TEXT NOT NULL,
    reason_code          TEXT NOT NULL,
    reason               TEXT NOT NULL,
    rule_version         TEXT NOT NULL,
    evidence_refs        TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS verification_tasks_one_open
    ON verification_tasks (source, ocid, round_id, lot_id, rule_id)
    WHERE status = 'open';
"""


def _time_key(column: str) -> str:
    return (
        f"CASE WHEN instr({column}, '.') THEN {column}"
        f" ELSE substr({column}, 1, 19) || '.000000Z' END"
    )


EVALUATED_KEY = _time_key("evaluated_at")


@dataclass(frozen=True)
class ScreeningOutcome:
    """单条规则评估持久化（或只读回放）后的结果。"""

    draft: object
    decision_id: int | None
    decision_recorded: bool
    historical: bool
    task_action: str  # created | updated | unchanged | resolved | protected_historical | skipped_replay | none
    task_id: int | None
    superseded_task_ids: tuple[int, ...] = ()


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def _parse_utc(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(timezone.utc)


def list_process_ocids(conn: sqlite3.Connection, source: str, *, ocid: str | None = None) -> list[str]:
    if ocid is not None:
        row = conn.execute(
            "SELECT 1 FROM evidence WHERE source = ? AND ocid = ? LIMIT 1", (source, ocid)
        ).fetchone()
        return [ocid] if row is not None else []
    rows = conn.execute(
        "SELECT ocid FROM process_current WHERE source = ?"
        f" ORDER BY {RELEASE_KEY} DESC, ocid",
        (source,),
    ).fetchall()
    return [row[0] for row in rows]


def record_screening(
    conn: sqlite3.Connection,
    drafts,
    *,
    config_version: str,
    recorded_at: str,
    replay_only: bool = False,
) -> list[ScreeningOutcome]:
    """将一批规则评估结果原子写入 rule_decisions 并幂等同步 verification_tasks。

    replay_only=True 时执行纯只读回放：不建表、不写决定、不触碰核实任务。
    即使 replay_only=False，若评估时点早于库中该流程已有证据（observed_at 或 release_date）
    或早于该范围最新现行决定，也自动按历史回放处理：不写入决定表、不触碰核实任务，
    确保历史回放既不污染现行决定历史也不覆盖当前核实任务。
    """

    if replay_only:
        return [
            ScreeningOutcome(
                draft=draft,
                decision_id=None,
                decision_recorded=False,
                historical=True,
                task_action="skipped_replay",
                task_id=None,
            )
            for draft in drafts
        ]

    if not drafts:
        return []

    has_decisions_table = _table_exists(conn, "rule_decisions")
    plan = []
    any_live = False
    for draft in drafts:
        eval_dt = _parse_utc(draft.evaluated_at)
        latest_live = None
        latest_round_eval_at = None
        if has_decisions_table:
            latest_live = conn.execute(
                "SELECT * FROM rule_decisions"
                " WHERE source = ? AND ocid = ? AND round_id = ? AND lot_id = ?"
                "   AND rule_id = ?"
                f" ORDER BY {EVALUATED_KEY} DESC, decision_id DESC LIMIT 1",
                (draft.source, draft.ocid, draft.round_id, draft.lot_id, draft.rule_id),
            ).fetchone()
            # 同一采购轮次若已有更晚评估（例如已由 * 细化为具体标段），较早时点的 * 回放也属历史
            round_row = conn.execute(
                f"SELECT evaluated_at FROM rule_decisions"
                " WHERE source = ? AND ocid = ? AND round_id = ? AND rule_id = ?"
                f" ORDER BY {EVALUATED_KEY} DESC, decision_id DESC LIMIT 1",
                (draft.source, draft.ocid, draft.round_id, draft.rule_id),
            ).fetchone()
            if round_row is not None:
                latest_round_eval_at = round_row[0]
        older_than_live = (
            (latest_live is not None and eval_dt < _parse_utc(latest_live["evaluated_at"]))
            or (latest_round_eval_at is not None and eval_dt < _parse_utc(latest_round_eval_at))
        )
        is_historical = bool(draft.has_future_evidence or older_than_live)
        if not is_historical:
            any_live = True
        plan.append((draft, eval_dt, latest_live, is_historical))

    if not any_live:
        return [
            ScreeningOutcome(
                draft=draft,
                decision_id=None,
                decision_recorded=False,
                historical=True,
                task_action="protected_historical",
                task_id=None,
            )
            for draft, _, _, _ in plan
        ]

    outcomes: list[ScreeningOutcome] = []
    # 按 (source, ocid, round_id, rule_id) 追踪本轮现行评估中的具体标段与是否仍含占位 *
    round_live_lots: dict[tuple[str, str, str, str], list[tuple[int, int, datetime, str]]] = {}
    round_has_star_or_hist: set[tuple[str, str, str, str]] = set()

    conn.execute("BEGIN")
    try:
        for stmt in SCREENING_TABLES_SQL.strip().split(";"):
            stmt = stmt.strip()
            if stmt:
                conn.execute(stmt)

        for draft, eval_dt, latest_live, is_historical in plan:
            rkey = (draft.source, draft.ocid, draft.round_id, draft.rule_id)
            if is_historical:
                round_has_star_or_hist.add(rkey)
                outcomes.append(
                    ScreeningOutcome(
                        draft=draft,
                        decision_id=None,
                        decision_recorded=False,
                        historical=True,
                        task_action="protected_historical",
                        task_id=None,
                    )
                )
                continue

            refs_json = draft.evidence_refs_json()
            identical = (
                latest_live is not None
                and latest_live["evaluated_at"] == draft.evaluated_at
                and latest_live["rule_version"] == draft.rule_version
                and latest_live["config_version"] == config_version
                and latest_live["outcome"] == draft.outcome
                and latest_live["reason_code"] == draft.reason_code
                and latest_live["reason"] == draft.reason
                and latest_live["deadline_raw"] == draft.deadline_raw
                and latest_live["deadline_utc"] == draft.deadline_utc
                and latest_live["evidence_refs"] == refs_json
            )

            if identical:
                decision_id = latest_live["decision_id"]
                decision_recorded = False
            else:
                cursor = conn.execute(
                    """
                    INSERT INTO rule_decisions (
                        source, ocid, round_id, lot_id, rule_id, rule_version,
                        config_version, evaluated_at, recorded_at,
                        outcome, reason_code, reason, deadline_raw, deadline_utc,
                        evidence_refs
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        draft.source, draft.ocid, draft.round_id, draft.lot_id,
                        draft.rule_id, draft.rule_version, config_version,
                        draft.evaluated_at, recorded_at,
                        draft.outcome, draft.reason_code, draft.reason,
                        draft.deadline_raw, draft.deadline_utc, refs_json,
                    ),
                )
                decision_id = cursor.lastrowid
                decision_recorded = True

            task_action, task_id = _sync_verification_task(
                conn,
                draft=draft,
                decision_id=decision_id,
                refs_json=refs_json,
                recorded_at=recorded_at,
                eval_dt=eval_dt,
            )
            outcome_idx = len(outcomes)
            outcomes.append(
                ScreeningOutcome(
                    draft=draft,
                    decision_id=decision_id,
                    decision_recorded=decision_recorded,
                    historical=False,
                    task_action=task_action,
                    task_id=task_id,
                )
            )
            if draft.lot_id == "*":
                round_has_star_or_hist.add(rkey)
            else:
                round_live_lots.setdefault(rkey, []).append(
                    (outcome_idx, decision_id, eval_dt, draft.evaluated_at)
                )

        # 同一采购轮次已由占位范围 * 明确细化为具体标段时，收尾该轮次原 * 开放核实任务
        for rkey, entries in round_live_lots.items():
            if rkey in round_has_star_or_hist or not entries:
                continue
            source, ocid, round_id, rule_id = rkey
            first_idx, superseding_dec_id, eval_dt, eval_str = entries[0]
            closed_id = _resolve_superseded_placeholder_task(
                conn,
                source=source,
                ocid=ocid,
                round_id=round_id,
                rule_id=rule_id,
                superseding_decision_id=superseding_dec_id,
                eval_dt=eval_dt,
                eval_str=eval_str,
                recorded_at=recorded_at,
            )
            if closed_id is not None:
                prev = outcomes[first_idx]
                outcomes[first_idx] = ScreeningOutcome(
                    draft=prev.draft,
                    decision_id=prev.decision_id,
                    decision_recorded=prev.decision_recorded,
                    historical=prev.historical,
                    task_action=prev.task_action,
                    task_id=prev.task_id,
                    superseded_task_ids=prev.superseded_task_ids + (closed_id,),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return outcomes


def _resolve_superseded_placeholder_task(
    conn: sqlite3.Connection,
    *,
    source: str,
    ocid: str,
    round_id: str,
    rule_id: str,
    superseding_decision_id: int,
    eval_dt: datetime,
    eval_str: str,
    recorded_at: str,
) -> int | None:
    """只关闭同一 (source, ocid, round_id, rule_id) 上已被具体标段明确替代的 * 开放任务。"""

    open_star = conn.execute(
        "SELECT * FROM verification_tasks"
        " WHERE source = ? AND ocid = ? AND round_id = ? AND lot_id = '*'"
        "   AND rule_id = ? AND status = 'open'",
        (source, ocid, round_id, rule_id),
    ).fetchone()
    if open_star is None:
        return None
    if eval_dt < _parse_utc(open_star["synced_evaluated_at"]):
        return None
    conn.execute(
        """
        UPDATE verification_tasks
        SET status = 'resolved', updated_at = ?, latest_decision_id = ?,
            resolved_decision_id = ?, synced_evaluated_at = ?
        WHERE task_id = ?
        """,
        (recorded_at, superseding_decision_id, superseding_decision_id, eval_str, open_star["task_id"]),
    )
    return open_star["task_id"]


def _sync_verification_task(
    conn: sqlite3.Connection,
    *,
    draft,
    decision_id: int,
    refs_json: str,
    recorded_at: str,
    eval_dt: datetime,
) -> tuple[str, int | None]:
    open_task = conn.execute(
        "SELECT * FROM verification_tasks"
        " WHERE source = ? AND ocid = ? AND round_id = ? AND lot_id = ?"
        "   AND rule_id = ? AND status = 'open'",
        (draft.source, draft.ocid, draft.round_id, draft.lot_id, draft.rule_id),
    ).fetchone()

    if draft.outcome == "verify":
        if open_task is None:
            cursor = conn.execute(
                """
                INSERT INTO verification_tasks (
                    source, ocid, round_id, lot_id, rule_id, status,
                    created_at, updated_at, created_decision_id, latest_decision_id,
                    resolved_decision_id, synced_evaluated_at,
                    reason_code, reason, rule_version, evidence_refs
                ) VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)
                """,
                (
                    draft.source, draft.ocid, draft.round_id, draft.lot_id,
                    draft.rule_id, recorded_at, recorded_at,
                    decision_id, decision_id, draft.evaluated_at,
                    draft.reason_code, draft.reason, draft.rule_version, refs_json,
                ),
            )
            return "created", cursor.lastrowid

        synced_dt = _parse_utc(open_task["synced_evaluated_at"])
        if eval_dt < synced_dt:
            return "protected_historical", open_task["task_id"]
        if (
            open_task["latest_decision_id"] == decision_id
            and open_task["synced_evaluated_at"] == draft.evaluated_at
            and open_task["reason_code"] == draft.reason_code
            and open_task["reason"] == draft.reason
            and open_task["rule_version"] == draft.rule_version
            and open_task["evidence_refs"] == refs_json
        ):
            return "unchanged", open_task["task_id"]
        conn.execute(
            """
            UPDATE verification_tasks
            SET updated_at = ?, latest_decision_id = ?, synced_evaluated_at = ?,
                reason_code = ?, reason = ?, rule_version = ?, evidence_refs = ?
            WHERE task_id = ?
            """,
            (
                recorded_at, decision_id, draft.evaluated_at,
                draft.reason_code, draft.reason, draft.rule_version, refs_json,
                open_task["task_id"],
            ),
        )
        return "updated", open_task["task_id"]

    # pass / reject：若存在开放任务且评估时点不早于任务同步时点，则关闭该任务
    if open_task is not None:
        synced_dt = _parse_utc(open_task["synced_evaluated_at"])
        if eval_dt < synced_dt:
            return "protected_historical", open_task["task_id"]
        conn.execute(
            """
            UPDATE verification_tasks
            SET status = 'resolved', updated_at = ?, latest_decision_id = ?,
                resolved_decision_id = ?, synced_evaluated_at = ?
            WHERE task_id = ?
            """,
            (recorded_at, decision_id, decision_id, draft.evaluated_at, open_task["task_id"]),
        )
        return "resolved", open_task["task_id"]
    return "none", None


def list_decisions(
    conn: sqlite3.Connection,
    *,
    source: str,
    ocid: str | None = None,
):
    if not _table_exists(conn, "rule_decisions"):
        return []
    clauses = ["source = ?"]
    params: list[object] = [source]
    if ocid is not None:
        clauses.append("ocid = ?")
        params.append(ocid)
    where = " AND ".join(clauses)
    return conn.execute(
        f"SELECT * FROM rule_decisions WHERE {where}"
        f" ORDER BY ocid, round_id, lot_id, rule_id, {EVALUATED_KEY} DESC, decision_id DESC",
        params,
    ).fetchall()


def current_live_decision_ids(conn: sqlite3.Connection, *, source: str) -> set[int]:
    """返回每个现行有效范围最新决定的 decision_id。

    若同一 (source, ocid, round_id, rule_id) 已有更晚（或同评估时点且更大 decision_id）的
    具体标段决定（lot_id <> '*'），则原 '*' 占位决定不再视为当前，而是退为历史记录。
    """

    if not _table_exists(conn, "rule_decisions"):
        return set()
    d_key = _time_key("d.evaluated_at")
    c_key = _time_key("c.evaluated_at")
    rows = conn.execute(
        f"""
        SELECT d.decision_id
        FROM rule_decisions d
        WHERE d.source = ?
          AND d.decision_id = (
              SELECT x.decision_id FROM rule_decisions x
              WHERE x.source = d.source AND x.ocid = d.ocid
                AND x.round_id = d.round_id AND x.lot_id = d.lot_id
                AND x.rule_id = d.rule_id
              ORDER BY {EVALUATED_KEY} DESC, x.decision_id DESC
              LIMIT 1
          )
          AND NOT (
              d.lot_id = '*'
              AND EXISTS (
                  SELECT 1 FROM rule_decisions c
                  WHERE c.source = d.source AND c.ocid = d.ocid
                    AND c.round_id = d.round_id AND c.rule_id = d.rule_id
                    AND c.lot_id <> '*'
                    AND (
                        {c_key} > {d_key}
                        OR ({c_key} = {d_key} AND c.decision_id > d.decision_id)
                    )
              )
          )
        """,
        (source,),
    ).fetchall()
    return {row[0] for row in rows}


def list_verification_tasks(
    conn: sqlite3.Connection,
    *,
    source: str,
    status: str = "open",
    ocid: str | None = None,
):
    if not _table_exists(conn, "verification_tasks"):
        return []
    clauses = ["source = ?"]
    params: list[object] = [source]
    if status != "all":
        clauses.append("status = ?")
        params.append(status)
    if ocid is not None:
        clauses.append("ocid = ?")
        params.append(ocid)
    where = " AND ".join(clauses)
    return conn.execute(
        f"SELECT * FROM verification_tasks WHERE {where}"
        " ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, task_id DESC",
        params,
    ).fetchall()


def task_counts(conn: sqlite3.Connection, *, source: str) -> tuple[int, int]:
    """返回（未关闭任务数, 已关闭任务数）。"""

    if not _table_exists(conn, "verification_tasks"):
        return 0, 0
    row = conn.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN status = 'resolved' THEN 1 ELSE 0 END), 0)
        FROM verification_tasks
        WHERE source = ?
        """,
        (source,),
    ).fetchone()
    return row[0], row[1]


def list_processes(conn: sqlite3.Connection):
    return conn.execute(
        f"SELECT * FROM process_current ORDER BY {RELEASE_KEY} DESC, source, ocid"
    ).fetchall()


def get_process(conn: sqlite3.Connection, source: str, ocid: str):
    return conn.execute(
        "SELECT * FROM process_current WHERE source = ? AND ocid = ?", (source, ocid)
    ).fetchone()


def get_evidence(conn: sqlite3.Connection, source: str, ocid: str):
    return conn.execute(
        "SELECT * FROM evidence WHERE source = ? AND ocid = ?"
        f" ORDER BY {RELEASE_KEY} DESC, release_id DESC",
        (source, ocid),
    ).fetchall()
