"""命令行入口。

run：读取来源包并入池，手动触发与以后的定时触发共用。按配置走回放或在线采集。
list：列出待筛选流程。show：查看一条流程的当前状态和全部证据。

退出码：0 成功；1 是 show 找不到流程（未捕获的异常也是 1，附 traceback）；
2 是配置、来源包、文件、数据库或在线采集错误。
"""

import argparse
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import sys

from . import creator, find_tender, harvest, metrics, ocds, ranking, report, rules, store, validation, web
from .config import ConfigError, load
from .webstore import WebStoreError

# 来源标识 → 公告原页规则；新增来源时在此登记
NOTICE_URL_RULES = {find_tender.CONNECTOR: find_tender.notice_url}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pigsy-scout", description="Pigsy Scout：商机探测与验证工作台"
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    run = commands.add_parser("run", help="读取来源包并入池")
    _add_common(run)
    run.add_argument(
        "--input", help="回放指定的 release package 文件，代替配置里的 source.replay_file"
    )
    run.add_argument(
        "--observed-at",
        dest="observed_at",
        help="回放：显式固定入池观察时点（带时区 ISO 8601，如 2026-11-30T03:00:00Z），使回放夹具独立于本机时钟",
    )
    run.add_argument(
        "--from", dest="window_from",
        help="在线采集：手动指定窗口起点 YYYY-MM-DDTHH:MM:SS（伦敦时间），与 --to 成对，不改动进度",
    )
    run.add_argument(
        "--to", dest="window_to",
        help="在线采集：手动指定窗口终点 YYYY-MM-DDTHH:MM:SS（伦敦时间）",
    )
    run.set_defaults(handler=command_run)

    lister = commands.add_parser("list", help="列出待筛选流程，按当前公告时间倒序")
    _add_common(lister)
    lister.set_defaults(handler=command_list)

    shower = commands.add_parser("show", help="查看一条流程的当前状态和全部证据")
    _add_common(shower)
    shower.add_argument("ocid", help="流程的 OCID")
    shower.add_argument("--raw", action="store_true", help="附上每条证据的原始 JSON")
    shower.set_defaults(handler=command_show)

    screener = commands.add_parser("screen", help="按配置执行筛选硬规则（截止时间）")
    _add_common(screener)
    screener.add_argument(
        "--at",
        dest="evaluated_at",
        help="评估时点，带时区的 ISO 8601 时间（如 2026-12-11T12:00:00Z）；省略则取当前 UTC 时间",
    )
    screener.add_argument("--ocid", help="只评估指定 OCID 的流程")
    screener.add_argument(
        "--replay",
        action="store_true",
        help="只读历史回放：按评估时点计算结果，不写决定表、不触碰当前核实任务",
    )
    screener.set_defaults(handler=command_screen)

    tasks_cmd = commands.add_parser("tasks", help="查看核实任务队列")
    _add_common(tasks_cmd)
    tasks_cmd.add_argument(
        "--status",
        choices=("open", "resolved", "all"),
        default="open",
        help="筛选任务状态（默认 open）",
    )
    tasks_cmd.add_argument("--ocid", help="只查看指定 OCID 的核实任务")
    tasks_cmd.set_defaults(handler=command_tasks)

    decisions_cmd = commands.add_parser("decisions", help="查看可追溯的规则决定历史")
    _add_common(decisions_cmd)
    decisions_cmd.add_argument("--ocid", help="只查看指定 OCID 的决定历史")
    decisions_cmd.set_defaults(handler=command_decisions)

    ranker = commands.add_parser(
        "rank",
        help=(
            "排序（只读）：按配置 ranking.model_id 选模型；A=跨境小批量采购"
            "（硬规则门禁 → 四维粗排 → 批次净收益），B=博主定制产品"
            "（授权门禁 → 四维粗排 → 首批净收益，补货为独立情景）"
        ),
    )
    _add_common(ranker)
    ranker.add_argument(
        "--at",
        dest="evaluated_at",
        help="评估时点，带时区的 ISO 8601 时间（如 2026-12-11T12:00:00Z）；省略则取当前 UTC 时间",
    )
    ranker.add_argument(
        "--inputs",
        help="运营输入文件，代替配置里 ranking.inputs",
    )
    ranker.add_argument("--ocid", help="只排序指定 OCID 的候选")
    ranker.add_argument(
        "--json", action="store_true", help="输出可复算的机器 JSON（不含墙钟时间）"
    )
    ranker.set_defaults(handler=command_rank)

    validation_cmd = commands.add_parser(
        "validation",
        help=(
            "人工验证闭环：从通过筛选的候选打开询价 / Demo 任务，记录买家确认、"
            "供应商报价、买家推进、回复、拒绝或超时"
        ),
    )
    actions = validation_cmd.add_subparsers(dest="action", required=True, metavar="ACTION")
    opener = actions.add_parser("open", help="为通过筛选的候选打开验证任务（幂等，不重复建任务）")
    _add_common(opener)
    opener.add_argument("--candidate", required=True, help="输入文件中的候选 ID")
    opener.add_argument("--owner", required=True, help="负责人")
    opener.add_argument("--question", required=True, help="这次验证要消除的关键疑问")
    opener.add_argument("--due", required=True, help="期限，带时区的 ISO 8601 时间")
    opener.add_argument(
        "--at", dest="evaluated_at",
        help="打开时点（同时是门禁评估时点），带时区的 ISO 8601；省略则取当前 UTC 时间",
    )
    opener.add_argument("--inputs", help="运营输入文件，代替配置里的默认输入")
    opener.add_argument("--json", action="store_true", help="输出机器 JSON")
    opener.set_defaults(handler=command_validation_open)

    lister_v = actions.add_parser("list", help="查看验证任务及当前可区分的状态")
    _add_common(lister_v)
    lister_v.add_argument("--status", choices=("open", "closed", "all"), default="open")
    lister_v.add_argument("--candidate", help="只看指定候选")
    lister_v.add_argument("--at", dest="reference_at", help="判断是否逾期的参照时点；省略取当前 UTC 时间")
    lister_v.add_argument("--json", action="store_true", help="输出机器 JSON")
    lister_v.set_defaults(handler=command_validation_list)

    shower_v = actions.add_parser("show", help="查看一条验证任务的来源、状态、事件时间线与 Demo 文件")
    _add_common(shower_v)
    shower_v.add_argument("--task", type=int, required=True, help="任务编号")
    shower_v.add_argument("--at", dest="reference_at", help="判断是否逾期的参照时点；省略取当前 UTC 时间")
    shower_v.add_argument("--open-demo", action="store_true", help="打印 Demo 文件内容；打不开则退出码 1")
    shower_v.add_argument("--json", action="store_true", help="输出机器 JSON")
    shower_v.set_defaults(handler=command_validation_show)

    recorder = actions.add_parser("record", help="把一个事件 JSON 文件记录到任务（重试幂等）")
    _add_common(recorder)
    recorder.add_argument("--task", type=int, required=True, help="任务编号")
    recorder.add_argument("--file", required=True, help="事件 JSON 文件")
    recorder.set_defaults(handler=command_validation_record)

    metrics_cmd = commands.add_parser(
        "metrics",
        help="按入池批次复算两项核心指标：买家需求确认率（整体 / 仅已联系）与限时有效报价率",
    )
    _add_common(metrics_cmd)
    metrics_cmd.add_argument(
        "--at", dest="cutoff", required=True,
        help="报告截止时点，带时区的 ISO 8601（如 2026-12-21T00:00:00Z）；业务发生或系统记录晚于它的记录不计入",
    )
    metrics_cmd.add_argument(
        "--observation-hours", dest="observation_hours", type=int, required=True,
        help="观察期小时数，从线索首次入池起算；观察期已满的线索进入确认率分母",
    )
    metrics_cmd.add_argument(
        "--pooled-from", dest="pooled_from", required=True,
        help="批次入池时间范围起点（含），带时区的 ISO 8601；首次入池在此范围内的线索属于本批",
    )
    metrics_cmd.add_argument(
        "--pooled-to", dest="pooled_to", required=True, help="批次入池时间范围终点（含），带时区的 ISO 8601"
    )
    metrics_cmd.add_argument(
        "--data-class", dest="data_class", required=True, choices=ranking.DATA_CLASSES,
        help="批次的数据性质；另一种数据性质的任务不混入",
    )
    metrics_cmd.add_argument("--inputs", help="运营输入文件，代替配置里的默认输入")
    metrics_cmd.add_argument(
        "--pooled-at", dest="pooled_at",
        help="operator_file 配置必填：运营文件首次入池时点（带时区 ISO 8601），须落在批次范围内；公告来源不用",
    )
    metrics_cmd.add_argument(
        "--merge", dest="merge",
        help='跨来源映射文件 JSON：[["来源:键", "来源:键"], ...]，每组是不同来源键指向的同一买家需求',
    )
    metrics_cmd.add_argument("--source", help="只统计归属到此来源的线索（默认全部来源，跨来源按需求去重）")
    metrics_cmd.add_argument(
        "--config-version", dest="config_version", help="只统计首次入池时配置版本为此的线索（默认全部）",
    )
    metrics_cmd.add_argument(
        "--quote-deadline-hours", dest="quote_hours", type=int, required=True,
        help="批次冻结的报价时限小时数：自每项需求首次可见的合格确认起算，之后的新确认不改它",
    )
    metrics_cmd.add_argument(
        "--evidence-list", dest="evidence_list",
        help="operational 批次必填：证据白名单 JSON {data_class, evidence: [{source, ocid, release_id, raw_sha256}]}，"
             "逐条与库内公告原文核对；simulated 批次不填则把可见证据整批当作模拟材料",
    )
    metrics_cmd.add_argument(
        "--write-evidence-list", dest="write_evidence_list",
        help="把截止前可见的证据写成白名单草稿（已算好原文 sha256）到该路径后退出，供操作人核对",
    )
    metrics_cmd.add_argument("--save", dest="save", help="把清单、批次参数与报告冻结为快照 JSON（写入该路径）")
    metrics_cmd.add_argument(
        "--from-snapshot", dest="from_snapshot",
        help="不读库：只用快照里的清单与参数复算，并与快照所存报告比对（不一致退出码 1）",
    )
    metrics_cmd.add_argument("--json", action="store_true", help="输出可复算的机器 JSON（含逐条线索明细）")
    metrics_cmd.set_defaults(handler=command_metrics)

    web_cmd = commands.add_parser("web", help="启动本机回环 Web 工作台（默认完整工作台；--read-only 仅只读查看冻结批次）")
    web_cmd.add_argument("--port", type=int, default=web.DEFAULT_PORT, help="监听端口（只绑 127.0.0.1）")
    web_cmd.add_argument("--replay", action="store_true", help="历史冻结批次使用随代码交付的演示样本 fixtures/web-demo，不读 data/ops-*")
    web_cmd.add_argument("--root", help="含 ops-001/、ops-002/ 的历史批次目录（默认项目 data/；缺失时自动改用演示样本）")
    web_cmd.add_argument("--workbench-db", dest="workbench_db", help="工作台独立可写 SQLite 路径（默认 data/workbench.sqlite；--replay 下默认隔离库）")
    web_cmd.add_argument("--read-only", dest="read_only", action="store_true", help="纯只读 W1 历史批次模式（不启工作台写库，禁用全部 POST）")
    web_cmd.add_argument("--youtube-api-key-file", dest="youtube_api_key_file", help="服务端受信 YouTube Data API v3 只读密钥文件路径（亦可由环境变量 PIGSY_YOUTUBE_API_KEY_FILE 指定）")
    web_cmd.set_defaults(handler=web.command_web)
    return parser


