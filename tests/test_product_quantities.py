"""P2 · 商品数量证据独立测试：粘贴导入、精确查询、幂等/冲突、零与未知、变体隔离、回放硬限制。

只用临时 SQLite；不发任何网络请求；不修改 web.py / webviews.py / 仓库 fixtures。
"""

from __future__ import annotations

from pathlib import Path
import tempfile
import re
import unittest
from urllib.parse import parse_qs, unquote, urlencode

from pigsy_scout import product_quantities as pq

HEADER = pq.CSV_HEADER
ROOT = Path(__file__).resolve().parent.parent


def line(*bases, **kw) -> str:
    """按 CSV_HEADER 的列顺序生成一行，保证测试样例与表头对位。前面的字典可被后面的关键字覆盖。"""

    merged: dict = {}
    for b in bases:
        merged.update(b)
    merged.update(kw)
    return ",".join(str(merged.get(c, "")) for c in pq.ALL_COLUMNS)


SALES = dict(source_ref="r1", metric="sales", unit="piece", period_start="2026-11-01", period_end="2026-11-30")


class _Base(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._dir.name)
        self.store = pq.QuantityStore(self.tmp / "pq.sqlite")  # 默认：普通服务
        self.router = pq.QuantityRouter(self.store)

    def replay_pair(self):
        """显式 --replay 的服务：独立库 + replay_only。"""

        store = pq.QuantityStore(self.tmp / "pq-replay.sqlite", replay_only=True)
        return store, pq.QuantityRouter(store)

    def tearDown(self):
        self._dir.cleanup()

    def import_csv(self, text: str, *, data_class: str = "simulated", source_label: str = ""):
        return self.store.import_rows(pq.parse_csv(text), data_class=data_class, source_label=source_label)

    def get(self, path: str):
        resp = self.router.dispatch("GET", path)
        assert resp is not None, f"GET {path} 未命中路由"
        status, ctype, body = resp
        return status, body.decode("utf-8")

    def post(self, path: str, form: dict):
        resp = self.router.dispatch("POST", path, form={k: [v] for k, v in form.items()})
        assert resp is not None, f"POST {path} 未命中路由"
        status, ctype, body = resp
        return status, body.decode("utf-8")


class ParsingAndValidation(_Base):
    def test_bundled_example_parses_and_covers_zero_unknown_variant(self):
        rows = pq.parse_csv(pq.EXAMPLE_CSV)
        self.assertEqual(len(rows), 4)
        by = {(r["rec"]["metric"], r["rec"]["market"], r["rec"]["variant"] or ""): r["rec"] for r in rows}
        self.assertEqual(by[("sales", "US", "")]["value"], "120")
        self.assertEqual(by[("sales", "US", "")]["scope"], "channel")
        self.assertIn("Amazon.com", by[("sales", "US", "")]["scope_note"])
        self.assertEqual(by[("stock", "US", "")]["value"], "35")
        self.assertEqual(by[("stock", "US", "")]["scope"], "single")
        self.assertTrue(by[("sales", "UK", "")]["value_unknown"])
        self.assertEqual(by[("sales", "US", "red")]["value"], "0")
        # 单一店铺自报就是零售商，不是供应商
        self.assertEqual({r["rec"]["seller_role"] for r in rows}, {"retailer"})

    def test_header_order_independent_and_column_name_strict(self):
        text = ("model,brand,source_ref,metric,unit,market,seller_role,seller_id,scope,value,period_start,period_end\n"
                "X-1,Acme,s1,sales,piece,US,retailer,shop1,single,5,2026-11-01,2026-11-30\n")
        self.assertEqual(pq.parse_csv(text)[0]["rec"]["value"], "5")
        with self.assertRaisesRegex(pq.QuantityError, "未约定列.*Metric"):
            pq.parse_csv(text.replace("metric", "Metric"))
        with self.assertRaisesRegex(pq.QuantityError, "缺少必填列.*scope"):
            pq.parse_csv("model,brand,source_ref,metric,unit,market,seller_role,seller_id,value,period_start,period_end\n"
                         "X-1,Acme,s1,sales,piece,US,retailer,shop1,5,2026-11-01,2026-11-30\n")

    def test_row_level_errors_are_explicit_with_line_number(self):
        good = dict(source_ref="s", brand="Acme", model="M", metric="sales", unit="piece", market="US",
                    seller_role="retailer", seller_id="shop1", scope="single", value="1",
                    period_start="2026-11-01", period_end="2026-11-30")
        cases = {
            "metric is not quantity": {"metric": "rank"},
            "unit not agreed": {"unit": "box"},
            "unknown role": {"seller_role": "platform"},
            "unknown scope": {"scope": "global"},
            "channel without note": {"scope": "channel", "scope_note": ""},
            "empty seller_id": {"seller_id": ""},
            "market code": {"market": "USA1"},
            "value empty without unknown": {"value": ""},
            "value and unknown together": {"value": "3", "value_unknown": "1"},
            "value negative": {"value": "-1"},
            "value not number": {"value": "约 100"},
            "sales needs period_end": {"period_end": ""},
            "stock must not carry period": {"metric": "stock", "as_of": "2026-11-30"},
            "sales must not carry as_of": {"as_of": "2026-11-30"},
            "period reversed": {"period_start": "2026-11-30", "period_end": "2026-11-01"},
            "invalid date": {"period_end": "2026-13-40"},
            "as_of without tz": {"metric": "stock", "as_of": "2026-11-30T10:00:00", "period_start": "", "period_end": ""},
            "gtin": {"gtin": "12345"},
            "empty model": {"model": ""},
        }
        for label, patch in cases.items():
            row = {**good, **patch}
            csv_text = ",".join(row.keys()) + "\n" + ",".join(row.values()) + "\n"
            with self.assertRaises(pq.QuantityError, msg=label) as ctx:
                pq.parse_csv(csv_text)
            self.assertIn("第 2 行", str(ctx.exception), msg=label)

    def test_roles_are_taken_from_evidence_not_inferred(self):
        for role in ("retailer", "supplier", "manufacturer"):
            text = HEADER + "\n" + line(SALES, brand="A", model="M", value="1", market="US",
                                         seller_role=role, seller_id="x", scope="single")
            self.assertEqual(pq.parse_csv(text)[0]["rec"]["seller_role"], role)
        # 单一账号 + 任何角色都不自动变成渠道/全平台；渠道必须显式声明并写明范围
        text = HEADER + "\n" + line(SALES, brand="A", model="M", value="1", market="US",
                                     seller_role="supplier", seller_id="x", scope="channel", scope_note="华南区经销商合计")
        rec = pq.parse_csv(text)[0]["rec"]
        self.assertEqual((rec["scope"], rec["scope_note"]), ("channel", "华南区经销商合计"))

    def test_stock_as_of_accepts_date_or_tz_datetime(self):
        text = HEADER + "\n" + line(source_ref="s", brand="A", model="M", metric="stock", value="1", unit="piece",
                                     market="US", seller_role="retailer", seller_id="x", scope="single",
                                     as_of="2026-11-30T10:00:00Z")
        self.assertEqual(pq.parse_csv(text)[0]["rec"]["as_of"], "2026-11-30T10:00:00Z")


