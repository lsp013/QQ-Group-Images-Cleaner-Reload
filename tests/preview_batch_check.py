"""Verify a large preview page is built incrementally and decoded off-thread.

The old implementation decoded every thumbnail during the fill (one hundred
decodes in one event-loop turn = a freeze) and had to cap pages at 100.  Now:

* card widgets are created inside a short time slice per event-loop turn
  (``CARD_BUDGET_MS``), so no single turn blocks the window, and
* their pixels arrive later from ``ThumbnailJob`` workers.
"""

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from PySide6.QtWidgets import QApplication  # noqa: E402

from lib import thumbs  # noqa: E402
from lib.core import FileRecord  # noqa: E402
from lib.QQCleanerApp import QQCleanerApp  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
window = QQCleanerApp()
window.resize(1180, 760)
window.show()
for _ in range(4):
    app.processEvents()
panel = window.preview_panel
panel.items_per_page_combo.blockSignals(True)
panel.items_per_page_combo.setCurrentIndex(0)  # 20 per page
panel.items_per_page_combo.blockSignals(False)


def pump(turns=60):
    for _ in range(turns):
        app.processEvents()


def painted_cards():
    return [
        card
        for card in panel.cards
        if card.image_label.pixmap() is not None
        and not card.image_label.pixmap().isNull()
    ]


with tempfile.TemporaryDirectory(prefix="preview_batch_") as root:
    from PySide6.QtGui import QColor, QImage

    records = []
    now = time.time()
    for index in range(40):
        path = os.path.join(root, f"image_{index:02}.png")
        image = QImage(32, 24, QImage.Format.Format_RGB32)
        image.fill(QColor(index * 5, 80, 160))
        assert image.save(path, "PNG")
        records.append(FileRecord(path, os.path.getsize(path), now, now, now))

    thumbs.clear_cache()
    panel.set_records(records, 2026, 12)
    # Cards appear over several turns; their pixels must not be there yet.
    first_slice = len(panel.cards)
    assert 0 < first_slice < 20, f"first slice={first_slice}"
    assert len(painted_cards()) == 0, f"decoded synchronously={len(painted_cards())}"
    pump()
    assert len(panel.cards) == 20, f"completed cards={len(panel.cards)}"
    assert len(painted_cards()) == 20, f"painted cards={len(painted_cards())}"

    # Cards land on their final grid cell as they are built, so a card that
    # exists is never parked at (0, 0) on top of its neighbour.
    for index, card in enumerate(panel.cards):
        assert card.geometry().x() >= 0 and card.geometry().width() == panel.CARD_W
        assert card.geometry().y() >= 0

    # A big page is built over several turns, so each turn stays cheap.
    panel.items_per_page_combo.blockSignals(True)
    panel.items_per_page_combo.setCurrentIndex(4)  # 1000 per page
    panel.items_per_page_combo.blockSignals(False)
    panel._on_per_page_changed(4)
    assert 0 < len(panel.cards) < 40, f"first chunk={len(panel.cards)}"
    pump()
    assert len(panel.cards) == 40, f"all cards built={len(panel.cards)}"
    assert len(painted_cards()) == 40, f"all cards painted={len(painted_cards())}"

    # A second render invalidates any queued continuation from the first render.
    # Re-setting the identical set is a no-op now (that short circuit is what
    # makes deleting feel instant), so the changed set is what must re-render.
    panel.items_per_page_combo.blockSignals(True)
    panel.items_per_page_combo.setCurrentIndex(0)
    panel.items_per_page_combo.blockSignals(False)
    panel._on_per_page_changed(0)
    pump()
    token_before = panel._render_token
    panel.set_records(records[:19], 2026, 12)
    assert panel._render_token == token_before + 1
    assert len(panel.cards) < 19
    panel.set_records([], 2026, 12)
    assert panel._render_token == token_before + 2
    pump()
    assert panel.cards == []

    # --- the filter column keeps its own (synchronous) card factory -------
    column = window.filter_view.nsfw_column if window.filter_view else None
    if column is None:
        window.enter_filter_mode(records)
        column = window.filter_view.nsfw_column
    thumbs.clear_cache()
    column.per_page = 20
    column.set_records(records, window, window.make_filter_card)
    pump()
    assert len(column.cards) == 20, f"filter cards={len(column.cards)}"
    assert all(
        card.image_label.pixmap() is not None for card in column.cards
    ), "filter cards must be painted synchronously"
    column.set_records([], window, window.make_filter_card)
    pump()
    assert column.cards == []

window.close()
app.processEvents()
print("PREVIEW BATCH CHECK OK")
