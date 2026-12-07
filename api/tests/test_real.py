"""mode=real 的只读接入：全部用合成数据（api/tests/synthetic.py，模拟性质），不读取任何真实来源。

覆盖：成熟正例与 metrics.py 逐项一致、重复报价、未成熟、零分母、跨批去重、跨页详情、列表汇总下钻同口径、
缺库与部分不可用、不混入样例、只读、错误与失败摘要脱敏。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

from pigsy_scout import metrics

from api.app import create_app
from api import real
from api.real import RealError
from api.tests import synthetic
from api.tests.support import Server

DIST = Path(tempfile.gettempdir()) / "pigsy-ui2-api-dist-does-not-exist"
SIDECARS = ("-wal", "-shm", "-journal")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sidecars(root: Path) -> list[str]:
    return sorted(p.name for p in root.iterdir() if p.name.endswith(SIDECARS))


class RealCase(unittest.TestCase):
    """两个合成批次：成熟批 5 条线索（3 条确认、2 条限时有效报价），未成熟批 2 条。"""

    mature_id, early_id = "simm", "sime"

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        cls.data = cls.root / "data"
        cls.data.mkdir()
        cls.mature = synthetic.build_batch(cls.data, cls.mature_id, cutoff=synthetic.MATURE_CUTOFF, count=5,
                                           with_tasks=True)
        cls.early = synthetic.build_batch(cls.data, cls.early_id, cutoff=synthetic.EARLY_CUTOFF, count=2,
                                          with_tasks=False)
        cls.workbench = cls.data / "workbench.sqlite"
        synthetic.build_workbench(cls.workbench)
        cls.config = cls.write_config(workbench=True)
        cls.server = cls.serve(cls.config)

    @classmethod
    def serve(cls, config) -> Server:
        return Server(dist=DIST, app=create_app(real_config=config)).start()

    @classmethod
    def stop(cls, server: Server) -> None:
        server.stop()

    @classmethod
    def write_config(cls, *, workbench: bool | str = True, batches=None, name="real.json") -> Path:
        entries = batches if batches is not None else [
            {"id": cls.mature_id, "label": "模拟成熟批", "snapshot": cls.mature[0].name, "db": cls.mature[1].name},
            {"id": cls.early_id, "label": "模拟未成熟批", "snapshot": cls.early[0].name, "db": cls.early[1].name},
        ]
        body = {"batches": entries}
        if workbench is True:
            body["workbench_db"] = cls.workbench.name
        elif workbench is not False:
            body["workbench_db"] = workbench
        path = cls.data / name
        path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        return path

    @classmethod
    def tearDownClass(cls):
        cls.stop(cls.server)
        cls._tmp.cleanup()

    @classmethod
    def get(cls, path, server: Server | None = None):
        status, headers, body = (server or cls.server).raw(quote(path, safe="/?=&%"))
        return status, json.loads(body) if headers.get("content-type", "").startswith("application/json") else body


class NotConfiguredTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server(dist=DIST).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    @classmethod
    def get(cls, path):
        status, headers, body = cls.server.raw(path)
        return status, json.loads(body)

    def test_real_is_refused_with_reason_and_demo_still_works(self):
        for path in ("/api/v1/overview?mode=real", "/api/v1/opportunities?mode=real",
                     "/api/v1/opportunities/anything?mode=real", "/api/v1/scouts?mode=real",
                     "/api/v1/metrics?mode=real"):
            with self.subTest(path=path):
                status, body = self.get(path)
                self.assertEqual(status, 503)
                self.assertEqual(body["error"]["code"], "real_not_configured")
                self.assertEqual(sorted(body["error"]), ["code", "message", "request_id"])
                self.assertTrue(body["error"]["request_id"])
        status, body = self.get("/api/v1/overview?mode=demo")
        self.assertEqual((status, body["meta"]["mode"]), (200, "demo"))


class ConfigTest(unittest.TestCase):
    def test_unreadable_config_names_the_code_only(self):
        root = Path(tempfile.mkdtemp())
        secret = root / "secret-place"
        secret.mkdir()
        for content in (None, "not json", '{"batches": []}', '{"batches": [{"id": "Bad Id"}]}',
                        '{"batches": [{"id": "a", "snapshot": "s.json", "db": "d.sqlite"},'
                        ' {"id": "a", "snapshot": "s.json", "db": "d.sqlite"}]}'):
            path = secret / "real.json"
            if content is not None:
                path.write_text(content, encoding="utf-8")
            with self.subTest(content=content), self.assertRaises(RealError) as caught:
                create_app(real_config=path)
            self.assertEqual(caught.exception.code, "config_unreadable")
            self.assertNotIn("secret-place", str(caught.exception))


class MetricsTest(RealCase):
    def stored(self, which):
        return json.loads(which[0].read_text(encoding="utf-8"))

    def test_mature_batch_equals_metrics_report_item_by_item(self):
        status, body = self.get("/api/v1/metrics?mode=real")
        self.assertEqual(status, 200)
        self.assertEqual(body["meta"]["mode"], "real")
        data = body["data"]
        self.assertEqual(data["data_origin"], "operational")
        batch = next(b for b in data["batches"] if b["batch_id"] == self.mature_id)
        stored = self.stored(self.mature)
        report, bundle = stored["report"], stored["bundle"]
        for key in ("confirmation", "contacted_confirmation", "quote"):
            for field in ("numerator", "denominator", "rate"):
                self.assertEqual(batch[key][field], report[key][field], f"{key}.{field}")
        for field, source in (("leads", "leads"), ("matured", "matured"), ("immature", "immatured"),
                              ("contacted", "contacted"), ("contacted_confirmed", "contacted_confirmed"),
                              ("confirmed", "confirmed"), ("quote_immature", "quote_immature")):
            self.assertEqual(batch[field], report["counts"][source], field)
        self.assertEqual(batch["quote"]["buckets"], report["quote"]["buckets"])
        self.assertEqual((batch["cutoff"], batch["observation_hours"], batch["quote_hours"], batch["pooled_from"],
                          batch["pooled_to"]), (bundle["cutoff"], stored["observation_hours"], stored["quote_hours"],
                                                 stored["pooled_from"], stored["pooled_to"]))
        # 成熟正例（合成）：确认率 3/5，已联系确认率 3/4，限时有效报价率 2/3
        self.assertEqual((batch["confirmation"]["numerator"], batch["confirmation"]["denominator"]), (3, 5))
        self.assertEqual(batch["confirmation"]["rate"], 0.6)
        self.assertEqual((batch["contacted_confirmation"]["numerator"], batch["contacted_confirmation"]["denominator"]),
                         (3, 4))
        self.assertEqual((batch["quote"]["numerator"], batch["quote"]["denominator"]), (2, 3))
        self.assertEqual([b[key]["state"] for b in (batch,) for key in ("confirmation", "contacted_confirmation",
                                                                        "quote")], ["ok"] * 3)
        # 第二条线索有两份相同报价：仍只计 1 条成功、1 个需求
        self.assertEqual(batch["quote"]["buckets"]["success"], 2)
        self.assertEqual(batch["leads"], 5)

    def test_groups_match_metrics_evaluate_with_the_same_filters(self):
        _, body = self.get("/api/v1/metrics?mode=real")
        stored = self.stored(self.mature)
        for batch in body["data"]["batches"]:
            snap = self.stored(self.mature if batch["batch_id"] == self.mature_id else self.early)
            for key, argument in (("source", "source"), ("config_version", "config_version")):
                for group in batch[f"by_{key}"]:
                    again = metrics.evaluate(snap["bundle"], observation_hours=snap["observation_hours"],
                                             quote_hours=snap["quote_hours"], pooled_from=snap["pooled_from"],
                                             pooled_to=snap["pooled_to"], **{argument: group[key]})
                    self.assertEqual(group["leads"], again["counts"]["leads"], (key, group[key]))
                    for field in ("confirmation", "contacted_confirmation", "quote"):
                        for name in ("numerator", "denominator"):
                            self.assertEqual(group[field][name], again[field][name], (key, group[key], field, name))
                    self.assertEqual(group["immature"], again["counts"]["immatured"])
                    self.assertEqual(group["quote"]["immature"], again["counts"]["quote_immature"])

    def test_total_sums_leads_and_never_averages_batch_rates(self):
        _, body = self.get("/api/v1/metrics?mode=real")
        batches = {b["batch_id"]: b for b in body["data"]["batches"]}
        total = body["data"]["total"]
        self.assertEqual(total["leads"], batches[self.mature_id]["leads"] + batches[self.early_id]["leads"])
        self.assertEqual((total["confirmation"]["numerator"], total["confirmation"]["denominator"]), (3, 5))
        self.assertEqual(total["confirmation"]["rate"], 0.6)  # 等于 3/5，不是两批比率的平均
        self.assertEqual((total["quote"]["numerator"], total["quote"]["denominator"], total["quote"]["rate"]),
                         (2, 3, batches[self.mature_id]["quote"]["rate"]))
        self.assertEqual((total["immature"], total["matured"]), (2, 5))

    def test_immature_batch_has_no_data_not_zero(self):
        _, body = self.get(f"/api/v1/metrics?mode=real&batch_id={self.early_id}")
        data = body["data"]
        self.assertEqual([b["batch_id"] for b in data["batches"]], [self.early_id])
        batch = data["batches"][0]
        self.assertEqual((batch["leads"], batch["matured"], batch["immature"]), (2, 0, 2))
        for key in ("confirmation", "contacted_confirmation", "quote"):
            self.assertEqual((batch[key]["numerator"], batch[key]["denominator"], batch[key]["rate"]), (0, 0, None))
            self.assertEqual(batch[key]["state"], "no_data")
        self.assertEqual(data["total"]["confirmation"]["state"], "no_data")

    def test_filters_and_unknown_batch(self):
        _, body = self.get("/api/v1/metrics?mode=real")
        data = body["data"]
        for key in ("source", "config_version"):
            for group in data[f"by_{key}"]:
                _, filtered = self.get(f"/api/v1/metrics?mode=real&{key}={group[key]}")
                self.assertEqual(filtered["data"]["total"]["leads"], group["leads"], (key, group[key]))
                self.assertEqual(filtered["data"]["total"]["confirmation"]["denominator"],
                                 group["confirmation"]["denominator"])
        self.assertEqual(sum(g["leads"] for g in data["by_config_version"]), data["total"]["leads"])
        status, body = self.get("/api/v1/metrics?mode=real&batch_id=nope")
        self.assertEqual((status, body["error"]["code"]), (422, "batch_unknown"))
        self.assertEqual(self.get("/api/v1/metrics?mode=demo")[0], 422)
        self.assertEqual(self.get("/api/v1/metrics")[0], 422)


class OpportunitiesTest(RealCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # 第五条线索筛选通过、第四条被淘汰：筛选通过不是买家确认
        cls.mature_db = cls.mature[1]
        synthetic.set_screening(cls.mature_db, f"ocds-sim-ui3-{cls.mature_id}-5", "pass")
        synthetic.set_screening(cls.mature_db, f"ocds-sim-ui3-{cls.mature_id}-4", "reject")

    def listing(self, query=""):
        status, body = self.get(f"/api/v1/opportunities?mode=real{query}")
        self.assertEqual(status, 200)
        return body["data"]

    def test_status_comes_from_screening_and_buyer_confirmation(self):
        data = self.listing("&page_size=100")
        self.assertEqual(data["total"], 7)
        self.assertEqual(len(data["items"]), 7)
        by_batch = {}
        for item in data["items"]:
            by_batch.setdefault(item["batch_id"], []).append(item)
        mature = {item["id"]: item for item in by_batch[self.mature_id]}
        order = sorted(mature.values(), key=lambda item: item["title"])
        self.assertEqual([item["status"] for item in order],
                         ["verified", "verified", "verified", "rejected", "passed"])
        self.assertEqual([item["progress"]["confirmed"] for item in order], [True, True, True, False, False])
        self.assertEqual([item["screening"]["outcome"] for item in order][3:], ["reject", "pass"])
        # 前两条线索有买家推进，任务已关闭；第三条只有报价，任务仍在进行
        self.assertEqual([item["validation"]["outcome"] for item in order[:4]],
                         ["advanced", "advanced", "pending", "pending"])
        self.assertEqual([(item["validation"]["tasks"], item["validation"]["open"]) for item in order],
                         [(1, 0), (1, 0), (1, 1), (1, 1), (0, 0)])
        self.assertTrue(all(item["path_type"] == "procurement" for item in order))
        self.assertTrue(all(item["buyer"].startswith("模拟采购单位") for item in order))

    def test_list_overview_and_detail_share_one_population(self):
        listing = self.listing("&page_size=100")
        _, overview = self.get("/api/v1/overview?mode=real")
        data = overview["data"]
        funnel = data["funnel"]
        self.assertEqual(funnel["entered"], listing["total"])
        self.assertEqual(funnel["verified"], 3)
        self.assertEqual(funnel["rejected"], 1)
        self.assertEqual(funnel["passed"], 4)  # 含 verified，沿用已确认口径
        self.assertEqual(funnel["pending"], 2)
        self.assertEqual(funnel["entered"], sum(funnel[k] for k in ("pending", "rejected")) + funnel["passed"])
        self.assertEqual(data["active_count"], funnel["entered"] - funnel["rejected"])
        self.assertEqual(data["pending_count"], funnel["pending"])
        self.assertEqual(data["leads"], listing["total"])
        self.assertEqual(data["new_today"], 0)
        self.assertEqual(overview["meta"]["as_of"], synthetic.MATURE_CUTOFF)
        self.assertEqual(len(data["tasks"]), 4)
        for item in listing["items"]:
            status, body = self.get(f"/api/v1/opportunities/{item['id']}?mode=real")
            self.assertEqual(status, 200)
            detail = body["data"]
            for key in ("id", "title", "status", "summary", "created_at", "screening", "validation", "progress"):
                self.assertEqual(detail[key], item[key], key)

    def test_detail_reaches_items_outside_the_current_page_and_filter(self):
        first = self.listing("&page_size=2")
        second = self.listing("&page_size=2&page=2")
        self.assertEqual(len(first["items"]), 2)
        outside = second["items"][0]["id"]
        self.assertNotIn(outside, [item["id"] for item in first["items"]])
        status, body = self.get(f"/api/v1/opportunities/{outside}?mode=real")
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["id"], outside)
        # 换一个把它排除掉的筛选，深链仍然能打开
        other = "pending" if body["data"]["status"] != "pending" else "verified"
        self.assertNotIn(outside, [item["id"] for item in self.listing(f"&page_size=100&status={other}")["items"]])
        self.assertEqual(self.get(f"/api/v1/opportunities/{outside}?mode=real")[0], 200)

    def test_detail_exposes_history_without_sensitive_task_fields(self):
        item = next(i for i in self.listing("&page_size=100")["items"] if i["status"] == "rejected")
        detail = self.get(f"/api/v1/opportunities/{item['id']}?mode=real")[1]["data"]
        self.assertEqual([d["outcome"] for d in detail["decisions"]], ["reject"])
        self.assertEqual(sorted(detail["tasks"][0]), ["closed_at", "due_at", "kind", "opened_at", "outcome",
                                                       "quote_deadline_hours", "status", "task_id"])
        text = json.dumps(detail, ensure_ascii=False)
        for forbidden in ("owner", "payer_keys", "question", "raw_json", "inputs_path", "config_path", ".sqlite",
                          str(self.root)):
            self.assertNotIn(forbidden, text)
        self.assertTrue(detail["evidence"][0]["release_id"])

    def test_filters_sort_and_pagination(self):
        data = self.listing(f"&batch_id={self.mature_id}&status=verified")
        self.assertEqual((data["total"], [i["status"] for i in data["items"]]), (3, ["verified"] * 3))
        self.assertEqual(self.listing("&q=模拟采购单位 sime-1")["total"], 1)
        self.assertEqual(self.listing("&q=不存在的词")["total"], 0)
        self.assertEqual(self.listing("&active_only=true&page_size=100")["total"], 6)
        self.assertEqual(self.listing("&path_type=creator")["total"], 0)
        titles = [i["title"] for i in self.listing("&sort=title&order=asc&page_size=100")["items"]]
        self.assertEqual(titles, sorted(titles))
        self.assertEqual(self.listing("&page=99")["items"], [])
        self.assertEqual(self.listing("&page=99")["total"], 7)
        self.assertEqual([s["status"] for s in data["batches"]], ["ok", "ok"])
        status, body = self.get("/api/v1/opportunities?mode=real&batch_id=nope")
        self.assertEqual((status, body["error"]["code"]), (422, "batch_unknown"))

    def test_cross_batch_duplicate_demand_is_counted_once(self):
        config = self.write_config(batches=[
            {"id": "dupa", "snapshot": self.mature[0].name, "db": self.mature[1].name},
            {"id": "dupb", "snapshot": self.mature[0].name, "db": self.mature[1].name},
        ], name="dup.json")
        server = self.serve(config)
        try:
            _, metrics_body = self.get("/api/v1/metrics?mode=real", server)
            total = metrics_body["data"]["total"]
            self.assertEqual((total["leads"], total["cross_batch_merged"]), (5, 5))
            self.assertEqual((total["confirmation"]["numerator"], total["confirmation"]["denominator"]), (3, 5))
            listing = self.get("/api/v1/opportunities?mode=real&page_size=100", server)[1]["data"]
            self.assertEqual((listing["total"], len({i["id"] for i in listing["items"]})), (5, 5))
            self.assertEqual({i["batch_id"] for i in listing["items"]}, {"dupa"})
        finally:
            self.stop(server)


class AvailabilityTest(RealCase):
    def test_one_broken_batch_is_reported_and_the_rest_still_served(self):
        config = self.write_config(batches=[
            {"id": "okay", "snapshot": self.early[0].name, "db": self.early[1].name},
            {"id": "gone", "snapshot": "missing-snapshot.json", "db": self.early[1].name},
        ], workbench=False, name="partial.json")
        server = self.serve(config)
        try:
            data = self.get("/api/v1/opportunities?mode=real", server)[1]["data"]
            self.assertEqual(data["total"], 2)
            self.assertEqual([(s["batch_id"], s["status"], s["leads"]) for s in data["batches"]],
                             [("okay", "ok", 2), ("gone", "unavailable", None)])
            gone = data["batches"][1]
            self.assertEqual((gone["reason_code"], gone["cutoff"]), ("snapshot_unreadable", None))
            self.assertIn("快照", gone["reason"])
            overview = self.get("/api/v1/overview?mode=real", server)[1]["data"]
            self.assertEqual((overview["active_scouts"], overview["total_scouts"], overview["scouts_state"]),
                             (None, None, "unavailable"))
            self.assertEqual(overview["scouts_reason_code"], "workbench_unreadable")
            self.assertEqual([s["status"] for s in overview["sources"]], ["ok", "error"])
            report = self.get("/api/v1/metrics?mode=real", server)[1]["data"]
            self.assertEqual(report["total"]["leads"], 2)
            self.assertEqual([s["batch_id"] for s in report["unavailable"]], ["gone"])
        finally:
            self.stop(server)

    def test_all_batches_broken_is_503_and_never_falls_back_to_samples(self):
        config = self.write_config(batches=[
            {"id": "gone", "snapshot": "missing.json", "db": "missing.sqlite"}], name="broken.json")
        server = self.serve(config)
        try:
            for path in ("/api/v1/overview?mode=real", "/api/v1/opportunities?mode=real",
                         "/api/v1/metrics?mode=real"):
                with self.subTest(path=path):
                    status, body = self.get(path, server)
                    self.assertEqual((status, body["error"]["code"]), (503, "real_unavailable"))
                    self.assertNotIn("data", body)
                    self.assertNotIn(str(self.root), json.dumps(body))
            # 批次全部不可用不影响探测：运营库可读就照常返回，as_of 是读取时刻而非冻结截止
            status, scouts = self.get("/api/v1/scouts?mode=real", server)
            self.assertEqual((status, scouts["data"]["total"], scouts["meta"]["mode"]), (200, 2, "real"))
            self.assertRegex(scouts["meta"]["as_of"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        finally:
            self.stop(server)

    def test_tampered_snapshot_is_refused_as_mismatch(self):
        tampered = self.data / "tampered-snapshot.json"
        snap = json.loads(self.mature[0].read_text(encoding="utf-8"))
        snap["report"]["confirmation"]["numerator"] += 1
        tampered.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
        config = self.write_config(batches=[
            {"id": "tampered", "snapshot": tampered.name, "db": self.mature[1].name},
            {"id": self.early_id, "snapshot": self.early[0].name, "db": self.early[1].name},
        ], workbench=False, name="tampered.json")
        server = self.serve(config)
        try:
            states = self.get("/api/v1/opportunities?mode=real", server)[1]["data"]["batches"]
            self.assertEqual([(s["batch_id"], s["reason_code"]) for s in states],
                             [("tampered", "snapshot_mismatch"), (self.early_id, None)])
        finally:
            self.stop(server)

    def test_real_never_contains_demo_samples_and_ids_do_not_cross_modes(self):
        listing = self.get("/api/v1/opportunities?mode=real&page_size=100")[1]
        self.assertEqual(listing["meta"]["mode"], "real")
        self.assertNotIn("demo-opp", json.dumps(listing))
        self.assertNotIn("demo-scout", json.dumps(self.get("/api/v1/overview?mode=real")[1]))
        real_id = listing["data"]["items"][0]["id"]
        self.assertEqual(self.get(f"/api/v1/opportunities/{real_id}?mode=demo")[0], 404)
        self.assertEqual(self.get("/api/v1/opportunities/demo-opp-001?mode=real")[0], 404)
        self.assertEqual(self.get("/api/v1/opportunities/demo-opp-001?mode=demo")[0], 200)
        self.assertNotIn("模拟采购单位", json.dumps(self.get("/api/v1/opportunities?mode=demo")[1],
                                                 ensure_ascii=False))


class DedupeTest(unittest.TestCase):
    @staticmethod
    def lead(ocid, lot, pooled, verified=True):
        return {"ocid": ocid, "round_id": ocid if verified else "*", "lot_id": lot, "lot_verified": verified,
                "first_pooled_at": pooled, "lead_key": json.dumps([ocid, lot])}

    def test_lots_of_one_notice_stay_separate_and_shared_lot_merges_across_batches(self):
        early = BatchStub("early")
        late = BatchStub("late")
        early.leads = [self.lead("ocds-1", "1", "2026-12-01T04:00:00Z"), self.lead("ocds-1", "2", "2026-12-01T04:00:00Z"),
                       self.lead("ocds-2", "1", "2026-12-01T04:00:00Z")]
        late.leads = [self.lead("ocds-2", "1", "2026-12-01T05:00:00Z"), self.lead("ocds-3", "1", "2026-12-01T05:00:00Z")]
        rows, merged = real._dedupe([early, late])
        self.assertEqual(merged, 1)
        # 同一公告的两个标段是两项需求；两批都有的那个标段只留一份，归入池更早的批次
        self.assertEqual([(batch.name, lead["ocid"], lead["lot_id"]) for batch, lead in rows],
                         [("early", "ocds-1", "1"), ("early", "ocds-1", "2"), ("early", "ocds-2", "1"),
                          ("late", "ocds-3", "1")])
        self.assertNotEqual(real.opportunity_id("early", rows[0][1]["lead_key"]),
                            real.opportunity_id("early", rows[1][1]["lead_key"]))


class BatchStub:
    def __init__(self, name: str) -> None:
        self.name = name
        self.source = SimpleNamespace(batch_id=name)
        self.leads = []


class GuardTest(RealCase):
    """真实模式只认经核对的运营数据；混合配置、截止后的决定、被改动的库都不能污染真实结果。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.simulated = synthetic.build_batch(cls.data, "sims", cutoff=synthetic.EARLY_CUTOFF, count=2,
                                              with_tasks=False, data_class="simulated")

    def one(self, source, reason):
        loaded = real._load_batch(source)
        self.assertEqual(loaded, reason)

    def test_simulated_snapshot_is_refused_with_reason(self):
        sim = real.BatchSource("sims", "sims", self.simulated[0], self.simulated[1])
        self.assertEqual(json.loads(self.simulated[0].read_text(encoding="utf-8"))["bundle"]["data_class"],
                         "simulated")
        self.one(sim, "snapshot_not_operational")
        for path in ("/api/v1/overview?mode=real", "/api/v1/opportunities?mode=real", "/api/v1/metrics?mode=real"):
            with self.subTest(path=path):
                config = self.write_config(batches=[{"id": "sims", "snapshot": self.simulated[0].name,
                                                     "db": self.simulated[1].name}], name="simulated.json")
                server = self.serve(config)
                try:
                    status, body = self.get(path, server)
                    self.assertEqual((status, body["error"]["code"]), (503, "real_unavailable"))
                    self.assertNotIn("data", body)
                finally:
                    self.stop(server)

    def test_mixed_config_leaves_the_operational_batch_untouched(self):
        real_entry = {"id": self.mature_id, "snapshot": self.mature[0].name, "db": self.mature[1].name}
        sim_entry = {"id": "sims", "snapshot": self.simulated[0].name, "db": self.simulated[1].name}
        mixed_server = self.serve(self.write_config(batches=[sim_entry, real_entry], name="mixed.json"))
        alone_server = self.serve(self.write_config(batches=[real_entry], name="alone.json"))
        try:
            mixed, alone = (self.get("/api/v1/metrics?mode=real", server)[1] for server in (mixed_server, alone_server))
            for body in (mixed, alone):
                body["data"].pop("unavailable")  # 混合配置多出的只是「模拟批次不可用」这一项说明
            self.assertEqual(mixed, alone)
            listing = self.get("/api/v1/opportunities?mode=real&page_size=100", mixed_server)[1]
            self.assertEqual((listing["data"]["total"], listing["data"]["data_origin"]), (5, "operational"))
            self.assertEqual({i["batch_id"] for i in listing["data"]["items"]}, {self.mature_id})
            self.assertEqual([(s["batch_id"], s["reason_code"]) for s in listing["data"]["batches"]],
                             [("sims", "snapshot_not_operational"), (self.mature_id, None)])
            self.assertNotIn("sims-", json.dumps(listing))
        finally:
            self.stop(mixed_server)
            self.stop(alone_server)

    def test_snapshot_without_whitelist_or_with_unknown_shape_is_refused(self):
        for name, mutate, reason in (
            ("whitelist", lambda s: s["bundle"].pop("evidence_list"), "snapshot_unreadable"),  # 去掉后复算也失配
            ("nobundle", lambda s: s.pop("bundle"), "snapshot_unreadable"),
            ("noclass", lambda s: s["bundle"].pop("data_class"), "snapshot_unreadable"),
            ("unknown", lambda s: s.update(format="something-else/9"), "snapshot_unreadable"),
        ):
            snap = json.loads(self.early[0].read_text(encoding="utf-8"))
            mutate(snap)
            path = self.data / f"mutated-{name}.json"
            path.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
            with self.subTest(name=name):
                self.one(real.BatchSource(self.early_id, self.early_id, path, self.early[1]), reason)

    def test_decisions_recorded_after_cutoff_are_not_mixed_in(self):
        ocid = f"ocds-sim-ui3-{self.mature_id}-1"
        synthetic.set_screening(self.mature[1], ocid, "reject")  # 记录于截止前
        late = self.data / "late.sqlite"
        late.write_bytes(self.mature[1].read_bytes())
        with contextlib.closing(sqlite3.connect(late)) as conn:
            conn.execute("INSERT INTO rule_decisions (source, ocid, round_id, lot_id, rule_id, rule_version, "
                         "config_version, evaluated_at, recorded_at, outcome, reason_code, reason, evidence_refs) "
                         "VALUES ('find_tender', ?, '*', '*', 'sim-rule', '2.0.0', 'sim-ui3', '2026-12-25T00:00:00Z', "
                         "'2026-12-25T00:00:00Z', 'pass', 'late', '截止后补筛', '[]')", (ocid,))
            conn.commit()
        server = self.serve(self.write_config(batches=[{"id": self.mature_id, "snapshot": self.mature[0].name,
                                                        "db": late.name}], name="late.json"))
        try:
            items = self.get("/api/v1/opportunities?mode=real&page_size=100", server)[1]["data"]["items"]
            item = next(i for i in items if i["screening"]["rule_id"])
            self.assertEqual((item["screening"]["outcome"], item["screening"]["rule_version"]),
                             ("reject", "1.0.0"))
            decisions = self.get(f"/api/v1/opportunities/{item['id']}?mode=real", server)[1]["data"]["decisions"]
            self.assertEqual([d["reason_code"] for d in decisions], ["sim-reason"])
        finally:
            self.stop(server)

    def test_database_drift_after_freeze_makes_the_batch_unavailable(self):
        for name, statement in (("evidence", "UPDATE evidence SET raw_json = raw_json || ' '"),
                                ("task", "DELETE FROM validation_tasks WHERE task_id = "
                                 "(SELECT MIN(task_id) FROM validation_tasks)")):
            with self.subTest(name=name):
                drifted = self.data / f"drift-{name}.sqlite"
                drifted.write_bytes(self.mature[1].read_bytes())
                with contextlib.closing(sqlite3.connect(drifted)) as conn:
                    conn.execute(statement)
                    conn.commit()
                self.one(real.BatchSource(self.mature_id, self.mature_id, self.mature[0], drifted),
                         "snapshot_db_mismatch")


