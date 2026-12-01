"""M3.2 核心指标复算回归与验收测试。

全部数据为临时库中标明 simulated 的构造数据：公告包由真实快照里的一条公告克隆改写（OCID、标题均为“模拟”），
运营输入、买家、供应商与事件均由夹具改出，不对应任何真实往来。每条线索的分子分母都从 CLI 的 JSON 输出核对；
多链与期限规则直接测纯函数 metrics.evaluate（手工清单，不读库）。
"""

import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest

from pigsy_scout import cli, metrics, ocds, store, validation

ROOT = Path(__file__).resolve().parent.parent
A_CONFIG = str(ROOT / "configs/validate-procurement.json")
B_CONFIG = str(ROOT / "configs/validate-creator.json")
FIX = ROOT / "fixtures/m3"
BUYER_A = "East Dunbartonshire Council"  # 模板公告（真实快照 112624-2026）的 buyer.name
POOLED = "2026-11-30T03:00:00Z"
FROM, TO = "2026-11-30T00:00:00Z", "2026-11-30T23:59:59Z"  # 批次入池范围：11-30 当天
OPEN = "2026-12-11T12:00:00Z"
DUE = "2026-12-20T12:00:00Z"
CUTOFF = "2026-12-21T00:00:00Z"
OBS, QH = 336, 72  # 观察期 14 天（→ 2026-12-14T03:00）；批次冻结的报价时限 72h
WINDOW_END = "2026-12-14T03:00:00Z"
CONFIRM_AT = "2026-12-12T09:00:00Z"
DEADLINE = "2026-12-15T09:00:00Z"  # 首次确认 + 72h


def cli_output(*argv):
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = cli.main(list(argv))
    return code, stdout.getvalue(), stderr.getvalue()


def fixture(name: str) -> dict:
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def confirm_event(event_id, at=CONFIRM_AT):
    return dict(fixture("a1-confirm"), event_id=event_id, at=at)


def quote_event(event_id, at, **overrides):
    return dict(fixture("a1-quote"), event_id=event_id, at=at, **overrides)


def advance_event(event_id, at, quote_event_id):
    return dict(fixture("a1-advance"), event_id=event_id, at=at, quote_event_id=quote_event_id)


def reply_event(event_id, at, role="buyer", **extra):
    return {
        "data_class": "simulated", "note": "模拟验收事件", "event_id": event_id, "type": "reply", "at": at,
        "by": f"模拟-{role}", "role": role, "evidence_ref": f"sim-reply-{event_id}", **extra,
    }


class MetricsCase(unittest.TestCase):
    """共用：克隆真实快照里的一条公告做成 n 条 OCID 的模拟包，再经正常 CLI 入池。"""

    ocids = 2

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._dir.name)
        self.db = str(self.tmp / "a.sqlite")
        self.package_path = self.tmp / "package.json"
        self.package_path.write_text(json.dumps(self.sample_package(self.ocids), ensure_ascii=False), encoding="utf-8")
        code, out, err = self.pool(POOLED, package=self.package_path)
        self.assertEqual(code, 0, msg=err)

    def tearDown(self):
        self._dir.cleanup()

    def sample_package(self, n: int) -> dict:
        src = json.loads((ROOT / "fixtures/fts-2026-11-30.json").read_text(encoding="utf-8"))
        template = next(r for r in src["releases"] if r["ocid"] == "ocds-h6vhtk-07c5d0")
        releases = []
        for i in range(1, n + 1):
            release = json.loads(json.dumps(template))
            release["ocid"] = self.ocid(i)
            release["id"] = f"sim-m32-{i}"
            release["tender"]["id"] = release["ocid"]
            release["tender"]["title"] = f"模拟：M3.2 指标样例需求 {i}"
            releases.append(release)
        return dict(src, uri="sim://m3.2-metrics-sample", releases=releases)

    def ocid(self, i: int) -> str:
        return f"ocds-sim-m32-{i:03d}"

    def write_inputs(self, candidates, name="inputs.json", data_class="simulated", lots=None, ids=None) -> str:
        """candidates：候选序号列表（可重复）；lots：{序号: lot_id}，缺省为 *；ids：{序号: candidate_id}。"""

        src = json.loads((ROOT / "fixtures/m2/simulated-procurement-base.json").read_text(encoding="utf-8"))
        template = next(c for c in src["candidates"] if c["candidate_id"] == "sim-road-marking-a")
        lots, ids = lots or {}, ids or {}
        items = [
            dict(json.loads(json.dumps(template)), candidate_id=ids.get(i, f"sim-m32-c{i}"), ocid=self.ocid(i),
                 round_id=self.ocid(i), lot_id=lots.get(i, "*"))  # 模拟包的 tender.id 即 OCID
            for i in candidates
        ]
        path = self.tmp / name
        path.write_text(
            json.dumps(dict(src, data_class=data_class, candidates=items), ensure_ascii=False), encoding="utf-8"
        )
        return str(path)

    def pool(self, observed_at, package=None, db=None):
        argv = ["run", "--config", A_CONFIG, "--db", db or self.db, "--observed-at", observed_at]
        if package:
            argv += ["--input", str(package)]
        return cli_output(*argv)

    def open(self, candidate, inputs, db=None, at=OPEN) -> int:
        code, out, err = cli_output(
            "validation", "open", "--config", A_CONFIG, "--db", db or self.db, "--inputs", inputs,
            "--candidate", candidate, "--owner", "张三", "--question", "指标样例", "--due", DUE, "--at", at,
        )
        self.assertEqual(code, 0, msg=err)
        return int(out.split("任务 #")[1].split("：")[0])

    def record(self, task, event, db=None):
        path = self.tmp / f"event-{event['event_id']}.json"
        path.write_text(json.dumps(event, ensure_ascii=False), encoding="utf-8")
        return self.record_file(task, path, db)

    def record_file(self, task, path, db=None):
        return cli_output(
            "validation", "record", "--config", A_CONFIG, "--db", db or self.db, "--task", str(task),
            "--file", str(path),
        )

    def metrics_argv(self, cutoff=CUTOFF, obs=OBS, qh=QH, data_class="simulated", frm=FROM, to=TO, db=None, extra=()):
        return [
            "metrics", "--config", A_CONFIG, "--db", db or self.db, "--at", cutoff, "--observation-hours", str(obs),
            "--quote-deadline-hours", str(qh), "--pooled-from", frm, "--pooled-to", to, "--data-class", data_class,
            *extra,
        ]

    def metrics(self, *extra, text=False, **params):
        argv = self.metrics_argv(**params, extra=extra)
        code, out, err = cli_output(*(argv if text else argv + ["--json"]))
        self.assertEqual(code, 0, msg=err)
        self.assertNotIn("Traceback", err)
        return out if text else json.loads(out)

    def lead(self, result, i: int, lot="*", rnd=None) -> dict:
        # 整包线索键两段；新证据的标段线索键三段 (OCID, 轮次, 标段)
        key = (json.dumps([self.ocid(i), self.ocid(i) if rnd is None else rnd, lot])
               if lot != "*" else json.dumps([self.ocid(i), lot]))
        return next(r for r in result["leads"] if r["lead_key"] == key)


