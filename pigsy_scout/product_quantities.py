"""P2 · 按型号导入并查询商品数量证据（授权销售/库存报表，本机粘贴导入）。

设计约束：
- 只接受「精确数量」：销售数量必须带统计周期，库存数量必须带快照时刻，且都写明单位。
  可售状态、销售排名、报价一律不折算成件数。
- 查询只按 brand+model 或 gtin 精确相等命中；不模糊、不跨变体。
- 同一商品多条记录并列展示，绝不相加：每条各写来源、主体角色、覆盖范围、市场、单位、周期/时点。
  角色（retailer/supplier/manufacturer）按证据标示，覆盖范围（single/channel）单独声明；两者互不推论。
- 原样重试幂等：全部字段规范化后的内容指纹即幂等键；同一幂等键重复导入返回原记录。
- 任一行非法则整次导入拒绝、一行不写；与已有记录冲突同样整次拒绝、不覆盖。
- 数据性质开关只在显式 --replay 的服务上生效（QuantityStore(replay_only=wb.replay_only)）：此时导入/浏览/详情
  一律只允许 simulated，数据层与路由各拒绝一次。普通服务默认允许导入经授权的报表并按运营视角查询，
  运营与演示分库分键、互不混算、互不幂等。
- 本模块不发起任何网络请求，不代替运营执行任何外联。
- 兼容 Python 3.11（f-string 外层双引号、表达式内单引号、不嵌套）。
"""

from __future__ import annotations

import contextlib
import csv
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import html
import io
import json
import re
import sqlite3
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import webfollow

METRICS = ("sales", "stock")
METRIC_LABELS = {"sales": "销量（周期）", "stock": "库存（时点）"}
UNITS = ("piece", "set", "pack", "kg", "liter")
UNIT_LABELS = {"piece": "件", "set": "套", "pack": "包", "kg": "千克", "liter": "升"}
# 角色 = 证据如何标示该主体；覆盖范围 = 该记录统计的是谁的数据。两者分开声明，互不推论。
SELLER_ROLES = ("retailer", "supplier", "manufacturer")
SELLER_ROLE_LABELS = {"retailer": "零售商", "supplier": "供应商", "manufacturer": "制造商"}
SCOPES = ("single", "channel")
SCOPE_LABELS = {"single": "该卖方自身", "channel": "渠道聚合"}

REQUIRED_COLUMNS = ("source_ref", "brand", "model", "metric", "unit", "market", "seller_role", "seller_id", "scope")
OPTIONAL_COLUMNS = ("value", "value_unknown", "period_start", "period_end", "as_of", "variant", "gtin", "scope_note")
ALL_COLUMNS = REQUIRED_COLUMNS + OPTIONAL_COLUMNS
CSV_HEADER = ",".join(ALL_COLUMNS)

# 可直接复制进导入框的最小样例（演示数据）。每行严格按 CSV_HEADER 的列顺序排列，由 _example_csv() 保证对位。
def _example_csv() -> str:
    header = list(ALL_COLUMNS)

    def line(**kw) -> str:
        return ",".join(str(kw.get(c, "")) for c in header)

    return "\n".join(
        [
            CSV_HEADER,
            # 渠道聚合报表：写明范围，不把渠道数说成全平台
            line(source_ref="demo-export-2026-11", brand="Acme", model="DR-450X", metric="sales", value=120,
                 unit="piece", market="US", seller_role="retailer", seller_id="acme-store-01", scope="channel",
                 scope_note="Acme 官方店 Amazon.com 站内全部子店铺", period_start="2026-11-01", period_end="2026-11-30"),
            # 单一店铺自报库存
            line(source_ref="demo-export-2026-11", brand="Acme", model="DR-450X", metric="stock", value=35,
                 unit="piece", market="US", seller_role="retailer", seller_id="acme-store-01", scope="single",
                 as_of="2026-11-30"),
            # 未知：英国市场 11 月销量未知（不是 0）
            line(source_ref="demo-export-2026-11", brand="Acme", model="DR-450X", metric="sales", value_unknown=1,
                 unit="piece", market="UK", seller_role="retailer", seller_id="acme-store-01", scope="single",
                 period_start="2026-11-01", period_end="2026-11-30"),
            # 真实零 + 变体：红色变体 11 月销量为 0，不并入本体
            line(source_ref="demo-export-2026-11", brand="Acme", model="DR-450X", metric="sales", value=0,
                 unit="piece", market="US", seller_role="retailer", seller_id="acme-store-01", scope="single",
                 period_start="2026-11-01", period_end="2026-11-30", variant="red"),
        ]
    )


