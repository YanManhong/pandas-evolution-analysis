"""预测图表与独立图文报告，不改写历史统计图。"""
from datetime import datetime
from html import escape
import numpy as np

from .core import TARGETS,FAMILIES,LABELS
from src.visualization.plot_results import configure,decorate
import matplotlib.pyplot as plt
from matplotlib import dates as mdates

NAMES={'commit_count':'月度 Commit 数','issue_created':'月度纯 Issue 新增数'}
COLORS={'naive':'#8291a5','moving_average':'#c57429','ses':'#159181','arima':'#3268cd'}


def render(monthly,tables,selections,directory):
    font=configure();directory.mkdir(parents=True,exist_ok=True);figures=[]
    def save(fig,stem,title,note):
        fig.suptitle(title,x=.08,ha='left',fontsize=15,fontweight='bold')
        fig.text(.08,.025,note,fontsize=9,color='#526278')
        fig.subplots_adjust(left=.09,right=.97,top=.89,bottom=.18,hspace=.55,wspace=.3)
        for extension in ('png','svg'):fig.savefig(directory/(stem+'.'+extension),dpi=180,facecolor='white')
        plt.close(fig);figures.append(dict(stem=stem,title=title,caption=note))
    dates=[datetime.fromisoformat(r['month']+'-01') for r in monthly]
    for target in TARGETS:
        future=[r for r in tables['future_selected'] if r['target']==target]
        xfuture=[datetime.fromisoformat(r['month']+'-01') for r in future]
        fig,(overview,ax)=plt.subplots(1,2,figsize=(13,6.3),gridspec_kw={'width_ratios':[1.35,1]})
        overview.plot(dates,[r[target] for r in monthly],color='#203149',label='历史观测',linewidth=1.6)
        winner=selections[target]['winner']
        overview.plot([dates[-1]]+xfuture,[monthly[-1][target]]+[r['prediction'] for r in future],
                      color=COLORS[winner],marker='.',linestyle='--',label='预选模型预测')
        overview.set_title('完整观测区间',loc='left');overview.set_ylabel('数量 / 月');overview.set_ylim(bottom=0)
        decorate(overview,True);overview.legend(frameon=False,fontsize=8)
        overview.xaxis.set_major_locator(mdates.YearLocator());overview.xaxis.set_major_formatter(mdates.DateFormatter('%Y'))
        ax.plot(dates[-4:],[r[target] for r in monthly[-4:]],color='#203149',label='历史观测',linewidth=1.8)
        ax.set_title('近期与未来三个月放大',loc='left')
        for family in FAMILIES:
            rows=[r for r in tables['future_all_models'] if r['target']==target and r['family']==family]
            ax.plot([dates[-1]]+xfuture,[monthly[-1][target]]+[r['prediction'] for r in rows],
                    color=COLORS[family],marker='o',linestyle='--',label=LABELS[family]+('（预先选定）' if rows[0]['selected_model'] else ''))
        ax.fill_between(xfuture,[r['reference_lower'] for r in future],[r['reference_upper'] for r in future],
                        color=COLORS[selections[target]['winner']],alpha=.15,label='选定模型的验证误差参考带')
        ax.axvline(xfuture[0],color='#7d899a',linestyle=':',linewidth=1)
        ax.set_ylabel('数量 / 月');ax.set_ylim(bottom=0);decorate(ax,True)
        ax.xaxis.set_major_locator(mdates.MonthLocator());ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
        ax.tick_params(axis='x',rotation=35,labelsize=8);ax.legend(frameon=False,ncol=2,fontsize=8)
        for date,row in zip(xfuture,future):
            ax.annotate(f"{row['prediction']:.1f}",(date,row['prediction']),xytext=(0,-20),textcoords='offset points',
                        ha='center',fontsize=8,bbox={'facecolor':'white','edgecolor':'none','alpha':.85,'pad':1.5},
                        arrowprops={'arrowstyle':'-','color':'#526278','linewidth':.5})
        save(fig,'future_'+target,NAMES[target]+'：历史观测与未来三个月估计',
             '2026-12 至 2027-02 为预测；模型按较早验证期选定。阴影来自验证误差，不保证未来覆盖概率。')
    fig,axes=plt.subplots(2,1,figsize=(12,8.3))
    for ax,target in zip(axes,TARGETS):
        actual=monthly[35:];x=[datetime.fromisoformat(r['month']+'-01') for r in actual]
        ax.plot(x,[r[target] for r in actual],color='#203149',marker='o',label='真实月度观测')
        for h,color in [(1,'#159181'),(2,'#c57429'),(3,'#3268cd')]:
            rows=[r for r in tables['test_predictions'] if r['target']==target and r['selected_model'] and r['horizon']==h]
            ax.plot([datetime.fromisoformat(r['forecast_month']+'-01') for r in rows],[r['prediction'] for r in rows],
                    marker='.',linestyle='--',color=color,label=f'提前 {h} 个月预测')
        ax.set_title(NAMES[target]+' · '+LABELS[selections[target]['winner']],loc='left')
        ax.set_ylim(bottom=0);decorate(ax);ax.xaxis.set_major_locator(mdates.MonthLocator(interval=2));ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
        ax.legend(frameon=False,fontsize=9,ncol=2);ax.set_ylabel('数量 / 月')
    save(fig,'test_selected','预先选定模型的外层滚动测试',
         '测试期：2025-12 至 2026-11；每个步长 10 个预测。各步长覆盖的月份不同，训练只使用预测起点前的数据。')
    fig,axes=plt.subplots(1,2,figsize=(12,6))
    for ax,target in zip(axes,TARGETS):
        x=np.arange(4)
        for index,horizon in enumerate((1,2,3)):
            metrics=[next(r for r in tables['test_metrics'] if r['target']==target and r['family']==family and r['horizon']==horizon) for family in FAMILIES]
            ax.bar(x+(index-1)*.24,[r['rmse'] for r in metrics],width=.22,label=f'提前 {horizon} 月')
        ax.set_ylim(0,max(r['rmse'] for r in tables['test_metrics'] if r['target']==target and r['horizon'] in (1,2,3))*1.3)
        ax.set_xticks(x,[LABELS[f] for f in FAMILIES],rotation=12);ax.set_title(NAMES[target],loc='left');ax.set_ylabel('RMSE（越低越好）');ax.legend(frameon=False);decorate(ax)
    save(fig,'test_model_comparison','四类模型在相同外层测试起点的预测误差',
         '配置与推荐模型在测试前冻结；展示测试结果不等于用测试集重新选模。每个模型、每个步长均为 10 个预测。')
    return figures,font


