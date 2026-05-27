import traceback
from threading import Event

from PySide6.QtCore import QObject, QRunnable, Signal, Slot

from lib.core import ScanCanceled, delete_files, scan_files


class ScanWorkerSignals(QObject):
    progress = Signal(int, int)
    finished = Signal(object)
    canceled = Signal()
    error = Signal(str)


class ScanWorker(QRunnable):
    def __init__(self, root_path: str):
        super().__init__()
        self.root_path = root_path
        self.cancel_event = Event()
        self.signals = ScanWorkerSignals()

    def cancel(self):
        self.cancel_event.set()

    @Slot()
    def run(self):
        try:
            records = scan_files(
                self.root_path,
                self.signals.progress.emit,
                self.cancel_event,
            )
            self.signals.finished.emit(records)
        except ScanCanceled:
            self.signals.canceled.emit()
        except Exception:
            self.signals.error.emit(traceback.format_exc())


class DeleteWorkerSignals(QObject):
    progress = Signal(int, int)
    finished = Signal(object)
    error = Signal(str)


class DeleteWorker(QRunnable):
    def __init__(
        self,
        paths: list[str],
        delete_mode: str,
        root_path: str | None = None,
        safety_error_message: str | None = None,
    ):
        super().__init__()
        self.paths = paths
        self.delete_mode = delete_mode
        self.root_path = root_path
        self.safety_error_message = safety_error_message
        self.signals = DeleteWorkerSignals()

    @Slot()
    def run(self):
        try:
            result = delete_files(
                self.paths,
                self.delete_mode,
                self.signals.progress.emit,
                root_path=self.root_path,
                safety_error_message=self.safety_error_message,
            )
            self.signals.finished.emit(result)
        except Exception:
            self.signals.error.emit(traceback.format_exc())
