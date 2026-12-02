"""P3 · Amazon ASIN 销量与 FBA 库存独立测试：参数边界、回放零外网、请求形状、无配置状态。

只注入 amazon_get 替身；全程禁止 socket；不修改 web.py / 仓库 fixtures。
"""

from __future__ import annotations

import importlib
import socket
import sys
import types
import unittest
from unittest import mock
from datetime import datetime, timezone
from html import escape
import re
import urllib.request
from urllib.parse import parse_qs

from pigsy_scout import amazon_quantities as aq

US = aq.MARKETPLACE_IDS["US"]
Q = {"asin": ["B0DEMO0001"], "market": ["US"], "start": ["2026-11-01"], "end": ["2026-11-08"], "sku": ["DEMO-SKU-1"]}


class NoNetwork(unittest.TestCase):
    """所有用例的基类：任何 socket 创建都直接失败。"""

    def setUp(self):
        self._orig_socket = socket.socket
        self._orig_connect = socket.create_connection

        def blocked(*a, **k):
            raise AssertionError("测试中不应创建网络连接")

        socket.socket = blocked
        socket.create_connection = blocked
        self.imports = []
        self._orig_import = importlib.import_module
        importlib.import_module = self._tracking_import

    def tearDown(self):
        socket.socket = self._orig_socket
        socket.create_connection = self._orig_connect
        importlib.import_module = self._orig_import

    def _tracking_import(self, name, *a, **k):
        self.imports.append(name)
        if name == "pigsy_scout.product_sources":
            raise ModuleNotFoundError(name="pigsy_scout.product_sources")
        return self._orig_import(name, *a, **k)

    def handle(self, query, *, replay_only=True, amazon_get=None):
        return aq.handle(query, replay_only=replay_only, amazon_get=amazon_get)


def _table(html: str) -> str:
    """只取结果表格，避开说明横幅里的「未知」字样。"""

    return html[html.index("<tbody>"):html.index("</tbody>")]


REQ_INTERVAL = "2026-11-01T00:00:00Z--2026-11-08T00:00:00Z"


def ok_sales(count, interval=REQ_INTERVAL):
    return {"payload": [{"interval": interval, "unitCount": count, "orderCount": 3}]}


def ok_inventory(qty=35, *, asin="B0DEMO0001", sku="DEMO-SKU-1", market_id=US, last="2026-11-20T03:14:00Z"):
    return {"payload": {"granularity": {"granularityType": "Marketplace", "granularityId": market_id},
                        "inventorySummaries": [{"asin": asin, "fnSku": "X00DEMO", "sellerSku": sku, "condition": "New",
                                               "inventoryDetails": {"fulfillableQuantity": qty}, "lastUpdatedTime": last}]}}


class MockAmazon:
    """与 P1 amazon_get(market, path, params) 同签名的替身，记录每次调用。"""

    def __init__(self, sales=None, inventory=None, exc=None, exc_on=2):
        self.calls = []
        self.sales = sales if sales is not None else ok_sales(128)
        self.inventory = inventory if inventory is not None else ok_inventory()
        self.exc, self.exc_on = exc, exc_on

    def __call__(self, market, path, params):
        self.calls.append((market, path, dict(params)))
        if self.exc is not None and len(self.calls) == self.exc_on:
            raise self.exc
        if path == aq.SALES_PATH:
            return self.sales
        if path == aq.INVENTORY_PATH:
            return self.inventory
        raise AssertionError(f"未预期的路径 {path}")


class PublicError(Exception):
    """与 P1 的 AmazonError 同形：status（未发请求为 0）、code、str(exc) 可展示。"""

    def __init__(self, status, code, message="x"):
        super().__init__(message)
        self.status, self.code = status, code


