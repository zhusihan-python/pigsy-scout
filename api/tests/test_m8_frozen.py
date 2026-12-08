"""M8-A2 冻结报告回归测试：单批筛选项、筛选后跨批归并数、多来源截止前证据与单批截止时间。"""

from __future__ import annotations

from pathlib import Path
import unittest

from api import real


def _make_lead(
    *,
    lead_key: str,
    ocid: str,
    source: str,
    config_version: str,
    first_pooled_at: str,
    aliases: list[str] | None = None,
    ocids: list[str] | None = None,
    matured: bool = True,
    confirmed: bool = False,
    contacted: bool = False,
) -> dict:
    return {
        "lead_key": lead_key,
        "ocid": ocid,
        "ocids": ocids if ocids is not None else [ocid],
        "aliases": aliases if aliases is not None else [],
        "round_id": "r1",
        "lot_id": "lot-1",
        "lot_verified": True,
        "source": source,
        "config_version": config_version,
        "first_pooled_at": first_pooled_at,
        "matured": matured,
        "confirmed": confirmed,
        "contacted": contacted,
        "quote": {"status": "not_confirmed", "bucket": None},
        "reason": "ok",
    }


def _make_batch(
    *,
    batch_id: str,
    label: str,
    cutoff: str,
    leads: list[dict],
    evidence: list[tuple],
) -> real.Batch:
    src = real.BatchSource(
        batch_id=batch_id,
        label=label,
        snapshot=Path(f"/tmp/{batch_id}.json"),
        db=Path(f"/tmp/{batch_id}.sqlite"),
    )
    bundle = {
        "cutoff": cutoff,
        "data_class": "operational",
        "config": {"connector": "find_tender"},
        "evidence": evidence,
        "tasks": [],
    }
    report = {
        "leads": leads,
        "confirmation": {"numerator": 0, "denominator": len(leads), "rate": 0.0 if leads else None, "state": "ok" if leads else "no_data"},
        "contacted_confirmation": {"numerator": 0, "denominator": 0, "rate": None, "state": "no_data"},
        "quote": {"numerator": 0, "denominator": 0, "rate": None, "state": "no_data",
                  "buckets": {"success": 0, "late_advance": 0, "only_quote": 0, "no_quote": 0, "immature": 0}},
        "counts": {
            "leads": len(leads), "matured": len(leads), "immatured": 0,
            "contacted": 0, "contacted_confirmed": 0, "confirmed": 0,
            "quote_confirmed": 0, "quote_denominator": 0, "quote_immature": 0,
            "success": 0, "late_advance": 0, "only_quote": 0, "no_quote": 0,
        },
    }
    params = {
        "observation_hours": 24,
        "quote_hours": 48,
        "pooled_from": "2026-11-01T00:00:00Z",
        "pooled_to": cutoff,
    }
    return real.Batch(
        source=src,
        cutoff=cutoff,
        data_class="operational",
        params=params,
        bundle=bundle,
        report=report,
        notices={},
        decisions=[],
    )


def _build_data(
    batches: list[real.Batch],
    *,
    batch_id: str | None = None,
    source: str | None = None,
    config_version: str | None = None,
) -> real.RealData:
    all_rows, merged, demand_sources, merged_by_key = real._dedupe_details(batches)
    rows = list(all_rows)
    if batch_id is not None:
        rows = [pair for pair in rows if pair[0].source.batch_id == batch_id]
    if source is not None:
        rows = [pair for pair in rows if pair[1]["source"] == source]
    if config_version is not None:
        rows = [pair for pair in rows if pair[1]["config_version"] == config_version]
    states = [b.state() for b in batches]
    as_of = max(b.cutoff for b in batches)
    return real.RealData(
        batches=batches,
        states=states,
        rows=rows,
        merged=merged,
        as_of=as_of,
        all_rows=all_rows,
        demand_sources=demand_sources,
        merged_by_key=merged_by_key,
    )


def _ev(source: str, ocid: str, observed_at: str, release_id: str = "rel-1", config_version: str = "v1") -> tuple:
    return (source, ocid, release_id, observed_at, observed_at, config_version, "raw", "sha", ["lot-1"])


