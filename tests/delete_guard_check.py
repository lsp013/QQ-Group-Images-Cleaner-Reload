"""Delete needs a second look: only images inside the scanned folder go away."""
import os
import sys
import tempfile
from types import SimpleNamespace

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from lib import core  # noqa: E402
from lib.QQCleanerApp import QQCleanerApp  # noqa: E402

# A modal MessageBox would hang the offscreen run: record the confirmation
# instead of showing it, exactly like a user pressing "yes".
import lib.QQCleanerApp as app_module  # noqa: E402

PROMPTS = []


class FakeButton:
    def setText(self, *_args):
        pass


class FakeBox:
    def __init__(self, *args, **kwargs):
        PROMPTS.append(args)
        self.yesButton = FakeButton()
        self.cancelButton = FakeButton()

    def exec(self):
        return True


app_module.MessageBox = FakeBox

# InfoBar is the other way the guard reports: record the calls instead of
# spawning toast windows.
WARNINGS = []


class FakeInfoBar:
    @staticmethod
    def warning(title="", message="", **kwargs):
        WARNINGS.append((title, message))

    @staticmethod
    def info(title="", message="", **kwargs):
        WARNINGS.append((title, message))

    @staticmethod
    def success(title="", message="", **kwargs):
        WARNINGS.append((title, message))

    @staticmethod
    def error(title="", message="", **kwargs):
        WARNINGS.append((title, message))


app_module.InfoBar = FakeInfoBar

FAIL = []


def check(label, cond, extra=""):
    print(f"  {'PASS' if cond else 'FAIL'}  {label}{('  ' + str(extra)) if extra else ''}")
    if not cond:
        FAIL.append(label)


def touch(folder, name, data=b"x"):
    path = os.path.join(folder, name)
    with open(path, "wb") as handle:
        handle.write(data)
    return path


app = QApplication(sys.argv)
window = QQCleanerApp()

tmp = tempfile.mkdtemp(prefix="qqdel-")
root = os.path.join(tmp, "Image")
os.makedirs(root)
img = touch(root, "a.jpg")
img2 = touch(root, "b.png")
doc = touch(root, "notes.txt")
outside = touch(tmp, "stray.jpg")
window.root_path = root

# --- core: delete_files refuses non-images outright --------------------------
result = core.delete_files([doc], "permanent", root_path=root)
check("core: non-image not deleted", result.deleted_count == 0)
check("core: non-image reported", result.error_count == 1)
check("core: non-image still on disk", os.path.exists(doc))
check("core: error text is the image guard", core.NOT_AN_IMAGE_ERROR in result.errors[0][1])

result = core.delete_files([img], "permanent", root_path=root)
check("core: image deleted", result.deleted_count == 1 and not os.path.exists(img))

# --- app: unsafe_paths ------------------------------------------------------
check("unsafe: plain image ok", window.unsafe_paths([img2]) == [])
check("unsafe: text file caught", window.unsafe_paths([doc]) == [doc])
check("unsafe: outside folder caught", window.unsafe_paths([outside]) == [outside])

# --- app: ensure_removable --------------------------------------------------
kept = window.ensure_removable([img2, doc, outside])
check("ensure: only the real image survives", kept == [img2], kept)

kept = window.ensure_removable([doc, outside])
check("ensure: all-unsafe returns empty", kept == [], kept)

# --- app: whitelist still wins ----------------------------------------------
window.whitelist.add([img2])
kept = window.ensure_removable([img2])
check("ensure: whitelisted image dropped", kept == [], kept)
window.whitelist.discard([img2])

# --- app: delete_image_paths filters end to end -----------------------------
started = []
window.thread_pool.start = lambda worker: started.append(worker)
window.delete_image_paths([img2, doc, outside])
check("delete_image_paths: worker gets only the image", len(started) == 1, started)
if started:
    check(
        "delete_image_paths: unsafe paths stripped from the worker",
        list(getattr(started[-1], "paths", [])) == [img2],
        getattr(started[-1], "paths", None),
    )
    check(
        "delete_image_paths: user was warned about the skipped files",
        any("阻止" in message or "不是图片" in message for _, message in WARNINGS),
        WARNINGS,
    )

started.clear()
window.delete_image_paths([doc, outside])
check("delete_image_paths: all-unsafe set starts nothing", started == [], started)

# --- the date-range delete uses the same guard ------------------------------
record_doc = core.FileRecord(doc, 3, 1.0, 1.0, 1.0)
record_img = core.FileRecord(img2, 3, 1.0, 1.0, 1.0)
window.records = [record_doc, record_img]
MONTHS = [(2026, 12)]


class FakeConfirmDialog(FakeBox):
    """Stands in for the confirmation dialog; always confirms."""


app_module.ConfirmationDialog = FakeConfirmDialog

started.clear()
window.records_for_delete_request = lambda: ([record_doc], "scope", 1, MONTHS)
window.start_delete()
check("start_delete: non-image record refused", started == [], started)

started.clear()
window.records_for_delete_request = lambda: ([record_doc, record_img], "scope", 1, MONTHS)
window.start_delete()
check("start_delete: image half still proceeds", len(started) == 1, started)

# Confirm the batch really only carried the image, not the document.
if started:
    carried = list(getattr(started[-1], "paths", []))
    check("start_delete: worker paths contain only images", carried == [img2], carried)

window.whitelist.close()
window.scan_cache.close()

print()
if FAIL:
    print("FAILED:", ", ".join(FAIL))
    sys.exit(1)
print("DELETE GUARD CHECK OK")
