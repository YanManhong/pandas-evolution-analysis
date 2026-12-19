"""Semantic comparisons. Historical IDs are strings. Only model outputs get a tolerance."""

import json
import math
from collections import Counter, defaultdict
from decimal import ROUND_HALF_UP, Decimal
from statistics import fmean
from typing import NamedTuple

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


class _BacktestPoint(NamedTuple):
    actual: float
    prediction: float
    raw_prediction: float
    reference_lower: float
    reference_upper: float


def _backtest_scores(rows):
    """按 v5 口径从预测明细计算指标，不调用模型的评分函数。"""
    absolute = [abs(r.prediction - r.actual) for r in rows]
    zeros = sum(r.actual == 0 for r in rows)
    covered = sum(r.reference_lower <= r.actual <= r.reference_upper for r in rows)
    mape = None if zeros else 100 * fmean(err / r.actual for err, r in zip(absolute, rows))
    return {
        "n": len(rows),
        "mae": fmean(absolute),
        "rmse": math.sqrt(fmean(err * err for err in absolute)),
        "mape_percent": mape,
        "zero_actual_count": zeros,
        "reference_band_coverage": covered / len(rows),
        "negative_raw_predictions": sum(r.raw_prediction < 0 for r in rows),
    }


def verify_backtest_metrics(predictions, metrics):
    """核对各步长及合并回测。合并时按每条预测计权，不能平均各步长的 RMSE。"""

    def model_key(row):
        return row["target"], row["family"], row["model"], row["selected_model"]

    groups = defaultdict(list)
    for row in predictions:
        key = model_key(row)
        horizon = row["horizon"]
        if horizon not in ("1", "2", "3"):
            raise ValueError(f"回测步长无效 {key} / {horizon}")
        point = _BacktestPoint(*(float(row[field]) for field in _BacktestPoint._fields))
        if not all(map(math.isfinite, point)) or point.actual < 0:
            raise ValueError(f"回测数值无效 {key} / {horizon}")
        if not 0 <= point.reference_lower <= point.prediction <= point.reference_upper:
            raise ValueError(f"参考区间无效 {key} / {horizon}")
        if point.prediction != max(0.0, point.raw_prediction):
            raise ValueError(f"非负截断结果不符 {key} / {horizon}")
        groups[key, horizon].append(point)
        groups[key, "0"].append(point)

    if not groups:
        raise ValueError("缺少回测明细")
    for row in metrics:
        key = model_key(row), row["horizon"]
        group = groups.pop(key, None)
        if not group:
            raise ValueError(f"回测汇总重复或没有对应明细 {key}")
        for name, expected in _backtest_scores(group).items():
            value = row[name]
            if expected is None:
                matches = value == ""
            elif isinstance(expected, int):
                matches = value == str(expected)
            else:
                # 同一次运行的明细与汇总只允许浮点舍入差，跨环境对比仍沿用 0.001。
                matches = value != "" and math.isclose(
                    float(value), expected, rel_tol=1e-10, abs_tol=1e-10
                )
            if not matches:
                raise ValueError(
                    f"回测指标不符 {key} / {name}，汇总值 {value!r}，明细重算 {expected}"
                )
    if groups:
        raise ValueError(f"缺少回测汇总 {next(iter(groups))}")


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
    for label, folder in (("v5 原表", base), ("本次复算", run)):
        directory = folder / "results/forecast"
        try:
            verify_backtest_metrics(
                read_table(directory / "test_predictions.csv"),
                read_table(directory / "test_metrics.csv"),
            )
        except ValueError as exc:
            raise ValueError(f"{label} / {exc}") from exc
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
