"""需求模拟与运营强制隔离（G2 ISO）：入口、清单、库三者的类别必须一致。

只用临时库、fixtures/demand-quote-synthetic 和测试自造的清单；不读 data/ 下的任何库，不联网（仅本机回环套接字）。
在仓库根目录运行：python3 -m unittest tests.test_demand_isolation
"""

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import urlencode

from pigsy_scout import demand_evidence, demand_pilot, web, webstore, workbench
from tests.test_demand_pilot_counts import _lead, _manifest, _receipt

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "fixtures" / "demand-quote-synthetic"
OLD = FIX / "legacy-mislabeled"                     # cfc98ee 的旧版错标原件：标 operational，带保留标记
NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)
DEMO_FILES = ("ontime-sample", "ontime-trial", "quote-only", "late-advance-1-confirm-quote",
              "no-quote", "late-advance-2-advance")
REFUSED = (demand_pilot.DemandPilotError, demand_evidence.DemandEvidenceError)


def _write(base: Path, name: str, data: dict) -> Path:
    path = base / name
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _operational(base: Path, name: str = "ops.sqlite") -> Path:
    """运营库：普通工作台库，没有类别标记表，与旧库同形。"""
    db = base / name
    workbench.WorkbenchStore(db, ROOT).close()
    return db


def _simulated(base: Path, name: str = "sim.sqlite") -> Path:
    """模拟库：经模拟入口新建并标为 simulated，再初始化成工作台库。"""
    db = demand_pilot.create_simulated_db(base / name)
    workbench.WorkbenchStore(db, ROOT).close()
    return db


def _ops_manifest(batch_id="iso-ops", lead_id="lead-a", post="910001") -> dict:
    """运营类别的测试清单：不含任何保留标记。"""
    return _manifest(batch_id, "2026-10-30", [_lead(lead_id, post, [_receipt(f"rc-out-{lead_id}")])])


def _ops_evidence(batch_id="quote-sample", lead_id="ontime-sample") -> dict:
    """运营类别的测试证据：不含任何保留标记。"""
    event = {"event_id": "iso-ops-confirm", "data_class": "operational", "type": "buyer_confirmation",
             "at": "2026-11-24T10:00:00Z", "by": "测试买家", "role": "buyer", "organization": "测试买家",
             "spec": "STM32L433RCT6P", "quantity": 10, "evidence_ref": "https://forum.example.test/evidence/iso-1"}
    return {"batch_id": batch_id, "lead_id": lead_id, "events": [event]}


def _map_strings(value, fn):
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, dict):
        return {key: _map_strings(item, fn) for key, item in value.items()}
    if isinstance(value, list):
        return [_map_strings(item, fn) for item in value]
    return value


