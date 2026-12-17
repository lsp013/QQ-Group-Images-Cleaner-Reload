import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QRect,
    QRunnable,
    QSettings,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPen, QPixmap, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QRubberBand,
    QSplitter,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    Action,
    BodyLabel,
    CaptionLabel,
    CardWidget,
    ComboBox,
    FluentIcon as FIF,
    FluentWidget,
    FlowLayout,
    ImageLabel,
    InfoBar,
    InfoBarPosition,
    LineEdit,
    ListWidget,
    MessageBox,
    MessageBoxBase,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    RoundMenu,
    ScrollArea,
    SegmentedWidget,
    SimpleCardWidget,
    StrongBodyLabel,
    SubtitleLabel,
    TableWidget,
    Theme,
    TransparentToolButton,
    setTheme,
    setThemeColor,
)

from lib.ConfirmationDialog import ConfirmationDialog
from lib.core import (
    DELETE_MODE_PERMANENT,
    DELETE_MODE_TRASH,
    TIME_POLICY_EARLIEST,
    TIME_POLICY_MODIFIED,
    FileRecord,
    MonthGroup,
    aggregate_records,
    default_scan_folder,
    delete_files,
    discover_qq_accounts,
    format_size,
    is_image_path,
    is_path_inside_root,
    records_for_month_keys,
    records_for_range,
    resolve_qq_group_path,
)
from lib.FilterView import FilterModeView
from lib.i18n import I18N_STRINGS
from lib.nsfw import (
    make_policy as nsfw_default_policy,
)
from lib.scan_cache import DEFAULT_SCAN_CACHE_PATH, ScanCache, describe_age
from lib.thumbs import (
    cached_thumbnail,
    cached_thumbnail_image,
    forget as forget_thumbnail,
    peek_thumbnail,
    pixmap_from_image,
)
from lib.whitelist import DEFAULT_WHITELIST_PATH, Whitelist
from lib.widgets import MonthCombo, YearCombo
from lib.workers import DeleteWorker, MoveWorker, ScanWorker
from lib.wrap_row import WrapRow


def resource_path(relative_path: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / relative_path


def format_progress_percent(current: int, total: int) -> str:
    if total <= 0:
        return "0%"
    percent = round((current / total) * 100)
    return f"{max(0, min(percent, 100))}%"


def windows_abgr_to_rgb_hex(value: int) -> str:
    red = value & 0xFF
    green = (value >> 8) & 0xFF
    blue = (value >> 16) & 0xFF
    return f"#{red:02X}{green:02X}{blue:02X}"


def get_windows_accent_color() -> str:
    fallback = "#0078D4"
    if sys.platform != "win32":
        return fallback

    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\DWM",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AccentColor")
        return windows_abgr_to_rgb_hex(int(value))
    except Exception:
        return fallback


def _qq_image_hint_key(path: str) -> str:
    """Classify a chosen folder so the UI can remind the user what will be cleaned.

    Returns the i18n key for the reminder that sits under the path bar.  The
    scan is not restricted by this: the user may point the tool at any folder,
    they just get told what that folder actually is.
    """

    if not path:
        return "folder_hint"

    try:
        target = Path(path).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return "folder_hint"

    parts = [part.lower() for part in target.parts]

    # ``<digits>/Image`` is the shape of every real QQ image folder, including
    # the Group2 / C2C subfolders underneath it.
    looks_like_qq = any(
        parts[index].isdigit() and parts[index + 1] == "image"
        for index in range(len(parts) - 1)
    )
    if looks_like_qq:
        return "folder_hint"

    noisy_names = {
        "desktop",
        "downloads",
        "download",
        "documents",
        "pictures",
        "music",
        "videos",
        "onedrive",
        "桌面",
        "下载",
        "文档",
        "图片",
        "音乐",
        "视频",
    }
    looks_noisy = (
        target.parent == target  # a drive root such as E:\
        or (parts and parts[-1] in noisy_names)
        # Tencent Files itself holds every account: far too broad.
        or "tencent files" in parts
        or "tencent" in parts[-1:]
    )
    if looks_noisy:
        return "folder_hint_bad"

    # QQ data moved to another drive: ...\QQfiles\<QQ number>\Image is fine,
    # anything else is merely suspicious.
    return "folder_hint_outside"


def format_month_list(
    month_keys: list[tuple[int, int]],
    more_template: str,
    limit: int = 24,
) -> str:
    visible_keys = month_keys[:limit]
    parts = [f"{year}-{month:02d}" for year, month in visible_keys]
    remaining = len(month_keys) - len(visible_keys)
    if remaining > 0:
        parts.append(more_template.format(count=remaining))
    return ", ".join(parts)


PROJECT_URL = "https://github.com/steven-jianhao-li/QQ-Group-Images-Cleaner"
PROJECT_AUTHORS = ("Jianhao Li", "RepentStar", "Konsheng")


class QQNumberDialog(MessageBoxBase):
    def __init__(self, parent, app, accounts: list[str] | None = None):
        super().__init__(parent)
        self.app = app
        self.accounts = accounts if accounts is not None else discover_qq_accounts()
        self.title_label = SubtitleLabel(app.i18n("qq_number_title"), self)
        self.list_title_label = BodyLabel(app.i18n("qq_account_list_title"), self)
        self.manual_input_label = BodyLabel(app.i18n("qq_manual_input_label"), self)
        self.input = LineEdit(self)
        self.input.setPlaceholderText(app.i18n("prompt_qq_number"))
        self.input.setClearButtonEnabled(True)

        self.viewLayout.addWidget(self.title_label)
        self.viewLayout.addWidget(self.list_title_label)
        if self.accounts:
            self.account_list = ListWidget(self)
            self.account_list.setFixedHeight(150)
            self.account_list.addItems(self.accounts)
            self.account_list.itemClicked.connect(self.on_account_clicked)
            self.viewLayout.addWidget(self.account_list)
        else:
            self.account_list = None
            empty_label = CaptionLabel(app.i18n("qq_account_list_empty"), self)
            empty_label.setWordWrap(True)
            self.viewLayout.addWidget(empty_label)

        self.viewLayout.addWidget(self.manual_input_label)
        self.viewLayout.addWidget(self.input)
        self.yesButton.setText(app.i18n("confirm_btn"))
        self.cancelButton.setText(app.i18n("cancel_btn"))
        self.widget.setMinimumWidth(420)

    def on_account_clicked(self, item):
        self.input.setText(item.text())

    @property
    def qq_number(self) -> str:
        return self.input.text().strip()

    def validate(self) -> bool:
        if self.qq_number.isdigit():
            return True

        InfoBar.warning(
            self.app.i18n("error_title"),
            self.app.i18n("qq_number_invalid"),
            duration=2500,
            parent=self,
        )
        return False


