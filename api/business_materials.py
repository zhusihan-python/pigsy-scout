"""可信业务资料关联（I4 复验返工）：旧记录缺结构化业务信息时的最小独立关联存储。

I4 首版退回的问题：采购线详情的原文链接指向机器可读的 OCDS 数据包、发布者为空，博主线的
标题是「句柄 · 信号条数 · 阶段码」这类检查器措辞——入池记录里没有结构化的业务标题、平台、
发布者、人读原文与「一个当前核查问题」。这些信息在真实运营里有出处（原始核查记录），
但不该由代码按个案推断。这里提供一张最小表：把一条线索 / 商机关联到一份有出处的业务资料
（标题、平台与发布者、人读原文链接、已知事实、当前核查问题），逐条带 recorded_at 与操作人，
由部署方经清单文件装载（python3 -m api.business_materials）。
代码不写死任何实体 id、网址、客户或目录；没有关联资料的记录保持原样（material=null），
界面与契约都支持缺失状态。

subject 约定（两条线各自的稳定业务键，与派生的 dmd-/wbop- 展示 id 无关）：
- demand_lead："{batch_id}/{lead_id}"（批次清单的主键）；
- workbench_opportunity："{data_class}/{lead_key}"（webfollow 跨 Scout 去重的线索键；
  lead_key 是 validation.scope_key 的 JSON 数组字符串）。
装载是幂等的：同一 subject 且 payload 与清单都未变时不写库；变了才整行替换。表只增改
自身，不触碰 demand_*、webfollow_*、验证与统计口径；商机 version（任务+事件+动作计数）
也不计入。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from urllib.parse import urlsplit

from .admin import AdminError, sanitize

TABLE_SQL = (
    "CREATE TABLE IF NOT EXISTS admin_business_materials ("
    "scope TEXT NOT NULL, subject TEXT NOT NULL, payload_json TEXT NOT NULL,"
    " payload_sha256 TEXT NOT NULL, manifest_file TEXT NOT NULL, manifest_sha256 TEXT NOT NULL,"
    " recorded_at TEXT NOT NULL, operator TEXT NOT NULL,"
    " PRIMARY KEY (scope, subject))"
)

SCOPE_LABELS = {"demand_lead": "需求线索（采购线）", "workbench_opportunity": "工作台商机（博主线）"}


def _usable_http_url(value: str) -> str:
    """可用的原文链接：与商机详情展示 notice_url 的既有规则同一口径（opportunities._safe_url）——
    scheme 必须是 http/https 且带主机名。清单是部署件，坏链接在装载时 422 显式失败，
    不静默丢弃、也不让 javascript: / 相对地址之类进入 href。"""

    try:
        parts = urlsplit(str(value or ""))
    except ValueError:
        raise ValueError("链接必须是可解析的 http(s) 地址") from None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"链接必须是带主机的 http(s) 地址，收到：{value!r}")
    return value


class MaterialLink(BaseModel):
    """带用途的链接：界面按 label 展示、可点击打开。url 仅允许可用的 http(s) 地址。"""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=200, description="链接用途，如「查看采购方公告」")
    url: str = Field(min_length=1, max_length=2000, description="http(s) 原文地址；ftp:/javascript:/相对地址等装载时拒绝")

    @field_validator("url")
    @classmethod
    def _usable_url(cls, v: str) -> str:
        return _usable_http_url(v)


class MaterialFact(BaseModel):
    """一条已知事实；url 是这条事实自己的可选出处链接（http(s) 口径同 MaterialLink）。"""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=1000)
    url: str | None = Field(default=None, max_length=2000)

    @field_validator("url")
    @classmethod
    def _usable_url(cls, v: str | None) -> str | None:
        return None if v is None else _usable_http_url(v)


class MaterialSource(BaseModel):
    """业务来源：原始发布平台与发布者；清单没有记录的取值保留 None（界面显未知）。"""

    model_config = ConfigDict(extra="forbid")

    platform: str | None = Field(default=None, max_length=200)
    publisher: str | None = Field(default=None, max_length=200)


class MaterialQuestion(BaseModel):
    """当前核查问题：列表、详情与核查表单读取的同一个问题；links 是核查入口。"""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=1000)
    links: list[MaterialLink] = Field(default_factory=list, max_length=10)


class BusinessMaterial(BaseModel):
    """一份有出处的业务资料。业务字段全部可选——缺什么界面就显示什么缺失状态。"""

    model_config = ConfigDict(extra="forbid")

    scope: Literal["demand_lead", "workbench_opportunity"]
    subject: str = Field(min_length=1, max_length=500)
    title: str | None = Field(default=None, max_length=300, description="业务标题（样稿口径），替代检查器措辞的展示标题")
    source: MaterialSource | None = None
    primary_link: MaterialLink | None = Field(default=None, description="人读原文链接（区别于机器可读数据包等入口）")
    judgment: str | None = Field(default=None, max_length=1000, description="当前判断：一句话业务结论，不推断时留空由记录字段组装")
    facts: list[MaterialFact] = Field(default_factory=list, max_length=20, description="已知事实，逐条有出处")
    question: MaterialQuestion | None = None
    basis: str = Field(min_length=1, max_length=2000, description="资料出处：原始核查记录、证据文件或样稿的引用")


class BusinessMaterialView(BaseModel):
    """响应体：业务资料 + 装载出处（清单文件名与指纹，不含本机绝对路径）。"""

    model_config = ConfigDict(extra="forbid")

    scope: Literal["demand_lead", "workbench_opportunity"]
    subject: str
    title: str | None
    source: MaterialSource | None
    primary_link: MaterialLink | None
    judgment: str | None
    facts: list[MaterialFact]
    question: MaterialQuestion | None
    basis: str
    recorded_at: str
    operator: str
    manifest_file: str
    manifest_sha256: str


class MaterialManifest(BaseModel):
    """装载清单：一个工作台库的业务资料集合。materials 逐条经 BusinessMaterial 校验。"""

    model_config = ConfigDict(extra="forbid")

    recorded_at: str = Field(min_length=1, max_length=40)
    operator: str = Field(min_length=1, max_length=100)
    materials: list[BusinessMaterial] = Field(min_length=1, max_length=1000)


def load_manifest_file(path: Path) -> tuple[MaterialManifest, str]:
    """读取并校验清单文件；返回（清单, 文件 sha256）。坏清单报 422，不写任何库。"""

    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise AdminError(422, "invalid_parameter", sanitize(f"清单文件不可读：{exc}")) from None
    digest = hashlib.sha256(raw).hexdigest()
    try:
        manifest = MaterialManifest.model_validate(json.loads(raw.decode("utf-8")))
    except ValueError as exc:
        raise AdminError(422, "invalid_parameter", sanitize(f"清单校验失败：{exc}")) from None
    return manifest, digest


class BusinessMaterials:
    """一个工作台库上的业务资料存储：幂等装载、按业务键读取。业务存在性由调用方核对。"""

    def __init__(self, db_path) -> None:
        self.db_path = db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    def get(self, scope: str, subject: str) -> dict | None:
        """按业务键取一份资料；表未建或没有关联时返回 None（调用方按缺失展示）。"""

        with contextlib.closing(self._connect()) as conn:
            if not self._has_table(conn):
                return None
            row = conn.execute("SELECT * FROM admin_business_materials WHERE scope = ? AND subject = ?",
                               (scope, subject)).fetchone()
        return self._view(row) if row is not None else None

    def load_manifest(self, manifest: MaterialManifest, *, manifest_file: str, manifest_sha256: str) -> dict:
        """幂等装载：内容与清单都未变的 subject 跳过，变化或新增的整行替换。返回装载计数。

        manifest_file 只保留文件名（basename），响应里不出现本机绝对路径。
        """

        counts = {"added": 0, "updated": 0, "unchanged": 0}
        file_name = Path(manifest_file).name
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._ensure(conn)
                for material in manifest.materials:
                    payload = material.model_dump()
                    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)
                    payload_sha = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
                    prior = conn.execute(
                        "SELECT payload_sha256, manifest_sha256 FROM admin_business_materials"
                        " WHERE scope = ? AND subject = ?", (material.scope, material.subject)).fetchone()
                    if prior is not None and prior["payload_sha256"] == payload_sha \
                            and prior["manifest_sha256"] == manifest_sha256:
                        counts["unchanged"] += 1
                        continue
                    conn.execute(
                        "INSERT INTO admin_business_materials (scope, subject, payload_json, payload_sha256,"
                        " manifest_file, manifest_sha256, recorded_at, operator) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                        " ON CONFLICT (scope, subject) DO UPDATE SET payload_json = excluded.payload_json,"
                        " payload_sha256 = excluded.payload_sha256, manifest_file = excluded.manifest_file,"
                        " manifest_sha256 = excluded.manifest_sha256, recorded_at = excluded.recorded_at,"
                        " operator = excluded.operator",
                        (material.scope, material.subject, payload_json, payload_sha, file_name,
                         manifest_sha256, manifest.recorded_at, manifest.operator))
                    counts["updated" if prior is not None else "added"] += 1
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        return counts

    def ensure_schema(self) -> None:
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._ensure(conn)
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    @staticmethod
    def _has_table(conn) -> bool:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table'"
                            " AND name = 'admin_business_materials'").fetchone() is not None

    @staticmethod
    def _ensure(conn) -> None:
        conn.execute(TABLE_SQL)

    @staticmethod
    def _view(row) -> dict:
        payload = json.loads(row["payload_json"])
        return {
            "scope": payload["scope"], "subject": payload["subject"],
            "title": payload.get("title"), "source": payload.get("source"),
            "primary_link": payload.get("primary_link"), "judgment": payload.get("judgment"),
            "facts": payload.get("facts") or [], "question": payload.get("question"),
            "basis": payload.get("basis") or "",
            "recorded_at": row["recorded_at"], "operator": row["operator"],
            "manifest_file": row["manifest_file"], "manifest_sha256": row["manifest_sha256"],
        }


def main(argv: list[str] | None = None) -> int:
    """python3 -m api.business_materials --db <工作台库> --manifest <清单.json>：幂等装载业务资料。"""

    import argparse

    parser = argparse.ArgumentParser(description="把可信业务资料清单装载进一个工作台库（幂等）")
    parser.add_argument("--db", required=True, help="工作台 SQLite 库路径")
    parser.add_argument("--manifest", required=True, help="业务资料清单 JSON（格式见 MaterialManifest）")
    args = parser.parse_args(argv)
    manifest, digest = load_manifest_file(Path(args.manifest))
    store = BusinessMaterials(args.db)
    counts = store.load_manifest(manifest, manifest_file=args.manifest, manifest_sha256=digest)
    print(json.dumps({"manifest_file": Path(args.manifest).name, "manifest_sha256": digest,
                      "subjects": len(manifest.materials), **counts}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
