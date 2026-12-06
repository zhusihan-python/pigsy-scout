"""路径 B · P1 定时增量（A1 / A2 / A6）。

按 Scout 和配置版本保存定时设置（开关、时区、频率、预算、下次执行），每次执行分来源记录步骤与游标。

- 调度不是常驻进程：状态全在 workbench.sqlite，只有某个进程调用 `tick()` 时才检查到点并执行。
  进程退出后未完成的运行在下次 `tick()` 被标为 interrupted，游标不前进；可手动重试。
- 并发：认领在单个 BEGIN IMMEDIATE 里完成，同一条计划同时只有一个执行者，重复到点只跑一次。
- 游标分来源：探测（discovery）记最近一次成功运行的时间；评论（comments）按视频记最近一次成功读取到的
  最早发布时间。只有该步骤成功落库才写入游标，失败或未执行的视频下次继续。
- 增量读评论：YouTube commentThreads.list 按 videoId 过滤时没有 publishedAfter 参数（官方文档核对于
  2026-12-07），所以按时间序取首页，在本地与已见过的评论比较。一页里全是没见过的就往后翻，读到已见过的
  评论为止；预算不够时保存续页令牌下次续读，游标不推进。不改变手动批次的分页进度。
- 定时发现每次到点都重新查询，不复用缓存期内的旧快照，否则两次到点之间新发布的视频要等快照到期才可见。
- 暂停、来源撤权或回放模式下不发起任何真实请求：先查开关与版本，再走既有运行入口与评论上下文校验。
- 额度分两层：评论请求预算每次执行共享（失败步骤已发出的页也占用）；在此之上，评论与探测的每次实际请求
  都扣减来源的每小时频率上限（同一张计数表，每个请求只记一次），被限流时不发请求、不推进游标。
- 重复执行不改变漏斗：只有出现新评论的视频才会重新识别，候选按（运行, 视频, 评论）幂等写入。
"""

from __future__ import annotations

import json
import re
import sqlite3
import re
import time
import uuid
import zoneinfo
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import pathb_analysis as analysis_mod
from . import pathb_comments as comments_mod
from . import workbench as wb_mod

SOURCE_DISCOVERY = "discovery"
SOURCE_COMMENTS = "comments"
SOURCES = (SOURCE_DISCOVERY, SOURCE_COMMENTS)

FREQ_INTERVAL = "interval"
FREQ_DAILY = "daily"
FREQUENCIES = (FREQ_INTERVAL, FREQ_DAILY)

STEP_OK = "ok"
STEP_FAILED = "failed"
STEP_SKIPPED = "skipped"
STEP_PENDING = "pending"  # 积压未读完：可恢复，游标不推进

RUN_RUNNING = "running"
RUN_SUCCEEDED = "succeeded"
RUN_PARTIAL = "partial"
RUN_FAILED = "failed"
RUN_BLOCKED = "blocked"
RUN_INTERRUPTED = "interrupted"
RUN_PAUSED = "paused"
RUN_LABELS = {
    RUN_RUNNING: "执行中", RUN_SUCCEEDED: "成功", RUN_PARTIAL: "部分失败", RUN_FAILED: "失败",
    RUN_BLOCKED: "受阻（未外联）", RUN_INTERRUPTED: "中断（进程退出）", RUN_PAUSED: "已暂停",
}

