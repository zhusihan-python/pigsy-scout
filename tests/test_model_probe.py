"""首期型号探测（TI 原厂核对 + DigiKey v4 分销库存/报价 + Keepa Amazon 商品与需求信号）测试。

全程启用精确端口白名单 + urllib_fetch 拦截守卫，禁止一切外联（含本机代理端口）；
覆盖正常路径、授权文件市场校验/未知观测时刻/simulated 隔离、TI 系列页非 404 报错、
Keepa monthlySold 下限口径、HTML 链接方案白名单、传输边界记账、证据实体与查询关联分离，
以及正式 Web 入口集成。
"""

from __future__ import annotations

import gzip
import json
import os
from pathlib import Path
import shutil
import socket
import tempfile
import threading
import unittest
import urllib.request
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode
from urllib.request import Request, urlopen

from pigsy_scout import model_probe as mp
from pigsy_scout import product_sources as ps
from pigsy_scout import product_sources_ui as ui

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures" / "product-synthetic"
AUTH_SAMPLES = FIXTURES / "authorized-samples"


def pq(**kw):
    base = {"platform": "probe", "market": "US", "brand": "Texas Instruments", "model": "LM358DR"}
    base.update(kw)
    return base


class NoNetwork(unittest.TestCase):
    """用例执行期间禁止一切外联（包含经本机代理端口 127.0.0.1:<proxy> 的外联）。"""

    def setUp(self):
        self.outbound = []
        self.allowed_ports: set[int] = set()
        self._connect = socket.socket.connect
        self._orig_urllib_fetch = ps.urllib_fetch

        def guard(sock, addr):
            if isinstance(addr, tuple) and len(addr) >= 2 and addr[0] in ("127.0.0.1", "localhost", "::1") and addr[1] in self.allowed_ports:
                return self._connect(sock, addr)
            self.outbound.append(addr)
            raise AssertionError(f"禁止外联（含本机代理端口）：{addr}")

        def forbid_urllib(*args, **kwargs):
            self.outbound.append(("urllib_fetch", args[:2]))
            raise AssertionError(f"禁止调用真实 urllib_fetch：{args[:2]}")

        socket.socket.connect = guard
        ps.urllib_fetch = forbid_urllib
        mp.set_transport_observer(None)
        mp.reset_probe_cache()
        ps.reset_runtime_cache()

    def tearDown(self):
        socket.socket.connect = self._connect
        ps.urllib_fetch = self._orig_urllib_fetch
        mp.set_transport_observer(None)
        mp.reset_probe_cache()
        ps.reset_runtime_cache()
        self.assertEqual(self.outbound, [], "用例期间发生了外联")


class TiVerificationTests(NoNetwork):
    def test_ti_replay_exact_lm358dr_anchors_opn_and_does_not_mix_lm358d(self):
        res = mp.query_probe(pq(platform="ti"), replay_only=True)[0]
        self.assertEqual((res["platform"], res["state"], res["data_class"]), ("ti", "replay", "simulated"))
        self.assertEqual(len(res["exact"]), 1)
        hit = res["exact"][0]
        self.assertEqual(hit["manufacturer"], "Texas Instruments")
        self.assertEqual(hit["orderable_part_number"], "LM358DR")
        self.assertEqual(hit["base_family"], "LM358")
        self.assertEqual(hit["package_pins"], "SOIC (D) | 8")
        self.assertEqual(hit["pack_qty"], "2500")
        self.assertEqual(hit["carrier"], "LARGE T&R")
        self.assertEqual(hit["lifecycle_status"], "ACTIVE")
        self.assertEqual(hit["url"], "https://www.ti.com/product/LM358/part-details/LM358DR")
        self.assertEqual(hit["datasheet_url"], "https://www.ti.com/lit/gpn/LM358")
        self.assertEqual([r["step"] for r in res["requests"]], ["ti_opn_lookup", "ti_part_details"])

    def test_ti_series_family_not_found_and_other_brand(self):
        fam = mp.query_probe(pq(platform="ti", model="LM358"), replay_only=True)[0]
        self.assertEqual(fam["exact"], [])
        self.assertEqual(len(fam["similar"]), 1)
        self.assertEqual(fam["similar"][0]["reason_code"], "series_family")
        self.assertIn("基础产品系列", fam["similar"][0]["basis"])

        missing = mp.query_probe(pq(platform="ti", model="LM358NOTREAL"), replay_only=True)[0]
        self.assertEqual(missing["state"], "no_result")
        self.assertEqual((missing["exact"], missing["similar"]), ([], []))

        other = mp.query_probe(pq(platform="ti", brand="onsemi", model="LM358DR"), replay_only=True)[0]
        self.assertEqual(other["state"], "no_result")
        self.assertIn("onsemi", other["message"])

    def test_ti_family_check_non_404_failures_never_claim_no_result(self):
        for fam_status, want_state in ((403, "forbidden"), (429, "rate_limited"), (500, "error"), (503, "error"), (302, "error")):
            def fetch(method, url, *, headers=None, body=b"", timeout=0, fam_status=fam_status):
                if "/opn/" in url:
                    return 404, {}, b"Not Found"
                return fam_status, {"Location": "https://www.ti.com/other"}, b"fail"

            res = mp.query_ti(pq(platform="ti", model="LM358CHECK"), replay_only=False, fetch=fetch)
            self.assertEqual(res["state"], want_state, f"系列页 HTTP {fam_status} 不得误判为 no_result")
            self.assertNotEqual(res["state"], "no_result")
            self.assertIn("不能当作确无结果", res["message"])

    def test_ti_refuses_cross_host_redirect(self):
        def fetch(method, url, *, headers=None, body=b"", timeout=0):
            return 302, {"Location": "https://evil.example/product/LM358/part-details/LM358DR"}, b""

        res = mp.query_ti(pq(platform="ti"), replay_only=False, fetch=fetch)
        self.assertEqual(res["state"], "error")
        self.assertEqual(res["detail"]["code"], "redirect_refused")
        self.assertIn("evil.example", res["message"])


