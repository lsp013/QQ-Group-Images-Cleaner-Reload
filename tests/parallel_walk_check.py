"""Equivalence checks for the parallel directory walk in ``lib.core``.

The walk is the most expensive part of a scan, so the threaded path must return
exactly what the single-threaded path returns: same files, same sizes, same
directory snapshot, same quarantine handling, and a cancellation that stops
promptly without leaving the pool behind.
"""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib.core import (  # noqa: E402
    QUARANTINE_FOLDERS,
    ScanCanceled,
    dir_key,
    scan_files,
)


def build_tree(root: Path, folders: int = 12) -> None:
    """Create a nested tree with several files per folder."""

    for index in range(folders):
        top = root / f"friend{index:02d}"
        top.mkdir(parents=True)
        for sub_index in range(3):
            sub = top / f"month{sub_index}"
            sub.mkdir()
            for file_index in range(4):
                (sub / f"img_{file_index}.dat").write_text(
                    f"{index}-{sub_index}-{file_index}", encoding="utf-8"
                )
        (top / "loose.dat").write_text("loose", encoding="utf-8")


def as_tuples(records) -> list[tuple[str, int]]:
    return sorted((record.path, record.size) for record in records)


class ParallelWalkTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="walkcheck-"))
        build_tree(self.root)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_parallel_matches_sequential(self):
        sequential = scan_files(str(self.root), workers=1)
        parallel = scan_files(str(self.root), workers=4)
        self.assertTrue(sequential)
        self.assertEqual(as_tuples(sequential), as_tuples(parallel))
        # The visible order must not depend on the thread count either.
        self.assertEqual([r.path for r in sequential], [r.path for r in parallel])

    def test_directory_snapshot_matches(self):
        sequential_stats: dict = {}
        parallel_stats: dict = {}
        scan_files(str(self.root), workers=1, dir_stats=sequential_stats)
        scan_files(str(self.root), workers=4, dir_stats=parallel_stats)
        self.assertTrue(parallel_stats)
        self.assertEqual(
            {key: value[1] for key, value in sequential_stats.items()},
            {key: value[1] for key, value in parallel_stats.items()},
        )
        self.assertIn(dir_key(str(self.root)), parallel_stats)

    def test_quarantine_folders_are_skipped(self):
        for name in QUARANTINE_FOLDERS:
            parked = self.root / "friend00" / name
            parked.mkdir()
            (parked / "ignored.dat").write_text("x", encoding="utf-8")
        paths = [record.path for record in scan_files(str(self.root), workers=4)]
        self.assertFalse([path for path in paths if os.path.basename(os.path.dirname(path)) in QUARANTINE_FOLDERS])

    def test_progress_reaches_total_once(self):
        seen: list[tuple[int, int]] = []
        scan_files(str(self.root), progress_callback=lambda a, b: seen.append((a, b)), workers=4)
        self.assertTrue(seen)
        totals = {total for _done, total in seen}
        self.assertEqual(len(totals), 1)
        done_values = [done for done, _total in seen]
        self.assertEqual(done_values, sorted(done_values))
        self.assertEqual(done_values[-1], totals.pop())

    def test_cancel_raises_and_stops(self):
        calls = {"count": 0}

        def progress(_done, _total):
            calls["count"] += 1

        with self.assertRaises(ScanCanceled):
            scan_files(
                str(self.root),
                progress_callback=progress,
                cancel_token=lambda: calls["count"] >= 1,
                workers=4,
            )
        self.assertGreaterEqual(calls["count"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
