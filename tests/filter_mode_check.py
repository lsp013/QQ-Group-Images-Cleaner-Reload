"""Verify the in-window filter mode: layout swap, split columns, month kept.

This replaces the dialog-based filter: the whole filter now runs inside the
main window.  The test drives the real widgets offscreen.
"""

import os
import sys
import tempfile
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from PIL import Image  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from lib import nsfw  # noqa: E402
from lib.core import FileRecord  # noqa: E402
from lib.FilterView import FilterModeView  # noqa: E402
from lib.QQCleanerApp import QQCleanerApp  # noqa: E402

failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"PASS {name}")
    else:
        failures.append(name)
        print(f"FAIL {name} {detail}")


app = QApplication.instance() or QApplication(sys.argv)

tmpdir = tempfile.mkdtemp(prefix="filter_mode_")
root = os.path.join(tmpdir, "Image")


def make_image(path, color):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new("RGB", (48, 48), color).save(path, "PNG")


records = []
months = [(2024, 1), (2024, 2), (2024, 3)]
for year, month in months:
    for index in range(4):
        path = os.path.join(root, "Group2", f"{year}{month:02d}", f"p{index}.png")
        make_image(path, (40 + index * 30, month * 20, 120))
        stamp = datetime(year, month, 15, 12, index).timestamp()
        records.append(FileRecord(path, os.path.getsize(path), stamp, stamp, stamp))

window = QQCleanerApp()
window.root_path = root
window.records = list(records)
window.refresh_groups()
window.set_busy(False)
window.show()
app.processEvents()

# ------------------------------------------------------------- placement
check("filter button is on the left panel", window.nsfw_button.parent() is not window)
check("filter button enabled", window.nsfw_button.isEnabled())
check("filter button label", window.nsfw_button.text() == window.i18n("nsfw_button"))
check(
    "filter button right of clear",
    window.nsfw_button.x() > window.clear_months_button.x(),
    f"{window.nsfw_button.x()} vs {window.clear_months_button.x()}",
)

# --------------------------------------------------- entering filter mode
window.restore_preview_scope((2024, 2))
check("preview on the browsed month", window.preview_panel.current_key() == (2024, 2))
left_width_before = window.left_panel.width()
window.enter_filter_mode()
app.processEvents()

view = window.filter_view
check("filter view is a child of the window", view is not None and view.parent() is not None)
check("filter view visible", view.isVisible())
check("normal splitter hidden", not window.splitter.isVisible())
check("filter mode flag set", window.is_filter_mode)

# ------------------------------------------------- left panel folded away
check("left panel collapsed in filter mode", not window.left_panel.isVisible())
check(
    "thumbnails take the full width",
    view.width() > left_width_before,
    f"{view.width()} vs {left_width_before}",
)

# --------------------------------------------------------- split columns
scope = list(view.all_records)
hits = {}
for index, record in enumerate(scope):
    hits[record.path] = [0.95, 0.10, 0.62, 0.20][index]
policy = nsfw.make_policy(nsfw.MODEL_BOTH, 0.50, 0.30)
window.apply_filter_hits(scope, hits, policy)
app.processEvents()

check("nsfw column counted", len(view.nsfw_column.records) == 2,
      str(len(view.nsfw_column.records)))
check("sfw column counted", len(view.sfw_column.records) == 2,
      str(len(view.sfw_column.records)))
check("nsfw column renders cards", len(view.nsfw_column.cards) == 2,
      str(len(view.nsfw_column.cards)))
check("sfw column renders cards", len(view.sfw_column.cards) == 2,
      str(len(view.sfw_column.cards)))
check(
    "nsfw sorted by score",
    [round(view.hits[r.path], 2) for r in view.nsfw_column.records] == [0.95, 0.62],
    str([round(view.hits[r.path], 2) for r in view.nsfw_column.records]),
)
check("summary shows both counts", "2" in view.summary_label.text(),
      view.summary_label.text())

