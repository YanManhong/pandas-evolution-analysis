"""Offline regression tests for the repository's Issue and PR collectors."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from src.collection import collect_data as collector

START = "2023-01-01T00:00:00Z"
END = "2026-12-01T00:00:00Z"
BEFORE = "2026-11-30T23:59:59Z"
COLLECTORS = {"issues": collector.collect_issues, "pulls": collector.collect_pulls}


class CreationCutoffTests(unittest.TestCase):
    def check_pages(self, pages, expected, *, existing=()):
        for name, collect in COLLECTORS.items():
            with self.subTest(endpoint=name), TemporaryDirectory() as folder:
                store = collector.RawStore(Path(folder))
                for row in existing:
                    store.append(name, row)
                client = Mock()
                client.get.side_effect = [Mock(**{"json.return_value": page}) for page in pages]
                with patch.object(collector, "log"):
                    count = collect(client, store, "owner/project", START, END)
                self.assertEqual(count, len(expected))
                self.assertEqual(client.get.call_count, len(pages))
                saved = list(collector.iter_raw(name, Path(folder)))
                self.assertEqual(saved, [*existing, *expected])

    def test_cutoff_is_exclusive_even_at_page_end(self):
        first = {"number": 1, "created_at": BEFORE}
        with patch.object(collector, "PER_PAGE", 2):
            self.check_pages([[first, {"number": 2, "created_at": END}]], [first])

    def test_equivalent_offset_and_later_time_stop_collection(self):
        for date in ("2026-12-01T08:00:00+08:00", "2026-12-01T00:00:01Z"):
            with self.subTest(date=date):
                self.check_pages([[{"number": 1, "created_at": date}]], [])

    def test_missing_timestamp_does_not_stop_pagination(self):
        rows = [
            {"number": 1},
            {"number": 2, "created_at": None},
            {"number": 3, "created_at": BEFORE},
        ]
        self.check_pages([rows], rows)

    def test_restart_and_overlap_preserve_first_seen_order(self):
        a, b, c = [{"number": n, "created_at": START} for n in range(3)]
        with patch.object(collector, "PER_PAGE", 2):
            self.check_pages([[a, b], [b, c], []], [b, c], existing=[a])

    def test_malformed_timestamp_still_raises(self):
        for name, collect in COLLECTORS.items():
            with self.subTest(endpoint=name), TemporaryDirectory() as folder:
                client = Mock()
                client.get.return_value.json.return_value = [{"number": 1, "created_at": "bad"}]
                store = collector.RawStore(Path(folder))
                with self.assertRaises(ValueError), patch.object(collector, "log"):
                    collect(client, store, "owner/project", START, END)
