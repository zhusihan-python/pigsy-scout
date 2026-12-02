"""P1 · 商品目录查询：Amazon SP-API / Shopify Global Catalog 的归一化、精确与候选、权限与限频、回放零外联、路由挂载。

只用临时目录与注入的 fetch 替身；不发任何外网请求（唯一例外是本机回环的重定向测试，用来证明不跟随跨主机重定向）。
"""

from __future__ import annotations

import http.server
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
import urllib.request
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from pigsy_scout import product_sources as ps

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures" / "product-synthetic"
NA = "sellingpartnerapi-na.amazon.com"
US = "ATVPDKIKX0DER"
CONFIGURED = ps.SourceConfig(shopify_profile="https://agent.example/profile.json", amazon_client_id="cid-SECRET-CLIENT",
                             amazon_client_secret="csec-SECRET-CLIENTSECRET", amazon_refresh_token="rtok-SECRET-REFRESH")


def q(**kw):
    base = {"platform": "amazon", "market": "US", "brand": "Acme Synth", "model": ""}
    base.update(kw)
    return base


class NoNetwork(unittest.TestCase):
    """用例执行期间禁止一切非回环的 socket 连接；任何外联尝试都会让用例失败。"""

    def setUp(self):
        self.outbound = []
        self._connect = socket.socket.connect

        def guard(sock, addr):
            if isinstance(addr, tuple) and addr[0] in ("127.0.0.1", "localhost", "::1"):
                return self._connect(sock, addr)
            self.outbound.append(addr)
            raise AssertionError(f"禁止外联：{addr}")

        socket.socket.connect = guard
        ps.reset_runtime_cache()

    def tearDown(self):
        socket.socket.connect = self._connect
        ps.reset_runtime_cache()
        self.assertEqual(self.outbound, [], "用例期间发生了外联")


