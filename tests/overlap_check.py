"""Regression: thumbnails must never stack on the same cell.

The "first picture is two pictures on top of each other" report came from
FlowLayout only positioning children inside setGeometry(); cards built in
refresh() kept the default (0, 0) / zero-size geometry until something else
triggered a relayout, so the whole page painted in the first cell.
"""

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from lib.QQCleanerApp import QQCleanerApp
from lib.FilterView import FilterColumn

FAILURES = []


def check(condition, message):
    if condition:
        print(f"PASS {message}")
    else:
        print(f"FAIL {message}")
        FAILURES.append(message)


def cards_of(host):
    return [c for c in host.children() if c.__class__.__name__ == "ThumbnailCard"]


def assert_no_overlap(panel, tag):
    """Every card sits in its own cell, on a fully laid-out grid."""

    host = panel.scroll_widget
    live = cards_of(host)
    check(len(live) == len(panel.cards), f"{tag}: no leftover cards ({len(live)})")

    rects = []
    for card in live:
        rect = card.geometry()
        check(rect.width() > 0 and rect.height() > 0, f"{tag}: card has a real size")
        rects.append(rect)

    positions = [(r.x(), r.y()) for r in rects]
    duplicates = {
        pos: positions.count(pos) for pos in set(positions) if positions.count(pos) > 1
    }
    check(not duplicates, f"{tag}: no two cards share a cell {duplicates or ''}")

    overlapping = []
    for i, first in enumerate(rects):
        for second in rects[i + 1 :]:
            if first.intersects(second):
                overlapping.append((first, second))
    check(not overlapping, f"{tag}: no overlapping rectangles ({len(overlapping)})")

    check(
        all(card.isVisible() for card in live),
        f"{tag}: every card is visible",
    )


def load_records(limit=12):
    import json

    from lib.core import FileRecord

    sample = Path(
        os.environ.get(
            "QQ_SAMPLE_JSON",
            Path(__file__).resolve().parent.parent.parent / "bench" / "sample.json",
        )
    )
    if not sample.is_file():
        return []
    data = json.loads(sample.read_text(encoding="utf-8"))
    records = []
    for path in data["paths"][:limit]:
        if Path(path).is_file():
            st = Path(path).stat()
            records.append(
                FileRecord(path, st.st_size, st.st_ctime, st.st_mtime, st.st_atime)
            )
    return records


def main():
    app = QApplication(sys.argv)
    window = QQCleanerApp()
    window.resize(1180, 760)
    window.show()
    app.processEvents()

    records = load_records(12)
    if not records:
        print("OVERLAP CHECK SKIPPED (bench/sample.json or its images are missing)")
        return 0
    check(bool(records), f"sample images available ({len(records)})")

    panel = window.preview_panel
    # Case that used to break: set_records right after construction, before any
    # resize event reached the scroll area.
    panel.set_records(records, 2026, 11, None)
    assert_no_overlap(panel, "first set_records (no pump)")

    app.processEvents()
    assert_no_overlap(panel, "first set_records (pumped)")

    # Paging / month switching rebuilds the cards too.
    panel.set_records(records[6:], 2026, 10, None)
    assert_no_overlap(panel, "second set_records (no pump)")

    panel.change_page(1)
    panel.change_page(-1)
    assert_no_overlap(panel, "after page change")

    # Same trap inside the filter columns.  Enter filter mode first, otherwise
    # the whole view is hidden and every child reports isVisible() == False.
    window.enter_filter_mode(records)
    app.processEvents()

    host = window.filter_view.nsfw_column
    host.per_page = 8
    host.set_records(records, window, window.make_filter_card)
    assert_no_overlap(host, "filter column (no pump)")

    app.processEvents()
    assert_no_overlap(host, "filter column (pumped)")

    print()
    if FAILURES:
        print(f"OVERLAP CHECK FAILED ({len(FAILURES)} problems)")
        return 1
    print("OVERLAP CHECK OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
