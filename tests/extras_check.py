"""Regression for: ghost card overlap, per-page options, delete-kind, save move/copy."""

import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from lib.FilterView import SAVE_COPY, SAVE_MOVE, FilterColumn, FilterModeView
from lib.QQCleanerApp import QQCleanerApp, PreviewPanel
from lib.core import FileRecord, copy_files_to_folder, move_files_to_folder

FAILS = []


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{'' if ok else '  <- ' + str(detail)}")
    if not ok:
        FAILS.append(name)


class FakeApp:
    def __init__(self, root):
        self.lang = "zh"
        self.root_path = root
        self.saved = []
        self.deleted = []

    def i18n(self, key, **kwargs):
        from lib.i18n import I18N_STRINGS

        text = I18N_STRINGS["zh"].get(key, key)
        return text.format(**kwargs) if kwargs else text

    def open_path(self, path):
        pass

    def open_folder(self, path):
        pass

    def delete_image_paths(self, paths, on_finished=None, prompt=None):
        self.deleted.append((list(paths), prompt))

    def save_images_to_folder(self, paths, copy=False):
        self.saved.append((list(paths), copy))

    def remove_deleted_paths(self, paths):
        pass


def make_records(folder, count):
    folder.mkdir(parents=True, exist_ok=True)
    records = []
    for index in range(count):
        path = folder / f"img{index:03d}.jpg"
        pixmap = QPixmap(24, 24)
        pixmap.fill(Qt.GlobalColor.darkGray)
        pixmap.save(str(path))
        stat = path.stat()
        records.append(
            FileRecord(str(path), stat.st_size, stat.st_ctime, stat.st_mtime, stat.st_atime)
        )
    return records


def main():
    app = QApplication(sys.argv)
    tmp = Path(tempfile.mkdtemp(prefix="qqclean_"))
    try:
        return run(app, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run(app, tmp):
    print("== ghost cards: refreshing must not leave old cards behind ==")
    window = QQCleanerApp()
    window.resize(1180, 760)
    window.show()
    app.processEvents()

    records = make_records(tmp / "src", 10)
    panel = window.preview_panel
    check("preview panel is a PreviewPanel", isinstance(panel, PreviewPanel))
    for label in ("first", "second", "third"):
        panel.set_records(records, 2026, 11, None)
        live = [
            child
            for child in panel.scroll_widget.children()
            if child.__class__.__name__ == "ThumbnailCard"
        ]
        check(f"{label} refresh: only one card per slot", len(live) == len(panel.cards), len(live))

    print("== ghost cards inside the filter columns ==")
    view = FilterModeView(window, window)
    view.resize(1100, 700)
    view.show()
    app.processEvents()

    def factory(record, parent):
        from lib.QQCleanerApp import ThumbnailCard

        pixmap = QPixmap(record.path)
        if pixmap.isNull():
            return None
        return ThumbnailCard(record, pixmap, parent, subtitle="0.90")

    view.set_results(records, {}, view.current_policy(), factory)
    for label in ("first", "second", "third"):
        view.nsfw_column.refresh()
        live = [
            child
            for child in view.nsfw_column.scroll_widget.children()
            if child.__class__.__name__ == "ThumbnailCard"
        ]
        check(
            f"column {label} refresh: no duplicates",
            len(live) == len(view.nsfw_column.cards),
            len(live),
        )

    print("== per-page choices ==")
    values = [
        window.preview_panel.items_per_page_combo.itemData(i)
        for i in range(window.preview_panel.items_per_page_combo.count())
    ]
    check("per-page options", values == [20, 50, 100, 500, 1000], values)
    check("default is 20", window.preview_panel.items_per_page_combo.currentData() == 20)

    print("== delete-kind deletes the whole column, not the page ==")
    fake = FakeApp(str(tmp / "src"))
    column = FilterColumn(__import__("PySide6.QtGui", fromlist=["QColor"]).QColor(1, 2, 3))
    column.set_records(records[:8], app=fake, card_factory=factory)
    column.request_delete_kind()
    check("delete-kind sent all 8", fake.deleted and len(fake.deleted[0][0]) == 8, fake.deleted)
    check("delete-kind had its own prompt", fake.deleted and fake.deleted[0][1] is not None)

    fake.deleted.clear()
    column.selected_paths = {records[0].path}
    column.apply_selection()
    column.request_delete()
    check("plain delete only sends the selection", len(fake.deleted[0][0]) == 1)

    print("== save mode is exclusive ==")
    fake2 = FakeApp(str(tmp / "src"))
    column.set_records(records[:5], app=fake2, card_factory=factory)
    column.update_language()
    check("defaults to move", column.save_mode == SAVE_MOVE)
    column.save_mode_switch.setCurrentItem(SAVE_COPY)
    app.processEvents()
    check("switch flips to copy", column.save_mode == SAVE_COPY, column.save_mode)
    column.save_mode_switch.setCurrentItem(SAVE_MOVE)
    app.processEvents()
    check("switch flips back to move", column.save_mode == SAVE_MOVE, column.save_mode)

    column.save_mode_switch.setCurrentItem(SAVE_COPY)
    app.processEvents()
    column.request_save()
    check("save passes copy=True", fake2.saved and fake2.saved[0][1] is True, fake2.saved)
    column.save_mode_switch.setCurrentItem(SAVE_MOVE)
    app.processEvents()
    column.request_save()
    check("save passes copy=False", fake2.saved[-1][1] is False)

    print("== copy keeps the source, move removes it ==")
    dest = tmp / "dest"
    copy_res = copy_files_to_folder([records[0].path], dest, root_path=str(tmp / "src"))
    check("copy reported 1", copy_res.moved_count == 1 and copy_res.error_count == 0)
    check("copy left the source", Path(records[0].path).is_file())
    check("copy created the target", (dest / Path(records[0].path).name).is_file())

    move_res = move_files_to_folder([records[1].path], dest, root_path=str(tmp / "src"))
    check("move reported 1", move_res.moved_count == 1 and move_res.error_count == 0)
    check("move removed the source", not Path(records[1].path).exists())
    check("move created the target", (dest / Path(records[1].path).name).is_file())

    outside = tmp / "outside.jpg"
    outside.write_bytes(b"x")
    res = copy_files_to_folder([str(outside)], dest, root_path=str(tmp / "src"))
    check("copy still refuses outside the root", res.moved_count == 0 and res.error_count == 1)

    window.deleteLater()
    view.deleteLater()
    app.processEvents()

    print()
    if FAILS:
        print(f"FAILED: {len(FAILS)} -> {FAILS}")
        return 1
    print("EXTRAS CHECK OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
