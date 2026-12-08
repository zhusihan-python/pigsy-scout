"""UI 2.0 资源中心的供应商档案（M6-A）。

供应商、联系记录与报价关联都保存在 M4 同一管理工作台内，各自有稳定 ID；只经显式管理配置开放，
沿用管理前缀的写保护（Host、同源、CSRF、JSON）、BEGIN IMMEDIATE 事务、版本冲突（409）与幂等键。

边界：
- 联系记录只是人工登记：不写验证事件，不计入两项业务指标，也不把供应商联系算作商机的「已联系」。
- 报价关联只引用当前工作台里已有的 M5 报价事件（按商机、任务、事件、数据类别与供应方写法核对），
  不新建、不修改验证事件；一条报价事件最多关联一家供应商（重复计数防护）。
- 身份只增不减：改名时旧名自动保留为别名；名称与别名在全库唯一，绝不按名称自动合并两家供应商。
- 错误文案不回显请求里的自由输入（名称、别名、报价上的供应方写法、幂等键），只带错误码说明与内部 ID；
  日志不记录请求内容。响应沿用管理接口的路径脱敏。
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import admin
from .admin import AdminError

SupplierSort = Literal["name", "updated_at", "created_at"]
SortOrder = Literal["asc", "desc"]
ContactMethod = Literal["email", "phone", "chat", "meeting", "other"]
WriteKind = Literal["create", "edit", "contact", "quote_link"]

CONTACT_METHOD_LABELS = {"email": "邮件", "phone": "电话", "chat": "即时通讯 / 站内信", "meeting": "会面",
                         "other": "其他"}

KEY_DOC = ("幂等标识：同一键只执行一次，重放返回原写入记录（replayed=true）；同键不同内容返回 409。"
           "一次新的意图必须换键")
VERSION_DOC = ("提交方读到的供应商版本（详情的 version，从未改过为 1）；与当前版本不一致返回 409 "
               "version_conflict，请重新读取详情后再操作")
OPERATOR_DOC = "操作人"


# ---------------------------------------------------------------- 契约模型（资源）


class AdminSupplier(BaseModel):
    """供应商摘要（列表项）。"""

    model_config = ConfigDict(extra="forbid")

    supplier_id: str = Field(description="稳定 ID，以 sup- 开头；改名与重启都不变")
    name: str = Field(description="现名")
    category: str | None
    region: str | None
    contact_person: str | None
    contact_method: str | None = Field(description="联系方式；只出现在管理接口的响应里")
    version: int = Field(description="当前版本：每次写入（编辑、联系记录、报价关联）加 1")
    created_at: str
    updated_at: str
    contact_count: int = Field(description="联系记录总数")
    quote_count: int = Field(description="已关联的报价事件数")


class AdminSupplierRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supplier_id: str
    name: str


class AdminSupplierContact(BaseModel):
    """一条人工登记的联系记录；不计入任何业务指标。"""

    model_config = ConfigDict(extra="forbid")

    contact_id: str = Field(description="稳定 ID，以 sct- 开头")
    at: str = Field(description="联系发生时刻，UTC")
    method: ContactMethod
    method_label: str
    contact_person: str | None = Field(description="本次联系的对方联系人；未填时沿用档案联系人")
    result: str
    evidence_ref: str | None = Field(description="证据出处；没有就为 null")
    opportunity_id: str | None = Field(description="关联的商机；未关联为 null")
    opportunity_title: str | None = Field(description="关联时留存的商机标题；以 M5 详情为现行值")
    path_type: str | None
    note: str | None
    recorded_at: str
    recorded_by: str


class AdminSupplierQuote(BaseModel):
    """一条已关联的 M5 报价事件。报价内容取自事件本身，事件上没有的值保留为 null。"""

    model_config = ConfigDict(extra="forbid")

    link_id: str = Field(description="关联记录的稳定 ID，以 slk- 开头")
    opportunity_id: str = Field(description="报价所在的商机（M5 商机中心）")
    opportunity_title: str = Field(description="关联时留存的商机标题；以 M5 详情为现行值")
    path_type: str = Field(description="procurement 路径 A / creator 路径 B")
    task_id: int = Field(description="报价所属的验证任务")
    event_id: str = Field(description="M5 报价事件的 event_id")
    recorded_supplier: str = Field(description="报价事件上登记的供应方写法（历史身份，原样保留）")
    spec: str
    quantity: float | None = Field(description="固定数量；报价给的是区间时为 null")
    quantity_low: float | None
    quantity_high: float | None
    unit_price: float | None
    currency: str | None
    delivery_terms: str | None
    moq: float | None
    valid_until: str | None = Field(description="报价有效期；未给为 null")
    evidence_ref: str
    quoted_at: str = Field(description="报价发生时刻，UTC")
    note: str | None
    linked_at: str = Field(description="关联登记时刻")
    linked_by: str


class AdminSupplierDetail(AdminSupplier):
    model_config = ConfigDict(extra="forbid")

    notes: str | None
    also_known_as: list[str] = Field(description="别名与曾用名：报价上的供应方写法与现名或其中一项一致才能关联；只增不减")
    contacts: list[AdminSupplierContact] = Field(description="最近 50 条联系记录，新在前")
    quotes: list[AdminSupplierQuote] = Field(description="最近 50 条已关联报价，新在前")


class AdminSuppliersData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AdminSupplier]
    total: int = Field(description="全部命中项数，不受分页影响")
    page: int
    page_size: int
    q: str | None
    sort: SupplierSort
    order: SortOrder


class AdminSupplierWrite(BaseModel):
    """一次写入的登记记录；replayed 为 true 表示这次请求是幂等重放，没有再次执行。"""

    model_config = ConfigDict(extra="forbid")

    record_id: str
    kind: WriteKind
    supplier_id: str
    target_id: str | None = Field(description="联系记录或报价关联的 ID；建档与编辑为 null")
    operator: str
    recorded_at: str
    replayed: bool


class AdminSupplierWriteResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    write: AdminSupplierWrite
    supplier: AdminSupplierDetail = Field(description="写入后的档案详情（含新 version）")
    similar: list[AdminSupplierRef] = Field(description="名称相似的其他供应商（至多 10 家）：只是提示，不会自动合并或阻止")


# ---------------------------------------------------------------- 契约模型（写入请求）


class SupplierProfile(BaseModel):
    """档案的六个可编辑字段。编辑时整体替换：可空字段给 null 即清空；请求体多余字段一律 422。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200,
                      description="供应商名称（现名）。规范化（全半角归一、去首尾空白、不区分大小写）后不得与已有供应商的现名或别名相同")
    category: str | None = Field(max_length=100, description="品类")
    region: str | None = Field(max_length=100, description="地区")
    contact_person: str | None = Field(max_length=100, description="联系人")
    contact_method: str | None = Field(max_length=200, description="联系方式；不会进入日志与错误文案")
    notes: str | None = Field(max_length=2000, description="备注")


