"""0.0.2 behaviour: selection-scoped whitelist, thumbnail LRU, incremental delete.

Covers four things that used to be wrong or slow:

* "add to whitelist" whitelists the **selected** images instead of the column;
* a matching "remove from whitelist" exists and acts on the selection too;
* thumbnails are cached, and a deleted image is evicted from that cache;
* deleting drops just the affected cards instead of re-rendering the page.
"""

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from lib import thumbs  # noqa: E402
from lib import whitelist as whitelist_module  # noqa: E402
from lib.core import FileRecord  # noqa: E402
from lib.QQCleanerApp import QQCleanerApp  # noqa: E402

failures = []


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"  {status}  {name}" + (f"  {detail}" if detail else ""))
    if not condition:
        failures.append(name)


app = QApplication.instance() or QApplication([])
tmp = tempfile.mkdtemp(prefix="sel-wl-")

paths = []
for index in range(6):
    path = os.path.join(tmp, f"img_{index}.png")
    image = QImage(48, 36, QImage.Format.Format_RGB32)
    image.fill(QColor(30 * index, 90, 150))
    assert image.save(path, "PNG")
    paths.append(path)

records = [
    FileRecord(path, os.path.getsize(path), 1.0, 1.0, 1.0)
    for path in reversed(paths)
]
by_path = {record.path: record for record in records}

print("== thumbnail cache ==")
thumbs.clear_cache()
first = thumbs.cached_thumbnail(paths[0])
stats = thumbs.cache_stats()
check("first call misses", stats["misses"] == 1, str(stats))
check("first call returns a pixmap", first is not None and not first.isNull())
second = thumbs.cached_thumbnail(paths[0])
stats = thumbs.cache_stats()
check("second call hits", stats["hits"] == 1, str(stats))
check("cached pixmap is the same object", second is first)
check(
    "cache is bounded",
    thumbs._CACHE_LIMIT >= 1000,
    str(thumbs._CACHE_LIMIT),
)
thumbs.forget(paths[0])
miss_before = thumbs.cache_stats()["misses"]
thumbs.cached_thumbnail(paths[0])
check(
    "forgotten entry misses again",
    thumbs.cache_stats()["misses"] == miss_before + 1,
    str(thumbs.cache_stats()),
)

print("== legacy whitelist is emptied once ==")
legacy = whitelist_module.Whitelist(os.path.join(tmp, "legacy.sqlite3"))
legacy.add(paths[:3])
check("legacy store seeded", len(legacy) == 3, str(len(legacy)))
cleared = legacy.clear()
check("clear removes everything", cleared == 3 and len(legacy) == 0, str(cleared))

print("== column: whitelist acts on the selection ==")
window = QQCleanerApp()
window.whitelist = whitelist_module.Whitelist(os.path.join(tmp, "app.sqlite3"))
window.enter_filter_mode(records)
view = window.filter_view
window.apply_filter_hits(records, {record.path: 0.5 for record in records}, None)
app.processEvents()

column = view.nsfw_column
column.records = list(records)
column.selected_paths = {records[1].path, records[4].path}
column.update_buttons()
check(
    "add button enabled with a selection",
    column.whitelist_button.isEnabled(),
)
check(
    "remove button enabled with a selection",
    column.unwhitelist_button.isEnabled(),
)
check(
    "remove button label is translated",
    column.unwhitelist_button.text() == window.i18n("whitelist_remove"),
    column.unwhitelist_button.text(),
)

column.request_whitelist()
norm = whitelist_module.normalise
listed = {path for path in window.whitelist.paths()}
check(
    "only the selected two were whitelisted",
    listed == {norm(records[1].path), norm(records[4].path)},
    str(sorted(listed)),
)
check(
    "the rest of the column stayed out",
    norm(records[0].path) not in listed and norm(records[2].path) not in listed,
)