class InputValidation(NoNetwork):
    def assert_400(self, query, fragment):
        status, title, html = self.handle(query)
        self.assertEqual((status, title), (400, aq.TITLE))
        self.assertIn(fragment, html)
        self.assertIn('class="notice-banner notice-bad"', html)
        self.assertEqual(self.imports, [])

    def test_asin_must_be_exact_ten_chars(self):
        for bad in ("B0DEMO001", "B0DEMO00011", "B0DEMO-001", "B0DEMO 001<script>"):
            self.assert_400({**Q, "asin": [bad]}, "ASIN 必须是 10 位")

    def test_market_must_be_supported(self):
        self.assert_400({**Q, "market": ["XX"]}, "市场须为受支持的站点码")
        self.assert_400({k: v for k, v in Q.items() if k != "market"}, "市场须为受支持的站点码")

    def test_missing_start_or_end(self):
        self.assert_400({k: v for k, v in Q.items() if k != "start"}, "start 须为 ISO8601")
        self.assert_400({**Q, "end": [""]}, "end 须为 ISO8601")

    def test_malformed_and_impossible_instants(self):
        for bad in ("2026-13-01", "2026-02-30", "20261101", "2026-11-01T00:00", "2026-11-01 00:00:00Z", "2026-11-01T25:00:00Z"):
            self.assert_400({**Q, "start": [bad]}, "start")

    def test_end_must_follow_start(self):
        self.assert_400({**Q, "end": ["2026-11-01"]}, "end 必须晚于 start")
        self.assert_400({**Q, "end": ["2026-10-31T23:59:59Z"]}, "end 必须晚于 start")

    def test_interval_capped_at_two_years(self):
        # 731 天允许；732 天拒绝（2024-03-01 起的两个平年 + 1 天）
        ok = aq.norm_interval("2024-03-01", "2026-03-02")
        self.assertEqual(ok[2], "2024-03-01T00:00:00Z--2026-03-02T00:00:00Z")
        self.assert_400({**Q, "start": ["2024-03-01"], "end": ["2026-03-03"]}, "不能超过 2 年")

    def test_offsets_normalised_to_utc(self):
        start, end, interval = aq.norm_interval("2026-11-01T08:00:00+08:00", "2026-11-07T19:00:00-05:00")
        self.assertEqual(start, datetime(2026, 11, 1, tzinfo=timezone.utc))
        self.assertEqual(interval, "2026-11-01T00:00:00Z--2026-11-08T00:00:00Z")
        self.assertEqual(aq.norm_interval("2026-11-01T00:00:00Z", "2026-11-08")[2],
                         "2026-11-01T00:00:00Z--2026-11-08T00:00:00Z")
        # 小数秒 1–6 位在 3.11 与 3.14 下解析一致
        self.assertEqual(aq.norm_instant("start", "2026-11-01T00:00:00.5Z").microsecond, 500000)
        self.assertEqual(aq.norm_instant("start", "2026-11-01T00:00:00.123456Z").microsecond, 123456)

    def test_sku_rejects_control_characters_only(self):
        self.assertEqual(aq.norm_sku("  a-b_c.d "), "a-b_c.d")
        self.assert_400({**Q, "sku": ["DEMO\nSKU"]}, "SKU 不能含控制字符")

    def test_market_table_covers_region_and_is_uppercased(self):
        self.assertEqual(set(aq.REGION_BY_MARKET), set(aq.MARKETPLACE_IDS))
        self.assertEqual(len(set(aq.MARKETPLACE_IDS.values())), len(aq.MARKETPLACE_IDS))
        self.assertEqual(aq.norm_market(" uk "), "UK")