class SupplierCreateBody(SupplierProfile):
    idempotency_key: str = Field(min_length=1, max_length=128, description=KEY_DOC)
    operator: str = Field(min_length=1, max_length=100, description=OPERATOR_DOC)


class SupplierEditBody(SupplierProfile):
    expected_version: int = Field(ge=1, description=VERSION_DOC)
    idempotency_key: str = Field(min_length=1, max_length=128, description=KEY_DOC)
    operator: str = Field(min_length=1, max_length=100, description=OPERATOR_DOC)
    add_also_known_as: list[Annotated[str, Field(min_length=1, max_length=200)]] | None = Field(
        default=None, max_length=20,
        description="要追加的别名（报价单等材料上的其他写法）。只增不减；规范化后不得是别家供应商的现名或别名")


class SupplierContactBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1, description=VERSION_DOC)
    idempotency_key: str = Field(min_length=1, max_length=128, description=KEY_DOC)
    operator: str = Field(min_length=1, max_length=100, description=OPERATOR_DOC)
    at: str | None = Field(default=None, max_length=40,
                           description="联系发生时刻，带时区的 ISO 8601；缺省为提交时刻。晚于提交时刻返回 422 future_contact_time")
    method: ContactMethod = Field(description="联系方式：email 邮件 / phone 电话 / chat 即时通讯或站内信 / meeting 会面 / other 其他")
    contact_person: str | None = Field(default=None, max_length=100, description="本次联系的对方联系人；缺省沿用档案联系人")
    result: str = Field(min_length=1, max_length=1000, description="联系结果")
    evidence_ref: str | None = Field(default=None, max_length=500,
                                      description="证据出处：邮件、聊天记录、通话记录等可追溯的引用；没有就留空")
    opportunity_id: str | None = Field(default=None, max_length=64,
                                        description="关联的已有商机（可选）；须是当前工作台的商机，否则 404")
    note: str | None = Field(default=None, max_length=1000)


class SupplierQuoteLinkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1, description=VERSION_DOC)
    idempotency_key: str = Field(min_length=1, max_length=128, description=KEY_DOC)
    operator: str = Field(min_length=1, max_length=100, description=OPERATOR_DOC)
    opportunity_id: str = Field(min_length=1, max_length=64, description="报价所在的商机 id（M5 商机中心的 id）")
    task_id: int = Field(ge=1, description="报价所属的验证任务：M5 详情 timeline 里该报价条目的 task_id")
    event_id: str = Field(min_length=1, max_length=64,
                          description="M5 报价事件的 event_id：M5 详情 timeline 里 event_type 为 quote 的条目")


# ---------------------------------------------------------------- 实现


class _Replay(Exception):
    """事务内发现同键记录已存在（并发或先到的请求已提交）：交回重放路径，不执行。"""

    def __init__(self, row: dict) -> None:
        super().__init__("replay")
        self.row = row


def _name_key(text: str) -> str:
    """身份比对键：全半角归一（NFKC）、去首尾空白、连续空白合一、不区分大小写。只用于比对与排序，显示名不动。"""

    return " ".join(unicodedata.normalize("NFKC", str(text or "")).split()).casefold()


def _similar(a: str, b: str) -> bool:
    """名称相似的提示规则：规范化后一方包含另一方（较短一方至少 2 个字符），或前 4 个字符相同。"""

    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    return (len(short) >= 2 and short in long) or (len(a) >= 4 and len(b) >= 4 and a[:4] == b[:4])


def _has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _num(value) -> float | None:
    return None if value is None else float(value)


