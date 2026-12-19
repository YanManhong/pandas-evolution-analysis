"""Semantic comparisons. Historical IDs are strings. Only model outputs get a tolerance."""

import json
import math
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal

from validate_raw_data import digest, read_table

METRICS = {
    "mae",
    "rmse",
    "mape_percent",
    "reference_band_coverage",
    "prediction",
    "raw_prediction",
    "reference_lower",
    "reference_upper",
}
IGNORE = {"parameters", "warnings", "error"}  # solver diagnostics, not measured outputs
KEYS = {
    "validation_candidates": ("target", "model"),
    "validation_predictions": ("target", "model", "train_end", "horizon"),
    "test_predictions": ("target", "model", "train_end", "horizon"),
    "test_metrics": ("target", "model", "horizon"),
    "future_all_models": ("target", "model", "month"),
    "future_selected": ("target", "model", "month"),
}


def compare_table(old, new):
    a, b = read_table(old), read_table(new)

    def bag(rows):
        return Counter(tuple(sorted(r.items())) for r in rows)

    left, right = bag(a), bag(b)
    return dict(
        name=old.name,
        reference=len(a),
        reproduced=len(b),
        same_bytes=digest(old) == digest(new),
        same_order=a == b,
        removed=sum((left - right).values()),
        added=sum((right - left).values()),
        equal=left == right,
    )


def compare_summary(a, b):
    if isinstance(a, dict):
        return (
            isinstance(b, dict)
            and a.keys() == b.keys()
            and all(compare_summary(v, b[k]) for k, v in a.items())
        )
    if isinstance(a, list):
        return (
            isinstance(b, list)
            and len(a) == len(b)
            and all(compare_summary(i, j) for i, j in zip(a, b))
        )
    if isinstance(a, float):
        return isinstance(b, (float, int)) and math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-10)
    return a == b


def compare_model(old, new):
    keys = KEYS[old.stem]

    def index(path):
        rows = read_table(path)
        indexed = {tuple(r[k] for k in keys): r for r in rows}
        if len(indexed) != len(rows) or not rows:
            raise ValueError("回测记录为空或重复 " + path.name)
        return indexed

    a, b = index(old), index(new)
    unmatched = len(a.keys() ^ b.keys())
    mismatch, rounding, diagnostics = 0, 0, 0
    deltas = {}
    changed = []
    categorical = 0
    for k in sorted(a.keys() & b.keys()):
        x, y = a[k], b[k]
        if set(x) != set(y):
            raise ValueError("列名不同 " + old.name)
        for name, v in x.items():
            other = y[name]
            if name in IGNORE:
                diagnostics += int(v != other)
            elif name in METRICS and v and other:
                err = abs(float(v) - float(other))
                if not math.isfinite(err):
                    raise ValueError("模型结果含无效数值")
                deltas[name] = max(deltas.get(name, 0), err)
                mismatch += int(err > 0.001)
                if err > 0.001:
                    changed.append(
                        dict(
                            key=list(k),
                            column=name,
                            reference=float(v),
                            reproduced=float(other),
                            delta=err,
                        )
                    )
                rounding += int(
                    Decimal(v).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
                    != Decimal(other).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
                )
            else:
                mismatch += int(other != v)
                categorical += int(other != v)
    return dict(
        name=old.name,
        reference=len(a),
        reproduced=len(b),
        unmatched_keys=unmatched,
        cells_outside_tolerance=mismatch,
        categorical_changes=categorical,
        exceptions=changed,
        two_decimal_differences=rounding,
        diagnostic_cells_changed=diagnostics,
        max_abs_difference=deltas,
        equal=not (unmatched or mismatch),
    )


def audit(base, run, processed):
    def compare_dir(a, b):
        return [compare_table(p, b / p.name) for p in sorted(a.glob("*.csv"))]

    analysis = compare_dir(base / "data/analysis", run / "data/analysis")
    clean = compare_dir(processed, run / "data/processed")

    def summary(folder):
        return json.loads((folder / "results/reports/analysis_summary.json").read_text())

    forecasts = [
        compare_model(
            base / "results/forecast" / (stem + ".csv"), run / "results/forecast" / (stem + ".csv")
        )
        for stem in KEYS
    ]
    same = compare_summary(summary(base), summary(run))
    selected = {
        (r["target"], r["model"])
        for r in read_table(base / "results/forecast/validation_candidates.csv")
        if r["selected_configuration"] == "True"
    }
    validation = next(r for r in forecasts if r["name"] == "validation_predictions.csv")
    for change in validation["exceptions"]:
        change["selected_configuration"] = tuple(change["key"][:2]) in selected
    primary = (
        same
        and not validation["unmatched_keys"]
        and not validation["categorical_changes"]
        and not any(x["selected_configuration"] for x in validation["exceptions"])
        and all(
            r["equal"]
            for r in analysis + clean + forecasts
            if r["name"] != "validation_predictions.csv"
        )
    )
    return dict(
        analysis=analysis,
        processed=clean,
        forecast=forecasts,
        summary_equal=same,
        primary_equal=primary,
        all_equal=same and all(r["equal"] for r in analysis + clean + forecasts),
    )