class Replay(NoNetwork):
    def result(self, query):
        mock = MockAmazon()
        res = aq.fetch_quantities(
            asin=aq.norm_asin(query["asin"][0]), market=aq.norm_market(query["market"][0]),
            start=query.get("start", ["2026-11-01"])[0], end=query.get("end", ["2026-11-08"])[0],
            sku=query.get("sku", [""])[0], replay_only=True, amazon_get=mock)
        self.assertEqual(mock.calls, [], "回放不得调用 amazon_get")
        return res

    def test_replay_never_imports_p1_never_calls_network(self):
        status, _, html = self.handle(Q)
        self.assertEqual(status, 200)
        self.assertEqual(self.imports, [])
        self.assertIn("回放 · 合成样本（模拟）", html)

    def test_full_sample_renders_sales_and_fba_inventory(self):
        res = self.result(Q)
        self.assertEqual(res["mode"], "replay")
        self.assertEqual((res["sales"]["state"], res["sales"]["unit_count"]), ("ok", 128))
        self.assertEqual(res["sales"]["interval"], REQ_INTERVAL)
        self.assertEqual(res["inventory"], {"state": "ok", "fulfillable": 35, "last_updated": "2026-11-20T03:14:00Z", "message": ""})
        html = self.handle(Q)[2]
        for text in ("<b>128</b>", "<b>35</b>", "2026-11-20T03:14:00Z", "DEMO-SKU-1", "ATVPDKIKX0DER", "授权账号自身", "FBA 可售"):
            self.assertIn(text, html)

    def test_zero_missing_and_no_record_are_distinct(self):
        zero = self.result({**Q, "asin": ["B0DEMO0002"], "sku": ["DEMO-SKU-2"]})
        self.assertEqual((zero["sales"]["state"], zero["sales"]["unit_count"]), ("zero", 0))
        self.assertEqual((zero["inventory"]["state"], zero["inventory"]["fulfillable"]), ("zero", 0))
        missing = self.result({**Q, "asin": ["B0DEMO0003"], "sku": ["DEMO-SKU-3"]})
        self.assertEqual(missing["sales"]["state"], "missing")
        self.assertIsNone(missing["sales"]["unit_count"])
        self.assertEqual(missing["inventory"]["state"], "missing")
        self.assertIsNone(missing["inventory"]["fulfillable"])
        none = self.result({**Q, "asin": ["B0DEMO0004"], "sku": ["DEMO-SKU-4"]})
        self.assertEqual(none["sales"]["state"], "no_result")
        self.assertEqual(none["inventory"]["state"], "no_result")

        html2 = self.handle({**Q, "asin": ["B0DEMO0002"], "sku": ["DEMO-SKU-2"]})[2]
        html3 = self.handle({**Q, "asin": ["B0DEMO0003"], "sku": ["DEMO-SKU-3"]})[2]
        html4 = self.handle({**Q, "asin": ["B0DEMO0004"], "sku": ["DEMO-SKU-4"]})[2]
        self.assertIn("<b>0</b>", html2)
        self.assertIn("未知", html3)
        self.assertNotIn("<b>0</b>", html3)
        self.assertIn("无记录", html4)
        self.assertNotIn("<b>0</b>", html4)
        self.assertNotIn("未知", _table(html4))  # 无记录不写成未知

    def test_mismatched_asin_sku_or_market_hides_quantities(self):
        res = self.result({**Q, "asin": ["B0DEMO0005"], "sku": ["DEMO-SKU-5"]})
        self.assertEqual(res["inventory"]["state"], "mismatch")
        self.assertIsNone(res["inventory"]["fulfillable"])
        html = self.handle({**Q, "asin": ["B0DEMO0005"], "sku": ["DEMO-SKU-5"]})[2]
        self.assertNotIn("999", html)
        self.assertIn("不一致", html)

    def test_without_sku_inventory_is_not_requested(self):
        res = self.result({k: v for k, v in Q.items() if k != "sku"})
        self.assertEqual(res["inventory"], {"state": "sku_missing", "message": ""})
        self.assertIn("未提供卖家 SKU，未请求库存", self.handle({k: v for k, v in Q.items() if k != "sku"})[2])

    def test_unknown_asin_in_replay_is_not_a_live_lookup(self):
        res = self.result({**Q, "asin": ["B0NOSAMPLE"], "sku": ["X"]})
        self.assertEqual(res["block"]["state"], "no_sample")
        self.assertIsNone(res["sales"])
        self.assertIn("回放样本中没有", self.handle({**Q, "asin": ["B0NOSAMPLE"]})[2])
        self.assertEqual(self.imports, [])

    def test_non_us_market_sample(self):
        res = self.result({**Q, "asin": ["B0DEMO0006"], "market": ["UK"], "sku": ["DEMO-SKU-6"]})
        self.assertEqual(res["marketplace_id"], aq.MARKETPLACE_IDS["UK"])
        self.assertEqual((res["sales"]["unit_count"], res["inventory"]["fulfillable"]), (42, 12))

    def test_other_interval_never_returns_sample_sales(self):
        # 样本销量只对样本区间有意义；同一 ASIN 换周期不给原数字，库存快照不受区间影响
        other = {**Q, "start": ["2026-10-01"], "end": ["2026-10-08"]}
        res = self.result(other)
        self.assertEqual((res["sales"]["state"], res["sales"]["unit_count"]), ("interval_mismatch", None))
        self.assertIn("回放样本只覆盖区间", res["sales"]["message"])
        self.assertEqual(res["inventory"]["fulfillable"], 35)
        html = self.handle(other)[2]
        self.assertNotIn("128", html)
        self.assertIn("2026-10-01T00:00:00Z--2026-10-08T00:00:00Z", html)
        # 等价写法（+00:00 偏移、同一时刻）算同一区间
        same = self.result({**Q, "start": ["2026-11-01T00:00:00+00:00"], "end": ["2026-11-08T00:00:00+00:00"]})
        self.assertEqual(same["sales"]["unit_count"], 128)

    def test_replay_with_urllib_patched_to_raise(self):
        # 回放分支必须直接返回：真实传输层一被调用就失败
        def boom(*a, **k):
            raise AssertionError("回放不得经 urllib 外联")

        with mock.patch.object(urllib.request, "urlopen", boom):
            html = self.handle(Q)[2]
        self.assertIn("<b>128</b>", html)
        self.assertEqual(self.imports, [])

    assert_400 = InputValidation.assert_400

    def test_asin_without_interval_prompts_instead_of_querying(self):
        # P1 的链接只带 market + asin：不替用户决定区间，不发请求
        mock = MockAmazon()
        status, _, html = self.handle({"asin": ["B0DEMO0001"], "market": ["US"]}, replay_only=False, amazon_get=mock)
        self.assertEqual((status, mock.calls), (200, []))
        self.assertIn("请确认统计区间", html)
        self.assertNotIn("amazon-quantities-result", html)
        self.assertIn('name="asin" value="B0DEMO0001"', html)
        d_start, d_end = aq.default_interval(datetime(2026, 12, 2, tzinfo=timezone.utc))
        self.assertEqual((d_start, d_end), ("2026-11-25", "2026-12-02"))

    def test_partial_interval_is_an_error(self):
        self.assert_400({"asin": ["B0DEMO0001"], "market": ["US"], "start": ["2026-11-01"]}, "end 须为 ISO8601")

    def test_p1_exact_replay_asin_works_end_to_end(self):
        # fixtures/product-synthetic/p1-amazon.json 里的精确 ASIN：P1 回放 → 点链接 → P3 回放
        link = aq.example_link("B0SYNTH001", "US", "SYNTH-SKU-001")
        status, _, html = self.handle(parse_qs(link.split("?", 1)[1], keep_blank_values=True))[0:3]
        self.assertEqual(status, 200)
        body = _table(html)
        self.assertIn("<b>64</b>", body)
        self.assertIn("<b>21</b>", body)
        self.assertIn("SYNTH-SKU-001", body)
        self.assertIn("回放 · 合成样本（模拟）", html)

    def test_examples_are_clickable_with_fixed_interval_and_sku(self):
        html = self.handle({})[2]
        self.assertIn(escape(aq.example_link("B0SYNTH001", "US", "SYNTH-SKU-001"), quote=True), html)
        self.assertIn("start=2026-11-01T00%3A00%3A00Z", aq.example_link("B0SYNTH001", "US", "SYNTH-SKU-001"))
        self.assertIn("回放示例（合成数据，点击即查）", html)
        for asin, market, sku, _ in aq.REPLAY_EXAMPLES:
            self.assertIn((asin, market), aq.REPLAY_SAMPLES)
            status, _, page = self.handle(parse_qs(aq.example_link(asin, market, sku).split("?", 1)[1], keep_blank_values=True))
            self.assertEqual(status, 200)
            self.assertIn("<tbody>", page)

    def test_p1_link_without_interval_offers_replay_interval(self):
        # P1 的链接形态：只带 market + asin。回放且有样本时预填样本区间并给出链接，点击即得数
        mock = MockAmazon()
        status, _, html = self.handle({"market": ["US"], "asin": ["B0SYNTH001"]}, amazon_get=mock)
        # 实时模式下没有「回放区间」可预填，仍是确认提示
        self.assertIn("请确认统计区间", self.handle({"market": ["US"], "asin": ["B0SYNTH001"]}, replay_only=False, amazon_get=mock)[2])
        self.assertEqual((status, mock.calls), (200, []))
        link = escape(aq.example_link("B0SYNTH001", "US", "SYNTH-SKU-001"), quote=True)
        self.assertIn(f'<a href="{link}">用回放区间查询</a>', html)
        self.assertIn('name="start" value="2026-11-01T00:00:00Z"', html)
        self.assertIn('name="end" value="2026-11-08T00:00:00Z"', html)
        status, _, html2 = self.handle(parse_qs(aq.example_link("B0SYNTH001", "US", "SYNTH-SKU-001").split("?", 1)[1], keep_blank_values=True))
        self.assertIn("<b>64</b>", html2)
        # 回放里没有样本的 ASIN：仍是确认区间的提示
        html3 = self.handle({"market": ["US"], "asin": ["B0NOSAMPLE"]})[2]
        self.assertIn("请确认统计区间", html3)
        self.assertNotIn("用回放区间查询", html3)

    def test_no_params_shows_intro_and_form(self):
        status, title, html = self.handle({})
        self.assertEqual((status, title), (200, aq.TITLE))
        self.assertIn('action="/amazon-quantities"', html)
        self.assertIn("granularity=Total", html)
        self.assertIn("无需填写店铺", html)
        self.assertNotIn("amazon-quantities-result", html)


