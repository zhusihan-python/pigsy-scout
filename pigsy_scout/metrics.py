"""M3.2 核心指标复算（V1-ACCEPTANCE.md“两个核心指标”与 A6）。

两段式：collect 从库里取出截止前可见的原始记录（入池证据、验证任务、事件、运营输入候选）打成清单；
evaluate 只凭清单与批次参数算指标。冻结的快照保存清单，之后晚补数据、改输入文件或改配置都能原样复算。

计数单位是去重后的“一个潜在买家的一项需求”（下称线索）：
- A（公告来源）：线索来自入池证据。同一 OCID 跨来源自动归并；不同来源用不同键指向同一需求时，用 --merge
  的显式映射归并。候选给出标段：候选的 lot_id 与证据原文 tender.lots[].id 对得上、且 round_id 与该证据的
  tender.id（采购/轮次号）一致，才算一条标段线索，首次入池取该标段最早出现的证据；对不上（或为 *）的候选
  并入该需求的整包线索 (键, *)，不凭空增加分母。旧快照的证据行没有标段列（修订前按 tender.id 认标段），
  原样按旧口径复算，保证已冻结的快照结果不变。
- B（运营输入文件）：线索是文件里的候选，键与 M3.1 范围键相同；文件没有入库时刻，入池时点由 --pooled-at 指定。

批次 = 首次入池时间落在 [pooled_from, pooled_to] 的线索 + 来源/配置版本筛选 + 数据性质 + 观察期 + 报告截止；
批次标识是这些参数的指纹。截止同时看业务发生时刻（事件 at / 公告 release_date）与系统可见时刻
（事件 recorded_at / 证据 observed_at），任一晚于截止的记录不进入清单。

结果标签不另造：确认 = M3.1 的 buyer_confirmation；有效报价 = M3.1 的 quote_gaps 无缺口；推进 = M3.1 的
advance 且引用同一报价。已联系 = 买家/采购负责人角色的事件，或运营发出的、带 recipient（须是该候选的
付款方/博主，M3.1 记录时核对）的 reply——即确实发给买家但未回信；买家侧的普通 reply 须带 organization 且是
该任务付款方；其余 reply、开任务、供应商报价都不算。截止之后才打开的验证任务不属于本批。
指标一：观察期已满的线索里，观察期内（含入池前的原始 RFQ）取得确认的。
指标二：与观察期无关。一项需求只有一个总报价期限 = 首次可见的合格确认 + 批次冻结的小时数；重复确认或
新任务不能推迟分母、不能重启期限。每条任务各自成链（本任务的确认→报价→推进），不借用别的任务；另一任务
的完整合格链只要落在原期限内同样算成功。同一需求只计一次。
入池证据没有数据性质列：simulated 批次把截止前可见的证据整批当作模拟材料；operational 批次必须提供
--evidence-list（数据性质 + 逐条来源/键/公告 ID/原文 sha256），逐条与库核对后才进入清单。
"""

from datetime import timedelta
import hashlib
import json
import os
import sqlite3
import tempfile

from . import creator, ocds, ranking, rules, validation

SNAPSHOT_FORMAT = "pigsy-scout-metrics-snapshot/1"
OBSERVATION_HOURS_RANGE = (1, 24 * 365)

BUCKETS = ("success", "late_advance", "only_quote", "no_quote")
CHAIN_RANK = {"no_quote": 0, "only_quote": 1, "late_advance": 2, "success": 3}
NO_QUOTE_REASONS = {"none": "无报价", "invalid": "报价均无效或不足", "late": "有效报价均晚于时限"}


class MetricsError(Exception):
    """指标复算的参数或输入不合规；CLI 归入退出码 2。"""


def _parse(text: str):
    return rules.parse_utc_timestamp(text)


def fingerprint(parts) -> str:
    return hashlib.sha256(
        json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _rate(numerator: int, denominator: int):
    return round(numerator / denominator, 6) if denominator else None


def _rate_block(numerator: int, denominator: int) -> dict:
    return {"numerator": numerator, "denominator": denominator, "rate": _rate(numerator, denominator)}


def _file_sha256(path: str) -> str:
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


# ---------------------------------------------------------------- collect


def _load_inputs(inputs_path, is_creator: bool, data_class: str, config_path: str):
    """读取运营输入文件并核对数据性质；B 必须有输入文件（线索全部来自它）。"""

    if inputs_path is None:
        if is_creator:
            raise MetricsError(f"{config_path} 是 operator_file 配置：指标复算需要运营输入文件（--inputs）")
        return None
    inputs = (creator if is_creator else ranking).load_inputs(inputs_path)
    if inputs["data_class"] != data_class:
        raise MetricsError(
            f"输入文件 {inputs_path} 的 data_class={inputs['data_class']} 与批次的 {data_class} 不一致："
            "模拟与运营数据不得混算"
        )
    return inputs


def load_merge(path) -> list:
    """--merge：[["来源:键", "来源:键", ...], ...]，每组是不同来源键指向的同一买家需求。"""

    if path is None:
        return []
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError) as exc:
        raise MetricsError(f"读不了 --merge 文件 {path}：{exc}") from None
    if not isinstance(raw, list) or not raw:
        raise MetricsError(f"{path} 应为非空数组")
    groups, seen = [], set()
    for index, group in enumerate(raw, start=1):
        if not isinstance(group, list) or len(group) < 2 or not all(isinstance(k, str) and ":" in k for k in group):
            raise MetricsError(f"{path}[{index}] 应为至少两个 \"来源:键\" 字符串")
        for key in group:
            if key in seen:
                raise MetricsError(f"{path}：键 {key} 出现在多个组里")
            seen.add(key)
        groups.append(group)
    return groups


