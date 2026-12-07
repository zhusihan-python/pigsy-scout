"""UI 2.0 只读 API 的合成样例与查询口径（M2）。

全部数据为人工构造，不读任何数据库、配置或外部来源。样例冻结在 AS_OF：`today` 指北京时间下
AS_OF 所在的自然日，这样样例、汇总和前端截图在任何日期重看都一致。
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

AS_OF = datetime(2026, 12, 7, 2, 0, 0, tzinfo=timezone.utc)
BEIJING = ZoneInfo("Asia/Shanghai")
PATH_TYPES = ("procurement", "creator")
STATUSES = ("pending", "passed", "rejected", "verified")
SORTS = ("created_at", "title")
ORDERS = ("asc", "desc")

# 采集流程（Scout）样例：status 为 active 的计入 active_scouts。
SCOUTS = (
    {"id": "scout-procurement-eu", "name": "欧盟采购询价 · 合成", "status": "active"},
    {"id": "scout-procurement-us", "name": "北美采购询价 · 合成", "status": "active"},
    {"id": "scout-creator-diyc", "name": "DIY 博主需求 · 合成", "status": "active"},
    {"id": "scout-creator-led", "name": "灯带定制需求 · 合成", "status": "active"},
    {"id": "scout-procurement-uk", "name": "英国采购询价 · 合成", "status": "paused"},
)

# 来源健康样例：名称标明合成，status 取 ok / degraded / error。
SOURCES = (
    {"name": "采购询价来源 A（合成）", "status": "ok"},
    {"name": "采购询价来源 B（合成）", "status": "degraded"},
    {"name": "博主需求来源 C（合成）", "status": "ok"},
)

# (id, title, path_type, status, created_at UTC, scout_id, summary)
_ROWS = (
    ("demo-opp-001", "芬兰公用设施采购 USB-C 桌面充电站 400 套", "procurement", "pending",
     "2026-12-07T01:20:00Z", "scout-procurement-eu", "询价要求含数量、目的地和 30 天交期；等待核对起订量与到手价。"),
    ("demo-opp-002", "加拿大高校求购实验室线性电源 60 台", "procurement", "pending",
     "2026-12-07T00:45:00Z", "scout-procurement-us", "需求明确、付款方为高校采购部；缺少规格附件，已派核实任务。"),
    ("demo-opp-003", "德国社区报社招徕定制帆布袋 1200 个", "procurement", "passed",
     "2026-12-06T22:10:00Z", "scout-procurement-eu", "起订量与打样成本已核对，净收益区间为暂定假设。"),
    ("demo-opp-004", "DIY 论坛成员求做铝型材工作台连接件", "creator", "pending",
     "2026-12-06T18:30:00Z", "scout-creator-diyc", "受众帖表达兴趣；尚未确认博主规格与采购意愿。"),
    ("demo-opp-005", "美国州立机构寻源工业级以太网线缆", "procurement", "rejected",
     "2026-12-06T17:00:00Z", "scout-procurement-us", "用途属于禁止项，硬规则阻断后续商业动作。"),
    ("demo-opp-006", "灯带博主征集可调色温控制器外壳", "creator", "pending",
     "2026-12-06T16:30:00Z", "scout-creator-led", "北京时间 12 月 7 日凌晨入池；仅一条证据，等待第二条独立证据。"),
    ("demo-opp-007", "荷兰中小学采购教室无线投屏器 90 台", "procurement", "verified",
     "2026-12-06T15:50:00Z", "scout-procurement-eu", "买家已确认需求并按时收到有效报价，要求寄样。"),
    ("demo-opp-008", "DIY 频道征集桌面级 PCB 小批量打样", "creator", "passed",
     "2026-12-06T11:05:00Z", "scout-creator-diyc", "首批数量与博主采购价明确；净收益为暂定假设，待 Demo 反馈。"),
    ("demo-opp-009", "爱尔兰医院后勤询价防滑地垫 500 平方米", "procurement", "pending",
     "2026-12-06T09:40:00Z", "scout-procurement-eu", "付款方可识别；物流与税费两项成本仍未知。"),
    ("demo-opp-010", "新西兰环保组织求购再生纸质笔记本 3000 本", "procurement", "rejected",
     "2026-12-06T08:15:00Z", "scout-procurement-us", "买家明确否认需求，记录为淘汰。"),
    ("demo-opp-011", "木工博主求定制黄铜标牌 80 片", "creator", "pending",
     "2026-12-06T05:00:00Z", "scout-creator-diyc", "粉丝在评论区表达兴趣 31 条；博主尚未回复规格。"),
    ("demo-opp-012", "瑞典市政采购户外防水接线盒 700 个", "procurement", "passed",
     "2026-12-06T02:30:00Z", "scout-procurement-eu", "交期 45 天可满足；净收益区间偏宽，跟单成本待确认。"),
    ("demo-opp-013", "日本创客社群征集 3D 打印耗材收纳架", "creator", "pending",
     "2026-12-06T01:10:00Z", "scout-creator-diyc", "证据为转载帖，独立证据数计 1。"),
    ("demo-opp-014", "比利时物流公司询价车载支架 1500 个", "procurement", "pending",
     "2026-12-05T23:55:00Z", "scout-procurement-eu", "数量大、交期紧；峰值资金占用待估算。"),
    ("demo-opp-015", "灯带爱好者求做可寻址灯珠测试板", "creator", "rejected",
     "2026-12-05T20:20:00Z", "scout-creator-led", "关键条件缺失且超时未补入证据，按规则淘汰。"),
    ("demo-opp-016", "澳大利亚教育机构采购实验室防溅插座 220 个", "procurement", "passed",
     "2026-12-05T16:45:00Z", "scout-procurement-us", "起订量满足；认证成本为历史数据。"),
    ("demo-opp-017", "DIY 博主征集亚克力展示盒小批量", "creator", "passed",
     "2026-12-05T13:00:00Z", "scout-creator-diyc", "规格与采购意愿已确认，已安排效果图任务。"),
    ("demo-opp-018", "葡萄牙连锁超市询价可重复使用购物袋 5000 个", "procurement", "pending",
     "2026-12-05T10:30:00Z", "scout-procurement-eu", "需求强度高；供应商报价尚未收到。"),
    ("demo-opp-019", "DIY 论坛征集树莓派散热外壳", "creator", "pending",
     "2026-12-05T06:15:00Z", "scout-creator-diyc", "帖子互动量偏低，需求强度待核实。"),
    ("demo-opp-020", "DIY 论坛征集树莓派散热外壳", "creator", "rejected",
     "2026-12-05T06:15:00Z", "scout-creator-diyc", "与另一条样例同名、同入池时间，用于核对次排序 id。"),
    ("demo-opp-021", "奥地利市政采购公园长椅五金件 400 套", "procurement", "verified",
     "2026-12-04T21:50:00Z", "scout-procurement-eu", "买家确认并推进到试单。"),
    ("demo-opp-022", "新加坡创客求做 PCB 焊接辅助夹具", "creator", "pending",
     "2026-12-04T18:00:00Z", "scout-creator-diyc", "仅一条受众信号，付款方尚不明确。"),
    ("demo-opp-023", "意大利农场合作社询价温室传感器外壳 600 个", "procurement", "passed",
     "2026-12-04T12:25:00Z", "scout-procurement-eu", "打样已完成；包装与物流成本为实报。"),
    ("demo-opp-024", "DIY 频道征集定制键盘键帽 200 套", "creator", "pending",
     "2026-12-04T08:40:00Z", "scout-creator-diyc", "首批数量已明确；设计费未知。"),
    ("demo-opp-025", "瑞士药店连锁询价便携药盒 900 个", "procurement", "rejected",
     "2026-12-03T22:05:00Z", "scout-procurement-eu", "用途触及禁止项。"),
    ("demo-opp-026", "灯带博主求做迷你调光器", "creator", "pending",
     "2026-12-03T15:30:00Z", "scout-creator-led", "证据缺口：未识别付款方。"),
    ("demo-opp-027", "丹麦自行车俱乐部采购反光贴片 2000 张", "procurement", "passed",
     "2026-12-03T09:00:00Z", "scout-procurement-us", "金额小、核实成本低。"),
    ("demo-opp-028", "DIY 论坛征集磁吸工具架", "creator", "pending",
     "2026-12-02T19:20:00Z", "scout-creator-diyc", "观察期未满，暂不计入确认率分母。"),
    ("demo-opp-029", "波兰建筑公司询价安全帽内衬 1800 个", "procurement", "pending",
     "2026-12-02T10:10:00Z", "scout-procurement-eu", "已联系买家，等待回复。"),
    ("demo-opp-030", "灯带爱好者征集防水灯带接头", "creator", "pending",
     "2026-12-01T13:45:00Z", "scout-creator-led", "帖子已归并两条独立证据。"),
)

OPPORTUNITIES = tuple(
    {
        "id": row[0], "title": row[1], "path_type": row[2], "status": row[3],
        "created_at": row[4], "_scout_id": row[5], "summary": row[6],
    }
    for row in _ROWS
)


def beijing_today(as_of: datetime = AS_OF) -> date:
    """as_of 所在的北京自然日。"""
    return as_of.astimezone(BEIJING).date()


def day_bounds_utc(day: date) -> tuple[datetime, datetime]:
    """北京自然日 [day 00:00, day+1 00:00) 对应的 UTC 半开区间。"""
    start = datetime.combine(day, time.min, tzinfo=BEIJING)
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


def is_today(created_at: str, as_of: datetime = AS_OF) -> bool:
    start, end = day_bounds_utc(beijing_today(as_of))
    return start <= datetime.fromisoformat(created_at.replace("Z", "+00:00")) < end


def list_opportunities(
    *,
    q: str | None = None,
    path_type: str | None = None,
    status: str | None = None,
    today_only: bool = False,
    active_only: bool = False,
    page: int = 1,
    page_size: int = 20,
    sort: str = "created_at",
    order: str = "desc",
) -> dict:
    """按契约筛选、排序并分页；越界页返回空 items，total 不变。"""
    rows = list(OPPORTUNITIES)
    if q and q.strip():
        needle = q.strip().casefold()
        rows = [r for r in rows if needle in r["title"].casefold() or needle in r["summary"].casefold()]
    if path_type:
        rows = [r for r in rows if r["path_type"] == path_type]
    if status:
        rows = [r for r in rows if r["status"] == status]
    if today_only:
        rows = [r for r in rows if is_today(r["created_at"])]
    if active_only:
        rows = [r for r in rows if r["status"] != "rejected"]

    def primary(row: dict):
        if sort == "title":
            return row["title"]
        return datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))

    # 先按 id 升序，再做稳定排序：主键相同的行始终按 id 升序。
    rows.sort(key=lambda r: r["id"])
    rows.sort(key=primary, reverse=order == "desc")

    start = (page - 1) * page_size
    items = [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows[start:start + page_size]]
    return {"items": items, "total": len(rows), "page": page, "page_size": page_size}


def tasks() -> list[dict]:
    """任务由商机派生：task.id 即商机 id，淘汰的商机不派任务。"""
    out = []
    for row in OPPORTUNITIES:
        if row["status"] == "rejected":
            continue
        created = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00")).astimezone(BEIJING)
        status = {"pending": "open", "passed": "in_progress", "verified": "done"}[row["status"]]
        out.append({"id": row["id"], "title": row["title"], "due_date": (created + timedelta(days=7)).date().isoformat(), "status": status})
    return out


def overview() -> dict:
    """汇总一律基于未筛选的全部样例，与 opportunities 各筛选的 total 口径一致。"""
    rows = list(OPPORTUNITIES)
    count = lambda predicate: sum(1 for r in rows if predicate(r))
    return {
        "active_scouts": sum(1 for s in SCOUTS if s["status"] == "active"),
        "total_scouts": len(SCOUTS),
        "active_count": count(lambda r: r["status"] != "rejected"),
        "new_today": count(lambda r: is_today(r["created_at"])),
        "pending_count": count(lambda r: r["status"] == "pending"),
        "sources": [dict(s) for s in SOURCES],
        "tasks": tasks(),
        "funnel": {
            "entered": len(rows),
            "passed": count(lambda r: r["status"] in ("passed", "verified")),
            "pending": count(lambda r: r["status"] == "pending"),
            "rejected": count(lambda r: r["status"] == "rejected"),
            "verified": count(lambda r: r["status"] == "verified"),
        },
    }
