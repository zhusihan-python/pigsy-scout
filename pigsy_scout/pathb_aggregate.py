"""路径 B · P1 跨视频需求聚合（A2 / A3 / A5）。

把同一 Scout 下各次运行的 P0 评论候选按产品、用途、规格归组，每次读取现算：

- 只读 `pathb_analyses` 与评论原始表，不写单条需求、不改任何漏斗分母。
- 一条证据 = (video_id, comment_id)。同一评论在不同运行、不同命中词或重跑中重复出现只算一条（转载/重跑不虚增）。
- 独立表达者按评论原始表的作者频道 ID 计数；只有显示名的单列（同名不保证同人），身份未知的单列，不计入独立人数。
- 每条候选先按来源**当前**授权与保留期限复核：撤权或过期的候选不进入聚合，因此结果会随复核自动重算。
- 人工拆分/改组保存为覆盖记录（带理由与操作人），下次计算时生效；可恢复自动归组。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from . import pathb_analysis as analysis_mod
from datetime import datetime, timezone

from . import ocds
from . import value_screen

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS pathb_demand_group_overrides (
    evidence_key     TEXT NOT NULL,
    scout_id         TEXT NOT NULL,
    data_class       TEXT NOT NULL DEFAULT 'operational',
    group_label      TEXT NOT NULL,
    reason           TEXT NOT NULL DEFAULT '',
    by               TEXT NOT NULL DEFAULT '',
    at               TEXT NOT NULL,
    auto_label       TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (scout_id, data_class, evidence_key)
);
CREATE INDEX IF NOT EXISTS idx_pathb_demand_group_overrides_scout
    ON pathb_demand_group_overrides (scout_id, group_label);

CREATE TABLE IF NOT EXISTS pathb_demand_group_lexicons (
    scout_id     TEXT PRIMARY KEY,
    lexicon_json TEXT NOT NULL,
    version      INTEGER NOT NULL,
    updated_at   TEXT NOT NULL,
    updated_by   TEXT NOT NULL DEFAULT ''
);
"""

FACETS = ("product", "use")
FACET_LABELS = {"product": "产品", "use": "用途"}
UNLABELED = "未识别"
UNKNOWN_IDENTITY = "unknown"
DATA_CLASSES = ("operational", "recorded", "simulated")
REPLAY_REASON = "纯回放模式（--replay）不展示真实缓存的评论原文"
ANONYMOUS_DISPLAY = "匿名用户"
MAX_LABEL_LENGTH = 60
MAX_REASON_LENGTH = 300
EXCERPT_LIMIT = 160
OVERRIDE_SPLIT = "split"
OVERRIDE_RESTORE = "restore"
OVERRIDE_ACTIONS = (OVERRIDE_SPLIT, OVERRIDE_RESTORE)
# 转载/复制识别：归一化后达到此长度的相同文本视为同一份表达
COPY_TEXT_MIN_LENGTH = 80

_DIMENSION_RE = re.compile(r"\b(\d+(?:\.\d+)?(?:\s*/\s*\d+)?)\s*(mm|cm|m|in|inch|inches|\"|mil)\b", re.I)
_QUANTITY_RE = re.compile(r"\b(\d{1,5})\s*(?:of these|of them|of those|pcs|pieces|units|sets?|packs?|copies)\b", re.I)
_SET_OF_RE = re.compile(r"\bset of (\d{1,4})\b", re.I)


class AggregateError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def now_iso() -> str:
    return ocds.format_utc(datetime.now(timezone.utc).replace(microsecond=0))


def evidence_key(video_id: str, comment_id: str) -> str:
    return hashlib.sha256(f"{video_id}|{comment_id}".encode("utf-8")).hexdigest()[:24]


def empty_lexicon() -> dict:
    return {"product": {}, "use": {}, "version": 0}