class ReplayHardLimit(_Base):
    """显式 --replay（replay_only=True）才禁止运营；普通服务不受此限（见 NormalServiceOperational）。"""

    def test_operational_import_rejected_at_store_level(self):
        store, _ = self.replay_pair()
        text = HEADER + "\n" + line(SALES, brand="A", model="M", value="1", unit="piece", market="US",
                                      seller_role="retailer", seller_id="x", scope="single")
        with self.assertRaisesRegex(pq.QuantityError, "回放模式"):
            store.import_rows(pq.parse_csv(text), data_class="operational")
        self.assertEqual(store.count(data_class="operational"), 0)
        # 同一服务演示库照常可写
        store.import_rows(pq.parse_csv(text), data_class="simulated")
        self.assertEqual(store.count(data_class="simulated"), 1)

    def test_forged_post_with_operational_is_rejected_before_parsing(self):
        store, router = self.replay_pair()
        status, _, body = router.dispatch("POST", "/product-quantities/import",
                                          form={"data_class": ["operational"], "csv_text": [pq.EXAMPLE_CSV]})
        self.assertEqual(status, 400)
        self.assertIn("回放模式", body.decode("utf-8"))
        for dc in ("real", "operational"):
            status, _, _ = router.dispatch("POST", "/product-quantities/import",
                                           form={"data_class": [dc], "csv_text": [pq.EXAMPLE_CSV]})
            self.assertEqual(status, 400)
        self.assertEqual(store.count(data_class="operational"), 0)
        self.assertEqual(store.count(data_class="simulated"), 0)  # 连解析都没做

    def test_read_side_rejects_non_simulated_param(self):
        """回放模式：浏览/导入页/详情对 operational / real 参数一律 400，不静默当作另一视角。"""
        store, router = self.replay_pair()
        router.dispatch("POST", "/product-quantities/import",
                        form={"data_class": ["simulated"], "csv_text": [pq.EXAMPLE_CSV]})
        for path in ("/product-quantities?q=DR-450X&data_class=operational",
                     "/product-quantities?q=DR-450X&data_class=real",
                     "/product-quantities/import?data_class=operational"):
            status, _, body = router.dispatch("GET", path)
            self.assertEqual(status, 400, msg=path)
            self.assertIn("回放模式", body.decode("utf-8"))
            self.assertNotIn("精确命中", body.decode("utf-8"))
        rec = store.query(q="DR-450X", brand="Acme", data_class="simulated")[0]
        status, _, body = router.dispatch("GET", f"/product-quantities/records/{rec['record_id']}?data_class=operational")
        self.assertEqual(status, 400)
        # 缺省即 simulated；页面不提供运营入口
        status, _, body = router.dispatch("GET", "/product-quantities?q=DR-450X")
        self.assertEqual(status, 200)
        self.assertIn("120", body.decode("utf-8"))
        self.assertNotIn(">运营数据<", body.decode("utf-8"))