class LiveRequestShape(NoNetwork):
    def test_sales_and_inventory_requests_are_filtered_to_one_asin_or_sku(self):
        mock = MockAmazon()
        status, _, html = self.handle(Q, replay_only=False, amazon_get=mock)
        self.assertEqual(status, 200)
        self.assertEqual(mock.calls, [
            ("US", aq.SALES_PATH, {"marketplaceIds": US, "interval": "2026-11-01T00:00:00Z--2026-11-08T00:00:00Z",
                                   "granularity": "Total", "asin": "B0DEMO0001"}),
            ("US", aq.INVENTORY_PATH, {"marketplaceIds": US, "granularityType": "Marketplace", "granularityId": US,
                                       "sellerSku": "DEMO-SKU-1", "details": "true"}),
        ])
        self.assertIn("实时 · 授权账号", html)
        self.assertIn("<b>128</b>", html)
        for text in ("包含该账号的所有履约网络", "FBA 可售", "不是平台总量"):
            self.assertIn(text, html)

    def test_without_sku_only_one_filtered_call(self):
        mock = MockAmazon()
        self.handle({k: v for k, v in Q.items() if k != "sku"}, replay_only=False, amazon_get=mock)
        self.assertEqual(len(mock.calls), 1)
        market, path, params = mock.calls[0]
        self.assertEqual(params["asin"], "B0DEMO0001")
        self.assertNotIn("sellerSkus", params)

    def test_market_passed_through_for_regional_host(self):
        for market, region in (("US", "na"), ("DE", "eu"), ("JP", "fe"), ("UK", "eu"), ("BR", "na")):
            mock = MockAmazon()
            aq.fetch_quantities(asin="B0DEMO0006", market=market, start="2026-11-01", end="2026-11-08",
                                sku="", replay_only=False, amazon_get=mock)
            self.assertEqual(mock.calls[0][0], market, region)
            self.assertEqual(mock.calls[0][2]["marketplaceIds"], aq.MARKETPLACE_IDS[market])
            self.assertEqual(aq.REGION_BY_MARKET[market], region)

    def test_every_call_carries_exactly_one_filter(self):
        mock = MockAmazon()
        aq.fetch_quantities(asin="B0792R1RSN", market="US", start="2026-11-01T08:00:00+08:00",
                            end="2026-11-02T08:00:00+08:00", sku="S/1", replay_only=False, amazon_get=mock)
        sales, inv = mock.calls[0][2], mock.calls[1][2]
        self.assertEqual((sales["asin"], sales["granularity"], sales["interval"]),
                         ("B0792R1RSN", "Total", "2026-11-01T00:00:00Z--2026-11-02T00:00:00Z"))
        self.assertNotIn("sku", sales)  # asin 与 sku 互斥，销量只按 ASIN
        self.assertEqual((inv["sellerSku"], inv["granularityId"], inv["details"]), ("S/1", US, "true"))
        for params in (sales, inv):
            self.assertNotIn("sellerSkus", params)
            self.assertNotIn("nextToken", params)
            self.assertNotIn("startDateTime", params)

    def test_asin_is_normalised_before_request(self):
        mock = MockAmazon()
        aq.fetch_quantities(asin=aq.norm_asin(" b0demo0001 "), market="US", start="2026-11-01", end="2026-11-08",
                            sku="", replay_only=False, amazon_get=mock)
        self.assertEqual(mock.calls[0][2]["asin"], "B0DEMO0001")


