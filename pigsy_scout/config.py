"""JSON 配置加载与校验。相对路径按当前工作目录解析。"""

from dataclasses import dataclass
import json
import math
from pathlib import Path

from . import find_tender
from .ranking import CREATOR_MODEL_ID, DIMENSIONS, MODEL_IDS


OPERATOR_CONNECTOR = "operator"  # 运营输入文件的来源标识：没有公告来源，不入池
# 路径 B 按条件发现博主：只读平台品牌发现工具的合规导出文件，不调用平台接口
CREATOR_DISCOVERY_CONNECTOR = "creator_discovery"
# 路径 B YouTube 公开只读查询：仅调用官方 YouTube Data API v3
YOUTUBE_PUBLIC_CONNECTOR = "youtube_public_api"
CREATOR_CONNECTORS = (OPERATOR_CONNECTOR, CREATOR_DISCOVERY_CONNECTOR, YOUTUBE_PUBLIC_CONNECTOR)  # 路径 B 可用的连接器


class ConfigError(Exception):
    """配置无法使用：文件读不了、不是对象、缺字段、多字段或类型不符。"""


@dataclass(frozen=True)
class Api:
    """在线采集参数。stages 一次只能填一个阶段；initial_from 是伦敦墙钟时间。"""

    stages: str
    page_size: int  # 每页条数，接口上限 100
    initial_from: str  # 没有进度时的 updatedFrom
    max_window_minutes: int  # 一轮窗口的最大宽度，落后的区间分多轮采


@dataclass(frozen=True)
class RuleConfig:
    """一条筛选规则的配置。"""

    id: str
    version: str
    enabled: bool = True


@dataclass(frozen=True)
class Screening:
    """筛选配置：声明启用的规则及版本。"""

    rules: tuple[RuleConfig, ...]


@dataclass(frozen=True)
class Ranking:
    """M2.2 采购排序配置：粗排权重、供给适配映射与默认输入文件。"""

    model_id: str
    inputs: str | None  # 默认输入文件路径，可被 --inputs 覆盖；运营文件配置取 source.operator_file
    weights: dict  # 四维权重，键固定为 ranking.DIMENSIONS
    supply_fit_scores: dict  # 类别 → 0–1 分
    coarse_pass_min: float = 0.5


@dataclass(frozen=True)
class Validation:
    """M3.1 验证任务配置：报价时限（小时），从需求确认时刻起算。"""

    quote_deadline_hours: int


@dataclass(frozen=True)
class Config:
    path: str
    version: str  # 配置版本，随每条证据保存
    connector: str  # 来源标识，入池后是证据键的第一部分；运营文件配置为 operator
    replay_file: str | None  # 回放：读一个 release package 文件
    api: Api | None  # 在线采集；与 replay_file 必须二选一
    operator_file: str | None  # 仅供 rank 的运营输入文件；不入池、不使用数据库
    database: str | None  # 运营文件配置没有库
    screening: Screening | None = None
    ranking: Ranking | None = None
    validation: Validation | None = None


def load(path: str) -> Config:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ConfigError(f"配置文件 {path} 不是 UTF-8 文本") from None
    except OSError as exc:
        raise ConfigError(f"读不了配置文件 {path}：{exc.strerror or exc}") from None
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path} 不是合法 JSON：{exc}") from None
    return _parse(raw, path)


def _parse(raw, path) -> Config:
    top = _object(
        raw, {"version", "source"}, path,
        optional={"database", "screening", "ranking", "validation"},
    )
    where = f"{path} 的 source"
    if not isinstance(top["source"], dict):
        raise ConfigError(f"{where} 应为对象")
    # 三种来源的字段不混用：source 里恰好提供 replay_file、api、operator_file 之一
    modes = {"replay_file", "api", "operator_file"} & top["source"].keys()
    if len(modes) != 1:
        raise ConfigError(
            f"{where} 须恰好提供 replay_file（回放）、api（在线采集）或 operator_file"
            "（仅供 rank 的运营输入文件）之一"
        )
    source = _object(top["source"], {"connector", modes.pop()}, where)
    screening = (
        _screening(top["screening"], f"{path} 的 screening")
        if "screening" in top
        else None
    )
    ranking = _ranking(top["ranking"], f"{path} 的 ranking") if "ranking" in top else None
    validation = (
        _validation(top["validation"], f"{path} 的 validation") if "validation" in top else None
    )
    if validation is not None and ranking is None:
        raise ConfigError(f"{path}：validation 段以 ranking 段为前提（验证任务复用排序门禁）")
    common = {
        "path": path,
        "version": _text(top["version"], f"{path} 的 version"),
        "connector": _text(source["connector"], f"{where}.connector"),
        "database": (
            _text(top["database"], f"{path} 的 database") if "database" in top else None
        ),
        "screening": screening,
        "ranking": ranking,
        "validation": validation,
    }
    if "operator_file" in source:
        # 运营文件配置：只有 rank 使用；模型必须是博主模型，且不声明未使用的库
        operator_file = _text(source["operator_file"], f"{where}.operator_file")
        if ranking is None or ranking.model_id != CREATOR_MODEL_ID:
            raise ConfigError(
                f"{path} 的 source.operator_file 只用于 ranking.model_id={CREATOR_MODEL_ID}，"
                f"实际为 {ranking.model_id if ranking else '缺少 ranking 段'}"
            )
        if common["connector"] != OPERATOR_CONNECTOR:
            # 来源标识必须如实：运营文件不是任何公告来源
            raise ConfigError(
                f"{where}.connector 为 {common['connector']!r}；operator_file 配置只能是 "
                f"{OPERATOR_CONNECTOR!r}"
            )
        if common["database"] is not None and validation is None:
            # M3.1 起：只有声明了 validation 段（验证任务要落库）才允许带 database
            raise ConfigError(
                f"{path}：operator_file 配置由 rank 直接读取运营输入文件，不使用数据库，"
                "不应声明 database"
            )
        return Config(**common, replay_file=None, operator_file=operator_file, api=None)
    if common["database"] is None:
        raise ConfigError(f"{path} 缺少字段：database")
    if "replay_file" in source:
        replay = _text(source["replay_file"], f"{where}.replay_file")
        return Config(**common, replay_file=replay, operator_file=None, api=None)
    return Config(
        **common, replay_file=None, operator_file=None, api=_api(source["api"], f"{where}.api")
    )


