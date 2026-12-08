"""The reminder under the path bar must follow the chosen folder.

Run:  repo\\.venv\\Scripts\\python.exe repo\\hint_check.py
"""
import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from PySide6.QtWidgets import QApplication  # noqa: E402

from lib.QQCleanerApp import QQCleanerApp, _qq_image_hint_key  # noqa: E402

failures = []


def check(name, condition, detail=""):
    detail = str(detail)
    print(("  PASS  " if condition else "  FAIL  ") + name + ((" " + detail) if detail else ""))
    if not condition:
        failures.append(name)


print("== folder classification ==")
cases = {
    "C:\\Users\\example\\Documents\\Tencent Files\\100000001\\Image": "folder_hint",
    "C:\\Users\\example\\Documents\\Tencent Files\\100000001\\Image\\Group2": "folder_hint",
    "D:\\QQfiles\\100000001\\Image": "folder_hint",
    "D:\\QQfiles\\100000001\\Image\\Group2\\97\\7M": "folder_hint",
    "C:\\Users\\example\\Documents\\Tencent Files": "folder_hint_bad",
    "C:\\Users\\example\\Desktop": "folder_hint_bad",
    "E:\\": "folder_hint_bad",
    "C:\\Users\\example\\Pictures": "folder_hint_bad",
    "D:\\下载": "folder_hint_bad",
    "C:\\somewhere\\else": "folder_hint_outside",
    "D:\\QQfiles\\100000001\\Group2": "folder_hint_outside",
    "": "folder_hint",
}
for path, expected in cases.items():
    got = _qq_image_hint_key(path)
    check(f"classify {path or '(empty)'}", got == expected, f"{got} != {expected}")

app = QApplication(sys.argv)

print("== hint label in the window ==")
window = QQCleanerApp()
window.show()
app.processEvents()

check("hint label exists", hasattr(window, "folder_hint"))
check("hint has text on startup", bool(window.folder_hint.text()), window.folder_hint.text()[:40])
check("hint wraps", window.folder_hint.wordWrap())

tmp = tempfile.mkdtemp(prefix="qq_hint_")

# A proper QQ layout: <tmp>/100000001/Image/Group2
good = os.path.join(tmp, "100000001", "Image")
os.makedirs(os.path.join(good, "Group2"), exist_ok=True)
window.set_folder_path(good)
app.processEvents()
check("good folder -> friendly reminder", window.folder_hint.text() == window.i18n("folder_hint"),
      window.folder_hint.text()[:40])
check("good folder notices QQ layout", _qq_image_hint_key(good) == "folder_hint")

# Desktop-like folder: still allowed, but warned.
bad = os.path.join(tmp, "Desktop")
os.makedirs(bad, exist_ok=True)
window.set_folder_path(bad)
app.processEvents()
check("desktop gets the warning", window.folder_hint.text() == window.i18n("folder_hint_bad"),
      window.folder_hint.text()[:40])
# The colour goes through setTextColor(), which CaptionLabel does not expose for
# reading, so assert on the wrapper instead.
check("warning uses the bad colour", window.hint_colour() == "#C42B1C", window.hint_colour())

# Some random folder: plausible but not the usual place.
other = os.path.join(tmp, "some", "pictures-copy")
os.makedirs(other, exist_ok=True)
window.set_folder_path(other)
app.processEvents()
check("other folder gets the softer note",
      window.folder_hint.text() == window.i18n("folder_hint_outside"),
      window.folder_hint.text()[:40])

# The reminder must follow a language switch.
window.apply_language("en")
app.processEvents()
check("english reminder", window.folder_hint.text() == window.i18n("folder_hint_outside"))
window.apply_language("zh")
app.processEvents()
check("back to chinese", window.folder_hint.text() == window.i18n("folder_hint_outside"))

# Message key exists in both languages.
from lib.i18n import I18N_STRINGS  # noqa: E402

for key in ("folder_hint", "folder_hint_outside", "folder_hint_bad", "folder_warn_title", "folder_warn_msg"):
    check(f"key {key} in zh and en", key in I18N_STRINGS["zh"] and key in I18N_STRINGS["en"])

warn = I18N_STRINGS["zh"]["folder_warn_msg"]
check("warning mentions the folder", "{path}" in warn)
check("warning mentions the count", "{count}" in warn)

window.close()
print()
if failures:
    print("HINT CHECK FAILED: " + "; ".join(failures))
    raise SystemExit(1)
print("HINT CHECK OK")
