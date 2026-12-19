"""Forecast diagnostics with equal-month comparisons and post-hoc sensitivity checks."""

from collections import defaultdict
from datetime import date
import math
from statistics import mean
from validate_raw_data import read_table, write_table, unique_index

LABELS = {"commit_count": "提交量", "issue_created": "新增纯 Issue"}
FAMILIES = {"naive": "沿用上月", "moving_average": "移动平均", "ses": "指数平滑", "arima": "ARIMA"}


def month_index(value):
    d = date.fromisoformat(value + "-01")
    return d.year * 12 + d.month


def errors(rows):
    if not rows:
        return dict(n=0, mae=None, rmse=None, bias=None)
    e = [r["error"] for r in rows]
    return dict(
        n=len(e), mae=mean(map(abs, e)), rmse=math.sqrt(mean(x * x for x in e)), bias=mean(e)
    )


def score_rows(predictions, monthly):
    seen = set()
    observations = unique_index(monthly, "month")
    records = []
    for r in predictions:
        target, month, train, h = (
            r["target"],
            r["forecast_month"],
            r["train_end"],
            int(r["horizon"]),
        )
        key = (target, r["family"], month, h)
        if key in seen or h not in (1, 2, 3) or month_index(month) - month_index(train) != h:
            raise ValueError("重复、时间穿越或步长不符的预测记录。")
        seen.add(key)
        actual, predicted = float(r["actual"]), float(r["prediction"])
        if not math.isfinite(predicted) or actual != int(observations[month][target]):
            raise ValueError("预测非有限数或实际值与独立月表不符。")
        records.append(
            dict(
                target=target,
                model=r["model"],
                family=r["family"],
                train_end=train,
                month=month,
                horizon=h,
                actual=actual,
                prediction=predicted,
                error=predicted - actual,
                abs_error=abs(predicted - actual),
                selected=r["selected_model"] == "True",
                releases=int(observations[month]["release_count"]),
                prs=int(observations[month]["pr_created"]),
            )
        )
    return records


def diagnostics(rows):
    horizons = {h: {r["month"] for r in rows if r["horizon"] == h} for h in (1, 2, 3)}
    common = set.intersection(*horizons.values())
    if not common:
        raise ValueError("没有共同目标月。")
    result = {"common_months": sorted(common), "pooled": errors(rows), "horizons": []}
    for h in horizons:
        sub = [r for r in rows if r["horizon"] == h]
        result["horizons"].append(
            dict(
                horizon=h,
                **errors(sub),
                matched_mae=errors([r for r in sub if r["month"] in common])["mae"],
            )
        )
    # Months receive equal weight regardless of how many overlapping predictions cover each one.
    by_month = defaultdict(list)
    for r in rows:
        by_month[r["month"]].append(r)
    months = []
    for month, group in sorted(by_month.items()):
        months.append(
            dict(
                month=month,
                actual=group[0]["actual"],
                releases=group[0]["releases"],
                prs=group[0]["prs"],
                **errors(group),
            )
        )
    result["months"] = months
    result["by_release"] = []
    for state in (True, False):
        sub = [m["mae"] for m in months if (m["releases"] > 0) == state]
        result["by_release"].append(
            dict(release_month=state, months=len(sub), mean_month_mae=mean(sub) if sub else None)
        )
    result["largest"] = max(rows, key=lambda r: r["abs_error"])
    return result


def omit_each_month(rows):
    """Score saved out-of-sample predictions without refitting or altering model choice."""
    results = []
    for omit in sorted({r["month"] for r in rows}):
        scores = {}
        for family in FAMILIES:
            kept = [r for r in rows if r["month"] != omit and r["family"] == family]
            scores[family] = errors(kept)["rmse"]
        best = min(scores.values())
        leaders = [
            f for f, score in scores.items() if math.isclose(score, best, abs_tol=1e-10, rel_tol=0)
        ]
        results.append(
            dict(
                omitted_month=omit,
                remaining_pairs_per_model=len(kept),
                winners="|".join(leaders),
                **scores,
            )
        )
    return results


