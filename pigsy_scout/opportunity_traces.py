"""商机在验证表之外的操作痕迹：一份只读判据（G2 LOT · D3，WIRE 让各入口共用）。

商机中心（组合根注入了视图，或像复算、测试那样直接构造）、旧首页与 W4.2 概览的 FollowStore 共用这一份。
任务与事件由枚举自己看；这里看动作登记、内部核查记录、可信资料、项目交接与收益评估，按读取时刻判，
归并前引用下的记录也算。只发 SELECT，不建表、不写库。
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from pathlib import Path
import sqlite3

from . import opportunity_identity, webfollow
from .workbench import WorkbenchError

# 可选业务表：还没建就是这项业务从未启用，没有这一类痕迹
NOTES_TABLE = "admin_verification_notes"
MATERIALS_TABLE = "admin_business_materials"
HANDOVER_TABLE = "webfollow_handovers"
ASSESSMENTS_TABLE = "web_assessments"
ACTIONS_TABLE = "admin_opportunity_actions"
OPPORTUNITY_MATERIAL_SCOPE = "workbench_opportunity"


@dataclass(frozen=True)
class TraceViews:
    """组合根注入的视图，签名与商机中心的同名属性一致；哪一类是 None 就读哪一类的表。"""

    notes: object = None  # (商机引用) -> 记录列表
    materials: object = None  # (范围, 业务键) -> 资料或 None
    handover: object = None  # (商机行) -> 项目定位块


def traced_refs(workbench, row: dict) -> list[str]:
    """这条商机可能留下操作痕迹的全部商机引用：现行引用在前，它的发现在归并前用过的引用在后（字典序）。

    规则同商机中心的归并前引用枚举（opportunities._earlier_refs）：只看这条商机自己的发现，
    不按整个归并组枚举；运行条目读不到的那项发现跳过。
    """

    data_class = row["data_class"]
    refs = [opportunity_identity.workbench_opportunity_id(data_class, row["lead_key"])]
    earlier = set()
    for discovery in row["discoveries"]:
        try:
            run = workbench.get_run(discovery["run_id"])
        except WorkbenchError:
            continue
        item = next((it for it in run.get("items") or [] if it["item_key"] == discovery["item_key"]), None)
        key = webfollow.pre_merge_lead_key(run, item)
        if key is not None and key != row["lead_key"]:
            earlier.add(opportunity_identity.workbench_opportunity_id(data_class, key))
    return [*refs, *sorted(earlier)]


def _traced(conn: sqlite3.Connection, table: str, where: str, params: list[tuple]) -> bool:
    """这类痕迹在表里有没有记录。表还没建（这项可选业务从未启用）就是没有这一类痕迹。"""

    exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
    if exists is None:
        return False
    return any(conn.execute(f"SELECT 1 FROM {table} WHERE {where} LIMIT 1", values).fetchone() is not None
               for values in params)


def operator_traces(db_path: str | Path, row: dict, *, refs: list[str],
                    views: TraceViews | None = None) -> bool | None:
    """这条商机在验证表之外有没有运营留下的操作痕迹。

    refs 是它可能留下痕迹的全部商机引用（见 traced_refs）：核查记录与动作登记按引用查，资料按
    「数据类/线索键」查，项目交接与收益评估按商机键查。views 里有的那一类用视图看，没有的读表。
    返回 True 有，False 确认没有，None 无法确认——任一处读不到就是 None，调用方据此照常计入。
    """

    try:
        with contextlib.closing(sqlite3.connect(str(db_path), timeout=30.0)) as conn:
            by_ref = [(ref,) for ref in refs]
            subject = f'{row["data_class"]}/{row["lead_key"]}'
            key = (row["opportunity_key"], row["data_class"])
            if views is not None and views.notes is not None:
                if any(views.notes(ref) for ref in refs):
                    return True
            elif _traced(conn, NOTES_TABLE, "entity_id = ?", by_ref):
                return True
            if views is not None and views.materials is not None:
                if views.materials(OPPORTUNITY_MATERIAL_SCOPE, subject) is not None:
                    return True
            elif _traced(conn, MATERIALS_TABLE, "scope = ? AND subject = ?",
                         [(OPPORTUNITY_MATERIAL_SCOPE, subject)]):
                return True
            if views is not None and views.handover is not None:
                handover = views.handover(row)
                if not isinstance(handover, dict):
                    return None
                if handover.get("stage") is not None:
                    return True
            elif _traced(conn, HANDOVER_TABLE, "opportunity_key = ? AND data_class = ?", [key]):
                return True
            if _traced(conn, ASSESSMENTS_TABLE, "opportunity_key = ? AND data_class = ?", [key]):
                return True
            if _traced(conn, ACTIONS_TABLE, "opportunity_id = ?", by_ref):
                return True
    except Exception:  # noqa: BLE001 - 读不出来就是无法确认，照常计入
        return None
    return False


def table_view(db_path: str | Path, workbench):
    """给没有注入视图的 FollowStore 用的操作痕迹视图：五类痕迹都读同一张工作台库。"""

    def view(row: dict) -> bool | None:
        return operator_traces(db_path, row, refs=traced_refs(workbench, row))

    return view
