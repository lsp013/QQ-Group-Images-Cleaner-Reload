"""Measure thumbnail decode on a real image set.

Usage: python tools/thumbs_bench.py <path-to-QQ-Image-folder> [--limit 200]
This samples without enumerating the full QQ tree and modifies no cache.
"""
from __future__ import annotations

import argparse
import os
import statistics
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from PySide6.QtWidgets import QApplication  # noqa: E402

from lib.core import IMAGE_EXTENSIONS, QUARANTINE_FOLDERS  # noqa: E402
from lib.thumbs import load_thumbnail  # noqa: E402


def sample_images(root: str, limit: int) -> list[str]:
    """Collect a bounded sample without building a complete scan result."""

    found: list[str] = []
    pending = [root]
    while pending and len(found) < limit:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name not in QUARANTINE_FOLDERS:
                                pending.append(entry.path)
                        elif entry.is_file(follow_symlinks=False) and os.path.splitext(entry.name)[1].lower() in IMAGE_EXTENSIONS:
                            found.append(entry.path)
                            if len(found) >= limit:
                                break
                    except OSError:
                        continue
        except OSError:
            continue
    return found

parser = argparse.ArgumentParser(description="Benchmark thumbnail decoding on real images.")
parser.add_argument("root", help="QQ image folder")
parser.add_argument("--limit", type=int, default=200, help="number of image files to sample")
args = parser.parse_args()

app = QApplication.instance() or QApplication(sys.argv)
sample_started = time.perf_counter()
paths = sample_images(args.root, max(args.limit, 0))
sample_elapsed = time.perf_counter() - sample_started
if not paths:
    raise SystemExit("no supported images found under root")

durations = []
for path in paths:
    started = time.perf_counter()
    pixmap = load_thumbnail(path)
    app.processEvents()
    durations.append((time.perf_counter() - started) * 1000)
    if pixmap.isNull():
        print(f"warning: could not decode {path}")

ordered = sorted(durations)
p95 = ordered[min(int(len(ordered) * 0.95), len(ordered) - 1)]
print(f"bounded sample: {len(paths):,} images collected in {sample_elapsed:.3f}s")
print(f"thumbnails decoded: {len(paths):,}")
print(f"decode median: {statistics.median(durations):.2f} ms")
print(f"decode p95: {p95:.2f} ms")
print(f"decode total: {sum(durations) / 1000:.3f}s")
print("NOTE: this measures decode latency on the current cache state; card/layout construction and cold-cache I/O are not included.")
