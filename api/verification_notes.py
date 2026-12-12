"""运营内部核查记录（I4）：商机中心与需求线索共用的最小独立备注存储。

既有通道都不能充当独立内部核查（I4 桌面走查结论，见 data/trial-20261209/I4/PLAN.md）：
- 验证事件的 note 依附于验证任务，建任务本身改变指标口径（已联系、验证任务数）；
- demand_receipts 是我方外发回执，有独立业务语义（已联系线索、外发计数）；
- admin_opportunity_actions 是业务动作登记（开任务、记录验证事件）。
因此按计划允许增加这一张最小表：记录核查问题、结果、证据出处与后续事项，append-only、
幂等键去重（同键重放返回原记录，同键不同内容 409）。写入不触发买家回复、需求确认、
阶段变更、独立信号数或成熟批次统计；也不计入商机 version（那是验证任务、事件与动作的口径）。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .admin import AdminError

RESULT_LABELS = {"verified": "已核实", "partial": "部分核实", "unresolved": "无法查证"}
NoteResult = Literal["verified", "partial", "unresolved"]

TABLE_SQL = (
    "CREATE TABLE IF NOT EXISTS admin_verification_notes ("
    "scope TEXT NOT NULL, idem_key TEXT NOT NULL, digest TEXT NOT NULL,"
    "entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, note_id TEXT NOT NULL,"
    "question TEXT NOT NULL, result TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',"
    "evidence_ref TEXT NOT NULL, follow_up TEXT NOT NULL DEFAULT '',"
    "operator TEXT NOT NULL, recorded_at TEXT NOT NULL,"
    "PRIMARY KEY (scope, idem_key))"
)
INDEX_SQL = "CREATE INDEX IF NOT EXISTS admin_verification_notes_by_entity ON admin_verification_notes (entity_id, recorded_at)"


class NoteBody(BaseModel):
    """运营核查表提交体。多余字段一律 422；记录不推进任何业务状态。"""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=1000, description="这次核查要回答的问题")
    result: NoteResult = Field(description="核查结果：verified 已核实（问题已解答 / 明细已核对）、"
                                          "partial 部分核实（已解答一部分，仍缺内容写入 note）、"
                                          "unresolved 无法查证（保留待核实，原因写入 note）")
    note: str | None = Field(default=None, max_length=2000,
                             description="核查明细：已解答与仍缺的内容、文件名、版本、对应行号等")
    evidence_ref: str = Field(min_length=1, max_length=500,
                              description="证据出处：教程或商品链接、标书文件名与行号、授权记录引用等")
    follow_up: str | None = Field(default=None, max_length=500,
                                  description="必要的后续事项：缺件复核日期、剩余问题等")
    operator: str = Field(min_length=1, max_length=100, description="操作人")
    idempotency_key: str = Field(min_length=1, max_length=128,
                                 description="幂等标识：同一键只记录一次，重放返回原记录（replayed=true）；"
                                             "同键不同内容返回 409")


class VerificationNotes:
    """一个工作台库上的核查记录存储。业务归属（实体是否存在）由调用方核对后才能进入这里。"""

    def __init__(self, db_path) -> None:
        self.db_path = db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    def scope(self, kind: str, entity_id: str) -> str:
        """幂等键的作用域：同一实体一个命名空间，跨实体不串键。"""

        return f"verification-notes/{kind}/{entity_id}"

    def append(self, kind: str, entity_id: str, payload: dict, *, digest: str, recorded_at: str,
               earlier: tuple[str, ...] = ()) -> dict:
        """按幂等键落一条记录：同键重放返回原记录，同键不同内容 409。整条一个事务。

        note_id 由作用域 + 幂等键派生：同一键重试得到同一 note_id。
        earlier 是该实体归并前的引用（D1）：同键连同这些引用下的记录一起找，归并前发出、归并后换引用
        重送的请求仍查到原记录；新记录一律记在 entity_id（规范引用）下，归并前的记录不改写。
        """

        scope = self.scope(kind, entity_id)
        key = payload["idempotency_key"]
        note_id = "note-" + hashlib.sha256(f"{scope}:{key}".encode("utf-8")).hexdigest()[:12]
        row = (scope, key, digest, kind, entity_id, note_id, payload["question"], payload["result"],
               payload.get("note") or "", payload["evidence_ref"], payload.get("follow_up") or "",
               payload["operator"], recorded_at)
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._ensure(conn)
                prior = self._prior(conn, kind, entity_id, key, earlier, digest)
                if prior is not None:
                    conn.rollback()
                    if prior["digest"] != digest:
                        raise AdminError(409, "idempotency_payload_mismatch",
                                         f"Idempotency-Key {key} 已绑定另一种请求内容：换新键提交")
                    return {"note": self._view(prior), "replayed": True}
                conn.execute(
                    "INSERT INTO admin_verification_notes (scope, idem_key, digest, entity_type, entity_id,"
                    " note_id, question, result, note, evidence_ref, follow_up, operator, recorded_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
                conn.commit()
                saved = conn.execute("SELECT * FROM admin_verification_notes WHERE scope = ? AND idem_key = ?",
                                     (scope, key)).fetchone()
            except BaseException:
                conn.rollback()
                raise
        return {"note": self._view(saved), "replayed": False}

    def _prior(self, conn, kind: str, entity_id: str, key: str, earlier: tuple[str, ...], digest: str):
        """同键的既有记录：优先取与本次请求内容一致的那条（换引用后的重送），否则取最先查到的那条（409）。"""

        scopes = [self.scope(kind, ref) for ref in (entity_id, *earlier)]
        hits = [row for scope in scopes
                if (row := conn.execute("SELECT * FROM admin_verification_notes WHERE scope = ? AND idem_key = ?",
                                        (scope, key)).fetchone()) is not None]
        return next((hit for hit in hits if hit["digest"] == digest), hits[0] if hits else None)

    def list(self, entity_id: str) -> list[dict]:
        """该实体的核查记录，最新在前。表还没建（从未记录过）时返回空列表。"""

        with contextlib.closing(self._connect()) as conn:
            if not self._has_table(conn):
                return []
            return [self._view(row) for row in conn.execute(
                "SELECT * FROM admin_verification_notes WHERE entity_id = ?"
                " ORDER BY recorded_at DESC, rowid DESC", (entity_id,))]

    @staticmethod
    def _has_table(conn) -> bool:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table'"
                            " AND name = 'admin_verification_notes'").fetchone() is not None

    @staticmethod
    def _ensure(conn) -> None:
        conn.execute(TABLE_SQL)
        conn.execute(INDEX_SQL)

    def ensure_schema(self) -> None:
        """服务启动时建表（幂等），与商机中心的动作登记表同一做法。"""

        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._ensure(conn)
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    @staticmethod
    def _view(row) -> dict:
        return {
            "note_id": row["note_id"], "entity_type": row["entity_type"], "entity_id": row["entity_id"],
            "question": row["question"], "result": row["result"], "result_label": RESULT_LABELS.get(row["result"], row["result"]),
            "note": row["note"] or None, "evidence_ref": row["evidence_ref"],
            "follow_up": row["follow_up"] or None, "operator": row["operator"],
            "recorded_at": row["recorded_at"],
        }


class VerificationNote(BaseModel):
    """一条内部核查记录的响应体。只描述核查本身，不含任何业务状态变化。"""

    model_config = ConfigDict(extra="forbid")

    note_id: str
    entity_type: Literal["demand_lead", "workbench_opportunity"]
    entity_id: str
    question: str
    result: NoteResult
    result_label: str
    note: str | None
    evidence_ref: str
    follow_up: str | None
    operator: str
    recorded_at: str


class NoteSaveResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: VerificationNote
    replayed: bool = Field(description="true 表示这次请求是幂等重放，没有再次写入")