class NormalServiceOperational(_Base):
    """普通服务（无 --replay）：可导入经授权报表、按运营视角查询；与演示分库分键互不混算。
    本轮只用合成样本在隔离临时库验证该能力，不触碰任何用户真实私有数据。"""

    def test_operational_import_and_query_work_by_default(self):
        text = HEADER + "\n" + line(SALES, brand="Acme", model="OP-1", value="777", unit="piece", market="US",
                                      seller_role="retailer", seller_id="shop-op", scope="single")
        res = self.import_csv(text, data_class="operational")  # 默认服务允许
        self.assertEqual(len(res["created"]), 1)
        self.assertEqual(self.store.count(data_class="operational"), 1)
        self.assertEqual(self.store.count(data_class="simulated"), 0)
        hits = self.store.query(q="OP-1", brand="Acme", data_class="operational")
        self.assertEqual([(h["value"], h["data_class"]) for h in hits], [("777", "operational")])
        self.assertEqual(self.store.query(q="OP-1", brand="Acme", data_class="simulated"), [])

    def test_default_view_is_operational_and_switchable(self):
        self.post("/product-quantities/import", {"data_class": "operational", "csv_text": pq.EXAMPLE_CSV})
        status, page = self.get("/product-quantities")  # 缺省：运营
        self.assertEqual(status, 200)
        self.assertIn('value="operational"', page)
        self.assertIn(">运营数据<", page)
        self.assertIn(">演示数据<", page)  # 可切换
        status, page = self.get("/product-quantities?q=DR-450X&brand=Acme")
        self.assertIn("<b>120</b>", page)
        status, page = self.get("/product-quantities?q=DR-450X&brand=Acme&data_class=simulated")
        self.assertIn("没有精确命中", page)  # 演示库里没有；不回退读运营

    def test_post_defaults_to_operational_and_import_page_offers_both(self):
        status, body = self.post("/product-quantities/import", {"csv_text": pq.EXAMPLE_CSV})  # 未给 data_class
        self.assertEqual(status, 303)
        self.assertIn("data_class=operational", body)
        self.assertEqual(self.store.count(data_class="operational"), 4)
        status, page = self.get("/product-quantities/import")
        self.assertEqual(status, 200)
        self.assertIn('value="operational"', page)
        self.assertIn(">演示数据<", page)
        self.assertIn("已获授权", page)
        self.assertNotIn("回放模式", page)

    def test_same_content_in_both_classes_is_not_idempotent_across(self):
        text = HEADER + "\n" + line(SALES, brand="A", model="M", value="10", unit="piece", market="US",
                                      seller_role="retailer", seller_id="x", scope="single")
        self.import_csv(text, data_class="simulated")
        self.import_csv(text, data_class="operational")
        self.assertEqual((self.store.count(data_class="simulated"), self.store.count(data_class="operational")), (1, 1))
        rid_op = self.store.query(q="M", brand="A", data_class="operational")[0]["record_id"]
        self.assertIsNone(self.store.get_record(rid_op, data_class="simulated"))  # 跨性质读单条被拒
        status, page = self.get(f"/product-quantities/records/{rid_op}?data_class=simulated")
        self.assertEqual(status, 404)

    def test_record_detail_in_operational_view(self):
        self.post("/product-quantities/import", {"data_class": "operational", "csv_text": pq.EXAMPLE_CSV})
        rec = self.store.query(q="DR-450X", brand="Acme", data_class="operational")[0]
        status, page = self.get(f"/product-quantities/records/{rec['record_id']}?data_class=operational")
        self.assertEqual(status, 200)
        self.assertIn("<dd>运营数据</dd>", page)
        self.assertIn("覆盖范围", page)


class ImportIdempotencyAndConflict(_Base):
    def test_retry_is_idempotent_and_does_not_double_count(self):
        text = HEADER + "\n" + line(SALES, brand="Acme", model="M1", value="120", market="US",
                                     seller_role="retailer", seller_id="shop1", scope="single")
        first = self.import_csv(text)
        self.assertEqual(len(first["created"]), 1)
        second = self.import_csv(text)
        self.assertEqual((second["created"], len(second["duplicates"])), ([], 1))
        self.assertEqual(second["duplicates"][0]["record_id"], first["created"][0])
        self.assertEqual(self.store.count(data_class="simulated"), 1)
        third = self.import_csv(text, source_label="改名了")  # 显示名不是证据内容
        self.assertEqual((third["created"], self.store.count(data_class="simulated")), ([], 1))

    def test_conflict_with_existing_is_rejected_without_overwrite(self):
        cell = dict(SALES, brand="Acme", model="M1", market="US", seller_role="retailer", seller_id="shop1", scope="single")
        self.import_csv(HEADER + "\n" + line(cell, value="120"))
        with self.assertRaisesRegex(pq.QuantityError, "与已有记录 .* 冲突.*已有 120 piece.*本次 130 piece"):
            self.import_csv(HEADER + "\n" + line(cell, value="130"))
        recs = self.store.query(q="M1", brand="Acme", data_class="simulated")
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["value"], "120")

    def test_stock_conflict_detected_on_as_of(self):
        cell = dict(source_ref="r1", brand="A", model="M", metric="stock", unit="piece", market="US",
                    seller_role="retailer", seller_id="x", scope="single", as_of="2026-11-30")
        self.import_csv(HEADER + "\n" + line(cell, value="10"))
        with self.assertRaisesRegex(pq.QuantityError, "冲突"):
            self.import_csv(HEADER + "\n" + line(cell, value="12"))
        self.assertEqual(self.store.query(q="M", brand="A", data_class="simulated")[0]["value"], "10")

    def test_same_cell_different_scope_or_seller_is_not_a_conflict(self):
        self.import_csv(HEADER + "\n" + line(SALES, brand="A", model="M", value="10", market="US",
                                              seller_role="retailer", seller_id="shop1", scope="single"))
        # 另一卖方、同一周期：并列保留，不算冲突也不相加
        self.import_csv(HEADER + "\n" + line(SALES, brand="A", model="M", value="10", market="US",
                                              seller_role="retailer", seller_id="shop2", scope="single"))
        # 同卖方、渠道聚合：另一条记录
        self.import_csv(HEADER + "\n" + line(SALES, brand="A", model="M", value="10", market="US",
                                              seller_role="retailer", seller_id="shop1", scope="channel", scope_note="全站点"))
        self.assertEqual(len(self.store.query(q="M", brand="A", data_class="simulated")), 3)

    def test_any_bad_row_rejects_whole_batch(self):
        good = line(SALES, brand="A", model="M1", value="1", market="US", seller_role="retailer", seller_id="x", scope="single")
        bad = line(SALES, brand="A", model="M2", value="1", unit="box", market="US", seller_role="retailer", seller_id="x", scope="single")
        with self.assertRaisesRegex(pq.QuantityError, "第 3 行.*unit"):
            self.import_csv(HEADER + "\n" + good + "\n" + bad)
        self.assertEqual(self.store.count(data_class="simulated"), 0)

    def test_same_cell_twice_in_one_batch_with_different_values_rejected(self):
        cell = dict(SALES, brand="A", model="M", market="US", seller_role="retailer", seller_id="x", scope="single")
        with self.assertRaisesRegex(pq.QuantityError, "同一商品/周期/时点的另一行数值不同"):
            self.import_csv(HEADER + "\n" + line(cell, value="10") + "\n" + line(cell, value="12"))
        self.assertEqual(self.store.count(data_class="simulated"), 0)


