"""Date range widgets: values, ranges, persistence and month aggregation."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from datetime import datetime  # noqa: E402

from PySide6.QtWidgets import QApplication  # noqa: E402

from lib.widgets import MonthCombo, YearCombo  # noqa: E402

failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"PASS {name}")
    else:
        failures.append(name)
        print(f"FAIL {name} {detail}")


app = QApplication.instance() or QApplication(sys.argv)
this_year = datetime.now().year

year = YearCombo()
check("year default is current year", year.value() == this_year, str(year.value()))
check("year first item is 2000", year.itemData(0) == 2000, str(year.itemData(0)))
check("year count", year.count() == this_year - 2000 + 1, str(year.count()))
check("year text has suffix", "年" in year.currentText(), year.currentText())

year.setValue(2024)
check("setValue works", year.value() == 2024, str(year.value()))
check("setValue updates text", year.currentText().startswith("2024"), year.currentText())

year.setValue(1234)
check("below range clamps to first", year.value() == 2000, str(year.value()))
year.setValue(9999)
check("above range clamps to last", year.value() == this_year, str(year.value()))

year.setRange(2010, 2020)
check("setRange shrinks", year.count() == 11, str(year.count()))
check("setRange keeps value in range", 2010 <= year.value() <= 2020, str(year.value()))
year.setValue(2015)
year.setRange(2018, 2022)
check("setRange re-clamps out-of-range value", year.value() == 2022, str(year.value()))

month = MonthCombo()
check("month default is 1", month.value() == 1, str(month.value()))
check("month has 12 items", month.count() == 12, str(month.count()))
month.setValue(7)
check("month setValue", month.value() == 7, str(month.value()))
check("month text has suffix", month.currentText() == "7 月", month.currentText())
month.setValue(0)
check("month clamps low", month.value() == 1, str(month.value()))
month.setValue(13)
check("month clamps high", month.value() == 12, str(month.value()))

# The app reads them through int(), so make sure that still works.
check("int(year) works", int(year.value()) == 2022, str(int(year.value())))
check("int(month) works", int(month.value()) == 12, str(int(month.value())))

# Signal emission: a real user change must be reported by the combo.
emissions = []
year2 = YearCombo()
year2.currentIndexChanged.connect(lambda _index: emissions.append(year2.value()))
year2.setValue(2019)
check("user change emits", emissions == [2019], str(emissions))
baseline = len(emissions)
year2.setRange(2000, this_year)
check("setRange does not spam signals", len(emissions) - baseline <= 1, str(emissions))

# End-to-end through the real window: delete scope uses these values.
from lib.QQCleanerApp import QQCleanerApp  # noqa: E402

window = QQCleanerApp()
window.root_path = r"C:\nonexistent"

from lib.core import FileRecord, aggregate_records  # noqa: E402

records = [
    FileRecord(
        rf"C:\x\{year}-{month:02d}.jpg",
        10,
        datetime(year, month, 15).timestamp(),
        datetime(year, month, 15).timestamp(),
        datetime(year, month, 15).timestamp(),
    )
    for year in (2023, 2024)
    for month in (1, 6, 12)
]
window.records = records
window.refresh_groups()
check("groups built", len(window.groups) == 6, str(len(window.groups)))

window.start_year_spinbox.setValue(2023)
window.start_month_spinbox.setValue(6)
window.end_year_spinbox.setValue(2024)
window.end_month_spinbox.setValue(6)
selected, scope_text, month_count, month_keys = window.records_for_delete_request()
check("range scope months", month_count == 4, str(month_count))
check("range scope files", len(selected) == 4, str(len(selected)))
check("range scope text", "2023" in scope_text and "2024" in scope_text, scope_text)

window.start_year_spinbox.setValue(2024)
window.start_month_spinbox.setValue(12)
window.end_year_spinbox.setValue(2023)
window.end_month_spinbox.setValue(1)
selected, _text, _count, _keys = window.records_for_delete_request()
check("inverted range rejected", selected is None)

window.close()
app.processEvents()

print()
if failures:
    print(f"DATE WIDGET TESTS FAILED: {failures}")
    sys.exit(1)
print("DATE WIDGET TESTS OK")