def load_evidence_list(path) -> dict:
    """--evidence-list：操作人提供的证据白名单 {data_class, evidence: [{source, ocid, release_id, raw_sha256}]}。
    逐条与库里的公告原文核对，是运营批次把入池证据归为 operational 的唯一依据。"""

    if path is None:
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError) as exc:
        raise MetricsError(f"读不了 --evidence-list 文件 {path}：{exc}") from None
    if not isinstance(raw, dict) or set(raw) != {"data_class", "evidence"} \
            or raw["data_class"] not in ranking.DATA_CLASSES or not isinstance(raw["evidence"], list):
        raise MetricsError(f"{path} 应为 {{data_class, evidence: [...]}}，data_class 为 simulated / operational")
    items, seen = [], set()
    for index, item in enumerate(raw["evidence"], start=1):
        keys = ("source", "ocid", "release_id", "raw_sha256")
        if not isinstance(item, dict) or set(item) != set(keys) \
                or not all(isinstance(item[k], str) and item[k] for k in keys):
            raise MetricsError(f"{path}.evidence[{index}] 应恰好包含 {', '.join(keys)} 四个非空字符串")
        identity = (item["source"], item["ocid"], item["release_id"])
        if identity in seen:
            raise MetricsError(f"{path}：证据 {identity} 重复列出")
        seen.add(identity)
        items.append([*identity, item["raw_sha256"]])
    return {"data_class": raw["data_class"], "evidence": items}


def write_evidence_list(path: str, bundle: dict) -> None:
    """把截止前可见的证据写成白名单草稿（原文 sha256 已算好），供操作人核对后再用于运营批次。"""

    _write_new_json(path, {
        "data_class": bundle["data_class"],
        "evidence": [
            {"source": r[0], "ocid": r[1], "release_id": r[2], "raw_sha256": r[7]} for r in bundle["evidence"]
        ],
    })


def _lot_ids(raw_json: str) -> list:
    """公告原文 tender.lots[].id（真实标段），去重排序。tender.id 是采购/轮次号，不当标段。"""

    try:
        lots = json.loads(raw_json).get("tender", {}).get("lots")
    except (ValueError, AttributeError):
        lots = None
    if not isinstance(lots, list):
        return []
    return sorted({lot["id"].strip() for lot in lots if isinstance(lot, dict)
                   and isinstance(lot.get("id"), str) and lot["id"].strip()})


LEGACY_EVIDENCE_COLUMNS = 8  # 修订前的证据行只有 8 列（无标段列）：按当时的口径复算，不改结果


def _legacy(rows: list) -> bool:
    """该需求的证据是否全部来自修订前的旧快照（旧行没有标段列）。"""

    return all(len(r) <= LEGACY_EVIDENCE_COLUMNS for r in rows)