MIN_INTERVAL_MINUTES = 15
MAX_BUDGET = 100
MAX_RUNS_LISTED = 50
STOP_KINDS = ("unauthorized", "quota_exceeded", "rate_limited", "expired", "comments_disabled", "replay_blocked")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS scout_schedules (
    scout_id         TEXT PRIMARY KEY,
    version_id       TEXT NOT NULL,
    enabled          INTEGER NOT NULL DEFAULT 0,
    timezone         TEXT NOT NULL,
    frequency        TEXT NOT NULL,
    interval_minutes INTEGER,
    daily_at         TEXT NOT NULL DEFAULT '',
    budget_requests  INTEGER NOT NULL,
    page_size        INTEGER NOT NULL DEFAULT 100,
    next_run_at      TEXT NOT NULL DEFAULT '',
    state            TEXT NOT NULL DEFAULT 'idle',
    updated_at       TEXT NOT NULL,
    updated_by       TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS scout_schedule_runs (
    run_id        TEXT PRIMARY KEY,
    scout_id      TEXT NOT NULL,
    version_id    TEXT NOT NULL,
    trigger_kind  TEXT NOT NULL,
    retry_of      TEXT NOT NULL DEFAULT '',
    planned_for   TEXT NOT NULL,
    started_at    TEXT NOT NULL,
    finished_at   TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL,
    requests      INTEGER NOT NULL DEFAULT 0,
    summary_json  TEXT NOT NULL DEFAULT '{}',
    owner         TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_scout_schedule_runs_scout ON scout_schedule_runs (scout_id, started_at DESC);
CREATE TABLE IF NOT EXISTS scout_schedule_steps (
    step_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        TEXT NOT NULL,
    scout_id      TEXT NOT NULL,
    source        TEXT NOT NULL,
    video_id      TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL,
    cursor_before TEXT NOT NULL DEFAULT '',
    cursor_after  TEXT NOT NULL DEFAULT '',
    requests      INTEGER NOT NULL DEFAULT 0,
    new_comments  INTEGER NOT NULL DEFAULT 0,
    late_comments INTEGER NOT NULL DEFAULT 0,
    message       TEXT NOT NULL DEFAULT '',
    at            TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scout_schedule_backlog (
    scout_id  TEXT NOT NULL,
    video_id  TEXT NOT NULL,
    token     TEXT NOT NULL,
    run_id    TEXT NOT NULL,
    at        TEXT NOT NULL,
    PRIMARY KEY (scout_id, video_id)
);
CREATE TABLE IF NOT EXISTS scout_schedule_seen (
    scout_id    TEXT NOT NULL,
    video_id    TEXT NOT NULL,
    comment_id  TEXT NOT NULL,
    at          TEXT NOT NULL,
    PRIMARY KEY (scout_id, video_id, comment_id)
);
CREATE INDEX IF NOT EXISTS idx_scout_schedule_steps_cursor
    ON scout_schedule_steps (scout_id, source, video_id, status, step_id DESC);
"""


class ScheduleError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def now_iso() -> str:
    return iso(datetime.now(timezone.utc))


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse(text: str) -> datetime:
    return datetime.fromisoformat(str(text).replace("Z", "+00:00"))


def _text(raw) -> str:
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return str(raw if raw is not None else "").strip()


def _zone(name: str):
    try:
        return zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        raise ScheduleError(f"时区无效：{name or '（空）'}（请用 Asia/Shanghai 这样的 IANA 名称）") from None


def next_occurrence(schedule: dict, after: datetime) -> datetime:
    """从 after 起下一次执行时间：间隔频率为 after + 间隔；每日频率为 after 之后该时区的第一个 HH:MM。"""

    if schedule["frequency"] == FREQ_DAILY:
        hour, minute = (int(x) for x in schedule["daily_at"].split(":"))
        local = after.astimezone(_zone(schedule["timezone"]))
        candidate = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= local:
            candidate += timedelta(days=1)
        return candidate.astimezone(timezone.utc)
    return after + timedelta(minutes=int(schedule["interval_minutes"]))


def advance(schedule: dict, due_at: datetime, now: datetime) -> datetime:
    """认领时推进下次执行：从本次计划时点按频率步进到 now 之后，停用期间错过的次数不补跑。"""

    step = timedelta(minutes=int(schedule["interval_minutes"])) if schedule["frequency"] == FREQ_INTERVAL else None
    nxt = next_occurrence(schedule, due_at)
    for _ in range(100000):
        if nxt > now:
            return nxt
        nxt = nxt + step if step else next_occurrence(schedule, nxt)
    return next_occurrence(schedule, now)


class ScheduleStore:
    def __init__(self, db_path):
        self.db_path = Path(db_path).resolve()
        with self._conn() as conn:
            conn.executescript(SCHEMA_SQL)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def get(self, scout_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM scout_schedules WHERE scout_id = ?", (scout_id,)).fetchone()
        return dict(row) if row else None

    def list(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM scout_schedules ORDER BY scout_id").fetchall()
        return [dict(r) for r in rows]

    def save(self, row: dict) -> dict:
        cols = ("scout_id", "version_id", "enabled", "timezone", "frequency", "interval_minutes", "daily_at",
                "budget_requests", "page_size", "next_run_at", "state", "updated_at", "updated_by")
        with self._conn() as conn:
            conn.execute(
                f"INSERT INTO scout_schedules ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
                "ON CONFLICT(scout_id) DO UPDATE SET version_id = excluded.version_id, enabled = excluded.enabled, "
                "timezone = excluded.timezone, frequency = excluded.frequency, "
                "interval_minutes = excluded.interval_minutes, daily_at = excluded.daily_at, "
                "budget_requests = excluded.budget_requests, page_size = excluded.page_size, "
                "next_run_at = excluded.next_run_at, state = excluded.state, "
                "updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                [row[c] for c in cols],
            )
        return self.get(row["scout_id"])

    def due(self, now: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM scout_schedules WHERE enabled = 1 AND state = 'idle' AND next_run_at != '' "
                "AND next_run_at <= ? ORDER BY next_run_at, scout_id", (now,),
            ).fetchall()
        return [dict(r) for r in rows]

    def claim(self, scout_id: str, run_id: str, *, planned_for: str, next_run_at: str, now: str, owner: str) -> dict | None:
        """认领到点计划并写入运行记录，同一事务；被别的执行者抢先认领则返回 None。"""

        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "UPDATE scout_schedules SET state = 'running', next_run_at = ? WHERE scout_id = ? "
                "AND enabled = 1 AND state = 'idle'", (next_run_at, scout_id),
            )
            if cur.rowcount != 1:
                return None
            conn.execute(
                "INSERT INTO scout_schedule_runs (run_id, scout_id, version_id, trigger_kind, planned_for, started_at, "
                "status, owner) VALUES (?, ?, ?, 'tick', ?, ?, 'running', ?)",
                (run_id, scout_id, self.get(scout_id)["version_id"], planned_for, now, owner),
            )
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM scout_schedule_runs WHERE run_id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def list_runs(self, scout_id: str, limit: int = MAX_RUNS_LISTED) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM scout_schedule_runs WHERE scout_id = ? ORDER BY started_at DESC, rowid DESC LIMIT ?",
                (scout_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def open_run(self, *, run_id: str, scout_id: str, version_id: str, trigger_kind: str, retry_of: str, now: str,
                 owner: str) -> dict:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO scout_schedule_runs (run_id, scout_id, version_id, trigger_kind, retry_of, planned_for, "
                "started_at, status, owner) VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?)",
                (run_id, scout_id, version_id, trigger_kind, retry_of, now, now, owner),
            )
        return self.get_run(run_id)

    def finish_run(self, run_id: str, *, status: str, requests: int, summary: dict, now: str) -> dict:
        with self._conn() as conn:
            conn.execute(
                "UPDATE scout_schedule_runs SET status = ?, requests = ?, summary_json = ?, finished_at = ? "
                "WHERE run_id = ?", (status, requests, json.dumps(summary, ensure_ascii=False), now, run_id),
            )
            conn.execute("UPDATE scout_schedules SET state = 'idle' WHERE scout_id = "
                         "(SELECT scout_id FROM scout_schedule_runs WHERE run_id = ?)", (run_id,))
        return self.get_run(run_id)

    def recover(self, owner: str, now: str) -> list[str]:
        """其他执行者留下的执行中记录（进程退出、崩溃）标为中断；游标不动。"""

        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT run_id, scout_id FROM scout_schedule_runs WHERE status = 'running' AND owner != ?",
                (owner,),
            ).fetchall()
            conn.executemany(
                "UPDATE scout_schedule_runs SET status = ?, finished_at = ? WHERE run_id = ? AND status = 'running'",
                [(RUN_INTERRUPTED, now, r["run_id"]) for r in rows],
            )
            conn.executemany("UPDATE scout_schedules SET state = 'idle' WHERE scout_id = ? AND state = 'running'",
                             [(r["scout_id"],) for r in rows])
        return [r["run_id"] for r in rows]

    def add_step(self, row: dict) -> None:
        cols = ("run_id", "scout_id", "source", "video_id", "status", "cursor_before", "cursor_after", "requests",
                "new_comments", "late_comments", "message", "at")
        with self._conn() as conn:
            conn.execute(
                f"INSERT INTO scout_schedule_steps ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [row.get(c, "") for c in cols],
            )

    def list_steps(self, run_id: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM scout_schedule_steps WHERE run_id = ? ORDER BY step_id", (run_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def cursor(self, scout_id: str, source: str, video_id: str = "") -> str:
        """生效游标 = 该来源最近一次成功步骤写入的游标。"""

        with self._conn() as conn:
            row = conn.execute(
                "SELECT cursor_after FROM scout_schedule_steps WHERE scout_id = ? AND source = ? AND video_id = ? "
                "AND status = 'ok' ORDER BY step_id DESC LIMIT 1", (scout_id, source, video_id),
            ).fetchone()
        return str(row["cursor_after"]) if row else ""

    def known_videos(self, scout_id: str) -> list[str]:
        """历史上检查过的视频：即使已不在最新搜索结果里也继续检查。"""

        with self._conn() as conn:
            rows = conn.execute(
                "SELECT DISTINCT video_id FROM scout_schedule_steps WHERE scout_id = ? AND source = 'comments' "
                "AND video_id != '' ORDER BY video_id", (scout_id,),
            ).fetchall()
        return [r["video_id"] for r in rows]

    def done_videos(self, scout_id: str) -> list[str]:
        """已有成功步骤的视频（没有评论的视频永远没有游标，不能拿游标当「读过」的依据）。"""

        with self._conn() as conn:
            rows = conn.execute(
                "SELECT DISTINCT video_id FROM scout_schedule_steps WHERE scout_id = ? AND source = 'comments' "
                "AND status = 'ok' AND video_id != ''", (scout_id,),
            ).fetchall()
        return [r["video_id"] for r in rows]

    def get_backlog(self, scout_id: str, video_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM scout_schedule_backlog WHERE scout_id = ? AND video_id = ?", (scout_id, video_id)
            ).fetchone()
        return dict(row) if row else None

    def set_backlog(self, scout_id: str, video_id: str, *, token: str, run_id: str, at: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO scout_schedule_backlog (scout_id, video_id, token, run_id, at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(scout_id, video_id) DO UPDATE SET token = excluded.token, run_id = excluded.run_id, at = excluded.at",
                (scout_id, video_id, token, run_id, at),
            )

    def clear_backlog(self, scout_id: str, video_id: str) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM scout_schedule_backlog WHERE scout_id = ? AND video_id = ?", (scout_id, video_id))

    def known_comments(self, scout_id: str, video_id: str) -> set[str]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT comment_id FROM scout_schedule_seen WHERE scout_id = ? AND video_id = ?", (scout_id, video_id)
            ).fetchall()
        return {r["comment_id"] for r in rows}

    def mark_seen(self, scout_id: str, video_id: str, comment_ids: list[str], at: str) -> None:
        with self._conn() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO scout_schedule_seen (scout_id, video_id, comment_id, at) VALUES (?, ?, ?, ?)",
                [(scout_id, video_id, cid, at) for cid in comment_ids],
            )

    def set_state(self, scout_id: str, *, enabled: int, next_run_at: str, now: str, by: str) -> dict:
        with self._conn() as conn:
            conn.execute(
                "UPDATE scout_schedules SET enabled = ?, next_run_at = ?, updated_at = ?, updated_by = ? "
                "WHERE scout_id = ?", (enabled, next_run_at, now, by, scout_id),
            )
        return self.get(scout_id)


def any_fetch(store, run_id: str, video_id: str) -> bool:
    with store._conn() as conn:
        return conn.execute("SELECT 1 FROM pathb_comment_fetches WHERE run_id = ? AND video_id = ? LIMIT 1",
                            (run_id, video_id)).fetchone() is not None


class ScheduleService:
    def __init__(self, wb, *, comments=None, analysis=None, fetch_fn=None, clock=None, analyzer=None):
        self.wb = wb
        self.store = ScheduleStore(wb.db_path)
        self.owner = uuid.uuid4().hex  # 进程内唯一：用来区分本执行者与其他进程留下的执行中记录
        self.comments = comments
        self.analysis = analysis
        self.fetch_fn = fetch_fn
        self._clock = clock or (lambda: now_iso())
        self._analyzer = analyzer

    def _now(self, now) -> str:
        return now or self._clock()

    def _comment_svc(self):
        if self.comments is None:
            self.comments = comments_mod.PathBCommentService(
                self.wb, key_file=getattr(self.wb, "youtube_api_key_file", None))
        return self.comments

    # ---------------------------------------------------------------- 设置

    def save(self, form: dict, *, by: str, now: str | None = None) -> dict:
        at = self._now(now)
        scout_id = _text(form.get("scout_id"))
        try:
            scout = self.wb.get_scout(scout_id)
        except Exception:
            raise ScheduleError("Scout 不存在") from None
        if (scout.get("status") or "") != "enabled":
            raise ScheduleError("只有启用状态的 Scout 才能设置定时增量")
        operator = _text(form.get("by")) or _text(by)
        if not operator:
            raise ScheduleError("请填写操作人")
        frequency = _text(form.get("frequency")) or FREQ_INTERVAL
        if frequency not in FREQUENCIES:
            raise ScheduleError("频率类型取值无效")
        row = {
            "scout_id": scout_id, "version_id": scout["active_version_id"] or scout["latest_version_id"],
            "enabled": 0, "timezone": _text(form.get("timezone")) or "UTC", "frequency": frequency,
            "interval_minutes": None, "daily_at": "", "budget_requests": 0, "page_size": 100, "next_run_at": "",
            "state": "idle", "updated_at": at, "updated_by": operator,
        }
        _zone(row["timezone"])
        try:
            row["budget_requests"] = int(_text(form.get("budget_requests")) or 20)
            row["page_size"] = int(_text(form.get("page_size")) or 100)
        except ValueError:
            raise ScheduleError("预算与每页条数须为整数") from None
        if not 1 <= row["budget_requests"] <= MAX_BUDGET or not 1 <= row["page_size"] <= 100:
            raise ScheduleError(f"每次执行的评论请求预算须为 1–{MAX_BUDGET}，每页条数须为 1–100")
        if frequency == FREQ_INTERVAL:
            try:
                row["interval_minutes"] = int(_text(form.get("interval_minutes")))
            except ValueError:
                raise ScheduleError("间隔须为整数分钟") from None
            if row["interval_minutes"] < MIN_INTERVAL_MINUTES:
                raise ScheduleError(f"间隔不能小于 {MIN_INTERVAL_MINUTES} 分钟")
        else:
            daily_at = _text(form.get("daily_at"))
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", daily_at):
                raise ScheduleError("每日执行时间须为 HH:MM")
            row["daily_at"] = daily_at
        current = self.store.get(scout_id)
        if current and current["enabled"]:
            row["enabled"] = 1  # 修改设置不改变开关；下次执行按新频率重新计算
        row["next_run_at"] = iso(next_occurrence(row, parse(at)))
        return self.store.save(row)

    def pause(self, scout_id: str, *, by: str, now: str | None = None) -> dict:
        return self._set(scout_id, enabled=0, by=by, now=now)

    def resume(self, scout_id: str, *, by: str, now: str | None = None) -> dict:
        return self._set(scout_id, enabled=1, by=by, now=now)

    def _set(self, scout_id: str, *, enabled: int, by: str, now: str | None) -> dict:
        at = self._now(now)
        schedule = self.store.get(scout_id)
        if schedule is None:
            raise ScheduleError("该 Scout 还没有定时设置")
        nxt = iso(next_occurrence(schedule, parse(at))) if enabled else schedule["next_run_at"]
        return self.store.set_state(scout_id, enabled=enabled, next_run_at=nxt, now=at, by=_text(by))

    # ---------------------------------------------------------------- 执行

    def tick(self, now: str | None = None) -> list[dict]:
        """检查到点计划并执行。返回本次实际执行的运行记录；未到点、暂停中的不会出现在结果里。"""

        at = self._now(now)
        self.store.recover(self.owner, at)
        runs = []
        for schedule in self.store.due(at):
            run = self.store.claim(
                schedule["scout_id"], "sch-" + uuid.uuid4().hex[:12], planned_for=schedule["next_run_at"],
                next_run_at=iso(advance(schedule, parse(schedule["next_run_at"]), parse(at))), now=at, owner=self.owner,
            )
            if run is not None:
                runs.append(self._execute(run, at))
        return runs

    def retry(self, run_id: str, *, by: str = "operator", now: str | None = None) -> dict:
        """手动重试：只重做该次运行里失败、跳过或未执行的步骤，已成功的来源与视频不重做。"""

        at = self._now(now)
        old = self.store.get_run(str(run_id))
        if old is None:
            raise ScheduleError("找不到该次运行")
        if old["status"] == RUN_RUNNING:
            raise ScheduleError("该次运行仍在执行中，不能重试")
        failed = {(s["source"], s["video_id"]) for s in self.store.list_steps(old["run_id"])
                  if s["status"] != STEP_OK}
        planned = self._planned_steps(old["scout_id"], old["version_id"])
        if not any(key in failed for key in planned):
            raise ScheduleError("该次运行没有需要重试的步骤")
        new = self.store.open_run(
            run_id="sch-" + uuid.uuid4().hex[:12], scout_id=old["scout_id"], version_id=old["version_id"],
            trigger_kind="retry", retry_of=old["run_id"], now=at, owner=self.owner,
        )
        return self._execute(new, at, only=failed, by=by)

    def _planned_steps(self, scout_id: str, version_id: str) -> list[tuple[str, str]]:
        steps = [(SOURCE_DISCOVERY, "")]
        for _, video_id in self._videos(scout_id):
            steps.append((SOURCE_COMMENTS, video_id))
        for video_id in self.store.known_videos(scout_id):
            if (SOURCE_COMMENTS, video_id) not in steps:
                steps.append((SOURCE_COMMENTS, video_id))
        return steps

    def _videos(self, scout_id: str) -> list[tuple[str, str]]:
        """最近一次成功的 YouTube 运行里命中的视频（条目键, 视频 ID），去重后保持顺序。"""

        latest_id = next((r["run_id"] for r in self.wb.list_runs(scout_id=scout_id, limit=200)
                          if r.get("connector") == "youtube_public_api" and r.get("status") == "succeeded"), None)
        if not latest_id:
            return []
        seen, out = set(), []
        for item in self.wb.get_run(latest_id).get("items") or []:
            for video in item.get("matched_videos") or []:
                vid = str(video.get("video_id") or "")
                if vid and vid not in seen:
                    seen.add(vid)
                    out.append((item["item_key"], vid))
        return out

    def _execute(self, run: dict, at: str, *, only: set | None = None, by: str = "schedule") -> dict:
        """执行一次运行。先探测；探测成功后才确定要检查的视频：最新命中的 ∪ 历史上检查过的（旧视频不因
        掉出新搜索结果而漏检）。预算用在评论请求上，有积压的和没读过的排前面。"""

        scout_id = run["scout_id"]
        summary: dict = {"steps": [], "note": ""}
        requests, statuses = 0, []

        def finish(status: str, note: str = "") -> dict:
            summary["note"] = note
            return self.store.finish_run(run["run_id"], status=status, requests=requests, summary=summary, now=at)

        try:
            schedule = self.store.get(scout_id)
            if schedule is None or not schedule["enabled"]:
                return finish(RUN_PAUSED, "计划已暂停：未发起任何请求")
            if getattr(self.wb, "replay_only", False):
                return finish(RUN_BLOCKED, "回放模式不执行定时增量：未发起任何请求")
            scout = self.wb.get_scout(scout_id)
            active = scout.get("active_version_id") or scout.get("latest_version_id")
            if active != schedule["version_id"]:
                return finish(RUN_BLOCKED, f"Scout 的配置版本已变为 {active}，与计划绑定的 {schedule['version_id']} 不同："
                                           "未执行，请重新保存定时设置")
            queue: list[tuple[str, str]] = []
            if only is None or ("discovery", "") in only:
                queue.append((SOURCE_DISCOVERY, ""))
            elif not self._successful_run_ids(scout_id):
                queue.append((SOURCE_DISCOVERY, ""))  # 中断的运行没有留下成功运行：评论无从取源，先补做探测（不记步骤）
            if only is not None:  # 只重试评论步骤时不必重做探测
                queue += [(SOURCE_COMMENTS, v) for v in {vid for _, vid in self._videos(scout_id)}
                          | set(self.store.known_videos(scout_id)) if (SOURCE_COMMENTS, v) in only]
            discovery_run, stop_reason, used, index = "", "", 0, 0
            unrecorded: set[int] = set()  # 补做的探测只计请求数，不记步骤
            while index < len(queue):
                source, video_id = queue[index]
                step_no = index
                index += 1
                if not self.store.get(scout_id)["enabled"]:
                    stop_reason = "计划已暂停，余下步骤未执行"
                # 评论预算按整次运行共享：每个视频只能用「预算 − 已发出」的余额，失败步骤已发出的页同样占用
                remaining = int(schedule["budget_requests"]) - used
                if source == SOURCE_COMMENTS and remaining <= 0:
                    stop_reason = stop_reason or f"本次评论请求预算 {schedule['budget_requests']} 次已用完，余下步骤未执行"
                if stop_reason:
                    self._step(run, source, video_id, STEP_SKIPPED, at=at, message=stop_reason)
                    statuses.append(STEP_SKIPPED)
                    continue
                result = None
                prerequisite = source == SOURCE_DISCOVERY and only is not None and (SOURCE_DISCOVERY, "") not in only
                try:
                    if source == SOURCE_DISCOVERY:
                        result = self._discovery(run, schedule, at)
                        discovery_run = result.pop("run_id")
                        videos = self._videos(scout_id)
                        latest = {vid for _, vid in videos}
                        videos += [("", vid) for vid in self.store.known_videos(scout_id) if vid not in latest]
                        for _, vid in sorted(videos, key=lambda kv: self._priority(scout_id, kv[1])):
                            if (SOURCE_COMMENTS, vid) not in queue and (only is None or (SOURCE_COMMENTS, vid) in only):
                                queue.append((SOURCE_COMMENTS, vid))
                        summary["planned"] = [list(k) for k in queue]
                        if prerequisite:
                            unrecorded.add(step_no)
                            requests += int(result.get("requests") or 0)  # 只计数，不算重试的步骤
                            continue
                    else:
                        result = self._comments(run, schedule, video_id, at, discovery_run, budget=remaining)
                except Exception as exc:  # noqa: BLE001 - 单步失败不拖垮整次运行，留下原因
                    kind = getattr(exc, "kind", "") or type(exc).__name__
                    # 请求数按该步实际发出的计（探测被授权阻断时为 0），拿不到实测值才按 1 记
                    sent = getattr(exc, "sent", None)
                    result = {"status": STEP_FAILED, "requests": 1 if sent is None else sent,
                              "message": f"{kind}: {exc}"[:400]}
                    if sent is None and (isinstance(exc, wb_mod.WorkbenchError) or getattr(self.wb, "replay_only", False)):
                        result["requests"] = 0
                    if kind in STOP_KINDS:
                        stop_reason = f"{comments_mod.STATUS_LABELS.get(kind, kind)}，余下步骤未执行"
                    if source == SOURCE_COMMENTS:
                        if kind in ("unauthorized", "expired", "replay_blocked", "invalid_params", "not_found"):
                            result["requests"] = 0  # 在校验上下文时被拒：尚未发出请求
                        self.store.clear_backlog(scout_id, video_id)  # 续页令牌可能已失效：下次从首页重读
                requests += int(result.get("requests") or 0)
                used += int(result.get("requests") or 0) if source == SOURCE_COMMENTS else 0
                statuses.append(result["status"])
                self._step(run, source, video_id, result["status"], at=at, cursor_before=result.get("cursor_before", ""),
                           cursor_after=result.get("cursor_after", ""), requests=result.get("requests", 0),
                           new=result.get("new", 0), late=result.get("late", 0), message=result.get("message", ""))
            summary["steps"] = [f"{s}:{v or '-'}" for i, (s, v) in enumerate(queue) if i not in unrecorded]
        except Exception as exc:  # noqa: BLE001 - 处理中断：落盘状态后原样抛出
            finish(RUN_INTERRUPTED, f"处理中断：{type(exc).__name__}: {exc}"[:300])
            raise
        if statuses and all(s == STEP_OK for s in statuses):
            return finish(RUN_SUCCEEDED)
        if STEP_OK in statuses or STEP_PENDING in statuses:
            return finish(RUN_PARTIAL, summary["note"])
        return finish(RUN_FAILED if any(s == STEP_FAILED for s in statuses) else RUN_PAUSED, summary["note"])

    def _successful_run_ids(self, scout_id: str) -> list[str]:
        return [r["run_id"] for r in self.wb.list_runs(scout_id=scout_id, limit=200)
                if r.get("connector") == "youtube_public_api" and r.get("status") == "succeeded"]

    def _priority(self, scout_id: str, video_id: str) -> tuple[int, str]:
        if self.store.get_backlog(scout_id, video_id):
            return 0, video_id  # 有积压：先把没读完的读完
        return (2 if video_id in self.store.done_videos(scout_id) else 1), video_id

    def _step(self, run, source, video_id, status, *, at: str, cursor_before="", cursor_after="", requests=0,
              new=0, late=0, message=""):
        # 游标只随成功步骤写入：未完成、失败、跳过都不推进
        self.store.add_step({
            "run_id": run["run_id"], "scout_id": run["scout_id"], "source": source, "video_id": video_id,
            "status": status, "cursor_before": cursor_before, "cursor_after": cursor_after if status == STEP_OK else "",
            "requests": requests, "new_comments": new, "late_comments": late, "message": message, "at": at,
        })

    def _discovery(self, run: dict, schedule: dict, at: str) -> dict:
        """走既有运行入口：授权、限流与回放都由它把关。定时发现以 `yt-requery` 强制重新查询，
        不复用缓存期内的旧快照——否则两次到点之间新发布的视频要等旧快照到期才看得到。"""

        before = self._source_requests()
        wb_run = self.wb.start_run(
            run["scout_id"], version_id=schedule["version_id"], trigger_kind="scheduled", sync=True,
            input_override="yt-requery", fetch_fn=self.fetch_fn, now_dt=parse(at),
        )
        if wb_run.get("status") != "succeeded":
            auth = wb_run.get("auth_check") or {}
            error = RuntimeError(f"探测运行 {wb_run.get('run_id')} 状态 {wb_run.get('status')}：{wb_run.get('error_message')}")
            error.kind = auth.get("status") or "" if wb_run.get("status") == "blocked" else ""
            error.sent = self._source_requests() - before
            raise error
        # 探测游标：本次成功运行的时刻
        return {"status": STEP_OK, "requests": self._source_requests() - before, "run_id": wb_run["run_id"],
                "cursor_before": self.store.cursor(run["scout_id"], SOURCE_DISCOVERY), "cursor_after": at,
                "message": f"运行 {wb_run['run_id']}"}

    def _locate(self, scout_id: str, video_id: str) -> tuple[str, str]:
        """按视频找来源运行与条目键：优先沿用最近一次已读过该视频的成功运行（评论缓存与候选以（运行, 视频）为键）。"""

        run_ids = [r["run_id"] for r in self.wb.list_runs(scout_id=scout_id, limit=200)
                   if r.get("connector") == "youtube_public_api" and r.get("status") == "succeeded"]
        for read_before in (True, False):
            for run_id in run_ids:
                for item in self.wb.get_run(run_id).get("items") or []:
                    if any(v.get("video_id") == video_id for v in item.get("matched_videos") or []):
                        if not read_before or any_fetch(self._comment_svc().store, run_id, video_id):
                            return run_id, item["item_key"]
        return "", ""

    def _source_requests(self) -> int:
        with self.store._conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM source_requests").fetchone()[0]

    def _comments(self, run: dict, schedule: dict, video_id: str, at: str, discovery_run: str, *, budget: int) -> dict:
        """增量读一个视频的评论。接口按时间倒序返回，一页里全是没见过的（积压超过一页）就按续页令牌
        往后翻，直到某页出现已见过的评论、翻到末尾或用完留给本视频的余额；没读到就记「未完成」并保存续页令牌，
        下次从这里继续，游标不推进。停在首个已见过的评论意味着：排在其后的迟到评论要到下次才可能读到。"""

        scout_id = run["scout_id"]
        source_run, item_key = self._locate(scout_id, video_id)
        if not source_run or not item_key:
            return {"status": STEP_SKIPPED, "requests": 0, "message": "视频不在任何成功的运行中，无法读取"}
        svc = self._comment_svc()
        try:
            # 授权、快照期限与回放在这里校验：不通过就抛出，尚未发出任何请求
            ctx = svc.resolve_context(source_run, item_key, video_id, require_auth=True, allow_replay=False,
                                      allow_expired=False, now=at)
        except comments_mod.CommentExpiredError:
            return {"status": STEP_SKIPPED, "requests": 0, "message": "来源快照已到期，旧视频不再增量读取"}
        store = svc.store
        # 评论请求与探测共用来源的每小时计数：每次实际请求前原子扣减同一个额度，被限流时不发请求
        source = self.wb.get_source(self.wb.get_run(source_run).get("source_id") or "")

        def before_request(_endpoint: str, _url: str) -> None:
            rate = self.wb.acquire_rate_limit(source["source_id"], source["rate_limit_per_hour"], "scheduled")
            if not rate["allowed"]:
                raise comments_mod.CommentError(rate["reason"], kind="rate_limited")

        cursor = self.store.cursor(scout_id, SOURCE_COMMENTS, video_id)
        backlog = self.store.get_backlog(scout_id, video_id)
        token = backlog["token"] if backlog and cursor else ""
        known = self.store.known_comments(scout_id, video_id)
        requests, complete, oldest = 0, False, ""
        while requests < budget:  # budget 是整次运行共享额度里留给本视频的余额
            try:
                res = svc.fetch_top_level_page(source_run, item_key, video_id, order="time",
                                               max_results=int(schedule["page_size"]), now=at,
                                               resume_token=token or None, keep_paging=True, before_request=before_request)
            except Exception as exc:  # noqa: BLE001 - 原样抛出，只补记本步已发出的页数
                blocked = getattr(exc, "kind", "") == "rate_limited"  # 被限流：本次请求没有发出
                exc.sent = requests if blocked else requests + 1
                raise
            requests += 1
            tops = {t["comment_id"]: str(t.get("published_at") or "") for t in store.list_threads(source_run, video_id)
                    if t["comment_id"] in set(res["page_comment_ids"])}
            times = sorted(t for t in tops.values() if t)
            oldest = times[0] if times else oldest
            reached_known = any(cid in known for cid in res["page_comment_ids"])
            if not cursor or not res["page_next_token"] or reached_known or (times and oldest <= cursor):
                complete = True  # 首次读取只建立基线；否则读到了已见过的评论、已见过的时间或末尾
                break
            token = res["page_next_token"]
        present = {c["comment_id"]: str(c.get("published_at") or "") for t in store.list_threads(source_run, video_id)
                   for c in (t, *(t.get("replies") or []))}
        appeared = set(present) - known
        new = sum(1 for c in appeared if cursor and present[c] > cursor)
        late = sum(1 for c in appeared if cursor and present[c] and present[c] <= cursor)
        try:
            analyzed = (self._analyzer or self._default_analyzer())(ctx, source_run, item_key, video_id, run["run_id"], at) \
                if appeared else {}
        except Exception as exc:  # noqa: BLE001
            exc.sent = requests
            raise
        self.store.mark_seen(scout_id, video_id, sorted(present), at)
        if not complete:
            self.store.set_backlog(scout_id, video_id, token=token, run_id=run["run_id"], at=at)
            return {"status": STEP_PENDING, "requests": requests, "cursor_before": cursor, "new": new, "late": late,
                    "message": f"积压超过本次预算：已读 {requests} 页仍未读到已见过的评论，续页令牌已保存，下次从这里继续"}
        self.store.clear_backlog(scout_id, video_id)
        after = oldest if oldest and (oldest > cursor or not cursor) else cursor
        return {"status": STEP_OK, "requests": requests, "cursor_before": cursor, "cursor_after": after,
                "new": new if cursor else 0, "late": late if cursor else 0,
                "message": ("首次读取，建立基线" if not cursor else "已读到游标处") + f"；识别 {analyzed.get('analyzed', 0)} 条，"
                           + f"候选 {analyzed.get('hits', 0)} 条"}

    def _default_analyzer(self):
        if self.analysis is None:
            self.analysis = analysis_mod.PathBAnalysisService(self.wb, comment_svc=self._comment_svc())

        def analyze(ctx, run_id, item_key, video_id, batch_hint, at):
            return self.analysis.analyze_cached(ctx, run_id, item_key, video_id, batch_id=batch_hint, now_iso=at)

        return analyze


_sleep = time.sleep  # 模块级可替换：隔离测试不真等


def main(argv: list[str] | None = None) -> int:
    """默认一次性检查：`python3 -m pigsy_scout.scout_schedule --db <工作台库> --project <项目目录>`。

    必须显式给出库路径。加 `--loop <秒>` 才在进程内按该间隔反复检查，直到 Ctrl-C；配 `--max-rounds N`
    在 N 轮后退出（隔离验证用）。两种方式都不注册系统定时器，进程退出即停止调度，执行中的运行由
    下一个调用者标为中断。每轮打印一行本次执行的运行。
    """

    import argparse

    parser = argparse.ArgumentParser(description="Pigsy Scout 定时增量：检查到点计划并执行")
    parser.add_argument("--db", required=True, help="工作台 SQLite 路径（必须显式指定）")
    parser.add_argument("--project", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--youtube-api-key-file", default=None)
    parser.add_argument("--loop", type=int, default=0, metavar="秒", help="按此间隔反复检查（默认只检查一次）")
    parser.add_argument("--max-rounds", type=int, default=0, metavar="N", help="--loop 最多执行的轮数，0 表示不限")
    args = parser.parse_args(argv)
    if args.loop < 0 or args.max_rounds < 0 or (args.max_rounds and not args.loop):
        parser.error("--loop 与 --max-rounds 须为非负整数，--max-rounds 只与 --loop 搭配")
    wb = wb_mod.WorkbenchStore(Path(args.db), Path(args.project), youtube_api_key_file=args.youtube_api_key_file)
    svc = ScheduleService(wb)
    rounds = 0
    while True:
        runs = svc.tick()
        print(json.dumps([{k: r[k] for k in ("run_id", "scout_id", "status", "requests")} for r in runs], ensure_ascii=False))
        rounds += 1
        if not args.loop or (args.max_rounds and rounds >= args.max_rounds):
            return 0
        _sleep(args.loop)


if __name__ == "__main__":
    raise SystemExit(main())
