"""CSV 数据管线的独立质量检查和月度事件计数；不生成预测或重建历史快照。"""
from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


def _dt(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("时间必须包含时区。")
    return result.astimezone(timezone.utc)


def _read(data_dir: Path, name: str) -> list[dict]:
    with (data_dir / "processed" / f"{name}.csv").open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def build_monthly_metrics(data_dir: Path, start: str, end: str) -> int:
    """只计数发生在区间内的创建/发布事件，空月份补零；缺文件时报错。"""
    start_dt, end_dt = _dt(start), _dt(end)
    if start_dt >= end_dt:
        raise ValueError("start 必须早于 end。")
    sources = {name: _read(data_dir, name) for name in ("commits", "issues", "pull_requests", "releases")}
    specs = (("commits", "date", "commits"), ("issues", "created_at", "issues_opened"),
             ("pull_requests", "created_at", "prs_opened"), ("releases", "published_at", "releases"))
    counters = {metric: Counter() for _, _, metric in specs}
    for name, date_field, metric in specs:
        for row in sources[name]:
            if name == "issues" and row["is_pull_request"].lower() == "true":
                continue
            event_time = _dt(row[date_field])
            if start_dt <= event_time < end_dt:
                counters[metric][event_time.strftime("%Y-%m")] += 1
    rows = []
    month = start_dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    while month < end_dt:
        next_month = month.replace(year=month.year + 1, month=1) if month.month == 12 else month.replace(month=month.month + 1)
        label = month.strftime("%Y-%m")
        rows.append({"month": label, "period_start": max(month, start_dt).isoformat(),
                     "period_end_exclusive": min(next_month, end_dt).isoformat(),
                     "is_complete_month": start_dt <= month and next_month <= end_dt,
                     **{metric: counter[label] for metric, counter in counters.items()}})
        month = next_month
    path = data_dir / "processed" / "monthly_metrics.csv"
    fields = ["month", "period_start", "period_end_exclusive", "is_complete_month", *counters]
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def write_quality_report(data_dir: Path, start: str, end: str) -> dict:
    """对保存后的 CSV 独立核对，不把字段未采集解释为数值零。"""
    start_dt, end_dt = _dt(start), _dt(end)
    tables = {name: _read(data_dir, name) for name in
              ("commits", "issues", "pull_requests", "releases", "contributors")}
    keys = {"commits": "sha", "issues": "issue_number", "pull_requests": "pr_number",
            "releases": "tag_name", "contributors": "contributor_key"}
    duplicate_counts, missing_keys, outside_range = {}, {}, {}
    for name, key in keys.items():
        values = [row.get(key, "") for row in tables[name]]
        duplicate_counts[name] = sum(count - 1 for value, count in Counter(values).items() if value and count > 1)
        missing_keys[name] = sum(not value for value in values)
        if name != "contributors":
            field = "date" if name == "commits" else "published_at" if name == "releases" else "created_at"
            outside_range[name] = sum(not row.get(field) or not (start_dt <= _dt(row[field]) < end_dt)
                                      for row in tables[name])
    issue_pr = {row["issue_number"] for row in tables["issues"] if row["is_pull_request"].lower() == "true"}
    prs = {row["pr_number"] for row in tables["pull_requests"]}
    monthly = _read(data_dir, "monthly_metrics")
    metrics = ("commits", "issues_opened", "prs_opened", "releases")
    expected = {"commits": len(tables["commits"]),
                "issues_opened": sum(row["is_pull_request"].lower() == "false" for row in tables["issues"]),
                "prs_opened": len(tables["pull_requests"]), "releases": len(tables["releases"])}
    totals = {metric: sum(int(row[metric]) for row in monthly) for metric in metrics}
    allowed = {"month", "period_start", "period_end_exclusive", "is_complete_month", *metrics}
    review_missing = sum(not row["review_comments"] for row in tables["pull_requests"])
    checks = {
        "unique_primary_keys": not any(duplicate_counts.values()),
        "nonempty_primary_keys": not any(missing_keys.values()),
        "dates_in_range": not any(outside_range.values()),
        "issue_pr_consistent": issue_pr == prs,
        "monthly_totals_match": totals == expected,
        "monthly_excludes_snapshot_fields": all(set(row) == allowed for row in monthly),
        "review_missing_is_explicit": all(
            (not row["review_comments"] and row.get("review_comments_status") == "not_collected")
            or (bool(row["review_comments"]) and row.get("review_comments_status") == "collected_snapshot")
            for row in tables["pull_requests"]),
        "contributors_are_marked_as_snapshot": all(
            row.get("scope") == "repository_lifetime_snapshot" for row in tables["contributors"]),
    }
    report = {
        "checked_at": datetime.now(timezone.utc).isoformat(), "start": start, "end_exclusive": end,
        "status": "passed_with_limitations" if all(checks.values()) else "failed", "checks": checks,
        "rows": {name: len(rows) for name, rows in tables.items()},
        "duplicate_keys": duplicate_counts, "missing_keys": missing_keys, "dates_outside_range": outside_range,
        "cross_table": {"pure_issues": expected["issues_opened"], "issue_pr_count": len(issue_pr),
                        "pulls_count": len(prs), "pulls_missing_from_issues": sorted(prs - issue_pr, key=int),
                        "issue_pr_missing_from_pulls": sorted(issue_pr - prs, key=int)},
        "review_comments": {"not_collected": review_missing,
                            "collected_snapshot": len(tables["pull_requests"]) - review_missing,
                            "use_in_forecast": False},
        "contributors": {"identities": len(tables["contributors"]),
                         "anonymous_email_identities": sum(row.get("type") == "Anonymous" for row in tables["contributors"]),
                         "scope": "repository_lifetime_snapshot", "use_as_historical_monthly_count": False},
        "snapshot_fields": {
            "issues_closed_after_cutoff": sum(bool(row.get("closed_at")) and _dt(row["closed_at"]) >= end_dt for row in tables["issues"]),
            "pulls_closed_after_cutoff": sum(bool(row.get("closed_at")) and _dt(row["closed_at"]) >= end_dt for row in tables["pull_requests"]),
            "excluded_from_monthly": ["state", "comments", "review_comments", "closed_at", "merged_at", "contributors", "stars", "forks"],
        },
        "monthly": {"rows": len(monthly), "totals": totals,
                    "complete_months": sum(row["is_complete_month"].lower() == "true" for row in monthly)},
        "limitations": [
            "Cross-table equality verifies stored PR consistency, not exhaustive recovery of all historical/deleted GitHub issues.",
            "Contributor identities include accounts and anonymous emails; aliases cannot be resolved to unique natural persons.",
            "State and comment totals are collection snapshots, not historical as-of values; no reopening history is reconstructed.",
            "Monthly metrics contain only observed creation/publication counts; chronological train/test splitting is still required.",
            "Commits describe the API default-branch history using author timestamps; branch and survivorship limits remain.",
        ],
    }
    (data_dir / "processed" / "data_quality_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
