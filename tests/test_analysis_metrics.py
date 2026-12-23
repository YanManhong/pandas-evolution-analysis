import importlib.util
from pathlib import Path
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'src/analysis/metrics.py'


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRIPT.exists(), '统计模块尚未实现')
        spec = importlib.util.spec_from_file_location('analysis_metrics', SCRIPT)
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)

    def test_gini_matches_hand_calculated_distribution(self):
        self.assertAlmostEqual(self.m.gini([1, 1, 2]), 1/6)
        self.assertEqual(self.m.gini([2, 2, 2]), 0)
        self.assertIsNone(self.m.gini([]))

    def test_duration_summary_excludes_missing_instead_of_treating_as_zero(self):
        result = self.m.duration_summary([None, 2, 4, 6])
        self.assertEqual(result['n'], 3)
        self.assertEqual(result['median_days'], 4)

    def test_constant_series_has_no_defined_correlation(self):
        self.assertIsNone(self.m.pearson([1, 1, 1], [1, 2, 3]))
        self.assertAlmostEqual(self.m.pearson([1, 2, 3], [2, 4, 6]), 1)

    def test_autocorrelation_uses_the_full_series_mean(self):
        values=self.m.autocorrelation([1,2,3,4],3)
        self.assertEqual(len(values),3)
        for actual,expected in zip(values,[.25,-.3,-.45]):self.assertAlmostEqual(actual,expected)


if __name__ == '__main__': unittest.main()
