"""按课程方案构建分析用数据；输入只读，输出与采集表分开存储。"""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import csv
import hashlib
import json
from pathlib import Path


def dt(value):
    if not value:
        return None
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('原始时间缺少时区。')
    return result.astimezone(timezone.utc)


def unique(rows, key):
    result = {}
    for row in rows:
        if row.get(key) is None:
            raise ValueError(f'原始记录缺少唯一标识 {key}')
        result[str(row[key])] = row
    return list(result.values())


def author_identity(commit):
    user = commit.get('author') or {}
    author = commit['commit']['author']
    login = (user.get('login') or '').strip()
    is_bot = user.get('type') == 'Bot' or login.casefold().endswith('[bot]')
    if user.get('id') is not None:
        key, basis = f"github:{user['id']}", 'github_id'
    elif login:
        key, basis = 'login:' + login.casefold(), 'github_login'
    else:
        email = (author.get('email') or '').strip().casefold()
        if not email:
            raise ValueError('提交作者缺少账号和邮件，无法可靠统计作者身份。')
        key = 'email:' + hashlib.sha256(email.encode('utf-8')).hexdigest()
        basis = 'email_hash'
    return key, login or '匿名身份-' + key[-8:], is_bot, basis


def load_sources(data_dir: Path):
    """流式读取并仅保留统计必需字段，避免将大型正文驻留内存。"""
    tables = {}
    for name in ('commits', 'issues', 'pulls', 'releases'):
        rows = []
        with (data_dir / 'raw' / f'{name}.jsonl').open(encoding='utf-8') as stream:
            for line in stream:
                if not line.strip():
                    continue
                obj = json.loads(line)
                if name == 'commits':
                    rows.append({'sha': obj['sha'], 'commit': {'author': obj['commit']['author']},
                                 'author': {k: (obj.get('author') or {}).get(k) for k in ('id', 'login', 'type')}})
                else:
                    fields = ('number', 'created_at', 'closed_at', 'merged_at', 'state', 'labels',
                              'pull_request', 'tag_name', 'name', 'published_at', 'prerelease', 'draft', 'id')
                    rows.append({key: obj[key] for key in fields if key in obj})
        tables[name] = rows
    return tables


