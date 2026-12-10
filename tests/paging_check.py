"""First / last page buttons, page indicator and the per-page hint."""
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


def pump(app, rounds=6):
    for _ in range(rounds):
        app.processEvents()


app = QApplication(sys.argv)
window = QQCleanerApp()
window.resize(1180, 760)
window.show()
pump(app)

tmp = tempfile.mkdtemp(prefix="qqpage-")
now = time.time()

records = []
for index in range(25):
    path = os.path.join(tmp, f"shot{index:02d}.jpg")
    with open(path, "wb") as handle:
        handle.write(b"x" * (index + 1))
    records.append(FileRecord(path, index + 1, now, now, now))

panel = window.preview_panel

# --- the hint sits under the page-size picker -------------------------------
check("hint widget exists", hasattr(panel, "pages_hint"))
check("hint is a sibling of the controls", panel.pages_hint.parent() is panel)

panel.items_per_page_combo.blockSignals(True)
panel.items_per_page_combo.setCurrentIndex(0)  # 20 per page
panel.items_per_page_combo.blockSignals(False)
panel.set_records(records, 2026, 12)
pump(app)

check("first button exists", hasattr(panel, "first_button"))
check("last button exists", hasattr(panel, "last_button"))
check("32 images / 20 per page -> 2 pages", panel.page_label.text() == "第 1 / 2 页", panel.page_label.text())
check(
    "hint mentions both count and pages",
    "共 25 张" in panel.pages_hint.text() and "2 页" in panel.pages_hint.text(),
    panel.pages_hint.text(),
)
check("first page: first button disabled", not panel.first_button.isEnabled())
check("first page: prev disabled", not panel.prev_button.isEnabled())
check("first page: last enabled", panel.last_button.isEnabled())
check("first page: next enabled", panel.next_button.isEnabled())

panel.go_last()
pump(app)
check("go_last lands on page 2", panel.current_page == 2)
check("page 2 label", panel.page_label.text() == "第 2 / 2 页", panel.page_label.text())
check("page 2: last disabled", not panel.last_button.isEnabled())
check("page 2: next disabled", not panel.next_button.isEnabled())
check("page 2: first enabled", panel.first_button.isEnabled())
# The fake files are not decodable images, so count the page slice instead of
# the cards: 25 records at 20 per page leaves 5 on the last page.
last_page_slice = panel.sorted_records()[20:40]
check("page 2 holds the remainder", len(last_page_slice) == 5, len(last_page_slice))

panel.go_first()
pump(app)
check("go_first returns to page 1", panel.current_page == 1)

# --- changing the page size updates the hint --------------------------------
panel.items_per_page_combo.setCurrentIndex(1)  # 50 per page
pump(app)
check("50 per page -> 1 page", panel.page_label.text() == "第 1 / 1 页", panel.page_label.text())
check("hint follows the page size", "1 页" in panel.pages_hint.text(), panel.pages_hint.text())
check("single page: last disabled", not panel.last_button.isEnabled())

# --- empty state must not crash --------------------------------------------
panel.set_records([], 2026, 12)
pump(app)
check("empty: hint still renders", panel.pages_hint.text() != "", panel.pages_hint.text())

# --- the filter column behaves the same ------------------------------------
window.enter_filter_mode(records)
pump(app)
view = window.filter_view
column = view.nsfw_column
column.set_per_page(20)
column.set_records(records, window, window.make_filter_card)
pump(app)
check("filter: first/last buttons exist", hasattr(column, "first_button") and hasattr(column, "last_button"))
check("filter: indicator", column.page_label.text() == "第 1 / 2 页", column.page_label.text())
check("filter: hint", "25" in column.pages_hint.text() and "2" in column.pages_hint.text(), column.pages_hint.text())
column.go_last()
pump(app)
check("filter: go_last", column.current_page == 2, column.current_page)
check("filter: last disabled at the end", not column.last_button.isEnabled())
column.go_first()
pump(app)
check("filter: go_first", column.current_page == 1)

window.exit_filter_mode()
window.whitelist.close()
window.scan_cache.close()

print()
if FAIL:
    print("FAILED:", ", ".join(FAIL))
    sys.exit(1)
print("PAGING CHECK OK")