class QuerySemantics(_Base):
    def seed(self):
        self.import_csv(pq.EXAMPLE_CSV)
        self.import_csv(
            HEADER + "\n" + line(SALES, source_ref="r2", brand="Acme", model="DR-450X", value="500", market="US",
                                  seller_role="supplier", seller_id="supplier-02", scope="single")
            + "\n" + line(source_ref="r2", brand="Other", model="DR-450X", metric="stock", value="9", unit="piece",
                          market="US", seller_role="retailer", seller_id="x", scope="single", as_of="2026-11-30")
            + "\n" + line(SALES, source_ref="r2", brand="Acme", model="DR-450", value="7", market="US",
                           seller_role="retailer", seller_id="x", scope="single")
            + "\n" + line(SALES, source_ref="r2", brand="Acme", model="DR-450X", value="300", market="DE",
                           seller_role="retailer", seller_id="acme-store-01", scope="single"),
        )

    def test_exact_match_only_no_fuzzy(self):
        self.seed()
        self.assertEqual({h["brand"] for h in self.store.query(q="DR-450X", data_class="simulated")}, {"Acme", "Other"})
        self.assertEqual({h["brand"] for h in self.store.query(q="DR-450X", brand="Acme", data_class="simulated")}, {"Acme"})
        for near in ("dr-450x", "DR450X", "DR-450X1", "DR-45", "DR 450X"):
            self.assertEqual(self.store.query(q=near, brand="Acme", data_class="simulated"), [], msg=near)
        # 只去首尾空白；型号内部（大小写、连字符、空格）原样比对
        self.assertEqual(len(self.store.query(q="DR-450X ", brand="Acme", data_class="simulated")), 6)
        self.import_csv(HEADER + "\n" + line(SALES, brand="A", model="DX 2", value="1", market="US",
                                              seller_role="retailer", seller_id="x", scope="single"))
        self.assertEqual(len(self.store.query(q="DX 2", brand="A", data_class="simulated")), 1)
        self.assertEqual(self.store.query(q="DX  2", brand="A", data_class="simulated"), [])  # 内部双空格是另一型号
        self.assertEqual(self.store.query(q="DX2", brand="A", data_class="simulated"), [])
        # 精确命中 DR-450 这个不同型号不会带出 DR-450X
        self.assertEqual({h["model"] for h in self.store.query(q="DR-450", brand="Acme", data_class="simulated")}, {"DR-450"})

    def test_market_filter(self):
        self.seed()
        hits = self.store.query(q="DR-450X", brand="Acme", market="de", data_class="simulated")  # 小写也归一
        self.assertEqual({h["market"] for h in hits}, {"DE"})
        self.assertEqual(len(hits), 1)
        hits = self.store.query(q="DR-450X", brand="Acme", market="US", data_class="simulated")
        self.assertEqual({h["market"] for h in hits}, {"US"})

    def test_variant_not_merged_into_base(self):
        self.seed()
        hits = self.store.query(q="DR-450X", brand="Acme", market="US", data_class="simulated")
        variants = [h for h in hits if h["variant"]]
        self.assertEqual([(v["variant"], v["value"]) for v in variants], [("red", "0")])
        self.assertTrue(all(h["value"] != "0" for h in hits if not h["variant"]))

    def test_records_listed_side_by_side_never_summed_with_role_and_scope(self):
        self.seed()
        hits = self.store.query(q="DR-450X", brand="Acme", market="US", data_class="simulated")
        got = {(h["seller_role"], h["seller_id"], h["scope"], h["value"]) for h in hits if h["metric"] == "sales"}
        self.assertIn(("retailer", "acme-store-01", "channel", "120"), got)
        self.assertIn(("supplier", "supplier-02", "single", "500"), got)
        _, page = self.get("/product-quantities?q=DR-450X&brand=Acme&market=US&data_class=simulated")
        self.assertIn("120", page)
        self.assertIn("500", page)
        self.assertNotIn("620", page)
        self.assertIn("零售商", page)
        self.assertIn("供应商", page)
        self.assertIn("渠道聚合", page)
        self.assertIn("该卖方自身", page)
        self.assertIn("Amazon.com", page)
        self.assertIn("并列展示，不求和", page)

    def test_zero_and_unknown_are_distinct_and_labelled(self):
        self.seed()
        hits = self.store.query(q="DR-450X", brand="Acme", data_class="simulated")
        unknown = [h for h in hits if h["market"] == "UK"][0]
        self.assertTrue(unknown["value_unknown"])
        self.assertIsNone(unknown["value"])
        zero = [h for h in hits if h["variant"] == "red"][0]
        self.assertEqual((zero["value_unknown"], zero["value"]), (False, "0"))
        _, page = self.get("/product-quantities?q=DR-450X&brand=Acme&data_class=simulated")
        self.assertIn("未知", page)
        self.assertIn("真实零", page)

    def test_each_record_shows_source_unit_period_market(self):
        self.seed()
        _, page = self.get("/product-quantities?q=DR-450X&brand=Acme&data_class=simulated")
        self.assertIn("demo-export-2026-11", page)
        self.assertIn("r2", page)
        self.assertIn("2026-11-01 → 2026-11-30", page)
        self.assertIn("快照 2026-11-30", page)
        self.assertIn("件", page)
        self.assertIn(">US<", page)
        self.assertIn(">DE<", page)
        self.assertIn("不声称任何平台全量", page)

    def test_results_fragment_is_embeddable_for_p1(self):
        self.seed()
        hits = self.store.query(q="DR-450X", brand="Acme", market="US", data_class="simulated")
        frag = self.router.render_results_fragment(hits, data_class="simulated", term="DR-450X", base_path="/p1/quantities")
        self.assertTrue(frag.startswith('<div class="card">'))
        self.assertIn("并列展示，不求和", frag)
        self.assertIn('href="/p1/quantities/records/', frag)  # 链接前缀可随宿主页
        self.assertNotIn("<html", frag)
        self.assertNotIn("<form", frag)