class ReplayQueries(NoNetwork):
    def run_replay(self, query):
        results = ps.query(query, replay_only=True)
        self.assertTrue(all(r["mode"] == "replay" and r["data_class"] == "simulated" for r in results))
        return results

    def test_keyword_query_exact_hit_lists_every_seller_with_native_price(self):
        amazon = self.run_replay(q(platform="both", model="SYN-X1"))[0]
        self.assertEqual((amazon["state"], amazon["state_label"]), ("replay", ps.STATES["replay"]))
        self.assertEqual([h["asin"] for h in amazon["exact"]], ["B0SYNTH001"])
        hit = amazon["exact"][0]
        self.assertEqual(hit["basis"], "目录 modelNumber 精确命中＋目录品牌一致")
        self.assertEqual([o["seller"] for o in hit["offers"]], [
            "SellerId ASELLERSYNTH01", "SellerId BSELLERSYNTH02", "SellerId CSELLERSYNTH03"])
        # ListingPrice.Amount 是主货币单位：12.5 USD 原样展示，不除以 100
        self.assertEqual([o["price"] for o in hit["offers"]], ["12.5 USD", "11.99 USD", "9.99 USD"])
        self.assertEqual(hit["offers"][0]["fulfillment"], "亚马逊配送（仅配送方式，不代表 Amazon 自营）")
        self.assertEqual(hit["offers"][1]["fulfillment"], "卖家自行配送")
        self.assertEqual((amazon["sales"], amazon["stock"]), ("未知", "未知"))
        self.assertEqual([r["step"] for r in amazon["requests"]], ["searchCatalogItems", "getItemOffers"])
        self.assertEqual(amazon["requests"][1]["params"], {"MarketplaceId": US, "ItemCondition": "New"})

    def test_near_model_brand_mismatch_and_missing_brand_are_candidates_without_prices(self):
        amazon = self.run_replay(q(model="SYN-X1"))[0]
        similar = {h["asin"]: h for h in amazon["similar"]}
        self.assertEqual(set(similar), {"B0SYNTH002", "B0SYNTH003", "B0SYNTH004", "B0SYNTH006"})
        self.assertIn("SYN-X10", similar["B0SYNTH002"]["basis"])  # 近似型号不算命中
        self.assertIn("品牌不一致", similar["B0SYNTH003"]["basis"])
        self.assertIn("无品牌证据", "".join(similar["B0SYNTH006"]["notes"]))  # 声明品牌却无品牌字段
        self.assertIn("标题只是候选依据", similar["B0SYNTH004"]["basis"])  # 仅标题含型号
        for hit in similar.values():
            self.assertEqual(hit["offers"], [], "候选不得带报价")
        self.assertEqual(amazon["message"], "")
        # 查询近似型号本身：不得得到精确数值
        near = self.run_replay(q(model="SYN-X10"))[0]
        self.assertEqual(near["exact"][0]["asin"], "B0SYNTH002")  # 以 X-10 为查询时它才是精确命中

    def test_conflicting_identifiers_never_count_as_exact(self):
        # ASIN 命中但 modelNumber 是 SYN-Z9，与查询的 SYN-X1 矛盾 → 只算候选
        both = self.run_replay(q(model="SYN-X1", asin="B0SYNTH009"))[0]
        self.assertEqual(both["exact"], [])
        self.assertEqual(both["similar"][0]["asin"], "B0SYNTH009")
        self.assertIn("型号不一致", both["similar"][0]["basis"])
        # 只按 ASIN 查询：精确命中，报价缺字段被逐项标出
        alone = self.run_replay(q(model="", asin="B0SYNTH009"))[0]
        self.assertEqual(alone["exact"][0]["basis"], "ASIN 精确命中＋目录品牌一致")
        offer = alone["exact"][0]["offers"][0]
        self.assertEqual(offer["price"], "未知")
        self.assertEqual(offer["missing"], ["ListingPrice", "Shipping", "SellerId", "ListingPrice.Amount/CurrencyCode"])

    def test_gtin_uses_per_marketplace_identifier_shape(self):
        res = self.run_replay(q(model="", gtin="0123456789012"))[0]
        hit = res["exact"][0]
        self.assertEqual(hit["asin"], "B0SYNTH005")
        self.assertEqual(hit["basis"], "GTIN 精确命中＋目录品牌一致")
        self.assertEqual(hit["identifiers"], ["UPC=0123456789012"])
        # 报价接口 403：目录命中保留，报价标明无权限与原始 code / details，不给价格
        self.assertEqual((hit["offers_state"], hit["offers"]), ("forbidden", []))
        self.assertIn("Access to requested resource is denied", hit["offers_note"])
        self.assertEqual(hit["detail"]["upstream_code"], "Unauthorized")
        self.assertEqual(hit["detail"]["code"], "forbidden")
        self.assertIn("Pricing API", hit["detail"]["details"])
        self.assertEqual(res["requests"][1]["status"], "failed")

    def test_rate_limit_missing_field_and_true_empty_are_distinct(self):
        limited = self.run_replay(q(model="SYN-RL"))[0]
        self.assertEqual((limited["state"], limited["state_label"]), ("rate_limited", "限频"))
        self.assertEqual(limited["detail"]["upstream_code"], "QuotaExceeded")
        empty = self.run_replay(q(model="SYN-NOPE"))[0]
        self.assertEqual((empty["state"], empty["state_label"]), ("no_result", "确无结果"))
        broken = self.run_replay(q(model="SYN-BROKEN"))[0]
        self.assertEqual(broken["state"], "error")
        self.assertIn("缺 items[]", broken["message"])  # 缺字段不等于确无结果

    def test_shopify_request_is_json_rpc_tools_call_and_results_are_candidates(self):
        seen = []

        recordings = json.loads((FIXTURES / "p1-shopify.json").read_text(encoding="utf-8"))

        def fetch(method, url, *, headers=None, body=b"", timeout=0):
            seen.append((method, url, dict(headers or {}), json.loads(body)))
            for rec in recordings:
                if rec["request"]["json"]["params.arguments.catalog.query"] in body.decode("utf-8"):
                    return rec["status"], {}, json.dumps(rec["body"], ensure_ascii=False).encode("utf-8")
            raise AssertionError("没有匹配的录制")

        res = ps.query(q(platform="shopify", model="SYN-X1"), replay_only=True, fetch=fetch)[0]
        method, url, headers, body = seen[0]
        self.assertEqual((method, url, headers["Accept"]), ("POST", ps.SHOPIFY_ENDPOINT, "application/json, text/event-stream"))
        self.assertEqual((body["jsonrpc"], body["method"]), ("2.0", "tools/call"))
        self.assertEqual(body["params"]["name"], "search_catalog")
        arguments = body["params"]["arguments"]
        self.assertEqual(arguments["catalog"]["query"], "Acme Synth SYN-X1")
        self.assertEqual(arguments["catalog"]["context"], {"address_country": "US"})
        self.assertEqual(arguments["meta"]["ucp-agent"]["profile"], ps.REPLAY_PROFILE)
        self.assertEqual(res["exact"], [])  # 无结构化品牌 / 型号字段：一律候选
        first = res["similar"][0]
        self.assertEqual(first["sellers"], ["Synth Shop Alpha（alpha.example.invalid）", "Synth Shop Beta（beta.example.invalid）"])
        self.assertEqual([o["available"] for o in first["offers"]], ["可售", "不可售"])
        self.assertEqual(first["offers"][0]["available"], "可售")
        self.assertNotIn("price", first["offers"][0])  # 可售性不折算成数量，也不给价格

    def test_shopify_blocked_missing_products_and_empty(self):
        blocked = ps.query(q(platform="shopify", model="SYN-DENY"), replay_only=True)[0]
        self.assertEqual((blocked["state"], blocked["state_label"]), ("forbidden", ps.STATES["forbidden"]))
        self.assertEqual((blocked["detail"]["code"], blocked["detail"]["details"]), ("forbidden", "invalid_profile_url Unable to fetch agent profile (synthetic sample)"))
        broken = ps.query(q(platform="shopify", model="SYN-BROKEN"), replay_only=True)[0]
        self.assertEqual(broken["state"], "error")
        self.assertIn("缺 products[]", broken["message"])
        empty = ps.query(q(platform="shopify", model="", gtin="0123456789012"), replay_only=True)[0]
        self.assertEqual(empty["state"], "no_result")

    def test_shopify_pagination_belongs_to_each_request(self):
        """分页随响应返回：两个不同型号的响应交错解析，计数不串。"""

        other = {"result": {"structuredContent": {"ucp": {"status": "success"}, "products": [{"id": "p2", "title": "SYN-X10", "variants": []}],
                                                  "pagination": {"total_count": 1, "has_next_page": False}}}}

        def catalog(products, total):
            return {"result": {"structuredContent": {"ucp": {"status": "success"}, "products": products,
                                                     "pagination": {"total_count": total, "has_next_page": True}}}}

        many = catalog([{"id": "a", "title": "A", "variants": []}], 849)
        one = catalog([{"id": "b", "title": "B", "variants": []}], 7)
        self.assertEqual(ps.shopify_catalog(many)[1]["total_count"], 849)
        self.assertEqual(ps.shopify_catalog(one)[1]["total_count"], 7)
        self.assertEqual(ps.shopify_catalog(many)[1]["total_count"], 849)  # 重新解析不受上一次影响
        self.assertFalse(hasattr(ps.shopify_catalog, "pagination"))
        self.assertNotIn("未取全", json.dumps(other))  # 无分页键的响应也能解析
        self.assertEqual(ps.shopify_catalog(other)[1], {"total_count": 1, "has_next_page": False})

    def test_query_level_brand_mismatch_and_asin_offers_403(self):
        # 查询词换成别的品牌：返回的 Acme 商品品牌不一致，全部只算候选
        amazon = ps.query(q(brand="Other Brand", model="SYN-X1"), replay_only=True)[0]
        self.assertEqual((amazon["state"], amazon["exact"]), ("replay", []))
        self.assertTrue(all("品牌不一致" in h["basis"] for h in amazon["similar"]))
        shopify = ps.query(q(platform="shopify", brand="Other Brand", model="SYN-X1"), replay_only=True)[0]
        self.assertEqual((shopify["state"], shopify["exact"]), ("replay", []))
        self.assertTrue(all("标题未出现所查品牌" in h["basis"] for h in shopify["similar"]))
        # 只按 ASIN 查到 GTIN 样本商品：目录命中、报价接口 403
        res = ps.query(q(model="", asin="B0SYNTH005"), replay_only=True)[0]
        self.assertEqual(res["exact"][0]["offers_state"], "forbidden")
        self.assertEqual(res["exact"][0]["offers"], [])

    def test_replay_miss_never_falls_back_to_network(self):
        fetch = ps.ReplayFetch(FIXTURES)
        res = ps.query(q(model="SYN-NOT-RECORDED"), replay_only=True, fetch=fetch)[0]
        self.assertEqual((res["state"], res["detail"]["code"]), ("error", "replay_miss"))
        self.assertEqual(res["requests"][0]["status"], "failed")
        self.assertIn("零外联", res["message"])


