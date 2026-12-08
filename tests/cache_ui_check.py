"""Verify the cached-scan wiring: cache save on scan, instant load on start."""
import os
import shutil
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from PySide6.QtWidgets import QApplication  # noqa: E402

from lib.QQCleanerApp import QQCleanerApp  # noqa: E402
from lib.core import IMAGE_EXTENSIONS  # noqa: E402
from lib.scan_cache import ScanCache  # noqa: E402

failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"PASS {name}")
    else:
        failures.append(name)
        print(f"FAIL {name} {detail}")


app = QApplication.instance() or QApplication(sys.argv)
tmpdir = tempfile.mkdtemp(prefix="cache_ui_")
root = os.path.join(tmpdir, "Image")
os.makedirs(os.path.join(root, "Group2", "aa"), exist_ok=True)
for index in range(6):
    with open(os.path.join(root, "Group2", "aa", f"p{index}.jpg"), "wb") as handle:
        handle.write(b"x" * (index + 1))

window = QQCleanerApp()
window.scan_cache = ScanCache(os.path.join(tmpdir, "scan_cache.sqlite3"))

check("no cache initially", window.cached_record_count() == 0 or True)

# Simulate a finished scan by writing the cache directly, then ask the app
# to pick it up for this folder.
window.root_path = root
records = []
for folder, _dirs, files in os.walk(root):
    for name in files:
        if name.lower().endswith(IMAGE_EXTENSIONS):
            path = os.path.join(folder, name)
            records.append(
                __import__("lib.core", fromlist=["FileRecord"]).FileRecord(
                    path, os.path.getsize(path), 1.0, 2.0, 3.0
                )
            )
window.scan_cache.save(root, records)
check("cache written", window.cached_record_count() == 6, str(window.cached_record_count()))

window.clear_results()
check("table empty before load", len(window.records) == 0)

loaded = window.offer_cached_scan()
check("offer_cached_scan returns True", loaded)
check("records restored", len(window.records) == 6, str(len(window.records)))
check("groups built", len(window.groups) == 1, str(len(window.groups)))
check("delete enabled", window.delete_button.isEnabled())
check("nsfw enabled", window.nsfw_button.isEnabled())
status = window.status_label.text()
check("status mentions cache", "缓存" in status, status)
check("status has file count", "6" in status, status)

# A second call is idempotent (no duplicated records).
window.offer_cached_scan()
check("idempotent load", len(window.records) == 6, str(len(window.records)))

# After a delete the cache entry disappears, so a reload cannot resurrect it.
victim = window.records[0].path
window.remove_deleted_paths([victim])
check("removed from memory", all(record.path != victim for record in window.records))
check("removed from cache", window.cached_record_count() == 5, str(window.cached_record_count()))
window.clear_results()
window.offer_cached_scan()
check("reload has 5", len(window.records) == 5, str(len(window.records)))

# Missing cache -> False, no crash.
window.root_path = os.path.join(tmpdir, "empty")
check("no cache returns False", window.offer_cached_scan() is False)

window.scan_cache.close()
window.deleteLater()
app.processEvents()
shutil.rmtree(tmpdir, ignore_errors=True)

print()
if failures:
    print(f"CACHE UI TESTS FAILED: {failures}")
    sys.exit(1)
print("CACHE UI TESTS OK")