class ExactQuantitiesAndIdentifiers(_Base):
    """追加验收：大数原样、件数整数、小数无损、GTIN+品牌、纯数字型号。"""

    S = dict(source_ref="r", metric="sales", period_start="2026-11-01", period_end="2026-11-30",
             market="US", seller_role="retailer", seller_id="x", scope="single")

    def test_large_count_displayed_verbatim_in_list_and_detail(self):
        self.import_csv(HEADER + "\n" + line(self.S, brand="A", model="M", unit="piece", value="1234567"))
        rec = self.store.query(q="M", brand="A", data_class="simulated")[0]
        self.assertEqual(rec["value"], "1234567")
        self.assertIsInstance(rec["value"], str)  # 不经 float
        _, page = self.get("/product-quantities?q=M&brand=A&data_class=simulated")
        self.assertIn("<b>1234567</b> 件", page)
        self.assertNotIn("1.23457e+06", page)
        self.assertNotIn("1234570", page)
        _, page = self.get(f"/product-quantities/records/{rec['record_id']}?data_class=simulated")
        self.assertIn("<dd>1234567</dd>", page)

    def test_count_units_must_be_integers_measure_units_lossless_decimal(self):
        for unit in ("piece", "set", "pack"):
            with self.assertRaisesRegex(pq.QuantityError, f"{unit} 是计数单位，件数必须为整数"):
                pq.parse_csv(HEADER + "\n" + line(self.S, brand="A", model="M", unit=unit, value="12.5"))
        for bad in ("1e6", "NaN", "inf", "-1"):
            with self.assertRaises(pq.QuantityError, msg=bad):
                pq.parse_csv(HEADER + "\n" + line(self.S, brand="A", model="M", unit="piece", value=bad))
        self.import_csv(HEADER + "\n" + line(self.S, brand="A", model="M", unit="kg", value="1.100") +
                        "\n" + line(self.S, brand="A", model="M2", unit="liter", value="0.30000000000000004"))
        self.assertEqual(self.store.query(q="M", brand="A", data_class="simulated")[0]["value"], "1.1")
        self.assertEqual(self.store.query(q="M2", brand="A", data_class="simulated")[0]["value"], "0.30000000000000004")
        _, page = self.get("/product-quantities?q=M2&brand=A&data_class=simulated")
        self.assertIn("0.30000000000000004", page)

    def test_29_digit_values_are_never_silently_rounded(self):
        """Decimal.normalize() 按 28 位精度舍入；须原样保存 29 位整数/小数，杜绝静默四舍五入。"""
        big_int = "12345678901234567890123456789"      # 29 位整数
        big_frac = "0.12345678901234567890123456789"   # 29 位小数
        near_one = "1.00000000000000000000000000009"   # 28 个 0 后一个 9，normalize 会舍成 1
        self.assertEqual(pq.normalize_quantity("r", big_int, "piece"), big_int)
        self.assertEqual(pq.normalize_quantity("r", big_frac, "kg"), big_frac)
        self.assertEqual(pq.normalize_quantity("r", near_one, "kg"), near_one)
        # 入库、列表、详情三处一致
        self.import_csv(HEADER + "\n" + line(self.S, brand="A", model="BIG", unit="piece", value=big_int) +
                        "\n" + line(self.S, brand="A", model="FRAC", unit="kg", value=big_frac))
        self.assertEqual(self.store.query(q="BIG", brand="A", data_class="simulated")[0]["value"], big_int)
        self.assertEqual(self.store.query(q="FRAC", brand="A", data_class="simulated")[0]["value"], big_frac)
        _, page = self.get("/product-quantities?q=BIG&brand=A&data_class=simulated")
        self.assertIn(f"<b>{big_int}</b> 件", page)
        self.assertNotIn("12345678901234567890123456790", page)
        rec = self.store.query(q="FRAC", brand="A", data_class="simulated")[0]
        _, page = self.get(f"/product-quantities/records/{rec['record_id']}?data_class=simulated")
        self.assertIn(f"<dd>{big_frac}</dd>", page)
        # 原有规范化不变
        self.assertEqual(pq.normalize_quantity("r", "1.100", "kg"), "1.1")
        self.assertEqual(pq.normalize_quantity("r", "007", "piece"), "7")
        # 29 位整数仍是整数，件数规则照常
        with self.assertRaisesRegex(pq.QuantityError, "件数必须为整数"):
            pq.normalize_quantity("r", "12345678901234567890123456789.5", "piece")

    def test_gtin_query_applies_brand_filter(self):
        self.import_csv(HEADER + "\n" + line(self.S, brand="A", model="N", unit="piece", value="5", gtin="1234567890123") +
                        "\n" + line(self.S, brand="B", model="N", unit="piece", value="3", gtin="1234567890123"))
        self.assertEqual({(h["brand"], h["value"]) for h in self.store.query(q="1234567890123", data_class="simulated")},
                         {("A", "5"), ("B", "3")})
        self.assertEqual([(h["brand"], h["value"]) for h in self.store.query(q="1234567890123", brand="A", data_class="simulated")], [("A", "5")])
        self.assertEqual(self.store.query(q="1234567890123", brand="X", data_class="simulated"), [])
        _, page = self.get("/product-quantities?q=1234567890123&brand=B&data_class=simulated")
        self.assertIn("<b>3</b>", page)
        self.assertNotIn("<b>5</b>", page)

    def test_numeric_mpn_still_found_by_brand_and_model(self):
        self.import_csv(HEADER + "\n" + line(self.S, brand="A", model="123456", unit="piece", value="42") +
                        "\n" + line(self.S, brand="B", model="123456", unit="piece", value="7"))
        self.assertEqual([(h["brand"], h["value"]) for h in self.store.query(q="123456", brand="A", data_class="simulated")], [("A", "42")])
        self.assertEqual({h["brand"] for h in self.store.query(q="123456", data_class="simulated")}, {"A", "B"})
        # 纯数字但不是任何 GTIN/型号：无命中
        self.assertEqual(self.store.query(q="9876543210987", brand="A", data_class="simulated"), [])


