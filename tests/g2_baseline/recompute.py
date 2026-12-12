"""G2 v2 离线合成回归。独立公式检查身份，固定时间验证业务结果。"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import tempfile
import re
import shutil
import sqlite3

import sys
import traceback
import unittest.mock
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

sys.dont_write_bytecode = True  # 必须先于导入产品代码：不向仓库写 __pycache__
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
IDS = """S1-w1 S1-w2 S1-w3 S1-w4 S1-w5 S1-d1 S1-d2 S1-x1 S2-w1 S2-w2 S2-w3 S2-d1
S3-w1 S3-w2 S3-w3 S3-p1 S3-p2 S3-p3 S3-p4 S3-p5 S4-w1 S4-w2 S4-w3 S4-a1 S4-n1
S4-d1 S4-d2 S4-d3 S5-w1 S5-d1 S5-f1 S5-x1 S6-w1 S6-w2 S6-w3 S6-w4 S6-d1 S6-d2""".split()


class Clock(datetime):
    instant = datetime(2026, 12, 13, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):
        return cls.instant.astimezone(tz) if tz else cls.instant.replace(tzinfo=None)


NOTE = "模拟数据：G2 复算用合成样本，不代表任何真实买家、博主或供应商。"
MODEL_FORM = {  # 路径 B 单条需求的合成估算表单（走通门禁与粗排用，数值均为合成）
    "m_creator_quantity": "300", "m_supplier_moq": "100", "m_creator_price_per_unit": "25",
    "m_verify_hours": "6", "m_supply_fit": "strong", "m_collection_days": "30",
    "commercial_use": "allowed", "commercial_evidence": "模拟：与博主的邮件记录 g2-sim-mail-01",
}
RATE_KEYS = ("leads", "matured", "immatured", "confirmed", "contacted", "contacted_confirmed",
             "quote_denominator", "quote_immature")


# ---------------------------------------------------------------- 预期侧：映射规范的独立实现（不调用产品代码）

def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def wbop_id(data_class: str, lead_key: str) -> str:
    """工作台商机稳定引用。"""
    return "wbop-" + _sha(f"{data_class}\n{lead_key}")[:20]


def dmd_id(batch_id: str, lead_id: str) -> str:
    """需求线索稳定引用。"""
    return "dmd-" + _sha(f"{batch_id}\n{lead_id}")[:20]


def dem_id(scout_id: str, item_key: str, video_id: str, data_class: str, title: str) -> str:
    """路径 B 单条需求 id：去重键（sha256）的前 12 位。"""
    raw = json.dumps([scout_id, item_key, video_id, data_class, " ".join(title.split()).lower()], ensure_ascii=False)
    return "dem-" + _sha(raw)[:12]


def jkey(*parts) -> str:
    """键的序列化写法：JSON 数组、保留非 ASCII 字符、默认分隔符。"""
    return json.dumps(list(parts), ensure_ascii=False)


def post_key_of(url: str) -> str:
    """需求线索去重键：站点域名 + 规范化帖子路径；去协议、片段和全部查询参数。"""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().rsplit("@", 1)[-1].split(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    if host == "find-tender.service.gov.uk":
        return host + parts.path
    path = parts.path.rstrip("/").lower()
    forum = re.fullmatch(r"/t/(?:(?:[^/]*[^/\d][^/]*/)?)(\d+)(?:/\d+)?", path)
    if forum:
        return f"{host}/t/{forum.group(1)}"
    question = re.fullmatch(r"/questions/(\d+)(?:/[^/]+)?", path)
    if question:
        return f"{host}/questions/{question.group(1)}"
    slug_id = re.fullmatch(r"(.*/)[^/]*?-(\d{4,})", path)
    if slug_id:
        return f"{host}{slug_id.group(1).rstrip('/')}/{slug_id.group(2)}"
    return f"{host}{path}"


def resolve(value, ctx: dict):
    """把样例里的公式引用（$wbop / $dmd / $dem / $ref / $now）求值成预期值。"""
    if isinstance(value, list):
        return [resolve(v, ctx) for v in value]
    if not isinstance(value, dict) or len(value) != 1:
        return value
    kind, args = next(iter(value.items()))
    if kind == "$wbop":
        return wbop_id(args["data_class"], jkey(*resolve(args["lead_key"], ctx)))
    if kind == "$dmd":
        return dmd_id(args["batch_id"], args["lead_id"])
    if kind == "$dem":
        return dem_id(resolve(args["scout_id"], ctx), args["item_key"], args["video_id"], args["data_class"], args["title"])
    if kind == "$ref":
        return ctx[args]
    if kind == "$now":
        sign, body = re.fullmatch(r"([+-])((?:\d+[wdhms])+)", args).groups()
        units = {"w": "weeks", "d": "days", "h": "hours", "m": "minutes", "s": "seconds"}
        span = timedelta(**{units[unit]: int(num) for num, unit in re.findall(r"(\d+)([wdhms])", body)})
        return (ctx["now"] + (-span if sign == "-" else span)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return value


def same(want, got) -> bool:
    """严格比较：布尔不等于数字，列表与字典逐项比较。"""
    if isinstance(want, bool) or isinstance(got, bool):
        return want is got
    if isinstance(want, (int, float)) and isinstance(got, (int, float)):
        return want == got
    if isinstance(want, list) and isinstance(got, list):
        return len(want) == len(got) and all(same(a, b) for a, b in zip(want, got))
    if isinstance(want, dict) and isinstance(got, dict):
        return want.keys() == got.keys() and all(same(want[k], got[k]) for k in want)
    return type(want) is type(got) and want == got


# ---------------------------------------------------------------- 合成样本的构造（内容全部合成）

def tender_release(ocid, release_id, round_id, lots, buyer, *, date="2026-10-30T09:00:00Z", deadline="2027-06-30T12:00:00Z"):
    """一条合成的采购公告记录（OCDS 结构）。"""
    return {
        "ocid": ocid, "id": release_id, "date": date, "tag": ["tender"],
        "buyer": {"id": f"B-{buyer[:2]}", "name": buyer},
        "tender": {
            "id": round_id, "title": f"【合成】G2 需求 {ocid}", "status": "active",
            "mainProcurementCategory": "goods",
            "classification": {"scheme": "CPV", "id": "30000000", "description": "合成分类"},
            "tenderPeriod": {"endDate": deadline},
            "value": {"amount": 50000, "currency": "GBP"},
            "lots": [{"id": lot, "title": f"标段 {lot}"} for lot in lots],
            "items": [{"id": f"item-{i}", "relatedLot": lot} for i, lot in enumerate(lots)],
        },
    }


def creator_candidate(candidate_id, creator_id, handle, platform, *, counts=(3, 4)):
    """一个合成的博主候选（运营输入文件的条目，结构沿用产品自带合成样例）。信号观察日早于评估时点。"""
    return {
        "candidate_id": candidate_id,
        "creator": {"creator_id": creator_id, "handle": handle, "platform": platform},
        "authorization": {"evidence_ref": f"g2-auth-{candidate_id}", "signal_collection_usage": "allowed",
                          "commercial_use": "allowed", "basis": "reported", "source": "模拟：G2 合成授权记录"},
        "commitment": {"spec_confirmed": False, "purchase_intent_confirmed": False,
                       "evidence_ref": f"g2-commit-{candidate_id}", "basis": "tentative",
                       "source": "模拟：G2 合成沟通记录"},
        "demand": {"audience_signals": [
            {"type": "purchase_request" if k % 2 else "diy", "count": count,
             "evidence_ref": f"g2-sig-{candidate_id}-{k}", "observed_at": "2026-10-20",
             "basis": "tentative", "source": "模拟：G2 合成评论清单"} for k, count in enumerate(counts)],
            "basis": "tentative", "source": "模拟：G2 合成信号清单"},
        "supply_fit": {"category": "strong", "basis": "tentative", "source": "模拟：G2 合成判断"},
        "verify_cost": {"estimated_hours": 6, "basis": "tentative", "source": "模拟：G2 合成估工"},
        "product": {"creator_quantity": 200, "supplier_moq": 100, "creator_price_per_unit": 25,
                    "creator_price_low": 20, "creator_price_high": 30, "unit_production_cost": 9,
                    "fulfillment_per_unit": 4, "fulfillment_low": 3, "fulfillment_high": 6, "tax_rate": 0,
                    "design_cost": 400, "sampling_cost": 150, "ops_labor_hours": 20, "labor_hourly_rate": 15,
                    "other_fixed_cost": 0, "currency": "USD", "basis": "tentative", "source": "模拟：G2 合成估价"},
        "payment": {"collection_days": 30, "terms": "合成：交付后 30 天回款", "basis": "tentative",
                    "source": "模拟：G2 合成付款条件"},
    }


def outbound_receipt(receipt_id, sent_at):
    return {"receipt_id": receipt_id, "direction": "outbound", "kind": "poster", "sender": "G2 合成运营",
            "recipient": "合成发帖人", "sent_at": sent_at, "url": "https://forum.example.test/t/1/2",
            "body": "合成外发内容", "result": ""}


def demand_lead(lead_id, post_url, title, *, receipts=()):
    return {"lead_id": lead_id, "title": title, "status": "manual", "posted_at": "2026-11-18T14:28:24Z",
            "post_url": post_url, "author": "合成发布者（G2 样本）", "post_summary": "合成摘要。",
            "next_check": "合成核查问题。",
            "parts": [{"part": "合成部件", "manufacturer": "未指定", "role": "采购标的"}], "related_urls": [],
            "payer_keys": [], "receipts": list(receipts),
            "supply_evidence": [{"part": "合成部件", "channel": "合成参照", "basis": "当日实页",
                                 "observed_at": "2026-12-10", "observation": "合成观察",
                                 "url": "https://evidence.example.test/x"}]}


def manifest(batch_id, first_discovered_at, leads):
    return {"batch_id": batch_id, "title": f"G2 合成批次 {batch_id}", "data_class": "operational",
            "record_source": "G2 复算：脚本生成的合成清单（模拟数据）", "recorded_at": first_discovered_at,
            "first_discovered_at": first_discovered_at, "quote_deadline_hours": 72, "leads": leads}


def item_key(ocid, round_id, lot):
    return f"{ocid}|{round_id}|{lot}"


def pick(rows, **match):
    return [r for r in rows if all(r[k] == v for k, v in match.items())]


def one_all(values):
    """各值相同则给该值，否则给出取值列表（用于『每条都是 N』这类对照）。"""
    values = list(values)
    return values[0] if values and all(v == values[0] for v in values) else values


def attempt(fn, *, crash=False):
    """执行一个预期可能被拒的写入口：返回是否被接受及拒绝原因。"""
    try:
        fn()
        return {"accepted": True}
    except Exception as exc:
        from pigsy_scout.demand_pilot import DemandPilotError
        if not isinstance(exc, RuntimeError if crash else DemandPilotError):
            raise
        return {"accepted": False, "error": type(exc).__name__}


def http_status(fn):
    try:
        fn()
        return None
    except Exception as exc:  # noqa: BLE001
        return getattr(exc, "status_code", None)


def deep_merge(base: dict, override: dict) -> dict:
    out = json.loads(json.dumps(base))
    for key, value in (override or {}).items():
        out[key] = deep_merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


def sql_count(db_path, query, params=()):
    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        return conn.execute(query, params).fetchone()[0]


# ---------------------------------------------------------------- 现有结果侧：隔离环境

class Env:
    """一个场景一组独立文件：全新空目录 + 全新工作台库，经产品的管理组合根（Admin）建立，只经产品业务层写入。"""

    def __init__(self, root: Path, mod):
        self.dir = root
        self.dir.mkdir(parents=True)
        (self.dir / "fixtures" / "m2").mkdir(parents=True)
        # 默认 Scout 配置引用的两份合成估算基底：从仓库只读复制到临时目录，运行时不依赖仓库路径
        for name in ("simulated-procurement-base.json", "simulated-creator-base.json"):
            shutil.copyfile(REPO / "fixtures" / "m2" / name, self.dir / "fixtures" / "m2" / name)
        self.mod = mod
        self.cfg = mod.admin.AdminConfig(workbench_db=self.dir / "wb.sqlite", project_dir=self.dir,
                                        replay_only=True, tick_interval_seconds=0)
        self.admin = mod.admin.Admin(self.cfg)
        self.wb, self.center, self.fs = self.admin.wb, self.admin.opportunities, self.admin.opportunities.fs

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.wb.close()


class YoutubeEnv:
    """YouTube 线（路径 B 单条需求）：不走管理组合根，直接建工作台并注入返回合成响应的假打开器。"""

    def __init__(self, root: Path, mod):
        from tests.test_youtube_discovery import _sample_opener  # 产品测试自带的合成 YouTube 响应

        self.dir = root
        self.dir.mkdir(parents=True)
        (self.dir / "fixtures" / "m2").mkdir(parents=True)
        shutil.copyfile(REPO / "fixtures/m2/simulated-creator-base.json",
                        self.dir / "fixtures/m2/simulated-creator-base.json")
        key = self.dir / "yt_key.txt"
        key.write_text("SYNTH-KEY-G2\n", encoding="utf-8")
        self.mod = mod
        self.wb = mod.workbench.WorkbenchStore(self.dir / "wb.sqlite", self.dir, replay_only=False,
                                               youtube_api_key_file=str(key), youtube_opener=_sample_opener())
        assessments = mod.webassess.AssessmentStore(self.wb.db_path)
        self.fs = mod.webfollow.FollowStore(self.wb.db_path, project_dir=self.dir, workbench=self.wb,
                                            assessment_store=assessments)
        self.center = mod.opportunities.OpportunityCenter(self.wb)
        self.svc = mod.pathb_demand.PathBDemandService(self.wb, assessments, self.fs)

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.wb.close()


class Runner:
    def __init__(self, root: Path, samples: dict, mod):
        self.root, self.samples, self.mod = root, samples, mod
        self.envs: list = []
        self.results: dict[str, list] = {}
        self.failures: list[str] = []
        self.now = Clock.instant

    def env(self, name: str) -> Env:
        env = Env(self.root / name, self.mod)
        self.envs.append(env)
        return env

    def youtube_env(self, name: str) -> YoutubeEnv:
        env = YoutubeEnv(self.root / name, self.mod)
        self.envs.append(env)
        return env

    def close(self) -> None:
        for env in self.envs:
            env.close()

    # ---- 产品写入口（薄封装，全部转调产品代码） ----

    def package(self, env, name, releases):
        path = env.dir / name
        path.write_text(json.dumps({
            "uri": "pigsy-scout://g2-simulated/procurement", "version": "1.1",
            "publishedDate": "2026-10-30T09:00:00Z", "publisher": {"name": "G2 合成样本（非真实来源）"},
            "releases": releases}, ensure_ascii=False), encoding="utf-8")
        return name

    def replay_source(self, env, source_id, filename):
        env.wb.create_source(
            source_id=source_id, name=f"G2 合成回放源 {source_id}", connector=self.mod.find_tender.CONNECTOR,
            access_mode="replay_file", description=NOTE, data_scope="合成 OCDS 公告（模拟）",
            auth_subject="合成样本（无真实授权）", allowed_purposes=["procurement_scouting"], usage_policy="allowed",
            auth_note=NOTE, rate_limit_per_hour=120, endpoint_or_path=filename)

    def operator_source(self, env, source_id, filename):
        env.wb.create_source(
            source_id=source_id, name=f"G2 合成运营输入 {source_id}", connector=self.mod.cfg_mod.OPERATOR_CONNECTOR,
            access_mode="operator_file", description=NOTE, data_scope="合成博主候选（模拟）",
            auth_subject="合成样本（无真实授权）", allowed_purposes=["creator_scouting"], usage_policy="allowed",
            auth_note=NOTE, rate_limit_per_hour=120, endpoint_or_path=filename)

    def run_scout(self, env, name, path_type, source_id, *, observed_at, evaluated_at, config=None):
        cfg = deep_merge(self.mod.workbench.default_scout_config(path_type, source_id), config)
        scout = env.wb.create_scout(name=name, path_type=path_type, config=cfg)
        env.wb.set_scout_status(scout["scout_id"], "enabled")
        run = env.wb.start_run(scout["scout_id"], sync=True, observed_at=observed_at, evaluated_at=evaluated_at)
        if run["status"] != "succeeded":
            raise AssertionError(f"运行 {run['run_id']} 未成功：{run['status']} · {run.get('error_message')}")
        return scout, run

    def import_leads(self, env, name, data):
        path = env.dir / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return self.mod.demand_pilot.import_batch(env.cfg.workbench_db, path)

    # ---- 产品读模型 ----

    def opp_rows(self, env, as_of):
        """现行枚举的全部工作台商机：内部键（数据类、lead_key）与对外条目取自同一次快照。"""
        snap = env.center._snapshot(as_of)
        out = []
        for row in snap.rows:
            item = env.center._item(snap, row)
            out.append({
                "id": item["id"], "lead_key": row["lead_key"], "data_class": row["data_class"],
                "item_key": item["item_key"], "ocid": item["item_key"].split("|")[0], "status": item["status"],
                "batch_id": item["batch_id"], "first_pooled_at": item["created_at"],
                "discovery_count": item["discovery_count"], "evidence_count": item["evidence_count"],
                "scout_ids": sorted(row["scout_ids"]),
                "source_ids": sorted({d["source_id"] for d in row["discoveries"]}),
                "task_ids": list(row.get("task_ids") or []), "progress": item["progress"]})
        return out

    def demand_items(self, env):
        return env.admin.demand.list()["items"]

    def demand_state(self, env, batch_id, as_of):
        return next(s for s in self.mod.demand_pilot.list_states(env.cfg.workbench_db, as_of=utc(as_of))
                    if s["batch_id"] == batch_id)

    def review(self, env, run_ids, cutoff):
        """工作台批次复盘：产品按给定截止时点与冻结小时数复算两项核心指标。"""
        report = env.fs.batch_review_workbench(
            data_class="simulated", observation_hours=336, quote_hours=72, cutoff=cutoff,
            pooled_from="2026-01-01T00:00:00Z", pooled_to="2031-01-01T00:00:00Z", run_ids=run_ids)["report"]
        return {"confirmation": report["confirmation"], "contacted_confirmation": report["contacted_confirmation"],
                "quote": report["quote"], "counts": {k: report["counts"][k] for k in RATE_KEYS},
                "leads": [{k: row[k] for k in ("ocid", "lead_key", "matured", "contacted", "confirmed", "task_ids")}
                          | {"quote": {k: row["quote"].get(k) for k in ("status", "bucket")}}
                          for row in report["leads"]]}

    # ---- 对照 ----

    def emit(self, spec, case_id, actual, observed=None, ctx=None):
        case = next(c for c in spec["cases"] if c["id"] == case_id)
        if set(case["expect"]) != set(actual):
            raise ValueError(f"{case_id} 实际检查字段与基线不一致")
        expected = {key: resolve(value, {**(ctx or {}), "now": self.now}) for key, value in case["expect"].items()}
        diffs = [{"key": key, "expected": expected[key], "actual": actual.get(key),
                  "located_at": (case.get("located_at") or {}).get(key),
                  "difference": (case.get("difference") or {}).get(key)}
                 for key in expected if key not in actual or not same(expected[key], actual[key])]
        self.results[spec["id"]].append({
            "id": case_id, "line": case["line"], "title": case["title"], "rule": case.get("rule"),
            "verdict": "diff" if diffs else "match", "expect": expected, "actual": actual,
            "differences": diffs, "observed": observed or {}})

    def run(self, scenario_id, builders):
        spec = next(s for s in self.samples["scenarios"] if s["id"] == scenario_id)
        self.results.setdefault(scenario_id, [])
        failure = None
        for builder in builders:
            try:
                builder(self, spec)
            except Exception as exc:  # noqa: BLE001 - 场景中途失败：记下来，不让后面的场景跟着停
                failure = f"{type(exc).__name__}: {str(exc)[:300]}\n{traceback.format_exc(limit=4)[-700:]}"
                self.failures.append(f"{scenario_id} / {builder.__name__}: {type(exc).__name__}: {str(exc)[:200]}")
        done = {entry["id"] for entry in self.results[scenario_id]}
        if failure is not None:
            for case in spec["cases"]:
                if case["id"] not in done:
                    self.results[scenario_id].append({
                        "id": case["id"], "line": case["line"], "title": case["title"], "verdict": "error",
                        "actual": {"stopped_at": failure}, "differences": [], "observed": {}})
        order = {case["id"]: index for index, case in enumerate(spec["cases"])}
        self.results[scenario_id].sort(key=lambda entry: order[entry["id"]])


# ---------------------------------------------------------------- 场景 S1 · 跨来源同需求

def scenario_s1(runner, spec):
    cases = {c["id"]: c for c in spec["cases"]}
    buyer = runner.samples["defaults"]["buyer"]
    as_of, evaluated, pooled = (runner.samples["time"][k] for k in ("as_of", "evaluated", "pooled"))
    w1 = cases["S1-w1"]["input"]
    pairs = {name: cases[f"S1-{name}"]["input"] for name in ("w2", "w3", "w4")}
    x1 = cases["S1-x1"]["input"]

    env = runner.env("s1-workbench")
    runs: list = []
    shared = tender_release(w1["ocid"], w1["release_id"], w1["round"], w1["lots"], buyer)
    releases = {name: [tender_release(c[side]["ocid"], f"rel-g2-{name}-{side}", c["round"],
                                      c[side].get("lots", ["LOT-1"]), buyer) for side in ("a", "b")]
                for name, c in pairs.items()}
    for index, label in enumerate(("甲", "乙")):
        side = "ab"[index]
        runner.replay_source(env, w1["sources"][index], runner.package(
            env, f"pkg-{side}.json", [shared, *(rel[index] for rel in releases.values())]))
        runs.append(runner.run_scout(env, f"G2 S1 门户{label}", "procurement", w1["sources"][index],
                                     observed_at=w1["observed_at"][index], evaluated_at=evaluated)[1])

    def pair_rows(name):
        c = pairs[name]
        keys = {item_key(c[s]["ocid"], c["round"], c[s].get("lots", ["LOT-1"])[0]) for s in ("a", "b")}
        return [r for r in runner.opp_rows(env, as_of) if r["item_key"] in keys]

    rows = pick(runner.opp_rows(env, as_of), item_key=item_key(w1["ocid"], w1["round"], w1["lots"][0]))
    runner.emit(spec, "S1-w1", {
        "opportunities": len(rows), "discovery_count": rows[0]["discovery_count"],
        "evidence_count": rows[0]["evidence_count"], "first_pooled_at": rows[0]["first_pooled_at"],
        "id": rows[0]["id"]},
        {"lead_key": rows[0]["lead_key"], "scout_ids": rows[0]["scout_ids"], "source_ids": rows[0]["source_ids"]})

    before = {name: sorted(r["id"] for r in pair_rows(name)) for name in pairs}
    runner.emit(spec, "S1-w2", {"opportunities": len(pair_rows("w2"))}, {"ids": before["w2"]})

    notes = env.admin.verification_notes  # 归并前给两条旧商机各记一条核查记录
    for index, row in enumerate(pair_rows("w3")):
        notes.append("workbench_opportunity", row["id"], {
            "question": "合成核查问题", "result": "partial", "note": "合成明细", "evidence_ref": "g2://note/w3",
            "follow_up": None, "operator": "G2 运营", "idempotency_key": f"g2-note-w3-{index}"},
            digest=f"g2-digest-w3-{index}", recorded_at=runner.mod.admin.read_time())
    mod = runner.mod  # 归并前：在其中一条旧商机上开验证任务、提交一个动作
    mod.seed.save_w3_baselines(env.center, [r["run_id"] for r in runs], coarse_pass=20)
    pre = pair_rows("w3")[0]
    pre_task = mod.seed.open_task(env.fs, pre["batch_id"], pre["item_key"], opened_at="2026-11-03T00:00:00Z", due_in_days=30)
    action = {"action": "reply", "task_id": pre_task["task_id"],
              "expected_version": env.center.detail(pre["id"], as_of=as_of)["version"], "idempotency_key": "g2-w5-reply",
              "operator": "G2 运营", "role": "operator", "recipient": pre_task["payer_keys_list"][0],
              "at": "2026-11-04T00:00:00Z", "evidence_ref": "g2://email/w5", "note": "合成外联"}
    saved = env.center.submit(pre["id"], action, digest=mod.app.payload_digest(action))
    env.fs.add_merge_group(pairs["w3"]["merge_group"], note="G2 合成：两个门户的同一需求")
    merged = pair_rows("w3")
    merged_detail = env.center.detail(merged[0]["id"], as_of=as_of) if merged else None
    runner.emit(spec, "S1-w5", {
        "task_still_bound": bool(merged_detail)
        and pre_task["task_id"] in [t["task_id"] for t in merged_detail["tasks"]],
        "action_still_attached": [e["action_id"] for e in merged_detail["timeline"] if e["kind"] == "event"]
        == [saved["action"]["action_id"]]},
        {"task_id": pre_task["task_id"], "submitted_on": pre["id"], "merged_id": merged[0]["id"] if merged else None,
         "merged_tasks": [t["task_id"] for t in merged_detail["tasks"]] if merged_detail else None})
    runner.emit(spec, "S1-w3", {
        "opportunities": len(merged),
        "old_ids_resolve": len(before["w3"]) == 2 and all(
            env.center.detail(old, as_of=as_of)["id"] == merged[0]["id"] for old in before["w3"]),
        "notes_attached_after_merge": len(env.center.detail(merged[0]["id"], as_of=as_of)["notes"]) if merged else 0},
        {"ids_before_merge": before["w3"], "ids_after_merge": sorted(r["id"] for r in merged),
         "lead_key_after_merge": sorted(r["lead_key"] for r in merged),
         "unmerged_ids_unchanged": sorted(r["id"] for r in pair_rows("w2")) == before["w2"]})

    env.fs.add_merge_group(pairs["w4"]["merge_group"], note="G2 合成：两个门户的同一需求（标段编号不同）")
    rows = pair_rows("w4")
    runner.emit(spec, "S1-w4", {"opportunities": len(rows)}, {"lead_keys": sorted(r["lead_key"] for r in rows)})

    d1 = cases["S1-d1"]["input"]
    for side in ("a", "b"):
        runner.import_leads(env, f"{d1[side]['batch_id']}.json", manifest(
            d1[side]["batch_id"], d1["first_discovered_at"],
            [demand_lead(d1[side]["lead_id"], d1[side]["post_url"], f"合成需求 {side}")]))
    items = runner.demand_items(env)
    states = runner.mod.demand_pilot.list_states(env.cfg.workbench_db, as_of=utc(d1["as_of"]))
    runner.emit(spec, "S1-d1", {"demand_leads": len(items), "matured_denominator": sum(s["matured"] for s in states)},
                {"batches": sorted({i["batch_id"] for i in items}),
                 "post_keys": [env.admin.demand.detail(i["id"])["post_key"] for i in items]})

    d2 = cases["S1-d2"]["input"]
    runner.import_leads(env, "g2-s1-d2-a.json", manifest(
        d2["first"]["batch_id"], d2["first_discovered_at"],
        [demand_lead(d2["first"]["lead_id"], d2["first"]["post_url"], "合成需求 原帖")]))
    second = attempt(lambda: runner.import_leads(env, "g2-s1-d2-b.json", manifest(
        d2["second"]["batch_id"], d2["first_discovered_at"],
        [demand_lead(d2["second"][k]["lead_id"], d2["second"][k]["post_url"], f"合成需求 {k}")
         for k in ("new", "dup")])))
    items = runner.demand_items(env)
    runner.emit(spec, "S1-d2", {"rejected": not second["accepted"],
        "duplicate_imported": any(i["lead_id"] == "lead-dup" for i in items),
        "new_lead_imported": any(i["lead_id"] == "lead-new" for i in items)}, {"second_import": second})

    cross = runner.env("s1-cross")
    runner.replay_source(cross, "g2-s1-replay-x", runner.package(
        cross, "pkg-x.json", [tender_release(x1["ocid"], x1["release_id"], x1["round"], x1["lots"], buyer)]))
    _, run = runner.run_scout(cross, "G2 S1 跨线", "procurement", "g2-s1-replay-x",
                              observed_at=pooled, evaluated_at=evaluated)
    notice = run["items"][0].get("notice_url") or runner.mod.find_tender.NOTICE_URL + x1["release_id"]
    demand = x1["demand"]
    runner.import_leads(cross, "g2-s1-x1.json", manifest(
        demand["batch_id"], demand["first_discovered_at"],
        [demand_lead(demand["lead_id"], notice, "合成需求 同一公告")]))
    opp = pick(runner.opp_rows(cross, as_of), item_key=item_key(x1["ocid"], x1["round"], x1["lots"][0]))[0]
    items = runner.demand_items(cross)
    linked = bool(cross.center.detail(opp["id"], as_of=as_of)["related_records"]) or any(
        cross.admin.demand.detail(i["id"])["related_records"] for i in items)
    runner.import_leads(cross, "g2-s1-other.json", manifest(
        "g2-distinct", demand["first_discovered_at"],
        [demand_lead("other", notice.replace("109999", "109998"), "合成需求 同年另一公告")]))
    notices = runner.demand_items(cross)
    runner.emit(spec, "S1-x1", {
        "distinct_notices": len({cross.admin.demand.detail(i["id"])["post_key"] for i in notices}),
        "references": 1 + sum(1 for i in items if i["post_url"] == notice),
        "linked": linked,
        "id_formula_holds": all(i["id"] == dmd_id(i["batch_id"], i["lead_id"]) for i in items),
        "post_key_formula_holds": all(cross.admin.demand.detail(i["id"])["post_key"] == post_key_of(i["post_url"])
                                      for i in notices)},
        {"workbench_id": opp["id"], "demand_ids": [i["id"] for i in items], "shared_post_url": notice})


# ---------------------------------------------------------------- 场景 S2 · 同公告不同标段

def scenario_s2(runner, spec):
    cases = {c["id"]: c for c in spec["cases"]}
    buyer, as_of = runner.samples["defaults"]["buyer"], runner.samples["time"]["as_of"]
    evaluated, pooled = runner.samples["time"]["evaluated"], runner.samples["time"]["pooled"]
    m1, m2, m3 = (cases[k]["input"] for k in ("S2-w1", "S2-w2", "S2-w3"))

    def releases(notice):
        return [tender_release(notice["ocid"], rid, notice["round"], notice["lots"], buyer,
                               date="2026-10-30T09:00:00Z" if index == 0 else "2026-10-31T09:00:00Z")
                for index, rid in enumerate(notice["release_ids"])]

    env = runner.env("s2-workbench")
    runner.replay_source(env, "g2-s2-replay",
                         runner.package(env, "pkg-lots.json", releases(m1) + releases(m2) + releases(m3)))
    runner.replay_source(env, "g2-s2-replay-m3", runner.package(env, "pkg-m3.json", releases(m3)))
    runner.run_scout(env, "G2 S2 按标段", "procurement", "g2-s2-replay", observed_at=pooled, evaluated_at=evaluated)

    def notice_rows(notice):
        return sorted((r for r in runner.opp_rows(env, as_of) if r["ocid"] == notice["ocid"]), key=lambda r: r["lead_key"])

    def report(case_id, notice, extra=None):
        rows = notice_rows(notice)
        runner.emit(spec, case_id, {
            "opportunities": len(rows), "evidence_count_each": one_all(r["evidence_count"] for r in rows), **(extra or {})},
            {"item_keys": [r["item_key"] for r in rows], "lead_keys": [r["lead_key"] for r in rows]})

    rows = notice_rows(m1)
    report("S2-w1", m1, {"ids": [next(r["id"] for r in rows if r["item_key"].endswith(f"|{lot}")) for lot in m1["lots"]]})
    report("S2-w2", m2)

    runner.run_scout(env, "G2 S2 截止规则关闭", "procurement", "g2-s2-replay-m3",
                     observed_at="2026-11-03T00:00:00Z", evaluated_at=evaluated,
                     config={"screening": {"tender_deadline_enabled": False}})
    report("S2-w3", m3)

    d1 = cases["S2-d1"]["input"]
    outcomes = {}
    for name in ("fragment", "path"):
        batch = d1[name]

        def try_import(batch=batch):
            return runner.import_leads(env, f"{batch['batch_id']}.json", manifest(
                batch["batch_id"], d1["first_discovered_at"],
                [demand_lead(l["lead_id"], l["post_url"], f"合成标段 {l['lead_id']}") for l in batch["leads"]]))

        outcomes[name] = attempt(try_import)
    items = runner.demand_items(env)
    runner.emit(spec, "S2-d1", {
        "path_accepted": outcomes["path"]["accepted"], "fragment_batch_accepted": outcomes["fragment"]["accepted"], "leads_imported": len(items)},
        {"imports": outcomes, "post_keys": [env.admin.demand.detail(i["id"])["post_key"] for i in items],
         "post_keys_match_formula": all(env.admin.demand.detail(i["id"])["post_key"] == post_key_of(i["post_url"])
                                        for i in items)})


# ---------------------------------------------------------------- 场景 S3 · 同博主不同需求

def scenario_s3_workbench(runner, spec):
    cases = {c["id"]: c for c in spec["cases"]}
    w1, w3 = cases["S3-w1"]["input"], cases["S3-w3"]["input"]
    pooled, evaluated, as_of = (runner.samples["time"][k] for k in ("pooled", "evaluated", "as_of"))
    env = runner.env("s3-workbench")

    def inputs(filename, platform, candidates):
        (env.dir / filename).write_text(json.dumps({
            "data_class": "simulated", "currency": "USD", "note": "模拟数据：G2 合成博主候选",
            "candidates": [creator_candidate(cid, w1["creator_id"], w1["handle"], platform, counts=w1["signal_counts"])
                           for cid in candidates]}, ensure_ascii=False), encoding="utf-8")
        return filename

    plans = [("g2-s3-in-a", inputs("creator-a.json", w1["platform"], w1["candidates"]), pooled, "甲"),
             ("g2-s3-in-b", inputs("creator-b.json", w1["platform"], w1["candidates"]), "2026-11-03T00:00:00Z", "乙"),
             ("g2-s3-in-c", inputs("creator-c.json", w3["platform_variant"], [w3["candidate"]]),
              "2026-11-04T00:00:00Z", "丙")]
    for source_id, filename, observed, label in plans:
        if label == "丙":
            before = runner.opp_rows(env, as_of)
        runner.operator_source(env, source_id, filename)
        runner.run_scout(env, f"G2 S3 博主{label}", "creator", source_id, observed_at=observed, evaluated_at=evaluated)

    def by_candidate(candidate, rows):  # 不看平台名写法：同一候选在任何写法下的全部商机
        return [r for r in rows if json.loads(r["lead_key"])[3] == candidate]

    def by_lead(candidate, rows):  # 完整键：[creator, 平台, 博主显示名, 候选]（现行实现的博主位置取显示名）
        return [r for r in rows if r["lead_key"] == jkey("creator", w1["platform"], w1["handle"], candidate)]

    rows = runner.opp_rows(env, as_of)
    first = by_lead(w1["candidates"][0], rows) + by_lead(w1["candidates"][1], rows)
    runner.emit(spec, "S3-w1", {
        "opportunities": len(first), "evidence_count_each": one_all(r["evidence_count"] for r in first),
        "ids": [r["id"] for r in first]},
        {"lead_keys": sorted(r["lead_key"] for r in first)})
    after = [r["discovery_count"] for r in first]
    first = [r for candidate in w1["candidates"] for r in by_lead(candidate, before)]
    runner.emit(spec, "S3-w2", {"after_variant": after,
        "opportunities": len(first), "discovery_count_each": one_all(r["discovery_count"] for r in first),
        "evidence_count_each": one_all(r["evidence_count"] for r in first)},
        {"lead_keys": sorted(r["lead_key"] for r in first)})
    runner.emit(spec, "S3-w3", {"opportunities": len(by_candidate(w3["candidate"], rows))},
                {"lead_keys": sorted(r["lead_key"] for r in by_candidate(w3["candidate"], rows))})


def scenario_s3_youtube(runner, spec):
    cases = {c["id"]: c for c in spec["cases"]}
    p1, p3, p5 = (cases[k]["input"] for k in ("S3-p1", "S3-p3", "S3-p5"))
    as_of, pooled, evaluated = (runner.samples["time"][k] for k in ("as_of", "pooled", "evaluated"))
    mod = runner.mod
    env = runner.youtube_env("s3-youtube")

    def yt_scout(name):
        cfg = deep_merge(mod.workbench.default_scout_config("creator", "youtube-public-api"), {"screening": {
            "youtube_discovery": {"query": p1["query"], "channel_country": ["US"], "followers_min": 10000,
                                  "followers_max": 100000, "max_pages": 1}}})
        scout = env.wb.create_scout(name=name, path_type="creator", config=cfg)
        env.wb.set_scout_status(scout["scout_id"], "enabled")
        run = env.wb.start_run(scout["scout_id"], sync=True)
        if run["status"] != "succeeded":
            raise AssertionError(f"运行 {run['run_id']} 未成功：{run['status']} · {run.get('error_message')}")
        return scout, run

    def form(run, title, video_id):
        return {"run_id": run["run_id"], "item_key": p1["item_key"], "video_id": video_id, "title": title,
                "need_text": "合成需求描述", "existing_supply": "合成：自制", "our_value": "合成：批量加工",
                "payer": "@synthhit", "deliverable": "合成交付物 100 套", "signal_type": "diy", "signal_count": "1",
                "signal_observed_at": "2026-11-20", "reason": "G2 合成：先估算再决定", "simulated": "1"}

    def demands(**match):
        return [d for d in env.svc.demands.list() if all(d[k] == v for k, v in match.items())]

    scout_a, run_a = yt_scout("G2 S3 YouTube 甲")
    scout_b, run_b = yt_scout("G2 S3 YouTube 乙")
    first, _ = env.svc.create(form(run_a, p1["title"], p1["video_id"]))
    env.svc.create(form(run_a, p1["second_title"], p1["second_video_id"]))
    runner.emit(spec, "S3-p1", {
        "demands": len(env.svc.demands.list()), "opportunities_before_forward": len(runner.opp_rows(env, as_of))},
        {"demand_ids": sorted(d["demand_id"] for d in env.svc.demands.list()),
         "run_ids": [run_a["run_id"], run_b["run_id"]]})

    _, created = env.svc.create(form(run_a, p1["title"], p1["video_id"]))
    runner.emit(spec, "S3-p2", {"created": created, "demands": len(env.svc.demands.list())}, {})

    env.svc.create(form(run_b, p3["title"], p3["video_id"]))
    same = demands(item_key=p1["item_key"], video_id=p3["video_id"], title=p3["title"])
    runner.emit(spec, "S3-p3", {"demands_for_same_demand": len(same)},
                {"demand_ids": sorted(d["demand_id"] for d in same), "dedupe_keys": len({d["dedupe_key"] for d in same})})

    env.svc.assess(first["demand_id"], MODEL_FORM)
    env.svc.forward(first["demand_id"], owner="G2 运营", question="G2 合成：是否转入验证")
    rows = runner.opp_rows(env, as_of)
    runner.emit(spec, "S3-p4", {"opportunities": len(rows), "id": rows[0]["id"] if rows else None},
                {"lead_key": rows[0]["lead_key"] if rows else None,
                 "first_pooled_at": rows[0]["first_pooled_at"] if rows else None},
                ctx={"scout_id": scout_a["scout_id"]})

    (env.dir / "creator-op.json").write_text(json.dumps({
        "data_class": "simulated", "currency": "USD", "note": "模拟数据：G2 合成博主候选",
        "candidates": [creator_candidate(p5["operator_candidate"], p5["operator_creator_id"], "@synthhit",
                                          p5["operator_platform"])]}, ensure_ascii=False), encoding="utf-8")
    runner.operator_source(env, "g2-s3-op", "creator-op.json")
    runner.run_scout(env, "G2 S3 运营输入", "creator", "g2-s3-op", observed_at=pooled, evaluated_at=evaluated)
    rows = runner.opp_rows(env, as_of)
    same = [r for r in rows if json.loads(r["lead_key"])[3] in {first["demand_id"], p5["operator_candidate"]}]
    runner.emit(spec, "S3-p5", {"opportunities": len(same)}, {"lead_keys": sorted(r["lead_key"] for r in same)})


# ---------------------------------------------------------------- 场景 S4 · 中断重试

def scenario_s4(runner, spec):
    cases = {c["id"]: c for c in spec["cases"]}
    time, buyer, mod = runner.samples["time"], runner.samples["defaults"]["buyer"], runner.mod
    as_of, evaluated = time["as_of"], time["evaluated"]
    w1, w2, w3 = (cases[k]["input"] for k in ("S4-w1", "S4-w2", "S4-w3"))
    key = item_key(w1["ocid"], w1["round"], w1["lots"][0])
    env = runner.env("s4-workbench")

    original = tender_release(w1["ocid"], w1["release_id"], w1["round"], w1["lots"], buyer)
    runner.replay_source(env, "g2-s4-replay", runner.package(env, "pkg-n1.json", [original]))
    runner.replay_source(env, "g2-s4-replay-plus", runner.package(
        env, "pkg-n1-plus.json", [original, dict(original, id=w3["new_release_id"], date="2026-11-05T09:00:00Z")]))
    scout, run1 = runner.run_scout(env, "G2 S4 采购", "procurement", "g2-s4-replay",
                                   observed_at=w1["observed_at"][0], evaluated_at=evaluated)
    env.wb.start_run(scout["scout_id"], sync=True, observed_at=w1["observed_at"][1], evaluated_at=evaluated)

    def hits():
        return pick(runner.opp_rows(env, as_of), item_key=key)

    row = hits()[0]
    first_id = row["id"]
    runner.emit(spec, "S4-w1", {
        "opportunities": len(hits()), "discovery_count": row["discovery_count"],
        "evidence_count": row["evidence_count"], "first_pooled_at": row["first_pooled_at"], "id": row["id"]},
        {"runs_on_scout": len(env.wb.list_runs(scout_id=scout["scout_id"], limit=-1))})

    mod.seed.save_w3_baselines(env.center, [run1["run_id"]], coarse_pass=5)
    task = mod.seed.open_task(env.fs, run1["run_id"], key, opened_at=w2["task_opened_at"], due_in_days=30)
    payer = task["payer_keys_list"][0]

    def events(kind=None):
        return sql_count(env.cfg.workbench_db, "SELECT COUNT(*) FROM validation_events WHERE task_id = ?"
                         + (" AND type = ?" if kind else ""), (task["task_id"], kind) if kind else (task["task_id"],))

    def crash(run_id):  # 模拟：入池已提交之后的进程中途中断（产品自带的注入点）
        raise RuntimeError(f"G2 模拟：运行 {run_id} 入池提交后进程中断")

    failed = env.wb.start_run(scout["scout_id"], sync=True, observed_at=w2["crash_observed_at"],
                              evaluated_at=evaluated, after_pool_commit_hook=crash)
    tasks_before = hits()[0]["task_ids"]
    retry = env.wb.retry_run(failed["run_id"], sync=True)
    again = mod.seed.open_task(env.fs, run1["run_id"], key, opened_at=w2["task_opened_at"], due_in_days=30)
    row = hits()[0]
    runner.emit(spec, "S4-w2", {
        "failed_run_status": failed["status"], "retry_status": retry["status"],
        "retry_points_to_failed": retry["retry_of_run_id"] == failed["run_id"],
        "evidence_inserted_on_retry": (retry.get("summary") or {}).get("inserted"),
        "opportunities": len(hits()), "evidence_count": row["evidence_count"],
        "tasks_after_retry": len(row["task_ids"]),
        "task_ids_unchanged": row["task_ids"] == tasks_before and again["task_id"] == task["task_id"]},
        {"failed_run_error": failed.get("error_message"), "retry_summary": retry.get("summary"),
         "discovery_count": row["discovery_count"]})

    before_correction = hits()[0]["evidence_count"]
    runner.run_scout(env, "G2 S4 新证据", "procurement", "g2-s4-replay-plus",
                     observed_at=w3["new_observed_at"], evaluated_at=w3["new_observed_at"])
    row = hits()[0]
    runner.emit(spec, "S4-w3", {"before_correction": before_correction,
        "id_stable": row["id"] == first_id, "discovery_count": row["discovery_count"],
        "evidence_count": row["evidence_count"]}, {"batch_id": row["batch_id"], "source_ids": row["source_ids"]})

    digest = mod.app.payload_digest
    body = {"action": "reply", "task_id": task["task_id"],
            "expected_version": env.center.detail(row["id"], as_of=as_of)["version"],
            "idempotency_key": "g2-reply-1", "operator": "G2 运营", "role": "operator", "recipient": payer,
            "at": cases["S4-a1"]["input"]["at"], "evidence_ref": "g2://email/1", "note": "合成外联"}
    env.center.submit(row["id"], body, digest=digest(body))
    before = events()
    replayed = env.center.submit(row["id"], body, digest=digest(body))["action"]["replayed"]
    other = dict(body, note="改过的内容")
    runner.emit(spec, "S4-a1", {
        "replayed": replayed, "events_added_by_replay": events() - before,
        "mismatch_status": http_status(lambda: env.center.submit(row["id"], other, digest=digest(other)))},
        {"events_before_replay": before, "events_after_replay": events()})

    notes = env.admin.verification_notes
    version_before = env.center.detail(row["id"], as_of=as_of)["version"]
    payload = {"question": "合成核查问题", "result": "partial", "note": "合成明细", "evidence_ref": "g2://note/1",
               "follow_up": "合成后续", "operator": "G2 运营", "idempotency_key": "g2-note-1"}
    notes.append("workbench_opportunity", row["id"], payload, digest="g2-digest-1", recorded_at=mod.admin.read_time())
    note_replayed = notes.append("workbench_opportunity", row["id"], payload, digest="g2-digest-1",
                                 recorded_at=mod.admin.read_time())["replayed"]
    runner.emit(spec, "S4-n1", {
        "replayed": note_replayed,
        "rows": sql_count(env.cfg.workbench_db, "SELECT COUNT(*) FROM admin_verification_notes WHERE entity_id = ?",
                          (row["id"],)),
        "mismatch_status": http_status(lambda: notes.append(
            "workbench_opportunity", row["id"], dict(payload, note="改过的内容"), digest="g2-digest-2",
            recorded_at=mod.admin.read_time())),
        "version_unchanged": env.center.detail(row["id"], as_of=as_of)["version"] == version_before},
        {"version_before": version_before})

    d1 = cases["S4-d1"]["input"]
    data = manifest(d1["batch_id"], d1["first_discovered_at"],
                    [demand_lead(d1["lead_id"], d1["post_url"], "合成需求 A")])
    runner.import_leads(env, "g2-s4-d1.json", data)
    second = runner.import_leads(env, "g2-s4-d1.json", data)
    runner.emit(spec, "S4-d1", {"batch_created_second": second["actions"]["batch_created"],
                                "leads_added_second": second["actions"]["leads_added"]},
                {"second_actions": second["actions"]})

    d2 = cases["S4-d2"]["input"]
    data = manifest(d2["batch_id"], d2["first_discovered_at"],
                    [demand_lead(d2["lead_id"], d2["post_url"], "合成需求 B")])

    def boom(*_args, **_kwargs):  # 模拟：批次与线索行写入之后、提交之前进程中途中断
        raise RuntimeError("G2 模拟：导入写入中途进程中断")

    with unittest.mock.patch.object(mod.demand_pilot, "summarise", boom):
        crashed = attempt(lambda: runner.import_leads(env, "g2-s4-d2.json", data), crash=True)

    def d2_counts():  # 只数本批次的行（库里还有前面场景导入的批次）
        query = "SELECT COUNT(*) FROM {} WHERE batch_id = ?"
        return {"batches": sql_count(env.cfg.workbench_db, query.format("demand_batches"), (d2["batch_id"],)),
                "leads": sql_count(env.cfg.workbench_db, query.format("demand_leads"), (d2["batch_id"],))}

    after_crash = d2_counts()
    runner.import_leads(env, "g2-s4-d2.json", data)
    after_retry = d2_counts()
    runner.emit(spec, "S4-d2", {
        "batches_after_crash": after_crash["batches"], "leads_after_crash": after_crash["leads"],
        "batches_after_retry": after_retry["batches"], "leads_after_retry": after_retry["leads"]},
        {"crashed_import": crashed})

    d3 = cases["S4-d3"]["input"]
    base = [demand_lead(d3["lead_id"], d3["post_url"], "合成需求 C")]
    runner.import_leads(env, "g2-s4-d3.json", manifest(d3["batch_id"], d3["first_discovered_at"], base))
    changed = attempt(lambda: runner.import_leads(env, "g2-s4-d3-changed.json", manifest(
        d3["batch_id"], d3["first_discovered_at"],
        [demand_lead(d3["lead_id"], d3["post_url"], "合成需求 C",
                     receipts=[outbound_receipt("rc-1", "2026-12-11T09:00:00Z")])])))
    other_batch = attempt(lambda: runner.import_leads(
        env, "g2-s4-d3-b.json", manifest(d3["other_batch_id"], d3["first_discovered_at"], base)))
    lead = next(i for i in runner.demand_items(env) if i["batch_id"] == d3["batch_id"])
    evidence = env.dir / "outbound.json"
    evidence.write_text(json.dumps({"batch_id": d3["batch_id"], "lead_id": d3["lead_id"],
                                    "data_class": "operational",
                                    "outbound_receipts": [outbound_receipt("rc-1", "2026-12-11T09:00:00Z")]}))
    state = mod.demand_pilot.import_lead_evidence(env.cfg.workbench_db, evidence)
    runner.emit(spec, "S4-d3", {
        "changed_manifest": changed["accepted"], "duplicate_batch": other_batch["accepted"],
        "confirmations": state["buyer_confirmed"],
        "append_to_existing_accepted": bool(env.admin.demand.detail(lead["id"])["receipts"]),
        "duplicate_in_new_batch_imported": any(i["batch_id"] == d3["other_batch_id"]
                                               for i in runner.demand_items(env))},
        {"same_batch_changed_content": changed, "new_batch_same_post": other_batch})


# ---------------------------------------------------------------- 场景 S5 · 未成熟

def scenario_s5(runner, spec):
    cases = {c["id"]: c for c in spec["cases"]}
    buyer, mod = runner.samples["defaults"]["buyer"], runner.mod
    as_of = runner.samples["time"]["as_of"]
    env = runner.env("s5-workbench")

    w1 = {k: resolve(v, {"now": runner.now}) for k, v in cases["S5-w1"]["input"].items()}
    key = item_key(w1["ocid"], w1["round"], w1["lots"][0])
    x1 = cases["S5-x1"]["input"]
    runner.replay_source(env, "g2-s5-replay", runner.package(
        env, "pkg-u1.json", [tender_release(w1["ocid"], w1["release_id"], w1["round"], w1["lots"], buyer)]))
    runner.replay_source(env, "g2-s5-replay-v1", runner.package(
        env, "pkg-v1.json", [tender_release("ocds-g2-v1", "rel-g2-v1", "round-g2-v1", ["LOT-1"], buyer)]))
    _, run = runner.run_scout(env, "G2 S5 未成熟", "procurement", "g2-s5-replay",
                              observed_at=w1["pooled_at"], evaluated_at=w1["pooled_at"])
    mod.seed.save_w3_baselines(env.center, [run["run_id"]], coarse_pass=5)
    task = mod.seed.open_task(env.fs, run["run_id"], key, opened_at=w1["task_opened_at"], due_in_days=30)
    mod.seed.record_event(env.fs, task, "buyer_confirmation", at=w1["confirmed_at"],
                          organization=task["payer_keys_list"][0], spec="合成规格", quantity=120)

    early_row = pick(runner.opp_rows(env, w1["as_of_early"]), item_key=key)[0]
    early = runner.review(env, [run["run_id"]], w1["as_of_early"])
    late_row = pick(runner.opp_rows(env, w1["as_of_late"]), item_key=key)[0]
    late = runner.review(env, [run["run_id"]], w1["as_of_late"])
    runner.emit(spec, "S5-w1", {
        "matured_early": early_row["progress"]["matured"], "confirmed_early": early_row["progress"]["confirmed"],
        "confirmation_denominator_early": early["confirmation"]["denominator"],
        "confirmation_rate_early": early["confirmation"]["rate"],
        "quote_denominator_early": early["quote"]["denominator"],
        "matured_late": late_row["progress"]["matured"],
        "confirmation_denominator_late": late["confirmation"]["denominator"],
        "confirmed_late": late["counts"]["confirmed"]},
        {"resolved_times": w1, "early_review": early, "late_review": late,
         "status_early": early_row["status"], "status_late": late_row["status"]})

    d1 = cases["S5-d1"]["input"]
    runner.import_leads(env, "g2-s5-d1.json", manifest(
        d1["batch_id"], d1["first_discovered_at"], [demand_lead(d1["lead_id"], d1["post_url"], "合成需求 A")]))
    before, boundary = (runner.demand_state(env, d1["batch_id"], d1[k]) for k in ("as_of_before", "as_of_at_boundary"))
    runner.emit(spec, "S5-d1", {
        "matured_before": before["matured"], "immatured_before": before["immatured"],
        "matured_at_boundary": boundary["matured"], "observation_end_utc": boundary["observation_end_utc"],
        "quote_rate_computed": any(k.startswith("quote") and k != "quote_deadline_hours" for k in boundary)},
        {"state_keys": sorted(boundary)})

    out = env.fs.batch_review_a6_synthetic()
    batch, zero = out["batch_report"], out["zero_denominator_report"]

    def rate(block):
        return f'{block["numerator"]}/{block["denominator"]}'

    runner.emit(spec, "S5-f1", {
        "confirmation": rate(batch["confirmation"]),
        "contacted_confirmation": rate(batch["contacted_confirmation"]), "quote": rate(batch["quote"]),
        "late_advance": batch["quote"]["buckets"]["late_advance"],
        "zero_denominator_confirmation": rate(zero["confirmation"]), "zero_denominator_quote": rate(zero["quote"])},
        {"contrast": out["contrast_summary"], "counts": batch["counts"]})

    runner.run_scout(env, "G2 S5 台账时点", "procurement", "g2-s5-replay-v1",
                     observed_at=x1["workbench_first_pooled_at"], evaluated_at=x1["workbench_first_pooled_at"])
    trial = pick(runner.opp_rows(env, as_of), ocid="ocds-g2-v1")[0]
    runner.emit(spec, "S5-x1", {
        "workbench_window_end": trial["progress"]["window_end"],
        "demand_boundary_utc": mod.demand_pilot.maturity_boundary(x1["demand_first_discovered_at"])
        .astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
        {"workbench_first_pooled_at": trial["first_pooled_at"], "observation_hours": env.center.OBSERVATION_HOURS})


# ---------------------------------------------------------------- 场景 S6 · 多次报价

def scenario_s6(runner, spec):
    cases = {c["id"]: c for c in spec["cases"]}
    stamps, buyer, mod = runner.samples["time"], runner.samples["defaults"]["buyer"], runner.mod
    as_of = stamps["as_of"]
    w1, w2, w3 = (cases[k]["input"] for k in ("S6-w1", "S6-w2", "S6-w3"))
    lead_a, lead_b = w1, w1["second"]  # 两条线索：甲走完推进，乙只报价（推进会关闭任务，关闭后不能再补报价）
    env = runner.env("s6-workbench")
    runner.replay_source(env, "g2-s6-replay", runner.package(env, "pkg-q.json", [
        tender_release(lead["ocid"], lead["release_id"], lead["round"], lead["lots"], buyer)
        for lead in (lead_a, lead_b)]))
    _, run = runner.run_scout(env, "G2 S6 多次报价", "procurement", "g2-s6-replay",
                              observed_at=stamps["pooled"], evaluated_at=stamps["evaluated"])
    mod.seed.save_w3_baselines(env.center, [run["run_id"]], coarse_pass=5)
    # 固定读点置于运行完成之后、事件补录之前。
    historical = (utc(run["finished_at"]) + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    Clock.instant += timedelta(seconds=2)

    def open_task(lead):
        return mod.seed.open_task(env.fs, run["run_id"], item_key(lead["ocid"], lead["round"], lead["lots"][0]),
                                  opened_at=w1["task_opened_at"], due_in_days=30)

    def confirm(task):
        payer = task["payer_keys_list"][0]
        mod.seed.record_event(env.fs, task, "buyer_confirmation", at=w1["confirmed_at"], organization=payer,
                              spec="合成规格", quantity=120)
        return payer

    def quote(task, at, supplier, price):
        return mod.seed.record_event(env.fs, task, "quote", at=at, supplier=supplier, spec="合成规格", quantity=120,
                                     unit_price=price, currency="USD", delivery_terms="FOB")

    def quotes(task):
        return sql_count(env.cfg.workbench_db,
                         "SELECT COUNT(*) FROM validation_events WHERE task_id = ? AND type = 'quote'", (task["task_id"],))

    def lead_row(lead):  # 批次复盘里这条需求的报价分桶；计入报价率分母的次数
        row = next(r for r in runner.review(env, [run["run_id"]], as_of)["leads"] if r["ocid"] == lead["ocid"])
        return {"bucket": row["quote"]["bucket"], "quote_denominator": int(row["quote"]["status"] == "bucketed")}

    task_a = open_task(lead_a)
    quote(task_a, w1["quotes_at"][0], "合成供应商甲", 9.5)
    second = quote(task_a, w1["quotes_at"][1], "合成供应商乙", 9.8)
    mod.seed.record_event(env.fs, task_a, "advance", at=w1["advanced_at"], organization=confirm(task_a),
                          quote_event_id=second["event_id"], action="sample")
    runner.emit(spec, "S6-w1", {**lead_row(lead_a), "quotes_recorded": quotes(task_a)},
                {"totals": runner.review(env, [run["run_id"]], as_of)["quote"]})

    task_b = open_task(lead_b)
    confirm(task_b)
    quote(task_b, w1["quotes_at"][0], "合成供应商甲", 9.5)
    quote(task_b, w1["quotes_at"][1], "合成供应商乙", 9.8)
    quote(task_b, w2["at"], "合成供应商甲", 9.5)  # 与第一份报价内容相同，只是新事件号、更晚的时刻
    runner.emit(spec, "S6-w2", {**lead_row(lead_b), "quotes_recorded": quotes(task_b)},
                {"totals": runner.review(env, [run["run_id"]], as_of)["quote"]})

    opp_b = pick(runner.opp_rows(env, as_of), ocid=lead_b["ocid"])[0]
    body = {"action": "quote", "task_id": task_b["task_id"],
            "expected_version": env.center.detail(opp_b["id"], as_of=as_of)["version"],
            "idempotency_key": "g2-quote-replay", "operator": "G2 运营", "role": "supplier", "by": "合成供应商丙",
            "at": w3["at"], "evidence_ref": "g2://quote/3", "supplier": "合成供应商丙", "spec": "合成规格",
            "quantity": 120, "unit_price": 9.0, "currency": "USD", "delivery_terms": "FOB"}
    env.center.submit(opp_b["id"], body, digest=mod.app.payload_digest(body))
    replayed = env.center.submit(opp_b["id"], body, digest=mod.app.payload_digest(body))["action"]["replayed"]
    runner.emit(spec, "S6-w3", {**lead_row(lead_b), "quotes_recorded": quotes(task_b), "replayed": replayed}, {})

    center_row = pick(runner.opp_rows(env, historical), ocid=lead_a["ocid"])[0]  # 晚于运行与任务、早于事件录入
    review_row = next(r for r in runner.review(env, [run["run_id"]], historical)["leads"] if r["ocid"] == lead_a["ocid"])
    runner.emit(spec, "S6-w4", {
        "consistent": center_row["progress"]["confirmed"] == review_row["confirmed"],
        "center_status": center_row["status"], "center_progress_confirmed": center_row["progress"]["confirmed"],
        "batch_review_confirmed": review_row["confirmed"]},
        {"as_of": historical})

    d1 = cases["S6-d1"]["input"]
    runner.import_leads(env, "g2-s6-d1.json", manifest(
        d1["batch_id"], d1["first_discovered_at"], [demand_lead(d1["lead_id"], d1["post_url"], "合成需求 A")]))
    # 旧库回执兼容性。这里直接写隔离库，只为核对读模型的计数口径。
    with contextlib.closing(sqlite3.connect(env.cfg.workbench_db)) as conn:
        for receipt_id in d1["receipts"]:
            conn.execute(
                "INSERT INTO demand_receipts (batch_id, lead_id, receipt_id, direction, recipient_role, recipient,"
                " sent_at, sender, url, body, result) VALUES (?, ?, ?, 'buyer_confirmation', 'poster', '合成发帖人',"
                " '2026-11-05T00:00:00Z', '合成买家', 'https://forum.example.test/t/800001/3', '合成确认内容', '')",
                (d1["batch_id"], d1["lead_id"], receipt_id))
        conn.commit()
    state = runner.demand_state(env, d1["batch_id"], "2026-11-20T00:00:00Z")
    runner.emit(spec, "S6-d1", {
        "buyer_confirmed": state["buyer_confirmed"],
        "confirmed_leads": sql_count(env.cfg.workbench_db,
                                     "SELECT COUNT(DISTINCT lead_id) FROM demand_receipts WHERE batch_id = ?"
                                     " AND direction = 'buyer_confirmation'", (d1["batch_id"],))},
        {"state": state})

    d2 = cases["S6-d2"]["input"]
    buyer_receipt = {"receipt_id": "rc-buyer-1", "direction": "buyer_confirmation", "kind": "poster",
                     "sender": "合成买家", "recipient": "G2 合成运营", "sent_at": "2026-12-11T09:00:00Z",
                     "url": "https://forum.example.test/t/800002/4", "body": "合成确认内容", "result": ""}
    outcome = attempt(lambda: runner.import_leads(env, "g2-s6-d2.json", manifest(
        d2["batch_id"], d2["first_discovered_at"],
        [demand_lead(d2["lead_id"], d2["post_url"], "合成需求 B", receipts=[buyer_receipt])])))
    lead = demand_lead(d2["lead_id"], d2["post_url"], "合成需求 B")
    lead["payer_keys"] = ["合成买家"]
    runner.import_leads(env, "clean.json", manifest(d2["batch_id"], d2["first_discovered_at"], [lead]))
    event = {"event_id": "confirmed", "type": "buyer_confirmation", "data_class": "operational",
             "by": "合成采购", "role": "buyer", "organization": "合成买家", "quantity": 10, "spec": "合成规格",
             "at": buyer_receipt["sent_at"], "evidence_ref": buyer_receipt["url"]}
    evidence = env.dir / "confirmation.json"
    evidence.write_text(json.dumps({"batch_id": d2["batch_id"], "lead_id": d2["lead_id"], "events": [event]}))
    state = runner.mod.demand_pilot.import_lead_evidence(env.cfg.workbench_db, evidence)
    runner.emit(spec, "S6-d2", {"via_evidence": state["buyer_confirmed"], "buyer_receipt_accepted": outcome["accepted"]}, {"import": outcome})


# ---------------------------------------------------------------- 入口

BUILDERS = {"S1": [scenario_s1], "S2": [scenario_s2], "S3": [scenario_s3_workbench, scenario_s3_youtube],
            "S4": [scenario_s4], "S5": [scenario_s5], "S6": [scenario_s6]}


def import_product():
    """导入产品代码（只读）。仓库根目录进 sys.path，与产品测试的导入方式一致。"""
    from types import SimpleNamespace

    from api import admin, app, opportunities  # noqa: F401 - 管理组合根与幂等摘要
    from api.tests import replay_seed as seed
    from pigsy_scout import (config as cfg_mod, demand_pilot, find_tender, pathb_demand,  # noqa: F401
                             webassess, webfollow, workbench)

    return SimpleNamespace(admin=admin, app=app, opportunities=opportunities, seed=seed, cfg_mod=cfg_mod,
                           demand_pilot=demand_pilot, find_tender=find_tender, pathb_demand=pathb_demand,
                           webassess=webassess, webfollow=webfollow, workbench=workbench)


def run(workdir, out):
    from tests import offline_guard
    if not offline_guard.install():
        raise RuntimeError("必须启用离线保护")
    mod = import_product()
    for name, module in list(sys.modules.items()):
        if name.startswith(("api.", "pigsy_scout.")) and getattr(module, "datetime", None) is datetime:
            module.datetime = Clock
    samples = json.loads((HERE / "samples.json").read_text(encoding="utf-8"))
    declared = [c for s in samples["scenarios"] for c in s["cases"]]
    if (len(IDS) != len(set(IDS)) or len(IDS) != 38 or samples["format"] != "pigsy-scout-g2-samples/2" or [s["id"] for s in samples["scenarios"]] != list(BUILDERS)
            or [c["id"] for c in declared] != IDS or any("skip" in s for s in samples["scenarios"])
            or any(not isinstance(c["expect"], dict) or not c["expect"] or "skip" in c for c in declared)):
        raise ValueError("G2 v2 样例缺失、重复、跳过或顺序有变")
    runner = Runner(workdir, samples, mod)
    try:
        for scenario_id, builders in BUILDERS.items():
            runner.run(scenario_id, builders)
    finally:
        runner.close()
    cases = [entry for entries in runner.results.values() for entry in entries]
    if offline_guard.attempts:
        runner.failures.append("离线保护检测到外联尝试")
    titles = {s["id"]: s["title"] for s in samples["scenarios"]}
    report = {
        "format": "pigsy-scout-g2-report/2", "fixture_clock": runner.now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data_nature": "simulated", "samples_sha256": hashlib.sha256((HERE / "samples.json").read_bytes()).hexdigest(),
        "harness_failures": runner.failures, "external_attempts": len(offline_guard.attempts),
        "scenarios": [{"id": sid, "title": titles[sid], "cases": entries} for sid, entries in runner.results.items()],
        "summary": {"cases": len(cases), **{verdict: sum(1 for c in cases if c["verdict"] == verdict)
                                            for verdict in ("match", "diff", "error")}},
    }
    if out:
        out.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(report, ensure_ascii=False, indent=1)
        for path in (workdir, REPO, Path.home()):
            payload = payload.replace(str(path), "<local>")
        with (out / "report.json").open("x", encoding="utf-8") as target:
            target.write(payload)
    for scenario in report["scenarios"]:
        for entry in scenario["cases"]:
            flag = {"match": "一致", "diff": "差异", "error": "未完成"}[entry["verdict"]]
            detail = "" if entry["verdict"] != "diff" else " · " + "；".join(
                f'{d["key"]} 预期 {json.dumps(d["expected"], ensure_ascii=False)[:60]} / 现有 '
                f'{json.dumps(d["actual"], ensure_ascii=False)[:60]}' for d in entry["differences"])
            print(f'{scenario["id"]} {entry["id"]} [{flag}] {entry["title"]}{detail}')
            if entry["verdict"] == "error":
                print(f'    {str(entry["actual"].get("stopped_at", ""))[:300]}')
    print(report["summary"])
    return int(bool(runner.failures) or [c["id"] for c in cases] != IDS or report["summary"]["match"] != len(IDS))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="报告目录，不覆盖已有 report.json")
    args = parser.parse_args()
    sys.path.insert(0, str(REPO))
    with tempfile.TemporaryDirectory() as tmp:
        raise SystemExit(run(Path(tmp), args.out))