class ReadOnlyTest(RealCase):
    def test_requests_leave_every_source_byte_identical(self):
        files = [self.mature[0], self.mature[1], self.early[0], self.early[1], self.workbench]
        before = {f.name: digest(f) for f in files}
        directories = {f.parent: sidecars(f.parent) for f in files}
        for path in ("/api/v1/overview?mode=real", "/api/v1/opportunities?mode=real&page_size=1&page=3",
                     "/api/v1/opportunities?mode=real&q=x&sort=title", "/api/v1/scouts?mode=real",
                     "/api/v1/metrics?mode=real&source=find_tender", "/api/v1/metrics?mode=real&batch_id=nope",
                     "/api/v1/opportunities/none?mode=real"):
            self.assertIn(self.get(path)[0], (200, 404, 422), path)
        self.assertEqual({f.name: digest(f) for f in files}, before)
        self.assertEqual({f.parent: sidecars(f.parent) for f in files}, directories)
        self.assertTrue(all(not names for names in directories.values()))

    def test_missing_databases_are_not_created(self):
        config = self.write_config(batches=[
            {"id": "ghost", "snapshot": self.early[0].name, "db": "ghost.sqlite"}],
            workbench="ghost-workbench.sqlite", name="ghost.json")
        self.assertFalse((self.data / "ghost.sqlite").exists())
        server = self.serve(config)
        try:
            states = self.get("/api/v1/opportunities?mode=real", server)[1]["error"]
            self.assertEqual(states["code"], "real_unavailable")
            self.assertEqual(self.get("/api/v1/scouts?mode=real", server)[1]["error"]["code"],
                             "workbench_unreadable")
            self.assertEqual(self.get("/api/v1/metrics?mode=real", server)[0], 503)
        finally:
            self.stop(server)
        self.assertFalse((self.data / "ghost.sqlite").exists())
        self.assertFalse((self.data / "ghost-workbench.sqlite").exists())