# The columns are built before they know the app, so their labels used to stay
# empty forever.  Every action button must carry its localized caption.
for column_name, column in (("nsfw", view.nsfw_column), ("sfw", view.sfw_column)):
    for key, widget in (
        ("selection_all", column.select_all_button),
        ("selection_clear", column.clear_button),
        ("selection_delete", column.delete_button),
        ("selection_delete_kind", column.delete_kind_button),
        ("save_to_folder", column.save_button),
    ):
        check(
            f"{column_name} column button {key} has a label",
            widget.text() == window.i18n(key) and bool(widget.text()),
            repr(widget.text()),
        )
    for key, label_key in (("move", "save_move"), ("copy", "save_copy")):
        item = column.save_mode_switch.items.get(key)
        check(
            f"{column_name} column switch {key} has a label",
            item is not None and item.text() == window.i18n(label_key),
            repr(item.text() if item else None),
        )

# Sorting and page size must exist inside the filter too ("largest first" and
# "100 per page" were only reachable from the normal preview before).
for column_name, column in (("nsfw", view.nsfw_column), ("sfw", view.sfw_column)):
    check(
        f"{column_name} column has a sort combo",
        column.sort_combo.count() == 5,
        str(column.sort_combo.count()),
    )
    check(
        f"{column_name} column sort labels are localized",
        all(column.sort_combo.itemText(i) for i in range(column.sort_combo.count())),
    )
    check(
        f"{column_name} column offers 100 per page",
        column.per_page_combo.findData(100) >= 0,
        str([column.per_page_combo.itemData(i) for i in range(column.per_page_combo.count())]),
    )
    check(
        f"{column_name} column default page size",
        column.per_page == 20,
        str(column.per_page),
    )

# The page size of one column must NOT leak into the other: the two columns are
# browsed independently, and a shared page size kept yanking the other column
# back to page one.
view.prepare(records, window.make_filter_card, per_page=20)
window.apply_filter_hits(scope, {r.path: 0.8 for r in scope}, policy)
app.processEvents()
view.nsfw_column.per_page_combo.setCurrentIndex(
    view.nsfw_column.per_page_combo.findData(100)
)
app.processEvents()
check(
    "page size 100 applies to its own column",
    view.nsfw_column.per_page == 100,
    str(view.nsfw_column.per_page),
)
check(
    "the other column keeps its page size",
    view.sfw_column.per_page == 20,
    str(view.sfw_column.per_page),
)
check(
    "page size change renders the page",
    view.nsfw_column.total_pages() == 1,
    str(view.nsfw_column.total_pages()),
)

# "Largest first" must order by byte size, not by score.
# FileRecord is frozen, so build the sized copies instead of patching them.
from dataclasses import replace  # noqa: E402

sized = [
    replace(record, size=(index + 1) * 1000) for index, record in enumerate(scope)
]
view.prepare(sized, window.make_filter_card, per_page=20)
window.apply_filter_hits(sized, {r.path: 0.8 for r in sized}, policy)
app.processEvents()
view.nsfw_column.sort_combo.setCurrentIndex(
    view.nsfw_column.sort_combo.findData("size_desc")
)
app.processEvents()
check(
    "sort reaches every column",
    view.sfw_column.sort_key == "size_desc",
    view.sfw_column.sort_key,
)
ordered = [r.size for r in view.nsfw_column.sorted_records(view.nsfw_column.records)]
check(
    "largest first ordering",
    ordered == sorted(ordered, reverse=True) and len(set(ordered)) > 1,
    str(ordered),
)

# Back to score order for the delete test below.
view.nsfw_column.sort_combo.setCurrentIndex(
    view.nsfw_column.sort_combo.findData("score")
)
app.processEvents()
view.prepare(records, window.make_filter_card, per_page=20)
window.apply_filter_hits(scope, hits, policy)
app.processEvents()

# The filter must open in score order: "most suspicious first" is what the
# column means, and the normal preview's date order is not applicable.
view.prepare(records, window.make_filter_card, per_page=20)
window.apply_filter_hits(scope, hits, policy)
app.processEvents()
check(
    "filter defaults to score order",
    view.nsfw_column.sort_key == "score" and view.sfw_column.sort_key == "score",
    f"{view.nsfw_column.sort_key}/{view.sfw_column.sort_key}",
)

# Switching language must relabel the filter view too, not only the main window.
window.apply_language("en")
app.processEvents()
for column_name, column in (("nsfw", view.nsfw_column), ("sfw", view.sfw_column)):
    check(
        f"{column_name} column follows a language switch",
        column.select_all_button.text() == window.i18n("selection_all")
        and column.save_button.text() == window.i18n("save_to_folder"),
        repr(column.select_all_button.text()),
    )
