"""W4 商机验证闭环（W4.1）与首页五项指标 / 批次复盘（W4.2）。

设计约束：
- 严格复用 pigsy_scout/validation.py（确认、有效报价、advance、付款方身份、时间与截止、唯一性）
  与 pigsy_scout/metrics.py（批次冻结、观察期、报价时限、去重归并、快照复算），绝不重写一套平行口径。
- 独立数据表统一使用 webfollow_* 前缀，与 validation_tasks / validation_events 共存于工作台 SQLite；
  每次访问独立开闭短连接（WAL 模式，写事务 BEGIN IMMEDIATE），线程安全。
- 绝不写入 data/ops-*、fixtures/ 或 W1 只读快照；绝不代替运营执行外联。
- 演示/模拟（replay / simulated）与运营（real / operational）严格隔离，不混算、不互相去重。
- 遵循 Python 3.11 语法兼容（f-string 不嵌套、外层双引号内层单引号）。
"""

from __future__ import annotations

import contextlib
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import os
import sqlite3
import tempfile
import uuid

from . import config as cfg_mod
from . import creator as creator_mod
from . import creator_links, metrics, ocds, opportunity_identity, ranking, rules, validation, webstore, workbench as wb_mod


class FollowError(Exception):
    """W4/W5 验证、指标复盘或交接操作错误。"""


_PROFILE_ONLY_CONNECTORS = (
    cfg_mod.CREATOR_DISCOVERY_CONNECTOR,
    cfg_mod.YOUTUBE_PUBLIC_CONNECTOR,
)


def _is_profile_only_run(run_row: dict) -> bool:
    """判定运行是否属于仅命中博主画像（profile_only）：不入需求商机漏斗，也不进入核心比率批次。"""

    if run_row.get("connector") in _PROFILE_ONLY_CONNECTORS:
        return True
    summary = run_row.get("summary")
    return isinstance(summary, dict) and bool(summary.get("profile_only"))


DATA_CLASSES = ("operational", "simulated")
DATA_CLASS_LABELS = {
    "operational": "运营数据",
    "simulated": "演示 / 模拟数据",
}
SOURCE_DATA_CLASS_LABELS = {
    "real": "真实在线接入",
    "operational": "真实运营输入",
    "replay": "录制回放样本",
    "simulated": "模拟运营样本",
}
METRIC_KEYS = ("total_scouts", "active_scouts", "discovered", "effective", "validated")
METRIC_LABELS = {
    "total_scouts": "Scout 总数",
    "active_scouts": "活跃 Scout",
    "discovered": "发现商机",
    "effective": "有效商机",
    "validated": "通过验证",
}
METRIC_DESCRIPTIONS = {
    "total_scouts": "当前保存的独立 Scout 数，含草稿，同一 Scout 的多个版本计一次。",
    "active_scouts": "所选期间内至少成功运行过一次的独立 Scout 数（失败/阻断/未完成不计）。",
    "discovered": "期间首次入池的去重需求数；跨 Scout 命中同一需求只计一次，可查全部发现来源。",
    "effective": "上述需求中，截至统计时点已有合格买家确认的数量（不依赖观察期成熟）。",
    "validated": "上述已确认需求中，有有效报价且买家针对同一报价明确推进的数量（含超期推进并标注）。",
}

DEFAULT_WINDOW_DAYS = 30
SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")

