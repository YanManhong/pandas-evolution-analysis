import importlib.util
from pathlib import Path
import unittest

SCRIPT=Path(__file__).resolve().parents[1]/'src/collection/verify_git_history.py'


class GitVerificationTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRIPT.exists(), 'Git 核验模块尚未实现')
        spec=importlib.util.spec_from_file_location('verify_git',SCRIPT)
        self.m=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.m)

    def test_identical_history_passes_and_boundary_is_exclusive(self):
        rows=[{'sha':'a','author_date':'2024-01-01T00:00:00Z','committer_date':'2024-01-01T00:00:00Z'},
              {'sha':'b','author_date':'2024-02-01T00:00:00Z','committer_date':'2024-02-01T00:00:00Z'}]
        result=self.m.compare_commits(rows,[{'sha':'a'}],'2024-01-01T00:00:00Z','2024-02-01T00:00:00Z')
        self.assertEqual(result['status'],'passed')
        self.assertEqual(result['git_count'],1)

    def test_missing_api_commit_is_reported_as_failure(self):
        rows=[{'sha':'a','author_date':'2024-01-01T00:00:00Z','committer_date':'2024-01-01T00:00:00Z'}]
        result=self.m.compare_commits(rows,[],'2024-01-01T00:00:00Z','2024-02-01T00:00:00Z')
        self.assertEqual(result['status'],'mismatch')
        self.assertEqual(result['missing_from_api'],['a'])

    def test_same_size_different_commit_sets_have_different_fingerprints(self):
        rows=[{'sha':'a','author_date':'2024-01-01T00:00:00Z','committer_date':'2024-01-01T00:00:00Z'}]
        result=self.m.compare_commits(rows,[{'sha':'b'}],'2024-01-01T00:00:00Z','2024-02-01T00:00:00Z')
        self.assertNotEqual(result['git_sha_set_digest'],result['api_sha_set_digest'])

    def test_git_log_parser_preserves_author_and_committer_dates(self):
        rows=self.m.parse_git_log('abc\t2024-01-01T00:00:00+00:00\t2024-01-02T00:00:00+00:00\n')
        self.assertEqual(rows,[{'sha':'abc','author_date':'2024-01-01T00:00:00+00:00','committer_date':'2024-01-02T00:00:00+00:00'}])


if __name__=='__main__':unittest.main()
