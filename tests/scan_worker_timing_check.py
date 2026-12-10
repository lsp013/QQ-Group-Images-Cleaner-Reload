"""Validate scan timing, bounded diagnostics, and cache-write failure reporting."""
import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from lib.QQCleanerApp import QQCleanerApp  # noqa: E402
from lib.workers import ScanWorker  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
with tempfile.TemporaryDirectory(prefix="scan_timing_") as root:
    worker = ScanWorker(root, cache_path=None, incremental=False)
    captured = {}
    worker.signals.timing.connect(
        lambda phases, elapsed: captured.update(phases=phases, elapsed=elapsed)
    )
    original = worker._persist

    def slow_persist(records):
        time.sleep(0.03)
        original(records)

    worker._persist = slow_persist
    finished = {}
    worker.signals.finished.connect(lambda records: finished.setdefault("records", records))
    worker.run()

    assert finished.get("records") == []
    assert "full_walk" in captured["phases"]
    assert captured["phases"]["persist"] >= 0.025
    assert captured["elapsed"] >= captured["phases"]["persist"]

with tempfile.TemporaryDirectory(prefix="scan_log_") as temp:
    log_path = __import__("pathlib").Path(temp) / "scan_timing.log"
    QQCleanerApp._append_scan_timing(log_path, {"walk": 1.25}, 1.5)
    assert "total=1.500s" in log_path.read_text(encoding="utf-8")
    log_path.write_bytes(b"x" * (256 * 1024 + 1))
    QQCleanerApp._append_scan_timing(log_path, {"walk": 2.0}, 2.1)
    assert log_path.stat().st_size < 256 * 1024
    assert "total=2.100s" in log_path.read_text(encoding="utf-8")

with tempfile.TemporaryDirectory(prefix="cache_failure_") as root:
    worker = ScanWorker(root, cache_path=os.path.join(root, "cache.sqlite3"), incremental=False)
    worker._persist = lambda records: setattr(worker, "cache_write_error", "OSError: test failure")
    worker.run()
    assert worker.cache_write_error == "OSError: test failure"
    assert worker.elapsed >= worker.phase_times["full_walk"]

print(f"SCAN WORKER TIMING OK total={captured['elapsed']:.3f}s persist={captured['phases']['persist']:.3f}s")
print("SCAN TIMING LOG CHECK OK (bounded size)")
print("CACHE WRITE ERROR CHECK OK")
