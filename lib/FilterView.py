"""In-window content filter: results split into two thumbnail columns.

The old design opened a separate dialog.  The user asked for the opposite:

* filtering happens inside the main window ("filter mode"),
* the month table folds away to give the thumbnails the whole width,
* a back button restores the normal layout,
* results are shown as two side-by-side columns, NSFW on the left and SFW
  on the right, each with its own page.

This module only owns the presentation.  Inference and policy live in
``lib.nsfw``; the records come from the main window.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSignalBlocker, QThreadPool, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from qfluentwidgets import (
    Action,
    BodyLabel,
    CaptionLabel,
    ComboBox,
    FluentIcon as FIF,
    FlowLayout,
    InfoBar,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    RoundMenu,
    ScrollArea,
    SegmentedWidget,
    SimpleCardWidget,
    StrongBodyLabel,
    SubtitleLabel,
    TransparentToolButton,
)

from lib import categories, nsfw, screenshots, thumbs
from lib.widgets import FloatSpin
from lib.workers import CategoryWorker, NsfwWorker, ScreenshotWorker
from lib.wrap_row import WrapRow

COLUMN_MIN_WIDTH = 340

# "Move" and "copy" are mutually exclusive: the segmented switch lights one.
SAVE_MOVE = "move"
SAVE_COPY = "copy"

# Same vocabulary as the normal preview so the two views never disagree, plus
# a score order that only makes sense here (the default, matching the old
# behaviour of "most suspicious first").
SORT_SCORE = "score"
SORT_TIME_DESC = "time_desc"
SORT_TIME_ASC = "time_asc"
SORT_SIZE_DESC = "size_desc"
SORT_SIZE_ASC = "size_asc"
SORT_KEYS = (SORT_SCORE, SORT_TIME_DESC, SORT_TIME_ASC, SORT_SIZE_DESC, SORT_SIZE_ASC)
SORT_LABELS = {
    SORT_SCORE: "filter_sort_score",
    SORT_TIME_DESC: "sort_time_desc",
    SORT_TIME_ASC: "sort_time_asc",
    SORT_SIZE_DESC: "sort_size_desc",
    SORT_SIZE_ASC: "sort_size_asc",
}
PER_PAGE_CHOICES = (20, 50, 100, 500, 1000)

# Buttons sit in a compact strip above the grid, so every pixel they take is a
# pixel of thumbnail the user loses.  26 px still fits the Fluent text without
# clipping and keeps the strip at two lines for the two-column width.
COMPACT_BUTTON_HEIGHT = 26
COMPACT_COMBO_HEIGHT = 26


def _compact(widget, height: int = COMPACT_BUTTON_HEIGHT):
    """Shrink a control to ``height`` so the thumbnail area gets the space."""

    widget.setFixedHeight(height)
    return widget


class FilterColumn(SimpleCardWidget):
    """One side of the filter result: a header plus a paginated thumbnail grid.

    "Select all" / "clear" / "delete" act on this column only, so a wrong
    batch never spans both verdicts by accident.
    """

    openRequested = Signal(str)
    contextRequested = Signal(str, object)

    # Fill a page in batches once it grows past CARD_SYNC_LIMIT, matching the
    # main preview so neither side freezes while decoding thumbnails.
    CARD_BATCH = 8
    CARD_SYNC_LIMIT = 8

    def __init__(self, accent: QColor, parent=None):
        super().__init__(parent)
        self.records = []
        self.selected_paths: set[str] = set()
        self.cards = []
        self.current_page = 1
        self.per_page = PER_PAGE_CHOICES[0]
        self.sort_key = SORT_SCORE
        self.on_sort_changed = None
        self.on_per_page_changed = None
        self.accent = accent
        self.app = None
        self.card_factory = None

        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(8, 6, 8, 6)
        self.layout.setSpacing(5)

        header = QHBoxLayout()
        header.setSpacing(6)
        self.dot = BodyLabel("\u25cf", self)
        self.dot.setTextColor(accent, accent)
        self.title_label = StrongBodyLabel("", self)
        self.count_label = CaptionLabel("", self)
        # Selection feedback lives in the header: it used to own a strip row of
        # its own, which pushed the thumbnails down by a whole line.
        self.selection_label = CaptionLabel("", self)
        header.addWidget(self.dot)
        header.addWidget(self.title_label)
        header.addWidget(self.count_label)
        header.addWidget(self.selection_label)
        header.addStretch(1)
        self.layout.addLayout(header)

        # Sorting and page size must be reachable from inside the filter too:
        # otherwise "largest first" and "1000 per page" only exist in the normal
        # preview, which is hidden while filtering.
        #
        # Each column keeps its own page size on purpose: the flagged side is
        # usually where the user works, so it can run at 100 while the other
        # side stays at 20.
        self.sort_label = CaptionLabel("", self)
        self.sort_combo = _compact(ComboBox(self), COMPACT_COMBO_HEIGHT)
        for data in SORT_KEYS:
            self.sort_combo.addItem(data, userData=data)
        self.sort_combo.currentIndexChanged.connect(self._on_sort_changed)
        self.per_page_label = CaptionLabel("", self)
        self.per_page_combo = _compact(ComboBox(self), COMPACT_COMBO_HEIGHT)
        for value in PER_PAGE_CHOICES:
            self.per_page_combo.addItem(str(value), userData=value)
        self.per_page_combo.currentIndexChanged.connect(self._on_per_page_changed)

        # How many pages the current page size produces, on the same line as the
        # picker that changes it (it used to own a whole row).
        self.pages_hint = CaptionLabel("", self)

        view_row = QHBoxLayout()
        view_row.setSpacing(5)
        view_row.addWidget(self.sort_label)
        view_row.addWidget(self.sort_combo)
        view_row.addSpacing(6)
        view_row.addWidget(self.per_page_label)
        view_row.addWidget(self.per_page_combo)
        view_row.addSpacing(6)
        view_row.addWidget(self.pages_hint)
        view_row.addStretch(1)
        self.layout.addLayout(view_row)

        # Save mode: exactly one of move / copy is lit at a time.
        self.save_mode = SAVE_MOVE
        self.save_mode_switch = _compact(SegmentedWidget(self), COMPACT_BUTTON_HEIGHT)
        self.save_mode_switch.addItem(SAVE_MOVE, "移动")
        self.save_mode_switch.addItem(SAVE_COPY, "复制")
        self.save_mode_switch.setCurrentItem(SAVE_MOVE)
        self.save_mode_switch.currentItemChanged.connect(self._on_save_mode_changed)
        self.save_button = _compact(PushButton(FIF.SAVE, "", self))
        self.save_button.clicked.connect(self.request_save)
        # Whitelisting acts on what the user selected, not on the whole column.
        self.whitelist_button = _compact(PushButton(FIF.ACCEPT, "", self))
        self.whitelist_button.clicked.connect(self.request_whitelist)
        self.unwhitelist_button = _compact(PushButton(FIF.REMOVE_FROM, "", self))
        self.unwhitelist_button.clicked.connect(self.request_unwhitelist)

        self.select_all_button = _compact(PushButton("", self))
        self.clear_button = _compact(PushButton("", self))
        self.delete_button = _compact(PrimaryPushButton("", self))
        self.delete_kind_button = _compact(PushButton("", self))
        self.select_all_button.clicked.connect(self.select_all)
        self.clear_button.clicked.connect(self.clear_selection)
        self.delete_button.clicked.connect(self.request_delete)
        self.delete_kind_button.clicked.connect(self.request_delete_kind)

        # The column used to stack three control rows (actions, save, whitelist)
        # above the grid, and every one of them cost a row of thumbnails.  They
        # now share one wrapping strip: two lines at the two-column width, and
        # nothing gets squeezed into an overlap when the window narrows
        # (tests/control_strip_check.py).
        self.controls_row = WrapRow(self)
        self.controls_row.add_group(
            self.select_all_button,
            self.clear_button,
            self.delete_button,
            self.delete_kind_button,
        )
        self.controls_row.add_group(self.save_mode_switch, self.save_button)
        self.controls_row.add_group(self.whitelist_button, self.unwhitelist_button)
        self.layout.addWidget(self.controls_row)

        self.scroll_area = ScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.scroll_widget = QWidget(self.scroll_area)
        self.flow_layout = FlowLayout(self.scroll_widget, needAni=False, isTight=True)
        self.flow_layout.setContentsMargins(2, 2, 2, 2)
        self.flow_layout.setHorizontalSpacing(6)
        self.flow_layout.setVerticalSpacing(6)
        self.scroll_area.setWidget(self.scroll_widget)
        self.layout.addWidget(self.scroll_area, 1)

        pager = QHBoxLayout()
        self.first_button = TransparentToolButton(FIF.UP, self)
        self.prev_button = TransparentToolButton(FIF.LEFT_ARROW, self)
        self.page_label = CaptionLabel("", self)
        self.next_button = TransparentToolButton(FIF.RIGHT_ARROW, self)
        self.last_button = TransparentToolButton(FIF.DOWN, self)
        self.first_button.clicked.connect(self.go_first)
        self.prev_button.clicked.connect(lambda: self.change_page(-1))
        self.next_button.clicked.connect(lambda: self.change_page(1))
        self.last_button.clicked.connect(self.go_last)
        pager.addWidget(self.first_button)
        pager.addWidget(self.prev_button)
        pager.addWidget(self.page_label, 1, Qt.AlignmentFlag.AlignCenter)
        pager.addWidget(self.next_button)
        pager.addWidget(self.last_button)
        self.layout.addLayout(pager)

        self.setMinimumWidth(COLUMN_MIN_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    # ------------------------------------------------------------------
    def set_records(self, records, app=None, card_factory=None):
        if app is not None:
            self.app = app
        if card_factory is not None:
            self.card_factory = card_factory
        self.records = list(records)
        self.selected_paths &= {record.path for record in self.records}
        self.current_page = 1
        # The column is built before it knows its app, so its first
        # update_language() returned early and left every button blank.  Handing
        # over the app is the moment the labels can finally be filled in.
        self.update_language()
        self._sync_view_controls()
        self.refresh()

    def set_per_page(self, value: int):
        value = max(1, int(value))
        if value != self.per_page:
            self.per_page = value
            self.current_page = 1
            self._sync_view_controls()
            self.refresh()

    def set_sort_key(self, key: str):
        if key not in SORT_KEYS:
            return
        index = self.sort_combo.findData(key)
        if index >= 0:
            self.sort_combo.blockSignals(True)
            self.sort_combo.setCurrentIndex(index)
            self.sort_combo.blockSignals(False)
        self.sort_key = key
        self.current_page = 1
        self.refresh()

    def _on_sort_changed(self, _index: int):
        self.sort_key = self.sort_combo.currentData() or SORT_TIME_DESC
        self.current_page = 1
        if self.on_sort_changed is not None:
            # Let the two columns agree on one order, like the normal preview.
            self.on_sort_changed(self.sort_key)
        else:
            self.refresh()

    def _on_per_page_changed(self, _index: int):
        self.per_page = self.per_page_combo.currentData() or 20
        self.current_page = 1
        if self.on_per_page_changed is not None:
            self.on_per_page_changed(self.per_page)
        else:
            self.refresh()

    def _sync_view_controls(self):
        index = self.sort_combo.findData(self.sort_key)
        if index >= 0:
            self.sort_combo.blockSignals(True)
            self.sort_combo.setCurrentIndex(index)
            self.sort_combo.blockSignals(False)
        index = self.per_page_combo.findData(self.per_page)
        if index >= 0:
            self.per_page_combo.blockSignals(True)
            self.per_page_combo.setCurrentIndex(index)
            self.per_page_combo.blockSignals(False)

    def sorted_records(self, records):
        source = list(records)
        key = self.sort_key if self.sort_key in SORT_KEYS else SORT_SCORE
        if key == SORT_SCORE:
            # Keep the caller's order (score descending) set by set_results().
            return source
        reverse = key.endswith("desc")
        if key.startswith("size"):
            return sorted(source, key=lambda record: record.size, reverse=reverse)
        policy = getattr(self.app, "time_policy", None) if self.app is not None else None
        return sorted(
            source,
            key=lambda record: record.timestamp(policy) if policy else record.modified_time,
            reverse=reverse,
        )

    def total_pages(self) -> int:
        return max((len(self.records) + self.per_page - 1) // self.per_page, 1)

    def page_records(self):
        start = (self.current_page - 1) * self.per_page
        return self.sorted_records(self.records)[start : start + self.per_page]

    def sorted_records(self, records):
        source = list(records)
        key = self.sort_key if self.sort_key in SORT_KEYS else SORT_SCORE
        if key == SORT_SCORE:
            # Keep the caller's order (score descending) set by set_results().
            return source
        reverse = key.endswith("desc")
        if key.startswith("size"):
            return sorted(source, key=lambda record: record.size, reverse=reverse)
        policy = getattr(self.app, "time_policy", None) if self.app is not None else None
        return sorted(
            source,
            key=lambda record: record.timestamp(policy) if policy else record.modified_time,
            reverse=reverse,
        )

    def change_page(self, delta: int):
        target = max(1, min(self.current_page + delta, self.total_pages()))
        if target != self.current_page:
            self.current_page = target
            self.refresh()

    def go_first(self):
        if self.current_page != 1:
            self.current_page = 1
            self.refresh()

    def go_last(self):
        last = self.total_pages()
        if self.current_page != last:
            self.current_page = last
            self.refresh()

    # ------------------------------------------------------------------
    def refresh(self):
        if self.app is None:
            return
        self._render_token = getattr(self, "_render_token", 0) + 1
        self.clear_cards()
        self.selected_paths &= {record.path for record in self.records}
        self.count_label.setText(self.app.i18n("filter_count", count=len(self.records)))

        rows = self.page_records()
        # Same batching as the main preview: a 100-per-page column would
        # otherwise decode every thumbnail inside one event-loop turn.
        token = self._render_token
        pending = rows
        if len(pending) <= self.CARD_SYNC_LIMIT:
            self._add_cards(pending)
            self._finish_refresh()
        else:
            self._sync_page_controls()
            self._fill_cards(pending, token)

    def _add_cards(self, rows):
        for record in rows:
            card = self.card_factory(record, self.scroll_widget) if self.card_factory else None
            if card is None:
                continue
            card.selection_host = self
            card.openRequested.connect(self.openRequested.emit)
            card.menuRequested.connect(self.contextRequested.emit)
            if self._is_whitelisted(record.path):
                card.set_whitelisted(True)
            self.flow_layout.addWidget(card)
            card.show()
            self.cards.append(card)

    def _fill_cards(self, pending, token):
        if token != getattr(self, "_render_token", 0):
            return
        batch, rest = pending[: self.CARD_BATCH], pending[self.CARD_BATCH :]
        self._add_cards(batch)
        if rest:
            self.layout_cards()
            QTimer.singleShot(0, lambda: self._fill_cards(rest, token))
            return
        self._finish_refresh()

    def _sync_page_controls(self):
        total = self.total_pages()
        self.page_label.setText(
            self.app.i18n("page_label", current=self.current_page, total=total)
        )
        self.pages_hint.setText(
            self.app.i18n("pages_hint", pages=total, count=len(self.records))
        )
        self.first_button.setEnabled(self.current_page > 1)
        self.prev_button.setEnabled(self.current_page > 1)
        self.next_button.setEnabled(self.current_page < total)
        self.last_button.setEnabled(self.current_page < total)

    def _finish_refresh(self):
        if not self.cards:
            label = CaptionLabel(self.app.i18n("filter_column_empty"), self.scroll_widget)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.flow_layout.addWidget(label)

        # Same trap as the normal preview: without an immediate relayout the
        # fresh cards all sit on (0, 0) and paint on top of each other.
        self.layout_cards()

        self._sync_page_controls()
        self.apply_selection()

    def layout_cards(self):
        """Position the cards right now, not on the next layout pass."""

        viewport = self.scroll_area.viewport()
        width = max(viewport.width() - 6, 64)
        height = self.flow_layout.heightForWidth(width)
        target = max(height, viewport.height())
        self.scroll_widget.resize(width, target)
        self.flow_layout.setGeometry(QRect(0, 0, width, target))

    def clear_cards(self):
        self.cards = []
        while self.flow_layout.count():
            item = self.flow_layout.takeAt(0)
            widget = item.widget() if hasattr(item, "widget") else item
            if widget:
                # Same trap as the main preview: deleteLater() alone leaves the
                # card visible at its old position for one more loop pass.
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    # ------------------------------------------------------------------
    # Selection -- the thumbnail cards forward mouse events here, exactly like
    # the normal preview does.
    # ------------------------------------------------------------------
    def handle_card_press(self, card, event):
        additive = bool(
            event.modifiers()
            & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        )
        self.toggle(card.record.path, additive=additive)
        event.accept()

    def handle_card_move(self, event):
        event.accept()

    def handle_card_release(self, card, event):
        event.accept()

    def toggle(self, path: str, additive: bool = False):
        if additive:
            if path in self.selected_paths:
                self.selected_paths.discard(path)
            else:
                self.selected_paths.add(path)
        else:
            if self.selected_paths == {path}:
                self.selected_paths.discard(path)
            else:
                self.selected_paths = {path}
        self.apply_selection()

    def select_all(self):
        # Whole column, not just the visible page: the point of the button is
        # "clean out this column in one go".
        self.selected_paths = {record.path for record in self.records}
        self.apply_selection()

    def clear_selection(self):
        self.selected_paths.clear()
        self.apply_selection()

    def apply_selection(self):
        for card in self.cards:
            card.set_selected(card.record.path in self.selected_paths)
        self.update_buttons()

    def update_buttons(self):
        count = len(self.selected_paths)
        self.selection_label.setText(self.app.i18n("selection_count", count=count))
        self.delete_button.setEnabled(count > 0)
        self.clear_button.setEnabled(count > 0)
        self.delete_kind_button.setEnabled(bool(self.records))
        self.save_button.setEnabled(bool(self.records))
        # Whitelist actions follow the selection, not the column.
        self.whitelist_button.setEnabled(count > 0)
        self.unwhitelist_button.setEnabled(count > 0)
        self.select_all_button.setEnabled(bool(self.records))
        # "已选 N 张" changes the strip's width, so re-flow before the next
        # resize event gets a chance to.
        row = getattr(self, "controls_row", None)
        if row is not None:
            row.relayout()

    def request_delete(self):
        paths = [
            card.record.path
            for card in self.cards
            if card.record.path in self.selected_paths
        ]
        if paths:
            self.app.delete_image_paths(paths)

    def request_delete_kind(self):
        """Delete **every** file in this column, not just the visible page.

        Whitelisted images are excluded from the count up front so the
        confirmation number matches what will really disappear.
        """

        paths = [record.path for record in self.records]
        protected = getattr(self.app, "protected_paths", None)
        if protected is not None:
            blocked = set(protected(paths))
            paths = [path for path in paths if path not in blocked]
        if not paths:
            return
        prompt = (
            self.app.i18n("confirm_delete_kind_title"),
            self.app.i18n("confirm_delete_kind_msg", count=len(paths)),
        )
        self.app.delete_image_paths(paths, prompt=prompt)

    def _on_save_mode_changed(self, key: str):
        self.save_mode = SAVE_COPY if key == SAVE_COPY else SAVE_MOVE

    def request_save(self):
        paths = [record.path for record in self.records]
        if paths:
            self.app.save_images_to_folder(paths, copy=self.save_mode == SAVE_COPY)

    def request_whitelist(self):
        """Whitelist the **selected** images only.

        It used to whitelist the whole column, which made "add to whitelist"
        indistinguishable from "keep everything here" and filled the list with
        pictures the user never chose.  Selecting nothing disables the button.
        """

        paths = self.selected_paths_ordered()
        if paths:
            self.app.whitelist_paths(paths)

    def request_unwhitelist(self):
        """Take the **selected** images off the whitelist again."""

        paths = self.selected_paths_ordered()
        if paths:
            self.app.unwhitelist_paths(paths)

    def selected_paths_ordered(self) -> list[str]:
        """Selected paths in the column's own order, limited to this column."""

        known = {record.path for record in self.records}
        return [
            record.path
            for record in self.sorted_records(self.records)
            if record.path in self.selected_paths and record.path in known
        ]

    def _is_whitelisted(self, path: str) -> bool:
        book = getattr(self.app, "whitelist", None)
        return book is not None and path in book

    def update_language(self):
        if self.app is None:
            return
        self.select_all_button.setText(self.app.i18n("selection_all"))
        self.clear_button.setText(self.app.i18n("selection_clear"))
        self.delete_button.setText(self.app.i18n("selection_delete"))
        self.delete_kind_button.setText(self.app.i18n("selection_delete_kind"))
        self.save_button.setText(self.app.i18n("save_to_folder"))
        self.whitelist_button.setText(self.app.i18n("whitelist_add"))
        self.unwhitelist_button.setText(self.app.i18n("whitelist_remove"))
        self.whitelist_button.setToolTip(self.app.i18n("whitelist_add_tip"))
        self.unwhitelist_button.setToolTip(self.app.i18n("whitelist_remove_tip"))
        self.save_mode_switch.setItemText("move", self.app.i18n("save_move"))
        self.save_mode_switch.setItemText("copy", self.app.i18n("save_copy"))
        self.sort_label.setText(self.app.i18n("sort_by"))
        self.per_page_label.setText(self.app.i18n("items_per_page"))
        self.first_button.setToolTip(self.app.i18n("first_page"))
        self.last_button.setToolTip(self.app.i18n("last_page"))
        for key in SORT_KEYS:
            index = self.sort_combo.findData(key)
            if index >= 0:
                self.sort_combo.setItemText(index, self.app.i18n(SORT_LABELS[key]))
        self.update_buttons()

    def drop_paths(self, paths):
        """Remove cards for ``paths`` without rebuilding the page.

        Deleting used to call ``refresh()``, which destroyed every card and
        re-decoded the whole page -- that is the stutter the user reported.
        Now only the affected cards are detached and the layout is recomputed
        once, so deleting ten files from a 1000-card page costs ten widgets.
        """

        removed = set(paths)
        if not removed:
            return
        self.records = [record for record in self.records if record.path not in removed]
        self.selected_paths -= removed

        for card in list(self.cards):
            if card.record.path not in removed:
                continue
            self.flow_layout.removeWidget(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()
            self.cards.remove(card)
            thumbs.forget(card.record.path)

        if not self.cards and self.records:
            # The page just lost every card: step back one page instead of
            # leaving the user on a blank sheet.
            self.current_page = max(1, min(self.current_page, self.total_pages()))
            self.refresh()
            return

        self.layout_cards()
        self._sync_page_controls()
        self.apply_selection()


class FilterModeView(QWidget):
    """The whole "filter mode" body: one picker, flagged column left, rest right.

    Every category answers one question, and each file is judged on its own, so
    a tall chat screenshot can show up under both "long image" and "capture".
    Only one category runs at a time — the columns stay two because the answer
    is always a yes/no about the same picture.

    * ``MODE_NSFW``   — the NudeNet / anime pair, two thresholds.
    * ``MODE_SHOT``   — the zero-model capture heuristic, one threshold.
    * ``MODE_LONG``   — height / width over the user's ratio.
    * ``MODE_GIF``    — file extension only, nothing to tune.
    * ``MODE_TEXT``   — the zero-model "too much writing" statistic.
    """

    exitRequested = Signal()

    MODE_NSFW = "nsfw"
    MODE_SHOT = "shot"
    MODE_LONG = categories.CATEGORY_LONG
    MODE_GIF = categories.CATEGORY_GIF
    MODE_TEXT = categories.CATEGORY_TEXT

    # Categories whose threshold is a real number the user can edit, and the
    # range each one starts at.  GIF has no threshold at all.
    MODE_ORDER = (MODE_NSFW, MODE_SHOT, MODE_LONG, MODE_TEXT, MODE_GIF)

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.hits: dict[str, float] = {}
        self.policy = None
        self.mode = self.MODE_NSFW
        self.shot_policy = None
        self.category_policy = None
        self.all_records = []
        self.worker = None
        self.is_running = False
        self.thread_pool = QThreadPool.globalInstance()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        # Row 1: leave, title, detector, model + thresholds, run controls.
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.back_button = _compact(PushButton(FIF.RETURN, "", self))
        self.back_button.clicked.connect(self.exitRequested.emit)
        self.title_label = SubtitleLabel("", self)
        self.mode_combo = _compact(ComboBox(self), COMPACT_COMBO_HEIGHT)
        for mode in self.MODE_ORDER:
            self.mode_combo.addItem("", userData=mode)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.model_combo = _compact(ComboBox(self), COMPACT_COMBO_HEIGHT)
        self.model_combo.addItem("", userData=nsfw.MODEL_BOTH)
        self.model_combo.addItem("", userData=nsfw.MODEL_NUDENET)
        self.model_combo.addItem("", userData=nsfw.MODEL_ANIME)
        self.model_combo.currentIndexChanged.connect(self._on_policy_changed)
        self.threshold_label = CaptionLabel("", self)
        self.threshold_spin = FloatSpin(self, decimals=2, step=0.05, width=92)
        self.threshold_spin.setRange(nsfw.THRESHOLD_MIN, nsfw.THRESHOLD_MAX)
        self.threshold_spin.setValue(nsfw.DEFAULT_NSFW_THRESHOLD)
        self.threshold_spin.valueChanged.connect(self._on_policy_changed)
        self.review_label = CaptionLabel("", self)
        self.review_spin = FloatSpin(self, decimals=2, step=0.05, width=92)
        self.review_spin.setRange(0.01, nsfw.THRESHOLD_MAX)
        self.review_spin.setValue(nsfw.DEFAULT_REVIEW_THRESHOLD)
        self.review_spin.valueChanged.connect(self._on_policy_changed)
        # Long images are cut on height / width, so this one is not a 0..1 score
        # and needs its own field.
        self.ratio_label = CaptionLabel("", self)
        self.ratio_spin = FloatSpin(self, decimals=2, step=0.05, width=92)
        self.ratio_spin.setRange(categories.LONG_RATIO_MIN, categories.LONG_RATIO_MAX)
        self.ratio_spin.setValue(categories.LONG_DEFAULT_RATIO)
        self.ratio_spin.valueChanged.connect(self._on_policy_changed)
        self.start_button = _compact(PrimaryPushButton(FIF.PLAY, "", self))
        self.start_button.clicked.connect(self.start_scan)
        self.stop_button = _compact(PushButton(FIF.CANCEL, "", self))
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_scan)

        bar.addWidget(self.back_button)
        bar.addWidget(self.title_label)
        bar.addSpacing(6)
        bar.addWidget(self.mode_combo)
        bar.addSpacing(6)
        # The model picker and the review threshold only apply to the NSFW
        # detector, and they are what overflowed at 980 px, so they live on a
        # second row that disappears entirely in capture mode.
        bar.addWidget(self.start_button)
        bar.addWidget(self.stop_button)
        outer.addLayout(bar)

        bar1b = QHBoxLayout()
        bar1b.setSpacing(6)
        bar1b.addSpacing(40)
        bar1b.addWidget(self.model_combo)
        bar1b.addSpacing(6)
        bar1b.addWidget(self.threshold_label)
        bar1b.addWidget(self.threshold_spin)
        bar1b.addSpacing(6)
        bar1b.addWidget(self.review_label)
        bar1b.addWidget(self.review_spin)
        bar1b.addSpacing(6)
        bar1b.addWidget(self.ratio_label)
        bar1b.addWidget(self.ratio_spin)
        bar1b.addStretch(1)
        self.policy_row = bar1b
        outer.addLayout(bar1b)

        # Row 2: progress, status, summary, batch actions.
        bar2 = QHBoxLayout()
        bar2.setSpacing(6)
        self.progress_bar = ProgressBar(self)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setFixedWidth(180)
        self.status_label = CaptionLabel("", self)
        self.summary_label = CaptionLabel("", self)
        self.select_all_button = _compact(PushButton("", self))
        self.clear_button = _compact(PushButton("", self))
        self.select_all_button.clicked.connect(self.select_all)
        self.clear_button.clicked.connect(self.clear_selection)
        bar2.addWidget(self.progress_bar)
        bar2.addWidget(self.status_label)
        bar2.addWidget(self.summary_label)
        bar2.addStretch(1)
        bar2.addWidget(self.select_all_button)
        bar2.addWidget(self.clear_button)
        outer.addLayout(bar2)

        columns = QHBoxLayout()
        columns.setSpacing(8)
        self.nsfw_column = FilterColumn(QColor(220, 60, 60), self)
        self.sfw_column = FilterColumn(QColor(46, 160, 67), self)
        for column in self.columns():
            column.openRequested.connect(app.open_path)
            column.contextRequested.connect(self.show_context_menu)
            column.on_sort_changed = self._on_column_sort_changed
        columns.addWidget(self.nsfw_column, 1)
        columns.addWidget(self.sfw_column, 1)
        outer.addLayout(columns, 1)

        self.load_policy()

    def _on_column_sort_changed(self, key):
        # Both columns share one order; mirror it into the other combo.
        for column in self.columns():
            if column.sort_key != key:
                column.set_sort_key(key)

    # Page size is deliberately *not* shared: each column keeps its own value,
    # so the side the user is working on can run at 100 while the other stays
    # at 20.

    # ------------------------------------------------------------------
    # Policy (model + thresholds), persisted through the app's QSettings
    # ------------------------------------------------------------------
    def _settings(self):
        return getattr(self.app, "settings", None)

    def load_policy(self):
        settings = self._settings()
        if settings is None:
            return
        policy = nsfw.load_policy(settings)
        blockers = [
            QSignalBlocker(self.model_combo),
            QSignalBlocker(self.threshold_spin),
            QSignalBlocker(self.review_spin),
            QSignalBlocker(self.ratio_spin),
        ]
        try:
            index = self.model_combo.findData(policy.model)
            if index >= 0:
                self.model_combo.setCurrentIndex(index)
            self.threshold_spin.setValue(policy.nsfw_threshold)
            self.review_spin.setValue(policy.review_threshold)
        finally:
            del blockers
        # Each detector owns its own settings key, so switching between them
        # never overwrites the value the user typed for another one.
        self.shot_policy = screenshots.load_policy(settings)
        self.category_policy = categories.load_policy(settings)
        blocker = QSignalBlocker(self.ratio_spin)
        try:
            self.ratio_spin.setValue(self.category_policy.long_ratio)
        finally:
            del blocker
        self._apply_mode_controls()

    def current_policy(self):
        if self.mode == self.MODE_NSFW:
            return nsfw.make_policy(
                self.model_combo.currentData() or nsfw.MODEL_BOTH,
                self.threshold_spin.value(),
                self.review_spin.value(),
            )
        if self.mode == self.MODE_SHOT:
            policy = screenshots.Policy(threshold=self.threshold_spin.value())
            self.shot_policy = policy
            return policy
        policy = categories.Policy(
            long_ratio=self.ratio_spin.value(),
            text_threshold=self.threshold_spin.value(),
        )
        self.category_policy = policy
        return policy

    def _is_shot(self) -> bool:
        return self.mode == self.MODE_SHOT

    def _is_category(self) -> bool:
        return self.mode in (self.MODE_LONG, self.MODE_TEXT, self.MODE_GIF)

    def _models_present(self) -> bool:
        try:
            from lib.nsfw import DEFAULT_MODEL_DIR, ANIME_MODEL_FILE, NUDENET_MODEL_FILE

            folder = DEFAULT_MODEL_DIR
            return (folder / NUDENET_MODEL_FILE).is_file() and (
                folder / ANIME_MODEL_FILE
            ).is_file()
        except Exception:
            return False

    def _apply_mode_controls(self):
        """Show only the controls the picked category actually has."""

        mode = self.mode
        is_nsfw = mode == self.MODE_NSFW
        is_shot = mode == self.MODE_SHOT
        is_long = mode == self.MODE_LONG
        is_text = mode == self.MODE_TEXT
        is_gif = mode == self.MODE_GIF

        self.model_combo.setVisible(is_nsfw)
        self.review_label.setVisible(is_nsfw)
        self.review_spin.setVisible(is_nsfw)
        self.ratio_label.setVisible(is_long)
        self.ratio_spin.setVisible(is_long)
        self.threshold_label.setVisible(not is_long and not is_gif)
        self.threshold_spin.setVisible(not is_long and not is_gif)

        blockers = [
            QSignalBlocker(self.threshold_spin),
            QSignalBlocker(self.review_spin),
            QSignalBlocker(self.model_combo),
        ]
        try:
            if is_nsfw:
                self.threshold_spin.setRange(nsfw.THRESHOLD_MIN, nsfw.THRESHOLD_MAX)
                self.threshold_spin.setValue(self._nsfw_policy_nsfw())
                self.review_spin.setValue(self._nsfw_policy_review())
                index = self.model_combo.findData(
                    (nsfw.load_policy(self._settings()) if self._settings() else nsfw.make_policy()).model
                )
                if index >= 0:
                    self.model_combo.setCurrentIndex(index)
            elif is_shot:
                self.threshold_spin.setRange(
                    screenshots.THRESHOLD_MIN, screenshots.THRESHOLD_MAX
                )
                self.threshold_spin.setValue(
                    (self.shot_policy or screenshots.Policy()).threshold
                )
            elif is_text:
                self.threshold_spin.setRange(
                    categories.TEXT_THRESHOLD_MIN, categories.TEXT_THRESHOLD_MAX
                )
                self.threshold_spin.setValue(
                    (self.category_policy or categories.Policy()).text_threshold
                )
        finally:
            del blockers

    def _nsfw_policy_nsfw(self) -> float:
        settings = self._settings()
        if settings is None:
            return nsfw.DEFAULT_NSFW_THRESHOLD
        return nsfw.load_policy(settings).nsfw_threshold

    def _nsfw_policy_review(self) -> float:
        settings = self._settings()
        if settings is None:
            return nsfw.DEFAULT_REVIEW_THRESHOLD
        return nsfw.load_policy(settings).review_threshold

    def _apply_shot_policy_to_controls(self):
        policy = getattr(self, "shot_policy", None) or screenshots.Policy()
        blockers = [
            QSignalBlocker(self.threshold_spin),
            QSignalBlocker(self.review_spin),
        ]
        try:
            self.threshold_spin.setRange(
                screenshots.THRESHOLD_MIN, screenshots.THRESHOLD_MAX
            )
            self.threshold_spin.setValue(policy.threshold)
            self.review_spin.setValue(policy.threshold)
        finally:
            del blockers

    def _apply_nsfw_policy_to_controls(self):
        settings = self._settings()
        policy = nsfw.load_policy(settings) if settings is not None else nsfw.make_policy()
        blockers = [
            QSignalBlocker(self.model_combo),
            QSignalBlocker(self.threshold_spin),
            QSignalBlocker(self.review_spin),
        ]
        try:
            self.threshold_spin.setRange(nsfw.THRESHOLD_MIN, nsfw.THRESHOLD_MAX)
            index = self.model_combo.findData(policy.model)
            if index >= 0:
                self.model_combo.setCurrentIndex(index)
            self.threshold_spin.setValue(policy.nsfw_threshold)
            self.review_spin.setValue(policy.review_threshold)
        finally:
            del blockers

    def _on_mode_changed(self, *_args):
        mode = self.mode_combo.currentData() or self.MODE_NSFW
        if mode == self.mode:
            return
        self.mode = mode
        self._apply_mode_controls()
        # Clear old results before refreshing cards: the prior policy may have
        # a different type (for example NSFW policy vs. category policy).
        self.hits = {}
        self.policy = None
        for column in self.columns():
            column.set_records([], self.app, self.card_factory)
        self.update_language()
        self.update_summary()

    def _on_policy_changed(self, *_args):
        settings = self._settings()
        if self.mode == self.MODE_NSFW:
            if settings is not None:
                nsfw.save_policy(settings, self.current_policy())
            if self.review_spin.value() > self.threshold_spin.value():
                blocker = QSignalBlocker(self.review_spin)
                try:
                    self.review_spin.setValue(self.threshold_spin.value())
                finally:
                    del blocker
                if settings is not None:
                    nsfw.save_policy(settings, self.current_policy())
        elif self.mode == self.MODE_SHOT:
            if settings is not None:
                screenshots.save_policy(settings, self.current_policy())
        else:
            if settings is not None:
                categories.save_policy(settings, self.current_policy())
        if self.hits:
            self.reapply_policy()

    def reapply_policy(self):
        """Re-split the columns with the new threshold; no re-inference."""

        if self.all_records:
            self.set_results(self.all_records, self.hits, self.current_policy())

    # ------------------------------------------------------------------
    def update_language(self):
        i18n = self.app.i18n
        self.back_button.setText(i18n("filter_back"))
        self.title_label.setText(i18n("filter_mode_title"))
        for data, key in (
            (nsfw.MODEL_BOTH, "nsfw_model_both"),
            (nsfw.MODEL_NUDENET, "nsfw_model_nudenet"),
            (nsfw.MODEL_ANIME, "nsfw_model_anime"),
        ):
            index = self.model_combo.findData(data)
            if index >= 0:
                self.model_combo.setItemText(index, i18n(key))
        for data, key in (
            (self.MODE_NSFW, "filter_mode_nsfw"),
            (self.MODE_SHOT, "filter_mode_shot"),
            (self.MODE_LONG, "filter_mode_long"),
            (self.MODE_TEXT, "filter_mode_text"),
            (self.MODE_GIF, "filter_mode_gif"),
        ):
            index = self.mode_combo.findData(data)
            if index >= 0:
                self.mode_combo.setItemText(index, i18n(key))
        is_shot = self._is_shot()
        is_long = self.mode == self.MODE_LONG
        self.threshold_label.setText(
            i18n("shot_threshold_label") if is_shot
            else i18n("text_threshold_label") if self.mode == self.MODE_TEXT
            else i18n("nsfw_threshold_label")
        )
        self.ratio_label.setText(i18n("long_ratio_label"))
        self.review_label.setText(i18n("nsfw_review_threshold_label"))
        self.start_button.setText(i18n("nsfw_start"))
        self.stop_button.setText(i18n("nsfw_stop"))
        self.select_all_button.setText(i18n("selection_all"))
        self.clear_button.setText(i18n("selection_clear"))
        for column in self.columns():
            if column is self.nsfw_column:
                key = (
                    "filter_shot_hit" if is_shot
                    else "filter_gif_hit" if self.mode == self.MODE_GIF
                    else "filter_long_hit" if is_long
                    else "filter_text_hit" if self.mode == self.MODE_TEXT
                    else "filter_nsfw"
                )
            else:
                key = (
                    "filter_shot_rest" if is_shot
                    else "filter_gif_rest" if self.mode == self.MODE_GIF
                    else "filter_long_rest" if is_long
                    else "filter_text_rest" if self.mode == self.MODE_TEXT
                    else "filter_safe"
                )
            column.title_label.setText(i18n(key))
            column.update_language()
            column.refresh()
        self.update_summary()

    def update_summary(self):
        flagged = len(self.nsfw_column.records)
        clean = len(self.sfw_column.records)
        key = (
            "filter_shot_summary" if self._is_shot()
            else "filter_category_summary" if self._is_category()
            else "filter_summary"
        )
        self.summary_label.setText(
            self.app.i18n(key, nsfw=f"{flagged:,}", safe=f"{clean:,}")
        )

    # ------------------------------------------------------------------
    def prepare(self, records, card_factory, per_page=20):
        self.all_records = list(records)
        self.card_factory = card_factory
        self.hits = {}
        for column in self.columns():
            column.per_page = per_page
            column.current_page = 1
            column.set_records([], self.app, card_factory)
        self.progress_bar.setValue(0)
        self.status_label.setText(self.app.i18n("nsfw_status_idle"))
        self.update_summary()

    def set_results(self, records, hits, policy, card_factory=None, per_page=None):
        """Split ``records`` by the current threshold and render both columns."""

        if card_factory is not None:
            self.card_factory = card_factory
        if policy is not None:
            self.policy = policy
        self.hits = dict(hits)
        self.all_records = list(records)
        if per_page:
            for column in self.columns():
                column.per_page = per_page

        threshold = self._threshold()
        flagged = [r for r in records if self.hits.get(r.path, 0.0) >= threshold]
        clean = [r for r in records if self.hits.get(r.path, 0.0) < threshold]
        flagged.sort(key=lambda r: -self.hits.get(r.path, 0.0))
        clean.sort(key=lambda r: -self.hits.get(r.path, 0.0))

        self.nsfw_column.set_records(flagged, self.app, self.card_factory)
        self.sfw_column.set_records(clean, self.app, self.card_factory)
        self.update_summary()

    def _threshold(self) -> float:
        """The single cut point this view splits on.

        Each detector exposes that number differently -- NSFW and capture
        policies through ``nsfw_threshold``, the category policy through
        ``threshold_for(mode)`` -- so the column split code can stay identical.
        """

        if self.policy is None:
            if self.mode == self.MODE_SHOT:
                return screenshots.DEFAULT_THRESHOLD
            if self.mode == self.MODE_LONG:
                return categories.LONG_DEFAULT_RATIO
            if self.mode == self.MODE_TEXT:
                return categories.TEXT_DEFAULT_THRESHOLD
            if self.mode == self.MODE_GIF:
                return categories.GIF_THRESHOLD
            return nsfw.DEFAULT_NSFW_THRESHOLD
        if isinstance(self.policy, categories.Policy):
            return self.policy.threshold_for(self.mode)
        return float(getattr(self.policy, "nsfw_threshold", 0.5))

    # ------------------------------------------------------------------
    # Scan
    # ------------------------------------------------------------------
    def start_scan(self):
        if self.is_running or not self.all_records:
            return
        paths = [record.path for record in self.all_records]
        self.is_running = True
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.model_combo.setEnabled(False)
        self.mode_combo.setEnabled(False)
        self.threshold_spin.setEnabled(False)
        self.review_spin.setEnabled(False)
        self.ratio_spin.setEnabled(False)
        self.progress_bar.setValue(0)
        self.status_label.setText(
            self.app.i18n("nsfw_status_running", current=0, total=len(paths))
        )

        if self.mode == self.MODE_NSFW and not self._models_present():
            InfoBar.error(
                self.app.i18n("nsfw_dialog_title"),
                self.app.i18n("nsfw_no_model"),
                duration=6000,
                parent=self,
            )
            self.is_running = False
            self.start_button.setEnabled(True)
            self.stop_button.setEnabled(False)
            self._set_controls_enabled(True)
            return

        if self.mode == self.MODE_SHOT:
            worker = ScreenshotWorker(
                paths,
                policy=self.current_policy(),
                cache_path=str(screenshots.DEFAULT_CACHE_PATH),
            )
        elif self._is_category():
            worker = CategoryWorker(
                paths,
                self.mode,
                policy=self.current_policy(),
                cache_path=str(categories.DEFAULT_CACHE_PATH),
            )
        else:
            worker = NsfwWorker(
                paths,
                policy=self.current_policy(),
                cache_path=getattr(self, "nsfw_cache_path", None),
            )
        worker.signals.progress.connect(self._on_progress)
        worker.signals.finished.connect(self._on_finished)
        worker.signals.canceled.connect(self._on_canceled)
        worker.signals.error.connect(self._on_error)
        self.worker = worker
        self.thread_pool.start(worker)

    def stop_scan(self):
        if self.worker is not None:
            self.worker.cancel()
            self.status_label.setText(self.app.i18n("nsfw_status_stopping"))

    def _on_progress(self, current: int, total: int):
        total = max(total, 1)
        self.progress_bar.setValue(int(current / total * 100))
        self.status_label.setText(
            self.app.i18n(
                "nsfw_status_running", current=f"{current:,}", total=f"{total:,}"
            )
        )

    def _set_controls_enabled(self, enabled: bool):
        self.model_combo.setEnabled(enabled)
        self.mode_combo.setEnabled(enabled)
        self.threshold_spin.setEnabled(enabled)
        self.review_spin.setEnabled(enabled)
        self.ratio_spin.setEnabled(enabled)

    def _on_finished(self, results):
        self.is_running = False
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self._set_controls_enabled(True)
        self.progress_bar.setValue(100)
        policy = self.current_policy()
        hits = {item.path: float(item.score) for item in results}
        records = [r for r in self.all_records if r.path in hits]

        threshold = self._threshold()
        flagged = sum(1 for score in hits.values() if score >= threshold)
        review = 0
        if self.mode == self.MODE_NSFW:
            review = sum(
                1
                for score in hits.values()
                if policy.review_threshold <= score < threshold
            )
        if self._is_category():
            self.status_label.setText(
                self.app.i18n(
                    "category_status_done",
                    hits=f"{flagged:,}",
                    total=f"{len(results):,}",
                )
            )
        elif self.mode == self.MODE_SHOT:
            self.status_label.setText(
                self.app.i18n(
                    "shot_status_done",
                    hits=f"{flagged:,}",
                    total=f"{len(results):,}",
                )
            )
        else:
            self.status_label.setText(
                self.app.i18n(
                    "nsfw_status_done",
                    nsfw=f"{flagged:,}",
                    review=f"{review:,}",
                    total=f"{len(results):,}",
                )
            )
        self.app.apply_filter_hits(records, hits, policy)

    def _on_canceled(self):
        self.is_running = False
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self._set_controls_enabled(True)
        self.status_label.setText(self.app.i18n("nsfw_status_canceled"))

    def _on_error(self, details: str):
        self.is_running = False
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self._set_controls_enabled(True)
        self.status_label.setText(self.app.i18n("nsfw_status_error"))
        InfoBar.error(
            self.app.i18n("nsfw_error_title"),
            details.strip().splitlines()[-1][:300],
            duration=6000,
            parent=self,
        )

    # ------------------------------------------------------------------
    def columns(self):
        return (self.nsfw_column, self.sfw_column)

    def selected_paths(self) -> set[str]:
        selected: set[str] = set()
        for column in self.columns():
            selected |= column.selected_paths
        return selected

    def select_all(self):
        for column in self.columns():
            column.select_all()

    def clear_selection(self):
        for column in self.columns():
            column.clear_selection()

    def drop_paths(self, paths):
        for column in self.columns():
            column.drop_paths(paths)
        removed = set(paths)
        self.all_records = [r for r in self.all_records if r.path not in removed]
        self.hits = {p: s for p, s in self.hits.items() if p not in removed}
        self.update_summary()

    def show_context_menu(self, path: str, pos: QPoint):
        i18n = self.app.i18n
        menu = RoundMenu(parent=self)
        open_action = Action(FIF.PHOTO, i18n("context_open"))
        open_action.triggered.connect(lambda: self.app.open_path(path))
        folder_action = Action(FIF.FOLDER, i18n("context_open_dir"))
        folder_action.triggered.connect(lambda: self.app.open_folder(path))
        menu.addAction(open_action)
        menu.addAction(folder_action)
        menu.addSeparator()
        delete_action = Action(FIF.DELETE, i18n("context_delete"))
        delete_action.triggered.connect(lambda: self.app.delete_single_image(path))
        menu.addAction(delete_action)
        menu.exec(pos)