def parse_lexicon_text(text: str) -> dict[str, list[str]]:
    """每行「标签: 关键词, 关键词」；标签与关键词去空白，关键词按首次出现去重（大小写不敏感）。"""

    out: dict[str, list[str]] = {}
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        label, sep, words = line.partition(":")
        if not sep:
            label, sep, words = line.partition("：")
        label = label.strip()
        if not sep or not label:
            raise AggregateError(f"词表行格式无效（应为「标签: 关键词, 关键词」）：{line[:60]}")
        if len(label) > MAX_LABEL_LENGTH:
            raise AggregateError(f"标签「{label[:30]}…」长度不能超过 {MAX_LABEL_LENGTH} 字符")
        seen: set[str] = set()
        keywords: list[str] = []
        for word in re.split(r"[,，;；]+", words):
            word = word.strip()
            if not word:
                continue
            if len(word) > 40:
                raise AggregateError(f"关键词「{word[:20]}…」长度不能超过 40 字符")
            if word.casefold() not in seen:
                seen.add(word.casefold())
                keywords.append(word)
        if keywords:
            # 同一标签出现在多行时合并关键词
            merged = out.setdefault(label, [])
            known = {w.casefold() for w in merged}
            merged.extend(w for w in keywords if not (w.casefold() in known or known.add(w.casefold())))
    if len(out) > 40:
        raise AggregateError(f"每类标签最多 40 个（当前 {len(out)} 个）")
    return out


def lexicon_to_text(facet: dict) -> str:
    return "\n".join(f"{label}: {', '.join(words)}" for label, words in facet.items())


def match_facet(text: str, facet: dict) -> tuple[str, list[str]]:
    """返回首个命中的标签及命中的全部关键词；未命中为「未识别」。"""

    hay = (text or "").casefold()
    matched: list[str] = []
    label = UNLABELED
    for candidate, words in facet.items():
        for word in words:
            if word.casefold() in hay:
                if label == UNLABELED:
                    label = candidate
                if word not in matched:
                    matched.append(word)
    return label, matched


def extract_specs(text: str) -> list[str]:
    tokens = [f"{a.replace(' ', '')} {b.lower()}" for a, b in _DIMENSION_RE.findall(text or "")]
    tokens += [f"qty {n}" for n in _QUANTITY_RE.findall(text or "")]
    tokens += [f"set of {n}" for n in _SET_OF_RE.findall(text or "")]
    return sorted(set(tokens))


