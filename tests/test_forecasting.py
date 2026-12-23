import csv
import importlib
import math
from pathlib import Path
import tempfile
import unittest


class ForecastTests(unittest.TestCase):
    def module(self):
        self.assertTrue((Path(__file__).parents[1]/'src/forecasting/core.py').exists(), '预测核心尚未实现')
        return importlib.import_module('src.forecasting.core')

    def test_metrics_hand_calculation_and_zero_mape(self):
        m=self.module()
        result=m.score([2,4],[1,6])
        self.assertAlmostEqual(result['mae'],1.5)
        self.assertAlmostEqual(result['rmse'],math.sqrt(2.5))
        self.assertAlmostEqual(result['mape_percent'],50)
        self.assertIsNone(m.score([0,4],[1,6])['mape_percent'])

    def test_multi_step_moving_average_uses_training_window_only(self):
        m=self.module()
        result=m.forecast([1,2,3,4,5],{'family':'moving_average','window':3},3)
        self.assertEqual(result['predictions'],[4,4,4])

    def test_last_value_forecast(self):
        self.assertEqual(self.module().forecast([2,7,9],{'family':'naive'},3)['predictions'],[9,9,9])

    def test_constant_series_smoothing_and_arima_remain_constant(self):
        m=self.module()
        for spec in [{'family':'ses'},{'family':'arima','order':[0,1,0]}]:
            result=m.forecast([10.0]*30,spec,3)
            for value in result['predictions']:self.assertAlmostEqual(value,10,places=3)

    def test_fitted_random_walk_forecast_matches_last_observation(self):
        result=self.module().forecast([9.,11.]*15,{'family':'arima','order':[0,1,0]},3)
        for value in result['predictions']:self.assertAlmostEqual(value,11,places=6)
        self.assertIn('sigma2',result['parameters'])

    def test_all_failed_candidates_are_not_silently_replaced(self):
        m=self.module()
        with self.assertRaisesRegex(RuntimeError,'arima'):
            m.select_models(list(range(47)),[str(i) for i in range(47)],
                            candidates=[{'family':'arima','order':[0,-1,0]}])

    def test_pipeline_rejects_modified_monthly_input_before_writing_results(self):
        path=Path(__file__).parents[1]/'src/forecasting/run_forecast.py'
        self.assertTrue(path.exists(),'预测入口尚未实现')
        run=importlib.import_module('src.forecasting.run_forecast').run
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'data/analysis').mkdir(parents=True);(root/'results/reports').mkdir(parents=True)
            (root/'data/analysis/monthly_metrics.csv').write_text('changed',encoding='utf-8')
            (root/'results/reports/analysis_manifest.json').write_text('{"analysis_inputs":{"monthly_metrics.csv":{"sha256":"wrong"}}}',encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError,'SHA'):run(root)
            self.assertFalse((root/'results/forecast').exists())

    def test_backtest_passes_only_prefix_to_model_and_all_horizons(self):
        m=self.module();seen=[]
        def predictor(values,spec,horizon):
            seen.append(list(values))
            return {'predictions':[float(values[-1])]*horizon,'raw_predictions':[float(values[-1])]*horizon,'warnings':[],'parameters':{}}
        values=list(range(47));months=[f'm{i}' for i in range(47)]
        rows=m.backtest(values,months,{'family':'naive'},35,47,predictor=predictor)
        self.assertEqual(len(rows),30)
        self.assertEqual([len(x) for x in seen],list(range(35,45)))
        for row in rows:
            self.assertEqual(row['prediction'],row['train_count']-1)
            self.assertEqual(row['actual'],row['train_count']+row['horizon']-1)

    def test_test_future_change_does_not_change_earlier_origin_forecast(self):
        m=self.module();values=list(range(1,48));months=[f'm{i}' for i in range(47)]
        first=m.backtest(values,months,{'family':'moving_average','window':3},35,47)
        values[40]=99999
        second=m.backtest(values,months,{'family':'moving_average','window':3},35,47)
        self.assertEqual([r['prediction'] for r in first if r['train_count']==35],
                         [r['prediction'] for r in second if r['train_count']==35])

    def test_reference_band_uses_validation_errors_not_test_actuals(self):
        m=self.module()
        validation=[{'horizon':h,'actual':10.0,'prediction':10.0+e} for h in [1,2,3] for e in [1,2,3]]
        bands=m.reference_widths(validation)
        self.assertEqual(bands,{1:3.0,2:3.0,3:3.0})

    def test_negative_and_missing_month_inputs_are_rejected(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'months.csv'
            path.write_text('month,commit_count,issue_created,is_complete_month\n2023-01,-1,1,True\n',encoding='utf-8')
            with self.assertRaises(ValueError):m.read_monthly(path)
            path.write_text('month,commit_count,issue_created,is_complete_month\n2023-01,1,1,True\n2023-03,1,1,True\n',encoding='utf-8')
            with self.assertRaises(ValueError):m.read_monthly(path)

    def test_selection_uses_validation_only_and_scores_failed_candidates_explicitly(self):
        m=self.module();months=[f'm{i}' for i in range(47)]
        a=m.select_models(list(range(47)),months,candidates=[{'family':'naive'},{'family':'moving_average','window':3}])
        b=m.select_models(list(range(35))+[9999]*12,months,candidates=[{'family':'naive'},{'family':'moving_average','window':3}])
        self.assertEqual(a,b)


if __name__=='__main__':unittest.main()
