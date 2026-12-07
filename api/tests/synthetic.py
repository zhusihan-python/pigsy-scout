"""合成批次与合成运营库：全部是模拟数据，供 mode=real 的测试读取，不含任何真实来源内容。

批次用产品自己的 CLI 走一遍入池、开任务、记事件、冻结快照，所以库结构与真实批次库相同、
快照内保存的报告就是 metrics.py 的输出。数据性质为 simulated，API 会把 data_origin 标成 simulated。
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sqlite3
from pathlib import Path

from pigsy_scout import cli, scout_schedule, store, workbench

ROOT = Path(__file__).resolve().parents[2]
A_CONFIG = str(ROOT / "configs/validate-procurement.json")
INPUTS = ROOT / "fixtures/m2/simulated-procurement-base.json"
PACKAGE = ROOT / "fixtures/fts-2026-11-30.json"
EVENTS = ROOT / "fixtures/m3"
POOLED = "2026-11-30T03:00:00Z"
FROM, TO = "2026-11-30T00:00:00Z", "2026-11-30T23:59:59Z"
OPEN, DUE = "2026-12-11T12:00:00Z", "2026-12-20T12:00:00Z"
OBS, QH = 336, 72
MATURE_CUTOFF = "2026-12-21T00:00:00Z"  # 5 条线索的观察期（入池 + 336h）与报价时限都已满
EARLY_CUTOFF = "2026-12-01T00:00:00Z"  # 全部未成熟，且任务尚未开设


def run(*argv) -> str:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main([str(piece) for piece in argv])
    if code:
        raise AssertionError(f"合成数据构造失败：{argv[0]} 退出 {code}\n{err.getvalue()}")
    return out.getvalue()


def _event(name: str, event_id: str, **overrides) -> dict:
    event = json.loads((EVENTS / f"{name}.json").read_text(encoding="utf-8"))
    event.update(event_id=event_id, data_class="operational", **overrides)
    return event


def build_batch(root: Path, batch_id: str, *, cutoff: str, count: int, with_tasks: bool,
                data_class: str = "operational") -> tuple[Path, Path]:
    """建一个合成批次，返回 (快照路径, 批库路径)。

    有任务时前 4 条线索依次是：确认+报价+推进、确认+两次相同报价+推进、确认+仅报价、买家回复未确认；
    其余线索没有任务。
    """

    ocids = [f"ocds-sim-ui3-{batch_id}-{i}" for i in range(1, count + 1)]
    src = json.loads(PACKAGE.read_text(encoding="utf-8"))
    template = next(r for r in src["releases"] if r["ocid"] == "ocds-h6vhtk-07c5d0")
    releases = []
    for i, ocid in enumerate(ocids, start=1):
        release = json.loads(json.dumps(template))
        release["ocid"] = ocid
        release["id"] = f"sim-ui3-{batch_id}-{i}"
        release["tender"]["id"] = ocid
        release["tender"]["title"] = f"模拟：UI2 真实模式测试需求 {batch_id}-{i}"
        release["buyer"]["name"] = f"模拟采购单位 {batch_id}-{i}"
        releases.append(release)
    package = root / f"{batch_id}-package.json"
    package.write_text(json.dumps(dict(src, releases=releases), ensure_ascii=False), encoding="utf-8")
    db = root / f"{batch_id}.sqlite"
    run("run", "--config", A_CONFIG, "--db", db, "--observed-at", POOLED, "--input", package)

    src = json.loads(INPUTS.read_text(encoding="utf-8"))
    base = next(c for c in src["candidates"] if c["candidate_id"] == "sim-road-marking-a")
    inputs = root / f"{batch_id}-inputs.json"
    candidates = [dict(json.loads(json.dumps(base)), candidate_id=f"sim-ui3-{batch_id}-{i}", ocid=ocid,
                       round_id=ocid, lot_id="*") for i, ocid in enumerate(ocids, start=1)]
    inputs.write_text(json.dumps(dict(src, data_class=data_class, candidates=candidates), ensure_ascii=False),
                      encoding="utf-8")

    eid = lambda index, number: f"sim-ui3-{batch_id}-e{index}-{number}"
    if with_tasks:
        tasks = []
        for i in range(1, min(count, 4) + 1):
            out = run("validation", "open", "--config", A_CONFIG, "--db", db, "--inputs", inputs,
                      "--candidate", f"sim-ui3-{batch_id}-{i}", "--owner", "模拟运营", "--question", "模拟核实",
                      "--due", DUE, "--at", OPEN)
            tasks.append(int(out.split("任务 #")[1].split("：")[0]))
        def buyer(index: int) -> dict:
            return {"role": "procurement_lead", "organization": f"模拟采购单位 {batch_id}-{index + 1}",
                    "by": "模拟采购负责人"}

        supplier = {"by": "模拟供应商", "role": "supplier", "supplier": "模拟供应商"}
        plans = {
            0: [("a1-confirm", buyer(0)), ("a1-quote", supplier), ("a1-advance", {**buyer(0), "quote_event_id": eid(0, 1)})],
            # 第二条线索收到两份内容相同的报价：重复报价不能让成功数或需求数多计
            1: [("a1-confirm", buyer(1)), ("a1-quote", supplier), ("a1-quote", supplier),
                ("a1-advance", {**buyer(1), "quote_event_id": eid(1, 1)})],
            2: [("a1-confirm", buyer(2)), ("a1-quote", supplier)],
        }
        for index, steps in plans.items():
            for number, (name, overrides) in enumerate(steps):
                path = root / f"{batch_id}-event-{index}-{number}.json"
                path.write_text(json.dumps(_event(name, eid(index, number), **overrides), ensure_ascii=False),
                                encoding="utf-8")
                run("validation", "record", "--config", A_CONFIG, "--db", db, "--task", tasks[index], "--file", path)
        # 第四条线索：买家回复但未确认，不算确认，算已联系
        reply = {"data_class": "operational", "note": "模拟事件", "event_id": f"sim-ui3-{batch_id}-reply",
                 "type": "reply", "at": "2026-12-12T09:00:00Z", "by": "模拟买家", "role": "buyer",
                 "organization": f"模拟采购单位 {batch_id}-4", "evidence_ref": f"sim-reply-{batch_id}"}
        path = root / f"{batch_id}-event-reply.json"
        path.write_text(json.dumps(reply, ensure_ascii=False), encoding="utf-8")
        run("validation", "record", "--config", A_CONFIG, "--db", db, "--task", tasks[3], "--file", path)

    # 全部是模拟数据。默认标为 operational 并附证据白名单，只为走通真实模式的读取路径；
    # 只在临时目录内存在，不写入任何证据目录。data_class="simulated" 用于核对真实模式拒绝模拟数据。
    whitelist = None
    with contextlib.closing(sqlite3.connect(db)) as conn:
        if with_tasks:
            conn.execute("UPDATE validation_tasks SET data_class = ?", (data_class,))
            conn.execute("UPDATE validation_events SET data_class = ?", (data_class,))
            conn.commit()
        if data_class == "operational":
            whitelist = root / f"{batch_id}-evidence-list.json"
            whitelist.write_text(json.dumps({"data_class": "operational", "evidence": [
                {"source": r[0], "ocid": r[1], "release_id": r[2],
                 "raw_sha256": hashlib.sha256(r[3].encode("utf-8")).hexdigest()}
                for r in conn.execute("SELECT source, ocid, release_id, raw_json FROM evidence")]},
                ensure_ascii=False), encoding="utf-8")
    snapshot = root / f"{batch_id}-snapshot.json"
    run("metrics", "--config", A_CONFIG, "--db", db, "--inputs", inputs, "--at", cutoff,
        "--observation-hours", OBS, "--quote-deadline-hours", QH, "--pooled-from", FROM, "--pooled-to", TO,
        "--data-class", data_class, *(["--evidence-list", whitelist] if whitelist else []),
        "--save", snapshot, "--json")
    return snapshot, db


def set_screening(db: Path, ocid: str, outcome: str, *, lot_id: str = "*", round_id: str | None = None) -> None:
    """在合成批库里写一条筛选决定（只用于测试库）。"""

    with contextlib.closing(sqlite3.connect(db)) as conn:
        conn.executescript(store.SCREENING_TABLES_SQL)
        conn.execute(
            "INSERT INTO rule_decisions (source, ocid, round_id, lot_id, rule_id, rule_version, config_version, "
            "evaluated_at, recorded_at, outcome, reason_code, reason, evidence_refs) "
            "VALUES ('find_tender', ?, ?, ?, 'sim-rule', '1.0.0', 'sim-ui3', '2026-12-01T00:00:00Z', "
            "'2026-12-01T00:00:00Z', ?, 'sim-reason', '模拟决定', '[]')",
            (ocid, round_id or ocid, lot_id, outcome),
        )
        conn.commit()


def build_workbench(path: Path) -> None:
    """合成运营库：两个探测。一个已启用调度、最近一次运行失败并带失败步骤；另一个没有调度也没有运行。"""

    with contextlib.closing(sqlite3.connect(path)) as conn:
        _fill_workbench(conn)


def build_old_workbench(path: Path) -> None:
    """只有探测表、没有调度与运行表的旧库：一切调度信息都应是未知。"""

    with contextlib.closing(sqlite3.connect(path)) as conn:
        _fill_workbench(conn)
        for table in ("scout_schedules", "scout_schedule_runs", "scout_schedule_steps", "scout_schedule_backlog",
                      "scout_schedule_seen"):
            conn.execute(f"DROP TABLE {table}")
        conn.commit()


def _fill_workbench(conn: sqlite3.Connection) -> None:
    conn.executescript(workbench.WORKBENCH_SCHEMA)
    conn.executescript(scout_schedule.SCHEMA_SQL)
    conn.executemany("INSERT INTO scouts (scout_id, name, path_type, status, active_version_id, latest_version_id, "
                     "created_at, updated_at) VALUES (?, ?, 'creator', 'active', ?, ?, ?, ?)", [
        ("sim-scout-1", "模拟探测一", "sim-v1", "sim-v1", "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z"),
        ("sim-scout-2", "模拟探测二", "sim-v2", "sim-v2", "2026-12-02T00:00:00Z", "2026-12-02T00:00:00Z"),
    ])
    conn.executemany("INSERT INTO scout_versions (version_id, scout_id, version_num, version_tag, change_note, "
                     "config_json, created_at) VALUES (?, ?, 1, '模拟版本', '', '{}', ?)", [
        ("sim-v1", "sim-scout-1", "2026-12-01T00:00:00Z"), ("sim-v2", "sim-scout-2", "2026-12-02T00:00:00Z"),
    ])
    conn.execute("INSERT INTO scout_schedules (scout_id, version_id, enabled, timezone, frequency, daily_at, "
                 "budget_requests, next_run_at, updated_at) VALUES ('sim-scout-1', 'sim-v1', 1, 'Asia/Shanghai', "
                 "'daily', '09:00', 20, '2026-12-08T01:00:00Z', '2026-12-01T00:00:00Z')")
    conn.execute("INSERT INTO scout_schedule_runs (run_id, scout_id, version_id, trigger_kind, planned_for, "
                 "started_at, finished_at, status, requests, summary_json) VALUES ('sim-run-1', 'sim-scout-1', "
                 "'sim-v1', 'schedule', '2026-12-07T01:00:00Z', '2026-12-07T01:00:00Z', '2026-12-07T01:05:00Z', "
                 "'failed', 3, '{}')")
    conn.execute("INSERT INTO scout_schedule_steps (run_id, scout_id, source, status, message, at) VALUES "
                 "('sim-run-1', 'sim-scout-1', 'discovery', 'failed', '/Users/sim/secret-token 路径不应外泄', "
                 "'2026-12-07T01:01:00Z')")
    conn.commit()