class SettingsDialog(MessageBoxBase):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app

        self.title_label = SubtitleLabel("", self)
        self.preferences_label = StrongBodyLabel("", self)
        self.language_label = CaptionLabel("", self)
        self.language_combo = ComboBox(self)
        self.theme_label = CaptionLabel("", self)
        self.theme_combo = ComboBox(self)

        preferences_layout = QGridLayout()
        preferences_layout.setHorizontalSpacing(12)
        preferences_layout.setVerticalSpacing(8)
        preferences_layout.addWidget(self.language_label, 0, 0)
        preferences_layout.addWidget(self.language_combo, 0, 1)
        preferences_layout.addWidget(self.theme_label, 1, 0)
        preferences_layout.addWidget(self.theme_combo, 1, 1)
        preferences_layout.setColumnStretch(1, 1)

        self.project_label = CaptionLabel("", self)
        self.project_url = BodyLabel(PROJECT_URL, self)
        self.project_url.setWordWrap(True)
        self.project_url.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.open_project_button = PushButton(FIF.GITHUB, "", self)
        self.open_project_button.clicked.connect(self.open_project_url)

        self.authors_label = CaptionLabel("", self)
        self.authors_value = BodyLabel(", ".join(PROJECT_AUTHORS), self)
        self.authors_value.setWordWrap(True)

        self.viewLayout.addWidget(self.title_label)
        self.viewLayout.addSpacing(4)
        self.viewLayout.addWidget(self.preferences_label)
        self.viewLayout.addLayout(preferences_layout)
        self.viewLayout.addSpacing(10)
        self.viewLayout.addWidget(self.project_label)
        self.viewLayout.addWidget(self.project_url)
        self.viewLayout.addWidget(self.open_project_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.viewLayout.addSpacing(10)
        self.viewLayout.addWidget(self.authors_label)
        self.viewLayout.addWidget(self.authors_value)

        self.update_language()
        self.language_combo.currentIndexChanged.connect(self.on_language_changed)
        self.theme_combo.currentIndexChanged.connect(self.on_theme_changed)
        self.cancelButton.hide()
        self.widget.setMinimumWidth(520)

    def update_language(self):
        self.title_label.setText(self.app.i18n("settings_title"))
        self.preferences_label.setText(self.app.i18n("settings_preferences"))
        self.language_label.setText(self.app.i18n("language_label"))
        self.theme_label.setText(self.app.i18n("theme_label"))
        self.project_label.setText(self.app.i18n("settings_project_address"))
        self.open_project_button.setText(self.app.i18n("settings_open_project"))
        self.authors_label.setText(self.app.i18n("settings_authors"))
        self.yesButton.setText(self.app.i18n("close_btn"))
        self.rebuild_language_combo()
        self.rebuild_theme_combo()

    def rebuild_language_combo(self):
        self.language_combo.blockSignals(True)
        self.language_combo.clear()
        self.language_combo.addItem(self.app.i18n("language_zh"), userData="zh")
        self.language_combo.addItem(self.app.i18n("language_en"), userData="en")
        self.app.set_combo_by_data(self.language_combo, self.app.lang)
        self.language_combo.blockSignals(False)

    def rebuild_theme_combo(self):
        self.theme_combo.blockSignals(True)
        self.theme_combo.clear()
        self.theme_combo.addItem(self.app.i18n("theme_auto"), userData="auto")
        self.theme_combo.addItem(self.app.i18n("theme_light"), userData="light")
        self.theme_combo.addItem(self.app.i18n("theme_dark"), userData="dark")
        self.app.set_combo_by_data(self.theme_combo, self.app.theme)
        self.theme_combo.blockSignals(False)

    def on_language_changed(self):
        if self.app.apply_language(self.language_combo.currentData()):
            self.update_language()

    def on_theme_changed(self):
        self.app.apply_theme(self.theme_combo.currentData())

    def open_project_url(self):
        if not QDesktopServices.openUrl(QUrl(PROJECT_URL)):
            InfoBar.error(
                self.app.i18n("error_title"),
                self.app.i18n("open_failed", error=PROJECT_URL),
                duration=2500,
                parent=self,
            )


class SelectionOverlay(QWidget):
    """Transparent overlay drawing the selection ring / whitelist ring."""

    ACCENT = QColor(0, 120, 212)
    WHITELIST = QColor(46, 160, 67)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self._selected = False
        self._whitelisted = False

    def set_selected(self, selected: bool):
        selected = bool(selected)
        if self._selected != selected:
            self._selected = selected
            self.update()

    def set_whitelisted(self, whitelisted: bool):
        whitelisted = bool(whitelisted)
        if self._whitelisted != whitelisted:
            self._whitelisted = whitelisted
            self.update()

    def paintEvent(self, event):  # noqa: N802 - Qt naming
        if not self._selected and not self._whitelisted:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = self.rect().adjusted(1, 1, -1, -1)
        if self._whitelisted and not self._selected:
            # Whitelisted only: a full green ring, no fill, no badge.
            painter.setPen(QPen(self.WHITELIST, 3))
            painter.setBrush(QColor(0, 0, 0, 0))
            painter.drawRoundedRect(rect, 8, 8)
            return

        color = self.WHITELIST if self._whitelisted else self.ACCENT
        fill = QColor(color)
        fill.setAlpha(36)
        painter.setPen(QPen(color, 2))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 8, 8)

        badge = QRect(rect.right() - 21, rect.top() + 5, 16, 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(badge)

        painter.setPen(QPen(QColor(255, 255, 255), 2))
        painter.drawLine(
            badge.left() + 4,
            badge.center().y() + 1,
            badge.center().x(),
            badge.bottom() - 4,
        )
        painter.drawLine(
            badge.center().x(),
            badge.bottom() - 4,
            badge.right() - 4,
            badge.top() + 5,
        )


class ThumbnailCard(CardWidget):
    openRequested = Signal(str)
    menuRequested = Signal(str, QPoint)

    def __init__(
        self,
        record: FileRecord,
        pixmap: QPixmap | None,
        parent=None,
        subtitle: str = "",
        subtitle_color: QColor | None = None,
    ):
        super().__init__(parent)
        self.record = record
        self.setFixedSize(154, 202 if subtitle else 182)
        self.setToolTip(record.path)

        # Set by PreviewPanel so the card can route mouse gesture over to it.
        self.selection_host = None
        self.selected = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        image_label = ImageLabel(self)
        image_label.setFixedSize(138, 122)
        image_label.setBorderRadius(6, 6, 6, 6)
        self.image_label = image_label
        if pixmap is not None and not pixmap.isNull():
            self.set_thumbnail(pixmap)
        layout.addWidget(image_label, 0, Qt.AlignmentFlag.AlignCenter)

        file_name = os.path.basename(record.path)
        if len(file_name) > 22:
            file_name = f"{file_name[:19]}..."
        name_label = CaptionLabel(file_name, self)
        name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name_label.setWordWrap(False)
        layout.addWidget(name_label)

        if subtitle:
            badge = CaptionLabel(subtitle, self)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if subtitle_color is not None:
                badge.setTextColor(subtitle_color, subtitle_color)
            layout.addWidget(badge)
            self.subtitle_label = badge
        else:
            self.subtitle_label = None

        self._overlay = SelectionOverlay(self)
        self._overlay.setGeometry(self.rect())
        self._overlay.raise_()

    def set_thumbnail(self, pixmap: QPixmap):
        """Paint the decoded pixels; the card exists before the decode finishes."""

        if pixmap is None or pixmap.isNull():
            return
        self.image_label.setPixmap(
            pixmap.scaled(
                138,
                122,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def set_whitelisted(self, whitelisted: bool):
        """Draw a green ring for images the user put on the whitelist."""

        self._overlay.set_whitelisted(whitelisted)

    def resizeEvent(self, event):  # noqa: N802 - Qt naming
        super().resizeEvent(event)
        self._overlay.setGeometry(self.rect())
        self._overlay.raise_()

    def set_selected(self, selected: bool):
        self.selected = bool(selected)
        self._overlay.set_selected(self.selected)

    def mousePressEvent(self, event):  # noqa: N802 - Qt naming
        if event.button() == Qt.MouseButton.LeftButton and self.selection_host is not None:
            self.selection_host.handle_card_press(self, event)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802 - Qt naming
        if (
            self.selection_host is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            self.selection_host.handle_card_move(event)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802 - Qt naming
        if event.button() == Qt.MouseButton.LeftButton and self.selection_host is not None:
            self.selection_host.handle_card_release(self, event)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802 - Qt naming
        if event.button() == Qt.MouseButton.LeftButton:
            self.openRequested.emit(self.record.path)
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):  # noqa: N802 - Qt naming
        self.menuRequested.emit(self.record.path, event.globalPos())


class ThumbnailJob(QRunnable):
    """Decode one thumbnail on a worker thread and hand the image back."""

    def __init__(self, panel, path: str):
        super().__init__()
        self._panel = panel
        self._path = path
        self.setAutoDelete(True)

    def run(self):  # noqa: D401 - QRunnable entry point
        image = cached_thumbnail_image(self._path)
        if image is None or image.isNull():
            return
        try:
            self._panel.thumbnailReady.emit(self._path, image)
        except RuntimeError:
            # The panel was destroyed while the decode was in flight.
            pass


class PreviewPanel(SimpleCardWidget):
    # Cards are decoded and built in batches of CARD_BATCH once a page holds
    # more than CARD_SYNC_LIMIT images, so a 100-per-page view no longer blocks
    # the window for a second while it fills up.
    CARD_BATCH = 8
    CARD_SYNC_LIMIT = 8
    # 1000 cards is a lot, but the LRU thumbnail cache plus batched filling
    # keeps it usable; the old ceiling of 100 forced a lot of page flipping.
    PER_PAGE_CHOICES = (20, 50, 100, 500, 1000)
    # Cards are built in chunks so one event-loop turn never blocks for long;
    # their pixels are decoded on worker threads and painted as they arrive.
    CARD_CHUNK = 24
    # Milliseconds of card building allowed per event-loop turn.  20 ms is
    # about one frame: big pages fill in progressively instead of freezing the
    # window for a second per chunk.
    CARD_BUDGET_MS = 26
    # Grid geometry of one thumbnail card, mirroring ThumbnailCard.setFixedSize
    # and the flow layout's spacing/margins.
    CARD_W = 154
    CARD_H = 182
    CARD_SPACING = 10
    CARD_MARGIN = 4
    THUMB_THREADS = 4

    thumbnailReady = Signal(str, object)

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.records: list[FileRecord] = []
        self.all_records: list[FileRecord] = []
        self.current_year: int | None = None
        self.current_month: int | None = None
        self.title_override: str | None = None
        self.current_page = 1

        # --- thumbnail selection state -------------------------------------
        self.selected_paths: set[str] = set()
        self.cards: list[ThumbnailCard] = []
        self._anchor_path: str | None = None
        self._press_pos: QPoint | None = None
        self._press_card: ThumbnailCard | None = None
        self._press_modifiers = Qt.KeyboardModifier.NoModifier
        self._press_started_selected = False
        self._additive = False
        self._dragging = False
        self._band: QRubberBand | None = None
        self._band_origin = QPoint()
        self._base_selection: set[str] = set()

        # Thumbnail decoding runs off the GUI thread; a card is inserted with an
        # empty label and filled in when its decode lands.
        self._cards_by_path: dict[str, ThumbnailCard] = {}
        self._thumb_pool = QThreadPool(self)
        self._thumb_pool.setMaxThreadCount(self.THUMB_THREADS)
        self.thumbnailReady.connect(self._on_thumbnail_ready)

        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(16, 16, 16, 16)
        self.layout.setSpacing(10)

        self.title_label = SubtitleLabel("", self)
        self.layout.addWidget(self.title_label)

        control_layout = QGridLayout()
        control_layout.setHorizontalSpacing(8)
        control_layout.setVerticalSpacing(8)
        self.per_page_label = CaptionLabel("", self)
        self.items_per_page_combo = ComboBox(self)
        for value in self.PER_PAGE_CHOICES:
            self.items_per_page_combo.addItem(str(value), userData=value)
        self.items_per_page_combo.setCurrentIndex(0)
        # Page size changes start over at page 1; keeping the old index would
        # land the user in the middle of a re-paginated set.
        self.items_per_page_combo.currentIndexChanged.connect(
            self._on_per_page_changed
        )

        self.sort_label = CaptionLabel("", self)
        self.sort_combo = ComboBox(self)
        self.sort_combo.currentIndexChanged.connect(self.refresh)

        control_layout.addWidget(self.per_page_label, 0, 0)
        control_layout.addWidget(self.items_per_page_combo, 0, 1)
        control_layout.addWidget(self.sort_label, 1, 0)
        control_layout.addWidget(self.sort_combo, 1, 1)
        self.layout.addLayout(control_layout)

        # "Page 3 / 12" directly under the page-size picker, so the user does
        # not have to look at the bottom bar to know how much is left.
        self.pages_hint = CaptionLabel("", self)
        self.layout.addWidget(self.pages_hint)

        selection_layout = QHBoxLayout()
        selection_layout.setSpacing(8)
        self.selection_label = CaptionLabel("", self)
        self.select_all_button = PushButton("", self)
        self.clear_selection_button = PushButton("", self)
        self.delete_selection_button = PushButton("", self)
        self.select_all_button.clicked.connect(self.select_all_on_page)
        self.clear_selection_button.clicked.connect(self.clear_selection)
        self.delete_selection_button.clicked.connect(self.delete_selected)
        selection_layout.addWidget(self.selection_label)
        selection_layout.addStretch(1)
        selection_layout.addWidget(self.select_all_button)
        selection_layout.addWidget(self.clear_selection_button)
        selection_layout.addWidget(self.delete_selection_button)
        self.layout.addLayout(selection_layout)

        self.scroll_area = ScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_widget = QWidget(self.scroll_area)
        self.flow_layout = FlowLayout(self.scroll_widget, needAni=False, isTight=True)
        self.flow_layout.setContentsMargins(4, 4, 4, 4)
        self.flow_layout.setHorizontalSpacing(10)
        self.flow_layout.setVerticalSpacing(10)
        self.scroll_area.setWidget(self.scroll_widget)
        self.layout.addWidget(self.scroll_area, 1)

        # Rubber band selection starts on the empty area of the flow container.
        self.scroll_widget.installEventFilter(self)

        self.select_all_shortcut = QShortcut(
            QKeySequence.StandardKey.SelectAll, self.scroll_area
        )
        self.select_all_shortcut.activated.connect(self.select_all_on_page)
        self.clear_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.scroll_area)
        self.clear_shortcut.activated.connect(self.clear_selection)
        self.delete_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.scroll_area)
        self.delete_shortcut.activated.connect(self.delete_selected)

        page_layout = QHBoxLayout()
        self.first_button = TransparentToolButton(FIF.UP, self)
        self.prev_button = TransparentToolButton(FIF.LEFT_ARROW, self)
        self.next_button = TransparentToolButton(FIF.RIGHT_ARROW, self)
        self.last_button = TransparentToolButton(FIF.DOWN, self)
        self.page_label = CaptionLabel("", self)
        self.first_button.clicked.connect(self.go_first)
        self.prev_button.clicked.connect(lambda: self.change_page(-1))
        self.next_button.clicked.connect(lambda: self.change_page(1))
        self.last_button.clicked.connect(self.go_last)
        page_layout.addWidget(self.first_button)
        page_layout.addWidget(self.prev_button)
        page_layout.addWidget(self.page_label, 1, Qt.AlignmentFlag.AlignCenter)
        page_layout.addWidget(self.next_button)
        page_layout.addWidget(self.last_button)
        self.layout.addLayout(page_layout)

        self.update_language()
        self.set_records([], None, None)

    def update_language(self):
        self.per_page_label.setText(self.app.i18n("items_per_page"))
        self.sort_label.setText(self.app.i18n("sort_by"))
        current_sort = self.sort_combo.currentData() or "time_desc"
        self.sort_combo.blockSignals(True)
        self.sort_combo.clear()
        self.sort_combo.addItem(self.app.i18n("sort_time_desc"), userData="time_desc")
        self.sort_combo.addItem(self.app.i18n("sort_time_asc"), userData="time_asc")
        self.sort_combo.addItem(self.app.i18n("sort_size_desc"), userData="size_desc")
        self.sort_combo.addItem(self.app.i18n("sort_size_asc"), userData="size_asc")
        self.app.set_combo_by_data(self.sort_combo, current_sort)
        self.sort_combo.blockSignals(False)
        self.select_all_button.setText(self.app.i18n("selection_all"))
        self.clear_selection_button.setText(self.app.i18n("selection_clear"))
        self.delete_selection_button.setText(self.app.i18n("selection_delete"))
        self.first_button.setToolTip(self.app.i18n("first_page"))
        self.last_button.setToolTip(self.app.i18n("last_page"))
        self.scroll_area.setToolTip(self.app.i18n("selection_hint"))
        self.update_selection_ui()
        self.refresh()

    def set_records(
        self,
        records: list[FileRecord],
        year: int | None,
        month: int | None,
        title_override: str | None = None,
    ):
        new_records = [record for record in records if record.is_image]
        if (
            year == self.current_year
            and month == self.current_month
            and title_override == self.title_override
            and [record.path for record in new_records]
            == [record.path for record in self.all_records]
        ):
            # Same month, same images: nothing to rebuild.  Deleting used to
            # come through here and re-decode the whole page, which is the
            # stutter; drop_paths() already removed just the affected cards.
            return
        self.all_records = new_records
        self.records = list(self.all_records)
        self.current_year = year
        self.current_month = month
        self.title_override = title_override
        self.current_page = 1
        self.refresh()

    def _on_per_page_changed(self, _index: int):
        self.current_page = 1
        self.refresh()

    def drop_paths(self, paths) -> bool:
        """Remove just the cards for ``paths`` and refill the page in place.

        Returns ``True`` when something was actually removed.  This is the
        non-stuttering path used after a delete: no thumbnail is re-decoded,
        no record list is re-sorted, and only the freed slots are topped up.
        """

        removed = set(paths)
        if not removed:
            return False
        before = len(self.all_records)
        self.all_records = [
            record for record in self.all_records if record.path not in removed
        ]
        if len(self.all_records) == before:
            return False
        self.records = [record for record in self.records if record.path not in removed]
        self.selected_paths -= removed
        if self._anchor_path in removed:
            self._anchor_path = None

        for card in list(self.cards):
            if card.record.path not in removed:
                continue
            self.flow_layout.removeWidget(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()
            self.cards.remove(card)
            self._cards_by_path.pop(card.record.path, None)
            forget_thumbnail(card.record.path)

        per_page = self.items_per_page_combo.currentData() or 20
        ordered = self.sorted_records(self.records)
        total_pages = max((len(ordered) + per_page - 1) // per_page, 1)
        if self.current_page > total_pages:
            # The page the user was on no longer exists; a full refresh is the
            # only correct answer and it only happens once.
            self.current_page = total_pages
            self.refresh()
            return True

        if len(self.cards) < per_page:
            start = (self.current_page - 1) * per_page
            present = {card.record.path for card in self.cards}
            missing = [
                record
                for record in ordered[start : start + per_page]
                if record.path not in present
            ]
            if missing:
                self._add_cards(missing[: per_page - len(self.cards)])

        self.layout_thumbnails()
        self.update_page_controls(total_pages)
        self._apply_selection_to_cards()
        self.update_selection_ui()
        return True

    def current_key(self) -> tuple[int, int] | None:
        if self.current_year is None or self.current_month is None:
            return None
        return (self.current_year, self.current_month)

    def refresh(self):
        self.clear_thumbnails()
        self.cards = []
        # Drop selection entries whose files are gone.
        self.selected_paths &= {record.path for record in self.records}
        if self._anchor_path not in self.selected_paths:
            self._anchor_path = None

        if self.title_override:
            self.title_label.setText(
                f"{self.app.i18n('preview_title')} - {self.title_override}"
            )
        elif self.current_year is None or self.current_month is None:
            self.title_label.setText(self.app.i18n("preview_title"))
            self.add_empty_text(self.app.i18n("preview_select_month"))
            self.update_page_controls(1)
            self.update_selection_ui()
            return
        else:
            self.title_label.setText(
                f"{self.app.i18n('preview_title')} - {self.current_year}-{self.current_month:02d}"
            )

        if not self.records:
            self.add_empty_text(self.app.i18n("preview_empty"))
            self.update_page_controls(1)
            self.update_selection_ui()
            return

        visible = self.records
        if not visible:
            self.add_empty_text(self.app.i18n("preview_empty"))
            self.update_page_controls(1)
            self.update_selection_ui()
            return

        records = self.sorted_records(visible)
        per_page = self.items_per_page_combo.currentData() or 20
        total_pages = max((len(records) + per_page - 1) // per_page, 1)
        self.current_page = max(1, min(self.current_page, total_pages))

        start = (self.current_page - 1) * per_page
        end = start + per_page
        # Building a full page of cards in one go means one hundred decodes in
        # a single event-loop turn, which reads as a freeze.  The page is filled
        # in chunks of CARD_CHUNK and every thumbnail is decoded on a worker
        # thread, so even 1000 cards keep the window responsive.
        token = self._render_token
        pending = records[start:end]
        if len(pending) <= self.CARD_SYNC_LIMIT:
            self._add_cards(pending, async_decode=False)
            self._finish_refresh(total_pages)
        else:
            self.update_page_controls(total_pages)
            self._fill_cards(pending, token, total_pages)

    def _add_cards(self, records, async_decode=True):
        for record in records:
            self._add_card(record, async_decode)

    def _add_card(self, record, async_decode=True, index=None):
        if async_decode:
            # Only reuse pixels that are already decoded; anything else is
            # fetched in the background so the card can appear right away.
            pixmap = peek_thumbnail(record.path)
            needs_decode = pixmap is None
        else:
            pixmap = cached_thumbnail(record.path)
            needs_decode = False
            if pixmap.isNull():
                return

        card = ThumbnailCard(
            record,
            pixmap,
            self.scroll_widget,
            subtitle="",
            subtitle_color=None,
        )
        card.selection_host = self
        card.openRequested.connect(self.app.open_path)
        card.menuRequested.connect(self.show_context_menu)
        if record.path in self.app.whitelist:
            card.set_whitelisted(True)
        self.flow_layout.addWidget(card)
        if index is not None:
            # Place the card on its final grid cell right away.  Waiting for
            # the flow layout to activate costs a full O(n) geometry pass per
            # turn, which is what made a 1000-card page crawl.
            self._place_card(card, index)
        card.show()
        self.cards.append(card)
        self._cards_by_path[record.path] = card
        if needs_decode:
            self._thumb_pool.start(ThumbnailJob(self, record.path))

    def _grid_columns(self):
        """Columns the flow layout will use at the current viewport width."""

        width = max(self.scroll_area.viewport().width() - 8, 64)
        pitch = self.CARD_W + self.CARD_SPACING
        span = width - 2 * self.CARD_MARGIN + self.CARD_SPACING
        return width, max(1, span // pitch)

    def _page_height(self, count):
        _width, columns = self._grid_columns()
        rows = max(1, (count + columns - 1) // columns)
        return (
            2 * self.CARD_MARGIN
            + rows * self.CARD_H
            + (rows - 1) * self.CARD_SPACING
        )

    def _place_card(self, card, index):
        _width, columns = self._grid_columns()
        col = index % columns
        row = index // columns
        card.setGeometry(
            self.CARD_MARGIN + col * (self.CARD_W + self.CARD_SPACING),
            self.CARD_MARGIN + row * (self.CARD_H + self.CARD_SPACING),
            self.CARD_W,
            self.CARD_H,
        )

    def _on_thumbnail_ready(self, path: str, image):
        """GUI-thread slot: a worker finished decoding one thumbnail."""

        card = self._cards_by_path.get(path)
        if card is None:
            return
        card.set_thumbnail(pixmap_from_image(path, image))

    def _fill_cards(self, pending, token, total_pages):
        if token != getattr(self, "_render_token", 0):
            return
        # Give the scroll area its final height up front.  Cards are then
        # placed on their grid cell by hand, so neither the flow layout nor the
        # scroll area is re-activated once per turn -- the O(n^2) behaviour
        # that made 1000-per-page fill for half a minute.
        if getattr(self, "_fill_token", None) != token:
            self._fill_token = token
            width, _columns = self._grid_columns()
            height = max(self._page_height(len(pending) + len(self.cards)), 64)
            self.scroll_widget.resize(width, height)
            self.flow_layout.setGeometry(QRect(0, 0, width, height))

        # Build for a fixed time slice instead of a fixed card count.  A card
        # costs 5-12 ms once the page is deep, so "24 cards" meant a 300 ms
        # freeze per turn at 1000 per page.  Twenty milliseconds is about one
        # frame: the page fills in the background while scrolling stays alive.
        deadline = time.perf_counter() + self.CARD_BUDGET_MS / 1000.0
        index = 0
        while index < len(pending):
            self._add_card(pending[index], index=len(self.cards))
            index += 1
            if time.perf_counter() >= deadline:
                break
        rest = pending[index:]
        if rest:
            QTimer.singleShot(0, lambda: self._fill_cards(rest, token, total_pages))
            return
        self._fill_token = None
        self._finish_refresh(total_pages)

    def _finish_refresh(self, total_pages):
        if self.flow_layout.count() == 0:
            self.add_empty_text(self.app.i18n("preview_empty"))

        # Force the flow layout to run now.  Without this every freshly built
        # card stays parked at (0, 0) until something resizes the scroll area,
        # so the whole page paints stacked in the first cell -- that is the
        # "first thumbnail is two pictures on top of each other" report, and
        # it is also why nudging the window width appeared to cure it.
        self.layout_thumbnails()

        self.update_page_controls(total_pages)
        self._apply_selection_to_cards()
        self.update_selection_ui()

    # ------------------------------------------------------------------
    # Selection (click / ctrl / shift / rubber band)
    # ------------------------------------------------------------------
    def _apply_selection_to_cards(self):
        for card in self.cards:
            card.set_selected(card.record.path in self.selected_paths)

    def update_selection_ui(self):
        count = len(self.selected_paths)
        self.selection_label.setText(self.app.i18n("selection_count", count=count))
        has_selection = count > 0
        self.delete_selection_button.setEnabled(has_selection and not self.app.is_scanning)
        self.clear_selection_button.setEnabled(has_selection)
        self.select_all_button.setEnabled(bool(self.cards))

    def _card_index(self, card: ThumbnailCard) -> int:
        try:
            return self.cards.index(card)
        except ValueError:
            return -1

    def handle_card_press(self, card: ThumbnailCard, event):
        modifiers = event.modifiers()
        ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        index = self._card_index(card)

        self._press_card = card
        self._press_pos = event.globalPosition().toPoint()
        self._press_modifiers = modifiers
        self._press_started_selected = card.selected
        self._additive = ctrl
        self._dragging = False

        if shift and self._anchor_path:
            anchor_index = next(
                (
                    i
                    for i, candidate in enumerate(self.cards)
                    if candidate.record.path == self._anchor_path
                ),
                index,
            )
            low, high = sorted((anchor_index, index))
            if not ctrl:
                self.selected_paths.clear()
            for candidate in self.cards[low : high + 1]:
                self.selected_paths.add(candidate.record.path)
            self._apply_selection_to_cards()
            self.update_selection_ui()
            return

        if ctrl:
            if card.record.path in self.selected_paths:
                self.selected_paths.discard(card.record.path)
            else:
                self.selected_paths.add(card.record.path)
            self._anchor_path = card.record.path
            self._apply_selection_to_cards()
            self.update_selection_ui()
            return

        if card.record.path not in self.selected_paths:
            self.selected_paths = {card.record.path}
            self._anchor_path = card.record.path
            self._apply_selection_to_cards()
            self.update_selection_ui()

    def handle_card_move(self, event):
        if self._press_pos is None:
            return

        position = event.globalPosition().toPoint()
        if not self._dragging:
            if (position - self._press_pos).manhattanLength() < 6:
                return
            self._dragging = True
            if self._press_started_selected and not self._additive:
                # Dragging out of an existing multi-selection extends it.
                self._begin_band(self._press_pos, set(self.selected_paths))
            else:
                if not self._additive:
                    self.selected_paths.clear()
                self._begin_band(self._press_pos, set(self.selected_paths))
        self._update_band(position)

    def handle_card_release(self, card: ThumbnailCard, event):
        if self._dragging:
            self._end_band()
        elif not (
            self._press_modifiers
            & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        ):
            # Plain click on an already selected card collapses the selection.
            self.selected_paths = {card.record.path}
            self._anchor_path = card.record.path
            self._apply_selection_to_cards()
            self.update_selection_ui()

        self._press_card = None
        self._press_pos = None
        self._dragging = False

    def eventFilter(self, obj, event):  # noqa: N802 - Qt naming
        if obj is getattr(self, "scroll_widget", None) and hasattr(self, "cards"):
            event_type = event.type()
            if (
                event_type == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self._additive = bool(
                    event.modifiers() & Qt.KeyboardModifier.ControlModifier
                )
                self._press_pos = event.globalPosition().toPoint()
                if not self._additive:
                    self.selected_paths.clear()
                    self._apply_selection_to_cards()
                self._anchor_path = None
                self._dragging = True
                self._begin_band(self._press_pos, set(self.selected_paths))
                self.update_selection_ui()
                return True
            if event_type == QEvent.Type.MouseMove and self._dragging:
                self._update_band(event.globalPosition().toPoint())
                return True
            if (
                event_type == QEvent.Type.MouseButtonRelease
                and self._dragging
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self._end_band()
                self._dragging = False
                self._press_pos = None
                return True

        return super().eventFilter(obj, event)

    def _begin_band(self, global_pos: QPoint, base_selection: set[str]):
        if self._band is None:
            self._band = QRubberBand(QRubberBand.Shape.Rectangle, self.scroll_widget)
        self._base_selection = set(base_selection)
        self._band_origin = self.scroll_widget.mapFromGlobal(global_pos)
        self._band.setGeometry(QRect(self._band_origin, QSize(0, 0)))
        self._band.show()

    def _update_band(self, global_pos: QPoint):
        if self._band is None:
            return

        current = self.scroll_widget.mapFromGlobal(global_pos)
        rect = QRect(self._band_origin, current).normalized()
        self._band.setGeometry(rect)

        hit = {
            card.record.path
            for card in self.cards
            if rect.intersects(card.geometry())
        }
        self.selected_paths = (self._base_selection | hit) if self._additive else hit
        self._apply_selection_to_cards()
        self.update_selection_ui()

    def _end_band(self):
        if self._band is not None:
            self._band.hide()
        self._apply_selection_to_cards()
        self.update_selection_ui()

    def select_all_on_page(self):
        self.selected_paths = {card.record.path for card in self.cards}
        if self.cards:
            self._anchor_path = self.cards[0].record.path
        self._apply_selection_to_cards()
        self.update_selection_ui()

    def clear_selection(self):
        self.selected_paths.clear()
        self._anchor_path = None
        self._apply_selection_to_cards()
        self.update_selection_ui()

    def delete_selected(self):
        paths = [card.record.path for card in self.cards if card.record.path in self.selected_paths]
        if not paths:
            return
        self.app.delete_image_paths(paths)

    def sorted_records(self, records: list[FileRecord] | None = None) -> list[FileRecord]:
        source = self.records if records is None else records
        sort_key = self.sort_combo.currentData() or "time_desc"
        reverse = sort_key.endswith("desc")

        if sort_key.startswith("size"):
            return sorted(source, key=lambda record: record.size, reverse=reverse)
        if sort_key.startswith("name"):
            return sorted(
                source,
                key=lambda record: os.path.basename(record.path).lower(),
                reverse=reverse,
            )

        return sorted(
            source,
            key=lambda record: record.timestamp(self.app.time_policy),
            reverse=reverse,
        )

    def clear_thumbnails(self):
        self._render_token = getattr(self, "_render_token", 0) + 1
        # Any decode still in flight has nothing to paint into now.
        self._cards_by_path.clear()
        self.cards.clear()
        while self.flow_layout.count():
            item = self.flow_layout.takeAt(0)
            widget = item.widget() if hasattr(item, "widget") else item
            if widget:
                # Detach NOW, not on the next event loop pass: deleteLater()
                # alone leaves the old card parked at (0, 0) still visible,
                # so it paints on top of the first new thumbnail until the
                # loop happens to run (which is why nudging the window width
                # appeared to fix it).
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def layout_thumbnails(self):
        """Lay out the cards immediately instead of waiting for a resize.

        ``FlowLayout`` only positions children inside ``setGeometry``, which
        normally runs on the next layout activation.  Cards created in
        ``refresh()`` therefore keep their default (0, 0) geometry -- and the
        zero size -- until something else triggers a relayout, so the first
        visible cell shows several thumbnails blended together.
        """

        metrics = self.scroll_area.viewport()
        width = max(metrics.width() - 8, 64)
        height = self.flow_layout.heightForWidth(width)
        target = max(height, metrics.height())
        self.scroll_widget.resize(width, target)
        self.flow_layout.setGeometry(QRect(0, 0, width, target))

    def add_empty_text(self, text: str):
        label = CaptionLabel(text, self.scroll_widget)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.flow_layout.addWidget(label)

    def update_page_controls(self, total_pages: int):
        self.page_label.setText(
            self.app.i18n("page_label", current=self.current_page, total=total_pages)
        )
        self.pages_hint.setText(
            self.app.i18n(
                "pages_hint", pages=total_pages, count=len(self.records)
            )
        )
        self.first_button.setEnabled(self.current_page > 1)
        self.prev_button.setEnabled(self.current_page > 1)
        self.next_button.setEnabled(self.current_page < total_pages)
        self.last_button.setEnabled(self.current_page < total_pages)

    def go_first(self):
        if self.current_page != 1:
            self.current_page = 1
            self.refresh()

    def go_last(self):
        per_page = self.items_per_page_combo.currentData() or 20
        last = max((len(self.sorted_records()) + per_page - 1) // per_page, 1)
        if self.current_page != last:
            self.current_page = last
            self.refresh()

    def change_page(self, delta: int):
        self.current_page += delta
        self.refresh()

    def show_context_menu(self, path: str, pos: QPoint):
        if path not in self.selected_paths:
            self.selected_paths = {path}
            self._anchor_path = path
            self._apply_selection_to_cards()
            self.update_selection_ui()

        selected_count = len(self.selected_paths)
        menu = RoundMenu(parent=self)

        open_action = Action(FIF.PHOTO, self.app.i18n("context_open"))
        open_action.triggered.connect(lambda: self.app.open_path(path))
        folder_action = Action(FIF.FOLDER, self.app.i18n("context_open_dir"))
        folder_action.triggered.connect(lambda: self.app.open_folder(path))

        menu.addAction(open_action)
        menu.addAction(folder_action)
        menu.addSeparator()

        whitelist_targets = sorted(self.selected_paths) if selected_count > 1 else [path]
        all_listed = all(p in self.app.whitelist for p in whitelist_targets)
        if all_listed:
            whitelist_action = Action(
                FIF.REMOVE_FROM, self.app.i18n("whitelist_context_remove")
            )
            whitelist_action.triggered.connect(
                lambda: self.app.unwhitelist_paths(whitelist_targets)
            )
        else:
            whitelist_action = Action(
                FIF.ACCEPT, self.app.i18n("whitelist_context_add")
            )
            whitelist_action.triggered.connect(
                lambda: self.app.whitelist_paths(whitelist_targets)
            )
        menu.addAction(whitelist_action)
        menu.addSeparator()

        if selected_count > 1:
            delete_selected_action = Action(
                FIF.DELETE,
                self.app.i18n("context_delete_selected", count=selected_count),
            )
            delete_selected_action.triggered.connect(self.delete_selected)
            clear_action = Action(FIF.CANCEL, self.app.i18n("selection_clear"))
            clear_action.triggered.connect(self.clear_selection)
            menu.addAction(delete_selected_action)
            menu.addAction(clear_action)
        else:
            delete_action = Action(FIF.DELETE, self.app.i18n("context_delete"))
            delete_action.triggered.connect(lambda: self.app.delete_single_image(path))
            menu.addAction(delete_action)

        menu.exec(pos)


class QQCleanerApp(FluentWidget):
    THEME_MAP = {
        "auto": Theme.AUTO,
        "light": Theme.LIGHT,
        "dark": Theme.DARK,
    }

    def __init__(self):
        self.settings = QSettings("steven-jianhao-li", "QQGroupImagesCleaner")
        self.lang = self.settings.value("language", "zh")
        if self.lang not in I18N_STRINGS:
            self.lang = "zh"

        self.theme = self.settings.value("theme", "auto")
        if self.theme not in self.THEME_MAP:
            self.theme = "auto"
        setTheme(self.THEME_MAP[self.theme])
        setThemeColor(get_windows_accent_color(), save=False)

        super().__init__()

        self.root_path = ""
        self.records: list[FileRecord] = []
        self.groups = []
        self.group_map = {}
        self.checked_month_keys: set[tuple[int, int]] = set()
        self.current_worker = None
        self.is_scanning = False
        self.thread_pool = QThreadPool.globalInstance()
        self.scan_cache = ScanCache(DEFAULT_SCAN_CACHE_PATH)
        self.whitelist = Whitelist(DEFAULT_WHITELIST_PATH)
        # Older builds whitelisted a whole column from one button, so the
        # stored list is full of images that were never picked.  Clear it once
        # on first launch of 0.0.2; the setting makes this a one-shot.
        self.legacy_whitelist_cleared = 0
        if not self.settings.value("whitelist_selection_reset", False, type=bool):
            self.legacy_whitelist_cleared = self.whitelist.clear()
            self.settings.setValue("whitelist_selection_reset", True)

        self.time_policy = self.settings.value("time_policy", TIME_POLICY_EARLIEST)
        if self.time_policy not in (TIME_POLICY_EARLIEST, TIME_POLICY_MODIFIED):
            self.time_policy = TIME_POLICY_EARLIEST

        self.delete_mode = self.settings.value("delete_mode", DELETE_MODE_PERMANENT)
        if self.delete_mode not in (DELETE_MODE_PERMANENT, DELETE_MODE_TRASH):
            self.delete_mode = DELETE_MODE_PERMANENT

        self.setup_ui()
        self.update_ui_language()
        self.restore_folder_path()
        if self.legacy_whitelist_cleared:
            InfoBar.info(
                self.i18n("whitelist_title"),
                self.i18n("whitelist_cleared", count=self.legacy_whitelist_cleared),
                duration=6000,
                parent=self,
                position=InfoBarPosition.TOP_RIGHT,
            )

    def i18n(self, key: str, *args, **kwargs) -> str:
        text = I18N_STRINGS[self.lang].get(key, key)
        if not args and not kwargs:
            # Callers may want the raw template (e.g. format_month_list fills
            # "{count}" itself), so never crash on an unformatted placeholder.
            return text
        try:
            return text.format(*args, **kwargs)
        except (KeyError, IndexError, ValueError):
            return text

    def setup_ui(self):
        self.resize(1180, 760)
        self.setMinimumSize(980, 640)
        self.setWindowTitle(self.i18n("window_title"))

        icon_path = resource_path("assets/app.ico")
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        self.main_layout = QVBoxLayout(self)
        top_margin = self.titleBar.height() + 12 if hasattr(self, "titleBar") else 18
        self.main_layout.setContentsMargins(22, top_margin, 22, 16)
        self.main_layout.setSpacing(14)

        # The window title bar already names the app; the big bold title used to
        # eat a whole row above the path bar, so the gear moved into that row.
        self.settings_button = TransparentToolButton(FIF.SETTING, self)
        self.settings_button.clicked.connect(self.show_settings)

        path_layout = QHBoxLayout()
        self.folder_label = StrongBodyLabel("", self)
        self.path_edit = LineEdit(self)
        self.path_edit.setReadOnly(True)
        self.path_edit.setClearButtonEnabled(False)
        self.browse_button = PushButton(FIF.FOLDER, "", self)
        self.auto_select_button = PushButton(FIF.SEARCH, "", self)
        self.scan_button = PrimaryPushButton(FIF.SYNC, "", self)
        self.scan_button.setEnabled(False)
        self.browse_button.clicked.connect(self.select_folder)
        self.auto_select_button.clicked.connect(self.auto_select_folder)
        self.scan_button.clicked.connect(self.on_scan_button_clicked)

        path_layout.addWidget(self.folder_label)
        path_layout.addWidget(self.path_edit, 1)
        path_layout.addWidget(self.auto_select_button)
        path_layout.addWidget(self.browse_button)
        path_layout.addWidget(self.scan_button)
        path_layout.addSpacing(4)
        path_layout.addWidget(self.settings_button)
        self.main_layout.addLayout(path_layout)

        # What a scan will touch, spelled out before anything is deleted.
        self.folder_hint = CaptionLabel("", self)
        self.folder_hint.setWordWrap(True)
        self.main_layout.addWidget(self.folder_hint)

        self.time_policy_label = CaptionLabel("", self)
        self.time_policy_combo = ComboBox(self)
        self.time_policy_combo.currentIndexChanged.connect(self.on_time_policy_changed)

        self.delete_mode_label = CaptionLabel("", self)
        self.delete_mode_segment = SegmentedWidget(self)
        self.delete_mode_segment.addItem(
            DELETE_MODE_PERMANENT,
            "",
            onClick=lambda: self.on_delete_mode_changed(DELETE_MODE_PERMANENT),
            icon=FIF.DELETE,
        )
        self.delete_mode_segment.addItem(
            DELETE_MODE_TRASH,
            "",
            onClick=lambda: self.on_delete_mode_changed(DELETE_MODE_TRASH),
            icon=FIF.BROOM,
        )
        self.delete_mode_segment.setCurrentItem(self.delete_mode)

        self.delete_label = CaptionLabel("", self)
        self.start_date_label = CaptionLabel("", self)
        self.start_year_spinbox = YearCombo(self)
        self.start_year_spinbox.setRange(2000, datetime.now().year)
        self.start_year_spinbox.setValue(2000)
        self.start_month_spinbox = MonthCombo(self)
        self.start_month_spinbox.setRange(1, 12)
        self.start_month_spinbox.setValue(1)
        self.end_date_label = CaptionLabel("", self)
        self.end_year_spinbox = YearCombo(self)
        self.end_year_spinbox.setRange(2000, datetime.now().year)
        self.end_year_spinbox.setValue(datetime.now().year)
        self.end_month_spinbox = MonthCombo(self)
        self.end_month_spinbox.setRange(1, 12)
        self.end_month_spinbox.setValue(datetime.now().month)
        self.delete_button = PrimaryPushButton(FIF.DELETE, "", self)
        self.delete_button.setEnabled(False)
        self.delete_button.clicked.connect(self.start_delete)

        # One wrapping strip for everything that configures a delete: at 1180 px
        # it fits on a single row, at the 980 px minimum it becomes two, and it
        # never lets two labels land on top of each other
        # (tests/control_strip_check.py).  The row this frees goes to the
        # thumbnails, which is what the user asked for.
        # The combos' placeholder widths (128 / 100) are wider than the dates
        # they hold; fixed widths keep the whole date range on the same row as
        # the delete mode at the default 1180 px width.
        for combo, width in (
            (self.start_year_spinbox, 112),
            (self.start_month_spinbox, 80),
            (self.end_year_spinbox, 112),
            (self.end_month_spinbox, 80),
        ):
            combo.setFixedWidth(width)
        self.top_controls = WrapRow(self)
        self.top_controls.add_group(self.time_policy_label, self.time_policy_combo)
        self.top_controls.add_group(self.delete_mode_label, self.delete_mode_segment)
        self.top_controls.add_group(
            self.delete_label,
            self.start_date_label,
            self.start_year_spinbox,
            self.start_month_spinbox,
            self.end_date_label,
            self.end_year_spinbox,
            self.end_month_spinbox,
        )
        self.top_controls.add(self.delete_button)
        self.main_layout.addWidget(self.top_controls)

        summary_layout = QHBoxLayout()
        self.months_summary = BodyLabel("", self)
        self.files_summary = BodyLabel("", self)
        self.size_summary = BodyLabel("", self)
        summary_layout.addWidget(self.months_summary)
        summary_layout.addWidget(self.files_summary)
        summary_layout.addWidget(self.size_summary)
        summary_layout.addStretch(1)
        self.main_layout.addLayout(summary_layout)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.setChildrenCollapsible(False)
        self.splitter = splitter

        left_panel = SimpleCardWidget(self)
        self.left_panel = left_panel
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(12, 12, 12, 12)
        selection_layout = QHBoxLayout()
        self.select_all_months_button = PushButton(FIF.ACCEPT, "", left_panel)
        self.invert_months_button = PushButton(FIF.SYNC, "", left_panel)
        self.clear_months_button = PushButton(FIF.CLEAR_SELECTION, "", left_panel)
        # Content filter sits next to the month selection buttons: it works on
        # the ticked months and its result is shown in the preview on the right.
        self.nsfw_button = PrimaryPushButton(FIF.FILTER, "", left_panel)
        self.nsfw_button.setEnabled(False)
        self.select_all_months_button.clicked.connect(self.select_all_months)
        self.invert_months_button.clicked.connect(self.invert_month_selection)
        self.clear_months_button.clicked.connect(self.clear_month_selection)
        self.nsfw_button.clicked.connect(self.show_nsfw_dialog)
        selection_layout.addStretch(1)
        selection_layout.addWidget(self.select_all_months_button)
        selection_layout.addWidget(self.invert_months_button)
        selection_layout.addWidget(self.clear_months_button)
        selection_layout.addSpacing(8)
        selection_layout.addWidget(self.nsfw_button)
        left_layout.addLayout(selection_layout)

        self.table = TableWidget(left_panel)
        self.table.setColumnCount(4)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.itemSelectionChanged.connect(self.on_table_selection_changed)
        self.table.itemChanged.connect(self.on_table_item_changed)
        left_layout.addWidget(self.table)

        self.preview_panel = PreviewPanel(self, self)

        splitter.addWidget(left_panel)
        splitter.addWidget(self.preview_panel)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([720, 360])

        # Filter mode replaces the splitter with a full-width result view.
        self.filter_view = FilterModeView(self, self)
        self.filter_view.setVisible(False)
        self.filter_view.exitRequested.connect(self.exit_filter_mode)
        self.is_filter_mode = False
        self.main_layout.addWidget(self.filter_view, 1)
        self.main_layout.addWidget(splitter, 1)

        status_layout = QHBoxLayout()
        self.status_label = CaptionLabel("", self)
        self.progress = ProgressBar(self)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFixedWidth(240)
        self.progress_percent_label = CaptionLabel("", self)
        self.progress_percent_label.setFixedWidth(44)
        self.progress_percent_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        status_layout.addWidget(self.status_label, 1)
        status_layout.addWidget(self.progress)
        status_layout.addWidget(self.progress_percent_label)
        self.main_layout.addLayout(status_layout)

    def set_combo_by_data(self, combo: ComboBox, data):
        for index in range(combo.count()):
            if combo.itemData(index) == data:
                combo.setCurrentIndex(index)
                return

    def update_ui_language(self):
        self.setWindowTitle(self.i18n("window_title"))
        self.settings_button.setToolTip(self.i18n("settings_btn"))
        self.settings_button.setAccessibleName(self.i18n("settings_btn"))
        self.folder_label.setText(self.i18n("folder_label"))
        self.path_edit.setPlaceholderText(self.i18n("folder_placeholder"))
        self.browse_button.setText(self.i18n("select_folder_btn"))
        self.auto_select_button.setText(self.i18n("auto_select_folder_btn"))
        self.scan_button.setText(
            self.i18n("cancel_scan_btn") if self.is_scanning else self.i18n("scan_files_btn")
        )
        self.nsfw_button.setText(self.i18n("nsfw_button"))
        self.nsfw_button.setToolTip(self.i18n("nsfw_button_tip"))
        self.time_policy_label.setText(self.i18n("time_policy_label"))
        self.delete_mode_label.setText(self.i18n("delete_mode_label"))
        self.delete_label.setText(self.i18n("delete_prompt"))
        self.start_date_label.setText(self.i18n("date_start_label"))
        self.end_date_label.setText(self.i18n("date_end_label"))
        self.delete_button.setText(self.i18n("delete_files_btn"))
        self.select_all_months_button.setText(self.i18n("select_all_months_btn"))
        self.invert_months_button.setText(self.i18n("invert_months_btn"))
        self.clear_months_button.setText(self.i18n("clear_months_btn"))

        self.delete_mode_segment.setItemText(
            DELETE_MODE_PERMANENT, self.i18n("delete_mode_permanent")
        )
        self.delete_mode_segment.setItemText(DELETE_MODE_TRASH, self.i18n("delete_mode_trash"))

        if hasattr(self, "folder_hint"):
            self.update_folder_hint()

        self.rebuild_time_policy_combo()
        self.preview_panel.update_language()
        if hasattr(self, "filter_view"):
            # The filter view lives in the same window, so a language switch has
            # to reach its toolbar and both result columns too.
            self.filter_view.update_language()
        self.update_table_headers()
        self.update_summaries()
        self.update_month_selection_buttons()
        # The labels just changed width, so the strip has to re-flow now instead
        # of waiting for the next window resize.
        row = getattr(self, "top_controls", None)
        if row is not None:
            row.relayout()

        if self.root_path:
            self.status_label.setText(self.i18n("status_folder_selected", path=self.root_path))
        else:
            self.status_label.setText(self.i18n("status_select_folder"))

    def rebuild_time_policy_combo(self):
        current = self.time_policy
        self.time_policy_combo.blockSignals(True)
        self.time_policy_combo.clear()
        self.time_policy_combo.addItem(
            self.i18n("time_policy_earliest"), userData=TIME_POLICY_EARLIEST
        )
        self.time_policy_combo.addItem(
            self.i18n("time_policy_modified"), userData=TIME_POLICY_MODIFIED
        )
        self.set_combo_by_data(self.time_policy_combo, current)
        self.time_policy_combo.blockSignals(False)

    def update_table_headers(self):
        self.table.setHorizontalHeaderLabels(
            [
                self.i18n("table_select"),
                self.i18n("table_period"),
                self.i18n("table_size"),
                self.i18n("table_count"),
            ]
        )

    def apply_language(self, lang: str | None) -> bool:
        if not lang or lang not in I18N_STRINGS or lang == self.lang:
            return False

        self.lang = lang
        self.settings.setValue("language", lang)
        self.update_ui_language()
        self.refresh_groups()
        return True

    def apply_theme(self, theme: str | None) -> bool:
        if not theme or theme not in self.THEME_MAP or theme == self.theme:
            return False

        self.theme = theme
        self.settings.setValue("theme", theme)
        setTheme(self.THEME_MAP[theme])
        return True

    def on_time_policy_changed(self):
        policy = self.time_policy_combo.currentData()
        if policy and policy != self.time_policy:
            self.time_policy = policy
            self.settings.setValue("time_policy", policy)
            self.refresh_groups()

    def on_delete_mode_changed(self, delete_mode: str):
        self.delete_mode = delete_mode
        self.settings.setValue("delete_mode", delete_mode)

    def delete_mode_text(self, delete_mode: str) -> str:
        key = "delete_mode_trash" if delete_mode == DELETE_MODE_TRASH else "delete_mode_permanent"
        return self.i18n(key)

    def select_folder(self):
        path = QFileDialog.getExistingDirectory(self, self.i18n("folder_label"))
        if path:
            self.set_folder_path(path)

    def show_settings(self):
        SettingsDialog(self, self).exec()

    def auto_select_folder(self):
        dialog = QQNumberDialog(self, self)
        if not dialog.exec():
            return

        qq_folder_path = resolve_qq_group_path(dialog.qq_number)
        if qq_folder_path.is_dir():
            self.set_folder_path(str(qq_folder_path))
        else:
            InfoBar.warning(
                self.i18n("error_find_qq_folder_title"),
                self.i18n("error_find_qq_folder_msg"),
                duration=3500,
                position=InfoBarPosition.TOP_RIGHT,
                parent=self,
            )

    def update_folder_hint(self, path: str | None = None) -> None:
        """Put the reminder under the path bar, styled by how risky the folder is.

        The folder is never rejected -- the tool scans whatever the user points
        it at -- but a drive root or the desktop gets a visible warning.
        """

        target = self.root_path if path is None else path
        key = _qq_image_hint_key(target or "")
        label = getattr(self, "folder_hint", None)
        if label is None:
            return

        label.setText(self.i18n(key))
        palette = {
            "folder_hint": "#107C10",          # looks right
            "folder_hint_outside": "#9D5D00",  # plausible but not the usual place
            "folder_hint_bad": "#C42B1C",      # desktop / drive root
        }
        colour = palette.get(key, "#616161")
        label.setTextColor(QColor(colour))
        # qfluentwidgets offers no getter for the text colour; keep it so tests
        # and future code can reason about the severity without a screenshot.
        self._hint_colour = colour

    def hint_colour(self) -> str:
        """Colour of the reminder currently shown under the path bar."""

        return getattr(self, "_hint_colour", "")

    def set_folder_path(self, path: str):
        self.root_path = path
        self.path_edit.setText(path)
        self.settings.setValue("folder_path", path)
        self.update_folder_hint(path)
        self.clear_results()
        self.scan_button.setEnabled(True)
        self.status_label.setText(self.i18n("status_folder_selected", path=path))
        self.offer_cached_scan()

    def cached_record_count(self) -> int:
        """Number of records the scan cache holds for the current folder."""

        if not self.root_path:
            return 0
        try:
            return len(self.scan_cache.load(self.root_path))
        except Exception:
            return 0

    def offer_cached_scan(self) -> bool:
        """Load the previous scan instead of walking the folder again.

        The walk takes minutes on a real QQ folder, so after a folder is chosen
        the cached result is applied straight away; the user can still press
        "閲嶆柊鎵弿" to force a fresh walk.
        """

        if not self.root_path:
            return False
        try:
            age = self.scan_cache.age_seconds(self.root_path)
            cache_started = time.perf_counter()
            records = self.scan_cache.load(self.root_path)
            self.cache_view_load_ms = (time.perf_counter() - cache_started) * 1000.0
        except Exception:
            self.cache_view_load_ms = None
            return False
        if not records:
            return False

        self.records = records
        group_started = time.perf_counter()
        self.refresh_groups()
        self.cache_view_group_ms = (time.perf_counter() - group_started) * 1000.0
        self.delete_button.setEnabled(bool(self.records))
        self.nsfw_button.setEnabled(bool(self.records))
        total_size = sum(record.size for record in self.records)
        self.status_label.setText(
            self.i18n(
                "status_cache_loaded",
                age=describe_age(age, self.lang),
                months=len(self.groups),
                files=len(self.records),
                size=format_size(total_size),
            )
        )
        self.cache_view_ready_ms = (time.perf_counter() - cache_started) * 1000.0
        InfoBar.success(
            self.i18n("cache_loaded_title"),
            self.i18n(
                "cache_loaded_msg",
                age=describe_age(age, self.lang),
                files=len(self.records),
            ),
            duration=4000,
            position=InfoBarPosition.TOP_RIGHT,
            parent=self,
        )
        return True

    def reload_cached_scan(self):
        """Force re-reading the cache for the current folder."""

        if not self.root_path:
            return
        if not self.offer_cached_scan():
            InfoBar.warning(
                self.i18n("cache_missing_title"),
                self.i18n("cache_missing_msg"),
                duration=3000,
                position=InfoBarPosition.TOP_RIGHT,
                parent=self,
            )

    def restore_folder_path(self):
        """Pre-fill the last used folder, falling back to the local default.

        When a previous scan of that folder is cached, its result is loaded
        immediately instead of leaving an empty table behind.
        """

        if self.root_path:
            return

        detected = default_scan_folder()
        candidates = [
            str(self.settings.value("folder_path", "") or ""),
            detected,
        ]
        for candidate in candidates:
            if candidate and os.path.isdir(candidate):
                # set_folder_path() already loads the cached scan when present.
                self.set_folder_path(candidate)
                return

        if detected:
            # Directory missing (drive not mounted yet): still show it so the
            # user sees what the tool expects to scan.
            self.path_edit.setText(detected)
            self.status_label.setText(
                self.i18n("status_folder_missing", path=detected)
            )

    def clear_results(self):
        self.records = []
        self.groups = []
        self.group_map = {}
        self.checked_month_keys = set()
        self.table.setRowCount(0)
        self.preview_panel.set_records([], None, None)
        self.delete_button.setEnabled(False)
        self.nsfw_button.setEnabled(False)
        self.progress_percent_label.setText("")
        self.update_month_selection_buttons()
        self.update_summaries()

    def on_scan_button_clicked(self):
        if self.is_scanning:
            self.cancel_scan()
        else:
            self.start_scan()

    def start_scan(self):
        if not self.root_path:
            InfoBar.error(
                self.i18n("error_title"),
                self.i18n("error_no_folder"),
                duration=2500,
                parent=self,
            )
            return

        # Keep the last completed result visible while a fresh scan runs. This
        # improves time-to-use without treating the cached view as refreshed;
        # the scanning status remains visible and destructive actions are disabled.
        self.is_scanning = True
        self.set_busy(True)
        self.scan_button.setText(self.i18n("cancel_scan_btn"))
        self.scan_button.setEnabled(True)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress_percent_label.setText("0%")
        self.status_label.setText(
            self.i18n("status_scanning_cached" if self.records else "status_scanning")
        )

        # Incremental validation was slower than a full pass on the real large
        # QQ corpus and can miss in-place overwrites when directory mtimes stay
        # unchanged. Keep cache replay for instant display, but verify fully.
        worker = ScanWorker(self.root_path, str(DEFAULT_SCAN_CACHE_PATH), incremental=False)
        worker.used_cached_data = bool(self.records)
        worker.signals.progress.connect(self.update_progress)
        worker.signals.finished.connect(self.finish_scan)
        worker.signals.timing.connect(self._record_scan_timing)
        worker.signals.canceled.connect(self.finish_scan_canceled)
        worker.signals.error.connect(self.handle_scan_error)
        self.current_worker = worker
        self.thread_pool.start(worker)

    def cancel_scan(self):
        if self.current_worker and hasattr(self.current_worker, "cancel"):
            self.current_worker.cancel()
        self.scan_button.setEnabled(False)
        self.status_label.setText(self.i18n("status_canceling_scan"))

    def update_progress(self, current: int, total: int):
        self.progress.setRange(0, total)
        self.progress.setValue(current)
        self.progress_percent_label.setText(format_progress_percent(current, total))

    @staticmethod
    def _append_scan_timing(log_path, phases: dict[str, float], elapsed: float):
        parts = ", ".join(f"{key}={value:.3f}s" for key, value in sorted(phases.items()))
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(f"total={elapsed:.3f}s, {parts}\n")
        if log_path.stat().st_size > 256 * 1024:
            with log_path.open("rb") as handle:
                handle.seek(-128 * 1024, os.SEEK_END)
                tail = handle.read()
            with log_path.open("wb") as handle:
                handle.write(tail)

    def _record_scan_timing(self, phases: dict[str, float], elapsed: float):
        """Append phase timings to a local diagnostics log without file paths."""

        try:
            from lib.core import app_data_dir

            log_path = app_data_dir() / "scan_timing.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            self._append_scan_timing(log_path, phases, elapsed)
        except OSError:
            # Diagnostics must never turn a successful scan into an error.
            pass

    def finish_scan(self, records: list[FileRecord]):
        worker = self.current_worker
        self.current_worker = None
        self.is_scanning = False
        self.records = records
        self.refresh_groups()
        self.progress_percent_label.setText("100%")
        self.progress.setValue(0)
        self.progress_percent_label.setText("")
        self.set_busy(False)
        self.delete_button.setEnabled(bool(self.records))
        self.nsfw_button.setEnabled(bool(self.records))

        total_size = sum(record.size for record in self.records)
        status = self.i18n(
            "status_scan_complete",
            months=len(self.groups),
            files=len(self.records),
            size=format_size(total_size),
        )
        if worker is not None and getattr(worker, "incremental_used", False):
            status = self.i18n(
                "status_scan_incremental",
                base=status,
                dirs=getattr(worker, "reused_dirs", 0),
            )
        elapsed = getattr(worker, "elapsed", 0.0) if worker is not None else 0.0
        if elapsed:
            phases = getattr(worker, "phase_times", {})
            cache_load = phases.get("file_cache_load", 0.0) + phases.get("directory_snapshot_load", 0.0)
            walk = phases.get("full_walk", phases.get("incremental_walk", 0.0))
            persist = phases.get("persist", 0.0)
            phase_label = (
                f"file={phases.get('file_cache_load', 0.0):.1f}s,"
                f" dirs={phases.get('directory_snapshot_load', 0.0):.1f}s,"
                f" walk={walk:.1f}s,"
                f" file-save={phases.get('file_cache_save', 0.0):.1f}s,"
                f" dir-save={phases.get('directory_snapshot_save', 0.0):.1f}s"
            )
            status = self.i18n(
                "status_scan_elapsed",
                base=status,
                seconds=f"{elapsed:.1f}",
                cache_load=f"{cache_load:.1f}",
                walk=f"{walk:.1f}",
                phases=phase_label,
                persist=f"{persist:.1f}",
            )
        if worker is not None and getattr(worker, "cache_write_error", ""):
            status += " " + self.i18n("status_cache_write_failed")
            status += " " + self.i18n(
                "status_cache_write_error", error=worker.cache_write_error[:240]
            )
        self.status_label.setText(status)

    def finish_scan_canceled(self):
        self.current_worker = None
        self.is_scanning = False
        self.clear_results()
        self.progress.setValue(0)
        self.progress_percent_label.setText("")
        self.set_busy(False)
        self.status_label.setText(self.i18n("status_scan_cancelled"))

    def handle_scan_error(self, details: str):
        self.current_worker = None
        self.is_scanning = False
        self.set_busy(False)
        self.progress.setValue(0)
        self.progress_percent_label.setText("")
        self.status_label.setText(self.i18n("error_scan_failed"))
        InfoBar.error(
            self.i18n("error_scan_failed"),
            details.strip().splitlines()[-1] if details.strip() else "",
            duration=5000,
            parent=self,
        )

    def refresh_groups(self):
        self.groups = aggregate_records(self.records, self.time_policy)
        self.group_map = {(group.year, group.month): group for group in self.groups}
        self.checked_month_keys = {
            key for key in self.checked_month_keys if key in self.group_map
        }
        self.populate_table()
        self.update_summaries()

    def populate_table(self):
        # Remember which month the user is looking at: deleting files rebuilds
        # this table and must not jump back to the newest month.
        keep_key = self.current_table_key()

        self.table.blockSignals(True)
        self.table.setRowCount(len(self.groups))

        for row, group in enumerate(self.groups):
            group_key = (group.year, group.month)
            check_item = QTableWidgetItem("")
            check_item.setData(Qt.ItemDataRole.UserRole, group_key)
            check_item.setCheckState(
                Qt.CheckState.Checked
                if group_key in self.checked_month_keys
                else Qt.CheckState.Unchecked
            )
            check_item.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsUserCheckable
            )
            check_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            period_item = QTableWidgetItem(f"{group.year}-{group.month:02d}")
            period_item.setData(Qt.ItemDataRole.UserRole, group_key)
            size_item = QTableWidgetItem(format_size(group.size))
            count_item = QTableWidgetItem(f"{group.count:,}")
            for item in (period_item, size_item, count_item):
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
                )
            self.table.setItem(row, 0, check_item)
            self.table.setItem(row, 1, period_item)
            self.table.setItem(row, 2, size_item)
            self.table.setItem(row, 3, count_item)

        self.table.blockSignals(False)
        self.update_month_selection_buttons()

        if self.groups:
            row = self.row_for_key(keep_key) if keep_key is not None else -1
            self.table.selectRow(row if row >= 0 else 0)
            self.refresh_preview_from_checked_or_selection()
        else:
            self.preview_panel.set_records([], None, None)

    def current_table_key(self) -> tuple[int, int] | None:
        """Year/month of the row the user is currently browsing."""

        # The preview is the most reliable witness: it remembers the month even
        # while the table is being rebuilt underneath it.
        key = self.preview_panel.current_key()
        if key is not None:
            return key

        selected = self.table.selectedItems()
        if selected:
            item = self.table.item(selected[0].row(), 1)
            data = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
            if data:
                return tuple(data)
        return None

    def row_for_key(self, key: tuple[int, int] | None) -> int:
        if key is None:
            return -1
        for row, group in enumerate(self.groups):
            if (group.year, group.month) == key:
                return row
        return -1

    def on_table_selection_changed(self):
        if self.checked_month_keys:
            return
        self.refresh_preview_from_selection()

    def on_table_item_changed(self, item: QTableWidgetItem):
        if item.column() != 0:
            return

        data = item.data(Qt.ItemDataRole.UserRole)
        if not data:
            return

        key = tuple(data)
        if item.checkState() == Qt.CheckState.Checked:
            self.checked_month_keys.add(key)
        else:
            self.checked_month_keys.discard(key)

        self.refresh_preview_from_checked_or_selection()

    def refresh_preview_from_checked_or_selection(self):
        if self.checked_month_keys:
            records = records_for_month_keys(self.groups, self.checked_month_keys)
            self.preview_panel.set_records(
                records,
                None,
                None,
                self.i18n("preview_checked_months", count=len(self.checked_month_keys)),
            )
        else:
            self.refresh_preview_from_selection()

    def refresh_preview_from_selection(self):
        selected = self.table.selectedItems()
        if not selected:
            self.preview_panel.set_records([], None, None)
            return

        row = selected[0].row()
        data = self.table.item(row, 1).data(Qt.ItemDataRole.UserRole)
        group = self.group_map.get(tuple(data))
        if group:
            self.preview_panel.set_records(list(group.records), group.year, group.month)

    def restore_preview_scope(self, key: tuple[int, int] | None):
        """Re-show the month the user was browsing instead of the newest one."""

        row = self.row_for_key(key)
        if row < 0:
            return
        self.table.selectRow(row)
        if self.checked_month_keys:
            self.refresh_preview_from_checked_or_selection()
        else:
            self.refresh_preview_from_selection()

    def update_summaries(self):
        total_size = sum(record.size for record in self.records)
        self.months_summary.setText(self.i18n("summary_months", count=len(self.groups)))
        self.files_summary.setText(self.i18n("summary_files", count=len(self.records)))
        self.size_summary.setText(self.i18n("summary_size", size=format_size(total_size)))

    def start_delete(self):
        selected_records, scope_text, month_count, month_keys = self.records_for_delete_request()
        if selected_records is None:
            return

        # The whitelist also shields the date-range delete, which does not go
        # through delete_image_paths(); non-image / out-of-folder records are
        # refused for the same reason.
        kept: list[FileRecord] = []
        unsafe_count = 0
        for record in selected_records:
            if not is_image_path(record.path) or not is_path_inside_root(
                record.path, self.root_path
            ):
                unsafe_count += 1
                continue
            kept.append(record)
        if unsafe_count:
            InfoBar.warning(
                self.i18n("invalid_delete_title"),
                self.i18n("invalid_delete_msg", count=unsafe_count),
                duration=5000,
                parent=self,
            )
            self.status_label.setText(
                self.i18n("invalid_delete_msg", count=unsafe_count)
            )
            if not kept:
                return
        selected_records = kept

        blocked = set(self.protected_paths([record.path for record in selected_records]))
        if blocked:
            selected_records = [
                record for record in selected_records if record.path not in blocked
            ]
            if not selected_records:
                InfoBar.warning(
                    self.i18n("whitelist_protected_title"),
                    self.i18n("whitelist_protected_all", count=len(blocked)),
                    duration=4000,
                    parent=self,
                )
                self.status_label.setText(
                    self.i18n("whitelist_protected_all", count=len(blocked))
                )
                return
            InfoBar.info(
                self.i18n("whitelist_protected_title"),
                self.i18n("whitelist_protected_some", count=len(blocked)),
                duration=4000,
                parent=self,
            )

        if not selected_records:
            message = self.i18n("error_no_delete_records")
            self.status_label.setText(message)
            InfoBar.warning(
                self.i18n("confirm_delete_title"),
                message,
                duration=3000,
                parent=self,
            )
            return

        total_size = sum(record.size for record in selected_records)
        target_months_text = format_month_list(
            month_keys,
            self.i18n("month_list_more"),
        )
        dialog = ConfirmationDialog(
            self,
            self,
            scope_text,
            self.delete_mode,
            total_size,
            selected_records,
            month_count,
            target_months_text,
        )
        if not dialog.exec():
            self.status_label.setText(self.i18n("status_deletion_cancelled"))
            return

        self.set_busy(True)
        self.status_label.setText(
            self.i18n("status_deleting", current=0, total=len(selected_records))
        )
        worker = DeleteWorker(
            [record.path for record in selected_records],
            self.delete_mode,
            root_path=self.root_path,
            safety_error_message=self.i18n("error_delete_outside_root"),
        )
        worker.signals.progress.connect(self.update_delete_progress)
        worker.signals.finished.connect(self.finish_delete)
        worker.signals.error.connect(self.handle_delete_error)
        self.current_worker = worker
        self.thread_pool.start(worker)

    def records_for_delete_request(self):
        if self.checked_month_keys:
            selected_records = records_for_month_keys(self.groups, self.checked_month_keys)
            month_keys = [
                (group.year, group.month)
                for group in self.groups
                if (group.year, group.month) in self.checked_month_keys
            ]
            scope_text = self.i18n(
                "delete_scope_checked",
                month_count=len(self.checked_month_keys),
            )
            return selected_records, scope_text, len(self.checked_month_keys), month_keys

        try:
            start_year = int(self.start_year_spinbox.value())
            start_month = int(self.start_month_spinbox.value())
            end_year = int(self.end_year_spinbox.value())
            end_month = int(self.end_month_spinbox.value())
        except ValueError:
            InfoBar.error(
                self.i18n("error_title"),
                self.i18n("error_invalid_date"),
                duration=2500,
                parent=self,
            )
            return None, "", 0, []

        if (start_year, start_month) > (end_year, end_month):
            InfoBar.error(
                self.i18n("error_title"),
                self.i18n("error_invalid_range"),
                duration=3000,
                parent=self,
            )
            return None, "", 0, []

        selected_records = records_for_range(
            self.groups,
            start_year,
            start_month,
            end_year,
            end_month,
        )
        month_count = sum(
            1
            for group in self.groups
            if (start_year, start_month) <= (group.year, group.month) <= (end_year, end_month)
        )
        month_keys = [
            (group.year, group.month)
            for group in self.groups
            if (start_year, start_month) <= (group.year, group.month) <= (end_year, end_month)
        ]
        scope_text = self.i18n(
            "delete_scope_range",
            start_year=start_year,
            start_month=start_month,
            end_year=end_year,
            end_month=end_month,
        )
        return selected_records, scope_text, month_count, month_keys

    def select_all_months(self):
        self.checked_month_keys = set(self.group_map)
        self.populate_table()

    def invert_month_selection(self):
        all_keys = set(self.group_map)
        self.checked_month_keys = all_keys - self.checked_month_keys
        self.populate_table()

    def clear_month_selection(self):
        self.checked_month_keys = set()
        self.populate_table()

    def update_month_selection_buttons(self, is_busy: bool | None = None):
        if is_busy is None:
            is_busy = bool(self.current_worker) or self.is_scanning
        has_groups = bool(self.groups)
        for widget in (
            self.select_all_months_button,
            self.invert_months_button,
            self.clear_months_button,
        ):
            widget.setEnabled(has_groups and not is_busy)

    def update_delete_progress(self, current: int, total: int):
        self.progress.setRange(0, total)
        self.progress.setValue(current)
        self.status_label.setText(self.i18n("status_deleting", current=current, total=total))

    def finish_delete(self, result):
        self.current_worker = None
        self.set_busy(False)
        self.progress.setValue(0)
        self.remove_deleted_paths(result.deleted_paths)
        self.status_label.setText(
            self.i18n(
                "status_delete_complete",
                deleted=result.deleted_count,
                failed=result.error_count,
            )
        )
        self.delete_button.setEnabled(bool(self.records))

        if result.error_count:
            InfoBar.warning(
                self.i18n("error_delete_failed"),
                result.errors[0][1],
                duration=5000,
                parent=self,
            )
        else:
            InfoBar.success(
                self.i18n("confirm_delete_title"),
                self.status_label.text(),
                duration=2500,
                parent=self,
            )

    def handle_delete_error(self, details: str):
        self.current_worker = None
        self.set_busy(False)
        self.progress.setValue(0)
        self.status_label.setText(self.i18n("error_delete_failed"))
        InfoBar.error(
            self.i18n("error_delete_failed"),
            details.strip().splitlines()[-1] if details.strip() else "",
            duration=5000,
            parent=self,
        )

    def delete_single_image(self, path: str):
        if self.protected_paths([path]):
            InfoBar.warning(
                self.i18n("whitelist_protected_title"),
                self.i18n("whitelist_protected_all", count=1),
                duration=4000,
                parent=self,
            )
            return

        box = MessageBox(
            self.i18n("confirm_delete_title"),
            self.i18n(
                "confirm_single_delete_msg",
                mode=self.delete_mode_text(self.delete_mode),
                filename=os.path.basename(path),
            ),
            self,
        )
        box.yesButton.setText(self.i18n("confirm_btn"))
        box.cancelButton.setText(self.i18n("cancel_btn"))
        if not box.exec():
            return

        try:
            result = delete_files(
                [path],
                self.delete_mode,
                root_path=self.root_path,
                safety_error_message=self.i18n("error_delete_outside_root"),
            )
        except Exception as exc:
            self.status_label.setText(self.i18n("status_single_delete_failed", error=exc))
            InfoBar.error(
                self.i18n("error_delete_failed"),
                str(exc),
                duration=3500,
                parent=self,
            )
            return

        if result.deleted_count:
            self.remove_deleted_paths(result.deleted_paths)
            self.status_label.setText(self.i18n("status_single_delete_complete"))
        elif result.errors:
            self.status_label.setText(
                self.i18n("status_single_delete_failed", error=result.errors[0][1])
            )

    def remove_deleted_paths(self, paths):
        deleted = set(paths)
        if not deleted:
            return
        self.records = [record for record in self.records if record.path not in deleted]
        # Keep the scan cache in sync so the next start does not resurrect them.
        try:
            self.scan_cache.remove_paths(deleted, self.root_path or None)
        except Exception:
            pass
        if self.is_filter_mode:
            # The filter view owns the thumbnails; rebuilding the table under it
            # would only re-select a month the user is not looking at.
            self.filter_view.drop_paths(deleted)
            return
        # Prune the affected months in place instead of re-aggregating every
        # record: 318k records took ~0.4s plus a full table rebuild, which is
        # the "window freezes after deleting" report.
        if self.prune_groups(deleted):
            self.checked_month_keys = {
                key for key in self.checked_month_keys if key in self.group_map
            }
            # Take the cards out first; populate_table() re-selects a month and
            # calls set_records(), which then sees identical content and skips
            # the rebuild.  This is what keeps deleting from freezing the GUI.
            self.preview_panel.drop_paths(deleted)
            self.populate_table()
            self.update_summaries()

    def prune_groups(self, deleted: set[str]) -> bool:
        """Drop ``deleted`` paths from the month groups without re-aggregating."""

        if not deleted:
            return False
        changed = False
        kept_groups = []
        for group in self.groups:
            kept = [record for record in group.records if record.path not in deleted]
            if len(kept) == len(group.records):
                kept_groups.append(group)
                continue
            changed = True
            if not kept:
                continue
            kept_groups.append(
                MonthGroup(
                    group.year,
                    group.month,
                    sum(record.size for record in kept),
                    tuple(kept),
                )
            )
        if changed:
            self.groups = kept_groups
            self.group_map = {
                (group.year, group.month): group for group in self.groups
            }
        return changed

    def set_busy(self, is_busy: bool):
        self.scan_button.setText(
            self.i18n("cancel_scan_btn") if self.is_scanning else self.i18n("scan_files_btn")
        )
        self.scan_button.setEnabled(
            (self.is_scanning and is_busy) or (not is_busy and bool(self.root_path))
        )
        self.delete_button.setEnabled(not is_busy and bool(self.records))
        self.nsfw_button.setEnabled(not is_busy and bool(self.records))
        if hasattr(self, "preview_panel"):
            self.preview_panel.delete_selection_button.setEnabled(
                not is_busy and bool(self.preview_panel.selected_paths)
            )
        self.browse_button.setEnabled(not is_busy)
        self.auto_select_button.setEnabled(not is_busy)
        self.time_policy_combo.setEnabled(not is_busy)
        self.delete_mode_segment.setEnabled(not is_busy)
        self.update_month_selection_buttons(is_busy)
        for widget in (
            self.start_year_spinbox,
            self.start_month_spinbox,
            self.end_year_spinbox,
            self.end_month_spinbox,
        ):
            widget.setEnabled(not is_busy)

    def records_in_current_scope(self) -> list[FileRecord]:
        """Records the user is currently working on.

        Checked months win (that is what the content filter is documented to
        work on). Otherwise the month being browsed in the preview is used, and
        only then does the date range come into play.
        """

        if self.checked_month_keys:
            return records_for_month_keys(self.groups, self.checked_month_keys)

        key = self.current_table_key()
        if key is not None:
            group = self.group_map.get(key)
            if group is not None and group.records:
                return list(group.records)

        try:
            start_year = int(self.start_year_spinbox.value())
            start_month = int(self.start_month_spinbox.value())
            end_year = int(self.end_year_spinbox.value())
            end_month = int(self.end_month_spinbox.value())
        except ValueError:
            return list(self.records)

        if (start_year, start_month) > (end_year, end_month):
            return list(self.records)

        selected = records_for_range(
            self.groups, start_year, start_month, end_year, end_month
        )
        return selected or list(self.records)

    def show_nsfw_dialog(self):
        """Enter filter mode: the month table folds away, results fill the width."""

        records = self.records_in_current_scope()
        if not records:
            InfoBar.warning(
                self.i18n("nsfw_dialog_title"),
                self.i18n("error_no_delete_records"),
                duration=3000,
                parent=self,
            )
            return

        # The model files are only needed by the NSFW category, and that check
        # lives in FilterModeView.start_scan so long/gif/text/capture still work
        # without any model on disk.
        hint_key = _qq_image_hint_key(self.root_path)
        if hint_key == "folder_hint_bad":
            box = MessageBox(
                self.i18n("folder_warn_title"),
                self.i18n(
                    "folder_warn_msg",
                    path=self.root_path,
                    count=f"{len(records):,}",
                ),
                self,
            )
            box.yesButton.setText(self.i18n("confirm_btn"))
            box.cancelButton.setText(self.i18n("cancel_btn"))
            if not box.exec():
                return
        self.enter_filter_mode(records)

    def enter_filter_mode(self, records=None):
        if records is None:
            records = self.records_in_current_scope()
        self.filter_scope_key = self.current_table_key()
        self.is_filter_mode = True
        self.splitter.setVisible(False)
        self.filter_view.setVisible(True)
        self.filter_view.update_language()
        self.filter_view.prepare(
            records,
            self.make_filter_card,
            per_page=self.preview_panel.items_per_page_combo.currentData() or 20,
        )

    def exit_filter_mode(self):
        if not self.is_filter_mode:
            return
        self.is_filter_mode = False
        self.filter_view.setVisible(False)
        self.splitter.setVisible(True)
        key = getattr(self, "filter_scope_key", None)
        if key is not None:
            self.restore_preview_scope(key)
        else:
            self.refresh_preview_from_checked_or_selection()

    def make_filter_card(self, record: FileRecord, parent: QWidget):
        """Thumbnail for the filter view, badged with its score."""

        pixmap = cached_thumbnail(record.path)
        if pixmap.isNull():
            return None
        view = self.filter_view
        score = view.hits.get(record.path, 0.0)
        mode = view.mode
        if mode in (view.MODE_NSFW,):
            policy = view.policy or nsfw_default_policy()
            if score >= policy.nsfw_threshold:
                color = QColor(220, 60, 60)
            elif score >= policy.review_threshold:
                color = QColor(214, 145, 20)
            else:
                color = QColor(46, 160, 67)
        else:
            # Every other category is a single yes/no cut.
            threshold = view._threshold()
            color = QColor(220, 60, 60) if score >= threshold else QColor(46, 160, 67)
        if mode == view.MODE_GIF:
            badge = ""
        elif mode == view.MODE_LONG:
            badge = f"{score:.2f}"
        else:
            badge = f"{score:.2f}" if view.hits else ""
        return ThumbnailCard(
            record,
            pixmap,
            parent,
            subtitle=badge,
            subtitle_color=color,
        )

    def apply_filter_hits(self, records, hits, policy):
        """Hand a finished scan to the filter view (no re-inference).

        The status line is left to ``FilterModeView`` -- it words it per category
        ("疑似截图" / "长图" / "疑似不雅"), and writing a fixed "疑似不雅" line
        here made the capture run show both wordings at once.
        """

        self.filter_view.set_results(records, hits, policy, self.make_filter_card)

    def open_path(self, path: str):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            InfoBar.error(
                self.i18n("error_title"),
                self.i18n("open_failed", error=path),
                duration=2500,
                parent=self,
            )

    def delete_image_paths(self, paths: list[str], on_finished=None, prompt=None):
        """Delete an explicit list of preview images (multi-selection).

        ``on_finished`` receives the DeleteResult after the worker finishes, so
        callers (the content filter dialog) can drop only the files that really
        went away.  ``prompt`` lets a caller swap the confirmation text (the
        filter columns use it for "delete this whole column").
        """

        paths = [path for path in dict.fromkeys(paths) if path]
        if not paths:
            return

        # Whitelisted images and anything that is not a scanned image file are
        # protected. Every batch delete entry point ("delete this column",
        # "delete selected", preview multi-select) funnels through here, so
        # filtering once covers all of them.
        paths = self.ensure_removable(paths)
        if not paths:
            return

        size_by_path = {record.path: record.size for record in self.records}
        total_size = sum(size_by_path.get(path, 0) for path in paths)

        if prompt is not None:
            title, message = prompt
        else:
            title = self.i18n("confirm_delete_title")
            message = self.i18n(
                "confirm_multi_delete_msg",
                mode=self.delete_mode_text(self.delete_mode),
                count=len(paths),
                size=format_size(total_size),
            )

        box = MessageBox(title, message, self)
        box.yesButton.setText(self.i18n("confirm_btn"))
        box.cancelButton.setText(self.i18n("cancel_btn"))
        if not box.exec():
            return

        self.set_busy(True)
        self.status_label.setText(
            self.i18n("status_deleting", current=0, total=len(paths))
        )
        worker = DeleteWorker(
            paths,
            self.delete_mode,
            root_path=self.root_path,
            safety_error_message=self.i18n("error_delete_outside_root"),
        )
        worker.signals.progress.connect(self.update_delete_progress)
        worker.signals.finished.connect(self.finish_delete)
        if on_finished is not None:
            worker.signals.finished.connect(on_finished)
        worker.signals.error.connect(self.handle_delete_error)
        self.current_worker = worker
        self.thread_pool.start(worker)

    def protected_paths(self, paths):
        """Return the subset of ``paths`` that the whitelist shields from deletion."""

        book = getattr(self, "whitelist", None)
        if book is None:
            return []
        return [path for path in paths if path in book]

    def unsafe_paths(self, paths):
        """Return paths that are not deletable images inside the scan folder.

        Two reasons qualify: the file is not a supported image, or it lives
        outside the folder the user actually scanned.  Both cases mean the
        request did not come from a thumbnail we showed, so it must be stopped
        and surfaced instead of deleted quietly.
        """

        unsafe = []
        for path in paths:
            if not is_image_path(path) or not is_path_inside_root(
                path, self.root_path
            ):
                unsafe.append(path)
        return unsafe

    def ensure_removable(self, paths) -> list[str]:
        """Drop whitelisted / non-image / out-of-scope paths before a delete.

        Every delete entry point funnels through here so the checks cannot be
        bypassed by a new button.  Returns the paths that may really be
        deleted; an empty list means the caller must stop.
        """

        paths = [path for path in dict.fromkeys(paths) if path]
        if not paths:
            return []

        unsafe = self.unsafe_paths(paths)
        if unsafe:
            blocked = set(unsafe)
            paths = [path for path in paths if path not in blocked]
            InfoBar.warning(
                self.i18n("invalid_delete_title"),
                self.i18n("invalid_delete_msg", count=len(unsafe)),
                duration=5000,
                parent=self,
                position=InfoBarPosition.TOP_RIGHT,
            )
            if not paths:
                self.status_label.setText(
                    self.i18n("invalid_delete_msg", count=len(unsafe))
                )
                return []

        blocked_paths = self.protected_paths(paths)
        if blocked_paths:
            blocked = set(blocked_paths)
            paths = [path for path in paths if path not in blocked]
            if not paths:
                InfoBar.warning(
                    self.i18n("whitelist_protected_title"),
                    self.i18n("whitelist_protected_all", count=len(blocked_paths)),
                    duration=4000,
                    parent=self,
                    position=InfoBarPosition.TOP_RIGHT,
                )
                return []
            InfoBar.info(
                self.i18n("whitelist_protected_title"),
                self.i18n("whitelist_protected_some", count=len(blocked_paths)),
                duration=4000,
                parent=self,
                position=InfoBarPosition.TOP_RIGHT,
            )

        return paths

    def whitelist_paths(self, paths):
        """Put images on the whitelist and paint them with a green ring."""

        paths = [path for path in dict.fromkeys(paths) if path]
        if not paths:
            return
        added = self.whitelist.add(paths)
        self.refresh_whitelist_marks(paths)
        if self.is_filter_mode:
            self.filter_view.update_summary()
        if added:
            InfoBar.success(
                self.i18n("whitelist_title"),
                self.i18n(
                    "whitelist_added",
                    count=added,
                    total=len(self.whitelist),
                ),
                duration=4000,
                parent=self,
            )
        else:
            InfoBar.info(
                self.i18n("whitelist_title"),
                self.i18n("whitelist_already", count=len(paths)),
                duration=3000,
                parent=self,
            )

    def unwhitelist_paths(self, paths):
        """Take images off the whitelist again (right-click menu)."""

        paths = [path for path in dict.fromkeys(paths) if path]
        if not paths:
            return
        removed = self.whitelist.discard(paths)
        self.refresh_whitelist_marks(paths)
        if self.is_filter_mode:
            self.filter_view.update_summary()
        if removed:
            InfoBar.success(
                self.i18n("whitelist_title"),
                self.i18n("whitelist_removed", count=removed),
                duration=3000,
                parent=self,
            )
        else:
            InfoBar.info(
                self.i18n("whitelist_title"),
                self.i18n("whitelist_not_listed", count=len(paths)),
                duration=3000,
                parent=self,
            )

    def refresh_whitelist_marks(self, paths):
        """Re-paint the ring on every card that shows one of ``paths``."""

        wanted = {os.path.normcase(path) for path in paths}
        for panel in (self.preview_panel, self.filter_view.nsfw_column, self.filter_view.sfw_column):
            for card in getattr(panel, "cards", []):
                if os.path.normcase(card.record.path) in wanted:
                    card.set_whitelisted(card.record.path in self.whitelist)

    def save_images_to_folder(self, paths: list[str], copy: bool = False):
        """Move or copy an explicit list of images into a folder the user picks."""

        paths = [path for path in dict.fromkeys(paths) if path]
        if not paths:
            return

        folder = QFileDialog.getExistingDirectory(
            self, self.i18n("save_folder_title"), str(Path(paths[0]).parent)
        )
        if not folder:
            return

        action = self.i18n("save_action_copy" if copy else "save_action_move")
        noun = self.i18n("save_copy" if copy else "save_move")
        box = MessageBox(
            self.i18n("save_title"),
            self.i18n(
                "save_msg",
                count=len(paths),
                action=noun,
                path=folder,
            ),
            self,
        )
        box.yesButton.setText(self.i18n("confirm_btn"))
        box.cancelButton.setText(self.i18n("cancel_btn"))
        if not box.exec():
            return

        self.set_busy(True)
        worker = MoveWorker(
            paths,
            folder,
            root_path=self.root_path,
            safety_error_message=self.i18n("error_delete_outside_root"),
            copy=copy,
        )
        worker.signals.finished.connect(
            lambda result: self.finish_save(result, action, folder)
        )
        worker.signals.error.connect(self.handle_delete_error)
        self.current_worker = worker
        self.thread_pool.start(worker)

    def finish_save(self, result, action: str, folder: str):
        self.current_worker = None
        self.set_busy(False)
        self.progress.setValue(0)
        if result.moved_count:
            InfoBar.success(
                self.i18n("save_title"),
                self.i18n(
                    "save_done",
                    action=action,
                    count=result.moved_count,
                    path=folder,
                ),
                duration=4000,
                parent=self,
            )
        if result.error_count:
            InfoBar.error(
                self.i18n("error_title"),
                self.i18n("save_error", count=result.error_count),
                duration=6000,
                parent=self,
            )

    def open_folder(self, path: str):
        if sys.platform == "win32":
            try:
                # explorer needs "/select,<path>" as a SINGLE argument; passing
                # "/select," and the path separately makes it ignore the file.
                subprocess.Popen(["explorer", f"/select,{os.path.normpath(path)}"])
                return
            except OSError:
                pass

        folder = str(Path(path).parent)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(folder)):
            InfoBar.error(
                self.i18n("error_title"),
                self.i18n("open_failed", error=folder),
                duration=2500,
                parent=self,
            )