class DigiKeyTests(NoNetwork):
    def test_digikey_replay_lm358dr_shared_reel_pool_and_candidate_reasons(self):
        res = mp.query_probe(pq(platform="digikey"), replay_only=True)[0]
        self.assertEqual((res["state"], res["data_class"]), ("replay", "simulated"))
        self.assertIn("待验", res["production_status"])
        self.assertEqual(len(res["exact"]), 1)
        hit = res["exact"][0]
        self.assertEqual((hit["mpn"], hit["manufacturer"]), ("LM358DR", "Texas Instruments"))
        self.assertEqual(hit["product_qty_available"], 125000)
        self.assertEqual(hit["url"], "https://www.digikey.com/en/products/detail/texas-instruments/LM358DR/276658")
        self.assertIn("共享同一库存池", hit["pool_warning"])
        self.assertIn("严禁相加", hit["pool_warning"])
        by_pkg = {(v["package_type"], v["marketplace"]): v for v in hit["variations"]}
        self.assertEqual(by_pkg[("Tape & Reel (TR)", False)]["shared_pool_group"], "reel_pool")
        self.assertEqual(by_pkg[("Cut Tape (CT)", False)]["shared_pool_group"], "reel_pool")
        self.assertEqual(by_pkg[("Digi-Reel®", False)]["shared_pool_group"], "reel_pool")
        self.assertEqual(by_pkg[("Tape & Reel (TR)", True)]["qty_state"], "zero")
        self.assertEqual(by_pkg[("Tape & Reel (TR)", True)]["qty_display"], "0 件（真实零）")

        by_mpn = {c["mpn"]: c for c in res["similar"]}
        self.assertEqual(set(by_mpn), {"LM358D", "LM358DRG4", "LM358DR2G", "LM358-EVAL-KIT"})
        self.assertEqual(by_mpn["LM358D"]["reason_code"], "different_suffix")
        self.assertEqual(by_mpn["LM358D"]["product_qty_state"], "zero")
        self.assertEqual(by_mpn["LM358DRG4"]["product_qty_state"], "unknown")
        self.assertEqual(by_mpn["LM358DR2G"]["reason_code"], "different_manufacturer")
        self.assertEqual(by_mpn["LM358-EVAL-KIT"]["reason_code"], "kit_or_bundle")

    def test_digikey_series_negative_states_and_manual_verify_url_when_not_configured(self):
        fam = mp.query_probe(pq(platform="digikey", model="LM358"), replay_only=True)[0]
        self.assertEqual(fam["exact"], [])
        reasons = {c["mpn"]: c["reason_code"] for c in fam["similar"]}
        self.assertEqual(reasons["LM358DR"], "series_family")
        self.assertEqual(reasons["LM358DT"], "different_manufacturer")

        self.assertEqual(mp.query_probe(pq(platform="digikey", model="LM358NOTREAL"), replay_only=True)[0]["state"], "no_result")
        self.assertEqual(mp.query_probe(pq(platform="digikey", model="LM358-403"), replay_only=True)[0]["state"], "forbidden")
        self.assertEqual(mp.query_probe(pq(platform="digikey", model="LM358-429"), replay_only=True)[0]["state"], "rate_limited")
        broken = mp.query_probe(pq(platform="digikey", model="LM358-BROKEN"), replay_only=True)[0]
        self.assertEqual(broken["state"], "error")
        self.assertIn("缺 ExactMatches", broken["message"])

        calls = []
        res = mp.query_digikey(pq(platform="digikey"), config=mp.ProbeConfig(), replay_only=False, fetch=lambda *a, **k: calls.append(a))
        self.assertEqual(res["state"], "not_configured")
        self.assertEqual(calls, [])
        self.assertEqual(res["meta"]["manual_verify_url"], "https://www.digikey.com/en/products/detail/texas-instruments/LM358DR/276658")
        self.assertIn("不得将网页历史缓存库存当作实时库存", res["meta"]["manual_verify_note"])

    def test_digikey_live_oauth2_caching_redaction_and_transport_ledger(self):
        cfg = mp.ProbeConfig(digikey_client_id="DK-CID-SECRET", digikey_client_secret="DK-CSEC-SECRET")
        calls = []
        observed_transport = []
        mp.set_transport_observer(observed_transport.append)

        def fetch(method, url, *, headers=None, body=b"", timeout=0):
            calls.append((method, url, dict(headers or {}), body))
            if url.endswith(mp.DIGIKEY_TOKEN_PATH):
                return 200, {}, json.dumps({"access_token": "DK-TOK-SECRET", "expires_in": 600}).encode()
            if b"FAIL-401" in body:
                return 401, {}, json.dumps({"title": "Unauthorized", "detail": "bad DK-TOK-SECRET DK-CID-SECRET"}).encode()
            return 200, {}, json.dumps({"ExactMatches": [], "Products": [], "SearchLocaleUsed": {"Site": "US", "Currency": "USD"}}).encode()

        r1 = mp.query_digikey(pq(platform="digikey", model="LM358DR"), config=cfg, fetch=fetch)
        self.assertEqual(r1["state"], "no_result")
        r2 = mp.query_digikey(pq(platform="digikey", model="FAIL-401"), config=cfg, fetch=fetch)
        self.assertEqual(r2["state"], "forbidden")
        self.assertEqual(len([c for c in calls if c[1].endswith(mp.DIGIKEY_TOKEN_PATH)]), 1)
        self.assertEqual(parse_qs(calls[0][3].decode())["grant_type"], ["client_credentials"])
        blob = json.dumps(r2, ensure_ascii=False)
        for secret in ("DK-CID-SECRET", "DK-CSEC-SECRET", "DK-TOK-SECRET"):
            self.assertNotIn(secret, blob)
        self.assertEqual([e["host"] for e in observed_transport], ["api.digikey.com", "api.digikey.com", "api.digikey.com"])

    def test_digikey_sandbox_is_marked_simulated_and_distinct_from_replay_and_operational(self):
        cfg = mp.ProbeConfig(
            digikey_client_id="DK-SB-CID",
            digikey_client_secret="DK-SB-SEC",
            digikey_sandbox="1",
        )
        observed_transport = []
        mp.set_transport_observer(observed_transport.append)

        def fetch(method, url, *, headers=None, body=b"", timeout=0):
            if url.endswith(mp.DIGIKEY_TOKEN_PATH):
                return 200, {}, json.dumps({"access_token": "SB-TOK", "expires_in": 600}).encode()
            return 200, {}, json.dumps({
                "ProductsCount": 1,
                "SearchLocaleUsed": {"Site": "US", "Language": "en", "Currency": "USD"},
                "ExactMatches": [{
                    "ManufacturerProductNumber": "LM358DR",
                    "Manufacturer": {"Id": 296, "Name": "Texas Instruments"},
                    "BaseProductNumber": {"Id": 100358, "Name": "LM358"},
                    "Description": {"ProductDescription": "IC OPAMP GP 2 CIRCUIT 8SOIC"},
                    "ProductStatus": {"Id": 0, "Status": "Active"},
                    "QuantityAvailable": 9999,
                    "ProductVariations": [],
                }],
                "Products": [],
            }).encode()

        res = mp.query_digikey(pq(platform="digikey"), config=cfg, replay_only=False, fetch=fetch)
        self.assertEqual((res["mode"], res["state"], res["data_class"]), ("sandbox", "sandbox", "simulated"))
        self.assertNotEqual(res["mode"], "replay")
        self.assertIn("Sandbox", res["state_label"])
        self.assertIn("生产状态：待验", res["production_status"])
        self.assertIn("不计入运营", res["production_status"])
        self.assertEqual([e["host"] for e in observed_transport], ["sandbox-api.digikey.com", "sandbox-api.digikey.com"])

        # 写入普通服务的证据账本：只能计入 simulated，operational 严格为 0
        with tempfile.TemporaryDirectory() as tmp:
            store = mp.ProbeEvidenceStore(Path(tmp) / "sb.sqlite", replay_only=False)
            stats = store.record_results([res], res["query"])
            self.assertEqual(stats["data_class"], "simulated")
            self.assertEqual(store.count(data_class="simulated"), 1)
            self.assertEqual(store.count(data_class="operational"), 0)

        rendered = ui.render_probe_result(res)
        self.assertIn("Sandbox 沙盒", rendered)
        self.assertIn("simulated", rendered)
        self.assertIn("生产状态：待验", rendered)

    def test_digikey_authorized_file_market_validation_unknown_time_and_simulated_flag(self):
        # 1) 自带演示样本显式 data_class=simulated：复制改名到普通服务依然标 simulated
        with tempfile.TemporaryDirectory() as tmp:
            copied = Path(tmp) / "renamed-real-looking.json"
            shutil.copy(AUTH_SAMPLES / "digikey-lm358dr-authorized-sample.json", copied)
            cfg = mp.ProbeConfig(digikey_authorized_file=str(copied))
            res = mp.query_digikey(pq(platform="digikey"), config=cfg, replay_only=False)
            self.assertEqual((res["state"], res["mode"], res["data_class"]), ("authorized_file", "authorized_file", "simulated"))
            self.assertIn("模拟样本", res["state_label"])
            self.assertEqual(res["exact"][0]["product_qty_available"], 82500)

            # 2) US 样本套用到 DE 市场必须拒绝
            de_res = mp.query_digikey(pq(platform="digikey", market="DE"), config=cfg, replay_only=False)
            self.assertEqual(de_res["state"], "error")
            self.assertIn("不符", de_res["message"])

            # 3) 独立真实授权文件（无 simulated 声明）且缺 observed_at -> operational + 显式「未知」观测时刻
            real_file = Path(tmp) / "real-dk-no-time.json"
            raw = json.loads(copied.read_text(encoding="utf-8"))
            raw.pop("data_class", None)
            raw.pop("observed_at", None)
            real_file.write_text(json.dumps(raw), encoding="utf-8")
            real_res = mp.query_digikey(pq(platform="digikey"), config=mp.ProbeConfig(digikey_authorized_file=str(real_file)), replay_only=False)
            self.assertEqual((real_res["state"], real_res["data_class"]), ("authorized_file", "operational"))
            self.assertEqual(real_res["observed_at"], "未知")
            self.assertEqual(real_res["exact"][0]["observed_at"], "未知")

            # 4) 缺 SearchLocaleUsed.Site 必须拒绝
            no_site = Path(tmp) / "no-site.json"
            raw["response"]["SearchLocaleUsed"] = {"Currency": "USD"}
            no_site.write_text(json.dumps(raw), encoding="utf-8")
            bad = mp.query_digikey(pq(platform="digikey"), config=mp.ProbeConfig(digikey_authorized_file=str(no_site)), replay_only=False)
            self.assertEqual(bad["state"], "error")
            self.assertIn("缺少 SearchLocaleUsed.Site", bad["message"])


