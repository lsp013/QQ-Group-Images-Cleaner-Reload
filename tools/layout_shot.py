"""Render the real window offscreen and dump row geometry for layout work."""
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

OUT = REPO.parent / "shots"
OUT.mkdir(exist_ok=True)

app = QApplication(sys.argv)
for cand in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"):
    if os.path.exists(cand):
        QFontDatabase.addApplicationFont(cand)
app.setFont(QFont("Microsoft YaHei", 9))

from lib.core import FileRecord  # noqa: E402
from lib.QQCleanerApp import QQCleanerApp  # noqa: E402


def make_records(n=14):
    records = []
    for i in range(n):
        path = OUT / f"tile_{i:02d}.png"
        image = QImage(180, 140, QImage.Format.Format_RGB32)
        image.fill(QColor(30 + i * 9, 80 + (i * 13) % 90, 160))
        image.save(str(path), "PNG")
        stat = path.stat()
        records.append(
            FileRecord(str(path), stat.st_size, stat.st_ctime, stat.st_mtime, stat.st_atime)
        )
    return records


def dump(host, names, tag, origin=None):
    origin = origin or host
    for name in names:
        widget = getattr(host, name, None)
        if widget is None:
            continue
        point = widget.mapTo(origin, QPoint(0, 0))
        print(
            f"{tag} {name:22s} x={point.x():5d} y={point.y():4d} "
            f"w={widget.width():4d} h={widget.height():3d}"
        )


window = QQCleanerApp()
window.resize(1180, 760)
window.show()
QTest.qWait(600)

records = make_records()
window.preview_panel.set_records(records, 2026, 12)
QTest.qWait(1500)
window.grab().save(str(OUT / "main_1180.png"), "PNG")

TOP = [
    "folder_hint",
    "time_policy_label",
    "time_policy_combo",
    "delete_mode_segment",
    "delete_label",
    "start_date_label",
    "start_year_spinbox",
    "end_date_label",
    "end_year_spinbox",
    "delete_button",
    "months_summary",
    "files_summary",
    "splitter",
]
app.processEvents()
dump(window, TOP, "1180")

COLUMN = [
    "title_label",
    "sort_combo",
    "per_page_combo",
    "pages_hint",
    "select_all_button",
    "clear_button",
    "delete_button",
    "delete_kind_button",
    "selection_label",
    "save_mode_switch",
    "save_button",
    "whitelist_button",
    "unwhitelist_button",
    "scroll_area",
]

window.enter_filter_mode(records)
QTest.qWait(1500)
window.grab().save(str(OUT / "filter_1180.png"), "PNG")
column = window.filter_view.nsfw_column
print("filter columns:", column.width(), window.filter_view.sfw_column.width())
dump(column, COLUMN, "col1180", column)

window.resize(980, 640)
QTest.qWait(900)
window.grab().save(str(OUT / "filter_980.png"), "PNG")
print("filter columns @980:", column.width(), window.filter_view.sfw_column.width())
dump(window, TOP, "980")
dump(column, COLUMN, "col980", column)
print("shots written to", OUT)