class ScoutsTest(RealCase):
    def test_config_last_run_and_next_plan_are_separate_and_unknown_is_explicit(self):
        status, body = self.get("/api/v1/scouts?mode=real")
        self.assertEqual(status, 200)
        data = body["data"]
        self.assertEqual((data["state"], data["total"], data["enabled"]), ("ok", 2, 1))
        one, two = data["items"]
        self.assertEqual((one["config_enabled"], one["next_run_at"], one["last_run_status"]),
                         (True, "2026-12-08T01:00:00Z", "failed"))
        self.assertEqual(one["last_run"]["failure"], {"failed_steps": 1, "sources": ["discovery"]})
        self.assertEqual(one["version"]["version_tag"], "模拟版本")
        self.assertEqual(one["frequency"]["daily_at"], "09:00")
        self.assertEqual((two["config_enabled"], two["next_run_at"], two["last_run"], two["last_run_status"],
                          two["frequency"], two["schedule_state"]), (None, None, None, "unknown", None, None))

    def test_workbench_without_schedule_tables_reports_unknown(self):
        old = self.data / "old-workbench.sqlite"
        synthetic.build_old_workbench(old)
        config = self.write_config(batches=[{"id": self.early_id, "snapshot": self.early[0].name,
                                             "db": self.early[1].name}], workbench=old.name, name="old.json")
        server = self.serve(config)
        try:
            data = self.get("/api/v1/scouts?mode=real", server)[1]["data"]
            self.assertEqual((data["state"], data["total"], data["enabled"]), ("ok", 2, 0))
            self.assertTrue(all(i["config_enabled"] is None and i["last_run"] is None
                                and i["last_run_status"] == "unknown" and i["next_run_at"] is None
                                for i in data["items"]))
        finally:
            self.stop(server)
        bare = self.data / "bare.sqlite"
        with contextlib.closing(sqlite3.connect(bare)) as conn:
            conn.execute("CREATE TABLE other (x INTEGER)")
            conn.commit()
        server = self.serve(self.write_config(batches=[{"id": self.early_id, "snapshot": self.early[0].name,
                                                        "db": self.early[1].name}], workbench=bare.name, name="bare.json"))
        try:
            self.assertEqual(self.get("/api/v1/scouts?mode=real", server)[1]["error"]["code"], "workbench_unreadable")
        finally:
            self.stop(server)

    def test_failure_summary_does_not_leak_step_messages(self):
        text = json.dumps(self.get("/api/v1/scouts?mode=real")[1], ensure_ascii=False)
        for forbidden in ("secret-token", "/Users/sim", "summary_json", "owner"):
            self.assertNotIn(forbidden, text)

    def test_empty_workbench_is_a_real_zero_not_unknown(self):
        empty = self.data / "empty-workbench.sqlite"
        synthetic.build_workbench(empty)
        with contextlib.closing(sqlite3.connect(empty)) as conn:
            conn.execute("DELETE FROM scouts")
            conn.execute("DELETE FROM scout_schedule_runs")
            conn.commit()
        config = self.write_config(batches=[{"id": self.early_id, "snapshot": self.early[0].name,
                                             "db": self.early[1].name}], workbench=empty.name, name="empty.json")
        server = self.serve(config)
        try:
            data = self.get("/api/v1/scouts?mode=real", server)[1]["data"]
            self.assertEqual((data["state"], data["total"], data["items"]), ("ok", 0, []))
            overview = self.get("/api/v1/overview?mode=real", server)[1]["data"]
            self.assertEqual((overview["active_scouts"], overview["total_scouts"], overview["scouts_state"]),
                             (0, 0, "ok"))
        finally:
            self.stop(server)


if __name__ == "__main__":
    unittest.main()
