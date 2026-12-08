"""Layout audit for filter mode (the in-window result view).

A screenshot only tells you something looks wrong; these numbers say where.
Checks: the two toolbars fit, the columns are wide enough for a thumbnail
card, nothing is clipped, and it still holds at the minimum window width.
"""
import json
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(REPO)
sys.path.insert(0, REPO)

from PySide6.QtGui import QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from lib import nsfw  # noqa: E402
from lib.FilterView import COLUMN_MIN_WIDTH, FilterModeView  # noqa: E402
from lib.QQCleanerApp import ThumbnailCard  # noqa: E402

problems = []

with open(os.path.join(ROOT, "bench", "sample.json"), encoding="utf-8") as fh:
    paths = [p for p in json.load(fh)["paths"] if os.path.isfile(p)][:40]

app = QApplication(sys.argv)


class FakeApp:
    lang = "zh"
    root_path = os.path.dirname(paths[0])

    def i18n(self, key, **kwargs):
        from lib.i18n import I18N_STRINGS

        return I18N_STRINGS["zh"].get(key, key).format(**kwargs)

    def open_path(self, path):
        pass

    def open_folder(self, path):
        pass

    def delete_single_image(self, path):
        pass

    def delete_image_paths(self, paths, on_finished=None):
        pass

    def apply_filter_hits(self, records, hits, policy):
        pass


fake = FakeApp()


def card_factory(record, parent):
    from PySide6.QtGui import QPixmap

    pixmap = QPixmap(record.path)
    if pixmap.isNull():
        return None
    return ThumbnailCard(record, pixmap, parent, subtitle="0.42")


for width in (1180, 1000, 980):
    view = FilterModeView(fake)
    view.resize(width, 700)
    view.show()
    view.update_language()

    records = [__import__("lib.core", fromlist=["FileRecord"]).FileRecord(p, 1, 0, 0, 0)
               for p in paths]
    hits = {p: (0.9 if i % 5 == 0 else 0.1) for i, p in enumerate(paths)}
    view.set_results(records, hits, nsfw.make_policy(nsfw.MODEL_BOTH, 0.5, 0.3),
                     card_factory)
    for _ in range(6):
        app.processEvents()
    view.layout().activate()
    app.processEvents()

    print(f"== {width}px: view {view.width()}x{view.height()} ==")

    # 1. Both toolbars must fit without being squeezed into overlap.
    for name, widgets in (
        ("toolbar", [view.back_button, view.title_label, view.mode_combo,
                     view.start_button, view.stop_button]),
        ("policy row", [view.model_combo, view.threshold_label, view.threshold_spin,
                        view.review_label, view.review_spin,
                        view.ratio_label, view.ratio_spin]),
        ("status", [view.progress_bar, view.status_label, view.summary_label,
                    view.select_all_button, view.clear_button]),
    ):
        need = sum(w.sizeHint().width() for w in widgets) + 8 * (len(widgets) + 1)
        print(f"   {name} needs {need}px, has {view.width()}px")
        if need > view.width():
            problems.append(f"{width}px {name} needs {need}px, only {view.width()}px")

    # 2. Each column must fit at least one 154px card plus its margins.
    for column in view.columns():
        print(f"   column {column.width()}px (min {COLUMN_MIN_WIDTH})")
        if column.width() < COLUMN_MIN_WIDTH:
            problems.append(f"{width}px column only {column.width()}px")

    # 3. Text must not be clipped anywhere.
    labels = [
        ("title", view.title_label),
        ("status", view.status_label),
        ("summary", view.summary_label),
        ("nsfw count", view.nsfw_column.count_label),
        ("sfw count", view.sfw_column.count_label),
        ("back", view.back_button),
        ("start", view.start_button),
        ("stop", view.stop_button),
    ]
    for name, widget in labels:
        text = widget.text()
        if not text or not widget.isVisible():
            continue
        # A QLabel sizes itself to the text advance exactly, so compare against
        # that -- adding padding here would flag every label as clipped.
        need = QFontMetrics(widget.font()).horizontalAdvance(text)
        if need > widget.width() + 2:
            problems.append(
                f"{width}px {name} clipped: needs {need}px has {widget.width()}px"
            )

    # 4. The threshold boxes must be readable (the original bug).
    for name, spin in (("threshold", view.threshold_spin), ("review", view.review_spin)):
        edit = spin.lineEdit()
        print(f"   {name} spin edit w={edit.width()} text={edit.text()!r}")
        if edit.width() < 40:
            problems.append(f"{width}px {name} spin edit is {edit.width()}px wide")

    # 5. Each column's sort / page-size row must stay on one line, and the
    #    "100 per page" entry must be reachable from that combo.
    for name, column in (("nsfw", view.nsfw_column), ("sfw", view.sfw_column)):
        row = [column.sort_label, column.sort_combo,
               column.per_page_label, column.per_page_combo]
        need = sum(w.sizeHint().width() for w in row) + 6 * (len(row) + 1)
        print(f"   {name} view row needs {need}px, column {column.width()}px")
        if need > column.width():
            problems.append(
                f"{width}px {name} view row needs {need}px, only {column.width()}px"
            )
        if column.per_page_combo.findData(100) < 0:
            problems.append(f"{width}px {name} per page combo has no 100")
        if column.sort_combo.count() < 5:
            problems.append(
                f"{width}px {name} sort combo has {column.sort_combo.count()} items"
            )

        save_row = [column.save_mode_switch, column.save_button, column.whitelist_button]
        need = sum(w.sizeHint().width() for w in save_row) + 6 * (len(save_row) + 1)
        print(f"   {name} save row needs {need}px, column {column.width()}px")
        if need > column.width():
            problems.append(
                f"{width}px {name} save row needs {need}px, only {column.width()}px"
            )

    view.close()
    view.deleteLater()
    app.processEvents()

print()
if problems:
    print("PROBLEMS:")
    for item in problems:
        print("  -", item)
    sys.exit(1)
print("LAYOUT OK")