class HttpRoutes(_Base):
    def test_unmounted_paths_return_none(self):
        self.assertIsNone(self.router.dispatch("GET", "/scouts"))
        self.assertIsNone(self.router.dispatch("POST", "/product-quantities"))
        self.assertIsNone(self.router.dispatch("DELETE", "/product-quantities/import"))

    def test_query_page_without_term_shows_form(self):
        status, page = self.get("/product-quantities")
        self.assertEqual(status, 200)
        self.assertIn('name="q"', page)
        self.assertIn("/product-quantities/import?data_class=operational", page)
        self.assertIn('value="operational"', page)   # 普通服务缺省运营
        self.assertIn(">演示数据<", page)             # 可切换

    def test_import_page_provides_copyable_header_and_example(self):
        status, page = self.get("/product-quantities/import")
        self.assertEqual(status, 200)
        self.assertIn(HEADER, page)
        self.assertIn("scope_note", page)
        self.assertIn("retailer / supplier / manufacturer", page)
        self.assertIn('name="csv_text"', page)
        self.assertIn('value="operational"', page)
        self.assertIn(">演示数据<", page)
        self.assertIn("已获授权", page)

    def test_post_import_success_redirects_and_retry_reports_duplicate(self):
        form = {"data_class": "simulated", "csv_text": pq.EXAMPLE_CSV, "source_label": "演示"}
        status, body = self.post("/product-quantities/import", form)
        self.assertEqual(status, 303)
        self.assertIn("已导入 4 条", unquote(body))
        self.assertEqual(self.store.count(data_class="simulated"), 4)
        status, body = self.post("/product-quantities/import", form)  # 原样重试
        self.assertEqual(status, 303)
        self.assertIn("原样重试", unquote(body))
        self.assertEqual(self.store.count(data_class="simulated"), 4)
        self.assertEqual(self.store.query(q="DR-450X", brand="Acme", data_class="simulated")[0]["source_label"], "演示")

    def test_post_import_bad_data_returns_400_and_writes_nothing(self):
        bad = HEADER + "\n" + line(SALES, brand="A", model="M", value="1", unit="box", market="US",
                                    seller_role="retailer", seller_id="x", scope="single")
        status, page = self.post("/product-quantities/import", {"data_class": "simulated", "csv_text": bad})
        self.assertEqual(status, 400)
        self.assertIn("整批零写入", page)
        self.assertIn("unit", page)
        self.assertIn('name="csv_text"', page)
        self.assertIn("M,", page)  # 回显原文便于修正
        self.assertEqual(self.store.count(data_class="simulated"), 0)

    def test_post_import_conflict_returns_400_and_keeps_original(self):
        text = HEADER + "\n" + line(SALES, brand="A", model="M", value="10", market="US",
                                     seller_role="retailer", seller_id="x", scope="single")
        self.post("/product-quantities/import", {"data_class": "simulated", "csv_text": text})
        status, page = self.post("/product-quantities/import", {"data_class": "simulated", "csv_text": text.replace(",10,", ",11,")})
        self.assertEqual(status, 400)
        self.assertIn("冲突", page)
        self.assertEqual(self.store.query(q="M", brand="A", data_class="simulated")[0]["value"], "10")

    def test_record_detail_and_cross_data_class_404(self):
        self.post("/product-quantities/import", {"data_class": "simulated", "csv_text": pq.EXAMPLE_CSV})
        rec = self.store.query(q="DR-450X", brand="Acme", data_class="simulated")[0]
        status, page = self.get(f"/product-quantities/records/{rec['record_id']}?data_class=simulated")
        self.assertEqual(status, 200)
        self.assertIn("source_ref", page)
        self.assertIn(rec["dedup_sha256"], page)
        self.assertIn("覆盖范围", page)
        self.assertIn("原始行", page)
        status, page = self.get(f"/product-quantities/records/{rec['record_id']}?data_class=simulated")
        self.assertEqual(status, 200)
        # 另一性质的记录 id 不存在 → 404；非 simulated 参数 → 400（见回放硬限制测试）
        status, page = self.get("/product-quantities/records/pq_doesnotexist?data_class=simulated")
        self.assertEqual(status, 404)

    def test_render_page_fn_and_parsed_query_dict_like_mainline(self):
        seen = []

        def shell(title, body):
            seen.append(title)
            return f"<html><title>{title}</title>{body}</html>"

        router = pq.QuantityRouter(self.store, render_page_fn=shell)
        self.post("/product-quantities/import", {"data_class": "simulated", "csv_text": pq.EXAMPLE_CSV})
        q = parse_qs("q=DR-450X&brand=Acme&data_class=simulated", keep_blank_values=True)
        status, _, body = router.dispatch("GET", "/product-quantities", query=q)
        self.assertEqual(status, 200)
        self.assertEqual(seen, ["商品数量证据"])
        self.assertIn(b"DR-450X", body)
        self.assertIn(b"<title>", body)


