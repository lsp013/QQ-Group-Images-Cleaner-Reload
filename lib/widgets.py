"""Plain-Qt numeric inputs styled like Fluent widgets.

qfluentwidgets' ``SpinBox`` / ``DoubleSpinBox`` add their own ``QHBoxLayout`` to
a ``QSpinBox`` and rely on the line edit being laid out by that layout.  With
PySide6 6.12 the line edit ends up **1 px wide**, so the value is invisible and
the user cannot click or type into the control (measured: ``edit.w == 1`` for a
170 px box, while a plain ``QSpinBox`` gets 150 px).

These subclasses keep Qt's own layout and only borrow the Fluent look, which is
both correct and predictable.
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDoubleSpinBox, QSpinBox

from qfluentwidgets import ComboBox

_BASE_QSS = """
{cls} {{
    color: palette(text);
    background-color: rgba(255, 255, 255, 0.7);
    border: 1px solid rgba(0, 0, 0, 13);
    border-bottom: 1px solid rgba(0, 0, 0, 100);
    border-radius: 5px;
    padding: 0px 4px 0px 8px;
    selection-background-color: #00a7b3;
}}
{cls}:hover {{
    background-color: rgba(249, 249, 249, 0.9);
}}
{cls}:focus {{
    background-color: white;
    border: 1px solid rgba(0, 0, 0, 13);
    border-bottom: 2px solid #00a7b3;
}}
{cls}:disabled {{
    color: rgba(0, 0, 0, 92);
    background-color: rgba(249, 249, 249, 0.5);
    border: 1px solid rgba(0, 0, 0, 13);
    border-bottom: 1px solid rgba(0, 0, 0, 13);
}}
{cls}::up-button, {cls}::down-button {{
    width: 16px;
    border: none;
    background: transparent;
}}
{cls}::up-button:hover, {cls}::down-button:hover {{
    background: rgba(0, 0, 0, 9);
    border-radius: 3px;
}}
"""


def _style(widget, cls: str) -> None:
    widget.setStyleSheet(_BASE_QSS.format(cls=cls))
    widget.setMinimumHeight(33)
    widget.setMaximumHeight(33)
    widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
    widget.setButtonSymbols(QSpinBox.ButtonSymbols.UpDownArrows)


class IntSpin(QSpinBox):
    """Integer spin box with visible digits and an optional suffix."""

    def __init__(self, parent=None, suffix: str = "", width: int = 96):
        super().__init__(parent)
        _style(self, "QSpinBox")
        if suffix:
            self.setSuffix(suffix)
        self.setFixedWidth(width)


class FloatSpin(QDoubleSpinBox):
    """Decimal spin box with visible digits."""

    def __init__(self, parent=None, decimals: int = 2, step: float = 0.05, width: int = 88):
        super().__init__(parent)
        _style(self, "QDoubleSpinBox")
        self.setDecimals(decimals)
        self.setSingleStep(step)
        self.setFixedWidth(width)


class _ValueCombo(ComboBox):
    """A combo box that behaves like a spin box: ``value()`` / ``setValue()``.

    qfluentwidgets' ``SpinBox`` is unusable with PySide6 6.12 (its line edit is
    laid out at 1 px, so the digits are invisible and the control cannot be
    clicked).  A drop-down keeps the same API for the caller while always being
    clickable, which is what the date range needs.
    """

    def __init__(self, parent=None, width: int = 104):
        super().__init__(parent)
        self.setFixedWidth(width)

    def value(self):
        data = self.currentData()
        return self._fallback if data is None else data

    def setValue(self, value):
        for index in range(self.count()):
            if self.itemData(index) == value:
                self.setCurrentIndex(index)
                return
        # Out of range: clamp to the nearest available entry.
        if self.count():
            self.setCurrentIndex(0 if value < self.itemData(0) else self.count() - 1)


class YearCombo(_ValueCombo):
    """Year picker; ``suffix`` keeps the unit visible in the drop-down."""

    def __init__(
        self,
        parent=None,
        start: int = 2000,
        end: int | None = None,
        suffix: str = " 年",
    ):
        super().__init__(parent, width=104)
        last = end if end is not None else datetime.now().year
        self._fallback = last
        for year in range(start, last + 1):
            self.addItem(f"{year}{suffix}", userData=year)
        # Default to the newest year, like the spin box this replaces.
        self.setCurrentIndex(self.count() - 1)

    def setRange(self, start: int, end: int) -> None:
        """Keep the API of the spin box this replaces."""

        current = self.value()
        self.blockSignals(True)
        self.clear()
        self._fallback = end
        for year in range(start, end + 1):
            self.addItem(f"{year} 年", userData=year)
        self.blockSignals(False)
        self.setValue(current if start <= current <= end else end)


class MonthCombo(_ValueCombo):
    def __init__(self, parent=None, suffix: str = " 月"):
        super().__init__(parent, width=84)
        self._fallback = 1
        for month in range(1, 13):
            self.addItem(f"{month}{suffix}", userData=month)

    def setRange(self, start: int, end: int) -> None:
        """Keep the API of the spin box this replaces."""

        current = self.value()
        self.blockSignals(True)
        self.clear()
        self._fallback = end
        for month in range(max(1, start), min(12, end) + 1):
            self.addItem(f"{month} 月", userData=month)
        self.blockSignals(False)
        self.setValue(current if start <= current <= end else end)