def normalize_text(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", str(text or "").casefold())


def mark_copies(members: list[dict]) -> int:
    """标注跨视频复制：不同视频里归一化后相同（或长文包含另一条长文）的文本，只保留最早一条为原始表达。

    返回被标为复制的条数；被标者 is_copy=True 并带 copy_of（原始证据键）。作者不同也不另计表达者。
    """

    long_texts = [(m, normalize_text(m["text"])) for m in members]
    long_texts = [(m, t) for m, t in long_texts if len(t) >= COPY_TEXT_MIN_LENGTH]
    long_texts.sort(key=lambda mt: (mt[0].get("published_at") or "", mt[0]["evidence_key"]))
    primaries: list[tuple[dict, str]] = []
    copied = 0
    for member, text in long_texts:
        primary = next((pm for pm, pt in primaries if text == pt or text in pt or pt in text), None)
        if primary is not None:
            member["is_copy"] = True
            member["copy_of"] = primary["evidence_key"]
            copied += 1
        else:
            primaries.append((member, text))
    return copied


def identity_class(author_channel_id: str, author_display: str) -> tuple[str, str]:
    """返回（身份类别, 身份键）：channel 有稳定作者频道 ID；name 仅显示名；unknown 身份未知。"""

    cid = str(author_channel_id or "").strip()
    if cid:
        return "channel", f"channel:{cid}"
    display = str(author_display or "").strip()
    if display and display != ANONYMOUS_DISPLAY:
        return "name", f"name:{display.casefold()}"
    return UNKNOWN_IDENTITY, UNKNOWN_IDENTITY


class PathBAggregateStore:
    """覆盖记录与词表（与 workbench.sqlite 同库，独立表，短连接）。"""

    def __init__(self, db_path):
        self.db_path = Path(db_path).resolve()
        with self._conn() as conn:
            conn.executescript(SCHEMA_SQL)
            # 旧版主键只有 evidence_key：不同 Scout 的同一评论会互相覆盖。重建为三列联合主键
            cols = [r[1] for r in conn.execute("PRAGMA table_info(pathb_demand_group_overrides)")]
            pk_cols = [r[1] for r in conn.execute("PRAGMA table_info(pathb_demand_group_overrides)") if r[5]]
            if "data_class" not in cols or set(pk_cols) != {"scout_id", "data_class", "evidence_key"}:
                conn.execute("ALTER TABLE pathb_demand_group_overrides RENAME TO pathb_demand_group_overrides_old")
                conn.executescript(SCHEMA_SQL)
                if "data_class" in cols:
                    conn.execute(
                        "INSERT OR IGNORE INTO pathb_demand_group_overrides "
                        "(evidence_key, scout_id, data_class, group_label, reason, by, at, auto_label) "
                        "SELECT evidence_key, scout_id, data_class, group_label, reason, by, at, auto_label "
                        "FROM pathb_demand_group_overrides_old"
                    )
                else:
                    conn.execute(
                        "INSERT OR IGNORE INTO pathb_demand_group_overrides "
                        "(evidence_key, scout_id, data_class, group_label, reason, by, at, auto_label) "
                        "SELECT evidence_key, scout_id, 'operational', group_label, reason, by, at, auto_label "
                        "FROM pathb_demand_group_overrides_old"
                    )
                conn.execute("DROP TABLE pathb_demand_group_overrides_old")

    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    @contextmanager
    def _conn(self):
        # sqlite3 连接的 with 只提交不关闭：closing 负责关闭，内层 with 负责提交
        with closing(self._connect()) as conn, conn:
            yield conn

    def list_overrides(self, scout_id: str, data_class: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM pathb_demand_group_overrides WHERE scout_id = ? AND data_class = ? "
                "ORDER BY at, evidence_key",
                (scout_id, data_class),
            ).fetchall()
        return [dict(r) for r in rows]

    def set_override(self, *, evidence_key: str, scout_id: str, data_class: str, group_label: str, reason: str,
                     by: str, auto_label: str, at: str) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO pathb_demand_group_overrides
                    (evidence_key, scout_id, data_class, group_label, reason, by, at, auto_label)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(scout_id, data_class, evidence_key) DO UPDATE SET
                    group_label = excluded.group_label, reason = excluded.reason, by = excluded.by,
                    at = excluded.at, auto_label = excluded.auto_label
                """,
                (evidence_key, scout_id, data_class, group_label, reason, by, at, auto_label),
            )

    def clear_override(self, scout_id: str, data_class: str, evidence_key: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM pathb_demand_group_overrides "
                "WHERE scout_id = ? AND data_class = ? AND evidence_key = ?",
                (scout_id, data_class, evidence_key),
            )

    def get_lexicon(self, scout_id: str) -> dict:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT lexicon_json FROM pathb_demand_group_lexicons WHERE scout_id = ?", (scout_id,)
            ).fetchone()
        if row is None:
            return empty_lexicon()
        try:
            data = json.loads(row["lexicon_json"])
        except ValueError:
            return empty_lexicon()
        out = empty_lexicon()
        for facet in FACETS:
            out[facet] = {str(k): [str(w) for w in v] for k, v in (data.get(facet) or {}).items()}
        out["version"] = int(data.get("version") or 1)
        return out

    def save_lexicon(self, scout_id: str, product: dict, use: dict, *, by: str, at: str) -> dict:
        current = self.get_lexicon(scout_id)
        lexicon = {"product": product, "use": use, "version": int(current.get("version") or 0) + 1}
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO pathb_demand_group_lexicons (scout_id, lexicon_json, version, updated_at, updated_by)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(scout_id) DO UPDATE SET
                    lexicon_json = excluded.lexicon_json, version = excluded.version,
                    updated_at = excluded.updated_at, updated_by = excluded.updated_by
                """,
                (scout_id, json.dumps(lexicon, ensure_ascii=False, sort_keys=True), lexicon["version"], at, by),
            )
        return lexicon

    def author_channel_id(self, video_id: str, comment_id: str) -> str:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT author_channel_id FROM pathb_comment_items WHERE video_id = ? AND comment_id = ? "
                "AND author_channel_id != '' ORDER BY fetched_at DESC LIMIT 1",
                (video_id, comment_id),
            ).fetchone()
        return str(row["author_channel_id"]) if row else ""


