"""End-to-end: scan a folder through the real window, then filter it in place.

The filter runs inside the main window now (no dialog): entering it folds the
month table away, results land in two columns, and move/delete keep working.
Everything runs offscreen on a temp copy of real QQ thumbnails, so nothing in
E:\\QQfiles is touched.
"""
import json
import os
import shutil
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(REPO)
sys.path.insert(0, REPO)

from PySide6.QtWidgets import QApplication  # noqa: E402

from lib import nsfw  # noqa: E402
from lib.QQCleanerApp import QQCleanerApp  # noqa: E402

failures = []


def check(name, condition, detail=""):
    detail = str(detail) if detail else ""
    print(("  PASS  " if condition else "  FAIL  ") + name + (" " + detail if detail else ""))
    if not condition:
        failures.append(name)


def pump(app, seconds, until=None):
    deadline = time.time() + seconds
    while time.time() < deadline:
        app.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.01)
    return until() if until else True


with open(os.path.join(ROOT, "bench", "sample.json"), encoding="utf-8") as fh:
    source = [p for p in json.load(fh)["paths"] if os.path.isfile(p)]

tmp = tempfile.mkdtemp(prefix="qq_e2e_")
lib_root = os.path.join(tmp, "QQfiles", "100000001", "Image")
os.makedirs(os.path.join(lib_root, "Group2", "aa", "bb"), exist_ok=True)
os.makedirs(os.path.join(lib_root, "Group2", "cc", "dd"), exist_ok=True)
copied = []
for index, path in enumerate(source[:24]):
    bucket = "bb" if index % 2 else "dd"
    sub = "aa" if index % 2 else "cc"
    target = os.path.join(lib_root, "Group2", sub, bucket, f"{index:03d}_tmb.jpg")
    shutil.copyfile(path, target)
    copied.append(target)

app = QApplication(sys.argv)
window = QQCleanerApp()
window.resize(1180, 760)
window.show()
pump(app, 0.3)

print("== scan through the real window ==")
window.set_folder_path(lib_root)
check("folder accepted", os.path.normcase(window.root_path) == os.path.normcase(lib_root),
      window.root_path)
check("nsfw button disabled before scan", not window.nsfw_button.isEnabled())

window.start_scan()
ok = pump(app, 90, until=lambda: not window.is_scanning)
check("scan finished", ok and not window.is_scanning)
check("24 files found", len(window.records) == 24, f"{len(window.records)}")
check("nsfw button enabled after scan", window.nsfw_button.isEnabled())

print("== scope selection ==")
scope = window.records_in_current_scope()
check("scope is everything by default", len(scope) == 24, f"{len(scope)}")

print("== content filter, inside the window ==")
browsed_key = window.current_table_key()
window.enter_filter_mode(scope)
pump(app, 0.2)
view = window.filter_view
check("filter mode entered", window.is_filter_mode)
check("month table folded away", not window.left_panel.isVisible())
check("splitter replaced", not window.splitter.isVisible() and view.isVisible())
check("scope handed to the view", len(view.all_records) == 24, f"{len(view.all_records)}")

view.threshold_spin.setValue(0.05)
view.review_spin.setValue(0.02)
# Keep the score cache inside this test's temp tree: the real cache lives in
# %LOCALAPPDATA%, which a sandboxed run may not be allowed to write.
nsfw_cache_path = os.path.join(lib_root, "_cache", "nsfw_cache.sqlite3")
view.nsfw_cache_path = nsfw_cache_path
view.start_scan()
pump(app, 300, until=lambda: not view.is_running)
check("scan completed", not view.is_running, view.status_label.text())
check("scores cached for re-judging", len(view.hits) == 24, f"{len(view.hits)}")
check("cache file written", os.path.isfile(nsfw_cache_path), nsfw_cache_path)

flagged = len(view.nsfw_column.records)
clean = len(view.sfw_column.records)
print(f"   split at 0.05/0.02: flagged={flagged} clean={clean}")
check("both columns partition the scope", flagged + clean == 24,
      f"{flagged}+{clean}")
check("flagged column has cards", len(view.nsfw_column.cards) == min(flagged, 24),
      f"{len(view.nsfw_column.cards)}")

print("== re-judge without inference ==")
view.threshold_spin.setValue(0.9)
view.review_spin.setValue(0.8)
pump(app, 0.2)
check("raising the threshold shrinks the flagged column",
      len(view.nsfw_column.records) <= flagged,
      f"{len(view.nsfw_column.records)} <= {flagged}")
view.threshold_spin.setValue(0.05)
view.review_spin.setValue(0.02)
pump(app, 0.2)
check("scores come back on re-judge", len(view.nsfw_column.records) == flagged,
      f"{len(view.nsfw_column.records)} == {flagged}")

print("== act on the selection ==")
view.nsfw_column.select_all()
check("select all covers the column",
      len(view.nsfw_column.selected_paths) == len(view.nsfw_column.cards))

target_dir = os.path.join(lib_root, "_NSFW")
victim = view.nsfw_column.records[0].path

from lib.workers import MoveWorker  # noqa: E402

mover = MoveWorker([victim], target_dir, root_path=window.root_path)
moved = {}
mover.signals.finished.connect(lambda result: moved.setdefault("result", result))
window.thread_pool.start(mover)
pump(app, 30, until=lambda: "result" in moved)
check("move worker finished", "result" in moved, str(moved))
if "result" in moved:
    result = moved["result"]
    check("one file moved", result.moved_count == 1, f"{result.moved_count}")
    check("file in _NSFW", os.path.isfile(os.path.join(target_dir, os.path.basename(victim))))
    window.remove_deleted_paths(result.moved_paths)
    pump(app, 0.2)
    check("moved file leaves the filter view",
          all(r.path != victim for r in view.nsfw_column.records + view.sfw_column.records))
    check("main window scan results shrink", len(window.records) == 23, f"{len(window.records)}")
    check("filter view stays open after a move", window.is_filter_mode)

remaining = view.sfw_column.records[0].path if view.sfw_column.records else None
if remaining:
    from lib.core import delete_files  # noqa: E402

    deleted = delete_files([remaining], "permanent", root_path=window.root_path)
    check("delete works inside scope", deleted.deleted_count == 1 and not deleted.errors,
          str(deleted.errors[:1]))
    window.remove_deleted_paths(deleted.deleted_paths)
    pump(app, 0.2)
    check("main window updated after delete", len(window.records) == 22, f"{len(window.records)}")
    check("deleted file left the filter view",
          all(r.path != remaining for r in view.nsfw_column.records + view.sfw_column.records))

print("== back to the month table ==")
window.exit_filter_mode()
pump(app, 0.3)
check("filter mode left", not window.is_filter_mode)
check("splitter restored", window.splitter.isVisible())
check("month table restored", window.left_panel.isVisible())
check("still on the same month", window.current_table_key() == browsed_key,
      f"{window.current_table_key()} vs {browsed_key}")

window.close()
shutil.rmtree(tmp, ignore_errors=True)

print()
if failures:
    print("E2E CHECK FAILED: " + "; ".join(failures))
    raise SystemExit(1)
print("E2E CHECK OK")