class SupplierCenter:
    """一个管理工作台的供应商档案：列表、详情与三类写入。"""

    ID_PREFIX = "sup-"
    EMBED_LIMIT = 50
    SIMILAR_LIMIT = 10
    SCHEMA = (
        "CREATE TABLE IF NOT EXISTS admin_suppliers ("
        "supplier_id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL, category TEXT, region TEXT,"
        "contact_person TEXT, contact_method TEXT, notes TEXT, version INTEGER NOT NULL,"
        "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, created_by TEXT NOT NULL, updated_by TEXT NOT NULL)",
        # 全部身份写法（现名 current 与别名 alias）各归一家：name_key 全库唯一，两家供应商不能共用一个写法
        "CREATE TABLE IF NOT EXISTS admin_supplier_names ("
        "supplier_id TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('current', 'alias')), name TEXT NOT NULL,"
        "name_key TEXT NOT NULL, added_at TEXT NOT NULL, PRIMARY KEY (supplier_id, name_key))",
        "CREATE UNIQUE INDEX IF NOT EXISTS admin_supplier_names_one_owner ON admin_supplier_names (name_key)",
        "CREATE TABLE IF NOT EXISTS admin_supplier_contacts ("
        "contact_id TEXT PRIMARY KEY, supplier_id TEXT NOT NULL, at TEXT NOT NULL, method TEXT NOT NULL,"
        "contact_person TEXT, result TEXT NOT NULL, evidence_ref TEXT, opportunity_id TEXT, opportunity_title TEXT,"
        "path_type TEXT, note TEXT, recorded_at TEXT NOT NULL, recorded_by TEXT NOT NULL)",
        "CREATE INDEX IF NOT EXISTS admin_supplier_contacts_by_supplier"
        " ON admin_supplier_contacts (supplier_id, at, contact_id)",
        # 一条报价事件最多一行：重复关联在库层就被挡住，不会重复计数
        "CREATE TABLE IF NOT EXISTS admin_supplier_quote_links ("
        "link_id TEXT PRIMARY KEY, supplier_id TEXT NOT NULL, opportunity_id TEXT NOT NULL, opportunity_title TEXT,"
        "path_type TEXT, task_id INTEGER NOT NULL, event_id TEXT NOT NULL, quoted_at TEXT NOT NULL,"
        "recorded_at TEXT NOT NULL, recorded_by TEXT NOT NULL, UNIQUE (task_id, event_id))",
        "CREATE INDEX IF NOT EXISTS admin_supplier_quote_links_by_supplier"
        " ON admin_supplier_quote_links (supplier_id, quoted_at, link_id)",
        "CREATE TABLE IF NOT EXISTS admin_supplier_writes ("
        "scope TEXT NOT NULL, idem_key TEXT NOT NULL, digest TEXT NOT NULL, supplier_id TEXT NOT NULL, kind TEXT NOT NULL,"
        "record_id TEXT NOT NULL, target_id TEXT, operator TEXT NOT NULL, recorded_at TEXT NOT NULL,"
        "result_json TEXT NOT NULL, PRIMARY KEY (scope, idem_key))",
    )

    def __init__(self, wb, center):
        self.wb = wb
        self.center = center
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            for statement in self.SCHEMA:
                conn.execute(statement)
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.wb.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _scope(supplier_id: str = "", suffix: str = "") -> str:
        return f"{admin.ADMIN_PREFIX}/suppliers{('/' + supplier_id) if supplier_id else ''}{('/' + suffix) if suffix else ''}"

    @staticmethod
    def _new_id(prefix: str) -> str:
        return prefix + uuid.uuid4().hex[:12]

    # ------------------------------------------------------------ 读取

    def list(self, *, q=None, page: int = 1, page_size: int = 20, sort: str = "name", order: str = "asc") -> dict:
        """关键词筛选后按主键稳定排序再分页：主排序字段相同时按 supplier_id 升序，越界页返回空列表。"""

        with contextlib.closing(self._connect()) as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM admin_suppliers")]
            aliases = self._alias_map(conn)
            counts = self._counts(conn)
        needle = q.strip().casefold() if q and q.strip() else None
        hits = []
        for row in rows:
            if needle is not None:
                # 联系方式不参与检索：它不该被写进 URL 查询串、浏览历史与代理日志
                haystack = " ".join([row["name"], *aliases.get(row["supplier_id"], []), row["category"] or "",
                                     row["region"] or "", row["contact_person"] or "", row["notes"] or ""]).casefold()
                if needle not in haystack:
                    continue
            hits.append((row, self._summary(row, counts)))
        # 先按 supplier_id 升序，再按主键稳定排序：降序时并列项仍按 supplier_id 升序
        hits.sort(key=lambda hit: hit[0]["supplier_id"])
        hits.sort(key=lambda hit: hit[0]["name_key"] if sort == "name" else hit[0][sort], reverse=order == "desc")
        start = (page - 1) * page_size
        return admin.sanitize_config_output({
            "items": [item for _, item in hits[start:start + page_size]], "total": len(hits), "page": page,
            "page_size": page_size, "q": q, "sort": sort, "order": order})

    def detail(self, supplier_id: str) -> dict:
        with contextlib.closing(self._connect()) as conn:
            return self._detail_in(conn, self._supplier_in(conn, supplier_id))

    @staticmethod
    def _supplier_in(conn, supplier_id: str) -> dict:
        row = conn.execute("SELECT * FROM admin_suppliers WHERE supplier_id = ?", (supplier_id,)).fetchone()
        if row is None:
            raise AdminError(404, "not_found", "供应商不存在")
        return dict(row)

    @staticmethod
    def _summary(row: dict, counts: tuple[dict, dict]) -> dict:
        return {"supplier_id": row["supplier_id"], "name": row["name"], "category": row["category"],
                "region": row["region"], "contact_person": row["contact_person"],
                "contact_method": row["contact_method"], "version": row["version"], "created_at": row["created_at"],
                "updated_at": row["updated_at"], "contact_count": counts[0].get(row["supplier_id"], 0),
                "quote_count": counts[1].get(row["supplier_id"], 0)}

    @staticmethod
    def _counts(conn) -> tuple[dict, dict]:
        """各供应商的联系记录数与可读到的已关联报价数。"""

        contacts = {r["supplier_id"]: r["n"] for r in conn.execute(
            "SELECT supplier_id, COUNT(*) AS n FROM admin_supplier_contacts GROUP BY supplier_id")}
        if not _has_table(conn, "validation_events"):
            return contacts, {}
        quotes = {r["supplier_id"]: r["n"] for r in conn.execute(
            "SELECT l.supplier_id, COUNT(*) AS n FROM admin_supplier_quote_links l JOIN validation_events e"
            " ON e.task_id = l.task_id AND e.event_id = l.event_id GROUP BY l.supplier_id")}
        return contacts, quotes

    @staticmethod
    def _alias_map(conn) -> dict:
        out: dict = {}
        for row in conn.execute("SELECT supplier_id, name FROM admin_supplier_names WHERE kind = 'alias'"
                                " ORDER BY rowid"):
            out.setdefault(row["supplier_id"], []).append(row["name"])
        return out

    def _detail_in(self, conn, row: dict) -> dict:
        sid = row["supplier_id"]
        contacts = conn.execute(
            "SELECT * FROM admin_supplier_contacts WHERE supplier_id = ? ORDER BY at DESC, contact_id DESC LIMIT ?",
            (sid, self.EMBED_LIMIT)).fetchall()
        links = conn.execute(
            "SELECT l.*, e.payload FROM admin_supplier_quote_links l JOIN validation_events e"
            " ON e.task_id = l.task_id AND e.event_id = l.event_id WHERE l.supplier_id = ?"
            " ORDER BY l.quoted_at DESC, l.link_id DESC LIMIT ?", (sid, self.EMBED_LIMIT)).fetchall() \
            if _has_table(conn, "validation_events") else []
        return admin.sanitize_config_output({
            **self._summary(row, self._counts(conn)),  # 计数口径与列表同一函数
            "notes": row["notes"], "also_known_as": self._alias_map(conn).get(sid, []),
            "contacts": [self._contact_view(dict(c)) for c in contacts],
            "quotes": [self._quote_view(dict(link)) for link in links],
        })

    @staticmethod
    def _contact_view(row: dict) -> dict:
        return {"contact_id": row["contact_id"], "at": row["at"], "method": row["method"],
                "method_label": CONTACT_METHOD_LABELS[row["method"]], "contact_person": row["contact_person"],
                "result": row["result"], "evidence_ref": row["evidence_ref"],
                "opportunity_id": row["opportunity_id"], "opportunity_title": row["opportunity_title"],
                "path_type": row["path_type"], "note": row["note"], "recorded_at": row["recorded_at"],
                "recorded_by": row["recorded_by"]}

    @staticmethod
    def _quote_view(row: dict) -> dict:
        event = json.loads(row["payload"])
        return {"link_id": row["link_id"], "opportunity_id": row["opportunity_id"],
                "opportunity_title": row["opportunity_title"], "path_type": row["path_type"],
                "task_id": row["task_id"], "event_id": row["event_id"],
                "recorded_supplier": event["supplier"], "spec": event["spec"],
                "quantity": _num(event.get("quantity")), "quantity_low": _num(event.get("quantity_low")),
                "quantity_high": _num(event.get("quantity_high")), "unit_price": _num(event.get("unit_price")),
                "currency": event.get("currency"), "delivery_terms": event.get("delivery_terms"),
                "moq": _num(event.get("moq")), "valid_until": event.get("valid_until"),
                "evidence_ref": event["evidence_ref"], "quoted_at": event["at"], "note": event.get("note"),
                "linked_at": row["recorded_at"], "linked_by": row["recorded_by"]}

    def similar_to(self, supplier_id: str) -> list[dict]:
        """名称相似的其他供应商，按名称排序；只是提示，不做任何处理。"""

        with contextlib.closing(self._connect()) as conn:
            rows = [dict(r) for r in conn.execute("SELECT supplier_id, name, name_key FROM admin_suppliers")]
        mine = next((r["name_key"] for r in rows if r["supplier_id"] == supplier_id), None)
        hits = [r for r in rows if r["supplier_id"] != supplier_id and mine is not None
                and _similar(mine, r["name_key"])]
        hits.sort(key=lambda r: (r["name_key"], r["supplier_id"]))
        return [{"supplier_id": r["supplier_id"], "name": r["name"]} for r in hits[:self.SIMILAR_LIMIT]]

    # ------------------------------------------------------------ 写入：公共流程

    def _write(self, kind: str, scope: str, body: dict, digest: str, apply) -> dict:
        """幂等核对、业务校验与写入、登记记录在同一个 BEGIN IMMEDIATE 事务内；同键重放返回原记录。"""

        key = body["idempotency_key"]
        with contextlib.closing(self._connect()) as conn:
            prior = conn.execute("SELECT * FROM admin_supplier_writes WHERE scope = ? AND idem_key = ?",
                                 (scope, key)).fetchone()
        if prior is not None:
            return self._replay(dict(prior), digest)
        record = {"record_id": self._new_id("sw-"), "kind": kind, "operator": body["operator"]}
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                found = conn.execute("SELECT * FROM admin_supplier_writes WHERE scope = ? AND idem_key = ?",
                                     (scope, key)).fetchone()
                if found is not None:
                    raise _Replay(dict(found))
                record.update(apply(conn))
                record["recorded_at"] = admin.read_time()
                conn.execute(
                    "INSERT INTO admin_supplier_writes (scope, idem_key, digest, supplier_id, kind, record_id, "
                    "target_id, operator, recorded_at, result_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (scope, key, digest, record["supplier_id"], kind, record["record_id"], record["target_id"],
                     record["operator"], record["recorded_at"],
                     json.dumps(record, ensure_ascii=False, sort_keys=True)))
                conn.commit()
            except _Replay as replay:
                conn.rollback()
                return self._replay(replay.row, digest)
            except Exception:
                conn.rollback()  # 业务校验失败：不留登记记录，同键改正后可重试
                raise
        return self._result(record, replayed=False)

    def _replay(self, prior: dict, digest: str) -> dict:
        if prior["digest"] != digest:
            raise AdminError(409, "idempotency_payload_mismatch",
                             "该幂等键已绑定另一种请求内容：同一键只重放原请求，新的意图请换键提交")
        return self._result(json.loads(prior["result_json"]), replayed=True)

    def _result(self, record: dict, *, replayed: bool) -> dict:
        return admin.sanitize_config_output({
            "write": {**record, "replayed": replayed}, "supplier": self.detail(record["supplier_id"]),
            "similar": self.similar_to(record["supplier_id"])})

    @staticmethod
    def _check_version(row: dict, expected: int) -> None:
        if row["version"] != expected:
            raise AdminError(409, "version_conflict",
                             f"供应商已是版本 {row['version']}（提交基于 {expected}）：请重新读取详情后再操作")

    @staticmethod
    def _optional(value) -> str | None:
        return str(value).strip() or None if value is not None else None

    def _profile(self, body: dict) -> dict:
        name = str(body["name"] or "").strip()
        if not name:
            raise AdminError(422, "invalid_parameter", "name 不能全是空白")
        return {"name": name, "name_key": _name_key(name), "category": self._optional(body["category"]),
                "region": self._optional(body["region"]), "contact_person": self._optional(body["contact_person"]),
                "contact_method": self._optional(body["contact_method"]), "notes": self._optional(body["notes"])}

    @staticmethod
    def _bump(conn, row: dict, operator: str) -> None:
        conn.execute("UPDATE admin_suppliers SET version = ?, updated_at = ?, updated_by = ? WHERE supplier_id = ?",
                     (row["version"] + 1, admin.read_time(), operator, row["supplier_id"]))

    # ------------------------------------------------------------ 写入：建档与编辑

    def create(self, body: dict, *, digest: str) -> dict:
        def apply(conn) -> dict:
            profile = self._profile(body)
            owner = conn.execute("SELECT s.supplier_id FROM admin_supplier_names n JOIN admin_suppliers s"
                                 " ON s.supplier_id = n.supplier_id WHERE n.name_key = ?",
                                 (profile["name_key"],)).fetchone()
            if owner is not None:
                raise AdminError(409, "duplicate_supplier",
                                 f"已有规范化后名称相同的供应商（{owner['supplier_id']}）："
                                 "如确为另一家主体，请在名称上加以区分")
            supplier_id = self._new_id(self.ID_PREFIX)
            now = admin.read_time()
            conn.execute(
                "INSERT INTO admin_suppliers (supplier_id, name, name_key, category, region, contact_person,"
                "contact_method, notes, version, created_at, updated_at, created_by, updated_by)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)",
                (supplier_id, profile["name"], profile["name_key"], profile["category"], profile["region"],
                 profile["contact_person"], profile["contact_method"], profile["notes"], now, now,
                 body["operator"], body["operator"]))
            conn.execute("INSERT INTO admin_supplier_names (supplier_id, kind, name, name_key, added_at)"
                         " VALUES (?, 'current', ?, ?, ?)", (supplier_id, profile["name"], profile["name_key"], now))
            return {"supplier_id": supplier_id, "target_id": None}

        return self._write("create", self._scope(), body, digest, apply)

    def edit(self, supplier_id: str, body: dict, *, digest: str) -> dict:
        def apply(conn) -> dict:
            row = self._supplier_in(conn, supplier_id)
            self._check_version(row, body["expected_version"])
            profile = self._profile(body)
            self._rename_in(conn, row, profile)
            for position, alias in enumerate(body.get("add_also_known_as") or [], start=1):
                self._add_alias_in(conn, supplier_id, str(alias), position)
            conn.execute(
                "UPDATE admin_suppliers SET name = ?, name_key = ?, category = ?, region = ?, contact_person = ?,"
                " contact_method = ?, notes = ?, version = ?, updated_at = ?, updated_by = ? WHERE supplier_id = ?",
                (profile["name"], profile["name_key"], profile["category"], profile["region"],
                 profile["contact_person"], profile["contact_method"], profile["notes"], row["version"] + 1,
                 admin.read_time(), body["operator"], supplier_id))
            return {"supplier_id": supplier_id, "target_id": None}

        return self._write("edit", self._scope(supplier_id), body, digest, apply)

    def _rename_in(self, conn, row: dict, profile: dict) -> None:
        """改现名：旧名留在身份表里转为别名（曾用名，历史身份不丢）；新名已被别家占用则 409。"""

        sid, new_key = row["supplier_id"], profile["name_key"]
        if new_key == row["name_key"]:
            return
        mine = {r["name_key"]: r["kind"] for r in conn.execute(
            "SELECT name_key, kind FROM admin_supplier_names WHERE supplier_id = ?", (sid,))}
        if new_key not in mine:
            owner = conn.execute("SELECT s.supplier_id FROM admin_supplier_names n JOIN admin_suppliers s"
                                 " ON s.supplier_id = n.supplier_id WHERE n.name_key = ?", (new_key,)).fetchone()
            if owner is not None:
                raise AdminError(409, "name_taken",
                                 f"新名称已是另一家供应商（{owner['supplier_id']}）的现名或别名：请换一个名称")
            conn.execute("INSERT INTO admin_supplier_names (supplier_id, kind, name, name_key, added_at)"
                         " VALUES (?, 'current', ?, ?, ?)", (sid, profile["name"], new_key, admin.read_time()))
        else:
            conn.execute("UPDATE admin_supplier_names SET kind = 'current', name = ? WHERE supplier_id = ?"
                         " AND name_key = ?", (profile["name"], sid, new_key))
        conn.execute("UPDATE admin_supplier_names SET kind = 'alias' WHERE supplier_id = ? AND kind = 'current'"
                     " AND name_key != ?", (sid, new_key))

    @staticmethod
    def _add_alias_in(conn, supplier_id: str, alias: str, position: int) -> None:
        name = alias.strip()
        if not name:
            raise AdminError(422, "invalid_parameter", "add_also_known_as 不能包含空白项")
        key = _name_key(name)
        mine = conn.execute("SELECT 1 FROM admin_supplier_names WHERE supplier_id = ? AND name_key = ?",
                            (supplier_id, key)).fetchone()
        if mine is not None:
            return  # 已是现名或已有别名：原样保留，不重复追加
        owner = conn.execute("SELECT s.supplier_id FROM admin_supplier_names n JOIN admin_suppliers s"
                             " ON s.supplier_id = n.supplier_id WHERE n.name_key = ?", (key,)).fetchone()
        if owner is not None:
            raise AdminError(409, "name_taken",
                             f"要追加的第 {position} 个别名已是另一家供应商（{owner['supplier_id']}）的现名或别名")
        conn.execute("INSERT INTO admin_supplier_names (supplier_id, kind, name, name_key, added_at)"
                     " VALUES (?, 'alias', ?, ?, ?)", (supplier_id, name, key, admin.read_time()))

    # ------------------------------------------------------------ 写入：联系记录与报价关联

    def add_contact(self, supplier_id: str, body: dict, *, digest: str) -> dict:
        def apply(conn) -> dict:
            row = self._supplier_in(conn, supplier_id)
            self._check_version(row, body["expected_version"])
            at = self._contact_time(body.get("at"))
            brief = self._opportunity_brief(body.get("opportunity_id"))
            result = self._optional(body["result"])
            if result is None:
                raise AdminError(422, "invalid_parameter", "result 不能全是空白")
            contact_id = self._new_id("sct-")
            conn.execute(
                "INSERT INTO admin_supplier_contacts (contact_id, supplier_id, at, method, contact_person, result,"
                " evidence_ref, opportunity_id, opportunity_title, path_type, note, recorded_at, recorded_by)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (contact_id, supplier_id, at, body["method"],
                 self._optional(body.get("contact_person")) or row["contact_person"], result,
                 self._optional(body.get("evidence_ref")), brief["opportunity_id"], brief["title"],
                 brief["path_type"], self._optional(body.get("note")), admin.read_time(), body["operator"]))
            self._bump(conn, row, body["operator"])
            return {"supplier_id": supplier_id, "target_id": contact_id}

        return self._write("contact", self._scope(supplier_id, "contacts"), body, digest, apply)

    @staticmethod
    def _contact_time(text) -> str:
        """联系时刻规范化为 UTC。晚于提交时刻的拒收：未来要做的联系等发生后再登记。"""

        now = datetime.now(timezone.utc)  # 不截到整秒：同一秒里已经过去的带小数时刻不算未来
        if text is None or not str(text).strip():
            return admin.read_time()
        try:
            moment = datetime.fromisoformat(str(text).strip())
        except ValueError:
            raise AdminError(422, "invalid_parameter", "at 须为带时区的 ISO 8601 时刻，如 2026-12-07T10:30:00+08:00") from None
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise AdminError(422, "invalid_parameter", "at 缺少时区：请写成带时区的 ISO 8601 时刻")
        try:
            moment = moment.astimezone(timezone.utc)
        except OverflowError:
            # 极端时区把年份推出 datetime 的范围（如 0001-01-01T00:00:00+01:00）：是输入不合法，不是服务器错误
            raise AdminError(422, "invalid_parameter", "at 换算为 UTC 后超出可表示的时刻范围") from None
        if moment > now:
            raise AdminError(422, "future_contact_time",
                             f"联系时间不得晚于当前时间（现在是 {admin.read_time()}）：联系发生后再登记")
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _opportunity_brief(self, opportunity_id) -> dict:
        """商机引用（id、标题、路径）；未关联返回空位，不属于本工作台的商机 404。"""

        if not opportunity_id:
            return {"opportunity_id": None, "title": None, "path_type": None}
        _snap, row = self.center.locate(str(opportunity_id))
        return self.center.brief(_snap, row)

    def link_quote(self, supplier_id: str, body: dict, *, digest: str) -> dict:
        def apply(conn) -> dict:
            row = self._supplier_in(conn, supplier_id)
            self._check_version(row, body["expected_version"])
            snap, opp_row = self.center.locate(body["opportunity_id"])  # 商机不属于本工作台：404，不做任何准备
            event = self.center.quote_event_in(conn, opp_row, snap, task_id=body["task_id"], event_id=body["event_id"])
            taken = conn.execute("SELECT supplier_id FROM admin_supplier_quote_links WHERE task_id = ? AND event_id = ?",
                                 (body["task_id"], body["event_id"])).fetchone()
            if taken is not None:
                raise AdminError(409, "quote_already_linked",
                                 f"该报价已关联到供应商（{taken['supplier_id']}）：一条报价只关联一家供应商，只计一次")
            payload = json.loads(event["payload"])
            keys = {r["name_key"] for r in conn.execute(
                "SELECT name_key FROM admin_supplier_names WHERE supplier_id = ?", (supplier_id,))}
            if _name_key(payload["supplier"]) not in keys:
                raise AdminError(422, "supplier_mismatch",
                                 "报价上的供应方写法与本供应商的现名及别名都不一致：请核对后再关联，避免错绑")
            brief = self.center.brief(snap, opp_row)
            link_id = self._new_id("slk-")
            conn.execute(
                "INSERT INTO admin_supplier_quote_links (link_id, supplier_id, opportunity_id, opportunity_title,"
                " path_type, task_id, event_id, quoted_at, recorded_at, recorded_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (link_id, supplier_id, brief["opportunity_id"], brief["title"], brief["path_type"], body["task_id"],
                 body["event_id"], event["occurred_at"], admin.read_time(), body["operator"]))
            self._bump(conn, row, body["operator"])
            return {"supplier_id": supplier_id, "target_id": link_id}

        return self._write("quote_link", self._scope(supplier_id, "quotes"), body, digest, apply)