def _add_common(command) -> None:
    command.add_argument("--config", required=True, help="JSON 配置文件")
    command.add_argument("--db", help="SQLite 文件，代替配置里的 database")


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (
        ConfigError,
        ocds.OcdsError,
        harvest.HarvestError,
        ranking.RankingError,
        creator.CreatorError,
        validation.ValidationError,
        metrics.MetricsError,
        WebStoreError,
        OSError,
        sqlite3.Error,
    ) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


def _load(path: str):
    """读配置并确认来源已登记；任何问题都在打开库之前报出。"""

    config = load(path)
    if config.operator_file is not None:
        if config.screening is not None:
            raise ConfigError(f"{path}：operator_file 配置不筛选公告，不应声明 screening")
        return config  # 运营文件配置：没有公告来源与接口参数可核对
    if config.connector not in NOTICE_URL_RULES:
        raise ConfigError(
            f"{path} 的 source.connector 为 {config.connector!r}，"
            f"本工具只支持 {', '.join(NOTICE_URL_RULES)}"
        )
    if config.api is not None and config.api.stages not in find_tender.STAGES:
        raise ConfigError(
            f"{path} 的 source.api.stages 为 {config.api.stages!r}，"
            f"只能是 {', '.join(find_tender.STAGES)} 之一"
        )
    if config.screening is not None:
        for rule in config.screening.rules:
            if rule.id not in rules.SUPPORTED_RULES:
                raise ConfigError(
                    f"{path} 的 screening 规则 {rule.id!r} 不受支持，"
                    f"目前只支持 {', '.join(rules.SUPPORTED_RULES)}"
                )
    return config