def collect(
    conn: sqlite3.Connection, *, config, inputs_path, data_class, cutoff, pooled_at, merge_path=None,
    evidence_path=None,
) -> dict:
    """截止前可见的原始记录清单。只读，不建表、不写库。"""

    if data_class not in ranking.DATA_CLASSES:
        raise MetricsError(f"--data-class 必须是 {' / '.join(ranking.DATA_CLASSES)} 之一")
    is_creator = config.operator_file is not None
    if pooled_at is not None:
        try:
            pooled_at = ocds.format_utc(rules.parse_evaluated_at(pooled_at))
        except ValueError as exc:
            raise MetricsError(f"--pooled-at {exc}") from None
    if is_creator and pooled_at is None:
        raise MetricsError(f"{config.path} 是 operator_file 配置：运营文件没有入库时刻，须用 --pooled-at 指定首次入池时点")
    if not is_creator and pooled_at is not None:
        raise MetricsError("--pooled-at 只用于 operator_file 配置：公告来源的首次入池时刻取自入池证据的 observed_at")

    cutoff_dt = _parse(cutoff)
    if pooled_at is not None and _parse(pooled_at) > cutoff_dt:
        raise MetricsError(f"--pooled-at {pooled_at} 晚于截止 {cutoff}：截止时该运营文件尚未入池，没有可统计的线索")
    inputs = _load_inputs(inputs_path, is_creator, data_class, config.path)
    evidence_list = None if is_creator else load_evidence_list(evidence_path)
    if evidence_list is not None and evidence_list["data_class"] != data_class:
        raise MetricsError(
            f"--evidence-list 的 data_class={evidence_list['data_class']} 与批次的 {data_class} 不一致：不得混算"
        )
    if not is_creator and data_class == "operational" and evidence_list is None:
        raise MetricsError("operational 批次必须提供 --evidence-list：入池证据没有数据性质列，不能直接整批当作运营数据")
    evidence, not_visible = [], []
    if not is_creator:
        wanted = None if evidence_list is None else {(r[0], r[1], r[2]): r[3] for r in evidence_list["evidence"]}
        found = set()
        for row in conn.execute(
            "SELECT source, ocid, release_id, release_date, observed_at, config_version, tender_id, raw_json"
            " FROM evidence ORDER BY source, ocid, release_id"
        ):
            digest = hashlib.sha256(row["raw_json"].encode("utf-8")).hexdigest()
            identity = (row["source"], row["ocid"], row["release_id"])
            if wanted is not None:
                if identity not in wanted:
                    continue
                if wanted[identity] != digest:
                    raise MetricsError(f"--evidence-list 里 {identity} 的原文 sha256 与库内不一致：拒绝绑定")
                found.add(identity)
            if _parse(row["observed_at"]) <= cutoff_dt and _parse(row["release_date"]) <= cutoff_dt:
                evidence.append([*identity, row["release_date"], row["observed_at"], row["config_version"],
                                 row["tender_id"], digest, _lot_ids(row["raw_json"])])
            elif wanted is not None:
                not_visible.append(identity)
        missing = sorted(set(wanted) - found) if wanted is not None else []
        if missing:
            raise MetricsError(f"--evidence-list 里有 {len(missing)} 条证据不在库中，如 {missing[0]}")
    tasks, events, other_tasks, late_tasks = [], [], 0, 0
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'validation_tasks'").fetchone():
        for task in validation.list_tasks(conn, status="all"):
            if task["data_class"] != data_class:
                other_tasks += 1
                continue
            if _parse(task["opened_at"]) > cutoff_dt:  # 截止之后才开的任务不属于本批
                late_tasks += 1
                continue
            tasks.append(dict(task))
            for event in validation.task_events(conn, task["task_id"]):
                if _parse(event["at"]) <= cutoff_dt and _parse(event["_recorded_at"]) <= cutoff_dt:
                    events.append([task["task_id"], event["_seq"], event["_recorded_at"], {
                        key: value for key, value in event.items() if not key.startswith("_")
                    }])
    return {
        "config": {"path": config.path, "version": config.version, "connector": config.connector,
                   "model_id": config.ranking.model_id},
        "data_class": data_class, "cutoff": cutoff, "pooled_at": pooled_at,
        "inputs": {
            "path": inputs_path, "data_class": inputs["data_class"] if inputs else None,
            "sha256": _file_sha256(inputs_path) if inputs_path else None,
            "candidates": inputs["candidates"] if inputs else [],
        },
        "merge": load_merge(merge_path), "merge_path": merge_path,
        "evidence": evidence, "tasks": tasks, "events": events, "tasks_other_data_class": other_tasks,
        "tasks_opened_after_cutoff": late_tasks,
        "evidence_list": evidence_list, "evidence_path": evidence_path,
        "evidence_list_not_visible": [list(x) for x in not_visible],
    }


# ---------------------------------------------------------------- evaluate


def _alias_index(merge: list) -> dict:
    """来源键 "来源:键" → 规范键（组内字典序最小者）。"""

    return {key: sorted(group)[0] for group in merge for key in group}


