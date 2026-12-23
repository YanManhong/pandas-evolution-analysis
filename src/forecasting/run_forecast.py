"""运行：python -m src.forecasting.run_forecast；只读已核验月度表。"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
from pathlib import Path
import csv

from .core import (TARGETS, FAMILIES, LABELS, read_monthly, select_models, model_id,
                   backtest, reference_widths, score, forecast, next_month)


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def write_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)


def evaluate(rows, widths):
    results=[]
    for horizon in (0,1,2,3):
        group=[r for r in rows if horizon==0 or r['horizon']==horizon]
        metrics=score([r['actual'] for r in group],[r['prediction'] for r in group])
        covered=sum(max(0,r['prediction']-widths[r['horizon']])<=r['actual']<=r['prediction']+widths[r['horizon']] for r in group)
        results.append(dict(horizon=horizon,**metrics,reference_band_coverage=covered/len(group),
                            negative_raw_predictions=sum(r['raw_prediction']<0 for r in group)))
    return results


def run(root):
    root=Path(root);source=root/'data/analysis/monthly_metrics.csv'
    analysis_manifest=root/'results/reports/analysis_manifest.json'
    manifest=json.loads(analysis_manifest.read_text(encoding='utf-8'))
    if digest(source)!=manifest['analysis_inputs']['monthly_metrics.csv']['sha256']:
        raise RuntimeError('月度表 SHA256 与已核验分析清单不一致，停止预测。')
    if not all(manifest['checks'].values()) or manifest['git_verification']['status']!='passed':
        raise RuntimeError('历史分析或 Git 核验未通过。')
    monthly=read_monthly(source);months=[r['month'] for r in monthly]
    if len(months)!=47 or months[0]!='2023-01' or months[-1]!='2026-11':
        raise ValueError('当前方案固定为 2023-01 至 2026-11 共 47 个月；变更数据需重新设计回测。')
    tables={key:[] for key in ['validation_candidates','validation_predictions','test_predictions','test_metrics',
                              'future_all_models','future_selected']}
    selections={};fits={}
    future_months=[];month=months[-1]
    for _ in range(3):
        month=next_month(month);future_months.append(month)
    for target in TARGETS:
        print(f'{target}: 仅使用最初 35 个月进行验证选参 ...',flush=True)
        values=[r[target] for r in monthly]
        selection=select_models(values,months)
        winner=selection['winner'];chosen=selection['chosen']
        print(f'{target}: 冻结配置 {chosen}；验证期推荐 {winner}；开始外层测试 ...',flush=True)
        selections[target]=dict(winner=winner,chosen=chosen,reference_widths={})
        for row in selection['leaderboard']:
            tables['validation_candidates'].append(dict(target=target,**{k:v for k,v in row.items() if k!='spec'},
                spec=json.dumps(row['spec'],sort_keys=True),
                selected_configuration=row['status']=='ok' and row['spec']==chosen[row['family']]))
        for row in selection['validation_details']:
            tables['validation_predictions'].append(dict(target=target,**row))
        fits[target]={}
        for family in FAMILIES:
            spec=chosen[family];identifier=model_id(spec)
            validation=[r for r in selection['validation_details'] if r['model']==identifier]
            widths=reference_widths(validation)
            selections[target]['reference_widths'][family]=widths
            tested=backtest(values,months,spec,35,47)
            for row in tested:
                width=widths[row['horizon']]
                tables['test_predictions'].append(dict(target=target,**row,selected_model=family==winner,
                    reference_lower=max(0,row['prediction']-width),reference_upper=row['prediction']+width))
            for metrics in evaluate(tested,widths):
                tables['test_metrics'].append(dict(target=target,family=family,model=identifier,
                                                   selected_model=family==winner,**metrics))
            fitted=forecast(values,spec,3)
            fits[target][family]={key:fitted[key] for key in ('parameters','warnings')}
            for step,month in enumerate(future_months,1):
                point=fitted['predictions'][step-1];width=widths[step]
                row=dict(target=target,month=month,horizon=step,family=family,model=identifier,
                    selected_model=family==winner,train_start=months[0],train_end=months[-1],
                    prediction=point,raw_prediction=fitted['raw_predictions'][step-1],
                    reference_lower=max(0,point-width),reference_upper=point+width,
                    reference_validation_n=9,is_observed=False)
                tables['future_all_models'].append(row)
                if family==winner:tables['future_selected'].append(row)
        print(f'{target}: 完成测试及未来三个月预测。',flush=True)
    # 所有模型和输入门禁通过后才写正式输出，避免半份结果混入正式报告。
    output=root/'results/forecast';output.mkdir(parents=True,exist_ok=True)
    for name,rows in tables.items():write_csv(output/(name+'.csv'),rows)
    metadata=dict(generated_at=datetime.now(timezone.utc).isoformat(),
        data_start=months[0],data_end=months[-1],observed_months=47,
        initial_training=['2023-01','2024-12'],validation=['2025-01','2025-11'],test=['2025-12','2026-11'],
        validation_origins=9,test_origins=10,horizons=[1,2,3],selection_metric='validation_pooled_rmse',
        point_selection_uses_test=False,expanding_training=True,overlapping_predictions=True,
        candidate_arima_trend='constant when d=0; no drift when d=1; non-seasonal',
        reference_band='point +/- horizon-specific validation absolute error 90% quantile (higher); lower clipped at zero; not a guaranteed probability interval',
        reference_band_uses_test=False,negative_handling='clip to zero consistently in validation, test and future; evaluate before rounding',
        mape_zero_handling='entire group MAPE missing if any actual is zero',
        source_sha256=digest(source),analysis_manifest_sha256=digest(analysis_manifest),
        selected_models=selections,final_fit_diagnostics=fits,
        environment={name:importlib.metadata.version(name) for name in ['numpy','scipy','matplotlib','statsmodels','pandas','patsy']},
        code_sha256={p.name:digest(p) for p in sorted((root/'src/forecasting').glob('*.py'))})
    from .reporting import render,write_report
    figures,font=render(monthly,tables,selections,output/'figures')
    metadata['chinese_font']=font
    write_report(output,tables,metadata,figures)
    metadata['output_sha256']={p.relative_to(output).as_posix():digest(p) for p in sorted(output.rglob('*'))
                               if p.is_file() and p.name!='forecast_manifest.json'}
    (output/'forecast_manifest.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf-8')
    print(f'预测报告：{output / "forecast_report.html"}',flush=True)
    return metadata


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[2])
    run(parser.parse_args().root)