column.selected_paths = {records[1].path}
column.update_buttons()
column.request_unwhitelist()
listed = {path for path in window.whitelist.paths()}
check(
    "remove took just the selected one off",
    listed == {norm(records[4].path)},
    str(sorted(listed)),
)

column.selected_paths = set()
column.update_buttons()
check(
    "no selection disables both buttons",
    not column.whitelist_button.isEnabled()
    and not column.unwhitelist_button.isEnabled(),
)

print("== column: page size is per column ==")
check(
    "columns expose the new page sizes",
    [column.per_page_combo.itemData(i) for i in range(column.per_page_combo.count())]
    == [20, 50, 100, 500, 1000],
    str(
        [
            column.per_page_combo.itemData(i)
            for i in range(column.per_page_combo.count())
        ]
    ),
)
view.nsfw_column.set_per_page(500)
app.processEvents()
check(
    "one column changing does not move the other",
    view.nsfw_column.per_page == 500 and view.sfw_column.per_page == 20,
    f"{view.nsfw_column.per_page}/{view.sfw_column.per_page}",
)
view.nsfw_column.set_per_page(20)
app.processEvents()

print("== preview: deleting drops cards instead of re-rendering ==")
panel = window.preview_panel
panel.items_per_page_combo.blockSignals(True)
panel.items_per_page_combo.setCurrentIndex(0)
panel.items_per_page_combo.blockSignals(False)
panel.set_records(records, 2026, 12)
for _ in range(40):
    app.processEvents()
    if len(panel.cards) == len(records):
        break
check("page filled", len(panel.cards) == len(records), str(len(panel.cards)))

token_before = panel._render_token
removed = {records[0].path}
dropped = panel.drop_paths(removed)
app.processEvents()
check("drop_paths reports a change", dropped is True)
check(
    "no full re-render happened",
    panel._render_token == token_before,
    f"{token_before} -> {panel._render_token}",
)
check(
    "the deleted card is gone",
    all(card.record.path != records[0].path for card in panel.cards),
)
check(
    "the remaining cards are still there",
    len(panel.cards) == len(records) - 1,
    str(len(panel.cards)),
)
check(
    "records shrank by one",
    len(panel.all_records) == len(records) - 1,
    str(len(panel.all_records)),
)
check(
    "dropping an unknown path is a no-op",
    panel.drop_paths({"C:/nope/missing.png"}) is False,
)

# Putting the same list back must not rebuild: that is what makes the month
# refresh after a delete instant.
token_before = panel._render_token
panel.set_records(list(panel.all_records), 2026, 12)
check(
    "same content does not re-render",
    panel._render_token == token_before,
    f"{token_before} -> {panel._render_token}",
)

print("== preview: the delete path uses the incremental one ==")
window.exit_filter_mode()
app.processEvents()
fresh = [record for record in records if record.path != records[0].path]
panel.set_records(fresh, 2026, 12)
for _ in range(40):
    app.processEvents()
    if len(panel.cards) == len(fresh):
        break
window.records = list(fresh)
window.groups = []
from lib.QQCleanerApp import MonthGroup  # noqa: E402

window.groups = [
    MonthGroup(2026, 12, sum(record.size for record in fresh), tuple(fresh))
]
window.group_map = {(2026, 12): window.groups[0]}
token_before = panel._render_token
window.remove_deleted_paths([fresh[1].path])
app.processEvents()
check(
    "remove_deleted_paths kept the render token",
    panel._render_token == token_before,
    f"{token_before} -> {panel._render_token}",
)
check(
    "and the card really went away",
    all(card.record.path != fresh[1].path for card in panel.cards),
)

print("== page size choices in the main preview ==")
combo = window.preview_panel.items_per_page_combo
values = [combo.itemData(i) for i in range(combo.count())]
check("preview offers 20/50/100/500/1000", values == [20, 50, 100, 500, 1000], str(values))

window.whitelist.close()
print()
if failures:
    print("FAILED:", ", ".join(failures))
    sys.exit(1)
print("SELECTION + WHITELIST + CACHE CHECK OK")
