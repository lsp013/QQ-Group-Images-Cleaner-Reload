"""Regression: the control strips must never overlap when the window narrows.

Both strips are ``WrapRow`` (lib/wrap_row.py): they put a group on the next line
when it stops fitting, instead of squeezing the buttons until their labels sit
on top of each other.  On top of that the strips are supposed to be *shorter*
than the old stacked rows, because every pixel they use is a pixel the
thumbnails lose.

The top strip lives in the main view and the other two in the filter view, so
each is measured in its own view: ``enter_filter_mode`` hides the main page and
a hidden widget keeps whatever geometry it had last time.
"""

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from lib.QQCleanerApp import QQCleanerApp
from lib.core import FileRecord

FAILURES = []


def check(condition, message):
    if condition:
        print(f"PASS {message}")
    else:
        print(f"FAIL {message}")
        FAILURES.append(message)


def load_records(limit=10):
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


def direct_children(widget):
    return [
        child
        for child in widget.findChildren(
            QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly
        )
        if child.isVisible()
    ]


def check_strip(strip, tag, max_lines=2):
    children = direct_children(strip)
    check(bool(children), f"{tag}: strip has visible children ({len(children)})")

    lines = strip.lines()
    heights = strip.line_heights()
    check(0 < lines <= max_lines, f"{tag}: strip uses at most {max_lines} line(s) ({lines})")
    expected = sum(heights) + strip.V_GAP * max(0, len(heights) - 1)
    check(
        abs(strip.height() - expected) <= 1,
        f"{tag}: height covers its {lines} line(s) ({strip.height()} vs {expected})",
    )

    overlapping = []
    for index, first in enumerate(children):
        for second in children[index + 1 :]:
            hit = first.geometry().intersected(second.geometry())
            if hit.width() > 0 and hit.height() > 0:
                overlapping.append((first.geometry(), second.geometry()))
    check(not overlapping, f"{tag}: no two controls overlap {overlapping or ''}")

    overflowing = [
        (child.geometry().x(), child.geometry().right(), strip.width())
        for child in children
        if child.geometry().x() < 0 or child.geometry().right() > strip.width()
    ]
    check(not overflowing, f"{tag}: nothing overflows the strip {overflowing or ''}")

    zero = [child.geometry() for child in children if child.geometry().width() <= 0]
    check(not zero, f"{tag}: every control keeps a real width {zero or ''}")
    return lines


def same_line(first, second):
    """True when the two boxes share vertical space (labels are shorter)."""

    a = first.geometry()
    b = second.geometry()
    return a.top() < b.bottom() and b.top() < a.bottom()


def comes_after(first, second):
    """Layout order: on the same line to the right, or on a line below."""

    a = first.geometry()
    b = second.geometry()
    if same_line(first, second):
        return a.x() >= b.x()
    return a.y() > b.y()


def dump(prefix, strip):
    print(f"    {prefix}: width {strip.width()}, lines {strip.lines()}, height {strip.height()}")


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    window = QQCleanerApp()
    window.show()
    records = load_records(10)

    # ---- main view: the top strip alone -----------------------------
    for width, height in ((1180, 760), (1100, 760), (1000, 700), (980, 640)):
        window.resize(width, height)
        app.processEvents()
        app.processEvents()
        actual_w = window.width()
        print(f"\n--- main view {width}x{height} (actual {actual_w}x{window.height()}) ---")
        strip = window.top_controls
        dump("top strip", strip)
        lines = check_strip(strip, f"{actual_w}px top strip")
        # Wrapping is only allowed when the strip is genuinely too narrow: with
        # room for every group the row must stay on one line.
        needed = sum(
            strip._group_width(strip._preferred_widths(group))
            for group in strip._groups
        ) + strip.H_GAP * (len(strip._groups) - 1)
        if strip.width() >= needed:
            check(
                lines == 1,
                f"{actual_w}px top strip fits in one line "
                f"(needs {needed}, has {strip.width()}, uses {lines})",
            )

        # The date range now shares that strip instead of owning a row.
        check(
            comes_after(window.start_date_label, window.delete_mode_segment),
            f"{actual_w}px: date range follows the delete mode",
        )
        check(
            comes_after(window.start_year_spinbox, window.delete_label),
            f"{actual_w}px: start date follows its label",
        )
        check(
            comes_after(window.end_year_spinbox, window.end_date_label),
            f"{actual_w}px: end date follows its label",
        )
        check(
            comes_after(window.delete_button, window.end_year_spinbox),
            f"{actual_w}px: delete button ends the strip",
        )

    # ---- filter view: the two column strips --------------------------
    if not records:
        print("\nCONTROL STRIP CHECK SKIPPED filter columns (bench/sample.json missing)")
    else:
        window.enter_filter_mode(records)
        app.processEvents()
        for width, height in ((1180, 760), (1000, 700), (980, 640)):
            window.resize(width, height)
            app.processEvents()
            app.processEvents()
            actual_w = window.width()
            print(f"\n--- filter view {width}x{height} (actual {actual_w}x{window.height()}) ---")
            for column in (window.filter_view.nsfw_column, window.filter_view.sfw_column):
                row = column.controls_row
                dump(f"{column.title_label.text()} strip", row)
                lines = check_strip(
                    row,
                    f"{actual_w}px column strip",
                    max_lines=2 if row.width() >= 520 else 3,
                )
                check(
                    comes_after(column.save_button, column.delete_kind_button),
                    f"{actual_w}px: save follows the delete buttons",
                )
                check(
                    comes_after(column.whitelist_button, column.save_button),
                    f"{actual_w}px: whitelist follows save",
                )
                check(
                    comes_after(column.unwhitelist_button, column.whitelist_button),
                    f"{actual_w}px: whitelist pair keeps its order",
                )
                scroll = column.scroll_area
                print(f"    column thumbnails: {scroll.height()} px")
                floor = 180 if actual_w >= 1180 else 50
                check(
                    scroll.height() >= floor,
                    f"{actual_w}px: thumbnails get >= {floor} px ({scroll.height()})",
                )
            # Both columns must use the same number of lines, otherwise the two
            # grids start at different heights.
            first = window.filter_view.nsfw_column.controls_row.lines()
            second = window.filter_view.sfw_column.controls_row.lines()
            check(first == second, f"{actual_w}px: both columns stack equally ({first}/{second})")

    # ---- below the minimum size -------------------------------------
    window.setMinimumSize(0, 0)
    window.resize(700, 640)
    app.processEvents()
    app.processEvents()
    print(f"\n--- forced narrow {window.width()}x{window.height()} ---")
    for column in (window.filter_view.nsfw_column, window.filter_view.sfw_column):
        check_strip(column.controls_row, "narrow column strip", max_lines=4)
    window.showNormal()
    window.resize(980, 640)
    app.processEvents()
    check_strip(window.top_controls, "narrow top strip")

    window.close()
    print()
    if FAILURES:
        print(f"CONTROL STRIP CHECK FAILED ({len(FAILURES)} problems)")
        return 1
    print("CONTROL STRIP CHECK OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
