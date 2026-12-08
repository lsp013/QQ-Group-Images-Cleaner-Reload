"""Check the main window's rows still fit after the filter button moved.

The content-filter button now lives on the left panel next to "select all /
invert / clear", so the path row no longer contains it and the selection row
is the tight one.
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from PySide6.QtWidgets import QApplication  # noqa: E402

from lib.QQCleanerApp import QQCleanerApp  # noqa: E402

app = QApplication(sys.argv)
window = QQCleanerApp()
window.resize(1180, 760)
window.show()
for _ in range(5):
    app.processEvents()

path_row = [
    window.folder_label,
    window.path_edit,
    window.auto_select_button,
    window.browse_button,
    window.scan_button,
]
print("window:", window.width(), "x", window.height())
for w in path_row:
    print(f"  {type(w).__name__:<18} x={w.x():<4} w={w.width():<4} "
          f"hint={w.sizeHint().width():<4} text={w.text()[:12]!r}")

need = sum(w.sizeHint().width() for w in path_row)
print("path row hint sum:", need, "path_edit width:", window.path_edit.width())

problems = []
if window.path_edit.width() < 220:
    problems.append(f"path edit squeezed to {window.path_edit.width()}px")
for w in path_row:
    if w.x() + w.width() > window.width():
        problems.append(f"{type(w).__name__} overflows: x+w={w.x() + w.width()}")

# The month toolbar carries five buttons; it must fit inside the left panel.
month_row = [
    window.select_all_months_button,
    window.invert_months_button,
    window.clear_months_button,
    window.nsfw_button,
]
print()
for w in month_row:
    print(f"  {type(w).__name__:<18} x={w.x():<4} w={w.width():<4} "
          f"hint={w.sizeHint().width():<4} text={w.text()[:12]!r}")
month_need = sum(w.sizeHint().width() for w in month_row) + 8 * (len(month_row) + 1)
print("month row needs:", month_need, "left panel:", window.left_panel.width())
if month_need > window.left_panel.width():
    problems.append(f"month row needs {month_need}px, panel has {window.left_panel.width()}px")
if window.nsfw_button.x() <= window.clear_months_button.x():
    problems.append("filter button is not right of the clear button")
if window.nsfw_button.parent() is not window.left_panel:
    problems.append("filter button is not on the left panel")

print()
print("filter button enabled:", window.nsfw_button.isEnabled(),
      "text:", window.nsfw_button.text())
print("PROBLEMS: " + "; ".join(problems) if problems else "MAIN LAYOUT OK")

# Qt teardown on this machine intermittently access-violates after a clean run
# (exit 0xC0000005 while the last line already says OK), so leave hard once the
# verdict is known instead of letting the interpreter unwind the widgets.
sys.stdout.flush()
sys.stderr.flush()
os._exit(1 if problems else 0)
