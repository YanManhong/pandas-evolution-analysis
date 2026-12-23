"""描述性统计；不拟合预测模型，不以相关性推断因果。"""
from collections import defaultdict
from datetime import datetime
import numpy as np


def gini(values):
    values = np.sort(np.asarray(values, dtype=float))
    if len(values) == 0 or values.sum() == 0: return None
    if np.any(values < 0): raise ValueError('贡献计数不能为负数。')
    n = len(values)
    return float(2 * np.dot(np.arange(1, n+1), values) / (n * values.sum()) - (n+1)/n)


def duration_summary(values):
    values = np.asarray([v for v in values if v is not None], dtype=float)
    if not len(values): return dict(n=0, median_days=None, mean_days=None, p90_days=None)
    return dict(n=int(len(values)), median_days=float(np.median(values)), mean_days=float(np.mean(values)),
                p90_days=float(np.percentile(values, 90)))


def pearson(x, y):
    if len(x) < 2 or len(x) != len(y) or np.std(x) == 0 or np.std(y) == 0: return None
    return float(np.corrcoef(x, y)[0,1])


def autocorrelation(values,max_lag=12):
    centered=np.asarray(values,dtype=float)-np.mean(values)
    denominator=float(np.dot(centered,centered))
    if not denominator:return [None]*min(max_lag,len(values)-1)
    return [float(np.dot(centered[lag:],centered[:-lag])/denominator)
            for lag in range(1,min(max_lag,len(values)-1)+1)]


def summarize(dataset):
    months = dataset['monthly']
    totals = {key: sum(row[key] for row in months) for key in ['commit_count','issue_created','issue_closed','pr_created','pr_merged','release_count','bot_commit_count']}
    non_bot = [row for row in dataset['contributors'] if not row['is_bot']]
    human_total = sum(row['commit_count'] for row in non_bot)
    rank = sorted(non_bot, key=lambda row: -row['commit_count'])
    yearly = defaultdict(lambda: defaultdict(int))
    for row in months:
        item = yearly[row['month'][:4]]
        for key in totals: item[key] += row[key]
        item['months'] += 1
    annual = [dict(year=year, **values, commits_per_month=values['commit_count']/values['months'],
                   issues_per_month=values['issue_created']/values['months']) for year, values in sorted(yearly.items())]
    correlations = {}
    fields = ['commit_count','active_developers','issue_created','pr_created','release_count']
    for first in fields:
        correlations[first] = {second: pearson([r[first] for r in months], [r[second] for r in months]) for second in fields}
    dates = [datetime.fromisoformat(row['date']) for row in dataset['commits']]
    intervals = [(b-a).total_seconds()/3600 for a,b in zip(dates,dates[1:])]
    peaks = {field: max(months, key=lambda row: row[field])['month'] for field in ['commit_count','issue_created','pr_created','active_developers']}
    return dict(totals=totals, annual=annual, peaks=peaks,
        contributor_distribution=dict(non_bot_author_identities=len(non_bot), all_author_identities=len(dataset['contributors']),
            identified_bot_identities=sum(row['is_bot'] for row in dataset['contributors']),
            non_bot_commit_count=human_total, top10_commit_count=sum(row['commit_count'] for row in rank[:10]),
            top10_share=sum(row['commit_count'] for row in rank[:10])/human_total if human_total else None,
            gini=gini([row['commit_count'] for row in rank]),
            email_only_commits=sum(row['email_only_commit_count'] for row in months)),
        issue_duration=duration_summary([row['days_to_close'] for row in dataset['issues']]),
        issue_duration_unobserved=sum(row['days_to_close'] is None for row in dataset['issues']),
        pr_merge_duration=duration_summary([row['days_to_merge'] for row in dataset['pulls']]),
        pr_merge_unobserved=sum(row['days_to_merge'] is None for row in dataset['pulls']),
        old_issue_closures=sum(row['created_before_start'] for row in dataset['issue_closures']),
        old_pr_merges=sum(row['created_before_start'] for row in dataset['pr_merges']),
        release_intervals=duration_summary([row['days_since_previous_in_window'] for row in dataset['releases']]),
        commit_intervals_hours=dict(n=len(intervals), median=float(np.median(intervals)) if intervals else None),
        correlations=correlations, release_windows_n=len(dataset['release_windows']),
        autocorrelations={field:autocorrelation([r[field] for r in months]) for field in ['commit_count','issue_created']})