START, END, _ = aq.norm_interval("2026-11-01", "2026-11-08")
LOCAL_INTERVAL = "2026-10-31T16:00:00-08:00--2026-11-07T16:00:00-08:00"  # 同一时段，市场本地时区表示


def read_sales(resp, start=START, end=END):
    return aq.read_sales(resp, start=start, end=end)


class ResponseReading(NoNetwork):
    def test_sales_states(self):
        self.assertEqual(read_sales({"payload": []})["state"], "no_result")
        # 缺 interval 的记录即使带 unitCount 也不给数值；缺 unitCount 则为未知
        self.assertEqual(read_sales({"payload": [{"interval": REQ_INTERVAL, "unitCount": 0}]})["state"], "zero")
        self.assertEqual(read_sales({"payload": [{"unitCount": 0}]})["state"], "missing")
        self.assertEqual(read_sales({"payload": [{"interval": REQ_INTERVAL, "unitCount": None}]})["state"], "missing")
        self.assertEqual(read_sales({"payload": [{"interval": "x"}]})["state"], "missing")
        self.assertEqual(read_sales({"payload": [{"unitCount": "12"}]})["state"], "missing")
        self.assertEqual(read_sales({"payload": [{"unitCount": True}]})["state"], "missing")
        two = read_sales({"payload": [{"unitCount": 1}, {"unitCount": 2}]})
        self.assertEqual((two["state"], two["unit_count"]), ("error", None))
        self.assertEqual(read_sales({"errors": [{"code": "Unauthorized"}]})["state"], "error")
        self.assertEqual(read_sales({"payload": {}})["state"], "error")
        self.assertEqual(read_sales(None)["state"], "error")

    def test_sales_rejects_negative_count(self):
        res = read_sales({"payload": [{"interval": REQ_INTERVAL, "unitCount": -3}]})
        self.assertEqual((res["state"], res["unit_count"]), ("error", None))
        self.assertIn("负数", res["message"])

    def test_sales_checks_returned_interval(self):
        # 同一时段换成市场本地时区表示：接受
        local = read_sales({"payload": [{"interval": LOCAL_INTERVAL, "unitCount": 9}]})
        self.assertEqual((local["state"], local["unit_count"], local["interval"]), ("ok", 9, LOCAL_INTERVAL))
        # 缺失、非 ISO、相对时刻（无时区）：都不给数值
        for interval in ["", "2026-11-01", "2026-11-01T00:00:00--2026-11-08T00:00:00", "garbage", None]:
            res = read_sales({"payload": [{"interval": interval, "unitCount": 9}]})
            self.assertEqual((res["state"], res["unit_count"]), ("missing", None), interval)
            self.assertIn("interval", res["message"])
        for interval in ("2026-11-08T00:00:00Z--2026-11-01T00:00:00Z", REQ_INTERVAL.replace("2026-11-08", "2026-11-09")):
            res = read_sales({"payload": [{"interval": interval, "unitCount": 9}]})
            self.assertEqual((res["state"], res["unit_count"]), ("missing", None))
            self.assertIn("不是同一时段", res["message"])
        # 同长但平移的区间不得被归到所查周期：错一天、错一周（同为 7 天）都拒绝
        for shifted in ("2026-11-02T00:00:00Z--2026-11-09T00:00:00Z",
                        "2026-11-08T00:00:00Z--2026-11-15T00:00:00Z",
                        "2026-11-01T08:00:00Z--2026-11-08T08:00:00Z",
                        "2026-10-31T16:00:00-08:00--2026-11-07T17:00:00-08:00"):
            res = read_sales({"payload": [{"interval": shifted, "unitCount": 9}]})
            self.assertEqual((res["state"], res["unit_count"]), ("missing", None), shifted)
            self.assertIn("不是同一时段", res["message"])
        # 只差 1 秒也不行
        res = read_sales({"payload": [{"interval": "2026-11-01T00:00:01Z--2026-11-08T00:00:00Z", "unitCount": 9}]})
        self.assertEqual(res["state"], "missing")

    def test_sales_shifted_week_is_unknown_through_handle(self):
        mock = MockAmazon(sales=ok_sales(500, interval="2026-11-08T00:00:00Z--2026-11-15T00:00:00Z"))
        html = self.handle({k: v for k, v in Q.items() if k != "sku"}, replay_only=False, amazon_get=mock)[2]
        row = re.findall(r"<tr>(.*?)</tr>", _table(html))[0]
        self.assertNotIn("500", html)
        self.assertIn("未知", row)

    def test_inventory_checks_asin_sku_market(self):
        good = aq.read_inventory(ok_inventory(), asin="B0DEMO0001", sku="DEMO-SKU-1", market="US")
        self.assertEqual(good, {"state": "ok", "fulfillable": 35, "last_updated": "2026-11-20T03:14:00Z", "message": ""})
        self.assertEqual(aq.read_inventory(ok_inventory(asin="b0demo0001"), asin="B0DEMO0001", sku="DEMO-SKU-1", market="US")["state"], "ok")
        self.assertEqual(aq.read_inventory(ok_inventory(asin="B0DEMO9999"), asin="B0DEMO0001", sku="DEMO-SKU-1", market="US")["state"], "mismatch")
        self.assertEqual(aq.read_inventory(ok_inventory(sku="demo-sku-1"), asin="B0DEMO0001", sku="DEMO-SKU-1", market="US")["state"], "mismatch")
        self.assertEqual(aq.read_inventory(ok_inventory(market_id=aq.MARKETPLACE_IDS["UK"]), asin="B0DEMO0001", sku="DEMO-SKU-1", market="US")["state"], "mismatch")
        self.assertEqual(aq.read_inventory(ok_inventory(0), asin="B0DEMO0001", sku="DEMO-SKU-1", market="US")["state"], "zero")
        self.assertEqual(aq.read_inventory(ok_inventory(None), asin="B0DEMO0001", sku="DEMO-SKU-1", market="US")["state"], "missing")
        self.assertEqual(aq.read_inventory(ok_inventory(-1), asin="B0DEMO0001", sku="DEMO-SKU-1", market="US")["state"], "error")
        self.assertEqual(aq.read_inventory({"payload": {"granularity": {"granularityId": US}, "inventorySummaries": []}},
                                           asin="B0DEMO0001", sku="DEMO-SKU-1", market="US")["state"], "no_result")
        self.assertEqual(aq.read_inventory(ok_inventory(), asin="B0DEMO0001", sku="DEMO-SKU-1", market="US")["state"], "ok")
        resp = ok_inventory()
        resp["payload"]["inventorySummaries"].append({"asin": "B0DEMO0001", "sellerSku": "DEMO-SKU-1"})
        self.assertEqual(aq.read_inventory(resp, asin="B0DEMO0001", sku="DEMO-SKU-1", market="US")["state"], "mismatch")
        self.assertEqual(aq.read_inventory({"errors": [{"code": "x"}]}, asin="B0DEMO0001", sku="DEMO-SKU-1", market="US")["state"], "error")

    def test_inventory_quantity_not_shown_when_details_missing(self):
        resp = ok_inventory()
        del resp["payload"]["inventorySummaries"][0]["inventoryDetails"]
        res = aq.read_inventory(resp, asin="B0DEMO0001", sku="DEMO-SKU-1", market="US")
        self.assertEqual(res["state"], "missing")
        self.assertIsNone(res["last_updated"])

    def test_inventory_requires_snapshot_time_and_nonnegative_quantity(self):
        args = dict(asin="B0DEMO0001", sku="DEMO-SKU-1", market="US")
        for last in ("2026-11-20", "2026-11-20 03:14", "not-a-time", None, ""):
            res = aq.read_inventory(ok_inventory(35, last=last), **args)
            self.assertEqual((res["state"], res["fulfillable"]), ("missing", None), last)
            self.assertIn("lastUpdatedTime", res["message"])
        # 带偏移的合法时刻可以
        self.assertEqual(aq.read_inventory(ok_inventory(35, last="2026-11-19T19:14:00-08:00"), **args)["state"], "ok")
        res = aq.read_inventory(ok_inventory(-5), **args)
        self.assertEqual((res["state"], res["fulfillable"]), ("error", None))
        self.assertIn("负数", res["message"])


