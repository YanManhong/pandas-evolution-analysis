"""Read-only checks of original JSONL, public samples and the pinned Git graph."""

import csv
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from check_environment import find_git

START = "2023-01-01T00:00:00Z"
END = "2026-12-01T00:00:00Z"
REPO = "pandas-dev/pandas"


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_table(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_table(path, rows):
    with Path(path).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def save(path, data):
    Path(path).write_text(
        json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )


def unique_index(rows, key):
    index = {}
    for row in rows:
        label = row[key]
        if not label or label in index:
            raise ValueError(f"{key} 为空或重复。")
        index[label] = row
    return index


def fingerprint(raw, manifest, strict, output=None):
    # The historical manifest covers four JSONL files and metadata, not contributors.
    files = {}
    for name, expected in manifest["inputs"].items():
        p = raw / name
        files[name] = dict(
            expected=expected["sha256"], expected_size=expected["bytes"], present=p.is_file()
        )
        if p.is_file():
            actual = digest(p)
            files[name].update(
                actual=actual,
                size=p.stat().st_size,
                matches=actual == expected["sha256"] and p.stat().st_size == expected["bytes"],
            )
    contributor_file = raw / "contributors.jsonl"
    files["contributors.jsonl"] = {"present": contributor_file.is_file(), "reference_hash": None}
    if contributor_file.is_file():
        files["contributors.jsonl"]["actual"] = digest(contributor_file)
    if output is not None:
        save(output, files)
    if strict and (
        not contributor_file.is_file()
        or not all(files[name].get("matches") for name in manifest["inputs"])
    ):
        raise ValueError("缺少原始文件或校验值不同。独立重采请显式使用 fresh 模式。")
    return files


def check_metadata(raw):
    meta = json.loads((raw / "metadata.json").read_text(encoding="utf-8-sig"))
    if (meta["repo"], meta["start"], meta["end"]) != (REPO, START, END):
        raise ValueError("仓库或 UTC 研究区间不同。")
    for name in ("commits", "issues", "pulls", "releases", "contributors"):
        path = raw / (name + ".jsonl")
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"缺少有效的 {path.name}")
    return meta


def git_check(cache, head, rows, output):
    if not re.fullmatch("[0-9a-f]{40}", head):
        raise ValueError("需要完整的 Git commit ID。")
    git = [find_git(), "--no-replace-objects", "-C", str(cache)]

    def run(*args):
        return subprocess.check_output(
            [*git, *args],
            text=True,
            timeout=100,
            env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0"),
        ).strip()

    if run("rev-parse", "--is-shallow-repository") != "false":
        raise ValueError("浅克隆不能验证完整历史。")
    log = run("log", "--no-patch", "--format=%H%x09%aI%x09%cI", head)
    from src.collection.verify_git_history import (
        compare_commits,
        parse_git_log,
        parse_time,
    )

    history = parse_git_log(log)
    unique_index(rows, "sha")
    write_table(
        output / "git_commits_in_window.csv",
        [
            r
            for r in history
            if all(
                parse_time(START) <= parse_time(r[k]) < parse_time(END)
                for k in ("author_date", "committer_date")
            )
        ],
    )
    result = compare_commits(history, rows, START, END)
    dates = {r["sha"]: r["date"] for r in rows}
    result["timestamp_mismatches"] = sum(
        parse_time(r["author_date"]) != parse_time(dates[r["sha"]])
        for r in history
        if r["sha"] in dates
    )
    if result["timestamp_mismatches"]:
        result["status"] = "mismatch"
    result.update(
        head=head,
        full_reachable_commit_objects=len(history),
        repo=REPO,
        branch="main",
        start=START,
        end_exclusive=END,
        checked_at=datetime.now(timezone.utc).isoformat(),
        comparison="Git vs exported commits.csv; both author and committer within UTC interval",
    )
    save(output / "git_verification.json", result)
    if result["status"] != "passed":
        raise ValueError("Git 提交或时间戳不一致，查看 git_verification.json。")
    return result


def sample_check(folder, dataset):
    checks = {}

    def records(name):
        path = folder / (name + ".jsonl")
        checks[name] = {"sha256": digest(path)}
        if (folder / (name + ".meta.json")).exists():
            meta = json.loads((folder / (name + ".meta.json")).read_text())
            checks[name]["source"] = meta["path"]
            checks[name]["response_date"] = meta["date"]
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

    def utc(s):
        return datetime.fromisoformat(s).astimezone(timezone.utc).isoformat()

    if (folder / "commits_day.jsonl").is_file():
        items = records("commits_day")
        got = {r["sha"]: utc(r["commit"]["author"]["date"]) for r in items}
        expected = {
            r["sha"]: utc(r["date"])
            for r in dataset["commits"]
            if r["date"].startswith("2026-11-30")
        }
        checks["commits_day"].update(
            rows=len(items),
            expected=len(expected),
            match=bool(got) and got == expected and len(items) == len(got),
        )
    if (folder / "releases.jsonl").is_file():
        items = records("releases")
        got = {
            r["tag_name"]: (utc(r["published_at"]), r["prerelease"])
            for r in items
            if not r["draft"] and r["published_at"] and START <= r["published_at"] < END
        }
        expected = {
            r["tag_name"]: (utc(r["published_at"]), r["prerelease"]) for r in dataset["releases"]
        }
        checks["releases"].update(
            rows=len(items), in_window=len(got), match=bool(got) and got == expected
        )
    if (folder / "issues_page.jsonl").is_file():
        items = records("issues_page")
        # The "since" filter uses update time, so even very old issues can occur here.
        before = {
            r["number"]: utc(r["closed_at"])
            for r in items
            if not r.get("pull_request")
            and r["created_at"] < START
            and r["closed_at"]
            and START <= r["closed_at"] < END
        }
        closures = {r["issue_number"]: utc(r["closed_at"]) for r in dataset["issue_closures"]}
        checks["issues_page"].update(
            rows=len(items),
            old_closures=len(before),
            matching_old_closures=sum(closures.get(n) == date for n, date in before.items()),
        )
    if (folder / "pulls_p6.jsonl").is_file():
        items = records("pulls_p6")

        def periods(row):
            merged = row.get("merged_at")
            return utc(row["created_at"]), utc(merged) if merged and utc(merged) < utc(
                END
            ) else None

        current = unique_index([r for r in items if START <= r["created_at"] < END], "number")
        expected = {int(r["pr_number"]): periods(r) for r in dataset["pulls"]}
        different = [n for n, r in current.items() if periods(r) != expected.get(n)]
        checks["pulls_p6"].update(
            rows=len(items),
            in_window=len(current),
            matching=len(current) - len(different),
            differing_pr_numbers=different,
        )
    return checks
