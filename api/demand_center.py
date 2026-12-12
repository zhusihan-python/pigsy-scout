"""需求线索商机行（I4 采购线）：demand_* 表（旧需求工作台读模型）在商机中心的只读投影与内部核查写入。

I4 桌面走查的设计处理：采购行依托现有需求线索读模型直接打开与博主线同一布局的详情，
保留原实体类型（demand_lead）与稳定引用（batch_id + lead_id 的 sha256 派生 id，前缀 dmd-）。
不重新入池、不启用旧服务、不改变漏斗分母：商机统计仍只覆盖工作台条目，需求线索的批次状态、
买家确认与通过验证仍按 demand_pilot 的同一口径从回执表复算，这里只读，不写任何业务表。

id 派生与 wbop- 同构；同一清单重复导入库内仍是一行，列表与详情读同一份数据。响应不输出本机
绝对路径（清单文件只给文件名与 sha256）。核查记录见 verification_notes：写入只增
admin_verification_notes，不触碰 demand_receipts、validation_*、状态字段与任何指标口径。

运营读取保护：本模块自带连接直读，不经 list_states，所以在取数处调核心的 demand_pilot.guard_operational_read。
核心判定本库是模拟需求库或含旧合成报价样例时，列表、详情与核查写入一律拒绝（固定文案的契约错误）；
普通旧库与空库放行，读数不变。
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from pigsy_scout import demand_evidence, demand_pilot, demand_reposts, opportunity_identity

from . import admin
from .admin import AdminError
from .business_materials import BusinessMaterialView
from .record_links import NOTICE, NOTICE_REASON, RelatedRecord
from .verification_notes import NoteSaveResult, VerificationNote, VerificationNotes

DataClass = Literal["operational"]
ENTITY_TYPE = "demand_lead"
ID_PREFIX = opportunity_identity.DEMAND_LEAD_PREFIX
DIRECTION_LABELS = demand_pilot.DIRECTION_LABELS
# 核心拒绝运营读取时的契约错误。与 replay_only 同为 403：本库不是运营读数的来源
BLOCKED_CODE = "demand_leads_not_operational"
BLOCKED_MESSAGE = "本工作台的需求线索是模拟数据或含旧合成报价样例，不作为运营读数：不列出、不计入，核查记录也不写入"


def entity_id(batch_id: str, lead_id: str) -> str:
    """稳定引用：批次 + 线索 id 的 sha256 派生（与 wbop- 同构，推导见 pigsy_scout.opportunity_identity）。
    原 id 仍在响应里保留。"""

    return opportunity_identity.demand_lead_id(batch_id, lead_id, prefix=ID_PREFIX)


class DemandLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(description="链接用途，如「原公告页（浏览器打开）」")
    url: str


class DemandEvidenceRow(BaseModel):
    """供应渠道证据行：公开页面观察或索引快照，不构成买家确认。"""

    model_config = ConfigDict(extra="forbid")

    part: str
    channel: str
    basis: str
    observed_at: str
    observation: str
    url: str


class DemandReceiptRow(BaseModel):
    """我方外发回执：不是买家回复，不计确认或通过验证。买家来向记录原样列出并标方向。"""

    model_config = ConfigDict(extra="forbid")

    receipt_id: str
    direction: str
    direction_label: str
    recipient_role: str
    recipient: str
    sent_at: str
    sender: str
    url: str
    body: str
    result: str | None


class DemandLeadItem(BaseModel):
    """商机中心采购线的一行：业务标题、来源与当前核查问题（下一步）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    entity_type: Literal["demand_lead"]
    batch_id: str
    lead_id: str
    title: str
    status: str = Field(description="线索自身的状态（manual / contacted_poster / contacted_relay），不映射商机状态枚举")
    status_label: str
    path_type: Literal["procurement"]
    data_class: DataClass
    first_discovered_at: str
    imported_at: str
    source_site: str = Field(description="原始发布平台的站点域名，取自原帖链接")
    publisher: str | None = Field(description="发布者；清单没有记录时为 null（界面显示未知）")
    next_step: str = Field(description="当前核查问题：批次清单记录的下一项确认")
    post_url: str = Field(description="原文链接（去重键所在地址）")
    evidence_count: int
    buyer_confirmed: bool
    validated: bool
    matured: bool
    observation_end_utc: str
    notes_count: int
    material: BusinessMaterialView | None = Field(
        default=None,
        description="可信业务资料（I4 复验）：业务标题、平台与发布者、人读原文、已知事实与当前核查问题，"
                    "按业务键（批次/线索 id）关联；未装载时为 null，界面按记录原字段展示")


