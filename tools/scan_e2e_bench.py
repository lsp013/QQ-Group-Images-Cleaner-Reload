"""Time the real ScanWorker path (walk + cache persist) on a large folder.

    python tools/scan_e2e_bench.py "E:\\QQfiles\\...\\Group2"

The cache is written to a temporary directory, so the application's own scan
database is never touched.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication  # noqa: E402

from lib.workers import ScanWorker  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", help="folder to scan")
    parser.add_argument("--no-cache", action="store_true", help="skip cache writes")
    args = parser.parse_args()

    root = os.path.normpath(args.root)
    if not os.path.isdir(root):
        print(f"not a directory: {root}")
        return 2

    app = QApplication.instance() or QApplication(sys.argv[:1])  # noqa: F841
    with tempfile.TemporaryDirectory(prefix="scan_e2e_") as temp:
        cache_path = None if args.no_cache else os.path.join(temp, "cache.sqlite3")
        worker = ScanWorker(root, cache_path=cache_path, incremental=False)
        started = time.perf_counter()
        records = worker._scan()
        walk_done = time.perf_counter()
        worker._persist(records)
        finished = time.perf_counter()

        walk_seconds = walk_done - started
        print(f"root            : {root}")
        print(f"files           : {len(records):,}")
        print(f"dirs            : {len(getattr(worker, 'dir_stats', {})):,}")
        print(f"walk            : {walk_seconds:7.2f}s")
        print(f"persist         : {finished - walk_done:7.2f}s")
        print(f"total           : {finished - started:7.2f}s")
        print(
            "phases          : "
            + ", ".join(f"{k}={v:.2f}s" for k, v in sorted(worker.phase_times.items()))
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
