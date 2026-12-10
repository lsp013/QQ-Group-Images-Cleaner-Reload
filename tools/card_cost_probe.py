"""Probe where the per-card cost comes from when a page is deep."""

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from PySide6.QtGui import QColor, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from lib import thumbs  # noqa: E402
from lib.core import FileRecord  # noqa: E402
from lib.QQCleanerApp import QQCleanerApp  # noqa: E402
from tools.preview_perf import collect  # noqa: E402


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    window = QQCleanerApp()
    window.resize(1180, 760)
    window.show()
    for _ in range(4):
        app.processEvents()
    panel = window.preview_panel
    panel.items_per_page_combo.blockSignals(True)
    panel.items_per_page_combo.setCurrentIndex(4)
    panel.items_per_page_combo.blockSignals(False)
    panel.set_records([], None, None)

    records = collect(r"E:\QQfiles\136356729\Image\Group2", 400)
    thumbs.clear_cache()
    # Pre-decode so decoding never lands inside the measurement.
    for record in records:
        thumbs.cached_thumbnail_image(record.path)

    from lib.QQCleanerApp import ThumbnailCard  # noqa: E402

    totals = {"init": 0.0, "add": 0.0, "show": 0.0}
    for index, record in enumerate(records):
        pixmap = thumbs.peek_thumbnail(record.path) or QPixmap()
        start = time.perf_counter()
        card = ThumbnailCard(record, pixmap, panel.scroll_widget)
        after_init = time.perf_counter()
        card.selection_host = panel
        panel.flow_layout.addWidget(card)
        after_add = time.perf_counter()
        card.show()
        after_show = time.perf_counter()
        panel.cards.append(card)
        panel._cards_by_path[record.path] = card
        totals["init"] += after_init - start
        totals["add"] += after_add - after_init
        totals["show"] += after_show - after_add
        if index in (0, 49, 99, 199, 299, 399):
            print(
                f"after {index + 1:4d} cards: "
                f"init={(after_init - start) * 1000:7.2f}ms "
                f"add={(after_add - after_init) * 1000:7.2f}ms "
                f"show={(after_show - after_add) * 1000:7.2f}ms "
                f"| cumulative {sum(totals.values()):6.2f}s"
            )
        if index % 25 == 0:
            app.processEvents()
    print(
        f"TOTALS init={totals['init']:.2f}s add={totals['add']:.2f}s "
        f"show={totals['show']:.2f}s"
    )

    # Same 200 cards built off-tree first, then attached.
    off_host = QWidget()
    off_host.resize(1180, 700)
    start = time.perf_counter()
    built = [ThumbnailCard(r, thumbs.peek_thumbnail(r.path) or QPixmap(), off_host) for r in records[:200]]
    build_time = time.perf_counter() - start
    start = time.perf_counter()
    off_host.show()
    app.processEvents()
    show_time = time.perf_counter() - start
    print(
        f"off-tree: build 200 = {build_time * 1000:.0f}ms, "
        f"showing the container = {show_time * 1000:.0f}ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