if __name__ == "__main__":
    unittest.main()


class Qa5FullErrorListing(_Base):
    """QA-5：11 行非法导入须逐行列出全部错误、原文回显、HTTP 400、整批零写入；
    回放模式下访问 operational 导入页的 400 不留可提交表单，明确链接到演示导入。"""

    QA_INVALID = ROOT / "data" / "qa-sources" / "csv-v2" / "04-invalid-rows.csv"

    def _invalid_csv(self) -> str:
        if not self.QA_INVALID.is_file():
            self.skipTest(f"QA 样本不存在：{self.QA_INVALID}（仅本机）")
        return self.QA_INVALID.read_text(encoding="utf-8")

    def test_collect_csv_lists_every_bad_row(self):
        rows, errors = pq.collect_csv(self._invalid_csv())
        self.assertEqual((len(rows), len(errors)), (0, 11))
        self.assertEqual([e.split("：")[0] for e in errors], [f"第 {n} 行" for n in range(2, 13)])
        # 角色错误文案不再自相矛盾（旧值 seller 不在合法值里，也不该被当成合法值提示）
        self.assertIn("retailer / supplier / manufacturer", errors[9])
        with self.assertRaises(pq.QuantityError) as ctx:
            pq.parse_csv(self._invalid_csv())
        self.assertEqual(str(ctx.exception).count("第 "), 11)

    def test_post_11_bad_rows_lists_all_errors_echoes_original_writes_nothing(self):
        status, page = self.post("/product-quantities/import", {"data_class": "simulated", "csv_text": self._invalid_csv()})
        self.assertEqual(status, 400)
        self.assertEqual(page.count("<li>第 "), 11)                       # 逐行列出全部
        self.assertIn("共 11 处问题", page)
        self.assertIn("整批零写入", page)
        # 原文回显在 textarea 内（HTML 转义后与原文一致）
        import html as _h
        m = re.search(r"<textarea[^>]*>(.*?)</textarea>", page, re.S)
        self.assertIsNotNone(m)
        self.assertEqual(_h.unescape(m.group(1)).strip(), self._invalid_csv().strip())
        self.assertIn("seller,*", page)                                   # 原文里的旧角色值也被原样回显
        # 高度随内容：rows 不少于原文行数，保证回显全文可见
        n_lines = self._invalid_csv().strip().count("\n") + 1
        self.assertGreaterEqual(int(re.search(r'rows="(\d+)"', m.group(0)).group(1)), n_lines)
        self.assertEqual(self.store.count(data_class="simulated"), 0)    # 整批零写入

    def test_mixed_batch_reports_row_errors_and_conflicts_together_zero_write(self):
        good = line(SALES, brand="Acme", model="AX-200", value="120", unit="piece", market="US",
                    seller_role="retailer", seller_id="SHOP-A", scope="single")
        conflict = line(SALES, brand="Acme", model="AX-200", value="999", unit="piece", market="US",
                        seller_role="retailer", seller_id="SHOP-A", scope="single")
        bad_unit = line(SALES, brand="Acme", model="AX-200", value="1", unit="dozen", market="US",
                        seller_role="retailer", seller_id="SHOP-B", scope="single")
        self.post("/product-quantities/import", {"data_class": "simulated", "csv_text": HEADER + "\n" + good})
        self.assertEqual(self.store.count(data_class="simulated"), 1)
        # 同一批：1 行冲突 + 1 行非法 → 两条都列出，且冲突行不写入
        status, page = self.post("/product-quantities/import",
                                 {"data_class": "simulated", "csv_text": HEADER + "\n" + conflict + "\n" + bad_unit})
        self.assertEqual(status, 400)
        self.assertEqual(page.count("<li>第 "), 2)
        self.assertIn("冲突", page)
        self.assertIn("unit", page)
        self.assertEqual(self.store.count(data_class="simulated"), 1)
        self.assertEqual(self.store.query(q="AX-200", brand="Acme", data_class="simulated")[0]["value"], "120")

    def test_replay_mode_operational_import_page_has_no_form_and_links_to_demo(self):
        store, router = self.replay_pair()
        status, _, body = router.dispatch("GET", "/product-quantities/import?data_class=operational")
        html_page = body.decode("utf-8")
        self.assertEqual(status, 400)
        self.assertIn("回放模式", html_page)
        self.assertNotIn("<form", html_page)                               # 不留可提交表单
        self.assertNotIn("<textarea", html_page)
        self.assertNotIn('name="data_class"', html_page)
        self.assertIn('href="/product-quantities/import?data_class=simulated"', html_page)  # 明确链接到演示导入
        self.assertIn("前往演示数据导入页", html_page)
        # 链接目标确实可用的演示导入页
        status, _, body = router.dispatch("GET", "/product-quantities/import?data_class=simulated")
        self.assertEqual(status, 200)
        self.assertIn("<form", body.decode("utf-8"))
        self.assertIn('value="simulated"', body.decode("utf-8"))


