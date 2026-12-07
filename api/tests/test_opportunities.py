"""M5-A 商机中心的真实 HTTP 验收：隔离可写工作台 + 录制 fixtures + 明确标注的模拟补量，零外联。

覆盖完成标准第 2 条：列表 / 分组计数 / 详情同口径、稳定排序与越界页、去重、筛选、状态得出规则、
重复提交、并发版本冲突、越权（硬规则与授权阻断、未过粗排、跨站、缺 CSRF、非 JSON、非回环 Host）、
缺字段与多余字段、反馈前后指标、只读隔离（未配置管理时读写均 503、M3 路由不受影响），
以及业务层加入调用方事务后的原子性。

复审修复追加：反馈动作的目标任务须经归属复核（落盘前按快照、事务内按当前绑定；跨商机与跨数据类都拒写
且不留痕迹），以及失败的 Demo 提交不留下未引用文件、同内容的既存文件不被误删。

复审修复 A3 追加：同分支已有进行中任务时，按当前版本重开是 422 action_not_allowed 而不是 409；旧版本 409、
同键重放与并发只执行一次对开任务同样成立。
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import tempfile
import threading
import types
import unittest
import urllib.parse
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from api import admin as admin_mod
from api.app import _paginate, payload_digest
from api.tests import replay_seed as seed
from api.tests.test_admin import AdminServer, make_admin_config
from pigsy_scout import config as cfg_mod
from pigsy_scout import webassess, webfollow
from pigsy_scout.workbench import WorkbenchStore

REPO = Path(__file__).resolve().parent.parent.parent
LIST = "/api/v1/admin/opportunities"
DAY = timedelta(days=1)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ago(**span) -> str:
    return _iso(datetime.now(timezone.utc) - timedelta(**span))


def _changes(before: dict, after: dict) -> dict:
    """两份指标计数之间发生变化的项与增量（没变化的键不出现）。"""

    return {key: after[key] - before[key] for key in after if after[key] != before.get(key)}


class SeededCase(unittest.TestCase):
    """一个隔离服务与工作台：录制两条路径（路径 A 的首次入池在 20 天前、观察期已满，路径 B 在 10 天前）
    加模拟补量，并给各条目存 W3 评估（筛选通过的条目另补一个使粗排通过的试算）。"""

    procurement = 45  # 模拟补量的条数
    creator = 12
    past = seed.A_PAST_DAYS  # 录制路径 A 的首次入池距今天数（观察期 14 天已满）
    prefix = "pigsy-m5-test-"
    admin_extra: dict = {}  # 管理配置的覆盖项；子类按需改（见 CrossDataClassTest）

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix=cls.prefix)
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp, extra=cls.admin_extra))
        cls.srv.token = cls.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        cls.admin = cls.srv.app.state.admin
        cls.wb, cls.center, cls.fs = cls.admin.wb, cls.admin.opportunities, cls.admin.opportunities.fs
        cls.wb.extra_roots = (*cls.wb.extra_roots, cls.tmp)
        cls.runs, cls.seeded = {}, {}
        cls.seed()

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    # ---------------------------------------------------------------- 造数（只经既有业务层）

    @classmethod
    def seed(cls) -> None:
        # 评估时刻不给出就会冻结为观察时刻，录制样本会因发布日期晚于它而全部被筛掉：这里显式取当前时刻
        cls.runs["a_recorded"] = seed.run_scout(cls.wb, name="A 录制回放", path_type="procurement",
                                               source_id="find-tender-replay", observed_at=_ago(days=cls.past),
                                               evaluated_at=webfollow.utc_now())
        cls.runs["b_recorded"] = seed.run_scout(cls.wb, name="B 录制模拟", path_type="creator",
                                               source_id="creator-operator-file",
                                               observed_at=_ago(days=seed.B_PAST_DAYS),
                                               evaluated_at=webfollow.utc_now())
        paths = seed.write_simulated_inputs(cls.tmp / "sim", procurement=cls.procurement, creator=cls.creator)
        seed.register_simulated_sources(cls.wb, paths)
        cls.runs["a_sim"] = seed.run_scout(cls.wb, name="A 模拟补量", path_type="procurement",
                                           source_id=seed.SIM_PROCUREMENT_SOURCE,
                                           config={"screening": {"min_amount": 50000}})
        cls.runs["b_sim"] = seed.run_scout(cls.wb, name="B 模拟补量", path_type="creator",
                                           source_id=seed.SIM_CREATOR_SOURCE)
        seed.save_w3_baselines(cls.center, [run["run_id"] for run in cls.runs.values()],
                               coarse_pass=cls.procurement + cls.creator)

    # ---------------------------------------------------------------- HTTP 辅助

    @classmethod
    def get(cls, path: str) -> tuple[int, dict]:
        return cls.srv.req("GET", path)

    @classmethod
    def list_data(cls, **params) -> dict:
        query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        status, body = cls.get(f"{LIST}?{query}")
        assert status == 200, body
        return body["data"]

    def detail(self, opportunity_id: str) -> dict:
        status, body = self.get(f"{LIST}/{opportunity_id}")
        self.assertEqual(status, 200, body)
        return body["data"]

    def post(self, opportunity_id: str, body: dict, headers: dict | None = None) -> tuple[int, dict]:
        return self.srv.req("POST", f"{LIST}/{opportunity_id}/actions", body, headers=headers)

    def by_item_key(self, item_key: str) -> dict:
        for item in self.list_data(page_size=100)["items"]:
            if item["item_key"] == item_key:
                return self.detail(item["id"])
        self.fail(f"列表里没有条目 {item_key}")

    def opener(self, path_type: str, *, matured: bool | None = None) -> dict:
        """一个还没建过验证任务、现在就能开任务的商机详情；matured 限定观察期是否已满。"""

        for item in self.list_data(path_type=path_type, status="passed", page_size=100)["items"]:
            found = self.detail(item["id"])
            if found["actions"][0]["allowed"] and not found["tasks"] \
                    and (matured is None or found["progress"]["matured"] is matured):
                return found
        self.fail(f"没有可开任务的 {path_type} 商机（观察期已满={matured}）")

    def feedback(self, detail: dict, action: str, key: str, **fields) -> dict:
        task = detail["tasks"][0]
        return {"action": action, "expected_version": detail["version"], "idempotency_key": key,
                "operator": "测试操作人", "task_id": task["task_id"], "role": "operator",
                "evidence_ref": f"ref-{key}", **fields}

    def event_rows(self, task_id: int) -> int:
        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
            return conn.execute("SELECT COUNT(*) FROM validation_events WHERE task_id = ?", (task_id,)).fetchone()[0]

    def logged_rows(self, opportunity_id: str) -> int:
        """经管理接口登记在该商机名下的动作数。"""

        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
            return conn.execute("SELECT COUNT(*) FROM admin_opportunity_actions WHERE opportunity_id = ?",
                                (opportunity_id,)).fetchone()[0]

    def task_rows(self) -> int:
        """库里全部验证任务数（还没有任务表时为 0）；本类的用例串行执行，前后相等即没有新建任务。"""

        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
            exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'validation_tasks'")
            if exists.fetchone() is None:
                return 0
            return conn.execute("SELECT COUNT(*) FROM validation_tasks").fetchone()[0]

    def demo_files(self, task_id: int) -> list[str]:
        """该任务目录里现有的 Demo 文件名（按内容指纹命名）。"""

        return sorted(path.name for path in self.fs.demos_dir.glob(f"t{task_id}-*"))

    def sql(self, statement: str, *params) -> None:
        """测试直接改隔离库（用于造出并发改绑、注入失败等状态）。"""

        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
            conn.execute(statement, params)
            conn.commit()

    @contextlib.contextmanager
    def demo_writes(self):
        """记录测试期间 Demo 落盘的目标路径，用来区分「没写」与「写了又清掉」。"""

        saved: list[str] = []
        original = self.fs.save_demo_artifact

        def spy(*args, **kwargs) -> str:
            saved.append(original(*args, **kwargs))
            return saved[-1]

        self.fs.save_demo_artifact = spy
        try:
            yield saved
        finally:
            self.fs.save_demo_artifact = original

    def footprint(self, found: dict) -> tuple:
        """一个商机及其首个任务的写入痕迹：事件数、Demo 文件、动作登记数、版本。"""

        task_id = found["tasks"][0]["task_id"]
        return (self.event_rows(task_id), self.demo_files(task_id), self.logged_rows(found["id"]),
                self.detail(found["id"])["version"])

    def metrics(self) -> dict:
        """路径 A 两项核心指标的批次复算（既有 batch_review_workbench，不另写口径）：
        两项比率的分子分母、未满观察期的线索数、报价分档与可见事件数。"""

        report = self.fs.batch_review_workbench(
            data_class="simulated", observation_hours=336, quote_hours=72, cutoff=webfollow.utc_now(),
            pooled_from="2026-01-01T00:00:00Z", pooled_to="2027-01-01T00:00:00Z", path_type="procurement")["report"]
        counts = report["counts"]
        return {"confirmed": report["confirmation"]["numerator"], "matured": report["confirmation"]["denominator"],
                "contacted": counts["contacted"], "contacted_confirmed": counts["contacted_confirmed"],
                "success": report["quote"]["numerator"], "quote_denominator": report["quote"]["denominator"],
                "quote_confirmed": counts["quote_confirmed"], "quote_immature": counts["quote_immature"],
                "immatured": counts["immatured"], "events_visible": counts["events_visible"],
                **report["quote"]["buckets"]}


# ---------------------------------------------------------------- 读模型


class ReadModelTest(SeededCase):
    @classmethod
    def seed(cls) -> None:
        super().seed()
        # x1 已确认并推进；x2 已确认仅报价；x3 进行中；x4 买家拒绝；x5 超时；x6 运营淘汰；
        # x7 确认后又被买家拒绝（仍是 verified）；x8 进行中并留有一条 Demo
        cls.seeded = seed.preset_validation_states(cls.fs, [run["run_id"] for run in cls.runs.values()])

    def test_seed_premises(self):
        """后续用例依赖的种子前提：录制路径 A 在 20 天前入池（观察期已满）、路径 B 在 10 天前，模拟补量今天入池。"""

        today = datetime.now(timezone.utc)

        def ages(rows: list[dict]) -> set[int]:
            return {(today - datetime.fromisoformat(i["created_at"].replace("Z", "+00:00"))).days for i in rows}

        recorded = self.list_data(batch_id=self.runs["a_recorded"]["run_id"], page_size=100)
        self.assertEqual(recorded["total"], len(self.runs["a_recorded"]["items"]))
        self.assertEqual(ages(recorded["items"]), {self.past})
        self.assertTrue(all(i["progress"]["matured"] for i in recorded["items"]))
        self.assertEqual({i["source"] for i in recorded["items"]}, {self.runs["a_recorded"]["connector"]})
        creator = self.list_data(batch_id=self.runs["b_recorded"]["run_id"], page_size=100)["items"]
        self.assertEqual((len(creator), ages(creator)), (len(self.runs["b_recorded"]["items"]), {seed.B_PAST_DAYS}))
        simulated = self.list_data(q="【模拟】", page_size=100)["items"]
        self.assertEqual(len(simulated), self.procurement)
        self.assertEqual({i["data_class"] for i in simulated}, {"simulated"})
        self.assertTrue(all(not i["progress"]["matured"] for i in simulated))
        self.assertEqual({i["source"] for i in simulated}, {self.runs["a_sim"]["connector"]})
        self.assertEqual({i["batch_id"] for i in simulated}, {self.runs["a_sim"]["run_id"]})

    def test_list_groups_and_detail_share_one_scope(self):
        data = self.list_data(group_by="status", page_size=100)
        self.assertEqual(data["total"], len(data["items"]))
        self.assertEqual([g["key"] for g in data["groups"]], ["pending", "passed", "rejected", "verified"])
        self.assertEqual(sum(g["total"] for g in data["groups"]), data["total"])
        self.assertEqual(Counter(i["status"] for i in data["items"]),
                         {g["key"]: g["total"] for g in data["groups"]})
        for group in data["groups"]:
            scoped = self.list_data(group_by="status", group=group["key"], page_size=100)
            self.assertEqual(scoped["total"], group["total"])
            self.assertEqual(scoped["groups"], data["groups"])  # 分组计数不受 group 影响
            self.assertTrue(all(i["status"] == group["key"] for i in scoped["items"]))
        for key in ("path_type", "data_class"):
            groups = self.list_data(group_by=key, page_size=1)["groups"]
            self.assertEqual(sum(g["total"] for g in groups), data["total"], key)
        # 列表项与详情逐字段一致：两处读的是同一份枚举
        for item in data["items"]:
            found = self.detail(item["id"])
            for name in ("id", "title", "path_type", "status", "created_at", "summary", "batch_id", "batch_label",
                         "source", "config_version", "scout_id", "scout_name", "item_key", "buyer", "screening",
                         "validation", "progress", "evidence_count", "discovery_count", "data_class", "thumbnail"):
                self.assertEqual(found[name], item[name], (item["id"], name))
            self.assertIsNone(item["thumbnail"])
        self.assertEqual(self.list_data(page_size=100)["data_origin"], "simulated")

    def test_status_rules(self):
        expected = {"x1": ("verified", "advanced"), "x2": ("verified", "pending"), "x3": ("passed", "pending"),
                    "x4": ("rejected", "rejected"), "x5": ("rejected", "expired"),
                    "x6": ("rejected", "withdrawn"), "x7": ("verified", "rejected"),
                    "x8": ("passed", "pending")}
        for name, (status, outcome) in expected.items():
            with self.subTest(name):
                found = self.by_item_key(self.seeded[name])
                self.assertEqual((found["status"], found["validation"]["outcome"]), (status, outcome))
        self.assertEqual(self.by_item_key(self.seeded["x2"])["validation"]["state"], "quoted_only")
        x1 = self.by_item_key(self.seeded["x1"])
        self.assertEqual({k: x1["progress"][k] for k in ("matured", "contacted", "confirmed", "quote_status", "quote_bucket")},
                         {"matured": True, "contacted": True, "confirmed": True, "quote_status": "bucketed",
                          "quote_bucket": "success"})  # 事件都在观察期内、时限内
        opened = next(e for e in x1["timeline"] if e["kind"] == "task_opened")
        self.assertTrue(all(opened["at"] <= e["at"] for e in x1["timeline"] if e["kind"] == "event"))  # 先建任务后有事
        # 硬规则：淘汰与授权门禁阻断都是 rejected，且没有验证任务；待核实是 pending
        rejected = self.list_data(status="rejected", page_size=100)["items"]
        rule_rejects = [i for i in rejected if i["screening"]["outcome"] == "reject"]
        self.assertTrue(rule_rejects)
        self.assertTrue(any("forbidden" in (i["screening"]["reason_code"] or "") for i in rule_rejects))
        self.assertTrue(all(i["validation"]["outcome"] is None for i in rule_rejects))
        pending = self.list_data(status="pending", page_size=100)["items"]
        self.assertTrue(pending)
        self.assertTrue(all(i["screening"]["outcome"] in (None, "verify") for i in pending))
        # 已确认后关闭仍是 verified；仅活跃排除全部 rejected
        self.assertEqual(self.list_data(active_only=True, page_size=100)["total"],
                         self.list_data(page_size=100)["total"] - len(rejected))

    def test_detail_traceability_and_missing_markers(self):
        for name, batch in (("x1", "a_recorded"), ("x2", "b_recorded")):
            with self.subTest(name):
                found = self.by_item_key(self.seeded[name])
                self.assertEqual(found["batch_id"], self.runs[batch]["run_id"])  # 归属首次入池的运行
                self.assertEqual(found["evidence"]["status"], "ok")
                self.assertEqual(found["decisions"]["status"], "ok")
                self.assertEqual(found["assessment"]["status"], "ok")
                self.assertEqual(found["missing"], [])
                self.assertIn(found["batch_id"], {d["batch_id"] for d in found["discoveries"]})
                self.assertEqual(found["config_version"], self.wb.get_run(found["batch_id"])["version_tag"])
                self.assertEqual({s["scout_id"] for s in found["scouts"]}, {d["scout_id"] for d in found["discoveries"]})
                self.assertIn((found["scout_id"], found["scout_name"]),
                              {(s["scout_id"], s["scout_name"]) for s in found["scouts"]})
                self.assertEqual(found["assessment"]["baseline"]["scenario_kind"], "baseline")
                self.assertTrue(found["assessment"]["baseline"]["integrity_ok"])
                self.assertTrue(any(row["basis"] for row in found["assessment"]["baseline"]["inputs"]))
                self.assertTrue(found["tasks"][0]["payers"])
                kinds = [entry["kind"] for entry in found["timeline"]]
                self.assertEqual(kinds.count("task_opened"), 1)
                self.assertGreaterEqual(kinds.count("event"), 2)
                ats = [entry["at"] for entry in found["timeline"]]
                self.assertEqual(ats, sorted(ats))
                self.assertTrue(found["metrics_reason"])
        procurement = self.by_item_key(self.seeded["x1"])
        self.assertEqual((procurement["scout_id"], procurement["path_type"]),
                         (self.runs["a_recorded"]["scout_id"], "procurement"))
        self.assertEqual(procurement["decisions"]["items"][0]["source"], "rule_decisions")
        self.assertTrue(procurement["evidence"]["items"])
        self.assertTrue(all(ev["verified"] for ev in procurement["evidence"]["items"]))
        self.assertTrue(any(ev["release_id"] for ev in procurement["evidence"]["items"]))
        creator = self.by_item_key(self.seeded["x2"])
        self.assertEqual(creator["decisions"]["items"][0]["source"], "run_item")
        self.assertTrue(creator["evidence"]["items"])
        self.assertTrue(all(ev["candidate_sha256"] for ev in creator["evidence"]["items"]))
        quote = next(e for e in creator["timeline"] if e["event_type"] == "quote")
        self.assertEqual(quote["role"], "supplier")
        self.assertIn("规格 B", quote["summary"])
        self.assertTrue(quote["summary"].endswith("有效报价"), quote["summary"])
        demo = self.by_item_key(self.seeded["x8"])
        self.assertEqual(demo["missing"], [])
        self.assertEqual({a["action"] for a in demo["actions"] if a["allowed"]},  # 进行中、未确认、未到期
                         {"reply", "quote", "buyer_confirmation", "reject", "withdraw", "demo"})
        entry = next(e for e in demo["timeline"] if e["event_type"] == "demo")
        self.assertEqual((entry["role"], entry["demo"]["openable"], entry["demo"]["title"]),
                         ("operator", True, "效果图（模拟）"))
        self.assertNotIn("file", entry)

    def test_missing_blocks_are_explicit(self):
        """没有收益评估、没有任务的商机：缺失逐项标注，不给空壳数字。"""

        fresh = self.opener("procurement")
        self.assertEqual(fresh["missing"], [{"field": "tasks", "reason": "no_task"}])
        self.assertEqual(fresh["tasks"], [])
        self.assertEqual(fresh["validation"]["state"], "no_task")
        key = next(r["opportunity_key"] for r in self.center._snapshot(admin_mod.read_time()).rows
                   if self.center.opportunity_id(r["data_class"], r["lead_key"]) == fresh["id"])
        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:  # 只动隔离库里这一条的评估
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM web_assessments WHERE opportunity_key = ?", (key,))
            conn.commit()
        found = self.detail(fresh["id"])
        self.assertEqual(found["assessment"], {"status": "missing", "reason": "no_assessment",
                                              "baseline": None, "scenarios": []})
        self.assertIn({"field": "assessment", "reason": "no_assessment"}, found["missing"])
        self.assertFalse(found["actions"][0]["allowed"])
        self.assertEqual(found["actions"][0]["reason_code"], "not_openable")
        self.assertTrue(found["actions"][0]["reason"])

    def test_version_is_the_same_number_inside_and_outside_the_write_transaction(self):
        for name in ("x1", "x5", "x7"):
            with self.subTest(name):
                found = self.by_item_key(self.seeded[name])
                snap = self.center._snapshot(admin_mod.read_time())
                row = next(r for r in snap.rows
                           if self.center.opportunity_id(r["data_class"], r["lead_key"]) == found["id"])
                with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
                    conn.row_factory = sqlite3.Row
                    inside = self.center._version_in(conn, row, snap)
                tasks = [snap.tasks[tid] for tid in row["task_ids"] if tid in snap.tasks]
                events = sum(len(snap.events.get(t["task_id"], [])) for t in tasks)
                self.assertEqual(inside, found["version"])
                self.assertEqual(found["version"], len(found["tasks"]) + events)

    def test_dedupe_rerun_and_cross_scout(self):
        before = self.list_data(page_size=100)
        totals = {i["id"]: i["discovery_count"] for i in before["items"]}
        scout = next(s for s in self.wb.list_scouts() if s["name"] == "A 录制回放")
        rerun = self.wb.start_run(scout["scout_id"], sync=True)
        self.assertEqual(rerun["status"], "succeeded", rerun.get("error_message"))
        after = self.list_data(page_size=100)
        self.assertEqual(after["total"], before["total"])  # 同一 Scout 重跑不产生重复商机
        self.assertEqual({i["id"] for i in after["items"]}, set(totals))
        grown = [i for i in after["items"] if i["discovery_count"] == totals[i["id"]] + 1]
        self.assertEqual(len(grown), len(rerun["items"]))
        self.assertTrue(all(i["batch_id"] == self.runs["a_recorded"]["run_id"] for i in grown))  # 仍归属首次入池
        batches = {b["batch_id"]: b for b in after["batches"]}
        self.assertEqual(batches[rerun["run_id"]]["leads"], len(rerun["items"]))
        self.assertEqual(self.list_data(batch_id=rerun["run_id"], page_size=100)["total"], len(rerun["items"]))
        self.assertEqual(self.list_data(batch_id=rerun["run_id"], q=grown[0]["title"], page_size=100)["total"], 1)

        # 另一个 Scout 用同一来源命中同一批需求：商机数不变，每条多一个发现来源
        copy = seed.run_scout(self.wb, name="A 录制回放（副本）", path_type="procurement",
                              source_id="find-tender-replay")
        copy_name = self.wb.get_scout(copy["scout_id"])["name"]
        self.assertEqual(len(copy["items"]), len(rerun["items"]))
        cross = self.list_data(page_size=100)
        self.assertEqual(cross["total"], before["total"])
        scoped = self.list_data(scout_id=copy["scout_id"], page_size=100)
        self.assertEqual((scoped["scout_id"], scoped["scout_name"]), (copy["scout_id"], copy_name))  # 回显范围
        self.assertEqual(scoped["total"], len(copy["items"]))
        for item in scoped["items"]:
            discoverers = {d["scout_id"] for d in self.detail(item["id"])["discoveries"]}
            self.assertEqual(discoverers, {scout["scout_id"], copy["scout_id"]})
            self.assertEqual(item["scout_id"], scout["scout_id"])  # 归属首次入池的 Scout
        groups = self.list_data(group_by="scout_id", page_size=1)["groups"]
        self.assertEqual(sum(g["total"] for g in groups), before["total"] + len(copy["items"]))  # 合计大于 total
        self.assertEqual([g["label"] for g in groups], sorted(g["label"] for g in groups))
        self.assertIsNone(self.list_data(page_size=1)["scout_id"])
        self.assertIsNone(self.list_data(page_size=1)["scout_name"])
        status, body = self.get(f"{LIST}?scout_id=scout-missing")
        self.assertEqual((status, body["error"]["code"]), (422, "scout_unknown"))

    def test_filters_sort_and_paging(self):
        everything = self.list_data(page_size=100)["items"]
        title_by_id = {i["id"]: i["title"] for i in everything}
        seen = []
        page = 1
        while True:
            data = self.list_data(page=page, page_size=7, sort="title", order="asc")
            seen += [i["id"] for i in data["items"]]
            if not data["items"] or len(seen) >= data["total"]:
                break
            page += 1
        whole = [i["id"] for i in self.list_data(page_size=100, sort="title", order="asc")["items"]]
        self.assertEqual(seen, whole)  # 稳定排序：逐页取与整页取顺序一致
        self.assertEqual(sorted(seen), sorted(title_by_id))  # 不重不漏
        self.assertEqual([title_by_id[key] for key in seen], sorted(title_by_id.values()))
        beyond = self.list_data(page=999, page_size=7)
        self.assertEqual((beyond["items"], beyond["total"]), ([], len(everything)))
        mine = self.list_data(page=2, page_size=7, sort="created_at", order="desc")
        reference = _paginate([dict(i) for i in everything], page=2, page_size=7, sort="created_at", order="desc")
        self.assertEqual([i["id"] for i in mine["items"]], [i["id"] for i in reference["items"]])  # M3 同一个排序函数
        sim = self.list_data(q="【模拟】", page_size=100)
        self.assertEqual(sim["total"], self.procurement)
        creator = self.list_data(path_type="creator", page_size=100)
        self.assertEqual(creator["total"], 6 + self.creator)
        self.assertEqual({i["path_type"] for i in creator["items"]}, {"creator"})
        buyer = self.list_data(q="模拟买方 003", page_size=100)
        self.assertEqual(buyer["total"], 1)
        self.assertIn("模拟买方 003", buyer["items"][0]["buyer"])
        first = everything[0]
        by_source = self.list_data(source=first["source"], page_size=100)
        self.assertTrue(all(i["source"] == first["source"] for i in by_source["items"]))
        by_version = self.list_data(config_version=first["config_version"], page_size=100)
        self.assertTrue(all(i["config_version"] == first["config_version"] for i in by_version["items"]))
        self.assertEqual(self.list_data(data_class="operational", page_size=100)["total"], 0)
        recorded = len(self.runs["a_recorded"]["items"]) + len(self.runs["b_recorded"]["items"])
        self.assertEqual(self.list_data(today_only=True, page_size=100)["total"], len(everything) - recorded)  # 录制样本不在此列
        self.assertEqual(self.get(f"{LIST}?group=passed")[1]["error"]["code"], "invalid_parameter")
        self.assertEqual(self.get(f"{LIST}?batch_id=run-missing")[1]["error"]["code"], "batch_unknown")
        self.assertEqual(self.get(f"{LIST}?page_size=101")[1]["error"]["code"], "invalid_parameter")
        self.assertEqual(self.get(f"{LIST}?sort=buyer")[1]["error"]["code"], "invalid_parameter")
        unknown_group = self.list_data(group_by="status", group="nope")
        self.assertEqual((unknown_group["items"], unknown_group["total"]), ([], 0))

    def test_no_local_paths_in_responses(self):
        text = json.dumps(self.list_data(group_by="scout_id", page_size=100), ensure_ascii=False) + json.dumps(
            self.by_item_key(self.seeded["x1"]), ensure_ascii=False)
        for secret in (str(self.tmp), "/Users/", "/Volumes/", "/private/", "fixtures/", ".sqlite"):
            self.assertNotIn(secret, text)


# ---------------------------------------------------------------- 动作


class ActionTest(SeededCase):
    used: set = set()

    def _opened(self, path_type: str, *, matured: bool | None = None) -> dict:
        found = self.opener(path_type, matured=matured)
        status, body = self.post(found["id"], {
            "action": "open_task", "expected_version": found["version"], "idempotency_key": f"open-{found['id']}",
            "operator": "测试操作人", "question": "买家是否确认规格与数量？", "due_at": _ago(days=-30),
        })
        self.assertEqual(status, 200, body)
        after = body["data"]["opportunity"]
        self.assertEqual(after["version"], found["version"] + 2)  # 一个任务 + 一条动作登记
        self.assertEqual(body["data"]["action"]["reason"], "买家是否确认规格与数量？")  # 未给 reason 取 question
        return after

    def _open_body(self, found: dict, key: str) -> dict:
        """在给定商机上开任务的合法请求体：版本取该详情的 version，键可指定。"""

        return {"action": "open_task", "expected_version": found["version"], "idempotency_key": key,
                "operator": "测试操作人", "question": "买家是否确认规格与数量？", "due_at": _ago(days=-30)}

    def matured(self) -> dict:
        """一条 20 天前入池（观察期已满）的路径 A 商机，任务在 8 天前经业务层开设。"""

        run_ids = [run["run_id"] for run in type(self).runs.values()]
        while True:  # 被其他用例开过任务的条目换下一个
            try:
                run_id, item_key = seed.pick_openable(self.fs, run_ids, "procurement", type(self).used)
                seed.open_task(self.fs, run_id, item_key, opened_at=_ago(days=8), require_new=True)
            except LookupError as exc:
                if "没有可开的" in str(exc):
                    raise
                continue
            type(self).used.add(item_key)
            break
        found = self.by_item_key(item_key)
        self.assertTrue(found["progress"]["matured"])
        return found

    def test_open_task_inquiry_and_demo(self):
        for path_type, kind in (("procurement", "inquiry"), ("creator", "demo")):
            with self.subTest(path_type):
                found = self.opener(path_type)
                self.assertEqual(found["actions"][0]["task_kind"], kind)
                after = self._opened(path_type)
                self.assertEqual(after["status"], "passed")
                self.assertEqual(after["validation"]["open"], 1)
                self.assertEqual(after["tasks"][0]["kind"], kind)
                self.assertTrue(after["tasks"][0]["payers"])
                self.assertEqual(after["tasks"][0]["scout_id"], after["scout_id"])
                self.assertEqual((after["actions"][0]["allowed"], after["actions"][0]["reason_code"]),
                                 (False, "task_in_progress"))
                entries = [e for e in after["timeline"] if e["kind"] in ("task_opened", "action")]
                self.assertEqual([e["kind"] for e in entries], ["task_opened", "action"])
                self.assertEqual(len({e["action_id"] for e in entries}), 1)  # 建任务与登记的动作是同一个 id
                self.assertEqual(entries[1]["by"], "测试操作人")
                self.assertEqual(after["actions"][1]["task_id"], after["tasks"][0]["task_id"])

    def test_open_task_refused_by_hard_rules(self):
        """禁止项不能绕过：硬规则淘汰的商机、待核实的商机，开任务被拒且不留下任务。"""

        rejected = next(i for i in self.list_data(status="rejected", page_size=100)["items"]
                        if i["screening"]["outcome"] == "reject")
        found = self.detail(rejected["id"])
        self.assertEqual((found["actions"][0]["allowed"], found["actions"][0]["reason_code"]), (False, "not_openable"))
        status, body = self.post(found["id"], {
            "action": "open_task", "expected_version": found["version"], "idempotency_key": "hard-rule",
            "operator": "测试操作人", "question": "试试能不能绕过", "due_at": _ago(days=-30)})
        self.assertEqual((status, body["error"]["code"]), (422, "action_not_allowed"))
        self.assertIn("未通过筛选门禁", body["error"]["message"])
        self.assertEqual(self.detail(found["id"])["tasks"], [])
        # 待核实（规则 verify）同样不可开；详情给出的原因与提交时一致
        pending = next(i for i in self.list_data(status="pending", page_size=100)["items"]
                       if i["screening"]["outcome"] == "verify")
        found = self.detail(pending["id"])
        action = found["actions"][0]
        self.assertEqual((action["allowed"], action["reason_code"]), (False, "not_openable"))
        status, body = self.post(found["id"], {
            "action": "open_task", "expected_version": found["version"], "idempotency_key": "verify-item",
            "operator": "测试操作人", "question": "试试", "due_at": _ago(days=-30)})
        self.assertEqual((status, body["error"]["code"]), (422, "action_not_allowed"))
        self.assertEqual(self.detail(found["id"])["version"], found["version"])  # 被拒的提交不留痕迹

    def test_actions_reflect_state_before_submission(self):
        """详情给出的可执行动作与实际提交结果一致。"""

        after = self._opened("procurement")
        state = self.detail(after["id"])
        actions = {a["action"]: a for a in state["actions"]}
        self.assertEqual(actions["open_task"]["reason_code"], "task_in_progress")
        self.assertEqual(actions["buyer_confirmation"]["allowed"], True)
        self.assertEqual((actions["advance"]["allowed"], actions["advance"]["reason_code"]),
                         (False, "confirmation_missing"))
        self.assertEqual((actions["expire"]["allowed"], actions["expire"]["reason_code"]), (False, "not_due"))
        self.assertEqual(actions["reply"]["allowed"], True)
        status, body = self.post(after["id"], self.feedback(state, "advance", "premature", role="buyer",
                                                            organization=state["tasks"][0]["payers"][0],
                                                            quote_event_id="evt-x", next_step="sample"))
        self.assertEqual((status, body["error"]["code"]), (422, "action_not_allowed"))
        self.assertIn("尚无买家确认", body["error"]["message"])
        self.assertEqual(self.detail(after["id"])["version"], state["version"])

    def test_feedback_moves_metrics_only_on_buyer_evidence(self):
        """反馈前后指标：粉丝兴趣与供应商报价都不算买家确认；确认、联系、有效报价与推进逐项可复算。"""

        found = self.matured()
        oid, payer = found["id"], found["tasks"][0]["payers"][0]
        self.assertFalse(found["progress"]["contacted"])
        before = self.metrics()
        t0 = datetime.now(timezone.utc) - timedelta(days=7)  # 观察期内（入池 20 天 + 14 天）、任务开设之后

        def at(hours: float) -> str:
            return _iso(t0 + timedelta(hours=hours))

        refused = [("audience", dict(role="audience", organization=payer, spec="规格 A", quantity=120), "粉丝兴趣请记为 reply"),
                   ("wrong-payer", dict(role="buyer", organization="别的机构", spec="规格 A", quantity=120),
                    "不符：不能记录买家确认")]
        for key, fields, message in refused:
            status, body = self.post(oid, self.feedback(found, "buyer_confirmation", key, **fields))
            self.assertEqual((status, body["error"]["code"]), (422, "action_not_allowed"), key)
            self.assertIn(message, body["error"]["message"])
        self.assertEqual(self.metrics(), before)  # 被拒的提交不改变任何计数

        def moved(previous: dict, expected: dict, note: str) -> dict:
            """记下当前计数，逐项核对相对上一拍的变化（events_visible 每记一条事件加 1，一并写明）。"""

            current = self.metrics()
            self.assertEqual(_changes(previous, current), expected, note)
            return current

        status, body = self.post(oid, self.feedback(found, "reply", "outreach", recipient=payer, at=at(0)))
        self.assertEqual(status, 200, body)
        contacted = body["data"]["opportunity"]
        self.assertEqual((contacted["progress"]["contacted"], contacted["progress"]["confirmed"]), (True, False))
        after_reply = moved(before, {"contacted": 1, "events_visible": 1}, "运营外联只计联系")  # 联系不等于确认

        status, body = self.post(oid, self.feedback(contacted, "quote", "quote-wrong", role="supplier", at=at(1),
                                                    supplier="模拟供应商", spec="规格 B", quantity=120, unit_price=9.5,
                                                    currency="USD", delivery_terms="FOB"))
        self.assertEqual(status, 200, body)
        quoted = body["data"]["opportunity"]
        self.assertEqual(quoted["validation"]["state"], "unconfirmed")
        wrong_event = body["data"]["action"]["event_id"]
        after_quote = moved(after_reply, {"events_visible": 1}, "供应商报价不算买家确认")

        status, body = self.post(oid, self.feedback(quoted, "buyer_confirmation", "confirm", role="buyer",
                                                    organization=payer, spec="规格 A", quantity=120, at=at(2)))
        self.assertEqual(status, 200, body)
        confirmed = body["data"]["opportunity"]
        self.assertEqual((confirmed["status"], confirmed["progress"]["confirmed"]), ("verified", True))
        after_confirm = moved(after_quote, {"confirmed": 1, "contacted_confirmed": 1, "quote_confirmed": 1,
                                            "quote_denominator": 1, "no_quote": 1, "events_visible": 1},
                              "买家确认进分子")

        status, body = self.post(oid, self.feedback(confirmed, "advance", "advance-wrong", role="buyer",
                                                    organization=payer, quote_event_id=wrong_event,
                                                    next_step="sample", at=at(5)))
        self.assertEqual((status, body["error"]["code"]), (422, "action_not_allowed"))
        self.assertIn("规格与买家确认不符", body["error"]["message"])
        status, body = self.post(oid, self.feedback(confirmed, "advance", "advance-none", role="buyer",
                                                    organization=payer, quote_event_id="evt-unknown",
                                                    next_step="sample", at=at(5)))
        self.assertEqual((status, body["error"]["code"]), (422, "action_not_allowed"))
        self.assertEqual(self.detail(oid)["version"], confirmed["version"])  # 被拒的推进不留痕迹

        status, body = self.post(oid, self.feedback(confirmed, "quote", "quote-ok", role="supplier", at=at(3),
                                                    supplier="模拟供应商", spec="规格 A", quantity=120,
                                                    unit_price=9.5, currency="USD", delivery_terms="FOB"))
        self.assertEqual(status, 200, body)
        valid_event = body["data"]["action"]["event_id"]
        quoted = body["data"]["opportunity"]
        self.assertEqual(quoted["progress"]["quote_bucket"], "only_quote")  # 有效报价但买家未推进
        after_valid = moved(after_confirm, {"no_quote": -1, "only_quote": 1, "events_visible": 1},
                            "有效报价归入仅报价")

        status, body = self.post(oid, self.feedback(quoted, "advance", "advance-ok", role="buyer",
                                                    organization=payer, quote_event_id=valid_event,
                                                    next_step="sample", at=at(4)))
        self.assertEqual(status, 200, body)
        advanced = body["data"]["opportunity"]
        self.assertEqual((advanced["status"], advanced["validation"]["outcome"]), ("verified", "advanced"))
        self.assertEqual((advanced["progress"]["quote_status"], advanced["progress"]["quote_bucket"]),
                         ("bucketed", "success"))
        moved(after_valid, {"only_quote": -1, "success": 1, "events_visible": 1}, "推进后同一需求只计一次成功")

        timeline = [(e["event_type"], e["role"]) for e in advanced["timeline"] if e["kind"] == "event"]
        self.assertEqual([role for kind, role in timeline if kind == "reply"], ["operator"])
        self.assertIn(("quote", "supplier"), timeline)
        self.assertEqual([e["at"] for e in advanced["timeline"]], sorted(e["at"] for e in advanced["timeline"]))

    def test_immature_lead_confirmed_but_not_in_numerator(self):
        """观察期未满的线索：确认是事实（status、progress 变化），但不进确认率分子。"""

        after = self._opened("procurement", matured=False)
        before = self.metrics()
        oid, payer = after["id"], after["tasks"][0]["payers"][0]
        self.assertFalse(after["progress"]["matured"])
        status, body = self.post(oid, self.feedback(after, "buyer_confirmation", "imm-confirm", role="buyer",
                                                    organization=payer, spec="规格 A", quantity=120))
        self.assertEqual(status, 200, body)
        confirmed = body["data"]["opportunity"]
        self.assertEqual((confirmed["status"], confirmed["progress"]["confirmed"],
                          confirmed["progress"]["matured"]), ("verified", True, False))
        self.assertIn("观察期未满", confirmed["metrics_reason"])
        self.assertEqual(_changes(before, self.metrics()),
                         {"quote_confirmed": 1, "quote_immature": 1, "events_visible": 1})  # 指标二与观察期无关

    def test_close_outcomes_and_closed_task_rules(self):
        cases = (("reject", "rejected", "buyer", lambda payer: {"organization": payer, "reason": "预算取消"}),
                 ("withdraw", "withdrawn", "operator", lambda payer: {"reason": "并入另一条商机"}),
                 ("expire", "expired", "operator", lambda payer: {}))
        for action, outcome, role, fields_of in cases:
            with self.subTest(action):
                after = self._opened("procurement")
                oid = after["id"]
                state = self.detail(oid)
                payer = state["tasks"][0]["payers"][0]
                body = self.feedback(state, action, f"close-{action}-{oid}", role=role, **fields_of(payer))
                if action == "expire":
                    status, refused = self.post(oid, body)
                    self.assertEqual((status, refused["error"]["code"]), (422, "action_not_allowed"))
                    self.assertIn("尚未到期", refused["error"]["message"])
                    self.assertEqual(self.detail(oid)["version"], state["version"])  # 被拒不留痕迹
                    with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:  # 只把这条任务的期限改到过去
                        conn.execute("BEGIN IMMEDIATE")
                        conn.execute("UPDATE validation_tasks SET due_at = ? WHERE task_id = ?",
                                     (_ago(days=1), state["tasks"][0]["task_id"]))
                        conn.commit()
                    state = self.detail(oid)
                    self.assertTrue(next(a for a in state["actions"] if a["action"] == "expire")["allowed"])
                    body = self.feedback(state, action, f"close-{action}-now-{oid}", role=role)
                status, body = self.post(oid, body)
                self.assertEqual(status, 200, body)
                closed = body["data"]["opportunity"]
                self.assertEqual((closed["status"], closed["validation"]["outcome"]), ("rejected", outcome))
                self.assertEqual(closed["validation"]["open"], 0)
                self.assertEqual(closed["validation"]["state"], outcome)
                allowed = {a["action"]: a["allowed"] for a in closed["actions"]}
                self.assertEqual([k for k, ok in allowed.items() if ok], ["reply"])
                self.assertTrue(all(a["reason_code"] == "task_closed"
                                    for a in closed["actions"] if a["task_id"] and not a["allowed"]))
                status, again = self.post(oid, self.feedback(closed, "quote", f"late-quote-{oid}", role="supplier",
                                                             supplier="模拟供应商", spec="规格 A", quantity=120))
                self.assertEqual((status, again["error"]["code"]), (422, "action_not_allowed"))
                status, again = self.post(oid, self.feedback(closed, "reply", f"late-reply-{oid}", note="关闭后补记"))
                self.assertEqual(status, 200, again)
                self.assertEqual(again["data"]["opportunity"]["validation"]["outcome"], outcome)

    def test_confirmed_then_rejected_stays_verified(self):
        after = self._opened("creator")
        oid = after["id"]
        state = self.detail(oid)
        payer = state["tasks"][0]["payers"][0]
        status, body = self.post(oid, self.feedback(state, "buyer_confirmation", "conf-then-reject", role="buyer",
                                                    organization=payer, spec="规格 B", quantity=80))
        self.assertEqual(status, 200, body)
        status, body = self.post(oid, self.feedback(body["data"]["opportunity"], "reject", "reject-after-confirm",
                                                    role="buyer", organization=payer, reason="转向其他供应商"))
        self.assertEqual(status, 200, body)
        closed = body["data"]["opportunity"]
        self.assertEqual((closed["status"], closed["validation"]["outcome"]), ("verified", "rejected"))

    def test_idempotent_replay_and_payload_mismatch(self):
        after = self._opened("procurement")
        oid = after["id"]
        state = self.detail(oid)
        body = self.feedback(state, "reply", "same-key", note="第一次")
        status, first = self.post(oid, body)
        self.assertEqual(status, 200, first)
        self.assertFalse(first["data"]["action"]["replayed"])
        status, again = self.post(oid, body)
        self.assertEqual(status, 200, again)
        self.assertEqual(again["data"]["action"]["action_id"], first["data"]["action"]["action_id"])
        self.assertTrue(again["data"]["action"]["replayed"])
        self.assertEqual(again["data"]["opportunity"], first["data"]["opportunity"])  # 重放不改变商机
        self.assertEqual(self.event_rows(state["tasks"][0]["task_id"]), 1)
        status, mismatch = self.post(oid, {**body, "note": "换个内容"})
        self.assertEqual((status, mismatch["error"]["code"]), (409, "idempotency_payload_mismatch"))
        status, second = self.post(oid, self.feedback(again["data"]["opportunity"], "reply", "other-key", note="第二条"))
        self.assertEqual(status, 200, second)
        self.assertFalse(second["data"]["action"]["replayed"])
        self.assertEqual(second["data"]["opportunity"]["version"], first["data"]["opportunity"]["version"] + 2)
        self.assertEqual(self.event_rows(state["tasks"][0]["task_id"]), 2)
        # 旧版本上的新意图：409，提示重新读取
        status, stale = self.post(oid, self.feedback(state, "reply", "stale-key", note="基于旧版本"))
        self.assertEqual((status, stale["error"]["code"]), (409, "version_conflict"))
        self.assertEqual(self.event_rows(state["tasks"][0]["task_id"]), 2)

    def test_concurrent_submits_execute_once(self):
        """并发：同一版本上的两个不同意图只有一个成功；同一键的重复提交只执行一次。"""

        after = self._opened("procurement")
        oid = after["id"]
        state = self.detail(oid)
        task_id = state["tasks"][0]["task_id"]
        bodies = [self.feedback(state, "reply", f"race-{n}", note=f"意图 {n}") for n in (1, 2)]
        results: list[tuple[int, str]] = []
        lock = threading.Lock()

        def fire(body: dict) -> None:
            status, got = self.post(oid, body)
            with lock:
                results.append((status, got.get("error", {}).get("code", "ok")))

        def race(*payloads: dict) -> None:
            threads = [threading.Thread(target=fire, args=(payload,)) for payload in payloads]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        race(*bodies)
        self.assertEqual(sorted(results), [(200, "ok"), (409, "version_conflict")])
        self.assertEqual(self.event_rows(task_id), 1)

        current = self.detail(oid)
        same = self.feedback(current, "reply", "double-submit", note="双击")
        original = self.center._lookup
        self.center._lookup = lambda scope, key: None  # 绕过事务外预查，逼出事务内发现的同键记录
        try:
            results.clear()
            race(same, same)
        finally:
            self.center._lookup = original
        self.assertEqual(results, [(200, "ok"), (200, "ok")], results)
        self.assertEqual(self.event_rows(task_id), 2)  # 只多一条事件
        self.assertIsNotNone(self.center._lookup(self.center._scope(oid), "double-submit"))

    def test_reopening_at_the_current_version_is_refused_as_not_allowed(self):
        """同分支已有进行中任务时按当前版本再次开任务：详情把这个动作标为不允许（task_in_progress），
        提交就是 422 action_not_allowed，不是 409——版本没有变，重新读取详情也开不了。"""

        for path_type in ("procurement", "creator"):
            with self.subTest(path_type):
                found = self.opener(path_type)
                status, first = self.post(found["id"], self._open_body(found, f"reopen-first-{path_type}"))
                self.assertEqual(status, 200, first)
                task_id = first["data"]["action"]["task_id"]
                state = self.detail(found["id"])
                listed = state["actions"][0]
                self.assertEqual((listed["allowed"], listed["reason_code"]), (False, "task_in_progress"))
                before = (self.task_rows(), self.logged_rows(found["id"]), state["version"])

                status, again = self.post(found["id"], self._open_body(state, f"reopen-again-{path_type}"))
                self.assertEqual((status, again["error"]["code"]), (422, "action_not_allowed"), again)
                self.assertEqual(again["error"]["message"], listed["reason"])  # 与详情给出的是同一句原因
                self.assertIn(f"#{task_id}", again["error"]["message"])
                # 显式带上详情给出的 task_kind 是另一种写法，结果相同
                status, typed = self.post(found["id"], {**self._open_body(state, f"reopen-typed-{path_type}"),
                                                        "task_kind": listed["task_kind"]})
                self.assertEqual((status, typed["error"]["code"], typed["error"]["message"]),
                                 (422, "action_not_allowed", listed["reason"]), typed)
                after = self.detail(found["id"])
                self.assertEqual([task["task_id"] for task in after["tasks"]], [task_id])  # 没有第二条任务
                self.assertEqual((self.task_rows(), self.logged_rows(found["id"]), after["version"]), before)
                # 被拒的提交不占幂等键：同一个键仍可用于合法请求
                status, legal = self.post(found["id"], self.feedback(state, "reply", f"reopen-again-{path_type}",
                                                                    note="换成一个合法的意图"))
                self.assertEqual(status, 200, legal)

    def test_reopening_on_a_stale_version_is_a_version_conflict(self):
        """旧版本上的重开仍是 409：版本核对排在业务规则之前，同分支已有进行中任务也不改判 422。"""

        found = self.opener("procurement")
        body = self._open_body(found, "stale-first")
        status, first = self.post(found["id"], body)
        self.assertEqual(status, 200, first)
        state = self.detail(found["id"])
        self.assertNotEqual(state["version"], body["expected_version"])
        before = (self.task_rows(), self.logged_rows(found["id"]), state["version"])

        status, stale = self.post(found["id"], {**body, "idempotency_key": "stale-reopen"})  # 仍带开任务前的版本
        self.assertEqual((status, stale["error"]["code"]), (409, "version_conflict"), stale)
        self.assertEqual((self.task_rows(), self.logged_rows(found["id"]), self.detail(found["id"])["version"]), before)

    def test_reopening_with_the_original_key_replays_the_first_action(self):
        """同一键同一内容的重放返回原动作记录（replayed=true），不再执行——请求带的是开任务前的旧版本也一样；
        同键不同内容仍是 409 idempotency_payload_mismatch。"""

        found = self.opener("procurement")
        body = self._open_body(found, "replay-once")
        status, first = self.post(found["id"], body)
        self.assertEqual(status, 200, first)
        self.assertFalse(first["data"]["action"]["replayed"])
        state = self.detail(found["id"])
        before = (self.task_rows(), self.logged_rows(found["id"]), state["version"])

        original = self.center._lookup
        try:
            for bypassed in (False, True):  # 事务外预查命中，或绕过预查后在事务内发现
                self.center._lookup = (lambda scope, key: None) if bypassed else original
                with self.subTest(bypassed=bypassed):
                    status, again = self.post(found["id"], body)
                    self.assertEqual(status, 200, again)
                    self.assertTrue(again["data"]["action"]["replayed"])
                    self.assertEqual(again["data"]["action"]["action_id"], first["data"]["action"]["action_id"])
                    self.assertEqual(again["data"]["action"]["task_id"], state["tasks"][0]["task_id"])
        finally:
            self.center._lookup = original
        self.assertEqual((self.task_rows(), self.logged_rows(found["id"]), self.detail(found["id"])["version"]), before)

        status, mismatch = self.post(found["id"], {**body, "question": "换一个问题就是另一种请求内容"})
        self.assertEqual((status, mismatch["error"]["code"]), (409, "idempotency_payload_mismatch"))
        self.assertEqual((self.task_rows(), self.logged_rows(found["id"]), self.detail(found["id"])["version"]), before)

    def test_concurrent_open_tasks_execute_once(self):
        """并发开任务：同一版本上两个不同键只有一个成功，另一个 409 version_conflict（版本核对在前，
        进不到业务层）；同键的双击只执行一次，另一次按重放返回原记录。"""

        results: list[tuple[int, str]] = []
        replayed: list[bool] = []
        lock = threading.Lock()

        def fire(oid: str, body: dict) -> None:
            status, got = self.post(oid, body)
            with lock:
                results.append((status, got.get("error", {}).get("code", "ok")))
                if status == 200:
                    replayed.append(got["data"]["action"]["replayed"])

        def race(oid: str, *payloads: dict) -> None:
            threads = [threading.Thread(target=fire, args=(oid, payload)) for payload in payloads]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        def unchanged_after_open(oid: str, before: tuple) -> None:
            self.assertEqual(len(self.detail(oid)["tasks"]), 1)
            self.assertEqual((self.task_rows(), self.logged_rows(oid)), (before[0] + 1, before[1] + 1))

        distinct = self.opener("procurement")
        oid = distinct["id"]
        before = (self.task_rows(), self.logged_rows(oid))
        race(oid, *(self._open_body(distinct, f"open-race-{n}") for n in (1, 2)))
        self.assertEqual(sorted(results), [(200, "ok"), (409, "version_conflict")])
        self.assertEqual(replayed, [False])
        unchanged_after_open(oid, before)

        same = self.opener("procurement")
        oid = same["id"]
        before = (self.task_rows(), self.logged_rows(oid))
        body = self._open_body(same, "open-double-submit")
        original = self.center._lookup
        self.center._lookup = lambda scope, key: None  # 绕过事务外预查，逼出事务内发现的同键记录
        try:
            results.clear()
            replayed.clear()
            race(oid, body, body)
        finally:
            self.center._lookup = original
        self.assertEqual(results, [(200, "ok"), (200, "ok")], results)
        self.assertEqual(sorted(replayed), [False, True])
        unchanged_after_open(oid, before)

    def test_missing_and_extra_fields_are_rejected_without_writing(self):
        after = self._opened("procurement")
        oid = after["id"]
        state = self.detail(oid)
        payer = state["tasks"][0]["payers"][0]
        base = self.feedback(state, "buyer_confirmation", "missing", role="buyer", organization=payer,
                             spec="规格 A", quantity=120)
        cases = {
            "no evidence": {k: v for k, v in base.items() if k != "evidence_ref"},
            "no role": {k: v for k, v in base.items() if k != "role"},
            "no task": {k: v for k, v in base.items() if k != "task_id"},
            "no version": {k: v for k, v in base.items() if k != "expected_version"},
            "no key": {k: v for k, v in base.items() if k != "idempotency_key"},
            "extra field": {**base, "data_class": "operational"},
            "extra event field": {**base, "file": "/etc/passwd"},
            "wrong type": {**base, "quantity": "不少"},
            "zero quantity": {**base, "quantity": 0},
        }
        for name, body in cases.items():
            with self.subTest(name):
                status, got = self.post(oid, body)
                self.assertEqual(status, 422, got)
                self.assertEqual(got["error"]["code"], "invalid_parameter")
                self.assertTrue(got["error"]["message"])
        status, got = self.post(oid, {**base, "idempotency_key": "foreign-task", "task_id": 999999})
        self.assertEqual((status, got["error"]["code"]), (404, "not_found"))
        status, got = self.post("wbop-00000000000000000000", base)
        self.assertEqual((status, got["error"]["code"]), (404, "not_found"))
        # 直接改验证结论没有入口：契约里没有这样的动作，未知动作在请求体校验即被拒
        status, got = self.post(oid, {**base, "action": "set_outcome", "outcome": "advanced"})
        self.assertEqual((status, got["error"]["code"]), (422, "invalid_parameter"))
        self.assertEqual(self.detail(oid)["version"], state["version"])
        # 运营身份不能冒充买家确认（越权）
        status, got = self.post(oid, self.feedback(state, "buyer_confirmation", "operator-as-buyer", role="operator",
                                                   organization=payer, spec="规格 A", quantity=120))
        self.assertEqual((status, got["error"]["code"]), (422, "action_not_allowed"))

    def test_demo_record_and_view(self):
        after = self._opened("creator")
        oid = after["id"]
        state = self.detail(oid)
        body = self.feedback(state, "demo", "demo-1", title="效果图", content="# Demo\n模拟内容")
        status, got = self.post(oid, body)
        self.assertEqual(status, 200, got)
        event_id = got["data"]["action"]["event_id"]
        self.assertNotIn(str(self.tmp), json.dumps(got, ensure_ascii=False))
        found = self.detail(oid)
        entry = next(e for e in found["timeline"] if e["event_id"] == event_id)
        self.assertEqual((entry["event_type"], entry["demo"]["openable"]), ("demo", True))
        status, content = self.get(f"{LIST}/{oid}/demos/{event_id}")
        self.assertEqual(status, 200, content)
        self.assertEqual(content["data"]["content"], "# Demo\n模拟内容")
        self.assertFalse({"file", "path"} & set(content["data"]))
        self.assertNotIn(str(self.tmp), json.dumps(content, ensure_ascii=False))
        other = self.opener("creator")
        self.assertNotEqual(other["id"], oid)
        status, got = self.get(f"{LIST}/{other['id']}/demos/{event_id}")
        self.assertEqual((status, got["error"]["code"]), (404, "not_found"))
        status, got = self.get(f"{LIST}/{oid}/demos/evt-missing")
        self.assertEqual((status, got["error"]["code"]), (404, "not_found"))
        # 文件被改动后：仍可查看记录，但标注不可打开且不给内容
        path = next(self.fs.demos_dir.glob(f"t{state['tasks'][0]['task_id']}-*"))
        path.write_text("被改动的 Demo 内容", encoding="utf-8")
        status, content = self.get(f"{LIST}/{oid}/demos/{event_id}")
        self.assertEqual(status, 200, content)
        self.assertEqual((content["data"]["openable"], content["data"]["content"]), (False, None))
        self.assertTrue(content["data"]["problem"])

    def test_write_guards(self):
        after = self._opened("procurement")
        oid = after["id"]
        state = self.detail(oid)
        body = self.feedback(state, "reply", "guards")
        port = self.srv.port
        checks = {
            "origin_required": {"X-CSRF-Token": self.srv.token, "Origin": ""},  # 显式空值：辅助函数不会代补
            "origin_not_allowed": {"X-CSRF-Token": self.srv.token, "Origin": "https://evil.example"},
            "csrf_required": {"Origin": f"http://127.0.0.1:{port}"},
            "csrf_invalid": {"X-CSRF-Token": "wrong", "Origin": f"http://127.0.0.1:{port}"},
        }
        for code, headers in checks.items():
            with self.subTest(code):
                status, got = self.post(oid, body, headers=headers)
                self.assertEqual((status, got["error"]["code"]), (403, code), got)
        status, got = self.srv.req("POST", f"{LIST}/{oid}/actions", body, media="text/plain",
                                   headers={"X-CSRF-Token": self.srv.token, "Origin": f"http://127.0.0.1:{port}"})
        self.assertEqual((status, got["error"]["code"]), (415, "json_required"))
        status, got = self.srv.req("GET", LIST, host="evil.example:80")
        self.assertEqual((status, got["error"]["code"]), (403, "host_not_allowed"))
        self.assertEqual(self.detail(oid)["version"], state["version"])

    def test_m3_routes_do_not_expose_managed_data(self):
        status, demo_list = self.get("/api/v1/opportunities?mode=demo&page_size=100")
        self.assertEqual(status, 200)
        self.assertTrue(all(not i["id"].startswith("wbop-") for i in demo_list["data"]["items"]))
        status, got = self.get("/api/v1/opportunities?mode=real")
        self.assertEqual((status, got["error"]["code"]), (503, "real_not_configured"))
        self.assertEqual(self.get("/api/v1/opportunities/wbop-x?mode=demo")[0], 404)
        status, got = self.get("/api/v1/opportunities?mode=demo&scout_id=anything")
        self.assertEqual(status, 200)  # M3 只读接口不认识该参数，行为未改动

    # ---------------------------------------------------------------- 归属复核与 Demo 文件收尾（复审修复）

    def test_feedback_naming_another_opportunities_task_is_refused_without_writing(self):
        """动作 URL 的商机与请求体的 task_id 不是同一个商机：拒写；对方任务、两边的版本与 Demo 目录都不留痕迹。"""

        mine, other = self._opened("procurement"), self._opened("procurement")
        foreign = other["tasks"][0]["task_id"]
        state = self.detail(mine["id"])
        before = (self.footprint(other), self.footprint(mine))
        cases = {
            "reply": self.feedback(state, "reply", "foreign-reply", task_id=foreign),
            "quote": self.feedback(state, "quote", "foreign-quote", task_id=foreign, role="supplier",
                                   supplier="某供应商", spec="规格 A", quantity=120, unit_price=10, currency="USD"),
            "demo": self.feedback(state, "demo", "foreign-demo", task_id=foreign, title="不该留存", content="# 越权"),
        }
        with self.demo_writes() as written:
            for name, body in cases.items():
                with self.subTest(name):
                    status, got = self.post(mine["id"], body)
                    self.assertEqual((status, got["error"]["code"]), (404, "not_found"), got)
        self.assertEqual(written, [])  # 越权的 Demo 在落盘之前就被拒
        self.assertEqual((self.footprint(other), self.footprint(mine)), before)
        for name in cases:  # 被拒的请求不占幂等键
            self.assertIsNone(self.center._lookup(self.center._scope(mine["id"]), f"foreign-{name}"))

    def test_task_ownership_is_rechecked_inside_the_write_transaction(self):
        """快照之后、进事务之前绑定变了（任务被改挂到别的线索）：事务内按当前绑定复核后拒写，Demo 不落盘。"""

        mine, other = self._opened("procurement"), self._opened("procurement")
        task_id = mine["tasks"][0]["task_id"]
        state = self.detail(mine["id"])
        logged = self.logged_rows(mine["id"])
        snap = self.center._snapshot(admin_mod.read_time())
        row, other_row = (next(r for r in snap.rows
                               if self.center.opportunity_id(r["data_class"], r["lead_key"]) == found["id"])
                          for found in (mine, other))
        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
            original_lead = conn.execute("SELECT lead_key FROM webfollow_task_links WHERE task_id = ?",
                                         (task_id,)).fetchone()[0]
        plan = self.center._plan

        def plan_then_rebind(*args, **kwargs):
            prepared = plan(*args, **kwargs)  # 到快照为止，归属核对是通过的
            self.sql("UPDATE webfollow_task_links SET lead_key = ? WHERE task_id = ?", other_row["lead_key"], task_id)
            return prepared

        self.center._plan = plan_then_rebind
        try:
            with self.demo_writes() as written:
                status, got = self.post(mine["id"], self.feedback(state, "demo", "rebound-demo", title="绑定已变",
                                                                  content="# 不该留存"))
            with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
                conn.row_factory = sqlite3.Row
                bound_now = self.center._bound_now(conn, row, snap)
        finally:
            self.center._plan = plan
            self.sql("UPDATE webfollow_task_links SET lead_key = ? WHERE task_id = ?", original_lead, task_id)
        self.assertNotIn(task_id, bound_now)  # 改挂确实生效：任务已不在本商机的当前绑定里
        self.assertEqual((status, got["error"]["code"]), (404, "not_found"), got)
        self.assertEqual((written, self.event_rows(task_id), self.demo_files(task_id)), ([], 0, []))
        self.assertEqual(self.logged_rows(mine["id"]), logged)

    def test_ownership_check_accepts_exactly_the_tasks_the_detail_shows(self):
        """归属核对不误伤：每条有任务的商机，快照里的绑定与事务内的当前绑定一致，详情列出的任务都通过核对。"""

        for path_type in ("procurement", "creator"):
            self._opened(path_type)
        snap = self.center._snapshot(admin_mod.read_time())
        checked = 0
        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
            conn.row_factory = sqlite3.Row
            for row in snap.rows:
                if not row["task_ids"]:
                    continue
                checked += 1
                self.assertEqual(sorted(self.center._bound_now(conn, row, snap)), sorted(row["task_ids"]))
                for task_id in row["task_ids"]:
                    self.center._check_binding(snap.tasks[task_id], row["data_class"], row["task_ids"])
        self.assertGreater(checked, 2)

    def test_stale_version_demo_is_refused_before_any_file_is_written(self):
        after = self._opened("procurement")
        state = self.detail(after["id"])
        status, got = self.post(after["id"], self.feedback(state, "reply", "version-bump"))
        self.assertEqual(status, 200, got)
        with self.demo_writes() as written:
            status, got = self.post(after["id"], self.feedback(state, "demo", "stale-demo", title="过期版本",
                                                               content="# 基于旧版本"))
        self.assertEqual((status, got["error"]["code"]), (409, "version_conflict"))
        self.assertEqual((written, self.demo_files(after["tasks"][0]["task_id"])), ([], []))

    def test_demo_file_of_a_refused_feedback_is_removed_unless_an_event_shares_it(self):
        """业务层在事务内拒绝的反馈（任务已关闭仍留存 Demo）：文件已落盘，提交失败后清掉；
        与既存事件同内容的文件正被引用，必须保留且仍可打开。"""

        after = self._opened("procurement")
        oid, task_id = after["id"], after["tasks"][0]["task_id"]
        shared = "# 共用内容"
        status, got = self.post(oid, self.feedback(self.detail(oid), "demo", "kept-demo", title="已留存", content=shared))
        self.assertEqual(status, 200, got)
        kept_event = got["data"]["action"]["event_id"]
        kept = self.demo_files(task_id)
        status, got = self.post(oid, self.feedback(self.detail(oid), "withdraw", "close-task", reason="买家放弃"))
        self.assertEqual(status, 200, got)
        closed = self.detail(oid)
        refused = {"new": "只属于这次失败的内容", "same": shared}
        with self.demo_writes() as written:
            for name, content in refused.items():
                with self.subTest(name):
                    status, got = self.post(oid, self.feedback(closed, "demo", f"closed-demo-{name}", title="新 Demo",
                                                               content=content))
                    self.assertEqual((status, got["error"]["code"]), (422, "action_not_allowed"), got)
        self.assertEqual(len(written), 2)  # 两次都走到了事务内落盘，清掉的不是「没写」
        self.assertEqual(self.demo_files(task_id), kept)  # 新内容的文件被清掉，共用文件还在
        status, content = self.get(f"{LIST}/{oid}/demos/{kept_event}")
        self.assertEqual((status, content["data"]["openable"], content["data"]["content"]), (200, True, shared))

    def test_rollback_after_the_demo_event_leaves_no_file_and_no_event(self):
        """Demo 事件已随事务写入后，动作登记失败（测试注入）：整体回滚，文件与事件都不留。"""

        after = self._opened("procurement")
        oid, task_id = after["id"], after["tasks"][0]["task_id"]
        logged = self.logged_rows(oid)
        body = self.feedback(self.detail(oid), "demo", "rollback-demo", title="回滚", content="# 随事务回滚")
        trigger = "m5_test_fail_action_log"
        self.sql(f"CREATE TRIGGER {trigger} BEFORE INSERT ON admin_opportunity_actions "
                 "WHEN NEW.idem_key = 'rollback-demo' BEGIN SELECT RAISE(ABORT, '测试注入：登记失败'); END")
        try:
            with self.demo_writes() as written:
                with self.assertRaises(sqlite3.IntegrityError):
                    self.center.submit(oid, body, digest=payload_digest(body))
        finally:
            self.sql(f"DROP TRIGGER IF EXISTS {trigger}")
        self.assertEqual(len(written), 1)  # 失败发生在 Demo 落盘与事件写入之后
        self.assertEqual((self.event_rows(task_id), self.demo_files(task_id)), (0, []))
        self.assertEqual(self.logged_rows(oid), logged)
        self.assertIsNone(self.center._lookup(self.center._scope(oid), "rollback-demo"))


class CrossDataClassTest(SeededCase):
    """两种数据类并存的工作台：反馈动作不能越过数据类写到另一类商机的任务上。

    测试专用造数：把合成的博主候选文件另存一份，只把 data_class 改标为 operational（内容仍是合成的），
    只存在于临时目录与临时库。回放模式会阻断 operational 的博主输入，所以这里用非回放配置：
    只跑本地文件来源，不触网（离线守卫同样生效），不调度。
    """

    procurement = 0
    creator = 4
    prefix = "pigsy-m5-xclass-"
    admin_extra = {"replay_only": False}
    operational_source = "m5-test-operational-creator"

    @classmethod
    def seed(cls) -> None:
        paths = seed.write_simulated_inputs(cls.tmp / "sim", procurement=0, creator=cls.creator)
        seed.register_simulated_sources(cls.wb, paths)
        relabelled = cls.tmp / "sim" / "operational-creator-test.json"
        doc = json.loads(paths["creator"].read_text(encoding="utf-8"))
        doc["data_class"] = "operational"
        relabelled.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        cls.wb.create_source(
            source_id=cls.operational_source, name="测试专用 · 改标 operational 的合成博主候选",
            connector=cfg_mod.OPERATOR_CONNECTOR, access_mode="operator_file",
            description="M5 测试：合成内容改标为 operational，只在临时库", data_scope="合成博主授权与受众信号（测试改标）",
            auth_subject="模拟样本（无真实授权）", allowed_purposes=["creator_scouting"], usage_policy="allowed",
            auth_note=seed.SIM_NOTE, rate_limit_per_hour=120, endpoint_or_path=str(relabelled))
        cls.runs = {
            "simulated": seed.run_scout(cls.wb, name="B 模拟", path_type="creator", source_id=seed.SIM_CREATOR_SOURCE),
            "operational": seed.run_scout(cls.wb, name="B 运营（测试改标）", path_type="creator",
                                          source_id=cls.operational_source),
        }
        seed.save_w3_baselines(cls.center, [run["run_id"] for run in cls.runs.values()], coarse_pass=cls.creator)

    def _opened_in(self, data_class: str) -> dict:
        """在指定数据类里开一个验证任务，返回开完之后的商机详情。"""

        for item in self.list_data(path_type="creator", status="passed", data_class=data_class, page_size=100)["items"]:
            found = self.detail(item["id"])
            if found["actions"][0]["allowed"] and not found["tasks"]:
                status, body = self.post(found["id"], {
                    "action": "open_task", "expected_version": found["version"],
                    "idempotency_key": f"open-{found['id']}", "operator": "测试操作人",
                    "question": "博主是否确认规格与采购意愿？", "due_at": _ago(days=-30)})
                self.assertEqual(status, 200, body)
                return body["data"]["opportunity"]
        self.fail(f"{data_class} 里没有可开任务的商机")

    def test_feedback_cannot_reach_a_task_of_another_data_class(self):
        simulated, operational = self._opened_in("simulated"), self._opened_in("operational")
        found = {"simulated": simulated, "operational": operational}
        tasks = {name: detail["tasks"][0]["task_id"] for name, detail in found.items()}
        self.assertEqual({name: self.fs.get_task(task_id)["data_class"] for name, task_id in tasks.items()},
                         {"simulated": "simulated", "operational": "operational"})
        before = {name: self.footprint(detail) for name, detail in found.items()}
        with self.demo_writes() as written:
            for target, name in (("operational", "simulated"), ("simulated", "operational")):
                for action, fields in (("reply", {}), ("demo", {"title": "不该留存", "content": "# 越数据类"})):
                    with self.subTest(target=target, action=action):
                        status, got = self.post(found[name]["id"], self.feedback(
                            self.detail(found[name]["id"]), action, f"xclass-{target}-{action}",
                            task_id=tasks[target], **fields))
                        self.assertEqual((status, got["error"]["code"]), (404, "not_found"), got)
        self.assertEqual(written, [])
        self.assertEqual({name: self.footprint(detail) for name, detail in found.items()}, before)
        # 对照：写自己数据类内的任务照常成功，拒绝来自归属而不是别的原因
        status, got = self.post(simulated["id"], self.feedback(self.detail(simulated["id"]), "reply", "xclass-own"))
        self.assertEqual(status, 200, got)


class ReadOnlyInstanceTest(unittest.TestCase):
    """管理未配置的只读服务：商机中心的读写都不可用，M3 行为不变。"""

    def test_without_admin_config_opportunity_center_is_unavailable(self):
        tmp = tempfile.TemporaryDirectory(prefix="pigsy-m5-ro-")
        try:
            srv = AdminServer(Path(tmp.name), None)
            try:
                status, body = srv.req("GET", "/api/v1/admin/capability")
                self.assertEqual((status, body["data"]["write_enabled"], body["data"]["reason_code"]),
                                 (200, False, "admin_not_configured"))
                for method, path in (("GET", LIST), ("GET", f"{LIST}/wbop-x"),
                                     ("GET", f"{LIST}/wbop-x/demos/evt-x"),
                                     ("POST", f"{LIST}/wbop-x/actions")):
                    status, body = srv.req(method, path, {"action": "reply"} if method == "POST" else None)
                    self.assertEqual((status, body["error"]["code"]), (503, "admin_not_configured"), path)
                status, body = srv.req("GET", "/api/v1/opportunities?mode=demo&page_size=5")
                self.assertEqual(status, 200)
                self.assertEqual(body["meta"]["mode"], "demo")
                self.assertEqual(sorted(body["data"]), ["items", "page", "page_size", "total"])
                status, body = srv.req("GET", "/api/v1/opportunities?mode=real")
                self.assertEqual((status, body["error"]["code"]), (503, "real_not_configured"))
                status, body = srv.req("GET", "/api/v1/overview?mode=demo")
                self.assertEqual(status, 200)
                self.assertIsNone(srv.app.state.admin)
            finally:
                srv.stop()
        finally:
            tmp.cleanup()


# ---------------------------------------------------------------- 业务层：加入调用方事务的原子性


class NestedTransactionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="pigsy-m5-nested-")
        self.tmp = Path(self._tmp.name).resolve()
        self.wb = WorkbenchStore(self.tmp / "wb.sqlite", REPO, extra_roots=(self.tmp,))
        self.fs = webfollow.FollowStore(self.tmp / "wb.sqlite", project_dir=REPO, workbench=self.wb,
                                        assessment_store=webassess.AssessmentStore(self.tmp / "wb.sqlite"))

    def tearDown(self):
        self.wb.close()
        self._tmp.cleanup()

    def _task(self) -> dict:
        run = seed.run_scout(self.wb, name="B 录制模拟", path_type="creator", source_id="creator-operator-file")
        seed.save_w3_baselines(types.SimpleNamespace(assessments=self.fs.assessment_store, wb=self.wb), [run["run_id"]])
        for item in run["items"]:
            try:
                task, _ = self.fs.open_validation_from_run(run["run_id"], item["item_key"], owner="测试",
                                                           question="确认规格", due_at=_ago(days=-7))
            except webfollow.FollowError:
                continue
            return self.fs.get_task(task["task_id"])
        self.fail("没有可开任务的条目")

    def test_event_joins_caller_transaction_and_rolls_back_with_it(self):
        task = self._task()
        raw = {"event_id": "nested-1", "data_class": task["data_class"], "type": "reply", "role": "operator",
               "by": "测试", "evidence_ref": "ref-1", "at": webfollow.utc_now()}
        conn = sqlite3.connect(str(self.wb.db_path))
        try:
            conn.execute("BEGIN IMMEDIATE")
            got = self.fs.record_validation_event_in_tx(conn, task["task_id"], raw)
            self.assertEqual(got["action"], "recorded")
            self.assertTrue(conn.in_transaction)  # 没有自行提交
            conn.rollback()
        finally:
            conn.close()
        self.assertEqual(self.fs.get_task_detail(task["task_id"])["events"], [])  # 随调用方回滚
        got = self.fs.record_validation_event(task["task_id"], raw)  # 自管事务的既有路径不受影响
        self.assertEqual(got["action"], "recorded")
        self.assertEqual(len(self.fs.get_task_detail(task["task_id"])["events"]), 1)

    def test_nested_duplicate_and_rejection_leave_caller_transaction_open(self):
        task = self._task()
        raw = {"event_id": "nested-2", "data_class": task["data_class"], "type": "reply", "role": "operator",
               "by": "测试", "evidence_ref": "ref-2", "at": webfollow.utc_now()}
        self.fs.record_validation_event(task["task_id"], raw)
        conn = sqlite3.connect(str(self.wb.db_path))
        try:
            conn.execute("BEGIN IMMEDIATE")
            self.assertEqual(self.fs.record_validation_event_in_tx(conn, task["task_id"], raw)["action"], "duplicate")
            self.assertTrue(conn.in_transaction)
            with self.assertRaises(webfollow.FollowError):
                self.fs.record_validation_event_in_tx(conn, task["task_id"], {**raw, "evidence_ref": "另一个内容"})
            self.assertTrue(conn.in_transaction)  # 业务校验失败由调用方决定回滚
            conn.rollback()
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