POOL_COMMANDS = "run / list / show / screen / tasks / decisions"


def _load_pool(path: str):
    """入池与证据库命令的配置：运营文件配置（operator_file）没有来源包也没有库。"""

    config = _load(path)
    if config.operator_file is not None:
        raise ConfigError(
            f"{path} 是 operator_file 配置（仅供 rank 读取运营输入文件 {config.operator_file}）："
            f"{POOL_COMMANDS} 需要带 replay_file 或 api 来源和 database 的配置，不适用于它"
        )
    return config


def command_run(args) -> int:
    config = _load_pool(args.config)
    manual = bool(args.window_from or args.window_to)
    if config.api is not None:
        if args.input:
            raise ConfigError("--input 只用于回放配置（source.replay_file）")
        if args.observed_at:
            raise ConfigError("--observed-at 只用于回放配置（source.replay_file）")
        return _run_online(args, config, manual)
    if manual:
        raise ConfigError("--from / --to 只用于在线采集配置（source.api）")

    if args.observed_at is not None:
        try:
            observed_at = ocds.format_utc(rules.parse_evaluated_at(args.observed_at))
        except ValueError as exc:
            raise ConfigError(f"--observed-at {exc}") from None
    else:
        observed_at = _observed_at()

    input_path = args.input or config.replay_file
    # 解析全部通过后才打开库，坏数据不会写进任何一行
    package = ocds.load_package(input_path)
    records = ocds.parse_package(
        package,
        source=config.connector,
        notice_url=NOTICE_URL_RULES[config.connector],
    )
    database = args.db or config.database
    conn = store.connect(database)
    try:
        inserted, existing = store.ingest(
            conn, records, observed_at=observed_at, config_version=config.version
        )
        processes, evidence = store.counts(conn)
    finally:
        conn.close()
    print(
        report.run_summary(
            source=config.connector,
            input_path=input_path,
            database=database,
            parsed=len(records),
            inserted=inserted,
            existing=existing,
            processes=processes,
            evidence=evidence,
        )
    )
    return 0