class DemandLeadDetail(DemandLeadItem):
    """详情与列表读取同一个当前核查问题。依据 = 记录摘要 + 供应渠道证据；缺失字段保留为 null。"""

    model_config = ConfigDict(extra="forbid")

    related_records: list[RelatedRecord] = Field(default_factory=list)
    judgment: str = Field(description="当前判断：由状态、联系、买家确认与观察期组成的事实句，不推断个案结论")
    summary: str = Field(description="入池记录的原文摘要")
    posted_at: str
    post_key: str = Field(description="「来源站点 + 原帖」去重键")
    parts: list[dict]
    links: list[DemandLink] = Field(description="带用途的相关链接（原文与入口）")
    evidence: list[DemandEvidenceRow]
    receipts: list[DemandReceiptRow]
    contact: str | None
    payer_known: Literal[False] = Field(description="付款方未知：导入不建询价任务，不做粗排 / 精排")
    trace: dict = Field(description="追溯信息：批次、清单指纹、导入时间等按实际可用字段")
    notes: list[VerificationNote] = Field(description="内部核查记录，最新在前；与博主线同一存储")


class DemandLeadsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[DemandLeadItem]
    total: int


class DemandNoteSaveResult(NoteSaveResult):
    """保存核查记录的结果：记录 + 重放标记 + 刷新后的线索详情（保存后可回读）。"""

    model_config = ConfigDict(extra="forbid")

    lead: DemandLeadDetail


def _connect(db_path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(Path(db_path).resolve()), timeout=30.0)
    conn.row_factory = sqlite3.Row
    return conn


def _host_of(url: str) -> str:
    from urllib.parse import urlsplit

    try:
        host = urlsplit(url).netloc.rsplit("@", 1)[-1].split(":", 1)[0]
    except ValueError:
        return ""
    return host.lower()


def _guard_operational(conn: sqlite3.Connection) -> None:
    """运营读取保护。判定在核心（模拟需求库、含旧合成报价样例的库拒绝，普通旧库与空库放行），这里只接。
    核心的异常原文可能带本机路径和批次内容，不进响应：一律换成固定文案的契约错误。"""

    try:
        demand_pilot.guard_operational_read(conn)
    except demand_pilot.DemandPilotError as exc:
        raise AdminError(403, BLOCKED_CODE, BLOCKED_MESSAGE) from exc


def _visible_receipts(receipts, events, as_of: datetime) -> list[dict]:
    """逐条沿用核心可见性，避免同一线索已有确认时顺带显示另一笔未到时的回执。"""
    visible = []
    for receipt in receipts:
        if receipt["direction"] in ("buyer_confirmation", "buyer_advance"):
            flags = demand_evidence.lead_flags([receipt], events, as_of=as_of)[receipt["lead_id"]]
            if not (flags["confirmed"] or flags["advanced"]):
                continue
        visible.append(receipt)
    return visible