FOLLOW_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS webfollow_task_links (
    task_id           INTEGER PRIMARY KEY,
    opportunity_key   TEXT NOT NULL,
    lead_key          TEXT NOT NULL,
    data_class        TEXT NOT NULL CHECK (data_class IN ('operational', 'simulated')),
    scout_id          TEXT,
    version_id        TEXT,
    version_tag       TEXT,
    run_id            TEXT,
    item_key          TEXT,
    source_data_class TEXT NOT NULL,
    ingest_channel    TEXT NOT NULL,
    title             TEXT NOT NULL,
    buyer_display     TEXT NOT NULL,
    evidence_refs_json TEXT NOT NULL,
    created_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_webfollow_links_opp
    ON webfollow_task_links (opportunity_key, data_class);
CREATE INDEX IF NOT EXISTS idx_webfollow_links_lead
    ON webfollow_task_links (lead_key, data_class);
CREATE INDEX IF NOT EXISTS idx_webfollow_links_run
    ON webfollow_task_links (run_id, item_key);

CREATE TABLE IF NOT EXISTS webfollow_merge_groups (
    group_id     TEXT PRIMARY KEY,
    members_json TEXT NOT NULL,
    note         TEXT NOT NULL,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS webfollow_legacy_scout_map (
    batch_id        TEXT PRIMARY KEY,
    scout_id        TEXT NOT NULL,
    version_id      TEXT,
    verified_run_at TEXT,
    note            TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS webfollow_batch_snapshots (
    snapshot_id  TEXT PRIMARY KEY,
    title        TEXT NOT NULL,
    data_class   TEXT NOT NULL CHECK (data_class IN ('operational', 'simulated')),
    kind         TEXT NOT NULL,
    batch_sha256 TEXT NOT NULL,
    bundle_json  TEXT NOT NULL,
    params_json  TEXT NOT NULL,
    report_json  TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_webfollow_snapshots_class
    ON webfollow_batch_snapshots (data_class, created_at DESC);
"""


def utc_now() -> str:
    return ocds.format_utc(datetime.now(timezone.utc).replace(microsecond=0))


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def normalize_data_class(raw: str | None) -> str:
    """将工作台四态（real/operational/replay/simulated）归入验证与指标两态（operational/simulated）。"""

    if raw in ("real", "operational"):
        return "operational"
    if raw in ("replay", "simulated"):
        return "simulated"
    raise FollowError(f"不支持的数据性质：{raw!r}（仅支持 real/operational/replay/simulated）")


def _parse_utc(text: str) -> datetime:
    try:
        return rules.parse_utc_timestamp(text)
    except ValueError:
        try:
            return rules.parse_evaluated_at(text)
        except ValueError as exc:
            raise FollowError(f"时间格式不合法（{text!r}）：{exc}") from None


def _fmt_utc(text: str) -> str:
    return ocds.format_utc(_parse_utc(text))


def _inside(path: Path, roots: tuple[Path, ...]) -> Path:
    resolved = path.resolve()
    for root in roots:
        r_root = root.resolve()
        try:
            resolved.relative_to(r_root)
            return resolved
        except ValueError:
            continue
    raise FollowError(f"文件路径越出允许目录范围：{path}")


def _extract_creator_handle_from_title(title: str) -> str | None:
    if not isinstance(title, str):
        return None
    head = title.split(" · ", 1)[0].strip()
    if head and head != "（无标题）":
        return head
    return None


def _extract_buyers_from_evidence(evidence_rows: list[dict]) -> list[str]:
    names: list[str] = []
    for ev in evidence_rows:
        bn = ev.get("buyer_name")
        if isinstance(bn, str) and bn.strip() and bn.strip() != "—":
            names.append(bn.strip())
        raw_json = ev.get("raw_json")
        if isinstance(raw_json, str) and raw_json.strip():
            try:
                rel = json.loads(raw_json)
            except ValueError:
                rel = None
            if isinstance(rel, dict):
                buyer = rel.get("buyer")
                if isinstance(buyer, dict):
                    for field in ("name", "id"):
                        val = buyer.get(field)
                        if isinstance(val, str) and val.strip():
                            names.append(val.strip())
    return names


def _lot_ids_from_raw(raw_json: str | None) -> list[str]:
    if not isinstance(raw_json, str) or not raw_json.strip():
        return []
    try:
        lots = json.loads(raw_json).get("tender", {}).get("lots")
    except (ValueError, AttributeError):
        return []
    if not isinstance(lots, list):
        return []
    return sorted(
        {
            lot["id"].strip()
            for lot in lots
            if isinstance(lot, dict) and isinstance(lot.get("id"), str) and lot["id"].strip()
        }
    )


def _whole_notice_parts(lead_key: str) -> list[str] | None:
    """整份公告条目的线索键 [公告位置, "*"] 的两段；不是这个形状返回 None（标段键三段，博主键四段）。"""

    try:
        parts = json.loads(lead_key)
    except (TypeError, ValueError):
        return None
    if (not isinstance(parts, list) or len(parts) != 2
            or not isinstance(parts[0], str) or not parts[0] or parts[1] != "*"):
        return None
    return parts


def _round_lots_from_raw(raw_json: str | None) -> tuple[str, list[str]] | None:
    """证据原文里的 (轮次 tender.id, 标段 tender.lots[].id)。原文读不出或没有轮次号时返回 None。"""

    if not isinstance(raw_json, str) or not raw_json.strip():
        return None
    try:
        tender = json.loads(raw_json).get("tender")
    except (ValueError, AttributeError):
        return None
    if not isinstance(tender, dict) or not isinstance(tender.get("id"), str) or not tender["id"].strip():
        return None
    return tender["id"].strip(), _lot_ids_from_raw(raw_json)


def canonical_opportunity(
    run_row: dict,
    item: dict,
    *,
    merge_groups: list[list[str]] | None = None,
    evidence_rows: list[dict] | None = None,
    creator_candidate: dict | None = None,
    payer_aliases: tuple[str, ...] | list[str] = (),
) -> dict:
    """将工作台 run + item 规范化为跨 Scout 去重一致的商机标识、验证范围键与付款方身份集。"""

    source_data_class = run_row.get("data_class") or "simulated"
    data_class = normalize_data_class(source_data_class)
    connector = run_row.get("connector") or ""
    summary = run_row.get("summary") or {}
    is_creator = connector == cfg_mod.OPERATOR_CONNECTOR or summary.get("path_type") == "creator"

    if is_creator:
        cr_info = (creator_candidate or {}).get("creator") or {}
        platform = str(item.get("round_id") or cr_info.get("platform") or "unknown").strip()
        creator_id = str(item.get("buyer") or cr_info.get("creator_id") or "").strip()
        candidate_id = str(item.get("item_key") or item.get("ocid") or "").strip()
        if not candidate_id:
            raise FollowError("博主商机缺少 candidate_id / item_key")
        conn_id = connector or cfg_mod.OPERATOR_CONNECTOR
        scope_key = validation.scope_key("creator", platform, creator_id, candidate_id)
        # 线索键里的平台名统一大小写写法（G2 KEY · D8）：同一博主同一候选不再因平台名大小写拆成两条商机。
        # 范围键保留原写法：博主线批次复盘按输入文件的原写法建线索、按 scope_key 精确绑任务，那是冻结口径。
        lead_key = validation.scope_key(
            "creator", opportunity_identity.platform_identity(platform), creator_id, candidate_id
        )
        # 与 W3 webassess.py 保持同一商机候选键：f"{connector}|{item['item_key']}"
        opp_key = f"{conn_id}|{candidate_id}"
        payer_candidates = [creator_id]
        if cr_info.get("handle"):
            payer_candidates.append(cr_info["handle"])
        title_handle = _extract_creator_handle_from_title(item.get("title") or "")
        if title_handle:
            payer_candidates.append(title_handle)
        payer_candidates.extend(payer_aliases or ())
        payer_keys = validation.payer_keys_for(*payer_candidates)
        stage = item.get("stage") or item.get("lot_id") or "demo"
        return {
            "opportunity_key": opp_key,
            "lead_key": lead_key,
            "scope_key": scope_key,
            "is_creator": True,
            "connector": conn_id,
            "candidate_id": candidate_id,
            "ocid": None,
            "round_id": platform,
            "lot_id": candidate_id,
            "stage": stage,
            "data_class": data_class,
            "source_data_class": source_data_class,
            "payer_keys": payer_keys,
            "buyer_display": cr_info.get("handle") or creator_id or "—",
            "title": item.get("title") or candidate_id,
        }

    ocid = str(item.get("ocid") or "").strip()
    if not ocid:
        raise FollowError("采购商机缺少 ocid")
    round_id = str(item.get("round_id") or "*").strip() or "*"
    lot_id = str(item.get("lot_id") or "*").strip() or "*"
    item_key = str(item.get("item_key") or f"{ocid}|{round_id}|{lot_id}").strip()
    scope_key = validation.scope_key("tender", connector, ocid, round_id, lot_id)

    alias = metrics._alias_index(merge_groups or [])
    group_key = alias.get(f"{connector}:{ocid}", ocid)
    if lot_id != "*" and round_id != "*":
        lead_key = json.dumps([group_key, round_id, lot_id], ensure_ascii=False)
    else:
        lead_key = json.dumps([group_key, "*"], ensure_ascii=False)
    # 与 W3 webassess.py 保持同一商机候选键：f"{connector}|{item['item_key']}"
    opp_key = f"{connector}|{item_key}"

    buyer_raw = item.get("buyer")
    payer_candidates = []
    if isinstance(buyer_raw, str) and buyer_raw.strip() and buyer_raw.strip() != "—":
        payer_candidates.append(buyer_raw.strip())
    if evidence_rows:
        payer_candidates.extend(_extract_buyers_from_evidence(evidence_rows))
    payer_candidates.extend(payer_aliases or ())
    payer_keys = validation.payer_keys_for(*payer_candidates)

    return {
        "opportunity_key": opp_key,
        "lead_key": lead_key,
        "scope_key": scope_key,
        "is_creator": False,
        "connector": connector,
        "candidate_id": item_key,
        "ocid": ocid,
        "group_key": group_key,
        "round_id": round_id,
        "lot_id": lot_id,
        "stage": "inquiry",
        "data_class": data_class,
        "source_data_class": source_data_class,
        "payer_keys": payer_keys,
        "buyer_display": (buyer_raw if isinstance(buyer_raw, str) and buyer_raw.strip() else "—"),
        "title": item.get("title") or ocid,
    }


def pre_merge_lead_key(run_row: dict | None, item: dict | None) -> str | None:
    """这项发现在身份被改写之前的线索键（D1、D8）：按不加归并组、不统一平台名写法的同一规则规范化。

    D1：公告位置是裸键。D8：博主线的平台名保留原写法，也就是它的范围键。
    只对这一项发现求值，不看它所在的整个归并组：组里别的成员未必在同一轮次、标段上有过商机，
    按整组枚举会凭空造出从未存在的旧引用。运行条目读不到时无从还原，返回 None。
    """

    if run_row is None or item is None:
        return None
    canon = canonical_opportunity(run_row, item, merge_groups=[])
    return canon["scope_key"] if canon["is_creator"] else canon["lead_key"]


def _lead_keys_for_task(task: dict, merge_groups: list[list[str]]) -> list[str]:
    """任务可能落到的线索键，按优先次序；任务自己关联的线索键由调用方放在最前。

    博主任务在范围键之后再给一个统一了平台名写法的线索键（G2 KEY · D8）：范围键保留原写法（批次复盘按它绑定），
    现行商机的线索键是统一写法。两个键只差平台名一段的大小写，原写法的键能命中现行商机时两者本来就是同一个键。
    """

    keys = metrics._task_lead_keys(task, merge_groups)
    out = list(keys) if keys else []
    unified = opportunity_identity.unified_platform_lead_key(task.get("scope_key") or "")
    if unified is not None and unified not in out:
        out.append(unified)
    return out


def _derive_task_at(task: dict, all_events: list[dict], reference_at: str) -> tuple[dict, list[dict], dict]:
    """严格按 reference_at（同时核对发生时刻 at 与记录时刻 _recorded_at）还原当时任务状态。

    防止用历史时点查询或 W5 昨日启动实施时，错误借用之后才发生或才录入的确认、报价、推进或关闭结果。
    """

    ref_dt = _parse_utc(reference_at)
    vis_events = [
        e
        for e in all_events
        if _parse_utc(e["at"]) <= ref_dt
        and _parse_utc(e.get("_recorded_at", e["at"])) <= ref_dt
    ]
    task_as_of = dict(task)
    conf = validation.confirmation_of(vis_events)
    if conf is not None:
        task_as_of["quote_deadline_at"] = ocds.format_utc(
            _parse_utc(conf["at"]) + timedelta(hours=int(task["quote_deadline_hours"]))
        )
    else:
        task_as_of["quote_deadline_at"] = None

    closing = next((e for e in vis_events if e["type"] in validation.CLOSING_OUTCOMES), None)
    if closing is not None:
        task_as_of["status"] = "closed"
        task_as_of["outcome"] = validation.CLOSING_OUTCOMES[closing["type"]]
        task_as_of["closed_at"] = closing.get("_recorded_at", closing["at"])
        task_as_of["closing_event_id"] = closing["event_id"]
    else:
        task_as_of["status"] = "open"
        task_as_of["outcome"] = "pending"
        task_as_of["closed_at"] = None
        task_as_of["closing_event_id"] = None

    derived = validation.derive(task_as_of, vis_events, reference_at=reference_at)
    return task_as_of, vis_events, derived


class FollowStore:
    """W4 商机验证、首页五项指标下钻与批次复盘存储引擎。

    每次访问独立开闭短连接，兼容多线程 HTTP 服务；
    验证表直接沿用 validation.TABLES_SQL，保证与既有 CLI/metrics 完全一致。
    """

    # 组合根注入的视图：这条商机在验证表之外有没有运营留下的操作痕迹（G2 LOT · D3）。
    # 签名 operator_traces_view(row) -> bool | None，row 是首页枚举的一条商机（含 data_class、lead_key、
    # opportunity_key、discoveries）。True 有，False 确认没有，None 无法确认。未注入即无法确认：
    # 确认被标段覆盖的整份公告条目只有确认无痕迹才不计入统计，所以未注入的实例一条也不排除。
    operator_traces_view = None

    def __init__(
        self,
        db_path: str | Path,
        *,
        project_dir: str | Path | None = None,
        workbench=None,
        assessment_store=None,
        w1_store=None,
        demo_roots: tuple[str | Path, ...] = (),
    ):
        self.db_path = Path(db_path).resolve()
        self.project_dir = (
            Path(project_dir).resolve()
            if project_dir is not None
            else Path(__file__).resolve().parent.parent
        )
        self.workbench = workbench
        self.assessment_store = assessment_store
        self.w1_store = w1_store
        self.demos_dir = (self.db_path.parent / "webfollow-demos").resolve()
        roots = [self.demos_dir, (self.project_dir / "fixtures").resolve()]
        for r in demo_roots:
            roots.append(Path(r).resolve())
        self.demo_roots = tuple(roots)
        self._ensure_initialized()

    @contextlib.contextmanager
    def _conn(self, *, autocommit: bool = False):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        isolation = None if autocommit else ""
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=isolation)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            yield conn
            if not autocommit:
                conn.commit()
        except Exception:
            if not autocommit:
                conn.rollback()
            raise
        finally:
            conn.close()

    def _ensure_initialized(self) -> None:
        with self._conn() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(FOLLOW_SCHEMA_SQL)

    # ---------------------------------------------------------------- 归并组与历史映射

    def list_merge_groups(self) -> list[list[str]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT members_json FROM webfollow_merge_groups ORDER BY created_at ASC, group_id ASC"
            ).fetchall()
        return [json.loads(r["members_json"]) for r in rows]

    def add_merge_group(self, members: list[str], *, note: str = "") -> dict:
        if not isinstance(members, list) or len(members) < 2 or not all(
            isinstance(k, str) and ":" in k and k.strip() for k in members
        ):
            raise FollowError("归并组须包含至少两个 '来源:键' 字符串")
        cleaned = sorted({m.strip() for m in members})
        if len(cleaned) < 2:
            raise FollowError("归并组去重后须至少包含两个不同的 '来源:键'")
        existing = self.list_merge_groups()
        used = {k for g in existing for k in g}
        overlap = sorted(used & set(cleaned))
        if overlap:
            raise FollowError(f"键 {', '.join(overlap)} 已存在于其他归并组中")
        group_id = new_id("mrg")
        now = utc_now()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO webfollow_merge_groups (group_id, members_json, note, created_at)"
                " VALUES (?, ?, ?, ?)",
                (group_id, json.dumps(cleaned, ensure_ascii=False), (note or "").strip(), now),
            )
        return {"group_id": group_id, "members": cleaned, "note": (note or "").strip(), "created_at": now}

    def set_legacy_batch_mapping(
        self,
        batch_id: str,
        scout_id: str,
        *,
        version_id: str | None = None,
        verified_run_at: str | None = None,
        note: str = "",
    ) -> dict:
        """历史旧批次仅在核实 Scout 归属时可补入映射；缺成功运行证据不计入活跃 Scout。"""

        if not batch_id.strip() or not scout_id.strip():
            raise FollowError("batch_id 与 scout_id 不能为空")
        ts = _fmt_utc(verified_run_at) if verified_run_at else None
        now = utc_now()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO webfollow_legacy_scout_map
                    (batch_id, scout_id, version_id, verified_run_at, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(batch_id) DO UPDATE SET
                    scout_id = excluded.scout_id,
                    version_id = excluded.version_id,
                    verified_run_at = excluded.verified_run_at,
                    note = excluded.note
                """,
                (batch_id.strip(), scout_id.strip(), version_id, ts, (note or "").strip(), now),
            )
        return {
            "batch_id": batch_id.strip(),
            "scout_id": scout_id.strip(),
            "version_id": version_id,
            "verified_run_at": ts,
            "note": (note or "").strip(),
        }

    def list_legacy_batch_mappings(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM webfollow_legacy_scout_map ORDER BY batch_id ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------------------------------------------------------------- W4.1 商机验证闭环

    def _all_workbench_runs(self) -> list[dict]:
        """读取工作台全部运行记录（不以固定条数截断，避免上万次运行时静默漏算）。"""

        if self.workbench is None:
            return []
        try:
            runs = self.workbench.list_runs(limit=-1)
        except TypeError:
            runs = self.workbench.list_runs()
        return list(runs)

    @staticmethod
    def _run_sort_key(run_row: dict) -> tuple[datetime, str]:
        ts = run_row.get("observed_at") or run_row.get("finished_at") or run_row.get("created_at") or "1970-01-01T00:00:00Z"
        return (_parse_utc(ts), str(run_row.get("run_id") or ""))

    def _pool_evidence_origin(self, pool_db_path: str | None, source: str, ocid: str, release_id: str) -> tuple[str | None, str | None]:
        """只读查采购池库中该证据首次入池记录的 observed_at 与 config_version（避免重跑覆盖原归属）。"""

        if not pool_db_path:
            return None, None
        p = Path(pool_db_path)
        if not p.is_file():
            return None, None
        try:
            with contextlib.closing(sqlite3.connect(f"{p.as_uri()}?mode=ro", uri=True)) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    "SELECT observed_at, config_version FROM evidence WHERE source = ? AND ocid = ? AND release_id = ?",
                    (source, ocid, release_id),
                ).fetchone()
                if row is not None:
                    return row["observed_at"], row["config_version"]
        except sqlite3.Error:
            return None, None
        return None, None

    def _load_creator_candidate_for_run(
        self,
        run_row: dict,
        item_key: str,
        *,
        evidence_rows: list[dict] | None = None,
    ) -> tuple[dict | None, str]:
        """只使用运行冻结的博主候选快照；冻结件未通过校验时绝不读磁盘同名文件补全。

        返回 (candidate, inputs_sha256) 或 (None, "")。None 表示缺项，调用方须如实显示「缺冻结博主证据」。
        兼容旧行（无冻结快照的早期运行）时，仅在能用运行记录的原冻结 input_sha256 核对磁盘内容
        完全一致后才读取；hash 不符、缺失或无法核对一律视为缺项。
        """

        rows = evidence_rows
        if rows is None:
            if self.workbench is None:
                return None, ""
            try:
                rows = self.workbench.get_run_evidence(run_row["run_id"], item_key=item_key)
            except Exception:
                # 读冻结证据本身出错：不得回退到原文件路径。只有明确读成功且确实无快照的旧行才可按原 SHA 兼容。
                return None, ""
        if rows:
            for ev in rows:
                if ev.get("candidate_id") != item_key:
                    continue
                if ev.get("verified") and isinstance(ev.get("candidate"), dict):
                    return deepcopy(ev["candidate"]), str(ev.get("inputs_sha256") or ev.get("candidate_sha256") or "")
                # 有冻结行但校验未过：不得回退磁盘
                return None, ""
        # 旧行兼容：无冻结快照。原件只读一次；必须用运行登记的原冻结 input_sha256 核对这份字节，
        # 校验与解析都针对同一份字节（不再次打开可变原件）。任何读取/核对/解析异常一律视为缺项，不回退。
        frozen_sha = str(run_row.get("input_sha256") or "").strip().lower()
        input_ref = run_row.get("input_ref") or ""
        if not frozen_sha or not input_ref:
            return None, ""
        path = Path(input_ref)
        if not path.is_absolute():
            path = self.project_dir / path
        try:
            raw = path.read_bytes()  # 原件只打开这一次
        except OSError:
            return None, ""
        if hashlib.sha256(raw).hexdigest().lower() != frozen_sha:
            return None, ""
        # 结构校验沿用 creator.load_inputs 的同一套规则：把「已核过 hash 的这份字节」交给它解析，
        # 经一次性临时副本传入，之后不再触碰可变原件。任何异常一律视为缺项。
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(prefix="webfollow-frozen-", suffix=".json", delete=False) as handle:
                handle.write(raw)
                tmp_path = handle.name
            inputs = creator_mod.load_inputs(tmp_path)
        except Exception:
            return None, ""
        finally:
            if tmp_path is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_path)
        cand = next((c for c in inputs["candidates"] if c["candidate_id"] == item_key), None)
        return (deepcopy(cand) if cand is not None else None), inputs.get("sha256", "")

    def latest_w3_assessment(
        self,
        run_row: dict,
        item_key: str,
        canon: dict,
        *,
        created_at_or_before: str | None = None,
    ) -> dict | None:
        """读取同一 run/item 下最新的 W3 评估（共同 canonical key 之外再核对 run_id 与 item_key，不借用其他条目）。"""

        if self.assessment_store is None:
            return None
        try:
            assessments = self.assessment_store.list_assessments(
                opportunity_key=canon["opportunity_key"],
                data_class=canon["data_class"],
            )
        except Exception:
            return None
        matched = [
            a
            for a in assessments
            if a.get("run_id") == run_row.get("run_id") and a.get("item_key") == item_key
        ]
        if created_at_or_before is not None:
            limit_dt = _parse_utc(created_at_or_before)
            matched = [a for a in matched if _parse_utc(a["created_at"]) <= limit_dt]
        if not matched:
            return None
        return max(matched, key=lambda a: (int(a["scenario_seq"]), a["created_at"]))

    def _build_entry_from_w3(
        self,
        assessment: dict,
        canon: dict,
    ) -> tuple[dict, str, str, str]:
        """只以同 run/item 的实际 W3 评估构造 validation.check_openable 所需 entry（不伪造粗排分）。"""

        res = assessment["result"]
        entry = {
            "candidate_id": canon["candidate_id"],
            "gate": deepcopy(res["gate"]),
            "coarse_pass": bool(res["coarse_pass"]),
            "coarse": deepcopy(res["coarse"]),
            "no_demand_evidence": bool(res.get("no_demand_evidence", False)),
            "stage": res.get("stage", canon["stage"]),
        }
        rule_id = "creator_authorization" if canon["is_creator"] else "tender_deadline"
        return entry, assessment["model_id"], rule_id, (assessment["context"].get("rule_version") or "1.0.0")

    def _guidance_missing_w3(self, run_id: str, item_key: str) -> str:
        return (
            f"运行 {run_id} 条目 {item_key} 尚无实际 W3 收益评估，不能打开商业验证任务："
            "硬规则通过只代表可以估算，不代表值得核实。请先在商机详情完成真实估算（补齐数量、供给适配、核实工时与成本），"
            "粗排通过后再打开询价或 Demo。"
        )

    def prepare_validation_from_run(
        self,
        run_id: str,
        item_key: str,
        *,
        entry: dict | None = None,
        payer_aliases: tuple[str, ...] | list[str] = (),
    ) -> dict:
        """打开验证任务前的全部只读准备（不写库）：规范化商机、冻结证据、门禁与粗排结论、任务分支、
        报价时限默认值，以及建任务所需的全部参数。

        W4 开任务与 UI 2.0 商机中心（管理 API）共用这一份：可开判定只有一处，接口不会另立口径。
        """
        if self.workbench is None:
            raise FollowError("未绑定 WorkbenchStore，无法从运行记录打开验证任务")
        bundle = self.workbench.get_run_item(run_id, item_key)
        run_row = bundle["run"]
        item = bundle["item"]
        evidence_rows = bundle["evidence"]
        if run_row["status"] != "succeeded":
            raise FollowError(f"运行 {run_id} 状态为 {run_row['status']}，仅已完成的运行可打开商机验证任务")
        if _is_profile_only_run(run_row) or item.get("profile_only"):
            raise FollowError("仅命中博主画像的候选（profile_only）不是需求商机，不能打开询价或 Demo 验证任务")

        version = self.workbench.get_version(run_row["version_id"])
        ver_cfg = version.get("config") or {}
        val_cfg = ver_cfg.get("validation") or {}

        creator_cand, inputs_sha = (None, "")
        if run_row["connector"] == cfg_mod.OPERATOR_CONNECTOR:
            if opportunity_identity.platform_identity(item.get("round_id") or "") == "youtube":
                source = self.workbench.get_source(run_row["source_id"])
                if not self._run_source_allowed(run_row, {run_row["source_id"]: source}):
                    raise FollowError("运营输入来源授权检查未通过，不能打开验证任务")
            # 不把 get_run_item 顺带返回的 evidence 当作「读成功」：由 loader 自己读冻结证据，
            # 读取异常一律缺项，不落入旧行按原 SHA 兼容的分支
            creator_cand, inputs_sha = self._load_creator_candidate_for_run(run_row, item_key)
            if creator_cand is None:
                raise FollowError(
                    f"运行 {run_id} 条目 {item_key} 缺少可核对的冻结博主证据（冻结件未通过校验，或旧行无法用原冻结 "
                    "input_sha256 核对磁盘内容）：不读取磁盘同名文件补全。请补齐授权输入后重新运行该 Scout。"
                )

        merge_groups = self.list_merge_groups()
        canon = canonical_opportunity(
            run_row,
            item,
            merge_groups=merge_groups,
            evidence_rows=evidence_rows,
            creator_candidate=creator_cand,
            payer_aliases=payer_aliases,
        )

        if entry is None:
            # 开任务看的是记录当下已存在的实际评估；opened_at 是业务时刻，不用于过滤评估
            assessment = self.latest_w3_assessment(run_row, item_key, canon)
            if assessment is None:
                raise FollowError(self._guidance_missing_w3(run_id, item_key))
            resolved_entry, model_id, rule_id, rule_version = self._build_entry_from_w3(assessment, canon)
        else:
            resolved_entry = entry
            model_id = (
                f"{creator_mod.MODEL_ID}@{creator_mod.MODEL_VERSION}"
                if canon["is_creator"]
                else f"{ranking.MODEL_ID}@{ranking.MODEL_VERSION}"
            )
            rule_id = "creator_authorization" if canon["is_creator"] else "tender_deadline"
            rule_version = "1.0.0"

        try:
            expected_kind = validation.check_openable(resolved_entry, is_creator=canon["is_creator"])
        except validation.ValidationError as exc:
            raise FollowError(str(exc)) from None

        evidence_refs = [
            {
                "source": ev.get("source") or run_row["connector"],
                "ocid": ev.get("ocid"),
                "release_id": ev.get("release_id"),
                "raw_sha256": ev.get("raw_sha256"),
                "candidate_id": ev.get("candidate_id"),
                "notice_url": ev.get("notice_url") or item.get("notice_url") or "",
            }
            for ev in evidence_rows
        ]
        origin = {
            "scout_id": run_row["scout_id"],
            "version_id": run_row["version_id"],
            "version_tag": run_row["version_tag"],
            "run_id": run_row["run_id"],
            "item_key": item_key,
            "opportunity_key": canon["opportunity_key"],
            "lead_key": canon["lead_key"],
            "source_data_class": canon["source_data_class"],
            "ingest_channel": run_row.get("ingest_channel") or "",
            "evidence_refs": evidence_refs,
        }
        link_meta = {
            "opportunity_key": canon["opportunity_key"],
            "lead_key": canon["lead_key"],
            "data_class": canon["data_class"],
            "scout_id": run_row["scout_id"],
            "version_id": run_row["version_id"],
            "version_tag": run_row["version_tag"],
            "run_id": run_row["run_id"],
            "item_key": item_key,
            "source_data_class": canon["source_data_class"],
            "ingest_channel": run_row.get("ingest_channel") or "",
            "title": canon["title"],
            "buyer_display": canon["buyer_display"],
            "evidence_refs": evidence_refs,
        }
        demand_quantity = None
        if creator_cand is not None:
            demand_quantity = (creator_cand.get("product") or {}).get("creator_quantity")

        return {
            "run_row": run_row,
            "item": item,
            "evidence_rows": evidence_rows,
            "canon": canon,
            "entry": resolved_entry,
            "kind": expected_kind,
            "model_id": model_id,
            "rule_id": rule_id,
            "rule_version": rule_version,
            # 配置里的默认时限原样带出：调用方显式给值时不读它，校验留在 _validation_open_args
            "quote_deadline_hours": val_cfg.get("quote_deadline_hours", 72),
            "default_owner": val_cfg.get("default_owner"),
            "config_path": f"workbench:{run_row['scout_id']}:{run_row['version_id']}",
            "inputs_path": run_row.get("input_ref") or "",
            "inputs_sha256": inputs_sha or hashlib.sha256(
                json.dumps(item, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest(),
            "origin": origin,
            "link_meta": link_meta,
            "demand_quantity": demand_quantity,
        }

    def _validation_open_args(
        self,
        prepared: dict,
        *,
        kind: str | None,
        quote_deadline_hours: int | None,
        opened_at: str,
        due_at: str,
        owner: str,
        question: str,
    ) -> dict:
        """由准备结果得出建任务参数：任务分支的选择规则与报价时限校验只有这一份。"""

        canon = prepared["canon"]
        run_row = prepared["run_row"]
        expected_kind = prepared["kind"]
        chosen_kind = kind or expected_kind
        if chosen_kind not in validation.KINDS:
            raise FollowError(f"任务类型必须为 {' / '.join(validation.KINDS)}，实际为 {chosen_kind!r}")
        if not canon["is_creator"] and chosen_kind != "inquiry":
            raise FollowError("采购路径（A）的验证任务分支只能为 inquiry（询价）")
        if canon["is_creator"] and expected_kind == "demo" and chosen_kind == "inquiry":
            raise FollowError("该博主需求尚未得到博主确认（当前阶段为 demo），须先完成 Demo 验证后方可进入询价")

        q_hours = int(
            quote_deadline_hours
            if quote_deadline_hours is not None
            else prepared["quote_deadline_hours"]
        )
        if not (1 <= q_hours <= 24 * 365):
            raise FollowError("报价时限 quote_deadline_hours 必须为 1–8760 的整数")

        open_ts = _fmt_utc(opened_at)
        owner_val = (owner or prepared["default_owner"] or "").strip()
        return {
            "entry": prepared["entry"],
            "kind": chosen_kind,
            "source": canon["connector"],
            "data_class": canon["data_class"],
            "scope_key": canon["scope_key"],
            "payer_keys": canon["payer_keys"],
            "quote_deadline_hours": q_hours,
            "model_id": prepared["model_id"],
            "rule_id": prepared["rule_id"],
            "rule_version": prepared["rule_version"],
            "config_path": prepared["config_path"],
            "config_version": run_row["version_tag"],
            "inputs_path": prepared["inputs_path"],
            "inputs_sha256": prepared["inputs_sha256"],
            "evaluated_at": _fmt_utc(run_row.get("evaluated_at") or open_ts),
            "opened_at": open_ts,
            "due_at": _fmt_utc(due_at),
            "owner": owner_val,
            "question": question,
            "demand_quantity": prepared["demand_quantity"],
            "origin": prepared["origin"],
            "link_meta": prepared["link_meta"],
        }

    def open_validation_from_run(
        self,
        run_id: str,
        item_key: str,
        *,
        owner: str,
        question: str,
        due_at: str,
        opened_at: str | None = None,
        kind: str | None = None,
        quote_deadline_hours: int | None = None,
        entry: dict | None = None,
        payer_aliases: tuple[str, ...] | list[str] = (),
        demand_quantity: float | None = None,
    ) -> tuple[dict, bool]:
        """从 W2 运行商机入口打开询价或 Demo 验证任务，完全复用 validation.check_openable 与 validation.open_task。"""

        prepared = self.prepare_validation_from_run(
            run_id, item_key, entry=entry, payer_aliases=payer_aliases
        )
        if demand_quantity is not None:
            prepared["demand_quantity"] = demand_quantity
        open_ts = _fmt_utc(opened_at) if opened_at else utc_now()
        args = self._validation_open_args(
            prepared,
            kind=kind,
            quote_deadline_hours=quote_deadline_hours,
            opened_at=open_ts,
            due_at=due_at,
            owner=owner,
            question=question,
        )
        return self.open_validation_task(**args)

    def open_validation_task(
        self,
        *,
        entry: dict,
        kind: str,
        source: str,
        data_class: str,
        scope_key: str,
        payer_keys: list[str],
        quote_deadline_hours: int,
        model_id: str,
        rule_id: str,
        rule_version: str,
        config_path: str,
        config_version: str,
        inputs_path: str,
        inputs_sha256: str,
        evaluated_at: str,
        opened_at: str,
        due_at: str,
        owner: str,
        question: str,
        demand_quantity=None,
        origin: dict | None = None,
        link_meta: dict | None = None,
    ) -> tuple[dict, bool]:
        """直接调用 validation.open_task，并保存商机关联元数据。"""

        dc = normalize_data_class(data_class)
        with self._conn(autocommit=True) as conn:
            # 判重与建任务同在一个写事务内：并发的同类建任务在写锁上排队，拿到锁时前一个已经提交
            conn.execute("BEGIN IMMEDIATE")
            try:
                task, created = validation.open_task(
                    conn,
                    entry=entry,
                    kind=kind,
                    source=source,
                    data_class=dc,
                    scope_key=scope_key,
                    payer_keys=payer_keys,
                    quote_deadline_hours=quote_deadline_hours,
                    model_id=model_id,
                    rule_id=rule_id,
                    rule_version=rule_version,
                    config_path=config_path,
                    config_version=config_version,
                    inputs_path=inputs_path,
                    inputs_sha256=inputs_sha256,
                    evaluated_at=_fmt_utc(evaluated_at),
                    opened_at=_fmt_utc(opened_at),
                    due_at=_fmt_utc(due_at),
                    owner=owner,
                    question=question,
                    demand_quantity=demand_quantity,
                    origin=origin or {},
                )
                conn.commit()
            except validation.ValidationError as exc:
                raise FollowError(str(exc)) from None
            finally:
                conn.rollback()  # 已提交或原样返回既有任务时无事可回滚；出错时整个事务作废

        if created and link_meta:
            self._save_task_link(task["task_id"], link_meta)
        return self._enrich_task(task), created

    def _save_task_link(self, task_id: int, meta: dict, conn=None) -> None:
        if conn is not None:
            self._insert_task_link(conn, task_id, meta)
            return
        with self._conn() as conn:
            self._insert_task_link(conn, task_id, meta)

    def _insert_task_link(self, conn, task_id: int, meta: dict) -> None:
        conn.execute(
            """
            INSERT OR IGNORE INTO webfollow_task_links (
                task_id, opportunity_key, lead_key, data_class, scout_id, version_id,
                version_tag, run_id, item_key, source_data_class, ingest_channel,
                title, buyer_display, evidence_refs_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                meta["opportunity_key"],
                meta["lead_key"],
                normalize_data_class(meta["data_class"]),
                meta.get("scout_id"),
                meta.get("version_id"),
                meta.get("version_tag"),
                meta.get("run_id"),
                meta.get("item_key"),
                meta.get("source_data_class") or meta["data_class"],
                meta.get("ingest_channel") or "",
                meta.get("title") or "",
                meta.get("buyer_display") or "—",
                json.dumps(meta.get("evidence_refs") or [], ensure_ascii=False),
                utc_now(),
            ),
        )

    def open_validation_task_in_tx(
        self, conn, *, entry: dict, kind: str, source: str, data_class: str, scope_key: str,
        payer_keys: list[str], quote_deadline_hours: int, model_id: str, rule_id: str, rule_version: str,
        config_path: str, config_version: str, inputs_path: str, inputs_sha256: str, evaluated_at: str,
        opened_at: str, due_at: str, owner: str, question: str, demand_quantity=None,
        origin: dict | None = None, link_meta: dict | None = None,
    ) -> tuple[dict, bool]:
        """在调用方已开启的写事务内建任务并保存商机关联：与调用方的其他写入同成同败。

        返回原始任务行（不在持锁期间另开连接做 enrich）。调用方只需开启事务；行工厂在这里补齐。
        """

        conn.row_factory = sqlite3.Row
        try:
            task, created = validation.open_task(
                conn, entry=entry, kind=kind, source=source, data_class=normalize_data_class(data_class),
                scope_key=scope_key,
                payer_keys=payer_keys, quote_deadline_hours=quote_deadline_hours,
                model_id=model_id, rule_id=rule_id, rule_version=rule_version, config_path=config_path,
                config_version=config_version, inputs_path=inputs_path, inputs_sha256=inputs_sha256,
                evaluated_at=_fmt_utc(evaluated_at), opened_at=_fmt_utc(opened_at), due_at=_fmt_utc(due_at),
                owner=owner, question=question, demand_quantity=demand_quantity, origin=origin or {},
            )
        except validation.ValidationError as exc:
            raise FollowError(str(exc)) from None
        if created and link_meta:
            self._save_task_link(task["task_id"], link_meta, conn=conn)
        return task, created

    def _get_task_link(self, task_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM webfollow_task_links WHERE task_id = ?", (task_id,)
            ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["evidence_refs"] = json.loads(d["evidence_refs_json"])
        return d

    def _enrich_task(self, task: dict) -> dict:
        out = dict(task)
        out["kind_label"] = validation.KIND_LABELS.get(task["kind"], task["kind"])
        out["outcome_label"] = validation.OUTCOME_LABELS.get(task["outcome"], task["outcome"])
        out["data_class_label"] = DATA_CLASS_LABELS.get(task["data_class"], task["data_class"])
        try:
            out["payer_keys_list"] = json.loads(task["payer_keys"])
        except (TypeError, ValueError):
            out["payer_keys_list"] = []
        try:
            out["origin_obj"] = json.loads(task["origin"])
        except (TypeError, ValueError):
            out["origin_obj"] = {}
        link = self._get_task_link(task["task_id"])
        out["link"] = link
        if link:
            out["opportunity_key"] = link["opportunity_key"]
            out["lead_key"] = link["lead_key"]
            out["source_data_class"] = link["source_data_class"]
            out["source_data_class_label"] = SOURCE_DATA_CLASS_LABELS.get(
                link["source_data_class"], link["source_data_class"]
            )
        else:
            out["opportunity_key"] = out["origin_obj"].get("opportunity_key") or task["scope_key"]
            out["lead_key"] = out["origin_obj"].get("lead_key") or task["scope_key"]
            out["source_data_class"] = out["origin_obj"].get("source_data_class") or task["data_class"]
            out["source_data_class_label"] = SOURCE_DATA_CLASS_LABELS.get(
                out["source_data_class"], out["source_data_class"]
            )
        return out

    def save_demo_artifact(self, filename: str, content_bytes: bytes, *, task_id: int | None = None) -> str:
        """将运营上传或创建的 Demo 预览文件安全保存在受控目录内，返回绝对路径供 demo 事件引用。"""

        cleaned = (filename or "").strip()
        if not SAFE_FILENAME_RE.fullmatch(cleaned):
            raise FollowError(
                f"Demo 文件名不合法（{cleaned!r}）：仅允许字母、数字、点、下划线与短横线"
            )
        if not content_bytes:
            raise FollowError("Demo 文件内容不能为空")
        if len(content_bytes) > 5 * 1024 * 1024:
            raise FollowError("Demo 文件超过 5 MB 上限")
        self.demos_dir.mkdir(parents=True, exist_ok=True)
        prefix = f"t{task_id}-" if task_id is not None else ""
        digest = hashlib.sha256(content_bytes).hexdigest()[:10]
        target = _inside(self.demos_dir / f"{prefix}{digest}-{cleaned}", self.demo_roots)
        if not target.exists():
            target.write_bytes(content_bytes)
        return str(target)

    def _resolve_demo_path(self, raw_file: str) -> Path:
        p = Path(raw_file)
        if not p.is_absolute():
            p = self.project_dir / p
        return _inside(p, self.demo_roots)

    def _prepare_validation_event(
        self,
        task_id: int,
        raw_event: dict,
        *,
        recorded_at: str | None = None,
    ) -> tuple[dict, str]:
        """记录事件前的准备（不写库）：补 data_class 与 event_id、把 Demo 文件限定在受控目录、
        按 validation.parse_event 校验；返回规范化事件与记录时刻。"""
        if not isinstance(raw_event, dict):
            raise FollowError("事件内容必须为 JSON 对象")
        prepared = dict(raw_event)
        if "data_class" not in prepared or not prepared["data_class"]:
            task = self.get_task(task_id)
            prepared["data_class"] = task["data_class"]
        if not prepared.get("event_id"):
            prepared["event_id"] = new_id("evt")

        if prepared.get("type") == "demo" and isinstance(prepared.get("file"), str):
            # 防止 Web 端读取受控目录之外的任意本机文件
            resolved = self._resolve_demo_path(prepared["file"])
            prepared["file"] = str(resolved)

        try:
            event = validation.parse_event(prepared, f"task#{task_id}")
        except validation.ValidationError as exc:
            raise FollowError(str(exc)) from None

        rec_at = _fmt_utc(recorded_at) if recorded_at else utc_now()
        return event, rec_at

    def record_validation_event(
        self,
        task_id: int,
        raw_event: dict,
        *,
        recorded_at: str | None = None,
    ) -> dict:
        """校验并记录一条验证事件，严格复用 validation.parse_event 与 validation.record_event。"""
        event, rec_at = self._prepare_validation_event(task_id, raw_event, recorded_at=recorded_at)
        with self._conn(autocommit=True) as conn:
            try:
                res = validation.record_event(conn, task_id=task_id, event=event, recorded_at=rec_at)
            except validation.ValidationError as exc:
                raise FollowError(str(exc)) from None
        return {**res, "event_id": event["event_id"], "type": event["type"]}

    def record_validation_event_in_tx(
        self,
        conn,
        task_id: int,
        raw_event: dict,
        *,
        recorded_at: str | None = None,
    ) -> dict:
        """在调用方已开启的写事务内记录事件：与调用方的其他写入（版本核对、动作登记）同成同败。

        校验与去重仍由 validation.record_event 完成（加入调用方事务，不自行提交或回滚）。
        调用方只需开启事务；行工厂在这里补齐。
        """
        conn.row_factory = sqlite3.Row
        event, rec_at = self._prepare_validation_event(task_id, raw_event, recorded_at=recorded_at)
        try:
            res = validation.record_event(conn, task_id=task_id, event=event, recorded_at=rec_at)
        except validation.ValidationError as exc:
            raise FollowError(str(exc)) from None
        return {**res, "event_id": event["event_id"], "type": event["type"]}

    def get_task(self, task_id: int) -> dict:
        with self._conn() as conn:
            try:
                task = validation.get_task(conn, int(task_id))
            except validation.ValidationError as exc:
                raise FollowError(str(exc)) from None
        return self._enrich_task(task)

    def get_task_detail(self, task_id: int, *, reference_at: str | None = None) -> dict:
        ref = _fmt_utc(reference_at) if reference_at else utc_now()
        with self._conn() as conn:
            try:
                task = validation.get_task(conn, int(task_id))
            except validation.ValidationError as exc:
                raise FollowError(str(exc)) from None
            events = validation.task_events(conn, task["task_id"])
        derived = validation.derive(task, events, reference_at=ref)
        # 复检 demo 文件须在受控目录内
        demo_events = []
        for ev in events:
            if ev["type"] == "demo":
                try:
                    self._resolve_demo_path(ev["file"])
                    demo_events.append(validation.demo_file_state(ev, root=str(self.project_dir)))
                except FollowError as exc:
                    demo_events.append(
                        {
                            "event_id": ev["event_id"],
                            "file": ev["file"],
                            "title": ev["title"],
                            "recorded_at": ev["at"],
                            "file_sha256": ev.get("file_sha256"),
                            "openable": False,
                            "problem": str(exc),
                        }
                    )
        return {
            "task": self._enrich_task(task),
            "events": events,
            "derived": derived,
            "demos": demo_events,
            "reference_at": ref,
        }

    def get_demo_content(self, task_id: int, event_id: str) -> dict:
        detail = self.get_task_detail(task_id)
        for d in detail["demos"]:
            if d["event_id"] == event_id:
                return d
        raise FollowError(f"任务 #{task_id} 中找不到 Demo 事件 {event_id}")

    def list_tasks(
        self,
        *,
        status: str = "all",
        data_class: str | None = None,
        opportunity_key: str | None = None,
        lead_key: str | None = None,
    ) -> list[dict]:
        with self._conn() as conn:
            tasks = validation.list_tasks(conn, status=status)
        out = []
        for t in tasks:
            if data_class is not None and t["data_class"] != normalize_data_class(data_class):
                continue
            enriched = self._enrich_task(t)
            if opportunity_key is not None and enriched["opportunity_key"] != opportunity_key:
                continue
            if lead_key is not None and enriched["lead_key"] != lead_key:
                continue
            out.append(enriched)
        return out

    def get_opportunity_validation(
        self,
        opportunity_key: str,
        *,
        data_class: str,
        reference_at: str | None = None,
        lead_key: str | None = None,
    ) -> dict:
        """按 reference_at 精确聚合当时可见的验证任务与事件状态（防 W5 昨日实施借用之后才获推进）。"""

        dc = normalize_data_class(data_class)
        ref = _fmt_utc(reference_at) if reference_at else utc_now()
        ref_dt = _parse_utc(ref)
        merge_groups = self.list_merge_groups()

        with self._conn() as conn:
            all_tasks = validation.list_tasks(conn, status="all")
            matched = []
            for t in all_tasks:
                if t["data_class"] != dc:
                    continue
                if _parse_utc(t["opened_at"]) > ref_dt:
                    continue
                enriched = self._enrich_task(t)
                keys = _lead_keys_for_task(t, merge_groups)
                if (
                    enriched["opportunity_key"] == opportunity_key
                    or (lead_key is not None and (enriched["lead_key"] == lead_key or lead_key in keys))
                    or t["scope_key"] == opportunity_key
                ):
                    all_events = validation.task_events(conn, t["task_id"])
                    task_as_of, vis_events, derived = _derive_task_at(t, all_events, ref)
                    enriched_as_of = dict(
                        enriched,
                        status=task_as_of["status"],
                        outcome=task_as_of["outcome"],
                        outcome_label=validation.OUTCOME_LABELS.get(task_as_of["outcome"], task_as_of["outcome"]),
                        quote_deadline_at=task_as_of["quote_deadline_at"],
                        closed_at=task_as_of["closed_at"],
                        closing_event_id=task_as_of["closing_event_id"],
                    )
                    matched.append({"task": enriched_as_of, "events": vis_events, "derived": derived})

        confirmed_evidence = None
        validated_evidence = None
        for entry in matched:
            d = entry["derived"]
            if d["confirmation"] is not None and confirmed_evidence is None:
                confirmed_evidence = {
                    "task_id": entry["task"]["task_id"],
                    "event_id": d["confirmation"]["event_id"],
                    "at": d["confirmation"]["at"],
                    "organization": d["confirmation"]["organization"],
                    "spec": d["confirmation"]["spec"],
                    "quantity": d["confirmation"]["quantity"],
                    "evidence_ref": d["confirmation"]["evidence_ref"],
                }
            if d["advancement"] is not None:
                adv = d["advancement"]
                quote = next(
                    (q for q in d["quotes"] if q["event_id"] == adv["quote_event_id"] and q["valid"]),
                    None,
                )
                if quote is not None:
                    on_time = bool(quote["on_time"]) and bool(d["advancement_on_time"])
                    candidate_val = {
                        "task_id": entry["task"]["task_id"],
                        "quote_event_id": quote["event_id"],
                        "quote_at": quote["at"],
                        "quote_evidence_ref": quote["evidence_ref"],
                        "advance_event_id": adv["event_id"],
                        "advance_at": adv["at"],
                        "advance_action": adv["action"],
                        "advance_action_label": validation.ACTION_LABELS.get(adv["action"], adv["action"]),
                        "advance_evidence_ref": adv["evidence_ref"],
                        "quote_deadline_at": d["quote_deadline_at"],
                        "on_time": on_time,
                        "late_advance": not on_time,
                    }
                    if validated_evidence is None or (candidate_val["on_time"] and not validated_evidence["on_time"]):
                        validated_evidence = candidate_val

        return {
            "opportunity_key": opportunity_key,
            "data_class": dc,
            "reference_at": ref,
            "tasks": matched,
            "has_confirmed": confirmed_evidence is not None,
            "confirmation": confirmed_evidence,
            "has_validated": validated_evidence is not None,
            "validation_passed": validated_evidence,
        }

    # ---------------------------------------------------------------- W4.2 首页五项指标与下钻

    def _classify_scout_data_class(
        self,
        scout: dict,
        version_map: dict[str, dict],
        source_map: dict[str, dict],
        scout_runs: list[dict],
    ) -> set[str]:
        """判定一个 Scout 归属于 operational 还是 simulated。只认事实，不做推论：

        - 运行记录里登记的 data_class（最主要依据）；
        - 来源登记里明确声明的接入方式：replay_file → simulated、api → operational（这是来源登记事实）。
        operator_file（博主授权输入）的性质只来自运行记录，不读磁盘文件去猜。
        没有任何运行记录、且来源未声明性质的 Scout 不归属任何一类，两个面板都不读取它。
        """

        classes: set[str] = set()
        for r in scout_runs:
            classes.add(normalize_data_class(r["data_class"]))
        for vid in (scout.get("active_version_id"), scout.get("latest_version_id")):
            ver = version_map.get(vid) if vid else None
            src_id = ((ver or {}).get("config") or {}).get("source", {}).get("source_id") if ver else None
            src = source_map.get(src_id) if src_id else None
            if src is None:
                continue
            mode = src.get("access_mode")
            if mode == "replay_file":
                classes.add("simulated")
            elif mode in ("api", "youtube_data_api"):
                classes.add("operational")
        return classes

    def _run_source_allowed(self, run_row: dict, source_map: dict[str, dict]) -> bool:
        """按该次运行登记的用途，复用 W2 现行授权判定 check_source_authorization。

        不只看 usage_policy：授权主体被撤、该 Scout 用途被移出 allowed_purposes，同样不再进入首页读数；
        同一来源下其他合法用途的运行不受影响。
        """

        src = source_map.get(run_row.get("source_id"))
        if src is None:
            return False  # 来源已被删除：无现行授权可核，不再读取
        purpose = ((run_row.get("auth_check") or {}).get("purpose")) or None
        return bool(wb_mod.check_source_authorization(src, purpose)["allowed"])

    def _run_item_first_observed(self, run_row: dict, item: dict) -> str:
        fallback = run_row.get("observed_at") or run_row.get("finished_at") or run_row.get("created_at") or utc_now()
        evidence_keys = run_row.get("evidence_keys") or []
        if run_row.get("connector") != cfg_mod.OPERATOR_CONNECTOR and evidence_keys:
            releases = set(item.get("release_ids") or [])
            matched_times = [
                ev["observed_at"]
                for ev in evidence_keys
                if ev.get("ocid") == item.get("ocid")
                and (not releases or ev.get("release_id") in releases)
                and ev.get("observed_at")
            ]
            if matched_times:
                return min(matched_times, key=_parse_utc)
        return fallback

    def _forwarded_demands(self, data_class: str) -> list[dict]:
        """已转入验证的路径 B 单条需求：按数据性质隔离，且来源现行授权仍允许的才计入商机。"""

        if self.workbench is None:
            return []
        try:
            with self._conn() as conn:
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pathb_demands'"
                ).fetchone()
                if not exists:
                    return []
                rows = conn.execute(
                    "SELECT * FROM pathb_demands WHERE status = 'forwarded' AND data_class = ?",
                    (data_class,),
                ).fetchall()
        except sqlite3.Error:
            return []
        sources = {s["source_id"]: s for s in self.workbench.list_sources()}
        out = []
        for row in rows:
            demand = dict(row)
            try:
                demand["source"] = json.loads(demand.pop("source_json"))
            except (TypeError, ValueError):
                demand["source"] = {}
            try:
                run = self.workbench.get_run(demand["run_id"])
            except Exception:
                continue
            if not self._run_source_allowed(run, sources):
                continue
            out.append(demand)
        return out

    def _whole_discovery_scope(self, discovery: dict) -> tuple[str, list[str], list[list[str]]] | None:
        """一项整份公告发现由它冻结的证据原文确认的 (轮次, 标段, 证据)；确认不了返回 None。

        证据只取这次运行给该条目冻结的公告记录。原文缺失或哈希校验不过时产品不返回原文，这里就确认不了。
        """

        run = self.workbench.get_run(discovery["run_id"])
        item = next((it for it in run.get("items") or [] if it["item_key"] == discovery["item_key"]), None)
        if item is None:
            return None
        rows = self.workbench.get_run_evidence(discovery["run_id"], item_key=discovery["item_key"])
        if not rows:
            return None
        rounds, lots, evidence = set(), set(), []
        for ev in rows:
            parsed = _round_lots_from_raw(ev.get("raw_json"))
            if parsed is None:
                return None
            rounds.add(parsed[0])
            lots.update(parsed[1])
            evidence.append([ev.get("ocid") or "", ev.get("release_id") or "", ev.get("raw_sha256") or ""])
        if len(rounds) != 1:  # 证据跨了轮次：不猜它属于哪一轮
            return None
        round_id = next(iter(rounds))
        known = str(item.get("round_id") or "*").strip() or "*"
        if known not in ("*", round_id):
            return None
        if not lots:  # 没有标段的公告是一条完整需求，没法由标段条目覆盖
            return None
        return round_id, sorted(lots), evidence

    def whole_notice_coverage(self, discoveries_by_lead: dict[str, dict]) -> dict[str, dict]:
        """哪些整份公告条目已被同来源、同公告、同轮次的标段条目确认覆盖（G2 LOT · D3）。

        只认这条整包线索自己的发现和它们冻结的证据原文，不按公告或归并组推断：
        - 轮次取证据原文的 tender.id，全部证据须是同一轮次（整包条目是 ocid|*|*，自身不带轮次）；
        - 标段取证据原文的 tender.lots[].id，每一个都须有同连接器、同轮次的标段线索。
        任何一条不成立就不返回它——无法确认覆盖则不排除。调用方另行确认它没有操作痕迹才不计入统计。
        返回：线索键 → {"round_id", "lot_ids", "cover_by"（覆盖它的标段线索键）,
        "evidence"（[公告编号, 公告记录编号, 原文哈希]）}。
        """

        if self.workbench is None:
            return {}
        covering: dict[tuple[str, str, str, str], str] = {}  # (公告位置, 轮次, 标段, 连接器) → 标段线索键
        for lk, lead in discoveries_by_lead.items():
            try:
                parts = json.loads(lk)
            except (TypeError, ValueError):
                continue
            if not (isinstance(parts, list) and len(parts) == 3 and all(isinstance(part, str) for part in parts)):
                continue
            for discovery in lead["discoveries"]:
                covering.setdefault((parts[0], parts[1], parts[2], discovery["connector"]), lk)

        out: dict[str, dict] = {}
        for lk, lead in discoveries_by_lead.items():
            whole = _whole_notice_parts(lk)
            if whole is None:
                continue
            confirmed = bool(lead["discoveries"])
            rounds, lots, cover_by, evidence = set(), set(), set(), []
            for discovery in lead["discoveries"]:
                try:
                    scope = self._whole_discovery_scope(discovery)
                except Exception:  # noqa: BLE001 - 读不到运行或证据就无法确认
                    scope = None
                if scope is None:
                    confirmed = False
                    break
                rounds.add(scope[0])
                lots.update(scope[1])
                evidence.extend(scope[2])
                for lot in scope[1]:
                    hit = covering.get((whole[0], scope[0], lot, discovery["connector"]))
                    if hit is None:
                        confirmed = False
                        break
                    cover_by.add(hit)
                if not confirmed:
                    break
            if confirmed and len(rounds) == 1:
                out[lk] = {"round_id": next(iter(rounds)), "lot_ids": sorted(lots),
                           "cover_by": sorted(cover_by), "evidence": evidence}
        return out

    def _compute_overview_from_records(
        self,
        *,
        data_class: str,
        as_of: str,
        window_from: str,
        scouts: list[dict],
        active_scout_records: list[dict],
        discoveries_by_lead: dict[str, dict],
        tasks: list[dict],
        events_by_task: dict[int, list[dict]],
        merge_groups: list[list[str]],
        whole_cover: dict[str, dict] | None = None,
        operator_traces_view=None,
    ) -> dict:
        """纯函数内核：给定去重后的发现商机与可见验证记录，计算首页 5 项 KPI 及精确下钻明细。

        整份公告条目与标段条目并存（G2 LOT · D3）：whole_cover 给出已被标段确认覆盖的整包线索。其中没有绑定任务、
        且 operator_traces_view 确认没有操作痕迹的，不计入任何一项统计，另行在 whole_notice_not_counted 里带出；
        有任务或痕迹无法确认的照常计入。任务仍按线索键绑定，不会转到标段条目上。
        """

        as_of_dt = _parse_utc(as_of)
        from_dt = _parse_utc(window_from)

        # 按 lead_key 绑定所有可见验证任务（opened_at <= as_of 且 data_class 一致）
        tasks_by_lead: dict[str, list[dict]] = {}
        aliases = {alias: key for key, lead in discoveries_by_lead.items()
                   for alias in lead.get("creator_aliases", ())}
        for t in tasks:
            if t["data_class"] != data_class:
                continue
            if _parse_utc(t["opened_at"]) > as_of_dt:
                continue
            bound_keys = _lead_keys_for_task(t, merge_groups)
            link_lead = (t.get("link") or {}).get("lead_key")
            if link_lead and link_lead not in bound_keys:
                bound_keys.insert(0, link_lead)
            for lk in bound_keys:
                lk = aliases.get(lk, lk)
                if lk in discoveries_by_lead:
                    tasks_by_lead.setdefault(lk, []).append(t)
                    break

        discovered_rows = []
        effective_rows = []
        validated_rows = []
        whole_not_counted = []

        for lead_key in sorted(discoveries_by_lead):
            lead = discoveries_by_lead[lead_key]
            first_dt = _parse_utc(lead["first_pooled_at"])
            if not (from_dt <= first_dt <= as_of_dt):
                continue

            lead_tasks = tasks_by_lead.get(lead_key, [])
            confirmations = []
            validations = []
            latest_state = "no_task"
            latest_state_label = "未建验证任务"

            for t in lead_tasks:
                tid = t["task_id"]
                _, vis_events, derived = _derive_task_at(t, events_by_task.get(tid, []), as_of)
                latest_state = derived["state"]
                latest_state_label = derived["state_label"]
                conf = derived["confirmation"]
                if conf is not None:
                    confirmations.append(
                        {
                            "task_id": tid,
                            "event_id": conf["event_id"],
                            "at": conf["at"],
                            "organization": conf["organization"],
                            "spec": conf["spec"],
                            "quantity": conf["quantity"],
                            "evidence_ref": conf["evidence_ref"],
                        }
                    )
                adv = derived["advancement"]
                if conf is not None and adv is not None:
                    bound_quote = next(
                        (q for q in derived["quotes"] if q["event_id"] == adv["quote_event_id"] and q["valid"]),
                        None,
                    )
                    if bound_quote is not None:
                        deadline = derived["quote_deadline_at"]
                        on_time = (
                            bool(deadline)
                            and _parse_utc(bound_quote["at"]) <= _parse_utc(deadline)
                            and _parse_utc(adv["at"]) <= _parse_utc(deadline)
                        )
                        validations.append(
                            {
                                "task_id": tid,
                                "quote_event_id": bound_quote["event_id"],
                                "quote_at": bound_quote["at"],
                                "quote_evidence_ref": bound_quote["evidence_ref"],
                                "advance_event_id": adv["event_id"],
                                "advance_at": adv["at"],
                                "advance_action": adv["action"],
                                "advance_action_label": validation.ACTION_LABELS.get(adv["action"], adv["action"]),
                                "advance_evidence_ref": adv["evidence_ref"],
                                "quote_deadline_at": deadline,
                                "on_time": on_time,
                                "late_advance": not on_time,
                            }
                        )

            first_conf = min(confirmations, key=lambda c: _parse_utc(c["at"])) if confirmations else None
            best_val = None
            if validations:
                # 若同需求存在多条推进，优先展示按时推进；同一需求永远只计一次
                best_val = sorted(
                    validations,
                    key=lambda v: (0 if v["on_time"] else 1, _parse_utc(v["advance_at"])),
                )[0]

            row = {
                "lead_key": lead_key,
                "opportunity_key": lead["opportunity_key"],
                "title": lead["title"],
                "buyer": lead["buyer"],
                "first_pooled_at": lead["first_pooled_at"],
                "sources": sorted(lead["sources"]),
                "scout_ids": sorted(lead["scout_ids"]),
                "scout_names": lead["scout_names"],
                "discoveries": lead["discoveries"],
                "discovery_count": len(lead["discoveries"]),
                "primary_run_id": lead["primary_run_id"],
                "primary_item_key": lead["primary_item_key"],
                "task_ids": [t["task_id"] for t in lead_tasks],
                "validation_state": latest_state,
                "validation_state_label": latest_state_label,
                "effective": first_conf is not None,
                "confirmation": first_conf,
                "validated": best_val is not None,
                "validation": best_val,
                "late_advance": bool(best_val and best_val["late_advance"]),
            }
            if lead.get("creator_aliases"):
                row["creator_aliases"] = lead["creator_aliases"]
            cover = whole_cover.get(lead_key) if whole_cover else None
            if cover is not None:
                row["whole_cover"] = cover
            try:
                untraced = (operator_traces_view({**row, "data_class": data_class}) if cover is not None
                            and not lead_tasks and operator_traces_view is not None else None)
            except Exception:  # noqa: BLE001 - 痕迹读不出来就是无法确认，照常计入
                untraced = None
            if untraced is False:
                whole_not_counted.append(row)
                continue
            discovered_rows.append(row)
            if first_conf is not None:
                effective_rows.append(row)
            if best_val is not None:
                validated_rows.append(row)

        drilldown = {
            "total_scouts": scouts,
            "active_scouts": active_scout_records,
            "discovered": discovered_rows,
            "effective": effective_rows,
            "validated": validated_rows,
        }
        stats = {k: len(drilldown[k]) for k in METRIC_KEYS}
        per_scout: dict[str, dict[str, int]] = {}
        for sc in scouts:
            per_scout[sc["scout_id"]] = {"discovered": 0, "effective": 0, "validated": 0}
        for row in discovered_rows:
            for sid in row["scout_ids"]:
                bucket = per_scout.setdefault(sid, {"discovered": 0, "effective": 0, "validated": 0})
                bucket["discovered"] += 1
                if row["effective"]:
                    bucket["effective"] += 1
                if row["validated"]:
                    bucket["validated"] += 1
        return {
            "data_class": data_class,
            "mode": data_class,
            "data_class_label": DATA_CLASS_LABELS[data_class],
            "as_of": as_of,
            "window_from": window_from,
            "stats": stats,
            "per_scout": per_scout,
            "drilldown": drilldown,
            "late_advance_count": sum(1 for r in validated_rows if r["late_advance"]),
            "cross_scout_dedup_count": sum(1 for r in discovered_rows if len(r["scout_ids"]) > 1),
            "whole_notice_not_counted": whole_not_counted,
        }

    def overview_metrics(
        self,
        *,
        data_class: str = "operational",
        as_of: str | None = None,
        window_days: int = DEFAULT_WINDOW_DAYS,
        window_from: str | None = None,
    ) -> dict:
        """首页五项指标与下钻明细：默认近 30 天、跨 Scout 去重、运营与演示严格隔离。"""

        dc = normalize_data_class(data_class)
        if isinstance(window_days, bool) or not isinstance(window_days, int) or not (1 <= window_days <= 3650):
            raise FollowError("window_days 必须为 1–3650 的整数")
        as_of_ts = _fmt_utc(as_of) if as_of else utc_now()
        as_of_dt = _parse_utc(as_of_ts)
        if window_from is not None:
            from_ts = _fmt_utc(window_from)
        else:
            from_ts = ocds.format_utc(as_of_dt - timedelta(days=window_days))
        from_dt = _parse_utc(from_ts)
        if from_dt > as_of_dt:
            raise FollowError("window_from 不能晚于 as_of")

        merge_groups = self.list_merge_groups()
        scouts_in_class: list[dict] = []
        active_scouts_in_class: list[dict] = []
        discoveries_by_lead: dict[str, dict] = {}
        legacy_tasks: list[dict] = []
        legacy_events_by_task: dict[int, list[dict]] = {}

        if self.workbench is not None:
            all_scouts = self.workbench.list_scouts()
            all_sources = {s["source_id"]: s for s in self.workbench.list_sources()}
            all_runs = sorted(self._all_workbench_runs(), key=self._run_sort_key)

            runs_by_scout: dict[str, list[dict]] = {}
            for r in all_runs:
                runs_by_scout.setdefault(r["scout_id"], []).append(r)

            version_map: dict[str, dict] = {}
            for sc in all_scouts:
                for vid in (sc.get("active_version_id"), sc.get("latest_version_id")):
                    if vid and vid not in version_map:
                        try:
                            version_map[vid] = self.workbench.get_version(vid)
                        except Exception:
                            pass

            scout_name_map = {sc["scout_id"]: sc["name"] for sc in all_scouts}
            legacy_maps = self.list_legacy_batch_mappings()

            def run_allowed(r: dict) -> bool:
                return self._run_source_allowed(r, all_sources)

            for sc in all_scouts:
                sid = sc["scout_id"]
                sc_runs = runs_by_scout.get(sid, [])
                classes = self._classify_scout_data_class(sc, version_map, all_sources, sc_runs)
                if dc not in classes:
                    continue
                # 按运行用途复用现行授权判定：授权未通过的运行只保留在 Scout 总数里，不参与活跃与商机读数
                sc_runs = [r for r in sc_runs if run_allowed(r)]

                class_runs = [r for r in sc_runs if normalize_data_class(r["data_class"]) == dc]
                succeeded_in_window = [
                    r
                    for r in class_runs
                    if r["status"] == "succeeded"
                    and from_dt <= _parse_utc(r.get("finished_at") or r.get("observed_at") or r["created_at"]) <= as_of_dt
                ]
                # 历史批次仅在核实 Scout 归属且有可验证成功运行时间落在窗口内时，才计入活跃依据
                verified_legacy = [
                    m
                    for m in legacy_maps
                    if dc == "operational"
                    and m["scout_id"] == sid
                    and m.get("verified_run_at")
                    and from_dt <= _parse_utc(m["verified_run_at"]) <= as_of_dt
                ]
                sc_entry = {
                    "scout_id": sid,
                    "name": sc["name"],
                    "path_type": sc["path_type"],
                    "status": sc["status"],
                    "version_count": sc.get("version_count", 1),
                    "latest_version_tag": (version_map.get(sc.get("latest_version_id") or "") or {}).get("version_tag"),
                    "run_count": len(class_runs),
                    "succeeded_runs_in_window": [
                        {
                            "run_id": r["run_id"],
                            "version_tag": r["version_tag"],
                            "finished_at": r.get("finished_at") or r.get("observed_at") or r["created_at"],
                            "data_class": r["data_class"],
                        }
                        for r in succeeded_in_window
                    ],
                    "verified_legacy_batches": [m["batch_id"] for m in verified_legacy],
                }
                scouts_in_class.append(sc_entry)
                if succeeded_in_window or verified_legacy:
                    active_scouts_in_class.append(sc_entry)

            operator_runs = []
            # 汇总全部成功运行（按时间升序，确保首次入池取最早时刻与原版本）
            for r in all_runs:
                if r["status"] != "succeeded":
                    continue
                if normalize_data_class(r["data_class"]) != dc:
                    continue
                if not run_allowed(r):
                    continue  # 授权未通过的历史成功运行不计入首页发现/有效/通过
                if _is_profile_only_run(r):
                    continue  # 仅命中博主画像的账号（含导出筛选与 YouTube 等 profile_only）：不计入需求商机，也不产生买家确认
                run_ts = r.get("finished_at") or r.get("observed_at") or r["created_at"]
                if _parse_utc(run_ts) > as_of_dt:
                    continue
                if r["connector"] == cfg_mod.OPERATOR_CONNECTOR:
                    operator_runs.append(r)
                for item in r.get("items") or []:
                    if item.get("profile_only"):
                        continue
                    canon = canonical_opportunity(r, item, merge_groups=merge_groups)
                    pooled_at = _fmt_utc(self._run_item_first_observed(r, item))
                    lk = canon["lead_key"]
                    rec = discoveries_by_lead.get(lk)
                    disc = {
                        "scout_id": r["scout_id"],
                        "scout_name": scout_name_map.get(r["scout_id"], r["scout_id"]),
                        "version_id": r["version_id"],
                        "version_tag": r["version_tag"],
                        "run_id": r["run_id"],
                        "item_key": item["item_key"],
                        "source_id": r["source_id"],
                        "connector": r["connector"],
                        "source_data_class": r["data_class"],
                        "ingest_channel": r.get("ingest_channel") or "",
                        "observed_at": pooled_at,
                        "final_outcome": item.get("final_outcome"),
                    }
                    if rec is None:
                        discoveries_by_lead[lk] = {
                            "lead_key": lk,
                            "opportunity_key": canon["opportunity_key"],
                            "title": canon["title"],
                            "buyer": canon["buyer_display"],
                            "first_pooled_at": pooled_at,
                            "sources": {r["connector"]},
                            "scout_ids": {r["scout_id"]},
                            "scout_names": {r["scout_id"]: disc["scout_name"]},
                            "discoveries": [disc],
                            "primary_run_id": r["run_id"],
                            "primary_item_key": item["item_key"],
                        }
                    else:
                        if _parse_utc(pooled_at) < _parse_utc(rec["first_pooled_at"]):
                            rec["first_pooled_at"] = pooled_at
                            rec["primary_run_id"] = r["run_id"]
                            rec["primary_item_key"] = item["item_key"]
                        rec["sources"].add(r["connector"])
                        rec["scout_ids"].add(r["scout_id"])
                        rec["scout_names"][r["scout_id"]] = disc["scout_name"]
                        rec["discoveries"].append(disc)

            # 路径 B 单条需求：只有显式转入验证的需求才算一个商机（每条需求计一次；待核实与归档不计，
            # 原始 YouTube 候选仍是 profile_only，不因同条目产生商机）
            forwarded_keys = set()
            for demand in self._forwarded_demands(dc):
                lk = validation.scope_key("creator", "youtube", demand["creator_key"], demand["demand_id"])
                disc = {
                    "scout_id": demand["scout_id"],
                    "scout_name": scout_name_map.get(demand["scout_id"], demand["scout_id"]),
                    "version_id": "", "version_tag": "", "run_id": demand["run_id"],
                    "item_key": demand["item_key"], "source_id": demand["source"].get("source_id") or "",
                    "connector": demand["source"].get("connector") or cfg_mod.YOUTUBE_PUBLIC_CONNECTOR,
                    "source_data_class": demand["data_class"], "ingest_channel": "",
                    "observed_at": demand["forwarded_at"], "final_outcome": "forwarded_demand",
                }
                if _parse_utc(demand["forwarded_at"]) > as_of_dt:
                    continue
                forwarded_keys.add(lk)
                rec = discoveries_by_lead.get(lk)
                if rec is None:
                    discoveries_by_lead[lk] = {
                        "lead_key": lk,
                        "opportunity_key": demand["opportunity_key"] or lk,
                        "title": demand["title"],
                        "buyer": demand["item_key"],
                        "first_pooled_at": demand["forwarded_at"],
                        "sources": {disc["connector"]},
                        "scout_ids": {demand["scout_id"]},
                        "scout_names": {demand["scout_id"]: disc["scout_name"]},
                        "discoveries": [disc],
                        "primary_run_id": demand["run_id"],
                        "primary_item_key": demand["item_key"],
                    }

            # D2 以需求键为现行引用，保留所有发现和首次入池的归属；不改写原任务或批次。
            if operator_runs and forwarded_keys:
                with self._conn() as conn:
                    aliases = creator_links.aliases(conn, dc, operator_runs, as_of=as_of_dt)
                for old, current in aliases.items():
                    if current not in forwarded_keys or old not in discoveries_by_lead or old in forwarded_keys:
                        continue
                    target = discoveries_by_lead[current]
                    original = discoveries_by_lead.pop(old)
                    target.setdefault("creator_aliases", []).append(old)
                    for field in ("sources", "scout_ids", "scout_names"):
                        target[field].update(original[field])
                    target["discoveries"].extend(original["discoveries"])
                    target["discoveries"].sort(key=lambda d: _parse_utc(d["observed_at"]))
                    if _parse_utc(original["first_pooled_at"]) < _parse_utc(target["first_pooled_at"]):
                        for field in ("first_pooled_at", "primary_run_id", "primary_item_key"):
                            target[field] = original[field]

            # 已显式核实映射的历史 W1 批次：仅纳入可核实的冻结成员（未映射历史批次保持独立历史，不乱推归属）
            if dc == "operational" and self.w1_store is not None:
                scout_ids_valid = {sc["scout_id"] for sc in scouts_in_class}
                w1_by_id = {b.id: b for b in self.w1_store.all_batches()}
                legacy_task_seq = -1
                for m in legacy_maps:
                    sid = m["scout_id"]
                    if sid not in scout_ids_valid:
                        continue
                    bid = m["batch_id"]
                    batch = w1_by_id.get(bid)
                    if batch is None:
                        continue
                    rep = batch.report
                    if rep["batch"]["data_class"] != "operational":
                        continue
                    for lead in rep.get("leads") or []:
                        fp = lead.get("first_pooled_at")
                        if not fp or _parse_utc(fp) > as_of_dt:
                            continue
                        lk = lead["lead_key"]
                        ocid = lead.get("ocid") or lk
                        round_id = lead.get("round_id") or "*"
                        lot_id = lead.get("lot_id") or "*"
                        src = lead.get("source") or rep["batch"]["source_connector"]
                        opp_key = f"{src}|{ocid}|{round_id}|{lot_id}"
                        disc = {
                            "scout_id": sid,
                            "scout_name": scout_name_map.get(sid, sid),
                            "version_id": m.get("version_id") or lead.get("config_version") or bid,
                            "version_tag": lead.get("config_version") or bid,
                            "run_id": f"legacy:{bid}",
                            "item_key": f"{ocid}|{round_id}|{lot_id}",
                            "source_id": src,
                            "connector": src,
                            "source_data_class": "operational",
                            "ingest_channel": f"legacy_frozen:{bid}",
                            "observed_at": fp,
                            "final_outcome": "legacy_frozen",
                            "legacy_batch_id": bid,
                        }
                        rec = discoveries_by_lead.get(lk)
                        if rec is None:
                            discoveries_by_lead[lk] = {
                                "lead_key": lk,
                                "opportunity_key": opp_key,
                                "title": f"[{bid}] {ocid} / {lot_id}",
                                "buyer": "见冻结批次原文",
                                "first_pooled_at": fp,
                                "sources": {src},
                                "scout_ids": {sid},
                                "scout_names": {sid: disc["scout_name"]},
                                "discoveries": [disc],
                                "primary_run_id": f"legacy:{bid}",
                                "primary_item_key": f"{ocid}|{round_id}|{lot_id}",
                                "legacy_batch_id": bid,
                            }
                        else:
                            if _parse_utc(fp) < _parse_utc(rec["first_pooled_at"]):
                                rec["first_pooled_at"] = fp
                            rec["sources"].add(src)
                            rec["scout_ids"].add(sid)
                            rec["scout_names"][sid] = disc["scout_name"]
                            rec["discoveries"].append(disc)

                    # 若该已映射冻结快照内带有运营验证任务/事件，用独立负 ID 纳入只读推导，不写库
                    snap_bundle = (batch.snapshot or {}).get("bundle") or {}
                    snap_events_by_tid: dict[int, list[dict]] = {}
                    for tid_orig, seq, rec_at, ev_obj in snap_bundle.get("events") or []:
                        snap_events_by_tid.setdefault(tid_orig, []).append(
                            dict(ev_obj, _seq=seq, _recorded_at=rec_at)
                        )
                    for stask in snap_bundle.get("tasks") or []:
                        if stask.get("data_class") != "operational":
                            continue
                        synth_id = legacy_task_seq
                        legacy_task_seq -= 1
                        copied_task = dict(stask, task_id=synth_id)
                        legacy_tasks.append(copied_task)
                        legacy_events_by_task[synth_id] = snap_events_by_tid.get(stask["task_id"], [])

        with self._conn() as conn:
            raw_tasks = validation.list_tasks(conn, status="all")
            tasks = [self._enrich_task(t) for t in raw_tasks if t["data_class"] == dc]
            events_by_task = {t["task_id"]: validation.task_events(conn, t["task_id"]) for t in tasks}

        tasks.extend(legacy_tasks)
        events_by_task.update(legacy_events_by_task)

        result = self._compute_overview_from_records(
            data_class=dc,
            as_of=as_of_ts,
            window_from=from_ts,
            scouts=scouts_in_class,
            active_scout_records=active_scouts_in_class,
            discoveries_by_lead=discoveries_by_lead,
            tasks=tasks,
            events_by_task=events_by_task,
            merge_groups=merge_groups,
            whole_cover=self.whole_notice_coverage(discoveries_by_lead),
            operator_traces_view=self.operator_traces_view,
        )
        result["window_days"] = window_days
        result["drilldowns"] = {
            k: f"/overview/drilldown/{k}?mode={dc}&window_days={window_days}&as_of={as_of_ts}"
            for k in METRIC_KEYS
        }
        return result

    # ---------------------------------------------------------------- W4.2 批次复盘（复用 metrics.py）

    def batch_review_frozen(self, batch_id: str) -> dict:
        """只读复用 W1 冻结批次（ops-001 / ops-002 / web-demo），沿用 metrics.load_snapshot 复算。"""

        if self.w1_store is None:
            raise FollowError("未绑定 W1 只读数据层，无法读取冻结历史批次")
        try:
            batch = self.w1_store.batch(batch_id)
        except webstore.WebStoreError as exc:
            raise FollowError(str(exc)) from None
        report = batch.report
        return {
            "kind": "frozen_w1",
            "batch_id": batch.id,
            "title": batch.spec["title"],
            "member": batch.spec["member"],
            "mode": self.w1_store.mode,
            "mode_label": self.w1_store.mode_label,
            "data_class": report["batch"]["data_class"],
            "snapshot_difference": batch.difference,
            "report": report,
        }

    def list_frozen_batches(self) -> list[dict]:
        if self.w1_store is None:
            return []
        out = []
        for b in self.w1_store.all_batches():
            out.append(
                {
                    "batch_id": b.id,
                    "title": b.spec["title"],
                    "member": b.spec["member"],
                    "mode": self.w1_store.mode,
                    "mode_label": self.w1_store.mode_label,
                    "leads": b.report["counts"]["leads"],
                    "confirmation": b.report["confirmation"],
                    "quote": b.report["quote"],
                    "difference": b.difference,
                }
            )
        return out

    def _evaluate_multi_cohort_creator(
        self,
        *,
        creator_lead_entries: dict[str, dict],
        bundle: dict,
        observation_hours: int,
        quote_hours: int,
        pooled_from: str,
        pooled_to: str,
        source_filter: str | None,
        config_version_filter: str | None,
    ) -> dict:
        """多版本/多运行博主批次复算：每条候选按其自身首次观察时刻与原配置版本独立评估，复用 metrics._evaluate_lead。"""

        if isinstance(observation_hours, bool) or not isinstance(observation_hours, int) or not (
            metrics.OBSERVATION_HOURS_RANGE[0] <= observation_hours <= metrics.OBSERVATION_HOURS_RANGE[1]
        ):
            raise FollowError(
                f"observation_hours 应为 {metrics.OBSERVATION_HOURS_RANGE[0]}–{metrics.OBSERVATION_HOURS_RANGE[1]} 的整数"
            )
        if isinstance(quote_hours, bool) or not isinstance(quote_hours, int) or not (1 <= quote_hours <= 24 * 365):
            raise FollowError("quote_hours 应为 1–8760 的整数")
        try:
            pf_str = ocds.format_utc(rules.parse_evaluated_at(pooled_from))
            pt_str = ocds.format_utc(rules.parse_evaluated_at(pooled_to))
        except ValueError as exc:
            raise FollowError(f"pooled_from / pooled_to {exc}") from None
        from_dt, to_dt = _parse_utc(pf_str), _parse_utc(pt_str)
        if from_dt > to_dt:
            raise FollowError("pooled_from 不应晚于 pooled_to")
        cutoff_dt = _parse_utc(bundle["cutoff"])

        leads: dict[str, dict] = {}
        for lk, info in creator_lead_entries.items():
            cand = info["candidate"]
            cr = cand["creator"]
            signals = (cand.get("demand") or {}).get("audience_signals") or []
            business_at = (
                ocds.format_utc(
                    min(creator_mod.parse_signal_time(s["observed_at"], "demand.audience_signals") for s in signals)
                )
                if signals
                else None
            )
            leads[lk] = {
                "lead_key": lk,
                "candidate_ids": [cand["candidate_id"]],
                "tasks": [],
                "aliases": [],
                "ocid": None,
                "round_id": cr["creator_id"],
                "lot_id": cand["candidate_id"],
                "lot_verified": True,
                "evidence_count": 0,
                "evidence_sha256": None,
                "ocids": [],
                "source": info["source"],
                "config_version": info["config_version"],
                "first_pooled_at": info["first_pooled_at"],
                "business_at": business_at,
            }

        events_by_task: dict[int, list[dict]] = {}
        for task_id, _seq, _recorded_at, event in bundle["events"]:
            events_by_task.setdefault(task_id, []).append(
                dict(event, _seq=_seq, _recorded_at=_recorded_at, _task_id=task_id)
            )
        unbound = []
        for task in bundle["tasks"]:
            keys = metrics._task_lead_keys(task, bundle["merge"]) or []
            lead = next((leads[k] for k in keys if k in leads), None)
            if lead is None:
                unbound.append(
                    {
                        "task_id": task["task_id"],
                        "candidate_id": task["candidate_id"],
                        "scope_key": task["scope_key"],
                    }
                )
                continue
            lead["tasks"].append(task)

        filtered = {"outside_window": 0, "source": 0, "config_version": 0}
        rows = []
        for key in sorted(leads):
            lead = leads[key]
            if not (from_dt <= _parse_utc(lead["first_pooled_at"]) <= to_dt):
                filtered["outside_window"] += 1
            elif source_filter is not None and lead["source"] != source_filter:
                filtered["source"] += 1
            elif config_version_filter is not None and lead["config_version"] != config_version_filter:
                filtered["config_version"] += 1
            else:
                rows.append(
                    metrics._evaluate_lead(lead, events_by_task, cutoff_dt, observation_hours, quote_hours)
                )

        total = metrics._empty_counts()
        by_source: dict[str, dict] = {}
        by_version: dict[str, dict] = {}
        for row in rows:
            metrics._tally(total, row)
            metrics._tally(by_source.setdefault(row["source"], metrics._empty_counts()), row)
            metrics._tally(by_version.setdefault(row["config_version"], metrics._empty_counts()), row)

        batch = {
            "config_path": bundle["config"]["path"],
            "config_version": bundle["config"]["version"],
            "source_connector": bundle["config"]["connector"],
            "model_id": bundle["config"]["model_id"],
            "data_class": bundle["data_class"],
            "observation_hours": observation_hours,
            "quote_hours": quote_hours,
            "cutoff": bundle["cutoff"],
            "pooled_at": None,
            "pooled_from": pf_str,
            "pooled_to": pt_str,
            "source_filter": source_filter,
            "config_version_filter": config_version_filter,
            "inputs_path": bundle["inputs"]["path"],
            "inputs_sha256": bundle["inputs"]["sha256"],
            "merge_path": bundle["merge_path"],
            "merge_sha256": metrics.fingerprint(bundle["merge"]),
            "evidence_list_path": None,
            "evidence_list_sha256": None,
        }
        batch["sha256"] = metrics.fingerprint(batch)
        return {
            "batch": batch,
            "pooled_range": {
                "first": min((r["first_pooled_at"] for r in rows), default=None),
                "last": max((r["first_pooled_at"] for r in rows), default=None),
            },
            "pool": None,
            "evidence_binding": None,
            "counts": {
                **{k: v for k, v in total.items() if k not in metrics.BUCKETS},
                "events_visible": sum(len(v) for v in events_by_task.values()),
                "tasks": len(bundle["tasks"]),
                "excluded_candidates": 0,
                "excluded_tasks_other_data_class": bundle["tasks_other_data_class"],
                "excluded_tasks_unbound": len(unbound),
                "excluded_tasks_opened_after_cutoff": bundle.get("tasks_opened_after_cutoff", 0),
                **filtered,
            },
            "confirmation": metrics._rate_block(total["confirmed"], total["matured"]),
            "contacted_confirmation": metrics._rate_block(total["contacted_confirmed"], total["contacted"]),
            "quote": {
                **metrics._rate_block(total["success"], total["quote_denominator"]),
                "buckets": {b: total[b] for b in metrics.BUCKETS},
                "immature": total["quote_immature"],
            },
            "by_source": [{"source": s, **metrics._summary(c)} for s, c in sorted(by_source.items())],
            "by_config_version": [{"config_version": v, **metrics._summary(c)} for v, c in sorted(by_version.items())],
            "leads": rows,
            "excluded": {"candidates": [], "tasks_unbound": unbound},
            "events_sha256": metrics.fingerprint(bundle["events"]),
        }

    def batch_review_workbench(
        self,
        *,
        data_class: str,
        observation_hours: int,
        quote_hours: int,
        cutoff: str,
        pooled_from: str,
        pooled_to: str,
        run_ids: list[str] | None = None,
        path_type: str | None = None,
        source_filter: str | None = None,
        config_version_filter: str | None = None,
        merge_groups: list[list[str]] | None = None,
        save_title: str | None = None,
    ) -> dict:
        """将工作台成功运行与验证记录组装为标准清单，严格按最早首次观察与原版本复算两项核心比率。"""

        if self.workbench is None:
            raise FollowError("未绑定 WorkbenchStore，无法复算工作台批次")
        dc = normalize_data_class(data_class)
        cutoff_ts = _fmt_utc(cutoff)
        cutoff_dt = _parse_utc(cutoff_ts)
        mg = merge_groups if merge_groups is not None else self.list_merge_groups()

        # 不截断全部运行，并按观察时间升序排列，防止最新重跑抢占最早入池时间与原配置版本
        all_runs = sorted(self._all_workbench_runs(), key=self._run_sort_key)
        selected_runs = []
        for r in all_runs:
            if r["status"] != "succeeded":
                continue
            if _is_profile_only_run(r):
                continue  # 仅命中博主画像的账号（含导出筛选与 YouTube 等 profile_only）不是需求商机，不进入批次复盘与两个指标
            if normalize_data_class(r["data_class"]) != dc:
                continue
            if run_ids is not None and r["run_id"] not in run_ids:
                continue
            if path_type is not None:
                is_cr = r["connector"] == cfg_mod.OPERATOR_CONNECTOR
                if path_type == "creator" and not is_cr:
                    continue
                if path_type == "procurement" and is_cr:
                    continue
            selected_runs.append(r)

        evidence_seen: dict[tuple[str, str, str], tuple[tuple[datetime, str, str], list]] = {}
        candidates: list[dict] = []
        seen_cands: set[tuple[str, str, str]] = set()
        creator_lead_entries: dict[str, dict] = {}
        has_procurement = False
        has_creator = False

        for r in selected_runs:
            is_cr = r["connector"] == cfg_mod.OPERATOR_CONNECTOR
            if is_cr:
                has_creator = True
                run_obs = _fmt_utc(r.get("observed_at") or r.get("finished_at") or r["created_at"])
                if _parse_utc(run_obs) > cutoff_dt:
                    continue
                for item in r.get("items") or []:
                    if item.get("profile_only"):
                        continue
                    # 由 loader 按条目自己读冻结证据：读取异常即缺项并跳过，不按原 SHA 回退
                    cand, _ = self._load_creator_candidate_for_run(r, item["item_key"])
                    if cand is None:
                        continue
                    cr_info = cand["creator"]
                    lk = validation.scope_key("creator", cr_info["platform"], cr_info["creator_id"], cand["candidate_id"])
                    prev = creator_lead_entries.get(lk)
                    cand_order = (_parse_utc(run_obs), r["version_tag"], r["run_id"])
                    if prev is None or cand_order < prev["order"]:
                        creator_lead_entries[lk] = {
                            "order": cand_order,
                            "candidate": cand,
                            "first_pooled_at": run_obs,
                            "config_version": r["version_tag"],
                            "source": r["connector"],
                        }
                continue

            has_procurement = True
            ev_rows = self.workbench.get_run_evidence(r["run_id"])
            for ev in ev_rows:
                pool_obs, pool_ver = self._pool_evidence_origin(
                    r.get("pool_db_path"), ev["source"], ev["ocid"], ev["release_id"]
                )
                obs_at = pool_obs or ev.get("observed_at") or r.get("observed_at") or r["created_at"]
                cfg_ver = pool_ver or r["version_tag"]
                rel_date = ev.get("release_date") or obs_at
                if _parse_utc(obs_at) > cutoff_dt or _parse_utc(rel_date) > cutoff_dt:
                    continue
                ident = (ev["source"], ev["ocid"], ev["release_id"])
                ev_order = (_parse_utc(obs_at), cfg_ver, r["run_id"])
                prev_entry = evidence_seen.get(ident)
                if prev_entry is not None and prev_entry[0] <= ev_order:
                    continue
                raw_json = ev.get("raw_json")
                tender_id = ""
                if isinstance(raw_json, str) and raw_json.strip():
                    try:
                        tender_id = str(json.loads(raw_json).get("tender", {}).get("id") or "")
                    except ValueError:
                        tender_id = ""
                evidence_seen[ident] = (
                    ev_order,
                    [
                        ev["source"],
                        ev["ocid"],
                        ev["release_id"],
                        _fmt_utc(rel_date),
                        _fmt_utc(obs_at),
                        cfg_ver,
                        tender_id,
                        ev.get("raw_sha256") or "",
                        _lot_ids_from_raw(raw_json),
                    ],
                )
            for item in r.get("items") or []:
                if item.get("profile_only"):
                    continue
                c_key = (item["ocid"], item.get("round_id") or "*", item.get("lot_id") or "*")
                if c_key not in seen_cands:
                    seen_cands.add(c_key)
                    candidates.append(
                        {
                            "candidate_id": item["item_key"],
                            "ocid": item["ocid"],
                            "round_id": item.get("round_id") or "*",
                            "lot_id": item.get("lot_id") or "*",
                        }
                    )

        if has_procurement and has_creator:
            raise FollowError("同一批次复算请分开选择采购（A）或博主（B）运行，不要混在单次 metrics 批次内")

        with self._conn() as conn:
            raw_tasks = validation.list_tasks(conn, status="all")
            tasks_list, events_list = [], []
            other_tasks, late_tasks = 0, 0
            for t in raw_tasks:
                if t["data_class"] != dc:
                    other_tasks += 1
                    continue
                if _parse_utc(t["opened_at"]) > cutoff_dt:
                    late_tasks += 1
                    continue
                tasks_list.append(dict(t))
                for ev in validation.task_events(conn, t["task_id"]):
                    if _parse_utc(ev["at"]) <= cutoff_dt and _parse_utc(ev["_recorded_at"]) <= cutoff_dt:
                        events_list.append(
                            [
                                t["task_id"],
                                ev["_seq"],
                                ev["_recorded_at"],
                                {k: v for k, v in ev.items() if not k.startswith("_")},
                            ]
                        )

        if has_creator and not has_procurement:
            creator_candidates = [creator_lead_entries[k]["candidate"] for k in sorted(creator_lead_entries)]
            distinct_cohorts = {
                (v["first_pooled_at"], v["config_version"], v["source"]) for v in creator_lead_entries.values()
            }
            single_cohort = len(distinct_cohorts) == 1
            only_pooled_at = next(iter(distinct_cohorts))[0] if single_cohort else None
            only_version = next(iter(distinct_cohorts))[1] if single_cohort else (
                selected_runs[0]["version_tag"] if selected_runs else "workbench"
            )
            bundle = {
                "config": {
                    "path": "workbench:creator",
                    "version": only_version,
                    "connector": cfg_mod.OPERATOR_CONNECTOR,
                    "model_id": f"{creator_mod.MODEL_ID}@{creator_mod.MODEL_VERSION}",
                },
                "data_class": dc,
                "cutoff": cutoff_ts,
                "pooled_at": only_pooled_at,
                "inputs": {
                    "path": "workbench:runs",
                    "data_class": dc,
                    "sha256": metrics.fingerprint(creator_candidates),
                    "candidates": creator_candidates,
                },
                "merge": mg,
                "merge_path": None,
                "evidence": [],
                "tasks": tasks_list,
                "events": events_list,
                "tasks_other_data_class": other_tasks,
                "tasks_opened_after_cutoff": late_tasks,
                "evidence_list": None,
                "evidence_path": None,
                "evidence_list_not_visible": [],
            }
            if single_cohort and only_pooled_at is not None:
                pf_dt = _parse_utc(pooled_from)
                pt_dt = _parse_utc(pooled_to)
                if pf_dt <= _parse_utc(only_pooled_at) <= pt_dt:
                    try:
                        report = metrics.evaluate(
                            bundle,
                            observation_hours=observation_hours,
                            quote_hours=quote_hours,
                            pooled_from=pooled_from,
                            pooled_to=pooled_to,
                            source=source_filter or None,
                            config_version=config_version_filter or None,
                        )
                    except metrics.MetricsError as exc:
                        raise FollowError(str(exc)) from None
                else:
                    report = self._evaluate_multi_cohort_creator(
                        creator_lead_entries=creator_lead_entries,
                        bundle=bundle,
                        observation_hours=observation_hours,
                        quote_hours=quote_hours,
                        pooled_from=pooled_from,
                        pooled_to=pooled_to,
                        source_filter=source_filter or None,
                        config_version_filter=config_version_filter or None,
                    )
            else:
                report = self._evaluate_multi_cohort_creator(
                    creator_lead_entries=creator_lead_entries,
                    bundle=bundle,
                    observation_hours=observation_hours,
                    quote_hours=quote_hours,
                    pooled_from=pooled_from,
                    pooled_to=pooled_to,
                    source_filter=source_filter or None,
                    config_version_filter=config_version_filter or None,
                )
        else:
            ev_list = sorted((entry[1] for entry in evidence_seen.values()), key=lambda x: (x[0], x[1], x[2]))
            bundle = {
                "config": {
                    "path": "workbench:procurement",
                    "version": selected_runs[0]["version_tag"] if selected_runs else "workbench",
                    "connector": selected_runs[0]["connector"] if selected_runs else "find_tender",
                    "model_id": f"{ranking.MODEL_ID}@{ranking.MODEL_VERSION}",
                },
                "data_class": dc,
                "cutoff": cutoff_ts,
                "pooled_at": None,
                "inputs": {
                    "path": "workbench:runs",
                    "data_class": dc,
                    "sha256": metrics.fingerprint(candidates),
                    "candidates": candidates,
                },
                "merge": mg,
                "merge_path": None,
                "evidence": ev_list,
                "tasks": tasks_list,
                "events": events_list,
                "tasks_other_data_class": other_tasks,
                "tasks_opened_after_cutoff": late_tasks,
                "evidence_list": (
                    {
                        "data_class": dc,
                        "evidence": [[r[0], r[1], r[2], r[7]] for r in ev_list],
                    }
                    if dc == "operational"
                    else None
                ),
                "evidence_path": "workbench:frozen_evidence_keys" if dc == "operational" else None,
                "evidence_list_not_visible": [],
            }
            try:
                report = metrics.evaluate(
                    bundle,
                    observation_hours=observation_hours,
                    quote_hours=quote_hours,
                    pooled_from=pooled_from,
                    pooled_to=pooled_to,
                    source=source_filter or None,
                    config_version=config_version_filter or None,
                )
            except metrics.MetricsError as exc:
                raise FollowError(str(exc)) from None

        snapshot_id = None
        if save_title:
            snapshot_id = self._save_batch_snapshot(
                title=save_title,
                data_class=dc,
                kind="workbench_batch",
                bundle=bundle,
                params={
                    "observation_hours": observation_hours,
                    "quote_hours": quote_hours,
                    "pooled_from": pooled_from,
                    "pooled_to": pooled_to,
                    "source_filter": source_filter,
                    "config_version_filter": config_version_filter,
                    "run_ids": run_ids,
                },
                report=report,
            )
        return {
            "kind": "workbench_batch",
            "snapshot_id": snapshot_id,
            "data_class": dc,
            "selected_run_ids": [r["run_id"] for r in selected_runs],
            "report": report,
        }

    def _save_batch_snapshot(
        self,
        *,
        title: str,
        data_class: str,
        kind: str,
        bundle: dict,
        params: dict,
        report: dict,
    ) -> str:
        snap_id = new_id("bsnap")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO webfollow_batch_snapshots (
                    snapshot_id, title, data_class, kind, batch_sha256,
                    bundle_json, params_json, report_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snap_id,
                    title.strip(),
                    data_class,
                    kind,
                    report["batch"]["sha256"],
                    json.dumps(bundle, ensure_ascii=False, sort_keys=True),
                    json.dumps(params, ensure_ascii=False, sort_keys=True),
                    json.dumps(report, ensure_ascii=False, sort_keys=True),
                    utc_now(),
                ),
            )
        return snap_id

    def list_saved_snapshots(self, *, data_class: str | None = None) -> list[dict]:
        with self._conn() as conn:
            if data_class is not None:
                rows = conn.execute(
                    "SELECT * FROM webfollow_batch_snapshots WHERE data_class = ? ORDER BY created_at DESC",
                    (normalize_data_class(data_class),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM webfollow_batch_snapshots ORDER BY created_at DESC"
                ).fetchall()
        out = []
        for r in rows:
            rep = json.loads(r["report_json"])
            out.append(
                {
                    "snapshot_id": r["snapshot_id"],
                    "title": r["title"],
                    "data_class": r["data_class"],
                    "kind": r["kind"],
                    "batch_sha256": r["batch_sha256"],
                    "created_at": r["created_at"],
                    "leads": rep["counts"]["leads"],
                    "confirmation": rep["confirmation"],
                    "quote": rep["quote"],
                }
            )
        return out

    # ---------------------------------------------------------------- A6 合成样例与口径对照

    def batch_review_a6_synthetic(
        self,
        *,
        observation_hours: int = 336,
        quote_hours: int = 72,
        cutoff: str | None = None,
    ) -> dict:
        """在内存中经 validation.open_task/record_event 与 metrics.evaluate 实时生成并复算 A6 合成验收样例。

        严守数据隔离：全部在独立内存 SQLite 中运算，不写入运营库，显式标明 simulated。
        完整覆盖 V1-ACCEPTANCE.md A6 与 W4.2 验收要求：
        - 主样例：100 条去重成熟线索，联系 10 条，确认 5 条 → 5/100、5/10；
          其中 2 条按时有效报价+推进，1 条仅报价，1 条超期推进，1 条无报价 → 限时有效报价率 2/5，超期单列 1。
        - 首页累计 vs 批次冻结对照：同一数据集下，首页「通过验证」计 3 条（含超期推进并标注），
          批次「限时有效报价率」计 2/5，超期推进单列 1。
        - 边缘样例：同需求命中两个 Scout 去重、重复报价不重计、仅供应商报价未确认、零分母（未到期 0/0）。
        """

        pooled_at = "2026-11-01T00:00:00Z"
        cutoff_ts = _fmt_utc(cutoff) if cutoff else "2026-11-25T00:00:00Z"
        open_at = "2026-11-02T00:00:00Z"
        due_at = "2026-11-20T00:00:00Z"

        conn = sqlite3.connect(":memory:", isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            evidence_rows = []
            discoveries_by_lead: dict[str, dict] = {}
            for i in range(1, 101):
                ocid = f"ocds-a6-lead-{i:03d}"
                source = "find_tender" if i <= 70 else "eu_ted_sim"
                rel_id = f"rel-{i:03d}"
                raw_sha = hashlib.sha256(f"{source}:{ocid}:{rel_id}".encode("utf-8")).hexdigest()
                evidence_rows.append(
                    [source, ocid, rel_id, "2026-10-31T12:00:00Z", pooled_at, "a6-sim-v1", "T-1", raw_sha, []]
                )
                lk = json.dumps([ocid, "*"], ensure_ascii=False)
                # 线索 1 同时命中两个 Scout，演示跨 Scout 去重
                disc_list = [
                    {
                        "scout_id": "scout-a6-primary",
                        "scout_name": "A6 合成采购 Scout-1",
                        "version_id": "ver-a6-1",
                        "version_tag": "a6-sim-v1",
                        "run_id": "run-a6-1",
                        "item_key": f"{ocid}|*|*",
                        "source_id": source,
                        "connector": source,
                        "source_data_class": "simulated",
                        "ingest_channel": "synthetic_a6",
                        "observed_at": pooled_at,
                        "final_outcome": "pass",
                    }
                ]
                scout_ids = {"scout-a6-primary"}
                scout_names = {"scout-a6-primary": "A6 合成采购 Scout-1"}
                if i == 1:
                    disc_list.append(
                        {
                            "scout_id": "scout-a6-secondary",
                            "scout_name": "A6 合成采购 Scout-2",
                            "version_id": "ver-a6-2",
                            "version_tag": "a6-sim-v2",
                            "run_id": "run-a6-2",
                            "item_key": f"{ocid}|*|*",
                            "source_id": source,
                            "connector": source,
                            "source_data_class": "simulated",
                            "ingest_channel": "synthetic_a6",
                            "observed_at": "2026-11-01T06:00:00Z",
                            "final_outcome": "pass",
                        }
                    )
                    scout_ids.add("scout-a6-secondary")
                    scout_names["scout-a6-secondary"] = "A6 合成采购 Scout-2"
                discoveries_by_lead[lk] = {
                    "lead_key": lk,
                    "opportunity_key": f"tender:{ocid}:*:*",
                    "title": f"A6 合成需求 #{i:03d}",
                    "buyer": f"Buyer-{i:03d} Ltd",
                    "first_pooled_at": pooled_at,
                    "sources": {source},
                    "scout_ids": scout_ids,
                    "scout_names": scout_names,
                    "discoveries": disc_list,
                    "primary_run_id": "run-a6-1",
                    "primary_item_key": f"{ocid}|*|*",
                }

            def open_a6_task(idx: int) -> dict:
                ocid = f"ocds-a6-lead-{idx:03d}"
                source = "find_tender" if idx <= 70 else "eu_ted_sim"
                buyer = f"Buyer-{idx:03d} Ltd"
                task, _ = validation.open_task(
                    conn,
                    entry={"candidate_id": ocid, "gate": {"status": "pass", "reason": "ok"}, "coarse_pass": True},
                    kind="inquiry",
                    source=source,
                    data_class="simulated",
                    scope_key=validation.scope_key("tender", source, ocid, "*", "*"),
                    payer_keys=validation.payer_keys_for(buyer),
                    quote_deadline_hours=quote_hours,
                    model_id=f"{ranking.MODEL_ID}@{ranking.MODEL_VERSION}",
                    rule_id="tender_deadline",
                    rule_version="1.0.0",
                    config_path="synthetic:a6",
                    config_version="a6-sim-v1",
                    inputs_path="synthetic:a6",
                    inputs_sha256="0" * 64,
                    evaluated_at=open_at,
                    opened_at=open_at,
                    due_at=due_at,
                    owner="ops-a6",
                    question="核实规格、数量与交期",
                    demand_quantity=200.0,
                    origin={"synthetic": "a6", "lead_index": idx},
                )
                return task

            def rec(tid: int, raw: dict, rec_at: str) -> None:
                ev = validation.parse_event(raw, "a6")
                validation.record_event(conn, task_id=tid, event=ev, recorded_at=rec_at)

            # 1–5：已确认（确认时刻 2026-11-05T00:00:00Z → 72h 报价时限 2026-11-08T00:00:00Z）
            confirm_at = "2026-11-05T00:00:00Z"
            for idx in range(1, 6):
                t = open_a6_task(idx)
                buyer = f"Buyer-{idx:03d} Ltd"
                rec(
                    t["task_id"],
                    {
                        "event_id": f"a6-c-{idx}",
                        "data_class": "simulated",
                        "type": "buyer_confirmation",
                        "at": confirm_at,
                        "by": f"procurement-{idx}",
                        "role": "buyer",
                        "evidence_ref": f"a6://rfq/{idx}",
                        "organization": buyer,
                        "spec": f"Spec-{idx}",
                        "quantity": 200,
                    },
                    confirm_at,
                )
                if idx in (1, 2):
                    # 按时有效报价 + 按时推进（线索 1 额外加一条重复报价，验证不重计）
                    rec(
                        t["task_id"],
                        {
                            "event_id": f"a6-q-{idx}-1",
                            "data_class": "simulated",
                            "type": "quote",
                            "at": "2026-11-06T00:00:00Z",
                            "by": "supplier-a",
                            "role": "supplier",
                            "evidence_ref": f"a6://quote/{idx}/1",
                            "supplier": "Supplier A",
                            "spec": f"Spec-{idx}",
                            "quantity": 200,
                            "unit_price": 18.5,
                            "currency": "USD",
                            "delivery_terms": "DDP UK",
                        },
                        "2026-11-06T00:00:00Z",
                    )
                    if idx == 1:
                        rec(
                            t["task_id"],
                            {
                                "event_id": "a6-q-1-2",
                                "data_class": "simulated",
                                "type": "quote",
                                "at": "2026-11-06T12:00:00Z",
                                "by": "supplier-b",
                                "role": "supplier",
                                "evidence_ref": "a6://quote/1/2",
                                "supplier": "Supplier B",
                                "spec": "Spec-1",
                                "quantity": 200,
                                "unit_price": 17.9,
                                "currency": "USD",
                                "delivery_terms": "DDP UK",
                            },
                            "2026-11-06T12:00:00Z",
                        )
                    rec(
                        t["task_id"],
                        {
                            "event_id": f"a6-adv-{idx}",
                            "data_class": "simulated",
                            "type": "advance",
                            "at": "2026-11-07T12:00:00Z",
                            "by": f"procurement-{idx}",
                            "role": "buyer",
                            "evidence_ref": f"a6://advance/{idx}",
                            "organization": buyer,
                            "quote_event_id": f"a6-q-{idx}-1",
                            "action": "sample",
                        },
                        "2026-11-07T12:00:00Z",
                    )
                elif idx == 3:
                    # 仅按时有效报价，买家未推进
                    rec(
                        t["task_id"],
                        {
                            "event_id": "a6-q-3-1",
                            "data_class": "simulated",
                            "type": "quote",
                            "at": "2026-11-06T00:00:00Z",
                            "by": "supplier-a",
                            "role": "supplier",
                            "evidence_ref": "a6://quote/3/1",
                            "supplier": "Supplier A",
                            "spec": "Spec-3",
                            "quantity": 200,
                            "unit_price": 19.0,
                            "currency": "USD",
                            "delivery_terms": "FOB Ningbo",
                        },
                        "2026-11-06T00:00:00Z",
                    )
                elif idx == 4:
                    # 按时有效报价 + 超期推进（晚于 2026-11-08T00:00:00Z）
                    rec(
                        t["task_id"],
                        {
                            "event_id": "a6-q-4-1",
                            "data_class": "simulated",
                            "type": "quote",
                            "at": "2026-11-06T00:00:00Z",
                            "by": "supplier-a",
                            "role": "supplier",
                            "evidence_ref": "a6://quote/4/1",
                            "supplier": "Supplier A",
                            "spec": "Spec-4",
                            "quantity": 200,
                            "unit_price": 20.0,
                            "currency": "USD",
                            "delivery_terms": "DDP UK",
                        },
                        "2026-11-06T00:00:00Z",
                    )
                    rec(
                        t["task_id"],
                        {
                            "event_id": "a6-adv-4",
                            "data_class": "simulated",
                            "type": "advance",
                            "at": "2026-11-10T09:00:00Z",
                            "by": "procurement-4",
                            "role": "buyer",
                            "evidence_ref": "a6://advance/4",
                            "organization": buyer,
                            "quote_event_id": "a6-q-4-1",
                            "action": "trial_order",
                        },
                        "2026-11-10T09:00:00Z",
                    )
                # idx == 5：已确认但无报价（no_quote）

            # 6–10：已联系但未确认（共 10 条已联系：1–5 确认事件本身即联系 + 6–10 运营外联记录）
            for idx in range(6, 11):
                t = open_a6_task(idx)
                buyer = f"Buyer-{idx:03d} Ltd"
                rec(
                    t["task_id"],
                    {
                        "event_id": f"a6-outreach-{idx}",
                        "data_class": "simulated",
                        "type": "reply",
                        "at": "2026-11-04T10:00:00Z",
                        "by": "ops-a6",
                        "role": "operator",
                        "recipient": buyer,
                        "evidence_ref": f"a6://email/{idx}",
                        "note": "运营已联系，等待买家确认",
                    },
                    "2026-11-04T10:00:00Z",
                )

            # 线索 11：仅有供应商报价、无买家确认（验证不计入已联系、不计入确认、不计入有效商机）
            t11 = open_a6_task(11)
            rec(
                t11["task_id"],
                {
                    "event_id": "a6-q-11-unconfirmed",
                    "data_class": "simulated",
                    "type": "quote",
                    "at": "2026-11-04T12:00:00Z",
                    "by": "supplier-x",
                    "role": "supplier",
                    "evidence_ref": "a6://quote/11",
                    "supplier": "Supplier X",
                    "spec": "Spec-11",
                    "quantity": 200,
                    "unit_price": 15.0,
                    "currency": "USD",
                    "delivery_terms": "FOB",
                },
                "2026-11-04T12:00:00Z",
            )

            all_tasks = validation.list_tasks(conn, status="all")
            events_for_bundle = []
            events_by_task: dict[int, list[dict]] = {}
            for t in all_tasks:
                evs = validation.task_events(conn, t["task_id"])
                events_by_task[t["task_id"]] = evs
                for ev in evs:
                    events_for_bundle.append(
                        [
                            t["task_id"],
                            ev["_seq"],
                            ev["_recorded_at"],
                            {k: v for k, v in ev.items() if not k.startswith("_")},
                        ]
                    )
        finally:
            conn.close()

        bundle = {
            "config": {
                "path": "synthetic:a6",
                "version": "a6-sim-v1",
                "connector": "find_tender",
                "model_id": f"{ranking.MODEL_ID}@{ranking.MODEL_VERSION}",
            },
            "data_class": "simulated",
            "cutoff": cutoff_ts,
            "pooled_at": None,
            "inputs": {"path": None, "data_class": "simulated", "sha256": None, "candidates": []},
            "merge": [],
            "merge_path": None,
            "evidence": evidence_rows,
            "tasks": all_tasks,
            "events": events_for_bundle,
            "tasks_other_data_class": 0,
            "tasks_opened_after_cutoff": 0,
            "evidence_list": None,
            "evidence_path": None,
            "evidence_list_not_visible": [],
        }
        batch_report = metrics.evaluate(
            bundle,
            observation_hours=observation_hours,
            quote_hours=quote_hours,
            pooled_from="2026-11-01T00:00:00Z",
            pooled_to="2026-11-01T23:59:59Z",
        )

        # 同一数据集下的零分母（未到期）复算：cutoff = 2026-11-02T00:00:00Z（观察期 336h 未满）
        immature_bundle = dict(bundle, cutoff="2026-11-02T00:00:00Z", tasks=[], events=[])
        zero_denom_report = metrics.evaluate(
            immature_bundle,
            observation_hours=observation_hours,
            quote_hours=quote_hours,
            pooled_from="2026-11-01T00:00:00Z",
            pooled_to="2026-11-01T23:59:59Z",
        )

        # 同一数据集下的首页累计视角（近 30 天，不依赖观察期与报价时限成熟，包含超期推进并标注）
        scouts_summary = [
            {"scout_id": "scout-a6-primary", "name": "A6 合成采购 Scout-1", "path_type": "procurement", "status": "enabled"},
            {"scout_id": "scout-a6-secondary", "name": "A6 合成采购 Scout-2", "path_type": "procurement", "status": "enabled"},
            {"scout_id": "scout-a6-failed", "name": "A6 失败运行 Scout（不计活跃）", "path_type": "procurement", "status": "draft"},
        ]
        overview = self._compute_overview_from_records(
            data_class="simulated",
            as_of=cutoff_ts,
            window_from="2026-10-26T00:00:00Z",
            scouts=scouts_summary,
            active_scout_records=scouts_summary[:2],
            discoveries_by_lead=discoveries_by_lead,
            tasks=all_tasks,
            events_by_task=events_by_task,
            merge_groups=[],
        )

        return {
            "kind": "a6_synthetic",
            "data_class": "simulated",
            "data_class_label": "模拟合成验收样例（A6，隔离于运营库）",
            "batch_report": batch_report,
            "zero_denominator_report": zero_denom_report,
            "overview_comparison": overview,
            "contrast_summary": {
                "overview_discovered": overview["stats"]["discovered"],
                "overview_effective": overview["stats"]["effective"],
                "overview_validated": overview["stats"]["validated"],
                "overview_late_advance": overview["late_advance_count"],
                "batch_confirmation": batch_report["confirmation"],
                "batch_contacted_confirmation": batch_report["contacted_confirmation"],
                "batch_quote_on_time": batch_report["quote"],
                "batch_late_advance": batch_report["quote"]["buckets"]["late_advance"],
                "zero_denom_confirmation": zero_denom_report["confirmation"],
                "zero_denom_quote": zero_denom_report["quote"],
                "cross_scout_dedup_lead": "ocds-a6-lead-001",
                "duplicate_quote_lead": "ocds-a6-lead-001",
                "supplier_only_quote_lead": "ocds-a6-lead-011",
            },
        }
