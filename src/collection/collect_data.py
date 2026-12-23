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
- 原始响应以 ``data/raw/<name>.jsonl`` 逐行保存（NDJSON，追加写入；重跑从第一页遍历并去重）。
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
  Access Token（公开仓库读取不需要 classic Token 的额外 scope）。
- Token 通过以下任一方式提供（按优先级）：
    1. 环境变量 ``GITHUB_TOKEN`` 或 ``GH_TOKEN``；
    2. 项目根目录下的 ``.env`` 文件，内容形如 ``GITHUB_TOKEN=ghp_xxxx``。
- 成功响应立即保存；遇到配额耗尽或二级限流时按响应头等待，对临时网络错误与
  5xx 做有限重试。Token 不写入输出文件，提交时应始终排除本地 .env。

用法
----
    python src/collection/collect_data.py                       # 采集全部数据
    python src/collection/collect_data.py --collect commits,issues
    python src/collection/collect_data.py --check-network
    python src/collection/collect_data.py --proxy http://127.0.0.1:7897 --collect repo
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
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional
from urllib.parse import parse_qsl, urlsplit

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


def load_setting(*keys: str) -> Optional[str]:
    """环境变量优先，其次当前目录和项目根目录的 .env；不改进程环境。"""
    for key in keys:
        value = os.environ.get(key)
        if value and value.strip():
            return value.strip()

    for candidate in (Path.cwd(), PROJECT_ROOT):
        env_file = candidate / ".env"
        if env_file.exists():
            for line in env_file.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                if key.strip() in keys and value.strip():
                    return value.strip().strip('"').strip("'")
    return None


def load_token() -> Optional[str]:
    return load_setting("GITHUB_TOKEN", "GH_TOKEN")