class AcceptanceSample(MetricsCase):
    """V1-ACCEPTANCE.md 的指标验收样例：100 条线索、联系 10、确认 5、限时有效报价且推进 2。"""

    ocids = 100

    def setUp(self):
        super().setUp()
        self.inputs = self.write_inputs(range(1, 11))
        self.tasks = {i: self.open(f"sim-m32-c{i}", self.inputs) for i in range(1, 11)}
        t = self.tasks
        for i in (1, 2, 3, 4, 5):
            self.record(t[i], confirm_event(f"c{i}"))
        # 1：三条报价（两条有效、一条数量不足）+ 对其中一条推进 → 只计一次成功
        self.record(t[1], quote_event("q1a", "2026-12-13T10:00:00Z"))
        self.record(t[1], quote_event("q1b", "2026-12-13T11:00:00Z", supplier="模拟供应商乙"))
        self.record(t[1], quote_event("q1c", "2026-12-13T12:00:00Z", quantity=50))
        self.record(t[1], advance_event("adv1", "2026-12-14T10:00:00Z", "q1b"))
        # 2：按时有效报价 + 按时推进 → 成功
        self.record(t[2], quote_event("q2", "2026-12-12T12:00:00Z"))
        self.record(t[2], advance_event("adv2", "2026-12-14T10:00:00Z", "q2"))
        # 3：两条按时有效报价，买家没有推进 → 只有报价
        self.record(t[3], quote_event("q3a", "2026-12-12T12:00:00Z"))
        self.record(t[3], quote_event("q3b", "2026-12-14T10:00:00Z"))
        # 4：报价按时，推进在时限之后 → 超期推进（单列）
        self.record(t[4], quote_event("q4", "2026-12-12T12:00:00Z"))
        self.record(t[4], advance_event("adv4", "2026-12-16T10:00:00Z", "q4"))
        # 5：没有报价
        # 6–10：运营确实联系了买家（带 recipient 的外联 reply），买家未确认 → 已联系未确认；11–100：无人跟进
        for i in range(6, 11):
            self.record(t[i], reply_event(f"r{i}", "2026-12-12T09:00:00Z", role="operator", recipient=BUYER_A))

    def test_sample_numbers(self):
        result = self.metrics()
        counts = result["counts"]
        self.assertEqual((counts["leads"], counts["matured"], counts["immatured"]), (100, 100, 0))
        self.assertEqual(result["confirmation"], {"numerator": 5, "denominator": 100, "rate": 0.05})
        self.assertEqual(result["contacted_confirmation"], {"numerator": 5, "denominator": 10, "rate": 0.5})
        self.assertEqual(result["quote"]["numerator"], 2)
        self.assertEqual(result["quote"]["denominator"], 5)
        self.assertEqual(result["quote"]["rate"], 0.4)
        self.assertEqual(result["quote"]["buckets"], {"success": 2, "late_advance": 1, "only_quote": 1, "no_quote": 1})

    def test_sample_detail_explains_every_bucket(self):
        result = self.metrics()
        expected = {1: "success", 2: "success", 3: "only_quote", 4: "late_advance", 5: "no_quote"}
        for i, bucket in expected.items():
            row = self.lead(result, i)
            self.assertEqual((row["confirmed"], row["contacted"]), (True, True), i)
            self.assertEqual((row["quote"]["status"], row["quote"]["bucket"]), ("bucketed", bucket), i)
            self.assertEqual(row["quote"]["quote_deadline_at"], DEADLINE)
        chain = self.lead(result, 1)["quote"]["chains"][0]
        self.assertEqual((chain["quote_event_id"], chain["advance_event_id"]), ("q1b", "adv1"))
        self.assertEqual(self.lead(result, 5)["quote"]["chains"][0]["no_quote_reason"], "none")
        for i in range(6, 11):
            row = self.lead(result, i)
            self.assertEqual((row["contacted"], row["confirmed"]), (True, False), i)
            self.assertIn("买家联系但观察期内未确认", row["reason"])
        for i in range(11, 101):
            row = self.lead(result, i)
            self.assertEqual((row["contacted"], row["confirmed"], row["task_ids"]), (False, False, []), i)
            self.assertIn("无人跟进", row["reason"])
        self.assertEqual(result["by_source"], [{
            "source": "find_tender", "leads": 100, "matured": 100, "confirmed": 5, "contacted": 10,
            "quote_denominator": 5, "success": 2,
        }])
        self.assertEqual((result["batch"]["pooled_from"], result["batch"]["quote_hours"]), (FROM, QH))
        self.assertEqual(result["pooled_range"], {"first": POOLED, "last": POOLED})

    def test_text_report_shows_numerators_denominators_and_basis(self):
        text = self.metrics(text=True)
        for fragment in ("买家需求确认率", "5/100", "已联系确认率", "5/10", "限时有效报价率", "2/5", "超期推进（单列） 1",
                         "只有报价 1", "无有效报价 1", "模拟验收夹具", "批次标识", "无人跟进", "无白名单，整批视为模拟材料"):
            self.assertIn(fragment, text)

    def test_metric_two_is_independent_of_observation_period(self):
        # 截止在观察期末之前（观察期 600h）：指标一无数据；报价期限已满 → 指标二已是 2/5
        early = self.metrics(cutoff=DEADLINE, obs=600)
        self.assertEqual(early["confirmation"], {"numerator": 0, "denominator": 0, "rate": None})
        self.assertIsNone(early["contacted_confirmation"]["rate"])
        self.assertEqual((early["quote"]["numerator"], early["quote"]["denominator"]), (2, 5))
        # 观察期后才确认的需求：不进指标一分子，但期限已满就进指标二
        self.record(self.tasks[6], confirm_event("c6-late", at="2026-12-20T09:00:00Z"))
        result = self.metrics(cutoff="2026-12-25T00:00:00Z")
        self.assertEqual(result["confirmation"]["numerator"], 5)
        row = self.lead(result, 6)
        self.assertEqual((row["confirmed"], row["quote"]["status"], row["quote"]["bucket"]),
                         (False, "bucketed", "no_quote"))
        self.assertEqual((result["quote"]["denominator"], result["contacted_confirmation"]["denominator"]), (6, 10))

    def test_rerun_is_identical_and_late_pool_evidence_does_not_leak(self):
        first = self.metrics(text=True)
        self.assertEqual(first, self.metrics(text=True))
        self.assertEqual(self.metrics(), self.metrics())
        # 同一包再跑一次（更晚的观察时点）：INSERT OR IGNORE 不新增证据，报告不变
        self.assertEqual(self.pool("2026-12-05T00:00:00Z", package=self.package_path)[0], 0)
        self.assertEqual(self.metrics(text=True), first)
        # 截止后才入池的新公告：截止前不可见，不改变已冻结的报告；截止推后才计入
        late = self.sample_package(1)
        late["releases"][0]["id"] = "sim-m32-1-amendment"
        late["releases"][0]["date"] = "2026-12-22T00:00:00Z"
        path = self.tmp / "late.json"
        path.write_text(json.dumps(late, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.pool("2026-12-23T00:00:00Z", package=path)[0], 0)
        self.assertEqual(self.metrics(text=True), first)
        later = self.metrics(cutoff="2026-12-24T00:00:00Z")
        self.assertEqual(self.lead(later, 1)["evidence_count"], 2)
        self.assertEqual(self.lead(later, 1)["first_pooled_at"], POOLED)

    def test_unmatured_leaves_zero_denominators(self):
        text = self.metrics(cutoff="2026-12-13T03:00:00Z", text=True)
        self.assertIn("共 100 条：观察期已满 0、未满 100", text)
        self.assertEqual(text.count("暂无数据"), 3)  # 观察期与报价期限都未满
        self.assertEqual(self.metrics(cutoff="2026-12-13T03:00:00Z")["counts"]["quote_immature"], 5)
        result = self.metrics(cutoff="2026-12-11T00:00:00Z")
        self.assertEqual(result["confirmation"], {"numerator": 0, "denominator": 0, "rate": None})
        self.assertIsNone(result["quote"]["rate"])
        self.assertEqual(result["counts"]["quote_confirmed"], 0)
        # 截止恰好等于观察期末：已满（含端点），全部进入分母
        result = self.metrics(cutoff=WINDOW_END)
        self.assertEqual(result["confirmation"], {"numerator": 5, "denominator": 100, "rate": 0.05})

    def test_tasks_opened_after_cutoff_are_excluded(self):
        result = self.metrics(cutoff=OPEN)  # 截止恰好等于打开时刻：仍算本批
        self.assertEqual(result["counts"]["excluded_tasks_opened_after_cutoff"], 0)
        result = self.metrics(cutoff="2026-12-11T11:59:59Z")
        self.assertEqual(result["counts"]["excluded_tasks_opened_after_cutoff"], 10)
        self.assertEqual(result["counts"]["events_visible"], 0)
        self.assertEqual(result["quote"]["denominator"], 0)

    def test_operational_tasks_are_not_mixed_into_simulated_batch(self):
        before = self.metrics()
        operational = self.write_inputs([1], name="operational.json", data_class="operational")
        task = self.open("sim-m32-c1", operational)
        self.record(task, dict(confirm_event("op-c1"), data_class="operational"))
        self.record(task, dict(quote_event("op-q1", "2026-12-13T10:00:00Z"), data_class="operational"))
        self.record(task, dict(advance_event("op-adv1", "2026-12-14T10:00:00Z", "op-q1"), data_class="operational"))
        after = self.metrics()
        self.assertEqual(after["counts"]["excluded_tasks_other_data_class"], 1)
        for key in ("confirmation", "contacted_confirmation", "quote"):
            self.assertEqual(after[key], before[key])

    def test_inputs_data_class_must_match_batch(self):
        code, out, err = cli_output(*self.metrics_argv(data_class="operational", extra=("--inputs", self.inputs)))
        self.assertEqual(code, 2, msg=err)
        self.assertIn("不得混算", err)

    def test_operational_batch_requires_verified_evidence_list(self):
        operational = self.write_inputs([1], name="operational.json", data_class="operational")
        task = self.open("sim-m32-c1", operational)
        self.record(task, dict(confirm_event("op-c1"), data_class="operational"))
        base = self.metrics_argv(data_class="operational", extra=("--inputs", operational, "--json"))
        code, out, err = cli_output(*base)
        self.assertEqual(code, 2, msg=err)
        self.assertIn("必须提供 --evidence-list", err)
        # 草稿命令（simulated 批次参数）写出白名单；改成 operational 并删减后才是运营批次的依据
        draft = self.tmp / "draft.json"
        code, out, err = cli_output(*self.metrics_argv(extra=("--write-evidence-list", str(draft))))
        self.assertEqual(code, 0, msg=err)
        raw = json.loads(draft.read_text(encoding="utf-8"))
        self.assertEqual((raw["data_class"], len(raw["evidence"])), ("simulated", 100))
        code, out, err = cli_output(*base, "--evidence-list", str(draft))
        self.assertEqual(code, 2, msg=err)
        self.assertIn("不一致", err)
        raw["data_class"] = "operational"
        raw["evidence"] = [e for e in raw["evidence"] if e["ocid"] == self.ocid(1)]  # 白名单：只认这一条
        listed = self.tmp / "listed.json"
        listed.write_text(json.dumps(raw), encoding="utf-8")
        code, out, err = cli_output(*base, "--evidence-list", str(listed))
        self.assertEqual(code, 0, msg=err)
        result = json.loads(out)
        self.assertEqual(result["confirmation"], {"numerator": 1, "denominator": 1, "rate": 1.0})
        self.assertEqual(result["evidence_binding"]["basis"], "operator evidence list (verified per row)")
        code, out, err = cli_output(*base, "--evidence-list", str(listed))
        self.assertEqual(code, 0, msg=err)
        text = cli_output(*( [a for a in base if a != "--json"] + ["--evidence-list", str(listed)]))[1]
        self.assertIn("操作人白名单，逐条核对原文 sha256", text)
        for mutate, fragment in (
            (lambda r: r["evidence"][0].update(raw_sha256="0" * 64), "sha256 与库内不一致"),
            (lambda r: r["evidence"].append(dict(r["evidence"][0], release_id="no-such-release")), "不在库中"),
        ):
            raw2 = json.loads(listed.read_text(encoding="utf-8"))
            mutate(raw2)
            path = self.tmp / f"bad-{fragment}.json"
            path.write_text(json.dumps(raw2), encoding="utf-8")
            code, out, err = cli_output(*base, "--evidence-list", str(path))
            self.assertEqual(code, 2, msg=err)
            self.assertIn(fragment, err)

    def test_snapshot_recomputes_after_data_files_and_config_change(self):
        snap = self.tmp / "batch.json"
        live = self.metrics("--save", str(snap), text=True)
        code, out, err = cli_output(*self.metrics_argv(extra=("--from-snapshot", str(snap))))
        self.assertEqual((code, out), (0, live), msg=err)
        # 晚补事件、改输入文件、改配置版本：旧快照照原样复算；活库重算则已不同
        self.record(self.tasks[5], confirm_event("c5", at="2026-12-20T09:00:00Z"))
        Path(self.inputs).write_text(
            Path(self.inputs).read_text(encoding="utf-8").replace("sim-m32-c10", "sim-m32-x"), encoding="utf-8"
        )
        cfg = json.loads(Path(A_CONFIG).read_text(encoding="utf-8"))
        cfg["version"] = "m3.2-changed"
        other = self.tmp / "other.json"
        other.write_text(json.dumps(cfg), encoding="utf-8")
        code, out, err = cli_output(*self.metrics_argv(extra=("--from-snapshot", str(snap))))
        self.assertEqual((code, out), (0, live), msg=err)
        argv = self.metrics_argv(extra=("--inputs", self.inputs))
        argv[argv.index("--config") + 1] = str(other)
        code, out, err = cli_output(*argv)
        self.assertEqual(code, 0, msg=err)
        self.assertNotEqual(out, live)

    def test_snapshot_files_are_never_overwritten_and_bad_snapshots_exit_2(self):
        snap = self.tmp / "batch.json"
        self.assertEqual(cli_output(*self.metrics_argv(extra=("--save", str(snap))))[0], 0)
        before = snap.read_bytes()
        for existing in (snap, Path(self.db), Path(self.inputs)):
            code, out, err = cli_output(*self.metrics_argv(extra=("--save", str(existing))))
            self.assertEqual(code, 2, msg=err)
            self.assertIn("不覆盖已有文件", err)
        self.assertEqual(snap.read_bytes(), before)
        self.assertEqual(list(self.tmp.glob("*.tmp-*")), [])
        # 目标旁预先存在的同名模式的文件不是本次创建的：保存后仍在，内容不变
        bystander = self.tmp / f"other.json.tmp-{os.getpid()}"
        bystander.write_text("别人的文件", encoding="utf-8")
        self.assertEqual(cli_output(*self.metrics_argv(extra=("--save", str(self.tmp / "other.json"))))[0], 0)
        self.assertEqual(bystander.read_text(encoding="utf-8"), "别人的文件")
        self.assertTrue((self.tmp / "other.json").exists())
        draft = self.tmp / "draft.json"
        self.assertEqual(cli_output(*self.metrics_argv(extra=("--write-evidence-list", str(draft))))[0], 0)
        self.assertEqual(cli_output(*self.metrics_argv(extra=("--write-evidence-list", str(Path(self.db)))))[0], 2)
        code, out, err = cli_output(*self.metrics_argv(extra=("--from-snapshot", str(self.db))))
        self.assertEqual(code, 2, msg=err)
        self.assertNotIn("Traceback", err)
        broken = self.tmp / "broken.json"
        for content in ('{"format": "x"}', '{"format": "pigsy-scout-metrics-snapshot/1"}', "[]", "not json"):
            broken.write_text(content, encoding="utf-8")
            code, out, err = cli_output(*self.metrics_argv(extra=("--from-snapshot", str(broken))))
            self.assertEqual(code, 2, msg=err)
            self.assertNotIn("Traceback", err)
        # 报告被改动：复算与所存报告不一致 → 退出码 1
        data = json.loads(before.decode("utf-8"))
        data["report"]["confirmation"]["numerator"] = 99
        tampered = self.tmp / "tampered.json"
        tampered.write_text(json.dumps(data), encoding="utf-8")
        code, out, err = cli_output(*self.metrics_argv(extra=("--from-snapshot", str(tampered))))
        self.assertEqual(code, 1, msg=err)
        self.assertIn("不一致", err)


class Boundaries(MetricsCase):

    def setUp(self):
        super().setUp()
        self.inputs = self.write_inputs([1, 2])

    def opened(self, i):
        return self.open(f"sim-m32-c{i}", self.inputs)

    def test_confirmation_and_quote_edges_are_inclusive(self):
        edge, late = self.opened(1), self.opened(2)
        self.record(edge, confirm_event("c-edge", at=WINDOW_END))
        self.record(late, confirm_event("c-late", at="2026-12-14T03:00:01Z"))
        result = self.metrics()
        self.assertEqual(result["confirmation"]["numerator"], 1)
        self.assertFalse(self.lead(result, 2)["confirmed"])
        self.assertEqual(result["quote"]["denominator"], 2)  # 指标二不看观察期
        # 这条需求的总报价期限 = 观察期末的确认 + 72h = 2026-12-17T03:00；报价与推进恰好等于它：成功
        edge_deadline = "2026-12-17T03:00:00Z"
        self.record(edge, quote_event("q-edge", edge_deadline))
        self.record(edge, advance_event("adv-edge", edge_deadline, "q-edge"))
        result = self.metrics(cutoff=edge_deadline)
        self.assertEqual((self.lead(result, 1)["quote"]["bucket"], result["quote"]["denominator"]), ("success", 1))
        result = self.metrics(cutoff="2026-12-15T08:59:59Z")
        self.assertEqual((result["quote"]["denominator"], result["counts"]["quote_immature"]), (0, 2))

    def test_advance_one_second_late_is_listed_separately(self):
        task = self.opened(1)
        self.record(task, confirm_event("c1"))
        self.record(task, quote_event("q1", DEADLINE))
        self.record(task, advance_event("adv1", "2026-12-15T09:00:01Z", "q1"))
        result = self.metrics()
        self.assertEqual(result["quote"]["buckets"]["late_advance"], 1)
        self.assertEqual(result["quote"]["numerator"], 0)

    def test_quote_after_deadline_or_invalid_is_not_an_effective_quote(self):
        first, second = self.opened(1), self.opened(2)
        self.record(first, confirm_event("c1"))
        self.record(first, quote_event("q-late", "2026-12-15T09:00:01Z"))
        self.record(second, confirm_event("c2"))
        self.record(second, quote_event("q-short", "2026-12-12T12:00:00Z", quantity=100))
        result = self.metrics()
        self.assertEqual(result["quote"]["buckets"]["no_quote"], 2)
        self.assertEqual(self.lead(result, 1)["quote"]["chains"][0]["no_quote_reason"], "late")
        self.assertEqual(self.lead(result, 2)["quote"]["chains"][0]["no_quote_reason"], "invalid")
        self.assertIn("数量与已确认数量 200 不符", self.lead(result, 2)["reason"])

    def test_what_counts_as_buyer_contact(self):
        task, other = self.opened(1), self.opened(2)
        self.record(task, quote_event("q1", "2026-12-12T12:00:00Z"))  # 发给供应商
        self.record(task, reply_event("plain-operator", "2026-12-12T12:00:00Z", role="operator"))
        self.record(task, reply_event("fan", "2026-12-12T12:00:00Z", role="audience"))
        self.record(other, reply_event("buyer-no-org", "2026-12-12T12:00:00Z"))  # 买家角色但没写组织
        result = self.metrics()
        self.assertEqual(result["contacted_confirmation"]["denominator"], 0)
        for name, event, fragment in (
            ("stranger", reply_event("stranger", "2026-12-12T12:00:00Z", organization="某无关公司"), "不能记为该买家的回复"),
            ("wrong-recipient", reply_event("wr", "2026-12-12T12:00:00Z", role="operator", recipient="某无关公司"),
             "不能记为发给买家的外联"),
        ):
            path = self.tmp / f"{name}.json"
            path.write_text(json.dumps(event, ensure_ascii=False), encoding="utf-8")
            code, out, err = self.record_file(task, path)
            self.assertEqual(code, 2, msg=err)
            self.assertIn(fragment, err)
        self.record(other, reply_event("buyer-org", "2026-12-13T12:00:00Z", organization=BUYER_A))
        self.record(task, reply_event("outreach", "2026-12-13T12:00:00Z", role="operator", recipient=BUYER_A))
        result = self.metrics()
        self.assertEqual(result["contacted_confirmation"]["denominator"], 2)
        self.assertEqual(self.lead(result, 1)["contact_event_ids"], ["outreach"])
        self.assertEqual(self.lead(result, 2)["contact_event_ids"], ["buyer-org"])

    def record_direct(self, task, event, recorded_at):
        conn = store.connect(self.db, create=False)
        try:
            validation.record_event(conn, task_id=task, event=validation.parse_event(event, "e"), recorded_at=recorded_at)
        finally:
            conn.close()

    def test_late_recorded_or_future_dated_events_respect_both_clocks(self):
        task = self.opened(1)
        # 业务发生在截止前、但系统在截止后才记录：冻结报告里不可见；截止推后才计入
        self.record_direct(task, confirm_event("c1"), "2026-12-22T00:00:00Z")
        frozen = self.metrics()
        self.assertFalse(self.lead(frozen, 1)["confirmed"])
        self.assertEqual(self.metrics(), frozen)
        self.assertTrue(self.lead(self.metrics(cutoff="2026-12-23T00:00:00Z"), 1)["confirmed"])
        # 系统已记录、但业务时刻在截止之后：同样不计入
        self.record_direct(task, reply_event("future", "2026-12-30T00:00:00Z", organization=BUYER_A), "2026-12-12T00:00:00Z")
        at_23, at_31 = (self.metrics(cutoff=c)["counts"]["events_visible"] for c in ("2026-12-23T00:00:00Z", "2026-12-31T00:00:00Z"))
        self.assertEqual((at_23, at_31), (1, 2))

    def test_freeze_then_record_through_cli(self):
        """真实时钟：截止后经 CLI 记录的事件不改变已冻结的报告。"""
        observed = "2026-10-01T00:00:00Z"
        db = str(self.tmp / "clock.sqlite")
        early = self.sample_package(1)
        early["releases"][0]["date"] = "2026-09-30T00:00:00Z"  # 公告须在打开任务（10-05）前可见
        path = self.tmp / "early.json"
        path.write_text(json.dumps(early, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.pool(observed, db=db, package=path)[0], 0)
        inputs = self.write_inputs([1], name="clock-inputs.json")
        task = self.open("sim-m32-c1", inputs, db=db, at="2026-10-05T12:00:00Z")
        self.record(task, dict(confirm_event("c", at="2026-10-02T09:00:00Z")), db=db)
        self.record(task, quote_event("q", "2026-10-02T10:00:00Z"), db=db)
        cutoff_dt = datetime.now(timezone.utc) + timedelta(seconds=2)
        params = dict(cutoff=ocds.format_utc(cutoff_dt.replace(microsecond=0)), obs=72,
                      frm="2026-10-01T00:00:00Z", to="2026-10-01T23:59:59Z", db=db)
        extra = ("--inputs", inputs)
        code, frozen, err = cli_output(*self.metrics_argv(**params, extra=extra))
        self.assertEqual(code, 0, msg=err)
        self.assertIn("只有报价", frozen)
        while datetime.now(timezone.utc) <= cutoff_dt + timedelta(seconds=1):
            time.sleep(0.2)
        path = self.tmp / "adv.json"
        path.write_text(json.dumps(advance_event("adv", "2026-10-02T12:00:00Z", "q")), encoding="utf-8")
        code, out, err = cli_output("validation", "record", "--config", A_CONFIG, "--db", db, "--task", str(task),
                                    "--file", str(path))
        self.assertEqual(code, 0, msg=err)
        code, again, err = cli_output(*self.metrics_argv(**params, extra=extra))
        self.assertEqual((code, again), (0, frozen))
        later = cli_output(*self.metrics_argv(**dict(params, cutoff="2026-10-20T00:00:00Z"), extra=extra))
        self.assertEqual(later[0], 0, msg=later[2])
        self.assertIn("成功", later[1])

    def test_lot_timing_and_wrong_lot_do_not_inflate_denominator(self):
        # OCID 1 先以整包入池（11-30），12-05 才出现标段 LOT-B 的公告：标段线索的首次入池是 12-05
        second = self.sample_package(1)
        release = second["releases"][0]
        release.update(id="sim-m32-1-lot", date="2026-12-05T00:00:00Z")  # 同一轮次晚到的公告才声明标段
        release["tender"]["lots"] = [{"id": "LOT-B"}]
        path = self.tmp / "lot.json"
        path.write_text(json.dumps(second, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.pool("2026-12-05T00:00:00Z", package=path)[0], 0)
        # 候选：OCID 1 的正确标段 LOT-B、OCID 1 拼错的 LOT-ZZZ、OCID 2 只有拼错的 LOT-ZZZ
        forward = self.write_inputs([1, 2], name="lots-forward.json", lots={1: "LOT-B"})
        src = json.loads(Path(forward).read_text(encoding="utf-8"))
        src["candidates"].insert(1, dict(src["candidates"][0], candidate_id="sim-m32-c1-copy", lot_id="LOT-ZZZ"))
        src["candidates"][2]["lot_id"] = "LOT-ZZZ"
        Path(forward).write_text(json.dumps(src, ensure_ascii=False), encoding="utf-8")
        backward = self.tmp / "lots-backward.json"
        backward.write_text(json.dumps(dict(src, candidates=src["candidates"][::-1]), ensure_ascii=False), encoding="utf-8")
        for inputs in (forward, str(backward)):  # 与候选顺序无关
            result = self.metrics("--inputs", inputs, frm="2026-11-30T00:00:00Z", to="2026-12-06T00:00:00Z")
            # 线索：OCID 1 的标段 LOT-B + OCID 2 的整包线索；拼错的 LOT-ZZZ 候选被排除
            self.assertEqual((result["counts"]["leads"], result["counts"]["excluded_candidates"]), (2, 1), inputs)
            lot = self.lead(result, 1, "LOT-B")  # 标段 LOT-B 所在公告的轮次即 OCID 1
            self.assertEqual((lot["first_pooled_at"], lot["lot_verified"]), ("2026-12-05T00:00:00Z", True))
            self.assertEqual(self.lead(result, 2)["candidate_ids"], ["sim-m32-c2"])
            self.assertNotIn(json.dumps([self.ocid(1), "*"]), [r["lead_key"] for r in result["leads"]])
        # 只看 11-30 当天的批次：标段线索（12-05 入池）不在范围内
        result = self.metrics("--inputs", forward)
        self.assertEqual((result["counts"]["leads"], result["counts"]["outside_window"]), (1, 1))

    def test_real_lots_bind_by_ocid_round_and_lot(self):
        """仿 ops-001 两条真实公告：Abri 1 个标段 + Dundee 2 个标段 → 3 条独立需求；同名标段不跨轮次串线。"""

        def release(ocid, rid, date, round_id, lot_ids, title):
            r = json.loads(json.dumps(self.sample_package(1)["releases"][0]))
            r.update(ocid=ocid, id=rid, date=date)
            r["tender"].update(id=round_id, title=title)
            if lot_ids:
                r["tender"]["lots"] = [{"id": lot} for lot in lot_ids]
            return r

        one, two = self.ocid(1), self.ocid(2)
        package = self.tmp / "lots.json"
        package.write_text(json.dumps(dict(
            self.sample_package(2), releases=[
                release(one, "abri", "2026-11-30T14:49:06Z", "P/ABRI 0976/2024", ["1"], "Postal Services"),
                release(two, "dundee", "2026-11-30T11:57:16Z", "CATERING2027", ["1", "2"], "Visitor and Events"),
            ]), ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.pool(POOLED, package=package)[0], 0)
        # 同一 OCID 的后续轮次（12-02 才入池），标段同名 "1"：是另一项需求
        later = self.tmp / "lots-round2.json"
        later.write_text(json.dumps(dict(
            self.sample_package(1),
            releases=[release(two, "dundee-r2", "2026-12-02T10:00:00Z", "CATERING2028", ["1"], "Visitor and Events (2)")],
        ), ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.pool("2026-12-02T10:00:00Z", package=later)[0], 0)
        template = json.loads((ROOT / "fixtures/m2/simulated-procurement-base.json").read_text(encoding="utf-8"))
        base = next(c for c in template["candidates"] if c["candidate_id"] == "sim-road-marking-a")

        def cand(cid, ocid, rnd, lot):
            return dict(json.loads(json.dumps(base)), candidate_id=cid, ocid=ocid, round_id=rnd, lot_id=lot)

        inputs = self.tmp / "lots-inputs.json"
        inputs.write_text(json.dumps(dict(template, candidates=[
            cand("abri-lot1", one, "P/ABRI 0976/2024", "1"),
            cand("dundee-lot1", two, "CATERING2027", "1"),
            cand("dundee-lot2", two, "CATERING2027", "2"),
            cand("dundee-r2-lot1", two, "CATERING2028", "1"),
            cand("dundee-wrong-lot3", two, "CATERING2027", "3"),     # 公告没有标段 3
            cand("dundee-wrong-round", two, "CATERING-OTHER", "1"),  # 轮次对不上
            cand("abri-as-round-id", one, "P/ABRI 0976/2024", "P/ABRI 0976/2024"),  # 拿轮次号当标段
        ]), ensure_ascii=False), encoding="utf-8")
        window = {"frm": "2026-11-30T00:00:00Z", "to": "2026-12-03T00:00:00Z"}
        result = self.metrics("--inputs", str(inputs), **window)
        self.assertEqual((result["counts"]["leads"], result["counts"]["excluded_candidates"]), (4, 3))
        expect = {
            json.dumps([one, "P/ABRI 0976/2024", "1"]): ("abri-lot1", POOLED, 1),
            json.dumps([two, "CATERING2027", "1"]): ("dundee-lot1", POOLED, 1),  # 只数该轮次声明了该标段的公告
            json.dumps([two, "CATERING2027", "2"]): ("dundee-lot2", POOLED, 1),
            json.dumps([two, "CATERING2028", "1"]): ("dundee-r2-lot1", "2026-12-02T10:00:00Z", 1),
        }
        by_key = {r["lead_key"]: r for r in result["leads"]}
        self.assertEqual(set(by_key), set(expect))
        for key, (cid, first_pooled, n) in expect.items():
            self.assertEqual((by_key[key]["candidate_ids"], by_key[key]["lot_verified"], by_key[key]["first_pooled_at"],
                              by_key[key]["evidence_count"]), ([cid], True, first_pooled, n), key)
        self.assertEqual({e["candidate_id"] for e in result["excluded"]["candidates"]},
                         {"dundee-wrong-lot3", "dundee-wrong-round", "abri-as-round-id"})
        self.assertNotIn(json.dumps([two, "CATERING2027", "P/ABRI 0976/2024"]), set(by_key))
        # 任务按 (OCID, 轮次, 标段) 绑定：第二轮次同名标段的任务不挂到第一轮次的线索上
        tasks = {cid: self.open(cid, str(inputs)) for cid in ("dundee-lot1", "dundee-r2-lot1")}
        result = self.metrics("--inputs", str(inputs), **window)
        by_key = {r["lead_key"]: r for r in result["leads"]}
        self.assertEqual(by_key[json.dumps([two, "CATERING2027", "1"])]["task_ids"], [tasks["dundee-lot1"]])
        self.assertEqual(by_key[json.dumps([two, "CATERING2028", "1"])]["task_ids"], [tasks["dundee-r2-lot1"]])
        self.assertEqual((result["counts"]["excluded_tasks_unbound"], result["excluded"]["tasks_unbound"]), (0, []))

    def test_legacy_eight_column_snapshot_recomputes_unchanged(self):
        """修复前 main 生成的旧格式快照（证据 8 列、按 tender.id 认标段、不校验轮次）：新代码复算逐字节一致。"""

        legacy = ROOT / "fixtures/m3/legacy-lot-snapshot-8col.json"
        snap = json.loads(legacy.read_text(encoding="utf-8"))
        self.assertTrue(all(len(r) == 8 for r in snap["bundle"]["evidence"]))  # 旧行没有标段列
        code, out, err = cli_output(
            "metrics", "--config", A_CONFIG, "--from-snapshot", str(legacy), "--json",
            "--at", "2026-12-21T00:00:00Z", "--observation-hours", "336", "--quote-deadline-hours", "72",
            "--pooled-from", "2026-11-30T00:00:00Z", "--pooled-to", "2026-12-06T00:00:00Z", "--data-class", "simulated",
        )
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(json.loads(out), snap["report"])
        report = snap["report"]
        lot = next(r for r in report["leads"] if r["lead_key"] == json.dumps(["ocds-sim-legacy-1", "LOT-B"]))
        # 有效 lot 与“不同 round”的候选并入同一旧口径线索，两段式键与任务绑定不变
        self.assertEqual((lot["candidate_ids"], lot["lot_verified"], lot["task_ids"]),
                         (["legacy-lot-b", "legacy-lot-b-other-round"], True, [1]))
        self.assertEqual(report["excluded"], {"candidates": [{
            "candidate_id": "legacy-wrong-lot", "ocid": "ocds-sim-legacy-1",
            "reason": "candidates[3] 的 lot_id 'LOT-ZZZ' 不在入池证据的 tender.id 里，而该需求已有核对过的标段：不计入",
        }], "tasks_unbound": []})

    def test_batch_window_filters_old_and_new_pooling(self):
        third = self.tmp / "third.json"
        third.write_text(json.dumps(dict(self.sample_package(3), releases=self.sample_package(3)["releases"][2:]),
                                    ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.pool("2026-12-20T00:00:00Z", package=third)[0], 0)
        result = self.metrics(frm="2026-12-20T00:00:00Z", to="2026-12-20T23:59:59Z")
        self.assertEqual((result["counts"]["leads"], result["counts"]["outside_window"]), (1, 2))
        self.assertEqual(result["pooled_range"], {"first": "2026-12-20T00:00:00Z", "last": "2026-12-20T00:00:00Z"})

    def test_cross_source_keys_merge_explicitly_and_attribute_stably(self):
        inputs = self.write_inputs([1, 2, 3])
        # 另一来源用另一个键（alias-1）指向 OCID 1 的同一需求，更晚才看到；还有一条只有它才有的证据
        package = json.loads((ROOT / "fixtures/fts-2026-11-30.json").read_text(encoding="utf-8"))
        template = self.sample_package(1)["releases"][0]
        alias = dict(json.loads(json.dumps(template)), ocid="alias-1", id="alias-1")
        conn = store.connect(self.db)
        try:
            records = ocds.parse_package(
                dict(package, releases=[alias, dict(template, ocid=self.ocid(3), id="sim-3")]),
                source="other_connector", notice_url=lambda release: None,
            )
            store.ingest(conn, records[:1], observed_at="2026-11-30T04:00:00Z", config_version="m3.2-other-1")
            store.ingest(conn, records[1:], observed_at="2026-11-30T05:00:00Z", config_version="m3.2-other-1")
        finally:
            conn.close()
        self.record(self.open("sim-m32-c2", inputs), confirm_event("c2"))
        without = self.metrics("--inputs", inputs)
        self.assertEqual(without["counts"]["leads"], 4)  # 未声明映射：alias-1 是另一条线索
        merge = self.tmp / "merge.json"
        merge.write_text(json.dumps([[f"find_tender:{self.ocid(1)}", "other_connector:alias-1"]]), encoding="utf-8")
        result = self.metrics("--merge", str(merge), "--inputs", inputs)
        self.assertEqual(result["counts"]["leads"], 3)
        merged = next(r for r in result["leads"] if self.ocid(1) in r["ocids"])
        self.assertEqual((merged["source"], merged["first_pooled_at"], merged["evidence_count"]),
                         ("find_tender", POOLED, 2))
        self.assertEqual(merged["aliases"], [f"find_tender:{self.ocid(1)}", "other_connector:alias-1"])
        by_source = {row["source"]: row for row in result["by_source"]}
        self.assertEqual((by_source["find_tender"]["leads"], by_source["other_connector"]["leads"]), (2, 1))
        only = self.metrics("--source", "other_connector", "--merge", str(merge), "--inputs", inputs)
        self.assertEqual((only["counts"]["leads"], only["counts"]["source"]), (1, 2))
        self.assertNotEqual(only["batch"]["sha256"], result["batch"]["sha256"])
        only_version = self.metrics("--config-version", "m3.2-other-1", "--merge", str(merge), "--inputs", inputs)
        self.assertEqual((only_version["counts"]["leads"], only_version["counts"]["config_version"]), (1, 2))


class PureChainRules(unittest.TestCase):
    """手工清单直接测 evaluate：唯一总报价期限、多链不漏计、不借用。"""

    T0 = "2026-12-10T00:00:00Z"

    def at(self, hours):
        return ocds.format_utc(datetime.fromisoformat(self.T0.replace("Z", "+00:00")) + timedelta(hours=hours))

    def bundle(self, tasks, events, cutoff=CUTOFF):
        return {
            "config": {"path": "a.json", "version": "v1", "connector": "find_tender", "model_id": "m"},
            "data_class": "simulated", "cutoff": cutoff, "pooled_at": None,
            "inputs": {"path": None, "data_class": None, "sha256": None, "candidates": []},
            "merge": [], "merge_path": None,
            "evidence": [["find_tender", "ocid-1", "rel-1", POOLED, POOLED, "v1", "ocid-1", "x" * 64]],
            "tasks": [
                {"task_id": tid, "scope_key": json.dumps(["tender", "find_tender", "ocid-1", "r", "*"]),
                 "quote_deadline_hours": 72, "candidate_id": f"c{tid}",
                 "payer_keys": json.dumps([BUYER_A.casefold()])}
                for tid in tasks
            ],
            "events": [[tid, n, "2026-12-11T00:00:00Z", e] for n, (tid, e) in enumerate(events, start=1)],
            "tasks_other_data_class": 0, "tasks_opened_after_cutoff": 0, "evidence_list": None,
            "evidence_list_not_visible": [],
        }

    def quote(self, tasks, events, cutoff=CUTOFF, qh=72):
        report = metrics.evaluate(self.bundle(tasks, events, cutoff), observation_hours=OBS, quote_hours=qh,
                                  pooled_from=FROM, pooled_to=TO)
        return report["leads"][0]

    def test_old_confirmation_governs_even_if_new_task_has_its_own_later_deadline(self):
        events = [
            (1, confirm_event("c-old", at=self.T0)),
            (2, confirm_event("c-new", at=self.at(20))),
            (2, quote_event("q-new", at=self.at(30))),
            (2, advance_event("adv-new", at=self.at(80), quote_event_id="q-new")),
        ]
        # 新任务按自己的期限（20h+72h=92h）算在期内，但超出原期限（72h）→ 超期推进；分母不因新确认推迟
        quote = self.quote([1, 2], events, cutoff=self.at(150))["quote"]
        self.assertEqual((quote["bucket"], quote["quote_deadline_at"]), ("late_advance", self.at(72)))
        # 新任务尚未推进、仍在自己的期限内：原期限已满就进分母
        quote = self.quote([1, 2], events[:3], cutoff=self.at(150))["quote"]
        self.assertEqual(quote["bucket"], "only_quote")
        # 另一任务的完整合格链落在原期限内 → 成功，不因最早确认在没有报价的任务上而漏计
        events[2] = (2, quote_event("q-new", at=self.at(60)))
        events[3] = (2, advance_event("adv-new", at=self.at(71), quote_event_id="q-new"))
        quote = self.quote([1, 2], events, cutoff=self.at(150))["quote"]
        self.assertEqual(quote["bucket"], "success")
        # 原期限未满：不进分母；批次冻结小时数变了，期限随之变
        self.assertEqual(self.quote([1, 2], events, cutoff=self.at(60))["quote"]["status"], "immature")
        quote = self.quote([1, 2], events, cutoff=self.at(250), qh=200)["quote"]
        self.assertEqual((quote["bucket"], quote["quote_deadline_at"]), ("success", self.at(200)))

    def test_chains_do_not_borrow_across_tasks(self):
        events = [
            (1, confirm_event("c1", at=self.T0)),
            (2, quote_event("q2", at=self.at(10))),  # 任务 2 没有确认：它的报价不能借给任务 1
        ]
        quote = self.quote([1, 2], events)["quote"]
        self.assertEqual((quote["bucket"], len(quote["chains"])), ("no_quote", 1))

    def test_buyer_reply_from_stranger_is_not_contact(self):
        row = self.quote([1], [(1, reply_event("r", "2026-12-12T00:00:00Z", organization="某无关公司"))])
        self.assertFalse(row["contacted"])
        row = self.quote([1], [(1, reply_event("r", "2026-12-12T00:00:00Z", organization=BUYER_A))])
        self.assertTrue(row["contacted"])


class EdgeInputs(MetricsCase):
    ocids = 0

    def test_no_data_reports_zero_denominators(self):
        inputs = self.write_inputs([1])
        self.assertEqual(self.metrics("--inputs", inputs)["counts"]["leads"], 0)
        self.assertEqual(self.metrics("--inputs", inputs, text=True).count("暂无数据"), 3)

    def test_metrics_is_read_only(self):
        path = str(self.tmp / "empty.sqlite")
        store.connect(path).close()
        before = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        self.assertEqual(self.metrics(db=path, obs=24)["counts"]["leads"], 0)
        self.assertEqual(hashlib.sha256(Path(path).read_bytes()).hexdigest(), before)
        conn = sqlite3.connect(path)
        try:
            self.assertEqual(conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'validation%'").fetchall(), [])
        finally:
            conn.close()

    def test_bad_parameters_exit_2(self):
        bad = self.tmp / "bad-merge.json"
        bad.write_text('[["a:1"]]', encoding="utf-8")
        # argparse 自己拒绝非整数（退出码 2）
        with self.assertRaises(SystemExit) as raised:
            cli_output(*self.metrics_argv(extra=("--observation-hours", "abc")))
        self.assertEqual(raised.exception.code, 2)
        for extra in (
            ("--observation-hours", "0"), ("--quote-deadline-hours", "0"),
            ("--pooled-at", POOLED), ("--pooled-from", "2026-12-31T00:00:00Z"), ("--pooled-to", "2026-12-21T00:00:00"),
            ("--merge", str(self.tmp / "nope.json")), ("--merge", str(bad)),
        ):
            code, out, err = cli_output(*self.metrics_argv(extra=extra))
            self.assertEqual(code, 2, msg=f"{extra}: {err}")
            self.assertNotIn("Traceback", err)
        code, out, err = cli_output(*self.metrics_argv(db=str(self.tmp / "missing.sqlite")))
        self.assertEqual(code, 2, msg=err)


class CreatorPath(unittest.TestCase):
    """B：线索来自运营文件；首次入池时点由批次指定。"""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._dir.name)
        self.db = str(self.tmp / "b.sqlite")
        self.inquiry = self.open_task("sim-creator-b", "博主已确认")
        self.demo = self.open_task("sim-creator-a", "粉丝是否愿买")
        for task, name in ((self.inquiry, "b2-confirm"), (self.inquiry, "b2-quote"), (self.inquiry, "b2-advance"),
                           (self.demo, "b1-demo"), (self.demo, "b1-fan-reply")):
            code, out, err = cli_output(
                "validation", "record", "--config", B_CONFIG, "--db", self.db, "--task", str(task),
                "--file", str(FIX / f"{name}.json"),
            )
            self.assertEqual(code, 0, msg=err)

    def tearDown(self):
        self._dir.cleanup()

    def open_task(self, candidate, question) -> int:
        code, out, err = cli_output(
            "validation", "open", "--config", B_CONFIG, "--db", self.db, "--candidate", candidate,
            "--owner", "李四", "--question", question, "--due", DUE, "--at", OPEN,
        )
        self.assertEqual(code, 0, msg=err)
        return int(out.split("任务 #")[1].split("：")[0])

    def metrics(self, *extra, pooled_at="2026-12-10T00:00:00Z", cutoff=CUTOFF):
        argv = [
            "metrics", "--config", B_CONFIG, "--db", self.db, "--at", cutoff, "--observation-hours", "72",
            "--quote-deadline-hours", "72", "--pooled-from", "2026-12-10T00:00:00Z",
            "--pooled-to", "2026-12-10T23:59:59Z", "--data-class", "simulated", "--json", *extra,
        ]
        return cli_output(*(argv + ["--pooled-at", pooled_at] if pooled_at else argv))

    def test_b_numbers_and_fan_interest_is_neither_contact_nor_confirmation(self):
        code, out, err = self.metrics()
        self.assertEqual(code, 0, msg=err)
        result = json.loads(out)
        self.assertEqual(result["counts"]["leads"], 6)
        self.assertEqual(result["confirmation"], {"numerator": 1, "denominator": 6, "rate": round(1 / 6, 6)})
        self.assertEqual(result["contacted_confirmation"], {"numerator": 1, "denominator": 1, "rate": 1.0})
        self.assertEqual(result["quote"]["numerator"], 1)
        self.assertEqual(result["quote"]["buckets"], {"success": 1, "late_advance": 0, "only_quote": 0, "no_quote": 0})
        self.assertIsNone(result["pool"])
        rows = {row["candidate_ids"][0]: row for row in result["leads"]}
        self.assertEqual((rows["sim-creator-a"]["contacted"], rows["sim-creator-a"]["confirmed"]), (False, False))
        self.assertEqual(rows["sim-creator-b"]["quote"]["bucket"], "success")

    def test_pooled_at_rules(self):
        code, out, err = self.metrics(pooled_at=None)
        self.assertEqual(code, 2, msg=err)
        self.assertIn("--pooled-at", err)
        code, out, err = cli_output(
            "metrics", "--config", B_CONFIG, "--db", self.db, "--at", CUTOFF, "--observation-hours", "72",
            "--quote-deadline-hours", "72", "--pooled-from", FROM, "--pooled-to", TO, "--data-class", "simulated",
            "--pooled-at", "2026-12-10T00:00:00Z",
        )
        self.assertEqual(code, 2, msg=err)  # 不在批次入池范围内
        self.assertIn("不在批次入池时间范围", err)
        code, out, err = self.metrics(cutoff="2026-12-09T00:00:00Z")
        self.assertEqual(code, 2, msg=err)  # 入池晚于截止
        self.assertIn("晚于截止", err)

    def test_task_outside_inputs_file_is_listed_as_excluded(self):
        raw = json.loads((ROOT / "fixtures/m2/simulated-creator-base.json").read_text(encoding="utf-8"))
        path = self.tmp / "only-a.json"
        path.write_text(json.dumps(dict(raw, candidates=[raw["candidates"][0]]), ensure_ascii=False), encoding="utf-8")
        code, out, err = self.metrics("--inputs", str(path))
        self.assertEqual(code, 0, msg=err)
        result = json.loads(out)
        self.assertEqual((result["counts"]["leads"], result["counts"]["excluded_tasks_unbound"]), (1, 1))
        self.assertEqual(result["confirmation"], {"numerator": 0, "denominator": 1, "rate": 0.0})


if __name__ == "__main__":
    unittest.main()