def _tables(db: Path) -> list[str]:
    with closing(sqlite3.connect(db)) as conn:
        return sorted(r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'"))


def _class_of(db: Path):
    with closing(sqlite3.connect(db)) as conn:
        return demand_pilot.store_class(conn)


def _dump(db: Path) -> str:
    """库的逻辑转储：表结构与全部行。拒绝前后逐字节相同，即零污染。"""
    with closing(sqlite3.connect(db)) as conn:
        return "\n".join(conn.iterdump())


class ClassAdmissionTests(unittest.TestCase):
    """双向误投：合成数据进不了运营库，运营数据进不了模拟库；哪一边拒了，库都保持原样。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-iso-admit-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.base = Path(cls._tmp.name)
        cls.ops = _operational(cls.base)
        cls.ops_manifest = _write(cls.base, "ops-manifest.json", _ops_manifest())
        demand_pilot.import_batch(cls.ops, cls.ops_manifest, now=NOW)
        # 运营库里放一个与合成样例同名的批次：合成证据撞上的是类别，不是「批次不存在」
        demand_pilot.import_batch(
            cls.ops, _write(cls.base, "ops-same-name.json", _ops_manifest("quote-sample", "ontime-sample", "910002")),
            now=NOW)
        cls.sim = _simulated(cls.base)
        demand_pilot.import_batch(cls.sim, FIX / "batch-quote-sample.json", now=NOW, simulation=True)

    def _refused(self, db, call, text=""):
        before = _dump(db)
        with self.assertRaisesRegex(REFUSED, text):
            call()
        self.assertEqual(_dump(db), before)

    def test_simulated_manifest_refused_by_an_operational_library(self):
        for simulation in (False, True):
            with self.subTest(simulation=simulation):
                self._refused(self.ops, lambda: demand_pilot.import_batch(
                    self.ops, FIX / "batch-quote-sample.json", now=NOW, simulation=simulation))

    def test_operational_manifest_refused_by_a_simulated_library(self):
        for simulation in (False, True):
            with self.subTest(simulation=simulation):
                self._refused(self.sim, lambda: demand_pilot.import_batch(
                    self.sim, self.ops_manifest, now=NOW, simulation=simulation))

    def test_simulated_evidence_refused_by_an_operational_library(self):
        for simulation in (False, True):
            with self.subTest(simulation=simulation):
                self._refused(self.ops, lambda: demand_pilot.import_lead_evidence(
                    self.ops, FIX / "evidence/ontime-sample.json", now=NOW, simulation=simulation))

    def test_operational_evidence_refused_by_a_simulated_library(self):
        path = _write(self.base, "ops-evidence.json", _ops_evidence())
        for simulation in (False, True):
            with self.subTest(simulation=simulation):
                self._refused(self.sim, lambda: demand_pilot.import_lead_evidence(
                    self.sim, path, now=NOW, simulation=simulation))

    def test_simulate_entry_never_opens_an_operational_library(self):
        self._refused(self.ops, lambda: demand_pilot.create_simulated_db(self.ops), "不是模拟库")
        self._refused(self.ops, lambda: demand_pilot.list_states(self.ops, simulation=True))
        self.assertNotIn(demand_pilot.CLASS_TABLE, _tables(self.ops))

    def test_normal_entry_never_reads_or_writes_a_simulated_library(self):
        # 页面与读数在库这一层被拒（点名模拟库）；两个导入在文件这一层就被拒，文案陈述的是入口的规则
        calls = [(lambda: demand_pilot.list_states(self.sim), "模拟库"),
                 (lambda: demand_pilot.render_index(self.sim), "模拟库"),
                 (lambda: demand_pilot.render_batch(self.sim, "quote-sample"), "模拟库"),
                 (lambda: demand_pilot.render_detail(self.sim, "quote-sample", "ontime-sample"), "模拟库"),
                 (lambda: demand_pilot.import_batch(self.sim, FIX / "batch-quote-legacy.json", now=NOW), "必须为 operational"),
                 (lambda: demand_pilot.import_lead_evidence(self.sim, FIX / "evidence/ontime-sample.json", now=NOW),
                  "不得混用")]
        for index, (call, text) in enumerate(calls):
            with self.subTest(call=index):
                self._refused(self.sim, call, text)


class MislabelTests(unittest.TestCase):
    """错标：旧版合成报价样例标的是 operational，只能按内容识别。改名、复制、挪目录都照样拒绝。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-iso-mislabel-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.base = Path(cls._tmp.name)
        cls.db = _operational(cls.base)
        demand_pilot.import_batch(
            cls.db, _write(cls.base, "ops-same-name.json", _ops_manifest("quote-sample", "ontime-sample", "910001")),
            now=NOW)
        cls.elsewhere = cls.base / "elsewhere"
        cls.elsewhere.mkdir()
        shutil.copyfile(OLD / "batch-quote-sample.json", cls.elsewhere / "renamed-copy.json")
        shutil.copyfile(OLD / "evidence/ontime-sample.json", cls.elsewhere / "another-name.json")

    def _refused(self, call, text):                      # 清单的问题抛 DemandPilotError，证据文件的抛 DemandEvidenceError
        before = _dump(self.db)
        with self.assertRaisesRegex(REFUSED, text):
            call()
        self.assertEqual(_dump(self.db), before)

    def test_archived_samples_are_the_mislabeled_shape(self):
        manifest = json.loads((OLD / "batch-quote-sample.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["data_class"], "operational")
        self.assertEqual(demand_pilot.synthetic_marker(manifest), demand_pilot.SYNTHETIC_MARKERS[0])

    def test_mislabeled_manifests_refused_by_content(self):
        for name in ("batch-quote-sample.json", "batch-quote-legacy.json"):
            with self.subTest(name=name):
                self._refused(lambda: demand_pilot.import_batch(self.db, OLD / name, now=NOW), "保留标记")

    def test_renamed_copies_refused(self):
        self._refused(lambda: demand_pilot.import_batch(self.db, self.elsewhere / "renamed-copy.json", now=NOW),
                      "保留标记")
        self._refused(lambda: demand_pilot.import_lead_evidence(self.db, self.elsewhere / "another-name.json", now=NOW),
                      "保留标记")

    def test_any_one_marker_is_enough(self):
        title, source, domain = demand_pilot.SYNTHETIC_MARKERS

        def unmarked(data):                     # 三处标记全部改掉的底稿
            data["title"], data["record_source"] = "限时有效报价率样例", "运营记录"
            return _map_strings(data, lambda text: text.replace(domain, "forum.example.test"))

        cases = {
            "title": (title, lambda d: {**d, "title": title + d["title"]}),
            "record_source": (source, lambda d: {**d, "record_source": source + "，全部虚构）"}),
            "domain": (domain, lambda d: _map_strings(d, lambda text: text.replace("forum.example.test", domain))),
        }
        for name, (marker, plant) in cases.items():
            with self.subTest(marker=name):
                data = plant(unmarked(json.loads((OLD / "batch-quote-sample.json").read_text(encoding="utf-8"))))
                self.assertEqual(demand_pilot.synthetic_marker(data), marker)
                path = _write(self.base, f"only-{name}.json", data)
                self._refused(lambda: demand_pilot.import_batch(self.db, path, now=NOW), "保留标记")

    def test_mislabeled_samples_refused_by_simulate_entry_too(self):
        sim = _simulated(self.base, "sim.sqlite")
        before = _dump(sim)
        for name in ("batch-quote-sample.json", "batch-quote-legacy.json"):
            with self.subTest(name=name), self.assertRaises(demand_pilot.DemandPilotError):
                demand_pilot.import_batch(sim, OLD / name, now=NOW, simulation=True)
        self.assertEqual(_dump(sim), before)


class GuardTests(unittest.TestCase):
    """guard_operational_read：模拟库、含旧版错标样例的库抛错；普通库、旧库、空库放行；只读。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pigsy-iso-guard-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def _guard(self, db):
        with closing(sqlite3.connect(db)) as conn:
            demand_pilot.guard_operational_read(conn)

    def test_empty_and_tabless_libraries_pass_without_being_touched(self):
        empty = self.base / "empty.sqlite"
        empty.touch()
        bare = _operational(self.base, "bare.sqlite")         # 只有工作台表，从未导入需求线索
        for db in (empty, bare):
            with self.subTest(db=db.name):
                tables, size = _tables(db), db.stat().st_size
                self._guard(db)
                self.assertEqual((_tables(db), db.stat().st_size), (tables, size))

    def test_normal_old_library_passes_reads_and_keeps_importing(self):
        db = _operational(self.base, "old.sqlite")

        def demand_tables():
            with closing(sqlite3.connect(db)) as conn:
                return {r[0]: r[1] for r in conn.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name LIKE 'demand_%'")}

        manifest = _write(self.base, "ops-manifest.json", _ops_manifest("old-batch"))
        demand_pilot.import_batch(db, manifest, now=NOW)
        before = demand_tables()
        self.assertNotIn(demand_pilot.CLASS_TABLE, _tables(db))
        self._guard(db)
        self.assertEqual([s["batch_id"] for s in demand_pilot.list_states(db, as_of=NOW)], ["old-batch"])
        self.assertEqual(demand_pilot.import_batch(db, manifest, now=NOW)["actions"]["leads_added"], 0)
        evidence = _write(self.base, "old-evidence.json", _ops_evidence("old-batch", "lead-a"))
        self.assertEqual(demand_pilot.import_lead_evidence(db, evidence, now=NOW)["actions"]["events_added"], 1)
        self.assertEqual(demand_pilot.list_states(db, as_of=NOW)[0]["buyer_confirmed"], 1)
        after = demand_tables()                               # 已有的表原样保留，不迁移，也不补类别标记
        self.assertEqual({name: after[name] for name in before}, before)
        self.assertNotIn(demand_pilot.CLASS_TABLE, after)

    def test_simulated_library_is_refused(self):
        with self.assertRaisesRegex(demand_pilot.DemandPilotError, "模拟库"):
            self._guard(_simulated(self.base))

    def test_library_with_old_synthetic_samples_is_refused_and_frozen(self):
        db = _operational(self.base, "polluted.sqlite")
        demand_pilot.import_batch(
            db, _write(self.base, "real.json", _ops_manifest("real-batch", "lead-a", "910001")), now=NOW)
        # 旧版本把错标样例当 operational 写进来的样子：批次行与线索行按 cfc98ee 的清单原样写
        old = json.loads((OLD / "batch-quote-sample.json").read_text(encoding="utf-8"))
        lead = old["leads"][0]
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT INTO demand_batches (batch_id, title, data_class, record_source, first_discovered_at,"
                " quote_deadline_hours, file_sha256, file_path, imported_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("quote-sample", old["title"], "operational", old["record_source"], "2026-11-20", 72, "0" * 64,
                 str(self.base / "renamed.json"), "2026-11-20T02:00:00Z"))
            conn.execute("INSERT INTO demand_leads (batch_id, lead_id, post_key, data_json) VALUES (?, ?, ?, ?)",
                         ("quote-sample", lead["lead_id"], "quote-sample.example.invalid/t/1",
                          json.dumps(lead, ensure_ascii=False)))
        with self.assertRaises(demand_pilot.DemandPilotError) as caught:
            self._guard(db)
        self.assertIn("（批次 quote-sample）", str(caught.exception))    # 只点名被污染的批次
        before = _dump(db)
        # 已污染的库不提供运营读数，也不再收任何需求写入，真实清单也不收：同一个库不混用
        calls = [lambda: demand_pilot.list_states(db), lambda: demand_pilot.render_index(db),
                 lambda: demand_pilot.import_batch(
                     db, _write(self.base, "more.json", _ops_manifest("more-batch", "lead-b", "910003")), now=NOW),
                 lambda: demand_pilot.import_lead_evidence(
                     db, _write(self.base, "more-evidence.json", _ops_evidence("real-batch", "lead-a")), now=NOW)]
        for index, call in enumerate(calls):
            with self.subTest(call=index), self.assertRaisesRegex(demand_pilot.DemandPilotError, "合成报价样例"):
                call()
        self.assertEqual(_dump(db), before)

    def test_marker_is_found_whichever_column_holds_it(self):
        title, source, domain = demand_pilot.SYNTHETIC_MARKERS
        cases = {
            "batch title": ("UPDATE demand_batches SET title = ? || title", (title,)),
            "batch record_source": ("UPDATE demand_batches SET record_source = ? || record_source", (source,)),
            "lead": ("UPDATE demand_leads SET data_json = ? || data_json", (domain,)),
            "supply evidence link": ("UPDATE demand_evidence SET url = ?", (f"https://{domain}/stock",)),
            "receipt link": ("UPDATE demand_receipts SET url = ?", (f"https://{domain}/t/1/2",)),
            "receipt body": ("UPDATE demand_receipts SET body = ?", (f"示例 {title}",)),
            "event payload": ("UPDATE demand_lead_events SET payload = ? || payload", (f'{{"note":"{domain}"',)),
            "domain in other case": ("UPDATE demand_evidence SET url = ?", (f"https://{domain.upper()}/stock",)),
        }
        for index, (where, (statement, args)) in enumerate(cases.items()):
            with self.subTest(where=where):
                db = _operational(self.base, f"where-{index}.sqlite")
                demand_pilot.import_batch(
                    db, _write(self.base, "ops-manifest.json", _ops_manifest("iso-ops", "lead-b", "910001")), now=NOW)
                if where == "event payload":
                    demand_pilot.import_lead_evidence(
                        db, _write(self.base, "ops-evidence.json", _ops_evidence("iso-ops", "lead-b")), now=NOW)
                with closing(sqlite3.connect(db)) as conn, conn:
                    conn.execute(statement, args)
                with self.assertRaisesRegex(demand_pilot.DemandPilotError, "iso-ops"):
                    self._guard(db)

    def test_abnormal_class_table_never_passes(self):
        """类别标记表异常（空表、别的值、表结构不对）：既不当运营库放行，也不当模拟库用，还不悄悄补标。"""
        scripts = {
            "empty": "DELETE FROM demand_store_class",
            "other value": "DROP TABLE demand_store_class;"
                           "CREATE TABLE demand_store_class (singleton INTEGER PRIMARY KEY, data_class TEXT);"
                           "INSERT INTO demand_store_class VALUES (1, 'operational')",
            "foreign shape": "DROP TABLE demand_store_class;"
                             "CREATE TABLE demand_store_class (data_class TEXT);"
                             "INSERT INTO demand_store_class VALUES ('simulated')",
        }
        for index, (name, script) in enumerate(scripts.items()):
            with self.subTest(name=name):
                db = _simulated(self.base, f"abnormal-{index}.sqlite")
                with closing(sqlite3.connect(db)) as conn, conn:
                    conn.executescript(script)
                before = _dump(db)
                calls = [lambda: self._guard(db), lambda: _class_of(db),
                         lambda: demand_pilot.list_states(db), lambda: demand_pilot.list_states(db, simulation=True),
                         lambda: demand_pilot.create_simulated_db(db)]
                for call in calls:
                    with self.assertRaises(demand_pilot.DemandPilotError):
                        call()
                self.assertEqual(_dump(db), before)


class CreateSimulatedDbTests(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pigsy-iso-create-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def test_default_is_a_fresh_private_temp_library_outside_project(self):
        db = demand_pilot.create_simulated_db()
        self.addCleanup(shutil.rmtree, db.parent, ignore_errors=True)
        self.assertFalse(demand_pilot._inside(db, ROOT))
        self.assertTrue(db.parent.name.startswith("pigsy-demand-simulated."))
        self.assertEqual(_tables(db), [demand_pilot.CLASS_TABLE])       # 全新的空库，只有类别标记
        self.assertEqual(_class_of(db), "simulated")
        self.assertEqual(demand_pilot.create_simulated_db(db), db)      # 重开同一个库

    def test_refuses_paths_inside_project_and_creates_nothing(self):
        inside = ROOT / "data" / "iso-must-not-exist" / "sim.sqlite"
        with self.assertRaisesRegex(demand_pilot.DemandPilotError, "项目目录之外"):
            demand_pilot.create_simulated_db(inside)
        self.assertFalse(inside.parent.exists())

    def test_adopts_an_empty_file(self):
        path = self.base / "adopted" / "sim.sqlite"
        path.parent.mkdir()
        path.touch()
        self.assertEqual(demand_pilot.create_simulated_db(path), path.resolve())   # 返回规范化的绝对路径
        self.assertEqual(_class_of(path), "simulated")

    def test_never_stamps_a_library_another_process_just_made_operational(self):
        """并发：外层看着还是空文件，拿到写锁时别的进程已把它初始化成运营库并写入了数据。
        这时只能拒绝，不能盖上模拟标记。"""
        path = self.base / "race" / "sim.sqlite"
        path.parent.mkdir()
        path.touch()
        manifest = _write(self.base, "ops-manifest.json", _ops_manifest())
        real_connect = demand_pilot._connect

        def racing_connect(db_path):
            demand_pilot._connect = real_connect              # 只抢先这一次：初始化并导入，再交还连接
            workbench.WorkbenchStore(db_path, ROOT).close()
            demand_pilot.import_batch(db_path, manifest, now=NOW)
            return real_connect(db_path)

        with mock.patch.object(demand_pilot, "_connect", racing_connect):
            with self.assertRaisesRegex(demand_pilot.DemandPilotError, "不是模拟库"):
                demand_pilot.create_simulated_db(path)
        self.assertNotIn(demand_pilot.CLASS_TABLE, _tables(path))
        self.assertIsNone(_class_of(path))
        self.assertEqual([s["batch_id"] for s in demand_pilot.list_states(path, as_of=NOW)], ["iso-ops"])


class RestartTests(unittest.TestCase):
    """重启：类别标记在库里，不在进程里。换个进程、换个入口，能开的还是那些，拒的也还是那些。"""

    CHILD = r"""
import json, sys
from contextlib import closing
from pathlib import Path
from pigsy_scout import demand_evidence, demand_pilot as dp
sim, ops, fix, ops_manifest = (Path(arg) for arg in sys.argv[1:5])


def stamp(db):
    with closing(dp._connect(db)) as conn:
        return dp.store_class(conn)


out = {"sim_stamp": stamp(sim), "ops_stamp": stamp(ops)}
out["sim_read"] = [(s["batch_id"], s["quote_rate"]["numerator"], s["quote_rate"]["denominator"])
                   for s in dp.list_states(sim, simulation=True)]
calls = {
    "ops_entry_on_sim": lambda: dp.list_states(sim),
    "ops_manifest_into_sim": lambda: dp.import_batch(sim, ops_manifest, simulation=True),
    "ops_evidence_into_sim": lambda: dp.import_lead_evidence(sim, ops.parent / "ops-evidence.json", simulation=True),
    "sim_entry_on_ops": lambda: dp.list_states(ops, simulation=True),
    "sim_manifest_into_ops": lambda: dp.import_batch(ops, fix / "batch-quote-sample.json"),
    "sim_evidence_into_ops": lambda: dp.import_lead_evidence(ops, fix / "evidence/ontime-sample.json"),
    "resimulate_ops": lambda: dp.create_simulated_db(ops),
}
for name, call in calls.items():
    try:
        call()
        out[name] = "ACCEPTED"
    except (dp.DemandPilotError, demand_evidence.DemandEvidenceError):
        out[name] = "refused"
out["ops_reimport_leads_added"] = dp.import_batch(ops, ops_manifest)["actions"]["leads_added"]
out["ops_read"] = [s["batch_id"] for s in dp.list_states(ops)]
print(json.dumps(out))
"""

    def test_class_and_refusals_survive_a_new_process(self):
        tmp = tempfile.TemporaryDirectory(prefix="pigsy-iso-restart-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        sim = _simulated(base)
        demand_pilot.import_batch(sim, FIX / "batch-quote-sample.json", now=NOW, simulation=True)
        for name in DEMO_FILES:
            demand_pilot.import_lead_evidence(sim, FIX / "evidence" / f"{name}.json", now=NOW, simulation=True)
        ops = _operational(base)
        manifest = _write(base, "ops-manifest.json", _ops_manifest())
        demand_pilot.import_batch(ops, manifest, now=NOW)
        _write(base, "ops-evidence.json", _ops_evidence("quote-sample", "ontime-sample"))
        before = (_dump(sim), _dump(ops))
        child = subprocess.run([sys.executable, "-c", self.CHILD, str(sim), str(ops), str(FIX), str(manifest)],
                               cwd=ROOT, capture_output=True, text=True, timeout=120)
        self.assertEqual(child.returncode, 0, child.stderr)
        out = json.loads(child.stdout)
        self.assertEqual((out.pop("sim_stamp"), out.pop("ops_stamp")), ("simulated", None))
        self.assertEqual(out.pop("sim_read"), [["quote-sample", 2, 5]])       # JSON 往返后元组是列表
        self.assertEqual(out.pop("ops_reimport_leads_added"), 0)
        self.assertEqual(out.pop("ops_read"), ["iso-ops"])
        self.assertEqual(out, dict.fromkeys(out, "refused"))
        self.assertEqual((_dump(sim), _dump(ops)), before)       # 被拒的方向零污染；复导不改变库内容


class SimulatedDemoTests(unittest.TestCase):
    """正常演示：V1 样例在模拟库里读数不变；界面如实写模拟；应当被拒的 7 份照旧被拒。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-iso-demo-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.base = Path(cls._tmp.name)
        cls.sim = _simulated(cls.base)
        demand_pilot.import_batch(cls.sim, FIX / "batch-quote-sample.json", now=NOW, simulation=True)
        for name in DEMO_FILES:
            demand_pilot.import_lead_evidence(cls.sim, FIX / "evidence" / f"{name}.json", now=NOW, simulation=True)

    def test_v1_sample_still_reads_two_of_five(self):
        # 通过验证 3 = 按时成功 2 + 超期推进 1（有买家推进记录的线索数）；报价率的分子只算按时成功的 2 条
        states = demand_pilot.list_states(self.sim, as_of=NOW, simulation=True)
        self.assertEqual([(s["batch_id"], s["data_class"], s["buyer_confirmed"], s["validated"], s["quote_rate"])
                          for s in states], [("quote-sample", "simulated", 5, 3, demand_pilot.rate_block(2, 5, 0, 1))])

    def test_reimport_changes_nothing(self):
        before = _dump(self.sim)
        again = demand_pilot.import_batch(self.sim, FIX / "batch-quote-sample.json", now=NOW, simulation=True)
        self.assertEqual(again["actions"]["leads_added"], 0)
        for name in DEMO_FILES:
            actions = demand_pilot.import_lead_evidence(
                self.sim, FIX / "evidence" / f"{name}.json", now=NOW, simulation=True)["actions"]
            self.assertEqual(actions["events_added"], 0, name)
        self.assertEqual(_dump(self.sim), before)

    def test_rejected_samples_change_nothing(self):
        before = _dump(self.sim)
        rejected = sorted((FIX / "rejected").glob("*.json"))
        self.assertEqual(len(rejected), 7)
        for path in rejected:
            with self.subTest(path.name), self.assertRaises(REFUSED):
                demand_pilot.import_lead_evidence(self.sim, path, now=NOW, simulation=True)
        self.assertEqual(_dump(self.sim), before)

    def test_pages_are_labelled_as_simulated(self):
        pages = (demand_pilot.render_index(self.sim, simulation=True),
                 demand_pilot.render_batch(self.sim, "quote-sample", simulation=True),
                 demand_pilot.render_detail(self.sim, "quote-sample", "ontime-sample", simulation=True))
        for page in pages:
            self.assertIn("模拟数据", page)
            self.assertIn("simulated", page)
            for operational in ("真实运营记录 · 只记录不推进", "operational · 真实运营记录"):
                self.assertNotIn(operational, page)
        self.assertIn("需求线索 · 模拟批次", pages[0])
        self.assertIn("simulated · 模拟数据（合成样例）", pages[1])
        self.assertIn("限时有效报价率 2/5（40.0%）", pages[1])

    def test_operational_pages_are_unchanged(self):
        ops = _operational(self.base, "ops.sqlite")
        demand_pilot.import_batch(ops, _write(self.base, "ops-manifest.json", _ops_manifest()), now=NOW)
        index, batch, detail = (demand_pilot.render_index(ops), demand_pilot.render_batch(ops, "iso-ops"),
                                demand_pilot.render_detail(ops, "iso-ops", "lead-a"))
        for page in (index, batch, detail):
            self.assertNotIn("模拟数据", page)
            self.assertNotIn("simulated · 模拟数据", page)
        for page in (index, batch):                       # 与改动前一样：详情页本来就没有类别徽标
            self.assertIn("真实运营记录 · 只记录不推进", page)


class ServiceTests(unittest.TestCase):
    """路由层：普通服务对模拟库的需求页与需求写入都拒绝；只有 simulate 置了标记的服务读写得通。"""

    def _build(self, simulated):
        tmp = tempfile.TemporaryDirectory(prefix="pigsy-iso-service-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        shutil.copytree(ROOT / "fixtures" / "web-demo", base / "web-demo")
        store = webstore.Store(base / "web-demo", "replay")
        self.assertEqual(store.startup()["fatal"], [])
        db = _simulated(base) if simulated else _operational(base)
        wb = workbench.WorkbenchStore(db, ROOT, extra_roots=(base,))
        self.addCleanup(wb.close)
        return web.App(store, workbench=wb), base

    def _get(self, app, path):
        status, _ctype, body = app.get(path, "127.0.0.1:8765")
        return status, body.decode("utf-8")

    def _post(self, app, route, field, value):
        status, _ctype, body = app.post(route, "127.0.0.1:8765", urlencode({field: value}).encode("utf-8"), {})
        return status, json.loads(body.decode("utf-8"))

    def test_normal_service_refuses_a_simulated_library(self):
        app, _base = self._build(simulated=True)
        before = _dump(app.workbench.db_path)
        status, body = self._get(app, "/demand-pilot?format=json")
        self.assertEqual((status, json.loads(body)["ok"], "模拟库" in json.loads(body)["error"]), (409, False, True))
        for path in ("/demand-pilot", "/demand-pilot/quote-sample", "/demand-pilot/quote-sample/ontime-sample"):
            with self.subTest(path=path):
                status, body = self._get(app, path)
                self.assertEqual(status, 409)
                self.assertIn("不提供运营读数", body)
                self.assertIn("模拟库", body)
        for route, field, value in (("/demand-pilot/import", "data_file", str(FIX / "batch-quote-sample.json")),
                                    ("/demand-pilot/import-evidence", "evidence_file",
                                     str(FIX / "evidence/ontime-sample.json"))):
            with self.subTest(route=route):
                self.assertEqual(self._post(app, route, field, value), (409, {"ok": False, "error": mock.ANY}))
        self.assertEqual(_dump(app.workbench.db_path), before)

    def test_simulate_entry_reads_and_writes_only_simulated_data(self):
        app, base = self._build(simulated=True)
        app.demand_simulation = True                     # simulate 命令给它的服务置的标记，普通服务没有
        self.assertEqual(self._get(app, "/demand-pilot?format=json"),
                         (200, json.dumps({"data_class": "simulated", "batches": []}, ensure_ascii=False)))
        status, payload = self._post(app, "/demand-pilot/import", "data_file", str(FIX / "batch-quote-sample.json"))
        self.assertEqual((status, payload["data_class"], payload["leads"]), (200, "simulated", 5))
        status, payload = self._post(app, "/demand-pilot/import-evidence", "evidence_file",
                                     str(FIX / "evidence/ontime-sample.json"))
        self.assertEqual((status, payload["buyer_confirmed"]), (200, 1))
        status, body = self._get(app, "/demand-pilot")
        self.assertEqual((status, "模拟数据" in body), (200, True))
        before = _dump(app.workbench.db_path)
        # 运营数据进不了模拟库：仓库里的运营清单，和测试自造的运营清单与证据
        for path in (demand_pilot.DATA_FILE, _write(base, "ops-manifest.json", _ops_manifest())):
            with self.subTest(path=path.name):
                status, payload = self._post(app, "/demand-pilot/import", "data_file", str(path))
                self.assertEqual((status, payload["ok"]), (409, False))
        status, payload = self._post(app, "/demand-pilot/import-evidence", "evidence_file",
                                     str(_write(base, "ops-evidence.json", _ops_evidence())))
        self.assertEqual((status, payload["ok"]), (409, False))
        self.assertEqual(_dump(app.workbench.db_path), before)

    def test_normal_service_keeps_importing_operational_data(self):
        app, base = self._build(simulated=False)
        manifest = _write(base, "ops-manifest.json", _ops_manifest())
        status, payload = self._post(app, "/demand-pilot/import", "data_file", str(manifest))
        self.assertEqual((status, payload["batch_id"], payload["data_class"]), (200, "iso-ops", "operational"))
        status, body = self._get(app, "/demand-pilot?format=json")
        self.assertEqual([(b["batch_id"], b["data_class"]) for b in json.loads(body)["batches"]], [("iso-ops", "operational")])
        status, body = self._get(app, "/demand-pilot")
        self.assertEqual((status, "真实运营记录 · 只记录不推进" in body), (200, True))


class CliTests(unittest.TestCase):
    """真实子进程的 simulate 命令：自动新建隔离库、重启重开、拒绝运营库与项目目录内的路径。"""

    def _cli(self, *args):
        return subprocess.run([sys.executable, "-m", "pigsy_scout.demand_pilot", *args],
                              cwd=ROOT, capture_output=True, text=True, timeout=120)

    def _start(self, *extra):
        proc = subprocess.Popen([sys.executable, "-m", "pigsy_scout.demand_pilot", "simulate", *extra], cwd=ROOT,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(self._stop, proc)
        lines = []
        proc.reader = threading.Thread(target=lambda: lines.extend(proc.stdout), daemon=True)   # 逐行收，不等 EOF
        proc.reader.start()
        banner, deadline = [], time.monotonic() + 60
        while len(banner) < 2 and proc.poll() is None and time.monotonic() < deadline:
            banner = [line for line in lines if line.startswith(("需求模拟", "需求线索："))]
            time.sleep(0.1)
        self.assertEqual(len(banner), 2, "".join(lines))      # 进程退出或超时：带出已有的全部输出
        return proc, Path(banner[0].rsplit("：", 1)[1].strip()), re.search(r"http://127\.0\.0\.1:\d+", banner[1]).group(0)

    @staticmethod
    def _stop(proc):
        if proc.poll() is None:
            proc.terminate()
        proc.reader.join(timeout=60)                    # 先等收输出的线程读到 EOF，再关管道
        proc.wait(timeout=60)
        proc.stdout.close()

    def test_simulate_default_creates_a_fresh_temp_library(self):
        proc, sim, url = self._start()
        self.addCleanup(shutil.rmtree, sim.parent, ignore_errors=True)
        self.addCleanup(self._stop, proc)                # 后登记的先清理：先停服务，再删它自己的临时目录
        self.assertFalse(demand_pilot._inside(sim, ROOT))
        self.assertTrue(sim.parent.name.startswith("pigsy-demand-simulated."))
        self.assertEqual(_class_of(sim), "simulated")
        status = self._cli("status", "--url", url)
        self.assertEqual((status.returncode, json.loads(status.stdout)), (0, {"data_class": "simulated", "batches": []}))

    def test_simulate_refuses_then_restarts_its_own_library(self):
        tmp = tempfile.TemporaryDirectory(prefix="pigsy-iso-cli-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        ops = _operational(base / "ops.sqlite")
        demand_pilot.import_batch(ops, _write(base, "ops-manifest.json", _ops_manifest()), now=NOW)
        before = _dump(ops)
        for path in (ops, ROOT / "data" / "iso-must-not-exist" / "sim.sqlite"):
            with self.subTest(path=path.name):
                refused = self._cli("simulate", "--workbench-db", str(path))
                self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
                self.assertIn("错误：", refused.stderr)
        self.assertFalse((ROOT / "data" / "iso-must-not-exist").exists())
        self.assertEqual(_dump(ops), before)
        proc, sim, url = self._start("--workbench-db", str(base / "sim" / "sim.sqlite"))
        self.addCleanup(self._stop, proc)
        self.assertFalse(demand_pilot._inside(sim, ROOT))
        imported = self._cli("import", "--url", url, "--data-file", str(FIX / "batch-quote-sample.json"))
        self.assertEqual((imported.returncode, json.loads(imported.stdout)["leads"]), (0, 5))
        refused = self._cli("import", "--url", url, "--data-file", str(demand_pilot.DATA_FILE))
        self.assertEqual((refused.returncode, "运营清单只能进运营库" in refused.stderr), (2, True))
        self._stop(proc)
        # 重启：同一个库由 simulate 重开，类别与数据都在
        proc, again, url = self._start("--workbench-db", str(sim))
        self.addCleanup(self._stop, proc)
        self.assertEqual(again, sim)
        status = self._cli("status", "--url", url)
        self.assertEqual([(b["batch_id"], b["data_class"], b["leads"]) for b in json.loads(status.stdout)["batches"]],
                         [("quote-sample", "simulated", 5)])


if __name__ == "__main__":
    unittest.main()
