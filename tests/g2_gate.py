"""Run the G2 business baseline and targeted regressions without operational data."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
# Pin methods so that removing or renaming a required test cannot silently reduce coverage.
CHECKS = (
    "tests.test_metrics.AcceptanceSample.test_sample_numbers",
    "tests.test_metrics.AcceptanceSample.test_sample_detail_explains_every_bucket",
    "tests.test_metrics.AcceptanceSample.test_snapshot_recomputes_after_data_files_and_config_change",
    "tests.test_metrics.AcceptanceSample.test_unmatured_leaves_zero_denominators",
    "tests.test_metrics.Boundaries.test_legacy_eight_column_snapshot_recomputes_unchanged",
    "tests.test_metrics.Boundaries.test_cross_source_keys_merge_explicitly_and_attribute_stably",
    "tests.test_metrics.EdgeInputs.test_no_data_reports_zero_denominators",
    "tests.test_metrics.PureChainRules.test_chains_do_not_borrow_across_tasks",
    "tests.test_metrics.CreatorPath.test_b_numbers_and_fan_interest_is_neither_contact_nor_confirmation",
    "tests.test_demand_evidence.SampleTests.test_v1_sample_is_two_of_five",
    "tests.test_demand_evidence.SampleTests.test_manifest_stays_outbound_only_and_leaves_evidence_alone",
    "tests.test_demand_evidence.BoundaryTests.test_many_confirmations_quotes_and_advances_count_the_lead_once",
    "tests.test_demand_outbound.OutboundTest.test_append_idempotence_and_as_of",
    "tests.test_demand_outbound.OutboundTest.test_late_confirmation_and_late_recording_are_different",
    "tests.test_demand_outbound.OutboundTest.test_conflicts_and_invalid_input_roll_back",
    "tests.test_demand_reposts.RepostTests.test_cross_batch_replay_undo_and_reimport",
    "tests.test_demand_reposts.RepostTests.test_link_does_not_let_advance_borrow_quote_or_reset_deadline",
    "tests.test_webfollow_merge_deadline.MergeDeadlineTest.test_merged_at_boundary",
    "tests.test_webfollow_merge_deadline.MergeDeadlineTest.test_merged_late",
    "api.tests.test_demand_links.DemandLinksTest.test_mutual_navigation_and_historical_note",
    "api.tests.test_demand_links.DemandLinksTest.test_simulated_cannot_claim_operational",
    "api.tests.test_demand_links.DemandLinksTest.test_multilot_is_ambiguous",
    "api.tests.test_demand_links.DemandLinksTest.test_old_year_only_key_and_reimport",
    "api.tests.test_opportunity_merge.MergeReferenceTest.test_pre_merge_actions_tasks_and_same_named_keys_stay_separate",
    "api.tests.test_opportunity_creator_links.CreatorLinksTest.test_existing_operator_task_and_notes_keep_their_original_keys",
    "api.tests.test_opportunity_creator_links.CreatorLinksTest.test_closed_operator_task_cannot_be_reopened_by_forward",
)


def baseline():
    with tempfile.TemporaryDirectory() as directory:
        out = Path(directory) / "results"
        proc = subprocess.run([sys.executable, "tests/g2_baseline/recompute.py", "--out", str(out)])
        try:
            report = json.loads((out / "report.json").read_text(encoding="utf-8"))
            rows = [c for s in report["scenarios"] for c in s["cases"]]
            cases = {c["id"]: c["verdict"] for c in rows}
            passed = sum(v == "match" for v in cases.values())
            ok = (proc.returncode == 0 and report["format"] == "pigsy-scout-g2-report/2"
                  and report["summary"] == {"cases": 38, "match": 38, "diff": 0, "error": 0}
                  and report["external_attempts"] == 0 and not report["harness_failures"]
                  and len(rows) == len(cases) == passed == 38)
            return {"ok": ok, "passed": passed, "cases": cases,
                    "samples_sha256": report["samples_sha256"], "failures": report["harness_failures"]}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return {"ok": False, "passed": 0, "error": str(exc)}


class Results(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.passed = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.append(test.id())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="write JSON to a new file")
    args = parser.parse_args()
    path = args.report.absolute() if args.report else None
    if path and path.exists():
        parser.error("report file already exists")
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    from tests import offline_guard

    if not offline_guard.install():
        parser.error("external network bypass must be disabled")
    base = baseline()
    suite = unittest.TestLoader().loadTestsFromNames(CHECKS)
    result = unittest.TextTestRunner(resultclass=Results).run(suite)
    ok = (base["ok"] and not offline_guard.attempts and result.wasSuccessful()
          and not result.skipped and not result.expectedFailures
          and len(CHECKS) == len(set(CHECKS)) == 26 and sorted(result.passed) == sorted(CHECKS))
    output = {
        "format": "pigsy-scout-g2-gate/2", "ok": ok, "baseline": base,
        "targeted": {"passed": result.passed, "not_passed": sorted(set(CHECKS) - set(result.passed)),
                     "skipped": len(result.skipped), "network_attempts": len(offline_guard.attempts)},
    }
    if path:
        with path.open("x", encoding="utf-8") as f:
            json.dump(output, f, indent=2, ensure_ascii=False)
    print(f"G2 {'PASS' if ok else 'FAIL'} | baseline {base['passed']}/38 | "
          f"targeted {len(result.passed)}/{len(CHECKS)} | skipped {len(result.skipped)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