def _run_online(args, config, manual: bool) -> int:
    """在线采集一轮：定窗口 → 请求到末页 → 入池与推进进度同一事务提交。

    请求阶段不写库。任何一页失败都在打开写事务之前报错，进度保持上一次的值；
    手动指定的窗口只入池，不改动进度。
    """

    api = config.api
    database = args.db or config.database
    if manual:
        updated_from, updated_to = _manual_window(args, api.max_window_minutes)
    scope = (config.connector, find_tender.API_URL, api.stages)
    conn = store.connect(database)
    try:
        completed_to = store.read_progress(conn, *scope)
        try:
            if not manual:
                now = harvest.source_now()
                window = harvest.next_window(
                    completed_to,
                    initial_from=api.initial_from,
                    max_window_minutes=api.max_window_minutes,
                    now=now,
                )
                if window is None:  # 起点不早于当前时间，本轮没有可采的区间
                    processes, evidence = store.counts(conn)
                    print(
                        report.harvest_summary(
                            source=config.connector,
                            database=database,
                            stages=api.stages,
                            updated_from=completed_to or api.initial_from,
                            updated_to=None,
                            pages=[],
                            parsed=0,
                            inserted=0,
                            existing=0,
                            processes=processes,
                            evidence=evidence,
                            completed_to=completed_to,
                            skipped=(
                                "窗口为空：起点不早于当前时间 "
                                f"{find_tender.format_time(now)}，本轮未发请求"
                            ),
                        )
                    )
                    return 0
                updated_from, updated_to = window
            pages = harvest.collect(
                updated_from, updated_to, stages=api.stages, page_size=api.page_size
            )
            records = [
                record
                for page in pages
                for record in ocds.parse_package(
                    page.package,
                    source=config.connector,
                    notice_url=NOTICE_URL_RULES[config.connector],
                )
            ]
        except (harvest.HarvestError, ocds.OcdsError) as exc:
            raise harvest.HarvestError(
                f"{exc}\n进度未推进：{report.progress_state(completed_to)}"
            ) from None

        observed_at = _observed_at()
        conn.execute("BEGIN")  # 入池与进度同一事务：提交前中断则一起回滚
        inserted, existing = store.ingest(
            conn, records, observed_at=observed_at, config_version=config.version, commit=False
        )
        if not manual:
            store.complete_window(
                conn, *scope, updated_to=updated_to, config_version=config.version,
                completed_at=observed_at,
            )
        processes, evidence = store.counts(conn)
        conn.commit()
        # 上界只前进不回退：同范围的并发轮次可能已提交更远的进度，摘要按实际持久化的值输出
        persisted_to = store.read_progress(conn, *scope)
    finally:
        conn.close()
    print(
        report.harvest_summary(
            source=config.connector,
            database=database,
            stages=api.stages,
            updated_from=updated_from,
            updated_to=updated_to,
            pages=pages,
            parsed=len(records),
            inserted=inserted,
            existing=existing,
            processes=processes,
            evidence=evidence,
            completed_to=completed_to if manual else persisted_to,
            manual=manual,
        )
    )
    return 0