class FrozenMetricsM8A2Test(unittest.TestCase):
    def test_single_batch_filter_options_include_duplicate_demand_unique_source_and_version(self) -> None:
        early = _make_batch(
            batch_id="b-early",
            label="Early",
            cutoff="2026-12-01T00:00:00Z",
            leads=[
                _make_lead(
                    lead_key="lead-1",
                    ocid="ocds-dup-1",
                    source="find_tender",
                    config_version="v1",
                    first_pooled_at="2026-11-20T00:00:00Z",
                ),
            ],
            evidence=[_ev("find_tender", "ocds-dup-1", "2026-11-20T00:00:00Z")],
        )
        late = _make_batch(
            batch_id="b-late",
            label="Late",
            cutoff="2026-12-05T00:00:00Z",
            leads=[
                _make_lead(
                    lead_key="lead-2",
                    ocid="ocds-dup-1",
                    source="eu_ted",
                    config_version="v2",
                    first_pooled_at="2026-12-02T00:00:00Z",
                ),
            ],
            evidence=[_ev("eu_ted", "ocds-dup-1", "2026-12-02T00:00:00Z", config_version="v2")],
        )

        # 单批查看 b-late 时，筛选项必须包含后批重复需求独有的 eu_ted 和 v2
        data_late = _build_data([early, late], batch_id="b-late")
        report_late = real.metrics_report(data_late, batch_id="b-late")
        self.assertEqual(report_late["filter_options"]["sources"], ["eu_ted", "find_tender"])
        self.assertEqual(report_late["filter_options"]["config_versions"], ["v1", "v2"])

        # 按后批独有来源+版本筛选单批报告可准确命中
        data_filtered = _build_data([early, late], batch_id="b-late", source="eu_ted", config_version="v2")
        report_filtered = real.metrics_report(
            data_filtered, batch_id="b-late", source="eu_ted", config_version="v2"
        )
        self.assertEqual(report_filtered["total"]["leads"], 1)
        self.assertEqual(report_filtered["conversion"]["leads"], 1)

    def test_filtered_cross_batch_merged_counts_only_matched_owned_demands_and_zero_when_empty(self) -> None:
        early = _make_batch(
            batch_id="b-early",
            label="Early",
            cutoff="2026-12-01T00:00:00Z",
            leads=[
                _make_lead(
                    lead_key="lead-dup",
                    ocid="ocds-dup-1",
                    source="find_tender",
                    config_version="v1",
                    first_pooled_at="2026-11-20T00:00:00Z",
                ),
                _make_lead(
                    lead_key="lead-solo",
                    ocid="ocds-solo-1",
                    source="other_src",
                    config_version="v3",
                    first_pooled_at="2026-11-21T00:00:00Z",
                ),
            ],
            evidence=[
                _ev("find_tender", "ocds-dup-1", "2026-11-20T00:00:00Z"),
                _ev("other_src", "ocds-solo-1", "2026-11-21T00:00:00Z", config_version="v3"),
            ],
        )
        late = _make_batch(
            batch_id="b-late",
            label="Late",
            cutoff="2026-12-05T00:00:00Z",
            leads=[
                _make_lead(
                    lead_key="lead-dup-late",
                    ocid="ocds-dup-1",
                    source="find_tender",
                    config_version="v1",
                    first_pooled_at="2026-12-02T00:00:00Z",
                ),
            ],
            evidence=[_ev("find_tender", "ocds-dup-1", "2026-12-02T00:00:00Z")],
        )

        # 全局无筛选：命中 2 条，跨批归并 1
        r_all = real.metrics_report(_build_data([early, late]))
        self.assertEqual(r_all["total"]["cross_batch_merged"], 1)
        self.assertEqual(r_all["conversion"]["cross_batch_merged"], 1)

        # 筛选命中发生跨批归并的归属需求：归并数为 1
        r_dup = real.metrics_report(_build_data([early, late], source="find_tender"), source="find_tender")
        self.assertEqual(r_dup["total"]["leads"], 1)
        self.assertEqual(r_dup["total"]["cross_batch_merged"], 1)
        self.assertEqual(r_dup["conversion"]["cross_batch_merged"], 1)

        # 筛选命中未发生跨批归并的需求：归并数为 0
        r_solo = real.metrics_report(_build_data([early, late], source="other_src"), source="other_src")
        self.assertEqual(r_solo["total"]["leads"], 1)
        self.assertEqual(r_solo["total"]["cross_batch_merged"], 0)
        self.assertEqual(r_solo["conversion"]["cross_batch_merged"], 0)

        # 筛选结果为空：归并数必须为 0
        r_empty = real.metrics_report(_build_data([early, late], source="missing_src"), source="missing_src")
        self.assertEqual(r_empty["total"]["leads"], 0)
        self.assertEqual(r_empty["total"]["cross_batch_merged"], 0)
        self.assertEqual(r_empty["conversion"]["cross_batch_merged"], 0)

    def test_multi_source_requires_actual_evidence_before_cutoff_not_aliases(self) -> None:
        cutoff = "2026-12-01T00:00:00Z"
        batch = _make_batch(
            batch_id="b-ev",
            label="Evidence",
            cutoff=cutoff,
            leads=[
                # 仅映射别名，无第二个来源实际证据 -> 非多来源
                _make_lead(
                    lead_key="lead-alias-only",
                    ocid="ocds-alias-1",
                    source="find_tender",
                    config_version="v1",
                    first_pooled_at="2026-11-20T00:00:00Z",
                    aliases=["eu_ted:alias-1", "uk_fts:alias-2"],
                ),
                # 第二个来源证据晚于截止时间 -> 非多来源
                _make_lead(
                    lead_key="lead-after-cutoff",
                    ocid="ocds-after-1",
                    source="find_tender",
                    config_version="v1",
                    first_pooled_at="2026-11-20T00:00:00Z",
                ),
                # 两个来源均有截止前实际证据 -> 计为多来源
                _make_lead(
                    lead_key="lead-real-multi",
                    ocid="ocds-multi-1",
                    source="find_tender",
                    config_version="v1",
                    first_pooled_at="2026-11-20T00:00:00Z",
                ),
            ],
            evidence=[
                _ev("find_tender", "ocds-alias-1", "2026-11-20T00:00:00Z"),
                _ev("find_tender", "ocds-after-1", "2026-11-20T00:00:00Z"),
                _ev("eu_ted", "ocds-after-1", "2026-12-02T00:00:00Z", release_id="rel-late"),
                _ev("find_tender", "ocds-multi-1", "2026-11-20T00:00:00Z"),
                _ev("eu_ted", "ocds-multi-1", "2026-11-25T00:00:00Z", release_id="rel-2"),
            ],
        )

        report = real.metrics_report(_build_data([batch]))
        self.assertEqual(report["conversion"]["multi_source_leads"], 1)
        self.assertEqual(len(report["source_quality"]), 1)
        self.assertEqual(report["source_quality"][0]["multi_source_leads"], 1)

        # 单批视角同样只计截止前实际证据
        report_single = real.metrics_report(_build_data([batch], batch_id="b-ev"), batch_id="b-ev")
        self.assertEqual(report_single["conversion"]["multi_source_leads"], 1)
        self.assertEqual(report_single["source_quality"][0]["multi_source_leads"], 1)

    def test_single_batch_as_of_uses_that_batch_cutoff(self) -> None:
        early = _make_batch(
            batch_id="b-early",
            label="Early",
            cutoff="2026-12-01T00:00:00Z",
            leads=[
                _make_lead(
                    lead_key="lead-1",
                    ocid="ocds-1",
                    source="find_tender",
                    config_version="v1",
                    first_pooled_at="2026-11-20T00:00:00Z",
                ),
            ],
            evidence=[_ev("find_tender", "ocds-1", "2026-11-20T00:00:00Z")],
        )
        late = _make_batch(
            batch_id="b-late",
            label="Late",
            cutoff="2026-12-05T00:00:00Z",
            leads=[
                _make_lead(
                    lead_key="lead-2",
                    ocid="ocds-2",
                    source="eu_ted",
                    config_version="v2",
                    first_pooled_at="2026-12-02T00:00:00Z",
                ),
            ],
            evidence=[_ev("eu_ted", "ocds-2", "2026-12-02T00:00:00Z", config_version="v2")],
        )

        # 全局报告使用最大截止时间
        r_all = real.metrics_report(_build_data([early, late]))
        self.assertEqual(r_all["as_of"], "2026-12-05T00:00:00Z")

        # 单批报告必须使用该单批自己的截止时间
        r_early = real.metrics_report(_build_data([early, late], batch_id="b-early"), batch_id="b-early")
        self.assertEqual(r_early["as_of"], "2026-12-01T00:00:00Z")

        r_late = real.metrics_report(_build_data([early, late], batch_id="b-late"), batch_id="b-late")
        self.assertEqual(r_late["as_of"], "2026-12-05T00:00:00Z")


if __name__ == "__main__":
    unittest.main()