class Qa5OverRealHttp(unittest.TestCase):
    """经真实 HTTP 服务器（原生表单 POST）核对：HTTP 400、<li> 数、textarea、零写入、回放 400 无表单。"""

    def setUp(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._dir.name)
        self.store = pq.QuantityStore(self.tmp / "pq.sqlite", replay_only=True)
        self.router = pq.QuantityRouter(self.store)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _reply(self, resp):
                status, ctype, body = resp
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                outer._reply = None
                self._reply(outer.router.dispatch("GET", self.path))

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                form = parse_qs(self.rfile.read(n).decode("utf-8"), keep_blank_values=True)
                self._reply(outer.router.dispatch("POST", self.path, form=form))

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.http.server_address[1]}"
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self._dir.cleanup()

    @staticmethod
    def _request(url: str, data: dict | None = None):
        import urllib.request
        from urllib.error import HTTPError

        body = urlencode(data).encode("utf-8") if data is not None else None
        req = urllib.request.Request(url, data=body, method="POST" if data is not None else "GET")
        if data is not None:
            req.add_header("Content-Type", "application/x-www-form-urlencoded")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read().decode("utf-8")
        except HTTPError as exc:
            try:
                return exc.code, exc.read().decode("utf-8")
            finally:
                exc.close()

    def test_real_http_11_bad_rows(self):
        path = ROOT / "data" / "qa-sources" / "csv-v2" / "04-invalid-rows.csv"
        if not path.is_file():
            self.skipTest("QA 样本不存在（仅本机）")
        text = path.read_text(encoding="utf-8")
        status, page = self._request(self.base + "/product-quantities/import", {"data_class": "simulated", "csv_text": text})
        self.assertEqual(status, 400)
        self.assertEqual(page.count("<li>第 "), 11)                        # 逐行列出全部 11 条
        self.assertIn("共 11 处问题", page)
        import html as _h
        m = re.search(r"<textarea[^>]*>(.*?)</textarea>", page, re.S)
        self.assertIsNotNone(m)
        self.assertEqual(_h.unescape(m.group(1)).strip(), text.strip())   # 原文原样回显
        self.assertEqual(self.store.count(data_class="simulated"), 0)     # 整批零写入

    def test_real_http_replay_400_has_no_form(self):
        status, page = self._request(self.base + "/product-quantities/import?data_class=operational")
        self.assertEqual(status, 400)
        self.assertIn("回放模式", page)
        self.assertNotIn("<form", page)                                    # 不留可提交表单
        self.assertNotIn("<textarea", page)
        self.assertIn('href="/product-quantities/import?data_class=simulated"', page)
        status, page = self._request(self.base + "/product-quantities/import?data_class=simulated")
        self.assertEqual(status, 200)
        self.assertIn("<form", page)
