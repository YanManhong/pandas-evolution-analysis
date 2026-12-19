"""Exercise the JSONL import branch using tiny fixtures, never using them for findings."""

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebuild import prepare
from reproduce import unpack
from validate_raw_data import END, REPO, START, digest, save


class RawInput(unittest.TestCase):
    def test_rebuild_from_raw_preserves_original_and_separates_pr(self):
        with TemporaryDirectory() as folder:
            work = Path(folder)
            base, _ = unpack(work)
            sys.path.insert(0, str(base))
            self.addCleanup(sys.path.remove, str(base))
            raw = work / "original"
            raw.mkdir()
            save(raw / "metadata.json", dict(repo=REPO, start=START, end=END))
            end = "2023-02-01T00:00:00Z"
            obj = {"created_at": START, "closed_at": end, "state": "closed", "labels": []}
            inputs = {
                "issues": [
                    dict(obj, number=1),
                    dict(obj, number=2, pull_request={"url": "example"}),
                ],
                "pulls": [dict(obj, number=2, merged_at=end)],
                "commits": [
                    dict(
                        sha="a" * 40,
                        commit={"author": {"date": START, "email": "a@example.org"}},
                        author=dict(id=15, login="dev", type="User"),
                    )
                ],
                "releases": [dict(tag_name="v1", published_at=START, name="one")],
                "contributors": [dict(login="dev", id=15, contributions=1, type="User")],
            }
            for name, items in inputs.items():
                (raw / (name + ".jsonl")).write_text(
                    "".join(json.dumps(row) + "\n" for row in items)
                )
            before = {p.name: digest(p) for p in raw.iterdir()}
            dataset, q, _ = prepare("snapshot", raw, base, work / "data")
            self.assertTrue(all(q["checks"].values()))
            self.assertEqual(len(dataset["monthly"]), 47)
            self.assertEqual(dataset["monthly"][0]["issue_created"], 1)
            self.assertEqual(dataset["monthly"][0]["pr_created"], 1)
            self.assertEqual(dataset["monthly"][1]["pr_merged"], 1)
            self.assertEqual(before, {p.name: digest(p) for p in raw.iterdir()})
            self.assertFalse((work / "data/raw").is_symlink())
