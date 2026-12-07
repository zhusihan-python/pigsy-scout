"""W2 本地工作台可写数据层、授权检查、连接器注册表与后台运行引擎。

独立保存于工作台 SQLite（默认 data/workbench.sqlite），绝不写入 W1 的只读历史批次目录
（data/ops-001/、data/ops-002/）或 fixtures/。每次数据库操作使用独立短连接（线程安全，
WAL 模式），写竞态敏感路径（版本分配/是否已运行判定、运行创建、共享配额预留）均在单次
BEGIN IMMEDIATE 事务内原子完成。

关键保证：
- 独占写锁所有权：基于 fcntl.flock 的 <db>.writer.lock，仅获得写服务独占权的实例才在
  启动时把遗留 queued/running 标为中断失败，绝不把另一活动实例的在途任务误判为中断。
- 采集前授权零触碰：用途被禁止或缺少授权时，在打开任何本地文件或发起网络请求前直接阻断。
- 停用防定时：status != 'enabled' 的 Scout 拒绝 trigger_kind='scheduled'。
- 当批成员与更正公告：按当次实际取得的证据键选取当批成员 OCID（空窗口 0 条，绝不混历史池），
  对当批成员执行截止时间硬规则时仍读取当时已知的先前公告，并在结果中分别标明当次命中与
  决定依据。
- 持久化窗口与输入核对：在发请求前持久化 window_mode/window_from/window_to/input_ref/
  input_sha256 与冻结输入原件；重试复用原窗口与原输入并核对磁盘同名文件是否变更。
- 采购在线分页逐页限频：每次实际 HTTP 请求原子扣减 1 次配额。
- 可恢复冻结证据：get_run_item / get_run_evidence 为 W3/W4 返回真实 Scout/版本、最终筛选、
  buyer_id、原文校验状态；博主冻结该候选完整授权原件与哈希，原输入被替换仍可复查且绝不越权补全。
"""

from __future__ import annotations

import contextlib
import dataclasses
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid
from zoneinfo import ZoneInfo

from . import config as cfg_mod
from . import creator, creator_discovery as discovery, find_tender, harvest, ocds, ranking, rules, store as pool_store
from . import youtube_discovery as yt_discovery