def _pool_leads(bundle: dict) -> tuple[dict, list, dict]:
    """A：按 OCID（及显式映射）归并证据，再用候选细分标段。"""

    alias = _alias_index(bundle["merge"])
    members = {}  # 规范键（未映射时就是 OCID）→ 证据行
    for row in bundle["evidence"]:
        members.setdefault(alias.get(f"{row[0]}:{row[1]}", row[1]), []).append(row)

    def base(rows, group_key):
        first = min(rows, key=lambda r: (_parse(r[4]), r[0], r[2]))
        return {
            "source": first[0], "config_version": first[5], "first_pooled_at": first[4],
            "business_at": min(r[3] for r in rows), "evidence_count": len(rows),
            "evidence_sha256": fingerprint(sorted(r[7] for r in rows)),
            "ocids": sorted({r[1] for r in rows}),
            "aliases": sorted(k for k, canonical in alias.items() if canonical == group_key),
        }

    leads, excluded, verified, located = {}, [], set(), []
    for index, cand in enumerate(bundle["inputs"]["candidates"], start=1):
        group_key = next((k for k, rows in members.items() if any(r[1] == cand["ocid"] for r in rows)), None)
        if group_key is None:
            excluded.append({
                "candidate_id": cand["candidate_id"], "ocid": cand["ocid"],
                "reason": f"candidates[{index}] 的 OCID 截止前没有可见入池证据",
            })
            continue
        rows = members[group_key]
        if cand["lot_id"] == "*":
            lot_rows = []
        elif _legacy(rows):  # 旧快照：修订前的口径，不校验轮次，结果与所存报告逐字节一致
            lot_rows = [r for r in rows if r[6] == cand["lot_id"]]
        else:  # 新证据：标段取自原文 tender.lots[].id，并与轮次号 tender.id 一起绑定
            lot_rows = [r for r in rows if r[6] == cand["round_id"] and cand["lot_id"] in r[8]]
        if lot_rows:  # 标段在证据里出现过：首次入池取该标段最早出现的证据，不沿用整包时间
            verified.add(group_key)
        located.append((index, cand, group_key, rows, lot_rows))
    # 第一遍先定下哪些需求有核对过的标段，第二遍才建线索：结果与候选在文件里的先后顺序无关
    for index, cand, group_key, rows, lot_rows in located:
        if lot_rows:
            lot_id, base_rows, lot_verified = cand["lot_id"], lot_rows, True
            key = (json.dumps([group_key, lot_id]) if _legacy(rows)
                   else json.dumps([group_key, cand["round_id"], lot_id]))
        elif group_key in verified:
            # 该需求已有经证据核对的标段：拼错的 lot 不是新需求，也不另加一条未知线索
            excluded.append({
                "candidate_id": cand["candidate_id"], "ocid": cand["ocid"],
                "reason": (f"candidates[{index}] 的 lot_id {cand['lot_id']!r} 不在入池证据的 tender.id 里，"
                           "而该需求已有核对过的标段：不计入") if _legacy(rows) else
                          (f"candidates[{index}] 的轮次/标段 ({cand['round_id']!r}, {cand['lot_id']!r}) 不在入池"
                           "证据的 tender.id / tender.lots[].id 里，而该需求已有核对过的标段：不计入"),
            })
            continue
        else:  # 未知范围保留在整包线索里；候选写错 lot 不会凭空多出一条
            lot_id, base_rows, lot_verified = "*", rows, False
            key = json.dumps([group_key, lot_id])
        lead = leads.setdefault(key, dict(
            base(base_rows, group_key), lead_key=key, ocid=group_key, lot_id=lot_id, lot_verified=lot_verified,
            candidate_ids=[], tasks=[],
        ))
        if lot_verified:
            lead["round_id"] = cand["round_id"]
        lead["candidate_ids"].append(cand["candidate_id"])
    for group_key, rows in members.items():
        if group_key not in verified:
            key = json.dumps([group_key, "*"])
            leads.setdefault(key, dict(
                base(rows, group_key), lead_key=key, ocid=group_key, round_id="*", lot_id="*", lot_verified=False,
                candidate_ids=[], tasks=[],
            ))
    for lead in leads.values():
        lead.setdefault("round_id", "*")
    pool = {
        "visible_evidence_rows": len(bundle["evidence"]), "demands": len(members),
        "sources": sorted({r[0] for r in bundle["evidence"]}),
        "sha256": fingerprint(sorted(r[:7] for r in bundle["evidence"])),
    }
    return leads, excluded, pool


def _file_leads(bundle: dict) -> dict:
    """B：运营输入文件里的候选即线索，键与 M3.1 范围键相同；业务发生时刻取最早一条受众信号。"""

    leads = {}
    for cand in bundle["inputs"]["candidates"]:
        info = cand["creator"]
        signals = cand["demand"]["audience_signals"]
        business_at = (
            ocds.format_utc(min(
                creator.parse_signal_time(s["observed_at"], "demand.audience_signals") for s in signals
            ))
            if signals else None
        )
        key = validation.scope_key("creator", info["platform"], info["creator_id"], cand["candidate_id"])
        leads[key] = {
            "lead_key": key, "candidate_ids": [cand["candidate_id"]], "tasks": [], "aliases": [],
            "ocid": None, "round_id": info["creator_id"], "lot_id": cand["candidate_id"],
            "lot_verified": True, "evidence_count": 0, "evidence_sha256": None, "ocids": [],
            "source": bundle["config"]["connector"], "config_version": bundle["config"]["version"],
            "first_pooled_at": bundle["pooled_at"], "business_at": business_at,
        }
    return leads


