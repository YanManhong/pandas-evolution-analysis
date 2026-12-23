"""在项目根目录运行：python -m src.analysis.run_analysis。无需重新联网采集。"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
from html import escape
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform

from src.processing.build_analysis_data import build_dataset,load_sources,save_dataset
from src.analysis.metrics import summarize


def file_digest(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
    return dict(bytes=path.stat().st_size,sha256=digest.hexdigest())


def write_reports(report_dir,summary,dataset,figures,verification,manifest):
    report_dir.mkdir(parents=True,exist_ok=True)
    totals=summary['totals'];people=summary['contributor_distribution'];issue=summary['issue_duration'];pr=summary['pr_merge_duration']
    fmt=lambda value:'不适用' if value is None else f'{value:.2f}'
    findings=[
        f"研究期共观察到 {totals['commit_count']:,} 次提交、{totals['issue_created']:,} 个新建纯 Issue、{totals['pr_created']:,} 个新建 PR 和 {totals['release_count']} 次发布。",
        f"按 GitHub type=Bot 或账号名以 [bot] 结尾识别到 {totals['bot_commit_count']} 次机器人提交。总提交量保留这些提交，活跃作者和贡献排名排除明确机器人。",
        f"研究期内共有 {people['non_bot_author_identities']:,} 个非明确机器人作者身份，其中 {people['email_only_commits']} 次提交只能以邮件哈希识别；身份数不等同于独立自然人数。",
        f"Top 10 作者身份贡献 {people['top10_commit_count']:,} 次提交，占非明确机器人提交的 {people['top10_share']:.2%}；Gini 系数为 {people['gini']:.3f}，说明可观测贡献分布集中，不能直接解释为社区治理或软件质量优劣。",
        f"研究期观察到最后关闭时间的纯 Issue 共 {totals['issue_closed']:,} 条，其中 {summary['old_issue_closures']:,} 条在研究期开始前创建。该数量不代表包含全部关闭与重开事件。",
        f"研究期创建的纯 Issue 中，{issue['n']:,} 条在截止前观察到最后关闭；其中位耗时 {fmt(issue['median_days'])} 天、P90 为 {fmt(issue['p90_days'])} 天。另有 {summary['issue_duration_unobserved']} 条没有截止前关闭时间，不以 0 天填补。均值和分位数只描述闭合样本，存在选择偏差。",
        f"研究期合并 PR 共 {totals['pr_merged']:,} 条，其中 {summary['old_pr_merges']} 条在研究期开始前创建。研究期创建且截止前合并的 {pr['n']:,} 条 PR，中位合并耗时 {fmt(pr['median_days'])} 天、P90 为 {fmt(pr['p90_days'])} 天。",
        f"相邻研究期版本的发布间隔中位数为 {fmt(summary['release_intervals']['median_days'])} 天。发布前后比较纳入 {summary['release_windows_n']} 个完整窗口，窗口可能重叠，不能据此推断发布导致活动变化。",
    ]
    annual=summary['annual']
    observations=[
        f"年度月均提交量依次为 "+'、'.join(f"{row['year']} 年 {row['commits_per_month']:.1f}" for row in annual)+" 条；在当前可观测序列中呈先下降、后回升的变化。",
        f"年度月均纯 Issue 新增量依次为 "+'、'.join(f"{row['year']} 年 {row['issues_per_month']:.1f}" for row in annual)+" 条；观察到下降不等于缺陷变少或软件质量提高。",
        f"月度提交量峰值在 {summary['peaks']['commit_count']}；纯 Issue 新增峰值在 {summary['peaks']['issue_created']}；PR 创建峰值在 {summary['peaks']['pr_created']}。这些为描述性定位，不替代变点或周期检验。",
        f"月度提交量与活跃作者身份数的 Pearson r={summary['correlations']['commit_count']['active_developers']:.3f}。共同趋势、计数结构及自相关会影响这一关系，不能据此写成因果。",
        '周期检查同时展示按日历月份分组的样本和原始序列自相关。每个日历月只有 3—4 个观测，且序列有明显趋势；现阶段不能据图认定存在稳定年度周期。',
    ]
    limitations=[
        '精确历史未关闭 Issue 积压未重建：缺少完整初始状态与关闭/重开事件史。积压字段保持空值和 not_reconstructed 标记，未画为 0。此范围处理已由用户确认。',
        'issue_closed 统计已保存原始记录的最后 closed_at，不代表全部关闭事件或工作吞吐量；重开、删除与快照陈旧可能影响解释。',
        'PR 审查评论未补采，不作为零处理，也不用于相关性或预测输入；标签、当前状态及累计贡献数均为采集快照。',
        'Git 核验范围为当前默认分支可达历史，不包括所有远程分支、删除提交或未来分支变化。作者身份存在账号/邮件别名和机器人漏识别风险。',
        '当前用户、标签或公开性变化可能影响 API 可见性。纯 Issue 搜索总数与本地一致；PR 搜索索引比直接接口少 16 条，原因未完全确定，保留直接 API 可取得记录并披露来源差异。',
        '2026 年只含 1—11 月。年度总量不能与完整年份直接当作同比；月均量用于长度调整，但仍不能完全消除季节构成差异。',
        '47 个完整月适合先做简单基准和短期预测；本轮没有训练预测模型、报告预测精度或生成未来值。后续只以 commit_count、issue_created 为核心目标，按时间顺序回测。',
        '未获取代码 additions/deletions 和首次响应时间，这两项在指导文件中为条件可选指标。',
    ]
    lines=['# pandas 开源项目历史分析与可视化报告','',
        f"研究区间：{dataset['scope']['start']} 至 {dataset['scope']['end_exclusive']}（UTC，左闭右开）；共 {len(dataset['monthly'])} 个完整自然月。",'',
        f"生成时间：{manifest['generated_at']}。本报告使用真实观测记录；图表由 Matplotlib 生成，不是 HoloViz 交互截图。",'',
        '## 数据核验','',f"Git 默认分支可达提交对象 {verification['full_reachable_commit_objects']:,} 个；研究口径下 Git 与 API 均为 {verification['git_count']:,} 条，SHA 集合完全一致。核验范围见下述限制。",'',
        '## 主要统计','']+['- '+item for item in findings]+['','## 可支持的描述性观察','']+['- '+item for item in observations]+[
        '','## 年度统计','',
        '| 年份 | 已观察月数 | 提交 | 纯 Issue 新增 | PR 创建 | PR 合并 | Release | 月均提交 |',
        '|---|---:|---:|---:|---:|---:|---:|---:|']
    for row in annual:lines.append(f"| {row['year']} | {row['months']} | {row['commit_count']} | {row['issue_created']} | {row['pr_created']} | {row['pr_merged']} | {row['release_count']} | {row['commits_per_month']:.1f} |")
    lines+=['','## 图表与解释','']
    for item in figures:
        lines += ['### '+item['title'],'',f"![{item['title']}](../figures/{item['png']})",'',item['caption'],'']
    lines+=['## 重要限制与待办','']+['- '+item for item in limitations]+[
        '','## 指导文件覆盖情况','',
        '| 内容 | 状态 |','|---|---|',
        '| Commit/Issue/PR/Release 和月度核心指标 | 已完成，见 data/analysis/monthly_metrics.csv |',
        '| 月度活跃作者、贡献分布和窗口内首次观察 | 已完成，身份口径和机器人规则已披露 |',
        '| Issue 新增、最后关闭及闭合样本耗时 | 已完成可观察口径；不是完整事件史 |',
        '| PR 创建、合并及已合并队列耗时 | 已完成 |',
        '| 版本时间线、间隔与发布前后活动 | 已完成描述性分析，不作因果结论 |',
        '| Git 本地提交历史核验 | 已完成默认分支研究口径 SHA 集合比对 |',
        '| 精确历史积压、首次响应、代码增删行、完整审查评论 | 未实现；积压限制已确认，其余为条件/拓展项 |',
        '| 时间序列预测、回测与论文 | 后续阶段，本轮未宣称完成 |',
        '','## 复现','',
        '```powershell','python -m unittest discover -s tests -v','python -m src.analysis.run_analysis','```','',
        '输入来源、文件 SHA-256、依赖版本和质量检查见 analysis_manifest.json；统计定义见 data/analysis/statistical_scope.json 和 DATA_DICTIONARY.md。']
    (report_dir/'analysis_report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    # HTML 是离线图文报告，不需要服务器或联网；图表引用同一交付目录中的 PNG。
    section=lambda title,items:'<h2>'+escape(title)+'</h2><ul>'+''.join('<li>'+escape(item)+'</li>' for item in items)+'</ul>'
    gallery=''.join('<section><h2>'+escape(item['title'])+'</h2><img alt="'+escape(item['title'])+'" src="../figures/'+escape(item['png'])+'"><p>'+escape(item['caption'])+'</p></section>' for item in figures)
    page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>pandas 项目历史分析</title><style>body{font:16px/1.8 "Microsoft YaHei",sans-serif;color:#203149;background:#f5f7fa;margin:0}main{max-width:1180px;margin:auto;padding:32px}h1,h2{line-height:1.4}section{margin:38px 0}img{max-width:100%;height:auto;background:white}li{margin:10px 0}p{color:#526278}header{border-bottom:1px solid #dce2eb;padding-bottom:20px}.note{background:#e9eef5;padding:18px}a{color:#3268cd}</style><main>'''
    page+='<header><h1>pandas 开源项目历史分析</h1><p>2023 年 1 月至 2026 年 11 月 · 47 个完整月 · Git + GitHub REST API</p></header>'
    page+='<p class="note">Git 与 API 的研究期提交 SHA 集合一致。以下为真实数据的描述性分析；历史积压未重建，未生成预测结果。</p>'
    page+=section('主要统计',findings)+section('可支持的描述性观察',observations)+gallery+section('重要限制与待办',limitations)
    page+='<p><a href="analysis_report.md">完整文字报告</a> · <a href="analysis_manifest.json">数据核验与复现信息</a></p></main></html>'
    (report_dir/'analysis_report.html').write_text(page,encoding='utf-8')


def run(data_dir,results_dir):
    verification_path=data_dir/'raw/git_verification.json'
    if not verification_path.exists():raise RuntimeError('尚未完成 Git 核验，请先运行 src/collection/verify_git_history.py。')
    verification=json.loads(verification_path.read_text(encoding='utf-8'))
    if verification.get('status')!='passed':raise RuntimeError('Git 与 API 尚未核验一致，不能导出正式分析。')
    metadata=json.loads((data_dir/'raw/metadata.json').read_text(encoding='utf-8'))
    quality=json.loads((data_dir/'processed/data_quality_report.json').read_text(encoding='utf-8'))
    if not all(quality['checks'].values()):raise RuntimeError('采集表质量检查有未通过项。')
    print('读取原始记录并构建研究区间内指标 ...',flush=True)
    dataset=build_dataset(load_sources(data_dir),metadata['start'],metadata['end'])
    if not all(dataset['checks'].values()):raise RuntimeError('分析数据一致性检查失败。')
    if len(dataset['commits'])!=verification['git_count']:raise RuntimeError('当前提交数与 Git 核验记录不一致，请重新核验。')
    digest=hashlib.sha256('\n'.join(sorted(row['sha'] for row in dataset['commits'])).encode('utf-8')).hexdigest()
    if digest!=verification.get('git_sha_set_digest'):raise RuntimeError('当前提交 SHA 集合与 Git 核验指纹不一致，请重新核验。')
    summary=summarize(dataset)
    analysis_dir=data_dir/'analysis';save_dataset(dataset,analysis_dir)
    results_dir.mkdir(parents=True,exist_ok=True)
    report_dir=results_dir/'reports';report_dir.mkdir(exist_ok=True)
    from src.visualization.plot_results import render_all
    print('生成正式中文 PNG/SVG 图表 ...',flush=True)
    figures,font=render_all(dataset,summary,results_dir/'figures')
    manifest=dict(generated_at=datetime.now(timezone.utc).isoformat(),study=dataset['scope'],checks=dataset['checks'],
        source_quality_status=quality['status'],git_verification=verification,
        inputs={name:file_digest(data_dir/'raw'/name) for name in ['commits.jsonl','issues.jsonl','pulls.jsonl','releases.jsonl','metadata.json']},
        environment=dict(python=platform.python_version(),numpy=importlib.metadata.version('numpy'),matplotlib=importlib.metadata.version('matplotlib'),chinese_font=font),
        analysis_inputs={path.name:file_digest(path) for path in sorted(analysis_dir.glob('*.csv'))},
        source_collection_at=metadata['collected_at'],source_repaired_at=metadata.get('last_repair_at'),
        figures=figures,forecast_models_trained=False)
    for name in ['search_count_verification.json']:
        if (data_dir/'raw'/name).exists():manifest[name]=json.loads((data_dir/'raw'/name).read_text(encoding='utf-8'))
    (report_dir/'analysis_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    (report_dir/'analysis_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    write_reports(report_dir,summary,dataset,figures,verification,manifest)
    print(f'完成：{len(dataset["monthly"])} 个月，{len(figures)} 张图（PNG + SVG），报告 {report_dir / "analysis_report.html"}',flush=True)
    return summary


if __name__=='__main__':
    root=Path(__file__).resolve().parents[2]
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path,default=root/'data')
    parser.add_argument('--results-dir',type=Path,default=root/'results')
    args=parser.parse_args();run(args.data_dir,args.results_dir)
