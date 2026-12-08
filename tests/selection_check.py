# -*- coding: utf-8 -*-
"""Headless checks for the new preview selection + delete fixes."""

import os
import stat
import sys
import tempfile
from time import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib.QQCleanerApp import QQCleanerApp  # noqa: E402
from lib.core import FileRecord, delete_files  # noqa: E402


class FakeEvent:
    def __init__(self, pos, modifiers=Qt.KeyboardModifier.NoModifier, button=Qt.MouseButton.LeftButton):
        self._pos = QPointF(pos)
        self._modifiers = modifiers
        self._button = button

    def globalPosition(self):
        return self._pos

    def position(self):
        return self._pos

    def modifiers(self):
        return self._modifiers

    def button(self):
        return self._button


def make_records(folder, count=6):
    from PySide6.QtGui import QColor, QImage

    records = []
    for i in range(count):
        path = os.path.join(folder, f"img{i}.png")
        image = QImage(64, 48, QImage.Format.Format_RGB32)
        image.fill(QColor(30 + i * 20, 90, 160))
        assert image.save(path, "PNG"), path
        now = time()
        records.append(FileRecord(path, os.path.getsize(path), now, now, now))
    return records


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="qqsel_")
    records = make_records(tmp, 6)

    app = QApplication(sys.argv)
    window = QQCleanerApp()
    window.set_folder_path(tmp)

    panel = window.preview_panel
    panel.set_records(records, 2024, 1)
    cards = list(panel.cards)
    print(f"cards on page: {len(cards)}")
    assert len(cards) == 6, len(cards)

    # 1. plain click
    panel.handle_card_press(cards[0], FakeEvent(QPoint(0, 0)))
    panel.handle_card_release(cards[0], FakeEvent(QPoint(0, 0)))
    assert panel.selected_paths == {cards[0].record.path}, panel.selected_paths
    assert cards[0].selected is True
    print("plain click ok")

    # 2. ctrl+click adds a second card
    panel.handle_card_press(
        cards[2], FakeEvent(QPoint(0, 0), Qt.KeyboardModifier.ControlModifier)
    )
    panel.handle_card_release(
        cards[2], FakeEvent(QPoint(0, 0), Qt.KeyboardModifier.ControlModifier)
    )
    assert panel.selected_paths == {cards[0].record.path, cards[2].record.path}, panel.selected_paths
    print("ctrl+click ok")

    # 3. shift+click selects the range from the anchor (cards[2])
    panel.handle_card_press(
        cards[4], FakeEvent(QPoint(0, 0), Qt.KeyboardModifier.ShiftModifier)
    )
    panel.handle_card_release(
        cards[4], FakeEvent(QPoint(0, 0), Qt.KeyboardModifier.ShiftModifier)
    )
    expected = {cards[i].record.path for i in range(2, 5)}
    assert panel.selected_paths == expected, panel.selected_paths
    print("shift+click range ok")

    # 4. ctrl+click on a selected card deselects it
    panel.handle_card_press(
        cards[3], FakeEvent(QPoint(0, 0), Qt.KeyboardModifier.ControlModifier)
    )
    panel.handle_card_release(
        cards[3], FakeEvent(QPoint(0, 0), Qt.KeyboardModifier.ControlModifier)
    )
    assert cards[3].record.path not in panel.selected_paths
    print("ctrl+click toggle off ok")

    # 5. arrow-free rubber band: emulate drag over the whole flow area
    panel.clear_selection()
    start = cards[0].mapTo(panel.scroll_widget, QPoint(2, 2))
    panel.handle_card_press(cards[0], FakeEvent(panel.scroll_widget.mapToGlobal(start)))
    drag_to = cards[3].mapTo(panel.scroll_widget, QPoint(100, 100))
    panel.handle_card_move(FakeEvent(panel.scroll_widget.mapToGlobal(drag_to)))
    panel.handle_card_release(cards[3], FakeEvent(panel.scroll_widget.mapToGlobal(drag_to)))
    print(f"rubber band selected: {len(panel.selected_paths)}")
    assert len(panel.selected_paths) >= 4, panel.selected_paths

    # 6. Ctrl+A / Esc
    panel.select_all_on_page()
    assert len(panel.selected_paths) == 6
    panel.clear_selection()
    assert not panel.selected_paths
    print("select all / clear ok")

    # 7. read-only delete through core
    ro = os.path.join(tmp, "readonly.png")
    with open(ro, "wb") as fh:
        fh.write(b"x")
    os.chmod(ro, stat.S_IREAD)
    result = delete_files([ro], "permanent", root_path=tmp)
    print(f"readonly delete: deleted={result.deleted_count} errors={result.errors}")
    assert result.deleted_count == 1 and not result.errors, result

    window.close()
    print("SELECTION TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
