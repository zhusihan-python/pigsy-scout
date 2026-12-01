"""Find a Tender（英国政府采购公告）连接器。

数据是 OCDS 1.1 release package；公告原页按 release ID 定位。
在线采集只请求下面的官方接口，响应里的分页链接也必须落在同一来源的同一接口上。
"""

from datetime import datetime
import re
from urllib.parse import parse_qsl, urlencode, urlsplit

NOTICE_URL = "https://www.find-tender.service.gov.uk/Notice/"
API_URL = "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
# 接口一次只接受一个阶段。逗号列表不表示“或”：stages=planning,tender 实测返回 0 条。
STAGES = ("planning", "tender", "award")
CONNECTOR = "find_tender"
# 接口用的无时区时间，按伦敦本地时间解释（实测，接口文档没有写）
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"

_ORIGIN = urlsplit(API_URL)
_MOMENT = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
_CURSOR = re.compile(r"[A-Za-z0-9=]{1,300}")  # 接口文档给出的字符集与最大长度


def notice_url(release: dict) -> str:
    return NOTICE_URL + str(release["id"])


def parse_time(text) -> datetime:
    """接口时间文本 → 无时区的伦敦墙钟时间；格式或日期不对时抛 ValueError。"""

    if not isinstance(text, str) or not _MOMENT.fullmatch(text):
        raise ValueError(f"不是 YYYY-MM-DDTHH:MM:SS 格式：{text!r}")
    return datetime.strptime(text, TIME_FORMAT)


def format_time(moment: datetime) -> str:
    return moment.strftime(TIME_FORMAT)


def page_url(*, stages, updated_from, updated_to, limit, cursor=None) -> str:
    """一轮里每个请求的地址：窗口参数固定不变，翻页只多一个 cursor。"""

    query = {
        "limit": limit,
        "stages": stages,
        "updatedFrom": updated_from,
        "updatedTo": updated_to,
    }
    if cursor is not None:
        query["cursor"] = cursor
    return f"{API_URL}?{urlencode(query, safe=':')}"


def is_official(url: str) -> bool:
    """只认官方主机上的 HTTPS 地址，不带端口、用户名或密码。"""

    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname == _ORIGIN.hostname
        and port in (None, 443)
        and parts.username is None
        and parts.password is None
    )


def next_url(link, first_url: str) -> str:
    """核对响应里的 next 链接是同一查询的下一页，原样返回供请求；不对时抛 ValueError。"""

    if not isinstance(link, str) or not link:
        raise ValueError("next 不是非空字符串")
    parts = urlsplit(link)
    if not is_official(link) or parts.path != _ORIGIN.path or parts.fragment:
        raise ValueError("不是官方 HTTPS 来源上的同一接口")
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("查询参数重复")
    query = dict(pairs)
    expected = dict(parse_qsl(urlsplit(first_url).query))
    for key, value in expected.items():
        if query.get(key) != value:
            raise ValueError(f"{key} 与本轮请求不一致：{query.get(key)!r}")
    if set(query) != set(expected) | {"cursor"}:
        raise ValueError("查询参数与首轮请求不一致")
    if not _CURSOR.fullmatch(query["cursor"]):
        raise ValueError(f"cursor 缺失或格式不符：{query['cursor']!r}")
    return link