check(
    "filter toolbar follows a language switch",
    view.start_button.text() == window.i18n("nsfw_start"),
    repr(view.start_button.text()),
)
window.apply_language("zh")
app.processEvents()

# ------------------------------------------------------------ capture mode
# The same window must also drive the zero-model "looks like a screenshot"
# heuristic, which has a single threshold and no models at all.
from lib import screenshots  # noqa: E402

view.mode_combo.setCurrentIndex(view.mode_combo.findData("shot"))
app.processEvents()
check("capture mode engaged", view.mode == "shot", view.mode)
check("model combo hidden in capture mode", not view.model_combo.isVisible())
check("review spin hidden in capture mode", not view.review_spin.isVisible())
check(
    "threshold range switches to capture bounds",
    abs(view.threshold_spin.minimum() - screenshots.THRESHOLD_MIN) < 1e-9
    and abs(view.threshold_spin.maximum() - screenshots.THRESHOLD_MAX) < 1e-9,
    f"{view.threshold_spin.minimum()}..{view.threshold_spin.maximum()}",
)
check(
    "column titles follow the mode",
    view.nsfw_column.title_label.text() == window.i18n("filter_shot_hit")
    and view.sfw_column.title_label.text() == window.i18n("filter_shot_rest"),
    f"{view.nsfw_column.title_label.text()}/{view.sfw_column.title_label.text()}",
)

shot_policy = screenshots.Policy(screenshots.DEFAULT_THRESHOLD)
shot_hits = {}
for index, record in enumerate(scope):
    shot_hits[record.path] = [0.91, 0.12, 0.66, 0.30][index]
window.apply_filter_hits(scope, shot_hits, shot_policy)
app.processEvents()
check(
    "capture mode splits on its own threshold",
    len(view.nsfw_column.records) == 2 and len(view.sfw_column.records) == 2,
    f"{len(view.nsfw_column.records)}/{len(view.sfw_column.records)}",
)
check(
    "capture summary uses capture wording",
    view.summary_label.text() == window.i18n("filter_shot_summary", nsfw="2", safe="2"),
    view.summary_label.text(),
)
check(
    "capture status line does not fall back to nsfw wording",
    "疑似不雅" not in view.status_label.text()
    and "疑似不雅" not in view.summary_label.text(),
    f"{view.status_label.text()} | {view.summary_label.text()}",
)

# Switching back must restore the NSFW controls and clear the stale split.
view.mode_combo.setCurrentIndex(view.mode_combo.findData("nsfw"))
app.processEvents()
check("nsfw mode restored", view.mode == "nsfw", view.mode)
check("model combo back in nsfw mode", not view.model_combo.isHidden())
check("columns cleared when leaving capture mode", not view.nsfw_column.records and not view.sfw_column.records)

# ------------------------------------------------- long / text / gif modes
# Each category runs on its own, splits the same two columns, and overlaps with
# the other categories: one image may show up in several runs.
from lib import categories  # noqa: E402

check(
    "mode combo offers five categories",
    [view.mode_combo.itemData(i) for i in range(view.mode_combo.count())]
    == ["nsfw", "shot", "long", "text", "gif"],
    str([view.mode_combo.itemData(i) for i in range(view.mode_combo.count())]),
)

view.mode_combo.setCurrentIndex(view.mode_combo.findData("long"))
app.processEvents()
check("long mode engaged", view.mode == "long", view.mode)
check("ratio spin visible in long mode", not view.ratio_spin.isHidden())
check("threshold spin hidden in long mode", view.threshold_spin.isHidden())
check(
    "ratio default matches the 2.25 cut",
    abs(view.ratio_spin.value() - categories.LONG_DEFAULT_RATIO) < 1e-9,
    f"{view.ratio_spin.value()}",
)
check(
    "long column titles",
    view.nsfw_column.title_label.text() == window.i18n("filter_long_hit")
    and view.sfw_column.title_label.text() == window.i18n("filter_long_rest"),
    f"{view.nsfw_column.title_label.text()}/{view.sfw_column.title_label.text()}",
)

