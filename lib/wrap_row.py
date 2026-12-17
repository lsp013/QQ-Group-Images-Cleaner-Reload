"""A control strip that wraps onto a new line instead of squeezing.

The filter columns stack their controls above the thumbnail grid, and every
row there costs thumbnails.  Merging those rows into one strip is only safe if
the strip stops trying to fit when the window gets narrow: a plain
``QHBoxLayout`` keeps compressing the buttons until their labels sit on top of
each other.

``WrapRow`` lays its groups out left to right and moves a group to a new line
when it no longer fits.  A group is laid out as a unit, so "move | copy" never
gets separated from "save to folder".

Child hints change after construction (the year/month combos are narrower once
filled), so the strip re-flows whenever a child asks for a new layout instead of
keeping the geometry it computed at build time.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, QTimer
from PySide6.QtWidgets import QSizePolicy, QWidget


QWIDGETSIZE_MAX = 16777215


class WrapRow(QWidget):
    H_GAP = 6
    V_GAP = 4
    MIN_LINE_HEIGHT = 26
    MIN_UNIT_WIDTH = 40

    def __init__(self, parent=None):
        super().__init__(parent)
        self._groups: list[list[QWidget]] = []
        self._stack_height = 0
        self._line_heights: list[int] = []
        self._laying_out = False
        self._state = None
        self._pending = False
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(self.MIN_LINE_HEIGHT)

    # -- building ------------------------------------------------------
    def add_group(self, *widgets):
        """Add widgets that must stay together on one line."""

        group = [widget for widget in widgets if widget is not None]
        if not group:
            return self
        for widget in group:
            widget.setParent(self)
            widget.installEventFilter(self)
            widget.show()
        self._groups.append(group)
        self._state = None
        self.relayout(force=True)
        return self

    def add(self, *widgets):
        return self.add_group(*widgets)

    # -- reacting to children ------------------------------------------
    def eventFilter(self, watched, event):  # noqa: N802 - Qt naming
        if event.type() in (
            QEvent.Type.LayoutRequest,
            QEvent.Type.FontChange,
            QEvent.Type.Show,
            QEvent.Type.Hide,
        ):
            self._schedule_relayout()
        return super().eventFilter(watched, event)

    def _schedule_relayout(self):
        if self._pending:
            return
        self._pending = True
        QTimer.singleShot(0, self._flush_relayout)

    def _flush_relayout(self):
        self._pending = False
        self._state = None
        self.relayout()

    def showEvent(self, event):  # noqa: N802 - Qt naming
        super().showEvent(event)
        self.relayout(force=True)

    # -- geometry ------------------------------------------------------
    @classmethod
    def _preferred_widths(cls, group):
        """Widths that respect a widget's own width constraints.

        A control with ``setFixedWidth`` keeps its hint from the style (a
        YearCombo still hints 128 px), so clamping to ``maximumWidth`` is what
        makes the fixed sizes actually shrink the strip.
        """

        widths = []
        for widget in group:
            width = max(widget.sizeHint().width(), widget.minimumSizeHint().width())
            cap = widget.maximumWidth()
            if cap < QWIDGETSIZE_MAX:
                width = min(width, cap)
                width = max(width, widget.minimumWidth())
            widths.append(max(width, cls.MIN_UNIT_WIDTH))
        return widths

    @classmethod
    def _group_width(cls, widths):
        return sum(widths) + cls.H_GAP * (len(widths) - 1)

    def _hint_signature(self):
        return tuple(
            (widget.sizeHint().width(), widget.sizeHint().height())
            for group in self._groups
            for widget in group
        )

    def _rows(self, width):
        rows = []
        current = []
        used = 0
        for group in self._groups:
            widths = self._preferred_widths(group)
            group_width = self._group_width(widths)
            gap = self.H_GAP if current else 0
            if current and used + gap + group_width > width:
                rows.append(current)
                current = []
                used = 0
                gap = 0
            current.append((group, widths, group_width))
            used += gap + group_width
        if current:
            rows.append(current)
        return rows

    def _fit(self, widths, width):
        """Shrink a group that is wider than the whole row on its own."""

        available = max(self.MIN_UNIT_WIDTH, width - self.H_GAP * (len(widths) - 1))
        total = sum(widths)
        if total <= available:
            return widths
        scaled = [max(self.MIN_UNIT_WIDTH, int(item * available / total)) for item in widths]
        widest = max(range(len(scaled)), key=lambda index: scaled[index])
        scaled[widest] += max(0, available - sum(scaled))
        return scaled

    def relayout(self, force=False):
        if self._laying_out:
            return
        width = self.contentsRect().width()
        if width <= 0 or not self._groups:
            return
        state = (width, self._hint_signature())
        if not force and state == self._state:
            return
        self._laying_out = True
        try:
            y = 0
            heights = []
            for row in self._rows(width):
                line_height = max(
                    self.MIN_LINE_HEIGHT,
                    max(
                        widget.sizeHint().height()
                        for group, _widths, _width in row
                        for widget in group
                    ),
                )
                x = 0
                for group, widths, group_width in row:
                    if group_width > width:
                        widths = self._fit(widths, width)
                    for widget, widget_width in zip(group, widths):
                        height = min(
                            widget.sizeHint().height() or line_height, line_height
                        )
                        widget.setGeometry(
                            x, y + (line_height - height) // 2, widget_width, height
                        )
                        x += widget_width + self.H_GAP
                y += line_height + self.V_GAP
                heights.append(line_height)
            total = max(self.MIN_LINE_HEIGHT, y - self.V_GAP)
            self._line_heights = heights
            if total != self._stack_height:
                self._stack_height = total
                self.setFixedHeight(total)
        finally:
            self._laying_out = False
        self._state = state

    def resizeEvent(self, event):  # noqa: N802 - Qt naming
        super().resizeEvent(event)
        self.relayout()

    def sizeHint(self):  # noqa: N802 - Qt naming
        if not self._groups:
            return QSize(0, self.MIN_LINE_HEIGHT)
        natural = max(
            self._group_width(self._preferred_widths(group)) for group in self._groups
        )
        return QSize(natural, self._stack_height or self.MIN_LINE_HEIGHT)

    def lines(self) -> int:
        """How many lines the current width produces (for tests)."""

        width = self.contentsRect().width()
        if width <= 0 or not self._groups:
            return 0
        return len(self._rows(width))

    def line_heights(self) -> list[int]:
        """Height of each line as of the last relayout (for tests)."""

        return list(self._line_heights)
