"""路径 B · 按条件发现博主：筛选口径、字段权限脱敏、去重、回放隔离与登记文件边界的回归。

只用随库交付的 fixtures/creator-discovery/simulated-youtube.json 与测试内构造的模拟哨兵文件，不读 data/，不联网。
在仓库根目录运行：python3 -m unittest tests.test_creator_discovery
"""

import copy
import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest import mock

from pigsy_scout import config as cfg_mod
from pigsy_scout import creator_discovery as d
from pigsy_scout import creator_discovery_ui, webviews, workbench
from pigsy_scout.workbench import WorkbenchError, WorkbenchStore

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / d.BUNDLED_SIMULATED_EXPORT
SRC = "creator-discovery-simulated"
AT = "2026-12-03T00:00:00Z"
SECRET = "SECRET-SENTINEL-VALUE"
DIY = {
    "enabled": True, "platform": "youtube", "category": "DIY", "creator_location": "US",
    "followers_min": 10000, "followers_max": 100000, "growth_enabled": True, "growth_min_rate_pct": 5,
}
ALL_GRANTED = {f: d.GRANTED for f in d.PERMISSION_FIELDS}


def load_doc() -> dict:
    return d.parse_export(FIXTURE.read_text(encoding="utf-8"))


def raw_doc() -> dict:
    """导出文件的原始 JSON（不含解析器附加的内部键），供测试改写后另存为模拟导出。"""

    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def run_filters(raw, permissions=ALL_GRANTED, as_of=AT) -> dict:
    return d.evaluate_accounts(d.redact(load_doc(), permissions), d.normalize_filters(raw), as_of)


def by_key(result: dict) -> dict:
    return {a["account_key"].split(":")[1]: a for a in result["accounts"]}


def frozen_texts(wb) -> str:
    with wb._conn() as conn:
        return "".join(r[0] for r in conn.execute("SELECT raw_text FROM frozen_inputs").fetchall())


def _form(mapping: dict) -> dict:
    return {k: (list(map(str, v)) if isinstance(v, (list, tuple)) else [str(v)]) for k, v in mapping.items()}


def make_export_source(wb, path: Path, source_id: str, *, platform="youtube", usage_policy="allowed", config_extra=None):
    return wb.create_source(
        name=f"导出 {source_id}", connector=cfg_mod.CREATOR_DISCOVERY_CONNECTOR, access_mode=d.ACCESS_MODE,
        description="", data_scope="", auth_subject="模拟授权记录", allowed_purposes=["creator_scouting"],
        usage_policy=usage_policy, auth_note="", rate_limit_per_hour=100, endpoint_or_path=str(path),
        source_id=source_id,
        config={"platform": platform, "field_permissions": ALL_GRANTED, **(config_extra or {})},
    )


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.wb = WorkbenchStore(self.dir / "wb.sqlite", ROOT, extra_roots=(self.dir,))
        self.addCleanup(self.wb.close)

    def scout(self, raw=DIY, source_id=SRC, evaluated_at=AT, name="发现博主"):
        cfg = workbench.default_scout_config("creator", source_id)
        cfg["source"]["purpose"] = "creator_scouting"
        cfg["screening"]["evaluated_at"] = evaluated_at
        cfg["screening"]["creator_discovery"] = raw
        sc = self.wb.create_scout(name=name, path_type="creator", config=cfg)
        self.wb.set_scout_status(sc["scout_id"], "enabled")
        return self.wb.get_scout(sc["scout_id"])


