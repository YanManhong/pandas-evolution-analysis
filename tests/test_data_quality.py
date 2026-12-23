"""验证月度计数的日期边界、缺失值口径和预测字段限制。"""
import csv
import importlib.util
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'src/collection/data_quality.py'


class MonthlyTests(unittest.TestCase):
    def load_quality(self):
        self.assertTrue(SCRIPT.exists(), '尚未实现数据质量与月度汇总模块')
        spec = importlib.util.spec_from_file_location('quality', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def write_csv(self, root, name, fields, rows):
        with (root / 'processed' / (name + '.csv')).open('w', encoding='utf-8', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    def test_monthly_series_excludes_pr_from_issues_and_future_information(self):
        quality = self.load_quality()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'processed').mkdir()
            self.write_csv(root, 'commits', ['sha', 'date'], [{'sha': 'a', 'date': '2024-01-01T00:00:00Z'}])
            self.write_csv(root, 'issues', ['issue_number', 'created_at', 'is_pull_request', 'closed_at', 'comments'], [
                {'issue_number': 1, 'created_at': '2024-01-02T00:00:00Z', 'is_pull_request': False,
                 'closed_at': '2025-01-01T00:00:00Z', 'comments': 99},
                {'issue_number': 2, 'created_at': '2024-01-02T00:00:00Z', 'is_pull_request': True}])
            self.write_csv(root, 'pull_requests', ['pr_number', 'created_at', 'review_comments'], [
                {'pr_number': 2, 'created_at': '2024-01-02T00:00:00Z', 'review_comments': ''}])
            self.write_csv(root, 'releases', ['tag_name', 'published_at'], [
                {'tag_name': 'v1', 'published_at': '2024-03-01T00:00:00Z'}])
            quality.build_monthly_metrics(root, '2024-01-01T00:00:00Z', '2024-03-01T00:00:00Z')
            with (root / 'processed/monthly_metrics.csv').open(encoding='utf-8', newline='') as f:
                rows = list(csv.DictReader(f))
            self.assertEqual([r['month'] for r in rows], ['2024-01', '2024-02'])
            self.assertEqual([int(rows[0][key]) for key in ['commits', 'issues_opened', 'prs_opened', 'releases']], [1, 1, 1, 0])
            self.assertEqual([int(rows[1][key]) for key in ['commits', 'issues_opened', 'prs_opened', 'releases']], [0, 0, 0, 0])
            self.assertFalse({'comments', 'review_comments', 'state', 'contributors'} & set(rows[0]))

    def test_missing_input_does_not_become_a_zero_series(self):
        quality = self.load_quality()
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                quality.build_monthly_metrics(Path(directory), '2024-01-01T00:00:00Z', '2024-02-01T00:00:00Z')

    def test_partial_month_is_identified(self):
        quality = self.load_quality()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'processed').mkdir()
            for name, fields in [('commits', ['sha', 'date']), ('issues', ['issue_number', 'created_at', 'is_pull_request']),
                    ('pull_requests', ['pr_number', 'created_at']), ('releases', ['tag_name', 'published_at'])]:
                self.write_csv(root, name, fields, [])
            quality.build_monthly_metrics(root, '2024-01-15T00:00:00Z', '2024-02-01T00:00:00Z')
            with (root / 'processed/monthly_metrics.csv').open(encoding='utf-8', newline='') as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(rows[0]['is_complete_month'], 'False')

    def test_report_exposes_cross_table_mismatch_and_missing_reviews(self):
        quality = self.load_quality()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'processed').mkdir()
            self.write_csv(root, 'commits', ['sha', 'date'], [])
            self.write_csv(root, 'issues', ['issue_number', 'created_at', 'is_pull_request', 'closed_at'], [])
            self.write_csv(root, 'pull_requests', ['pr_number', 'created_at', 'closed_at', 'review_comments', 'review_comments_status'], [
                {'pr_number': 2, 'created_at': '2024-01-02T00:00:00Z', 'closed_at': '2024-03-01T00:00:00Z',
                 'review_comments': '', 'review_comments_status': 'not_collected'}])
            self.write_csv(root, 'releases', ['tag_name', 'published_at'], [])
            self.write_csv(root, 'contributors', ['contributor_key', 'type', 'scope'], [
                {'contributor_key': 'user:1', 'type': 'User', 'scope': 'repository_lifetime_snapshot'}])
            quality.build_monthly_metrics(root, '2024-01-01T00:00:00Z', '2024-02-01T00:00:00Z')
            report = quality.write_quality_report(root, '2024-01-01T00:00:00Z', '2024-02-01T00:00:00Z')
            self.assertEqual(report['status'], 'failed')
            self.assertEqual(report['cross_table']['pulls_missing_from_issues'], ['2'])
            self.assertEqual(report['review_comments']['not_collected'], 1)
            self.assertEqual(report['snapshot_fields']['pulls_closed_after_cutoff'], 1)
            self.write_csv(root, 'issues', ['issue_number', 'created_at', 'is_pull_request', 'closed_at'], [
                {'issue_number': 2, 'created_at': '2024-01-02T00:00:00Z', 'is_pull_request': True}])
            quality.build_monthly_metrics(root, '2024-01-01T00:00:00Z', '2024-02-01T00:00:00Z')
            report = quality.write_quality_report(root, '2024-01-01T00:00:00Z', '2024-02-01T00:00:00Z')
            self.assertEqual(report['status'], 'passed_with_limitations')
            self.assertTrue(all(report['checks'].values()))


if __name__ == '__main__':
    unittest.main()