class KeepaTests(NoNetwork):
    def test_keepa_replay_lm358dr_signals_monthly_sold_floor_and_candidates(self):
        res = mp.query_probe(pq(platform="keepa"), replay_only=True)[0]
        self.assertEqual((res["state"], res["data_class"]), ("replay", "simulated"))
        exact = {h["asin"]: h for h in res["exact"]}
        self.assertEqual(set(exact), {"B0SLM35801", "B0SLM35802"})

        a = exact["B0SLM35801"]
        self.assertEqual(a["pack_display"], "10 件/包（packageQuantity）")
        self.assertIn("ASYNTHSELLER01", a["seller_buybox"])
        self.assertEqual(a["price_history"]["buybox_price"], "8.99 USD")
        self.assertEqual(a["demand_signals"]["bsr_current"], "#14,250")
        self.assertIn("不折算为销量", a["demand_signals"]["bsr_note"])
        # monthlySold 必须标明「至少/下限 · 按变体」，绝不乘包装数 10 得出 500
        self.assertIn("至少 50 次购买", a["demand_signals"]["monthly_sold_display"])
        self.assertIn("下限", a["demand_signals"]["monthly_sold_display"])
        self.assertIn("按变体", a["demand_signals"]["monthly_sold_display"])
        self.assertIn("不得与包装件数", a["demand_signals"]["monthly_sold_method"])
        self.assertNotIn("500", a["demand_signals"]["monthly_sold_display"])

        b = exact["B0SLM35802"]
        self.assertEqual(b["demand_signals"]["monthly_sold_state"], "unknown")
        self.assertEqual(b["demand_signals"]["total_offers_state"], "zero")
        self.assertEqual(b["price_history"]["buybox_price"], "未知")
        self.assertNotIn("-0.01", json.dumps(b, ensure_ascii=False))

        cand = {c["asin"]: c for c in res["similar"]}
        self.assertEqual(set(cand), {"B0SLM35803", "B0SLM35804", "B0SLM35805"})
        self.assertEqual(cand["B0SLM35803"]["reason_code"], "missing_model_evidence")
        self.assertEqual(cand["B0SLM35804"]["reason_code"], "different_suffix")
        self.assertEqual(cand["B0SLM35805"]["reason_code"], "different_manufacturer")

    def test_keepa_negative_states_gzip_key_redaction_and_transport_ledger(self):
        self.assertEqual(mp.query_probe(pq(platform="keepa", model="LM358NOTREAL"), replay_only=True)[0]["state"], "no_result")
        self.assertEqual(mp.query_probe(pq(platform="keepa", model="LM358-402"), replay_only=True)[0]["state"], "forbidden")
        self.assertEqual(mp.query_probe(pq(platform="keepa", model="LM358-429"), replay_only=True)[0]["state"], "rate_limited")
        self.assertEqual(mp.query_probe(pq(platform="keepa", model="LM358-BROKEN"), replay_only=True)[0]["state"], "error")

        cfg = mp.ProbeConfig(keepa_api_key="KEEPA-SECRET-KEY-999")
        observed_transport = []
        mp.set_transport_observer(observed_transport.append)
        gz_payload = gzip.compress(json.dumps({
            "tokensLeft": 50, "tokensConsumed": 1,
            "products": [{
                "asin": "B0GZTEST01", "domainId": 1, "title": "TI LM358DR",
                "brand": "Texas Instruments", "partNumber": "LM358DR",
                "packageQuantity": 1, "lastUpdate": 8371200,
                "stats": {"current": [-1, 500, -1, 12000], "totalOfferCount": 2},
            }],
        }).encode("utf-8"))

        ok = mp.query_keepa(pq(platform="keepa", asin="B0GZTEST01"), config=cfg, fetch=lambda *a, **k: (200, {"Content-Encoding": "gzip"}, gz_payload))
        self.assertEqual(ok["state"], "live")
        self.assertNotIn("KEEPA-SECRET-KEY-999", json.dumps(ok, ensure_ascii=False))
        self.assertEqual(ok["requests"][0]["params"]["key"], "‹已隐去›")
        # 传输边界账本只含 host/method/path，绝不含查询密钥
        self.assertEqual(observed_transport, [{"method": "GET", "scheme": "https", "host": "api.keepa.com", "path": "/product"}])
        self.assertNotIn("KEEPA-SECRET-KEY-999", json.dumps(observed_transport))

    def test_keepa_authorized_file_market_validation_unknown_time_and_simulated_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            copied = Path(tmp) / "renamed-keepa.json"
            shutil.copy(AUTH_SAMPLES / "keepa-lm358dr-authorized-sample.json", copied)
            cfg = mp.ProbeConfig(keepa_authorized_file=str(copied))

            # 1) 自带样本复制改名在普通服务下依然为 simulated
            res = mp.query_keepa(pq(platform="keepa"), config=cfg, replay_only=False)
            self.assertEqual((res["state"], res["mode"], res["data_class"]), ("authorized_file", "authorized_file", "simulated"))
            self.assertEqual(res["exact"][0]["asin"], "B0ALM35801")

            # 2) US (domainId=1) 文件套用到 DE (domain=3) 必须拒绝
            de_res = mp.query_keepa(pq(platform="keepa", market="DE"), config=cfg, replay_only=False)
            self.assertEqual(de_res["state"], "error")
            self.assertIn("domainId=1", de_res["message"])

            # 3) 独立授权文件缺 observed_at 与 lastUpdate -> 显式「未知」而非读取时刻
            real_file = Path(tmp) / "real-keepa-no-time.json"
            raw = json.loads(copied.read_text(encoding="utf-8"))
            raw.pop("data_class", None)
            raw.pop("observed_at", None)
            raw["response"]["products"][0].pop("lastUpdate", None)
            real_file.write_text(json.dumps(raw), encoding="utf-8")
            real_res = mp.query_keepa(pq(platform="keepa"), config=mp.ProbeConfig(keepa_authorized_file=str(real_file)), replay_only=False)
            self.assertEqual((real_res["state"], real_res["data_class"]), ("authorized_file", "operational"))
            self.assertEqual(real_res["observed_at"], "未知")
            self.assertEqual(real_res["exact"][0]["observed_at"], "未知")

            # 4) 商品缺 domainId 必须拒绝
            no_dom = Path(tmp) / "no-dom.json"
            raw["response"]["products"][0].pop("domainId", None)
            no_dom.write_text(json.dumps(raw), encoding="utf-8")
            bad = mp.query_keepa(pq(platform="keepa"), config=mp.ProbeConfig(keepa_authorized_file=str(no_dom)), replay_only=False)
            self.assertEqual(bad["state"], "error")
            self.assertIn("缺少 domainId", bad["message"])


