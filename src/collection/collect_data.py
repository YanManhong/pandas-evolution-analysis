"""GitHub REST API 数据采集脚本：pandas 开源项目演化分析的数据来源。

功能
----
针对 GitHub 仓库 ``pandas-dev/pandas``，通过 REST API 采集以下数据：

1. 仓库基本信息   ``GET /repos/pandas-dev/pandas``
2. Commits         ``GET /repos/pandas-dev/pandas/commits``
3. Contributors    ``GET /repos/pandas-dev/pandas/contributors``
4. Issues          ``GET /repos/pandas-dev/pandas/issues``
5. Pull Requests   ``GET /repos/pandas-dev/pandas/pulls``
6. Releases        ``GET /repos/pandas-dev/pandas/releases``

落地方式
--------
- 原始响应以 ``data/raw/<name>.jsonl`` 逐行保存（NDJSON，追加写入，支持断点续采与去重）。
- 清洗后的结构化数据以 CSV 保存到 ``data/processed/``：
    - commits.csv        sha, author_name, author_email, author_login, date, message
    - issues.csv         issue_number, created_at, closed_at, state, labels, comments, is_pull_request, title
    - pull_requests.csv  pr_number, created_at, closed_at, merged_at, author, review_comments, state, title
    - releases.csv       tag_name, name, published_at, created_at
    - contributors.csv   login, contributions, type
- 采集元信息（时间、范围、数量、是否认证）写入 ``data/raw/metadata.json``。

认证与限流
----------
- 未认证时每小时仅 60 次请求，采集 pandas 四年数据远不够；请使用 GitHub Personal
  Access Token（classic，勾选 public_repo 即可）。
- Token 通过以下任一方式提供（按优先级）：
    1. 环境变量 ``GITHUB_TOKEN`` 或 ``GH_TOKEN``；
    2. 项目根目录下的 ``.env`` 文件，内容形如 ``GITHUB_TOKEN=ghp_xxxx``。
- 代码会读取 ``X-RateLimit-Remaining`` 与 ``X-RateLimit-Reset`` 响应头，在接近
  限流时自动等待；对 403/429/5xx 按退避策略重试。Token 只用于本地，不会被写入
  任何提交。

用法
----
    python src/collection/collect_data.py                       # 采集全部数据
    python src/collection/collect_data.py --collect commits,issues
    python src/collection/collect_data.py --start 2023-01-01T00:00:00Z --end 2026-12-01T00:00:00Z
    python src/collection/collect_data.py --with-pr-detail      # 额外逐 PR 拉取 review_comments 等

时间口径
--------
- 时间统一为 UTC（ISO 8601 字符串），月度边界按自然月处理。
- 默认采集范围 [2023-01-01, 2026-12-01)（左闭右开），即 2023 年 1 月至 2026 年
  11 月（完整月份），2026 年 12 月作为预测期不纳入。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

import requests

BASE_URL = "https://api.github.com"
DEFAULT_REPO = "pandas-dev/pandas"
DEFAULT_START = "2023-01-01T00:00:00Z"
DEFAULT_END = "2026-12-01T00:00:00Z"
PER_PAGE = 100
PROJECT_ROOT = Path(__file__).resolve().parents[2]

ENDPOINTS = ("commits", "issues", "pulls", "releases", "contributors", "repo")


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def parse_dt(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _safe_int(value: Optional[str]) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def load_token() -> Optional[str]:
    for key in ("GITHUB_TOKEN", "GH_TOKEN"):
        value = os.environ.get(key)
        if value and value.strip():
            return value.strip()

    for candidate in (Path.cwd(), PROJECT_ROOT):
        env_file = candidate / ".env"
        if env_file.exists():
            for line in env_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                if key.strip() in ("GITHUB_TOKEN", "GH_TOKEN") and value.strip():
                    return value.strip().strip('"').strip("'")
    return None


class GitHubClient:
    def __init__(self, token: Optional[str] = None, timeout: int = 30, max_retries: int = 6):
        self.session = requests.Session()
        self.token = token
        self.timeout = timeout
        self.max_retries = max_retries
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "pandas-evolution-analysis",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.session.headers.update(headers)

    def _wait_until(self, seconds: float) -> None:
        seconds = max(seconds, 0.0)
        log(f"    等待 {seconds:.0f}s 后继续 ...")
        time.sleep(seconds)

    def get(self, path: str, params: Optional[dict] = None) -> requests.Response:
        url = BASE_URL + path
        backoff = 2.0
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
            except requests.exceptions.RequestException as exc:
                wait = backoff
                log(f"    请求异常 {type(exc).__name__}，等待 {wait:.0f}s 后重试（第 {attempt + 1} 次）")
                self._wait_until(wait)
                backoff *= 2
                continue

            remaining = _safe_int(resp.headers.get("X-RateLimit-Remaining"))
            if remaining is not None and remaining <= 3:
                reset = _safe_int(resp.headers.get("X-RateLimit-Reset")) or 0
                self._wait_until(reset - time.time() + 1)
                continue

            if resp.status_code == 200:
                return resp

            if resp.status_code in (403, 429):
                retry_after = _safe_int(resp.headers.get("Retry-After"))
                if retry_after is not None:
                    wait = float(retry_after) + 1
                elif resp.status_code == 429:
                    reset = _safe_int(resp.headers.get("X-RateLimit-Reset")) or 0
                    wait = reset - time.time() + 1
                else:
                    wait = backoff
                log(f"    状态码 {resp.status_code}（限流/禁止），等待 {wait:.0f}s 后重试（第 {attempt + 1} 次）")
                self._wait_until(wait)
                backoff *= 2
                continue

            if resp.status_code >= 500:
                log(f"    服务器错误 {resp.status_code}，等待 {backoff:.0f}s 后重试（第 {attempt + 1} 次）")
                self._wait_until(backoff)
                backoff *= 2
                continue

            resp.raise_for_status()

        raise RuntimeError(f"重试 {self.max_retries} 次后仍失败：{url}")


class RawStore:
    def __init__(self, data_dir: Path):
        self.dir = data_dir / "raw"
        self.dir.mkdir(parents=True, exist_ok=True)

    def file_for(self, name: str) -> Path:
        return self.dir / f"{name}.jsonl"

    def load_keys(self, name: str, key_func: Callable[[dict], str]) -> set:
        keys: set = set()
        path = self.file_for(name)
        if not path.exists():
            return keys
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    keys.add(key_func(json.loads(line)))
                except (json.JSONDecodeError, KeyError, TypeError):
                    continue
        return keys

    def append(self, name: str, obj: dict) -> None:
        with self.file_for(name).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def iter_raw(name: str, data_dir: Path) -> Iterable[dict]:
    path = data_dir / "raw" / f"{name}.jsonl"
    if not path.exists():
        return
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def collect_paginated(
    client: GitHubClient,
    store: RawStore,
    name: str,
    path: str,
    params: dict,
    key_func: Callable[[dict], str],
    stop_func: Optional[Callable[[dict], bool]] = None,
) -> int:
    """通用分页采集：逐页拉取、按 key 去重、追加写 raw、支持提前终止。"""
    seen = store.load_keys(name, key_func)
    params = dict(params)
    params.setdefault("per_page", PER_PAGE)
    page = 1
    collected = 0
    while True:
        params["page"] = page
        resp = client.get(path, params=params)
        items = resp.json()
        if not isinstance(items, list):
            raise RuntimeError(f"{path} 返回的不是列表：{type(items)}")
        if not items:
            break

        stop = False
        for item in items:
            if stop_func is not None and stop_func(item):
                stop = True
                break
            key = key_func(item)
            if key in seen:
                continue
            seen.add(key)
            store.append(name, item)
            collected += 1

        if stop or len(items) < PER_PAGE:
            break
        page += 1

    log(f"    {name}: 新增 {collected} 条")
    return collected


def collect_repo(client: GitHubClient, store: RawStore, repo: str) -> int:
    resp = client.get(f"/repos/{repo}")
    data = resp.json()
    store.append("repo", data)
    log(f"    repo: 创建时间={data.get('created_at')} stars={data.get('stargazers_count')} "
        f"forks={data.get('forks_count')} open_issues={data.get('open_issues_count')}")
    return 1


def collect_commits(client: GitHubClient, store: RawStore, repo: str, start: str, end: str) -> int:
    params = {"since": start, "until": end}
    return collect_paginated(
        client, store, "commits", f"/repos/{repo}/commits", params,
        key_func=lambda o: o.get("sha", ""),
    )


def _reached_creation_cutoff(item: dict, end_dt: datetime) -> bool:
    """按创建时间升序采集。达到截止时刻就停止，缺少时间时继续。"""
    created = parse_dt(item.get("created_at"))
    return created is not None and created >= end_dt


def collect_issues(client: GitHubClient, store: RawStore, repo: str, start: str, end: str) -> int:
    end_dt = parse_dt(end)
    params = {"state": "all", "since": start, "sort": "created", "direction": "asc"}
    return collect_paginated(
        client, store, "issues", f"/repos/{repo}/issues", params,
        key_func=lambda o: str(o.get("number")),
        stop_func=lambda item: _reached_creation_cutoff(item, end_dt),
    )


def collect_pulls(client: GitHubClient, store: RawStore, repo: str, start: str, end: str) -> int:
    end_dt = parse_dt(end)
    params = {"state": "all", "sort": "created", "direction": "asc"}
    return collect_paginated(
        client, store, "pulls", f"/repos/{repo}/pulls", params,
        key_func=lambda o: str(o.get("number")),
        stop_func=lambda item: _reached_creation_cutoff(item, end_dt),
    )


def collect_releases(client: GitHubClient, store: RawStore, repo: str, start: str, end: str) -> int:
    params = {}
    return collect_paginated(
        client, store, "releases", f"/repos/{repo}/releases", params,
        key_func=lambda o: str(o.get("id", o.get("tag_name", ""))),
    )


def collect_contributors(client: GitHubClient, store: RawStore, repo: str) -> int:
    params = {"anon": "true"}
    return collect_paginated(
        client, store, "contributors", f"/repos/{repo}/contributors", params,
        key_func=lambda o: str(o.get("id", o.get("login", ""))),
    )


def fill_pull_details(client: GitHubClient, store: RawStore, repo: str, start: str, end: str) -> None:
    """可选：对范围内每个 PR 追加详情请求，补充 review_comments 等列表接口缺失的字段。"""
    start_dt, end_dt = parse_dt(start), parse_dt(end)
    detail_dir = store.dir / "pull_details"
    detail_dir.mkdir(parents=True, exist_ok=True)

    def needs_detail(pr: dict) -> bool:
        created = parse_dt(pr.get("created_at"))
        return created is not None and start_dt <= created < end_dt

    total = 0
    for pr in iter_raw("pulls", store.dir.parent):
        if not needs_detail(pr):
            continue
        number = pr.get("number")
        path = detail_dir / f"{number}.json"
        if path.exists():
            continue
        try:
            resp = client.get(f"/repos/{repo}/pulls/{number}")
            path.write_text(json.dumps(resp.json(), ensure_ascii=False), encoding="utf-8")
            total += 1
        except RuntimeError:
            log(f"    拉取 PR #{number} 详情失败，跳过")
    log(f"    pull_details: 新增 {total} 条")


def write_csv(data_dir: Path, name: str, rows: list[dict], fieldnames: list[str]) -> None:
    out_dir = data_dir / "processed"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{name}.csv"
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    log(f"    已写出 {path.relative_to(data_dir)} （{len(rows)} 行）")


def build_commits_csv(data_dir: Path, start: str, end: str) -> int:
    start_dt, end_dt = parse_dt(start), parse_dt(end)
    rows = []
    for o in iter_raw("commits", data_dir):
        commit = o.get("commit") or {}
        author = commit.get("author") or {}
        date = author.get("date")
        dt = parse_dt(date)
        if dt is None or not (start_dt <= dt < end_dt):
            continue
        gh_author = o.get("author") or {}
        rows.append({
            "sha": o.get("sha"),
            "author_name": author.get("name"),
            "author_email": author.get("email"),
            "author_login": gh_author.get("login"),
            "date": date,
            "message": (commit.get("message") or "").replace("\n", " ").replace("\r", " "),
        })
    rows.sort(key=lambda r: r["date"] or "")
    write_csv(data_dir, "commits", rows, ["sha", "author_name", "author_email", "author_login", "date", "message"])
    return len(rows)


def build_issues_csv(data_dir: Path, start: str, end: str) -> int:
    start_dt, end_dt = parse_dt(start), parse_dt(end)
    rows = []
    for o in iter_raw("issues", data_dir):
        created = parse_dt(o.get("created_at"))
        if created is None or not (start_dt <= created < end_dt):
            continue
        rows.append({
            "issue_number": o.get("number"),
            "created_at": o.get("created_at"),
            "closed_at": o.get("closed_at"),
            "state": o.get("state"),
            "labels": "|".join(label.get("name", "") for label in (o.get("labels") or [])),
            "comments": o.get("comments"),
            "is_pull_request": "pull_request" in o and o.get("pull_request") is not None,
            "title": o.get("title"),
        })
    rows.sort(key=lambda r: r["created_at"] or "")
    write_csv(data_dir, "issues", rows,
              ["issue_number", "created_at", "closed_at", "state", "labels", "comments", "is_pull_request", "title"])
    return len(rows)


def build_pulls_csv(data_dir: Path, start: str, end: str, with_detail: bool) -> int:
    start_dt, end_dt = parse_dt(start), parse_dt(end)
    detail_dir = data_dir / "raw" / "pull_details"
    rows = []
    for o in iter_raw("pulls", data_dir):
        created = parse_dt(o.get("created_at"))
        if created is None or not (start_dt <= created < end_dt):
            continue
        user = o.get("user") or {}
        review_comments = None
        if with_detail:
            detail_path = detail_dir / f"{o.get('number')}.json"
            if detail_path.exists():
                detail = json.loads(detail_path.read_text(encoding="utf-8"))
                review_comments = detail.get("review_comments")
        rows.append({
            "pr_number": o.get("number"),
            "created_at": o.get("created_at"),
            "closed_at": o.get("closed_at"),
            "merged_at": o.get("merged_at"),
            "author": user.get("login"),
            "review_comments": review_comments,
            "state": o.get("state"),
            "title": o.get("title"),
        })
    rows.sort(key=lambda r: r["created_at"] or "")
    write_csv(data_dir, "pull_requests", rows,
              ["pr_number", "created_at", "closed_at", "merged_at", "author", "review_comments", "state", "title"])
    return len(rows)


def build_releases_csv(data_dir: Path, start: str, end: str) -> int:
    start_dt, end_dt = parse_dt(start), parse_dt(end)
    rows = []
    for o in iter_raw("releases", data_dir):
        published = parse_dt(o.get("published_at") or o.get("created_at"))
        if published is None or not (start_dt <= published < end_dt):
            continue
        rows.append({
            "tag_name": o.get("tag_name"),
            "name": o.get("name"),
            "published_at": o.get("published_at"),
            "created_at": o.get("created_at"),
        })
    rows.sort(key=lambda r: r["published_at"] or "")
    write_csv(data_dir, "releases", rows, ["tag_name", "name", "published_at", "created_at"])
    return len(rows)


def build_contributors_csv(data_dir: Path) -> int:
    rows = []
    for o in iter_raw("contributors", data_dir):
        rows.append({
            "login": o.get("login"),
            "contributions": o.get("contributions"),
            "type": o.get("type"),
        })
    rows.sort(key=lambda r: (r["contributions"] is None, -(r["contributions"] or 0)))
    write_csv(data_dir, "contributors", rows, ["login", "contributions", "type"])
    return len(rows)


def write_metadata(data_dir: Path, repo: str, start: str, end: str, authenticated: bool, counts: dict) -> None:
    path = data_dir / "raw" / "metadata.json"
    payload = {
        "collected_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repo": repo,
        "start": start,
        "end": end,
        "timezone": "UTC",
        "authenticated": authenticated,
        "counts": counts,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="采集 pandas 项目的 GitHub 数据")
    parser.add_argument("--repo", default=DEFAULT_REPO, help="仓库标识，形如 owner/repo")
    parser.add_argument("--start", default=DEFAULT_START, help="起始时间（含），ISO 8601 UTC")
    parser.add_argument("--end", default=DEFAULT_END, help="结束时间（不含），ISO 8601 UTC")
    parser.add_argument("--collect", default="all",
                        help="逗号分隔：commits,issues,pulls,releases,contributors,repo 或 all")
    parser.add_argument("--data-dir", default=str(PROJECT_ROOT / "data"), help="数据输出根目录")
    parser.add_argument("--with-pr-detail", action="store_true",
                        help="额外逐 PR 拉取详情以填充 review_comments（请求量大，谨慎开启）")
    parser.add_argument("--per-page", type=int, default=PER_PAGE, help="每页条数（最大 100）")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    (data_dir / "raw").mkdir(parents=True, exist_ok=True)
    (data_dir / "processed").mkdir(parents=True, exist_ok=True)

    token = load_token()
    if token:
        log("已加载 GitHub Token（认证访问，速率上限 5000/小时）")
    else:
        log("未检测到 Token（未认证访问，速率上限仅 60/小时，仅适合小规模试采）。")
        log("请设置环境变量 GITHUB_TOKEN 或在项目根目录创建 .env 文件。")

    choices = {c.strip() for c in args.collect.split(",") if c.strip()}
    if "all" in choices:
        choices = set(ENDPOINTS)

    client = GitHubClient(token=token)
    store = RawStore(data_dir)
    counts: dict = {}

    if "repo" in choices:
        log("采集仓库基本信息 ...")
        counts["repo"] = collect_repo(client, store, args.repo)

    if "commits" in choices:
        log("采集 Commits ...")
        counts["commits"] = collect_commits(client, store, args.repo, args.start, args.end)

    if "issues" in choices:
        log("采集 Issues ...")
        counts["issues"] = collect_issues(client, store, args.repo, args.start, args.end)

    if "pulls" in choices:
        log("采集 Pull Requests ...")
        counts["pulls"] = collect_pulls(client, store, args.repo, args.start, args.end)

    if "releases" in choices:
        log("采集 Releases ...")
        counts["releases"] = collect_releases(client, store, args.repo, args.start, args.end)

    if "contributors" in choices:
        log("采集 Contributors ...")
        counts["contributors"] = collect_contributors(client, store, args.repo)

    if args.with_pr_detail and "pulls" in choices:
        log("逐 PR 拉取详情（补充 review_comments） ...")
        fill_pull_details(client, store, args.repo, args.start, args.end)

    log("生成清洗后 CSV ...")
    if "commits" in choices:
        counts["commits_csv"] = build_commits_csv(data_dir, args.start, args.end)
    if "issues" in choices:
        counts["issues_csv"] = build_issues_csv(data_dir, args.start, args.end)
    if "pulls" in choices:
        counts["pulls_csv"] = build_pulls_csv(data_dir, args.start, args.end, args.with_pr_detail)
    if "releases" in choices:
        counts["releases_csv"] = build_releases_csv(data_dir, args.start, args.end)
    if "contributors" in choices:
        counts["contributors_csv"] = build_contributors_csv(data_dir)

    write_metadata(data_dir, args.repo, args.start, args.end, bool(token), counts)
    log("采集完成。元信息已写入 data/raw/metadata.json")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("已手动中断。已采集的数据已保存，重新运行可断点续采。")
        sys.exit(130)