class NoConfiguration(NoNetwork):
    def test_missing_p1_module_is_not_configured_and_makes_no_request(self):
        mock = MockAmazon()
        status, _, html = self.handle(Q, replay_only=False)  # 不注入 → 延迟导入 P1 → 模块不存在
        self.assertEqual(status, 200)
        self.assertEqual(self.imports, ["pigsy_scout.product_sources"])
        self.assertIn("未配置 Amazon 授权", html)
        self.assertNotIn("<b>128</b>", html)
        self.assertNotIn("<b>35</b>", html)
        self.assertEqual(mock.calls, [])

    def test_p1_without_amazon_get_is_not_configured(self):
        module = types.ModuleType("pigsy_scout.product_sources")
        with mock.patch.dict(sys.modules, {"pigsy_scout.product_sources": module}):
            get = aq._load_amazon_get(None)
        self.assertIsNone(get)
        with mock.patch.dict(sys.modules, {"pigsy_scout.product_sources": module}):
            html = self.handle(Q, replay_only=False)[2]
        self.assertIn("未配置 Amazon 授权", html)

    def test_p1_hook_is_used_when_present(self):
        calls = []

        def amazon_get(market, path, params):
            calls.append((market, path))
            return ok_sales(5) if path == aq.SALES_PATH else ok_inventory(9)

        module = types.ModuleType("pigsy_scout.product_sources")
        module.amazon_get = amazon_get
        with mock.patch.object(importlib, "import_module", return_value=module):
            html = self.handle(Q, replay_only=False)[2]
        self.assertEqual(calls, [("US", aq.SALES_PATH), ("US", aq.INVENTORY_PATH)])
        self.assertIn("<b>5</b>", html)
        self.assertIn("<b>9</b>", html)

    def test_unrelated_import_error_is_not_swallowed(self):
        with mock.patch.object(importlib, "import_module", side_effect=ModuleNotFoundError(name="other.mod")):
            with self.assertRaises(ModuleNotFoundError):
                aq._load_amazon_get(None)

    def test_replay_ignores_missing_p1(self):
        module = types.ModuleType("pigsy_scout.product_sources")
        with mock.patch.dict(sys.modules, {"pigsy_scout.product_sources": module}):
            self.assertIn("<b>128</b>", self.handle(Q)[2])


