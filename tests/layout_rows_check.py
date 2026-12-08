"""Check the control rows for overlap at several window widths."""
import os
import sys

os.environ.pop("QT_QPA_PLATFORM", None)
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from PySide6.QtWidgets import QApplication  # noqa: E402

from lib.QQCleanerApp import QQCleanerApp  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
window = QQCleanerApp()
window.show()

failures = []


def rect_of(widget):
    top_left = widget.mapTo(window, widget.rect().topLeft())
    return (top_left.x(), top_left.y(), widget.width(), widget.height())


def overlaps(first, second):
    ax, ay, aw, ah = first
    bx, by, bw, bh = second
    dx = min(ax + aw, bx + bw) - max(ax, bx)
    dy = min(ay + ah, by + bh) - max(ay, by)
    return dx if dx > 0 and dy > 0 else 0


CONTROLS = [
    ("time_policy_label", "time_policy_label"),
    ("time_policy_combo", "time_policy_combo"),
    ("delete_mode_label", "delete_mode_label"),
    ("delete_mode_segment", "delete_mode_segment"),
    ("delete_label", "delete_label"),
    ("start_date_label", "start_date_label"),
    ("start_year", "start_year_spinbox"),
    ("start_month", "start_month_spinbox"),
    ("end_date_label", "end_date_label"),
    ("end_year", "end_year_spinbox"),
    ("end_month", "end_month_spinbox"),
    ("delete_button", "delete_button"),
]

for width in (1180, 1100, 1000, 920, 860):
    window.resize(width, 760)
    app.processEvents()
    actual = window.width()
    boxes = {}
    for name, attribute in CONTROLS:
        widget = getattr(window, attribute, None)
        if widget is None:
            continue
        if not widget.isVisible():
            continue
        boxes[name] = rect_of(widget)

    print(f"\n--- window {width}px (actual {actual}) ---")
    for name, box in boxes.items():
        print(f"    {name:22s} x={box[0]:5d} y={box[1]:4d} w={box[2]:4d} h={box[3]:3d}")

    problems = []
    names = list(boxes)
    for index, first in enumerate(names):
        for second in names[index + 1:]:
            amount = overlaps(boxes[first], boxes[second])
            if amount > 0:
                problems.append(f"{first} <-> {second} by {amount}px")
    # Anything sticking out of the window horizontally.
    for name, (x, _y, w, _h) in boxes.items():
        if x + w > actual:
            problems.append(f"{name} overflows right edge by {x + w - actual}px")
        if x < 0:
            problems.append(f"{name} starts left of the window at {x}")

    if problems:
        failures.extend(f"{width}px: {item}" for item in problems)
        for item in problems:
            print(f"    OVERLAP {item}")
    else:
        print("    OK no overlap")

window.close()
print()
if failures:
    print(f"LAYOUT PROBLEMS: {failures}")
    sys.exit(1)
print("LAYOUT ROWS OK")