def build_dataset(raw, start, end):
    start_dt, end_dt = dt(start), dt(end)
    if start_dt is None or end_dt is None or start_dt >= end_dt:
        raise ValueError('研究区间无效。')
    raw = {name: unique(raw[name], 'sha' if name == 'commits' else 'number' if name in ('issues', 'pulls') else 'tag_name')
           for name in ('commits', 'issues', 'pulls', 'releases')}
    monthly = {}
    month = start_dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    while month < end_dt:
        nxt = month.replace(year=month.year + 1, month=1) if month.month == 12 else month.replace(month=month.month + 1)
        label = month.strftime('%Y-%m')
        monthly[label] = dict(month=label, commit_count=0, active_developers=0, issue_created=0,
            issue_closed=0, pr_created=0, pr_merged=0, release_count=0, bot_commit_count=0,
            active_authors_including_bots=0, first_observed_authors=0, email_only_commit_count=0,
            issue_backlog=None, backlog_status='not_reconstructed',
            is_complete_month=start_dt <= month and nxt <= end_dt)
        month = nxt
    def inside(date):
        return date is not None and start_dt <= date < end_dt
    def count(date, field):
        if inside(date): monthly[date.strftime('%Y-%m')][field] += 1

    authors, active, all_active = {}, defaultdict(set), defaultdict(set)
    commits = []
    for obj in raw['commits']:
        date = dt(obj['commit']['author']['date'])
        if not inside(date): continue
        key, display, bot, basis = author_identity(obj)
        stamp, label = date.isoformat(), date.strftime('%Y-%m')
        commits.append(dict(sha=obj['sha'], date=stamp, month=label, author_key=key,
                            display_name=display, is_bot=bot, identity_basis=basis))
        count(date, 'commit_count')
        if bot: count(date, 'bot_commit_count')
        if basis == 'email_hash': count(date, 'email_only_commit_count')
        all_active[label].add(key)
        if not bot: active[label].add(key)
        person = authors.setdefault(key, dict(author_key=key, display_name=display, is_bot=bot,
            identity_basis=basis, commit_count=0, first_observed_at=stamp, last_observed_at=stamp,
            _months=set()))
        person['commit_count'] += 1
        person['first_observed_at'] = min(person['first_observed_at'], stamp)
        person['last_observed_at'] = max(person['last_observed_at'], stamp)
        person['_months'].add(label)
    for label, row in monthly.items():
        row['active_developers'] = len(active[label])
        row['active_authors_including_bots'] = len(all_active[label])
    for author in authors.values():
        author['active_months'] = len(author.pop('_months'))
        if not author['is_bot']:
            monthly[author['first_observed_at'][:7]]['first_observed_authors'] += 1
    commits.sort(key=lambda row: (row['date'], row['sha']))

    issues, pulls, closures, merges = [], [], [], []
    labels = Counter()
    pure_raw = [o for o in raw['issues'] if o.get('pull_request') is None]
    for obj in pure_raw:
        created, closed = dt(obj['created_at']), dt(obj.get('closed_at'))
        if created is None or (closed is not None and closed < created):
            raise ValueError(f"Issue #{obj['number']} 的时间顺序异常。")
        if inside(closed):
            count(closed, 'issue_closed')
            closures.append(dict(issue_number=obj['number'], created_at=created.isoformat(),
                closed_at=closed.isoformat(), month=closed.strftime('%Y-%m'), created_before_start=created < start_dt))
        if not inside(created): continue
        count(created, 'issue_created')
        observed = closed is not None and closed < end_dt
        days = (closed - created).total_seconds() / 86400 if observed else None
        label_names = sorted({item['name'] if isinstance(item, dict) else item for item in obj.get('labels', [])})
        for label in label_names or ['（无标签）']: labels[label] += 1
        issues.append(dict(issue_number=obj['number'], created_at=created.isoformat(),
            closed_at=closed.isoformat() if closed else None, observed_closed_before_cutoff=observed,
            days_to_close=days, observation_days=((closed if observed else end_dt) - created).total_seconds() / 86400,
            labels='|'.join(label_names), state_snapshot=obj.get('state'),
            lifecycle_scope='latest_closed_at_snapshot'))
    for obj in raw['pulls']:
        created, merged = dt(obj['created_at']), dt(obj.get('merged_at'))
        if created is None or (merged is not None and merged < created):
            raise ValueError(f"PR #{obj['number']} 的时间顺序异常。")
        if inside(merged):
            count(merged, 'pr_merged')
            merges.append(dict(pr_number=obj['number'], created_at=created.isoformat(),
                merged_at=merged.isoformat(), month=merged.strftime('%Y-%m'), created_before_start=created < start_dt))
        if not inside(created): continue
        count(created, 'pr_created')
        observed = merged is not None and merged < end_dt
        pulls.append(dict(pr_number=obj['number'], created_at=created.isoformat(),
            merged_at=merged.isoformat() if merged else None, observed_merged_before_cutoff=observed,
            days_to_merge=(merged - created).total_seconds() / 86400 if observed else None,
            review_comments=None, review_comments_status='not_used_in_analysis'))

    releases = []
    for obj in raw['releases']:
        published = dt(obj.get('published_at'))
        if obj.get('draft') or not inside(published): continue
        count(published, 'release_count')
        releases.append(dict(tag_name=obj['tag_name'], published_at=published.isoformat(),
                             prerelease=bool(obj.get('prerelease', False))))
    releases.sort(key=lambda row: row['published_at'])
    for i, release in enumerate(releases):
        release['days_since_previous_in_window'] = ((dt(release['published_at']) - dt(releases[i-1]['published_at'])).total_seconds()/86400) if i else None
    commit_days = sorted(dt(row['date']).date() for row in commits)
    pr_days = sorted(dt(row['created_at']).date() for row in pulls)
    release_windows = []
    for release in releases:
        day = dt(release['published_at']).replace(hour=0, minute=0, second=0, microsecond=0)
        before, after, stop = day - timedelta(days=7), day + timedelta(days=1), day + timedelta(days=8)
        if before < start_dt or stop > end_dt: continue
        item = dict(tag_name=release['tag_name'], published_at=release['published_at'])
        for name, dates in [('commits', commit_days), ('prs', pr_days)]:
            item[name + '_before_7d'] = bisect_left(dates, day.date()) - bisect_left(dates, before.date())
            item[name + '_after_7d'] = bisect_left(dates, stop.date()) - bisect_left(dates, after.date())
        release_windows.append(item)
    issue_pr = {o['number'] for o in raw['issues'] if o.get('pull_request') is not None and inside(dt(o['created_at']))}
    pr_ids = {o['pr_number'] for o in pulls}
    return dict(monthly=list(monthly.values()), commits=commits, issues=issues, pulls=pulls,
        contributors=sorted(authors.values(), key=lambda row: (-row['commit_count'], row['author_key'])),
        labels=[dict(label=label, issue_count=n) for label, n in sorted(labels.items(), key=lambda item: (-item[1], item[0]))],
        issue_closures=closures, pr_merges=merges, releases=releases, release_windows=release_windows,
        checks=dict(issue_pr_ids_match=issue_pr == pr_ids, all_months_complete=all(row['is_complete_month'] for row in monthly.values()),
            unique_commit_shas=len({row['sha'] for row in commits}) == len(commits),
            contributor_totals_match=sum(row['commit_count'] for row in authors.values()) == len(commits)),
        scope=dict(start=start, end_exclusive=end, forecast_columns=['commit_count', 'issue_created'],
            backlog='not_reconstructed', issue_closed='Observed last closed_at from stored snapshots; not all close/reopen events.',
            active_developers='Observed author identities excluding explicitly identified bots; email-only identities remain.',
            first_observed_authors='First appearance in this observation window, not first contribution to pandas.',
            lifecycle='Created-in-window cohort; duration only for observed closure/merge before cutoff; later or absent endpoints remain missing.',
            labels='Collection snapshots, multi-label; not historical as-of labels.',
            release_windows='Seven full UTC days before and after each release, excluding the release day; overlapping windows are not independent.'))