def _task_lead_keys(task: dict, merge: list) -> list | None:
    """任务范围键 → 候选线索键（按优先次序）。A 去掉 connector、套用显式映射，先找标段线索再找整包线索；
    B 与范围键相同。"""

    try:
        scope = json.loads(task["scope_key"])
    except (TypeError, ValueError):
        return None
    if scope[0] == "creator" and len(scope) == 4:
        return [task["scope_key"]]
    if scope[0] == "tender" and len(scope) == 5:
        group = _alias_index(merge).get(f"{scope[1]}:{scope[2]}", scope[2])
        # 新证据的标段线索键含轮次号：不同轮次的同名标段不串线；两段键只属于修订前快照里的标段线索
        return [json.dumps([group, scope[3], scope[4]]), json.dumps([group, scope[4]]), json.dumps([group, "*"])]
    return None


def _chain(task: dict, events: list, confirmation: dict, deadline: str) -> dict:
    """一条任务自己的链（本任务的确认→报价→推进），按需求的唯一总报价期限 deadline 判定按时与否。"""

    deadline_dt = _parse(deadline)
    result = {
        "task_id": task["task_id"], "confirmation_event_id": confirmation["event_id"],
        "confirmed_at": confirmation["at"], "quote_deadline_at": deadline,
        "task_quote_hours": task["quote_deadline_hours"], "status": "bucketed", "bucket": None, "reason": "",
    }
    quotes = [e for e in events if e["type"] == "quote"]
    on_time, invalid, late = [], [], []
    for quote in quotes:
        # 有效性按报价给出的时刻判定；推进的有效性已由 M3.1 在记录时按推进时刻核对
        gaps = validation.quote_gaps(quote, confirmation, at=quote["at"])
        if gaps:
            invalid.append((quote, gaps))
        elif _parse(quote["at"]) <= deadline_dt:
            on_time.append(quote)
        else:
            late.append(quote)
    advance = next((e for e in events if e["type"] == "advance"), None)
    result.update(status="bucketed", bucket="no_quote")
    if advance is not None and advance["quote_event_id"] in {q["event_id"] for q in on_time}:
        bound = next(q for q in on_time if q["event_id"] == advance["quote_event_id"])
        result.update(quote_event_id=bound["event_id"], advance_event_id=advance["event_id"])
        if _parse(advance["at"]) <= deadline_dt:
            result.update(bucket="success", reason=f"报价 {bound['event_id']} 与推进 {advance['event_id']} 均不晚于时限 {deadline}")
        else:
            result.update(bucket="late_advance", reason=f"报价 {bound['event_id']} 按时，推进 {advance['event_id']} 在 {advance['at']} 晚于时限 {deadline}")
    elif on_time:
        result.update(
            bucket="only_quote", quote_event_id=on_time[0]["event_id"],
            reason="时限内有效报价 " + "、".join(q["event_id"] for q in on_time) + "，买家未对其推进"
            + (f"；推进 {advance['event_id']} 引用的不是时限内的有效报价" if advance is not None else ""),
        )
    elif not quotes:
        result.update(no_quote_reason="none", reason="确认后没有供应商报价")
    elif invalid and not late:
        gaps_text = "；".join(f"{q['event_id']}：{'，'.join(g)}" for q, g in invalid[:3])
        result.update(no_quote_reason="invalid", reason=f"报价均无效或不足（{gaps_text}）")
    else:
        result.update(no_quote_reason="late", reason="有效报价 " + "、".join(q["event_id"] for q in late) + f" 晚于时限 {deadline}")
    return result


