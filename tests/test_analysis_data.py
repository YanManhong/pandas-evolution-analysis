import importlib.util
from pathlib import Path
import unittest
import tempfile

SCRIPT = Path(__file__).resolve().parents[1] / 'src/processing/build_analysis_data.py'


def commit(sha, date, identity=1, login='alice', actor_type='User', email='alice@example.test'):
    return {'sha': sha, 'commit': {'author': {'date': date, 'name': 'Author', 'email': email}},
            'author': None if identity is None else {'id': identity, 'login': login, 'type': actor_type}}


def issue(number, created, closed=None, pr=False, labels=None):
    result = {'number': number, 'created_at': created, 'closed_at': closed,
              'state': 'closed' if closed else 'open', 'labels': labels or []}
    if pr: result['pull_request'] = {'url': 'https://api.github.com/pulls/' + str(number)}
    return result


class AnalysisDataTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRIPT.exists(), '分析数据构建模块尚未实现')
        spec = importlib.util.spec_from_file_location('analysis_data', SCRIPT)
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)
        self.raw = {name: [] for name in ('commits', 'issues', 'pulls', 'releases')}
        self.start = '2024-01-01T00:00:00Z'
        self.end = '2024-03-01T00:00:00Z'

    def build(self):
        return self.m.build_dataset(self.raw, self.start, self.end)

    def test_months_are_continuous_and_cutoff_is_exclusive(self):
        self.raw['commits'] = [commit('a', self.start), commit('b', self.end)]
        result = self.build()
        self.assertEqual([r['month'] for r in result['monthly']], ['2024-01', '2024-02'])
        self.assertEqual([r['commit_count'] for r in result['monthly']], [1, 0])
        self.assertIsNone(result['monthly'][0]['issue_backlog'])
        self.assertEqual(result['scope']['forecast_columns'], ['commit_count', 'issue_created'])

    def test_bots_do_not_inflate_active_authors_but_remain_in_total_commits(self):
        self.raw['commits'] = [commit('a', self.start), commit('b', self.start),
                              commit('c', self.start, 2, 'robot[bot]', 'User'),
                              commit('d', self.start, 3, 'service', 'Bot')]
        row = self.build()['monthly'][0]
        self.assertEqual(row['commit_count'], 4)
        self.assertEqual(row['active_developers'], 1)
        self.assertEqual(row['bot_commit_count'], 2)

    def test_same_anonymous_email_is_one_identity_and_different_emails_are_distinct(self):
        self.raw['commits'] = [commit('a', self.start, None, email=' A@example.test '),
                              commit('b', self.start, None, email='a@example.test'),
                              commit('c', self.start, None, email='b@example.test')]
        result = self.build()
        self.assertEqual(result['monthly'][0]['active_developers'], 2)
        self.assertEqual(len(result['contributors']), 2)
        self.assertTrue(all('@' not in row['author_key'] for row in result['contributors']))

    def test_duplicate_commit_sha_is_counted_once(self):
        row = commit('a', self.start)
        self.raw['commits'] = [row, row]
        self.assertEqual(self.build()['monthly'][0]['commit_count'], 1)

    def test_old_issue_closures_are_included_and_prs_are_excluded_from_issues(self):
        self.raw['issues'] = [issue(1, '2023-01-01T00:00:00Z', '2024-01-03T00:00:00Z'),
                              issue(2, '2024-01-02T00:00:00Z', self.end),
                              issue(3, '2024-01-02T00:00:00Z', pr=True)]
        row = self.build()['monthly'][0]
        self.assertEqual(row['issue_created'], 1)
        self.assertEqual(row['issue_closed'], 1)
        self.assertEqual(len(self.build()['issues']), 1)

    def test_old_pr_merges_are_counted_but_not_added_to_creation_cohort(self):
        self.raw['pulls'] = [{'number': 1, 'created_at': '2023-01-01T00:00:00Z',
                              'merged_at': '2024-01-03T00:00:00Z'},
                             {'number': 2, 'created_at': self.start, 'merged_at': self.end}]
        result = self.build()
        self.assertEqual(result['monthly'][0]['pr_created'], 1)
        self.assertEqual(result['monthly'][0]['pr_merged'], 1)
        self.assertEqual(result['pulls'][0]['days_to_merge'], None)

    def test_unclosed_issue_duration_is_missing_instead_of_zero(self):
        self.raw['issues'] = [issue(1, self.start, '2024-01-03T00:00:00Z'),
                              issue(2, self.start), issue(3, self.start, self.end)]
        result = self.build()['issues']
        self.assertEqual(result[0]['days_to_close'], 2)
        self.assertIsNone(result[1]['days_to_close'])
        self.assertIsNone(result[2]['days_to_close'])
        self.assertEqual(result[1]['observation_days'], 60)

    def test_invalid_negative_duration_is_rejected(self):
        self.raw['issues'] = [issue(1, '2024-01-03T00:00:00Z', '2024-01-02T00:00:00Z')]
        with self.assertRaises(ValueError): self.build()

    def test_labels_count_each_issue_once_per_label(self):
        self.raw['issues'] = [issue(1, self.start, labels=[{'name': 'Bug'}, {'name': 'Bug'}, {'name': 'Docs'}]),
                              issue(2, self.start, pr=True, labels=[{'name': 'Bug'}])]
        self.assertEqual(self.build()['labels'], [{'label': 'Bug', 'issue_count': 1}, {'label': 'Docs', 'issue_count': 1}])

    def test_first_observed_authors_are_not_counted_again_in_later_months(self):
        self.raw['commits'] = [commit('a', self.start), commit('b', '2024-02-01T00:00:00Z')]
        result = self.build()
        self.assertEqual([r['first_observed_authors'] for r in result['monthly']], [1, 0])
        self.assertEqual([r['active_developers'] for r in result['monthly']], [1, 1])

    def test_saved_analysis_can_be_reloaded_without_losing_missing_values_or_booleans(self):
        self.raw['commits']=[commit('a',self.start)]
        self.raw['issues']=[issue(1,self.start),issue(2,self.start,self.start)]
        original=self.build()
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory);self.m.save_dataset(original,path)
            restored=self.m.load_saved_dataset(path)
        self.assertEqual(restored['monthly'][0]['commit_count'],1)
        self.assertIs(restored['monthly'][0]['is_complete_month'],True)
        self.assertIsNone(restored['monthly'][0]['issue_backlog'])
        self.assertIsNone(restored['issues'][0]['days_to_close'])
        self.assertEqual(restored['issues'][1]['days_to_close'],0)
        self.assertIs(restored['contributors'][0]['is_bot'],False)


if __name__ == '__main__': unittest.main()
