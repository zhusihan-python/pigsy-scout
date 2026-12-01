"""在线采集：每轮一个固定有界的更新时间窗，跟随响应里的 next 到末页。

时间窗两端是来源接口的伦敦墙钟时间，含端点；接口要求上界严格大于下界。
下一轮从上一轮完成的上界起，边界上的记录会再次到达，由存储层按主键去重。
任何一页失败都整体报错、不产生部分结果；写库与推进进度由调用方放在同一事务里。
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
import http.client
import json
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import find_tender

SOURCE_ZONE = "Europe/London"  # 接口按伦敦本地时间解释 updatedFrom / updatedTo
TIMEOUT_SECONDS = 30
USER_AGENT = "pigsy-scout/0.1"


class HarvestError(Exception):
    """这一轮采集失败：请求、响应或分页链接任一环节出了问题。"""


@dataclass(frozen=True)
class Page:
    number: int
    url: str  # 实际请求的地址
    package: dict  # 该页的 release package


def source_now() -> datetime:
    """当前的伦敦墙钟时间，秒级。"""

    try:
        zone = ZoneInfo(SOURCE_ZONE)
    except ZoneInfoNotFoundError as exc:
        raise HarvestError(f"缺少时区数据 {SOURCE_ZONE}：{exc}") from None
    return datetime.now(zone).replace(tzinfo=None, microsecond=0)


def next_window(
    completed_to, *, initial_from: str, max_window_minutes: int, now: datetime
) -> tuple[str, str] | None:
    """下一轮的窗口：从已完成的上界（没有则从 initial_from）起到 min(now, 起点 + 上限)。

    返回 (updatedFrom, updatedTo)。起点不早于 now 时没有可采的区间，返回 None。
    """

    start = find_tender.parse_time(completed_to or initial_from)
    end = min(now, start + timedelta(minutes=max_window_minutes))
    if end <= start:  # 接口要求 updatedTo 严格大于 updatedFrom
        return None
    return find_tender.format_time(start), find_tender.format_time(end)


class OfficialRedirect(urllib.request.HTTPRedirectHandler):
    """重定向也只能留在官方 HTTPS 来源。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not find_tender.is_official(newurl):
            raise HarvestError(f"重定向到非官方来源：{newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


open_url = urllib.request.build_opener(OfficialRedirect).open


def http_get(url: str) -> bytes:
    """GET 一个地址并返回响应体；任何失败都转成 HarvestError。"""

    if not find_tender.is_official(url):
        raise HarvestError(f"拒绝请求非官方来源：{url}")
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    try:
        with open_url(request, timeout=TIMEOUT_SECONDS) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        retry_after = exc.headers.get("Retry-After") if exc.headers else None
        hint = f"（Retry-After {retry_after}）" if retry_after else ""
        raise HarvestError(f"HTTP {exc.code}{hint}　{url}") from None
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
        raise HarvestError(f"{type(exc).__name__}: {exc}　{url}") from None


def collect(
    updated_from: str, updated_to: str, *, stages: str, page_size: int, fetch=None
) -> list[Page]:
    """请求整个窗口的所有页。中途任何一页出错都抛 HarvestError，不返回部分结果。

    fetch 默认是 http_get；测试可以换成一个按地址返回响应体的函数。
    """

    fetch = fetch or http_get
    first_url = find_tender.page_url(
        stages=stages, updated_from=updated_from, updated_to=updated_to, limit=page_size
    )
    url, requested, pages = first_url, set(), []
    while url:
        number = len(pages) + 1
        if url in requested:
            raise HarvestError(f"第 {number} 页的 next 链接回到已请求过的地址：{url}")
        requested.add(url)
        try:
            package = json.loads(fetch(url))
        except HarvestError as exc:
            raise HarvestError(f"第 {number} 页请求失败：{exc}") from None
        except ValueError as exc:  # 响应体不是 UTF-8 JSON
            raise HarvestError(f"第 {number} 页的响应不是合法 JSON：{exc}") from None
        if not isinstance(package, dict):
            raise HarvestError(f"第 {number} 页的响应不是一个 JSON 对象（OCDS release package）")
        pages.append(Page(number, url, package))

        # links 缺失才是末页；字段存在就必须是对象，错型（空数组、空字符串、false、0）
        # 一律整窗失败，否则会把没采完的窗口当成已采完
        if "links" not in package:
            break  # 末页没有 links；满页不代表还有下一页
        links = package["links"]
        if not isinstance(links, dict):
            raise HarvestError(f"第 {number} 页的 links 不是对象")
        link = links.get("next")
        if link is None:  # 末页没有 next
            break
        try:
            url = find_tender.next_url(link, first_url)
        except ValueError as exc:
            raise HarvestError(f"第 {number} 页的 next 链接不可用：{exc}") from None
    return pages
