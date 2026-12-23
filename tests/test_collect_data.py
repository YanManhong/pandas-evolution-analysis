"""离线回归测试：只替换 HTTP 边界，不连接 GitHub、不需要 Token。"""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import requests

SCRIPT = Path(__file__).resolve().parents[1] / 'src' / 'collection' / 'collect_data.py'
spec = importlib.util.spec_from_file_location('collector', SCRIPT)
collector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)

quality_spec = importlib.util.spec_from_file_location('data_quality', SCRIPT.with_name('data_quality.py'))


def response(status=200, body=None, headers=None):
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps(body if body is not None else {}).encode()
    result.headers.update(headers or {})
    result.url = 'https://api.github.com/repos/pandas-dev/pandas'
    return result


class ClientTests(unittest.TestCase):
    def test_success_with_zero_remaining_is_not_discarded(self):
        client = collector.GitHubClient(max_retries=0)
        with patch.object(client.session, 'get', return_value=response(
            body={'full_name': 'pandas-dev/pandas'},
            headers={'X-RateLimit-Remaining': '0'})), patch('time.sleep'):
            self.assertEqual(client.get('/repos/pandas-dev/pandas').json()['full_name'],
                             'pandas-dev/pandas')

    def test_explicit_proxy_overrides_system_proxy(self):
        client = collector.GitHubClient(proxy='http://127.0.0.1:7897')
        with patch('requests.sessions.Session.send', return_value=response()) as send:
            client.get('/repos/pandas-dev/pandas')
        self.assertEqual(send.call_args.kwargs['proxies']['https'], 'http://127.0.0.1:7897')

    def test_direct_mode_ignores_environment_proxy(self):
        client = collector.GitHubClient(no_proxy=True)
        with patch.dict('os.environ', {'HTTPS_PROXY': 'http://127.0.0.1:1'}), \
                patch('requests.sessions.Session.send', return_value=response()) as send:
            client.get('/repos/pandas-dev/pandas')
        self.assertFalse(send.call_args.kwargs['proxies'])

    def test_proxy_failure_has_actionable_message_without_credentials(self):
        client = collector.GitHubClient(max_retries=0)
        with patch.object(client.session, 'get', side_effect=requests.exceptions.ProxyError(
                'http://name:secret@proxy.invalid')):
            with self.assertRaises(RuntimeError) as caught:
                client.get('/repos/pandas-dev/pandas')
        self.assertIn('--proxy', str(caught.exception))
        self.assertNotIn('secret', str(caught.exception))

    def test_non_rate_limit_forbidden_is_not_retried(self):
        client = collector.GitHubClient(max_retries=1)
        with patch.object(client.session, 'get', side_effect=[
                response(403, {'message': 'Resource not accessible by token'}), response()]), \
                patch('time.sleep'):
            with self.assertRaisesRegex(RuntimeError, '403'):
                client.get('/repos/pandas-dev/pandas')

    def test_invalid_token_is_reported(self):
        client = collector.GitHubClient(max_retries=0)
        with patch.object(client.session, 'get', return_value=response(401)):
            with self.assertRaisesRegex(RuntimeError, 'Token'):
                client.get('/repos/pandas-dev/pandas')

    def test_rate_limit_wait_then_success(self):
        client = collector.GitHubClient(max_retries=1)
        with patch.object(client.session, 'get', side_effect=[
                response(429, headers={'Retry-After': '1'}), response(body={'ok': True})]), \
                patch('time.sleep'):
            self.assertTrue(client.get('/repos/pandas-dev/pandas').json()['ok'])

    def test_no_sleep_after_last_failed_attempt(self):
        client = collector.GitHubClient(max_retries=0)
        with patch.object(client.session, 'get', return_value=response(503)), \
                patch('time.sleep') as sleep:
            with self.assertRaises(RuntimeError):
                client.get('/repos/pandas-dev/pandas')
        sleep.assert_not_called()


