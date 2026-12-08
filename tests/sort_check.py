"""Changing the sort order has to reorder the thumbnails, not just the combo."""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from lib.core import FileRecord  # noqa: E402
from lib.QQCleanerApp import QQCleanerApp  # noqa: E402

FAIL = []


def check(label, cond, extra=""):
    print(f"  {'PASS' if cond else 'FAIL'}  {label}{('  ' + str(extra)) if extra else ''}")
    if not cond:
        FAIL.append(label)


def pump(app, rounds=4):
    for _ in range(rounds):
        app.processEvents()


app = QApplication(sys.argv)
window = QQCleanerApp()
window.resize(1180, 760)
window.show()
pump(app)

tmp = tempfile.mkdtemp(prefix="qqsort-")
base = time.time()
records = []
for index, (name, size, age) in enumerate(
    [
        ("a.jpg", 100, 3),
        ("b.jpg", 300, 1),
        ("c.jpg", 200, 5),
        ("d.jpg", 50, 2),
        ("e.jpg", 400, 4),
    ]
):
    path = os.path.join(tmp, name)
    with open(path, "wb") as handle:
        handle.write(b"x" * size)
    stamp = base - age * 3600
    records.append(FileRecord(path, size, stamp, stamp, stamp))

panel = window.preview_panel
panel.items_per_page_combo.blockSignals(True)
panel.items_per_page_combo.setCurrentIndex(0)
panel.items_per_page_combo.blockSignals(False)
panel.set_records(records, 2026, 12)
pump(app)


def names():
    return [os.path.basename(record.path) for record in panel.sorted_records()]


def set_sort(key):
    index = panel.sort_combo.findData(key)
    panel.sort_combo.setCurrentIndex(index)
    pump(app)


check("sort combo offers the four orders", panel.sort_combo.count() >= 4, panel.sort_combo.count())

set_sort("size_desc")
check("size_desc order changes", names() == ["e.jpg", "b.jpg", "c.jpg", "a.jpg", "d.jpg"], names())

set_sort("size_asc")
check("size_asc order changes", names() == ["d.jpg", "a.jpg", "c.jpg", "b.jpg", "e.jpg"], names())

set_sort("time_desc")
check("time_desc order changes", names() == ["b.jpg", "d.jpg", "a.jpg", "e.jpg", "c.jpg"], names())

set_sort("time_asc")
check("time_asc order changes", names() == ["c.jpg", "e.jpg", "a.jpg", "d.jpg", "b.jpg"], names())

# Switching back really reorders again (the old bug: the combo moved but the
# thumbnails stayed put).
set_sort("size_desc")
check("re-selecting an order applies again", names()[0] == "e.jpg", names())

# The rendered page must follow the sort, not just sorted_records().
titles = [card.record.path.rsplit(os.sep, 1)[-1] for card in panel.cards]
if titles:
    check("cards follow the new order", titles == names()[: len(titles)], titles)

# --- the filter column sorts too -------------------------------------------
window.enter_filter_mode(records)
pump(app)
view = window.filter_view
column = view.nsfw_column
column.set_records(records, window, window.make_filter_card)
pump(app)
index = column.sort_combo.findData("size_desc")
column.sort_combo.setCurrentIndex(index)
pump(app)
column_names = [
    os.path.basename(record.path) for record in column.sorted_records(column.records)
]
check("filter column sorts by size", column_names == ["e.jpg", "b.jpg", "c.jpg", "a.jpg", "d.jpg"], column_names)
check("sort choice is remembered on the column", column.sort_key == "size_desc", column.sort_key)

window.exit_filter_mode()
window.whitelist.close()
window.scan_cache.close()

print()
if FAIL:
    print("FAILED:", ", ".join(FAIL))
    sys.exit(1)
print("SORT CHECK OK")