class EvidenceIdentityAndHtmlSafetyTests(NoNetwork):
    def test_same_payload_in_simulated_and_operational_never_collide_on_primary_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "shared.sqlite"
            store = mp.ProbeEvidenceStore(db, replay_only=False)
            res_sim = mp.query_probe(pq(platform="ti"), replay_only=True)[0]
            res_op = dict(res_sim, mode="live", data_class="operational")
            q = res_sim["query"]

            s1 = store.record_results([res_sim], q)
            s2 = store.record_results([res_op], q)
            self.assertEqual((s1["inserted"], s1["total_for_query"]), (1, 1))
            self.assertEqual((s2["inserted"], s2["total_for_query"]), (1, 1))
            # 两类各自完整保留，互不覆盖
            self.assertEqual(store.count(data_class="simulated"), 1)
            self.assertEqual(store.count(data_class="operational"), 1)

    def test_same_evidence_found_by_model_then_asin_keeps_entity_dedup_and_reports_nonzero_query_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "assoc.sqlite"
            store = mp.ProbeEvidenceStore(db, replay_only=True)
            # 先按型号查询 Keepa，包含 B0SLM35801（共 5 条证据）
            r_model = mp.query_probe(pq(platform="keepa", model="LM358DR"), replay_only=True)
            s_model = store.record_results(r_model, r_model[0]["query"])
            self.assertEqual((s_model["inserted"], s_model["total_for_query"]), (5, 5))

            # 再按 ASIN 查同一条 B0SLM35801：实体表新增 0，但按 ASIN 的查询计数必须是 1（不能是 0！）
            r_asin = mp.query_probe(pq(platform="keepa", model="", asin="B0SLM35801"), replay_only=True)
            s_asin = store.record_results(r_asin, r_asin[0]["query"])
            self.assertEqual(s_asin["inserted"], 0, "同一条证据经 ASIN 重查不得增加独立证据实体")
            self.assertEqual(s_asin["deduplicated"], 1)
            self.assertEqual(s_asin["total_for_query"], 1, "按 ASIN 查询命中既有证据时计数不能误报 0")
            self.assertEqual(store.count(data_class="simulated"), 5)
            self.assertEqual(store.count(data_class="simulated", market="US", query_asin="B0SLM35801"), 1)
            self.assertEqual(store.count(data_class="simulated", market="US", query_model="LM358DR"), 5)

    def test_html_links_only_allow_http_and_https_schemes(self):
        self.assertIn('<a href="https://www.ti.com/product/LM358/part-details/LM358DR"', ui._render_external_link("https://www.ti.com/product/LM358/part-details/LM358DR"))
        for bad in ("javascript:alert(1)", "data:text/html,<script>x</script>", "file:///etc/passwd", "vbscript:msgbox(1)"):
            out = ui._render_external_link(bad, "点击")
            self.assertNotIn("<a ", out, f"禁止为 {bad} 输出可点击链接")
            self.assertNotIn("href=", out)
            self.assertIn("仅作文本显示", out)

        # 端到端渲染检查：上游授权文件注入 javascript: URL 不输出 <a>
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "evil-url.json"
            raw = json.loads((AUTH_SAMPLES / "digikey-lm358dr-authorized-sample.json").read_text(encoding="utf-8"))
            raw["response"]["ExactMatches"][0]["ProductUrl"] = "javascript:alert(1)"
            raw["response"]["ExactMatches"][0]["DatasheetUrl"] = "file:///tmp/evil.pdf"
            f.write_text(json.dumps(raw), encoding="utf-8")
            res = mp.query_digikey(pq(platform="digikey"), config=mp.ProbeConfig(digikey_authorized_file=str(f)), replay_only=False)
            rendered = ui.render_probe_result(res)
            self.assertNotIn('href="javascript:', rendered)
            self.assertNotIn('href="file:', rendered)
            self.assertIn("javascript:alert(1)", rendered)
            self.assertIn("仅作文本显示", rendered)