class Blocking(NoNetwork):
    def fetch(self, mock, query=None):
        query = Q if query is None else query
        return aq.fetch_quantities(
            asin=aq.norm_asin(query["asin"][0]), market=aq.norm_market(query["market"][0]),
            start=query["start"][0], end=query["end"][0], sku=query.get("sku", [""])[0],
            replay_only=False, amazon_get=mock), query

    def test_public_exception_states(self):
        cases = [(PublicError(403, "forbidden", "Access denied"), "forbidden", 403),
                 (PublicError(429, "rate_limited", "Quota"), "rate_limited", 429),
                 (PublicError(500, "server_error", "boom"), "error", 500),
                 (PublicError(400, "token_failed", "invalid_grant"), "error", 400),
                 (PublicError(0, "network", "连接失败"), "error", None),
                 (ValueError("market 不在 MARKETS"), "error", None)]
        no_sku = {k: v for k, v in Q.items() if k != "sku"}
        for exc, state, status in cases:
            res, _ = self.fetch(MockAmazon(exc=exc, exc_on=1), no_sku)
            self.assertEqual((res["sales"]["state"], res["sales"].get("status")), (state, status), exc)
            self.assertEqual(res["block"], None)
        html = self.handle(no_sku, replay_only=False,
                           amazon_get=MockAmazon(exc=PublicError(403, "forbidden", "Access denied"), exc_on=1))[2]
        self.assertIn("Amazon 拒绝访问", html)
        self.assertIn("HTTP 403", html)
        self.assertNotIn("<b>128</b>", html)

    def test_not_configured_keeps_both_items_and_skips_second_call(self):
        mock = MockAmazon(exc=PublicError(0, "not_configured", "缺 refresh_token"), exc_on=1)
        res, _ = self.fetch(mock)
        self.assertEqual(res["sales"]["state"], "not_configured")
        self.assertEqual(res["inventory"]["state"], "not_configured")
        self.assertEqual(len(mock.calls), 1)
        html = self.handle(Q, replay_only=False, amazon_get=MockAmazon(exc=PublicError(0, "not_configured", "缺 refresh_token"), exc_on=1))[2]
        self.assertIn("未配置 Amazon 授权", html)
        self.assertIn("缺 refresh_token", html)
        self.assertNotIn("<b>", html.split("<tbody>")[1].split("</tbody>")[0].replace("<td>", ""))

    def test_sales_denied_does_not_swallow_inventory(self):
        # 账号只授权了 FBA：销量 403，库存照常展示
        mock = MockAmazon(exc=PublicError(403, "forbidden", "Sales role missing"), exc_on=1)
        res, _ = self.fetch(mock)
        self.assertEqual((res["sales"]["state"], res["sales"]["unit_count"]), ("forbidden", None))
        self.assertEqual((res["inventory"]["state"], res["inventory"]["fulfillable"]), ("ok", 35))
        html = self.handle(Q, replay_only=False, amazon_get=MockAmazon(exc=PublicError(403, "forbidden", "Sales role missing"), exc_on=1))[2]
        body = _table(html)
        sales_row, inv_row = re.findall(r"<tr>(.*?)</tr>", body)
        self.assertIn("Amazon 拒绝访问", sales_row)
        self.assertIn("HTTP 403", sales_row)
        self.assertNotIn("<b>", sales_row)
        self.assertIn("<b>35</b>", inv_row)
        self.assertNotIn("拒绝访问", inv_row)
        self.assertEqual(len(mock.calls), 2)

    def test_inventory_denied_does_not_swallow_sales(self):
        mock = MockAmazon(exc=PublicError(403, "forbidden", "FBA role missing"), exc_on=2)
        res, _ = self.fetch(mock)
        self.assertEqual(res["sales"]["unit_count"], 128)
        self.assertEqual((res["inventory"]["state"], res["inventory"]["fulfillable"]), ("forbidden", None))
        html = self.handle(Q, replay_only=False, amazon_get=MockAmazon(exc=PublicError(403, "forbidden", "FBA role missing"), exc_on=2))[2]
        sales_row, inv_row = re.findall(r"<tr>(.*?)</tr>", _table(html))
        self.assertIn("<b>128</b>", sales_row)
        self.assertIn("FBA role missing", inv_row)
        self.assertNotIn("<b>", inv_row)

    def test_rate_limited_inventory_keeps_sales(self):
        mock = MockAmazon(exc=PublicError(429, "rate_limited", "slow down"), exc_on=2)
        res, _ = self.fetch(mock)
        self.assertEqual(res["sales"]["unit_count"], 128)
        self.assertEqual(res["inventory"]["state"], "rate_limited")

    def test_exception_without_status_is_error_not_not_configured(self):
        class Boom(Exception):
            pass

        self.assertEqual(aq.classify_exc(Boom()), ("error", None, "Boom"))
        self.assertEqual(aq.classify_exc(RuntimeError("secret token abc")), ("error", None, "RuntimeError"))
        self.assertEqual(aq.classify_exc(PublicError(True, "network", "x")), ("error", None, "x"))  # 布尔不算状态码


class Escaping(NoNetwork):
    def test_values_are_escaped(self):
        mock = MockAmazon(exc=PublicError(403, "forbidden", "<script>alert(1)</script>"), exc_on=2)
        html = self.handle({**Q, "asin": ["B0DEMO0001"], "sku": ['"><x>']}, replay_only=False, amazon_get=mock)[2]
        self.assertNotIn("<script>", html)
        self.assertNotIn('<x>', html)
        self.assertIn("&lt;script&gt;", html)


if __name__ == "__main__":
    unittest.main()
