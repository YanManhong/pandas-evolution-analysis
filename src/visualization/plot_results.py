"""基于已核对数据生成中文 PNG/SVG 图表，保留每张图的统计口径。"""
from datetime import datetime,timedelta
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import dates as mdates, font_manager
from matplotlib.ticker import MaxNLocator

COLORS={'commit_count':'#3268cd','issue_created':'#c57429','pr_created':'#159181',
        'active_developers':'#8259ab','release_count':'#71829b'}
NAMES={'commit_count':'提交数','issue_created':'新建纯 Issue','pr_created':'新建 PR',
       'active_developers':'活跃作者身份','release_count':'版本发布'}


def configure():
    for candidate in ('C:/Windows/Fonts/msyh.ttc','C:/Windows/Fonts/simhei.ttf'):
        if Path(candidate).exists():
            font_manager.fontManager.addfont(candidate)
            family=font_manager.FontProperties(fname=candidate).get_name()
            break
    else:
        family=next((font.name for font in font_manager.fontManager.ttflist
                     if any(name in font.name for name in ('Noto Sans CJK','Microsoft YaHei','WenQuanYi'))),None)
        if family is None:raise RuntimeError('未找到已有中文字体，请先提供中文字体，避免生成乱码图表。')
    plt.rcParams.update({'font.family':family,'font.size':10,'axes.unicode_minus':False,
        'axes.spines.top':False,'axes.spines.right':False,'axes.spines.left':False,
        'axes.edgecolor':'#d5dde7','axes.labelcolor':'#42536b','text.color':'#203149',
        'xtick.color':'#526278','ytick.color':'#526278','svg.fonttype':'path'})
    return family


def decorate(ax,dates=False):
    ax.grid(axis='y',color='#e7ecf2',linewidth=.7)
    ax.set_axisbelow(True);ax.tick_params(axis='both',length=0,pad=7)
    if dates:
        ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=[1,7]))
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))


