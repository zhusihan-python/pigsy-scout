"""路径 B · P1 任务 3「竞争与供给」离线测试（合成候选与合成目录结果，不含真实评论或真实目录调用）。"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import tempfile
import unittest
import urllib.parse
from pathlib import Path

from pigsy_scout import pathb_aggregate as agg, pathb_analysis, pathb_supply as sup, product_sources as ps, web, webstore
from tests import test_pathb_aggregate as agg_tests
from tests.test_pathb_comments import _setup_workbench
from tests.test_webviews import assert_balanced_html

NOW = "2026-12-06T12:00:00Z"
ITEM = "yt:UCcreator12345"


def _result(state, *, exact=(), similar=(), platform="amazon", data_class="operational", message="", requests=1):
    return {"platform": platform, "query": {"market": "US"}, "market_id": "ATVPDKIKX0DER", "mode": "live",
            "data_class": data_class, "state": state, "message": message, "exact": list(exact), "similar": list(similar),
            "requests": [{}] * requests, "sales": "未知", "stock": "未知"}


def _hit(asin="B0TEST00001", price="19.99", offers=1):
    row = {"seller": "SellerId 1", "price": "未知" if price is None else f"{price} USD",
           "raw_amount": "" if price is None else price, "currency": "" if price is None else "USD", "missing": []}
    return {"asin": asin, "title": f"Storage Jig {asin}", "model_number": "SJ-1", "part_number": "", "identifiers": [],
            "url": "", "match": "exact", "basis": "ASIN 精确命中", "notes": [], "offers_state": "live",
            "offers": [row] * offers, "offers_note": ""}


class SupplyTests(unittest.TestCase):
    _add = agg_tests.AggregateTests._add

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.wb, _key, self.run1, self.item, _vid = _setup_workbench(self.tmp)
        self.catalog_calls = []
        self.agg = agg.PathBAggregateService(self.wb)
        self.agg.store.save_lexicon("scout-b1", {"夹具": ["jig"]}, {"收纳": ["storage"]}, by="t", at=NOW)
        self.svc = sup.PathBSupplyService(self.wb, aggregate_svc=self.agg, catalog_query=self._catalog)
        self._add("v1", "c1", "storage jig please", cid="UC-A")
        self._add("v2", "c2", "storage jig with a stop block", cid="UC-B")
        self.gid = agg.PathBAggregateService.aggregate(self.agg, "scout-b1", now=NOW)["groups"][0]["group_id"]
        self.key1, self.key2 = agg.evidence_key("v1", "c1"), agg.evidence_key("v2", "c2")

    def tearDown(self):
        self._td.cleanup()

    def _catalog(self, raw):
        self.catalog_calls.append(dict(raw))
        return self.results

    def _source(self, **extra):
        form = {"url": "https://shop.example/jig", "title": "Bench Jig Pro", "market": "US", "spec": "SJ-1",
                "price": "25", "currency": "USD", "observed_at": "2026-12-05T10:00", "match": "exact", **extra}
        return self.svc.add_manual_source("scout-b1", "operational", "review", self.gid, form, by="op", now=NOW)

    def _compare(self, source_id, kind, **extra):
        form = {"source_id": source_id, "kind": kind, "offered": "yes", "basis": "逐项核对了商品页", **extra}
        return self.svc.compare("scout-b1", "operational", "review", self.gid, form, by="op", now=NOW)

    def _view(self, now=NOW):
        return self.svc.evaluate("scout-b1", "operational", "review", self.gid, now=now)

    # ---- A3 / A4 / A5 判定

    def test_in_stock_still_needs_actual_use_comparison(self):
        source, created = self._source()
        self.assertTrue(created)
        view = self._view()
        self.assertEqual((view["status"], view["fresh_exact"], view["cost_state"]), (sup.STATUS_VERIFY, 1, "known"))
        self.assertTrue(any("尚未比较实际用途" in b for b in view["basis"]))
        self.assertEqual(view["cost"]["amount"], 25.0)
        view = self._compare(source["source_id"], "use")
        self.assertEqual(view["status"], sup.STATUS_SATISFIED)
        self.assertTrue(any("已比较实际用途" in b for b in view["basis"]))

    def test_explicit_missing_feature_is_gap_only_with_evidence(self):
        source, _ = self._source()
        with self.assertRaises(sup.SupplyError):
            self._compare(source["source_id"], "feature", feature="stop block", demanded="yes", offered="no")
        view = self._compare(source["source_id"], "feature", feature="stop block", demanded="yes", offered="no",
                             evidence_keys=[self.key2])
        self.assertEqual((view["status"], view["gap_features"]), (sup.STATUS_GAP, ["stop block"]))
        self.assertTrue(any("不代表整个市场" in b for b in view["basis"]))
        # 需求方没提出的特性缺失不构成缺口
        self.svc.store.add_comparison({
            "comparison_id": "cmp-x", "scout_id": "scout-b1", "data_class": "operational", "group_id": self.gid,
            "source_id": source["source_id"], "kind": "feature", "feature": "laser", "demanded": "no", "offered": "no",
            "basis": "b", "evidence_keys_json": "[]", "compared_at": NOW, "compared_by": "op"})
        self.svc.store.add_comparison({
            "comparison_id": "cmp-y", "scout_id": "scout-b1", "data_class": "operational", "group_id": self.gid,
            "source_id": source["source_id"], "kind": "feature", "feature": "stop block", "demanded": "yes",
            "offered": "yes", "basis": "b", "evidence_keys_json": json.dumps([self.key1]), "compared_at": NOW,
            "compared_by": "op"})
        self.assertEqual(self._view()["status"], sup.STATUS_VERIFY)

    def test_similar_product_is_neither_satisfied_nor_gap(self):
        self._source(match="similar")
        view = self._view()
        self.assertEqual((view["status"], view["fresh_exact"], view["cost"]), (sup.STATUS_VERIFY, 0, None))
        self.assertTrue(any("相似品" in b for b in view["basis"]))

    def test_empty_catalog_result_does_not_prove_gap(self):
        self.results = [_result("no_result", message="确无结果", requests=1)]
        out = self.svc.catalog_lookup("scout-b1", "operational", "review", self.gid, {"market": "US", "model": "SJ-1"},
                                      by="op", now=NOW)
        self.assertEqual((out["sources_added"], self.catalog_calls[0]["market"], out["lookups"][0]["requests"]), (0, "US", 1))
        view = self._view()
        self.assertEqual((view["status"], len(view["lookups"])), (sup.STATUS_VERIFY, 1))
        self.assertTrue(any("空结果不证明缺口" in b for b in view["basis"]))

    def test_stale_and_undated_material_are_not_evidence(self):
        stale, _ = self._source(observed_at="2026-10-20T10:00")       # NOW 前 47 天
        undated, _ = self._source(url="https://shop.example/jig2", observed_at="")
        with self.assertRaises(sup.SupplyError):
            self._compare(stale["source_id"], "use")
        view = self._view()
        self.assertEqual((view["status"], view["fresh_exact"], view["cost"]), (sup.STATUS_VERIFY, 0, None))
        self.assertTrue(any("已过期" in b for b in view["basis"]))
        self.assertTrue(any("时间未知" in b for b in view["basis"]))

    def test_no_permission_and_unconfigured_catalog_are_flagged(self):
        for state in ("forbidden", "not_configured"):
            self.results = [_result(state, requests=0)]
            self.svc.catalog_lookup("scout-b1", "operational", "review", self.gid, {"market": "US", "model": "SJ-1"},
                                    by="op", now=NOW)
        basis = " ".join(self._view()["basis"])
        self.assertIn("无权限", basis)
        self.assertIn("未配置", basis)

    def test_unknown_cost_stays_unknown_not_zero(self):
        source, _ = self._source(price="18", currency="")   # 有金额无币种
        self.assertIsNone(source["price_amount"])
        view = self._compare(source["source_id"], "use")
        self.assertEqual((view["cost"], view["cost_state"]), (None, "unknown"))
        self.assertTrue(any("成本未知" in b for b in view["basis"]))
        second, _ = self._source(url="https://shop.example/jig3", title="Bench Jig Lite")
        view = self._view()
        self.assertEqual((view["cost_state"], view["cost"]["amount"]), ("partial", 25.0))
        with self.assertRaises(sup.SupplyError):
            self._source(url="https://shop.example/jig4", price="-1")

    def test_catalog_hit_is_recorded_with_market_spec_price_and_time(self):
        self.results = [_result("live", exact=[_hit()], similar=[{**_hit("B0SIMILAR01"), "match": "similar"}])]
        out = self.svc.catalog_lookup("scout-b1", "operational", "review", self.gid,
                                      {"market": "US", "asin": "B0TEST00001"}, by="op", now=NOW)
        self.assertEqual(out["sources_added"], 2)
        rows = self.svc.store.list_sources("scout-b1", "operational", self.gid)
        exact = next(r for r in rows if r["match"] == "exact")
        self.assertEqual((exact["origin"], exact["market"], exact["spec_text"], exact["price_amount"], exact["currency"],
                          exact["observed_at"]), ("catalog", "US", "SJ-1", 19.99, "USD", NOW))
        self.assertEqual(self._compare(exact["source_id"], "use")["status"], sup.STATUS_SATISFIED)
        # 重复查询同一命中不重复登记
        self.svc.catalog_lookup("scout-b1", "operational", "review", self.gid, {"market": "US", "asin": "B0TEST00001"},
                                by="op", now="2026-12-06T12:05:00Z")
        self.assertEqual(len(self.svc.store.list_sources("scout-b1", "operational", self.gid)), 2)

    def test_per_market_per_source_feature_check(self):
        a, _ = self._source(title="Jig A", url="https://shop.example/a")
        b, _ = self._source(title="Jig B", url="https://shop.example/b")
        c, _ = self._source(title="Jig C", url="https://shop.example/c", market="GB")
        feat = {"feature": "stop block", "demanded": "yes", "evidence_keys": [self.key2]}
        self._compare(a["source_id"], "use")
        self._compare(a["source_id"], "feature", offered="no", **feat)       # A 明确缺
        self._compare(b["source_id"], "use")                                 # B 用途相符，X 未核
        view = self._view()
        self.assertEqual((view["status"], view["gap_features"]), (sup.STATUS_VERIFY, []))
        self.assertTrue(any("保留待核实" in x and "stop block" in x for x in view["basis"]))
        self._compare(b["source_id"], "feature", offered="unknown", **feat)  # B 结论未知
        self.assertEqual(self._view()["status"], sup.STATUS_VERIFY)
        self._compare(b["source_id"], "feature", offered="yes", **feat)      # B 明确具备：仅 B 已满足
        view = self._view()
        self.assertEqual(view["status"], sup.STATUS_SATISFIED)
        self.assertEqual([s["title"] for s in view["sources"] if s["source_id"] == view["cost"]["source_id"]], ["Jig B"])
        # 另一市场的现货未比较用途，不影响 US 市场结论
        self._compare(b["source_id"], "feature", offered="no", **feat)       # A、B 都明确缺 → 缺口
        view = self._view()
        self.assertEqual((view["status"], view["gap_features"]), (sup.STATUS_GAP, ["stop block"]))
        # 再登记一件未核对的 US 现货：不能判全部缺
        self._source(title="Jig D", url="https://shop.example/d")
        view = self._view()
        self.assertEqual((view["status"], view["gap_features"]), (sup.STATUS_VERIFY, []))
        self._compare(c["source_id"], "use")
        view = self._view()
        self.assertEqual(view["status"], sup.STATUS_VERIFY)                  # GB 市场特性未核，仍待核实

    # ---- 未识别不合成需求、隔离与幂等

    def test_unlabeled_product_is_not_one_demand(self):
        self._add("v7", "c7", "would love one of these", cid="UC-Z")
        view = self.agg.aggregate("scout-b1", now=NOW)
        group = next(g for g in view["groups"] if g["product"] == agg.UNLABELED)
        for call in (lambda: self.svc.evaluate("scout-b1", "operational", "review", group["group_id"], now=NOW),
                     lambda: self.svc.add_manual_source("scout-b1", "operational", "review", group["group_id"], {}, by="op"),
                     lambda: self.svc.catalog_lookup("scout-b1", "operational", "review", group["group_id"], {}, by="op"),
                     lambda: self.svc.open_task("scout-b1", "operational", "review", group["group_id"], question="q",
                                                owner="o", now=NOW)):
            with self.assertRaises(sup.SupplyError) as caught:
                call()
            self.assertIn("不能合成同一需求", str(caught.exception))
        self.assertEqual(self.svc.store.list_tasks("scout-b1", "operational", group["group_id"]), [])

    def test_data_classes_do_not_mix(self):
        form = {"url": "https://shop.example/jig", "title": "Sim Jig", "observed_at": "2026-12-05T10:00"}
        self._add("v5", "c5", "storage jig", cid="UC-S", data_class="simulated")
        self.svc.add_manual_source("scout-b1", "simulated", "review", self.gid, form, by="op", now=NOW)
        self.assertEqual(self.svc.store.list_sources("scout-b1", "operational", self.gid), [])
        self.results = [_result("replay", exact=[_hit()], data_class="simulated")]
        out = self.svc.catalog_lookup("scout-b1", "operational", "review", self.gid, {"market": "US", "model": "SJ-1"},
                                      by="op", now=NOW)
        self.assertEqual((out["sources_added"], out["class_mismatch"]), (0, 1))
        self.assertTrue(any("数据类别不同" in b for b in self._view()["basis"]))
        with self.assertRaises(sup.SupplyError):
            self._compare("sup-missing", "use")

    def test_repeated_source_and_task_do_not_duplicate(self):
        source, first = self._source()
        again, second = self._source()
        self.assertEqual((first, second, source["source_id"] == again["source_id"]), (True, False, True))
        task, created = self.svc.open_task("scout-b1", "operational", "review", self.gid, question="谁卖带 stop block 的现货？",
                                           owner="op", now=NOW)
        same, created_again = self.svc.open_task("scout-b1", "operational", "review", self.gid, question="再问一次",
                                                 owner="op", now=NOW)
        self.assertEqual((created, created_again, task["task_id"], same["task_id"]), (True, False, 1, 1))
        self.assertEqual((task["status"], task["due_at"]), ("open", "2026-12-13T12:00:00Z"))
        self.svc.close_task(task["task_id"], outcome="已确认两家在售", by="op", now=NOW, **{
            "scout_id": "scout-b1", "data_class": "operational", "decision": "review", "group_id": self.gid})
        reopened, created_again = self.svc.open_task("scout-b1", "operational", "review", self.gid, question="补核价格",
                                                     owner="op", now=NOW)
        self.assertEqual((created_again, reopened["task_id"] != task["task_id"]), (True, True))
        ctx = dict(scout_id="scout-b1", data_class="operational", decision="review", group_id=self.gid)
        for bad in ({"group_id": "other-group"}, {"data_class": "simulated"}, {"decision": "exclude"}):
            with self.assertRaises(sup.SupplyError):
                self.svc.close_task(reopened["task_id"], outcome="x", by="op", now=NOW, **{**ctx, **bad})
        self.wb.replay_only = True
        with self.assertRaises(sup.SupplyError):
            self.svc.close_task(reopened["task_id"], outcome="x", by="op", now=NOW, **ctx)
        self.wb.replay_only = False
        self.assertEqual(self.svc.store.list_tasks("scout-b1", "operational", self.gid)[1]["status"], "open")
        with self.assertRaises(sup.SupplyError):
            self.svc.close_task(1, outcome="x", by="op", now=NOW, **ctx)

    def test_decision_history_traces_both_decisions(self):
        first = self.svc.decide("scout-b1", "operational", "review", self.gid, by="op", now=NOW)
        self.assertEqual(first["status"], sup.STATUS_VERIFY)
        source, _ = self._source()
        second = self.svc.decide("scout-b1", "operational", "review", self.gid, by="op", now="2026-12-06T13:00:00Z")
        third = self._compare(source["source_id"], "use")
        self.svc.decide("scout-b1", "operational", "review", self.gid, by="op", now="2026-12-06T14:00:00Z")
        history = self.svc.store.list_decisions("scout-b1", "operational", self.gid)
        self.assertEqual([h["status"] for h in history], [sup.STATUS_SATISFIED, sup.STATUS_VERIFY, sup.STATUS_VERIFY])
        self.assertEqual(len({h["inputs_sha256"] for h in history}), 3)
        self.assertEqual(len({h["inputs_sha256"] for h in (history[2], first["recorded"])}), 1)
        self.assertEqual(third["status"], sup.STATUS_SATISFIED)

    def test_backlinks_to_estimate_and_task_without_touching_funnel(self):
        db = self.wb.db_path
        with contextlib.closing(sqlite3.connect(db)) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertEqual(self._view()["demands"], [])
        if "pathb_demands" not in tables:
            from pigsy_scout import pathb_demand
            with contextlib.closing(sqlite3.connect(db)) as conn, conn:
                conn.executescript(pathb_demand.SCHEMA_SQL)
        with contextlib.closing(sqlite3.connect(db)) as conn, conn:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(pathb_demands)")]
            row = {c: "" for c in cols}
            row.update(demand_id="dem-abc123def456", dedupe_key="k1", scout_id="scout-b1", run_id=self.run1, item_key=ITEM,
                       video_id="v1", title="T", data_class="operational", status="verify", version=1,
                       assessment_id="asm_abc123", task_id=None, created_at="2026-12-05T00:00:00Z",
                       updated_at="2026-12-05T00:00:00Z")
            conn.execute(f"INSERT INTO pathb_demands ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         tuple(row[c] for c in cols))
            before = conn.execute("SELECT * FROM pathb_demands").fetchall()
        view = self._view()
        self.assertEqual([(d["demand_id"], d["assessment_id"]) for d in view["demands"]], [("dem-abc123def456", "asm_abc123")])
        self.svc.open_task("scout-b1", "operational", "review", self.gid, question="q", owner="o", now=NOW)
        with contextlib.closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute("SELECT * FROM pathb_demands").fetchall(), before)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = 'validation_tasks'").fetchone()[0], 0)

    def test_default_catalog_query_in_replay_reads_fixtures_only(self):
        self.wb.replay_only = True
        svc = sup.PathBSupplyService(self.wb, aggregate_svc=self.agg)
        raw = {"platform": "amazon", "market": "US", "asin": "B0SYNTH001"}  # 回放样本里录有的查询
        results = svc._default_catalog_query(raw)
        self.assertEqual([(r["state"], r["data_class"]) for r in results], [("replay", "simulated")])
        self.assertTrue(all(r["mode"] == "replay" for r in results))
        # 回放模式下真实类别的需求组不可见：既不能查目录也不能登记来源或建任务
        for call in (lambda: svc.catalog_lookup("scout-b1", "operational", "review", self.gid, raw, by="op", now=NOW),
                     lambda: svc.add_manual_source("scout-b1", "operational", "review", self.gid, {}, by="op", now=NOW),
                     lambda: svc.open_task("scout-b1", "operational", "review", self.gid, question="q", owner="o", now=NOW)):
            with self.assertRaises(sup.SupplyError):
                call()
        self.assertEqual(self.catalog_calls, [])

    # ---- Web

    def test_web_page_and_routes(self):
        store = webstore.Store(Path(__file__).resolve().parent.parent / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web.App(store, workbench=self.wb)
        host = "127.0.0.1:8933"
        headers = {"Origin": f"http://{host}", "Content-Type": "application/x-www-form-urlencoded"}
        base = {"scout_id": "scout-b1", "data_class": "operational", "decision": "review", "group_id": self.gid}

        def post(path, **extra):
            return app.post(path, host, urllib.parse.urlencode({**base, **extra}).encode(), headers)

        status, _, body = app.get("/pathb/supply?scout_id=scout-b1", host)
        html = body.decode()
        self.assertEqual(status, 200)
        self.assertIn("竞争与供给", html)
        self.assertIn("路径 B · 竞争与供给</a>", html)  # 导航页签
        self.assertEqual(post("/pathb/supply/source", url="https://shop.example/jig", title="Bench Jig Pro", price="25",
                              currency="USD", observed_at="2026-12-05T10:00", match="exact", by="op")[0], 303)
        source_id = self.svc.store.list_sources("scout-b1", "operational", self.gid)[0]["source_id"]
        self.assertEqual(post("/pathb/supply/compare", source_id=source_id, kind="use", offered="yes",
                              basis="核对了用途", by="op")[0], 303)
        self.assertEqual(post("/pathb/supply/decide", by="op")[0], 303)
        self.results = [_result("live", exact=[_hit("B0TEST00002")])]
        app.pathb_supply = sup.PathBSupplyService(self.wb, aggregate_svc=self.agg, catalog_query=self._catalog)
        self.assertEqual(post("/pathb/supply/catalog", market="US", asin="B0TEST00002", by="op")[0], 303)
        for _ in range(2):
            self.assertEqual(post("/pathb/supply/task", question="核实运费", owner="op", due_in_days="7", by="op")[0], 303)
        tasks = self.svc.store.list_tasks("scout-b1", "operational", self.gid)
        self.assertEqual(len(tasks), 1)
        # 按页面真实提交的内容关闭：回归——关闭表单曾不带 group_id，页面上永远关不了任务
        html = app.get("/pathb/supply?scout_id=scout-b1", host)[2].decode()
        close_form = html[html.index(f'action="/pathb/supply/task/{tasks[0]['task_id']}/close"'):]
        self.assertIn(f'name="group_id" value="{self.gid}"', close_form[:close_form.index("</form>")])
        self.assertEqual(post(f"/pathb/supply/task/{tasks[0]['task_id']}/close", outcome="已核实", by="op", group_id=self.gid)[0], 303)
        status, _, loc = post(f"/pathb/supply/task/{tasks[0]['task_id']}/close", outcome="x", by="op", group_id="nope")
        self.assertIn("err=", loc.decode())
        html = app.get("/pathb/supply?scout_id=scout-b1", host)[2].decode()
        self.assertIn("已满足", html)
        self.assertIn("已关闭：已核实", html)
        assert_balanced_html(self, html)
        status, _, loc = post("/pathb/supply/source", url="ftp://x", title="t", by="op")
        self.assertIn("err=", loc.decode())
        html = app.get("/pathb/supply?scout_id=scout-b1&err=" + urllib.parse.quote("来源链接必须是可核查的 http(s) 地址"), host)[2].decode()
        self.assertIn("可核查的 http(s)", html)
        run_html = app.get(f"/pathb/aggregate?scout_id=scout-b1", host)[2].decode()
        self.assertIn("/pathb/supply?scout_id=scout-b1", run_html)

    def test_web_unlabeled_group_shows_no_forms(self):
        self._add("v7", "c7", "would love one of these", cid="UC-Z")
        store = webstore.Store(Path(__file__).resolve().parent.parent / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web.App(store, workbench=self.wb)
        html = app.get("/pathb/supply?scout_id=scout-b1", "127.0.0.1:8933")[2].decode()
        self.assertIn('data-unlabeled="1"', html)
        self.assertIn("不能合成同一需求", html)
        self.assertIn("产品未识别 <strong>1</strong> 组", html)
        assert_balanced_html(self, html)


if __name__ == "__main__":
    unittest.main()