def _manual_window(args, max_window_minutes: int) -> tuple[str, str]:
    """--from / --to：成对给出、先后正确、宽度不超过 max_window_minutes。"""

    if not (args.window_from and args.window_to):
        raise ConfigError("--from 与 --to 必须同时给出")
    try:
        start = find_tender.parse_time(args.window_from)
        end = find_tender.parse_time(args.window_to)
    except ValueError as exc:
        raise ConfigError(f"--from / --to {exc}") from None
    if end <= start:
        raise ConfigError("--to 必须晚于 --from：接口要求 updatedTo 严格大于 updatedFrom")
    if end - start > timedelta(minutes=max_window_minutes):
        raise ConfigError(f"窗口宽度超过 max_window_minutes={max_window_minutes}")
    return args.window_from, args.window_to


def _observed_at() -> str:
    return ocds.format_utc(datetime.now(timezone.utc).replace(microsecond=0))


def command_list(args) -> int:
    config = _load_pool(args.config)
    conn = store.connect(args.db or config.database, create=False)
    try:
        rows = store.list_processes(conn)
        processes, evidence = store.counts(conn)
    finally:
        conn.close()
    print(report.process_table(rows, processes=processes, evidence=evidence))
    return 0


def command_show(args) -> int:
    config = _load_pool(args.config)
    conn = store.connect(args.db or config.database, create=False)
    try:
        process = store.get_process(conn, config.connector, args.ocid)
        if process is None:
            print(f"未找到流程：{config.connector} / {args.ocid}", file=sys.stderr)
            return 1
        evidence = store.get_evidence(conn, config.connector, args.ocid)
    finally:
        conn.close()
    print(report.process_detail(process, evidence, raw=args.raw))
    return 0


def command_screen(args) -> int:
    config = _load_pool(args.config)
    if config.screening is None:
        raise ConfigError(f"{args.config} 缺少 screening 配置段")
    enabled_rules = [rule for rule in config.screening.rules if rule.enabled]
    if not enabled_rules:
        raise ConfigError(f"{args.config} 的 screening.rules 没有启用的规则")

    if args.evaluated_at is not None:
        try:
            evaluated_dt = rules.parse_evaluated_at(args.evaluated_at)
        except ValueError as exc:
            raise ConfigError(str(exc)) from None
    else:
        evaluated_dt = datetime.now(timezone.utc).replace(microsecond=0)
    evaluated_str = ocds.format_utc(evaluated_dt)

    database = args.db or config.database
    conn = store.connect(database, create=False)
    try:
        ocids = store.list_process_ocids(conn, config.connector, ocid=args.ocid)
        if args.ocid is not None and not ocids:
            print(f"未找到流程：{config.connector} / {args.ocid}", file=sys.stderr)
            return 1

        drafts = []
        skipped_unborn = 0
        for ocid in ocids:
            evidence_rows = store.get_evidence(conn, config.connector, ocid)
            process_drafts = []
            for rule in enabled_rules:
                if rule.id == rules.RULE_TENDER_DEADLINE:
                    process_drafts.extend(
                        rules.evaluate_process_deadline(
                            source=config.connector,
                            ocid=ocid,
                            evidence_rows=evidence_rows,
                            evaluated_at=evaluated_dt,
                            rule_version=rule.version,
                        )
                    )
            if not process_drafts:
                skipped_unborn += 1
            drafts.extend(process_drafts)

        recorded_at = _observed_at()
        outcomes = store.record_screening(
            conn,
            drafts,
            config_version=config.version,
            recorded_at=recorded_at,
            replay_only=args.replay,
        )
        open_tasks, resolved_tasks = store.task_counts(conn, source=config.connector)
    finally:
        conn.close()

    print(
        report.screening_summary(
            outcomes,
            source=config.connector,
            database=database,
            evaluated_at=evaluated_str,
            config_version=config.version,
            replay_only=args.replay,
            open_tasks=open_tasks,
            resolved_tasks=resolved_tasks,
            skipped_unborn=skipped_unborn,
        )
    )
    return 0


def command_tasks(args) -> int:
    config = _load_pool(args.config)
    conn = store.connect(args.db or config.database, create=False)
    try:
        rows = store.list_verification_tasks(
            conn, source=config.connector, status=args.status, ocid=args.ocid
        )
        open_count, resolved_count = store.task_counts(conn, source=config.connector)
    finally:
        conn.close()
    print(
        report.tasks_table(
            rows,
            status_filter=args.status,
            open_count=open_count,
            resolved_count=resolved_count,
        )
    )
    return 0