EXAMPLE_CSV = _example_csv()

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_GTIN_RE = re.compile(r"^(?:\d{8}|\d{12}|\d{13}|\d{14})$")
_MARKET_RE = re.compile(r"^[A-Za-z]{2,3}$")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS product_qty_records (
    record_id      TEXT PRIMARY KEY,
    data_class     TEXT NOT NULL CHECK (data_class IN ('operational', 'simulated')),
    dedup_sha256   TEXT NOT NULL,
    source_ref     TEXT NOT NULL,
    source_label   TEXT NOT NULL,
    brand          TEXT NOT NULL,
    model          TEXT NOT NULL,
    gtin           TEXT,
    variant        TEXT NOT NULL,
    metric         TEXT NOT NULL CHECK (metric IN ('sales', 'stock')),
    value          TEXT,
    value_unknown  INTEGER NOT NULL CHECK (value_unknown IN (0, 1)),
    unit           TEXT NOT NULL,
    market         TEXT NOT NULL,
    seller_role    TEXT NOT NULL CHECK (seller_role IN ('retailer', 'supplier', 'manufacturer')),
    seller_id      TEXT NOT NULL,
    scope          TEXT NOT NULL CHECK (scope IN ('single', 'channel')),
    scope_note     TEXT NOT NULL,
    period_start   TEXT,
    period_end     TEXT,
    as_of          TEXT,
    raw_json       TEXT NOT NULL,
    imported_at    TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS product_qty_dedup
    ON product_qty_records (data_class, dedup_sha256);
CREATE INDEX IF NOT EXISTS product_qty_lookup
    ON product_qty_records (data_class, brand, model, gtin);
"""


class QuantityError(Exception):
    """导入或查询参数不合法；信息面向运营，可直接回显。"""


def _e(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _badge(text: str, kind: str = "info") -> str:
    cls = {"ok": "badge badge-ok", "warn": "badge badge-warn", "bad": "badge badge-bad", "info": "badge badge-info"}.get(kind, "badge")
    return f'<span class="{cls}">{_e(text)}</span>'


def _norm(value) -> str:
    return " ".join(("" if value is None else str(value)).split())


def _ident(value) -> str:
    """标识类字段（型号、品牌、GTIN、卖方 ID）：只去首尾空白，内部原样保留，不做任何折叠或归一。"""

    return ("" if value is None else str(value)).strip()


def _norm_date(where: str, value, label: str) -> str:
    v = _norm(value)
    if not _DATE_RE.match(v):
        raise QuantityError(f"{where}：{label} 须为 YYYY-MM-DD，实际为 {value!r}")
    y, m, d = (int(x) for x in v.split("-"))
    try:
        date(y, m, d)
    except ValueError:
        raise QuantityError(f"{where}：{label} 不是有效日期：{value!r}") from None
    return v


def _norm_as_of(where: str, value) -> str:
    v = _norm(value)
    if _DATE_RE.match(v):
        return _norm_date(where, v, "as_of")
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        raise QuantityError(f"{where}：as_of 须为 YYYY-MM-DD 或带时区的 ISO 时刻，实际为 {value!r}") from None
    if dt.tzinfo is None:
        raise QuantityError(f"{where}：as_of 带时间时必须含时区，实际为 {value!r}")
    return webfollow.ocds.format_utc(dt)


# 计数单位：件数必须是整数；可计量单位允许小数，但必须能被十进制无损表示（不经 float）
COUNT_UNITS = ("piece", "set", "pack")
MEASURE_UNITS = ("kg", "liter")


def normalize_quantity(where: str, value_raw, unit: str) -> str:
    """把粘贴的数量规范化为十进制字符串并原样保存/显示，不经过 float。

    - 计数单位（piece/set/pack）必须是整数：「1234567」不能变成 1.23457e+06，也不能是 12.5 件。
    - 可计量单位（kg/liter）允许小数，但只接受普通十进制写法（拒绝科学计数、NaN、inf、分数）。
    返回值是去掉了多余尾零的规范字符串，例如「1234567」「0.10」→「0.1」。未知由调用方处理，不进这里。
    """

    v = _norm(value_raw)
    if not v:
        raise QuantityError(f"{where}：value 不能为空；若该数量未知请填 value_unknown=1（留空与未知不是一回事）")
    if re.search(r"[eE]", v) or v.lower() in ("nan", "inf", "-inf", "+inf"):
        raise QuantityError(f"{where}：value 请用普通十进制写法，不要用科学计数或特殊值，实际为 {value_raw!r}")
    try:
        dec = Decimal(v)
    except (InvalidOperation, ValueError):
        raise QuantityError(f"{where}：value 须为数字，实际为 {value_raw!r}") from None
    if not dec.is_finite():
        raise QuantityError(f"{where}：value 须为有限数字")
    if dec < 0:
        raise QuantityError(f"{where}：value 不应为负数，实际为 {value_raw!r}")
    if unit in COUNT_UNITS and dec != dec.to_integral_value():
        raise QuantityError(f"{where}：{unit} 是计数单位，件数必须为整数，实际为 {value_raw!r}")
    # 直接按十进制原样输出，不经 normalize()：Decimal.normalize() 会按上下文默认 28 位精度舍入，
    # 29 位整数/小数会被静默改掉末位。format(dec, "f") 不做任何算术，只去掉小数部分的冗余尾零。
    text = format(dec, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _norm_value(where: str, value_raw, unknown_raw, unit: str) -> tuple[str | None, bool]:
    u = _norm(unknown_raw).lower()
    unknown = u in ("1", "true", "yes")
    if u and not unknown:
        raise QuantityError(f"{where}：value_unknown 只能留空或为 1，实际为 {unknown_raw!r}")
    if unknown and _norm(value_raw):
        raise QuantityError(f"{where}：value 与 value_unknown=1 只能提供其一（未知就把 value 留空）")
    if unknown:
        return None, True
    return normalize_quantity(where, value_raw, unit), False


def parse_row(where: str, row: dict) -> dict:
    """校验并规范化一行；任何不合法抛 QuantityError，信息带行号与列名。"""

    missing = [c for c in REQUIRED_COLUMNS if c not in row]
    if missing:
        raise QuantityError(f"{where}：缺少必填列：{', '.join(missing)}")
    unknown_cols = sorted(set(row.keys()) - set(ALL_COLUMNS))
    if unknown_cols:
        raise QuantityError(f"{where}：出现未约定列：{', '.join(unknown_cols)}")

    metric = _norm(row.get("metric"))
    if metric not in METRICS:
        raise QuantityError(f"{where}：metric 须为 sales / stock，实际为 {row.get('metric')!r}")
    unit = _norm(row.get("unit"))
    if unit not in UNITS:
        raise QuantityError(f"{where}：unit 须为 {' / '.join(UNITS)}，实际为 {row.get('unit')!r}")
    role = _norm(row.get("seller_role"))
    if role not in SELLER_ROLES:
        raise QuantityError(f"{where}：seller_role 须为 {' / '.join(SELLER_ROLES)}，实际为 {row.get('seller_role')!r}")
    market = _norm(row.get("market")).upper()
    if not _MARKET_RE.match(market):
        raise QuantityError(f"{where}：market 须为 2–3 位字母市场代码，实际为 {row.get('market')!r}")
    seller_id = _ident(row.get("seller_id"))
    if not seller_id:
        raise QuantityError(f"{where}：seller_id 不能为空；每条记录都要写明是哪个卖方/主体")
    scope = _norm(row.get("scope"))
    if scope not in SCOPES:
        raise QuantityError(f"{where}：scope 须为 single（该卖方自身）/ channel（渠道聚合），实际为 {row.get('scope')!r}")
    scope_note = _norm(row.get("scope_note"))
    if scope == "channel" and not scope_note:
        raise QuantityError(f"{where}：scope=channel 必须用 scope_note 写明聚合范围（哪个渠道/站点/子店铺），不能默认为全平台")

    value, value_unknown = _norm_value(where, row.get("value"), row.get("value_unknown"), unit)

    period_start = period_end = as_of = None
    if metric == "sales":
        if _norm(row.get("as_of")):
            raise QuantityError(f"{where}：metric=sales 用 period_start/period_end 表示周期，不要填 as_of")
        period_start = _norm_date(where, row.get("period_start"), "period_start")
        period_end = _norm_date(where, row.get("period_end"), "period_end")
        if period_start > period_end:
            raise QuantityError(f"{where}：period_start 晚于 period_end")
    else:
        if _norm(row.get("period_start")) or _norm(row.get("period_end")):
            raise QuantityError(f"{where}：metric=stock 用 as_of 表示快照时刻，不要填 period_start/period_end")
        as_of = _norm_as_of(where, row.get("as_of"))

    gtin = _ident(row.get("gtin")) or None
    if gtin and not _GTIN_RE.match(gtin):
        raise QuantityError(f"{where}：gtin 须为 8/12/13/14 位数字，实际为 {row.get('gtin')!r}")
    brand = _ident(row.get("brand"))
    model = _ident(row.get("model"))
    source_ref = _norm(row.get("source_ref"))
    if not brand or not model or not source_ref:
        raise QuantityError(f"{where}：source_ref、brand、model 不能为空")

    return {
        "source_ref": source_ref,
        "brand": brand,
        "model": model,
        "gtin": gtin,
        "variant": _norm(row.get("variant")),
        "metric": metric,
        "value": value,
        "value_unknown": value_unknown,
        "unit": unit,
        "market": market,
        "seller_role": role,
        "seller_id": seller_id,
        "scope": scope,
        "scope_note": scope_note,
        "period_start": period_start,
        "period_end": period_end,
        "as_of": as_of,
    }


def dedup_sha256(rec: dict) -> str:
    """幂等键：全部字段规范化后的内容指纹（不含来源显示名与导入时刻）。"""

    return hashlib.sha256(
        json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def conflict_key(rec: dict) -> tuple:
    """同一报表、同一主体与角色、同一覆盖范围、同一市场、同一商品、同一变体、同一指标与周期/时点，视为同一格；值不同即冲突。

    覆盖范围（scope / scope_note）属于格的一部分：同一卖方的「自身」与「渠道聚合」是两条不同证据，不互斥。
    """

    return (
        rec["source_ref"], rec["seller_role"], rec["seller_id"], rec["scope"], rec["scope_note"], rec["market"],
        rec["brand"], rec["model"], rec["variant"], rec["metric"],
        rec["period_start"] or "", rec["period_end"] or "", rec["as_of"] or "",
    )


def collect_csv(text: str) -> tuple[list[dict], list[str]]:
    """解析粘贴的 CSV，返回 (合法行, 全部行级错误)。

    表头缺失/重复/未知列、CSV 语法错误属于整体错误，无法逐行列出，抛 QuantityError。
    行级错误**全部收集**，不在第一处停下：11 行非法就列 11 条，每条带行号。
    """

    if not isinstance(text, str) or not text.strip():
        raise QuantityError("csv_text 不能为空")
    try:
        rows = list(csv.reader(io.StringIO(text.strip())))
    except csv.Error as exc:
        raise QuantityError(f"CSV 解析失败：{exc}") from None
    if len(rows) < 2:
        raise QuantityError("CSV 至少需要表头与一行数据")
    header = [h.strip() for h in rows[0]]
    if len(set(header)) != len(header):
        raise QuantityError(f"表头存在重复列：{header}")
    unknown = sorted(set(header) - set(ALL_COLUMNS))
    if unknown:
        raise QuantityError(f"表头出现未约定列：{', '.join(unknown)}（可复制页面提供的表头）")
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise QuantityError(f"表头缺少必填列：{', '.join(missing)}")
    out, errors = [], []
    for idx, raw in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in raw):
            continue  # 空行跳过
        if len(raw) != len(header):
            errors.append(f"第 {idx} 行：列数为 {len(raw)}，表头为 {len(header)}，不一致")
            continue
        try:
            out.append({"line_no": idx, "raw": raw, "rec": parse_row(f"第 {idx} 行", dict(zip(header, raw)))})
        except QuantityError as exc:
            errors.append(str(exc))
    if not out and not errors:
        raise QuantityError("CSV 没有数据行")
    return out, errors


def parse_csv(text: str) -> list[dict]:
    """解析粘贴的 CSV；有任何行级错误即抛出，异常信息包含**全部**错误（以「；」分隔）。"""

    rows, errors = collect_csv(text)
    if errors:
        raise QuantityError("；".join(errors))
    return rows


class QuantityStore:
    """按商品型号保存精确数量证据。每次访问独立短连接，兼容多线程。"""

    def __init__(self, db_path: str | Path, *, replay_only: bool = False):
        """replay_only 仅由显式 `--replay` 设置（主线传 `wb.replay_only`）：此时导入只进演示库。
        普通服务默认 False，可导入经授权的报表并按运营视角查询；两类数据仍分库分键、互不混算。"""

        self.db_path = Path(db_path).resolve()
        self.replay_only = bool(replay_only)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA_SQL)

    @contextlib.contextmanager
    def _conn(self, *, write: bool = False):
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _row_to_record(row) -> dict:
        d = dict(row)
        d["raw"] = json.loads(d.pop("raw_json"))
        d["value_unknown"] = bool(d["value_unknown"])
        d["metric_label"] = METRIC_LABELS[d["metric"]]
        d["unit_label"] = UNIT_LABELS[d["unit"]]
        d["seller_role_label"] = SELLER_ROLE_LABELS[d["seller_role"]]
        d["scope_label"] = SCOPE_LABELS[d["scope"]]
        return d

    @staticmethod
    def fmt_value(r) -> str:
        get = (lambda k: r[k]) if not isinstance(r, dict) else (lambda k: r.get(k))
        if get("value_unknown"):
            return "未知"
        v = get("value")
        return f"{v} {get('unit')}" if v is not None else "未知"

    def validate_batch(self, rows: list[dict], *, data_class: str) -> tuple[list[str], list[dict]]:
        """只读校验：返回 (全部错误, 每行处置)。不写库。

        错误包含批内同格不同值、与已有记录冲突；每条带行号。全部收集，不在第一处停下。
        """

        dc = webfollow.normalize_data_class(data_class)
        if self.replay_only and dc != "simulated":
            raise QuantityError("本服务处于回放模式（--replay）：只允许导入到「演示数据」（simulated）")
        errors: list[str] = []
        plan = [None] * len(rows)  # None = 新建；dict = 已存在的记录（幂等）
        seen: dict[tuple, str] = {}
        for item in rows:
            rec, sha = item["rec"], dedup_sha256(item["rec"])
            ck = conflict_key(rec)
            if ck in seen and seen[ck] != sha:
                errors.append(f"第 {item['line_no']} 行：与本次导入中同一商品/周期/时点的另一行数值不同，请核对")
            seen.setdefault(ck, sha)
        with self._conn() as conn:
            for idx, item in enumerate(rows):
                rec = item["rec"]
                sha = dedup_sha256(rec)
                same = conn.execute(
                    "SELECT * FROM product_qty_records WHERE data_class = ? AND dedup_sha256 = ?", (dc, sha)
                ).fetchone()
                if same is not None:
                    plan[idx] = self._row_to_record(same)
                    continue
                ck = conflict_key(rec)
                for ex in conn.execute(
                    "SELECT * FROM product_qty_records WHERE data_class = ? AND source_ref = ? AND seller_role = ?"
                    " AND seller_id = ? AND scope = ? AND scope_note = ? AND market = ? AND brand = ? AND model = ?"
                    " AND variant = ? AND metric = ?"
                    " AND COALESCE(period_start,'') = ? AND COALESCE(period_end,'') = ? AND COALESCE(as_of,'') = ?",
                    (dc, *ck),
                ).fetchall():
                    if ex["dedup_sha256"] != sha:
                        errors.append(
                            f"第 {item['line_no']} 行：与已有记录 {ex['record_id']} 冲突（同一报表/卖方/市场/商品/变体/指标/周期，"
                            f"但数值或单位不同：已有 {self.fmt_value(ex)}，本次 {self.fmt_value(rec)}）；不覆盖，请核对来源"
                        )
                        break
        return errors, plan

    def import_rows(self, rows: list[dict], *, data_class: str, source_label: str = "") -> dict:
        """整批导入：全部合法且不冲突才写入；任一失败整批拒绝、一行不写。原样重试返回已有记录（幂等）。"""

        dc = webfollow.normalize_data_class(data_class)
        label = _norm(source_label)
        errors, plan = self.validate_batch(rows, data_class=dc)
        if errors:
            raise QuantityError("；".join(errors))
        created, duplicates = [], []
        with self._conn(write=True) as conn:
            for item, existing in zip(rows, plan):
                if existing is not None:
                    duplicates.append(existing)
                    continue
                rec = item["rec"]
                record_id = "pq_" + hashlib.sha256(f"{dc}:{dedup_sha256(rec)}".encode()).hexdigest()[:16]
                conn.execute(
                    """
                    INSERT INTO product_qty_records (
                        record_id, data_class, dedup_sha256, source_ref, source_label, brand, model, gtin, variant,
                        metric, value, value_unknown, unit, market, seller_role, seller_id,
                        scope, scope_note, period_start, period_end, as_of, raw_json, imported_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record_id, dc, dedup_sha256(rec), rec["source_ref"], label, rec["brand"], rec["model"],
                        rec["gtin"], rec["variant"], rec["metric"], rec["value"], int(rec["value_unknown"]),
                        rec["unit"], rec["market"], rec["seller_role"], rec["seller_id"], rec["scope"], rec["scope_note"],
                        rec["period_start"], rec["period_end"], rec["as_of"],
                        json.dumps(rec, ensure_ascii=False, sort_keys=True), webfollow.utc_now(),
                    ),
                )
                created.append(record_id)
        return {"created": created, "duplicates": duplicates, "data_class": dc}

    def query(self, *, q: str, brand: str = "", market: str = "", data_class: str) -> list[dict]:
        """精确查询：gtin 精确相等；或 brand+model 精确相等（未给 brand 时 model 精确相等）。不模糊、不跨变体。"""

        dc = webfollow.normalize_data_class(data_class)
        term = _ident(q)
        if not term:
            return []
        clauses, params = ["data_class = ?"], [dc]
        b = _ident(brand)
        if b:
            clauses.append("brand = ?")
            params.append(b)
        if _GTIN_RE.match(term):
            # 纯数字：既可能是 GTIN，也可能是纯数字型号（MPN）。两条路都查，并始终套用品牌过滤。
            clauses.append("(gtin = ? OR model = ?)")
            params += [term, term]
        else:
            clauses.append("model = ?")
            params.append(term)
        if _norm(market):
            clauses.append("market = ?")
            params.append(_norm(market).upper())
        sql = "SELECT * FROM product_qty_records WHERE " + " AND ".join(clauses)
        sql += " ORDER BY brand, model, market, metric, source_ref, seller_role, record_id"
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_record(r) for r in rows]

    def get_record(self, record_id: str, *, data_class: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM product_qty_records WHERE record_id = ? AND data_class = ?",
                (record_id, webfollow.normalize_data_class(data_class)),
            ).fetchone()
        return self._row_to_record(row) if row else None

    def count(self, *, data_class: str) -> int:
        with self._conn() as conn:
            return int(conn.execute(
                "SELECT COUNT(*) FROM product_qty_records WHERE data_class = ?",
                (webfollow.normalize_data_class(data_class),),
            ).fetchone()[0])


