"""UI 2.0 管理与调度 API（M4-A）。

显式本机管理配置（--admin-config）指定一个独立可写工作台；未配置时所有管理端点只报能力
（write_enabled=false），绝不写任何库。管理配置是叠加状态：demo / real 的 M3 只读行为不变。

安全边界（写入请求一律校验）：
- 只监听回环（入口在 __main__）；Host 头必须是本机回环字面量；
- Origin / Referer 存在时必须与服务同源；写入须带能力端点发放的 X-CSRF-Token；
- 请求体必须是 application/json 对象；不接受请求指定文件路径、命令或凭据：
  配置里的文件字段沿用 _validate_scout_config 解析并回写为来源登记值，YouTube 凭据键被剥离，
  管理端点不开放 source 管理与 input_override。

启动前检查：管理工作台不得是模拟需求库（核心 demand_pilot 的类别标记），类别标记表异常或读不出来时
同样拒绝启动。取写锁与任何可写初始化之前先只读检查现有库，拿到写锁后再复核一次，拒绝时不留写锁、
不起调度；没有类别表的库（含旧库）、空库与普通回放库照常启动。

执行复用：WorkbenchStore 的 flock 单写锁（第二个实例拿不到锁则拒绝启动）、
create_scout / save_scout_version / set_scout_status / start_run / retry_run、
ScheduleService 的 tick / claim / recover（重复到点只跑一次，中断恢复不重复采集）。

错误脱敏：响应与错误文案不输出本机绝对路径（含临时目录），只保留原因与仓库相对引用。
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
import sqlite3
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from pigsy_scout import demand_pilot
from pigsy_scout import pathb_comments as comments_mod
from pigsy_scout import scout_schedule as schedule_mod
from pigsy_scout.workbench import WorkbenchStore, WorkbenchError

ADMIN_PREFIX = "/api/v1/admin"
DEFAULT_TICK_SECONDS = 30
MAX_PAGE = 100
RUNS_PAGE_DEFAULT = 20
SCHEDULE_RUNS_LIMIT = schedule_mod.MAX_RUNS_LISTED
REPO_ROOT = Path(__file__).resolve().parent.parent

REASONS = {
    "admin_not_configured": "未提供管理配置：本服务只读，写入端点已禁用。启动时用 --admin-config 指定本机配置文件后才能写入",
    "admin_config_unreadable": "管理配置无法读取或格式不正确",
    "admin_db_conflict": "管理工作台与只读数据源指向同一文件：管理配置必须指定独立的可写工作台",
    "admin_db_not_operational": "管理工作台是模拟需求库，或库的类别标记异常、无法确认：管理配置必须指向独立的运营工作台",
    "admin_write_lock_busy": "管理工作台已被另一个进程持有写锁：同一工作台同时只允许一个可写实例",
}

ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1"}
DEFAULT_PORTS = {"http": 80, "https": 443}

# 请求 config 的黑名单字段（任意层级、大小写不敏感）：凭据与秘密永不入库、永不回显
CREDENTIAL_KEYS = frozenset({
    "api_key", "api_key_file", "credential_file", "secret", "secret_file", "token", "access_token",
    "refresh_token", "password", "passwd", "private_key", "authorization", "cookie",
})
# 路径类字段：请求不得指定绝对路径、相对跳跃或任何 URL（来源文件一律以数据源登记为准）
PATH_KEY_RE = re.compile(r"(^|_)(file|path)$", re.IGNORECASE)
URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*://")

# 绝对路径脱敏：macOS / Linux 常见前缀；配置内的具体根路径先行整词替换
# 停在空白或中英文标点处：路径后的说明文字保留
_GENERIC_PATH = re.compile(r"(?:/private)?/(?:Users|Volumes|tmp|var|home|TemporaryItems)/[^\s，。；：、！？（）」』》】]*")


class AdminError(Exception):
    """管理 API 的契约错误；message 已脱敏，可直接进响应。"""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def not_configured() -> AdminError:
    return AdminError(503, "admin_not_configured", REASONS["admin_not_configured"])


@dataclass(frozen=True)
class AdminConfig:
    workbench_db: Path
    project_dir: Path
    replay_only: bool
    tick_interval_seconds: int


def load_admin_config(path: Path) -> AdminConfig:
    """读取显式管理配置；相对路径按配置文件所在目录解析。请求不能指定任何路径。"""

    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        base = Path(path).resolve().parent
        workbench = base / str(raw["workbench_db"])
        project = raw.get("project_dir")
        interval = int(raw.get("tick_interval_seconds", DEFAULT_TICK_SECONDS))
        replay_only = raw.get("replay_only", True)
        if not isinstance(replay_only, bool) or interval < 0 or interval > 24 * 3600:
            raise ValueError("replay_only / tick_interval_seconds")
        return AdminConfig(workbench_db=workbench.resolve(),
                           project_dir=(base / str(project)).resolve() if project else REPO_ROOT,
                           replay_only=replay_only, tick_interval_seconds=interval)
    except (OSError, ValueError, KeyError, TypeError):
        raise AdminError(500, "admin_config_unreadable", REASONS["admin_config_unreadable"]) from None


def check_no_overlap(config: AdminConfig, frozen: list[Path]) -> None:
    """管理工作台不得指向只读数据源（冻结快照、批次库、运营库）使用的同一文件；冲突则拒绝启动。"""

    mine = {config.workbench_db}
    for other in frozen:
        if other in mine:
            raise AdminError(500, "admin_db_conflict", REASONS["admin_db_conflict"])


def check_operational_store(db_path) -> None:
    """管理工作台不得是模拟需求库；类别标记表异常或读不出来时同样拒绝启动，不默认放行。

    只读：只发 SELECT，不建表、不写库、不建锁文件（读 WAL 库时 SQLite 会留下 -wal / -shm 副文件，库内容
    不变）。库还不存在、是空文件，或没有类别表的库（含全部旧库）照常。判定用核心的 demand_pilot.store_class：
    有类别表且恰好一行 simulated 是模拟库，表在但不是这个模样算标记异常。含旧版错标样例的库不在这里拦，
    由需求中心与工作概览读取时各自拒绝。核心的异常原文可能带本机路径，一律换成固定文案。
    """

    path = Path(db_path).resolve()
    try:
        if not path.is_file():
            return
        with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=30.0)) as conn:
            refused = demand_pilot.store_class(conn) is not None
    except (OSError, sqlite3.Error, demand_pilot.DemandPilotError):
        refused = True
    if refused:
        raise AdminError(500, "admin_db_not_operational", REASONS["admin_db_not_operational"])


def frozen_paths(sources) -> list[Path]:
    """real 配置里的全部数据库与快照文件；sources 为 None 时为空。"""

    if sources is None:
        return []
    paths = [batch.snapshot for batch in sources.batches] + [batch.db for batch in sources.batches]
    if sources.workbench_db is not None:
        paths.append(sources.workbench_db)
    return paths


def sanitize(text) -> str:
    """错误与描述脱敏：具体根路径整词替换后，再兜底替换常见绝对路径。"""

    out = str(text or "")
    for root in (tempfile.gettempdir(), "/private" + tempfile.gettempdir()):
        if root and root != "/":
            out = out.replace(root, "[路径]")
    return _GENERIC_PATH.sub("[路径]", out)


def sanitize_config_output(config):
    """返回给前端的配置逐字段脱敏：任何层级的字符串里出现绝对路径都替换为 [路径]。"""

    if isinstance(config, dict):
        return {key: sanitize_config_output(value) for key, value in config.items()}
    if isinstance(config, list):
        return [sanitize_config_output(value) for value in config]
    if isinstance(config, str):
        return sanitize(config)
    return config


def host_error(host: str) -> str | None:
    """管理接口（读写都查）的 Host 校验；返回错误码，None 表示通过。畸形值一律拒绝。"""

    if not host:
        return "host_not_allowed"
    try:
        parts = urlsplit(f"//{host}")
        hostname = parts.hostname or ""
        parts.port  # 畸形端口（非数字、越界）在此抛 ValueError
    except ValueError:
        return "host_not_allowed"
    if hostname not in ALLOWED_HOSTS:
        return "host_not_allowed"
    return None


def origin_error(origin: str, host: str, *, request_scheme: str = "http",
                 required: bool = False) -> str | None:
    """写入请求的严格同源：必须携带有效 Origin（或由 Referer 归一而来），scheme 与实际请求一致，
    主机与端口与 Host 头完全一致；畸形值、缺省、scheme 不符（如对 http 服务给 https Origin）一律拒绝。"""

    if not origin:
        return "origin_required" if required else None
    try:
        parts = urlsplit(origin)
        scheme = parts.scheme.lower()
        origin_port = parts.port  # 畸形端口抛 ValueError
        origin_host = parts.hostname or ""
        host_parts = urlsplit(f"//{host}")
        host_port = host_parts.port
        host_name = host_parts.hostname or ""
    except ValueError:
        return "origin_not_allowed"
    if scheme != request_scheme.lower():  # scheme 必须对应实际请求：http 服务只认 http 同源
        return "origin_not_allowed"
    if (scheme, origin_host, origin_port if origin_port is not None else DEFAULT_PORTS[scheme]) != \
            (request_scheme.lower(), host_name, host_port if host_port is not None else DEFAULT_PORTS["http"]):
        return "origin_not_allowed"
    return None


def validate_request_config(config) -> None:
    """请求 config 的白名单式安全检查（任意层级）：凭据类字段、路径类字段的绝对路径/URL 一律 422。

    合法的相对文件引用随后仍由 _validate_scout_config 校验并回写为来源登记值。
    """

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                lowered = str(key).strip().lower()
                if lowered in CREDENTIAL_KEYS:
                    raise AdminError(422, "config_field_not_allowed",
                                     f"配置不允许包含凭据类字段「{key}」：凭据只经数据源登记，不经探测配置")
                if isinstance(value, str) and PATH_KEY_RE.search(lowered):
                    given = value.strip()
                    if given and (given.startswith(("/", "\\")) or given == ".." or given.startswith("../")
                                  or "/../" in given or "\\..\\" in given or URL_SCHEME_RE.match(given)):
                        raise AdminError(422, "config_path_not_allowed",
                                         f"配置不接受请求指定的路径或 URL「{key}」：文件一律以数据源登记为准")
                walk(value)
        elif isinstance(node, (list, tuple)):
            for item in node:
                walk(item)

    walk(config)


class IdempotencyStore:
    """写入幂等键（持久化在管理工作台内），两态模型：占位（pending）→ 绑定（started）。

    - 执行前先原子占位（BEGIN IMMEDIATE 内 INSERT，含请求摘要）：执行与占位之间任何时刻中断，
      重放同一键都能解析出唯一结局，绝不再次启动运行。
    - 摘要绑定：同键不同载荷直接 409（payload_mismatch），占位不可被另一种意图复用。
    - 重启解析（可核对状态）：pending 占位按「占位时刻之后该 Scout 的 manual 运行」自愈——
      恰好一条则绑定返回（崩溃发生在 start_run 之后、绑定之前）；零条则补执行一次（崩溃发生在
      start_run 之前，不存在重复）；多条则 409 ambiguous 并给出占位详情供人工核对。
    """

    COLUMNS = ("scope", "idem_key", "digest", "scout_id", "state", "run_id", "kind", "created_at", "bound_at")
    SCHEMA = ("CREATE TABLE IF NOT EXISTS admin_idempotency ("
              "scope TEXT NOT NULL, idem_key TEXT NOT NULL, digest TEXT NOT NULL DEFAULT '',"
              "scout_id TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'pending',"
              "run_id TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '',"
              "created_at TEXT NOT NULL, bound_at TEXT NOT NULL DEFAULT '',"
              "PRIMARY KEY (scope, idem_key))")

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path).resolve()
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(self.SCHEMA)
            # 旧一列表（只有 run_id/kind）升级：补列后旧行按无摘要处理（重放会 409，要求换键）
            existing = {r[1] for r in conn.execute("PRAGMA table_info(admin_idempotency)").fetchall()}
            for name, default in (("digest", "''"), ("scout_id", "''"), ("state", "'pending'"),
                                  ("bound_at", "''"), ("run_id", "''"), ("kind", "''")):
                if name not in existing:
                    conn.execute(f"ALTER TABLE admin_idempotency ADD COLUMN {name} TEXT NOT NULL DEFAULT {default}")
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    def lookup(self, scope: str, key: str) -> dict | None:
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM admin_idempotency WHERE scope = ? AND idem_key = ?", (scope, key)).fetchone()
        return dict(row) if row else None

    def place(self, scope: str, key: str, digest: str, scout_id: str) -> bool:
        """原子占位；键已存在时返回 False（调用方转重放或 409）。"""

        try:
            with contextlib.closing(self._connect()) as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "INSERT INTO admin_idempotency (scope, idem_key, digest, scout_id, state, created_at) "
                    "VALUES (?, ?, ?, ?, 'pending', ?)", (scope, key, digest, scout_id, read_time()))
                conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def bind(self, scope: str, key: str, run_id: str, kind: str) -> None:
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE admin_idempotency SET state = 'started', run_id = ?, kind = ?, bound_at = ? "
                "WHERE scope = ? AND idem_key = ? AND state = 'pending'",
                (run_id, kind, read_time(), scope, key))
            conn.commit()

    def release(self, scope: str, key: str) -> None:
        """确定性失败（参数校验 422 等）时释放占位：同键可重试，不会留下永远 pending 的死键。"""

        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM admin_idempotency WHERE scope = ? AND idem_key = ? AND state = 'pending'",
                         (scope, key))
            conn.commit()

    def claimed_run(self, run_id: str, *, exclude_scope: str = "", exclude_key: str = "") -> bool:
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT 1 FROM admin_idempotency WHERE run_id = ? AND NOT (scope = ? AND idem_key = ?) LIMIT 1",
                (run_id, exclude_scope, exclude_key)).fetchone()
        return row is not None


def read_time() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _version_view(version: dict) -> dict:
    return {"version_id": version["version_id"], "version_num": version["version_num"],
            "version_tag": version["version_tag"], "change_note": version["change_note"],
            "created_at": version["created_at"], "run_count": version["run_count"],
            "config": sanitize_config_output(version["config"])}


def _schedule_view(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {"scout_id": row["scout_id"], "version_id": row["version_id"], "enabled": bool(row["enabled"]),
            "timezone": row["timezone"], "frequency": row["frequency"],
            "interval_minutes": row["interval_minutes"], "daily_at": row["daily_at"] or None,
            "budget_requests": row["budget_requests"], "page_size": row["page_size"],
            "next_run_at": row["next_run_at"] or None, "state": row["state"],
            "updated_at": row["updated_at"], "updated_by": row["updated_by"]}


def _failure(svc: schedule_mod.ScheduleStore, run_id: str) -> dict:
    failed = [(s["source"], s["status"]) for s in svc.list_steps(run_id) if s["status"] != schedule_mod.STEP_OK]
    return {"failed_steps": len(failed),
            "sources": sorted({name for name, _ in failed if name})}


def _schedule_run_view(svc: schedule_mod.ScheduleStore, run: dict, *, with_steps: bool) -> dict:
    view = {"run_id": run["run_id"], "scout_id": run["scout_id"], "version_id": run["version_id"],
            "kind": "increment", "trigger_kind": run["trigger_kind"], "retry_of": run["retry_of"] or None,
            "planned_for": run["planned_for"], "started_at": run["started_at"],
            "finished_at": run["finished_at"] or None, "status": run["status"], "requests": run["requests"],
            "note": "", "failure": _failure(svc, run["run_id"])}
    try:
        summary = json.loads(run["summary_json"]) if run["summary_json"] else {}
    except ValueError:
        summary = {}
    note = str(summary.get("note") or "")
    view["note"] = sanitize(note)
    if with_steps:
        view["steps"] = [{**{k: s[k] for k in ("step_id", "source", "video_id", "status", "cursor_before",
                                               "cursor_after", "requests", "new_comments", "late_comments", "at")},
                          "message": sanitize(s["message"])}
                         for s in svc.list_steps(run["run_id"])]
    return view


def _collection_run_summary(run: dict) -> dict:
    return {"run_id": run["run_id"], "scout_id": run["scout_id"], "version_id": run["version_id"],
            "version_tag": run["version_tag"], "kind": "collection", "trigger_kind": run["trigger_kind"],
            "origin_trigger": run.get("origin_trigger"), "retry_of_run_id": run.get("retry_of_run_id"),
            "status": run["status"], "created_at": run["created_at"], "started_at": run.get("started_at"),
            "finished_at": run.get("finished_at"), "item_count": len(run.get("items") or []),
            "error": sanitize(run["error_message"]) if run.get("error_message") else None}


def _collection_run_view(run: dict) -> dict:
    summary = _collection_run_summary(run)
    auth = run.get("auth_check") or {}
    summary.update({
        "connector": run["connector"], "data_class": run["data_class"], "window_mode": run["window_mode"],
        "window_from": run.get("window_from") or None, "window_to": run.get("window_to") or None,
        "evaluated_at": run["evaluated_at"], "evaluated_at_mode": run["evaluated_at_mode"],
        "observed_at": run["observed_at"], "input_ref": sanitize(run.get("input_ref") or "") or None,
        "evidence_count": len(run.get("evidence_keys") or []),
        "auth_status": str(auth.get("status") or "") or None,
        "auth_reason": sanitize(auth.get("reason")) if auth.get("reason") else None,
    })
    return summary


def _item_view(item: dict) -> dict:
    return {"item_key": str(item.get("item_key") or ""), "title": sanitize(item.get("title")) or None,
            "status": item.get("status"), "final_outcome": item.get("final_outcome"),
            "profile_only": bool(item.get("profile_only")) if item.get("profile_only") is not None else None,
            "evidence_count": item.get("evidence_count") if isinstance(item.get("evidence_count"), int) else None}


def _biz(exc: Exception) -> AdminError:
    """既有业务校验（WorkbenchError / ScheduleError）：文案面向运营且不含密钥，脱敏路径后按 422 返回。"""

    return AdminError(422, "invalid_parameter", sanitize(exc))


class Admin:
    """一个可写管理工作台的运行态：写锁、调度服务、进程内循环与 CSRF token。"""

    def __init__(self, config: AdminConfig, *, project_dir: Path | None = None, clock=None):
        self.config = config
        self.csrf_token = secrets.token_hex(32)
        # 工作台存储一构造就取写锁并建表：模拟需求库要在那之前拦下，所以先只读检查现有库
        check_operational_store(config.workbench_db)
        self.wb = WorkbenchStore(config.workbench_db, project_dir or config.project_dir,
                                 replay_only=config.replay_only)
        if not self.wb.is_writer_owner:
            self.wb.close()
            raise AdminError(503, "admin_write_lock_busy", REASONS["admin_write_lock_busy"])
        # 锁后复核：预检与拿到写锁之间库可能被别的进程改了。拒绝时先放开写锁再报错，
        # 后面的可写初始化与调度都不发生
        try:
            check_operational_store(config.workbench_db)
        except BaseException:
            self.wb.close()
            raise
        self.idempotency = IdempotencyStore(config.workbench_db)
        # 商机中心与调度共用同一工作台；延迟导入：api.opportunities 依赖本模块的错误类型与常量
        from .opportunities import OpportunityCenter
        from .suppliers import SupplierCenter

        self.opportunities = OpportunityCenter(self.wb)
        # 运营内部核查记录（I4）：商机中心与需求线索共用的最小独立存储；写入不触发任何业务状态变化。
        # 注入商机详情的 notes 视图（同 handover_view 的做法），商机 version 不计入核查记录。
        from .verification_notes import VerificationNotes

        self.verification_notes = VerificationNotes(config.workbench_db)
        self.verification_notes.ensure_schema()
        self.opportunities.notes_view = self.verification_notes.list
        # 需求线索商机行（I4 采购线）：demand_* 表的只读投影 + 内部核查写入，与商机中心同一张表
        from .demand_center import DemandCenter

        self.demand = DemandCenter(config.workbench_db, self.verification_notes)
        if not config.replay_only:
            self.demand.notice_matches = self.opportunities.notice_matches
            self.opportunities.demand_view = self.demand.for_opportunity
        # 可信业务资料（I4 复验）：两条线共用的最小关联存储，由部署方经清单装载；
        # 注入两条线的读模型，缺失时按记录原字段展示，不改变任何业务口径
        from .business_materials import BusinessMaterials

        self.business_materials = BusinessMaterials(config.workbench_db)
        self.demand.materials = self.business_materials
        self.opportunities.materials_view = self.business_materials.get
        # 资源中心（M6）引用商机中心的商机与报价事件，同样只作用于这一张工作台
        self.suppliers = SupplierCenter(self.wb, self.opportunities)
        # 项目管理（M7）复用商机中心的验证任务与估算存储；反向把项目定位块注入商机详情
        from .projects import ProjectCenter

        self.projects = ProjectCenter(self.wb, self.opportunities)
        self.opportunities.handover_view = self.projects.opportunity_handover
        # 组合根显式注入：定时增量的评论读取与探测共用 wb.youtube_opener 这一个注入点（离线隔离时
        # 只需构造 WorkbenchStore(youtube_opener=…)）。评论服务本身保持「无注入即真实打开器」的
        # 既有契约——网页入口自建评论服务不得继承工作台打开器（2026-12-07 误发路径的钉住用例
        # tests/test_youtube_shared_rate_limit.py 守护此行为）。
        comment_svc = comments_mod.PathBCommentService(
            self.wb, key_file=getattr(self.wb, "youtube_api_key_file", None),
            opener=getattr(self.wb, "youtube_opener", None))
        self.schedule = schedule_mod.ScheduleService(self.wb, comments=comment_svc, clock=clock)
        # 数据分析（M8）：只读视图，复用同一工作台下的商机、项目与调度记录，绝不写库、绝不触发探测
        from .analytics import AnalyticsCenter

        self.analytics = AnalyticsCenter(self.wb, self.opportunities, self.projects, self.schedule.store)
        # 系统设置与数据源管理（M9）：读操作经 ?mode=ro 零写入，写操作沿用管理保护、幂等与 409 版本冲突
        from .settings import SettingsCenter

        self.settings = SettingsCenter(self)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_tick_at: str | None = None
        self.last_tick_error: str | None = None
        if config.tick_interval_seconds > 0:
            self._thread = threading.Thread(target=self._loop, name="pigsy-ui2-admin-tick", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        interval = float(self.config.tick_interval_seconds)
        while not self._stop.wait(interval):
            try:
                self.tick_now()
            except Exception as exc:  # noqa: BLE001 - 调度循环失败不能拖垮服务；原因留内存供能力端点上报
                self.last_tick_error = sanitize(f"{type(exc).__name__}: {exc}")[:200]

    def shutdown(self) -> None:
        """停止进程内调度循环并释放写锁（服务关闭时调用；进程退出即停止调度）。"""

        self._stop.set()
        if self._thread is not None and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=5.0)
        self._thread = None
        self.wb.close()

    # ------------------------------------------------------------ 能力与读取

    def capability(self) -> dict:
        return {"write_enabled": True, "reason_code": None, "reason": None, "csrf_token": self.csrf_token,
                "replay_only": self.wb.replay_only,
                "scheduler": {"automatic": self.config.tick_interval_seconds > 0,
                              "interval_seconds": self.config.tick_interval_seconds or None,
                              "state": "running" if self._thread is not None else "disabled",
                              "last_tick_at": self.last_tick_at,
                              "last_error": self.last_tick_error},
                "scouts": len(self.wb.list_scouts())}

    def _scout(self, scout_id: str) -> dict:
        try:
            return self.wb.get_scout(scout_id)
        except WorkbenchError:
            raise AdminError(404, "not_found", "Scout 不存在") from None

    def _last_increment(self, scout_id: str) -> dict | None:
        runs = self.schedule.store.list_runs(scout_id, limit=1)
        return runs[0] if runs else None

    def scouts(self) -> dict:
        items = []
        for sc in self.wb.list_scouts():
            schedule = self.schedule.store.get(sc["scout_id"])
            runs = sc.get("runs") or []
            last = runs[0] if runs else None
            items.append({
                "scout_id": sc["scout_id"], "name": sc["name"], "path_type": sc["path_type"],
                "scout_status": sc["status"],
                "version": None if sc.get("latest_version") is None else {
                    "version_id": sc["latest_version"]["version_id"], "version_num": sc["latest_version"]["version_num"],
                    "version_tag": sc["latest_version"]["version_tag"]},
                "config_enabled": None if schedule is None else bool(schedule["enabled"]),
                "schedule_enabled": None if schedule is None else bool(schedule["enabled"]),
                "schedule_state": schedule["state"] if schedule is not None else None,
                "running": schedule["state"] == "running" if schedule is not None else False,
                "next_run_at": schedule["next_run_at"] or None if schedule is not None else None,
                "last_run": None if last is None else _collection_run_summary(last),
                "last_run_status": "unknown" if last is None else last["status"],
                "discovered_count": sc.get("discovered_count"),
            })
        items.sort(key=lambda row: (row["scout_id"]))
        return {"total": len(items), "enabled": sum(1 for i in items if i["scout_status"] == "enabled"),
                "schedule_enabled": sum(1 for i in items if i["schedule_enabled"] is True), "items": items}

    def scout_detail(self, scout_id: str) -> dict:
        sc = self._scout(scout_id)
        schedule = self.schedule.store.get(scout_id)
        summary = next(item for item in self.scouts()["items"] if item["scout_id"] == scout_id)
        return {**summary, "versions": [_version_view(v) for v in sc["versions"]],
                "active_version_id": sc.get("active_version_id"),
                "schedule": _schedule_view(schedule)}

    def versions(self, scout_id: str) -> dict:
        sc = self._scout(scout_id)
        return {"items": [_version_view(v) for v in sc["versions"]]}

    def runs(self, scout_id: str, *, limit: int = RUNS_PAGE_DEFAULT) -> dict:
        self._scout(scout_id)
        limit = max(1, min(int(limit), MAX_PAGE))
        rows = self.wb.list_runs(scout_id=scout_id, limit=limit)
        return {"total_recent": len(rows), "items": [_collection_run_summary(r) for r in rows]}

    def run_detail(self, run_id: str) -> dict:
        if run_id.startswith("sch-"):
            run = self.schedule.store.get_run(run_id)
            if run is None:
                raise AdminError(404, "not_found", "运行记录不存在")
            return _schedule_run_view(self.schedule.store, run, with_steps=True)
        try:
            return _collection_run_view(self.wb.get_run(run_id))
        except WorkbenchError:
            raise AdminError(404, "not_found", "运行记录不存在") from None

    def run_items(self, run_id: str) -> dict:
        try:
            run = self.wb.get_run(run_id)
        except WorkbenchError:
            raise AdminError(404, "not_found", "运行记录不存在") from None
        return {"run_id": run_id, "total": len(run.get("items") or []),
                "items": [_item_view(item) for item in (run.get("items") or [])]}

    def schedule_view(self, scout_id: str) -> dict:
        self._scout(scout_id)
        return {"schedule": _schedule_view(self.schedule.store.get(scout_id))}

    def schedule_runs(self, scout_id: str) -> dict:
        self._scout(scout_id)
        svc = self.schedule.store
        rows = svc.list_runs(scout_id, limit=SCHEDULE_RUNS_LIMIT)
        return {"items": [_schedule_run_view(svc, r, with_steps=False) for r in rows]}

    # ------------------------------------------------------------ 写入

    @staticmethod
    def _config_of(body: dict, *, include_source: bool = True) -> dict:
        """顶层 source_id 归一到 config.source.source_id；其余配置保持调用方给的形状。

        编辑（include_source=False）时未给 source_id 就不注入空值：source_id 由合并底稿（最新版本
        原文）提供，避免空串覆盖导致「必须选择一个数据源」。
        """

        config = json.loads(json.dumps(body.get("config") or {}))
        source_id = str(body.get("source_id") or "")
        if include_source or source_id:
            source = dict(config.get("source") or {})
            source["source_id"] = source_id or str(source.get("source_id") or "")
            config["source"] = source
        return config

    def create_scout(self, body: dict) -> dict:
        validate_request_config(body.get("config") or {})
        try:
            sc = self.wb.create_scout(name=str(body["name"]), path_type=str(body["path_type"]),
                                      config=self._config_of(body),
                                      change_note=str(body.get("change_note") or "初始草稿"))
        except WorkbenchError as exc:
            raise _biz(exc) from None
        return self.scout_detail(sc["scout_id"])

    def edit_scout(self, scout_id: str, body: dict) -> dict:
        """编辑 = 库内最新版本原文 + 已校验的请求字段（段内按键级覆盖）。

        - 以最新版本的未脱敏原文为底：只改一段（如 screening）时，其余段的自定义配置原样保留
          （save_scout_version 自己只会按默认值规范化，不会保留旧版自定义项）。
        - 切换来源时不沿用旧来源的文件字段：operator_file / replay_file / fine.inputs_file 从底稿剔除，
          由既有校验器按新来源的登记值回写。
        - base_version_id 必填且必须等于当前最新版本：缺省拒绝（不静默覆盖），过期 409。
        """

        sc = self._scout(scout_id)
        validate_request_config(body.get("config") or {})
        base = str(body.get("base_version_id") or "").strip()
        if not base:
            raise AdminError(422, "invalid_parameter",
                             "编辑必须携带 base_version_id（基于哪个版本修改）：拒绝静默覆盖最新版本")
        latest = sc.get("latest_version_id")
        if base != latest:
            raise AdminError(409, "version_conflict",
                             f"配置基于旧版本 {base} 保存：当前最新版本是 {latest}，请刷新后重试")
        latest_version = sc.get("latest_version") or {}
        merged = json.loads(json.dumps(latest_version.get("config") or {}))
        old_source_id = (merged.get("source") or {}).get("source_id")
        new_source_id = str(body.get("source_id") or old_source_id or "")
        if old_source_id and new_source_id != old_source_id:
            source_cfg = dict(merged.get("source") or {})
            for key in ("operator_file", "replay_file"):
                source_cfg.pop(key, None)
            merged["source"] = source_cfg
            fine_cfg = dict(merged.get("fine") or {})
            fine_cfg.pop("inputs_file", None)  # 只丢文件引用，保留 fine 其它自定义字段
            merged["fine"] = fine_cfg
        for section_key, section in self._config_of(body, include_source=False).items():
            if isinstance(section, dict):
                merged.setdefault(section_key, {}).update(section)
            else:
                merged[section_key] = section
        try:
            sc, _version = self.wb.save_scout_version(
                scout_id, name=str(body["name"]), config=merged,
                base_version_id=base, change_note=str(body.get("change_note") or ""),
                create_new_version=True)
        except WorkbenchError as exc:
            raise _biz(exc) from None
        return self.scout_detail(sc["scout_id"])

    def set_status(self, scout_id: str, status: str) -> dict:
        self._scout(scout_id)
        try:
            self.wb.set_scout_status(scout_id, status)
        except WorkbenchError as exc:
            raise _biz(exc) from None
        return self.scout_detail(scout_id)

    def _manual_run_in_progress(self, scout_id: str) -> dict | None:
        """全量扫描在途运行（不看最近 N 条）：任何 queued / running 的采集运行都阻止新提交。"""

        with self.wb._conn() as conn:
            row = conn.execute(
                "SELECT run_id FROM runs WHERE scout_id = ? AND status IN ('queued', 'running') "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1", (scout_id,)).fetchone()
        if row is None:
            return None
        return _collection_run_summary(self.wb.get_run(row["run_id"]))

    def _manual_runs_in_window(self, scout_id: str, since: str, *, exclude_claimed: bool = True,
                               exclude_scope: str = "", exclude_key: str = "") -> list[str]:
        """占位时刻之后该 Scout 的 manual 运行；已绑定到其他幂等键的运行排除在外。"""

        with self.wb._conn() as conn:
            rows = conn.execute(
                "SELECT run_id FROM runs WHERE scout_id = ? AND trigger_kind = 'manual' AND created_at >= ? "
                "ORDER BY created_at ASC, rowid ASC", (scout_id, since)).fetchall()
        found = []
        for row in rows:
            if exclude_claimed and self.idempotency.claimed_run(row["run_id"], exclude_scope=exclude_scope,
                                                                exclude_key=exclude_key):
                continue
            found.append(row["run_id"])
        return found

    def _retry_runs_in_window(self, retry_of: str | None, since: str) -> list[str]:
        """占位时刻之后的重试运行。注意两张表：sch- 的重试写在 scout_schedule_runs.retry_of，
        run- 的重试写在 runs.retry_of_run_id；查错表会把「绑定前中断」误判为零条而重复执行。"""

        if not retry_of:
            return []
        if retry_of.startswith("sch-"):
            with self.schedule.store._conn() as conn:
                rows = conn.execute(
                    "SELECT run_id FROM scout_schedule_runs WHERE retry_of = ? AND started_at >= ? "
                    "ORDER BY started_at ASC, rowid ASC", (retry_of, since)).fetchall()
        else:
            with self.wb._conn() as conn:
                rows = conn.execute(
                    "SELECT run_id FROM runs WHERE retry_of_run_id = ? AND created_at >= ? "
                    "ORDER BY created_at ASC, rowid ASC", (retry_of, since)).fetchall()
        found = []
        for row in rows:
            if not self.idempotency.claimed_run(row["run_id"]):
                found.append(row["run_id"])
        return found

    def _resolve_idempotency(self, prior: dict, *, scout_id: str, retry_of: str | None = None) -> tuple[dict | None, str]:
        """解析已有幂等键。返回 (可重放的运行视图或 None, 占位描述)。

        - started：返回已绑定运行（重放，不再执行）。
        - pending：崩溃窗口自愈——占位之后「恰好一条」匹配运行则绑定返回；「零条」返回 None（仅限
          占位归属明确的调用方补执行一次，崩溃发生在启动前，不存在重复）；「多条」409 ambiguous，
          给出占位详情供人工核对。place 竞争失败（归属未定）不走本方法的零条补执行，由调用方直接 409。
        """

        if prior["state"] == "started":
            try:
                return self.run_detail(prior["run_id"]), ""
            except AdminError:
                raise AdminError(409, "idempotency_unknown_outcome",
                                 f"幂等键已绑定运行 {prior['run_id']} 但运行记录不存在：请人工核对该 Scout 的运行历史")
        matches = self._retry_runs_in_window(retry_of, prior["created_at"]) if retry_of is not None \
            else self._manual_runs_in_window(scout_id, prior["created_at"], exclude_scope=prior["scope"],
                                             exclude_key=prior["idem_key"])
        if len(matches) == 1:
            kind = "increment" if (retry_of or "").startswith("sch-") else "collection"
            self.idempotency.bind(prior["scope"], prior["idem_key"], matches[0], kind)
            return self.run_detail(matches[0]), ""
        if len(matches) > 1:
            raise AdminError(409, "idempotency_ambiguous",
                             f"幂等键 {prior['idem_key']}（占位于 {prior['created_at']}）对应 {len(matches)} 条"
                             f"在途后运行 {matches}：结局不明，禁止再次启动；请人工核对该 Scout 的运行历史后换新键")
        return None, f"占位于 {prior['created_at']}，尚未绑定运行"

    def _claim_after_lost_race(self, idem_scope: str, idem_key: str, idem_digest: str, *, scout_id: str,
                               retry_of: str | None = None) -> dict:
        """place 竞争失败后的处理：占位归属未定（另一请求可能正在占位与启动之间），一律不执行。

        - started：返回已绑定运行（重放无害）。
        - pending / 占位消失：409，给出可核对状态；调用方绝不继续执行。
        """

        prior = self.idempotency.lookup(idem_scope, idem_key)
        if prior is None:
            raise AdminError(409, "idempotency_conflict",
                             f"Idempotency-Key {idem_key} 的占位竞争失败且占位已消失：请换新键重试")
        if prior["digest"] != idem_digest:
            raise AdminError(409, "idempotency_payload_mismatch",
                             f"Idempotency-Key {idem_key} 已绑定另一种请求载荷（摘要不一致）：换新键提交")
        if prior["state"] == "started":
            return self.run_detail(prior["run_id"])
        raise AdminError(409, "idempotency_in_flight",
                         f"Idempotency-Key {idem_key} 已有 pending 占位（占位于 {prior['created_at']}，"
                         f"归属未定）：禁止再次执行；请稍后重放该键查看结局，或人工核对后换新键")

    def start_manual_run(self, scout_id: str, body: dict, *, idem_scope: str | None = None,
                         idem_key: str | None = None, idem_digest: str | None = None) -> dict:
        if idem_key:
            prior = self.idempotency.lookup(idem_scope, idem_key)
            if prior is None:
                # 首次：原子占位（执行前持久化）；竞争失败说明另一请求正在处理同一意图 → 409，绝不执行
                if not self.idempotency.place(idem_scope, idem_key, idem_digest or "", scout_id):
                    return self._claim_after_lost_race(idem_scope, idem_key, idem_digest or "", scout_id=scout_id)
            else:
                if prior["digest"] != idem_digest:
                    raise AdminError(409, "idempotency_payload_mismatch",
                                     f"Idempotency-Key {idem_key} 已绑定另一种请求载荷（摘要不一致）：换新键提交")
                replayed, _note = self._resolve_idempotency(prior, scout_id=scout_id)
                if replayed is not None:
                    return replayed  # started → 重放；pending 零匹配 → 崩溃遗留，归属明确，向下补执行一次
        self._scout(scout_id)
        in_progress = self._manual_run_in_progress(scout_id)
        if in_progress is not None:
            raise AdminError(409, "run_in_progress",
                             f"该 Scout 已有一次进行中的运行 {in_progress['run_id']}：等它结束后再提交")
        kwargs = {}
        if body.get("version_id"):
            kwargs["version_id"] = str(body["version_id"])
        for key in ("window_from", "window_to", "evaluated_at"):
            if body.get(key):
                kwargs[key] = str(body[key])
        try:
            run = self.wb.start_run(scout_id, sync=False, trigger_kind="manual", **kwargs)
        except WorkbenchError as exc:
            if idem_key:
                self.idempotency.release(idem_scope, idem_key)  # 确定性校验失败：占位释放，同键可重试
            raise _biz(exc) from None
        if idem_key:
            self.idempotency.bind(idem_scope, idem_key, run["run_id"], "collection")
        return _collection_run_view(run)

    def retry_run(self, run_id: str, *, idem_scope: str | None = None, idem_key: str | None = None,
                  idem_digest: str | None = None) -> dict:
        if run_id.startswith("sch-"):
            run = self.schedule.store.get_run(run_id)
            if run is None:
                raise AdminError(404, "not_found", "运行记录不存在")
            kind = "increment"
        else:
            try:
                self.wb.get_run(run_id)
            except WorkbenchError:
                raise AdminError(404, "not_found", "运行记录不存在") from None
            kind = "collection"  # 普通（采集）运行的重试仍是采集运行
        if idem_key:
            prior = self.idempotency.lookup(idem_scope, idem_key)
            if prior is None:
                if not self.idempotency.place(idem_scope, idem_key, idem_digest or "", ""):
                    return self._claim_after_lost_race(idem_scope, idem_key, idem_digest or "",
                                                       scout_id="", retry_of=run_id)
            else:
                if prior["digest"] != idem_digest:
                    raise AdminError(409, "idempotency_payload_mismatch",
                                     f"Idempotency-Key {idem_key} 已绑定另一种请求载荷（摘要不一致）：换新键提交")
                replayed, _note = self._resolve_idempotency(prior, scout_id="", retry_of=run_id)
                if replayed is not None:
                    return replayed
        if run_id.startswith("sch-"):
            try:
                retried = self.schedule.retry(run_id, by="admin-api")
            except schedule_mod.ScheduleError as exc:
                if idem_key:
                    self.idempotency.release(idem_scope, idem_key)
                raise _biz(exc) from None
            if idem_key:
                self.idempotency.bind(idem_scope, idem_key, retried["run_id"], kind)
            return _schedule_run_view(self.schedule.store, retried, with_steps=True)
        try:
            run = self.wb.retry_run(run_id, sync=False)
        except WorkbenchError as exc:
            if idem_key:
                self.idempotency.release(idem_scope, idem_key)
            raise _biz(exc) from None
        if idem_key:
            self.idempotency.bind(idem_scope, idem_key, run["run_id"], kind)
        return _collection_run_view(run)

    def save_schedule(self, scout_id: str, body: dict) -> dict:
        self._scout(scout_id)
        form = {"scout_id": scout_id, "timezone": body.get("timezone"), "frequency": body.get("frequency"),
                "interval_minutes": body.get("interval_minutes"), "daily_at": body.get("daily_at"),
                "budget_requests": body.get("budget_requests"), "page_size": body.get("page_size")}
        try:
            self.schedule.save(form, by=str(body.get("operator") or "admin-api"))
        except schedule_mod.ScheduleError as exc:
            raise _biz(exc) from None
        return self.schedule_view(scout_id)

    def pause_resume(self, scout_id: str, *, enabled: bool, operator: str) -> dict:
        self._scout(scout_id)
        try:
            if enabled:
                self.schedule.resume(scout_id, by=operator)
            else:
                self.schedule.pause(scout_id, by=operator)
        except schedule_mod.ScheduleError as exc:
            raise _biz(exc) from None
        return self.schedule_view(scout_id)

    def tick_now(self, now: str | None = None) -> dict:
        """手动检查到点计划并真正执行；返回本次实际执行的运行记录（未到点、暂停中的不会出现）。"""

        runs = self.schedule.tick(now)
        self.last_tick_at = read_time()
        self.last_tick_error = None
        svc = self.schedule.store
        return {"checked_at": self.last_tick_at, "executed": len(runs),
                "runs": [_schedule_run_view(svc, r, with_steps=False) for r in runs]}