class DemandCenter:
    """一个工作台库的需求线索投影：列表、详情与内部核查写入（只写核查记录表）。"""

    def __init__(self, db_path, notes: VerificationNotes, materials=None) -> None:
        self.db_path = db_path
        self.notes = notes
        # 可信业务资料（I4 复验）：组合根注入 BusinessMaterials；未注入或未装载时按原字段展示
        self.materials = materials
        self.notice_matches = None

    # ------------------------------------------------------------ 读取

    def _rows(self, snap=None) -> list[dict]:
        """全部批次 × 线索，按导入顺序。库没有需求线索表（从未导入）时为空。
        列表、详情与核查写入都从这里取数：运营读取保护只在这一处判一次，先判后读。"""

        with contextlib.closing(_connect(self.db_path)) as conn:
            conn.execute("BEGIN")
            _guard_operational(conn)
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'demand_leads'").fetchone():
                return []
            as_of = datetime.now(timezone.utc)
            rows = []
            for batch in conn.execute("SELECT * FROM demand_batches ORDER BY rowid"):
                boundary = demand_pilot.maturity_boundary(batch["first_discovered_at"])
                matured = as_of >= boundary
                events = demand_evidence.lead_events(conn, batch["batch_id"])
                for lead in conn.execute(
                        "SELECT lead_id, data_json FROM demand_leads WHERE batch_id = ? ORDER BY rowid",
                        (batch["batch_id"],)):
                    data = json.loads(lead["data_json"])
                    receipts = [dict(r) for r in conn.execute(
                        "SELECT * FROM demand_receipts WHERE batch_id = ? AND lead_id = ? ORDER BY sent_at",
                        (batch["batch_id"], lead["lead_id"]))]
                    receipts = _visible_receipts(receipts, events, as_of)
                    evidence = conn.execute(
                        "SELECT count(*) FROM demand_evidence WHERE batch_id = ? AND lead_id = ?",
                        (batch["batch_id"], lead["lead_id"])).fetchone()[0]
                    rows.append({"batch": dict(batch), "lead": data, "receipts": receipts,
                                 "evidence_count": int(evidence), "matured": matured,
                                 "observation_end_utc": boundary.astimezone(timezone.utc)
                                 .strftime("%Y-%m-%dT%H:%M:%SZ")})
            links = demand_reposts.active_links(conn, as_of=as_of)
            grouped = {}
            for batch_id in {link["original_batch_id"] for link in links.values()}:
                evidence_rows = []
                _, receipts, events, _ = demand_reposts.grouped_batch(conn, batch_id, links, evidence_rows=evidence_rows)
                grouped[batch_id] = _visible_receipts(receipts, events, as_of), evidence_rows
        by_key = {}
        for row in rows:
            key = row["batch"]["batch_id"], row["lead"]["lead_id"]
            by_key[key] = row
            row.update(members=[key], related_records=[], hidden=False)
        for key, link in links.items():
            owner = demand_reposts.target(link)
            if key not in by_key or owner not in by_key:
                continue
            child, original = by_key[key], by_key[owner]
            child["hidden"] = True
            original["members"].append(key)
            for source, dest, kind in ((key, owner, "original"), (owner, key, "repost")):
                by_key[source]["related_records"].append({
                    "kind": kind, "id": entity_id(*dest), "title": admin.sanitize(by_key[dest]["lead"]["title"]),
                    "reason": admin.sanitize(link["reason"])})
        for row in rows:
            if len(row["members"]) > 1:
                batch_id, lead_id = row["members"][0]
                receipts, evidence_rows = grouped[batch_id]
                row["receipts"] = sorted((r for r in receipts if r["lead_id"] == lead_id), key=lambda r: r["sent_at"])
                row["evidence"] = [ev for ev in evidence_rows if ev["lead_id"] == lead_id]
                row["evidence_count"] = len(row["evidence"])
        if self.notice_matches:
            candidates = {}
            for row in rows:
                url = row["lead"]["post_url"]
                if not row["hidden"] and NOTICE.fullmatch(url):
                    candidates.setdefault(url, []).append(row)
            for url, record in self.notice_matches(set(candidates), snap).items():
                if len(candidates[url]) == 1:
                    row = candidates[url][0]
                    row["related_records"].append(record)
                    row["hidden"] = True
        return rows

    def for_opportunity(self, current: str, snap) -> list[dict]:
        """主商机只提供原需求入口，不挪用需求的回执、核查或统计。"""
        try:
            rows = self._rows(snap)
        except AdminError as exc:
            if exc.code != BLOCKED_CODE:
                raise
            return []
        except (sqlite3.Error, OSError, ValueError, KeyError):
            return []
        return [{"kind": "demand", "id": entity_id(*row["members"][0]),
                 "title": admin.sanitize(row["lead"]["title"]), "reason": NOTICE_REASON}
                for row in rows if any(ref["id"] == current for ref in row["related_records"])]

    def _notes(self, row: dict) -> list[dict]:
        notes = [note for key in row["members"] for note in self.notes.list(entity_id(*key))]
        return sorted(notes, key=lambda note: note["recorded_at"], reverse=True)

    def _item(self, row: dict) -> dict:
        batch, lead = row["batch"], row["lead"]
        return {
            "id": entity_id(batch["batch_id"], lead["lead_id"]),
            "entity_type": ENTITY_TYPE,
            "batch_id": batch["batch_id"], "lead_id": lead["lead_id"],
            "title": admin.sanitize(lead["title"]),
            "status": lead["status"], "status_label": demand_pilot.STATUS_LABELS.get(lead["status"], lead["status"]),
            "path_type": "procurement", "data_class": "operational",
            "first_discovered_at": batch["first_discovered_at"], "imported_at": batch["imported_at"],
            "source_site": _host_of(lead["post_url"]),
            "publisher": admin.sanitize(lead["author"]) if lead.get("author") else None,
            "next_step": admin.sanitize(lead["next_check"]),
            "post_url": lead["post_url"],
            "evidence_count": row["evidence_count"],
            "buyer_confirmed": any(r["direction"] == "buyer_confirmation" for r in row["receipts"]),
            "validated": any(r["direction"] == "buyer_advance" for r in row["receipts"]),
            "matured": row["matured"], "observation_end_utc": row["observation_end_utc"],
            "notes_count": len(self._notes(row)),
            "material": (self.materials.get("demand_lead", f'{batch["batch_id"]}/{lead["lead_id"]}')
                         if self.materials is not None else None),
        }

    def list(self) -> dict:
        rows = self._rows()
        items = [admin.sanitize_config_output(self._item(row)) for row in rows if not row["hidden"]]
        return {"items": items, "total": len(items)}

    def _find(self, wanted: str) -> dict:
        for row in self._rows():
            if entity_id(row["batch"]["batch_id"], row["lead"]["lead_id"]) == wanted:
                return row
        raise AdminError(404, "not_found", "需求线索不存在，或不属于本工作台")

    def detail(self, wanted: str) -> dict:
        row = self._find(wanted)
        batch, lead, receipts = row["batch"], row["lead"], row["receipts"]
        outbound = sum(1 for r in receipts if r["direction"] == "outbound")
        confirmed = next((r for r in receipts if r["direction"] == "buyer_confirmation"), None)
        advanced = next((r for r in receipts if r["direction"] == "buyer_advance"), None)
        status_text = demand_pilot.STATUS_LABELS.get(lead["status"], lead["status"])
        contact_text = "尚未外发联系" if outbound == 0 else f"已外发联系 {outbound} 次（回执见下，不是买家回复）"
        if confirmed is not None:
            confirm_text = "已取得买家来向确认"
        elif advanced is not None:
            confirm_text = "已记录买家推进"
        else:
            confirm_text = "买家确认 0：付款人未知，账号对话与渠道供货都不构成确认"
        period_text = ("观察期已满（至 " + row["observation_end_utc"] + "）" if row["matured"]
                       else "观察期未满（至 " + row["observation_end_utc"] + "），不给确认率")
        judgment = f"状态「{status_text}」；{contact_text}；{confirm_text}；{period_text}。"
        manifest = Path(batch["file_path"]).name
        evidence = row["evidence"] if "evidence" in row else self._evidence_rows(batch["batch_id"], lead["lead_id"])
        item = self._item(row)
        return admin.sanitize_config_output({
            **item,
            "judgment": judgment,
            "summary": admin.sanitize(lead["post_summary"]),
            "posted_at": lead["posted_at"],
            "post_key": lead["post_key"],
            "parts": lead["parts"],
            "links": [{"label": admin.sanitize(link["label"]), "url": link["url"]}
                      for link in lead.get("related_urls", [])],
            "evidence": [{"part": ev["part"], "channel": admin.sanitize(ev["channel"]), "basis": ev["basis"],
                          "observed_at": ev["observed_at"], "observation": admin.sanitize(ev["observation"]),
                          "url": ev["url"]}
                         for ev in evidence],
            "receipts": [{"receipt_id": r["receipt_id"], "direction": r["direction"],
                          "direction_label": DIRECTION_LABELS.get(r["direction"], r["direction"]),
                          "recipient_role": demand_pilot.RECIPIENT_ROLE_LABELS.get(r["recipient_role"], r["recipient_role"]),
                          "recipient": r["recipient"], "sent_at": r["sent_at"], "sender": r["sender"],
                          "url": r["url"], "body": admin.sanitize(r["body"]),
                          "result": admin.sanitize(r["result"]) or None} for r in receipts],
            "contact": admin.sanitize(lead["contact"]) if lead.get("contact") is not None else None,
            "payer_known": False,
            "trace": {
                "batch_id": batch["batch_id"], "lead_id": lead["lead_id"],
                "record_source": batch["record_source"],
                "first_discovered_at": batch["first_discovered_at"],
                "observation_end_utc": row["observation_end_utc"],
                "quote_deadline_hours": batch["quote_deadline_hours"],
                "manifest_file": manifest, "manifest_sha256": batch["file_sha256"],
                "data_class": batch["data_class"], "imported_at": batch["imported_at"],
                "scout": None, "run": None,  # 需求线索经文件导入，不经 Scout 运行；字段保留说明缺失
            },
            "notes": self._notes(row),
            "related_records": row["related_records"],
        })

    def _evidence_rows(self, batch_id: str, lead_id: str) -> list[dict]:
        with contextlib.closing(_connect(self.db_path)) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'demand_evidence'").fetchone():
                return []
            return [dict(r) for r in conn.execute(
                "SELECT * FROM demand_evidence WHERE batch_id = ? AND lead_id = ? ORDER BY evidence_no",
                (batch_id, lead_id))]

    # ------------------------------------------------------------ 写入：只写核查记录

    def save_note(self, wanted: str, payload: dict, *, digest: str, recorded_at: str) -> dict:
        """保存一条内部核查记录。线索必须存在（404）；写入只增 admin_verification_notes 一行。"""

        self._find(wanted)  # 不存在的线索 404，且不做任何准备
        result = self.notes.append(ENTITY_TYPE, wanted, payload, digest=digest, recorded_at=recorded_at)
        return {**result, "lead": self.detail(wanted)}
