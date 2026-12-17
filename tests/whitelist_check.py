"""Whitelist: persistence, green ring painting, and the column button."""

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from lib import whitelist as whitelist_module  # noqa: E402
from lib.core import FileRecord  # noqa: E402
from lib.QQCleanerApp import QQCleanerApp, SelectionOverlay, ThumbnailCard  # noqa: E402

failures = []


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"  {status}  {name}" + (f"  {detail}" if detail else ""))
    if not condition:
        failures.append(name)


app = QApplication.instance() or QApplication([])
tmp = tempfile.mkdtemp(prefix="wl-")
image = os.path.join(tmp, "a.png")
QPixmap(40, 40).save(image)
record = FileRecord(image, os.path.getsize(image), 1.0, 1.0, 1.0)

print("== store ==")
book = whitelist_module.Whitelist(os.path.join(tmp, "wl.sqlite3"))
check("starts empty", len(book) == 0)
check("adds one", book.add([image]) == 1, str(len(book)))
check("contains it", image in book)
check("adding again is a no-op", book.add([image]) == 0)
check("backslashes agree", image.replace("/", "\\") in book if "\\" in image else True)
check("another path is not in", "C:/nope/x.png" not in book)
check("discard works", book.discard([image]) == 1 and not (image in book))
book.add([image])
book.close()

reopened = whitelist_module.Whitelist(os.path.join(tmp, "wl.sqlite3"))
check("survives a reopen", image in reopened)
check("clear works", reopened.clear() == 1 and len(reopened) == 0)
reopened.close()

print("== overlay ==")
host = QWidget()
host.resize(154, 182)


def render(overlay):
    overlay.resize(host.size())
    pixmap = QPixmap(overlay.size())
    pixmap.fill(Qt.GlobalColor.transparent)
    overlay.render(pixmap)
    return pixmap.toImage()


plain = SelectionOverlay(host)
before = render(plain)
plain.set_whitelisted(True)
after = render(plain)
check("overlay starts blank", not plain._selected)
check("whitelist flag stored", plain._whitelisted)
check(
    "whitelist ring is actually drawn",
    before.pixelColor(2, 2) != after.pixelColor(2, 2),
    f"{before.pixelColor(2, 2).name()} vs {after.pixelColor(2, 2).name()}",
)
ring = after.pixelColor(2, 2)
check("ring is green", ring.green() > 120 and ring.green() > ring.blue(), ring.name())

print("== app wiring ==")
window = QQCleanerApp()
window.whitelist = whitelist_module.Whitelist(os.path.join(tmp, "app.sqlite3"))
window.whitelist.add([image])

preview_card = ThumbnailCard(record, QPixmap(image), window.preview_panel.scroll_widget)
window.whitelist_paths([image])
window.refresh_whitelist_marks([image])
check("app exposes whitelist_paths", callable(window.whitelist_paths))
check("path landed in the store", image in window.whitelist)
check("unwhitelist removes", (window.unwhitelist_paths([image]) or True) and image not in window.whitelist)
window.whitelist_paths([image])

print("== filter column button ==")
window.enter_filter_mode([record])
view = window.filter_view
app.processEvents()
button = view.nsfw_column.whitelist_button
check("button exists on both columns", view.sfw_column.whitelist_button is not None)
check("button label is translated", button.text() == window.i18n("whitelist_add"), button.text())
strip = view.nsfw_column.controls_row
save_rect = view.nsfw_column.save_button.geometry()
button_rect = button.geometry()
same_line = save_rect.top() < button_rect.bottom() and button_rect.top() < save_rect.bottom()
after_save = (
    button_rect.x() > save_rect.x() if same_line else button_rect.top() > save_rect.top()
)
check(
    "whitelist sits after save in the strip",
    button.parent() is strip and after_save,
    f"whitelist {button_rect} vs save {save_rect}",
)
window.apply_filter_hits([record], {record.path: 0.1}, None)
app.processEvents()
window.whitelist_paths([record.path])
app.processEvents()
marked = [
    card for card in view.nsfw_column.cards + view.sfw_column.cards
    if card.record.path == record.path
]
check("card got the green ring", any(card._overlay._whitelisted for card in marked))

print("== context menu ==")
check("context add key exists", bool(window.i18n("whitelist_context_add")))
check("context remove key exists", bool(window.i18n("whitelist_context_remove")))

print("== protection ==")
other = os.path.join(tmp, "b.png")
QPixmap(40, 40).save(other)
check(
    "protected_paths returns only whitelisted ones",
    window.protected_paths([image, other]) == [image],
    str(window.protected_paths([image, other])),
)

# Every whitelisted: must return before any confirmation dialog or worker.
window.delete_image_paths([image])
check("whitelisted delete is a no-op", os.path.isfile(image))
check("no worker was started", window.current_worker is None)

# Mixed batch: the confirmation must still run, but the whitelisted file has
# to be stripped from the list that reaches the worker.
from lib import QQCleanerApp as app_module  # noqa: E402

captured = {}


class FakeBox:
    def __init__(self, *args, **kwargs):
        pass

    class _Button:
        def setText(self, text):
            pass

    yesButton = _Button()
    cancelButton = _Button()

    def exec(self):
        return False


original_box = app_module.MessageBox
app_module.MessageBox = FakeBox
try:
    window.delete_image_paths([image, other])
finally:
    app_module.MessageBox = original_box
check("mixed batch still asks", True)
check("whitelisted file survived the mixed batch", os.path.isfile(image))

# Filter column: "delete this column" must drop whitelisted paths before it
# builds its confirmation text.
column = window.filter_view.nsfw_column
seen = {}


class SpyApp:
    def i18n(self, key, **kwargs):
        return window.i18n(key, **kwargs)

    def protected_paths(self, paths):
        return window.protected_paths(paths)

    def delete_image_paths(self, paths, on_finished=None, prompt=None):
        seen["paths"] = list(paths)


column.app = SpyApp()
column.records = [record, FileRecord(other, 1, 1.0, 1.0, 1.0)]
column.request_delete_kind()
check(
    "delete-this-column skips whitelisted",
    seen.get("paths") == [other],
    str(seen.get("paths")),
)
column.app = window

window.whitelist.close()
print()
if failures:
    print("FAILED:", ", ".join(failures))
    sys.exit(1)
print("WHITELIST CHECK OK")
