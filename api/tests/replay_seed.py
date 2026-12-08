"""M5-A 测试与联调共用的离线造数（零外联）。

- 录制样本：随库交付的 fixtures（路径 A 的 Find a Tender 公告录制包、路径 B 的模拟博主候选），经既有来源回放。
- 模拟补量：在调用方指定的隔离目录生成合成文件——采购沿用 OCDS release package 结构、博主沿用运营输入
  文件结构；标题、买方与说明都带「模拟」标注，data_class=simulated。只为把列表补到跨页，
  不代表任何真实买家、博主或供应商。
- 收益评估：给运行条目存 W3 基准；需要可开验证任务的条目再用合法试算补齐数量 / 适配 / 工时使粗排通过
  （没有粗排通过的评估不能建验证任务是既有业务规则，这里不绕过它）。
- 验证状态：pick_openable / open_task / record_event / preset_validation_states 经既有业务层预置几种验证状态。

命令行只用于隔离联调库（零外联）：
    uv run --frozen --project api python -m api.tests.replay_seed data/ui2-m5/isolated/wb-replay.sqlite \
        --inputs-dir data/ui2-m5/isolated/sim                 # M5：须是不存在的空库
    … db.sqlite --inputs-dir <目录> --resource-center          # M6：新建空库并连同资源中心数据一起造
    … db.sqlite --resource-center                              # M6：只给 replay_seed 造出的已有隔离库追加资源中心数据
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pigsy_scout import config as cfg_mod
from pigsy_scout import creator as creator_mod
from pigsy_scout import find_tender, validation, webassess, webfollow, workbench
from pigsy_scout.workbench import WorkbenchStore, WorkbenchError

REPO = Path(__file__).resolve().parents[2]

SIM_PROCUREMENT_SOURCE = "m5-sim-procurement"
SIM_CREATOR_SOURCE = "m5-sim-creator"
SIM_NOTE = "模拟数据：M5 联调与测试用合成样本，由脚本生成，不对应任何真实买家、博主或供应商。"
RESOURCE_NOTE = "模拟数据：M6 联验用的供应商、联系记录与报价关联均为合成样本，不对应任何真实供应商或联系方式。"
A_PAST_DAYS = 20  # 录制路径 A 的首次入池距今天数：观察期（14 天）已满
B_PAST_DAYS = 10  # 录制路径 B 的首次入池距今天数：观察期未满


def run_scout(wb: WorkbenchStore, *, name: str, path_type: str, source_id: str, config: dict | None = None,
              observed_at: str | None = None, evaluated_at: str | None = None) -> dict:
    """新建并启用一个 Scout，同步跑完一次，返回结束后的运行记录（失败即抛出，不吞错）。"""

    cfg = workbench.default_scout_config(path_type, source_id)
    cfg.update(config or {})
    scout = wb.create_scout(name=name, path_type=path_type, config=cfg)
    wb.set_scout_status(scout["scout_id"], "enabled")
    kwargs = {}
    if observed_at is not None:
        kwargs["observed_at"] = observed_at
    if evaluated_at is not None:
        kwargs["evaluated_at"] = evaluated_at
    run = wb.start_run(scout["scout_id"], sync=True, **kwargs)
    if run["status"] != "succeeded":
        raise AssertionError(f"运行 {run['run_id']} 未成功：{run['status']} · {run.get('error_message')}")
    return run


def save_w3_baselines(center, run_ids: list[str] | None = None, *, coarse_pass: int = 0) -> dict:
    """给运行条目存 W3 基准评估；coarse_pass 指定每个运行里前多少个条目再补一个使粗排通过的试算。
    返回 {"baseline": n, "coarse_pass": n}。"""

    store, wb = center.assessments, center.wb
    resolver = webassess.WorkbenchResolver(wb)
    counts = {"baseline": 0, "coarse_pass": 0}
    sim_inputs = json.loads((wb.project_dir / "fixtures/m2/simulated-procurement-base.json").read_text(encoding="utf-8"))
    numbers = {k: v for k, v in sim_inputs["candidates"][0]["procurement"].items() if isinstance(v, (int, float))}
    for run_id in run_ids or [run["run_id"] for run in wb.list_runs(limit=-1)]:
        run = wb.get_run(run_id)
        for index, item in enumerate(run.get("items") or []):
            if item.get("profile_only"):
                continue
            try:
                resolved = resolver.resolve(run_id, item["item_key"])
                if not resolved.model_supported or resolved.candidate is None or resolved.context is None:
                    continue
                base = store.save_baseline_from_resolved(resolved)
            except webassess.AssessError:
                continue
            counts["baseline"] += 1
            if index >= coarse_pass or base["result"]["coarse_pass"]:
                continue
            try:
                what_if = store.clone_and_assess(
                    base["assessment_id"],
                    edits={"buyer_quantity": sim_inputs["candidates"][0]["demand"]["buyer_quantity"],
                           "supply_fit_category": "adequate", "verify_estimated_hours": 6, **numbers},
                    edit_source="m5-seed://what-if-for-coarse-pass",
                    scenario_name="补齐数量 / 适配 / 工时（粗排通过）",
                )
            except webassess.AssessError:
                continue
            if what_if["result"]["coarse_pass"]:
                counts["coarse_pass"] += 1
    return counts


def write_simulated_inputs(directory: Path, *, procurement: int, creator: int) -> dict[str, Path]:
    """生成合成回放包（采购）与合成运营输入（博主），返回两个文件路径。"""

    directory.mkdir(parents=True, exist_ok=True)
    categories = ("实验室耗材", "便携电源", "户外照明", "办公家具", "电动工具", "包装材料", "安防摄像头", "净水设备")
    releases = []
    for n in range(1, procurement + 1):
        release = {
            "ocid": f"ocds-m5sim-{n:04d}", "id": f"m5sim-{n:04d}-2026", "date": "2026-12-05T09:00:00Z",
            "tag": ["tender"],
            "buyer": {"id": f"M5SIM-BUYER-{n:03d}", "name": f"模拟买方 {n:03d}（M5 联调）"},
            "tender": {
                "id": f"ocds-m5sim-{n:04d}",
                "title": f"【模拟】M5 联调采购需求 {n:03d} · {categories[n % len(categories)]}",
                "status": "active", "mainProcurementCategory": "goods",
                "classification": {"scheme": "CPV", "id": "30000000", "description": "模拟分类（联调用）"},
                "tenderPeriod": {"endDate": "2027-06-30T12:00:00Z"},
            },
        }
        if n % 7:  # 每 7 条留 1 条不带金额：配合最低金额条件得到「待核实」
            release["tender"]["value"] = {"amount": 20000 + n * 2500, "currency": "GBP"}
        releases.append(release)
    procurement_path = directory / "simulated-procurement-m5.json"
    procurement_path.write_text(json.dumps({
        "uri": "pigsy-scout://m5-simulated/procurement", "version": "1.1", "publishedDate": "2026-12-05T09:00:00Z",
        "publisher": {"name": "Pigsy Scout M5 模拟样本（非真实来源）"}, "releases": releases,
    }, ensure_ascii=False, indent=1), encoding="utf-8")

    candidates = []
    for n in range(1, creator + 1):
        candidates.append({
            "candidate_id": f"m5sim-creator-{n:03d}",
            "creator": {"creator_id": f"m5sim-cr-{n:03d}", "handle": f"@m5sim_creator_{n:03d}",
                         "platform": "sim-platform"},
            "authorization": {
                "evidence_ref": f"m5sim-auth-{n:03d}",
                "signal_collection_usage": "allowed",
                "commercial_use": "forbidden" if n % 11 == 0 else "allowed",
                "basis": "tentative" if n % 9 == 0 else "reported",
                "source": "模拟：M5 联调授权记录（无真实授权）",
            },
            "commitment": {"spec_confirmed": False, "purchase_intent_confirmed": False,
                           "evidence_ref": f"m5sim-commit-{n:03d}", "basis": "tentative",
                           "source": "模拟：博主沟通记录"},
            "demand": {
                "audience_signals": [
                    {"type": "purchase_request" if k % 2 else "diy", "count": 3 + k + n % 5,
                     "evidence_ref": f"m5sim-sig-{n:03d}-{k}", "observed_at": "2026-11-25",
                     "basis": "tentative", "source": "模拟：评论截图清单"}
                    for k in range(1 + n % 4)
                ],
                "basis": "tentative", "source": "模拟：运营整理的评论区 / DIY 信号清单",
            },
            "supply_fit": {"category": "strong" if n % 3 else "adequate", "basis": "tentative",
                           "source": "模拟：运营类别判断"},
            "verify_cost": {"estimated_hours": 6 + n % 8, "basis": "tentative", "source": "模拟：运营估工时"},
            "product": {"creator_quantity": 200 + n * 10, "supplier_moq": 100, "creator_price_per_unit": 25,
                        "creator_price_low": 20, "creator_price_high": 30, "unit_production_cost": 9,
                        "fulfillment_per_unit": 4, "fulfillment_low": 3, "fulfillment_high": 6, "tax_rate": 0,
                        "design_cost": 400, "sampling_cost": 150, "ops_labor_hours": 20,
                        "labor_hourly_rate": 15, "other_fixed_cost": 0, "currency": "USD", "basis": "tentative",
                        "source": "模拟：供应商口头估价（非实报）"},
            "payment": {"collection_days": 30, "terms": "交付后 30 天一次性全额回款，无预付款",
                        "basis": "tentative", "source": "模拟：拟定付款条件"},
        })
    creator_path = directory / "simulated-creator-m5.json"
    creator_path.write_text(json.dumps({
        "data_class": "simulated", "currency": "USD", "note": SIM_NOTE, "candidates": candidates,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"procurement": procurement_path, "creator": creator_path}


def register_simulated_sources(wb: WorkbenchStore, paths: dict[str, Path]) -> dict[str, str]:
    """把合成文件登记为回放来源。文件在仓库内用相对路径；在仓库外（测试的临时目录）用绝对路径，
    调用方须先把该目录加进 wb.extra_roots。只存在于隔离库，不写 fixtures/。"""

    def reference(path: Path) -> str:
        resolved = Path(path).resolve()
        try:
            return resolved.relative_to(wb.project_dir).as_posix()
        except ValueError:
            return str(resolved)

    refs = {name: reference(path) for name, path in paths.items()}
    if SIM_PROCUREMENT_SOURCE not in {s["source_id"] for s in wb.list_sources()}:
        wb.create_source(
            source_id=SIM_PROCUREMENT_SOURCE, name="M5 模拟采购回放（仅联调）", connector=find_tender.CONNECTOR,
            access_mode="replay_file", description="M5 联调：脚本生成的合成公告，不代表任何真实买家",
            data_scope="合成 OCDS 公告（模拟）", auth_subject="模拟样本（无真实授权）",
            allowed_purposes=["procurement_scouting"], usage_policy="allowed",
            auth_note=SIM_NOTE, rate_limit_per_hour=120, endpoint_or_path=refs["procurement"])
    if SIM_CREATOR_SOURCE not in {s["source_id"] for s in wb.list_sources()}:
        wb.create_source(
            source_id=SIM_CREATOR_SOURCE, name="M5 模拟博主候选（仅联调）", connector=cfg_mod.OPERATOR_CONNECTOR,
            access_mode="operator_file", description="M5 联调：脚本生成的合成博主候选，不代表任何真实博主",
            data_scope="合成博主授权与受众信号（模拟）", auth_subject="模拟样本（无真实授权）",
            allowed_purposes=["creator_scouting"], usage_policy="allowed",
            auth_note=SIM_NOTE, rate_limit_per_hour=120, endpoint_or_path=refs["creator"])
    return refs


def _ago(**span) -> str:
    return (datetime.now(timezone.utc) - timedelta(**span)).strftime("%Y-%m-%dT%H:%M:%SZ")


def pick_openable(fs, run_ids: list[str], path_type: str, exclude: set = frozenset()) -> tuple[str, str]:
    """按给定运行顺序，第一个筛选通过、有粗排通过评估、尚未被占用的条目；返回 (run_id, item_key)。"""

    for run_id in run_ids:
        run = fs.workbench.get_run(run_id)
        if (run["connector"] == cfg_mod.OPERATOR_CONNECTOR) != (path_type == "creator"):
            continue
        for item in run["items"]:
            if item.get("profile_only") or item["final_outcome"] != "pass" or item["item_key"] in exclude:
                continue
            try:
                prepared = fs.prepare_validation_from_run(run_id, item["item_key"])
            except (webfollow.FollowError, WorkbenchError):
                continue  # 不可开的条目换下一个
            if prepared["entry"]["coarse_pass"]:
                return run_id, item["item_key"]
    raise LookupError(f"没有可开的 {path_type} 条目")


def open_task(fs, run_id: str, item_key: str, *, opened_at: str | None = None, due_in_days: int = 14,
              require_new: bool = False) -> dict:
    """经既有业务层给条目开验证任务（询价或 Demo 由业务规则决定），返回任务详情。"""

    opened = opened_at or webfollow.utc_now()
    due = (datetime.fromisoformat(opened.replace("Z", "+00:00")) + timedelta(days=due_in_days)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    try:
        task, created = fs.open_validation_from_run(run_id, item_key, owner="联调种子",
                                                    question="种子任务：确认规格与数量", due_at=due, opened_at=opened)
    except webfollow.FollowError:
        if not require_new:
            raise
        raise LookupError(f"条目 {item_key} 已有办结任务") from None
    if require_new and not created:
        raise LookupError(f"条目 {item_key} 已有进行中的任务")
    return fs.get_task(task["task_id"])


def record_event(fs, task: dict, kind: str, *, at: str | None = None, role: str | None = None, **fields) -> dict:
    """经既有业务层给任务记一条验证事件（校验与去重都由业务层完成）。"""

    default_role = {"buyer_confirmation": "buyer", "advance": "buyer", "reject": "buyer",
                    "quote": "supplier"}.get(kind, "operator")
    raw = {"event_id": f"seed-{task['task_id']}-{kind}-{len(fs.get_task_detail(task['task_id'])['events'])}",
           "data_class": task["data_class"], "type": kind, "at": at or webfollow.utc_now(), "by": "联调种子",
           "role": role or default_role, "evidence_ref": f"seed-ref-{kind}", **fields}
    return fs.record_validation_event(task["task_id"], raw)


def preset_validation_states(fs, run_ids: list[str]) -> dict[str, str]:
    """经既有业务层预置验证状态，返回 {状态名: 条目 key}：
    x1 已确认并推进（事件都在观察期内、时限内）；x2 已确认仅报价；x3 进行中；x4 买家拒绝；x5 超时；
    x6 运营淘汰；x7 确认后又被买家拒绝（仍是 verified）；x8 进行中并留有一条 Demo。
    时间上须自洽：任务先开设，事件后发生；路径 A 录制样本在 A_PAST_DAYS 天前入池、路径 B 在 B_PAST_DAYS 天前。"""

    used: set = set()
    seeded: dict[str, str] = {}

    def take(name: str, path_type: str) -> tuple[str, str]:
        run_id, seeded[name] = pick_openable(fs, run_ids, path_type, used)
        used.add(seeded[name])
        return run_id, seeded[name]

    run_id, item = take("x1", "procurement")
    task = open_task(fs, run_id, item, opened_at=_ago(days=A_PAST_DAYS - 1), due_in_days=30)  # 入池次日开设
    payer = task["payer_keys_list"][0]
    record_event(fs, task, "reply", role="operator", recipient=payer, at=_ago(days=A_PAST_DAYS - 2))
    record_event(fs, task, "buyer_confirmation", at=_ago(days=A_PAST_DAYS - 3), organization=payer, spec="规格 A",
                 quantity=120)
    record_event(fs, task, "reply", role="audience", at=_ago(days=A_PAST_DAYS - 3))  # 粉丝兴趣：不计联系也不计确认
    quote = record_event(fs, task, "quote", at=_ago(days=A_PAST_DAYS - 4), supplier="模拟供应商", spec="规格 A",
                         quantity=120, unit_price=9.5, currency="USD", delivery_terms="FOB")
    record_event(fs, task, "advance", at=_ago(days=A_PAST_DAYS - 5), organization=payer,
                 quote_event_id=quote["event_id"], action="sample")

    run_id, item = take("x2", "creator")
    task = open_task(fs, run_id, item, opened_at=_ago(days=B_PAST_DAYS - 1), due_in_days=30)
    payer = task["payer_keys_list"][0]
    record_event(fs, task, "buyer_confirmation", at=_ago(days=2), organization=payer, spec="规格 B", quantity=80)
    record_event(fs, task, "quote", at=_ago(days=1), supplier="模拟供应商", spec="规格 B", quantity=80,
                 unit_price=9.5, currency="USD", delivery_terms="FOB")

    run_id, item = take("x3", "procurement")
    open_task(fs, run_id, item)

    run_id, item = take("x4", "procurement")
    task = open_task(fs, run_id, item)
    record_event(fs, task, "reject", organization=task["payer_keys_list"][0], reason="预算取消")

    run_id, item = take("x5", "procurement")
    task = open_task(fs, run_id, item, opened_at=_ago(days=10), due_in_days=7)
    record_event(fs, task, "expire")

    run_id, item = take("x6", "creator")
    task = open_task(fs, run_id, item)
    record_event(fs, task, "withdraw", reason="重复的需求，并入另一条商机")

    run_id, item = take("x7", "procurement")
    task = open_task(fs, run_id, item)
    payer = task["payer_keys_list"][0]
    record_event(fs, task, "buyer_confirmation", organization=payer, spec="规格 C", quantity=50)
    record_event(fs, task, "reject", organization=payer, reason="转向其他供应商")

    run_id, item = take("x8", "creator")
    task = open_task(fs, run_id, item)
    demo = fs.save_demo_artifact("demo.txt", "模拟 Demo：产品效果图说明（非真实内容）\n".encode("utf-8"),
                                 task_id=task["task_id"])
    record_event(fs, task, "demo", file=demo, title="效果图（模拟）")
    return seeded


def seed_opportunity_center(db_path: Path, *, inputs_dir: Path, procurement: int = 70, creator: int = 40,
                            past_days: int = 20, resource_center: bool = False) -> dict:
    """给一个不存在的隔离工作台造 M5 联调数据（只经既有业务层写入；调用方保证它不是运营库）。

    录制两条路径（路径 A 的首次入池在 past_days 天前，观察期已满）+ 明确标注的模拟补量，
    同一 Scout 重跑一次、另一个 Scout 用同一来源命中同一批需求（跨 Scout 去重的示例），
    W3 评估（每个运行前 20 个条目另补使粗排通过的试算），再预置几种验证状态。
    resource_center 为真时再追加 M6 资源中心数据（见 seed_resource_data）。
    """

    if db_path.exists():
        raise FileExistsError(f"{db_path} 已存在：联调库只从空库造数，不与既有数据混合")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        extra: tuple[Path, ...] = ()
        inputs_dir.resolve().relative_to(REPO)
    except ValueError:
        extra = (inputs_dir,)
    wb = WorkbenchStore(db_path, REPO, replay_only=True, extra_roots=extra)
    try:
        from api.opportunities import OpportunityCenter  # 延迟导入：命令行之外不需要 API 包

        center = OpportunityCenter(wb)
        runs: dict[str, dict] = {}
        # 评估时刻不给出就会冻结为观察时刻，录制样本会因发布日期晚于它而全部被筛掉：显式取当前时刻
        runs["a_recorded"] = run_scout(wb, name="A 录制回放 · 路径采购", path_type="procurement",
                                       source_id="find-tender-replay", observed_at=_ago(days=past_days),
                                       evaluated_at=webfollow.utc_now())
        runs["b_recorded"] = run_scout(wb, name="B 录制回放 · 路径博主", path_type="creator",
                                       source_id="creator-operator-file", observed_at=_ago(days=B_PAST_DAYS),
                                       evaluated_at=webfollow.utc_now())
        paths = write_simulated_inputs(inputs_dir, procurement=procurement, creator=creator)
        register_simulated_sources(wb, paths)
        runs["a_sim"] = run_scout(wb, name="A 模拟补量 · 路径采购", path_type="procurement",
                                  source_id=SIM_PROCUREMENT_SOURCE, config={"screening": {"min_amount": 50000}})
        runs["b_sim"] = run_scout(wb, name="B 模拟补量 · 路径博主", path_type="creator", source_id=SIM_CREATOR_SOURCE)
        primary = [run["run_id"] for run in runs.values()]
        w3 = save_w3_baselines(center, primary, coarse_pass=20)
        seeded = preset_validation_states(center.fs, primary)
        runs["a_rerun"] = wb.start_run(runs["a_recorded"]["scout_id"], sync=True)
        runs["a_copy"] = run_scout(wb, name="A 录制回放（副本）· 路径采购", path_type="procurement",
                                   source_id="find-tender-replay")
        for name, run in runs.items():
            if run["status"] != "succeeded":
                raise RuntimeError(f"运行 {name} 未成功：{run['status']} · {run.get('error_message')}")
        return {"db_path": str(db_path), "scouts": {name: run["scout_id"] for name, run in runs.items()},
                "runs": {name: run["run_id"] for name, run in runs.items()},
                "items": {name: len(run["items"]) for name, run in runs.items()}, "w3": w3, "seeded": seeded,
                "resource_center": seed_resource_data(wb, center) if resource_center else None}
    finally:
        wb.close()


def fresh_task(fs, run_ids: list[str], path_type: str, used: set) -> tuple[str, str, dict]:
    """在一个还没有验证任务的条目上开任务；已有任务的条目换下一个。返回 (run_id, item_key, 任务)。"""

    while True:
        run_id, item = pick_openable(fs, run_ids, path_type, used)
        used.add(item)
        try:
            return run_id, item, open_task(fs, run_id, item, require_new=True)
        except LookupError:
            continue


def quote_events_of(center) -> list[dict]:
    """工作台里现有的全部报价事件及其所属商机（任务绑到商机沿用 W4 枚举的同一规则）。"""

    from api import admin

    snap = center._snapshot(admin.read_time())
    found = []
    with contextlib.closing(sqlite3.connect(str(center.wb.db_path))) as conn:
        conn.row_factory = sqlite3.Row  # validation.task_events 按列名取值
        for row in snap.rows:
            opportunity_id = center.opportunity_id(row["data_class"], row["lead_key"])
            for task_id in row.get("task_ids") or []:
                found += [{"opportunity_id": opportunity_id, "task_id": task_id, "event": event}
                          for event in validation.task_events(conn, task_id) if event["type"] == "quote"]
    return found


def seed_resource_data(wb: WorkbenchStore, center) -> dict:
    """M6 资源中心联验数据：只经 SupplierCenter 写入，全部是合成样本（名称带「模拟」，联系方式用保留域名）。

    - 相似供应商：名称相近的几家各自建档，绝不合并；另有一家留作大小写 / 空白 / 全角变体的建档目标。
    - 曾用名：一家建档后改名，旧名自动保留为别名；有一条报价登记在旧名下、尚未关联。
    - 联系记录：三条，时刻都在过去，其中一条关联商机。
    - 报价关联：两条路径各一条已关联（供应方写法等于档案现名）；另有四条待关联留给联验经接口提交——
      两条能关联（路径 A、B 各一），一条须靠曾用名关联，一条来自未建档的供应方（应被 422 拒绝）。
    - 分页：三十家「模拟联验供应商 NNN」。
    """
    from api.suppliers import SupplierCenter

    suppliers = SupplierCenter(wb, center)
    contact_method = "m6-seed-supplier@example.invalid"
    out: dict = {"suppliers": {}, "linked": [], "pending_links": []}

    def profile(name: str) -> dict:
        return {"name": name, "category": "模拟品类", "region": "模拟地区", "contact_person": "模拟联系人",
                "contact_method": contact_method, "notes": RESOURCE_NOTE}

    def create(name: str, **fields) -> dict:
        body = {**profile(name), "idempotency_key": f"m6-seed-create-{name}", "operator": "联验种子", **fields}
        supplier = suppliers.create(body, digest="m6-seed:" + name)["supplier"]
        out["suppliers"][name] = supplier["supplier_id"]
        return supplier

    FIELDS = ("name", "category", "region", "contact_person", "contact_method", "notes")

    def current(supplier: dict) -> dict:
        return suppliers.detail(supplier["supplier_id"])  # 连续写入：每次都按当前版本提交

    def edit(supplier: dict, key: str, **fields) -> dict:
        base = current(supplier)
        body = {**{k: base[k] for k in FIELDS}, "expected_version": base["version"],
                "idempotency_key": f"m6-seed-edit-{key}", "operator": "联验种子", **fields}
        return suppliers.edit(supplier["supplier_id"], body, digest=f"m6-seed:edit:{key}")["supplier"]

    def contact(supplier: dict, key: str, **fields) -> None:
        body = {"expected_version": current(supplier)["version"], "idempotency_key": f"m6-seed-contact-{key}",
                "operator": "联验种子", "method": "email", "result": "已发询价，等待报价",
                "evidence_ref": f"邮件 {key}", **fields}
        suppliers.add_contact(supplier["supplier_id"], body, digest=f"m6-seed:contact:{key}")

    def link(supplier: dict, key: str, target: dict, **expect) -> None:
        body = {"expected_version": current(supplier)["version"], "idempotency_key": f"m6-seed-link-{key}",
                "operator": "联验种子", "opportunity_id": target["opportunity_id"],
                "task_id": target["task_id"], "event_id": target["event"]["event_id"]}
        suppliers.link_quote(supplier["supplier_id"], body, digest=f"m6-seed:link:{key}")
        out["linked"].append({"supplier": supplier["name"], "opportunity_id": target["opportunity_id"],
                              "task_id": target["task_id"], "event_id": target["event"]["event_id"]})

    def pending(target: dict, supplier_name: str | None, expect: str) -> None:
        out["pending_links"].append({"supplier": supplier_name, "expect": expect,
                                     "opportunity_id": target["opportunity_id"], "task_id": target["task_id"],
                                     "event_id": target["event"]["event_id"], "recorded_supplier": target["event"]["supplier"]})

    # 相似供应商与曾用名
    main = create("模拟电子包装")
    create("模拟电子包装（深圳）", region="模拟地区 · 深圳", category="模拟品类 · 缓冲材料")
    create("模拟电子包装（上海）", region="模拟地区 · 上海", category="模拟品类 · 缓冲材料")
    create("Mock Electronics Packaging（模拟）", category="模拟品类 · 外贸代理")
    renamed = create("华南精密模型厂（模拟）", category="模拟品类 · 手板模型")
    renamed = edit(renamed, "renamed", name="华南精密模型（东莞）有限公司（模拟）",
                   add_also_known_as=["华南精密模型制作"])
    # 两条路径上已有的报价：供应方写法等于档案现名的直接关联
    sim = create("模拟供应商")
    existing = quote_events_of(center)
    for index, target in enumerate(existing):
        if target["event"]["supplier"] == "模拟供应商":
            link(sim, f"existing-{index}", target)
    # 联系记录：时刻都在过去，第二条关联到一条路径 A 的商机
    opportunity_a = next((t["opportunity_id"] for t in out["linked"]), None)
    contact(main, "1", at=_ago(days=9), note="首次外联")
    contact(main, "2", method="phone", result="未接通，改约下周", evidence_ref=None, at=_ago(days=6),
            opportunity_id=opportunity_a)
    contact(main, "3", method="meeting", result="面谈：确认起订量 500", evidence_ref="会议纪要 m6-seed-mom-003",
            at=_ago(days=2))
    # 待关联的报价：各开一个新任务，不动 M5 预置的八个状态
    run_ids = [run["run_id"] for run in wb.list_runs(limit=-1)]
    used: set = set()
    run_id, item, task = fresh_task(center.fs, run_ids, "procurement", used)
    base_a = {"opportunity_id": None, "task_id": task["task_id"]}
    quotes_a = [
        record_event(center.fs, task, "quote", at=_ago(days=2), supplier="宁波鑫源包装（模拟）", spec="规格 A · 联验",
                     quantity=200, unit_price=8.8, currency="USD", delivery_terms="FOB", moq=100,
                     valid_until=_ago(days=-20)),
        record_event(center.fs, task, "quote", at=_ago(days=1), supplier="华南精密模型厂（模拟）", spec="手板模型 · 联验",
                     quantity=300),
    ]
    run_id, item, task = fresh_task(center.fs, run_ids, "creator", used)
    base_b = {"opportunity_id": None, "task_id": task["task_id"]}
    quotes_b = [
        record_event(center.fs, task, "quote", at=_ago(days=3), supplier="义乌创想工艺品（模拟）", spec="收纳袋 · 联验",
                     quantity=1000),
        record_event(center.fs, task, "quote", at=_ago(days=2), supplier="未建档供应方（模拟）", spec="定制钥匙扣 · 联验",
                     quantity=500, unit_price=2.4, currency="CNY", delivery_terms="EXW"),
    ]
    events = {(t["task_id"], t["event"]["event_id"]): t for t in quote_events_of(center)}
    create("宁波鑫源包装（模拟）", category="模拟品类 · 包装")
    create("义乌创想工艺品（模拟）", category="模拟品类 · 工艺品")
    for base, quotes in ((base_a, quotes_a), (base_b, quotes_b)):
        for quote in quotes:
            target = events[(base["task_id"], quote["event_id"])]
            supplier = next((name for name in out["suppliers"] if name == target["event"]["supplier"]), None)
            if supplier == "华南精密模型厂（模拟）":
                pending(target, "华南精密模型（东莞）有限公司（模拟）", "200：靠曾用名关联")
            elif supplier is None:
                pending(target, None, "422 supplier_mismatch：未建档的供应方")
            else:
                pending(target, supplier, "200")
    # 分页用
    for n in range(1, 31):
        create(f"模拟联验供应商 {n:03d}", category=f"模拟品类 {n % 5}", region=f"模拟地区 {n % 7}")
    out["contacts"] = 3
    out["supplier_total"] = len(out["suppliers"])
    return out


def seed_resource_center(db_path: Path, *, inputs_dir: Path | None = None) -> dict:
    """给 replay_seed 造出的已有隔离库追加 M6 资源中心数据（先 replay_seed、再本命令；实例须先停止）。

    库里没有 M5 模拟来源时拒绝写入：本命令只认本脚本造出的隔离库，不碰任何运营库。
    """
    if not db_path.is_file():
        raise FileNotFoundError(f"{db_path} 不存在：只给已造好的隔离库追加，新建请用 replay_seed --resource-center")
    try:
        extra: tuple[Path, ...] = ()
        if inputs_dir is not None:
            inputs_dir.resolve().relative_to(REPO)
    except ValueError:
        extra = (inputs_dir.resolve(),)
    wb = WorkbenchStore(db_path, REPO, replay_only=True, extra_roots=extra)
    try:
        from api.opportunities import OpportunityCenter

        center = OpportunityCenter(wb)
        sources = {source["source_id"] for source in wb.list_sources()}
        if not sources & {SIM_PROCUREMENT_SOURCE, SIM_CREATOR_SOURCE}:
            raise PermissionError("这个库不是 replay_seed 造出的隔离库（没有 M5 模拟来源）：拒绝写入")
        return seed_resource_data(wb, center)
    finally:
        wb.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m api.tests.replay_seed",
        description="给隔离工作台造联调数据（离线；只经既有业务层写入）。M5：库须不存在；"
                    "M6 追加：--resource-center 且不带 --inputs-dir，给已造好的隔离库补资源中心数据")
    parser.add_argument("db_path", type=Path, help="隔离工作台库文件（M5 造数须不存在；M6 追加须已存在）")
    parser.add_argument("--inputs-dir", type=Path,
                        help="合成模拟文件的存放目录（应是不入仓库的隔离目录，如 data/ui2-m6/isolated/sim）")
    parser.add_argument("--resource-center", action="store_true",
                        help="M6：造资源中心数据（供应商、联系记录、报价关联）。不带 --inputs-dir 时只做追加")
    args = parser.parse_args(argv)
    if not args.resource_center and args.inputs_dir is None:
        parser.error("M5 造数需要 --inputs-dir；只追加资源中心数据请用 --resource-center 且不带 --inputs-dir")
    try:
        import tests.offline_guard as guard

        guard.install()
    except ImportError:  # 从仓库根目录以外启动时没有 tests 包：造数本身只用回放文件，不依赖网络
        pass
    if args.resource_center and args.inputs_dir is None:
        result = seed_resource_center(args.db_path.resolve())
    else:
        result = seed_opportunity_center(args.db_path.resolve(), inputs_dir=args.inputs_dir.resolve(),
                                         resource_center=args.resource_center)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


def seed_recorded(wb: WorkbenchStore, *, prefix: str = "M5 录制回放") -> dict[str, dict]:
    """用随库的录制样本跑两条路径：路径 A 全量回放包，路径 B 模拟博主候选。返回各运行记录。"""

    return {
        "procurement": run_scout(wb, name=f"{prefix} · 路径 A", path_type="procurement",
                                 source_id="find-tender-replay"),
        "creator": run_scout(wb, name=f"{prefix} · 路径 B", path_type="creator",
                             source_id="creator-operator-file"),
    }


__all__ = ["SIM_PROCUREMENT_SOURCE", "SIM_CREATOR_SOURCE", "SIM_NOTE", "RESOURCE_NOTE", "A_PAST_DAYS", "B_PAST_DAYS",
           "run_scout", "save_w3_baselines", "fresh_task", "quote_events_of", "seed_resource_data",
           "seed_resource_center",
           "write_simulated_inputs", "register_simulated_sources", "seed_recorded", "pick_openable", "open_task",
           "record_event", "preset_validation_states", "seed_opportunity_center"]



if __name__ == "__main__":
    raise SystemExit(main())
