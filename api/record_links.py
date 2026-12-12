"""采购公告与需求台账的只读关联。只识别连接器生成的完整公告地址。"""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from pigsy_scout import find_tender


class RelatedRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    kind: Literal["opportunity", "demand", "original", "repost"]
    reason: str


NOTICE = re.compile(re.escape(find_tender.NOTICE_URL) + r"[0-9]{6}-[0-9]{4}")
NOTICE_REASON = "同一份已核验的采购公告，唯一匹配。两边保留各自的核查与买家回执。"


def verified_notice(item: dict, evidence: list[dict]) -> bool:
    """地址须由冻结的、哈希复验成功的 release 生成。不能从多标段推断清单所指的具体标段。"""
    url = item["notice_url"]
    matches = [ev for ev in evidence if ev.get("release_id") == url.removeprefix(find_tender.NOTICE_URL)]
    if len(matches) != 1:
        return False
    ev = matches[0]
    if (not ev.get("verified") or ev.get("source") != find_tender.CONNECTOR
            or ev.get("notice_url") != url or not item.get("ocid") or ev.get("ocid") != item["ocid"]):
        return False
    try:
        raw = json.loads(ev["raw_json"])
        tender = raw["tender"]
        if raw["ocid"] != item["ocid"] or find_tender.notice_url(raw) != url or not isinstance(tender, dict):
            return False
        lots = tender.get("lots", [])
        if not isinstance(lots, list) or len(lots) > 1:
            return False
        lot = lots[0]["id"] if lots else None
        if lots and (not isinstance(lot, str) or not lot.strip()):
            return False
        if any(line.get("relatedLot") not in (None, lot) for line in tender.get("items", [])):
            return False
        return item.get("lot_id") == "*" or bool(lot and lot == item.get("lot_id"))
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