def _evaluate_lead(lead: dict, events_by_task: dict, cutoff_dt, observation_hours: int, quote_hours: int) -> dict:
    window_end = ocds.format_utc(_parse(lead["first_pooled_at"]) + timedelta(hours=observation_hours))
    window_end_dt = _parse(window_end)
    visible = sorted(
        (e for t in lead["tasks"] for e in events_by_task.get(t["task_id"], [])),
        key=lambda e: (e["at"], e["_seq"]),
    )
    task_ids = [t["task_id"] for t in lead["tasks"]]

    matured = cutoff_dt >= window_end_dt
    in_window = [e for e in visible if _parse(e["at"]) <= window_end_dt]
    tasks_by_id = {t["task_id"]: t for t in lead["tasks"]}

    def is_contact(e):
        if e["type"] != "reply":
            return e["role"] in validation.BUYER_ROLES
        if e["role"] == "operator":
            return "recipient" in e  # 运营外联：收件方须是付款方（M3.1 记录时已核对）
        if e["role"] in validation.BUYER_ROLES:
            # 买家侧的普通回复：必须写明组织且是本任务付款方，陌生机构的回复不算联系
            return "organization" in e and validation.is_payer(tasks_by_id[e["_task_id"]], e["organization"])
        return False

    contacts = [e for e in in_window if is_contact(e)]
    confirmed = [e for e in visible if e["type"] == "buyer_confirmation" and _parse(e["at"]) <= window_end_dt]
    # 指标二与观察期无关：每条任务各自成链，不借用别的任务的确认或报价；
    # 唯一总报价期限 = 首次可见确认 + 批次冻结小时数，之后的确认或新任务不改它
    quote = {"status": "not_confirmed"}
    linked = [(t, c) for t in lead["tasks"]
              if (c := validation.confirmation_of(events_by_task.get(t["task_id"], []))) is not None]
    if linked:
        deadline = ocds.format_utc(_parse(min(c["at"] for _, c in linked)) + timedelta(hours=quote_hours))
        if cutoff_dt < _parse(deadline):
            quote = {"status": "immature", "reason": f"总报价期限 {deadline} 晚于截止", "quote_deadline_at": deadline}
        else:
            chains = [_chain(t, events_by_task[t["task_id"]], c, deadline) for t, c in linked]
            quote = {"status": "bucketed", "bucket": max(chains, key=lambda c: CHAIN_RANK[c["bucket"]])["bucket"],
                     "quote_deadline_at": deadline, "chains": chains}
    detail = {
        "lead_key": lead["lead_key"], "ocid": lead["ocid"], "round_id": lead["round_id"], "lot_id": lead["lot_id"],
        "lot_verified": lead["lot_verified"], "ocids": lead["ocids"], "aliases": lead["aliases"],
        "candidate_ids": lead["candidate_ids"], "task_ids": task_ids, "source": lead["source"],
        "config_version": lead["config_version"], "first_pooled_at": lead["first_pooled_at"],
        "business_at": lead["business_at"], "window_end": window_end, "matured": matured,
        "contacted": bool(contacts), "contact_event_ids": [e["event_id"] for e in contacts],
        "confirmed": bool(confirmed),
        "confirmation_event_ids": [e["event_id"] for e in visible if e["type"] == "buyer_confirmation"],
        "evidence_count": lead["evidence_count"], "evidence_sha256": lead["evidence_sha256"],
        "quote": quote, "reason": "",
    }
    if not matured:
        detail["reason"] = f"观察期未满：{lead['first_pooled_at']} + {observation_hours}h = {window_end} 晚于截止"
    elif not task_ids:
        detail["reason"] = "无人跟进：入池后没有验证任务"
    elif not contacts:
        detail["reason"] = f"已建任务 #{'/'.join(map(str, task_ids))}，但没有买家联系事件"
    elif not confirmed:
        detail["reason"] = "买家联系但观察期内未确认（" + "、".join(e["event_id"] for e in contacts) + "）"
    else:
        detail["reason"] = "观察期内确认 " + "、".join(f"{e['event_id']}（{e['at']}）" for e in confirmed)
    if quote["status"] == "bucketed":
        detail["reason"] += "；" + "；".join(f"任务 #{c['task_id']}：{c['reason']}" for c in quote["chains"])
    elif quote["status"] == "immature":
        detail["reason"] += "；" + quote["reason"]
    return detail


def _empty_counts() -> dict:
    return {"leads": 0, "matured": 0, "immatured": 0, "confirmed": 0, "contacted": 0, "contacted_confirmed": 0,
            "quote_denominator": 0, "quote_immature": 0, "quote_confirmed": 0, **dict.fromkeys(BUCKETS, 0)}


def _tally(counts: dict, row: dict) -> None:
    counts["leads"] += 1
    counts["matured"] += row["matured"]
    counts["immatured"] += not row["matured"]
    counts["confirmed"] += row["matured"] and row["confirmed"]
    counts["contacted"] += row["matured"] and row["contacted"]
    counts["contacted_confirmed"] += row["matured"] and row["contacted"] and row["confirmed"]
    if row["quote"]["status"] == "bucketed":
        counts["quote_denominator"] += 1
        counts[row["quote"]["bucket"]] += 1
    else:
        counts["quote_immature"] += row["quote"]["status"] == "immature"
    counts["quote_confirmed"] += row["quote"]["status"] != "not_confirmed"


def _summary(counts: dict) -> dict:
    return {
        "leads": counts["leads"], "matured": counts["matured"], "confirmed": counts["confirmed"],
        "contacted": counts["contacted"], "quote_denominator": counts["quote_denominator"],
        "success": counts["success"],
    }