def command_decisions(args) -> int:
    config = _load_pool(args.config)
    conn = store.connect(args.db or config.database, create=False)
    try:
        rows = store.list_decisions(
            conn,
            source=config.connector,
            ocid=args.ocid,
        )
        current_ids = store.current_live_decision_ids(conn, source=config.connector)
    finally:
        conn.close()
    print(report.decisions_history(rows, current_ids=current_ids))
    return 0


def command_rank(args) -> int:
    config = _load(args.config)
    if config.ranking is None:
        raise ConfigError(f"{args.config} 缺少 ranking 配置段")
    ranking_cfg = config.ranking

    if args.evaluated_at is not None:
        try:
            evaluated_dt = rules.parse_evaluated_at(args.evaluated_at)
        except ValueError as exc:
            raise ConfigError(str(exc)) from None
    else:
        evaluated_dt = datetime.now(timezone.utc).replace(microsecond=0)

    is_creator = ranking_cfg.model_id == ranking.CREATOR_MODEL_ID
    if is_creator != (config.operator_file is not None):
        raise ConfigError(
            f"{args.config}：ranking.model_id={ranking_cfg.model_id} 与来源不符；"
            + ("creator_product 需 source.operator_file（运营输入文件）"
               if is_creator else "procurement_batch 需 replay_file 或 api 来源")
        )
    inputs_path = args.inputs or ranking_cfg.inputs or config.operator_file
    if is_creator:
        return _rank_creator(args, config, config.ranking, inputs_path, evaluated_dt)
    # 先解析全部输入再打开库，坏输入不会触碰数据库
    inputs = ranking.load_inputs(inputs_path)

    database = args.db or config.database
    conn = store.connect(database, create=False)
    try:
        result = ranking.rank_candidates(
            config=config,
            ranking_cfg=ranking_cfg,
            inputs=inputs,
            conn=conn,
            evaluated_at=evaluated_dt,
            ocid=args.ocid,
        )
    finally:
        conn.close()
    result = dict(result)
    result["inputs_path"] = inputs_path
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(report.ranking_report(result, config_path=args.config, inputs_path=inputs_path))
    return 0


def _rank_creator(args, config, ranking_cfg, inputs_path: str, evaluated_dt) -> int:
    """路径 B：证据全部来自输入文件，不打开数据库，也不要求 --db 存在。"""

    if args.ocid is not None:
        raise ConfigError("--ocid 只用于采购模型；博主排序的候选以 candidate_id 标识")
    # --db 对运营文件配置没有意义；传入时明确拒绝，而不是悄悄接受
    if args.db is not None:
        raise ConfigError("--db 不适用于 operator_file 配置：博主排序只读取运营输入文件，不使用数据库")
    inputs = creator.load_inputs(inputs_path)
    result = dict(
        creator.rank_candidates(
            config=config,
            ranking_cfg=ranking_cfg,
            inputs=inputs,
            evaluated_at_str=ocds.format_utc(evaluated_dt),
            evaluated_at=evaluated_dt,
        )
    )
    result["inputs_path"] = inputs_path
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(report.creator_report(result, config_path=args.config, inputs_path=inputs_path))
    return 0


# ---------------------------------------------------------------- 人工验证（M3.1）


def _validation_setup(args):
    """验证命令共用的配置与库：validation 段以其 ranking 段为前提，库必须可知。"""

    config = _load(args.config)
    if config.validation is None or config.ranking is None:
        raise ConfigError(f"{args.config} 缺少 validation 配置段（或其前提 ranking 段）")
    database = args.db or config.database
    if database is None:
        raise ConfigError(f"{args.config} 未声明 database：请用 --db 指定验证任务库")
    return config, config.ranking, config.validation, database


def _at_or_now(text: str | None):
    if text is None:
        return datetime.now(timezone.utc).replace(microsecond=0)
    try:
        return rules.parse_evaluated_at(text)
    except ValueError as exc:
        raise ConfigError(str(exc)) from None


