"""Measure the left-panel button row at several window widths."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from PySide6.QtWidgets import QApplication

from lib.QQCleanerApp import QQCleanerApp

app = QApplication.instance() or QApplication(sys.argv)
window = QQCleanerApp()
window.show()
app.processEvents()

buttons = [
    ("select_all", window.select_all_months_button),
    ("invert", window.invert_months_button),
    ("clear", window.clear_months_button),
    ("nsfw", window.nsfw_button),
]

for width in (1180, 1100, 1000, 980):
    window.resize(width, 760)
    app.processEvents()
    panel = window.select_all_months_button.parent()
    print(f"--- requested {width}, window {window.width()} panel {panel.width()}")
    total = 0
    for name, button in buttons:
        geo = button.geometry()
        total += geo.width()
        print(f"    {name:10s} x={geo.x():4d} w={geo.width():4d} text_w={button.sizeHint().width():4d}")
    print(f"    sum button widths = {total}, panel width = {panel.width()}")
    overlap = False
    ordered = sorted(buttons, key=lambda item: item[1].geometry().x())
    for left, right in zip(ordered, ordered[1:]):
        if left[1].geometry().right() >= right[1].geometry().x():
            overlap = True
            print(f"    OVERLAP {left[0]} / {right[0]}")
    fits = ordered[-1][1].geometry().right() < panel.width()
    print(f"    overlap={overlap} fits={fits}")

window.close()
print("LAYOUT ROW CHECK DONE")