class ReplayIsolationTests(NoNetwork):
    def test_replay_ignores_env_secrets_and_authorized_files(self):
        old = {k: os.environ.get(v) for k, v in mp.PROBE_ENV_KEYS.items()}
        try:
            os.environ["PIGSY_DIGIKEY_CLIENT_ID"] = "REAL-DK-ID"
            os.environ["PIGSY_DIGIKEY_CLIENT_SECRET"] = "REAL-DK-SECRET"
            os.environ["PIGSY_DIGIKEY_AUTHORIZED_FILE"] = str(AUTH_SAMPLES / "digikey-lm358dr-authorized-sample.json")
            os.environ["PIGSY_KEEPA_API_KEY"] = "REAL-KEEPA-KEY"
            os.environ["PIGSY_KEEPA_AUTHORIZED_FILE"] = str(AUTH_SAMPLES / "keepa-lm358dr-authorized-sample.json")
            results = mp.query_probe(pq(platform="probe"), replay_only=True)
            self.assertEqual([r["platform"] for r in results], ["ti", "digikey", "keepa"])
            self.assertTrue(all(r["mode"] == "replay" and r["data_class"] == "simulated" for r in results))
            self.assertEqual(mp._dk_token_cache, {})
            blob = json.dumps(results, ensure_ascii=False)
            for secret in ("REAL-DK-ID", "REAL-DK-SECRET", "REAL-KEEPA-KEY"):
                self.assertNotIn(secret, blob)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(mp.PROBE_ENV_KEYS[k], None)
                else:
                    os.environ[mp.PROBE_ENV_KEYS[k]] = v