def write_report(directory,tables,metadata,figures):
    future=tables['future_selected'];metrics=[r for r in tables['test_metrics'] if r['horizon']==0]
    limitations=[
        '只有 47 个完整月份，验证期每个步长仅 9 个样本，外层测试每个步长仅 10 个；没有足够证据确认稳定季节性，因此不拟合季节 ARIMA 或深度学习模型。',
        '合并误差包含每个模型 30 个“起点—步长”预测对，月份和训练集有重叠，不是 30 个独立月份；不能据这些误差声称差异具有统计显著性。',
        '参考带为点预测加减相同步长验证绝对误差的 90% 经验分位数，下限截为 0。验证期也用于选模，且数据随时间变化，因此它不是有 90% 覆盖保证的概率预测区间。测试覆盖比例单独报告，不使用测试误差反过来放宽带宽。',
        '未来值是模型估计，不是已采集到的数据；真实活动峰值、社区政策或开发节奏改变可能使外推失效。模型只预测可观测 GitHub 活动，不预测软件质量、Bug 总量或市场前景。',
        'Commit 保留明确机器人，纯 Issue 排除 PR；历史数据口径及 API 可见性限制继承历史分析报告。未补采的审查评论和无法精确重建的历史积压不参与预测。',
        '所有点预测先截为非负数；评估使用完整浮点值，不先取整。MAPE 若任一真实值为 0 则整组不报告，同时保留 MAE/RMSE。',
    ]
    lines=['# pandas 开源项目趋势预测与回测报告','',
        '输入：2023-01 至 2026-11，共 47 个完整月。目标：月度 Commit 数和纯 Issue 新增数。',
        '', '## 实验设计','',
        '初始训练期为 2023-01 至 2024-12（24 个月）；验证期为 2025-01 至 2025-11。使用 9 个扩展训练起点，每次预测后续 1、2、3 个月，候选配置按验证期合并 RMSE 最小选择。',
        '', '外层测试期为 2025-12 至 2026-11：10 个扩展训练起点，每次完整预测 3 个月。每个模型、每个步长 10 次预测，合并为 30 对。较早测试月只有在其发生后才进入后续训练；不随机划分，测试期不调参、不更换推荐模型。',
        '', '移动平均候选窗口为 3、6、12 月，起点处均值用于三个步长；指数平滑在每个训练前缀内估计平滑参数。ARIMA 候选 (p,d,q) 见验证候选 CSV，d=0 带常数，d=1 无漂移，限制平稳与可逆。未收敛或无效候选不参与排名，错误原因保留。所有模型使用相同起点和步长。',
        '', '## 在验证期预先选定的配置','',
        '| 目标 | 沿用上月值 | 移动平均窗口 | 指数平滑 | ARIMA 阶数 | 预先推荐模型 |',
        '|---|---|---:|---|---|---|']
    for target in TARGETS:
        selected=metadata['selected_models'][target];chosen=selected['chosen']
        lines.append(f"| {NAMES[target]} | 是 | {chosen['moving_average']['window']} | 训练内估计 alpha | {tuple(chosen['arima']['order'])} | {LABELS[selected['winner']]} |")
    lines+=['','## 外层测试结果（合并 1—3 月步长）','',
        '| 目标 | 模型 | MAE | RMSE | MAPE | 参考带实际覆盖 | 验证期预选 |',
        '|---|---|---:|---:|---:|---:|---|']
    for row in metrics:
        mape='不适用' if row['mape_percent'] is None else f"{row['mape_percent']:.2f}%"
        lines.append(f"| {NAMES[row['target']]} | {LABELS[row['family']]} | {row['mae']:.2f} | {row['rmse']:.2f} | {mape} | {row['reference_band_coverage']:.1%} | {'是' if row['selected_model'] else ''} |")
    lines+=['','各步长单独的 MAE/RMSE/MAPE、样本数、负值截断数量和参考带覆盖比例见 test_metrics.csv；每个预测及训练截止月见 test_predictions.csv。','', '## 结果解读','']
    for target in TARGETS:
        rows=[r for r in metrics if r['target']==target]
        selected=next(r for r in rows if r['selected_model']);best=min(rows,key=lambda r:r['rmse'])
        naive=next(r for r in rows if r['family']=='naive');reduction=(1-selected['rmse']/naive['rmse'])*100 if naive['rmse'] else None
        comparison=f"相对于沿用上月值，预选模型 RMSE {'降低' if reduction>=0 else '增加'} {abs(reduction):.1f}%。" if reduction is not None else ''
        lines.append(f"- {NAMES[target]}：验证期预选 {LABELS[selected['family']]}，测试 RMSE {selected['rmse']:.2f}；测试集上误差最低的是 {LABELS[best['family']]}（{best['rmse']:.2f}）。{comparison}不使用此测试排名重新选模。")
        lines.append(f"- {NAMES[target]}的验证误差参考带在外层测试中只覆盖 {selected['reference_band_coverage']:.1%} 的观测，明显低于 90%；这表明验证误差不能充分代表后期波动，未来参考范围可能偏窄，不能据其声称可靠的 90% 预测覆盖。")
    failures=[r for r in tables['validation_candidates'] if r['status']!='ok']
    lines+=['',f'验证候选配置共 {len(tables["validation_candidates"])} 个，其中 {len(failures)} 个被排除；原因见 validation_candidates.csv。初始化警告和每次最终参数保存在验证/测试明细及 forecast_manifest.json。','',
        '## 未来三个月预测（全 47 月重新拟合预选配置）','',
        '| 目标 | 月份 | 点预测 | 验证误差参考下限 | 参考上限 | 模型 |',
        '|---|---|---:|---:|---:|---|']
    for row in future:
        lines.append(f"| {NAMES[row['target']]} | {row['month']} | {row['prediction']:.1f} | {row['reference_lower']:.1f} | {row['reference_upper']:.1f} | {LABELS[row['family']]} |")
    lines+=['','点预测为数量的浮点估计，三个未来月份均不是观测值。完整精度见 future_selected.csv；四类模型全部结果见 future_all_models.csv。','', '## 图表','']
    for figure in figures:
        lines += [f"### {figure['title']}",'',f"![{figure['title']}](figures/{figure['stem']}.png)",'',figure['caption'],'']
    lines+=['## 解释边界','']+['- '+item for item in limitations]+[
        '', '## 文件与复现','',
        '- validation_candidates.csv：全部验证候选、失败原因和选择标记。',
        '- validation_predictions.csv / test_predictions.csv：起点、训练截止、步长、观测、原始与非负预测、参数和警告。',
        '- test_metrics.csv：合并步长（horizon=0）及 1、2、3 月步长指标。',
        '- future_selected.csv / future_all_models.csv：未来估计；is_observed=False。',
        '- forecast_manifest.json：输入、代码、输出哈希，依赖版本，配置、参考带规则和拟合诊断。',
        '', '```powershell','python -m src.forecasting.run_forecast','python -m unittest discover -s tests','```','',
        '本机使用项目 .forecast-deps 隔离依赖；交付 ZIP 不携带依赖环境。其他机器可在现有虚拟环境按 requirements-forecast.txt 安装。无需 Token、原始 JSON 正文、Git 缓存或联网重新采集。',
        '', '实现接口参考：[statsmodels ARIMA](https://www.statsmodels.org/stable/generated/statsmodels.tsa.arima.model.ARIMA.html)、[简单指数平滑](https://www.statsmodels.org/stable/generated/statsmodels.tsa.holtwinters.SimpleExpSmoothing.html)。',
        '', '本报告完成预测实验与图表；最终课程论文、答辩和团队协作记录仍需整理。']
    (directory/'forecast_report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    # 用标准库生成完整离线 HTML，避免引入额外 Markdown 渲染依赖。
    content=[];in_table=False;in_code=False
    for line in lines:
        if line.startswith('```'):
            if in_table:content.append('</tbody></table>');in_table=False
            content.append('</code></pre>' if in_code else '<pre><code>');in_code=not in_code;continue
        if in_code:content.append(escape(line)+'\n');continue
        if line.startswith('|'):
            cells=[cell.strip() for cell in line.strip('|').split('|')]
            if all(set(cell)<=set('-: ') for cell in cells):continue
            if not in_table:content.append('<table><tbody>');in_table=True
            content.append('<tr>'+''.join('<td>'+escape(cell)+'</td>' for cell in cells)+'</tr>');continue
        if in_table:content.append('</tbody></table>');in_table=False
        if line.startswith('!['):
            alt,src=line[2:].split('](',1);content.append(f'<img alt="{escape(alt)}" src="{escape(src[:-1])}">')
        elif line.startswith('#'):
            level=len(line)-len(line.lstrip('#'));content.append(f'<h{level}>'+escape(line[level:].strip())+f'</h{level}>')
        elif line:content.append('<p>'+escape(line)+'</p>')
    page='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>pandas 趋势预测与回测</title><style>body{font:16px/1.8 "Microsoft YaHei",sans-serif;background:#f5f7fa;color:#203149;margin:0}main{max-width:1200px;margin:auto;padding:32px}img{max-width:100%;background:white}table{border-collapse:collapse;width:100%;background:white;font-size:14px}td{padding:9px;border-bottom:1px solid #dce2eb}tr:first-child{font-weight:bold;background:#e9eef5}pre{background:#e9eef5;padding:16px;overflow:auto}h2{margin-top:38px}</style><main>'
    page+=''.join(content)+'</main></html>'
    (directory/'forecast_report.html').write_text(page,encoding='utf-8')
