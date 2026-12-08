"""Check that every column button shows its label and has room for it.

A blank button and a clipped button look different in the widget tree, so this
script asserts three things per button: a non-empty label, a geometry at least
as wide as its size hint, and enough inner width for the text advance.
"""

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication, QWidget

from lib.FilterView import FilterModeView
from lib.core import FileRecord
from lib.i18n import I18N_STRINGS


class FakeSettings:
    def value(self, key, default=None):
        return default

    def setValue(self, key, value):  # noqa: N802 - Qt naming
        pass


class FakeApp:
    lang = "zh"
    settings = FakeSettings()

    def i18n(self, key, **kwargs):
        text = I18N_STRINGS["zh"].get(key, key)
        return text.format(**kwargs) if kwargs else text

    def open_path(self, path):
        pass

    def open_folder(self, path):
        pass

    def delete_image_paths(self, paths, on_finished=None, prompt=None):
        pass

    def save_images_to_folder(self, paths, copy=False):
        pass

    def whitelist_paths(self, paths):
        pass


def make_records(count):
    return [FileRecord(f"C:/tmp/p{i}.png", 1024, 0.0, 0.0, 0.0) for i in range(count)]


def main():
    app = QApplication(sys.argv)
    host = QWidget()
    host.resize(1000, 640)
    fake = FakeApp()
    view = FilterModeView(fake, host)
    view.resize(980, 620)
    host.show()
    view.show()
    app.processEvents()

    records = make_records(4)
    view.prepare(records, None, per_page=20)
    app.processEvents()
    view.update_language()
    app.processEvents()

    problems = []
    for name, column in (("nsfw", view.nsfw_column), ("sfw", view.sfw_column)):
        column.update_language()
        app.processEvents()
        print(f"--- {name} column width={column.width()}")
        for label, widget in (
            ("select_all", column.select_all_button),
            ("clear", column.clear_button),
            ("delete", column.delete_button),
            ("delete_kind", column.delete_kind_button),
            ("save", column.save_button),
            ("whitelist", column.whitelist_button),
        ):
            text = widget.text()
            advance = widget.fontMetrics().horizontalAdvance(text)
            inner = widget.width() - 24  # qfluentwidgets pads the label
            ok = bool(text) and widget.width() >= widget.sizeHint().width() and advance <= inner
            if not ok:
                problems.append(f"{name}/{label}")
            print(
                f"  {'OK  ' if ok else 'FAIL'} {label:12s} text={text!r} "
                f"w={widget.width()} hint={widget.sizeHint().width()} "
                f"advance={advance} inner={inner}"
            )

    print(f"PROBLEMS: {problems or 'none'}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