class GitHubClient:
    def __init__(self, token: Optional[str] = None, timeout: float = 30, max_retries: int = 3,
                 proxy: Optional[str] = None, no_proxy: bool = False, per_page: int = PER_PAGE):
        if timeout <= 0 or max_retries < 0 or not 1 <= per_page <= 100:
            raise ValueError("timeout 必须大于 0，max_retries 不得小于 0，per_page 必须在 1～100。")
        if proxy and no_proxy:
            raise ValueError("指定代理与直连模式不能同时启用。")
        self.session = requests.Session()
        if proxy:
            parsed = urlsplit(proxy)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                raise ValueError("代理地址须形如 http://127.0.0.1:7897，请使用代理软件的 HTTP 或 mixed 端口。")
            self.session.trust_env = False
            self.session.proxies.update({"http": proxy, "https": proxy})
        elif no_proxy:
            self.session.trust_env = False
        self.token = token
        self.timeout = timeout
        self.max_retries = max_retries
        self.per_page = per_page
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
        # 分段等待，便于中断；不改变 GitHub 要求的总等待时长。
        while seconds > 0:
            interval = min(seconds, 30.0)
            time.sleep(interval)
            seconds -= interval

    def get(self, path: str, params: Optional[dict] = None) -> requests.Response:
        url = BASE_URL + path
        backoff = 2.0
        reason = "请求失败"
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
            except requests.exceptions.SSLError:
                raise RuntimeError("TLS 证书校验失败。请检查系统时间和代理证书配置；不要关闭证书校验。") from None
            except requests.exceptions.RequestException as exc:
                # 不打印原异常，避免代理 URL 中的账号密码进入日志。
                reason = (f"网络连接失败（{type(exc).__name__}）。请检查代理软件是否运行、HTTP/mixed 端口是否正确；"
                          "可用 --proxy http://127.0.0.1:端口 显式指定代理，或用 --no-proxy 测试直连。"
                          "Token 无法解决网络连接问题。")
                if attempt == self.max_retries:
                    break
                log(f"    请求异常 {type(exc).__name__}，{backoff:.0f}s 后重试")
                self._wait_until(backoff)
                backoff *= 2
                continue

            # 成功响应必须先保存，即使它刚好耗尽配额。
            if resp.status_code == 200:
                return resp

            if resp.status_code == 401:
                raise RuntimeError("HTTP 401：GitHub Token 无效或已过期，请更新本地 GITHUB_TOKEN。")

            remaining = _safe_int(resp.headers.get("X-RateLimit-Remaining"))
            try:
                message = str(resp.json().get("message", "")).lower()
            except (ValueError, AttributeError):
                message = ""
            limited = resp.status_code == 429 or (resp.status_code == 403 and (
                remaining == 0 or "Retry-After" in resp.headers
                or "rate limit" in message or "abuse" in message))
            if limited:
                retry_after = _safe_int(resp.headers.get("Retry-After"))
                if retry_after is not None:
                    wait = max(float(retry_after) + 1, 1)
                elif remaining == 0 and _safe_int(resp.headers.get("X-RateLimit-Reset")):
                    wait = max(int(resp.headers["X-RateLimit-Reset"]) - time.time() + 1, 1)
                else:
                    wait = max(60.0, backoff)
                reason = f"HTTP {resp.status_code}：GitHub 接口限流，请稍后重新运行。"
                if attempt == self.max_retries:
                    break
                log(f"    GitHub 限流，{wait:.0f}s 后重试")
                self._wait_until(wait)
                backoff *= 2
                continue

            if resp.status_code >= 500:
                reason = f"HTTP {resp.status_code}：GitHub 服务暂时不可用。"
                if attempt == self.max_retries:
                    break
                log(f"    服务器错误 {resp.status_code}，{backoff:.0f}s 后重试")
                self._wait_until(backoff)
                backoff *= 2
                continue

            if resp.status_code == 403:
                raise RuntimeError("HTTP 403：访问被拒绝，且未发现限流标记。请检查账号、Token 权限或网络访问策略。")
            if resp.status_code == 422:
                raise RuntimeError("HTTP 422：请求参数无法处理。若在大数据集分页时发生，须使用响应 Link 中的 after/before 游标；请使用最新版采集脚本。")
            raise RuntimeError(f"HTTP {resp.status_code}：请求失败，请检查仓库名称及 API 访问权限。")

        raise RuntimeError(f"请求 {self.max_retries + 1} 次后仍失败：{reason}")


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
    """优先跟随官方 Link（保留游标），逐页去重落盘，支持提前终止。"""
    seen = store.load_keys(name, key_func)
    params = dict(params)
    params.setdefault("per_page", client.per_page)
    params.setdefault("page", 1)
    followed_links: set[str] = set()
    collected = 0
    pages_read = 0
    while True:
        resp = client.get(path, params=params)
        pages_read += 1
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

        if pages_read % 10 == 0:
            log(f"    {name}: 已读取 {pages_read} 页，本次保存 {collected} 条")

        if stop:
            break
        next_url = resp.links.get("next", {}).get("url")
        if next_url:
            parsed = urlsplit(next_url)
            # GitHub 的 next 可能把 /repos/owner/name 转为 /repositories/数字ID。
            current_parts, next_parts = path.split("/"), parsed.path.split("/")
            canonical_repo_path = (len(current_parts) >= 5 and current_parts[1] == "repos"
                and len(next_parts) >= 4 and next_parts[1] == "repositories"
                and next_parts[2].isdigit() and next_parts[3:] == current_parts[4:])
            # 只允许官方域名和同类端点，不把认证请求转发给其他来源。
            if (parsed.scheme != "https" or parsed.netloc != urlsplit(BASE_URL).netloc
                    or (parsed.path != path and not canonical_repo_path)):
                raise RuntimeError("GitHub 返回了非预期的分页链接，已停止采集。")
            if next_url in followed_links:
                raise RuntimeError("GitHub 返回了重复的分页链接，已停止以避免无限循环。")
            followed_links.add(next_url)
            path = parsed.path
            params = dict(parse_qsl(parsed.query, keep_blank_values=True))
            params.setdefault("per_page", client.per_page)
        elif ("Link" in resp.headers or "after" in params or "before" in params
              or len(items) < int(params["per_page"])):
            break
        else:
            # 无 Link 的普通页码响应兼容路径；游标响应不能自行递增页码。
            params["page"] = int(params.get("page", 1)) + 1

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