def _screening(raw, where) -> Screening:
    section = _object(raw, {"rules"}, where)
    rules_raw = section["rules"]
    if not isinstance(rules_raw, list) or not rules_raw:
        raise ConfigError(f"{where}.rules 应为非空数组")
    rules = []
    seen_ids = set()
    for index, item in enumerate(rules_raw, start=1):
        item_where = f"{where}.rules[{index}]"
        rule = _object(item, {"id", "version"}, item_where, optional={"enabled"})
        rule_id = _text(rule["id"], f"{item_where}.id")
        if rule_id in seen_ids:
            raise ConfigError(f"{where}.rules 重复配置规则：{rule_id}")
        seen_ids.add(rule_id)
        enabled = rule.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ConfigError(f"{item_where}.enabled 应为布尔值")
        rules.append(
            RuleConfig(
                id=rule_id,
                version=_text(rule["version"], f"{item_where}.version"),
                enabled=enabled,
            )
        )
    return Screening(rules=tuple(rules))


def _ranking(raw, where) -> Ranking:
    section = _object(
        raw,
        {"model_id", "weights", "supply_fit_scores"},
        where,
        optional={"inputs", "coarse_pass_min"},
    )
    model_id = _text(section["model_id"], f"{where}.model_id")
    if model_id not in MODEL_IDS:
        raise ConfigError(
            f"{where}.model_id 为 {model_id!r}，目前只支持 {' / '.join(MODEL_IDS)}"
        )
    weights_raw = _object(section["weights"], set(DIMENSIONS), f"{where}.weights")
    weights = {
        dim: _positive_number(weights_raw[dim], f"{where}.weights.{dim}") for dim in DIMENSIONS
    }
    if not math.isfinite(sum(weights.values())):
        raise ConfigError(f"{where}.weights 四维之和不是有限数：请缩小权重量级")
    scores_raw = section["supply_fit_scores"]
    if not isinstance(scores_raw, dict) or not scores_raw:
        raise ConfigError(f"{where}.supply_fit_scores 应为非空对象")
    scores = {
        _text(key, f"{where}.supply_fit_scores 键"): _score(
            value, f"{where}.supply_fit_scores.{key}"
        )
        for key, value in scores_raw.items()
    }
    coarse_min = section.get("coarse_pass_min", 0.5)
    if (
        isinstance(coarse_min, bool)
        or not isinstance(coarse_min, (int, float))
        or not math.isfinite(coarse_min)
        or not (0 <= coarse_min <= 1)
    ):
        raise ConfigError(f"{where}.coarse_pass_min 应为 0–1 的数字")
    return Ranking(
        model_id=model_id,
        inputs=_text(section["inputs"], f"{where}.inputs") if "inputs" in section else None,
        weights=weights,
        supply_fit_scores=scores,
        coarse_pass_min=float(coarse_min),
    )


def _validation(raw, where) -> Validation:
    section = _object(raw, {"quote_deadline_hours"}, where)
    return Validation(
        quote_deadline_hours=_integer(
            section["quote_deadline_hours"], f"{where}.quote_deadline_hours", 1, 24 * 365
        )
    )


def _positive_number(value, where) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where} 应为正数")
    if not math.isfinite(value):
        raise ConfigError(f"{where} 必须是有限数，不能是 NaN 或无穷")
    if value <= 0:
        raise ConfigError(f"{where} 应为正数")
    return float(value)


def _score(value, where) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not (0 <= value <= 1)
    ):
        raise ConfigError(f"{where} 应为 0–1 的数字")
    return float(value)


def _api(raw, where) -> Api:
    api = _object(raw, {"stages", "page_size", "initial_from", "max_window_minutes"}, where)
    return Api(
        stages=_text(api["stages"], f"{where} 的 stages"),
        page_size=_integer(api["page_size"], f"{where} 的 page_size", 1, 100),
        initial_from=_moment(api["initial_from"], f"{where} 的 initial_from"),
        max_window_minutes=_integer(
            api["max_window_minutes"], f"{where} 的 max_window_minutes", 1, 10**6
        ),
    )


def _object(value, keys, where, *, optional=frozenset()) -> dict:
    """只接受约定字段的对象，缺必填或多出未知字段都报错，避免配置写错却无人察觉。"""

    if not isinstance(value, dict):
        raise ConfigError(f"{where} 应为对象")
    allowed = keys | optional
    missing = sorted(keys - value.keys())
    unknown = sorted(value.keys() - allowed)
    if missing:
        raise ConfigError(f"{where} 缺少字段：{', '.join(missing)}")
    if unknown:
        raise ConfigError(f"{where} 有未知字段：{', '.join(unknown)}")
    return value


def _text(value, where) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where} 应为非空字符串")
    return value


def _integer(value, where, low, high) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ConfigError(f"{where} 应为 {low}–{high} 的整数")
    return value


def _moment(value, where) -> str:
    text = _text(value, where)
    try:
        find_tender.parse_time(text)
    except ValueError as exc:
        raise ConfigError(f"{where} {exc}") from None
    return text
