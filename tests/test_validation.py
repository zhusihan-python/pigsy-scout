"""M3.1 人工验证闭环回归与验收测试。

A 路径用真实公告快照（fixtures/fts-2026-11-30.json）做门禁，B 路径不读库；
所有运营输入与事件均为标明 simulated 的夹具，不对应任何真实买家、博主或供应商。
"""

import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from pigsy_scout import cli, store, validation
from pigsy_scout.config import ConfigError, load

ROOT = Path(__file__).resolve().parent.parent
A_CONFIG = str(ROOT / "configs/validate-procurement.json")
B_CONFIG = str(ROOT / "configs/validate-creator.json")
FIX = ROOT / "fixtures/m3"
OPEN = "2026-12-11T12:00:00Z"
DUE = "2026-12-20T12:00:00Z"
SPEC_A = "道路标线车辆 200 台，右舵，含 2 天现场培训"
BUYER_A = "East Dunbartonshire Council"  # 真实快照 112624-2026 的 buyer.name
OTHER_BUYER = "Clyde Gateway Developments Limited"
OTHER_BUYER_B = OTHER_BUYER


def cli_output(*argv):
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = cli.main(list(argv))
    return code, stdout.getvalue(), stderr.getvalue()


def fixture(name: str) -> dict:
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


class ValidationAcceptance(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._dir.name)
        self.db_a = str(self.tmp / "a.sqlite")
        self.db_b = str(self.tmp / "b.sqlite")
        code, out, err = cli_output(
            "run", "--config", A_CONFIG, "--db", self.db_a, "--observed-at", "2026-11-30T03:00:00Z"
        )
        self.assertEqual(code, 0, msg=err)

    def tearDown(self):
        self._dir.cleanup()

    # ---- 辅助 ----

    def assert_refused(self, code: int, err: str, *fragments: str) -> None:
        self.assertEqual(code, 2, msg=f"stderr={err}")
        self.assertNotIn("Traceback", err)
        for fragment in fragments:
            self.assertIn(fragment, err)

    def open(self, candidate, config=A_CONFIG, db=None, **overrides):
        args = {
            "owner": "张三", "question": "关键疑问", "due": DUE, "at": OPEN, "candidate": candidate,
        }
        args.update(overrides)
        argv = ["validation", "open", "--config", config, "--db", db or self._db(config)]
        for key, value in args.items():
            if value is not None:
                argv += [f"--{key}", value]
        return cli_output(*argv)

    def _db(self, config):
        return self.db_a if config == A_CONFIG else self.db_b

    def open_id(self, candidate, config=A_CONFIG, **overrides) -> int:
        code, out, err = self.open(candidate, config=config, **overrides)
        self.assertEqual(code, 0, msg=err)
        return int(out.split("任务 #")[1].split("：")[0])

    def record(self, task, event: dict, config=A_CONFIG):
        path = self.tmp / f"event-{event.get('event_id', 'x')}.json"
        path.write_text(json.dumps(event, ensure_ascii=False), encoding="utf-8")
        return cli_output(
            "validation", "record", "--config", config, "--db", self._db(config),
            "--task", str(task), "--file", str(path),
        )

    def show(self, task, *extra, config=A_CONFIG):
        code, out, err = cli_output(
            "validation", "show", "--config", config, "--db", self._db(config),
            "--task", str(task), "--at", "2026-12-30T00:00:00Z", "--json", *extra,
        )
        self.assertEqual(code, 0, msg=err)
        return json.loads(out)

    def state(self, task, config=A_CONFIG):
        return self.show(task, config=config)["state"]

    def rows(self, db, sql, *params):
        conn = sqlite3.connect(db)
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def a_task(self, candidate="sim-road-marking-a", **overrides) -> int:
        return self.open_id(candidate, **overrides)

    def confirmed_task(self, confirm="a1-confirm", candidate="sim-road-marking-a", event_id="c1",
                       confirm_org=None) -> int:
        task = self.a_task(candidate)
        event = dict(fixture(confirm), event_id=event_id)
        if confirm_org is not None:
            event["organization"] = confirm_org
        code, out, err = self.record(task, event)
        self.assertEqual(code, 0, msg=err)
        return task

    def no_validation_tables(self, db):
        return self.rows(db, "SELECT name FROM sqlite_master WHERE name LIKE 'validation%'")

    def quote(self, event_id, **changes) -> dict:
        return dict(fixture("a1-quote"), event_id=event_id, **changes)

    def advance(self, event_id, quote_id, **changes) -> dict:
        return dict(fixture("a1-advance"), event_id=event_id, quote_event_id=quote_id, **changes)

    # ---- 配置 ----

    def test_validation_section_and_operator_file_database_rule(self):
        config = load(A_CONFIG)
        self.assertEqual(config.validation.quote_deadline_hours, 72)
        b = load(B_CONFIG)
        self.assertEqual(b.database, "data/validation-creator.sqlite")
        self.assertEqual(b.validation.quote_deadline_hours, 72)
        # 未声明 validation 的 operator_file 配置仍不允许 database（M2.3 规则保留）
        raw = json.loads(Path(B_CONFIG).read_text(encoding="utf-8"))
        del raw["validation"]
        path = self.tmp / "no-validation.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "不应声明 database"):
            load(str(path))
        for bad in ({"quote_deadline_hours": 0}, {"quote_deadline_hours": "72"},
                    {"quote_deadline_hours": 24 * 365 + 1}, {"quote_deadline_hours": 72, "x": 1}):
            with self.subTest(bad=bad):
                path = self.tmp / "bad.json"
                path.write_text(json.dumps(dict(raw, validation=bad)), encoding="utf-8")
                with self.assertRaises(ConfigError):
                    load(str(path))
        path = self.tmp / "no-ranking.json"
        path.write_text(json.dumps(dict(raw, validation={"quote_deadline_hours": 1})), encoding="utf-8")
        raw.pop("ranking")
        path.write_text(json.dumps(dict(raw, validation={"quote_deadline_hours": 1})), encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "以 ranking 段为前提"):
            load(str(path))

    def test_old_rank_configs_reject_validation_commands(self):
        code, out, err = cli_output(
            "validation", "list", "--config", str(ROOT / "configs/rank-procurement.json"),
            "--db", self.db_a,
        )
        self.assert_refused(code, err, "缺少 validation")

    # ---- 打开任务：复用 M2 门禁与分支 ----

    def test_open_saves_candidate_origin_versions_and_evidence(self):
        task = self.a_task()
        code, out, err = cli_output(
            "validation", "show", "--config", A_CONFIG, "--db", self.db_a, "--task", str(task), "--json",
        )
        self.assertEqual(code, 0, msg=err)
        data = json.loads(out)
        self.assertEqual((data["kind"], data["status"], data["outcome"]), ("inquiry", "open", "pending"))
        self.assertEqual(data["source"], "find_tender")
        self.assertEqual(data["config_version"], "m3.1-validate-a-1")
        self.assertEqual(data["model_id"], "procurement_batch@1.0.0")
        self.assertEqual((data["rule_id"], data["rule_version"]), ("tender_deadline", "1.0.0"))
        self.assertEqual(data["inputs_sha256"], json.loads(
            cli_output("rank", "--config", A_CONFIG, "--db", self.db_a, "--at", OPEN, "--json")[1]
        )["inputs_sha256"])
        self.assertEqual((data["owner"], data["question"], data["due_at"], "张三"), ("张三", "关键疑问", DUE, "张三"))
        self.assertEqual(data["data_class"], "simulated")
        self.assertEqual(data["demand_quantity"], 200.0)
        # 去重键隔离数据性质与真实候选范围；付款方取自入池证据
        self.assertEqual(json.loads(data["scope_key"]),
                         ["tender", "find_tender", "ocds-h6vhtk-07c5d0", "EDC/2026/4493", "*"])
        self.assertEqual(data["quote_deadline_hours"], 72)
        self.assertEqual(json.loads(data["payer_keys"]),
                         ["east dunbartonshire council", "gb-fts-98"])
        self.assertIsNone(data["quote_deadline_at"])
        origin = data["origin"]
        self.assertEqual(origin["gate"]["status"], "pass")
        self.assertEqual(origin["gate"]["evidence_refs"][0]["release_id"], "112624-2026")
        self.assertEqual(origin["model_status"], "modelled")
        self.assertEqual(origin["ocid"], "ocds-h6vhtk-07c5d0")

    def test_open_allows_candidate_missing_supplier_quote(self):
        task = self.a_task("sim-missing-freight-c")
        origin = self.show(task)["origin"]
        self.assertEqual(origin["model_status"], "pending_inputs")
        self.assertEqual(origin["model_missing"], ["freight_per_unit"])

    def test_open_refuses_gate_blocked_candidates(self):
        code, out, err = self.open("sim-expired-high-margin-d")
        self.assert_refused(code, err, "reject", "不能创建商业验证任务")
        code, out, err = self.open("sim-verify-scope-e")
        self.assert_refused(code, err, "verify", "不能创建商业验证任务")
        code, out, err = self.open("no-such-candidate")
        self.assert_refused(code, err, "不在输入文件")
        code, out, err = self.open("sim-creator-forbidden-c", config=B_CONFIG)
        self.assert_refused(code, err, "blocked")
        code, out, err = self.open("sim-creator-unknown-d", config=B_CONFIG)
        self.assert_refused(code, err, "verify")
        code, out, err = self.open("sim-creator-no-signal-f", config=B_CONFIG)
        self.assert_refused(code, err, "没有需求证据")
        # 被拒绝的打开不建表、不落任何行
        self.assertEqual(self.no_validation_tables(self.db_a), [])
        self.assertEqual(self.no_validation_tables(self.db_b), [])

    def test_open_refuses_candidate_below_coarse_threshold(self):
        raw = json.loads(Path(A_CONFIG).read_text(encoding="utf-8"))
        raw["ranking"]["coarse_pass_min"] = 0.99
        path = self.tmp / "strict.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        code, out, err = self.open("sim-road-marking-a", config=str(path), db=self.db_a)
        self.assert_refused(code, err, "未过粗排")

    def test_open_is_idempotent_until_closed(self):
        first = self.a_task()
        code, out, err = self.open("sim-road-marking-a")
        self.assertEqual(code, 0, msg=err)
        self.assertIn(f"已有未关闭任务 #{first}", out)
        self.assertIn("未重复创建", out)
        self.assertEqual(self.rows(self.db_a, "SELECT COUNT(*) FROM validation_tasks")[0][0], 1)
        self.record(first, fixture("a1-confirm"))
        self.record(first, fixture("a1-quote"))
        code, out, err = self.record(first, fixture("a1-advance"))
        self.assertEqual(code, 0, msg=err)
        # 办结后再 open 不暗建新任务
        code, out, err = self.open("sim-road-marking-a")
        self.assert_refused(code, err, "已有办结任务 #", "买家愿推进", "不重复创建")
        self.assertEqual(self.rows(self.db_a, "SELECT COUNT(*) FROM validation_tasks")[0][0], 1)

    def test_open_validates_due_and_owner(self):
        code, out, err = self.open("sim-road-marking-a", due=OPEN)
        self.assert_refused(code, err, "必须晚于打开时点")
        code, out, err = self.open("sim-road-marking-a", due="2026-12-20")
        self.assert_refused(code, err, "带时区")
        code, out, err = self.open("sim-road-marking-a", owner="   ")
        self.assert_refused(code, err, "不能为空")
        code, out, err = self.open("sim-road-marking-a", at="not-a-time")
        self.assert_refused(code, err, "ISO 8601")

    def test_b_branch_follows_m2_stage(self):
        demo = self.open_id("sim-creator-a", config=B_CONFIG)
        inquiry = self.open_id("sim-creator-b", config=B_CONFIG)
        self.assertEqual((self.show(demo, config=B_CONFIG)["kind"],
                          self.show(inquiry, config=B_CONFIG)["kind"]), ("demo", "inquiry"))
        origin = self.show(demo, config=B_CONFIG)["origin"]
        self.assertEqual(origin["gate"]["evidence_ref"], "sim-auth-sim-creator-a")
        self.assertIn("Demo", origin["next_step"])

    # ---- 状态推导：未确认 / 已确认 / 仅报价 / 愿推进 / 拒绝 / 超时 ----

    def test_a_inquiry_confirm_quote_then_advance(self):
        task = self.a_task()
        self.assertEqual(self.state(task)["state"], "unconfirmed")
        self.assertEqual(self.state(task)["quote_deadline_at"], None)
        self.record(task, fixture("a1-confirm"))
        state = self.state(task)
        self.assertEqual(state["state"], "confirmed_awaiting_quote")
        self.assertEqual(state["quote_deadline_at"], "2026-12-15T09:00:00Z")
        code, out, err = self.record(task, fixture("a1-quote"))
        self.assertEqual(code, 0, msg=err)
        state = self.state(task)
        self.assertEqual(state["state"], "quoted_only")
        self.assertEqual((state["quote_count"], state["valid_quote_count"]), (1, 1))
        self.assertTrue(state["quotes"][0]["on_time"])
        self.assertIsNone(state["advancement"])  # 报价不自动推进
        self.assertIsNone(self.show(task)["closed_at"])
        code, out, err = self.record(task, fixture("a1-advance"))
        self.assertEqual(code, 0, msg=err)
        data = self.show(task)
        self.assertEqual((data["status"], data["outcome"]), ("closed", "advanced"))
        self.assertEqual(data["closing_event_id"], "a1-advance")
        self.assertEqual(data["state"]["state"], "advanced")
        self.assertTrue(data["state"]["advancement_on_time"])
        self.assertEqual(data["state"]["advancement"]["action"], "sample")

    def test_short_quote_is_insufficient_and_never_becomes_valid(self):
        task = self.confirmed_task("a2-confirm", "sim-development-partner-b", event_id="c2")
        self.record(task, dict(fixture("a2-quote-short"), event_id="q2"))
        state = self.state(task)
        self.assertEqual(state["state"], "confirmed_no_valid_quote")
        self.assertEqual((state["quote_count"], state["valid_quote_count"]), (1, 0))
        self.assertIn("数量与已确认数量 150 不符", state["quotes"][0]["gaps"][0])
        code, out, err = self.record(task, self.advance("adv", "q2", organization=OTHER_BUYER_B))
        self.assert_refused(code, err, "不是有效报价", "数量与已确认数量 150 不符")
        code, out, err = self.record(task, dict(fixture("a2-reject"), event_id="r2"))
        self.assertEqual(code, 0, msg=err)
        self.assertEqual((self.show(task)["outcome"], self.state(task)["state"]), ("rejected", "rejected"))

    def test_quote_only_then_timeout(self):
        task = self.confirmed_task("a3-confirm", "sim-missing-freight-c", event_id="c3")
        self.record(task, dict(fixture("a3-quote"), event_id="q3"))
        self.assertEqual(self.state(task)["state"], "quoted_only")
        code, out, err = self.record(task, dict(fixture("a3-expire"), event_id="early", at="2026-12-19T12:00:00Z"))
        self.assert_refused(code, err, "尚未到期")
        code, out, err = self.record(task, fixture("a3-expire"))
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(self.show(task)["outcome"], "expired")
        # 超时后报价仍在，但没有推进
        state = self.state(task)
        self.assertEqual(state["valid_quote_count"], 1)
        self.assertIsNone(state["advancement"])

    def test_b_demo_fan_interest_is_not_confirmation_and_demo_is_openable(self):
        task = self.open_id("sim-creator-a", config=B_CONFIG)
        code, out, err = self.record(task, fixture("b1-fan-reply"), config=B_CONFIG)
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(self.state(task, B_CONFIG)["state"], "unconfirmed")
        code, out, err = self.record(task, fixture("b1-demo"), config=B_CONFIG)
        self.assertEqual(code, 0, msg=err)
        demo = self.state(task, B_CONFIG)["demo"]
        self.assertTrue(demo["openable"])
        self.assertEqual(demo["file_sha256"], hashlib.sha256(
            (FIX / "demo-sim-creator-a.md").read_bytes()).hexdigest())
        self.assertIn("模拟验收夹具", demo["content"])
        argv = ["validation", "show", "--config", B_CONFIG, "--db", self.db_b, "--task", str(task),
                "--at", "2026-12-26T00:00:00Z", "--open-demo"]
        code, out, err = cli_output(*argv)
        self.assertEqual(code, 0, msg=err)
        self.assertIn("===== Demo 文件", out)
        self.assertIn("模拟验收夹具", out)
        self.record(task, fixture("b1-expire"), config=B_CONFIG)
        self.assertEqual(self.show(task, config=B_CONFIG)["outcome"], "expired")

    def test_b_inquiry_reuses_same_flow(self):
        task = self.open_id("sim-creator-b", config=B_CONFIG)
        for name in ("b2-confirm", "b2-quote", "b2-advance"):
            code, out, err = self.record(task, fixture(name), config=B_CONFIG)
            self.assertEqual(code, 0, msg=f"{name}: {err}")
        self.assertEqual(self.show(task, config=B_CONFIG)["outcome"], "advanced")

    # ---- 记录事件：角色、买家、报价引用、时序 ----

    def test_wrong_role_cannot_confirm_advance_or_reject(self):
        task = self.a_task()
        code, out, err = self.record(task, dict(fixture("a1-confirm"), event_id="x", role="audience"))
        self.assert_refused(code, err, "须由买家或采购负责人", "reply")
        code, out, err = self.record(task, dict(fixture("a1-confirm"), event_id="x", role="supplier"))
        self.assert_refused(code, err, "须由买家或采购负责人")
        code, out, err = self.record(task, dict(fixture("a1-quote"), event_id="x", role="buyer"))
        self.assert_refused(code, err, "供应商报价须由供应商提供或运营录入")
        code, out, err = self.record(task, dict(fixture("a3-expire"), event_id="x", role="buyer"))
        self.assert_refused(code, err, "须由运营记录")
        self.assertEqual(self.rows(self.db_a, "SELECT COUNT(*) FROM validation_events")[0][0], 0)

    def test_data_class_must_match_task(self):
        task = self.a_task()
        code, out, err = self.record(task, dict(fixture("a1-confirm"), event_id="x", data_class="operational"))
        self.assert_refused(code, err, "模拟与运营数据不得混用")
        code, out, err = self.record(task, dict(fixture("a1-confirm"), event_id="x", data_class=None))
        self.assert_refused(code, err, "必须显式为")

    def test_advance_requires_confirmation_same_buyer_valid_quote_and_order(self):
        task = self.a_task()
        code, out, err = self.record(task, self.quote("q1"))
        self.assertEqual(code, 0, msg=err)
        code, out, err = self.record(task, self.advance("adv", "q1"))
        self.assert_refused(code, err, "尚无买家确认")
        self.record(task, fixture("a1-confirm"))
        code, out, err = self.record(task, self.advance("adv", "q-other"))
        self.assert_refused(code, err, "不是任务 #", "内的报价事件")
        code, out, err = self.record(task, self.advance("adv", "a1-confirm"))
        self.assert_refused(code, err, "内的报价事件")
        code, out, err = self.record(task, self.advance("adv", "q1", organization=OTHER_BUYER))
        self.assert_refused(code, err, "身份", "不符")
        # 付款方的另一种写法（buyer.id）过了付款方核对，但与确认方不是同一写法 → 买家不一致
        code, out, err = self.record(task, self.advance("adv", "q1", organization="GB-FTS-98"))
        self.assert_refused(code, err, "买家不一致")
        for at, fragment in (("2026-12-13T09:00:00Z", "早于买家确认"),
                             ("2026-12-12T10:00:00Z", "或报价")):
            code, out, err = self.record(task, self.advance("adv", "q1", at=at))
            self.assert_refused(code, err, "时序错误", fragment)
        self.assertEqual(self.show(task)["status"], "open")
        self.assertEqual(self.rows(self.db_a, "SELECT COUNT(*) FROM validation_events")[0][0], 2)
        # 去空白、不区分大小写视为同一付款方
        code, out, err = self.record(
            task, self.advance("adv-ok", "q1", organization="  east   DUNBARTONSHIRE council "))
        self.assertEqual(code, 0, msg=err)

    def test_advance_refused_on_invalid_quotes(self):
        task = self.confirmed_task()
        variants = {
            "spec": (self.quote("v-spec", spec="其他规格"), "规格与买家确认不符"),
            "qty": (self.quote("v-qty", quantity=199), "数量与已确认数量 200 不符"),
            "qty-larger": (self.quote("v-more", quantity=250), "数量与已确认数量 200 不符"),
            "range": ({**{k: v for k, v in self.quote("v-range").items() if k != "quantity"},
                       "quantity_low": 100, "quantity_high": 199}, "数量与已确认数量 200 不符"),
            "terms": ({k: v for k, v in self.quote("v-terms").items() if k != "delivery_terms"}, "缺交付条款"),
            "currency": ({k: v for k, v in self.quote("v-cur").items() if k != "currency"}, "缺币种"),
            "price": ({k: v for k, v in self.quote("v-price").items() if k != "unit_price"}, "缺价格"),
            "none": ({"event_id": "v-none", "type": "quote", "at": "2026-12-13T10:00:00Z",
                      "by": "模拟供应商甲", "role": "supplier", "supplier": "模拟供应商甲",
                      "spec": SPEC_A, "evidence_ref": "e"}, "数量与已确认数量 200 不符"),
            "early": (self.quote("v-early", at="2026-12-12T08:00:00Z"), "早于买家确认时刻"),
        }
        for label, (event, gap) in variants.items():
            with self.subTest(label=label):
                event.setdefault("data_class", "simulated")
                code, out, err = self.record(task, event)
                self.assertEqual(code, 0, msg=err)
                code, out, err = self.record(task, self.advance(f"adv-{label}", event["event_id"]))
                self.assert_refused(code, err, "不是有效报价", gap)
        state = self.state(task)
        self.assertEqual((state["quote_count"], state["valid_quote_count"]), (9, 0))
        # 明确给出能覆盖确认量的范围才是有效报价
        code, out, err = self.record(task, {**{k: v for k, v in self.quote("v-ok-range").items()
                                               if k != "quantity"},
                                           "quantity_low": 150, "quantity_high": 250})
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(self.state(task)["valid_quote_count"], 1)
        self.assertEqual(state["state"], "confirmed_no_valid_quote")
        self.assertEqual(self.show(task)["outcome"], "pending")

    def test_quote_validity_is_independent_of_record_order(self):
        task = self.a_task()
        self.record(task, self.quote("q1"))
        self.record(task, fixture("a1-confirm"))
        state = self.state(task)
        self.assertEqual((state["state"], state["valid_quote_count"]), ("quoted_only", 1))

    def test_late_quote_and_late_advance_are_listed_separately(self):
        task = self.confirmed_task()
        self.record(task, self.quote("late-q", at="2026-12-16T10:00:00Z"))
        self.assertEqual(self.state(task)["quotes"][0], dict(self.state(task)["quotes"][0], on_time=False))
        code, out, err = self.record(task, self.advance("late-adv", "late-q", at="2026-12-17T10:00:00Z"))
        self.assertEqual(code, 0, msg=err)
        self.assertFalse(self.state(task)["advancement_on_time"])
        # 报价按时、推进超期
        task2 = self.confirmed_task("a2-confirm", "sim-development-partner-b", event_id="c9")
        self.record(task2, dict(self.quote("q9", spec="定制开发合作，150 台控制模块", quantity=150),
                                event_id="q9"))
        self.record(task2, self.advance("a9", "q9", organization=OTHER_BUYER_B, at="2026-12-16T10:00:00Z"))
        state = self.state(task2)
        self.assertTrue(state["quotes"][0]["on_time"])
        self.assertFalse(state["advancement_on_time"])

    # ---- 重复、冲突、关闭后 ----

    def test_duplicate_event_retry_is_idempotent_and_conflict_refused(self):
        task = self.confirmed_task()
        code, out, err = self.record(task, self.quote("q1"))
        self.assertEqual(code, 0, msg=err)
        code, out, err = self.record(task, self.quote("q1"))
        self.assertEqual(code, 0, msg=err)
        self.assertIn("重复事件", out)
        self.assertIn("忽略", out)
        self.assertEqual(self.rows(self.db_a, "SELECT COUNT(*) FROM validation_events")[0][0], 2)
        code, out, err = self.record(task, self.quote("q1", unit_price=29.0))
        self.assert_refused(code, err, "已存在且内容不同")
        other = self.confirmed_task("a3-confirm", "sim-missing-freight-c", event_id="c3")
        code, out, err = self.record(other, self.quote("q1"))
        self.assert_refused(code, err, "属于任务 #")
        code, out, err = self.record(task, dict(fixture("a1-confirm"), event_id="again"))
        self.assert_refused(code, err, "不能重复确认")
        self.assertEqual(self.rows(self.db_a, "SELECT COUNT(*) FROM validation_events")[0][0], 3)

    def test_closed_task_only_accepts_reply(self):
        task = self.confirmed_task()
        self.record(task, fixture("a1-quote"))
        self.record(task, fixture("a1-advance"))
        code, out, err = self.record(task, self.quote("after"))
        self.assert_refused(code, err, "已关闭", "买家愿推进")
        code, out, err = self.record(task, dict(fixture("a1-confirm"), event_id="after-c"))
        self.assert_refused(code, err, "已关闭")
        code, out, err = self.record(task, fixture("a3-expire"))
        self.assert_refused(code, err, "已关闭")
        reply = {"event_id": "late-reply", "data_class": "simulated", "type": "reply",
                 "at": "2026-12-20T10:00:00Z", "by": "模拟采购负责人甲", "role": "buyer",
                 "evidence_ref": "late"}
        code, out, err = self.record(task, reply)
        self.assertEqual(code, 0, msg=err)
        data = self.show(task)
        self.assertEqual((data["status"], data["outcome"], data["closing_event_id"]),
                         ("closed", "advanced", "a1-advance"))

    def test_database_refuses_second_confirmation_and_record_keeps_tables_absent(self):
        task = self.confirmed_task()
        conn = sqlite3.connect(self.db_a)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO validation_events (event_id, task_id, type, occurred_at, recorded_at,"
                " data_class, payload) VALUES ('dup', ?, 'buyer_confirmation', ?, ?, 'simulated', '{}')",
                (task, OPEN, OPEN),
            )
        conn.close()
        self.assertEqual(self.rows(self.db_a, "SELECT COUNT(*) FROM validation_events")[0][0], 1)
        # 任务不存在：事务回滚，不在库里留下空表
        db = str(self.tmp / "none.sqlite")
        cli_output("run", "--config", A_CONFIG, "--db", db, "--observed-at", "2026-11-30T03:00:00Z")
        code, out, err = cli_output("validation", "record", "--config", A_CONFIG, "--db", db,
                                    "--task", "1", "--file", str(FIX / "a1-confirm.json"))
        self.assert_refused(code, err, "不存在")
        self.assertEqual(self.no_validation_tables(db), [])

    # ---- 审查轮次 1：付款方身份、去重键、时限冻结、早于建任务的 RFQ、双连接竞态 ----

    def test_payer_identity_required_for_confirmation_and_pre_confirmation_reject(self):
        task = self.a_task()
        code, out, err = self.record(task, dict(fixture("a1-confirm"), event_id="x", organization="某无关公司"))
        self.assert_refused(code, err, "身份", "不符", "不能记录买家确认")
        code, out, err = self.record(task, dict(fixture("a2-reject"), event_id="x"))
        self.assert_refused(code, err, "身份", "不符", "不能记录买家拒绝")
        self.assertEqual(self.rows(self.db_a, "SELECT COUNT(*) FROM validation_events")[0][0], 0)
        # B：博主身份取输入文件的 handle / creator_id
        task_b = self.open_id("sim-creator-b", config=B_CONFIG)
        data = self.show(task_b, config=B_CONFIG)
        self.assertEqual(json.loads(data["scope_key"]),
                         ["creator", "sim-platform", "sim-cr-002", "sim-creator-b"])
        self.assertEqual(json.loads(data["payer_keys"]), ["@sim_creator_b", "sim-cr-002"])
        code, out, err = self.record(task_b, dict(fixture("b2-confirm"), event_id="x",
                                                   organization="@sim_creator_a"), config=B_CONFIG)
        self.assert_refused(code, err, "身份", "不符")
        code, out, err = self.record(task_b, dict(fixture("b2-confirm"), event_id="x",
                                                   organization="sim-cr-002"), config=B_CONFIG)
        self.assertEqual(code, 0, msg=err)

    def test_no_payer_identity_refuses_open_and_unknown_ocid_is_clean(self):
        conn = sqlite3.connect(self.db_a, isolation_level=None)
        conn.row_factory = sqlite3.Row
        with self.assertRaisesRegex(validation.ValidationError, "没有可核对的付款方/博主身份"):
            validation.open_task(
                conn, entry={"candidate_id": "x"}, kind="inquiry", source="find_tender",
                data_class="simulated", scope_key="ocids-x", payer_keys=[], quote_deadline_hours=72, model_id="m", rule_id="r",
                rule_version="1", config_path="c", config_version="v", inputs_path="i",
                inputs_sha256="s", evaluated_at=OPEN, opened_at=OPEN, due_at=DUE, owner="o",
                question="q", demand_quantity=1, origin={},
            )
        conn.close()
        # 候选声明的 OCID 不在池内：门禁拒绝，exit 2，无 traceback
        raw = json.loads((ROOT / "fixtures/m2/simulated-procurement-base.json").read_text(encoding="utf-8"))
        raw["candidates"][0]["ocid"] = "ocds-not-in-pool"
        path = self.tmp / "unknown.json"
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        code, out, err = self.open("sim-road-marking-a", inputs=str(path))
        self.assert_refused(code, err, "未通过筛选门禁", "unknown_ocid")

    def test_dedup_key_isolates_data_class_and_candidate_scope_not_candidate_id(self):
        raw = json.loads((ROOT / "fixtures/m2/simulated-procurement-base.json").read_text(encoding="utf-8"))
        first = raw["candidates"][0]
        path = self.tmp / "variant.json"
        task = self.open_id("sim-road-marking-a")
        # 改名候选 ID（同 OCID/轮次/标段）仍是同一候选范围 → 不新建
        path.write_text(json.dumps(dict(raw, candidates=[dict(first, candidate_id="renamed-a")]),
                                   ensure_ascii=False), encoding="utf-8")
        code, out, err = self.open("renamed-a", inputs=str(path))
        self.assertEqual(code, 0, msg=err)
        self.assertIn(f"已有未关闭任务 #{task}", out)
        # 另一轮次是另一个候选范围：该轮次无入池证据，被 M2 门禁拦下，而不是被去重键合并
        path.write_text(json.dumps(dict(raw, candidates=[dict(first, candidate_id="other-round",
                                                              round_id="EDC/2026/4494")]),
                                   ensure_ascii=False), encoding="utf-8")
        code, out, err = self.open("other-round", inputs=str(path))
        self.assert_refused(code, err, "未通过筛选门禁")
        # 运营数据与模拟数据互不去重
        path.write_text(json.dumps(dict(raw, data_class="operational",
                                        candidates=[dict(first, candidate_id="op-a")]),
                                   ensure_ascii=False), encoding="utf-8")
        code, out, err = self.open("op-a", inputs=str(path))
        self.assertEqual(code, 0, msg=err)
        self.assertIn("已新建", out)
        self.assertEqual(self.rows(self.db_a, "SELECT DISTINCT data_class FROM validation_tasks"),
                         [("simulated",), ("operational",)])
        self.assertEqual(len({row[0] for row in self.rows(
            self.db_a, "SELECT scope_key FROM validation_tasks")}), 1)  # 同一范围，两种数据性质
        code, out, err = self.record(task, dict(fixture("a1-confirm"), event_id="op", data_class="operational"))
        self.assert_refused(code, err, "不得混用")

    def test_quote_deadline_uses_hours_saved_at_open_not_config_at_confirm(self):
        raw = json.loads(Path(A_CONFIG).read_text(encoding="utf-8"))
        raw["validation"]["quote_deadline_hours"] = 24
        h24 = self.tmp / "h24.json"
        h24.write_text(json.dumps(raw), encoding="utf-8")
        # 建 72 小时任务 → 用 24 小时的另一份配置确认：仍按 72
        task = self.a_task()
        code, out, err = cli_output("validation", "record", "--config", str(h24), "--db", self.db_a,
                                    "--task", str(task), "--file", str(FIX / "a1-confirm.json"))
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(self.show(task)["quote_deadline_at"], "2026-12-15T09:00:00Z")
        # 反过来：建 24 小时任务 → 用 72 小时的配置确认：按 24
        task2 = self.open_id("sim-development-partner-b", config=str(h24), db=self.db_a)
        code, out, err = cli_output("validation", "record", "--config", A_CONFIG, "--db", self.db_a,
                                    "--task", str(task2), "--file", str(FIX / "a2-confirm.json"))
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(self.show(task2)["quote_deadline_at"], "2026-12-13T08:00:00Z")
        # 任务未确认前列出时不抛错，时限为空
        task3 = self.a_task("sim-missing-freight-c")
        self.assertIsNone(self.state(task3)["quote_deadline_at"])

    def test_b_same_creator_two_demands_get_separate_tasks(self):
        raw = json.loads((ROOT / "fixtures/m2/simulated-creator-base.json").read_text(encoding="utf-8"))
        mug = raw["candidates"][1]                       # sim-creator-b：博主已确认，走询价
        mat = dict(mug, candidate_id="sim-creator-b-yoga-mat")  # 同一博主的另一项需求（瑜伽垫）
        path = self.tmp / "two-demands.json"
        path.write_text(json.dumps(dict(raw, candidates=[mug, mat]), ensure_ascii=False), encoding="utf-8")
        first = self.open_id("sim-creator-b", config=B_CONFIG, inputs=str(path))
        code, out, err = self.open("sim-creator-b-yoga-mat", config=B_CONFIG, inputs=str(path))
        self.assertEqual(code, 0, msg=err)
        self.assertIn("已新建", out)
        code, out, err = self.open("sim-creator-b-yoga-mat", config=B_CONFIG, inputs=str(path))
        self.assertIn("已有未关闭任务 #", out)
        second = self.open_id("sim-creator-b-yoga-mat", config=B_CONFIG, inputs=str(path))
        self.assertIn(f"已有未关闭任务 #{second}", out)
        # 第一个办结后，第二个仍可打开；第一个再 open 被拒且提示不含产品外依赖
        for name in ("b2-confirm", "b2-quote", "b2-advance"):
            code, out, err = self.record(first, fixture(name), config=B_CONFIG)
            self.assertEqual(code, 0, msg=err)
        code, out, err = self.open("sim-creator-b", config=B_CONFIG, inputs=str(path))
        self.assert_refused(code, err, "已有办结任务", "不重复创建")
        self.assertNotIn("Codex", err)
        code, out, err = self.open("sim-creator-b-yoga-mat", config=B_CONFIG, inputs=str(path))
        self.assertEqual(code, 0, msg=err)
        self.assertIn(f"已有未关闭任务 #{second}", out)
        # 范围键是逐项转义的 JSON 数组：值里含引号或分隔符也不会撞键
        self.assertNotEqual(validation.scope_key("creator", "p", 'a"b', "c"),
                            validation.scope_key("creator", "p", "a", 'b"c'))

    def test_original_rfq_may_precede_task_creation_and_times_compare_as_utc(self):
        task = self.open_id("sim-road-marking-a", at="2026-12-11T12:00:00Z")
        code, out, err = self.record(task, dict(fixture("a1-confirm"), event_id="rfq",
                                                at="2026-11-27T14:00:00Z", evidence_ref="112624-2026"))
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(self.state(task)["quote_deadline_at"], "2026-11-30T14:00:00Z")
        # 带 +01:00 偏移与毫秒的时刻文本长度不同，也按时间比较
        code, out, err = self.record(task, self.quote("q-ms", at="2026-11-28T10:00:00.500000Z"))
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(self.state(task)["valid_quote_count"], 1)
        code, out, err = self.record(task, self.advance("adv", "q-ms", at="2026-11-29T12:30:00+01:00"))
        self.assertEqual(code, 0, msg=err)
        self.assertTrue(self.state(task)["advancement_on_time"])

    def test_larger_fixed_quantity_quote_is_not_valid(self):
        task = self.confirmed_task()
        self.record(task, self.quote("big", quantity=400))
        state = self.state(task)
        self.assertEqual(state["state"], "confirmed_no_valid_quote")
        code, out, err = self.record(task, self.advance("adv", "big"))
        self.assert_refused(code, err, "数量与已确认数量 200 不符")

    def test_two_connections_cannot_double_confirm_or_double_close(self):
        task = self.a_task()
        conn1 = sqlite3.connect(self.db_a, timeout=0.05, isolation_level=None)
        conn2 = sqlite3.connect(self.db_a, timeout=0.05, isolation_level=None)
        for conn in (conn1, conn2):
            conn.row_factory = sqlite3.Row
        confirm = dict(fixture("a1-confirm"))
        try:
            conn1.execute("BEGIN IMMEDIATE")  # 连接 1 正在写（等价于另一进程的记录事务）
            with self.assertRaises(sqlite3.OperationalError):
                validation.record_event(conn2, task_id=task, event=dict(confirm, event_id="x"),
                                        recorded_at=OPEN)
            conn1.rollback()
            self.assertEqual(validation.record_event(
                conn1, task_id=task, event=dict(confirm, event_id="x"),
                recorded_at=OPEN)["action"], "recorded")
            # 连接 2 在拿到写锁后才读到连接 1 已提交的确认
            with self.assertRaisesRegex(validation.ValidationError, "已有买家确认事件"):
                validation.record_event(conn2, task_id=task, event=dict(confirm, event_id="y"),
                                        recorded_at=OPEN)
            withdraw = dict(confirm, event_id="z", type="withdraw", role="operator", reason="放弃")
            withdraw.pop("organization"); withdraw.pop("spec"); withdraw.pop("quantity")
            validation.record_event(conn1, task_id=task, event=withdraw,
                                    recorded_at=OPEN)
            with self.assertRaisesRegex(validation.ValidationError, "已关闭"):
                validation.record_event(conn2, task_id=task, event=dict(fixture("a3-expire"), event_id="w"),
                                        recorded_at=OPEN)
        finally:
            conn1.close()
            conn2.close()
        self.assertEqual(self.rows(self.db_a, "SELECT status, outcome FROM validation_tasks"),
                         [("closed", "withdrawn")])
        self.assertEqual(self.rows(self.db_a, "SELECT COUNT(*) FROM validation_events")[0][0], 2)
        # 建任务同样：连接 1 持写锁时连接 2 拿不到锁，而不是读到“无任务”后去建
        entry = {"candidate_id": "sim-road-marking-a"}

        def open_with(conn):
            return validation.open_task(
                conn, entry=entry, kind="inquiry", source="find_tender", data_class="simulated",
                scope_key="ocds=x", payer_keys=["k"], quote_deadline_hours=72, model_id="m", rule_id="r", rule_version="1",
                config_path="c", config_version="v", inputs_path="i", inputs_sha256="s",
                evaluated_at=OPEN, opened_at=OPEN, due_at=DUE, owner="o", question="q",
                demand_quantity=1, origin={},
            )

        conn1 = sqlite3.connect(self.db_a, isolation_level=None)
        conn2 = sqlite3.connect(self.db_a, timeout=0.05, isolation_level=None)
        for conn in (conn1, conn2):
            conn.row_factory = sqlite3.Row
        try:
            conn1.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError):
                open_with(conn2)
            conn1.rollback()
            self.assertTrue(open_with(conn1)[1])
            self.assertFalse(open_with(conn2)[1])
        finally:
            conn1.close()
            conn2.close()

    def test_concurrent_cli_opens_create_one_task(self):
        db = str(self.tmp / "race.sqlite")
        shutil.copy(self.db_a, db)  # 带入池证据的库，四个进程同时建任务
        args = ["validation", "open", "--config", A_CONFIG, "--db", db, "--candidate",
                "sim-development-partner-b", "--owner", "o", "--question", "q", "--due", DUE, "--at", OPEN]
        procs = [subprocess.Popen([sys.executable, "-m", "pigsy_scout", *args], cwd=ROOT,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for _ in range(4)]
        outs = [proc.communicate() for proc in procs]
        for (out, err), proc in zip(outs, procs):
            self.assertEqual(proc.returncode, 0, msg=err)
            self.assertNotIn("Traceback", err)
        self.assertEqual(sum("已新建" in out for out, _ in outs), 1)
        self.assertEqual(sum("已有未关闭任务" in out for out, _ in outs), 3)
        self.assertEqual(self.rows(db, "SELECT COUNT(*) FROM validation_tasks")[0][0], 1)

    # ---- 审查轮次 2：MOQ、有效期、回执绑定报价 ----

    def test_moq_above_confirmed_quantity_blocks_advance(self):
        task = self.confirmed_task()
        for event_id, moq, valid in (("m-eq", 200, True), ("m-low", 100, True), ("m-high", 400, False),
                                     ("m-range", 201, False)):
            code, out, err = self.record(task, self.quote(event_id, moq=moq))
            self.assertEqual(code, 0, msg=err)
        quotes = {q["event_id"]: q for q in self.state(task)["quotes"]}
        self.assertEqual([q["valid"] for q in quotes.values()], [True, True, False, False])
        self.assertIn("起订量 MOQ 400 高于已确认数量 200", quotes["m-high"]["gaps"])
        code, out, err = self.record(task, self.advance("adv", "m-high"))
        self.assert_refused(code, err, "起订量 MOQ 400 高于已确认数量 200", "不能据此推进")
        # 原报价与理由保留在任务里，不被删除或改写
        self.assertEqual(self.rows(self.db_a, "SELECT COUNT(*) FROM validation_events")[0][0], 5)
        code, out, err = self.record(task, self.advance("adv", "m-eq"))
        self.assertEqual(code, 0, msg=err)

    def test_valid_until_requires_timezone_order_and_must_not_expire_before_advance(self):
        task = self.confirmed_task()
        code, out, err = self.record(task, self.quote("v1", valid_until="2026-12-14T10:00:00"))
        self.assert_refused(code, err, "valid_until", "带时区")
        code, out, err = self.record(task, self.quote("v2", valid_until="2026-12-13T10:00:00Z"))
        self.assert_refused(code, err, "valid_until", "必须晚于报价时刻")
        code, out, err = self.record(task, self.quote("v3", valid_until="not-a-time"))
        self.assert_refused(code, err, "valid_until")
        # 带偏移的时区被规范成 UTC
        code, out, err = self.record(task, self.quote("v4", valid_until="2026-12-14T12:00:00+01:00"))
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(self.state(task)["quotes"][0]["valid_until"], "2026-12-14T11:00:00Z")
        # 推进时已过期：拒绝并给出理由
        code, out, err = self.record(task, self.advance("adv-late", "v4", at="2026-12-14T11:00:01Z"))
        self.assert_refused(code, err, "已过有效期", "valid_until 2026-12-14T11:00:00Z")
        # 推进在有效期内：成功；之后 show 按推进时刻判定，历史事实不变
        code, out, err = self.record(task, self.advance("adv-ok", "v4", at="2026-12-14T11:00:00Z"))
        self.assertEqual(code, 0, msg=err)
        state = self.state(task)  # 参照时点 2026-12-30，远晚于有效期
        self.assertEqual((state["quotes"][0]["valid"], state["state"]), (True, "advanced"))
        # 未推进的任务：过了有效期后显示为无效（按参照时点）
        task2 = self.confirmed_task("a2-confirm", "sim-development-partner-b", event_id="c-v")
        code, out, err = self.record(task2, dict(self.quote("w1", spec="定制开发合作，150 台控制模块",
                                                            quantity=150, valid_until="2026-12-15T00:00:00Z")))
        self.assertEqual(code, 0, msg=err)
        code, out, err = cli_output("validation", "show", "--config", A_CONFIG, "--db", self.db_a,
                                    "--task", str(task2), "--at", "2026-12-14T00:00:00Z", "--json")
        self.assertTrue(json.loads(out)["state"]["quotes"][0]["valid"])
        state = self.state(task2)
        self.assertFalse(state["quotes"][0]["valid"])
        self.assertIn("已过有效期", state["quotes"][0]["gaps"][0])
        self.assertEqual(state["state"], "confirmed_no_valid_quote")

    def test_receipt_binds_the_quote_of_this_task_when_two_tasks_have_quotes(self):
        task_a = self.confirmed_task(event_id="ca")
        task_b = self.confirmed_task("a3-confirm", "sim-missing-freight-c", event_id="cb")
        self.record(task_a, self.quote("qa", evidence_ref="原报价-A"))
        qb = {k: v for k, v in self.quote("qb", evidence_ref="原报价-B", spec="标准品 CP-63184，300 件").items()
               if k != "quantity"}
        code, out, err = self.record(task_b, dict(qb, quantity_low=300, quantity_high=500))
        self.assertEqual(code, 0, msg=err)
        # 引用另一任务的报价：拒绝
        code, out, err = self.record(task_b, self.advance("adv-x", "qa",
                                                          organization="CARIDFF AND VALE UNIVERSITY HEALTH BOARD"))
        self.assert_refused(code, err, "不是任务 #", "内的报价事件")
        code, out, err = self.record(task_b, self.advance("adv-b", "qb",
                                                          organization="CARIDFF AND VALE UNIVERSITY HEALTH BOARD"))
        self.assertEqual(code, 0, msg=err)
        self.assertIn("绑定报价：qb", out)
        self.assertIn("原报价-B", out)
        self.assertNotIn("qa", out.split("绑定报价")[1].split("\n")[0])
        self.assertEqual(self.show(task_b)["state"]["advancement"]["quote_event_id"], "qb")
        # 报价回执同样绑定本条报价；无效报价回执带理由
        code, out, err = self.record(task_a, self.quote("qa-bad", quantity=1))
        self.assertIn("绑定报价：qa-bad　无效（数量与已确认数量 200 不符", out)

    def test_withdraw_by_operator_closes_task(self):
        task = self.a_task()
        code, out, err = self.record(task, {"event_id": "w", "data_class": "simulated", "type": "withdraw",
                                            "at": OPEN, "by": "张三", "role": "buyer", "reason": "x",
                                            "evidence_ref": "e"})
        self.assert_refused(code, err, "须由运营记录")
        code, out, err = self.record(task, {"event_id": "w", "data_class": "simulated", "type": "withdraw",
                                            "at": OPEN, "by": "张三", "role": "operator", "reason": "优先级低",
                                            "evidence_ref": "e"})
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(self.show(task)["outcome"], "withdrawn")

    # ---- 事件文件结构 ----

    def test_event_file_schema_errors(self):
        task = self.a_task()
        bad_cases = {
            "unknown-field": dict(fixture("a1-confirm"), event_id="x", extra=1),
            "missing-field": {k: v for k, v in fixture("a1-confirm").items() if k != "quantity"},
            "bad-type": dict(fixture("a1-confirm"), event_id="x", type="offer"),
            "naive-time": dict(fixture("a1-confirm"), event_id="x", at="2026-12-12T09:00:00"),
            "nan-quantity": dict(fixture("a1-confirm"), event_id="x", quantity=float("nan")),
            "zero-quantity": dict(fixture("a1-confirm"), event_id="x", quantity=0),
            "both-quantity": dict(fixture("a1-quote"), event_id="x", quantity_low=100, quantity_high=300),
            "half-range": {"quantity_low": 100},
            "reversed-range": {"quantity_low": 300, "quantity_high": 100},
            "bad-action": dict(fixture("a1-advance"), event_id="x", action="pay"),
            "bad-role": dict(fixture("a1-confirm"), event_id="x", role="ceo"),
            "blank-evidence": dict(fixture("a1-confirm"), event_id="x", evidence_ref=" "),
        }
        for label, event in bad_cases.items():
            with self.subTest(label=label):
                code, out, err = self.record(task, event)
                self.assert_refused(code, err)
        path = self.tmp / "not-json.json"
        path.write_text("{", encoding="utf-8")
        code, out, err = cli_output("validation", "record", "--config", A_CONFIG, "--db", self.db_a,
                                    "--task", str(task), "--file", str(path))
        self.assert_refused(code, err, "不是合法 JSON")
        code, out, err = cli_output("validation", "record", "--config", A_CONFIG, "--db", self.db_a,
                                    "--task", str(task), "--file", str(self.tmp / "missing.json"))
        self.assert_refused(code, err, "读不了事件文件")
        code, out, err = cli_output("validation", "record", "--config", A_CONFIG, "--db", self.db_a,
                                    "--task", "99", "--file", str(FIX / "a1-quote.json"))
        self.assert_refused(code, err, "不存在")
        self.assertEqual(self.rows(self.db_a, "SELECT COUNT(*) FROM validation_events")[0][0], 0)

    def test_demo_file_must_exist_and_tampering_is_detected(self):
        task = self.open_id("sim-creator-a", config=B_CONFIG)
        code, out, err = self.record(task, dict(fixture("b1-demo"), event_id="d0", file="nope.md"),
                                     config=B_CONFIG)
        self.assert_refused(code, err, "Demo 文件读不了")
        code, out, err = self.record(task, fixture("b1-demo"), config=B_CONFIG)
        self.assertEqual(code, 0, msg=err)
        code, out, err = self.record(task, fixture("b1-demo"), config=B_CONFIG)  # 同文件重试
        self.assertEqual(code, 0, msg=err)
        self.assertIn("重复事件", out)
        demo = self.tmp / "demo.md"
        demo.write_text("v1", encoding="utf-8")
        event = dict(fixture("b1-demo"), event_id="d1", file=str(demo))
        self.record(task, event, config=B_CONFIG)
        self.record(task, fixture("b1-expire"), config=B_CONFIG)
        demo.write_text("v2 改过", encoding="utf-8")
        state = self.state(task, B_CONFIG)
        self.assertFalse(state["demo"]["openable"])
        self.assertIn("已变更", state["demo"]["problem"])
        argv = ["validation", "show", "--config", B_CONFIG, "--db", self.db_b, "--task", str(task),
                "--open-demo"]
        code, out, err = cli_output(*argv)
        self.assertEqual(code, 1)
        self.assertIn("打不开", err)

    # ---- 持久化：原子性、隔离、只读命令不建表 ----

    CRASH = (
        "import os, sys\n"
        "from pigsy_scout import cli, store\n"
        "class Die:\n"
        "    def __init__(self, c): self._c = c\n"
        "    def __getattr__(self, n): return getattr(self._c, n)\n"
        "    def commit(self): os._exit(70)\n"
        "_connect = store.connect\n"
        "store.connect = lambda path, **kw: Die(_connect(path, **kw))\n"
        "sys.exit(cli.main(sys.argv[1:]))\n"
    )

    def crash(self, *argv) -> int:
        """照常执行命令，但提交前进程直接退出（退出码 70）。"""

        result = subprocess.run([sys.executable, "-c", self.CRASH, *argv], cwd=ROOT,
                                capture_output=True, text=True)
        self.assertNotIn("Traceback", result.stderr)
        return result.returncode

    def test_crash_before_commit_leaves_nothing(self):
        code = self.crash(
            "validation", "open", "--config", A_CONFIG, "--db", self.db_a, "--candidate",
            "sim-road-marking-a", "--owner", "张三", "--question", "q", "--due", DUE, "--at", OPEN,
        )
        self.assertEqual(code, 70)
        self.assertEqual(self.no_validation_tables(self.db_a), [])
        task = self.a_task()
        record = ("validation", "record", "--config", A_CONFIG, "--db", self.db_a, "--task", str(task))
        self.assertEqual(self.crash(*record, "--file", str(FIX / "a1-confirm.json")), 70)
        self.assertEqual(self.rows(self.db_a, "SELECT COUNT(*) FROM validation_events")[0][0], 0)
        self.assertEqual(self.show(task)["outcome"], "pending")
        # 推进事件：事件与关闭任务同一事务，中断后两者都不存在
        self.record(task, fixture("a1-confirm"))
        self.record(task, fixture("a1-quote"))
        self.assertEqual(self.crash(*record, "--file", str(FIX / "a1-advance.json")), 70)
        data = self.show(task)
        self.assertEqual((data["status"], data["outcome"]), ("open", "pending"))
        self.assertEqual(self.rows(self.db_a, "SELECT COUNT(*) FROM validation_events")[0][0], 2)
        # 重试成功且只记一次
        code, out, err = self.record(task, fixture("a1-advance"))
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(self.rows(self.db_a, "SELECT COUNT(*) FROM validation_events")[0][0], 3)

    def test_read_commands_do_not_create_tables_and_pool_commands_still_work(self):
        db = str(self.tmp / "fresh.sqlite")
        code, out, err = cli_output("run", "--config", A_CONFIG, "--db", db, "--observed-at",
                                    "2026-11-30T03:00:00Z")
        self.assertEqual(code, 0, msg=err)
        code, out, err = cli_output("validation", "list", "--config", A_CONFIG, "--db", db, "--json")
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(json.loads(out), [])
        code, out, err = cli_output("validation", "show", "--config", A_CONFIG, "--db", db, "--task", "1")
        self.assertEqual(code, 1)
        self.assertEqual(self.no_validation_tables(db), [])
        task = self.a_task()
        for argv in (("list",), ("show", "ocds-h6vhtk-07c5d0"), ("screen", "--at", OPEN),
                     ("tasks",), ("decisions",), ("rank", "--at", OPEN)):
            with self.subTest(argv=argv):
                code, out, err = cli_output(*argv, "--config", A_CONFIG, "--db", self.db_a)
                self.assertEqual(code, 0, msg=err)
        # M2 的只读门禁结果不因验证任务而改变
        self.assertEqual(self.show(task)["outcome"], "pending")

    def test_json_outputs_and_overdue_flag(self):
        task = self.confirmed_task()
        code, out, err = cli_output("validation", "list", "--config", A_CONFIG, "--db", self.db_a,
                                    "--status", "open", "--at", "2026-12-21T00:00:00Z", "--json")
        self.assertEqual(code, 0, msg=err)
        items = json.loads(out)
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0]["state"]["overdue"])
        code, out, err = cli_output("validation", "list", "--config", A_CONFIG, "--db", self.db_a,
                                    "--status", "closed", "--at", "2026-12-21T00:00:00Z")
        self.assertEqual(code, 0, msg=err)
        self.assertIn("共 0 条", out)
        code, out, err = cli_output("validation", "list", "--config", A_CONFIG, "--db", self.db_a,
                                    "--at", "2026-12-12T00:00:00Z")
        self.assertNotIn("已逾期", out)
        code, out, err = cli_output("validation", "list", "--config", A_CONFIG, "--db", self.db_a,
                                    "--at", "2026-12-21T00:00:00Z")
        self.assertIn("已逾期未关闭", out)
        code, out, err = cli_output("validation", "open", "--config", A_CONFIG, "--db", self.db_a,
                                    "--candidate", "sim-development-partner-b", "--owner", "o", "--question",
                                    "q", "--due", DUE, "--at", OPEN, "--json")
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(json.loads(out)["kind"], "inquiry")

    def test_show_text_report_distinguishes_states(self):
        task = self.confirmed_task()
        self.record(task, fixture("a1-quote"))

        def text():
            code, out, err = cli_output("validation", "show", "--config", A_CONFIG, "--db", self.db_a,
                                        "--task", str(task), "--at", "2026-12-14T00:00:00Z")
            self.assertEqual(code, 0, msg=err)
            return out

        out = text()
        self.assertIn("仅报价（买家未推进）", out)
        self.assertIn("买家推进：否", out)
        self.assertIn("模拟验收夹具", out)
        self.assertIn("有效 1 条", out)
        self.record(task, self.quote("bad", quantity=1))
        out = text()
        self.assertIn("数量与已确认数量 200 不符", out)
        self.assertIn("无效", out)


if __name__ == "__main__":
    unittest.main()
