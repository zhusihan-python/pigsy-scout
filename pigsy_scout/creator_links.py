"""运营输入与 YouTube 单条需求的可复算关联。只投影现行商机，不改批次或任务原键。"""

from collections import defaultdict
import json

from . import config, opportunity_identity, rules, validation, workbench


def _channel(item, frozen):
    """运营线索键里是显示名；另核对本次运行冻结的原始频道 ID，不能用显示名推测。"""
    raw = frozen.get("candidate_raw_json")
    if not isinstance(raw, str) or workbench.text_sha256(raw) != frozen.get("candidate_sha256"):
        return None
    try:
        candidate = json.loads(raw)
    except ValueError:
        return None
    creator = candidate.get("creator") if isinstance(candidate, dict) else None
    if not isinstance(creator, dict):
        return None
    channel = creator.get("creator_id")
    if (not isinstance(channel, str) or not channel or channel != item.get("buyer_id")
            or creator.get("handle") != item.get("buyer")
            or candidate.get("candidate_id") != item.get("item_key")
            or opportunity_identity.platform_identity(str(creator.get("platform"))) != "youtube"):
        return None
    return channel if channel.startswith("youtube:") else "youtube:" + channel


def aliases(conn, data_class, runs, *, as_of=None, pending=None):
    """运营线索键 → 需求键。所有已录入需求（含未转入和归档）都能否决视频的一对一对应。"""
    targets = defaultdict(list)
    pinned = defaultdict(set)
    for d in conn.execute(
        "WITH unique_tasks AS (SELECT task_id FROM pathb_demands WHERE task_id IS NOT NULL "
        "GROUP BY task_id HAVING COUNT(*) = 1) "
        "SELECT d.creator_key, d.video_id, d.demand_id, d.created_at, d.status, d.forwarded_at, t.scope_key "
        "FROM pathb_demands d LEFT JOIN validation_tasks t "
        "ON d.task_id = t.task_id AND d.data_class = t.data_class "
        "AND d.task_id IN (SELECT task_id FROM unique_tasks) WHERE d.data_class = ?",
        (data_class,),
    ):
        if as_of and rules.parse_utc_timestamp(d["created_at"]) > as_of:
            continue
        key = validation.scope_key("creator", "youtube", d["creator_key"], d["demand_id"])
        forwarded = d["status"] == "forwarded" and (
            not as_of or rules.parse_utc_timestamp(d["forwarded_at"]) <= as_of
        )
        targets[d["creator_key"], d["video_id"]].append(key if forwarded or key == pending else None)
        # 转入时已复用运营任务，后来再新增需求：仅该任务的原始范围能证明先前的唯一归属。
        if forwarded and d["scope_key"]:
            original = opportunity_identity.unified_platform_lead_key(d["scope_key"]) or d["scope_key"]
            pinned[original].add(key)
    channels = defaultdict(set)
    for run in runs:
        frozen = {e.get("candidate_id"): e for e in run.get("evidence_keys", ())}
        for item in run["items"]:
            if opportunity_identity.platform_identity(item.get("round_id") or "") != "youtube":
                continue
            video = item["item_key"]
            key = validation.scope_key("creator", "youtube", item["buyer"], video)
            channels[key, video].add(_channel(item, frozen.get(video, {})))

    links = {}
    for (key, video), ids in channels.items():
        if len(ids) != 1 or None in ids:
            continue
        matches = targets.get((next(iter(ids)), video), ())
        if len(matches) > 1:
            matches = pinned[key].intersection(matches)
        if len(matches) == 1:
            match = next(iter(matches))
            if match and key != match:
                links[key] = match
    return links


def task_aliases(conn, data_class, pending):
    """判重先用库内冻结键找冲突，包括已撤权的来源，避免绕过旧任务另建一条。
    命中跨路径的旧任务后仍须核对其原始来源现行授权，未通过时整个操作拒绝。
    """
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"pathb_demands", "runs", "sources"} <= tables:
        return {}
    classes = ("real", "operational") if data_class == "operational" else ("replay", "simulated")

    def runs():
        for row in conn.execute(
            "SELECT items_json, evidence_keys_json FROM runs WHERE connector = ? "
            "AND status = 'succeeded' AND data_class IN (?, ?)", (config.OPERATOR_CONNECTOR, *classes)
        ):
            yield {"items": json.loads(row["items_json"]), "evidence_keys": json.loads(row["evidence_keys_json"])}

    return aliases(conn, data_class, runs(), pending=pending)


def task_source_allowed(conn, origin):
    """核对原任务实际来源，不以同一视频的其他已授权来源替代。"""
    try:
        run_id = json.loads(origin)["run_id"]
        row = conn.execute(
            "SELECT s.*, r.auth_check_json FROM runs r JOIN sources s ON s.source_id = r.source_id "
            "WHERE r.run_id = ? AND r.status = 'succeeded'", (run_id,),
        ).fetchone()
        if row is None:
            return False
        source = dict(row)
        source["allowed_purposes"] = json.loads(source["allowed_purposes"])
        purpose = json.loads(row["auth_check_json"])["purpose"]
        return bool(purpose and workbench.check_source_authorization(source, purpose)["allowed"])
    except (KeyError, TypeError, ValueError):
        return False