class WebProbeEntryTests(NoNetwork):
    def setUp(self):
        super().setUp()
        from pigsy_scout import web

        self._dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._dir.name) / "wb.sqlite"
        self.server, self.store = web.open_server(0, ROOT, replay=True, workbench_db=self.db_path)
        self.allowed_ports.add(self.server.server_address[1])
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

    def post(self, path, data):
        hdrs = {"Origin": self.base, "Sec-Fetch-Site": "same-origin",
                "Content-Type": "application/x-www-form-urlencoded"}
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

    def test_web_probe_lm358dr_same_page_dedup_and_p2_quantity_linkage(self):
        status, src_html = self.get("/sources")
        self.assertEqual(status, 200)
        self.assertIn("LM358DR", src_html)

        url = "/product-sources?" + urlencode({
            "platform": "probe", "market": "US", "brand": "Texas Instruments", "model": "LM358DR",
        })
        st1, html1 = self.get(url)
        self.assertEqual(st1, 200)
        for expected in (
            "TI 原厂公开料号核对",
            "SOIC (D) | 8",
            "2500 件 / LARGE T&amp;R",
            "DigiKey v4 · 分销报价与渠道库存",
            "共享同一库存池",
            "严禁相加",
            "0 件（真实零）",
            "Keepa · Amazon 商品与需求信号",
            "B0SLM35801",
            "10 件/包（packageQuantity）",
            "8.99 USD",
            "#14,250",
            "不折算为销量",
            "至少 50 次购买 / 过去一月（下限 · 按变体）",
            "不得与包装件数",
            "生产状态：待验",
            "独立证据账本（去重）",
        ):
            self.assertIn(expected, html1)
        self.assertIn("本次新增 <strong>11</strong> 条", html1)

        st2, html2 = self.get(url)
        self.assertEqual(st2, 200)
        self.assertIn("本次新增 <strong>0</strong> 条", html2)
        self.assertIn("重复查询已去重 <strong>11</strong> 条", html2)
        self.assertIn("累计独立证据：<strong>11</strong> 条", html2)

        csv_text = (AUTH_SAMPLES / "lm358dr-quantities.csv").read_text(encoding="utf-8")
        pst, loc, _ = self.post("/product-quantities/import", {"data_class": "simulated", "csv_text": csv_text})
        self.assertEqual(pst, 303)
        st3, html3 = self.get(url)
        self.assertEqual(st3, 200)
        self.assertIn("digikey-us-synth", html3)
        self.assertIn("125000", html3)

    def test_normal_service_with_copied_simulated_sample_files_stays_simulated_not_operational(self):
        from pigsy_scout import web

        with tempfile.TemporaryDirectory() as tmp:
            dk_copy = Path(tmp) / "any-name-digikey.json"
            kp_copy = Path(tmp) / "any-name-keepa.json"
            shutil.copy(AUTH_SAMPLES / "digikey-lm358dr-authorized-sample.json", dk_copy)
            shutil.copy(AUTH_SAMPLES / "keepa-lm358dr-authorized-sample.json", kp_copy)
            db = Path(tmp) / "normal.sqlite"
            (Path(tmp) / ps.CONFIG_FILENAME).write_text(json.dumps({
                "digikey_authorized_file": str(dk_copy),
                "keepa_authorized_file": str(kp_copy),
            }), encoding="utf-8")
            srv, _ = web.open_server(0, ROOT, replay=False, workbench_db=db)
            self.allowed_ports.add(srv.server_address[1])
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            base = "http://127.0.0.1:%d" % srv.server_address[1]
            try:
                for plat in ("digikey", "keepa"):
                    url = base + "/product-sources?" + urlencode({
                        "platform": plat, "market": "US", "brand": "Texas Instruments", "model": "LM358DR",
                    })
                    with urlopen(Request(url), timeout=15) as resp:
                        body = resp.read().decode("utf-8")
                        self.assertEqual(resp.status, 200)
                        self.assertIn("本地模拟样本（simulated）", body)
                        self.assertIn("不计入运营数据", body)
                ev_store = mp.ProbeEvidenceStore(db, replay_only=False)
                self.assertEqual(ev_store.count(data_class="operational"), 0, "模拟样本绝不得计入运营账本")
                self.assertEqual(ev_store.count(data_class="simulated"), 2)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_normal_mode_without_credentials_shows_not_configured_manual_link_and_zero_outbound(self):
        from pigsy_scout import web

        with tempfile.TemporaryDirectory() as tmp:
            srv, _ = web.open_server(0, ROOT, replay=False, workbench_db=Path(tmp) / "normal.sqlite")
            self.allowed_ports.add(srv.server_address[1])
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            base = "http://127.0.0.1:%d" % srv.server_address[1]
            try:
                dk_url = base + "/product-sources?" + urlencode({
                    "platform": "digikey", "market": "US", "brand": "Texas Instruments", "model": "LM358DR",
                })
                with urlopen(Request(dk_url), timeout=15) as resp:
                    body = resp.read().decode("utf-8")
                    self.assertEqual(resp.status, 200)
                    self.assertIn("未配置", body)
                    self.assertIn("https://www.digikey.com/en/products/detail/texas-instruments/LM358DR/276658", body)
                    self.assertIn("不得将网页历史缓存库存当作实时库存", body)

                kp_url = base + "/product-sources?" + urlencode({
                    "platform": "keepa", "market": "US", "brand": "Texas Instruments", "model": "LM358DR",
                })
                with urlopen(Request(kp_url), timeout=15) as resp:
                    body = resp.read().decode("utf-8")
                    self.assertEqual(resp.status, 200)
                    self.assertIn("未配置", body)
                    self.assertIn("未发出任何请求", body)
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
