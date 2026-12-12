"""商机身份：两条路径稳定引用的唯一推导处。

工作台商机与需求线索的 id 同构：前缀 + sha256(业务键) 十六进制的前 20 位，业务键的字段按固定顺序用换行连接、
UTF-8 编码。
- 工作台商机 wbop-：数据类 + 线索键（跨 Scout 去重后的一个潜在买家的一项需求）。
- 需求线索 dmd-：批次 id + 线索 id（文件导入的采购线）。

算法冻结：id 已写进深链（?selected=…）、动作登记 admin_opportunity_actions、内部核查记录的实体作用域，以及
资源中心与项目管理的关联引用。改前缀、字段顺序、编码或截断长度会让既有引用失联、历史计数错位；确需调整时
单独立项并配套迁移。验证事件 id 与去重规则不在这里。

调用方沿用原入口：api.opportunities.OpportunityCenter.opportunity_id、api.demand_center.entity_id。两个入口把
各自的前缀常量显式传入（类属性 OpportunityCenter.ID_PREFIX、模块常量 demand_center.ID_PREFIX），沿用原有的覆盖方式。
本模块只用标准库和同包的 metrics（归并组的规范成员规则），不反向依赖 API 包。

归并与稳定引用（D1）：加归并组会把采购条目的公告位置从裸键换成「来源:键」形式的规范成员，线索键随之改变，商机 id
也就变了。派生算法不动。归并前的线索键由 webfollow.pre_merge_lead_key 对该项发现本身求值（不加归并组时的键），
旧 id 由调用方用同一个入口派生，再由 alias_index 落到唯一认领它的现行商机。读取时只解析，不改写任何既有记录。
"""

import hashlib
import json

from . import metrics

WORKBENCH_OPPORTUNITY_PREFIX = "wbop-"
DEMAND_LEAD_PREFIX = "dmd-"
DIGEST_LENGTH = 20


def _derive(prefix: str, key: str) -> str:
    return prefix + hashlib.sha256(key.encode("utf-8")).hexdigest()[:DIGEST_LENGTH]


def workbench_opportunity_id(data_class: str, lead_key: str, *,
                             prefix: str = WORKBENCH_OPPORTUNITY_PREFIX) -> str:
    """工作台商机的稳定引用：数据类在前、线索键在后。"""

    return _derive(prefix, f"{data_class}\n{lead_key}")


def demand_lead_id(batch_id: str, lead_id: str, *, prefix: str = DEMAND_LEAD_PREFIX) -> str:
    """需求线索的稳定引用：批次 id 在前、线索 id 在后。"""

    return _derive(prefix, f"{batch_id}\n{lead_id}")


def has_merged_position(lead_key: str, merge_groups: list[list[str]]) -> bool:
    """线索键的公告位置是不是某个归并组的规范成员：这种键是加归并组之后才有的。

    未归并的采购条目、博主线与路径 B 的键返回 False，不需要再去还原归并前的引用。
    """

    try:
        parts = json.loads(lead_key)
    except ValueError:
        return False
    if not isinstance(parts, list) or not parts or not isinstance(parts[0], str):
        return False
    return parts[0] in metrics._alias_index(merge_groups or [])


def alias_index(earlier: dict[str, list[str]]) -> dict[str, str]:
    """归并前的商机引用 → 现行商机引用。

    earlier：现行商机引用 → 它自己的发现在归并前用过的引用（已是别的现行商机引用的不在其中，精确命中优先）。
    一个旧引用被两个现行商机认领时不建立别名：归并前的一条需求归并后拆成了两条，两边都不认，避免歧义串联。
    """

    claims: dict[str, set[str]] = {}
    for current, olds in earlier.items():
        for old in olds:
            claims.setdefault(old, set()).add(current)
    return {old: next(iter(owners)) for old, owners in claims.items() if len(owners) == 1}