def _evaluate_candidate(config, ranking_cfg, inputs_path, candidate_id, conn, evaluated_dt):
    """复用 rank 的门禁 → 粗排 → 模型，取出该候选的条目与来源信息。只读。"""

    is_creator = ranking_cfg.model_id == ranking.CREATOR_MODEL_ID
    if is_creator != (config.operator_file is not None):
        raise ConfigError(f"{config.path}：ranking.model_id 与来源不符")
    inputs = creator.load_inputs(inputs_path) if is_creator else ranking.load_inputs(inputs_path)
    candidate = next((c for c in inputs["candidates"] if c["candidate_id"] == candidate_id), None)
    if candidate is None:
        raise validation.ValidationError(
            f"候选 {candidate_id} 不在输入文件 {inputs_path} 中"
        )
    if is_creator:
        result = creator.rank_candidates(
            config=config, ranking_cfg=ranking_cfg, inputs=inputs,
            evaluated_at_str=ocds.format_utc(evaluated_dt), evaluated_at=evaluated_dt,
        )
        demand_quantity = candidate["product"]["creator_quantity"]
    else:
        result = ranking.rank_candidates(
            config=config, ranking_cfg=ranking_cfg, inputs=inputs, conn=conn,
            evaluated_at=evaluated_dt,
        )
        demand_quantity = candidate["demand"]["buyer_quantity"]
    entry = next(e for e in result["entries"] if e["candidate_id"] == candidate_id)
    model = entry["model"]
    origin = {
        "inputs_note": result["inputs_note"],
        "ocid": entry.get("ocid"),
        "round_id": entry.get("round_id"),
        "lot_id": entry.get("lot_id"),
        "title": entry.get("title"),
        "creator": entry.get("creator"),
        "stage": entry.get("stage"),
        "next_step": entry.get("next_step"),
        "gate": entry["gate"],
        "coarse_weighted": entry["coarse"]["weighted"] if entry["coarse"] else None,
        "coarse_pass_min": result["coarse_pass_min"],
        "model_status": model["status"] if model else None,
        "model_missing": model.get("missing", []) if model else [],
        "scenario_mid": model.get("scenario_mid") if model and model["status"] == "modelled" else None,
    }
    if is_creator:
        creator_info = candidate["creator"]  # 不与模块名 creator 同名
        scope_key = validation.scope_key("creator", creator_info["platform"],
                                         creator_info["creator_id"], candidate["candidate_id"])
        payer_keys = validation.payer_keys_for(creator_info["handle"], creator_info["creator_id"])
    else:
        scope_key = validation.scope_key("tender", config.connector, candidate["ocid"],
                                         candidate["round_id"], candidate["lot_id"])
        # 付款方取自截至评估时点已知的入池证据（最新一条带买家字段的公告）
        known = sorted(
            ranking.latest_known_evidence_rows(
                ranking.store_evidence(conn, config.connector, candidate["ocid"]) or [], evaluated_dt
            ),
            key=lambda r: (rules.parse_utc_timestamp(r["release_date"]), r["release_id"]),
            reverse=True,
        )
        payer_keys = []
        for row in known:
            payer_keys = validation.payer_keys_for(row["buyer_name"], row["buyer_id"])
            if payer_keys:
                break
    meta = {
        "data_class": result["data_class"],
        "scope_key": scope_key,
        "payer_keys": payer_keys,
        "model_id": result["model_id"],
        "rule_id": result["rule_id"],
        "rule_version": result["rule_version"],
        "inputs_sha256": result["inputs_sha256"],
        "demand_quantity": demand_quantity,
        "origin": origin,
    }
    return entry, meta, is_creator