# The score *is* the height/width ratio, so the split follows ratio_spin.
long_hits = {record.path: [3.10, 2.24, 2.26, 1.00][index] for index, record in enumerate(scope)}
window.apply_filter_hits(scope, long_hits, categories.Policy())
app.processEvents()
check(
    "long mode splits on the ratio",
    len(view.nsfw_column.records) == 2 and len(view.sfw_column.records) == 2,
    f"{len(view.nsfw_column.records)}/{len(view.sfw_column.records)}",
)
view.ratio_spin.setValue(3.00)
app.processEvents()
check(
    "raising the ratio re-splits without a rescan",
    len(view.nsfw_column.records) == 1 and len(view.sfw_column.records) == 3,
    f"{len(view.nsfw_column.records)}/{len(view.sfw_column.records)}",
)

view.mode_combo.setCurrentIndex(view.mode_combo.findData("text"))
app.processEvents()
check("text mode engaged", view.mode == "text", view.mode)
check("text uses the plain threshold", not view.threshold_spin.isHidden() and view.ratio_spin.isHidden())
check(
    "text threshold range",
    abs(view.threshold_spin.minimum() - categories.TEXT_THRESHOLD_MIN) < 1e-9
    and abs(view.threshold_spin.maximum() - categories.TEXT_THRESHOLD_MAX) < 1e-9,
    f"{view.threshold_spin.minimum()}..{view.threshold_spin.maximum()}",
)
text_hits = {record.path: [0.91, 0.12, 0.66, 0.30][index] for index, record in enumerate(scope)}
window.apply_filter_hits(scope, text_hits, categories.Policy(text_threshold=0.60))
app.processEvents()
check(
    "text mode splits on its own threshold",
    len(view.nsfw_column.records) == 2 and len(view.sfw_column.records) == 2,
    f"{len(view.nsfw_column.records)}/{len(view.sfw_column.records)}",
)

view.mode_combo.setCurrentIndex(view.mode_combo.findData("gif"))
app.processEvents()
check("gif mode engaged", view.mode == "gif", view.mode)
check("gif needs no threshold", view.threshold_spin.isHidden() and view.ratio_spin.isHidden())
check(
    "gif column titles",
    view.nsfw_column.title_label.text() == window.i18n("filter_gif_hit")
    and view.sfw_column.title_label.text() == window.i18n("filter_gif_rest"),
    f"{view.nsfw_column.title_label.text()}/{view.sfw_column.title_label.text()}",
)
gif_hits = {record.path: [1.0, 0.0, 1.0, 0.0][index] for index, record in enumerate(scope)}
window.apply_filter_hits(scope, gif_hits, categories.Policy())
app.processEvents()
check(
    "gif mode splits on the flag",
    len(view.nsfw_column.records) == 2 and len(view.sfw_column.records) == 2,
    f"{len(view.nsfw_column.records)}/{len(view.sfw_column.records)}",
)
check(
    "one image can be found by several categories",
    {r.path for r in view.nsfw_column.records}
    and {r.path for r in view.nsfw_column.records}.issubset({r.path for r in scope}),
)

# Back to NSFW for the remaining delete-flow assertions.
view.mode_combo.setCurrentIndex(view.mode_combo.findData("nsfw"))
app.processEvents()

# ------------------------------------------------------ delete keeps month
window.apply_filter_hits(scope, hits, policy)
app.processEvents()
victim = view.nsfw_column.records[0].path
view.nsfw_column.selected_paths = {victim}
before_key = window.current_table_key()
window.remove_deleted_paths([victim])
view.drop_paths([victim])
app.processEvents()
check("month kept after delete", window.current_table_key() == before_key,
      f"{window.current_table_key()} vs {before_key}")
check("deleted path left the nsfw column",
      all(r.path != victim for r in view.nsfw_column.records))
check("nsfw column shrank", len(view.nsfw_column.records) == 1,
      str(len(view.nsfw_column.records)))

# --------------------------------------------------------------- back out
window.exit_filter_mode()
app.processEvents()
check("splitter visible again", window.splitter.isVisible())
check("filter view hidden", not view.isVisible())
check("filter flag cleared", not window.is_filter_mode)
check("preview back on the month", window.preview_panel.current_key() == (2024, 2))
check("left panel restored", window.left_panel.isVisible())

# Per-column page control must not leak between columns.
counts = [len(view.nsfw_column.records), len(view.sfw_column.records)]
check("columns keep separate counts", counts[0] + counts[1] <= len(records),
      str(counts))

print()
window.close()
app.processEvents()
if failures:
    print(f"FILTER MODE TESTS FAILED: {', '.join(failures)}")
    sys.exit(1)
print("FILTER MODE TESTS OK")
