"""Exercise every i18n key and the monthly delete flow that crashed before.

The 39-month library on this machine used to blow up in ``start_delete`` with
``KeyError: 'count'`` because ``i18n`` formatted the "{count}" placeholder of
``month_list_more`` with no argument.
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from PySide6.QtWidgets import QApplication  # noqa: E402

from lib.i18n import I18N_STRINGS  # noqa: E402
from lib.QQCleanerApp import QQCleanerApp, format_month_list  # noqa: E402

failures = []


def check(name, condition, detail=""):
    print(("  PASS  " if condition else "  FAIL  ") + name + (" " + detail if detail else ""))
    if not condition:
        failures.append(name)


app = QApplication(sys.argv)
window = QQCleanerApp()

print("== every i18n key formats for zh and en ==")
for lang in I18N_STRINGS:
    window.lang = lang
    for key in I18N_STRINGS[lang]:
        try:
            window.i18n(key)
            window.i18n(key, count=1, size="1 KB", path="p", error="e", mode="m",
                        filename="f", current=1, total=2, months=1, files=1,
                        deleted=1, failed=0, folder="d", scope="s")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"i18n {lang}:{key} -> {type(exc).__name__}: {exc}")
            print(f"  FAIL  i18n {lang}:{key} -> {type(exc).__name__}: {exc}")
check("no i18n key raises", not any("i18n " in f for f in failures))

print("== zh/en key parity ==")
zh_keys = set(I18N_STRINGS["zh"])
en_keys = set(I18N_STRINGS["en"])
check("same key count", len(zh_keys) == len(en_keys), f"zh={len(zh_keys)} en={len(en_keys)}")
for key in sorted(zh_keys ^ en_keys):
    failures.append(f"key only in one language: {key}")
    print(f"  FAIL  key only in one language: {key}")
if not (zh_keys ^ en_keys):
    print("  PASS  key sets identical")

print("== month list formatting ==")
window.lang = "zh"
many = [(2023 + i // 12, i % 12 + 1) for i in range(39)]
template = window.i18n("month_list_more")
check("raw template keeps placeholder", "{count}" in template, repr(template))
text = format_month_list(many, template)
check("39 months render", "另有 15 个" in text, text[-30:])
check("24 visible months", text.count("-") == 24, f"{text.count('-')}")
few = format_month_list(many[:3], template)
check("short list has no suffix", "另有" not in few, few)

print("== delete flow with more months than the list limit ==")
# Fake a record set spanning 39 months, then ask for the delete scope. Before
# the fix this raised KeyError: 'count'.
from lib.core import FileRecord  # noqa: E402

import datetime

records = []
for year, month in many:
    stamp = datetime.datetime(year, month, 1, 12, 0).timestamp()
    records.append(
        FileRecord(f"D:/lib/{year}-{month:02d}/a.jpg", 1024, stamp, stamp, stamp)
    )
window.records = records
window.root_path = "D:/lib"
window.refresh_groups()
check("39 groups built", len(window.groups) == 39, f"{len(window.groups)}")

window.checked_month_keys = set((g.year, g.month) for g in window.groups)
try:
    selected, scope_text, month_count, month_keys = window.records_for_delete_request()
    check("scope resolves", selected is not None and month_count == 39, f"months={month_count}")
    text = format_month_list(month_keys, window.i18n("month_list_more"))
    check("delete scope text renders", "另有 15 个" in text, text[-24:])
except Exception as exc:  # noqa: BLE001
    check("delete scope does not raise", False, f"{type(exc).__name__}: {exc}")

print()
if failures:
    print("I18N CHECK FAILED: " + "; ".join(failures[:5]))
    raise SystemExit(1)
print("I18N CHECK OK")
