"""路径 B · 国内供应商成本核查离线测试（合成需求组，不含真实评论、真实供应商或网络调用）。

A3 / A4 / A5：只登记厂家阶梯价或实报；按目标数量核算；低于起订量、跨币种、过期、规格未核对一律不可用；
缺项不按零；公开参考与实报分列；市场对照不算本需求可用、不进入估算。
"""

from __future__ import annotations

import tempfile
import unittest
import urllib.parse
from pathlib import Path

from pigsy_scout import pathb_aggregate as agg, pathb_supply as sup, web, webstore
from tests import test_pathb_aggregate as agg_tests
from tests.test_pathb_comments import _setup_workbench
from tests.test_webviews import assert_balanced_html

NOW = "2026-12-06T12:00:00Z"
CTX = ("scout-b1", "operational", "review")


class SupplierCostTests(unittest.TestCase):
    _add = agg_tests.AggregateTests._add

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.wb, _key, self.run1, self.item, _vid = _setup_workbench(Path(self._td.name))
        self.agg = agg.PathBAggregateService(self.wb)
        self.agg.store.save_lexicon("scout-b1", {"夹具": ["jig"]}, {"收纳": ["storage"]}, by="t", at=NOW)
        self.svc = sup.PathBSupplyService(self.wb, aggregate_svc=self.agg)
        self._add("v1", "c1", "storage jig please", cid="UC-A")
        self._add("v2", "c2", "storage jig with a stop block", cid="UC-B")
        self.gid = agg.PathBAggregateService.aggregate(self.agg, "scout-b1", now=NOW)["groups"][0]["group_id"]

    def tearDown(self):
        self._td.cleanup()

    def _form(self, **extra):
        form = {"supplier": "某木艺制品厂", "url": "https://detail.1688.com/offer/1.html", "observed_at": "2026-12-05T10:00",
                "currency": "CNY", "unit": "个", "tiers": "200:23\n500:22\n1000:21", "spec": "20×15×19",
                "spec_state": "matched", **extra}
        return {k: v for k, v in form.items() if v is not None}

    def _add_cost(self, **extra):
        return self.svc.add_supplier_cost(*CTX, self.gid, self._form(**extra), by="op", now=NOW)

    def _check(self, quantity, **kw):
        return self.svc.cost_check(*CTX, self.gid, quantity, now=NOW, **kw)

    def _all_included(self, **extra):
        return self._add_cost(**{"tax": "included", "freight": "included", "sample": "included", "packaging": "included", **extra})

    # ---- 登记

    def test_registration_keeps_fields_and_dedups(self):
        row, created = self._add_cost()
        self.assertTrue(created)
        self.assertEqual((row["moq"], row["kind"], row["relation"], row["channel"], row["currency"], row["unit"]),
                         (200, "reference", "matched", "unknown", "CNY", "个"))
        self.assertEqual(row["tiers_json"], '[{"min_qty": 200, "price": "23"}, {"min_qty": 500, "price": "22"}, {"min_qty": 1000, "price": "21"}]')
        self.assertEqual((row["tax"], row["freight"], row["sample"], row["packaging"]), ("unknown",) * 4)  # 缺项保持未知
        _again, created2 = self._add_cost(by="someone-else", note="")
        self.assertFalse(created2)
        self.assertEqual(len(self.svc.store.list_supplier_costs(*CTX[:1], "operational", self.gid)), 1)
        # 内容不同才算新记录
        _other, created3 = self._add_cost(tiers="200:23.5\n500:22")
        self.assertTrue(created3)

    def test_registration_rejects_invalid_prices(self):
        for tiers in ("200:0\n500:0", "200:NaN", "200:Infinity", "200:-5", "200:abc", "", "500:22\n200:23", "200:22\n200:23"):
            with self.subTest(tiers=tiers), self.assertRaises(sup.SupplyError):
                self._add_cost(tiers=tiers)
        with self.assertRaises(sup.SupplyError):
            self._add_cost(moq=500)  # 首档起量必须等于 MOQ
        with self.assertRaises(sup.SupplyError):
            self._add_cost(currency="")
        with self.assertRaises(sup.SupplyError):
            self._add_cost(observed_at=None)
        with self.assertRaises(sup.SupplyError):
            self._add_cost(channel="retail")  # 零售价不能当成本
        with self.assertRaises(sup.SupplyError):
            self._add_cost(spec_state="maybe")
        self.assertEqual(self.svc.store.list_supplier_costs("scout-b1", "operational", self.gid), [])

    def test_price_and_amounts_use_decimal_rounding(self):
        self._add_cost(tiers="3:0.105\n7:1.005")
        row = self._check(3)["reference"][0]
        self.assertEqual((row["unit_price"], row["goods_amount"]), ("0.105", "0.32"))  # 0.315 → 按分四舍五入
        row = self._check(7)["reference"][0]
        self.assertEqual(row["goods_amount"], "7.04")  # 7.035 → 7.04，二进制浮点会算成 7.03

    # ---- 核算

    def test_tier_boundaries(self):
        self._all_included()
        price = lambda q: self._check(q)["reference"][0]  # noqa: E731
        self.assertFalse(price(199)["usable"])
        self.assertIn("低于起订量 200 个", price(199)["reason"])
        self.assertEqual((price(200)["unit_price"], price(499)["unit_price"]), ("23", "23"))
        self.assertEqual((price(500)["unit_price"], price(999)["unit_price"]), ("22", "22"))
        self.assertEqual(price(1000)["unit_price"], "21")
        self.assertEqual((price(200)["goods_amount"], price(200)["batch_amount"]), ("4600.00", "4600.00"))
        self.assertEqual(price(1000)["goods_amount"], "21000.00")
        self.assertEqual(price("1,500")["goods_amount"], "31500.00")

    def test_all_included_vs_separate_vs_unknown(self):
        self._all_included(supplier="全含厂")
        self._all_included(supplier="运费另计厂", url="https://detail.1688.com/offer/2.html", freight="separate")
        self._all_included(supplier="税未知厂", url="https://detail.1688.com/offer/3.html", tax="unknown", freight="separate")
        rows = {r["supplier"]: r for r in self._check(500)["reference"]}
        self.assertEqual((rows["全含厂"]["missing"], rows["全含厂"]["batch_amount"]), ([], "11000.00"))
        self.assertEqual(rows["全含厂"]["goods_amount"], "11000.00")
        for name, missing in (("运费另计厂", ["运费另计"]), ("税未知厂", ["税未知", "运费另计"])):
            self.assertTrue(rows[name]["usable"])  # 单价可用
            self.assertEqual(rows[name]["goods_amount"], "11000.00")  # 货款已知
            self.assertEqual(rows[name]["missing"], missing)  # 另计与未知分别标明
            self.assertIsNone(rows[name]["batch_amount"])  # 批次成本不按零

    def test_spec_not_matched_blocks(self):
        self._all_included(supplier="未核对厂", url="https://detail.1688.com/offer/1.html", spec_state="unknown")
        self._all_included(supplier="差异厂", url="https://detail.1688.com/offer/2.html", spec_state="different", difference="无止挡块")
        rows = {r["supplier"]: r for r in self._check(500)["reference"]}
        for name in ("未核对厂", "差异厂"):
            self.assertFalse(rows[name]["usable"])
            self.assertIsNone(rows[name]["batch_amount"])
            self.assertIsNone(rows[name]["unit_price"])
        self.assertIn("规格未核对", rows["未核对厂"]["reason"])
        self.assertIn("规格有差异", rows["差异厂"]["reason"])
        self.assertEqual(self._check(500)["usable_count"], 0)

    def test_market_contrast_is_never_usable_and_not_for_estimation(self):
        self._all_included(relation="market", supplier="同类木盒厂", difference="是收纳盒，不是桌架")
        out = self._check(500)
        row = out["market"][0]
        self.assertFalse(row["usable"])
        self.assertIsNone(row["batch_amount"])
        self.assertEqual(row["reference_goods"], {"quantity": 500, "unit_price": "22", "goods": "11000.00", "currency": "CNY"})
        self.assertIn("不进入估算", row["reason"])
        self.assertEqual((out["reference"], out["quote"], out["usable_count"], out["usable_currencies"], out["demands"]), ([], [], 0, [], []))
        # 低于起订量或币种不符时连参考货值也不给
        self.assertIsNone(self._check(100)["market"][0]["reference_goods"])
        self.assertIsNone(self._check(500, currency="USD")["market"][0]["reference_goods"])

    def test_currency_mismatch_and_no_cross_currency_sum(self):
        self._all_included(supplier="人民币厂", url="https://detail.1688.com/offer/1.html")
        self._all_included(supplier="dollar maker", url="https://detail.1688.com/offer/2.html", currency="USD", unit="pcs")
        out = self._check(500)
        self.assertEqual((out["usable_count"], out["usable_currencies"]), (2, ["CNY", "USD"]))
        self.assertNotIn("total", out)  # 从不跨记录、跨币种相加
        rows = {r["currency"]: r for r in self._check(500, currency="CNY")["reference"]}
        self.assertTrue(rows["CNY"]["usable"])
        self.assertFalse(rows["USD"]["usable"])
        self.assertIn("不与 CNY 合并", rows["USD"]["reason"])
        with self.assertRaises(sup.SupplyError):
            self._check(500, currency="RMB?")
        with self.assertRaises(sup.SupplyError):
            self._check(0)
        with self.assertRaises(sup.SupplyError):
            self._check("many")

    def test_stale_expired_and_unknown_moq_are_unusable(self):
        self._all_included(supplier="过期厂", url="https://detail.1688.com/offer/1.html", observed_at="2026-10-01T00:00")
        self._all_included(supplier="失效厂", url="https://detail.1688.com/offer/2.html", valid_until="2026-12-01")
        self._all_included(supplier="有效厂", url="https://detail.1688.com/offer/3.html", valid_until="2026-12-31")
        self._all_included(supplier="未来厂", url="https://detail.1688.com/offer/4.html", observed_at="2027-01-01T00:00")
        # 起订量未知：绕过表单直接入库，核对逻辑不得放行
        base = dict(self.svc.store.list_supplier_costs("scout-b1", "operational", self.gid)[0])
        self.svc.store.add_supplier_cost({**base, "cost_id": "cost-x", "fingerprint": "x" * 24, "moq": None, "supplier": "无起订厂",
                                          "observed_at": "2026-12-05T10:00:00Z"})
        rows = {r["supplier"]: r for r in self._check(500)["reference"]}
        self.assertIn("已过期", rows["过期厂"]["reason"])
        self.assertIn("有效期已过", rows["失效厂"]["reason"])
        self.assertTrue(rows["有效厂"]["usable"])
        self.assertIn("晚于当前", rows["未来厂"]["reason"])
        self.assertIn("起订量未知", rows["无起订厂"]["reason"])
        self.assertEqual(self._check(500)["usable_count"], 1)

    # ---- 隔离、撤权、分列

    def test_quote_and_reference_listed_separately_without_replacing_cost(self):
        self._source()
        self._all_included(kind="quote", supplier="报价厂")
        view = self.svc.evaluate(*CTX, self.gid, now=NOW)
        self.assertEqual((view["cost"]["amount"], view["cost"]["currency"]), (25, "USD"))  # 原现货最低价不受影响
        self.assertEqual([r["kind"] for r in view["supplier_costs"]], ["quote"])
        out = self._check(500)
        self.assertEqual((len(out["reference"]), [r["supplier"] for r in out["quote"]]), (0, ["报价厂"]))
        self._add_cost(supplier="公开厂", url="https://detail.1688.com/offer/9.html")
        out = self._check(500)
        self.assertEqual(([r["supplier"] for r in out["reference"]], [r["supplier"] for r in out["quote"]]), (["公开厂"], ["报价厂"]))

    def test_isolation_by_scout_data_class_and_group(self):
        self._all_included()
        self._add("v9", "c9", "storage jig", cid="UC-S", data_class="simulated")
        sim_gid = agg.PathBAggregateService.aggregate(self.agg, "scout-b1", data_class="simulated", now=NOW)["groups"][0]["group_id"]
        self.svc.add_supplier_cost("scout-b1", "simulated", "review", sim_gid, self._form(), by="op", now=NOW)
        self.assertEqual(len(self.svc.store.list_supplier_costs("scout-b1", "operational", self.gid)), 1)
        # 组号由产品与用途决定，两个数据类别下相同：隔离靠 data_class 字段
        sim_rows = self.svc.store.list_supplier_costs("scout-b1", "simulated", sim_gid)
        self.assertEqual([r["data_class"] for r in sim_rows], ["simulated"])
        self.assertNotIn(sim_rows[0]["cost_id"], {r["cost_id"] for r in self.svc.store.list_supplier_costs("scout-b1", "operational", self.gid)})
        self.assertEqual(len(self.svc.store.list_supplier_costs("scout-b2", "operational", self.gid)), 0)
        self.assertEqual([r["data_class"] for r in self.svc.cost_check("scout-b1", "simulated", "review", self.gid, 500, now=NOW)["reference"]],
                         ["simulated"])  # 同一组号在模拟类别下只看到模拟类别的记录
        with self.assertRaises(sup.SupplyError):
            self.svc.cost_check("scout-b1", "operational", "review", "no-such-group", 500, now=NOW)

    def test_revoked_source_blocks_registration_and_check(self):
        self._all_included()
        self.assertEqual(self._check(500)["usable_count"], 1)
        self.wb.update_source("src-yt-test", usage_policy="forbidden", auth_note="revoked")
        with self.assertRaises(sup.SupplyError):
            self._add_cost(supplier="撤权后", url="https://detail.1688.com/offer/5.html")
        with self.assertRaises(sup.SupplyError):
            self._check(500)
        with self.assertRaises(sup.SupplyError):
            self.svc.evaluate(*CTX, self.gid, now=NOW)

    # ---- Web

    def test_web_page_register_and_check(self):
        store = webstore.Store(Path(__file__).resolve().parent.parent / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web.App(store, workbench=self.wb)
        host = "127.0.0.1:8934"
        headers = {"Origin": f"http://{host}", "Content-Type": "application/x-www-form-urlencoded"}
        base = {"scout_id": "scout-b1", "data_class": "operational", "decision": "review", "group_id": self.gid}

        def post(**extra):
            return app.post("/pathb/supply/cost", host, urllib.parse.urlencode({**base, **extra}).encode(), headers)

        page = f"/pathb/supply?scout_id=scout-b1&data_class=operational&decision=review&group_id={self.gid}"
        html = app.get(page, host)[2].decode()
        for needle in ("国内供应商成本核查", 'id="cost-reference"', 'id="cost-quote"', 'action="/pathb/supply/cost"', 'name="cost_qty"',
                       'name="spec_state"', "公开参考（0 条）", "实报（0 条）"):
            self.assertIn(needle, html)
        self.assertNotIn('id="cost-market"', html)
        self.assertEqual(post(**{k: v for k, v in self._form(tax="included", freight="separate").items() if k != "tiers"},
                              tiers="200:23\n500:22", by="op")[0], 303)
        status, _t, loc = post(**{k: v for k, v in self._form(tax="included", freight="separate").items() if k != "tiers"},
                              tiers="200:23\n500:22", by="op")  # 与第一次内容相同
        self.assertEqual((status, "未重复添加" in urllib.parse.unquote(loc.decode())), (303, True))
        status, _t, loc = post(supplier="x", url="https://x.example/a", observed_at="2026-12-05T10:00", currency="CNY",
                               unit="个", tiers="200:0", by="op")
        self.assertEqual((status, "err=" in loc.decode()), (303, True))
        status, _t, body = app.get(page + "&cost_qty=500", host)
        html = body.decode()
        self.assertEqual(status, 200)
        # 税已含：另计与未知分别标明，批次成本不按零
        for needle in ('id="cost-check-result"', "可用 1 条", "单价 22 CNY", "货款 11000.00 CNY",
                       "批次成本未知（运费另计、打样未知、包装未知；不按零）", 'id="cost-estimation-links"'):
            self.assertIn(needle, html)
        assert_balanced_html(self, html)
        # 市场对照在页面上只给参考货值，并明确不进入估算
        post(supplier="同类厂", url="https://x.example/m", observed_at="2026-12-05T10:00", currency="CNY", unit="个",
             tiers="100:9", relation="market", by="op")
        html = app.get(page + "&cost_qty=100", host)[2].decode()
        self.assertIn('id="cost-market"', html)
        self.assertIn("参考货值 900.00 CNY", html)
        self.assertIn("不算本需求可用，不进入估算", html)
        status, _t, body = app.get(page + "&cost_qty=abc", host)
        self.assertEqual(status, 200)
        self.assertIn("目标数量须为正整数", body.decode())

    def _source(self):
        self.svc.add_manual_source(*CTX, self.gid, {"url": "https://shop.example/jig", "title": "Bench Jig Pro", "market": "US",
                                                    "price": "25", "currency": "USD", "observed_at": "2026-12-05T10:00"},
                                   by="op", now=NOW)


if __name__ == "__main__":
    unittest.main()