class OutcomeRuleTests(unittest.TestCase):
    def test_diy_hit_boundary_excluded_unknown(self):
        res = run_filters(DIY)
        acc = by_key(res)
        self.assertEqual(acc["UC-hit-01"]["outcome"], d.HIT)
        for key in ("UC-edge-low", "UC-edge-high"):  # 粉丝 1 万 / 10 万（含两端）、增长率恰为 5%
            self.assertEqual(acc[key]["outcome"], d.HIT, key)
        for key in ("UC-rate-below", "UC-rate-499", "UC-too-big", "UC-gaming", "UC-canada"):
            self.assertEqual(acc[key]["outcome"], d.EXCLUDED, key)
        for key in ("UC-zero-base", "UC-missing-end", "UC-no-loc", "UC-tentative", "UC-no-growth", "UC-na-window"):
            self.assertEqual(acc[key]["outcome"], d.UNKNOWN, key)  # 待核实不计命中
        self.assertEqual(res["counts"], {d.HIT: 5, d.UNKNOWN: 6, d.EXCLUDED: 6})
        self.assertEqual(len(res["hit_keys"]), 5)
        self.assertEqual(res["anchor_date"], "2026-11-30T00:00:00Z")
        self.assertIn("4.9975%", acc["UC-rate-499"]["reason"])  # 不四舍五入成 5.00%

    def test_followers_range_inclusive_and_just_outside(self):
        base = {**DIY, "growth_enabled": False}
        self.assertEqual(by_key(run_filters(base))["UC-edge-low"]["outcome"], d.HIT)
        low = by_key(run_filters({**base, "followers_min": 10001}))["UC-edge-low"]["outcome"]
        high = by_key(run_filters({**base, "followers_max": 99999}))["UC-edge-high"]["outcome"]
        self.assertEqual((low, high), (d.EXCLUDED, d.EXCLUDED))

    def test_zero_base_rate_unknown_even_when_source_reports_rate(self):
        net_only = by_key(run_filters({**DIY, "growth_min_rate_pct": None, "growth_min_net": 1}))["UC-zero-base"]
        self.assertEqual(net_only["outcome"], d.HIT)  # 净增可单独判定
        self.assertIsNone(net_only["values"]["growth_window"]["rate_pct"])  # 来源报告了 8% 也不采信
        rate_only = by_key(run_filters(DIY))["UC-zero-base"]
        self.assertEqual(rate_only["outcome"], d.UNKNOWN)
        self.assertIsNone(rate_only["values"]["growth_window"]["rate_pct"])
        self.assertIn("期初粉丝为零", rate_only["reason"])

    def test_missing_end_uses_reported_net_but_never_a_rate(self):
        acc = by_key(run_filters(DIY))["UC-missing-end"]
        self.assertEqual(acc["outcome"], d.UNKNOWN)
        self.assertEqual(acc["values"]["growth_window"]["net_add"], 2300)
        self.assertIn("缺少允许留存的可比快照两端", acc["reason"])

    def test_negative_growth_allowed_and_excluded(self):
        acc = by_key(run_filters(DIY))["UC-neg-growth"]
        self.assertEqual(acc["outcome"], d.EXCLUDED)
        self.assertEqual(acc["values"]["growth_window"]["net_add"], -2000)
        self.assertIn("-3.8462%", acc["reason"])

    def test_reported_net_on_not_retained_window_filters_net_alone(self):
        res = run_filters({**DIY, "growth_min_net": -50})
        acc = by_key(res)["UC-na-window"]
        self.assertEqual((acc["outcome"], acc["values"]["growth_window"]["net_add"]), (d.EXCLUDED, -100))
        self.assertIn("增长率未知", acc["reason"])
        loose = by_key(run_filters({**DIY, "growth_min_net": -500}))["UC-na-window"]
        self.assertEqual(loose["outcome"], d.UNKNOWN)  # 净增达标但增长率未知 → 待核实，不是命中


class WindowRuleTests(unittest.TestCase):
    def test_days_must_equal_span(self):
        win = copy.deepcopy(load_doc()["accounts"][0]["growth_windows"][0])
        with self.assertRaises(d.DiscoveryError) as ctx:
            d._parse_window({**win, "start_at": "2026-10-30T00:00:00Z"}, "w", "2026-11-30T00:00:00Z")
        self.assertIn("days=30 与起止间隔 31 天不一致", str(ctx.exception))

    def test_window_anchored_to_export_observation_date(self):
        win = copy.deepcopy(load_doc()["accounts"][0]["growth_windows"][0])
        shifted = {**win, "start_at": "2026-10-30T00:00:00Z", "end_at": "2026-11-29T00:00:00Z"}  # 间隔正确，整体错位一天
        with self.assertRaises(d.DiscoveryError) as ctx:
            d._parse_window(shifted, "w", "2026-11-30T00:00:00Z")
        self.assertIn("未以导出观察日 2026-11-30 为锚", str(ctx.exception))

    def test_not_retained_snapshot_numbers_removed_even_when_growth_granted(self):
        acc = {a["account_id"]: a for a in d.redact(load_doc(), ALL_GRANTED)["accounts"]}
        self.assertIsNone(acc["UC-na-window"]["growth_windows"][0]["start_followers"])
        self.assertIsNone(acc["UC-na-window"]["growth_windows"][0]["end_followers"])
        self.assertEqual(acc["UC-hit-01"]["growth_windows"][0]["start_followers"], 40000)  # 只抹禁止留存的那段


