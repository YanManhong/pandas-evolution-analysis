import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compare_results import compare_model, compare_summary, compare_table, verify_backtest_metrics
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


class BacktestMetricChecks(unittest.TestCase):
    def setUp(self):
        model = dict(target="commit_count", family="naive", model="naive", selected_model="True")

        def row(horizon, actual, prediction, raw, lower, upper):
            return dict(
                model,
                horizon=horizon,
                actual=actual,
                prediction=prediction,
                raw_prediction=raw,
                reference_lower=lower,
                reference_upper=upper,
            )

        def score(horizon, n, mae, rmse, mape, zeros, coverage, negatives):
            return dict(
                model,
                horizon=horizon,
                n=n,
                mae=mae,
                rmse=rmse,
                mape_percent=mape,
                zero_actual_count=zeros,
                reference_band_coverage=coverage,
                negative_raw_predictions=negatives,
            )

        # 包含一次恰好命中上界、一次负预测截断和一个零实际值。
        self.points = [
            row("1", "10", "8", "8", "6", "10"),
            row("2", "4", "0", "-1", "0", "3"),
            row("3", "0", "0", "0", "0", "1"),
        ]
        self.metrics = [
            score("0", "3", "2", str((20 / 3) ** 0.5), "", "1", str(2 / 3), "1"),
            score("1", "1", "2", "2", "20", "0", "1", "0"),
            score("2", "1", "4", "4", "100", "0", "0", "1"),
            score("3", "1", "0", "0", "", "1", "1", "0"),
        ]

    def test_pooled_and_per_horizon_are_independent_of_order(self):
        verify_backtest_metrics(self.points[::-1], self.metrics[::-1])

    def test_wrong_pooled_metrics_are_detected_by_name(self):
        for field, wrong in {
            "n": "4",
            "mae": "2.0005",
            "rmse": "2",
            "mape_percent": "0",
            "zero_actual_count": "0",
            "reference_band_coverage": "1",
            "negative_raw_predictions": "0",
        }.items():
            changed = dict(self.metrics[0], **{field: wrong})
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                verify_backtest_metrics(self.points, [changed, *self.metrics[1:]])

    def test_detects_wrong_per_horizon_percentage_with_correct_pool(self):
        self.metrics[1]["mape_percent"] = "0.2"
        with self.assertRaisesRegex(ValueError, "mape_percent"):
            verify_backtest_metrics(self.points, self.metrics)

    def test_missing_duplicate_or_mislabelled_summary(self):
        wrong = dict(self.metrics[0], model="ses")
        for rows in (self.metrics[1:], self.metrics * 2, [wrong, *self.metrics[1:]]):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, "回测汇总"):
                verify_backtest_metrics(self.points, rows)

    def test_invalid_point_is_rejected_before_scoring(self):
        for change in (
            {"horizon": "0"},
            {"actual": "nan"},
            {"raw_prediction": "6"},
            {"reference_upper": "5"},
            {"reference_lower": "-1"},
        ):
            changed = dict(self.points[0], **change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify_backtest_metrics([changed, *self.points[1:]], self.metrics)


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