def evaluate(
    bundle: dict, *, observation_hours: int, quote_hours: int, pooled_from: str, pooled_to: str,
    source=None, config_version=None,
) -> dict:
    """只凭清单与批次参数算指标；不含墙钟，同一清单与参数结果不变。"""

    if isinstance(observation_hours, bool) or not isinstance(observation_hours, int) \
            or not OBSERVATION_HOURS_RANGE[0] <= observation_hours <= OBSERVATION_HOURS_RANGE[1]:
        raise MetricsError(
            f"--observation-hours 应为 {OBSERVATION_HOURS_RANGE[0]}–{OBSERVATION_HOURS_RANGE[1]} 的整数"
        )
    if isinstance(quote_hours, bool) or not isinstance(quote_hours, int) or not 1 <= quote_hours <= 24 * 365:
        raise MetricsError("--quote-deadline-hours 应为 1–8760 的整数（批次冻结的报价时限）")
    try:
        pooled_from, pooled_to = (
            ocds.format_utc(rules.parse_evaluated_at(text)) for text in (pooled_from, pooled_to)
        )
    except ValueError as exc:
        raise MetricsError(f"--pooled-from / --pooled-to {exc}") from None
    from_dt, to_dt = _parse(pooled_from), _parse(pooled_to)
    if from_dt > to_dt:
        raise MetricsError("--pooled-from 不应晚于 --pooled-to")
    cutoff_dt = _parse(bundle["cutoff"])
    if bundle["pooled_at"] is not None:
        if not from_dt <= _parse(bundle["pooled_at"]) <= to_dt:
            raise MetricsError(
                f"--pooled-at {bundle['pooled_at']} 不在批次入池时间范围 [{pooled_from}, {pooled_to}] 内"
            )
        leads, excluded_candidates, pool = _file_leads(bundle), [], None
    else:
        leads, excluded_candidates, pool = _pool_leads(bundle)

    events_by_task = {}
    for task_id, _seq, _recorded_at, event in bundle["events"]:
        events_by_task.setdefault(task_id, []).append(
            dict(event, _seq=_seq, _recorded_at=_recorded_at, _task_id=task_id)
        )
    unbound = []
    for task in bundle["tasks"]:
        keys = _task_lead_keys(task, bundle["merge"]) or []
        lead = next((leads[k] for k in keys if k in leads), None)
        if lead is None:
            unbound.append({"task_id": task["task_id"], "candidate_id": task["candidate_id"],
                            "scope_key": task["scope_key"]})
            continue
        lead["tasks"].append(task)

    filtered = {"outside_window": 0, "source": 0, "config_version": 0}
    rows = []
    for key in sorted(leads):
        lead = leads[key]
        if not from_dt <= _parse(lead["first_pooled_at"]) <= to_dt:
            filtered["outside_window"] += 1
        elif source is not None and lead["source"] != source:
            filtered["source"] += 1
        elif config_version is not None and lead["config_version"] != config_version:
            filtered["config_version"] += 1
        else:
            rows.append(_evaluate_lead(lead, events_by_task, cutoff_dt, observation_hours, quote_hours))

    total = _empty_counts()
    by_source, by_version = {}, {}
    for row in rows:
        _tally(total, row)
        _tally(by_source.setdefault(row["source"], _empty_counts()), row)
        _tally(by_version.setdefault(row["config_version"], _empty_counts()), row)
    batch = {
        "config_path": bundle["config"]["path"], "config_version": bundle["config"]["version"],
        "source_connector": bundle["config"]["connector"], "model_id": bundle["config"]["model_id"],
        "data_class": bundle["data_class"], "observation_hours": observation_hours, "quote_hours": quote_hours,
        "cutoff": bundle["cutoff"],
        "pooled_at": bundle["pooled_at"], "pooled_from": pooled_from, "pooled_to": pooled_to,
        "source_filter": source, "config_version_filter": config_version,
        "inputs_path": bundle["inputs"]["path"], "inputs_sha256": bundle["inputs"]["sha256"],
        "merge_path": bundle["merge_path"], "merge_sha256": fingerprint(bundle["merge"]),
        "evidence_list_path": bundle.get("evidence_path"),
        "evidence_list_sha256": fingerprint(bundle["evidence_list"]) if bundle.get("evidence_list") is not None else None,
    }
    batch["sha256"] = fingerprint(batch)
    return {
        "batch": batch,
        "pooled_range": {
            "first": min((r["first_pooled_at"] for r in rows), default=None),
            "last": max((r["first_pooled_at"] for r in rows), default=None),
        },
        "pool": pool,
        "evidence_binding": None if pool is None else {
            "data_class": bundle["data_class"], "visible_evidence_rows": pool["visible_evidence_rows"],
            "sha256": pool["sha256"],
            "basis": "operator evidence list (verified per row)" if bundle.get("evidence_list") is not None
            else "simulated batch: all visible rows treated as simulated material",
            "listed_not_visible": len(bundle.get("evidence_list_not_visible", [])),
        },
        "counts": {
            **{k: v for k, v in total.items() if k not in BUCKETS},
            "events_visible": sum(len(v) for v in events_by_task.values()),
            "tasks": len(bundle["tasks"]), "excluded_candidates": len(excluded_candidates),
            "excluded_tasks_other_data_class": bundle["tasks_other_data_class"],
            "excluded_tasks_unbound": len(unbound),
            "excluded_tasks_opened_after_cutoff": bundle.get("tasks_opened_after_cutoff", 0), **filtered,
        },
        "confirmation": _rate_block(total["confirmed"], total["matured"]),
        "contacted_confirmation": _rate_block(total["contacted_confirmed"], total["contacted"]),
        "quote": {**_rate_block(total["success"], total["quote_denominator"]),
                  "buckets": {b: total[b] for b in BUCKETS}, "immature": total["quote_immature"]},
        "by_source": [{"source": s, **_summary(c)} for s, c in sorted(by_source.items())],
        "by_config_version": [{"config_version": v, **_summary(c)} for v, c in sorted(by_version.items())],
        "leads": rows,
        "excluded": {"candidates": excluded_candidates, "tasks_unbound": unbound},
        "events_sha256": fingerprint(bundle["events"]),
    }


