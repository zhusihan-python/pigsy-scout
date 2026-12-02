"""W2.3 论坛试点接入工作台：把 forum.StackExchange 注册成工作台连接器，并提供服务层。

不改 workbench.py / web.py / cli.py / config.py。主文件只需两行：

    from . import forum_workbench
    forum_workbench.register()          # 注册连接器（幂等）
    forum_workbench.ensure_sources(wb)  # 首次启动时补两条论坛数据源（幂等）

分工：授权检查与每小时限流占位由工作台框架完成（preview_source / _execute_run），
分钟级缓存、在途合用、backoff、额度和原帖身份由 forum 的共享库完成，当批成员冻结在
工作台分配的 pool_db 里。回放数据源只读 fixtures/forum-synthetic，不访问外网。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import threading

from . import forum
from . import workbench

CONNECTOR = "stackexchange-forum"
ACCESS_MODE = "api"
FORUM_PURPOSE = "forum_scouting"
SITE_PARAMETER = "site"
MIN_SCHEDULE_MINUTES = 15
ATTRIBUTION = "来源：Stack Exchange；帖子内容按 CC BY-SA 许可使用，署名见作者名与原帖链接"
FORUM_KEYS = (
    "forum_keywords", "forum_window_days", "forum_min_interval_seconds",
    "forum_max_pages", "forum_pagesize", "forum_schedule_minutes",
)
SCHEDULE_KEY = "forum_schedule_minutes"


def _fail(exc: Exception) -> None:
    raise workbench.WorkbenchError(str(exc)) from None


def _text_list(value) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.replace("，", ",").split(",") if part.strip()]
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    _fail(forum.ForumError("关键词须是逗号分隔的文字或数组"))


def _int_or(value, default, low, high, label):
    if value in ("", None):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        _fail(forum.ForumError(f"{label} 必须是整数"))
    if not low <= number <= high:
        _fail(forum.ForumError(f"{label} 必须在 {low}–{high} 之间"))
    return number


def forum_settings(source: dict, src_cfg: dict | None = None) -> dict:
    """把数据源配置与 Scout 规则合成 forum.load_source 能校验的字典。关键词以 Scout 为准。"""

    cfg = source.get("config") or {}
    src_cfg = src_cfg or {}
    purpose = (src_cfg.get("purpose") or FORUM_PURPOSE).strip()
    return {
        "name": source["name"],
        "mode": cfg.get("mode", forum.SUPPORTED_MODE),
        "site": cfg.get(SITE_PARAMETER, ""),
        "url": cfg.get("url", source["endpoint_or_path"]),
        "purpose": "allowed" if source.get("usage_policy") == "allowed" else (
            "forbidden" if source.get("usage_policy") == "forbidden" else "unknown"
        ),
        "purpose_note": (source.get("auth_note") or "").strip() or "未说明",
        "keywords": _text_list(src_cfg.get("forum_keywords")) or _text_list(cfg.get("keywords")),
        "window_days": _int_or(src_cfg.get("forum_window_days"), cfg.get("window_days", 30), 1, 90, "观察窗口天数"),
        "min_interval_seconds": _int_or(
            src_cfg.get("forum_min_interval_seconds"), cfg.get("min_interval_seconds", 2), 1, 3600, "最小请求间隔秒数"),
        "max_pages": _int_or(src_cfg.get("forum_max_pages"), cfg.get("max_pages", 2), 1, 10, "每次最多页数"),
        "pagesize": _int_or(src_cfg.get("forum_pagesize"), cfg.get("pagesize", 100), 1, 100, "每页条数"),
        "cache_seconds": _int_or(cfg.get("cache_seconds"), forum.MIN_CACHE_SECONDS, forum.MIN_CACHE_SECONDS, 86400, "缓存秒数"),
        "quota_retry_seconds": _int_or(cfg.get("quota_retry_seconds"), forum.DEFAULT_QUOTA_RETRY_SECONDS, 60, 86400, "额度恢复等待秒数"),
    }


def _replay_dir(wb, source: dict):
    cfg = source.get("config") or {}
    if not cfg.get("replay_dir"):
        return None
    resolved = workbench.resolve_project_file(wb.project_dir, cfg["replay_dir"], wb.extra_roots)
    manifest = resolved / "manifest.json"
    if not manifest.is_file() or json.loads(manifest.read_text(encoding="utf-8")).get("kind") != "synthetic":
        _fail(forum.ForumError(f"回放目录缺少合成样本清单：{cfg['replay_dir']}"))
    return resolved


def replay_fingerprint(directory: Path) -> str:
    """录制输入的指纹：对目录内全部文件的名字和内容取哈希。不同录制各不相同的指纹。"""

    digest = hashlib.sha256()
    for path in sorted(directory.iterdir()):
        if path.is_file():
            digest.update(path.name.encode("utf-8"))
            digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def replay_fetch(directory: Path):
    """按 URL 的 page 参数读合成样本；超出样本页数返回空页。缺首页当作请求失败。"""

    def fetch(url: str) -> bytes:
        match = re.search(r"[?&]page=(\d+)", url)
        page = int(match.group(1)) if match else 1
        path = directory / f"page-{page}.json"
        if not path.is_file():
            if page == 1:
                raise forum.ForumError(f"回放样本缺失：{path.name}")
            return json.dumps({"items": [], "has_more": False, "quota_remaining": 0,
                               "quota_max": 0}).encode()
        return path.read_bytes()

    return fetch


def demo_observed_at(wb, source: dict, fetch_fn=None):
    """录制自带的演示观察时刻（epoch）。回放目录读 manifest 的 demo_observed_at；
    注入的 fetch 取其同名属性；真实输入没有，返回 None。"""

    directory = _replay_dir(wb, source)
    if directory is not None:
        text = json.loads((directory / "manifest.json").read_text(encoding="utf-8")).get("demo_observed_at")
        return _epoch(text) if text else None
    value = getattr(fetch_fn, "demo_observed_at", None) if fetch_fn is not None else None
    return _epoch(value) if isinstance(value, str) else value


def input_key(wb, source: dict, fetch_fn=None) -> tuple[str, bool]:
    """返回 (输入标识, 是否回放)。真实输入固定为 live；每个录制输入按指纹区分。

    指纹来源：回放目录按内容取哈希；对真实来源注入的 fetch 替身取 `fetch_fn.replay_fingerprint`
    （调用方可设），没设则用其模块与限定名。任何注入的输入都不会与真实请求共用缓存或额度。
    """

    directory = _replay_dir(wb, source)
    if directory is not None:
        return f"replay-{replay_fingerprint(directory)}", True
    if fetch_fn is None:
        return "live", False
    tag = getattr(fetch_fn, "replay_fingerprint", None) or hashlib.sha256(
        f"{getattr(fetch_fn, '__module__', '')}.{getattr(fetch_fn, '__qualname__', repr(fetch_fn))}".encode("utf-8")
    ).hexdigest()[:16]
    return f"replay-{tag}", True


def _access(wb, source: dict, fetch_fn):
    """返回 (fetch, 是否回放)。回放数据源永远不触网。"""

    directory = _replay_dir(wb, source)
    if directory is not None:
        return replay_fetch(directory), True
    return fetch_fn, fetch_fn is not None


def shared_state_path(wb, site: str, key: str = "live") -> Path:
    """缓存与原帖身份的库：按站点与输入各一份，同名的真实与录制、不同录制互不共用。"""

    return Path(wb.db_path).parent / "forum-shared" / f"{site}-{key}.sqlite"


def api_state_path(wb, key: str) -> Path:
    """backoff 与额度的库：官方按来源 IP 共享，所以所有真实站点与输入共用一份；录制各用各的。"""

    if key.startswith("replay-"):
        return None  # 录制输入的额度与 backoff 只影响它自己
    return Path(wb.db_path).parent / "forum-shared" / f"api-{key}.sqlite"


def charger(wb, source: dict, trigger: str):
    """每次真正发往上游之前向工作台占一次频率。缓存命中、限流、额度耗尽都不会走到这里。
    连接器以 rate_limit_per_request=True 注册，引擎不再在运行或预览前预扣。"""

    def charge():
        rate = wb.acquire_rate_limit(source["source_id"], source["rate_limit_per_hour"], trigger)
        if not rate["allowed"]:
            raise forum.RateLimited(f"来源频率上限：{rate['reason']}", rate)

    return charge


def open_connector(wb, source: dict, *, src_cfg=None, fetch_fn=None, clock=None, sleep=None,
                   charge_trigger=None):
    settings = forum_settings(source, src_cfg)
    try:
        forum.load_source(settings)
    except forum.ForumError as exc:
        _fail(exc)
    fetch, _ = _access(wb, source, fetch_fn)
    key, _ = input_key(wb, source, fetch_fn)
    state = forum.ForumState(shared_state_path(wb, settings["site"], key))
    api_path = api_state_path(wb, key)
    api_state = forum.ForumState(api_path) if api_path else None
    connector = forum.StackExchange(
        settings, state, fetch=fetch, clock=clock, sleep=sleep, api_state=api_state,
        before_request=charger(wb, source, charge_trigger) if charge_trigger else None,
    )
    connector.input_key = key
    connector.demo_observed_at = demo_observed_at(wb, source, fetch_fn)
    return connector


def close_connector(connector) -> None:
    connector.state.close()
    if connector.api is not connector.state:
        connector.api.close()


# ---------------------------------------------------------------- 连接器回调


def validate_scout(source: dict, merged: dict, project_dir: Path) -> None:
    """工作台在保存 Scout 版本时调用：规范化论坛规则字段并写回 merged['source']。"""

    src_cfg = merged["source"]
    src_cfg["purpose"] = FORUM_PURPOSE  # 框架先填了采购默认用途，论坛 Scout 一律改为论坛用途
    schedule = _int_or(src_cfg.get(SCHEDULE_KEY), 0, 0, 24 * 60, "定时间隔分钟数")
    if 0 < schedule < MIN_SCHEDULE_MINUTES:
        _fail(forum.ForumError(f"定时间隔至少 {MIN_SCHEDULE_MINUTES} 分钟（0 为不定时）"))
    if source.get("usage_policy") != "allowed":
        return  # 用途未获允许的来源仍可保存 Scout；采集前由框架阻断
    if not _text_list(src_cfg.get("forum_keywords")):
        _fail(forum.ForumError("请为 Scout 填写论坛关键词"))
    settings = forum_settings(source, src_cfg)
    try:
        normalized = forum.load_source(settings)
    except forum.ForumError as exc:
        _fail(exc)
    _replay_dir_wb(source, project_dir)
    src_cfg["forum_keywords"] = normalized["keywords"]
    src_cfg["forum_window_days"] = normalized["window_days"]
    src_cfg["forum_min_interval_seconds"] = normalized["min_interval_seconds"]
    src_cfg["forum_max_pages"] = normalized["max_pages"]
    src_cfg["forum_pagesize"] = normalized["pagesize"]
    src_cfg[SCHEDULE_KEY] = schedule
    src_cfg["forum_site"] = normalized["site"]
    merged["pooling"]["dedup_key"] = f"({normalized['site']}, post_id) 原帖身份共享去重；命中与正文版本按运行冻结"
    merged["pooling"]["merge_rule"] = "预览、手动、定时共用缓存与频率上限；再次看到的帖子不新增身份，当批成员只含本次实际看到的帖子"


def _replay_dir_wb(source: dict, project_dir: Path) -> None:
    cfg = source.get("config") or {}
    if not cfg.get("replay_dir"):
        return
    resolved = Path(project_dir) / cfg["replay_dir"]
    manifest = resolved / "manifest.json"
    if not manifest.is_file() or json.loads(manifest.read_text(encoding="utf-8")).get("kind") != "synthetic":
        _fail(forum.ForumError(f"回放目录缺少合成样本清单：{cfg['replay_dir']}"))


def _trigger(run_row: dict) -> str:
    kind = run_row.get("trigger_kind")
    return kind if kind in forum.TRIGGERS else "manual"


def _epoch(text: str) -> float:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def preview(wb, source: dict, *, stages=None, window_from=None, window_to=None,
            file_override=None, fetch_fn=None, keywords=None, limit=10,
            rate_policy: str = "error") -> dict:
    """来源预览：最近一窗的公开问题。共享库只记身份，不写当批。每个真实上游请求占一次频率。
    上限已满时：rate_policy="error"（框架的 wb.preview_source）转成 WorkbenchError；
    "raise"（preview_scout）原样抛出，由调用方转成「被限流」。"""

    connector = open_connector(wb, source, src_cfg={"forum_keywords": keywords} if keywords else None,
                               fetch_fn=fetch_fn, charge_trigger="preview")
    try:
        # 录制输入按自带的演示观察时刻取窗；真实输入用当前时刻
        moment = connector.demo_observed_at
        posts, stats = connector.fetch_window("preview", now=moment)
        unique: dict[tuple, dict] = {}
        for post in posts:
            unique.setdefault((post["site"], post["post_id"]), post)
        seen = list(unique.values())
        shown = sorted(seen, key=lambda p: (-p["created_at"], p["post_id"]))[:limit]
        items = [_preview_item(post) for post in shown]
        throttle = connector.api.throttle()
        input_key_seen = connector.input_key
        replay = _access(wb, source, fetch_fn)[1]
        return {
            "data_class": "replay" if replay else "real",
            "data_class_label": workbench.DATA_CLASS_LABELS["replay" if replay else "real"],
            "channel": f"Stack Exchange 公开 API（{connector.source['site']}）· 回放样本" if replay
            else "Stack Exchange 公开 API（实时）",
            "source_ref": f"site={connector.source['site']}, window={stats['window_from']}..{stats['window_to']}, input={input_key_seen}",
            "total": len(seen),
            "fetched": stats["fetched"],
            "shown": len(items),
            "matched": sum(p["matched"] for p in seen),
            "requests": stats["requests"],
            "cache_hits": stats["cache_hits"],
            "upstream_requests": stats["requests"] - stats["cache_hits"],
            "window_from": stats["window_from"],
            "window_to": stats["window_to"],
            "window_basis": "recording_demo_observed_at" if moment else "now",
            "excluded_before_window": stats["excluded_before_window"],
            "excluded_after_window": stats["excluded_after_window"],
            "throttle": throttle,
            "keywords": connector.source["keywords"],
            "attribution": ATTRIBUTION,
            "items": items,
            "note": "预览共用定时与手动的请求缓存和频率上限；只记原帖身份，不入当批。",
        }
    except forum.RateLimited as exc:
        if rate_policy == "raise":
            raise
        _fail(exc)
    except forum.ForumError as exc:
        _fail(exc)
    finally:
        close_connector(connector)


def _preview_item(post: dict) -> dict:
    # 作者不等于买家、许可不是截止日：署名与许可各自独立字段，buyer / deadline 留空
    return {
        "id": f"{post['site']}:{post['post_id']}",
        "ocid": f"{post['site']}:{post['post_id']}",
        "title": post["title"],
        "buyer": None,
        "deadline": None,
        "published_at": datetime.fromtimestamp(post["created_at"], timezone.utc).isoformat(timespec="seconds"),
        "matched_keywords": [h["keyword"] for h in post["hits"]],
        "evidence_count": 1,
        "url": post["link"],
        "status": "命中" if post["matched"] else "未命中",
        "author_name": post["author_name"],
        "author_link": post["author_link"],
        "content_license": post["content_license"],
        "hits": post["hits"],
    }


def run(wb, *, run_row: dict, source: dict, version: dict, pool_db: Path, fetch_fn=None,
        after_pool_commit_hook=None):
    """工作台运行回调：取一窗，按本 Scout 关键词冻结当批成员与命中依据，只有命中的进入条目。"""

    src_cfg = version["config"]["source"]
    connector = open_connector(wb, source, src_cfg=src_cfg, fetch_fn=fetch_fn,
                               charge_trigger=run_row["trigger_kind"])
    batch = forum.ForumState(pool_db)
    try:
        observed_at = run_row["observed_at"]
        # 冻结的上下界：运行记录里持久化了就用它；没有时，录制输入用录制自带的演示观察时刻
        # 取窗（否则旧样本会因早于下界被整批拦下），真实输入用本次观察时刻。重试沿用原观察时刻。
        lower = run_row.get("window_from") and int(_epoch(run_row["window_from"]))
        upper = run_row.get("window_to") and int(_epoch(run_row["window_to"]))
        if lower and upper:
            moment, basis = upper, "run_row"
        elif connector.demo_observed_at:
            moment, basis = connector.demo_observed_at, "recording_demo_observed_at"
        else:
            moment, basis = _epoch(observed_at), "observed_at"
        posts, stats = connector.fetch_window(_trigger(run_row), now=moment, fromdate=lower, todate=upper)
        frozen = forum.freeze_batch(
            batch, run_row["run_id"], posts, scout_id=run_row["scout_id"],
            version_id=run_row["version_id"], trigger=run_row["trigger_kind"], observed_at=observed_at,
        )
        if after_pool_commit_hook is not None:
            after_pool_commit_hook(run_row["run_id"])
        throttle = connector.api.throttle()
        keywords = connector.source["keywords"]
        site = connector.source["site"]
        upstream = stats["requests"] - stats["cache_hits"]
        # 条目只来自冻结后的当批成员：同一帖子跨页重复出现时只算一条
        matched_members = forum.batch_members(batch, run_row["run_id"], matched_only=True)
        frozen_stats = dict(stats)
    except forum.RateLimited as exc:
        raise workbench._RateLimitBlocked(exc.rate) from None  # 运行记为 blocked，该请求未发出
    except forum.ForumError as exc:
        _fail(exc)
    finally:
        close_connector(connector)
        batch.close()
    items, evidence_keys = [], []
    for post in matched_members:
        key = f"{post['site']}:{post['post_id']}"
        items.append({
            "item_key": key,
            "ocid": key,
            "round_id": post["site"],
            "lot_id": "forum_post",
            "title": post["title"],
            "buyer": None,  # 作者不是买家，付款方待人工核实
            "notice_url": post["link"],
            "deadline_raw": "",
            "rule_outcome": "verify",
            "extra_outcome": "pass",
            "final_outcome": "verify",
            "reason_code": "forum_keyword_hit",
            "reason": "；".join(
                f"[关键词 {h['keyword']}] 标题 {h['in_title']} 次、正文 {h['in_body']} 次：{h['excerpt']}"
                for h in post["hits"]
            ) + f"；[下一步] 人工打开原帖核实是否为真实需求（{ATTRIBUTION}）",
            "coarse_score": None,
            "model_mid_net": None,
            "currency": None,
            "evidence_count": 1,  # 一个帖子一条独立证据；关键词次数只是命中依据
            "release_ids": [post["version_sha256"]],
            "body_sha256": post["body_sha256"],
            "matched_keywords": [h["keyword"] for h in post["hits"]],
            "author_name": post["author_name"],
            "author_link": post["author_link"],
            "content_license": post["content_license"],
            "version_sha256": post["version_sha256"],
        })
        evidence_keys.append({
            "source": f"stackexchange:{post['site']}",
            "ocid": key,
            "release_id": post["version_sha256"],  # 完整版本：标题或正文任一变化就是另一条证据
            "body_sha256": post["body_sha256"],
            "raw_sha256": hashlib.sha256(post["body"].encode("utf-8")).hexdigest(),
            "item_key": key,
            "hits": post["hits"],
            "keywords": post["keywords"],
        })
    replay = _access(wb, source, fetch_fn)[1]
    summary = {
        "path_type": "forum",
        "connector": CONNECTOR,
        "data_class": "replay" if replay else "real",
        "data_class_label": workbench.DATA_CLASS_LABELS["replay" if replay else "real"],
        "ingest_channel": "forum_replay" if replay else "forum_api",
        "site": site,
        "attribution": ATTRIBUTION,
        "keywords": keywords,
        "parsed": frozen["members"],
        "fetched": stats["fetched"],
        "inserted": stats["new_identity"],
        "existing": stats["fetched"] - stats["new_identity"],
        "requests": stats["requests"],
        "cache_hits": stats["cache_hits"],
        "upstream_requests": upstream,
        "rate_used_last_hour": wb.check_rate_limit(source["source_id"], source["rate_limit_per_hour"])["used_last_hour"],
        "window_from": frozen_stats["window_from"],
        "window_to": frozen_stats["window_to"],
        "window_basis": basis,
        "excluded_before_window": frozen_stats["excluded_before_window"],
        "excluded_after_window": frozen_stats["excluded_after_window"],
        "observed_at": frozen_stats["observed_at"],
        "run_observed_at": observed_at,
        "throttle_waited_seconds": stats["throttle_waited_seconds"],
        "throttle": throttle,
        "batch_members": frozen["members"],
        "batch_intact": frozen["intact"],
        "batch_sha256": frozen["batch_sha256"],
        "matched_sha256": frozen["matched_sha256"],
        "evaluated_items": len(items),
        "passed": 0,
        "rejected": 0,
        "verify": len(items),
        "blocked": 0,
        "evaluated_at": run_row["evaluated_at"],
        "evaluated_at_mode": run_row["evaluated_at_mode"],
        "input_ref": f"site={site}, window={stats['window_from']}..{stats['window_to']}, input={connector.input_key}",
        "note": "论坛条目只表示关键词命中，需人工核实；未做粗排与精排。",
    }
    return summary, items, evidence_keys


def register() -> None:
    """向工作台注册论坛连接器。重复调用覆盖同一项，不产生重复注册。"""

    workbench.register_connector(
        CONNECTOR,
        label="Stack Exchange 公开论坛（论坛试点）",
        access_modes=(ACCESS_MODE,),
        preview_fn=preview,
        run_fn=run,
        validate_fn=validate_scout,
        default_purpose=FORUM_PURPOSE,
        rate_limit_per_request=True,  # 每次真实上游请求经 before_request 自行占位；引擎不预扣
    )


# 已适配的公开 Stack Exchange 站点。live 为真实只读接口；replay 为随库交付的纯合成样本，
# 与真实请求不共用缓存、帖子身份或额度（库文件按「站点 + 输入」分开）。关键词是确定性单词匹配。
FORUM_SITES = (
    {
        "site": "boardgames",
        "name": "Board & Card Games Stack Exchange（公开问题）",
        "scope": "桌游社区的公开问题：定制、打样、供应商信号",
        "keywords": ["manufacturer", "custom", "prototype", "supplier", "kickstarter", "factory"],
        "max_pages": 2, "pagesize": 100, "per_hour": 30,
    },
    {
        "site": "electronics",
        "name": "Electrical Engineering Stack Exchange（公开问题）",
        "scope": "电子设计社区的公开问题：停产、替代料、缺货、翻新等零件信号",
        "keywords": ["obsolete", "discontinued", "substitute", "shortage", "counterfeit", "refurbished"],
        "max_pages": 1, "pagesize": 50, "per_hour": 30,
    },
    {
        "site": "engineering",
        "name": "Engineering Stack Exchange（公开问题）",
        "scope": "工程社区的公开问题：供应商、定制件、打样与公差",
        "keywords": ["supplier", "prototype", "custom", "manufacturer", "tolerance", "certified"],
        "max_pages": 1, "pagesize": 50, "per_hour": 30,
    },
)
REPLAY_SAMPLES = {
    "electronics": ("fixtures/forum-synthetic-electronics", 4, 3),
    "engineering": ("fixtures/forum-synthetic-engineering", 3, 2),
}


def _source_id(site: str, kind: str) -> str:
    return f"{site}-stackexchange-api" if kind == "live" else f"{site}-synthetic-replay"


def _live_source(site: str) -> dict:
    spec = next(s for s in FORUM_SITES if s["site"] == site)
    url = f"https://{site}.stackexchange.com"
    now = workbench.utc_now()
    return {
        "source_id": _source_id(site, "live"),
        "name": spec["name"],
        "connector": CONNECTOR,
        "access_mode": ACCESS_MODE,
        "description": spec["scope"] + "，用官方 API 只读取最近的问题",
        "data_scope": "近 N 天的公开问题（标题、正文、署名、许可）",
        "auth_subject": "Stack Exchange 公开 API v2.3（免密钥，按 IP 共享额度）与 API 条款的署名要求",
        "allowed_purposes": [FORUM_PURPOSE],
        "usage_policy": "allowed",
        "auth_note": "只读本机内部使用；展示时标明 Stack Exchange 为来源并保留署名与 CC BY-SA 许可；不发送帖子、不注册账号。",
        "rate_limit_per_hour": spec["per_hour"],
        "endpoint_or_path": url,
        "config": {
            "mode": forum.SUPPORTED_MODE, "site": site, "url": url, "window_days": 30,
            "min_interval_seconds": 2, "max_pages": spec["max_pages"], "pagesize": spec["pagesize"],
            "cache_seconds": forum.MIN_CACHE_SECONDS, "keywords": list(spec["keywords"]),
        },
        "status": "ready",
        "created_at": now,
        "updated_at": now,
    }


def _replay_source(site: str) -> dict:
    directory, total, matched = REPLAY_SAMPLES[site]
    now = workbench.utc_now()
    return {
        "source_id": _source_id(site, "replay"),
        "name": f"{site} 论坛（合成回放样本）",
        "connector": CONNECTOR,
        "access_mode": ACCESS_MODE,
        "description": f"随代码交付的纯合成 /questions 响应（{total} 条虚构帖子，{matched} 条命中），离线可重复验证",
        "data_scope": f"{directory}（与同名真实站点共用站点参数，但缓存、帖子身份、额度各用各的）",
        "auth_subject": "纯合成样本，无真实帖子，无许可约束",
        "allowed_purposes": [FORUM_PURPOSE],
        "usage_policy": "allowed",
        "auth_note": "本地回放不访问外网；结果标为回放，不得与真实试点混同。",
        "rate_limit_per_hour": 120,
        "endpoint_or_path": directory,
        "config": {
            "mode": forum.SUPPORTED_MODE, "site": site, "url": f"https://{site}.stackexchange.com",
            "window_days": 30, "min_interval_seconds": 1, "max_pages": 3,
            "pagesize": 2, "cache_seconds": forum.MIN_CACHE_SECONDS, "replay_dir": directory,
            "keywords": list(next(s for s in FORUM_SITES if s["site"] == site)["keywords"]),
        },
        "status": "ready",
        "created_at": now,
        "updated_at": now,
    }


def forum_sources(project_dir: Path | None = None) -> list[dict]:
    """论坛数据源：桌游保留原有两条；Electronics 与 Engineering 各一条真实来源和一条合成回放。"""

    now = workbench.utc_now()
    live = _live_source("boardgames")  # 站点参数与限额沿用已验收的配置
    replay = {
        "source_id": "forum-synthetic-replay",
        "name": "论坛（合成回放样本）",
        "connector": CONNECTOR,
        "access_mode": ACCESS_MODE,
        "description": "随代码交付的纯合成 /questions 响应，离线可重复验证",
        "data_scope": "fixtures/forum-synthetic（4 条虚构帖子，其中 2 条命中）",
        "auth_subject": "纯合成样本，无真实帖子，无许可约束",
        "allowed_purposes": [FORUM_PURPOSE],
        "usage_policy": "allowed",
        "auth_note": "本地回放不访问外网；结果标为回放，不得与真实试点混同。",
        "rate_limit_per_hour": 120,
        "endpoint_or_path": "fixtures/forum-synthetic",
        "config": {
            "mode": forum.SUPPORTED_MODE, "site": "synthetic", "url": "https://example.invalid",
            "window_days": 30, "min_interval_seconds": 1, "max_pages": 3,
            "pagesize": 2, "cache_seconds": forum.MIN_CACHE_SECONDS, "replay_dir": "fixtures/forum-synthetic",
            "keywords": ["custom", "manufacturer"],
        },
        "status": "ready",
        "created_at": now,
        "updated_at": now,
    }
    return [live, replay, _live_source("electronics"), _replay_source("electronics"),
            _live_source("engineering"), _replay_source("engineering")]


def ensure_sources(wb) -> list[dict]:
    """补齐论坛数据源。已存在的（按 source_id）不改动，返回当前存在的论坛数据源。"""

    existing = {s["source_id"] for s in wb.list_sources()}
    for row in forum_sources():
        if row["source_id"] not in existing:
            wb.create_source(
                name=row["name"], connector=CONNECTOR, access_mode=ACCESS_MODE,
                description=row["description"], data_scope=row["data_scope"],
                auth_subject=row["auth_subject"], allowed_purposes=row["allowed_purposes"],
                usage_policy=row["usage_policy"], auth_note=row["auth_note"],
                rate_limit_per_hour=row["rate_limit_per_hour"],
                endpoint_or_path=row["endpoint_or_path"], config=row["config"],
                source_id=row["source_id"],
            )
    return [s for s in wb.list_sources() if s["connector"] == CONNECTOR]


# ---------------------------------------------------------------- 服务层


def scout_keywords(version: dict) -> list[str]:
    return list(version["config"]["source"].get("forum_keywords") or [])


def preview_scout(wb, scout_id: str, *, version_id: str | None = None, fetch_fn=None,
                  limit: int = 10) -> dict:
    """按 Scout 的关键词预览。走工作台的授权检查与限流占位，再共用论坛缓存。"""

    scout = wb.get_scout(scout_id)
    version = wb.get_version(version_id or scout["active_version_id"] or scout["latest_version_id"])
    source = wb.get_source(version["config"]["source"]["source_id"])
    auth = workbench.check_source_authorization(source, version["config"]["source"].get("purpose") or FORUM_PURPOSE)
    if not auth["allowed"]:
        return {"ok": False, "auth": auth, "rate_limit": None, "preview": None}
    # 不预扣：每个真实上游请求逐次占位（见 charger）；上限已满时以「被限流」返回
    try:
        result = preview(wb, source, fetch_fn=fetch_fn, keywords=scout_keywords(version), limit=limit,
                         rate_policy="raise")
    except forum.RateLimited as exc:
        return {"ok": False, "auth": auth, "rate_limit": exc.rate, "preview": None}
    rate = wb.check_rate_limit(source["source_id"], source["rate_limit_per_hour"])
    return {"ok": True, "auth": auth, "rate_limit": rate, "preview": result, "scout": scout, "version": version}


def _due(wb, scout: dict, now_dt: datetime) -> tuple[bool, str]:
    src_cfg = wb.get_version(scout["active_version_id"] or scout["latest_version_id"])["config"]["source"]
    minutes = _int_or(src_cfg.get(SCHEDULE_KEY), 0, 0, 24 * 60, "定时间隔分钟数")
    if minutes < MIN_SCHEDULE_MINUTES:
        return False, f"未设定时（forum_schedule_minutes={minutes}，至少 {MIN_SCHEDULE_MINUTES}）"
    runs = [r for r in wb.list_runs(scout_id=scout["scout_id"], limit=20)
            if r["status"] in ("succeeded", "failed")]
    if not runs:
        return True, "尚无运行记录"
    last = max(runs, key=lambda r: r["observed_at"])
    elapsed = (now_dt - datetime.fromisoformat(last["observed_at"].replace("Z", "+00:00"))).total_seconds() / 60
    if elapsed < minutes:
        return False, f"距上次运行 {elapsed:.0f} 分钟，未到 {minutes} 分钟"
    return True, f"距上次运行 {elapsed:.0f} 分钟，已到 {minutes} 分钟"


def due_scouts(wb, now_dt: datetime | None = None) -> list[dict]:
    now_dt = now_dt or datetime.now(timezone.utc)
    due = []
    for scout in wb.list_scouts():
        if scout["status"] != "enabled":
            continue
        ok, reason = _due(wb, scout, now_dt)
        if ok:
            due.append({"scout_id": scout["scout_id"], "name": scout["name"], "reason": reason})
    return due


def run_scheduled(wb, scout_id: str, *, sync: bool = False, fetch_fn=None, now_dt=None) -> dict:
    """定时触发：先过 Scout 自己的定时间隔，再走工作台 start_run（授权与限流由它检查）。"""

    scout = wb.get_scout(scout_id)
    if scout["status"] != "enabled":
        return {"started": False, "reason": "Scout 未启用", "scout_id": scout_id}
    ok, reason = _due(wb, scout, now_dt or datetime.now(timezone.utc))
    if not ok:
        return {"started": False, "reason": reason, "scout_id": scout_id}
    run_row = wb.start_run(scout_id, trigger_kind="scheduled", sync=sync, fetch_fn=fetch_fn, now_dt=now_dt)
    return {"started": True, "reason": reason, "scout_id": scout_id, "run": run_row}


def tick(wb, *, fetch_fn=None) -> list[dict]:
    """调度器每轮调用：对所有到期且启用的 Scout 各触发一次定时运行。"""

    return [run_scheduled(wb, d["scout_id"], fetch_fn=fetch_fn) for d in due_scouts(wb)]


def start_scheduler(wb, interval_seconds: float = 60.0):
    """在后台线程里周期调用 tick。返回停止函数；主进程退出时线程随之结束。"""

    stop = threading.Event()

    def loop():
        while not stop.wait(interval_seconds):
            try:
                tick(wb)
            except Exception:
                continue  # 单轮失败不影响下一轮；运行记录里有失败原因

    thread = threading.Thread(target=loop, name="pigsy-forum-scheduler", daemon=True)
    thread.start()
    return stop.set


# ---------------------------------------------------------------- 路由分发（JSON，挂到主路由即可）


def _form_int(form, key, default):
    try:
        return int(form.get(key, default))
    except (TypeError, ValueError):
        _fail(forum.ForumError(f"{key} 必须是整数"))


def handle(wb, method: str, path: str, form: dict | None = None) -> tuple[int, dict]:
    """论坛试点的服务路由。返回 (HTTP 状态码, JSON 对象)。

    GET  /api/forum/sources                      论坛数据源与连接器能力
    POST /api/forum/sources                       新建论坛数据源
    POST /api/forum/scouts/<scout_id>/preview     按 Scout 规则预览
    POST /api/forum/scouts/<scout_id>/run         手动运行
    POST /api/forum/scouts/<scout_id>/schedule    定时触发（受间隔限制）
    GET  /api/forum/schedule                      到期列表
    GET  /api/forum/runs/<run_id>/members         当批成员（含命中依据）
    """

    form = form or {}
    try:
        return _handle(wb, method, path, form)
    except (workbench.WorkbenchError, forum.ForumError) as exc:
        return 400, {"ok": False, "error": str(exc)}


def _handle(wb, method, path, form):
    if method == "GET" and path == "/api/forum/sources":
        return 200, {"ok": True, "connector": CONNECTOR, "sources": ensure_sources(wb),
                     "unsupported_modes": ["rss", "web"], "attribution": ATTRIBUTION}
    if method == "POST" and path == "/api/forum/sources":
        mode = form.get("mode") or forum.SUPPORTED_MODE
        if mode != forum.SUPPORTED_MODE:
            return 400, {"ok": False, "error": f"来源方式「{mode}」尚未适配，目前只支持 {forum.SUPPORTED_MODE}",
                         "unsupported": mode}
        keywords = _text_list(form.get("keywords"))
        source = wb.create_source(
            name=form.get("name", ""), connector=CONNECTOR, access_mode=ACCESS_MODE,
            description=form.get("description", ""), data_scope="公开问题（标题、正文、署名、许可）",
            auth_subject=form.get("auth_subject", ""),
            allowed_purposes=[FORUM_PURPOSE], usage_policy=form.get("usage_policy", "missing_auth"),
            auth_note=form.get("auth_note", ""),
            rate_limit_per_hour=_form_int(form, "rate_limit_per_hour", 30),
            endpoint_or_path=form.get("url", ""),
            config={"mode": mode, "site": form.get("site", ""), "url": form.get("url", ""),
                    "window_days": _form_int(form, "window_days", 30),
                    "min_interval_seconds": _form_int(form, "min_interval_seconds", 2),
                    "max_pages": _form_int(form, "max_pages", 2),
                    "pagesize": _form_int(form, "pagesize", 100),
                    "cache_seconds": forum.MIN_CACHE_SECONDS, "keywords": keywords},
        )
        return 201, {"ok": True, "source": source}
    parts = path.strip("/").split("/")
    if len(parts) >= 5 and parts[:3] == ["api", "forum", "scouts"] and method == "POST":
        scout_id, action = parts[3], parts[4]
        if action == "preview":
            result = preview_scout(wb, scout_id, limit=_form_int(form, "limit", 10))
            return (200 if result["ok"] else 403), result
        if action == "run":
            run_row = wb.start_run(scout_id, sync=form.get("sync") in ("1", "true", "on"))
            return 202, {"ok": True, "run": run_row}
        if action == "schedule":
            result = run_scheduled(wb, scout_id, sync=form.get("sync") in ("1", "true", "on"))
            return (202 if result["started"] else 200), result
    if method == "GET" and path == "/api/forum/schedule":
        return 200, {"ok": True, "due": due_scouts(wb)}
    if method == "GET" and len(parts) == 5 and parts[:3] == ["api", "forum", "runs"] and parts[4] == "members":
        run_row = wb.get_run(parts[3])
        state = forum.ForumState(Path(run_row["pool_db_path"]))
        try:
            members = forum.batch_members(state, run_row["run_id"])
            revisions = forum.revisions(state, run_row["run_id"])
        finally:
            state.close()
        return 200, {"ok": True, "run": run_row, "counts": _counts(members), "members": members,
                     "revisions": revisions, "attribution": ATTRIBUTION}
    return 404, {"ok": False, "error": "没有这个论坛接口"}


def _counts(members):
    matched = [m for m in members if m["matched"]]
    return {"members": len(members), "matched": len(matched),
            "intact": sum(1 for m in members if m["intact"] and m["hits_reproduced"]),
            "batch_sha256": forum.batch_hash(members), "matched_sha256": forum.batch_hash(matched)}
