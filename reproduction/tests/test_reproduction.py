import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compare_results import compare_model, compare_summary, compare_table
from error_analysis import FAMILIES, diagnostics, errors, omit_each_month, score_rows
from validate_raw_data import (
    check_metadata,
    digest,
    fingerprint,
    sample_check,
    unique_index,
    write_table,
)


class FileChecks(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name)
        self.old = self.folder / "test_predictions.csv"
        self.new = self.folder / "new.csv"

    def test_snapshot_rejects_same_length_substitution(self):
        self.old.write_bytes(b"abc")
        check = {"inputs": {self.old.name: {"sha256": digest(self.old), "bytes": 3}}}
        (self.folder / "contributors.jsonl").write_text("{}\n")
        self.assertTrue(fingerprint(self.folder, check, True)[self.old.name]["matches"])
        self.old.write_bytes(b"abd")
        with self.assertRaises(ValueError):
            fingerprint(self.folder, check, True)

    def test_snapshot_missing_is_not_pass(self):
        check = {"inputs": {"metadata.json": {"sha256": "none", "bytes": 0}}}
        with self.assertRaises(ValueError):
            fingerprint(self.folder, check, True)

    def test_pr_snapshot_ignores_later_merge_but_detects_in_window_mismatch(self):
        row = dict(number=3, created_at="2026-11-15T00:00:00Z", merged_at="2026-12-01T00:00:00Z")
        (self.folder / "pulls_p6.jsonl").write_text(json.dumps(row))
        original = dict(pr_number=3, created_at=row["created_at"], merged_at=None)
        result = sample_check(self.folder, {"pulls": [original]})
        self.assertEqual(result["pulls_p6"]["matching"], 1)
        original["merged_at"] = "2026-11-30T00:00:00Z"
        result = sample_check(self.folder, {"pulls": [original]})
        self.assertEqual(result["pulls_p6"]["differing_pr_numbers"], [3])

    def test_wrong_repo(self):
        (self.folder / "metadata.json").write_text(
            json.dumps(dict(repo="other", start="2023", end="2026"))
        )
        with self.assertRaisesRegex(ValueError, "UTC"):
            check_metadata(self.folder)

    def test_reordered_ok_but_lost_duplicate_not_ok(self):
        a = [{"id": 1}, {"id": 1}, {"id": 2}]
        write_table(self.old, a)
        write_table(self.new, a[::-1])
        result = compare_table(self.old, self.new)
        self.assertTrue(result["equal"])
        self.assertFalse(result["same_order"])
        write_table(self.new, a[1:])
        self.assertFalse(compare_table(self.old, self.new)["equal"])

    def test_model_numeric_and_identity_differences(self):
        a = dict(
            target="x",
            model="ses",
            train_end="2026-01",
            horizon=1,
            prediction=12.0,
            selected_model=True,
        )
        write_table(self.old, [a])
        for change, expected in [
            ({"prediction": 12.0001}, True),
            ({"prediction": 12.003}, False),
            ({"model": "naive"}, False),
            ({"selected_model": False}, False),
        ]:
            write_table(self.new, [dict(a, **change)])
            self.assertEqual(compare_model(self.old, self.new)["equal"], expected)

    def test_duplicate_prediction_error(self):
        a = dict(target="x", model="ma", train_end="2026-01", horizon=1, prediction=20)
        write_table(self.old, [a, a])
        with self.assertRaises(ValueError):
            compare_model(self.old, self.new)

    def test_nonfinite_error(self):
        a = dict(target="x", model="ma", train_end="2026-01", horizon=1, prediction=20)
        write_table(self.old, [a])
        write_table(self.new, [dict(a, prediction="nan")])
        with self.assertRaises(ValueError):
            compare_model(self.old, self.new)

    def test_summary_missing_field_and_floating_roundoff(self):
        a = {"r": [0.503, 0.1], "n": 47}
        self.assertTrue(compare_summary(a, dict(a, r=[0.503 + 1e-14, 0.1])))
        self.assertFalse(compare_summary(a, {"r": a["r"]}))


class ForecastChecks(unittest.TestCase):
    def setUp(self):
        self.table = [dict(month="2026-01", x=10, release_count=0, pr_created=2)]
        self.row = dict(
            target="x",
            family="naive",
            model="naive",
            train_end="2025-12",
            forecast_month="2026-01",
            actual=10,
            prediction=8,
            selected_model="True",
            horizon=1,
        )

    def test_month_deletion_omits_overlapping_horizons_and_keeps_ties(self):
        rows = [dict(family=f, month="2026-01", error=1) for f in FAMILIES]
        rows.extend(
            dict(family=f, month="2026-02", error=0 if f == "ses" else 2)
            for f in FAMILIES
            for _ in range(3)
        )
        a, b = omit_each_month(rows)
        self.assertEqual(a["winners"], "ses")
        self.assertEqual(b["remaining_pairs_per_model"], 1)
        self.assertEqual(set(b["winners"].split("|")), set(FAMILIES))

    def test_year_transition_and_sign(self):
        self.assertEqual(score_rows([self.row], self.table)[0]["error"], -2)

    def test_false_horizon(self):
        with self.assertRaises(ValueError):
            score_rows([dict(self.row, horizon=2)], self.table)

    def test_false_actual(self):
        with self.assertRaises(ValueError):
            score_rows([dict(self.row, actual=9)], self.table)

    def test_duplicate_prediction(self):
        with self.assertRaises(ValueError):
            score_rows([self.row, self.row], self.table)

    def test_matched_horizons_and_equal_month_weight(self):
        rows = [
            dict(month="2026-05", horizon=h, actual=12, error=3, abs_error=3, releases=1, prs=1)
            for h in [1, 2, 3]
        ]
        rows.append(dict(rows[0], month="2026-06", error=-9, abs_error=9))
        d = diagnostics(rows)
        self.assertEqual(d["common_months"], ["2026-05"])
        self.assertEqual(d["horizons"][0]["matched_mae"], 3)
        self.assertEqual(d["by_release"][0]["mean_month_mae"], 6)
        self.assertIsNone(d["by_release"][1]["mean_month_mae"])
        self.assertEqual(d["pooled"]["mae"], 4.5)

    def test_reverse_direction_errors_do_not_cancel_mae(self):
        d = errors([{"error": -3}, {"error": 3}])
        self.assertEqual((d["bias"], d["mae"], d["rmse"]), (0, 3, 3))

    def test_duplicate_monthly_keys(self):
        with self.assertRaises(ValueError):
            unique_index(self.table * 2, "month")