class CollectionTests(unittest.TestCase):
    def test_repair_existing_data_preserves_commits_and_original_collection_time(self):
        quality = importlib.util.module_from_spec(quality_spec)
        quality_spec.loader.exec_module(quality)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = collector.RawStore(root)
            for name in ('commits', 'issues', 'pulls', 'releases', 'contributors'):
                store.file_for(name).touch()
            original = {'repo': 'pandas-dev/pandas', 'start': collector.DEFAULT_START,
                        'end': collector.DEFAULT_END, 'collected_at': '2026-12-10T05:38:10Z'}
            (store.dir / 'metadata.json').write_text(json.dumps(original), encoding='utf-8')
            client = collector.GitHubClient(max_retries=0)
            with patch.dict('sys.modules', {'data_quality': quality}), \
                    patch.object(client.session, 'get', return_value=response(body=[
                        {'id': 1, 'login': 'person', 'type': 'User', 'contributions': 2}])):
                collector.repair_existing_data(client, root, 'pandas-dev/pandas',
                    collector.DEFAULT_START, collector.DEFAULT_END)
            self.assertEqual(store.file_for('commits').read_text(encoding='utf-8'), '')
            current = json.loads((store.dir / 'metadata.json').read_text(encoding='utf-8'))
            self.assertEqual(current['collected_at'], original['collected_at'])
            self.assertTrue(current['last_repair_at'])
            self.assertTrue((root / 'processed/monthly_metrics.csv').exists())
            self.assertTrue((root / 'processed/data_quality_report.json').exists())

    def test_anonymous_contributors_are_distinct_and_snapshot_is_refreshed(self):
        client = collector.GitHubClient()
        with tempfile.TemporaryDirectory() as directory:
            store = collector.RawStore(Path(directory))
            store.append('contributors', {'id': 9, 'login': 'old', 'contributions': 99, 'type': 'User'})
            with patch.object(client.session, 'get', return_value=response(body=[
                    {'id': 9, 'login': 'old', 'contributions': 100, 'type': 'User'},
                    {'name': 'Alice', 'email': 'alice@example.test', 'contributions': 3, 'type': 'Anonymous'},
                    {'name': 'Bob', 'email': 'bob@example.test', 'contributions': 2, 'type': 'Anonymous'}])):
                collector.collect_contributors(client, store, 'pandas-dev/pandas')
            result = list(collector.iter_raw('contributors', Path(directory)))
            self.assertEqual(len(result), 3)
            self.assertEqual(result[0]['contributions'], 100)

    def test_failed_contributor_refresh_keeps_previous_snapshot(self):
        client = collector.GitHubClient(max_retries=0)
        with tempfile.TemporaryDirectory() as directory:
            store = collector.RawStore(Path(directory))
            store.append('contributors', {'id': 9, 'login': 'old', 'contributions': 99, 'type': 'User'})
            original = store.file_for('contributors').read_bytes()
            with patch.object(client.session, 'get', return_value=response(503)):
                with self.assertRaises(RuntimeError):
                    collector.collect_contributors(client, store, 'pandas-dev/pandas')
            self.assertEqual(store.file_for('contributors').read_bytes(), original)

    def test_reconcile_fetches_missing_issues_instead_of_fabricating_records(self):
        client = collector.GitHubClient()
        with tempfile.TemporaryDirectory() as directory:
            store = collector.RawStore(Path(directory))
            store.append('pulls', {'number': 7, 'created_at': '2024-01-01T00:00:00Z'})
            def serve(url, params, timeout):
                self.assertTrue(url.endswith('/issues/7'))
                return response(body={'number': 7, 'created_at': '2024-01-01T00:00:00Z',
                    'pull_request': {'url': 'https://api.github.com/repos/pandas-dev/pandas/pulls/7'},
                    'comments': 4})
            with patch.object(client.session, 'get', side_effect=serve):
                result = collector.reconcile_issue_pulls(client, store, 'pandas-dev/pandas',
                    collector.DEFAULT_START, collector.DEFAULT_END)
            self.assertEqual(result, {'issues_added': 1, 'pulls_added': 0})
            self.assertEqual(list(collector.iter_raw('issues', Path(directory)))[0]['comments'], 4)

    def test_reconcile_fails_when_missing_record_cannot_be_retrieved(self):
        client = collector.GitHubClient(max_retries=0)
        with tempfile.TemporaryDirectory() as directory:
            store = collector.RawStore(Path(directory))
            store.append('pulls', {'number': 7, 'created_at': '2024-01-01T00:00:00Z'})
            with patch.object(client.session, 'get', return_value=response(404)):
                with self.assertRaises(RuntimeError):
                    collector.reconcile_issue_pulls(client, store, 'pandas-dev/pandas',
                        collector.DEFAULT_START, collector.DEFAULT_END)
            self.assertEqual(list(collector.iter_raw('issues', Path(directory))), [])

    def test_review_missing_is_explicit_and_cached_zero_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = collector.RawStore(root)
            for number in (1, 2):
                store.append('pulls', {'number': number, 'created_at': '2024-01-01T00:00:00Z'})
            detail_dir = store.dir / 'pull_details'
            detail_dir.mkdir()
            (detail_dir / '2.json').write_text(json.dumps({'number': 2, 'review_comments': 0}), encoding='utf-8')
            collector.build_pulls_csv(root, collector.DEFAULT_START, collector.DEFAULT_END, False)
            import csv
            with (root / 'processed/pull_requests.csv').open(encoding='utf-8', newline='') as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(rows[0]['review_comments'], '')
            self.assertEqual(rows[0]['review_comments_status'], 'not_collected')
            self.assertEqual(rows[1]['review_comments'], '0')
            self.assertEqual(rows[1]['review_comments_status'], 'collected_snapshot')

    def test_contributor_csv_has_stable_nonempty_identity_and_snapshot_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = collector.RawStore(root)
            for email in ('alice@example.test', 'bob@example.test'):
                store.append('contributors', {'email': email, 'type': 'Anonymous', 'contributions': 1})
            collector.build_contributors_csv(root)
            import csv
            with (root / 'processed/contributors.csv').open(encoding='utf-8', newline='') as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len({r['contributor_key'] for r in rows}), 2)
            self.assertTrue(all(r['scope'] == 'repository_lifetime_snapshot' for r in rows))
            self.assertTrue(all(r['contributor_key'] for r in rows))

    def test_next_cursor_is_preserved_at_deep_pagination_boundary(self):
        client = collector.GitHubClient(per_page=2, max_retries=0)
        next_url = ('https://api.github.com/repositories/858127/issues'
                    '?state=all&per_page=2&page=100&after=cursor%2Bboundary%3D')
        def serve(url, params, timeout):
            if params.get('page') == 1:
                return response(body=[{'number': 1}, {'number': 2}],
                                headers={'Link': f'<{next_url}>; rel="next"'})
            if (params.get('after') == 'cursor+boundary=' and str(params.get('page')) == '100'
                    and url.endswith('/repositories/858127/issues')):
                return response(body=[{'number': 3}])
            return response(422, {'message': 'Pagination requires after/before'})
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(client.session, 'get', side_effect=serve):
                collector.collect_paginated(client, collector.RawStore(Path(directory)),
                    'issues', '/repos/pandas-dev/pandas/issues', {'state': 'all'}, lambda o: str(o['number']))
            self.assertEqual([o['number'] for o in collector.iter_raw('issues', Path(directory))], [1, 2, 3])

    def test_next_link_takes_priority_over_short_page_heuristic(self):
        client = collector.GitHubClient()
        next_url = 'https://api.github.com/repos/pandas-dev/pandas/issues?per_page=100&after=cursor'
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(client.session, 'get', side_effect=[
                    response(body=[{'number': 1}], headers={'Link': f'<{next_url}>; rel="next"'}),
                    response(body=[{'number': 2}])]):
                collector.collect_paginated(client, collector.RawStore(Path(directory)),
                    'issues', '/repos/pandas-dev/pandas/issues', {}, lambda o: str(o['number']))
            self.assertEqual([o['number'] for o in collector.iter_raw('issues', Path(directory))], [1, 2])

    def test_unexpected_next_link_is_rejected(self):
        client = collector.GitHubClient(per_page=1)
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(client.session, 'get', side_effect=[response(body=[{'number': 1}],
                    headers={'Link': '<https://unexpected.invalid/issues?after=x>; rel="next"'}), response(body=[])]):
                with self.assertRaisesRegex(RuntimeError, '分页链接'):
                    collector.collect_paginated(client, collector.RawStore(Path(directory)),
                        'issues', '/repos/pandas-dev/pandas/issues', {}, lambda o: str(o['number']))

    def test_small_page_size_collects_all_pages_and_deduplicates_rerun(self):
        client = collector.GitHubClient()
        with tempfile.TemporaryDirectory() as directory:
            store = collector.RawStore(Path(directory))
            for expected in (3, 0):
                with patch.object(client.session, 'get', side_effect=[
                        response(body=[{'sha': 'a'}, {'sha': 'b'}]),
                        response(body=[{'sha': 'c'}])]):
                    count = collector.collect_paginated(client, store, 'commits',
                        '/repos/pandas-dev/pandas/commits', {'per_page': 2}, lambda o: o['sha'])
                self.assertEqual(count, expected)
            self.assertEqual([o['sha'] for o in collector.iter_raw('commits', Path(directory))],
                             ['a', 'b', 'c'])

    def test_client_page_size_reaches_collection_requests(self):
        client = collector.GitHubClient(per_page=17)
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(client.session, 'get', return_value=response(body=[])) as get:
                collector.collect_commits(client, collector.RawStore(Path(directory)),
                    'pandas-dev/pandas', collector.DEFAULT_START, collector.DEFAULT_END)
            self.assertEqual(get.call_args.kwargs['params']['per_page'], 17)

    def test_network_check_does_not_create_data_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'data'
            with patch('sys.argv', [str(SCRIPT), '--check-network', '--data-dir', str(target)]), \
                    patch('requests.sessions.Session.get', return_value=response(
                        body={'full_name': 'pandas-dev/pandas'})):
                collector.main()
            self.assertFalse(target.exists())

    def test_invalid_page_size_fails_before_creating_output(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'data'
            with patch('sys.argv', [str(SCRIPT), '--per-page', '0', '--data-dir', str(target)]), \
                    patch('requests.sessions.Session.get', side_effect=AssertionError('invalid args reached HTTP')):
                with self.assertRaises(SystemExit) as caught:
                    collector.main()
            self.assertEqual(caught.exception.code, 2)
            self.assertFalse(target.exists())


if __name__ == '__main__':
    unittest.main()