def contributor_key(obj: dict) -> str:
    """账号以 ID 识别；匿名贡献身份以邮件哈希识别，不把不同邮件合并为空键。"""
    if obj.get("id") is not None:
        return f"user:{obj['id']}"
    if obj.get("login"):
        return "login:" + obj["login"].strip().casefold()
    email = (obj.get("email") or "").strip().casefold()
    if email:
        return "anonymous:" + hashlib.sha256(email.encode("utf-8")).hexdigest()
    raise ValueError("贡献者记录缺少 ID、login 和 email，无法可靠去重；已停止以避免丢失身份。")


def collect_contributors(client: GitHubClient, store: RawStore, repo: str) -> int:
    """完整刷新累计贡献快照；抓取成功后再替换，失败不破坏旧文件。"""
    started = datetime.now(timezone.utc).isoformat()
    with tempfile.TemporaryDirectory(prefix="contributors-", dir=store.dir) as directory:
        staging = RawStore(Path(directory))
        count = collect_paginated(client, staging, "contributors", f"/repos/{repo}/contributors",
                                  {"anon": "true"}, key_func=contributor_key)
        staged_file = staging.file_for("contributors")
        staged_file.touch(exist_ok=True)
        current = store.file_for("contributors")
        if current.exists():
            backup = store.dir / ("contributors.previous." + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f") + ".jsonl")
            shutil.copy2(current, backup)
        os.replace(staged_file, current)
    (store.dir / "contributors_snapshot.json").write_text(json.dumps({
        "repo": repo, "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat(),
        "scope": "repository_lifetime_snapshot", "identity_count": count,
        "identity_note": "GitHub 账号与匿名邮件身份；不等同于独立自然人数或研究期新增贡献者数。",
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return count


def reconcile_issue_pulls(client: GitHubClient, store: RawStore, repo: str, start: str, end: str) -> dict:
    """比较研究期内两种接口的 PR 编号，单独请求缺失项，绝不从另一张表伪造记录。"""
    start_dt, end_dt = parse_dt(start), parse_dt(end)
    def in_range(obj: dict) -> bool:
        created = parse_dt(obj.get("created_at"))
        return created is not None and start_dt <= created < end_dt
    issue_pr_ids = {int(o["number"]) for o in iter_raw("issues", store.dir.parent)
                    if in_range(o) and o.get("pull_request") is not None}
    pull_ids = {int(o["number"]) for o in iter_raw("pulls", store.dir.parent) if in_range(o)}
    counts = {"issues_added": 0, "pulls_added": 0}
    for target, missing in (("issues", pull_ids - issue_pr_ids), ("pulls", issue_pr_ids - pull_ids)):
        for number in sorted(missing):
            obj = client.get(f"/repos/{repo}/{target}/{number}").json()
            if (obj.get("number") != number or not in_range(obj)
                    or (target == "issues" and obj.get("pull_request") is None)):
                raise RuntimeError(f"补查 {target} #{number} 的响应与预期不符，已停止。")
            store.append(target, obj)
            counts[target + "_added"] += 1
            log(f"    已从 GitHub 补查 {target} #{number}")
    return counts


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
            "state_scope": "collection_snapshot",
            "labels": "|".join(label.get("name", "") for label in (o.get("labels") or [])),
            "comments": o.get("comments"),
            "is_pull_request": "pull_request" in o and o.get("pull_request") is not None,
            "title": o.get("title"),
        })
    rows.sort(key=lambda r: r["created_at"] or "")
    write_csv(data_dir, "issues", rows,
              ["issue_number", "created_at", "closed_at", "state", "labels", "comments", "is_pull_request", "title", "state_scope"])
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
        # with_detail 控制是否发起采集；已有缓存始终读取，重导出不会丢失真实的 0。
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
            "review_comments_status": "not_collected" if review_comments is None else "collected_snapshot",
            "state_scope": "collection_snapshot",
            "state": o.get("state"),
            "title": o.get("title"),
        })
    rows.sort(key=lambda r: r["created_at"] or "")
    write_csv(data_dir, "pull_requests", rows,
              ["pr_number", "created_at", "closed_at", "merged_at", "author", "review_comments", "state", "title",
               "review_comments_status", "state_scope"])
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
            "contributor_key": contributor_key(o),
            "scope": "repository_lifetime_snapshot",
        })
    rows.sort(key=lambda r: (r["contributions"] is None, -(r["contributions"] or 0)))
    write_csv(data_dir, "contributors", rows, ["login", "contributions", "type", "contributor_key", "scope"])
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
        "schema_version": 3,
        "counts_note": "普通采集类型为本次新增条数；contributors 为本次完整快照身份数；*_csv 为导出行数。",
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def repair_existing_data(client: GitHubClient, data_dir: Path, repo: str, start: str, end: str) -> dict:
    """保留原采集时间与原始事件数据，修复贡献快照、补查差异并重新导出。"""
    from data_quality import build_monthly_metrics, write_quality_report

    store = RawStore(data_dir)
    meta_path = store.dir / "metadata.json"
    if not meta_path.exists():
        raise RuntimeError("修复模式需要已有 metadata.json，请先完成一次采集。")
    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    if any(metadata.get(key) != value for key, value in (("repo", repo), ("start", start), ("end", end))):
        raise RuntimeError("修复参数与原数据的仓库或日期范围不一致，请按 metadata.json 指定 --repo/--start/--end。")
    for name in ("commits", "issues", "pulls", "releases", "contributors"):
        if not store.file_for(name).exists():
            raise RuntimeError(f"修复需要原始文件 {name}.jsonl，缺失时不能当作零条数据。")
    backup = data_dir / "backups" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup.mkdir(parents=True)
    shutil.copy2(meta_path, backup / "metadata.json")
    if (data_dir / "processed").exists():
        shutil.copytree(data_dir / "processed", backup / "processed")
    log(f"修复前的 CSV 和元信息已备份到 {backup}")
    log("重新采集贡献者完整快照（保留匿名身份） ...")
    counts = {"contributors_snapshot": collect_contributors(client, store, repo)}
    log("核对 Issues/PR 并逐条补查差异 ...")
    counts.update(reconcile_issue_pulls(client, store, repo, start, end))
    counts["commits_csv"] = build_commits_csv(data_dir, start, end)
    counts["issues_csv"] = build_issues_csv(data_dir, start, end)
    counts["pulls_csv"] = build_pulls_csv(data_dir, start, end, False)
    counts["releases_csv"] = build_releases_csv(data_dir, start, end)
    counts["contributors_csv"] = build_contributors_csv(data_dir)
    counts["monthly_rows"] = build_monthly_metrics(data_dir, start, end)
    report = write_quality_report(data_dir, start, end)
    metadata.update(schema_version=3, last_repair_at=datetime.now(timezone.utc).isoformat(),
                    repair_counts=counts, repair_backup=str(backup.relative_to(data_dir)),
                    quality_status=report["status"], quality_report="processed/data_quality_report.json")
    metadata.setdefault("counts", {}).update({key: value for key, value in counts.items() if key.endswith("_csv")})
    meta_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    if not all(report["checks"].values()):
        raise RuntimeError("修复后仍有质量检查失败，请查看 processed/data_quality_report.json。")
    log(f"修复完成：{counts['monthly_rows']} 个月度记录，质量检查通过（适用范围与限制见报告）。")
    return counts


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
    network = parser.add_mutually_exclusive_group()
    network.add_argument("--proxy", help="HTTP/mixed 代理，例如 http://127.0.0.1:7897")
    network.add_argument("--no-proxy", action="store_true", help="忽略系统与环境变量代理，直连 GitHub")
    parser.add_argument("--check-network", action="store_true", help="只检测 API 连接与认证，不创建数据文件")
    parser.add_argument("--repair-data", action="store_true", help="修复已有数据：刷新贡献者、补查 Issues/PR 差异并重新导出")
    parser.add_argument("--timeout", type=float, default=30, help="每次请求的连接/读取超时秒数（非整次采集时限）")
    parser.add_argument("--max-retries", type=int, default=3, help="失败后最多重试次数，0 表示不重试")
    args = parser.parse_args()

    if not 1 <= args.per_page <= 100 or args.timeout <= 0 or args.max_retries < 0:
        parser.error("--per-page 必须在 1～100；--timeout 必须大于 0；--max-retries 不得小于 0。")
    try:
        start_dt, end_dt = parse_dt(args.start), parse_dt(args.end)
        if (start_dt is None or end_dt is None or start_dt.tzinfo is None
                or end_dt.tzinfo is None or start_dt >= end_dt):
            raise ValueError
    except ValueError:
        parser.error("时间必须是带时区的 ISO 8601，且 start < end，例如 2023-01-01T00:00:00Z。")
    if len(args.repo.split("/")) != 2 or not all(args.repo.split("/")):
        parser.error("--repo 必须形如 owner/repo。")
    choices = {c.strip() for c in args.collect.split(",") if c.strip()}
    if not choices or choices - set(ENDPOINTS) - {"all"}:
        parser.error("--collect 请使用逗号分隔：commits,issues,pulls,releases,contributors,repo 或 all。")
    if "all" in choices:
        choices = set(ENDPOINTS)

    token = load_token()
    if token:
        log("已加载 GitHub Token（是否有效以 API 响应为准，配额以响应头为准）")
    else:
        log("未检测到 Token（未认证访问，速率上限仅 60/小时，仅适合小规模试采）。")
        log("请设置环境变量 GITHUB_TOKEN 或在项目根目录创建 .env 文件。")

    proxy = None if args.no_proxy else (args.proxy or load_setting("GITHUB_PROXY"))
    client = GitHubClient(token=token, timeout=args.timeout, max_retries=args.max_retries,
                          proxy=proxy, no_proxy=args.no_proxy, per_page=args.per_page)
    log("网络模式：" + ("直连" if args.no_proxy else "指定代理" if proxy else "自动读取系统/环境变量代理"))
    if args.check_network:
        resp = client.get(f"/repos/{args.repo}")
        log(f"连接成功：HTTP {resp.status_code}，仓库 {resp.json().get('full_name')}，"
            f"剩余 API 配额 {resp.headers.get('X-RateLimit-Remaining', '未知')}")
        return

    data_dir = Path(args.data_dir)
    (data_dir / "raw").mkdir(parents=True, exist_ok=True)
    (data_dir / "processed").mkdir(parents=True, exist_ok=True)
    store = RawStore(data_dir)
    counts: dict = {}
    if args.repair_data:
        if args.with_pr_detail:
            parser.error("--repair-data 不执行全量 PR 详情补采；如需补采请单独使用 --collect pulls --with-pr-detail。")
        repair_existing_data(client, data_dir, args.repo, args.start, args.end)
        return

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

    if {"issues", "pulls"} <= choices:
        log("核对 Issues/PR 并逐条补查差异 ...")
        counts.update(reconcile_issue_pulls(client, store, args.repo, args.start, args.end))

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

    if set(ENDPOINTS) <= choices:
        from data_quality import build_monthly_metrics, write_quality_report
        counts["monthly_rows"] = build_monthly_metrics(data_dir, args.start, args.end)
        report = write_quality_report(data_dir, args.start, args.end)
        if not all(report["checks"].values()):
            raise RuntimeError("采集后的质量检查失败，请查看 processed/data_quality_report.json。")

    write_metadata(data_dir, args.repo, args.start, args.end, bool(token), counts)
    log(f"采集完成。元信息已写入 {data_dir / 'raw' / 'metadata.json'}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("已手动中断。已落盘的原始数据保留，重新运行会从第一页遍历并去重。")
        sys.exit(130)
    except (RuntimeError, ValueError, requests.exceptions.RequestException) as exc:
        log(f"采集失败：{exc}")
        log("已落盘的原始数据保留。修正配置后可重新运行；脚本会从第一页重新遍历并跳过已保存记录。")
        sys.exit(1)
