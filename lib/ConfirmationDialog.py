import os
import random

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QHBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FlowLayout,
    ImageLabel,
    MessageBoxBase,
    ScrollArea,
    StrongBodyLabel,
    SubtitleLabel,
)

from lib.core import DELETE_MODE_PERMANENT, format_size


class ConfirmationDialog(MessageBoxBase):
    def __init__(
        self,
        parent,
        app,
        scope_text: str,
        delete_mode: str,
        total_size: int,
        records,
        month_count: int,
        target_months_text: str = "",
    ):
        super().__init__(parent)
        self.app = app
        self.records = list(records)
        self.delete_mode = delete_mode

        mode_text = app.delete_mode_text(delete_mode)
        title = SubtitleLabel(app.i18n("confirm_delete_title"), self)
        message = BodyLabel(
            app.i18n(
                "confirm_delete_msg",
                scope=scope_text,
                mode=mode_text,
                month_count=month_count,
                count=len(self.records),
                size=format_size(total_size),
            ),
            self,
        )
        message.setWordWrap(True)

        self.viewLayout.addWidget(title)
        self.viewLayout.addWidget(message)

        if target_months_text:
            months_title = CaptionLabel(app.i18n("confirm_delete_months_title"), self)
            months_value = BodyLabel(target_months_text, self)
            months_value.setWordWrap(True)
            months_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.viewLayout.addWidget(months_title)
            self.viewLayout.addWidget(months_value)

        if delete_mode == DELETE_MODE_PERMANENT:
            warning = StrongBodyLabel(app.i18n("confirm_delete_warning"), self)
            warning.setWordWrap(True)
            self.viewLayout.addWidget(warning)

        preview_title = CaptionLabel(app.i18n("confirm_delete_preview"), self)
        self.viewLayout.addWidget(preview_title)

        scroll_area = ScrollArea(self)
        scroll_area.setFixedHeight(260)
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        preview_widget = QWidget(scroll_area)
        flow_layout = FlowLayout(preview_widget, needAni=False, isTight=True)
        flow_layout.setContentsMargins(4, 4, 4, 4)
        flow_layout.setHorizontalSpacing(8)
        flow_layout.setVerticalSpacing(8)

        image_paths = [record.path for record in self.records if record.is_image]
        for path in random.sample(image_paths, min(len(image_paths), 20)):
            thumb = self._create_thumbnail(path)
            if thumb:
                flow_layout.addWidget(thumb)

        if flow_layout.count() == 0:
            flow_layout.addWidget(CaptionLabel(app.i18n("preview_empty"), preview_widget))

        scroll_area.setWidget(preview_widget)
        self.viewLayout.addWidget(scroll_area)

        self.yesButton.setText(app.i18n("confirm_btn"))
        self.cancelButton.setText(app.i18n("cancel_btn"))
        self.widget.setMinimumWidth(560)

    def _create_thumbnail(self, path: str) -> QWidget | None:
        pixmap = QPixmap(path)
        if pixmap.isNull():
            return None

        container = QWidget(self)
        container.setFixedSize(120, 138)
        layout = QHBoxLayout(container)
        layout.setContentsMargins(4, 4, 4, 4)

        label = ImageLabel(container)
        label.setFixedSize(112, 112)
        label.setBorderRadius(6, 6, 6, 6)
        label.setToolTip(os.path.basename(path))
        label.setPixmap(
            pixmap.scaled(
                112,
                112,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        layout.addWidget(label, 0, Qt.AlignmentFlag.AlignCenter)
        return container
