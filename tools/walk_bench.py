"""Compare sequential and parallel directory walks on a real corpus.

Read-only: nothing is written except this script's own stdout.  Run it against
a QQ image folder to decide whether a threaded walk is worth the risk before
touching ``lib/core.py``:

    python tools\\walk_bench.py "E:\\QQfiles\\...\\Group2" --threads 4 8
    python tools\\walk_bench.py .venv --verify          # exact-set comparison

``--verify`` walks the same tree twice and compares the sorted path lists, so a
parallel walker can be proven equivalent before it is wired into the app.
"""
from __future__ import annotations

import argparse
import os
import queue
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib.core import QUARANTINE_FOLDERS, scan_files  # noqa: E402


def _scan_subtree(path: str, sink: list[tuple[str, int, float]]) -> int:
    """Sequential recursive walk of one subtree; returns the file count."""

    files = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as iterator:
                for entry in iterator:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name not in QUARANTINE_FOLDERS:
                                stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            info = entry.stat(follow_symlinks=False)
                            sink.append((entry.path, info.st_size, info.st_mtime))
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return files


def walk_root_parallel(
    root: str, threads: int, progress=None
) -> tuple[list[tuple[str, int, float]], float]:
    """Parallelise at the top level so progress still counts root entries."""

    started = time.perf_counter()
    entries = list(os.scandir(root))
    total = max(len(entries), 1)
    sink: list[tuple[str, int, float]] = []
    tasks: list[str] = []
    for entry in entries:
        if entry.is_dir(follow_symlinks=False):
            if entry.name not in QUARANTINE_FOLDERS:
                tasks.append(entry.path)
        elif entry.is_file(follow_symlinks=False):
            info = entry.stat(follow_symlinks=False)
            sink.append((entry.path, info.st_size, info.st_mtime))

    with ThreadPoolExecutor(max_workers=threads) as pool:
        done = 0
        for _count in pool.map(lambda task: _scan_subtree(task, sink), tasks):
            done += 1
            if progress is not None:
                progress(done, len(tasks))
    return sink, time.perf_counter() - started


def walk_fine_parallel(root: str, threads: int) -> tuple[int, int, float]:
    """Fine-grained work queue over every directory (best balance)."""

    work: queue.Queue[str | None] = queue.Queue()
    guard = threading.Lock()
    pending = 1
    counts = {"files": 0, "dirs": 0}
    started = time.perf_counter()

    def worker() -> None:
        nonlocal pending
        while True:
            path = work.get()
            if path is None:
                return
            files = 0
            subdirs: list[str] = []
            try:
                with os.scandir(path) as iterator:
                    for entry in iterator:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if entry.name not in QUARANTINE_FOLDERS:
                                    subdirs.append(entry.path)
                            elif entry.is_file(follow_symlinks=False):
                                entry.stat(follow_symlinks=False)
                                files += 1
                        except OSError:
                            continue
            except OSError:
                pass
            with guard:
                counts["files"] += files
                counts["dirs"] += 1
                pending += len(subdirs)
            for subdir in subdirs:
                work.put(subdir)
            with guard:
                pending -= 1
                done = pending == 0
            if done:
                for _ in range(threads):
                    work.put(None)

    workers = [threading.Thread(target=worker, daemon=True) for _ in range(threads)]
    for thread in workers:
        thread.start()
    work.put(root)
    for thread in workers:
        thread.join()
    return counts["files"], counts["dirs"], time.perf_counter() - started


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", help="folder to walk")
    parser.add_argument("--threads", type=int, nargs="+", default=[4, 8])
    parser.add_argument("--skip-sequential", action="store_true")
    parser.add_argument("--verify", action="store_true", help="compare exact path sets")
    args = parser.parse_args()

    root = os.path.normpath(args.root)
    if not os.path.isdir(root):
        print(f"not a directory: {root}")
        return 2
    print(f"root: {root}")

    if args.verify:
        records = scan_files(root)
        expected = sorted(record.path for record in records)
        sink, elapsed = walk_root_parallel(root, 4)
        actual = sorted(path for path, _size, _mtime in sink)
        print(f"sequential : {len(expected):>7,} files")
        print(f"parallel   : {len(actual):>7,} files in {elapsed:.2f}s")
        if expected == actual:
            print("VERIFY OK: identical path sets")
            return 0
        missing = sorted(set(expected) - set(actual))
        extra = sorted(set(actual) - set(expected))
        print(f"VERIFY FAILED: missing={len(missing)} extra={len(extra)}")
        for path in missing[:5]:
            print(f"  missing: {path}")
        for path in extra[:5]:
            print(f"  extra  : {path}")
        return 1

    if not args.skip_sequential:
        started = time.perf_counter()
        records = scan_files(root)
        elapsed = time.perf_counter() - started
        print(
            f"sequential     : {len(records):>7,} files in {elapsed:7.2f}s"
            f"  ({len(records) / elapsed:,.0f} files/s)"
        )

    for threads in args.threads:
        sink, elapsed = walk_root_parallel(root, threads)
        print(
            f"root-parallel {threads:<2}: {len(sink):>7,} files in {elapsed:7.2f}s"
            f"  ({len(sink) / elapsed:,.0f} files/s)"
        )

    for threads in args.threads:
        files, dirs, elapsed = walk_fine_parallel(root, threads)
        print(
            f"fine-parallel {threads:<2}: {files:>7,} files / {dirs:>6,} dirs"
            f" in {elapsed:7.2f}s  ({files / elapsed:,.0f} files/s)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