WORKBENCH_SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    source_id            TEXT PRIMARY KEY,
    name                 TEXT NOT NULL,
    connector            TEXT NOT NULL,
    access_mode          TEXT NOT NULL,
    description          TEXT NOT NULL,
    data_scope           TEXT NOT NULL,
    auth_subject         TEXT NOT NULL,
    allowed_purposes     TEXT NOT NULL,
    usage_policy         TEXT NOT NULL,
    auth_note            TEXT NOT NULL,
    rate_limit_per_hour  INTEGER NOT NULL,
    endpoint_or_path     TEXT NOT NULL,
    config_json          TEXT NOT NULL,
    status               TEXT NOT NULL,
    last_run_at          TEXT,
    last_result_summary  TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scouts (
    scout_id           TEXT PRIMARY KEY,
    name               TEXT NOT NULL,
    path_type          TEXT NOT NULL,
    status             TEXT NOT NULL,
    active_version_id  TEXT,
    latest_version_id  TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scout_versions (
    version_id         TEXT PRIMARY KEY,
    scout_id           TEXT NOT NULL REFERENCES scouts(scout_id),
    version_num        INTEGER NOT NULL,
    version_tag        TEXT NOT NULL,
    parent_version_id  TEXT,
    change_note        TEXT NOT NULL,
    config_json        TEXT NOT NULL,
    created_at         TEXT NOT NULL,
    UNIQUE (scout_id, version_num)
);

CREATE TABLE IF NOT EXISTS frozen_inputs (
    sha256      TEXT PRIMARY KEY,
    raw_text    TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id               TEXT PRIMARY KEY,
    scout_id             TEXT NOT NULL REFERENCES scouts(scout_id),
    version_id           TEXT NOT NULL REFERENCES scout_versions(version_id),
    version_tag          TEXT NOT NULL,
    source_id            TEXT NOT NULL,
    connector            TEXT NOT NULL,
    access_mode          TEXT NOT NULL,
    ingest_channel       TEXT NOT NULL,
    data_class           TEXT NOT NULL,
    status               TEXT NOT NULL,
    trigger_kind         TEXT NOT NULL,
    retry_of_run_id      TEXT,
    origin_trigger       TEXT,
    owner_id             TEXT NOT NULL,
    pool_db_path         TEXT,
    window_mode          TEXT NOT NULL,
    window_from          TEXT,
    window_to            TEXT,
    input_ref            TEXT,
    input_sha256         TEXT,
    evaluated_at         TEXT NOT NULL,
    evaluated_at_mode    TEXT NOT NULL,
    observed_at          TEXT NOT NULL,
    auth_check_json      TEXT NOT NULL,
    evidence_keys_json   TEXT NOT NULL,
    summary_json         TEXT NOT NULL,
    items_json           TEXT NOT NULL,
    error_message        TEXT,
    started_at           TEXT,
    finished_at          TEXT,
    created_at           TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS runs_by_scout ON runs (scout_id, created_at DESC);
CREATE INDEX IF NOT EXISTS runs_by_version ON runs (version_id);

CREATE TABLE IF NOT EXISTS source_requests (
    req_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id    TEXT NOT NULL,
    trigger_kind TEXT NOT NULL,
    requested_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS source_requests_by_source
    ON source_requests (source_id, requested_at DESC);

CREATE TABLE IF NOT EXISTS youtube_snapshots (
    snapshot_id       TEXT PRIMARY KEY,
    scout_id          TEXT NOT NULL,
    source_id         TEXT NOT NULL,
    query_params_json TEXT NOT NULL,
    queried_at        TEXT NOT NULL,
    expires_at        TEXT NOT NULL,
    videos_total      INTEGER NOT NULL,
    unique_channels   INTEGER NOT NULL,
    payload_json      TEXT,
    payload_sha256    TEXT NOT NULL,
    purged_at         TEXT
);

CREATE INDEX IF NOT EXISTS youtube_snapshots_by_scout
    ON youtube_snapshots (scout_id, queried_at DESC);

CREATE TABLE IF NOT EXISTS creator_review_marks (
    scout_id    TEXT NOT NULL,
    account_key TEXT NOT NULL,
    mark_status TEXT NOT NULL,
    reason      TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    updated_by  TEXT NOT NULL,
    source_id   TEXT,
    PRIMARY KEY (scout_id, account_key)
);
"""

# 本地文件型接入方式：路径校验、输入原件冻结与重试都按来源文件处理
FILE_ACCESS_MODES = ("replay_file", "operator_file", discovery.ACCESS_MODE)

USAGE_POLICIES = ("allowed", "forbidden", "missing_auth")
USAGE_POLICY_LABELS = {
    "allowed": "已授权 · 允许采集",
    "forbidden": "禁止用途 · 阻断采集",
    "missing_auth": "缺少授权 · 待补充",
}

RUN_STATUS_LABELS = {
    "queued": "排队中",
    "running": "运行中",
    "succeeded": "已完成",
    "failed": "运行失败",
    "blocked": "授权阻断",
}

INGEST_CHANNEL_LABELS = {
    "find_tender_api": "Find a Tender 官方公开接口（实时）",
    "find_tender_replay": "Find a Tender 录制来源包（回放）",
    "creator_operator_file": "博主授权运营输入文件",
    "creator_discovery_export": "博主发现合规导出文件（按条件筛选）",
    "youtube_public_api": "YouTube Data API v3（公开只读）",
    "blocked_before_fetch": "采集前阻断（未取数）",
    "blocked_mid_fetch": "采集中途阻断（已发部分请求）",
}

DATA_CLASS_LABELS = {
    "real": "真实在线接入",
    "operational": "真实运营输入",
    "replay": "录制回放样本",
    "simulated": "模拟运营样本",
}

EVALUATED_AT_MODE_LABELS = {
    "runtime_frozen": "运行时冻结（当前 UTC）",
    "configured": "版本配置显式指定",
    "override": "本次运行手动指定",
}

PURPOSES = {
    "procurement_scouting": "公开采购商机探测",
    "creator_scouting": "博主定制需求评估",
    "forum_scouting": "社区公开帖子需求探测",
    "commercial_outreach": "未经授权的商业外联（受限示例）",
}

CANDIDATE_PLATFORMS = (
    {
        "id": "shopify",
        "name": "Shopify",
        "data_content": "店铺商品与订单",
        "status": "待接入",
        "auth_subject": "具体店铺",
        "scope": "按用途选择只读权限",
        "doc_url": "https://shopify.dev/docs/api/usage/access-scopes",
        "note": "首版列为候选平台；有明确合作店铺、用途和所需只读权限后再单独实施连接器与授权。",
    },
    {
        "id": "amazon-sp-api",
        "name": "Amazon SP-API",
        "data_content": "卖家授权数据",
        "status": "待接入",
        "auth_subject": "授权卖家账号",
        "scope": "按销售伙伴角色申请最小只读范围",
        "doc_url": "https://developer-docs.amazon.com/sp-api/docs/roles-in-the-selling-partner-api",
        "note": "首版列为候选平台；明确卖家授权主体与合规用途后再单独实施连接器与授权。",
    },
)

STAGE_GROUPS = (
    (
        "商机探测",
        (
            ("source", "采集来源"),
            ("pooling", "入池去重"),
            ("screening", "初筛规则"),
            ("coarse", "粗排"),
            ("fine", "精排"),
            ("validation", "验证"),
        ),
    ),
    (
        "验证后跟进",
        (
            ("implementation", "实施"),
            ("delivery", "交付"),
            ("maintenance", "维护"),
        ),
    ),
)

DEFAULT_FOLLOWUP = {
    "implementation": {
        "entry_condition": "验证通过，并已确认实施范围",
        "fields": [
            {"name": "负责人", "requirement": "必填"},
            {"name": "实施范围", "requirement": "必填"},
            {"name": "计划交付日", "requirement": "必填"},
        ],
        "next_stage": "交付",
    },
    "delivery": {
        "entry_condition": "实施完成，准备向买家或博主交付验收",
        "fields": [
            {"name": "交付物说明", "requirement": "必填"},
            {"name": "实际交付日", "requirement": "必填"},
            {"name": "验收结果", "requirement": "必填"},
        ],
        "next_stage": "维护",
    },
    "maintenance": {
        "entry_condition": "已完成首单交付，存在复购或持续服务需求",
        "fields": [
            {"name": "维护责任人", "requirement": "必填"},
            {"name": "下次跟进时间", "requirement": "选填"},
            {"name": "复购/服务备注", "requirement": "选填"},
        ],
        "next_stage": "完成闭环",
    },
}


class WorkbenchError(Exception):
    """工作台配置、路径、版本或运行操作不合法。"""


def utc_now() -> str:
    return ocds.format_utc(datetime.now(timezone.utc).replace(microsecond=0))


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def default_scout_config(path_type: str, source_id: str | None = None) -> dict:
    """生成对应路径的完整 9 阶段默认配置。

    screening.evaluated_at 默认为空字符串，表示运行时自动冻结为本次运行 UTC 时刻（对齐 observed_at）；
    显式历史回放或版本对照测试时才需要手动设置。
    """

    if path_type == "creator":
        return {
            "source": {
                "source_id": source_id or "creator-operator-file",
                "purpose": "creator_scouting",
                "operator_file": "fixtures/m2/simulated-creator-base.json" if source_id in (None, "creator-operator-file") else "",
                "manual_web_note": "仅使用经运营核对并带授权出处的输入文件，不抓取未授权账号。",
            },
            "pooling": {
                "dedup_key": "operator:candidate_id（按运行冻结候选授权原件与哈希）",
                "merge_rule": "按候选 ID 与博主 ID 归并，原输入同名替换后仍可复查原授权件",
            },
            "screening": {
                "tender_deadline_enabled": False,
                "tender_deadline_version": "1.0.0",
                "evaluated_at": "",
                "title_keywords": "",
                "exclude_keywords": "",
                "min_amount": None,
                "creator_auth_gate": True,
            },
            "coarse": {
                "weights": {
                    "demand_intensity": 0.35,
                    "payer_identifiability": 0.25,
                    "supply_fit": 0.25,
                    "verify_cost": 0.15,
                },
                "supply_fit_scores": {"strong": 1.0, "adequate": 0.7, "weak": 0.3},
                "coarse_pass_min": 0.5,
            },
            "fine": {
                "model_id": "creator_product@1.0.0",
                "inputs_file": "fixtures/m2/simulated-creator-base.json" if source_id in (None, "creator-operator-file") else "",
            },
            "validation": {
                "quote_deadline_hours": 72,
                "default_owner": "ops-team",
            },
            "implementation": json.loads(json.dumps(DEFAULT_FOLLOWUP["implementation"])),
            "delivery": json.loads(json.dumps(DEFAULT_FOLLOWUP["delivery"])),
            "maintenance": json.loads(json.dumps(DEFAULT_FOLLOWUP["maintenance"])),
        }

    return {
        "source": {
            "source_id": source_id or "find-tender-replay",
            "purpose": "procurement_scouting",
            "stages": "tender",
            "page_size": 20,
            "initial_from": "2026-11-30T08:00:00",
            "max_window_minutes": 480,
            # 只对随库回放来源预填；自定义来源留空，保存时解析为来源自身的 endpoint_or_path
            "replay_file": "fixtures/fts-2026-11-30.json" if source_id in (None, "find-tender-replay") else "",
            "manual_web_note": "Find a Tender 官方公开接口按更新时间窗与单一阶段拉取；采购分类和关键词的官方网页补查仍为人工步骤。",
        },
        "pooling": {
            "dedup_key": "(source, ocid, release_id) 主键去重，按当次取得公告选取成员并追溯先前公告",
            "merge_rule": "重复触发与中断重试不增加证据计数与核实任务；空窗口产出 0 条成员",
        },
        "screening": {
            "tender_deadline_enabled": True,
            "tender_deadline_version": "1.0.0",
            "evaluated_at": "",
            "title_keywords": "",
            "exclude_keywords": "",
            "min_amount": None,
            "creator_auth_gate": False,
        },
        "coarse": {
            "weights": {
                "demand_intensity": 0.35,
                "payer_identifiability": 0.25,
                "supply_fit": 0.25,
                "verify_cost": 0.15,
            },
            "supply_fit_scores": {"strong": 1.0, "adequate": 0.7, "weak": 0.3},
            "coarse_pass_min": 0.5,
        },
        "fine": {
            "model_id": "procurement_batch@1.0.0",
            "inputs_file": "fixtures/m2/simulated-procurement-base.json",
        },
        "validation": {
            "quote_deadline_hours": 72,
            "default_owner": "ops-team",
        },
        "implementation": json.loads(json.dumps(DEFAULT_FOLLOWUP["implementation"])),
        "delivery": json.loads(json.dumps(DEFAULT_FOLLOWUP["delivery"])),
        "maintenance": json.loads(json.dumps(DEFAULT_FOLLOWUP["maintenance"])),
    }


def default_sources() -> list[dict]:
    now = utc_now()
    return [
        {
            "source_id": "find-tender-api",
            "name": "Find a Tender",
            "connector": find_tender.CONNECTOR,
            "access_mode": "api",
            "description": "英国公共采购公告（官方 OCDS 公开接口）",
            "data_scope": "采购公告与标段（单阶段：planning / tender / award）",
            "auth_subject": "UK Open Government Licence v3.0 公开采购接口（免个人密钥）",
            "allowed_purposes": ["procurement_scouting"],
            "usage_policy": "allowed",
            "auth_note": "允许按更新时间窗拉取英国公共采购公告。采购分类与关键词的官方网页补查仍需运营人工操作。",
            "rate_limit_per_hour": 60,
            "endpoint_or_path": find_tender.API_URL,
            "config": {
                "stages": "tender",
                "page_size": 10,
                "max_window_minutes": 480,
                "default_preview_window_minutes": 60,
            },
            "status": "ready",
            "created_at": now,
            "updated_at": now,
        },
        {
            "source_id": "find-tender-replay",
            "name": "Find a Tender（已附回放样本）",
            "connector": find_tender.CONNECTOR,
            "access_mode": "replay_file",
            "description": "随代码交付的 OCDS 录制公告包（离线可重复验证）",
            "data_scope": "fixtures/fts-2026-11-30.json（10 条录制公告）",
            "auth_subject": "随库交付的公开公告录制样本（OGL v3.0）",
            "allowed_purposes": ["procurement_scouting"],
            "usage_policy": "allowed",
            "auth_note": "本地回放不访问外网，与 CLI replay 模式共用同一解析与去重逻辑。",
            "rate_limit_per_hour": 120,
            "endpoint_or_path": "fixtures/fts-2026-11-30.json",
            "config": {},
            "status": "ready",
            "created_at": now,
            "updated_at": now,
        },
        {
            "source_id": "creator-operator-file",
            "name": "博主授权运营输入",
            "connector": cfg_mod.OPERATOR_CONNECTOR,
            "access_mode": "operator_file",
            "description": "经授权的博主与受众信号运营输入文件（路径 B）",
            "data_scope": "博主授权记录、受众求购/DIY 信号与首批/补货假设",
            "auth_subject": "运营维护的逐条授权出处记录（文件内显式标注 simulated / operational）",
            "allowed_purposes": ["creator_scouting"],
            "usage_policy": "allowed",
            "auth_note": "运行前先检查数据源级授权，再由 creator.py 对每条候选逐项执行 signal_collection_usage 与 commercial_use 门禁。",
            "rate_limit_per_hour": 120,
            "endpoint_or_path": "fixtures/m2/simulated-creator-base.json",
            "config": {},
            "status": "ready",
            "created_at": now,
            "updated_at": now,
        },
        {
            "source_id": "creator-discovery-simulated",
            "name": "博主发现导出（模拟样本）",
            "connector": cfg_mod.CREATOR_DISCOVERY_CONNECTOR,
            "access_mode": discovery.ACCESS_MODE,
            "description": "平台品牌发现工具合规导出的模拟样本（路径 B · 按条件发现博主）",
            "data_scope": "YouTube 账号画像：类别、所在地、受众地区、粉丝与增长快照；全部为运营构造的模拟账号",
            "auth_subject": "模拟样本（无真实平台授权，不代表任何平台导出）",
            "allowed_purposes": ["creator_scouting"],
            "usage_policy": "allowed",
            "auth_note": "模拟数据：账号、指标与授权记录均为验收夹具构造，不对应任何真实博主；真实平台导出须另行登记授权与字段权限。",
            "rate_limit_per_hour": 120,
            "endpoint_or_path": discovery.BUNDLED_SIMULATED_EXPORT,
            "config": discovery.DEFAULT_SOURCE_CONFIG,
            "status": "ready",
            "created_at": now,
            "updated_at": now,
        },
        {
            "source_id": "youtube-public-api",
            "name": "YouTube Data API v3（公开只读）",
            "connector": cfg_mod.YOUTUBE_PUBLIC_CONNECTOR,
            "access_mode": yt_discovery.ACCESS_MODE,
            "description": "YouTube 官方公开视频搜索与频道信息查询（路径 B · 关键词、频道公开国家、公开订阅数）",
            "data_scope": "YouTube 公开视频搜索（search.list）与公开频道信息（channels.list：国家、公开订阅数）；不映射为博主居住地或内容类别",
            "auth_subject": "Google Cloud 项目 YouTube Data API v3 服务端只读密钥（仅服务端受信配置）",
            "allowed_purposes": ["creator_scouting"],
            "usage_policy": "allowed",
            "auth_note": "仅向官方 https://www.googleapis.com/youtube/v3 发只读 HTTPS GET（禁重定向）；API 数据按 30 天期限自动清理，运营标记属于本地数据。",
            "rate_limit_per_hour": 60,
            "endpoint_or_path": yt_discovery.OFFICIAL_BASE_URL,
            "config": {"platform": "youtube"},
            "status": "ready",
            "created_at": now,
            "updated_at": now,
        },
    ]


# ---------------------------------------------------------------- 连接器注册表（含 W2.3 扩展钩子）

CONNECTORS: dict[str, dict] = {}


def register_connector(
    connector_id: str,
    *,
    label: str,
    access_modes: tuple[str, ...],
    preview_fn,
    run_fn,
    validate_fn=None,
    default_purpose: str = "procurement_scouting",
    manages_own_rate_limit: bool = False,
    rate_limit_per_request: bool = False,
    recorded_access_modes: tuple[str, ...] = ("replay_file", "operator_file"),
    recorded_config_key: str | None = None,
) -> None:
    """注册数据源连接器。W2.3 论坛连接器（forum_workbench）可直接调用此函数注册。

    rate_limit_per_request=True（默认 False）：连接器在每次真正发往上游的访问前，经 before_request
    按实际访问次数向工作台占位（缓存命中、额度满时的纯缓存读取不占位）。引擎在 preview_source 与
    _execute_run 都不再预先占位，只负责在网络前重读当前用途；额度满时由连接器决定是否用纯缓存。
    manages_own_rate_limit 为旧名，语义相同（保留兼容）。
    """

    CONNECTORS[connector_id] = {
        "id": connector_id,
        "label": label,
        "access_modes": tuple(access_modes),
        "preview": preview_fn,
        "run": run_fn,
        "validate": validate_fn,
        "default_purpose": default_purpose,
        "manages_own_rate_limit": bool(manages_own_rate_limit),
        # 只有显式 rate_limit_per_request=True 才把预览也让给连接器按次扣；采购（按页）不受影响
        "rate_limit_per_request": bool(rate_limit_per_request),
        # 连接器自己声明的录制能力：这些 access_mode 是本地文件；recorded_config_key 非空时，
        # config 里带该键（如论坛的 replay_dir）的 api 来源是读本地录制、不触网
        "recorded_access_modes": tuple(recorded_access_modes),
        "recorded_config_key": recorded_config_key,
    }


def get_connector(connector_id: str) -> dict:
    spec = CONNECTORS.get(connector_id)
    if spec is None:
        raise WorkbenchError(f"未注册的连接器：{connector_id}")
    return spec


def list_connectors() -> list[dict]:
    return list(CONNECTORS.values())


# ---------------------------------------------------------------- 路径与配置校验


def resolve_project_file(project_dir: Path, raw_path: str, extra_roots: tuple[Path, ...] = ()) -> Path:
    """解析项目内或显式允许根目录内的文件路径，阻止路径逃逸。"""

    if not isinstance(raw_path, str) or not raw_path.strip():
        raise WorkbenchError("文件路径不能为空")
    candidate = Path(raw_path.strip())
    if not candidate.is_absolute():
        candidate = project_dir / candidate
    resolved = candidate.resolve()
    allowed_roots = (project_dir.resolve(),) + tuple(Path(r).resolve() for r in extra_roots)
    for root in allowed_roots:
        try:
            resolved.relative_to(root)
            return resolved
        except ValueError:
            continue
    raise WorkbenchError(f"文件路径超出允许的工作区范围：{raw_path}")


def source_is_recorded(source: dict) -> bool:
    """来源是否为录制/本地样本（不触网）。按连接器的**真实能力**判断，不信任来源行里自带的字段：

    - find_tender：只有 replay_file 是录制；access_mode=api 一定是实时（夹带 replay_dir 也不放行）。
    - operator：本地文件来源（其 data_class 另由 replay_block 核对，见下）。
    - 论坛连接器：带 config.replay_dir 的录制目录是回放，否则实时。
    - 其他未注册能力的 api 来源：一律按实时处理。
    """

    connector = source.get("connector")
    if connector == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
        return False
    spec = CONNECTORS.get(connector or "")
    if spec is None:
        return source.get("access_mode") in FILE_ACCESS_MODES  # 未注册：只认本地文件
    if source.get("access_mode") in spec["recorded_access_modes"]:
        return True
    # 内置连接器由引擎固定、不读来源自带字段：
    #   find_tender 的 api 一定是实时（夹带 replay_dir 不放行）；operator 一定是本地文件；
    #   youtube_public_api 永远实时（已在上方直接返回 False）。
    # 扩展连接器（如论坛）优先用它注册时声明的 recorded_config_key；未声明时约定 config.replay_dir
    # 表示读本地录制目录（论坛合成样本即此情形，且只有论坛实现了目录回放）。
    if connector == find_tender.CONNECTOR:
        return source.get("access_mode") == "replay_file"
    if connector in cfg_mod.CREATOR_CONNECTORS:
        return True
    key = spec.get("recorded_config_key") or ("replay_dir" if source.get("access_mode") == "api" else None)
    if key:
        return bool((source.get("config") or {}).get(key))
    return False


def check_source_authorization(source: dict, purpose: str) -> dict:
    """采集前授权检查：必须在打开任何本地文件或发起任何网络请求之前执行。"""

    checked_at = utc_now()
    policy = source.get("usage_policy") or "missing_auth"
    allowed_purposes = list(source.get("allowed_purposes") or [])
    auth_subject = (source.get("auth_subject") or "").strip()

    if policy == "forbidden":
        return {
            "allowed": False,
            "status": "forbidden",
            "purpose": purpose,
            "reason": (
                f"数据源「{source['name']}」的用途策略为「禁止采集」（{source.get('auth_note') or '已配置为禁止用途'}），"
                "已在采集前阻断，未发起任何外部请求，也未打开任何本地来源文件。"
            ),
            "checked_at": checked_at,
        }
    if policy == "missing_auth" or not auth_subject:
        return {
            "allowed": False,
            "status": "missing_auth",
            "purpose": purpose,
            "reason": (
                f"数据源「{source['name']}」缺少有效授权对象或授权依据（当前状态：缺少授权；"
                f"说明：{source.get('auth_note') or '未填写授权记录'}），已在采集前阻断。"
            ),
            "checked_at": checked_at,
        }
    if purpose and purpose not in allowed_purposes:
        allowed_text = "、".join(PURPOSES.get(p, p) for p in allowed_purposes) or "无"
        return {
            "allowed": False,
            "status": "purpose_mismatch",
            "purpose": purpose,
            "reason": (
                f"所选用途「{PURPOSES.get(purpose, purpose)}」不在数据源「{source['name']}」允许的用途范围（{allowed_text}）内，"
                "已在采集前阻断。"
            ),
            "checked_at": checked_at,
        }
    return {
        "allowed": True,
        "status": "allowed",
        "purpose": purpose,
        "reason": f"授权检查通过：授权对象「{auth_subject}」，用途「{PURPOSES.get(purpose, purpose)}」。",
        "checked_at": checked_at,
    }


def _parse_keywords(text: str | None) -> list[str]:
    if not text:
        return []
    parts = [p.strip() for p in str(text).replace("，", ",").split(",")]
    return [p for p in parts if p]


def _freeze_procurement_inputs_if_present(conn: sqlite3.Connection, project_dir: Path, merged: dict, extra_roots) -> None:
    """采购路径：保存版本时经 W3 的 freeze_procurement_inputs() 冻结经济样本原件，
    把 inputs_file 与 inputs_sha256 写进版本。首次运行与重试都引用同一冻结指纹（W3 resolver 据此加载）。

    文件缺失或不是合法采购样本时不阻断保存（运营可稍后补成本），只在 fine.inputs_freeze_note 说明；
    W3 对缺指纹的输入按「待补字段」处理，不会把当前磁盘同名文件当旧报价。
    """

    fine = merged["fine"]
    inputs_file = str(fine.get("inputs_file") or "").strip()
    if merged["source"].get("purpose") != "procurement_scouting":
        return
    if not inputs_file:
        fine["inputs_sha256"] = None
        fine["inputs_freeze_note"] = "未配置采购经济样本文件；收益评估将列为待补字段。"
        return
    try:
        resolved = resolve_project_file(project_dir, inputs_file, extra_roots)
        if not resolved.is_file():
            raise WorkbenchError(f"采购经济样本文件不存在：{inputs_file}")
        from . import webassess  # W3 模块；缺失则不冻结

        info = webassess.freeze_procurement_inputs(_ConnProxy(conn, project_dir, extra_roots), resolved)
    except WorkbenchError as exc:
        fine["inputs_sha256"] = None
        fine["inputs_freeze_note"] = f"采购经济样本未冻结：{exc} 收益评估将列为待补字段。"
        return
    except Exception as exc:  # noqa: BLE001 - 样本不合法或 W3 模块缺失：不阻断保存
        fine["inputs_sha256"] = None
        fine["inputs_freeze_note"] = f"采购经济样本未冻结：{exc} 收益评估将列为待补字段。"
        return
    fine["inputs_file"] = str(resolved)
    fine["inputs_sha256"] = info["inputs_sha256"]
    fine["inputs_data_class"] = info.get("data_class")
    fine["inputs_currency"] = info.get("currency")
    fine["inputs_freeze_note"] = "已冻结采购经济样本原件；首次与重试运行引用同一指纹。"


class _ConnProxy:
    """让 W3 的 freeze_procurement_inputs() 写入当前保存事务的同一连接（版本与指纹原子落盘）。"""

    def __init__(self, conn: sqlite3.Connection, project_dir: Path, extra_roots):
        self._conn_obj = conn
        self.project_dir = project_dir
        self.extra_roots = extra_roots

    @contextlib.contextmanager
    def _conn(self, *, write: bool = False):
        # 已在调用方的 BEGIN IMMEDIATE 事务内：直接复用，不再开新事务
        yield self._conn_obj


def _require_source_file(project_dir, source: dict, given: str, extra_roots, field: str) -> None:
    """文件类来源的 Scout 配置若显式给了路径，必须与该来源登记的文件是同一个（解析后比较）。

    来源是授权与预览的锚点：预览读的是来源的 endpoint_or_path，运行也必须读它。
    空值表示「跟随来源」，直接通过；指向别的文件（例如把随库 fixture 塞给自定义来源）则拒绝。
    """

    if not given:
        return
    endpoint = source["endpoint_or_path"]
    try:
        a = resolve_project_file(project_dir, given, extra_roots)
        b = resolve_project_file(project_dir, endpoint, extra_roots)
    except WorkbenchError:
        raise WorkbenchError(
            f"数据源「{source['name']}」的 {field} 与来源登记的文件不一致：配置为 {given}，来源为 {endpoint}。"
            "Scout 的预览与运行必须使用来源自己的文件；如需使用其他文件请新建数据源。"
        ) from None
    if a != b:
        raise WorkbenchError(
            f"数据源「{source['name']}」的 {field} 与来源登记的文件不一致：配置为 {given}，来源为 {endpoint}。"
            "Scout 的预览与运行必须使用来源自己的文件；如需使用其他文件请新建数据源。"
        )


_YOUTUBE_ALLOWED_CONFIG_KEYS = frozenset({"platform"})


def _sanitize_youtube_source(endpoint_or_path: str | None, config: dict | None) -> tuple[str, dict]:
    """统一校验 YouTube 公开只读数据源的固定端点与受限配置（创建与编辑共用）。"""

    ep = (endpoint_or_path or "").strip()
    if ep and ep != yt_discovery.OFFICIAL_BASE_URL:
        raise WorkbenchError(
            f"YouTube 公开只读连接器仅允许官方端点 {yt_discovery.OFFICIAL_BASE_URL}，禁止指定任意端点或凭据路径"
        )
    if config is not None and not isinstance(config, dict):
        raise WorkbenchError("YouTube 数据源配置必须是对象")
    raw_cfg = dict(config or {})
    disallowed = sorted(k for k in raw_cfg if k not in _YOUTUBE_ALLOWED_CONFIG_KEYS)
    if disallowed:
        raise WorkbenchError(
            f"YouTube 公开只读连接器禁止在来源配置中设置受限项：{', '.join(disallowed)}"
        )
    plat = str(raw_cfg.get("platform") or "youtube").strip().lower()
    if plat != "youtube":
        raise WorkbenchError(f"YouTube 公开只读连接器仅支持 platform=youtube，不支持：{plat}")
    return yt_discovery.OFFICIAL_BASE_URL, {"platform": "youtube"}


def _validate_scout_config(path_type: str, source: dict, config: dict, project_dir: Path, extra_roots=(), conn=None) -> dict:
    """校验 Scout 配置与所选数据源的实际连接器能力一致，返回规范化后的 config。

    注意：只校验路径归属范围（resolve_project_file），不在此阶段读取禁止来源的文件内容。
    """

    if path_type not in ("procurement", "creator", "forum"):
        raise WorkbenchError(f"不支持的路径类型：{path_type}")
    connector = source["connector"]
    access_mode = source["access_mode"]
    spec = get_connector(connector)
    if access_mode not in spec["access_modes"]:
        raise WorkbenchError(f"数据源「{source['name']}」的接入方式 {access_mode} 与连接器 {connector} 不匹配")

    if path_type == "creator" and connector not in cfg_mod.CREATOR_CONNECTORS:
        raise WorkbenchError("博主定制路径（路径 B）须选择博主运营输入或博主发现导出数据源")
    if path_type == "procurement" and connector in cfg_mod.CREATOR_CONNECTORS:
        raise WorkbenchError("采购探测路径（路径 A）不能使用仅用于博主评估的数据源")

    base = default_scout_config(path_type if path_type in ("procurement", "creator") else "procurement", source["source_id"])
    merged = json.loads(json.dumps(base))
    for section_key in merged:
        if isinstance(config.get(section_key), dict):
            merged[section_key].update(config[section_key])

    src_cfg = merged["source"]
    src_cfg["source_id"] = source["source_id"]
    src_cfg["purpose"] = (src_cfg.get("purpose") or spec["default_purpose"]).strip()

    if connector == find_tender.CONNECTOR:
        if access_mode == "api":
            stages = str(src_cfg.get("stages") or "tender").strip()
            if stages not in find_tender.STAGES:
                raise WorkbenchError(f"Find a Tender stages 只能是 {', '.join(find_tender.STAGES)} 之一")
            src_cfg["stages"] = stages
            try:
                page_size = int(src_cfg.get("page_size", 20))
                max_win = int(src_cfg.get("max_window_minutes", 480))
            except (TypeError, ValueError):
                raise WorkbenchError("page_size 和 max_window_minutes 必须是整数") from None
            if not (1 <= page_size <= 100):
                raise WorkbenchError("Find a Tender page_size 必须在 1–100 之间")
            if not (1 <= max_win <= 10**6):
                raise WorkbenchError("max_window_minutes 必须在 1–1000000 之间")
            src_cfg["page_size"] = page_size
            src_cfg["max_window_minutes"] = max_win
            initial_from = str(src_cfg.get("initial_from") or "").strip()
            try:
                find_tender.parse_time(initial_from)
            except ValueError as exc:
                raise WorkbenchError(f"initial_from 格式不正确：{exc}") from None
            src_cfg["initial_from"] = initial_from
        elif access_mode == "replay_file":
            replay_file = str(src_cfg.get("replay_file") or "").strip()
            _require_source_file(project_dir, source, replay_file, extra_roots, "replay_file")
            replay_file = source["endpoint_or_path"]
            src_cfg["replay_file"] = replay_file  # 解析后写回版本：运行与预览读同一个文件
    elif connector == cfg_mod.OPERATOR_CONNECTOR:
        op_file = str(src_cfg.get("operator_file") or "").strip()
        _require_source_file(project_dir, source, op_file, extra_roots, "operator_file")
        op_file = source["endpoint_or_path"]
        src_cfg["operator_file"] = op_file  # 解析后写回版本：运行与预览读同一个文件
        merged["fine"]["model_id"] = ranking.CREATOR_MODEL_ID
        merged["fine"]["inputs_file"] = op_file
    elif connector == cfg_mod.CREATOR_DISCOVERY_CONNECTOR:
        op_file = str(src_cfg.get("operator_file") or "").strip()
        _require_source_file(project_dir, source, op_file, extra_roots, "operator_file")
        src_cfg["operator_file"] = source["endpoint_or_path"]  # 解析后写回版本：运行与预览读同一个文件
        merged["fine"]["model_id"] = ranking.CREATOR_MODEL_ID
    elif connector == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
        # 严格禁止表单或配置自定义端点或凭据路径，始终固定官方 YouTube Data API v3 端点
        src_cfg["endpoint_or_path"] = yt_discovery.OFFICIAL_BASE_URL
        src_cfg.pop("api_key", None)
        src_cfg.pop("api_key_file", None)
        src_cfg.pop("credential_file", None)
        merged["fine"]["model_id"] = ranking.CREATOR_MODEL_ID
    elif spec["validate"] is not None:
        spec["validate"](source, merged, project_dir)

    # 路径 B YouTube 公开只读查询：校验关键词、频道公开国家、订阅数上下限
    if path_type == "creator" and connector == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
        raw_yt = merged["screening"].get("youtube_discovery")
        try:
            merged["screening"]["youtube_discovery"] = yt_discovery.normalize_filters(raw_yt, require_query=True)
        except yt_discovery.YouTubeConfigError as exc:
            raise WorkbenchError(str(exc)) from None
        merged["screening"].pop("creator_discovery", None)
    # 路径 B 按条件发现博主：筛选条件只认数据源登记的权限（不在此打开文件）；无筛选的历史配置不受影响
    elif path_type == "creator":
        merged["screening"].pop("youtube_discovery", None)
        raw_filters = merged["screening"].get("creator_discovery")
        if raw_filters or connector == cfg_mod.CREATOR_DISCOVERY_CONNECTOR:
            filters = _normalize_discovery_filters(raw_filters)
            if (discovery.used_fields(filters) or filters["platform"]) and connector != cfg_mod.CREATOR_DISCOVERY_CONNECTOR:
                raise WorkbenchError("博主筛选条件仅适用于「博主发现导出」类数据源；受众求购 / DIY 运营输入不按画像筛选。")
            blocked = discovery.filter_permission(source, filters)
            if blocked is not None:
                raise WorkbenchError(blocked["reason"])
            merged["screening"]["creator_discovery"] = filters

    screen_cfg = merged["screening"]
    screen_cfg["tender_deadline_enabled"] = bool(screen_cfg.get("tender_deadline_enabled", path_type == "procurement"))
    screen_cfg["tender_deadline_version"] = str(screen_cfg.get("tender_deadline_version") or "1.0.0").strip() or "1.0.0"
    eval_at = str(screen_cfg.get("evaluated_at") or "").strip()
    if eval_at:
        try:
            rules.parse_evaluated_at(eval_at)
        except ValueError as exc:
            raise WorkbenchError(f"初筛评估时点不合法：{exc}") from None
    screen_cfg["evaluated_at"] = eval_at
    screen_cfg["title_keywords"] = str(screen_cfg.get("title_keywords") or "").strip()
    screen_cfg["exclude_keywords"] = str(screen_cfg.get("exclude_keywords") or "").strip()
    raw_min = screen_cfg.get("min_amount")
    if raw_min in ("", None):
        screen_cfg["min_amount"] = None
    else:
        try:
            val = float(raw_min)
        except (TypeError, ValueError):
            raise WorkbenchError("最低金额门槛必须是数字") from None
        if val < 0:
            raise WorkbenchError("最低金额门槛不能为负数")
        screen_cfg["min_amount"] = val

    coarse_cfg = merged["coarse"]
    try:
        coarse_min = float(coarse_cfg.get("coarse_pass_min", 0.5))
    except (TypeError, ValueError):
        raise WorkbenchError("粗排通过阈值必须是 0–1 的数字") from None
    if not (0.0 <= coarse_min <= 1.0):
        raise WorkbenchError("粗排通过阈值必须在 0–1 之间")
    coarse_cfg["coarse_pass_min"] = coarse_min
    weights = coarse_cfg.get("weights") or {}
    norm_weights = {}
    for dim in ranking.DIMENSIONS:
        try:
            w = float(weights.get(dim, 0.25))
        except (TypeError, ValueError):
            raise WorkbenchError(f"粗排权重 {dim} 必须是正数") from None
        if w <= 0:
            raise WorkbenchError(f"粗排权重 {dim} 必须大于 0")
        norm_weights[dim] = w
    coarse_cfg["weights"] = norm_weights

    val_cfg = merged["validation"]
    try:
        q_hours = int(val_cfg.get("quote_deadline_hours", 72))
    except (TypeError, ValueError):
        raise WorkbenchError("报价时限（小时）必须是整数") from None
    if not (1 <= q_hours <= 24 * 365):
        raise WorkbenchError("报价时限必须在 1–8760 小时之间")
    val_cfg["quote_deadline_hours"] = q_hours
    val_cfg["default_owner"] = str(val_cfg.get("default_owner") or "ops-team").strip() or "ops-team"
    if path_type == "procurement" and conn is not None:
        _freeze_procurement_inputs_if_present(conn, project_dir, merged, extra_roots)
    return merged


# ---------------------------------------------------------------- 内置连接器实现（严格复用 CLI 模块）


def _preview_find_tender(
    wb: "WorkbenchStore",
    source: dict,
    *,
    stages: str | None = None,
    window_from: str | None = None,
    window_to: str | None = None,
    file_override: str | None = None,
    fetch_fn=None,
) -> dict:
    access_mode = source["access_mode"]
    if access_mode == "replay_file":
        rel = file_override or source["endpoint_or_path"]
        resolved = resolve_project_file(wb.project_dir, rel, wb.extra_roots)
        package = ocds.load_package(str(resolved))
        records = ocds.parse_package(package, source=find_tender.CONNECTOR, notice_url=find_tender.notice_url)
        items = [
            {
                "id": rec.release_id,
                "ocid": rec.ocid,
                "title": rec.title or "（无标题）",
                "buyer": rec.buyer_name or "—",
                "published_at": rec.release_date,
                "deadline": rec.tender_period_end or "—",
                "amount": f"{rec.amount:,.0f} {rec.currency or ''}".strip() if rec.amount is not None else "—",
                "url": rec.notice_url or "",
                "status": rec.tender_status or "—",
            }
            for rec in records[:10]
        ]
        return {
            "data_class": "replay",
            "data_class_label": DATA_CLASS_LABELS["replay"],
            "channel": INGEST_CHANNEL_LABELS["find_tender_replay"],
            "source_ref": rel,
            "total": len(records),
            "shown": len(items),
            "items": items,
            "note": "回放预览：直接复用 ocds.load_package / parse_package，不写数据库、不访问外网。",
        }

    src_cfg = source.get("config") or {}
    stage = (stages or src_cfg.get("stages") or "tender").strip()
    if stage not in find_tender.STAGES:
        raise WorkbenchError(f"Find a Tender stages 只能是 {', '.join(find_tender.STAGES)} 之一")
    max_window = int(src_cfg.get("max_window_minutes", 480))
    if window_from and window_to:
        u_from, u_to = window_from.strip(), window_to.strip()
        start = find_tender.parse_time(u_from)
        end = find_tender.parse_time(u_to)
        if end <= start:
            raise WorkbenchError("预览窗口终点必须晚于起点")
        if end - start > timedelta(minutes=max_window):
            raise WorkbenchError(f"预览窗口宽度超过 max_window_minutes={max_window}")
    else:
        now = harvest.source_now()
        minutes = min(int(src_cfg.get("default_preview_window_minutes", 60)), max_window)
        start = now - timedelta(minutes=minutes)
        u_from, u_to = find_tender.format_time(start), find_tender.format_time(now)

    page_size = min(int(src_cfg.get("page_size", 10)), 20)
    url = find_tender.page_url(stages=stage, updated_from=u_from, updated_to=u_to, limit=page_size)
    fetcher = fetch_fn or harvest.http_get
    raw_bytes = fetcher(url)
    try:
        package = json.loads(raw_bytes)
    except ValueError as exc:
        raise WorkbenchError(f"Find a Tender 响应不是合法 JSON：{exc}") from None
    records = ocds.parse_package(package, source=find_tender.CONNECTOR, notice_url=find_tender.notice_url)
    items = [
        {
            "id": rec.release_id,
            "ocid": rec.ocid,
            "title": rec.title or "（无标题）",
            "buyer": rec.buyer_name or "—",
            "published_at": rec.release_date,
            "deadline": rec.tender_period_end or "—",
            "amount": f"{rec.amount:,.0f} {rec.currency or ''}".strip() if rec.amount is not None else "—",
            "url": rec.notice_url or "",
            "status": rec.tender_status or "—",
        }
        for rec in records[:10]
    ]
    return {
        "data_class": "real",
        "data_class_label": DATA_CLASS_LABELS["real"],
        "channel": INGEST_CHANNEL_LABELS["find_tender_api"],
        "source_ref": f"stages={stage}, window={u_from}..{u_to}",
        "request_url": url,
        "total": len(records),
        "shown": len(items),
        "items": items,
        "note": "真实官方公开接口单页预览（已计入数据源频率统计，不入池）。采购分类和关键词的官方网页补查仍为人工步骤。",
    }


def _preview_operator(wb: "WorkbenchStore", source: dict, *, file_override: str | None = None, **kwargs) -> dict:
    rel = file_override or source["endpoint_or_path"]
    resolved = resolve_project_file(wb.project_dir, rel, wb.extra_roots)
    inputs = creator.load_inputs(str(resolved))
    # 授权已过、文件已打开并解析：按文件内真实 data_class 核对。显式 --replay 下 operational 文件
    # 不得输出任何运营明细（与 start_run 的阻断同等）；simulated 与普通模式的运营文件照常预览。
    # file_override 指向的文件同样经过这里，不能借预览绕过。
    block = wb.replay_block(source, inputs_data_class=inputs["data_class"])
    if block is not None:
        raise _PreviewBlocked(block)
    items = []
    for cand in inputs["candidates"][:10]:
        gate = creator.gate_candidate(cand)
        sig_total = sum(s["count"] for s in cand["demand"]["audience_signals"])
        items.append(
            {
                "id": cand["candidate_id"],
                "ocid": cand["creator"]["handle"],
                "title": f"{cand['creator']['handle']}（{cand['creator']['platform']}）· 受众信号 {sig_total}",
                "buyer": cand["creator"]["creator_id"],
                "published_at": inputs["data_class"],
                "deadline": f"门禁：{gate.status}",
                "amount": f"{cand['product'].get('creator_quantity', '未知')} 件",
                "url": "",
                "status": gate.reason,
            }
        )
    data_class = inputs["data_class"]
    return {
        "data_class": data_class,
        "data_class_label": DATA_CLASS_LABELS.get(data_class, data_class),
        "channel": INGEST_CHANNEL_LABELS["creator_operator_file"],
        "source_ref": f"{rel} (sha256:{inputs['sha256'][:12]})",
        "total": len(inputs["candidates"]),
        "shown": len(items),
        "items": items,
        "note": inputs["note"],
    }


def _scout_file_input(src_cfg: dict, source: dict) -> str:
    """Scout 配置里的文件路径：回放包 / 运营输入取各自字段，博主发现导出固定跟随来源文件。"""

    if source.get("access_mode") == discovery.ACCESS_MODE:
        return source.get("endpoint_or_path") or ""
    if source.get("access_mode") == "replay_file":
        return src_cfg.get("replay_file") or ""
    return src_cfg.get("operator_file") or ""


def _normalize_discovery_filters(raw) -> dict:
    try:
        return discovery.normalize_filters(raw)
    except discovery.DiscoveryError as exc:
        raise WorkbenchError(str(exc)) from None


def _discovery_permission(source: dict, config: dict) -> dict | None:
    """采集前的字段权限核对：只读数据源登记，不打开文件。通过返回 None。"""

    filters = _normalize_discovery_filters((config.get("screening") or {}).get("creator_discovery"))
    blocked = discovery.filter_permission(source, filters)
    if blocked is not None:
        blocked["checked_at"] = utc_now()
    return blocked


def check_discovery_platform(source: dict, doc: dict) -> None:
    """导出文件声明的平台必须等于数据源登记的平台；未登记平台的数据源不能用于按条件发现。"""

    registered = str((source.get("config") or {}).get("platform") or "").strip().lower()
    if not registered:
        raise WorkbenchError(f"数据源「{source['name']}」未登记导出平台，不能用于按条件发现博主。")
    if doc["platform"] != registered:
        raise WorkbenchError(
            f"导出文件声明的平台 {doc['platform']} 与数据源「{source['name']}」登记的平台 {registered} 不一致，已拒绝读取。"
        )


def _assert_discovery_input(project_dir: Path, source: dict, input_ref: str, extra_roots=()) -> None:
    """博主发现导出只能读取数据源登记的那个文件：覆盖路径或重试都不能借该来源的授权读项目内其他文件。"""

    try:
        given = resolve_project_file(project_dir, input_ref, extra_roots)
        registered = resolve_project_file(project_dir, source["endpoint_or_path"], extra_roots)
    except WorkbenchError:
        raise WorkbenchError("博主发现导出的输入路径无效：只能使用数据源登记的导出文件。") from None
    if given != registered:
        raise WorkbenchError(
            f"博主发现导出只能读取数据源登记的文件（{source['endpoint_or_path']}），已拒绝读取 {input_ref}。"
        )


def _freeze_discovery_text(source: dict, raw_text: str) -> str:
    """博主发现导出只冻结**脱敏后**的内容：未授权字段的值、禁止留存的快照原数都不进入冻结输入。"""

    doc = discovery.parse_export(raw_text)
    check_discovery_platform(source, doc)
    doc["source_ref"] = {"source_id": source["source_id"], "file": source["endpoint_or_path"], "platform": doc["platform"]}
    redacted = discovery.redact(doc, (source.get("config") or {}).get("field_permissions"))
    return discovery.redacted_text(redacted)[0]


def _load_frozen_discovery_doc(wb: "WorkbenchStore", run_row: dict, source: dict) -> tuple[dict, dict]:
    """运行与重试只读冻结的脱敏输入并核对 sha256；不重读磁盘文件，避免越权补全或被替换。"""

    expected = run_row["input_sha256"]
    with wb._conn() as conn:
        row = conn.execute("SELECT raw_text FROM frozen_inputs WHERE sha256 = ?", (expected,)).fetchone()
    if row is None:
        raise WorkbenchError(f"未找到冻结的博主发现导出输入（sha256 {expected[:12]}），拒绝用当前磁盘文件替代")
    if text_sha256(row[0]) != expected:
        raise WorkbenchError("冻结的博主发现导出输入 sha256 校验失败，拒绝读取")
    doc = json.loads(row[0])
    # 冻结内容必须就是本数据源登记的那份导出：不能借本来源的权限评估为别的来源冻结的输入
    ref = doc.get("source_ref") or {}
    if ref.get("source_id") != run_row["source_id"] or ref.get("file") != source["endpoint_or_path"]:
        raise WorkbenchError("冻结的博主发现导出来源引用与本次运行的数据源不一致，拒绝读取")
    return doc, {"status": "frozen_redacted", "expected_sha256": expected, "note": "已按冻结的脱敏导出复现"}


def _read_discovery_source_text(wb: "WorkbenchStore", source: dict, file_override: str | None = None) -> tuple[str, str, dict]:
    """**只读一次**数据源登记的导出文件：返回 (相对路径, 文件文本, 解析结果) 并核对平台。

    同一份文本同时用于回放分类、字段权限脱敏与冻结输入，避免先查分类、再读文件时文件已被替换。
    file_override 指向其他文件时直接拒绝，不打开。
    """

    rel = source["endpoint_or_path"]
    if file_override:
        _assert_discovery_input(wb.project_dir, source, file_override, wb.extra_roots)
    resolved = resolve_project_file(wb.project_dir, rel, wb.extra_roots)
    try:
        text = resolved.read_text(encoding="utf-8")
        doc = discovery.parse_export(text)
    except discovery.DiscoveryError as exc:
        raise WorkbenchError(str(exc)) from None
    check_discovery_platform(source, doc)
    return rel, text, doc


def _read_discovery_source_file(wb: "WorkbenchStore", source: dict, file_override: str | None = None) -> tuple[str, dict]:
    rel, _, doc = _read_discovery_source_text(wb, source, file_override)
    return rel, doc


def _discovery_as_of(evaluated_at: str | None) -> datetime:
    """预览的评估时点与正式运行同源：版本配置显式指定则用它，否则取当前 UTC（运行时冻结）。"""

    text = (evaluated_at or "").strip()
    return rules.parse_evaluated_at(text) if text else datetime.now(timezone.utc).replace(microsecond=0)


def _preview_creator_discovery(
    wb: "WorkbenchStore", source: dict, *, file_override: str | None = None, filters: dict | None = None,
    evaluated_at: str | None = None, **kwargs
) -> dict:
    """与正式运行共用同一份 parse_export → redact → evaluate_accounts 和同一评估时点；预览不写库。"""

    rel, doc = _read_discovery_source_file(wb, source, file_override)
    block = wb.replay_block(source, inputs_data_class=doc["data_class"])
    if block is not None:
        raise _PreviewBlocked(block)
    cfg = _normalize_discovery_filters(filters)
    if cfg["platform"] and cfg["platform"] != doc["platform"]:
        raise WorkbenchError(f"筛选平台 {cfg['platform']} 与导出文件的平台 {doc['platform']} 不一致")
    redacted = discovery.redact(doc, (source.get("config") or {}).get("field_permissions"))
    result = discovery.evaluate_accounts(redacted, cfg, _discovery_as_of(evaluated_at))
    data_class = doc["data_class"]
    return {
        "data_class": data_class,
        "data_class_label": DATA_CLASS_LABELS.get(data_class, data_class),
        "channel": INGEST_CHANNEL_LABELS["creator_discovery_export"],
        "source_ref": f"{rel} (sha256:{doc['sha256'][:12]})",
        "total": result["total"],
        "shown": len(result["accounts"]),
        "items": [
            {
                "id": acc["account_key"],
                "ocid": acc["platform"],
                "title": f"{acc['handle']}（{acc['platform']}）· {discovery.OUTCOME_LABELS[acc['outcome']]}",
                "buyer": acc["account_id"],
                "published_at": data_class,
                "deadline": "；".join(acc["gaps"])[:80] or "—",
                "amount": discovery.OUTCOME_LABELS[acc["outcome"]],
                "url": "",
                "status": acc["reason"][:160],
            }
            for acc in result["accounts"][:10]
        ],
        "note": (doc["note"] or "") + " 预览与正式运行使用同一筛选逻辑；预览不写库。",
        "discovery": result,
        "evaluated_at_mode": "configured" if (evaluated_at or "").strip() else "runtime_frozen",
    }


def _evaluate_extra_filters(evidence_row, screening_cfg: dict) -> tuple[str, str]:
    """对公告行执行可配置附加条件（标题关键词/排除词/最低金额），返回 (pass|reject|verify, reason)。"""

    title = (evidence_row["title"] or "").lower()
    keywords = _parse_keywords(screening_cfg.get("title_keywords"))
    excludes = _parse_keywords(screening_cfg.get("exclude_keywords"))
    min_amount = screening_cfg.get("min_amount")

    for kw in excludes:
        if kw.lower() in title:
            return "reject", f"命中排除关键词「{kw}」"
    if keywords:
        matched = [kw for kw in keywords if kw.lower() in title]
        if not matched:
            return "reject", f"标题未命中任一关键词（{', '.join(keywords)}）"
    if min_amount is not None:
        amount = evidence_row["amount"]
        if amount is None:
            return "verify", f"公告缺少金额，无法核对最低金额门槛 {min_amount:,.0f}"
        if float(amount) < float(min_amount):
            return "reject", f"公告金额 {float(amount):,.0f} 低于门槛 {float(min_amount):,.0f}"
    parts = []
    if keywords:
        matched = [kw for kw in keywords if kw.lower() in title]
        parts.append(f"命中关键词「{', '.join(matched)}」")
    if min_amount is not None:
        parts.append(f"满足最低金额 {float(min_amount):,.0f}")
    return "pass", "；".join(parts) if parts else "未设置额外过滤条件"


def _latest_row(rows) -> sqlite3.Row | None:
    if not rows:
        return None
    return max(rows, key=lambda r: (r["release_date"], r["release_id"]))


def _row_lot_ids(row) -> set[str]:
    """证据行原文里该公告涉及的标段 id；解析失败返回空集（按整包处理）。"""

    try:
        tender = json.loads(row["raw_json"]).get("tender") or {}
        return {str(lot.get("id") or "") for lot in tender.get("lots") or [] if isinstance(lot, dict)}
    except (ValueError, AttributeError, TypeError):
        return set()


def _rows_for_round_lot(draft, row_by_rid: dict) -> list:
    """按目标 round/lot 选证据行：只取规则为该 (ocid, round_id, lot_id) 引用的公告，且
    observed_at 与 release_date 均不晚于冻结的 evaluated_at。未来公告或别轮次的更正不会进入。"""

    eval_dt = rules.parse_evaluated_at(draft.evaluated_at)
    chosen = []
    for ref in draft.evidence_refs:
        row = row_by_rid.get(ref.release_id)
        if row is None:
            continue
        if rules.parse_utc_timestamp(row["observed_at"]) > eval_dt:
            continue
        if rules.parse_utc_timestamp(row["release_date"]) > eval_dt:
            continue
        if draft.lot_id != rules.WHOLE_LOT and _row_lot_ids(row) and draft.lot_id not in _row_lot_ids(row):
            continue
        chosen.append(row)
    return chosen


def _display_row(draft, row_by_rid: dict):
    """标题、买家、金额、附加规则统一取自 _rows_for_round_lot 选出的最新一行。"""

    rows = _rows_for_round_lot(draft, row_by_rid)
    return _latest_row(rows) if rows else None


def _derive_draft(draft, extra_status: str, extra_reason: str):
    """把附加条件合并进规则草稿本身（而不是在入库之后改结果），使 record_screening
    据最终结论开/关核实任务：缺最低金额 → verify 任务；硬拒词/金额不足 → reject 且无未结任务。"""

    reasons = [f"[截止时间规则 {draft.rule_version}] {draft.reason}"]
    outcome, reason_code = draft.outcome, draft.reason_code
    if outcome == "pass" and extra_status != "pass":
        outcome = extra_status
        reason_code = "extra_filter_" + ("verify" if extra_status == "verify" else "reject")
        reasons.append(f"[附加条件] {extra_reason}")
    elif extra_reason and extra_reason != "未设置额外过滤条件":
        reasons.append(f"[附加条件] {extra_reason}")
    return dataclasses.replace(draft, outcome=outcome, reason_code=reason_code, reason="；".join(reasons))


def _run_find_tender(
    wb: "WorkbenchStore",
    *,
    run_row: dict,
    source: dict,
    version: dict,
    pool_db: Path,
    fetch_fn=None,
    after_pool_commit_hook=None,
) -> tuple[dict, list[dict], list[dict]]:
    """Find a Tender 执行：
    - 在线分页模式按每次实际 HTTP 请求调用原子限流（manages_own_rate_limit）。
    - 回放模式在重试时优先核对原 input_sha256 并使用冻结原件，磁盘同名替换后仍可核对与复现。
    - 当批成员严格按本次实际取得的公告 OCID 选取（空窗口产出 0 条），但对该成员评估截止时间
      硬规则时仍读取池中截至 evaluated_at 已知的先前公告以正确处理更正公告；结果分别记录
      batch_release_ids（当次命中）与 decision_evidence_refs（决定依据）。
    """

    config = version["config"]
    src_cfg = config["source"]
    screen_cfg = config["screening"]
    access_mode = source["access_mode"]

    observed_at = run_row["observed_at"]
    eval_text = run_row["evaluated_at"]
    eval_dt = rules.parse_evaluated_at(eval_text)
    eval_str = ocds.format_utc(eval_dt)
    window_mode = run_row["window_mode"]
    window_from = run_row.get("window_from")
    window_to = run_row.get("window_to")
    input_ref = run_row.get("input_ref")
    expected_sha = run_row.get("input_sha256")

    conn = pool_store.connect(str(pool_db))
    try:
        pages_count = 0
        http_requests_count = 0
        records = []
        inserted = 0
        existing = 0
        skipped_reason = ""
        input_verification = {"status": "n/a", "expected_sha256": expected_sha, "disk_sha256": None, "note": ""}

        if access_mode == "replay_file":
            current = wb.get_source(source["source_id"])
            auth_now = check_source_authorization(current, src_cfg.get("purpose") or "procurement_scouting")
            if not auth_now["allowed"]:
                raise _AuthRevoked(auth_now)
            rate = wb.acquire_rate_limit(source["source_id"], current["rate_limit_per_hour"], run_row["trigger_kind"])
            if not rate["allowed"]:
                raise _RateLimitBlocked(rate)
            rel = input_ref or src_cfg.get("replay_file") or source["endpoint_or_path"]
            raw_text, input_verification = wb._load_verified_input_text(rel, expected_sha)
            try:
                package = json.loads(raw_text)
            except ValueError as exc:
                raise ocds.OcdsError(f"回放来源包不是合法 JSON：{exc}") from None
            records = ocds.parse_package(
                package, source=find_tender.CONNECTOR, notice_url=find_tender.notice_url
            )
            inserted, existing = pool_store.ingest(
                conn, records, observed_at=observed_at, config_version=version["version_tag"]
            )
            input_ref = rel
            if after_pool_commit_hook is not None:
                after_pool_commit_hook(run_row["run_id"])
        else:
            stages = src_cfg.get("stages") or "tender"
            page_size = int(src_cfg.get("page_size", 20))
            scope = (find_tender.CONNECTOR, find_tender.API_URL, stages)
            if window_mode == "auto_empty" or not (window_from and window_to):
                skipped_reason = f"增量窗口已追平至 {window_from or src_cfg.get('initial_from')}，本轮未发请求"
            else:
                base_fetch = fetch_fn or harvest.http_get

                def metered_fetch(url: str) -> bytes:
                    nonlocal http_requests_count
                    # 每一页取数前都重读当前授权：运行中途被改为禁止/缺少授权的来源，下一页即停，不再发请求
                    current = wb.get_source(source["source_id"])
                    purpose_now = src_cfg.get("purpose") or "procurement_scouting"
                    auth_now = check_source_authorization(current, purpose_now)
                    if auth_now["allowed"]:
                        auth_now = wb.replay_block(current) or auth_now  # 模块级函数：store 是 wb，不是 self
                    if not auth_now["allowed"]:
                        raise _AuthRevoked(auth_now)
                    rate = wb.acquire_rate_limit(
                        source["source_id"], current["rate_limit_per_hour"], run_row["trigger_kind"]
                    )
                    if not rate["allowed"]:
                        raise _RateLimitBlocked(rate)
                    http_requests_count += 1
                    return base_fetch(url)

                pages = harvest.collect(
                    window_from,
                    window_to,
                    stages=stages,
                    page_size=page_size,
                    fetch=metered_fetch,
                )
                pages_count = len(pages)
                records = [
                    rec
                    for page in pages
                    for rec in ocds.parse_package(
                        page.package,
                        source=find_tender.CONNECTOR,
                        notice_url=find_tender.notice_url,
                    )
                ]
                conn.execute("BEGIN")
                inserted, existing = pool_store.ingest(
                    conn,
                    records,
                    observed_at=observed_at,
                    config_version=version["version_tag"],
                    commit=False,
                )
                if window_mode == "auto":
                    pool_store.complete_window(
                        conn,
                        *scope,
                        updated_to=window_to,
                        config_version=version["version_tag"],
                        completed_at=observed_at,
                    )
                conn.commit()
                if after_pool_commit_hook is not None:
                    after_pool_commit_hook(run_row["run_id"])

        processes_total, evidence_total = pool_store.counts(conn)

        # 当批成员严格按本次实际取得的公告选取；若空窗口或 0 条公告则 batch_ocids 为空
        batch_key_set = {(rec.source, rec.ocid, rec.release_id) for rec in records}
        batch_ocids = sorted({rec.ocid for rec in records})

        frozen_evidence_map: dict[tuple[str, str, str], dict] = {}
        batch_rows_by_ocid: dict[str, list[sqlite3.Row]] = {}
        known_rows_by_ocid: dict[str, list[sqlite3.Row]] = {}

        def _register_frozen(row: sqlite3.Row, role: str) -> None:
            k = (row["source"], row["ocid"], row["release_id"])
            if k in frozen_evidence_map:
                if role == "batch_hit":
                    frozen_evidence_map[k]["role"] = "batch_hit"
                return
            frozen_evidence_map[k] = {
                "source": row["source"],
                "ocid": row["ocid"],
                "release_id": row["release_id"],
                "role": role,
                "release_date": row["release_date"],
                "observed_at": row["observed_at"],
                "buyer_id": row["buyer_id"] or "",
                "buyer_name": row["buyer_name"] or "",
                "raw_sha256": text_sha256(row["raw_json"]),
            }

        for ocid in batch_ocids:
            all_rows = pool_store.get_evidence(conn, find_tender.CONNECTOR, ocid)
            known_rows_by_ocid[ocid] = all_rows
            hit_rows = [
                r for r in all_rows if (r["source"], r["ocid"], r["release_id"]) in batch_key_set
            ]
            batch_rows_by_ocid[ocid] = hit_rows
            for r in hit_rows:
                _register_frozen(r, "batch_hit")

        items: list[dict] = []
        drafts = []

        if screen_cfg.get("tender_deadline_enabled", True):
            for ocid in batch_ocids:
                # 更正公告须结合截至评估时点已知的先前公告评估截止时间（rules.evaluate_process_deadline
                # 内部会按 observed_at <= eval_dt 且 release_date <= eval_dt 过滤）
                ev_rows = known_rows_by_ocid.get(ocid) or []
                if not ev_rows:
                    continue
                drafts.extend(
                    rules.evaluate_process_deadline(
                        source=find_tender.CONNECTOR,
                        ocid=ocid,
                        evidence_rows=ev_rows,
                        evaluated_at=eval_dt,
                        rule_version=screen_cfg.get("tender_deadline_version") or "1.0.0",
                    )
                )
            # 先把附加条件合并进每个草稿，再入库：record_screening 按最终结论决定任务开关
            merged_drafts = []
            rule_outcome_by_key = {}
            for draft in drafts:
                rule_outcome_by_key[f"{draft.ocid}|{draft.round_id}|{draft.lot_id}"] = draft.outcome
                all_rows = known_rows_by_ocid.get(draft.ocid) or []
                row_by_rid = {r["release_id"]: r for r in all_rows}
                disp = _display_row(draft, row_by_rid)
                extra_status, extra_reason = _evaluate_extra_filters(disp, screen_cfg) if disp else ("pass", "")
                merged_drafts.append(_derive_draft(draft, extra_status, extra_reason))
            outcomes = pool_store.record_screening(
                conn,
                merged_drafts,
                config_version=version["version_tag"],
                recorded_at=utc_now(),
                replay_only=False,
            )
            for out in outcomes:
                draft = out.draft
                hit_rows = batch_rows_by_ocid.get(draft.ocid) or []
                all_rows = known_rows_by_ocid.get(draft.ocid) or []
                row_by_rid = {r["release_id"]: r for r in all_rows}
                decision_refs = [ref.to_dict() for ref in draft.evidence_refs]
                basis_rids = []
                for ref in decision_refs:
                    rid = ref["release_id"]
                    if rid not in basis_rids:
                        basis_rids.append(rid)
                    if rid in row_by_rid:
                        _register_frozen(row_by_rid[rid], "prior_decision_basis")

                # 展示字段只取目标 round/lot、且不晚于冻结评估时点的证据；未来或别轮更正不进入
                latest = _display_row(draft, row_by_rid)
                extra_status = "verify" if draft.reason_code == "extra_filter_verify" else (
                    "reject" if draft.reason_code == "extra_filter_reject" else "pass"
                )
                final_outcome = draft.outcome
                reasons = [draft.reason]

                batch_rids = [r["release_id"] for r in hit_rows]
                combined_rids = list(dict.fromkeys(batch_rids + basis_rids))
                items.append(
                    {
                        "item_key": f"{draft.ocid}|{draft.round_id}|{draft.lot_id}",
                        "ocid": draft.ocid,
                        "round_id": draft.round_id,
                        "lot_id": draft.lot_id,
                        "title": (latest["title"] if latest else "") or "（无标题）",
                        "buyer_id": (latest["buyer_id"] if latest else "") or "",
                        "buyer": (latest["buyer_name"] if latest else "") or "—",
                        "notice_url": (latest["notice_url"] if latest else "") or "",
                        "deadline_raw": draft.deadline_raw or "—",
                        "rule_outcome": rule_outcome_by_key.get(f"{draft.ocid}|{draft.round_id}|{draft.lot_id}", draft.outcome),
                        "extra_outcome": extra_status,
                        "final_outcome": final_outcome,
                        "reason_code": draft.reason_code,
                        "reason": "；".join(reasons),
                        "decision_id": out.decision_id,
                        "task_id": out.task_id,
                        "task_action": out.task_action,
                        "evidence_count": len(combined_rids),
                        "batch_release_ids": batch_rids,
                        "basis_release_ids": basis_rids,
                        "release_ids": combined_rids,
                        "decision_evidence_refs": decision_refs,
                    }
                )
        else:
            for ocid in batch_ocids:
                hit_rows = batch_rows_by_ocid.get(ocid) or []
                latest = _latest_row(hit_rows)
                if latest is None:
                    continue
                extra_status, extra_reason = _evaluate_extra_filters(latest, screen_cfg)
                reasons = ["[截止时间规则] 已停用"]
                if extra_reason:
                    reasons.append(f"[附加条件] {extra_reason}")
                batch_rids = [r["release_id"] for r in hit_rows]
                items.append(
                    {
                        "item_key": f"{ocid}|*|*",
                        "ocid": ocid,
                        "round_id": "*",
                        "lot_id": "*",
                        "title": latest["title"] or "（无标题）",
                        "buyer_id": latest["buyer_id"] or "",
                        "buyer": latest["buyer_name"] or "—",
                        "notice_url": latest["notice_url"] or "",
                        "deadline_raw": latest["tender_period_end"] or "—",
                        "rule_outcome": "disabled",
                        "extra_outcome": extra_status,
                        "final_outcome": extra_status,
                        "reason_code": "rule_disabled",
                        "reason": "；".join(reasons),
                        "decision_id": None,
                        "task_id": None,
                        "task_action": "none",
                        "evidence_count": len(batch_rids),
                        "batch_release_ids": batch_rids,
                        "basis_release_ids": [],
                        "release_ids": batch_rids,
                        "decision_evidence_refs": [],
                    }
                )

        open_tasks, resolved_tasks = pool_store.task_counts(conn, source=find_tender.CONNECTOR)
    finally:
        conn.close()

    frozen_evidence_keys = list(frozen_evidence_map.values())
    counts_by_outcome = {"pass": 0, "reject": 0, "verify": 0}
    for it in items:
        if it["final_outcome"] in counts_by_outcome:
            counts_by_outcome[it["final_outcome"]] += 1

    summary = {
        "path_type": "procurement",
        "pages": pages_count,
        "http_requests": http_requests_count,
        "parsed": len(records),
        "inserted": inserted,
        "existing": existing,
        "batch_processes": len(batch_ocids),
        "batch_evidence": sum(1 for e in frozen_evidence_keys if e["role"] == "batch_hit"),
        "frozen_evidence_total": len(frozen_evidence_keys),
        "pool_processes_total": processes_total,
        "pool_evidence_total": evidence_total,
        "processes_total": len(batch_ocids),
        "evidence_total": len(frozen_evidence_keys),
        "evaluated_items": len(items),
        "passed": counts_by_outcome["pass"],
        "rejected": counts_by_outcome["reject"],
        "verify": counts_by_outcome["verify"],
        "blocked": 0,
        "open_verify_tasks": open_tasks,
        "resolved_verify_tasks": resolved_tasks,
        "evaluated_at": eval_str,
        "evaluated_at_mode": run_row["evaluated_at_mode"],
        "observed_at": observed_at,
        "window_mode": window_mode,
        "window_from": window_from,
        "window_to": window_to,
        "input_ref": input_ref,
        "input_sha256": expected_sha,
        "input_verification": input_verification,
        "skipped_reason": skipped_reason,
    }
    return summary, items, frozen_evidence_keys


def _run_operator_creator(
    wb: "WorkbenchStore",
    *,
    run_row: dict,
    source: dict,
    version: dict,
    pool_db: Path,
    fetch_fn=None,
    after_pool_commit_hook=None,
) -> tuple[dict, list[dict], list[dict]]:
    rate = wb.acquire_rate_limit(source["source_id"], source["rate_limit_per_hour"], run_row["trigger_kind"])
    if not rate["allowed"]:
        raise _RateLimitBlocked(rate)

    config = version["config"]
    src_cfg = config["source"]
    coarse_cfg = config["coarse"]
    val_cfg = config["validation"]

    rel = run_row.get("input_ref") or src_cfg.get("operator_file") or source["endpoint_or_path"]
    expected_sha = run_row.get("input_sha256")
    raw_text, input_verification = wb._load_verified_input_text(rel, expected_sha)

    # 通过临时文件或内存解析交给 creator.load_inputs 复用完全相同的校验逻辑
    import tempfile
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False) as tmp:
        tmp.write(raw_text)
        tmp_path = tmp.name
    try:
        inputs = creator.load_inputs(tmp_path)
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    cand_by_id = {c["candidate_id"]: c for c in inputs["candidates"]}
    # 显式 --replay：核对文件内 data_class；operational 在任何评估/冻结之前阻断
    op_block = wb.replay_block(source, inputs_data_class=inputs["data_class"])
    if op_block is not None:
        raise _AuthRevoked(op_block)
    eval_text = run_row["evaluated_at"]
    eval_dt = rules.parse_evaluated_at(eval_text)
    eval_str = ocds.format_utc(eval_dt)

    ranking_cfg = cfg_mod.Ranking(
        model_id=ranking.CREATOR_MODEL_ID,
        inputs=None,
        weights=dict(coarse_cfg["weights"]),
        supply_fit_scores=dict(coarse_cfg["supply_fit_scores"]),
        coarse_pass_min=float(coarse_cfg["coarse_pass_min"]),
    )
    runtime_cfg = cfg_mod.Config(
        path=f"workbench:{version['version_id']}",
        version=version["version_tag"],
        connector=cfg_mod.OPERATOR_CONNECTOR,
        replay_file=None,
        api=None,
        operator_file=rel,
        database=None,
        screening=None,
        ranking=ranking_cfg,
        validation=cfg_mod.Validation(quote_deadline_hours=int(val_cfg["quote_deadline_hours"])),
    )

    result = creator.rank_candidates(
        config=runtime_cfg,
        ranking_cfg=ranking_cfg,
        inputs=inputs,
        evaluated_at_str=eval_str,
        evaluated_at=eval_dt,
    )

    items: list[dict] = []
    frozen_evidence_keys: list[dict] = []
    counts = {"pass": 0, "verify": 0, "blocked": 0, "reject": 0}
    for entry in result["entries"]:
        gate_status = entry["gate"]["status"]
        if gate_status == "blocked":
            final_outcome = "blocked"
        elif gate_status == "verify":
            final_outcome = "verify"
        elif not entry["coarse_pass"]:
            final_outcome = "reject"
        else:
            final_outcome = "pass"
        counts[final_outcome] += 1
        model_mid_net = None
        if entry["model"] and entry["model"]["status"] == "modelled":
            model_mid_net = entry["model"]["scenario_mid"]["net"]
        reason_parts = [
            f"[授权门禁 {gate_status}] {entry['gate']['reason']}",
            f"[粗排] 综合分 {entry['coarse']['weighted']:.3f}（阈值 {ranking_cfg.coarse_pass_min:.2f}，{'通过' if entry['coarse_pass'] else '未达阈值'}）",
            f"[下一步] {entry['next_step']}",
        ]
        raw_cand = cand_by_id[entry["candidate_id"]]
        cand_json = canonical_json(raw_cand)
        auth_json = canonical_json(raw_cand["authorization"])
        cand_sha = text_sha256(cand_json)
        auth_sha = text_sha256(auth_json)

        items.append(
            {
                "item_key": entry["candidate_id"],
                "ocid": entry["candidate_id"],
                "round_id": entry["creator"]["platform"],
                "lot_id": entry["stage"],
                "title": f"{entry['creator']['handle']} · 信号 {entry['signal_count']} 条 · 阶段 {entry['stage']}",
                "buyer_id": entry["creator"]["creator_id"],
                "buyer": entry["creator"]["handle"],
                "notice_url": "",
                "deadline_raw": entry["gate"]["evidence_ref"],
                "rule_outcome": gate_status,
                "extra_outcome": "pass" if entry["coarse_pass"] else "reject",
                "final_outcome": final_outcome,
                "reason_code": entry["gate"]["reason_code"],
                "reason": "；".join(reason_parts),
                "coarse_score": entry["coarse"]["weighted"],
                "model_mid_net": model_mid_net,
                "currency": inputs["currency"],
                "evidence_count": entry["signal_count"],
                "batch_release_ids": [entry["gate"]["evidence_ref"]],
                "basis_release_ids": [entry["gate"]["evidence_ref"]],
                "release_ids": [entry["gate"]["evidence_ref"]],
                "decision_evidence_refs": [
                    {
                        "release_id": entry["gate"]["evidence_ref"],
                        "role": "authorization",
                        "field_path": "authorization",
                        "raw_value": auth_sha,
                    }
                ],
            }
        )
        # 冻结该候选完整原件与授权原件及哈希，磁盘同名文件被替换后仍可复查且绝不越权补全
        frozen_evidence_keys.append(
            {
                "source": cfg_mod.OPERATOR_CONNECTOR,
                "candidate_id": entry["candidate_id"],
                "buyer_id": entry["creator"]["creator_id"],
                "buyer_name": entry["creator"]["handle"],
                "evidence_ref": entry["gate"]["evidence_ref"],
                "data_class": inputs["data_class"],
                "currency": inputs["currency"],
                "inputs_sha256": inputs["sha256"],
                "input_ref": rel,
                "final_outcome": final_outcome,
                "authorization_raw_json": auth_json,
                "authorization_sha256": auth_sha,
                "candidate_raw_json": cand_json,
                "candidate_sha256": cand_sha,
            }
        )

    summary = {
        "path_type": "creator",
        "data_class": inputs["data_class"],
        "inputs_sha256": inputs["sha256"],
        "inputs_note": inputs["note"],
        "input_verification": input_verification,
        "parsed": len(items),
        "inserted": 0,
        "existing": len(items),
        "batch_processes": len(items),
        "batch_evidence": sum(it["evidence_count"] for it in items),
        "processes_total": len(items),
        "evidence_total": sum(it["evidence_count"] for it in items),
        "evaluated_items": len(items),
        "passed": counts["pass"],
        "rejected": counts["reject"],
        "verify": counts["verify"],
        "blocked": counts["blocked"],
        "evaluated_at": eval_str,
        "evaluated_at_mode": run_row["evaluated_at_mode"],
        "observed_at": run_row["observed_at"],
        "input_ref": rel,
        "coarse_pass_min": ranking_cfg.coarse_pass_min,
        "model_id": result["model_id"],
    }
    return summary, items, frozen_evidence_keys


def _run_creator_discovery(
    wb: "WorkbenchStore",
    *,
    run_row: dict,
    source: dict,
    version: dict,
    pool_db: Path,
    fetch_fn=None,
    after_pool_commit_hook=None,
) -> tuple[dict, list[dict], list[dict]]:
    """按条件发现博主：只评估冻结的脱敏导出。命中画像只是发现的账号，不是需求商机，也不产生买家确认。"""

    rate = wb.acquire_rate_limit(source["source_id"], source["rate_limit_per_hour"], run_row["trigger_kind"])
    if not rate["allowed"]:
        raise _RateLimitBlocked(rate)

    config = version["config"]
    filters = _normalize_discovery_filters((config.get("screening") or {}).get("creator_discovery"))
    doc, input_verification = _load_frozen_discovery_doc(wb, run_row, source)
    check_discovery_platform(source, doc)
    # 冻结时授权 ∩ 当前来源授权：重试或撤权后，只展示的字段也不返回曾授权的旧值
    doc = discovery.reapply_permissions(doc, (source.get("config") or {}).get("field_permissions"))
    # 显式 --replay：operational 导出与运营输入同等对待，在任何评估之前阻断
    op_block = wb.replay_block(source, inputs_data_class=doc["data_class"])
    if op_block is not None:
        raise _AuthRevoked(op_block)
    result = discovery.evaluate_accounts(
        doc, filters, rules.parse_evaluated_at(run_row["evaluated_at"])
    )

    items: list[dict] = []
    for acc in result["accounts"]:
        final_outcome = discovery.OUTCOME_TO_RUN[acc["outcome"]]
        items.append(
            {
                "item_key": acc["account_key"],
                "ocid": acc["account_key"],
                "round_id": acc["platform"],
                "lot_id": "discovery",
                "title": f"{acc['handle']} · {acc['platform']} · {discovery.OUTCOME_LABELS[acc['outcome']]}",
                "buyer_id": acc["account_id"],
                "buyer": acc["handle"],
                "notice_url": "",
                "deadline_raw": "",
                "rule_outcome": final_outcome,
                "extra_outcome": final_outcome,
                "final_outcome": final_outcome,
                "reason_code": f"profile_{acc['outcome']}",
                "reason": acc["reason"],
                "coarse_score": None,
                "model_mid_net": None,
                "currency": "",
                "evidence_count": 0,
                "batch_release_ids": [],
                "basis_release_ids": [],
                "release_ids": [],
                # 仅命中博主画像：W3/W4 不把它当作需求商机或买家确认
                "profile_only": True,
                "audience_gender": acc["audience_gender"],
                "checks": acc["checks"],
                "gaps": acc["gaps"],
                "matched_values": acc["values"],
            }
        )

    summary = {
        "path_type": "creator_discovery",
        "profile_only": True,
        "data_class": doc["data_class"],
        "inputs_sha256": run_row["input_sha256"],
        "export": doc["export"],
        "inputs_note": doc["note"],
        "input_verification": input_verification,
        "platform": doc["platform"],
        "filters": result["filters"],
        "field_access": result["field_access"],
        "parsed": result["total"],
        "inserted": 0,
        "existing": len(items),
        "batch_processes": len(items),
        "batch_evidence": 0,
        "processes_total": len(items),
        "evidence_total": 0,
        "evaluated_items": len(items),
        "accounts_total": result["total"],
        "unique_accounts": result["unique_accounts"],
        "duplicates": result["duplicates"],
        "anchor_date": result["anchor_date"],
        "as_of": result["as_of"],
        "discovered_accounts": len(result["hit_keys"]),
        "discovered_keys": result["hit_keys"],
        "passed": result["counts"][discovery.HIT],
        "rejected": result["counts"][discovery.EXCLUDED],
        "verify": result["counts"][discovery.UNKNOWN],
        "blocked": 0,
        "evaluated_at": run_row["evaluated_at"],
        "evaluated_at_mode": run_row["evaluated_at_mode"],
        "observed_at": run_row["observed_at"],
        "input_ref": run_row["input_ref"],
        "note": "按条件发现博主只产出账号画像结论；命中不等于需求商机，不增加买家确认。受众求购 / DIY 候选仍走博主运营输入流程。",
    }
    # 不冻结证据键：账号画像不进入 W3 收益评估与 W4 商机漏斗
    return summary, items, []


class _RateLimitBlocked(Exception):
    def __init__(self, rate: dict):
        super().__init__(rate["reason"])
        self.rate = rate


class _PreviewBlocked(Exception):
    """来源预览在构建/输出明细前被阻断：携带 replay_block 的结论（显式 --replay 下的运营博主文件等）。"""

    def __init__(self, block: dict):
        super().__init__(block["reason"])
        self.block = block


class _AuthRevoked(Exception):
    """取数/翻页前重读授权发现已被禁止或缺少授权：运行转 blocked，未发请求。"""

    def __init__(self, auth: dict):
        super().__init__(auth["reason"])
        self.auth = auth


# 注册内置连接器（二者均在内部精准扣减实际请求配额）
register_connector(
    find_tender.CONNECTOR,
    label="Find a Tender（英国公共采购）",
    access_modes=("api", "replay_file"),
    preview_fn=_preview_find_tender,
    run_fn=_run_find_tender,
    default_purpose="procurement_scouting",
    manages_own_rate_limit=True,
)

register_connector(
    cfg_mod.OPERATOR_CONNECTOR,
    label="博主授权运营输入（路径 B）",
    access_modes=("operator_file",),
    preview_fn=_preview_operator,
    run_fn=_run_operator_creator,
    default_purpose="creator_scouting",
    manages_own_rate_limit=True,
)

register_connector(
    cfg_mod.CREATOR_DISCOVERY_CONNECTOR,
    label="博主发现合规导出（路径 B · 按条件发现）",
    access_modes=(discovery.ACCESS_MODE,),
    preview_fn=_preview_creator_discovery,
    run_fn=_run_creator_discovery,
    default_purpose="creator_scouting",
    manages_own_rate_limit=True,
)


def make_youtube_request_gate(wb: "WorkbenchStore", source_id: str, purpose: str, trigger_kind: str):
    """YouTube 外联共享入口：探测（预览、手动、重试、定时）与评论取证（手动、批量、定时）每次真实 HTTP GET
    前都只经过这里——重查来源/用途权限、回放门禁，再原子扣减 1 次来源小时限流配额。

    被阻断（撤权、回放、额度已满）时在发出请求之前抛出且不扣费；放行即记 1 次，不论上游随后成败。
    回放缓存、复用快照与已读评论不经过这里，零扣费。"""

    def _before_request(_endpoint: str, _url: str) -> None:
        current = wb.get_source(source_id)
        auth_now = check_source_authorization(current, purpose)
        if auth_now["allowed"]:
            auth_now = wb.replay_block(current) or auth_now
        if not auth_now["allowed"]:
            raise _AuthRevoked(auth_now)
        rate = wb.acquire_rate_limit(source_id, current["rate_limit_per_hour"], trigger_kind)
        if not rate["allowed"]:
            raise _RateLimitBlocked(rate)

    return _before_request


def _validate_youtube_snapshot_row(
    snap_row: dict | None,
    *,
    snapshot_id: str,
    scout_id: str,
    source_id: str,
    query_params: dict,
    expected_sha256: str | None = None,
    now: str | None = None,
    allow_incomplete: bool = False,
) -> dict:
    """校验显式或历史锁定的 YouTube 快照：归属、来源、查询参数/页数、TTL 与哈希必须全部一致。

    多关键词的未完成快照（含失败或未执行的词）只能作为「续查」的起点，不能直接生成名单。
    """

    if snap_row is None:
        raise WorkbenchError(
            f"指定的 YouTube 快照不存在：{snapshot_id}，不能回退联网，请点击「重新查询 YouTube」。"
        )
    if snap_row.get("scout_id") != scout_id:
        raise WorkbenchError(
            f"YouTube 快照 {snapshot_id} 不属于当前 Scout，拒绝跨 Scout 复用，请点击「重新查询 YouTube」。"
        )
    if snap_row.get("source_id") != source_id:
        raise WorkbenchError(
            f"YouTube 快照 {snapshot_id} 绑定来源与当前数据源不一致，拒绝复用，请点击「重新查询 YouTube」。"
        )
    if snap_row.get("purged_at") or snap_row.get("payload") is None:
        raise WorkbenchError(
            f"指定的 YouTube 快照已到期清理：{snapshot_id}，不能回退联网，请点击「重新查询 YouTube」。"
        )
    if yt_discovery.is_expired(snap_row.get("expires_at"), now):
        raise WorkbenchError(
            f"指定的 YouTube 快照已超过保留期限：{snapshot_id}，不能回退联网，请点击「重新查询 YouTube」。"
        )
    payload = snap_row["payload"]
    computed_sha = yt_discovery.snapshot_sha256(payload)
    stored_sha = snap_row.get("payload_sha256") or ""
    if computed_sha != stored_sha:
        raise WorkbenchError(
            f"YouTube 快照 {snapshot_id} 哈希校验失败（内容已变更或损坏），拒绝复用或回退联网，请点击「重新查询 YouTube」。"
        )
    if expected_sha256 and (stored_sha != expected_sha256 or computed_sha != expected_sha256):
        raise WorkbenchError(
            f"YouTube 快照 {snapshot_id} 与原运行锁定哈希不一致，拒绝复用或回退联网，请点击「重新查询 YouTube」。"
        )
    if yt_discovery.is_expired(payload.get("expires_at"), now):
        raise WorkbenchError(
            f"指定的 YouTube 快照内容已超过保留期限：{snapshot_id}，不能回退联网，请点击「重新查询 YouTube」。"
        )
    if payload.get("complete") is False and not allow_incomplete:
        raise WorkbenchError(
            f"YouTube 快照 {snapshot_id} 含查询失败的关键词，是不完整数据，不能用于生成名单；请点击「重试失败词」或「重新查询 YouTube」。"
        )
    snap_qp = snap_row.get("query_params") or {}
    payload_qp = payload.get("query_params") or {}
    if snap_qp != query_params or payload_qp != query_params:
        raise WorkbenchError(
            f"YouTube 快照 {snapshot_id} 的查询关键词或页数与当前配置不一致，拒绝复用旧快照，请点击「重新查询 YouTube」。"
        )
    return payload


def _preview_youtube_discovery(
    wb: "WorkbenchStore",
    source: dict,
    *,
    filters: dict | None = None,
    purpose: str | None = None,
    fetch_fn=None,
    **_unused,
) -> dict:
    """预览 YouTube Data API v3 公开只读查询（逐次真实 GET 校验权限与限流，不入池、不写运行记录）。"""

    try:
        norm = yt_discovery.normalize_filters(filters, require_query=True)
    except yt_discovery.YouTubeConfigError as exc:
        raise WorkbenchError(
            f"{exc}。请前往「新增 Scout → 路径 B」选择本来源后填写关键词并预览。"
        ) from None
    effective_purpose = purpose or "creator_scouting"
    before_request = make_youtube_request_gate(wb, source["source_id"], effective_purpose, "preview")
    snapshot = yt_discovery.fetch_youtube_public(
        norm,
        key_file=wb.youtube_api_key_file,
        opener=wb.youtube_opener,
        before_request=before_request,
    )
    result = yt_discovery.evaluate_snapshot(snapshot, norm)
    return {
        "source_id": source["source_id"],
        "connector": source["connector"],
        "access_mode": source["access_mode"],
        "channel": INGEST_CHANNEL_LABELS["youtube_public_api"],
        "data_class": "operational",
        "path_type": "youtube_discovery",
        "snapshot": snapshot,
        "snapshot_sha256": yt_discovery.snapshot_sha256(snapshot),
        "result": result,
    }


def _run_youtube_discovery(
    wb: "WorkbenchStore",
    *,
    run_row: dict,
    source: dict,
    version: dict,
    pool_db: Path,
    fetch_fn=None,
    after_pool_commit_hook=None,
) -> tuple[dict, list[dict], list[dict]]:
    """运行 YouTube 公开只读查询：支持复用绑定快照（零扣费）或逐请求鉴权/限流重新查询 YouTube。"""

    wb.purge_expired_youtube_data()
    config = version["config"]
    filters = yt_discovery.normalize_filters((config.get("screening") or {}).get("youtube_discovery"), require_query=True)
    purpose = (config.get("source") or {}).get("purpose") or "creator_scouting"
    input_ref = str(run_row.get("input_ref") or "").strip()
    expected_sha = (run_row.get("input_sha256") or "").strip() or None

    force_requery = input_ref == "yt-requery"
    retry_snap_id = input_ref[len("yt-retry:"):].strip() if input_ref.startswith("yt-retry:") else None
    explicit_snap_id = (
        input_ref[len("yt-snap:"):].strip() if input_ref.startswith("yt-snap:") else retry_snap_id
    )

    snapshot = None
    resume_from = None
    snapshot_id = None
    snap_hash = None
    reused_snapshot = False
    query_params = yt_discovery.canonical_query_params(filters)

    if explicit_snap_id:
        snap_row = wb.get_youtube_snapshot(explicit_snap_id)
        snapshot = _validate_youtube_snapshot_row(
            snap_row,
            snapshot_id=explicit_snap_id,
            scout_id=run_row["scout_id"],
            source_id=source["source_id"],
            query_params=query_params,
            expected_sha256=expected_sha,
            allow_incomplete=retry_snap_id is not None,
        )
        if retry_snap_id:
            # 续查只以未完成快照为起点：已成功的词复用原命中，其余词重新查询后另存新快照
            resume_from = snap_row["payload"]
            snapshot = None
        snapshot_id = snap_row["snapshot_id"]
        snap_hash = snap_row["payload_sha256"]
        reused_snapshot = True
        wb.bind_run_youtube_snapshot(run_row["run_id"], snapshot_id, snap_hash)
    elif not force_requery:
        snap_row = wb.find_reusable_youtube_snapshot(
            run_row["scout_id"],
            query_params,
            source_id=source["source_id"],
        )
        if snap_row is not None and snap_row.get("payload") is not None:
            snapshot = snap_row["payload"]
            snapshot_id = snap_row["snapshot_id"]
            snap_hash = snap_row["payload_sha256"]
            reused_snapshot = True
            wb.bind_run_youtube_snapshot(run_row["run_id"], snapshot_id, snap_hash)

    if snapshot is None:
        gate = make_youtube_request_gate(wb, source["source_id"], purpose, run_row["trigger_kind"])
        performed = {"search_list": 0, "channels_list": 0}

        def before_request(endpoint: str, _url: str) -> None:
            gate(endpoint, _url)  # 限流或撤权在此抛出：此时尚未发出该次请求
            performed["search_list" if endpoint == "search" else "channels_list"] += 1

        try:
            snapshot = yt_discovery.fetch_youtube_public(
                filters,
                key_file=wb.youtube_api_key_file,
                opener=wb.youtube_opener,
                before_request=before_request,
                resume_from=resume_from,
            )
        except yt_discovery.YouTubeError as exc:
            raise WorkbenchError(str(exc)) from None
        except (_RateLimitBlocked, _AuthRevoked) as exc:
            # 逐词/分页取数中途被限流或撤权：说明已发请求数与未保存状态，不记成"零取数"
            sent = performed["search_list"] + performed["channels_list"]
            if sent:
                stop_note = (
                    f"本次已成功发出 {sent} 次 YouTube 请求（search.list {performed['search_list']}、"
                    f"channels.list {performed['channels_list']}）后中途停止；"
                    "未保存部分结果，也不会用不完整数据生成名单。"
                )
                if isinstance(exc, _RateLimitBlocked):
                    exc.rate = {**exc.rate, "partial_stop": dict(performed), "reason": f"{exc.rate['reason']}；{stop_note}"}
                else:
                    exc.auth = {**exc.auth, "partial_stop": dict(performed), "reason": f"{exc.auth['reason']}；{stop_note}"}
            raise
        saved = wb.save_youtube_snapshot(
            scout_id=run_row["scout_id"],
            source_id=source["source_id"],
            snapshot=snapshot,
            run_id=run_row["run_id"],
        )
        snapshot_id = saved["snapshot_id"]
        snap_hash = saved["payload_sha256"]
        reused_snapshot = False
        if snapshot.get("complete") is False:
            failed = snapshot.get("failed_terms") or []
            skipped = snapshot.get("skipped_terms") or []
            done = len(snapshot.get("terms") or []) - len(failed) - len(skipped)
            parts = [f"{len(failed)} 个关键词查询失败（{'、'.join(failed)}）"]
            if skipped:
                parts.append(f"{len(skipped)} 个关键词未执行（{'、'.join(skipped[:5])}{'…' if len(skipped) > 5 else ''}）")
            raise WorkbenchError(
                f"多关键词查询未完成：{'，'.join(parts)}。已保留 {done} 个成功关键词的命中，"
                "未生成名单，也不会用不完整数据生成名单；请在运行页点击「重试失败词」只补查未成功的词。"
            )

    if after_pool_commit_hook is not None:
        after_pool_commit_hook(run_row["run_id"])

    if not snap_hash:
        snap_hash = yt_discovery.snapshot_sha256(snapshot)
    result = yt_discovery.evaluate_snapshot(snapshot, filters)

    items: list[dict] = []
    for acc in result["accounts"]:
        final_outcome = discovery.OUTCOME_TO_RUN[acc["outcome"]]
        items.append(
            {
                "item_key": acc["account_key"],
                "ocid": acc["account_key"],
                "round_id": "youtube",
                "lot_id": "youtube_discovery",
                "title": f"{acc['display_name']} ({acc['handle']}) · {discovery.OUTCOME_LABELS[acc['outcome']]}",
                "buyer_id": acc["account_id"],
                "buyer": acc["handle"],
                "notice_url": acc["profile_url"],
                "deadline_raw": "",
                "rule_outcome": final_outcome,
                "extra_outcome": final_outcome,
                "final_outcome": final_outcome,
                "reason_code": f"youtube_{acc['outcome']}",
                "reason": acc["reason"],
                "coarse_score": None,
                "model_mid_net": None,
                "currency": "",
                "evidence_count": len(acc["matched_videos"]),
                "batch_release_ids": [],
                "basis_release_ids": [],
                "release_ids": [],
                "profile_only": True,
                "checks": acc["checks"],
                "gaps": acc["gaps"],
                "matched_values": acc["values"],
                "matched_videos": acc["matched_videos"],
                "display_name": acc["display_name"],
                "profile_url": acc["profile_url"],
            }
        )

    summary = {
        "path_type": "youtube_discovery",
        "profile_only": True,
        "data_class": "operational",
        "platform": "youtube",
        "snapshot_id": snapshot_id,
        "snapshot_sha256": snap_hash,
        "reused_snapshot": reused_snapshot,
        "queried_at": result["queried_at"],
        "expires_at": result["expires_at"],
        "api_calls": result["api_calls"],
        "filters": result["filters"],
        "videos_total": result["videos_total"],
        "unique_channels": result["unique_channels"],
        "duplicate_video_hits": result["duplicate_video_hits"],
        "breakdown": result["breakdown"],
        "parsed": result["unique_channels"],
        "inserted": 0,
        "existing": len(items),
        "batch_processes": len(items),
        "batch_evidence": 0,
        "processes_total": len(items),
        "evidence_total": 0,
        "evaluated_items": len(items),
        "accounts_total": result["unique_channels"],
        "unique_accounts": result["unique_channels"],
        "duplicates": result["duplicate_video_hits"],
        "multi_term": bool(snapshot.get("terms")),
        "terms": snapshot.get("terms") or [],
        "terms_complete": snapshot.get("complete", True),
        "failed_terms": snapshot.get("failed_terms") or [],
        "skipped_terms": snapshot.get("skipped_terms") or [],
        "reused_terms": snapshot.get("reused_terms") or [],
        "cross_term_videos": snapshot.get("cross_term_videos", 0),
        "discovered_accounts": len(result["hit_keys"]),
        "discovered_keys": result["hit_keys"],
        "passed": result["counts"][discovery.HIT],
        "rejected": result["counts"][discovery.EXCLUDED],
        "verify": result["counts"][discovery.UNKNOWN],
        "blocked": 0,
        "evaluated_at": run_row["evaluated_at"],
        "evaluated_at_mode": run_row["evaluated_at_mode"],
        "observed_at": run_row["observed_at"],
    }
    return summary, items, []


register_connector(
    cfg_mod.YOUTUBE_PUBLIC_CONNECTOR,
    label="YouTube Data API v3（路径 B · 公开只读查询）",
    access_modes=(yt_discovery.ACCESS_MODE,),
    preview_fn=_preview_youtube_discovery,
    run_fn=_run_youtube_discovery,
    default_purpose="creator_scouting",
    manages_own_rate_limit=True,
    rate_limit_per_request=True,
    recorded_access_modes=(),
)


# ---------------------------------------------------------------- 版本差异解释


def _config_diff(cfg_a: dict, cfg_b: dict) -> list[dict]:
    """生成两个版本配置的人类可读差异清单。"""

    checks = [
        ("source", "source_id", "采集来源 · 数据源"),
        ("source", "purpose", "采集来源 · 授权用途"),
        ("source", "stages", "采集来源 · 公告阶段 stages"),
        ("source", "page_size", "采集来源 · 每页条数"),
        ("source", "initial_from", "采集来源 · 起始时间"),
        ("source", "max_window_minutes", "采集来源 · 最大窗口（分钟）"),
        ("source", "replay_file", "采集来源 · 回放文件"),
        ("source", "operator_file", "采集来源 · 运营输入文件"),
        ("screening", "creator_discovery", "初筛规则 · 博主筛选条件"),
        ("screening", "youtube_discovery", "初筛规则 · YouTube 查询与筛选条件"),
        ("screening", "tender_deadline_enabled", "初筛规则 · 截止时间硬规则"),
        ("screening", "evaluated_at", "初筛规则 · 评估时点"),
        ("screening", "title_keywords", "初筛规则 · 标题关键词"),
        ("screening", "exclude_keywords", "初筛规则 · 排除关键词"),
        ("screening", "min_amount", "初筛规则 · 最低金额门槛"),
        ("coarse", "coarse_pass_min", "粗排 · 通过阈值"),
        ("fine", "model_id", "精排 · 收益模型"),
        ("validation", "quote_deadline_hours", "验证 · 报价时限（小时）"),
    ]
    diffs = []
    for sec, key, label in checks:
        val_a = (cfg_a.get(sec) or {}).get(key)
        val_b = (cfg_b.get(sec) or {}).get(key)
        if val_a != val_b:
            diffs.append({"section": sec, "field": key, "label": label, "before": val_a, "after": val_b})
    return diffs


def compare_runs(run_a: dict, run_b: dict, ver_a: dict, ver_b: dict) -> dict:
    """对比两次运行（通常为旧版本 vs 新版本）并解释结果变化原因。"""

    blocked_ids = [
        r["run_id"]
        for r in (run_a, run_b)
        if (r.get("summary") or {}).get("auth_blocked")
    ]
    if blocked_ids:
        reasons = [
            (r.get("summary") or {}).get("auth_block_reason")
            for r in (run_a, run_b)
            if (r.get("summary") or {}).get("auth_blocked")
        ]
        detail = next((x for x in reasons if x), "数据源用途或参与筛选的字段权限已撤回")
        explanation = (
            f"授权阻断：运行 {', '.join(blocked_ids)} 受权限撤回影响，对比返回阻断摘要，"
            f"不列出账号、姓名或命中变化明细。{detail}"
        )
        return {
            "run_a": run_a,
            "run_b": run_b,
            "version_a": ver_a,
            "version_b": ver_b,
            "auth_blocked": True,
            "auth_block_reason": explanation,
            "blocked_run_ids": blocked_ids,
            "config_changes": [],
            "metric_deltas": {},
            "changed_items": [],
            "reason_only_changes": [],
            "added_items": [],
            "removed_items": [],
            "explanation": explanation,
        }

    # YouTube 到期清理后 items 已清空：不能把"名单不可得"误报成全员新增/减少，只保留汇总并标明不可比
    roster_unavailable = [
        r["run_id"]
        for r in (run_a, run_b)
        if (r.get("summary") or {}).get("youtube_data_expired")
        or (r.get("summary") or {}).get("youtube_data_purged_at")
    ]
    if roster_unavailable:
        summary_a, summary_b = run_a["summary"], run_b["summary"]
        explanation = (
            f"名单不可比：运行 {', '.join(roster_unavailable)} 的 YouTube API 原始数据已到期清理，"
            "账号名单与逐项明细不再可用，仅保留计数汇总；不计算新增、减少或结论变化。请重新查询 YouTube 后再对比。"
        )
        return {
            "run_a": run_a,
            "run_b": run_b,
            "version_a": ver_a,
            "version_b": ver_b,
            "auth_blocked": False,
            "roster_unavailable": True,
            "unavailable_run_ids": roster_unavailable,
            "config_changes": _config_diff(ver_a["config"], ver_b["config"]),
            "metric_deltas": {
                "passed": (summary_a.get("passed"), summary_b.get("passed")),
                "rejected": (summary_a.get("rejected"), summary_b.get("rejected")),
                "verify": (summary_a.get("verify"), summary_b.get("verify")),
                "blocked": (summary_a.get("blocked"), summary_b.get("blocked")),
            },
            "changed_items": [],
            "reason_only_changes": [],
            "added_items": [],
            "removed_items": [],
            "explanation": explanation,
        }

    cfg_changes = _config_diff(ver_a["config"], ver_b["config"])
    map_a = {it["item_key"]: it for it in run_a["items"]}
    map_b = {it["item_key"]: it for it in run_b["items"]}
    all_keys = sorted(set(map_a) | set(map_b))

    changed_items = []  # 结论（final_outcome）发生变化
    reason_only_changes = []  # 结论不变、只是理由文字变化（例如附加条件给出了补充说明）
    added_items = []
    removed_items = []
    for key in all_keys:
        a = map_a.get(key)
        b = map_b.get(key)
        if a is None:
            added_items.append(b)
            continue
        if b is None:
            removed_items.append(a)
            continue
        entry = {
            "item_key": key,
            "title": b["title"],
            "buyer": b["buyer"],
            "before_outcome": a["final_outcome"],
            "after_outcome": b["final_outcome"],
            "before_reason": a["reason"],
            "after_reason": b["reason"],
        }
        if a["final_outcome"] != b["final_outcome"]:
            changed_items.append(entry)
        elif a["reason"] != b["reason"]:
            reason_only_changes.append(entry)

    summary_a, summary_b = run_a["summary"], run_b["summary"]
    metric_deltas = {
        "passed": (summary_a.get("passed", 0), summary_b.get("passed", 0)),
        "rejected": (summary_a.get("rejected", 0), summary_b.get("rejected", 0)),
        "verify": (summary_a.get("verify", 0), summary_b.get("verify", 0)),
        "blocked": (summary_a.get("blocked", 0), summary_b.get("blocked", 0)),
    }
    if cfg_changes:
        drivers = "；".join(
            f"{d['label']}（{d['before']} → {d['after']}）" for d in cfg_changes
        )
        explanation = (
            f"配置变更驱动：{drivers}。结论变化 {len(changed_items)} 条，新增 {len(added_items)} 条，"
            f"减少 {len(removed_items)} 条；另有 {len(reason_only_changes)} 条结论不变但理由补充。"
        )
    else:
        explanation = (
            f"两次运行的配置完全一致（{ver_a['version_tag']} vs {ver_b['version_tag']}）。"
            f"结论变化 {len(changed_items)} 条，新增 {len(added_items)} 条，减少 {len(removed_items)} 条；"
            f"另有 {len(reason_only_changes)} 条结论不变但理由补充。"
        )
    return {
        "run_a": run_a,
        "run_b": run_b,
        "version_a": ver_a,
        "version_b": ver_b,
        "auth_blocked": False,
        "config_changes": cfg_changes,
        "metric_deltas": metric_deltas,
        "changed_items": changed_items,
        "reason_only_changes": reason_only_changes,
        "added_items": added_items,
        "removed_items": removed_items,
        "explanation": explanation,
    }


# ---------------------------------------------------------------- 工作台存储与运行管理


_SCHEMA_LOCK = threading.Lock()  # 进程内所有 WorkbenchStore 实例共用：同一库文件只做一个初始化


class WorkbenchStore:
    """独立可写的工作台 SQLite 存储；每次访问开独立连接，写路径使用 BEGIN IMMEDIATE 防竞态。

    独占写锁所有权：基于 fcntl.flock(<db>.writer.lock)。仅当本实例成功取得写锁时，才会在启动
    时把上次崩溃遗留的 queued/running 标为中断失败；同一工作区打开的第二个活动实例拿不到写锁，
    绝不把第一个活动实例的在途任务误判为中断。
    """

    def __init__(
        self,
        db_path,
        project_dir,
        *,
        extra_roots=(),
        claim_writer: bool = True,
        replay_only: bool = False,
        youtube_api_key_file: str | None = None,
        youtube_opener=None,
        youtube_purge_interval_seconds: float | None = None,
    ):
        # replay_only：仅由显式 --replay 设置（自动回退历史样本不设）。此模式下本服务承诺不请求真实外网：
        # 新建默认选录制源；预览、保存后的运行、定时与既有版本的真实来源一律在联网前阻断并说明原因。
        self.replay_only = bool(replay_only)
        self.youtube_api_key_file = youtube_api_key_file
        self.youtube_opener = youtube_opener
        if youtube_purge_interval_seconds is None:
            raw_interval = (os.environ.get("PIGSY_YOUTUBE_PURGE_INTERVAL_SECONDS") or "").strip()
            try:
                youtube_purge_interval_seconds = float(raw_interval) if raw_interval else 3600.0
            except ValueError:
                youtube_purge_interval_seconds = 3600.0
        self.youtube_purge_interval_seconds = float(youtube_purge_interval_seconds)
        self.db_path = Path(db_path).resolve()
        self.project_dir = Path(project_dir).resolve()
        self.extra_roots = tuple(Path(r).resolve() for r in extra_roots)
        self.pools_dir = self.db_path.parent / "workbench-pools"
        self.lock_path = self.db_path.parent / f"{self.db_path.name}.writer.lock"
        self.owner_id = f"pid-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self._lock_fh = None
        self.is_writer_owner = False
        self._init_lock = threading.Lock()
        self._active_threads: dict[str, threading.Thread] = {}
        self._threads_lock = threading.Lock()
        self._purge_stop = threading.Event()
        # 到期清理的联动钩子：随 YouTube API 原始数据一起清理派生表（如路径 B 单条需求、评论取证）
        self.youtube_purge_hooks: list = []
        self._purge_thread: threading.Thread | None = None
        if claim_writer:
            self._try_acquire_writer_lock()
        self._ensure_initialized()
        if self.is_writer_owner:
            self.purge_expired_youtube_data()
            self.run_youtube_purge_hooks()
            if self.youtube_purge_interval_seconds > 0:
                self._start_youtube_purge_loop()

    def run_youtube_purge_hooks(self) -> list[str]:
        """依次执行到期清理联动钩子；单个钩子失败不影响其余，返回失败原因。"""

        errors: list[str] = []
        for hook in list(self.youtube_purge_hooks):
            try:
                hook()
            except Exception as exc:  # noqa: BLE001 - 清理联动失败需记录但不能中断定时线程
                errors.append(f"{getattr(hook, '__name__', hook)}: {exc}")
                logging.getLogger("pigsy_scout.workbench").warning("YouTube 到期清理联动失败：%s", exc)
        return errors

    def _start_youtube_purge_loop(self) -> None:
        """长期运行服务闲置期间定期清理到期 YouTube API 原始数据，无需等待新请求触发。"""

        interval = self.youtube_purge_interval_seconds

        def _loop():
            while not self._purge_stop.wait(interval):
                if not self.is_writer_owner:
                    break
                try:
                    self.purge_expired_youtube_data()
                    self.run_youtube_purge_hooks()
                except Exception:
                    pass

        thread = threading.Thread(target=_loop, name=f"pigsy-yt-purge-{self.owner_id}", daemon=True)
        self._purge_thread = thread
        thread.start()

    def _try_acquire_writer_lock(self) -> bool:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.lock_path, "a+", encoding="utf-8")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.close()
            self.is_writer_owner = False
            return False
        except OSError:
            fh.close()
            self.is_writer_owner = False
            return False
        fh.seek(0)
        fh.truncate()
        fh.write(f"{self.owner_id}\n")
        fh.flush()
        self._lock_fh = fh
        self.is_writer_owner = True
        return True

    def close(self) -> None:
        """停止后台清理线程并释放写锁文件句柄（服务关闭或测试结束时调用）。"""

        purge_stop = getattr(self, "_purge_stop", None)
        if purge_stop is not None:
            purge_stop.set()
        purge_thread = getattr(self, "_purge_thread", None)
        if purge_thread is not None and purge_thread.is_alive() and purge_thread is not threading.current_thread():
            purge_thread.join(timeout=2.0)
        self._purge_thread = None

        if self._lock_fh is not None:
            try:
                fcntl.flock(self._lock_fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                self._lock_fh.close()
            except OSError:
                pass
            self._lock_fh = None
            self.is_writer_owner = False

    def __del__(self):
        self.close()

    @contextlib.contextmanager
    def _conn(self, *, write: bool = False):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 30000")
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            if write:
                conn.execute("COMMIT")
        except Exception:
            if write and conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def _ensure_initialized(self) -> None:
        with _SCHEMA_LOCK:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            with contextlib.closing(sqlite3.connect(str(self.db_path), timeout=30.0)) as conn:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA foreign_keys = ON")
                # 建表放进一个 BEGIN IMMEDIATE 事务：多个实例（W2/W3/W4/W5 各自打开同一库）并发初始化时，
                # 后来者等前者提交后再执行，CREATE TABLE IF NOT EXISTS 即为空操作；读者不会看到只建了一半的库。
                conn.execute("BEGIN IMMEDIATE")
                for statement in filter(None, (x.strip() for x in WORKBENCH_SCHEMA.split(";"))):
                    conn.execute(statement)
                # 旧库补列（幂等）：origin_trigger 记录重试所沿用的原触发类型
                cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)").fetchall()}
                if "origin_trigger" not in cols:
                    conn.execute("ALTER TABLE runs ADD COLUMN origin_trigger TEXT")
                mark_cols = {r[1] for r in conn.execute("PRAGMA table_info(creator_review_marks)").fetchall()}
                if "source_id" not in mark_cols:
                    conn.execute("ALTER TABLE creator_review_marks ADD COLUMN source_id TEXT")
                for src in default_sources():
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO sources (
                            source_id, name, connector, access_mode, description, data_scope,
                            auth_subject, allowed_purposes, usage_policy, auth_note,
                            rate_limit_per_hour, endpoint_or_path, config_json, status,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            src["source_id"], src["name"], src["connector"], src["access_mode"],
                            src["description"], src["data_scope"], src["auth_subject"],
                            json.dumps(src["allowed_purposes"], ensure_ascii=False),
                            src["usage_policy"], src["auth_note"], src["rate_limit_per_hour"],
                            src["endpoint_or_path"], json.dumps(src["config"], ensure_ascii=False),
                            src["status"], src["created_at"], src["updated_at"],
                        ),
                    )
                conn.commit()
            if self.is_writer_owner:
                self.mark_interrupted_runs()

    def mark_interrupted_runs(self) -> int:
        """仅当本实例持有独占写锁时，将前任已退出实例遗留的 queued/running 标为失败。"""

        if not self.is_writer_owner:
            return 0
        now = utc_now()
        with self._conn(write=True) as conn:
            cur = conn.execute(
                """
                UPDATE runs
                SET status = 'failed',
                    error_message = COALESCE(error_message, '服务进程中断，本次运行未完成，可点击重试继续（复用原窗口与输入，按既有证据键去重）。'),
                    finished_at = COALESCE(finished_at, ?)
                WHERE status IN ('queued', 'running') AND owner_id != ?
                """,
                (now, self.owner_id),
            )
            return cur.rowcount

    # ---------------- 显式 --replay 的纯回放承诺

    def replay_block(self, source: dict, *, inputs_data_class: str | None = None) -> dict | None:
        """显式 --replay 模式下的阻断结论；非该模式或录制来源返回 None。

        - 真实在线来源：联网前阻断（既有版本、定时、重试、预览同样）。
        - 博主本地文件：授权检查通过并打开后，若文件内 data_class=operational，阻断且不生成运营运行/反馈
      （显式回放不混入真实运营输入；普通启动的运营输入不受影响）。simulated 照常。
        """

        if not self.replay_only:
            return None
        is_creator_input = (source.get("connector") == cfg_mod.OPERATOR_CONNECTOR
                            and source.get("access_mode") == "operator_file") or (
            source.get("connector") == cfg_mod.CREATOR_DISCOVERY_CONNECTOR
            and source.get("access_mode") == discovery.ACCESS_MODE)
        if is_creator_input:
            if inputs_data_class == "operational":
                return {
                    "allowed": False,
                    "status": "replay_only_operational_input",
                    "purpose": (source.get("allowed_purposes") or [""])[0],
                    "reason": (
                        f"本服务以 --replay 显式启动，不生成运营运行或运营反馈：博主来源「{source.get('name')}」"
                        "的文件内 data_class=operational（真实运营输入），已阻断。请改用 simulated 样本；"
                        "需要在普通模式下使用该运营输入，请不带 --replay 启动。"
                    ),
                    "checked_at": utc_now(),
                }
            return None
        if source_is_recorded(source):
            return None  # 录制来源（含论坛合成回放）不触网，照常允许
        return {
            "allowed": False,
            "status": "replay_only_mode",
            "purpose": (source.get("allowed_purposes") or [""])[0],
            "reason": (
                f"本服务以 --replay 显式启动，承诺不请求真实外网：数据源「{source.get('name')}」是真实在线来源，"
                "已在联网前阻断。请改选录制回放来源；如需真实采集，请不带 --replay 正常启动。"
            ),
            "checked_at": utc_now(),
        }

    def _replay_only_real_calls(self) -> int:
        with self._conn() as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM runs WHERE status = 'blocked' AND auth_check_json LIKE '%replay_only_mode%'"
            ).fetchone()[0]

    # ---------------- 冻结输入原件与核对

    def _freeze_input_text(self, conn: sqlite3.Connection, raw_text: str) -> str:
        digest = text_sha256(raw_text)
        conn.execute(
            "INSERT OR IGNORE INTO frozen_inputs (sha256, raw_text, created_at) VALUES (?, ?, ?)",
            (digest, raw_text, utc_now()),
        )
        return digest

    def _load_verified_input_text(self, rel_path: str, expected_sha256: str | None) -> tuple[str, dict]:
        """读取并核对本地来源输入：若原运行已冻结 expected_sha256，同名磁盘文件变更/缺失时
        优先核对并从 frozen_inputs 还原原件，绝不把被替换的新文件冒充原输入。"""

        resolved = resolve_project_file(self.project_dir, rel_path, self.extra_roots)
        disk_text = resolved.read_text(encoding="utf-8") if resolved.is_file() else None
        disk_sha = text_sha256(disk_text) if disk_text is not None else None

        if not expected_sha256:
            if disk_text is None:
                raise WorkbenchError(f"输入文件不存在：{rel_path}")
            return disk_text, {
                "status": "fresh_read",
                "expected_sha256": disk_sha,
                "disk_sha256": disk_sha,
                "note": "首次读取磁盘输入文件",
            }

        if disk_sha == expected_sha256:
            return disk_text, {
                "status": "matched",
                "expected_sha256": expected_sha256,
                "disk_sha256": disk_sha,
                "note": "磁盘文件 sha256 与冻结原输入一致",
            }

        # 磁盘同名文件已被替换或删除：从冻结快照恢复原输入并显式标明磁盘已变更
        with self._conn() as conn:
            row = conn.execute(
                "SELECT raw_text FROM frozen_inputs WHERE sha256 = ?", (expected_sha256,)
            ).fetchone()
        if row is None:
            raise WorkbenchError(
                f"原输入文件 {rel_path} 已被修改或删除（期望 sha256 {expected_sha256[:12]}，当前 {disk_sha[:12] if disk_sha else '缺失'}），"
                "且未找到冻结原件，拒绝用新文件冒充原输入"
            )
        frozen_text = row[0]
        if text_sha256(frozen_text) != expected_sha256:
            raise WorkbenchError("冻结原件 sha256 校验失败，拒绝读取")
        return frozen_text, {
            "status": "restored_from_frozen",
            "expected_sha256": expected_sha256,
            "disk_sha256": disk_sha,
            "note": (
                f"磁盘同名文件已变更（当前 {disk_sha[:12] if disk_sha else '已删除'} ≠ 原冻结 {expected_sha256[:12]}），"
                "已按原冻结快照精确核对并复现原输入。"
            ),
        }

    # ---------------- 数据源管理与原子限流

    def _decode_source(self, row) -> dict:
        d = dict(row)
        d["allowed_purposes"] = json.loads(d["allowed_purposes"])
        d["config"] = json.loads(d["config_json"])
        return d

    def _get_source_in(self, conn: sqlite3.Connection, source_id: str) -> dict:
        row = conn.execute("SELECT * FROM sources WHERE source_id = ?", (source_id,)).fetchone()
        if row is None:
            raise WorkbenchError(f"找不到数据源：{source_id}")
        return self._decode_source(row)

    def list_sources(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM sources ORDER BY created_at ASC, source_id ASC").fetchall()
        return [self._decode_source(r) for r in rows]

    def get_source(self, source_id: str) -> dict:
        with self._conn() as conn:
            return self._get_source_in(conn, source_id)

    def create_source(
        self,
        *,
        name: str,
        connector: str,
        access_mode: str,
        description: str,
        data_scope: str,
        auth_subject: str,
        allowed_purposes: list[str],
        usage_policy: str,
        auth_note: str,
        rate_limit_per_hour: int,
        endpoint_or_path: str,
        config: dict | None = None,
        source_id: str | None = None,
    ) -> dict:
        name = (name or "").strip()
        if not name:
            raise WorkbenchError("数据源名称不能为空")
        spec = get_connector(connector)
        if access_mode not in spec["access_modes"]:
            raise WorkbenchError(f"连接器 {connector} 不支持接入方式 {access_mode}")
        if usage_policy not in USAGE_POLICIES:
            raise WorkbenchError(f"无效的授权策略：{usage_policy}")
        if not (1 <= int(rate_limit_per_hour) <= 10000):
            raise WorkbenchError("每小时频率上限须在 1–10000 之间")
        endpoint_or_path = (endpoint_or_path or "").strip()
        if connector == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
            endpoint_or_path, config = _sanitize_youtube_source(endpoint_or_path, config)
        elif not endpoint_or_path:
            raise WorkbenchError("接口地址或文件路径不能为空")
        if access_mode in FILE_ACCESS_MODES:
            resolve_project_file(self.project_dir, endpoint_or_path, self.extra_roots)

        sid = source_id or new_id("src")
        now = utc_now()
        with self._conn(write=True) as conn:
            conn.execute(
                """
                INSERT INTO sources (
                    source_id, name, connector, access_mode, description, data_scope,
                    auth_subject, allowed_purposes, usage_policy, auth_note,
                    rate_limit_per_hour, endpoint_or_path, config_json, status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ready', ?, ?)
                """,
                (
                    sid, name, connector, access_mode, (description or "").strip(),
                    (data_scope or "").strip(), (auth_subject or "").strip(),
                    json.dumps(list(allowed_purposes), ensure_ascii=False),
                    usage_policy, (auth_note or "").strip(), int(rate_limit_per_hour),
                    endpoint_or_path, json.dumps(config or {}, ensure_ascii=False), now, now,
                ),
            )
        return self.get_source(sid)

    def update_source(
        self,
        source_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        data_scope: str | None = None,
        auth_subject: str | None = None,
        allowed_purposes: list[str] | None = None,
        usage_policy: str | None = None,
        auth_note: str | None = None,
        rate_limit_per_hour: int | None = None,
        endpoint_or_path: str | None = None,
        config: dict | None = None,
    ):
        with self._conn(write=True) as conn:
            current = self._get_source_in(conn, source_id)
            new_name = current["name"] if name is None else name.strip()
            if not new_name:
                raise WorkbenchError("数据源名称不能为空")
            new_policy = current["usage_policy"] if usage_policy is None else usage_policy
            if new_policy not in USAGE_POLICIES:
                raise WorkbenchError(f"无效的授权策略：{new_policy}")
            new_rate = current["rate_limit_per_hour"] if rate_limit_per_hour is None else int(rate_limit_per_hour)
            if not (1 <= new_rate <= 10000):
                raise WorkbenchError("每小时频率上限须在 1–10000 之间")
            new_endpoint = current["endpoint_or_path"] if endpoint_or_path is None else endpoint_or_path.strip()
            sanitized_config = config
            if current["connector"] == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
                new_endpoint, sanitized_config = _sanitize_youtube_source(
                    new_endpoint,
                    config if config is not None else current["config"],
                )
            elif not new_endpoint:
                raise WorkbenchError("接口地址或文件路径不能为空")
            if current["access_mode"] in FILE_ACCESS_MODES:
                resolve_project_file(self.project_dir, new_endpoint, self.extra_roots)
            new_purposes = current["allowed_purposes"] if allowed_purposes is None else list(allowed_purposes)

            conn.execute(
                """
                UPDATE sources
                SET name = ?, description = ?, data_scope = ?, auth_subject = ?,
                    allowed_purposes = ?, usage_policy = ?, auth_note = ?,
                    rate_limit_per_hour = ?, endpoint_or_path = ?, updated_at = ?
                WHERE source_id = ?
                """,
                (
                    new_name,
                    current["description"] if description is None else description.strip(),
                    current["data_scope"] if data_scope is None else data_scope.strip(),
                    current["auth_subject"] if auth_subject is None else auth_subject.strip(),
                    json.dumps(new_purposes, ensure_ascii=False),
                    new_policy,
                    current["auth_note"] if auth_note is None else auth_note.strip(),
                    new_rate,
                    new_endpoint,
                    utc_now(),
                    source_id,
                ),
            )
            if sanitized_config is not None:
                conn.execute("UPDATE sources SET config_json = ? WHERE source_id = ?",
                             (json.dumps(sanitized_config, ensure_ascii=False), source_id))
        return self.get_source(source_id)

    def acquire_rate_limit(self, source_id: str, limit_per_hour: int, trigger_kind: str) -> dict:
        """在同一 BEGIN IMMEDIATE 写事务内原子完成频率检查与配额占位。

        预览、手动运行、定时运行、重试和在线分页每次实际 HTTP 请求共用此方法。
        """

        now_dt = datetime.now(timezone.utc).replace(microsecond=0)
        now_str = ocds.format_utc(now_dt)
        cutoff = ocds.format_utc(now_dt - timedelta(hours=1))
        with self._conn(write=True) as conn:
            used = conn.execute(
                "SELECT COUNT(*) FROM source_requests WHERE source_id = ? AND requested_at >= ?",
                (source_id, cutoff),
            ).fetchone()[0]
            if used >= limit_per_hour:
                return {
                    "allowed": False,
                    "used_last_hour": used,
                    "limit_per_hour": limit_per_hour,
                    "reason": f"已达频率上限（近 1 小时 {used}/{limit_per_hour} 次），本次请求被原子限流阻断",
                }
            conn.execute(
                "INSERT INTO source_requests (source_id, trigger_kind, requested_at) VALUES (?, ?, ?)",
                (source_id, trigger_kind, now_str),
            )
            return {
                "allowed": True,
                "used_last_hour": used + 1,
                "limit_per_hour": limit_per_hour,
                "reason": f"限流占位成功：近 1 小时已占用 {used + 1}/{limit_per_hour} 次",
            }

    def check_rate_limit(self, source_id: str, limit_per_hour: int) -> dict:
        """只读查询近 1 小时请求次数（仅用于界面展示，并发拦截须走 acquire_rate_limit）。"""

        cutoff = ocds.format_utc(datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1))
        with self._conn() as conn:
            used = conn.execute(
                "SELECT COUNT(*) FROM source_requests WHERE source_id = ? AND requested_at >= ?",
                (source_id, cutoff),
            ).fetchone()[0]
        return {
            "allowed": used < limit_per_hour,
            "used_last_hour": used,
            "limit_per_hour": limit_per_hour,
            "reason": f"近 1 小时已调用 {used}/{limit_per_hour} 次",
        }

    def preview_source(
        self,
        source_id: str,
        *,
        purpose: str | None = None,
        stages: str | None = None,
        window_from: str | None = None,
        window_to: str | None = None,
        file_override: str | None = None,
        fetch_fn=None,
    ) -> dict:
        """先做授权检查和原子限流占位，再调用对应连接器预览数据（禁止用途绝不打开本地文件）。"""

        source = self.get_source(source_id)
        spec = get_connector(source["connector"])
        if source["connector"] == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
            effective_purpose = purpose or spec["default_purpose"]
        else:
            effective_purpose = purpose or (source["allowed_purposes"][0] if source["allowed_purposes"] else spec["default_purpose"])
        auth = check_source_authorization(source, effective_purpose)
        if not auth["allowed"]:
            return {"ok": False, "auth": auth, "rate_limit": None, "preview": None}
        blocked = self.replay_block(source)
        if blocked is not None:
            return {"ok": False, "auth": blocked, "rate_limit": None, "preview": None}
        if spec.get("rate_limit_per_request", False):
            # 连接器在每次真实访问前自行占位（缓存命中不占）；这里只读一次用量供页面展示，不占位
            rate = self.check_rate_limit(source_id, source["rate_limit_per_hour"])
        else:
            rate = self.acquire_rate_limit(source_id, source["rate_limit_per_hour"], "preview")
            if not rate["allowed"]:
                return {"ok": False, "auth": auth, "rate_limit": rate, "preview": None}
        try:
            preview_kwargs = {
                "stages": stages,
                "window_from": window_from,
                "window_to": window_to,
                "file_override": file_override,
                "fetch_fn": fetch_fn,
            }
            if source["connector"] == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
                preview_kwargs["purpose"] = effective_purpose
            preview = spec["preview"](
                self,
                source,
                **preview_kwargs,
            )
        except _PreviewBlocked as exc:
            # 不构建、不输出任何明细；页面按 auth 的结论显示原因
            return {"ok": False, "auth": exc.block, "rate_limit": rate, "preview": None}
        except _AuthRevoked as exc:
            return {"ok": False, "auth": exc.auth, "rate_limit": rate, "preview": None}
        except _RateLimitBlocked as exc:
            return {"ok": False, "auth": auth, "rate_limit": exc.rate, "preview": None}
        return {"ok": True, "auth": auth, "rate_limit": rate, "preview": preview}

    def preview_creator_discovery(
        self, source_id: str, filters: dict | None, *, purpose: str | None = None, evaluated_at: str | None = None
    ) -> dict:
        """新增 / 编辑 Scout 表单的原生预览：授权检查 → 回放前置拒绝 → 与运行同一套评估；不写库。

        显式 --replay 下 operational 导出在限流占位等任何写入之前拒绝。
        """

        source = self.get_source(source_id)
        if source["connector"] != cfg_mod.CREATOR_DISCOVERY_CONNECTOR:
            raise WorkbenchError(f"数据源「{source['name']}」不是博主发现导出，无法按条件预览")
        effective_purpose = purpose or (source["allowed_purposes"] or [""])[0]
        auth = check_source_authorization(source, effective_purpose)
        if not auth["allowed"]:
            return {"ok": False, "auth": auth, "rate_limit": None, "preview": None}
        field_block = _discovery_permission(source, {"screening": {"creator_discovery": filters}})
        if field_block is not None:
            return {"ok": False, "auth": field_block, "rate_limit": None, "preview": None}
        if self.replay_only:
            try:
                _, pre_doc = _read_discovery_source_file(self, source)
            except _PreviewBlocked:
                raise
            pre_block = self.replay_block(source, inputs_data_class=pre_doc["data_class"])
            if pre_block is not None:
                return {"ok": False, "auth": pre_block, "rate_limit": None, "preview": None}
        rate = self.acquire_rate_limit(source_id, source["rate_limit_per_hour"], "preview")
        if not rate["allowed"]:
            return {"ok": False, "auth": auth, "rate_limit": rate, "preview": None}
        try:
            preview = _preview_creator_discovery(self, source, filters=filters, evaluated_at=evaluated_at)
        except _PreviewBlocked as exc:
            return {"ok": False, "auth": exc.block, "rate_limit": rate, "preview": None}
        except discovery.DiscoveryError as exc:
            raise WorkbenchError(str(exc)) from None
        return {"ok": True, "auth": auth, "rate_limit": rate, "preview": preview}

    def preview_youtube_discovery(
        self,
        source_id: str,
        *,
        filters: dict,
        purpose: str | None = None,
    ) -> dict:
        """新增 / 编辑 Scout 表单的 YouTube 实时预览：授权检查 → 回放阻断 → 逐请求权限/限流 → 官方只读查询；不入池。"""

        source = self.get_source(source_id)
        if source["connector"] != cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
            raise WorkbenchError(f"数据源「{source['name']}」不是 YouTube 公开只读连接器")
        effective_purpose = purpose or "creator_scouting"
        auth = check_source_authorization(source, effective_purpose)
        if not auth["allowed"]:
            return {"ok": False, "auth": auth, "rate_limit": None, "preview": None, "error": None}
        blocked = self.replay_block(source)
        if blocked is not None:
            return {"ok": False, "auth": blocked, "rate_limit": None, "preview": None, "error": None}
        try:
            norm = yt_discovery.normalize_filters(filters, require_query=True)
        except yt_discovery.YouTubeConfigError as exc:
            raise WorkbenchError(str(exc)) from None
        try:
            preview = _preview_youtube_discovery(self, source, filters=norm, purpose=effective_purpose)
        except _AuthRevoked as exc:
            return {"ok": False, "auth": exc.auth, "rate_limit": None, "preview": None, "error": None}
        except _RateLimitBlocked as exc:
            return {"ok": False, "auth": auth, "rate_limit": exc.rate, "preview": None, "error": None}
        except yt_discovery.YouTubeFetchError as exc:
            return {
                "ok": False,
                "auth": auth,
                "rate_limit": None,
                "preview": None,
                "error": {"kind": exc.kind, "status_code": exc.status_code, "message": str(exc)},
            }
        except yt_discovery.YouTubeConfigError as exc:
            raise WorkbenchError(str(exc)) from None
        return {"ok": True, "auth": auth, "rate_limit": None, "preview": preview, "error": None}

    def plan_youtube_terms(self, source_id: str, *, filters: dict) -> dict:
        """离线预览实际词表与请求预算：只做本地校验与只读配额查询，不读密钥、不发起网络请求。"""

        source = self.get_source(source_id)
        if source["connector"] != cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
            raise WorkbenchError(f"数据源「{source['name']}」不是 YouTube 公开只读连接器")
        try:
            plan = yt_discovery.plan_terms(filters)
        except yt_discovery.YouTubeConfigError as exc:
            raise WorkbenchError(str(exc)) from None
        quota = self.check_rate_limit(source_id, source["rate_limit_per_hour"])
        remaining = max(0, int(quota["limit_per_hour"]) - int(quota["used_last_hour"]))
        budget = plan["budget"]
        return {
            "ok": True,
            "offline": True,
            "source_id": source_id,
            "plan": plan,
            "quota": {
                **quota,
                "remaining": remaining,
                "covers_budget": remaining >= budget["requests_max_total"],
                "shortfall": max(0, budget["requests_max_total"] - remaining),
            },
        }

    def save_youtube_snapshot(
        self,
        *,
        scout_id: str,
        source_id: str,
        snapshot: dict,
        run_id: str | None = None,
    ) -> dict:
        snapshot_id = new_id("ytsnap")
        payload_json = json.dumps(snapshot, ensure_ascii=False)
        payload_sha = yt_discovery.snapshot_sha256(snapshot)
        qparams = json.dumps(snapshot.get("query_params") or {}, ensure_ascii=False, sort_keys=True)
        with self._conn(write=True) as conn:
            conn.execute(
                """
                INSERT INTO youtube_snapshots (
                    snapshot_id, scout_id, source_id, query_params_json, queried_at, expires_at,
                    videos_total, unique_channels, payload_json, payload_sha256, purged_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    snapshot_id,
                    scout_id,
                    source_id,
                    qparams,
                    snapshot["queried_at"],
                    snapshot["expires_at"],
                    int(snapshot.get("videos_total") or 0),
                    int(snapshot.get("unique_channels") or 0),
                    payload_json,
                    payload_sha,
                ),
            )
            if run_id:
                conn.execute(
                    "UPDATE runs SET input_ref = ?, input_sha256 = ? WHERE run_id = ?",
                    (f"yt-snap:{snapshot_id}", payload_sha, run_id),
                )
        return {"snapshot_id": snapshot_id, "payload_sha256": payload_sha}

    def bind_run_youtube_snapshot(self, run_id: str, snapshot_id: str, payload_sha256: str) -> None:
        """持久化运行与 YouTube 快照 id/hash 的锁定绑定（即便运行中途中断，重试仍锁定原快照）。"""

        with self._conn(write=True) as conn:
            conn.execute(
                "UPDATE runs SET input_ref = ?, input_sha256 = ? WHERE run_id = ?",
                (f"yt-snap:{snapshot_id}", payload_sha256, run_id),
            )

    def get_youtube_snapshot(self, snapshot_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM youtube_snapshots WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["query_params"] = json.loads(d["query_params_json"])
        d["payload"] = json.loads(d["payload_json"]) if d.get("payload_json") else None
        return d

    def find_reusable_youtube_snapshot(
        self,
        scout_id: str,
        query_params: dict,
        *,
        source_id: str | None = None,
        now: str | None = None,
    ) -> dict | None:
        """按 scout_id、source_id、规范查询参数（关键词+页数）、未到期且哈希完整查找最新可复用快照。"""

        target = json.dumps(query_params, ensure_ascii=False, sort_keys=True)
        now_iso = now or utc_now()
        with self._conn() as conn:
            if source_id is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM youtube_snapshots
                    WHERE scout_id = ? AND source_id = ? AND query_params_json = ?
                      AND purged_at IS NULL AND payload_json IS NOT NULL
                    ORDER BY queried_at DESC, rowid DESC
                    """,
                    (scout_id, source_id, target),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM youtube_snapshots
                    WHERE scout_id = ? AND query_params_json = ?
                      AND purged_at IS NULL AND payload_json IS NOT NULL
                    ORDER BY queried_at DESC, rowid DESC
                    """,
                    (scout_id, target),
                ).fetchall()
        for row in rows:
            d = dict(row)
            if yt_discovery.is_expired(d.get("expires_at"), now_iso):
                continue
            try:
                payload = json.loads(d["payload_json"])
                qparams = json.loads(d["query_params_json"])
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict) or payload.get("complete") is False:
                continue
            if yt_discovery.is_expired(payload.get("expires_at"), now_iso):
                continue
            if qparams != query_params or (payload.get("query_params") or {}) != query_params:
                continue
            if yt_discovery.snapshot_sha256(payload) != (d.get("payload_sha256") or ""):
                continue
            d["query_params"] = qparams
            d["payload"] = payload
            return d
        return None

    def purge_expired_youtube_data(self, now: str | None = None) -> dict:
        """到期自动清理 YouTube API 原始快照、历史运行明细与证据，保留无个人数据摘要与本地备注。"""

        now_iso = now or utc_now()
        purged_snapshots = 0
        purged_runs = 0
        with self._conn(write=True) as conn:
            snap_rows = conn.execute(
                "SELECT snapshot_id, expires_at, purged_at FROM youtube_snapshots"
            ).fetchall()
            purged_snap_ids: set[str] = set()
            snap_expires: dict[str, str] = {}
            for s in snap_rows:
                sid = s["snapshot_id"]
                snap_expires[sid] = s["expires_at"]
                if s["purged_at"]:
                    purged_snap_ids.add(sid)
                    continue
                if yt_discovery.is_expired(s["expires_at"], now_iso):
                    conn.execute(
                        "UPDATE youtube_snapshots SET payload_json = NULL, purged_at = ? WHERE snapshot_id = ?",
                        (now_iso, sid),
                    )
                    purged_snapshots += 1
                    purged_snap_ids.add(sid)

            rows = conn.execute(
                "SELECT run_id, input_ref, summary_json, items_json, evidence_keys_json FROM runs WHERE connector = ?",
                (cfg_mod.YOUTUBE_PUBLIC_CONNECTOR,),
            ).fetchall()
            for r in rows:
                try:
                    summary = json.loads(r["summary_json"] or "{}")
                except json.JSONDecodeError:
                    summary = {}
                if not isinstance(summary, dict):
                    summary = {}
                ref = str(r["input_ref"] or "").strip()
                snap_id = (
                    ref[len("yt-snap:"):].strip()
                    if ref.startswith("yt-snap:")
                    else str(summary.get("snapshot_id") or "").strip()
                )
                exp = summary.get("expires_at") or (snap_expires.get(snap_id) if snap_id else None)
                expired = bool(
                    (exp and yt_discovery.is_expired(exp, now_iso))
                    or (snap_id and snap_id in purged_snap_ids)
                )
                if not expired:
                    continue
                needs_update = (
                    not summary.get("youtube_data_purged_at")
                    or not summary.get("youtube_data_expired")
                    or (r["items_json"] or "[]") != "[]"
                    or (r["evidence_keys_json"] or "[]") != "[]"
                    or bool(summary.get("discovered_keys"))
                )
                if not needs_update:
                    continue
                summary["youtube_data_purged_at"] = summary.get("youtube_data_purged_at") or now_iso
                summary["youtube_data_expired"] = True
                summary["discovered_keys"] = []
                conn.execute(
                    "UPDATE runs SET summary_json = ?, items_json = '[]', evidence_keys_json = '[]' WHERE run_id = ?",
                    (json.dumps(summary, ensure_ascii=False), r["run_id"]),
                )
                purged_runs += 1
        return {"purged_snapshots": purged_snapshots, "purged_runs": purged_runs, "checked_at": now_iso}

    def _find_visible_mark_source(self, scout_id: str, account_key: str, run_id: str | None = None) -> str | None:
        """检查 account_key 是否属于该 Scout 当前有权查看的已成功运行账号，返回对应 source_id。

        给出 run_id 时只认该次运行（页面实际展示的来源/批次），不借其他来源的同名账号键放行。
        """

        with self._conn() as conn:
            if run_id is not None:
                rows = conn.execute(
                    "SELECT * FROM runs WHERE run_id = ? AND scout_id = ? AND status = 'succeeded'",
                    (run_id, scout_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM runs
                    WHERE scout_id = ? AND status = 'succeeded'
                    ORDER BY created_at DESC, rowid DESC
                    """,
                    (scout_id,),
                ).fetchall()
        for row in rows:
            run = self._decode_run(row)
            summ = run.get("summary") or {}
            if summ.get("auth_blocked"):
                continue
            if run["connector"] == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR and (
                summ.get("youtube_data_expired") or summ.get("youtube_data_purged_at")
            ):
                continue
            for it in run.get("items") or []:
                if it.get("item_key") == account_key:
                    return run["source_id"]
        return None

    def save_creator_review_mark(
        self,
        scout_id: str,
        account_key: str,
        *,
        status: str,
        reason: str,
        updated_by: str = "operator",
        run_id: str | None = None,
    ) -> dict:
        """保存运营对路径 B 候选频道的持久人工标记与理由（须属于该 Scout 当前有权查看的运行账号）。

        run_id：页面实际展示的运行；给出时标记绑定到该运行的来源，校验也只认该运行。
        """

        status_clean = str(status or "").strip()
        if status_clean not in yt_discovery.MARK_STATUS_LABELS:
            raise WorkbenchError(f"不支持的标记状态：{status_clean}")
        reason_clean = str(reason or "").strip()
        if status_clean == "follow_up" and not reason_clean:
            raise WorkbenchError("标为「值得跟进」时请填写理由")
        if len(reason_clean) > 2000:
            raise WorkbenchError("标记理由长度不能超过 2000 字符")
        acc_key = str(account_key or "").strip()
        if not acc_key:
            raise WorkbenchError("缺少候选账号标识")
        with self._conn() as conn:
            sc = conn.execute("SELECT scout_id FROM scouts WHERE scout_id = ?", (scout_id,)).fetchone()
            if sc is None:
                raise WorkbenchError(f"找不到 Scout：{scout_id}")
        visible_source_id = self._find_visible_mark_source(scout_id, acc_key, run_id)
        if visible_source_id is None:
            raise WorkbenchError(
                f"账号「{acc_key}」不属于该 Scout 当前有权查看的运行结果（可能归属其他 Scout、授权已撤回或数据已到期），禁止写入跟进标记"
            )
        now = utc_now()
        with self._conn(write=True) as conn:
            if not status_clean and not reason_clean:
                conn.execute(
                    "DELETE FROM creator_review_marks WHERE scout_id = ? AND account_key = ?",
                    (scout_id, acc_key),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO creator_review_marks (
                        scout_id, account_key, mark_status, reason, updated_at, updated_by, source_id
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(scout_id, account_key) DO UPDATE SET
                        mark_status = excluded.mark_status,
                        reason = excluded.reason,
                        updated_at = excluded.updated_at,
                        updated_by = excluded.updated_by,
                        source_id = excluded.source_id
                    """,
                    (scout_id, acc_key, status_clean, reason_clean, now, updated_by, visible_source_id),
                )
        return {
            "scout_id": scout_id,
            "account_key": acc_key,
            "mark_status": status_clean,
            "reason": reason_clean,
            "updated_at": now,
            "updated_by": updated_by,
            "source_id": visible_source_id,
        }

    def get_creator_review_marks(self, scout_id: str) -> dict[str, dict]:
        """读取该 Scout 当前有权查看的候选人工标记：授权撤回后受影响来源的标记不可见；到期清理但仍授权时本地备注保留。"""

        with self._conn() as conn:
            mark_rows = conn.execute(
                "SELECT * FROM creator_review_marks WHERE scout_id = ?",
                (scout_id,),
            ).fetchall()
            if not mark_rows:
                return {}
            run_rows = conn.execute(
                """
                SELECT * FROM runs
                WHERE scout_id = ? AND status = 'succeeded'
                ORDER BY created_at DESC, rowid DESC
                """,
                (scout_id,),
            ).fetchall()

        # 可见性按 (来源, 账号) 判定：其他来源下同名账号键不能让已撤权来源的标记重新可见
        visible_pairs: set[tuple[str, str]] = set()
        visible_legacy_accounts: set[str] = set()  # 未绑定来源的旧标记：仅按账号键兼容
        authorized_purged_sources: set[str] = set()
        for row in run_rows:
            run = self._decode_run(row)
            summ = run.get("summary") or {}
            if summ.get("auth_blocked"):
                continue
            expired = bool(summ.get("youtube_data_purged_at") or summ.get("youtube_data_expired"))
            for it in run.get("items") or []:
                visible_pairs.add((run["source_id"], it["item_key"]))
                visible_legacy_accounts.add(it["item_key"])
            if run["connector"] == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR and expired:
                authorized_purged_sources.add(run["source_id"])

        visible: dict[str, dict] = {}
        for r in mark_rows:
            d = dict(r)
            acc_key = d["account_key"]
            src_id = d.get("source_id")
            if src_id:
                if (src_id, acc_key) in visible_pairs:
                    visible[acc_key] = d
                elif src_id in authorized_purged_sources:
                    visible[acc_key] = d  # 该来源仍授权、仅数据到期：本地备注保留可见
            elif acc_key in visible_legacy_accounts:
                visible[acc_key] = d
        return visible

    # ---------------- Scout 与版本化管理

    def _decode_version(self, row) -> dict:
        d = dict(row)
        d["config"] = json.loads(d["config_json"])
        return d

    def _get_version_in(self, conn: sqlite3.Connection, version_id: str) -> dict:
        row = conn.execute(
            """
            SELECT v.*,
                   (SELECT COUNT(*) FROM runs r WHERE r.version_id = v.version_id) AS run_count
            FROM scout_versions v
            WHERE v.version_id = ?
            """,
            (version_id,),
        ).fetchone()
        if row is None:
            raise WorkbenchError(f"找不到 Scout 版本：{version_id}")
        return self._decode_version(row)

    def list_scouts(self, query: str = "") -> list[dict]:
        q = (query or "").strip().lower()
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM scouts ORDER BY updated_at DESC, created_at DESC").fetchall()
        scouts = []
        for row in rows:
            sc = dict(row)
            if q and q not in sc["name"].lower() and q not in sc["scout_id"].lower():
                continue
            sc["latest_version"] = self.get_version(sc["latest_version_id"]) if sc["latest_version_id"] else None
            sc["runs"] = self.list_runs(scout_id=sc["scout_id"], limit=5)
            sc["last_run"] = sc["runs"][0] if sc["runs"] else None
            sc["discovered_count"] = self._scout_discovered_count(sc["scout_id"])
            sc["profile_stats"] = self._scout_profile_stats(sc["scout_id"])
            scouts.append(sc)
        return scouts

    def _scout_discovered_count(self, scout_id: str) -> int:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM runs WHERE scout_id = ? AND status = 'succeeded' ORDER BY created_at ASC, rowid ASC",
                (scout_id,),
            ).fetchall()
        keys = set()
        for row in rows:
            run = self._decode_run(row)
            for it in run["items"]:
                if it.get("profile_only") and it.get("final_outcome") != "pass":
                    continue  # 按条件发现博主：只有命中画像的账号计入发现数，待核实与排除不计
                keys.add(it["item_key"])
        return len(keys)

    def _scout_profile_stats(self, scout_id: str) -> dict | None:
        """按条件发现博主 / YouTube 公开查询的 Scout 统计：区分本次（最近一次可见成功运行）与历次累计去重。

        累计口径按平台 + 账号 ID 取并集且不重叠：历次命中优先（与 _scout_discovered_count 一致），
        从未命中但待核实计入累计待核实，其余计入累计排除。命中画像不是需求商机，商机数恒为 0。
        """

        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM runs
                WHERE scout_id = ? AND status = 'succeeded' AND connector IN (?, ?)
                ORDER BY created_at ASC, rowid ASC
                """,
                (scout_id, cfg_mod.CREATOR_DISCOVERY_CONNECTOR, cfg_mod.YOUTUBE_PUBLIC_CONNECTOR),
            ).fetchall()
        if not rows:
            return None
        decoded = [self._decode_run(r) for r in rows]
        visible = [r for r in decoded if not (r.get("summary") or {}).get("auth_blocked")]
        blocked = [r for r in decoded if (r.get("summary") or {}).get("auth_blocked")]
        if not visible:
            reason = (blocked[-1].get("summary") or {}).get("auth_block_reason") or "授权已撤回"
            return {
                "hit": None,
                "verify": None,
                "excluded": None,
                "opportunities": 0,
                "latest": {"hit": None, "verify": None, "excluded": None, "run_id": None, "version_tag": None},
                "auth_blocked": True,
                "auth_block_reason": reason,
                "blocked_runs": len(blocked),
            }
        hit_keys: set[str] = set()
        verify_all: set[str] = set()
        excluded_all: set[str] = set()
        expired_runs = 0
        for run in visible:
            summ = run.get("summary") or {}
            if summ.get("youtube_data_expired") or summ.get("youtube_data_purged_at"):
                expired_runs += 1  # 到期运行的名单已不可得：不把缺失当成 0，累计口径降级为未知
                continue
            for it in run["items"]:
                if not it.get("profile_only"):
                    continue
                key = it["item_key"]
                outcome = it.get("final_outcome")
                if outcome == "pass":
                    hit_keys.add(key)
                elif outcome == "verify":
                    verify_all.add(key)
                elif outcome == "reject":
                    excluded_all.add(key)
        verify_keys = verify_all - hit_keys
        excluded_keys = excluded_all - hit_keys - verify_keys
        unknown = expired_runs > 0

        last = visible[-1]
        last_expired = bool(
            (last.get("summary") or {}).get("youtube_data_expired")
            or (last.get("summary") or {}).get("youtube_data_purged_at")
        )
        last_items = [it for it in last["items"] if it.get("profile_only")]
        latest = {
            "hit": sum(1 for it in last_items if it.get("final_outcome") == "pass"),
            "verify": sum(1 for it in last_items if it.get("final_outcome") == "verify"),
            "excluded": sum(1 for it in last_items if it.get("final_outcome") == "reject"),
            "run_id": last["run_id"],
            "version_tag": last["version_tag"],
        }
        if last_expired:
            latest = {**latest, "hit": None, "verify": None, "excluded": None, "expired": True}
        return {
            "hit": None if unknown else len(hit_keys),
            "verify": None if unknown else len(verify_keys),
            "excluded": None if unknown else len(excluded_keys),
            "counts_unknown_reason": (
                f"{expired_runs} 次运行的 YouTube API 原始数据已到期清理，名单不可得，累计计数为未知而非 0"
                if unknown
                else ""
            ),
            "opportunities": 0,
            "latest": latest,
            "auth_blocked": False,
            "blocked_runs": len(blocked),
            "expired_runs": expired_runs,
        }

    def get_scout(self, scout_id: str) -> dict:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM scouts WHERE scout_id = ?", (scout_id,)).fetchone()
        if row is None:
            raise WorkbenchError(f"找不到 Scout：{scout_id}")
        sc = dict(row)
        sc["versions"] = self.list_versions(scout_id)
        sc["latest_version"] = next((v for v in sc["versions"] if v["version_id"] == sc["latest_version_id"]), None)
        sc["active_version"] = next((v for v in sc["versions"] if v["version_id"] == sc["active_version_id"]), None)
        sc["runs"] = self.list_runs(scout_id=scout_id, limit=50)
        return sc

    def list_versions(self, scout_id: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT v.*,
                       (SELECT COUNT(*) FROM runs r WHERE r.version_id = v.version_id) AS run_count
                FROM scout_versions v
                WHERE v.scout_id = ?
                ORDER BY v.version_num DESC
                """,
                (scout_id,),
            ).fetchall()
        return [self._decode_version(r) for r in rows]

    def get_version(self, version_id: str) -> dict:
        with self._conn() as conn:
            return self._get_version_in(conn, version_id)

    def create_scout(
        self,
        *,
        name: str,
        path_type: str,
        config: dict,
        change_note: str = "初始草稿",
    ) -> dict:
        """创建新 Scout 与 v1（草稿），绝不触发采集运行。"""

        name = (name or "").strip()
        if not name:
            raise WorkbenchError("Scout 名称不能为空")
        source_id = (config.get("source") or {}).get("source_id")
        if not source_id:
            raise WorkbenchError("必须选择一个数据源")

        scout_id = new_id("scout")
        version_id = new_id("ver")
        version_tag = f"{scout_id}-v1"
        now = utc_now()
        with self._conn(write=True) as conn:
            source = self._get_source_in(conn, source_id)
            normalized = _validate_scout_config(path_type, source, config, self.project_dir, self.extra_roots, conn=conn)
            conn.execute(
                """
                INSERT INTO scouts (
                    scout_id, name, path_type, status, active_version_id, latest_version_id, created_at, updated_at
                ) VALUES (?, ?, ?, 'draft', ?, ?, ?, ?)
                """,
                (scout_id, name, path_type, version_id, version_id, now, now),
            )
            conn.execute(
                """
                INSERT INTO scout_versions (
                    version_id, scout_id, version_num, version_tag, parent_version_id,
                    change_note, config_json, created_at
                ) VALUES (?, ?, 1, ?, NULL, ?, ?, ?)
                """,
                (
                    version_id, scout_id, version_tag, (change_note or "初始草稿").strip(),
                    json.dumps(normalized, ensure_ascii=False), now,
                ),
            )
        return self.get_scout(scout_id)

    def save_scout_version(
        self,
        scout_id: str,
        *,
        name: str,
        config: dict,
        base_version_id: str | None = None,
        change_note: str = "",
        create_new_version: bool = True,
    ) -> tuple[dict, dict]:
        """在单个 BEGIN IMMEDIATE 写事务内校验是否已运行并分配新版本号，防止并发覆盖已用版本。"""

        name = (name or "").strip()
        if not name:
            raise WorkbenchError("Scout 名称不能为空")
        source_id = (config.get("source") or {}).get("source_id")
        if not source_id:
            raise WorkbenchError("必须选择一个数据源")

        now = utc_now()
        with self._conn(write=True) as conn:
            sc_row = conn.execute("SELECT * FROM scouts WHERE scout_id = ?", (scout_id,)).fetchone()
            if sc_row is None:
                raise WorkbenchError(f"找不到 Scout：{scout_id}")
            source = self._get_source_in(conn, source_id)
            normalized = _validate_scout_config(sc_row["path_type"], source, config, self.project_dir, self.extra_roots, conn=conn)

            target_base_id = base_version_id or sc_row["latest_version_id"]
            parent = self._get_version_in(conn, target_base_id)
            if parent["scout_id"] != scout_id:
                raise WorkbenchError("基础版本不属于当前 Scout")

            run_refs = conn.execute(
                "SELECT COUNT(*) FROM runs WHERE version_id = ?", (parent["version_id"],)
            ).fetchone()[0]
            must_branch = create_new_version or run_refs > 0

            if not must_branch:
                conn.execute(
                    "UPDATE scout_versions SET config_json = ?, change_note = ? WHERE version_id = ?",
                    (
                        json.dumps(normalized, ensure_ascii=False),
                        (change_note or parent["change_note"]).strip(),
                        parent["version_id"],
                    ),
                )
                conn.execute(
                    "UPDATE scouts SET name = ?, updated_at = ? WHERE scout_id = ?",
                    (name, now, scout_id),
                )
                saved_version_id = parent["version_id"]
            else:
                max_num = conn.execute(
                    "SELECT COALESCE(MAX(version_num), 0) FROM scout_versions WHERE scout_id = ?",
                    (scout_id,),
                ).fetchone()[0]
                next_num = int(max_num) + 1
                saved_version_id = new_id("ver")
                version_tag = f"{scout_id}-v{next_num}"
                conn.execute(
                    """
                    INSERT INTO scout_versions (
                        version_id, scout_id, version_num, version_tag, parent_version_id,
                        change_note, config_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        saved_version_id, scout_id, next_num, version_tag, parent["version_id"],
                        (change_note or f"基于 v{parent['version_num']} 保存新版本").strip(),
                        json.dumps(normalized, ensure_ascii=False), now,
                    ),
                )
                conn.execute(
                    """
                    UPDATE scouts
                    SET name = ?, latest_version_id = ?, active_version_id = ?, updated_at = ?
                    WHERE scout_id = ?
                    """,
                    (name, saved_version_id, saved_version_id, now, scout_id),
                )
        return self.get_scout(scout_id), self.get_version(saved_version_id)

    def set_scout_status(self, scout_id: str, status: str) -> dict:
        if status not in ("draft", "enabled"):
            raise WorkbenchError(f"无效的 Scout 状态：{status}")
        with self._conn(write=True) as conn:
            row = conn.execute("SELECT 1 FROM scouts WHERE scout_id = ?", (scout_id,)).fetchone()
            if row is None:
                raise WorkbenchError(f"找不到 Scout：{scout_id}")
            conn.execute(
                "UPDATE scouts SET status = ?, updated_at = ? WHERE scout_id = ?",
                (status, utc_now(), scout_id),
            )
        return self.get_scout(scout_id)

    # ---------------- 独立后台运行、可恢复冻结证据与中断恢复

    def _decode_run(self, row) -> dict:
        d = dict(row)
        d["auth_check"] = json.loads(d.pop("auth_check_json"))
        d["evidence_keys"] = json.loads(d.pop("evidence_keys_json"))
        d["summary"] = json.loads(d.pop("summary_json"))
        d["items"] = json.loads(d.pop("items_json"))
        if d["connector"] == cfg_mod.CREATOR_DISCOVERY_CONNECTOR and d["status"] == "succeeded":
            self._project_discovery_run(d)
        elif d["connector"] == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR and d["status"] == "succeeded":
            self._project_youtube_run(d)
        return d

    def _project_youtube_run(self, run: dict) -> None:
        """YouTube 公开只读查询历史运行：每次读取均核验当前来源授权与 API 数据保留期限。"""

        try:
            source = self.get_source(run["source_id"])
            purpose = (run["auth_check"] or {}).get("purpose") or "creator_scouting"
            source_ok = check_source_authorization(source, purpose)["allowed"]
        except WorkbenchError:
            source_ok = False

        summ = run.get("summary") if isinstance(run.get("summary"), dict) else {}
        if not source_ok:
            reason = (
                "数据源已删除或用途授权已撤回：受影响 YouTube 历史批次返回授权阻断摘要，"
                "不列出频道、视频依据或命中明细。"
            )
            run["items"] = []
            run["evidence_keys"] = []
            run["summary"] = {
                "path_type": "youtube_discovery",
                "profile_only": True,
                "auth_blocked": True,
                "auth_block_reason": reason,
                "projected_at_read": reason,
                "data_class": summ.get("data_class", run.get("data_class")),
                "platform": "youtube",
                "snapshot_id": summ.get("snapshot_id"),
                "snapshot_sha256": summ.get("snapshot_sha256", run.get("input_sha256")),
                "reused_snapshot": summ.get("reused_snapshot"),
                "queried_at": summ.get("queried_at"),
                "expires_at": summ.get("expires_at"),
                "youtube_data_purged_at": summ.get("youtube_data_purged_at"),
                "youtube_data_expired": bool(summ.get("youtube_data_expired") or summ.get("youtube_data_purged_at")),
                "filters": None,
                "breakdown": {},
                "videos_total": None,
                "unique_channels": None,
                "duplicate_video_hits": None,
                "parsed": None,
                "inserted": None,
                "existing": None,
                "evaluated_items": 0,
                "accounts_total": None,
                "unique_accounts": None,
                "duplicates": None,
                "discovered_accounts": None,
                "discovered_keys": [],
                "passed": None,
                "rejected": None,
                "verify": None,
                "blocked": None,
                "evaluated_at": summ.get("evaluated_at", run.get("evaluated_at")),
                "evaluated_at_mode": summ.get("evaluated_at_mode", run.get("evaluated_at_mode")),
                "observed_at": summ.get("observed_at", run.get("observed_at")),
                "note": reason,
            }
            return

        purged_at = summ.get("youtube_data_purged_at")
        exp = summ.get("expires_at")
        expired_now = bool(exp and yt_discovery.is_expired(exp))
        if purged_at or expired_now:
            run["items"] = []
            run["evidence_keys"] = []
            summ["discovered_keys"] = []
            summ["youtube_data_expired"] = True
            if not purged_at:
                summ["youtube_data_expired_at_read"] = True
                summ["note"] = "该批次 YouTube API 原始数据已超过保留期限，已停止展示明细与证据，请重新查询 YouTube。"
            run["summary"] = summ

    def _project_discovery_run(self, run: dict) -> None:
        """按条件发现博主的历史运行：每次读取都按**当前**数据源授权重新投影。

        - 撤回整个用途或数据源已删除：返回授权阻断摘要，不列账号/姓名/命中明细（归档原件留库不删）。
        - 参与本次筛选的字段权限被撤回：为避免从 filters + 逐账号命中反推该字段，整次历史运行同样返回授权阻断摘要。
        - 仅展示类或未参与本次筛选的字段（如受众性别分布）被撤回：仅移除该字段展示值，保留其余明细。
        """

        granted: set[str] = set()
        try:
            source = self.get_source(run["source_id"])
            purpose = (run["auth_check"] or {}).get("purpose")
            source_ok = check_source_authorization(source, purpose)["allowed"]
            granted = {
                f
                for f, v in ((source.get("config") or {}).get("field_permissions") or {}).items()
                if v == discovery.GRANTED
            }
        except WorkbenchError:
            source_ok = False

        summ = run.get("summary") if isinstance(run.get("summary"), dict) else {}
        filters = summ.get("filters") if isinstance(summ.get("filters"), dict) else None
        used_filter_fields: set[str] = set(discovery.used_fields(filters)) if filters else set()
        for item in run["items"]:
            for chk in item.get("checks") or []:
                field = chk.get("field")
                if field:
                    used_filter_fields.add(field)
        revoked_filter_fields = sorted(f for f in used_filter_fields if f not in granted)

        if not source_ok or revoked_filter_fields:
            if not source_ok:
                reason = (
                    "数据源已删除或用途授权已撤回：受影响历史批次返回授权阻断摘要，"
                    "不列出账号、姓名或命中明细（归档原件保留在数据库中，不对外展示）。"
                )
            else:
                labels = "、".join(discovery.FIELD_LABELS.get(f, f) for f in revoked_filter_fields)
                reason = (
                    f"参与本次筛选的字段授权已撤回（{labels}）：为避免从筛选条件与逐账号命中反推撤权字段，"
                    "受影响历史批次返回授权阻断摘要，不列出账号、姓名或命中明细（归档原件保留在数据库中，不对外展示）。"
                )
            run["items"] = []
            run["summary"] = {
                "path_type": "creator_discovery",
                "profile_only": True,
                "auth_blocked": True,
                "auth_block_reason": reason,
                "revoked_fields": revoked_filter_fields,
                "projected_at_read": reason,
                "data_class": summ.get("data_class", run.get("data_class")),
                "inputs_sha256": summ.get("inputs_sha256", run.get("input_sha256")),
                "export": summ.get("export"),
                "input_verification": summ.get("input_verification"),
                "platform": summ.get("platform"),
                "filters": None,
                "field_access": {},
                "parsed": None,
                "inserted": None,
                "existing": None,
                "evaluated_items": 0,
                "accounts_total": None,
                "unique_accounts": None,
                "duplicates": None,
                "anchor_date": summ.get("anchor_date"),
                "as_of": summ.get("as_of"),
                "discovered_accounts": None,
                "discovered_keys": [],
                "passed": None,
                "rejected": None,
                "verify": None,
                "blocked": None,
                "evaluated_at": summ.get("evaluated_at", run.get("evaluated_at")),
                "evaluated_at_mode": summ.get("evaluated_at_mode", run.get("evaluated_at_mode")),
                "observed_at": summ.get("observed_at", run.get("observed_at")),
                "input_ref": summ.get("input_ref", run.get("input_ref")),
                "note": reason,
            }
            return

        key_fields = {"growth_window": discovery.GROWTH, "active_followers": discovery.ACTIVE, "alt_metric": discovery.ALT}
        hidden = False
        for item in run["items"]:
            if not item.get("profile_only"):
                continue
            if item.get("audience_gender") is not None and discovery.AUDIENCE_GENDER not in granted:
                item["audience_gender"] = None  # 展示字段授权被撤回：不再返回曾授权的旧值
                hidden = True
            values = item.get("matched_values")
            if isinstance(values, dict):
                for key in list(values):
                    if key_fields.get(key, key) not in granted:
                        values.pop(key)
                        hidden = True
        if isinstance(summ.get("field_access"), dict):
            for field, info in summ["field_access"].items():
                if isinstance(info, dict) and info.get("usable") and field not in granted:
                    info["usable"] = False
                    info["status"] = discovery.NOT_GRANTED
                    info["label"] = "授权已撤回，不再显示"
                    hidden = True
        if hidden and isinstance(run.get("summary"), dict):
            run["summary"]["projected_at_read"] = "已按当前数据源授权重新投影；撤权字段不再显示"


    def list_runs(self, *, scout_id: str | None = None, limit: int = 50) -> list[dict]:
        with self._conn() as conn:
            if scout_id is not None:
                rows = conn.execute(
                    "SELECT * FROM runs WHERE scout_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (scout_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM runs ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [self._decode_run(r) for r in rows]

    def get_run(self, run_id: str) -> dict:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise WorkbenchError(f"找不到运行记录：{run_id}")
        return self._decode_run(row)

    def get_run_evidence(self, run_id: str, *, item_key: str | None = None) -> list[dict]:
        """供 W3/W4 与商机详情只读复用：严格按本次运行冻结的 evidence_keys 读取当批证据。

        - 采购：返回 buyer_id、buyer_name、原文校验状态（verified / verify_status），缺失或哈希不符
          绝不返回 raw_json，也不越权补全。
        - 博主：直接从运行冻结记录读出该候选的完整授权原件与哈希并复验 sha256，即使原输入同名文件
          已被替换或删除仍可复查，绝不重读当前磁盘文件做越权补全。
        """

        run_row = self.get_run(run_id)
        frozen = run_row["evidence_keys"]
        if item_key is not None:
            item = next((it for it in run_row["items"] if it["item_key"] == item_key), None)
            if item is None:
                raise WorkbenchError(f"运行 {run_id} 中找不到条目：{item_key}")
            allowed_releases = set(item.get("release_ids") or [])
            if run_row["connector"] == cfg_mod.OPERATOR_CONNECTOR:
                frozen = [e for e in frozen if e.get("candidate_id") == item_key]
            else:
                frozen = [
                    e for e in frozen
                    if e.get("ocid") == item["ocid"] and (not allowed_releases or e.get("release_id") in allowed_releases)
                ]

        if run_row["connector"] == cfg_mod.OPERATOR_CONNECTOR:
            out = []
            for entry in frozen:
                cand_raw = entry.get("candidate_raw_json")
                auth_raw = entry.get("authorization_raw_json")
                cand_ok = isinstance(cand_raw, str) and text_sha256(cand_raw) == entry.get("candidate_sha256")
                auth_ok = isinstance(auth_raw, str) and text_sha256(auth_raw) == entry.get("authorization_sha256")
                ok = cand_ok and auth_ok
                verify_status = "verified" if ok else ("missing" if cand_raw is None or auth_raw is None else "mismatch")
                out.append(
                    {
                        "source": entry["source"],
                        "candidate_id": entry["candidate_id"],
                        "buyer_id": entry.get("buyer_id") or "",
                        "buyer_name": entry.get("buyer_name") or "",
                        "evidence_ref": entry.get("evidence_ref") or "",
                        "data_class": entry.get("data_class") or run_row["data_class"],
                        "currency": entry.get("currency") or "",
                        "inputs_sha256": entry.get("inputs_sha256") or "",
                        "input_ref": entry.get("input_ref") or "",
                        "final_outcome": entry.get("final_outcome") or "",
                        "authorization_sha256": entry.get("authorization_sha256") or "",
                        "candidate_sha256": entry.get("candidate_sha256") or "",
                        "authorization": json.loads(auth_raw) if auth_ok else None,
                        "candidate": json.loads(cand_raw) if cand_ok else None,
                        "authorization_raw_json": auth_raw if auth_ok else None,
                        "candidate_raw_json": cand_raw if cand_ok else None,
                        "verified": ok,
                        "verify_status": verify_status,
                    }
                )
            return out

        if not frozen:
            return []

        pool_db = Path(run_row["pool_db_path"])
        if not pool_db.is_file():
            return [
                {**entry, "raw_json": None, "verified": False, "verify_status": "missing"}
                for entry in frozen
            ]
        out = []
        with contextlib.closing(sqlite3.connect(f"{pool_db.as_uri()}?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            for entry in frozen:
                row = conn.execute(
                    "SELECT * FROM evidence WHERE source = ? AND ocid = ? AND release_id = ?",
                    (entry["source"], entry["ocid"], entry["release_id"]),
                ).fetchone()
                if row is None:
                    out.append({**entry, "raw_json": None, "verified": False, "verify_status": "missing"})
                    continue
                digest = text_sha256(row["raw_json"])
                verified = digest == entry["raw_sha256"]
                out.append(
                    {
                        **entry,
                        "buyer_id": (row["buyer_id"] if verified else entry.get("buyer_id")) or "",
                        "buyer_name": (row["buyer_name"] if verified else entry.get("buyer_name")) or "",
                        "title": row["title"] if verified else None,
                        "tender_status": row["tender_status"] if verified else None,
                        "tender_period_end": row["tender_period_end"] if verified else None,
                        "amount": row["amount"] if verified else None,
                        "currency": row["currency"] if verified else None,
                        "notice_url": row["notice_url"] if verified else None,
                        "raw_json": row["raw_json"] if verified else None,
                        "verified": verified,
                        "verify_status": "verified" if verified else "mismatch",
                    }
                )
        return out

    def get_run_item(self, run_id: str, item_key: str) -> dict:
        """供 W3/W4 与商机详情只读复用：返回真实 Scout/版本、该条最终筛选、buyer_id 与冻结证据。"""

        run_row = self.get_run(run_id)
        if (run_row.get("summary") or {}).get("auth_blocked"):
            raise WorkbenchError(
                f"运行 {run_id} 因授权已撤回已被阻断，找不到可查看条目：{item_key}"
            )
        if (run_row.get("summary") or {}).get("youtube_data_expired") or (run_row.get("summary") or {}).get("youtube_data_purged_at"):
            raise WorkbenchError(
                f"运行 {run_id} 的 YouTube API 原始数据已到期清理，无法查看明细条目：{item_key}"
            )
        item = next((it for it in run_row["items"] if it["item_key"] == item_key), None)
        if item is None:
            raise WorkbenchError(f"运行 {run_id} 中找不到条目：{item_key}")
        scout = self.get_scout(run_row["scout_id"])
        version = self.get_version(run_row["version_id"])
        return {
            "scout": {
                "scout_id": scout["scout_id"],
                "name": scout["name"],
                "path_type": scout["path_type"],
                "status": scout["status"],
            },
            "version": version,
            "run": run_row,
            "item": item,
            "evidence": self.get_run_evidence(run_id, item_key=item_key),
        }

    def overview_stats(self) -> dict:
        """探测流程首页的五项统计（诚实统计当前工作台真实数据；有效商机/通过验证在 W4 闭环前为 0）。"""

        scouts = self.list_scouts()
        with self._conn() as conn:
            active_scouts = conn.execute(
                "SELECT COUNT(DISTINCT scout_id) FROM runs WHERE status = 'succeeded'"
            ).fetchone()[0]
        discovered = sum(sc["discovered_count"] for sc in scouts)
        return {
            "total_scouts": len(scouts),
            "active_scouts": active_scouts,
            "discovered": discovered,
            "effective": 0,
            "validated": 0,
        }

    def _pool_path_for(self, scout_id: str, data_class: str) -> Path:
        """按 (scout_id, data_class) 分离池库，杜绝回放样本与真实数据混入同一池库。"""

        return self.pools_dir / f"{scout_id}-{data_class}.sqlite"

    def _compute_auto_window(self, pool_db: Path, src_cfg: dict, *, now_dt: datetime | None = None) -> tuple[str, str | None, str | None]:
        """计算并确定自动采集窗口（尚未发请求，供 start_run 先持久化再执行）。"""

        stages = src_cfg.get("stages") or "tender"
        initial_from = src_cfg.get("initial_from") or "2026-11-30T08:00:00"
        max_window = int(src_cfg.get("max_window_minutes", 480))
        completed_to = None
        if pool_db.is_file():
            conn = pool_store.connect(str(pool_db), create=False)
            try:
                completed_to = pool_store.read_progress(conn, find_tender.CONNECTOR, find_tender.API_URL, stages)
            finally:
                conn.close()
        now = now_dt or harvest.source_now()
        if now.tzinfo is not None:
            # 调用方可传带时区的时刻；接口窗口按伦敦墙钟（无时区）计算
            now = now.astimezone(ZoneInfo(harvest.SOURCE_ZONE)).replace(tzinfo=None)
        win = harvest.next_window(
            completed_to,
            initial_from=initial_from,
            max_window_minutes=max_window,
            now=now,
        )
        if win is None:
            return "auto_empty", completed_to or initial_from, None
        return "auto", win[0], win[1]

    def start_run(
        self,
        scout_id: str,
        *,
        version_id: str | None = None,
        trigger_kind: str = "manual",
        retry_of_run_id: str | None = None,
        origin_trigger: str | None = None,
        window_mode_override: str | None = None,
        window_from: str | None = None,
        window_to: str | None = None,
        input_override: str | None = None,
        expected_input_sha256: str | None = None,
        evaluated_at: str | None = None,
        evaluated_at_mode: str | None = None,
        observed_at: str | None = None,
        sync: bool = False,
        delay_seconds: float = 0.0,
        fetch_fn=None,
        now_dt: datetime | None = None,
        after_pool_commit_hook=None,
    ) -> dict:
        """在单次 BEGIN IMMEDIATE 写事务内校验触发状态、授权检查（先于打开任何本地文件！）、
        绑定版本、持久化窗口/输入原件与评估时点，再启动独立后台线程。"""

        w_from = (window_from or "").strip() or None
        w_to = (window_to or "").strip() or None
        if (w_from is None) != (w_to is None) and window_mode_override != "auto_empty":
            raise WorkbenchError("手动指定窗口时，开始时间与结束时间必须同时填写")
        if w_from and w_to:
            start = find_tender.parse_time(w_from)
            end = find_tender.parse_time(w_to)
            if end <= start:
                raise WorkbenchError("窗口结束时间必须晚于开始时间")

        obs_text = (observed_at or "").strip() or utc_now()
        try:
            rules.parse_evaluated_at(obs_text)
        except ValueError as exc:
            raise WorkbenchError(f"观察时点不合法：{exc}") from None

        run_id = new_id("run")
        now = utc_now()
        blocked_immediately = False

        with self._conn(write=True) as conn:
            sc_row = conn.execute("SELECT * FROM scouts WHERE scout_id = ?", (scout_id,)).fetchone()
            if sc_row is None:
                raise WorkbenchError(f"找不到 Scout：{scout_id}")
            target_ver_id = version_id or sc_row["active_version_id"] or sc_row["latest_version_id"]
            ver = self._get_version_in(conn, target_ver_id)
            if ver["scout_id"] != scout_id:
                raise WorkbenchError("所选版本不属于该 Scout")

            src_cfg = ver["config"]["source"]
            source = self._get_source_in(conn, src_cfg["source_id"])
            spec = get_connector(source["connector"])

            manual_eval = (evaluated_at or "").strip()
            cfg_eval = (ver["config"]["screening"].get("evaluated_at") or "").strip()
            if manual_eval and evaluated_at_mode:
                # 重试：时点与其「来源模式」都沿用原运行记录，不把 runtime_frozen 误标成 override
                eval_text, eval_mode = manual_eval, evaluated_at_mode
            elif manual_eval:
                eval_text, eval_mode = manual_eval, "override"
            elif cfg_eval:
                eval_text, eval_mode = cfg_eval, "configured"
            else:
                eval_text, eval_mode = obs_text, "runtime_frozen"
            try:
                rules.parse_evaluated_at(eval_text)
            except ValueError as exc:
                raise WorkbenchError(f"评估时点不合法：{exc}") from None

            if source["connector"] == find_tender.CONNECTOR:
                ingest_channel = "find_tender_api" if source["access_mode"] == "api" else "find_tender_replay"
                data_class = "real" if source["access_mode"] == "api" else "replay"
            elif source["connector"] == cfg_mod.OPERATOR_CONNECTOR:
                ingest_channel = "creator_operator_file"
                data_class = "simulated"
            elif source["connector"] == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
                ingest_channel = "youtube_public_api"
                data_class = "operational"
            else:
                ingest_channel = f"{source['connector']}_{source['access_mode']}"
                data_class = "real" if source["access_mode"] == "api" else "replay"

            pool_db = self._pool_path_for(scout_id, data_class)

            # 关键：采集前授权检查必须先于任何本地文件打开、stat 或网络请求！
            purpose = src_cfg.get("purpose") or spec["default_purpose"]
            auth = check_source_authorization(source, purpose)
            if auth["allowed"] and source["connector"] == cfg_mod.CREATOR_DISCOVERY_CONNECTOR:
                # 启用的筛选字段必须仍在数据源授权范围内：先于打开导出文件核对
                field_block = _discovery_permission(source, ver["config"])
                if field_block is not None:
                    auth = field_block
            if auth["allowed"]:
                replay_blocked = self.replay_block(source)
                if replay_blocked is not None:
                    auth = replay_blocked
            effective_trigger = origin_trigger or trigger_kind
            if auth["allowed"] and effective_trigger == "scheduled" and sc_row["status"] != "enabled":
                # 停用的 Scout 不接受定时采集（含对定时运行的重试）：留下可见的 blocked 记录，
                # 与授权阻断同形；人工试跑（manual）不受此门禁，按页面设计允许。
                auth = {
                    "allowed": False,
                    "status": "scout_disabled",
                    "purpose": purpose,
                    "reason": (
                        f"Scout「{sc_row['name']}」当前为"
                        f"{'草稿' if sc_row['status'] == 'draft' else sc_row['status']}状态，不接受定时采集"
                        "（含对定时运行的重试）；请先启用，或改用人工试跑。未发起任何请求，也未打开任何来源文件。"
                    ),
                    "checked_at": utc_now(),
                }

            discovery_text = None
            if (auth["allowed"] and source["connector"] == cfg_mod.CREATOR_DISCOVERY_CONNECTOR
                    and self.replay_only and expected_input_sha256 is None):
                # 重试带冻结指纹：不打开现有导出（文件可能已移走或轮替），只认冻结输入与当前授权
                # 显式 --replay：operational 导出在冻结输入、入队等任何持久化之前拒绝。
                # 这一次读到的文本同时用于下面的脱敏与冻结，不再二次读文件（防文件轮替）。
                _, discovery_text, pre_doc = _read_discovery_source_text(self, source)
                pre_block = self.replay_block(source, inputs_data_class=pre_doc["data_class"])
                if pre_block is not None:
                    pre_block["checked_at"] = utc_now()
                    auth = pre_block
            input_ref = None
            input_sha256 = expected_input_sha256
            window_mode = window_mode_override or "file"

            if not auth["allowed"]:
                blocked_immediately = True
                if source["access_mode"] in FILE_ACCESS_MODES:
                    fallback_path = _scout_file_input(src_cfg, source)
                    input_ref = (input_override or "").strip() or fallback_path or source["endpoint_or_path"]
                    window_mode = "file"
                else:
                    window_mode = "manual" if (w_from and w_to) else "auto"
                    input_ref = source["endpoint_or_path"]

                conn.execute(
                    """
                    INSERT INTO runs (
                        run_id, scout_id, version_id, version_tag, source_id, connector, access_mode,
                        ingest_channel, data_class, status, trigger_kind, retry_of_run_id, origin_trigger, owner_id,
                        pool_db_path, window_mode, window_from, window_to, input_ref, input_sha256,
                        evaluated_at, evaluated_at_mode, observed_at,
                        auth_check_json, evidence_keys_json, summary_json, items_json,
                        error_message, started_at, finished_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'blocked_before_fetch', ?, 'blocked', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', '{}', '[]', ?, ?, ?, ?)
                    """,
                    (
                        run_id, scout_id, ver["version_id"], ver["version_tag"],
                        source["source_id"], source["connector"], source["access_mode"],
                        data_class, trigger_kind, retry_of_run_id, origin_trigger, self.owner_id,
                        str(pool_db), window_mode, w_from, w_to, input_ref, input_sha256,
                        eval_text, eval_mode, obs_text,
                        json.dumps(auth, ensure_ascii=False), auth["reason"], now, now, now,
                    ),
                )
                conn.execute(
                    "UPDATE sources SET last_run_at = ?, last_result_summary = ? WHERE source_id = ?",
                    (now, f"授权阻断：{auth['status']}", source["source_id"]),
                )
            else:
                if source["access_mode"] in FILE_ACCESS_MODES:
                    window_mode = "file"
                    fallback_path = _scout_file_input(src_cfg, source)
                    input_ref = (input_override or "").strip() or fallback_path or source["endpoint_or_path"]
                    resolved = resolve_project_file(self.project_dir, input_ref, self.extra_roots)
                    if source["connector"] == cfg_mod.CREATOR_DISCOVERY_CONNECTOR:
                        # 只能读数据源登记的导出文件：覆盖路径/重试不得借该来源授权读其他文件
                        _assert_discovery_input(self.project_dir, source, input_ref, self.extra_roots)
                    if expected_input_sha256 is None:
                        if not resolved.is_file():
                            raise WorkbenchError(f"输入文件不存在：{input_ref}")
                        raw_text = discovery_text if discovery_text is not None else resolved.read_text(encoding="utf-8")
                        if source["connector"] == cfg_mod.CREATOR_DISCOVERY_CONNECTOR:
                            try:
                                raw_text = _freeze_discovery_text(source, raw_text)  # 只冻结脱敏后的导出
                            except discovery.DiscoveryError as exc:
                                raise WorkbenchError(str(exc)) from None
                        input_sha256 = self._freeze_input_text(conn, raw_text)
                elif source["connector"] == find_tender.CONNECTOR and source["access_mode"] == "api":
                    max_window = int(src_cfg.get("max_window_minutes", 480))
                    if w_from and w_to:
                        start = find_tender.parse_time(w_from)
                        end = find_tender.parse_time(w_to)
                        if end - start > timedelta(minutes=max_window):
                            raise WorkbenchError(f"手动窗口宽度超过配置的 max_window_minutes={max_window}")
                    if window_mode_override is not None:
                        window_mode = window_mode_override
                    elif w_from and w_to:
                        window_mode = "manual"
                    else:
                        window_mode, w_from, w_to = self._compute_auto_window(pool_db, src_cfg, now_dt=now_dt)
                    stages = src_cfg.get("stages") or "tender"
                    input_ref = f"stages={stages}, window={w_from or '-'}..{w_to or 'empty'}"
                else:
                    window_mode = window_mode_override or ("manual" if (w_from and w_to) else "auto")
                    input_ref = (input_override or "").strip() or source["endpoint_or_path"]
                    if (
                        source["connector"] == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR
                        and input_ref.startswith("yt-snap:")
                        and input_sha256 is None
                    ):
                        snap_id = input_ref[len("yt-snap:"):].strip()
                        snap_db = conn.execute(
                            "SELECT scout_id, source_id, payload_sha256, purged_at, expires_at FROM youtube_snapshots WHERE snapshot_id = ?",
                            (snap_id,),
                        ).fetchone()
                        if (
                            snap_db is not None
                            and snap_db["scout_id"] == scout_id
                            and snap_db["source_id"] == source["source_id"]
                            and not snap_db["purged_at"]
                            and not yt_discovery.is_expired(snap_db["expires_at"])
                        ):
                            input_sha256 = snap_db["payload_sha256"]

                conn.execute(
                    """
                    INSERT INTO runs (
                        run_id, scout_id, version_id, version_tag, source_id, connector, access_mode,
                        ingest_channel, data_class, status, trigger_kind, retry_of_run_id, origin_trigger, owner_id,
                        pool_db_path, window_mode, window_from, window_to, input_ref, input_sha256,
                        evaluated_at, evaluated_at_mode, observed_at,
                        auth_check_json, evidence_keys_json, summary_json, items_json,
                        error_message, started_at, finished_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', '{}', '[]', NULL, NULL, NULL, ?)
                    """,
                    (
                        run_id, scout_id, ver["version_id"], ver["version_tag"],
                        source["source_id"], source["connector"], source["access_mode"],
                        ingest_channel, data_class, trigger_kind, retry_of_run_id, origin_trigger, self.owner_id,
                        str(pool_db), window_mode, w_from, w_to, input_ref, input_sha256,
                        eval_text, eval_mode, obs_text,
                        json.dumps(auth, ensure_ascii=False), now,
                    ),
                )

        if blocked_immediately:
            return self.get_run(run_id)

        if sync:
            self._execute_run(
                run_id,
                delay_seconds=delay_seconds,
                fetch_fn=fetch_fn,
                after_pool_commit_hook=after_pool_commit_hook,
            )
            return self.get_run(run_id)

        thread = threading.Thread(
            target=self._execute_run,
            args=(run_id,),
            kwargs={
                "delay_seconds": delay_seconds,
                "fetch_fn": fetch_fn,
                "after_pool_commit_hook": after_pool_commit_hook,
            },
            name=f"pigsy-run-{run_id}",
            daemon=True,
        )
        with self._threads_lock:
            self._active_threads[run_id] = thread
        thread.start()
        return self.get_run(run_id)

    def retry_run(self, run_id: str, *, sync: bool = False, fetch_fn=None) -> dict:
        """幂等重试：严格复用原运行已持久化的版本、窗口模式、窗口边界、原输入/快照哈希与评估/观察时点。"""

        prev = self.get_run(run_id)
        if prev["access_mode"] in FILE_ACCESS_MODES:
            retry_input = prev["input_ref"]
            retry_sha = prev["input_sha256"]
        elif prev["connector"] == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
            prev_ref = str(prev.get("input_ref") or "").strip()
            prev_summary = prev.get("summary") if isinstance(prev.get("summary"), dict) else {}
            snap_id = (
                prev_ref[len("yt-snap:"):].strip()
                if prev_ref.startswith("yt-snap:")
                else str(prev_summary.get("snapshot_id") or "").strip()
            )
            if snap_id:
                snap_row = self.get_youtube_snapshot(snap_id)
                incomplete = bool(snap_row) and (snap_row.get("payload") or {}).get("complete") is False
                retry_input = f"yt-retry:{snap_id}" if incomplete else f"yt-snap:{snap_id}"
                retry_sha = prev.get("input_sha256") or prev_summary.get("snapshot_sha256") or (
                    snap_row["payload_sha256"] if snap_row else None
                )
            elif prev_ref == "yt-requery":
                retry_input = "yt-requery"
                retry_sha = None
            else:
                retry_input = None
                retry_sha = None
        else:
            retry_input = None
            retry_sha = prev["input_sha256"]
        return self.start_run(
            prev["scout_id"],
            version_id=prev["version_id"],
            # 重试仍记为 "retry"（各模块据此识别重试），并把原运行的触发类型带到 origin_trigger：
            # 定时运行的重试受「Scout 须启用」门禁；人工试跑的重试按页面设计允许。
            trigger_kind="retry",
            origin_trigger=prev.get("origin_trigger") or (prev["trigger_kind"] if prev["trigger_kind"] in ("manual", "scheduled") else "manual"),
            retry_of_run_id=run_id,
            window_mode_override=prev["window_mode"],
            window_from=prev["window_from"],
            window_to=prev["window_to"],
            input_override=retry_input,
            expected_input_sha256=retry_sha,
            evaluated_at=prev["evaluated_at"],
            evaluated_at_mode=prev["evaluated_at_mode"],
            observed_at=prev["observed_at"],
            sync=sync,
            fetch_fn=fetch_fn,
        )

    def wait_for_run(self, run_id: str, timeout: float = 30.0) -> dict:
        with self._threads_lock:
            thread = self._active_threads.get(run_id)
        if thread is not None:
            thread.join(timeout=timeout)
        return self.get_run(run_id)

    def _execute_run(
        self,
        run_id: str,
        *,
        delay_seconds: float = 0.0,
        fetch_fn=None,
        after_pool_commit_hook=None,
    ) -> None:
        try:
            run_row = self.get_run(run_id)
            ver = self.get_version(run_row["version_id"])
            source = self.get_source(run_row["source_id"])
            spec = get_connector(source["connector"])

            started_at = utc_now()
            with self._conn(write=True) as conn:
                conn.execute(
                    "UPDATE runs SET status = 'running', started_at = ? WHERE run_id = ?",
                    (started_at, run_id),
                )

            if delay_seconds > 0:
                time.sleep(delay_seconds)

            # 执行前重读最新数据源，再确认授权（防止排队期间策略、用途范围或字段授权被改动）
            source = self.get_source(run_row["source_id"])
            spec = get_connector(source["connector"])
            purpose = ver["config"]["source"].get("purpose") or spec["default_purpose"]
            auth = check_source_authorization(source, purpose)
            if auth["allowed"] and source["connector"] == cfg_mod.CREATOR_DISCOVERY_CONNECTOR:
                field_block = _discovery_permission(source, ver["config"])
                if field_block is not None:
                    raise _AuthRevoked(field_block)  # 排队期间字段权限被撤回：留下阻断记录
            if auth["allowed"]:
                auth = self.replay_block(source) or auth
            if not auth["allowed"]:
                finished_at = utc_now()
                with self._conn(write=True) as conn:
                    conn.execute(
                        """
                        UPDATE runs
                        SET status = 'blocked', ingest_channel = 'blocked_before_fetch',
                            auth_check_json = ?, error_message = ?, finished_at = ?
                        WHERE run_id = ?
                        """,
                        (json.dumps(auth, ensure_ascii=False), auth["reason"], finished_at, run_id),
                    )
                    conn.execute(
                        "UPDATE sources SET last_run_at = ?, last_result_summary = ? WHERE source_id = ?",
                        (finished_at, f"授权阻断：{auth['status']}", source["source_id"]),
                    )
                return

            # 外部扩展连接器若未自行按请求扣减限频，由引擎统一原子占位一次
            if not (spec.get("rate_limit_per_request", False) or spec.get("manages_own_rate_limit", False)):
                rate = self.acquire_rate_limit(
                    source["source_id"], source["rate_limit_per_hour"], run_row["trigger_kind"]
                )
                if not rate["allowed"]:
                    raise _RateLimitBlocked(rate)

            pool_db = Path(run_row["pool_db_path"])
            pool_db.parent.mkdir(parents=True, exist_ok=True)
            result_tuple = spec["run"](
                self,
                run_row=run_row,
                source=source,
                version=ver,
                pool_db=pool_db,
                fetch_fn=fetch_fn,
                after_pool_commit_hook=after_pool_commit_hook,
            )
            if len(result_tuple) == 3:
                summary, items, evidence_keys = result_tuple
            else:
                summary, items = result_tuple
                evidence_keys = []

            final_data_class = summary.get("data_class") or run_row["data_class"]
            finished_at = utc_now()
            result_line = (
                f"成功 · 解析 {summary.get('parsed', 0)} 条，新增 {summary.get('inserted', 0)} / 已存在 {summary.get('existing', 0)}，"
                f"当批成员 {summary.get('evaluated_items', 0)}（通过 {summary.get('passed', 0)} / 淘汰 {summary.get('rejected', 0)} / 待核实 {summary.get('verify', 0)}）"
            )
            with self._conn(write=True) as conn:
                conn.execute(
                    """
                    UPDATE runs
                    SET status = 'succeeded',
                        data_class = ?,
                        auth_check_json = ?,
                        evidence_keys_json = ?,
                        summary_json = ?,
                        items_json = ?,
                        finished_at = ?
                    WHERE run_id = ?
                    """,
                    (
                        final_data_class,
                        json.dumps(auth, ensure_ascii=False),
                        json.dumps(evidence_keys, ensure_ascii=False),
                        json.dumps(summary, ensure_ascii=False),
                        json.dumps(items, ensure_ascii=False),
                        finished_at,
                        run_id,
                    ),
                )
                conn.execute(
                    "UPDATE sources SET last_run_at = ?, last_result_summary = ? WHERE source_id = ?",
                    (finished_at, result_line, source["source_id"]),
                )
        except _AuthRevoked as exc:
            finished_at = utc_now()
            partial = exc.auth.get("partial_stop") if isinstance(exc.auth, dict) else None
            channel = "blocked_mid_fetch" if partial else "blocked_before_fetch"
            partial_summary = (
                json.dumps(
                    {
                        "path_type": "youtube_discovery",
                        "profile_only": True,
                        "partial_stop": True,
                        "api_calls": partial,
                        "requests_sent": sum(int(v) for v in partial.values()),
                        "note": exc.auth["reason"],
                    },
                    ensure_ascii=False,
                )
                if partial
                else "{}"
            )
            with self._conn(write=True) as conn:
                conn.execute(
                    """
                    UPDATE runs
                    SET status = 'blocked', ingest_channel = ?,
                        auth_check_json = ?, summary_json = ?, error_message = ?, finished_at = ?
                    WHERE run_id = ?
                    """,
                    (channel, json.dumps(exc.auth, ensure_ascii=False), partial_summary, exc.auth["reason"], finished_at, run_id),
                )
        except _RateLimitBlocked as exc:
            finished_at = utc_now()
            run_row = self.get_run(run_id)
            auth_with_rate = dict(run_row["auth_check"])
            auth_with_rate["rate_limit"] = exc.rate
            partial = exc.rate.get("partial_stop") if isinstance(exc.rate, dict) else None
            channel = "blocked_mid_fetch" if partial else "blocked_before_fetch"
            partial_summary = (
                json.dumps(
                    {
                        "path_type": "youtube_discovery",
                        "profile_only": True,
                        "partial_stop": True,
                        "api_calls": partial,
                        "requests_sent": sum(int(v) for v in partial.values()),
                        "note": exc.rate["reason"],
                    },
                    ensure_ascii=False,
                )
                if partial
                else "{}"
            )
            with self._conn(write=True) as conn:
                conn.execute(
                    """
                    UPDATE runs
                    SET status = 'blocked', ingest_channel = ?,
                        auth_check_json = ?, summary_json = ?, error_message = ?, finished_at = ?
                    WHERE run_id = ?
                    """,
                    (channel, json.dumps(auth_with_rate, ensure_ascii=False), partial_summary, exc.rate["reason"], finished_at, run_id),
                )
        except Exception as exc:
            finished_at = utc_now()
            with self._conn(write=True) as conn:
                conn.execute(
                    """
                    UPDATE runs
                    SET status = 'failed', error_message = ?, finished_at = ?
                    WHERE run_id = ?
                    """,
                    (str(exc), finished_at, run_id),
                )
        finally:
            with self._threads_lock:
                self._active_threads.pop(run_id, None)