TABLE_FIELDS = {
    'monthly_metrics': ['month','commit_count','active_developers','issue_created','issue_closed','pr_created','pr_merged','release_count',
        'bot_commit_count','active_authors_including_bots','first_observed_authors','email_only_commit_count','issue_backlog','backlog_status','is_complete_month'],
    'commit_authors': ['sha','date','month','author_key','display_name','is_bot','identity_basis'],
    'contributors': ['author_key','display_name','is_bot','identity_basis','commit_count','first_observed_at','last_observed_at','active_months'],
    'issue_lifecycle': ['issue_number','created_at','closed_at','observed_closed_before_cutoff','days_to_close','observation_days','labels','state_snapshot','lifecycle_scope'],
    'pr_lifecycle': ['pr_number','created_at','merged_at','observed_merged_before_cutoff','days_to_merge','review_comments','review_comments_status'],
    'issue_labels': ['label','issue_count'],
    'issue_closures': ['issue_number','created_at','closed_at','month','created_before_start'],
    'pr_merges': ['pr_number','created_at','merged_at','month','created_before_start'],
    'releases': ['tag_name','published_at','prerelease','days_since_previous_in_window'],
    'release_windows': ['tag_name','published_at','commits_before_7d','commits_after_7d','prs_before_7d','prs_after_7d'],
}


def save_dataset(dataset, output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    mapping = {'monthly_metrics':'monthly','commit_authors':'commits','contributors':'contributors',
               'issue_lifecycle':'issues','pr_lifecycle':'pulls','issue_labels':'labels',
               'issue_closures':'issue_closures','pr_merges':'pr_merges','releases':'releases','release_windows':'release_windows'}
    for name, source in mapping.items():
        with (output_dir / (name + '.csv')).open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=TABLE_FIELDS[name])
            writer.writeheader(); writer.writerows(dataset[source])
    (output_dir / 'statistical_scope.json').write_text(json.dumps(dataset['scope'], ensure_ascii=False, indent=2), encoding='utf-8')


def load_saved_dataset(directory):
    """从交付的分析 CSV 恢复精确数值，用于离线重画，不需要大型原始正文。"""
    mapping = {'monthly_metrics':'monthly','commit_authors':'commits','contributors':'contributors',
               'issue_lifecycle':'issues','pr_lifecycle':'pulls','issue_labels':'labels',
               'issue_closures':'issue_closures','pr_merges':'pr_merges','releases':'releases','release_windows':'release_windows'}
    integers={'commit_count','active_developers','issue_created','issue_closed','pr_created','pr_merged','release_count',
        'bot_commit_count','active_authors_including_bots','first_observed_authors','email_only_commit_count',
        'issue_backlog','active_months','issue_number','pr_number','issue_count',
        'commits_before_7d','commits_after_7d','prs_before_7d','prs_after_7d','review_comments'}
    floats={'days_to_close','days_to_merge','observation_days','days_since_previous_in_window'}
    booleans={'is_bot','is_complete_month','observed_closed_before_cutoff','observed_merged_before_cutoff',
              'created_before_start','prerelease'}
    result={}
    for name,key in mapping.items():
        with (directory/(name+'.csv')).open(encoding='utf-8-sig',newline='') as stream:
            rows=list(csv.DictReader(stream))
        for row in rows:
            for field,value in row.items():
                if field in integers:row[field]=int(value) if value else None
                elif field in floats:row[field]=float(value) if value else None
                elif field in booleans:
                    if value not in ('True','False'):raise ValueError(f'{field} 布尔值异常。')
                    row[field]=value=='True'
        result[key]=rows
    result['scope']=json.loads((directory/'statistical_scope.json').read_text(encoding='utf-8'))
    return result