def render_all(dataset,summary,output_dir):
    font=configure();output_dir.mkdir(parents=True,exist_ok=True)
    figures=[]
    months=dataset['monthly']; dates=[datetime.fromisoformat(row['month']+'-01') for row in months]
    def save(fig,stem,title,caption):
        fig.suptitle(title,fontsize=15,fontweight='bold',x=.06,ha='left')
        fig.text(.06,.015,caption,fontsize=9,color='#526278')
        left=.20 if stem=='07_issue_labels' else .17 if stem=='04_contributor_distribution' else .09
        fig.subplots_adjust(left=left,right=.96,top=.88,bottom=.16,hspace=.5,wspace=.36)
        for ax in fig.axes:
            if isinstance(ax.xaxis.get_major_formatter(),mdates.DateFormatter):
                ax.set_xlim(datetime.fromisoformat(dataset['scope']['start'].replace('Z','+00:00')),
                            datetime.fromisoformat(dataset['scope']['end_exclusive'].replace('Z','+00:00'))-timedelta(seconds=1))
        for extension in ('png','svg'):fig.savefig(output_dir/(stem+'.'+extension),dpi=180,facecolor='white')
        plt.close(fig)
        figures.append(dict(stem=stem,title=title,caption=caption,png=stem+'.png',svg=stem+'.svg'))

    fig,axes=plt.subplots(3,1,figsize=(12,8),sharex=True)
    for ax,key in zip(axes,['commit_count','issue_created','pr_created']):
        ax.plot(dates,[r[key] for r in months],color=COLORS[key],linewidth=1.8)
        ax.set_ylabel(NAMES[key]+' / 月');ax.set_ylim(bottom=0);decorate(ax,True)
    save(fig,'01_monthly_activity','开发与协作活动的月度变化',
         'UTC，2023-01 至 2026-11；提交为默认分支作者时间；Issue 已排除 PR。三幅图纵轴尺度不同。')

    fig,axes=plt.subplots(2,1,figsize=(12,7),sharex=True)
    axes[0].plot(dates,[r['active_developers'] for r in months],color=COLORS['active_developers'],label='排除明确机器人')
    axes[0].plot(dates,[r['active_authors_including_bots'] for r in months],color='#7d8999',linestyle='--',label='包含机器人')
    axes[0].set_ylabel('作者身份数 / 月');axes[0].legend(frameon=False)
    axes[1].bar(dates,[r['first_observed_authors'] for r in months],width=20,color=COLORS['active_developers'])
    axes[1].set_ylabel('窗口内首次观察身份数')
    for ax in axes:decorate(ax,True);ax.set_ylim(bottom=0)
    save(fig,'02_active_authors','月度活跃作者与窗口内首次观察作者',
         '优先账号 ID，缺少账号时用邮件哈希；不等同于自然人数。“首次观察”不表示首次向 pandas 贡献。')

    fig,axes=plt.subplots(1,2,figsize=(12,5.6))
    annual=summary['annual'];x=np.arange(len(annual))
    for j,key in enumerate(['commit_count','issue_created','pr_created']):
        axes[0].bar(x+(j-1)*.24,[r[key] for r in annual],width=.22,color=COLORS[key],label=NAMES[key])
    axes[0].set_xticks(x,[r['year']+('（11个月）' if r['months']==11 else '') for r in annual])
    axes[0].set_ylabel('事件总数');axes[0].legend(frameon=False,fontsize=9)
    for key,source in [('commit_count','commits_per_month'),('issue_created','issues_per_month')]:
        axes[1].plot(x,[r[source] for r in annual],marker='o',color=COLORS[key],label=NAMES[key])
    axes[1].set_xticks(x,[r['year'] for r in annual]);axes[1].set_ylabel('按已观察月份计算的月均数');axes[1].legend(frameon=False)
    for ax in axes:decorate(ax);ax.set_ylim(bottom=0)
    save(fig,'03_annual_comparison','年度总量与可比月均活动',
         '2026 年仅含 1—11 月；左图总量不可直接视为完整年度同比，右图按各年实际月份数计算月均。')

    people=sorted([r for r in dataset['contributors'] if not r['is_bot']],key=lambda row:-row['commit_count'])
    top=people[:10];fig,axes=plt.subplots(1,2,figsize=(13,6))
    axes[0].barh(range(len(top)),[r['commit_count'] for r in top],color=COLORS['commit_count'])
    axes[0].set_yticks(range(len(top)),[r['display_name'] for r in top]);axes[0].invert_yaxis();axes[0].set_xlabel('研究期提交数')
    values=np.sort([r['commit_count'] for r in people]);fraction=np.r_[0,np.cumsum(values)/sum(values)]
    axes[1].plot(np.linspace(0,1,len(fraction)),fraction,color=COLORS['commit_count'],label='累计贡献曲线')
    axes[1].plot([0,1],[0,1],color='#8a95a3',linestyle='--',label='完全均等参考线')
    axes[1].set_xlabel('作者身份累计占比');axes[1].set_ylabel('提交累计占比');axes[1].legend(frameon=False)
    dist=summary['contributor_distribution'];axes[1].text(.05,.85,f"Top 10：{dist['top10_share']:.1%}\nGini：{dist['gini']:.3f}",transform=axes[1].transAxes)
    for ax in axes:decorate(ax)
    save(fig,'04_contributor_distribution','研究期贡献排名与集中程度（排除明确机器人）',
         '分母为研究期内非明确机器人提交；不是 Contributors API 的仓库历史累计贡献。')

    fig,ax=plt.subplots(figsize=(12,5.5))
    ax.plot(dates,[r['issue_created'] for r in months],label='研究期新建纯 Issue',color=COLORS['issue_created'])
    ax.plot(dates,[r['issue_closed'] for r in months],label='观察到的最后关闭时间计数',color='#596e8e')
    ax.set_ylabel('Issue 数 / 月');ax.legend(frameon=False);decorate(ax,True);ax.set_ylim(bottom=0)
    save(fig,'05_issue_creation_closure','纯 Issue 新增与可观察关闭量',
         '关闭量含研究期前创建的记录；仅据快照的最后 closed_at 计数，不含完整关闭/重开事件史，不用于重建积压。')

    def duration_chart(values,stat,stem,title,note):
        values=np.asarray([v for v in values if v is not None],dtype=float)
        fig,axes=plt.subplots(1,2,figsize=(12,5.5))
        transformed=np.log1p(values)
        axes[0].hist(transformed,bins=35,color=COLORS['commit_count'],alpha=.85)
        ticks=np.asarray([0,1,7,30,90,365,1000])
        ticks=ticks[ticks<=max(float(values.max()),1)*1.1]
        axes[0].set_xticks(np.log1p(ticks),[str(v) for v in ticks]);axes[0].set_xlabel('耗时（天，log(1+天数) 间距）');axes[0].set_ylabel('样本数')
        ordered=np.sort(values);indices=np.unique(np.linspace(0,len(values)-1,min(800,len(values))).astype(int))
        axes[1].plot(np.log1p(ordered[indices]),(indices+1)/len(values),color=COLORS['pr_created'])
        axes[1].set_xticks(np.log1p(ticks),[str(v) for v in ticks]);axes[1].set_xlabel('耗时（天，log(1+天数) 间距）');axes[1].set_ylabel('样本累计占比')
        axes[1].text(.05,.78,f"样本 n={stat['n']:,}\n中位数 {stat['median_days']:.2f} 天\nP90 {stat['p90_days']:.2f} 天",transform=axes[1].transAxes)
        for ax in axes:decorate(ax)
        save(fig,stem,title,note)
    duration_chart([r['days_to_close'] for r in dataset['issues']],summary['issue_duration'],
        '06_issue_duration','研究期新建纯 Issue 的可观察处理耗时',
        '仅统计截止前观察到最后关闭的创建队列；未关闭或截止后关闭的记录不填 0，闭合样本存在选择偏差。')

    fig,ax=plt.subplots(figsize=(12,6.5));labels=dataset['labels'][:12][::-1]
    ax.barh(range(len(labels)),[r['issue_count'] for r in labels],color=COLORS['issue_created'])
    ax.set_yticks(range(len(labels)),[r['label'] for r in labels]);ax.set_xlabel('带有该标签的纯 Issue 数');decorate(ax)
    save(fig,'07_issue_labels','研究期新建纯 Issue 的标签分布（前 12 项）',
         '标签为采集快照；同一 Issue 可含多个标签，标签计数相加可能超过 Issue 总数。Issue 不等同于 Bug。')

    fig,ax=plt.subplots(figsize=(12,5.5))
    ax.plot(dates,[r['pr_created'] for r in months],color=COLORS['pr_created'],label='新建 PR')
    ax.plot(dates,[r['pr_merged'] for r in months],color=COLORS['commit_count'],label='按 merged_at 计数的合并 PR')
    ax.legend(frameon=False);ax.set_ylabel('PR 数 / 月');ax.set_ylim(bottom=0);decorate(ax,True)
    save(fig,'08_pr_creation_merge','PR 创建与合并活动',
         '合并量包含研究期前创建而在研究期内合并的 PR；创建量与合并量不是同一创建队列。')
    duration_chart([r['days_to_merge'] for r in dataset['pulls']],summary['pr_merge_duration'],
        '09_pr_merge_duration','研究期创建并在截止前合并的 PR 耗时',
        '仅统计研究期创建、截止前有 merged_at 的 PR；未合并记录不填 0，未采审查评论不参与分析。')

    releases=dataset['releases'];fig,axes=plt.subplots(2,1,figsize=(12,6.5))
    for flag,label,marker,color in [(False,'正式版本','o',COLORS['pr_created']),(True,'预发布版本','^',COLORS['issue_created'])]:
        subset=[r for r in releases if r['prerelease']==flag]
        axes[0].scatter([datetime.fromisoformat(r['published_at']) for r in subset],[int(flag)]*len(subset),label=label,marker=marker,color=color,s=35)
    axes[0].set_yticks([0,1],['正式','预发布']);axes[0].set_ylim(-.5,1.5);axes[0].legend(frameon=False,loc='upper left');decorate(axes[0],True)
    gaps=[r['days_since_previous_in_window'] for r in releases[1:]]
    axes[1].bar(range(1,len(releases)),gaps,color=COLORS['release_count']);axes[1].set_xlabel('按发布时间排序的相邻版本序号');axes[1].set_ylabel('发布间隔（天）');decorate(axes[1])
    save(fig,'10_release_timeline','版本发布时间线与相邻发布间隔',
         '包含正式版本与预发布版本；首个研究期版本的前序间隔未计算，时间线依据 published_at。')

    windows=dataset['release_windows'];fig,axes=plt.subplots(1,2,figsize=(12,5.5))
    for ax,key,title,color in zip(axes,['commits','prs'],['提交活动','PR 创建活动'],[COLORS['commit_count'],COLORS['pr_created']]):
        before=np.asarray([r[key+'_before_7d']/7 for r in windows]);after=np.asarray([r[key+'_after_7d']/7 for r in windows])
        for a,b in zip(before,after):ax.plot([0,1],[a,b],color='#a6b1bf',alpha=.45,linewidth=.7)
        ax.plot([0,1],[before.mean(),after.mean()],color=color,linewidth=2.5,marker='o',label='各发布窗口均值')
        ax.set_xticks([0,1],['发布前 7 天','发布后 7 天']);ax.set_ylabel(title+'（条 / 天）');ax.legend(frameon=False);decorate(ax);ax.set_xlim(-.15,1.15)
    save(fig,'11_release_windows','发布前后活动的描述性比较',
         f'纳入 {len(windows)} 个完整前后窗口，排除发布当天；窗口可能重叠，灰线表示各次发布，不作因果或显著性结论。')

    fields=list(summary['correlations']);matrix=np.asarray([[summary['correlations'][a][b] for b in fields] for a in fields],dtype=float)
    fig,ax=plt.subplots(figsize=(8.7,6.6));image=ax.imshow(matrix,vmin=-1,vmax=1,cmap='RdBu_r')
    ax.set_xticks(range(len(fields)),[NAMES[k] for k in fields],rotation=20,ha='right')
    ax.set_yticks(range(len(fields)),[NAMES[k] for k in fields])
    for i in range(len(fields)):
        for j in range(len(fields)):ax.text(j,i,f'{matrix[i,j]:.2f}',ha='center',va='center',color='white' if abs(matrix[i,j])>.6 else '#203149')
    fig.colorbar(image,ax=ax,label='Pearson r',fraction=.046,pad=.05)
    save(fig,'12_monthly_correlations','47 个月观测指标的描述性相关性',
         '相关性不代表因果；共同时间趋势、计数结构和自相关均可能影响结果，不直接用于因果推断。')

    fig,axes=plt.subplots(2,2,figsize=(12,7.5))
    for i,key in enumerate(['commit_count','issue_created']):
        groups=[[r[key] for r in months if int(r['month'][5:])==j] for j in range(1,13)]
        axes[i,0].boxplot(groups,patch_artist=True,boxprops={'facecolor':COLORS[key],'alpha':.35},
                          medianprops={'color':'#203149'},widths=.55)
        axes[i,0].set_xticks(range(1,13),[f'{j}\nn={len(groups[j-1])}' for j in range(1,13)],fontsize=8)
        axes[i,0].set_xlabel('日历月份及样本数');axes[i,0].set_ylabel(NAMES[key]+' / 月');decorate(axes[i,0])
        acf=summary['autocorrelations'][key]
        axes[i,1].bar(range(1,len(acf)+1),acf,color=COLORS[key])
        axes[i,1].axhline(0,color='#a6b1bf',linewidth=.7)
        axes[i,1].set_xlabel('滞后月份');axes[i,1].set_ylabel('原始序列自相关');decorate(axes[i,1])
    save(fig,'13_calendar_autocorrelation','日历月份分布与自相关的探索性检查',
         '每个日历月仅有 3—4 个样本；趋势和样本量会影响分组与自相关，不能据此确认稳定季节性或显著周期。')
    return figures,font


if __name__=='__main__':
    import argparse
    from src.processing.build_analysis_data import load_saved_dataset
    from src.analysis.metrics import summarize
    root=Path(__file__).resolve().parents[2]
    parser=argparse.ArgumentParser(description='直接使用交付的分析 CSV 离线重画，无需 Token 和原始正文。')
    parser.add_argument('--analysis-dir',type=Path,default=root/'data/analysis')
    parser.add_argument('--figures-dir',type=Path,default=root/'results/figures')
    args=parser.parse_args()
    data=load_saved_dataset(args.analysis_dir)
    figures,_=render_all(data,summarize(data),args.figures_dir)
    print(f'已从分析 CSV 离线重画 {len(figures)} 张 PNG/SVG 图表。')