class QuantityRouter:
    """P2 路由：GET 渲染 + POST 导入。签名与 W3/W4/W5 扩展一致，供主线挂载。"""

    def __init__(self, store: QuantityStore, *, render_page_fn=None):
        self.store = store
        self.render_page_fn = render_page_fn

    @property
    def replay_only(self) -> bool:
        return self.store.replay_only

    @staticmethod
    def _first(mapping, key, default=""):
        vals = (mapping or {}).get(key)
        return vals[0] if vals else default

    def dispatch(self, method: str, raw_path: str, *, query=None, form=None):
        parts = urlsplit(raw_path)
        path = parts.path
        q = query if query is not None else parse_qs(parts.query, keep_blank_values=True)
        f = form or {}
        if method == "GET" and path == "/product-quantities":
            return self._get_query(q)
        if method == "GET" and path == "/product-quantities/import":
            return self._get_import(q)
        m = re.fullmatch(r"/product-quantities/records/([A-Za-z0-9_]+)", path)
        if method == "GET" and m:
            return self._get_record(unquote(m.group(1)), q)
        if method == "POST" and path == "/product-quantities/import":
            return self._post_import(f)
        return None

    def _page(self, title: str, body: str, status: int = 200) -> tuple[int, str, bytes]:
        if self.render_page_fn is not None:
            html_text = self.render_page_fn(title, body)
        else:
            html_text = (
                "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
                f"<title>{_e(title)} · Pigsy Scout</title></head><body><main>{body}</main></body></html>"
            )
        return status, "text/html; charset=utf-8", html_text.encode("utf-8")

    @staticmethod
    def _redirect(location: str) -> tuple[int, str, bytes]:
        return 303, "text/plain; charset=ascii", location.encode("ascii")

    # ---------------------------------------------------------------- GET

    REPLAY_ONLY_MSG = "本服务处于回放模式（显式 --replay）：浏览、导入与详情一律只允许「演示数据」（simulated），不接受 operational / real 参数。"

    def _mode_switch(self, dc: str, **keep) -> str:
        """普通服务两种视角可切换；回放模式只有演示一种，不提供运营入口。"""

        modes = (("simulated", "演示数据"),) if self.replay_only else (("operational", "运营数据"), ("simulated", "演示数据"))
        qs = "&".join(f"{k}={quote(str(v), safe='')}" for k, v in keep.items() if v)
        sep = "&" if qs else ""
        return '<div class="pill-nav">' + "".join(
            f'<a class="{"pill is-active" if m == dc else "pill"}" href="/product-quantities?data_class={m}{sep}{qs}">{label}</a>'
            for m, label in modes
        ) + "</div>"

    def _dc_from(self, mapping, key="data_class", *, default=None) -> str | None:
        """解析数据性质参数。普通服务：缺省运营（默认按普通服务），两类都可读；
        回放模式（显式 --replay）：缺省演示，其它值一律拒绝（返回 None）。"""

        if self.replay_only:
            raw = self._first(mapping, key, "simulated")
            if raw == "simulated":
                return "simulated"
            try:
                if webfollow.normalize_data_class(raw) == "simulated":
                    return "simulated"
            except webfollow.FollowError:
                pass
            return None
        raw = self._first(mapping, key, default or "operational")
        try:
            return webfollow.normalize_data_class(raw)
        except webfollow.FollowError:
            return None

    def _get_query(self, q) -> tuple[int, str, bytes]:
        dc = self._dc_from(q)
        if dc is None:
            return self._page("商品数量证据", f'<div class="notice-banner notice-bad">{_e(self.REPLAY_ONLY_MSG if self.replay_only else "data_class 须为 operational / simulated")}</div>'
                              '<p><a href="/product-quantities">回到查询</a></p>', status=400)
        term = _norm(self._first(q, "q"))
        brand = _norm(self._first(q, "brand"))
        market = _norm(self._first(q, "market"))
        notice, error = self._first(q, "msg"), self._first(q, "err")
        records = []
        if term:
            try:
                records = self.store.query(q=term, brand=brand, market=market, data_class=dc)
            except QuantityError as exc:
                error = str(exc)
        body = [
            '<div class="page-head"><h1>商品数量证据 · 按型号查询</h1></div>',
            self._mode_switch(dc, q=term, brand=brand, market=market),
            '<div class="notice-banner notice-warn">只展示<b>精确数量</b>（带周期或时点、单位、主体角色与覆盖范围）。'
            "可售状态、销售排名或报价不折算成件数；同一商品多条记录<b>并列、不相加</b>；"
            "覆盖范围以记录自述为准，不声称任何平台全量。"
            + ("当前为回放模式，只读<b>演示数据</b>。" if self.replay_only else f"当前视角：<b>{'演示数据' if dc == 'simulated' else '运营数据'}</b>；两类不混算。")
            + "</div>",
        ]
        if notice:
            body.append(f'<div class="notice-banner notice-ok">{_e(notice)}</div>')
        if error:
            body.append(f'<div class="notice-banner notice-bad">{_e(error)}</div>')
        body.append(
            '<form method="get" action="/product-quantities" class="card"><div class="form-grid">'
            f'<input type="hidden" name="data_class" value="{dc}">'
            '<div class="form-field"><label>型号或 GTIN</label>'
            f'<input name="q" value="{_e(term)}" placeholder="输入完整型号（区分大小写）或 GTIN"></div>'
            '<div class="form-field"><label>品牌（可选，用于缩小范围）</label>'
            f'<input name="brand" value="{_e(brand)}"></div>'
            '<div class="form-field"><label>市场（可选）</label>'
            f'<input name="market" value="{_e(market)}" placeholder="US / UK / DE"></div>'
            '</div><p><button class="btn" type="submit">查询</button> '
            f'<a class="btn btn-secondary" href="/product-quantities/import?data_class={dc}">粘贴导入数量报表</a></p></form>'
        )
        if term:
            body.append(self._render_results(records, dc, term))
        return self._page("商品数量证据", "".join(body))

    @staticmethod
    def _value_cell(r: dict) -> str:
        if r["value_unknown"]:
            return _badge("未知", "warn")
        unit = UNIT_LABELS[r["unit"]]
        if r["value"] == "0":
            return f"<b>0</b> {unit} {_badge('真实零', 'info')}"
        return f"<b>{_e(r['value'])}</b> {unit}"

    def render_results_fragment(self, records: list[dict], *, data_class: str, term: str, base_path: str = "/product-quantities") -> str:
        """供 P1 同页嵌入的结果片段（已按 market/brand 过滤后的记录）。并列、不求和。"""

        return self._render_results(records, webfollow.normalize_data_class(data_class), term, base_path=base_path)

    def _render_results(self, records: list[dict], dc: str, term: str, base_path: str = "/product-quantities") -> str:
        if not records:
            return (
                '<div class="card"><p class="sub">没有精确命中 <code>' + _e(term) + "</code> 的数量证据。"
                "近似型号、其他变体或其他数据性质的记录不会被当作命中。</p></div>"
            )
        rows = []
        for r in records:
            period = (
                f"{r['period_start']} → {r['period_end']}" if r["metric"] == "sales" else f"快照 {r['as_of']}"
            )
            role_badge = _badge(r["seller_role_label"], "info")
            scope_html = _e(r["scope_label"]) + (f'<br><span class="sub">{_e(r["scope_note"])}</span>' if r["scope_note"] else "")
            nature = _badge("演示数据" if dc == "simulated" else "运营数据", "warn" if dc == "simulated" else "ok")
            gtin_html = f'<br><span class="sub">GTIN {_e(r["gtin"])}</span>' if r["gtin"] else ""
            rows.append(
                "<tr>"
                f"<td>{_e(r['brand'])}<br><code>{_e(r['model'])}</code>{gtin_html}</td>"
                f"<td>{_e(r['variant']) if r['variant'] else '—（本体）'}</td>"
                f"<td>{_badge(r['metric_label'], 'info')}</td>"
                f"<td>{self._value_cell(r)}</td>"
                f"<td class=\"mono\">{_e(period)}</td>"
                f"<td>{_e(r['market'])}</td>"
                f"<td>{role_badge}<br><code>{_e(r['seller_id'])}</code></td>"
                f"<td>{scope_html}</td>"
                f"<td><code>{_e(r['source_ref'])}</code></td>"
                f"<td>{nature}</td>"
                f'<td><a href="{base_path}/records/{_e(r["record_id"])}?data_class={dc}">详情</a></td>'
                "</tr>"
            )
        return (
            '<div class="card"><div class="card-head"><h2>精确命中</h2>'
            f'<span class="sub">共 {len(records)} 条证据（并列展示，不求和）</span></div>'
            "<table><thead><tr><th>品牌 / 型号</th><th>变体</th><th>指标</th><th>数量</th><th>周期 / 时点</th>"
            "<th>市场</th><th>主体与角色</th><th>覆盖范围</th><th>来源</th><th>性质</th><th>详情</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>"
        )

    def _get_import(self, q) -> tuple[int, str, bytes]:
        dc = self._dc_from(q, default="operational" if not self.replay_only else "simulated")
        if dc is None:
            if self.replay_only:
                # 不留可提交的表单：明确告知并链接到演示导入页，避免误导继续入库
                body = (
                    '<div class="page-head"><h1>粘贴导入数量报表</h1></div>'
                    f'<div class="notice-banner notice-bad">{_e(self.REPLAY_ONLY_MSG)}</div>'
                    '<div class="card"><p>本服务以显式 <code>--replay</code> 启动，不能导入到运营数据；本页不提供任何可提交的表单。</p>'
                    '<p><a class="btn" href="/product-quantities/import?data_class=simulated">前往演示数据导入页</a> '
                    '<a class="btn btn-secondary" href="/product-quantities?data_class=simulated">返回演示数据查询</a></p></div>'
                )
                return self._page("粘贴导入数量报表", body, status=400)
            return self._render_import(dc="operational", csv_text="", source_label="",
                                       errors=["data_class 须为 operational / simulated"], status=400)
        return self._render_import(dc=dc, csv_text="", source_label="", errors=None)

    def _render_import(self, *, dc: str, csv_text: str, source_label: str, errors, status: int = 200) -> tuple[int, str, bytes]:
        body = [
            '<div class="page-head"><div class="crumbs"><a href="/product-quantities?data_class=' + dc + '">← 返回查询</a></div>'
            "<h1>粘贴导入数量报表</h1></div>",
            self._mode_switch(dc),
            '<div class="notice-banner notice-warn">只导入<b>精确数量</b>。本页不发起任何外部请求；'
            "只粘贴你已获授权、可合法使用的销售或库存报表。可售状态、销售排名与报价不要填进来。"
            "角色按证据标示填写（retailer / supplier / manufacturer）；渠道聚合用 scope=channel 并在 scope_note 写明范围。"
            + ("本服务处于回放模式（--replay）：只能导入到<b>演示数据</b>。" if self.replay_only else f"导入到：<b>{'演示数据' if dc == 'simulated' else '运营数据'}</b>（两类分库，不混算）。")
            + "</div>",
        ]
        if errors:
            items = "".join(f"<li>{_e(x)}</li>" for x in errors)
            body.append(
                f'<div class="notice-banner notice-bad" id="import-errors"><b>导入被拒绝：共 {len(errors)} 处问题，整批零写入。</b>'
                "<ul>" + items + "</ul>原文已原样回显在下方文本框内，可逐条修正后重新提交。</div>"
            )
        body.append(
            '<form method="post" action="/product-quantities/import" class="card">'
            f'<input type="hidden" name="data_class" value="{dc}">'
            '<div class="form-field"><label>来源显示名（可选）</label>'
            f'<input name="source_label" value="{_e(source_label)}" placeholder="如：Seller Central 2026-11 导出"></div>'
            '<div class="form-field"><label>CSV 文本（首行表头）</label>'
            f'<textarea name="csv_text" rows="{max(12, min(60, csv_text.count(chr(10)) + 2))}" '
            'style="width:100%;font-family:ui-monospace,Menlo,monospace" '
            f'placeholder="先粘贴表头，再粘贴数据行">{_e(csv_text)}</textarea></div>'
            '<p><button class="btn" type="submit">导入</button></p></form>'
        )
        body.append(
            '<div class="card"><div class="card-head"><h2>可复制的表头与样例</h2></div>'
            f'<p class="sub">表头（顺序无关，列名区分大小写）：</p><pre class="demo-box">{_e(CSV_HEADER)}</pre>'
            f'<p class="sub">最小样例（合成样本；请切到「演示数据」视角后导入，勿把样例当真实报表）：</p>'
            f'<pre class="demo-box">{_e(EXAMPLE_CSV)}</pre></div>'
        )
        return self._page("粘贴导入数量报表", "".join(body), status=status)

    def _get_record(self, record_id: str, q) -> tuple[int, str, bytes]:
        dc = self._dc_from(q)
        if dc is None:
            return self._page("数量证据详情", f'<div class="notice-banner notice-bad">{_e(self.REPLAY_ONLY_MSG if self.replay_only else "data_class 须为 operational / simulated")}</div>', status=400)
        r = self.store.get_record(record_id, data_class=dc)
        if r is None:
            return self._page("数量证据详情", '<p>找不到该记录。它可能属于另一种数据性质，请切换视角后再查。</p>', status=404)
        period = f"{r['period_start']} → {r['period_end']}" if r["metric"] == "sales" else f"快照 {r['as_of']}"
        pairs = [
            ("记录", r["record_id"]),
            ("数据性质", "演示数据" if r["data_class"] == "simulated" else "运营数据"),
            ("来源（source_ref）", r["source_ref"]),
            ("来源显示名", r["source_label"] or "—"),
            ("品牌 / 型号", f"{r['brand']} / {r['model']}"),
            ("GTIN", r["gtin"] or "—"),
            ("变体", r["variant"] or "—（本体）"),
            ("指标", r["metric_label"]),
            ("数量", self.fmt_record_value(r)),
            ("单位", f"{r['unit']}（{r['unit_label']}）"),
            ("周期 / 时点", period),
            ("市场", r["market"]),
            ("主体与角色", f"{r['seller_role_label']} · {r['seller_id']}"),
            ("覆盖范围", f"{r['scope_label']}" + (f" · {r['scope_note']}" if r["scope_note"] else "")),
            ("内容指纹", r["dedup_sha256"]),
            ("导入时刻", r["imported_at"]),
        ]
        dl = "<dl class=\"kv\">" + "".join(f"<dt>{_e(k)}</dt><dd>{_e(v)}</dd>" for k, v in pairs) + "</dl>"
        return self._page("数量证据详情", f'<div class="card">{dl}</div><div class="card"><h3>导入时的原始行</h3><pre class="demo-box">{_e(json.dumps(r["raw"], ensure_ascii=False, indent=1))}</pre></div>')

    @staticmethod
    def fmt_record_value(r: dict) -> str:
        if r["value_unknown"]:
            return "未知（value_unknown=1）"
        return str(r["value"]) + ("（真实零）" if r["value"] == "0" else "")

    # ---------------------------------------------------------------- POST

    def _post_import(self, form) -> tuple[int, str, bytes]:
        default_dc = "simulated" if self.replay_only else "operational"
        dc_raw = self._first(form, "data_class", default_dc)
        csv_text = self._first(form, "csv_text")
        source_label = self._first(form, "source_label")
        # 回放模式（显式 --replay）：无论表单怎么填，只接受演示库；伪造 operational 直接拒绝，连解析都不做。
        # 数据层 import_rows 另有一道同样的限制，不依赖本路由。普通服务：两类都可导入，默认运营。
        dc = self._dc_from(form, default=default_dc)
        if dc is None:
            return self._render_import(
                dc=default_dc, csv_text=csv_text, source_label=source_label,
                errors=[self.REPLAY_ONLY_MSG if self.replay_only else "data_class 须为 operational / simulated"], status=400,
            )
        errors: list[str] = []
        rows: list[dict] = []
        try:
            rows, row_errors = collect_csv(csv_text)
        except QuantityError as exc:
            row_errors = [str(exc)]  # 表头/结构错误是整体性的，只有一条
        errors.extend(row_errors)
        # 对能解析的行再做冲突校验，让运营一次看到全部问题；只校验、不写
        if rows:
            try:
                errors.extend(self.store.validate_batch(rows, data_class=dc)[0])
            except QuantityError as exc:
                errors.append(str(exc))
        if errors:
            # 逐行列出全部错误；整批零写入；原文原样回显在 textarea
            return self._render_import(dc=dc, csv_text=csv_text, source_label=source_label, errors=errors, status=400)
        result = self.store.import_rows(rows, data_class=dc, source_label=source_label)
        n_new, n_dup = len(result["created"]), len(result["duplicates"])
        msg = f"已导入 {n_new} 条；{n_dup} 条为原样重试、未重复写入" if n_dup else f"已导入 {n_new} 条"
        return self._redirect(f"/product-quantities?data_class={dc}&msg={quote(msg, safe='')}")