def compute(conn, *, config, inputs_path, data_class, observation_hours, quote_hours, cutoff, pooled_from,
            pooled_to, pooled_at=None, merge_path=None, evidence_path=None, source=None, config_version=None) -> dict:
    """collect + evaluate。"""

    return evaluate(
        collect(conn, config=config, inputs_path=inputs_path, data_class=data_class, cutoff=cutoff,
                pooled_at=pooled_at, merge_path=merge_path, evidence_path=evidence_path),
        observation_hours=observation_hours, quote_hours=quote_hours, pooled_from=pooled_from, pooled_to=pooled_to,
        source=source, config_version=config_version,
    )


# ---------------------------------------------------------------- 快照


def _write_new_json(path: str, data) -> None:
    """只新建、不覆盖：先完整写到同目录临时文件，再以独占方式链接到目标；任何失败都不留半成品。
    目标已存在（哪怕误指向数据库、输入文件或旧快照）时拒绝，不触碰它。"""

    tmp = None
    try:
        # 临时文件名由系统独占创建，只清理自己建的那一个；目标已存在时 os.link 失败，不触碰它
        fd, tmp = tempfile.mkstemp(prefix=f"{os.path.basename(path)}.tmp-", dir=os.path.dirname(path) or ".")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, sort_keys=True, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(tmp, path)  # 目标已存在时抛 FileExistsError
    except FileExistsError:
        raise MetricsError(f"{path} 已存在：不覆盖已有文件，请换一个路径") from None
    except OSError as exc:
        raise MetricsError(f"写不了 {path}：{exc.strerror or exc}") from None
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def save_snapshot(path: str, bundle: dict, report: dict) -> None:
    """冻结：清单 + 批次参数 + 报告。之后库、输入文件、配置怎么变都能用它复算。"""

    batch = report["batch"]
    _write_new_json(path, {
        "format": SNAPSHOT_FORMAT, "batch_sha256": batch["sha256"],
        "observation_hours": batch["observation_hours"], "quote_hours": batch["quote_hours"],
        "pooled_from": batch["pooled_from"],
        "pooled_to": batch["pooled_to"], "source": batch["source_filter"],
        "config_version": batch["config_version_filter"],
        "bundle": bundle, "report": report,
    })


def load_snapshot(path: str) -> tuple[dict, str | None]:
    """读回快照并只用其中的清单复算。返回 (复算报告, 与快照所存报告的差异说明或 None)。"""

    try:
        with open(path, encoding="utf-8") as handle:
            snap = json.load(handle)
    except (OSError, ValueError) as exc:
        raise MetricsError(f"读不了快照 {path}：{exc}") from None
    if not isinstance(snap, dict) or snap.get("format") != SNAPSHOT_FORMAT:
        raise MetricsError(f"{path} 不是指标快照（format 应为 {SNAPSHOT_FORMAT}）")
    try:
        report = evaluate(
            snap["bundle"], observation_hours=snap["observation_hours"], quote_hours=snap["quote_hours"],
            pooled_from=snap["pooled_from"],
            pooled_to=snap["pooled_to"], source=snap["source"], config_version=snap["config_version"],
        )
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise MetricsError(f"快照 {path} 内容不完整或格式不对：{exc!r}") from None
    return report, None if report == snap["report"] else "复算结果与快照保存的报告不一致"
