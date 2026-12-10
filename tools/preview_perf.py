"""Measure what the preview does with a 1000-card page on real images.

Reports three numbers per page size:

* ``first paint``   -- how long until the window regains the event loop with
                       the first cards visible (this is what "smooth" means);
* ``all cards``     -- how long until every card widget exists;
* ``all painted``   -- how long until every thumbnail has its pixels.

Run with the real QQ folder, or pass any directory as ``argv[1]``.
"""

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from PySide6.QtWidgets import QApplication  # noqa: E402

from lib import thumbs  # noqa: E402
from lib.core import FileRecord  # noqa: E402
from lib.QQCleanerApp import QQCleanerApp  # noqa: E402

DEFAULT_ROOT = r"E:\QQfiles\136356729\Image\Group2"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".gif"}


def collect(root, limit):
    found = []
    for base, _dirs, files in os.walk(root):
        for name in files:
            if os.path.splitext(name)[1].lower() in IMAGE_EXT:
                path = os.path.join(base, name)
                try:
                    stat = os.stat(path)
                except OSError:
                    continue
                found.append(
                    FileRecord(path, stat.st_size, stat.st_mtime, stat.st_mtime, stat.st_ctime)
                )
                if len(found) >= limit:
                    return found
    return found


def pump_until(app, predicate, limit_seconds=60.0):
    start = time.perf_counter()
    while time.perf_counter() - start < limit_seconds:
        app.processEvents()
        if predicate():
            return time.perf_counter() - start
    return float("inf")


def painted(panel):
    return sum(
        1
        for card in panel.cards
        if card.image_label.pixmap() is not None
        and not card.image_label.pixmap().isNull()
    )


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_ROOT
    if not os.path.isdir(root):
        print(f"SKIP: {root} is not readable here")
        return 0

    app = QApplication.instance() or QApplication(sys.argv)
    window = QQCleanerApp()
    window.resize(1180, 760)
    window.show()
    for _ in range(4):
        app.processEvents()
    panel = window.preview_panel

    records = collect(root, 1000)
    print(f"images found: {len(records)}")
    if not records:
        print("SKIP: no images")
        return 0

    print(f"{'per page':>9} {'first paint':>12} {'all cards':>10} {'all painted':>12}")
    for per_page, index in ((20, 0), (100, 2), (500, 3), (1000, 4)):
        thumbs.clear_cache()
        # Reset the scope first: set_records() skips identical content, so
        # without this the timed call would be a no-op.
        panel.set_records([], None, None)
        panel.items_per_page_combo.blockSignals(True)
        panel.items_per_page_combo.setCurrentIndex(index)
        panel.items_per_page_combo.blockSignals(False)
        panel.current_page = 1

        start = time.perf_counter()
        panel.set_records(records, 2026, 12)
        # One processEvents() returns as soon as the first chunk is in place,
        # which is the moment the user can start reading thumbnails.
        app.processEvents()
        first_paint = time.perf_counter() - start
        cards_at_first = len(panel.cards)

        all_cards = pump_until(app, lambda: len(panel.cards) >= min(per_page, len(records)))
        total = min(per_page, len(records))
        all_painted = pump_until(
            app, lambda: painted(panel) >= total, limit_seconds=120.0
        )
        print(
            f"{per_page:>9} {first_paint * 1000:>9.0f} ms "
            f"{all_cards * 1000:>7.0f} ms {all_painted * 1000:>9.0f} ms "
            f"(cards after one turn: {cards_at_first}, painted: {painted(panel)})"
        )

    window.close()
    app.processEvents()
    print("PREVIEW PERF DONE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
