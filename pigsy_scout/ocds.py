"""OCDS 1.1 release package 解析：一个 release 是一条公告证据。

只做与来源无关的字段映射；公告原页链接等来源规则由连接器通过 notice_url 注入。
字段类型依据 OCDS 1.1.5 的 release schema 与 release package schema。
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from typing import Callable

SUPPORTED_VERSION = "1.1"


class OcdsError(Exception):
    """来源包不符合本工具依赖的 OCDS 结构。"""


@dataclass(frozen=True)
class Evidence:
    """一条公告证据，按来源、OCID、release ID 唯一。"""

    source: str
    ocid: str
    release_id: str
    release_date: str  # 来源时间，规范为 UTC
    notice_url: str | None  # 回溯原公告的路径
    package_uri: str | None  # 产出该证据的来源包链接
    license: str | None  # 授权记录引用
    buyer_id: str | None
    buyer_name: str | None
    tender_id: str | None
    title: str | None
    tender_status: str | None
    amount: float | None
    currency: str | None
    tender_period_end: str | None  # 投标截止；带时区的值规范为 UTC，其余原样保留
    raw_json: str  # 原始 release JSON


def format_utc(moment: datetime) -> str:
    """带时区的时间写成 `2026-11-27T13:50:06Z`。"""

    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def load_package(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            package = json.load(handle)
    except UnicodeDecodeError:
        raise OcdsError(f"{path} 不是 UTF-8 文本") from None
    except json.JSONDecodeError as exc:
        raise OcdsError(f"{path} 不是合法 JSON：{exc}") from None
    if not isinstance(package, dict):
        raise OcdsError(f"{path} 应为一个 JSON 对象（OCDS release package）")
    return package


def parse_package(
    package: dict, *, source: str, notice_url: Callable[[dict], str | None]
) -> list[Evidence]:
    """整包解析，任何一条 release 不合规都整体报错，不产生部分结果。"""

    version = package.get("version")
    if version != SUPPORTED_VERSION:
        raise OcdsError(f"来源包 OCDS 版本为 {version!r}，本工具只核对过 {SUPPORTED_VERSION}")
    releases = package.get("releases")
    if not isinstance(releases, list):
        raise OcdsError("来源包缺少 releases 数组")
    package_uri = _text(package.get("uri"), "uri")
    data_license = _text(package.get("license"), "license")
    return [
        _parse_release(
            release,
            index,
            source=source,
            notice_url=notice_url,
            package_uri=package_uri,
            license=data_license,
        )
        for index, release in enumerate(releases, start=1)
    ]


def _parse_release(release, index, *, source, notice_url, package_uri, license) -> Evidence:
    where = f"第 {index} 条 release"
    if not isinstance(release, dict):
        raise OcdsError(f"{where} 不是对象")
    ocid = _text(release.get("ocid"), f"{where} ocid", required=True)
    release_id = _identifier(release.get("id"), f"{where} id", required=True)
    release_date = _moment(release.get("date"), f"{where} date")

    buyer = _object(release.get("buyer"), f"{where} buyer")
    tender = _object(release.get("tender"), f"{where} tender")
    value = _object(tender.get("value"), f"{where} tender.value")
    period = _object(tender.get("tenderPeriod"), f"{where} tender.tenderPeriod")

    return Evidence(
        source=source,
        ocid=ocid,
        release_id=release_id,
        release_date=release_date,
        notice_url=notice_url(release),
        package_uri=package_uri,
        license=license,
        buyer_id=_identifier(buyer.get("id"), f"{where} buyer.id"),
        buyer_name=_text(buyer.get("name"), f"{where} buyer.name"),
        tender_id=_identifier(tender.get("id"), f"{where} tender.id"),
        title=_text(tender.get("title"), f"{where} tender.title"),
        tender_status=_text(tender.get("status"), f"{where} tender.status"),
        amount=_number(value.get("amount"), f"{where} tender.value.amount"),
        currency=_text(value.get("currency"), f"{where} tender.value.currency"),
        tender_period_end=_deadline(period.get("endDate"), f"{where} tender.tenderPeriod.endDate"),
        raw_json=json.dumps(release, ensure_ascii=False),
    )


def _object(value, where) -> dict:
    """OCDS 的可选对象缺失时按空对象处理。"""

    if value is None:
        return {}
    if not isinstance(value, dict):
        raise OcdsError(f"{where} 应为对象")
    return value


def _text(value, where, *, required=False):
    if value is None:
        if required:
            raise OcdsError(f"{where} 缺失")
        return None
    if not isinstance(value, str):
        raise OcdsError(f"{where} 应为字符串，实际为 {type(value).__name__}")
    if required and not value:
        raise OcdsError(f"{where} 不能为空")
    return value


def _identifier(value, where, *, required=False):
    """OCDS 的 id 允许字符串或整数，统一存为文本。只有 release ID 必填。"""

    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    return _text(value, where, required=required)


def _number(value, where):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OcdsError(f"{where} 应为数字，实际为 {type(value).__name__}")
    return float(value)


def _moment(value, where) -> str:
    """决定当前状态先后顺序的时间，必须是带时区的 ISO 8601 时间。"""

    text = _text(value, where, required=True)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise OcdsError(f"{where} 不是 ISO 8601 时间：{text!r}") from None
    if moment.tzinfo is None:
        raise OcdsError(f"{where} 缺少时区：{text!r}")
    return format_utc(moment)


def _deadline(value, where):
    """截止时间只用于展示：带时区的值规范为 UTC，其余（如只有日期）原样保留。"""

    text = _text(value, where)
    if text is None:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return text
    return format_utc(moment) if moment.tzinfo else text
