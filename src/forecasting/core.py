"""无文件副作用的预测核心；每次拟合只接收当时已观察的训练前缀。"""
from __future__ import annotations

import csv
import json
from pathlib import Path
import sys
import warnings

# 本机可使用项目隔离依赖；普通环境按 requirements-forecast.txt 安装也可。
_local = Path(__file__).resolve().parents[2] / '.forecast-deps'
if _local.is_dir() and str(_local) not in sys.path:
    sys.path.insert(0, str(_local))

import numpy as np

TARGETS = ('commit_count', 'issue_created')
FAMILIES = ('naive', 'moving_average', 'ses', 'arima')
LABELS = {'naive':'沿用上月值', 'moving_average':'移动平均', 'ses':'简单指数平滑', 'arima':'ARIMA'}


def next_month(month):
    year, number = map(int, month.split('-'))
    return f'{year + (number == 12):04d}-{1 if number == 12 else number + 1:02d}'


def read_monthly(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    if not rows:
        raise ValueError('月度输入为空。')
    for index, row in enumerate(rows):
        month = row['month']
        year, number = map(int, month.split('-'))
        if not 1 <= number <= 12 or month != f'{year:04d}-{number:02d}':
            raise ValueError('月份格式错误。')
        if index and month != next_month(rows[index-1]['month']):
            raise ValueError('月份缺失、重复或顺序错误；不允许自动补零。')
        if row.get('is_complete_month', '').casefold() != 'true':
            raise ValueError('不能使用未完成月份。')
        for field in TARGETS:
            value = float(row[field])
            if not np.isfinite(value) or value < 0 or value != int(value):
                raise ValueError('目标必须是非负整数且不能缺失。')
            row[field] = int(value)
    return rows


def score(actual, predicted):
    actual, predicted = np.asarray(actual, dtype=float), np.asarray(predicted, dtype=float)
    if not len(actual) or actual.shape != predicted.shape or not np.isfinite(actual).all() or not np.isfinite(predicted).all():
        raise ValueError('评价输入为空、长度不匹配或不是有限数值。')
    error = predicted - actual
    zeros = int(np.sum(actual == 0))
    return dict(n=int(len(actual)), mae=float(np.mean(np.abs(error))),
                rmse=float(np.sqrt(np.mean(error**2))),
                mape_percent=None if zeros else float(np.mean(np.abs(error/actual))*100),
                zero_actual_count=zeros)


def model_id(spec):
    if spec['family'] == 'moving_average': return 'ma_' + str(spec['window'])
    if spec['family'] == 'arima': return 'arima_' + '_'.join(map(str, spec['order']))
    return spec['family']


def default_candidates():
    return ([{'family':'naive'}] + [{'family':'moving_average', 'window':n} for n in (3,6,12)]
            + [{'family':'ses'}]
            + [{'family':'arima', 'order':list(order)} for order in
               [(0,0,0),(1,0,0),(0,0,1),(1,0,1),(2,0,0),(0,0,2),(0,1,0),(1,1,0),(0,1,1),(1,1,1)]])


def forecast(values, spec, horizon=3):
    values = np.asarray(values, dtype=float)
    if not len(values) or not np.isfinite(values).all() or np.any(values < 0) or horizon < 1:
        raise ValueError('训练数据或预测步长无效。')
    family = spec['family']; parameters = {}; notices = []
    if family in ('ses','arima') and np.ptp(values) == 0:
        # 零方差位于方差参数边界，数值 MLE 可能不收敛；使用常数序列的解析极限。
        predictions = np.repeat(values[-1], horizon)
        parameters = {'constant_series_level':float(values[-1]), 'variance':0.0}
        notices = ['Constant training series: deterministic limiting forecast; no numerical optimization.']
    elif family == 'naive':
        predictions = np.repeat(values[-1], horizon)
    elif family == 'moving_average':
        window = spec['window']
        if not 1 <= window <= len(values): raise ValueError('移动平均窗口超出训练长度。')
        # 预测起点处的最近 k 月均值用于全部步长，不把预测当成新观测。
        predictions = np.repeat(np.mean(values[-window:]), horizon)
    elif family in ('ses', 'arima'):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            if family == 'ses':
                from statsmodels.tsa.holtwinters import SimpleExpSmoothing
                fit = SimpleExpSmoothing(values, initialization_method='estimated').fit(optimized=True)
                if hasattr(fit, 'mle_retvals') and fit.mle_retvals is not None and not fit.mle_retvals.get('success', True):
                    raise RuntimeError('指数平滑优化未收敛。')
                parameters = {key:float(fit.params[key]) for key in ('smoothing_level', 'initial_level')}
            else:
                from statsmodels.tsa.arima.model import ARIMA
                order = tuple(spec['order'])
                # d=0 包含常数；d=1 不含漂移，候选规则在查看测试结果前固定。
                fit = ARIMA(values, order=order, trend='c' if order[1] == 0 else 'n',
                            enforce_stationarity=True, enforce_invertibility=True).fit(method_kwargs={'maxiter':300})
                if not fit.mle_retvals.get('converged', False): raise RuntimeError('ARIMA 优化未收敛。')
                parameters = {key:float(value) for key,value in zip(fit.param_names, fit.params)}
            predictions = np.asarray(fit.forecast(horizon), dtype=float)
            notices = sorted({str(w.message) for w in caught})
    else:
        raise ValueError('未知模型类型。')
    if len(predictions) != horizon or not np.isfinite(predictions).all():
        raise RuntimeError('模型返回无效预测。')
    return dict(predictions=np.maximum(predictions, 0).tolist(), raw_predictions=predictions.tolist(),
                parameters=parameters, warnings=notices)


def backtest(values, months, spec, start=35, stop=47, horizon=3, predictor=None):
    if len(values) != len(months) or not 1 <= start < stop <= len(values) or stop-start < horizon:
        raise ValueError('回测边界或长度错误。')
    predictor = predictor or forecast
    rows = []
    for origin in range(start, stop-horizon+1):
        result = predictor(values[:origin], spec, horizon)
        for step in range(1, horizon+1):
            rows.append(dict(model=model_id(spec), family=spec['family'], train_count=origin,
                train_start=months[0], train_end=months[origin-1], forecast_month=months[origin+step-1],
                horizon=step, actual=float(values[origin+step-1]), prediction=result['predictions'][step-1],
                raw_prediction=result['raw_predictions'][step-1],
                parameters=json.dumps(result['parameters'], sort_keys=True),
                warnings=json.dumps(result['warnings'], ensure_ascii=False)))
    return rows


def reference_widths(rows):
    """每个步长的验证绝对误差经验分位数；不是有覆盖保证的概率区间。"""
    return {h:float(np.quantile([abs(r['actual']-r['prediction']) for r in rows if r['horizon']==h],
                               .90, method='higher')) for h in (1,2,3)}


def select_models(values, months, candidates=None):
    # 显式截断：任何候选比较都不接触最后 12 个测试月。
    values, months = values[:35], months[:35]
    if len(values) != 35: raise ValueError('验证选模需要最初 35 个月。')
    candidates = default_candidates() if candidates is None else candidates
    leaderboard, details, chosen = [], [], {}
    for spec in candidates:
        try:
            rows = backtest(values, months, spec, 24,35)
            metrics = score([r['actual'] for r in rows], [r['prediction'] for r in rows])
            leaderboard.append(dict(model=model_id(spec), family=spec['family'], status='ok', error='',
                                    spec=spec, **metrics))
            details.extend(rows)
        except (ValueError, RuntimeError, np.linalg.LinAlgError) as error:
            leaderboard.append(dict(model=model_id(spec),family=spec['family'],status='failed',
                                    error=str(error),spec=spec))
    for family in dict.fromkeys(spec['family'] for spec in candidates):
        valid = [r for r in leaderboard if r['family']==family and r['status']=='ok']
        if not valid: raise RuntimeError(f'{family} 所有验证候选失败，不能静默替换。')
        chosen[family] = min(valid, key=lambda row:(row['rmse'],row['model']))['spec']
    valid = [r for r in leaderboard if r['status']=='ok']
    winner = min(valid, key=lambda row:(row['rmse'],row['model']))['family']
    return dict(chosen=chosen,winner=winner,leaderboard=leaderboard,validation_details=details)