def command_validation_open(args) -> int:
    config, ranking_cfg, _, database = _validation_setup(args)
    evaluated_dt = _at_or_now(args.evaluated_at)
    try:
        due_at = ocds.format_utc(rules.parse_evaluated_at(args.due))
    except ValueError as exc:
        raise ConfigError(f"--due {exc}") from None
    inputs_path = args.inputs or ranking_cfg.inputs or config.operator_file
    at_str = ocds.format_utc(evaluated_dt)
    conn = store.connect(database)  # B 的库可以只有验证任务：允许新建
    try:
        entry, meta, is_creator = _evaluate_candidate(
            config, ranking_cfg, inputs_path, args.candidate, conn, evaluated_dt
        )
        kind = validation.check_openable(entry, is_creator=is_creator)
        task, created = validation.open_task(
            conn,
            entry=entry,
            kind=kind,
            source=config.connector,
            data_class=meta["data_class"],
            scope_key=meta["scope_key"],
            payer_keys=meta["payer_keys"],
            quote_deadline_hours=config.validation.quote_deadline_hours,
            model_id=meta["model_id"],
            rule_id=meta["rule_id"],
            rule_version=meta["rule_version"],
            config_path=args.config,
            config_version=config.version,
            inputs_path=inputs_path,
            inputs_sha256=meta["inputs_sha256"],
            evaluated_at=at_str,
            opened_at=at_str,
            due_at=due_at,
            owner=args.owner,
            question=args.question,
            demand_quantity=meta["demand_quantity"],
            origin=meta["origin"],
        )
    finally:
        conn.close()
    if args.json:
        print(json.dumps(validation_task_json(task), ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(report.validation_opened(task, created=created, config_path=args.config))
    return 0


def validation_task_json(task: dict) -> dict:
    data = {key: task[key] for key in task if key != "origin"}
    data["origin"] = json.loads(task["origin"])
    return data


def command_validation_record(args) -> int:
    _, _, validation_cfg, database = _validation_setup(args)
    event = validation.load_event_file(args.file)  # 先校验文件，再打开库
    conn = store.connect(database, create=False)
    try:
        result = validation.record_event(
            conn, task_id=args.task, event=event,
            recorded_at=_observed_at(),
        )
        task = validation.get_task(conn, args.task)
        events = validation.task_events(conn, args.task)
        state = validation.derive(task, events)
    finally:
        conn.close()
    print(report.validation_recorded(result, event, task, state))
    return 0


def command_validation_list(args) -> int:
    _, _, validation_cfg, database = _validation_setup(args)
    reference = _at_or_now(args.reference_at)
    conn = store.connect(database, create=False)
    try:
        items = []
        for task in validation.list_tasks(conn, status=args.status, candidate_id=args.candidate):
            state = validation.derive(
                task, validation.task_events(conn, task["task_id"]),
                reference_at=ocds.format_utc(reference),
            )
            items.append((task, state))
    finally:
        conn.close()
    if args.json:
        print(json.dumps(
            [_validation_json(task, state) for task, state in items],
            ensure_ascii=False, indent=2, sort_keys=True,
        ))
    else:
        print(report.validation_list(
            items, status_filter=args.status, reference_at=ocds.format_utc(reference)
        ))
    return 0


def _validation_json(task: dict, state: dict) -> dict:
    data = validation_task_json(task)
    data["state"] = state
    return data


def command_validation_show(args) -> int:
    _, _, validation_cfg, database = _validation_setup(args)
    reference = _at_or_now(args.reference_at)
    conn = store.connect(database, create=False)
    try:
        task = validation.find_task(conn, args.task)
        if task is None:
            print(f"未找到验证任务：#{args.task}", file=sys.stderr)
            return 1
        events = validation.task_events(conn, args.task)
        state = validation.derive(
            task, events, reference_at=ocds.format_utc(reference),
        )
    finally:
        conn.close()
    if args.json:
        data = _validation_json(task, state)
        data["events"] = [
            {key: value for key, value in event.items() if not key.startswith("_")}
            | {"seq": event["_seq"], "recorded_at": event["_recorded_at"]}
            for event in events
        ]
        print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    print(report.validation_detail(task, events, state, config_path=args.config))
    if args.open_demo:
        demo = state["demo"]
        if demo is None:
            print("该任务没有记录 Demo 文件", file=sys.stderr)
            return 1
        if not demo["openable"]:
            print(f"Demo 文件打不开：{demo['problem']}", file=sys.stderr)
            return 1
        print()
        print(f"===== Demo 文件 {demo['file']}（sha256 {demo['file_sha256']}）=====")
        print(demo["content"])
    return 0


# ---------------------------------------------------------------- 核心指标复算（M3.2）


def command_metrics(args) -> int:
    mismatch = None
    if args.from_snapshot:
        result, mismatch = metrics.load_snapshot(args.from_snapshot)
    else:
        config, ranking_cfg, _, database = _validation_setup(args)
        try:
            cutoff_dt = rules.parse_evaluated_at(args.cutoff)
        except ValueError as exc:
            raise ConfigError(f"--at {exc}") from None
        conn = store.connect(database, create=False)  # 只读：指标复算不建验证表、不写库
        try:
            bundle = metrics.collect(
                conn, config=config, inputs_path=args.inputs or ranking_cfg.inputs or config.operator_file,
                data_class=args.data_class, cutoff=ocds.format_utc(cutoff_dt),
                pooled_at=args.pooled_at, merge_path=args.merge, evidence_path=args.evidence_list,
            )
        finally:
            conn.close()
        if args.write_evidence_list:
            metrics.write_evidence_list(args.write_evidence_list, bundle)
            print(f"已写出证据白名单草稿 {args.write_evidence_list}（{len(bundle['evidence'])} 条，"
                  f"data_class={args.data_class}）：请核对后再用于 --evidence-list")
            return 0
        result = metrics.evaluate(
            bundle, observation_hours=args.observation_hours, quote_hours=args.quote_hours,
            pooled_from=args.pooled_from, pooled_to=args.pooled_to, source=args.source,
            config_version=args.config_version,
        )
        if args.save:
            metrics.save_snapshot(args.save, bundle, result)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(report.metrics_report(result))
    if mismatch:
        print(f"错误：{mismatch}", file=sys.stderr)
        return 1
    return 0