class PathBAggregateService:
    def __init__(self, wb, *, analysis_svc=None, store=None):
        self.wb = wb
        self.analysis = analysis_svc or analysis_mod.PathBAnalysisService(wb)
        self.store = store or PathBAggregateStore(wb.db_path)

    def _scout(self, scout_id: str) -> dict:
        try:
            return self.wb.get_scout(scout_id)
        except Exception:
            raise AggregateError("Scout 不存在") from None

    def _member(self, row: dict, lexicon: dict, override: dict | None) -> dict:
        text = str(row.get("text") or "")
        product, matched_product = match_facet(text, lexicon.get("product") or {})
        use, matched_use = match_facet(text, lexicon.get("use") or {})
        auto_product = product
        if override:
            product = override["group_label"]
        specs = extract_specs(text)
        id_class, identity_key = identity_class(
            self.store.author_channel_id(row["video_id"], row["comment_id"]), row.get("author_display") or ""
        )
        signal = row.get("signal") or {}
        return {
            "evidence_key": evidence_key(row["video_id"], row["comment_id"]),
            "analysis_id": row["analysis_id"],
            "video_id": row["video_id"],
            "comment_id": row["comment_id"],
            "video_channel": str(row.get("item_key") or ""),
            "video_url": row.get("video_url") or "",
            "evidence_url": row.get("evidence_url") or "",
            "author_display": row.get("author_display") or "",
            "identity_class": id_class,
            "identity_key": identity_key,
            "excerpt": text[:EXCERPT_LIMIT],
            "text": text,
            "is_copy": False,
            "copy_of": "",
            "published_at": str(signal.get("published_at") or ""),
            "analyzed_at": row.get("analyzed_at") or "",
            "expires_at": row.get("expires_at") or "",
            "product": product,
            "use": use,
            "matched_product": matched_product,
            "matched_use": matched_use,
            "specs": specs,
            "spec_signature": "；".join(specs),
            "override": dict(override) if override else None,
            "auto_product": auto_product,
            "run_ids": [],
        }

    def aggregate(self, scout_id: str, *, data_class: str = "operational", decision: str = "review",
                  now: str | None = None) -> dict:
        """现算需求组。授权、期限、词表、覆盖记录或候选有变化，下一次调用即体现。"""

        if decision not in value_screen.DECISIONS:
            raise AggregateError("候选结论取值无效")
        scout = self._scout(scout_id)
        lexicon = self.store.get_lexicon(scout_id)
        overrides = {o["evidence_key"]: o for o in self.store.list_overrides(scout_id, data_class)}
        replay_only = bool(getattr(self.wb, "replay_only", False))
        runs = [r for r in self.wb.list_runs(scout_id=scout_id, limit=200)
                if r.get("connector") == "youtube_public_api"]

        excluded_access: dict[str, int] = {}
        skipped_decision = 0
        skipped_class = 0
        skipped_archived = 0
        seen: dict[str, dict] = {}
        duplicates: list[dict] = []

        for run in runs:
            for row in self.analysis.store.list_analyses(run_id=run["run_id"], source_kind=analysis_mod.KIND_YOUTUBE):
                if row.get("data_class") != data_class:
                    skipped_class += 1
                    continue
                if replay_only and data_class == "operational":
                    excluded_access[REPLAY_REASON] = excluded_access.get(REPLAY_REASON, 0) + 1
                    continue
                if row.get("decision") != decision:
                    skipped_decision += 1
                    continue
                # 已有归档引用的候选不进入聚合（与 P0 队列口径一致）
                if row.get("status") not in analysis_mod.OPEN_STATUSES:
                    skipped_archived += 1
                    continue
                reason = self.analysis.text_access_reason(row, now=now)
                if reason:
                    excluded_access[reason] = excluded_access.get(reason, 0) + 1
                    continue
                key = evidence_key(row["video_id"], row["comment_id"])
                if key in seen:
                    seen[key]["run_ids"].append(run["run_id"])
                    duplicates.append({"evidence_key": key, "run_id": run["run_id"], "video_id": row["video_id"]})
                    continue
                seen[key] = self._member(row, lexicon, overrides.get(key))
                seen[key]["run_ids"] = [run["run_id"]]

        members = list(seen.values())
        copied_count = mark_copies(members)
        for member in members:
            member.pop("text", None)

        def _independent(group: list[dict]) -> list[dict]:
            return [m for m in group if not m["is_copy"]]

        buckets: dict[tuple[str, str], list[dict]] = {}
        for member in members:
            buckets.setdefault((member["product"], member["use"]), []).append(member)

        groups: list[dict] = []
        for (product, use), group_members in buckets.items():
            by_spec: dict[str, list[dict]] = {}
            for member in group_members:
                by_spec.setdefault(member["spec_signature"], []).append(member)
            subgroups = [
                {"spec": signature or "规格未提及", "members": by_spec[signature], "evidence_count": len(by_spec[signature])}
                for signature in sorted(by_spec, key=lambda sig: (sig == "", sig))
            ]
            groups.append({
                "group_id": hashlib.sha256(f"{scout_id}|{product}|{use}".encode()).hexdigest()[:16],
                "product": product,
                "use": use,
                "evidence_count": len(group_members),
                "video_count": len({m["video_id"] for m in group_members}),
                "video_channel_count": len({m["video_channel"] for m in group_members}),
                "expressers": len(
                    {m["identity_key"] for m in _independent(group_members) if m["identity_class"] == "channel"}
                ),
                "copies": sum(1 for m in group_members if m["is_copy"]),
                "name_only": sorted(
                    {m["author_display"] for m in _independent(group_members) if m["identity_class"] == "name"}
                ),
                "unknown_identity": sum(1 for m in group_members if m["identity_class"] == UNKNOWN_IDENTITY),
                "spec_subgroups": subgroups,
                "spec_conflict": sum(1 for sig in by_spec if sig) > 1,
                "basis": sorted({w for m in group_members for w in m["matched_product"] + m["matched_use"]}),
                "manual_count": sum(1 for m in group_members if m["override"]),
                "members": sorted(
                    group_members,
                    key=lambda m: (m["is_copy"], m["identity_class"] != "channel", m["author_display"], m["video_id"]),
                ),
            })
        groups.sort(key=lambda g: (-g["expressers"], -g["evidence_count"], g["product"], g["use"]))
        return {
            "scout_id": scout_id,
            "scout_name": scout.get("name") or scout_id,
            "data_class": data_class,
            "decision": decision,
            "decision_label": value_screen.DECISION_LABELS[decision],
            "generated_at": now or now_iso(),
            "lexicon": lexicon,
            "lexicon_version": int(lexicon.get("version") or 0),
            "lexicon_empty": not any(lexicon.get(f) for f in FACETS),
            "runs_covered": [r["run_id"] for r in runs],
            "override_count": len(overrides),
            "copies": copied_count,
            "override_applied": sum(1 for m in members if m["override"]),
            "duplicates": duplicates,
            "excluded": {"by_decision": skipped_decision, "other_data_class": skipped_class,
                         "archived": skipped_archived, "access": excluded_access},
            "groups": groups,
            "totals": {
                "evidence": len(members),
                "videos": len({m["video_id"] for m in members}),
                "video_channels": len({m["video_channel"] for m in members}),
                "expressers": len({m["identity_key"] for m in members if not m["is_copy"] and m["identity_class"] == "channel"}),
                "name_only": len({m["identity_key"] for m in members if not m["is_copy"] and m["identity_class"] == "name"}),
                "copies": copied_count,
                "unknown_identity": sum(1 for m in members if m["identity_class"] == UNKNOWN_IDENTITY),
                "groups": len(groups),
                "spec_conflicts": sum(1 for g in groups if g["spec_conflict"]),
            },
            "funnel_untouched": True,
        }

    def _visible_member(self, scout_id: str, data_class: str, evidence_key_value: str, *, now=None) -> dict:
        """按 Scout、数据类别与证据键定位当前可见的证据；不可见（撤权、过期、回放模式、不存在）即拒绝。

        页面可按结论切换视图，证据在任一结论视图里可见即可操作；只按默认视图找会把「待补证」「排除」
        里的证据误判为不可见。
        """

        if data_class not in DATA_CLASSES:
            raise AggregateError("数据类别取值无效")
        self._scout(scout_id)
        member = None
        for decision in value_screen.DECISIONS:
            view = self.aggregate(scout_id, data_class=data_class, decision=decision, now=now)
            member = next((m for g in view["groups"] for m in g["members"] if m["evidence_key"] == evidence_key_value), None)
            if member is not None:
                break
        if member is None:
            raise AggregateError("该证据不在当前 Scout、当前数据类别的聚合结果中（可能已撤权、过期、不存在或处于回放模式）")
        return member

    def split(self, scout_id: str, evidence_key_value: str, *, group_label: str, reason: str, by: str,
              data_class: str = "operational", now: str | None = None) -> dict:
        """人工拆分/改组：把一条证据移到指定产品组，记录理由；按 Scout、数据类别、证据键隔离保存。"""

        member = self._visible_member(scout_id, data_class, evidence_key_value, now=now)
        label = str(group_label or "").strip()
        if not label or len(label) > MAX_LABEL_LENGTH:
            raise AggregateError(f"请填写 1–{MAX_LABEL_LENGTH} 字符的目标组名称")
        reason = str(reason or "").strip()
        if not reason:
            raise AggregateError("拆分或改组必须填写理由")
        operator = str(by or "").strip()
        if not operator:
            raise AggregateError("请填写操作人")
        self.store.set_override(
            evidence_key=evidence_key_value, scout_id=scout_id, data_class=data_class, group_label=label,
            reason=reason[:MAX_REASON_LENGTH], by=operator, auto_label=member["auto_product"], at=now or now_iso(),
        )
        return self.aggregate(scout_id, data_class=data_class, now=now)

    def restore(self, scout_id: str, evidence_key_value: str, *, data_class: str = "operational",
                now: str | None = None) -> dict:
        """撤销人工改组：只删当前 Scout、当前数据类别下的记录，且证据须当前可见。"""

        member = self._visible_member(scout_id, data_class, evidence_key_value, now=now)
        if not member.get("override"):
            raise AggregateError("该证据在当前 Scout、当前数据类别下没有人工改组记录")
        self.store.clear_override(scout_id, data_class, evidence_key_value)
        return self.aggregate(scout_id, data_class=data_class, now=now)

    def save_lexicon(self, scout_id: str, product_text: str, use_text: str, *, by: str, now: str | None = None) -> dict:
        self._scout(scout_id)
        product = parse_lexicon_text(product_text)
        use = parse_lexicon_text(use_text)
        if not product and not use:
            raise AggregateError("产品词表与用途词表至少填写一项")
        self.store.save_lexicon(scout_id, product, use, by=str(by or "").strip() or "运营", at=now or now_iso())
        return self.store.get_lexicon(scout_id)