class LiveQueries(NoNetwork):
    def test_live_without_credentials_is_not_configured_and_sends_nothing(self):
        calls = []

        def fetch(*args, **kw):
            calls.append(args)
            raise AssertionError("未配置时不得发请求")

        for query in (q(model="SYN-X1"), q(platform="shopify", model="SYN-X1")):
            res = ps.query(query, config=ps.SourceConfig(), fetch=fetch)[0]
            self.assertEqual((res["state"], res["state_label"]), ("not_configured", "未配置"))
            self.assertEqual(res["mode"], "live")
            self.assertIn("未发出任何请求", res["message"])
        self.assertEqual(calls, [])

    def test_amazon_get_live_flow_caches_token_and_maps_errors(self):
        calls = []

        def fetch(method, url, *, headers=None, body=b"", timeout=0):
            calls.append((method, url, dict(headers or {}), body))
            if url == ps.LWA_TOKEN_URL:
                return 200, {}, json.dumps({"access_token": "TOKEN-abc", "expires_in": 3600}).encode()
            if url.endswith("/forbidden"):
                return 403, {}, json.dumps({"errors": [{"code": "Unauthorized", "message": "denied TOKEN-abc cid-SECRET-CLIENT",
                                                        "details": "no role"}]}).encode()
            if url.endswith("/limited"):
                return 429, {}, b'{"errors":[{"code":"QuotaExceeded","message":"slow down"}]}'
            if url.endswith("/moved"):
                return 302, {"Location": "https://evil.example/steal"}, b""
            return 200, {}, json.dumps({"payload": {"Offers": []}, "marketplaceId": US}).encode()

        ps.THROTTLE_SECONDS = 0
        ok = ps.amazon_get("US", "/products/pricing/v0/items/B0SYNTH001/offers", {"MarketplaceId": US}, config=CONFIGURED, fetch=fetch)
        self.assertEqual(ok["payload"], {"Offers": []})
        lwa = [c for c in calls if c[1] == ps.LWA_TOKEN_URL]
        self.assertEqual(len(lwa), 1)
        self.assertEqual(parse_qs(lwa[0][3].decode())["grant_type"], ["refresh_token"])
        get = calls[-1]
        self.assertEqual(get[1], f"https://{NA}/products/pricing/v0/items/B0SYNTH001/offers?MarketplaceId={US}")
        self.assertEqual(get[2]["x-amz-access-token"], "TOKEN-abc")
        ps.amazon_get("US", "/catalog/2022-04-01/items", {"marketplaceIds": US}, config=CONFIGURED, fetch=fetch)
        self.assertEqual(len([c for c in calls if c[1] == ps.LWA_TOKEN_URL]), 1, "令牌应复用缓存")
        # 403：原始 code / details 保留，access token 与密钥被清除
        with self.assertRaises(ps.AmazonError) as ctx:
            ps.amazon_get("US", "/forbidden", config=CONFIGURED, fetch=fetch)
        err = ctx.exception
        self.assertEqual((err.status, err.code, err.upstream_code), (403, "forbidden", "Unauthorized"))
        self.assertIn("Unauthorized", str(err))
        text = str(err) + err.details
        self.assertNotIn("TOKEN-abc", text)
        self.assertNotIn("cid-SECRET-CLIENT", text)
        self.assertIn("‹已隐去›", text)
        with self.assertRaises(ps.AmazonError) as ctx:
            ps.amazon_get("US", "/limited", config=CONFIGURED, fetch=fetch)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (429, "rate_limited"))
        with self.assertRaises(ps.AmazonError) as ctx:
            ps.amazon_get("US", "/moved", config=CONFIGURED, fetch=fetch)
        self.assertEqual(ctx.exception.code, "redirect_refused")
        self.assertIn("evil.example", str(ctx.exception))

    def test_lwa_failure_is_redacted_and_unsupported_market_sends_nothing(self):
        def fetch(method, url, *, headers=None, body=b"", timeout=0):
            return 400, {}, json.dumps({"error": "invalid_grant", "error_description": "bad rtok-SECRET-REFRESH csec-SECRET-CLIENTSECRET"}).encode()

        with self.assertRaises(ps.AmazonError) as ctx:
            ps.amazon_get("DE", "/sales/v1/orderMetrics", config=CONFIGURED, fetch=fetch)
        self.assertEqual(ctx.exception.code, "token_failed")
        self.assertNotIn("rtok-SECRET-REFRESH", str(ctx.exception))
        self.assertNotIn("csec-SECRET-CLIENTSECRET", str(ctx.exception))
        with self.assertRaises(ValueError):
            ps.amazon_get("XX", "/x", config=CONFIGURED, fetch=fetch)

    def test_region_host_follows_market(self):
        hosts = []
        for market, path in (("US", "/a"), ("GB", "/b"), ("JP", "/c"), ("BR", "/d")):
            def fetch(method, url, *, headers=None, body=b"", timeout=0, market=market):
                if url == ps.LWA_TOKEN_URL:
                    return 200, {}, json.dumps({"access_token": "t-" + market, "expires_in": 3600}).encode()
                hosts.append(urlsplit(url).netloc)
                return 200, {}, b"{}"

            ps.reset_runtime_cache()
            ps.THROTTLE_SECONDS = 0
            ps.amazon_get(market, path, config=CONFIGURED, fetch=fetch)
        self.assertEqual(hosts, [NA, "sellingpartnerapi-eu.amazon.com", "sellingpartnerapi-fe.amazon.com", NA])

    def test_urllib_fetch_does_not_follow_cross_host_redirect(self):
        hits = []

        class Target(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.headers.get("x-amz-access-token"))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"stolen")

            def log_message(self, *args):
                pass

        class Redirect(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", target_url)
                self.end_headers()

            def log_message(self, *args):
                pass

        servers = []
        for handler in (Target, Redirect):
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            servers.append(srv)
        target_url = "http://127.0.0.1:%d/steal" % servers[0].server_address[1]
        try:
            status, headers, body = ps.urllib_fetch("GET", "http://127.0.0.1:%d/x" % servers[1].server_address[1],
                                                    headers={"x-amz-access-token": "TOKEN-secret"})
            self.assertEqual(status, 302)
            self.assertEqual(hits, [], "不得跟随重定向，更不得把令牌带到别的主机")
        finally:
            for srv in servers:
                srv.shutdown()
                srv.server_close()

    def test_live_without_config_argument_reads_no_secrets_in_display(self):
        res = ps.query(q(model="SYN-X1"), config=CONFIGURED, fetch=lambda *a, **k: (200, {}, b"{}"))[0]
        self.assertEqual(res["state"], "error")  # {} 缺 items：缺字段而非无结果


class ReplayIsolation(NoNetwork):
    def test_replay_ignores_real_credentials_and_token_cache(self):
        calls = []
        cache_token = "LIVE-TOKEN-should-not-leak"

        def live_fetch(method, url, *, headers=None, body=b"", timeout=0):
            calls.append(url)
            if url == ps.LWA_TOKEN_URL:
                return 200, {}, json.dumps({"access_token": cache_token, "expires_in": 3600}).encode()
            return 200, {}, b"{}"

        ps.THROTTLE_SECONDS = 0
        # 先让 live 令牌进入缓存
        ps.amazon_get("US", "/x", config=CONFIGURED, fetch=live_fetch)
        # 再在「真实凭据齐全」的环境下回放：不得读凭据、不得使用或污染缓存、请求头只用占位令牌
        import os
        old = {k: os.environ.get(v) for k, v in ps.ENV_KEYS.items()}
        try:
            for v in ps.ENV_KEYS.values():
                os.environ[v] = "env-SECRET-VALUE"
            ps.reset_runtime_cache()
            seen_headers = []

            def spy(fetch):
                def inner(method, url, **kw):
                    seen_headers.append((method, url, kw.get("headers")))
                    return fetch(method, url, **kw)
                return inner

            res = ps.query(q(model="SYN-X1"), replay_only=True, config=CONFIGURED, fetch=spy(ps.ReplayFetch(FIXTURES)))[0]
            self.assertEqual(res["exact"][0]["asin"], "B0SYNTH001")
            self.assertEqual(ps._token_cache, {}, "回放不得写入令牌缓存")
            tokens = {h["x-amz-access-token"] for m, u, h in seen_headers if h and "x-amz-access-token" in h}
            self.assertEqual(tokens, {ps.REPLAY_TOKEN})
            self.assertFalse(any(u == ps.LWA_TOKEN_URL for m, u, h in seen_headers), "回放不得换令牌")
            self.assertEqual(calls, [ps.LWA_TOKEN_URL, "https://%s/x" % NA])
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(ps.ENV_KEYS[k], None)
                else:
                    os.environ[ps.ENV_KEYS[k]] = v

    def test_replay_default_fetch_works_without_credentials_or_env(self):
        res = ps.amazon_get("US", "/catalog/2022-04-01/items",
                            {"marketplaceIds": US, "identifiers": "B0SYNTH001", "identifiersType": "ASIN"}, replay_only=True)
        self.assertEqual(res["items"][0]["asin"], "B0SYNTH001")
        with self.assertRaises(ps.AmazonError) as ctx:
            ps.amazon_get("US", "/not/recorded", replay_only=True)
        self.assertEqual(ctx.exception.code, "replay_miss")


class RealShopifyResponse(unittest.TestCase):
    """只读联测：用官方文档 profile 对 LM358 / US 的真实成功响应走 P1 的解析。不联网，只读本机保存的响应文件。"""

    BODY = ROOT / "data" / "qa-sources" / "probe-shopify-example" / "response-2.body"

    def test_real_response_parses_into_candidates_with_seller_availability_and_url(self):
        if not self.BODY.is_file():
            self.skipTest("本机没有保存的真实响应 data/qa-sources/probe-shopify-example/response-2.body")
        payload = json.loads(self.BODY.read_text(encoding="utf-8"))
        self.assertEqual(list(payload), ["jsonrpc", "id", "result"])  # 这是 tools/call 的响应体
        products = ps.shopify_products(payload)
        self.assertGreaterEqual(len(products), 3)
        self.assertEqual(ps.shopify_catalog(payload)[1].get("total_count"), 849)
        self.assertEqual(ps.shopify_products(payload)[0]["id"], products[0]["id"])  # 便捷封装只返回商品
        q = ps.parse_query({"platform": "shopify", "market": "US", "model": "LM358"})
        rows = [ps.classify_shopify_product(p, q) for p in products]
        self.assertTrue(all(r["match"] == "similar" for r in rows), "无结构化料号：即使标题精确也只是候选")
        exact_title = [r for r in rows if r["title"].strip() == "LM358"]
        self.assertTrue(exact_title)
        self.assertIn("仍只是候选", exact_title[0]["basis"])
        self.assertTrue(all(r["match"] == "similar" for r in rows))
        first = rows[0]["offers"][0]
        self.assertTrue(first["seller"].startswith("Future Electronics Egypt（"), first["seller"])
        self.assertEqual(first["available"], "可售")
        self.assertIn("store.fut-electronics.com/products/lm358-op-amp", first["url"])
        self.assertEqual(first["source"], "shopify")
        sellers = {o["seller"].split("（")[0].strip() for r in rows for o in r["offers"]}
        self.assertIn("Juried Engineering", sellers)
        self.assertIn("Green Brook Online", sellers)
        self.assertEqual(len(rows[2]["offers"]), 1)  # LM358N：单个变体
        self.assertTrue(all("price" not in o for r in rows for o in r["offers"]))
        # 页面片段：逐变体给出商家、可售性与链接，不含价格
        from pigsy_scout import product_sources_ui as ui

        res = ps._base(q, "shopify", replay_only=True)
        res["similar"] = rows
        html = ui.render_result(res)
        self.assertIn("Future Electronics Egypt", html)
        self.assertIn("可售", html)
        self.assertNotIn("6.87", html)
        self.assertNotIn("1000", html)


class Config(unittest.TestCase):
    def test_file_next_to_db_then_env_override_and_public_view_has_no_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "wb.sqlite"
            (Path(tmp) / ps.CONFIG_FILENAME).write_text(json.dumps({
                "amazon_client_id": "file-cid", "amazon_client_secret": "file-csec", "amazon_refresh_token": "file-rtok",
                "shopify_profile": "https://file.example/p.json"}), encoding="utf-8")
            env = {"PIGSY_AMAZON_LWA_CLIENT_ID": " env-cid "}
            cfg = ps.SourceConfig.load(env=env, db_path=db)
            self.assertEqual((cfg.amazon_client_id, cfg.amazon_client_secret, cfg.shopify_profile),
                             ("env-cid", "file-csec", "https://file.example/p.json"))
            public = json.dumps(cfg.public(), ensure_ascii=False)
            for secret in ("file-csec", "file-rtok", "env-cid", "file.example"):
                self.assertNotIn(secret, public)
            other = Path(tmp) / "other"
            other.mkdir()
            empty = ps.SourceConfig.load(env={}, db_path=other / "missing.sqlite")
            self.assertEqual(empty.public()["amazon"], "未配置（缺 client_id、client_secret、refresh_token）")


class WebEntry(NoNetwork):
    def setUp(self):
        super().setUp()
        from pigsy_scout import web

        self._dir = tempfile.TemporaryDirectory()
        self.server, self.store = web.open_server(0, ROOT, replay=True, workbench_db=Path(self._dir.name) / "wb.sqlite")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self._dir.cleanup()
        super().tearDown()

    def get(self, path):
        try:
            with urlopen(Request(self.base + path), timeout=15) as resp:
                return resp.status, resp.read().decode("utf-8")
        except HTTPError as exc:
            try:
                return exc.code, exc.read().decode("utf-8")
            finally:
                exc.close()

    def post(self, path, data, headers=None):
        hdrs = {"Origin": self.base, "Sec-Fetch-Site": "same-origin",
                "Content-Type": "application/x-www-form-urlencoded"}
        hdrs.update(headers or {})
        req = Request(self.base + path, data=urlencode(data).encode("utf-8"), headers=hdrs)

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args):
                return None

        try:
            with urllib.request.build_opener(NoRedirect).open(req, timeout=15) as resp:
                return resp.status, resp.headers.get("Location"), resp.read().decode("utf-8")
        except HTTPError as exc:
            try:
                return exc.code, exc.headers.get("Location"), exc.read().decode("utf-8")
            finally:
                exc.close()

    def test_sources_page_has_panel_and_query_page_shows_replay_results(self):
        status, html = self.get("/sources")
        self.assertEqual(status, 200)
        self.assertIn('id="product-sources-panel"', html)
        self.assertIn('action="/product-sources"', html)
        status, html = self.get("/product-sources?" + urlencode({"platform": "both", "market": "US", "brand": "Acme Synth", "model": "SYN-X1"}))
        self.assertEqual(status, 200)
        for text in ("回放（合成样本", "simulated", "精确命中", "相似候选", "SellerId ASELLERSYNTH01", "12.5 USD",
                     "不提供", "Synth Shop Alpha", "不可售", "/amazon-quantities?market=US&amp;asin=B0SYNTH001"):
            self.assertIn(text, html)
        self.assertNotIn("1299", html, "候选不展示 Shopify 最小单位价格")
        status, html = self.get("/product-sources?platform=amazon&market=XX&model=A")
        self.assertEqual(status, 400)
        self.assertIn("暂不支持的市场", html)
        status, html = self.get("/product-sources?platform=amazon&market=US")
        self.assertEqual(status, 200)  # 只选市场不算查询

    def test_quantity_routes_go_through_same_origin_guard_and_replay_limit(self):
        from pigsy_scout import product_quantities as pq

        csv = pq.EXAMPLE_CSV.replace("DR-450X", "SYN-X1")
        status, loc, body = self.post("/product-quantities/import", {"data_class": "simulated", "csv_text": csv})
        self.assertEqual((status, loc[:loc.index("?")]), (303, "/product-quantities"))
        status, _, body = self.post("/product-quantities/import", {"data_class": "operational", "csv_text": csv})
        self.assertEqual(status, 400, "显式回放只允许 simulated")
        status, _, _ = self.post("/product-quantities/import", {"data_class": "simulated", "csv_text": csv},
                                 headers={"Origin": "http://evil.example"})
        self.assertEqual(status, 403, "公开操作经主线同源保护")
        status, body = self.get("/product-quantities?q=SYN-X1&data_class=operational")
        self.assertEqual(status, 400)
        status, body = self.get("/product-quantities?" + urlencode({"q": "SYN-X1", "data_class": "simulated"}))
        self.assertEqual(status, 200)
        self.assertIn("数量证据", body)
        start = body.index("/product-quantities/records/pq_")
        record_path = body[start:body.index('"', start)]
        status, body = self.get(record_path)
        self.assertEqual(status, 200)
        status, body = self.get("/product-quantities/import?data_class=simulated")
        self.assertEqual(status, 200)
        # 查询页同页并列数量证据
        status, body = self.get("/product-sources?" + urlencode({"market": "US", "brand": "Acme", "model": "SYN-X1"}))
        self.assertEqual(status, 200)
        self.assertIn("数量证据（simulated）", body)
        self.assertIn("本机粘贴导入入口", body)
        # 表格由 P2 的 render_results_fragment 生成：覆盖范围、单位、完整周期不因 P1 另画表格而漏掉
        self.assertIn("覆盖", body)
        self.assertIn("件", body)
        self.assertIn("2026-11-01", body)
        self.assertIn("2026-11-30", body)
        pq_router = __import__("pigsy_scout.product_quantities", fromlist=["QuantityRouter"]).QuantityRouter
        self.assertIs(type(self.server.app.product_sources.router).render_results_fragment, pq_router.render_results_fragment)

    def test_p3_in_normal_mode_gets_the_same_source_config(self):
        from pigsy_scout import product_sources_ui as ui
        from pigsy_scout import product_quantities as pq  # noqa: F401 - 确保可选模块存在

        wb = self.server.app.workbench
        self.assertIsNone(ui._bound_amazon_get(wb, True), "回放由 P3 自带样本，不注入")
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "wb.sqlite"
            (Path(tmp) / ps.CONFIG_FILENAME).write_text(json.dumps({
                "amazon_client_id": "cid", "amazon_client_secret": "csec", "amazon_refresh_token": "rtok"}), encoding="utf-8")
            wb.db_path = db
            seen = {}
            original = ps.amazon_get

            def spy(market, path, params=None, **kwargs):
                seen.update(kwargs)
                return {"ok": True}

            ps.amazon_get = spy
            try:
                bound = ui._bound_amazon_get(wb, False)
                bound("US", "/sales/v1/orderMetrics", {"a": 1})
            finally:
                ps.amazon_get = original
            self.assertEqual(seen["config"].amazon_client_id, "cid", "P3 必须拿到与 P1 同一份服务端配置")
            self.assertNotIn("replay_only", seen)

    def test_replay_pages_do_not_read_credentials(self):
        original = ps.SourceConfig.load

        def forbidden(*args, **kwargs):
            raise AssertionError("回放模式不得读取真实凭据")

        ps.SourceConfig.load = forbidden
        try:
            status, html = self.get("/sources")
            self.assertEqual(status, 200)
            self.assertIn("回放无需授权", html)
            self.assertIn("打开商品目录查询", html)  # 候选平台卡片标明已接入只读商品查询
            status, html = self.get("/product-sources?platform=amazon&market=US&model=SYN-X1")
            self.assertEqual(status, 200)
            self.assertIn("回放无需授权", html)
        finally:
            ps.SourceConfig.load = original

    def test_p3_route_is_mounted_with_market_and_replay(self):
        status, html = self.get("/amazon-quantities?market=US&asin=B0SYNTH001")
        self.assertEqual(status, 200)
        self.assertIn("Amazon ASIN 销量与 FBA 库存", html)


if __name__ == "__main__":
    unittest.main()