def analyze(out):
    import matplotlib.pyplot as plt
    import numpy as np

    dest = out / "diagnostics"
    dest.mkdir()
    rows = score_rows(
        read_table(out / "results/forecast/test_predictions.csv"),
        read_table(out / "data/analysis/monthly_metrics.csv"),
    )
    write_table(dest / "errors.csv", rows)
    details = {}
    performance = []
    for k in LABELS:
        selected = [r for r in rows if r["target"] == k and r["selected"]]
        if len(selected) != 30 or len({r["model"] for r in selected}) != 1:
            raise ValueError("缺少预选模型回测或混用多个模型。")
        d = diagnostics(selected)
        details[k] = d
        for family in FAMILIES:
            subset = [r for r in rows if r["target"] == k and r["family"] == family]
            if {(v["month"], v["horizon"]) for v in subset} != {
                (v["month"], v["horizon"]) for v in selected
            }:
                raise ValueError("不同模型的目标月和步长不一致。")
            metric = errors(subset)
            peak = [r for r in subset if r["month"] in ("2026-09", "2026-10")]
            rest = [r for r in subset if r not in peak]
            share = sum(v["error"] ** 2 for v in peak) / sum(v["error"] ** 2 for v in subset)
            performance.append(
                dict(
                    target=k,
                    family=family,
                    **metric,
                    peak_pairs=len(peak),
                    peak_sse_share=share,
                    remaining_rmse=errors(rest)["rmse"],
                )
            )
        d["models"] = [r for r in performance if r["target"] == k]
        d["chosen"] = selected[0]["model"]
        d["family"] = selected[0]["family"]
        d["omit_each_month"] = omit_each_month([r for r in rows if r["target"] == k])
    write_table(dest / "model_sensitivity.csv", performance)
    for key in ("horizons", "months", "by_release", "omit_each_month"):
        write_table(
            dest / (key + ".csv"), [dict(target=k, **r) for k, d in details.items() for r in d[key]]
        )
    fig, axs = plt.subplots(2, 1, figsize=(12, 6.4), layout="constrained")
    for ax, (k, label) in zip(axs, LABELS.items()):
        sub = [r for r in rows if r["target"] == k and r["selected"]]
        months = sorted({r["month"] for r in sub})
        Z = np.full((3, len(months)), np.nan)
        for r in sub:
            Z[r["horizon"] - 1, months.index(r["month"])] = r["error"]
        lim = np.nanmax(np.abs(Z)) or 1
        cmap = plt.get_cmap("RdBu_r").copy()
        cmap.set_bad("#eef2f4")
        ax.imshow(Z, aspect="auto", cmap=cmap, vmin=-lim, vmax=lim)
        ax.set_xticks(range(len(months)), [m[2:].replace("-", "/") for m in months])
        ax.set_yticks(range(3), ["提前 1 个月", "提前 2 个月", "提前 3 个月"])
        model = details[k]["chosen"]
        title = (
            "ARIMA(" + ", ".join(model.split("_")[1:]) + ")"
            if model.startswith("arima_")
            else model
        )
        ax.set_title(label + " ｜ " + title, loc="left", pad=9)
        for (i, j), x in np.ndenumerate(Z):
            if np.isfinite(x):
                ax.text(
                    j,
                    i,
                    f"{x:+.1f}",
                    ha="center",
                    va="center",
                    fontsize=9,
                    color="white" if abs(x) > 0.53 * lim else "#192e40",
                )
        for s in ax.spines.values():
            s.set_visible(False)
        ax.tick_params(length=0, pad=6)
    fig.suptitle("各目标月的预测偏差     蓝色为低估，红色为高估，灰色为未覆盖", fontsize=15)
    for ext in ("png", "svg"):
        fig.savefig(dest / ("errors_by_month." + ext), dpi=170)
    plt.close(fig)
    return details