class ActiveFollowerTests(unittest.TestCase):
    def test_requires_real_booleans_and_followers_scope(self):
        acc = {a["account_id"]: a for a in d.redact(load_doc(), ALL_GRANTED)["accounts"]}
        self.assertEqual(acc["UC-hit-01"]["active_followers"]["count"], 1500)
        self.assertIsNone(acc["UC-active-not-dedup"]["active_followers"])  # followers_only=False
        self.assertIsNone(acc["UC-active-only-alt"]["active_followers"])  # followers_only="true" 不是真布尔

    def test_interacting_accounts_count_is_a_separate_alt_metric(self):
        acc = {a["account_id"]: a for a in d.redact(load_doc(), ALL_GRANTED)["accounts"]}
        self.assertIn("interacting_accounts_total", acc["UC-active-only-alt"]["alt_metrics"])
        alt = run_filters({**DIY, "alt_enabled": True, "alt_metric": "interacting_accounts_total", "alt_min": 1000})
        self.assertEqual(by_key(alt)["UC-active-only-alt"]["outcome"], d.HIT)
        self.assertIn("互动账号总数 4,200", by_key(alt)["UC-active-only-alt"]["reason"])

    def test_active_filter_marks_unusable_stats_as_unknown(self):
        res = run_filters({**DIY, "active_enabled": True, "active_min": 1000})
        self.assertEqual(by_key(res)["UC-hit-01"]["outcome"], d.HIT)
        for key in ("UC-active-not-dedup", "UC-active-only-alt"):
            self.assertEqual(by_key(res)[key]["outcome"], d.UNKNOWN)
            self.assertIn("活跃粉丝数不可用", by_key(res)[key]["reason"])


class DedupAndInputRuleTests(unittest.TestCase):
    def test_dedup_key_is_platform_and_account_id(self):
        res = run_filters(DIY)
        self.assertEqual((res["total"], res["unique_accounts"], res["duplicates"]), (18, 17, 1))
        self.assertEqual(d.account_key("youtube", "a"), "youtube:a")

    def test_errors_never_echo_field_values(self):
        broken = load_doc()
        broken["accounts"][0]["creator_nationality"] = "SECRET-NATION"
        broken["accounts"][0]["creator_location"] = "SECRET-LOC"
        with self.assertRaises(d.DiscoveryError) as ctx:
            d.parse_export(json.dumps(broken))
        self.assertNotIn("SECRET", str(ctx.exception))
        with self.assertRaises(d.DiscoveryError) as ctx:
            d.normalize_filters({**DIY, "creator_location": "SECRET-LOC"})
        self.assertNotIn("SECRET", str(ctx.exception))

    def test_missing_category_value_is_unknown_not_hit(self):
        acc = by_key(run_filters(DIY))["UC-gaming"]
        self.assertIn("类别为 gaming", acc["reason"])

    def test_normalize_defaults_off_keeps_platform_only(self):
        self.assertEqual(d.normalize_filters(None), d.default_filters())
        off = d.normalize_filters({**DIY, "enabled": False})
        self.assertEqual(off, {**d.default_filters(), "platform": "youtube"})  # 未启用时不保留条件值

    def test_normalize_lowercases_categories_and_uppercases_countries(self):
        out = d.normalize_filters({**DIY, "category": "DIY，Electronics", "creator_location": "us"})
        self.assertEqual((out["category"], out["creator_location"]), (["diy", "electronics"], ["US"]))

    def test_normalize_rejects_incomplete_or_unknown_conditions(self):
        bad_all = ({"enabled": True, "category": "", "creator_location": "", "followers_min": None, "followers_max": None, "growth_enabled": False},
                   {"growth_enabled": True, "growth_min_net": None, "growth_min_rate_pct": None},
                   {"active_enabled": True, "active_min": None}, {"alt_enabled": True, "alt_min": None},
                   {"alt_enabled": True, "alt_metric": "nope", "alt_min": 1}, {"followers_min": 10, "followers_max": 1},
                   {"platform": "x"}, {"unknown": 1})
        for bad in bad_all:
            with self.assertRaises(d.DiscoveryError, msg=str(bad)):
                d.normalize_filters({**DIY, **bad})
