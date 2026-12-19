"""Rebuild from two distinct sources. Never synthesize or write any raw API record."""

import shutil
from pathlib import Path

from validate_raw_data import END, START, check_metadata, read_table, unique_index


def export_snapshot(raw, data):
    """Read only through the v5 exporters. Outputs go to a different directory."""
    from src.collection import collect_data as c

    check_metadata(raw)
    if not hasattr(Path, "symlink_to"):
        raise RuntimeError("需要支持目录链接的文件系统。")
    link = data / "raw"
    link.symlink_to(raw.resolve(), target_is_directory=True)
    try:
        c.build_commits_csv(data, START, END)
        c.build_issues_csv(data, START, END)
        c.build_pulls_csv(data, START, END, False)
        c.build_releases_csv(data, START, END)
        c.build_contributors_csv(data)
        from src.processing.build_analysis_data import load_sources

        sources = load_sources(data)
    finally:
        link.unlink()
    return sources


def rebuild_from_tables(processed, supplement):
    """Typed input to v5 build_dataset, in memory only. No API provenance claimed."""

    def table(stem):
        return read_table(processed / (stem + ".csv"))

    def extra(stem):
        return read_table(supplement / (stem + ".csv"))

    author_lookup = unique_index(extra("commit_authors"), "sha")
    commits = []
    for row in table("commits"):
        identity = author_lookup[row["sha"]]
        user = None
        if row["author_login"]:
            if identity["display_name"] != row["author_login"]:
                raise ValueError("作者登录名不一致。")
            user = dict(
                id=int(identity["author_key"].removeprefix("github:")),
                login=row["author_login"],
                type="Bot" if identity["is_bot"] == "True" else "User",
            )
        commits.append(
            dict(
                sha=row["sha"],
                author=user,
                commit={"author": {"date": row["date"], "email": row["author_email"]}},
            )
        )
    issues = [
        dict(
            number=int(r["issue_number"]),
            created_at=r["created_at"],
            closed_at=r["closed_at"] or None,
            labels=r["labels"].split("|") if r["labels"] else [],
            state=r["state"],
            pull_request={} if r["is_pull_request"] == "True" else None,
        )
        for r in table("issues")
    ]
    pulls = [
        dict(
            number=int(r["pr_number"]), created_at=r["created_at"], merged_at=r["merged_at"] or None
        )
        for r in table("pull_requests")
    ]
    # The processed tables only contain records created during the study.
    old_i = [r for r in extra("issue_closures") if r["created_before_start"] == "True"]
    old_p = [r for r in extra("pr_merges") if r["created_before_start"] == "True"]
    for r in old_i:
        if r["created_at"] >= START:
            raise ValueError("跨期 Issue 创建时间不符。")
        issues.append(
            dict(
                number=int(r["issue_number"]), created_at=r["created_at"], closed_at=r["closed_at"]
            )
        )
    for r in old_p:
        if r["created_at"] >= START:
            raise ValueError("跨期 PR 创建时间不符。")
        pulls.append(
            dict(number=int(r["pr_number"]), created_at=r["created_at"], merged_at=r["merged_at"])
        )
    flags = {r["tag_name"]: r["prerelease"] == "True" for r in extra("releases")}
    releases = [
        dict(
            tag_name=r["tag_name"], published_at=r["published_at"], prerelease=flags[r["tag_name"]]
        )
        for r in table("releases")
    ]
    return dict(commits=commits, issues=issues, pulls=pulls, releases=releases), {
        "supplemental_fields": [
            "commit_authors: GitHub ID + bot flag",
            "releases: prerelease flag",
        ],
        "old_issue_closures": len(old_i),
        "old_pr_merges": len(old_p),
    }


def prepare(mode, source, base, data):
    from src.collection.data_quality import build_monthly_metrics, write_quality_report
    from src.processing.build_analysis_data import build_dataset, save_dataset

    data.mkdir(parents=True)
    processed = data / "processed"
    processed.mkdir()
    supplement = {}
    if mode == "tables":
        for name in ("commits", "issues", "pull_requests", "releases", "contributors"):
            shutil.copyfile(source / (name + ".csv"), processed / (name + ".csv"))
        records, supplement = rebuild_from_tables(processed, base / "data/analysis")
    else:
        records = export_snapshot(source, data)
    build_monthly_metrics(data, START, END)
    quality = write_quality_report(data, START, END)
    if not all(quality["checks"].values()):
        raise ValueError("基础表检查失败，查看 data_quality_report.json。")
    dataset = build_dataset(records, START, END)
    if not all(dataset["checks"].values()) or len(dataset["monthly"]) != 47:
        raise ValueError("分析表校验失败。")
    save_dataset(dataset, data / "analysis")
    fields = dict(
        commits="commit_count",
        issues_opened="issue_created",
        prs_opened="pr_created",
        releases="release_count",
    )
    basic = read_table(processed / "monthly_metrics.csv")
    for b, a in zip(basic, dataset["monthly"], strict=True):
        if b["month"] != a["month"] or any(int(b[k]) != a[v] for k, v in fields.items()):
            raise ValueError("基础月表与分析月表不一致。")
    return dataset, quality, supplement
