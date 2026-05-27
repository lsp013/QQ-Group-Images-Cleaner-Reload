import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QPoint, QSettings, Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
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
    SpinBox,
    StrongBodyLabel,
    SubtitleLabel,
    TableWidget,
    Theme,
    TitleLabel,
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
    aggregate_records,
    delete_files,
    discover_qq_accounts,
    format_size,
    records_for_month_keys,
    records_for_range,
    resolve_qq_group_path,
)
from lib.i18n import I18N_STRINGS
from lib.workers import DeleteWorker, ScanWorker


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


class ThumbnailCard(CardWidget):
    openRequested = Signal(str)
    menuRequested = Signal(str, QPoint)

    def __init__(self, record: FileRecord, pixmap: QPixmap, parent=None):
        super().__init__(parent)
        self.record = record
        self.setFixedSize(154, 182)
        self.setToolTip(record.path)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        image_label = ImageLabel(self)
        image_label.setFixedSize(138, 122)
        image_label.setBorderRadius(6, 6, 6, 6)
        image_label.setPixmap(
            pixmap.scaled(
                138,
                122,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        layout.addWidget(image_label, 0, Qt.AlignmentFlag.AlignCenter)

        file_name = os.path.basename(record.path)
        if len(file_name) > 22:
            file_name = f"{file_name[:19]}..."
        name_label = CaptionLabel(file_name, self)
        name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name_label.setWordWrap(False)
        layout.addWidget(name_label)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.openRequested.emit(self.record.path)
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        self.menuRequested.emit(self.record.path, event.globalPos())


class PreviewPanel(SimpleCardWidget):
    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.records: list[FileRecord] = []
        self.current_year: int | None = None
        self.current_month: int | None = None
        self.title_override: str | None = None
        self.current_page = 1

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
        for value in (12, 20, 40, 80):
            self.items_per_page_combo.addItem(str(value), userData=value)
        self.items_per_page_combo.setCurrentIndex(1)
        self.items_per_page_combo.currentIndexChanged.connect(self.refresh)

        self.sort_label = CaptionLabel("", self)
        self.sort_combo = ComboBox(self)
        self.sort_combo.currentIndexChanged.connect(self.refresh)

        control_layout.addWidget(self.per_page_label, 0, 0)
        control_layout.addWidget(self.items_per_page_combo, 0, 1)
        control_layout.addWidget(self.sort_label, 1, 0)
        control_layout.addWidget(self.sort_combo, 1, 1)
        self.layout.addLayout(control_layout)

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

        page_layout = QHBoxLayout()
        self.prev_button = TransparentToolButton(FIF.LEFT_ARROW, self)
        self.next_button = TransparentToolButton(FIF.RIGHT_ARROW, self)
        self.page_label = CaptionLabel("", self)
        self.prev_button.clicked.connect(lambda: self.change_page(-1))
        self.next_button.clicked.connect(lambda: self.change_page(1))
        page_layout.addWidget(self.prev_button)
        page_layout.addWidget(self.page_label, 1, Qt.AlignmentFlag.AlignCenter)
        page_layout.addWidget(self.next_button)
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
        self.refresh()

    def set_records(
        self,
        records: list[FileRecord],
        year: int | None,
        month: int | None,
        title_override: str | None = None,
    ):
        self.records = [record for record in records if record.is_image]
        self.current_year = year
        self.current_month = month
        self.title_override = title_override
        self.current_page = 1
        self.refresh()

    def refresh(self):
        self.clear_thumbnails()

        if self.title_override:
            self.title_label.setText(
                f"{self.app.i18n('preview_title')} - {self.title_override}"
            )
        elif self.current_year is None or self.current_month is None:
            self.title_label.setText(self.app.i18n("preview_title"))
            self.add_empty_text(self.app.i18n("preview_select_month"))
            self.update_page_controls(1)
            return
        else:
            self.title_label.setText(
                f"{self.app.i18n('preview_title')} - {self.current_year}-{self.current_month:02d}"
            )

        if not self.records:
            self.add_empty_text(self.app.i18n("preview_empty"))
            self.update_page_controls(1)
            return

        records = self.sorted_records()
        per_page = self.items_per_page_combo.currentData() or 20
        total_pages = max((len(records) + per_page - 1) // per_page, 1)
        self.current_page = max(1, min(self.current_page, total_pages))

        start = (self.current_page - 1) * per_page
        end = start + per_page
        for record in records[start:end]:
            pixmap = QPixmap(record.path)
            if pixmap.isNull():
                continue

            card = ThumbnailCard(record, pixmap, self.scroll_widget)
            card.openRequested.connect(self.app.open_path)
            card.menuRequested.connect(self.show_context_menu)
            self.flow_layout.addWidget(card)

        if self.flow_layout.count() == 0:
            self.add_empty_text(self.app.i18n("preview_empty"))

        self.update_page_controls(total_pages)

    def sorted_records(self) -> list[FileRecord]:
        sort_key = self.sort_combo.currentData() or "time_desc"
        reverse = sort_key.endswith("desc")

        if sort_key.startswith("size"):
            return sorted(self.records, key=lambda record: record.size, reverse=reverse)

        return sorted(
            self.records,
            key=lambda record: record.timestamp(self.app.time_policy),
            reverse=reverse,
        )

    def clear_thumbnails(self):
        while self.flow_layout.count():
            item = self.flow_layout.takeAt(0)
            widget = item.widget() if hasattr(item, "widget") else item
            if widget:
                widget.deleteLater()

    def add_empty_text(self, text: str):
        label = CaptionLabel(text, self.scroll_widget)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.flow_layout.addWidget(label)

    def update_page_controls(self, total_pages: int):
        self.page_label.setText(
            self.app.i18n("page_label", current=self.current_page, total=total_pages)
        )
        self.prev_button.setEnabled(self.current_page > 1)
        self.next_button.setEnabled(self.current_page < total_pages)

    def change_page(self, delta: int):
        self.current_page += delta
        self.refresh()

    def show_context_menu(self, path: str, pos: QPoint):
        menu = RoundMenu(parent=self)

        open_action = Action(FIF.PHOTO, self.app.i18n("context_open"))
        open_action.triggered.connect(lambda: self.app.open_path(path))
        folder_action = Action(FIF.FOLDER, self.app.i18n("context_open_dir"))
        folder_action.triggered.connect(lambda: self.app.open_folder(path))
        delete_action = Action(FIF.DELETE, self.app.i18n("context_delete"))
        delete_action.triggered.connect(lambda: self.app.delete_single_image(path))

        menu.addAction(open_action)
        menu.addAction(folder_action)
        menu.addSeparator()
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

        self.time_policy = self.settings.value("time_policy", TIME_POLICY_EARLIEST)
        if self.time_policy not in (TIME_POLICY_EARLIEST, TIME_POLICY_MODIFIED):
            self.time_policy = TIME_POLICY_EARLIEST

        self.delete_mode = self.settings.value("delete_mode", DELETE_MODE_PERMANENT)
        if self.delete_mode not in (DELETE_MODE_PERMANENT, DELETE_MODE_TRASH):
            self.delete_mode = DELETE_MODE_PERMANENT

        self.setup_ui()
        self.update_ui_language()

    def i18n(self, key: str, *args, **kwargs) -> str:
        return I18N_STRINGS[self.lang].get(key, key).format(*args, **kwargs)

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

        header_layout = QHBoxLayout()
        self.title_label = TitleLabel("", self)
        header_layout.addWidget(self.title_label, 1)

        self.settings_button = TransparentToolButton(FIF.SETTING, self)
        self.settings_button.clicked.connect(self.show_settings)
        header_layout.addSpacing(4)
        header_layout.addWidget(self.settings_button)
        self.main_layout.addLayout(header_layout)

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
        self.main_layout.addLayout(path_layout)

        control_layout = QHBoxLayout()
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
        self.start_year_spinbox = SpinBox(self)
        self.start_year_spinbox.setRange(2000, datetime.now().year)
        self.start_year_spinbox.setValue(2000)
        self.start_month_spinbox = SpinBox(self)
        self.start_month_spinbox.setRange(1, 12)
        self.start_month_spinbox.setValue(1)
        self.end_date_label = CaptionLabel("", self)
        self.end_year_spinbox = SpinBox(self)
        self.end_year_spinbox.setRange(2000, datetime.now().year)
        self.end_year_spinbox.setValue(datetime.now().year)
        self.end_month_spinbox = SpinBox(self)
        self.end_month_spinbox.setRange(1, 12)
        self.end_month_spinbox.setValue(datetime.now().month)
        self.delete_button = PrimaryPushButton(FIF.DELETE, "", self)
        self.delete_button.setEnabled(False)
        self.delete_button.clicked.connect(self.start_delete)

        control_layout.addWidget(self.time_policy_label)
        control_layout.addWidget(self.time_policy_combo)
        control_layout.addSpacing(10)
        control_layout.addWidget(self.delete_mode_label)
        control_layout.addWidget(self.delete_mode_segment)
        control_layout.addStretch(1)
        control_layout.addWidget(self.delete_label)
        control_layout.addWidget(self.start_date_label)
        control_layout.addWidget(self.start_year_spinbox)
        control_layout.addWidget(self.start_month_spinbox)
        control_layout.addWidget(self.end_date_label)
        control_layout.addWidget(self.end_year_spinbox)
        control_layout.addWidget(self.end_month_spinbox)
        control_layout.addWidget(self.delete_button)
        self.main_layout.addLayout(control_layout)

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

        left_panel = SimpleCardWidget(self)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(12, 12, 12, 12)
        selection_layout = QHBoxLayout()
        self.select_all_months_button = PushButton(FIF.ACCEPT, "", left_panel)
        self.invert_months_button = PushButton(FIF.SYNC, "", left_panel)
        self.clear_months_button = PushButton(FIF.CLEAR_SELECTION, "", left_panel)
        self.select_all_months_button.clicked.connect(self.select_all_months)
        self.invert_months_button.clicked.connect(self.invert_month_selection)
        self.clear_months_button.clicked.connect(self.clear_month_selection)
        selection_layout.addStretch(1)
        selection_layout.addWidget(self.select_all_months_button)
        selection_layout.addWidget(self.invert_months_button)
        selection_layout.addWidget(self.clear_months_button)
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
        self.title_label.setText(self.i18n("app_title"))
        self.settings_button.setToolTip(self.i18n("settings_btn"))
        self.settings_button.setAccessibleName(self.i18n("settings_btn"))
        self.folder_label.setText(self.i18n("folder_label"))
        self.path_edit.setPlaceholderText(self.i18n("folder_placeholder"))
        self.browse_button.setText(self.i18n("select_folder_btn"))
        self.auto_select_button.setText(self.i18n("auto_select_folder_btn"))
        self.scan_button.setText(
            self.i18n("cancel_scan_btn") if self.is_scanning else self.i18n("scan_files_btn")
        )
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

        self.rebuild_time_policy_combo()
        self.preview_panel.update_language()
        self.update_table_headers()
        self.update_summaries()
        self.update_month_selection_buttons()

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

    def set_folder_path(self, path: str):
        self.root_path = path
        self.path_edit.setText(path)
        self.clear_results()
        self.scan_button.setEnabled(True)
        self.status_label.setText(self.i18n("status_folder_selected", path=path))

    def clear_results(self):
        self.records = []
        self.groups = []
        self.group_map = {}
        self.checked_month_keys = set()
        self.table.setRowCount(0)
        self.preview_panel.set_records([], None, None)
        self.delete_button.setEnabled(False)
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

        self.clear_results()
        self.is_scanning = True
        self.set_busy(True)
        self.scan_button.setText(self.i18n("cancel_scan_btn"))
        self.scan_button.setEnabled(True)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress_percent_label.setText("0%")
        self.status_label.setText(self.i18n("status_scanning"))

        worker = ScanWorker(self.root_path)
        worker.signals.progress.connect(self.update_progress)
        worker.signals.finished.connect(self.finish_scan)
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

    def finish_scan(self, records: list[FileRecord]):
        self.current_worker = None
        self.is_scanning = False
        self.records = records
        self.refresh_groups()
        self.progress_percent_label.setText("100%")
        self.progress.setValue(0)
        self.progress_percent_label.setText("")
        self.set_busy(False)
        self.delete_button.setEnabled(bool(self.records))

        total_size = sum(record.size for record in self.records)
        self.status_label.setText(
            self.i18n(
                "status_scan_complete",
                months=len(self.groups),
                files=len(self.records),
                size=format_size(total_size),
            )
        )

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
            self.table.selectRow(0)
            self.refresh_preview_from_checked_or_selection()
        else:
            self.preview_panel.set_records([], None, None)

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

    def update_summaries(self):
        total_size = sum(record.size for record in self.records)
        self.months_summary.setText(self.i18n("summary_months", count=len(self.groups)))
        self.files_summary.setText(self.i18n("summary_files", count=len(self.records)))
        self.size_summary.setText(self.i18n("summary_size", size=format_size(total_size)))

    def start_delete(self):
        selected_records, scope_text, month_count, month_keys = self.records_for_delete_request()
        if selected_records is None:
            return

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
        self.records = [record for record in self.records if record.path not in deleted]
        self.refresh_groups()

    def set_busy(self, is_busy: bool):
        self.scan_button.setText(
            self.i18n("cancel_scan_btn") if self.is_scanning else self.i18n("scan_files_btn")
        )
        self.scan_button.setEnabled(
            (self.is_scanning and is_busy) or (not is_busy and bool(self.root_path))
        )
        self.delete_button.setEnabled(not is_busy and bool(self.records))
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

    def open_path(self, path: str):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            InfoBar.error(
                self.i18n("error_title"),
                self.i18n("open_failed", error=path),
                duration=2500,
                parent=self,
            )

    def open_folder(self, path: str):
        if sys.platform == "win32":
            try:
                subprocess.Popen(["explorer", "/select,", path])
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
