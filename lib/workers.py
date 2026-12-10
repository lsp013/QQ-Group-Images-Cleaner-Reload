import time
import traceback
from threading import Event

from PySide6.QtCore import QObject, QRunnable, Signal, Slot

from lib.core import (
    ScanCanceled,
    copy_files_to_folder,
    delete_files,
    move_files_to_folder,
    scan_files,
)
from lib.nsfw import NsfwEngine, default_threads


class ScanWorkerSignals(QObject):
    progress = Signal(int, int)
    finished = Signal(object)
    canceled = Signal()
    error = Signal(str)
    timing = Signal(object, float)


class ScanWorker(QRunnable):
    def __init__(
        self,
        root_path: str,
        cache_path: str | None = None,
        incremental: bool = True,
    ):
        super().__init__()
        self.root_path = root_path
        self.cache_path = cache_path
        self.incremental = incremental
        self.cancel_event = Event()
        self.signals = ScanWorkerSignals()
        # Filled in by run() so the UI can say what the walk actually did.
        self.incremental_used = False
        self.used_cached_data = False
        self.summary = ""
        self.elapsed = 0.0
        self.phase_times: dict[str, float] = {}
        self.cache_write_error = ""
        self.reused_dirs = 0
        self.scanned_dirs = 0

    def cancel(self):
        self.cancel_event.set()

    @Slot()
    def run(self):
        started = time.perf_counter()
        try:
            records = self._scan()
            self.phase_times["scan_and_load"] = time.perf_counter() - started
            persist_started = time.perf_counter()
            self._persist(records)
            self.phase_times["persist"] = time.perf_counter() - persist_started
            self.elapsed = time.perf_counter() - started
            self.signals.timing.emit(dict(self.phase_times), self.elapsed)
            self.signals.finished.emit(records)
        except ScanCanceled:
            self.signals.canceled.emit()
        except Exception:
            self.signals.error.emit(traceback.format_exc())

    def _scan(self) -> list:
        if not (self.incremental and self.cache_path):
            return self._full_scan()

        from lib.incscan import DirSnapshot, IncrementalScan
        from lib.scan_cache import ScanCache

        phase_started = time.perf_counter()
        cache = ScanCache(self.cache_path)
        try:
            cached = cache.load(self.root_path)
        finally:
            cache.close()
        self.phase_times["file_cache_load"] = time.perf_counter() - phase_started

        phase_started = time.perf_counter()
        snapshot = DirSnapshot(self.cache_path)
        try:
            known = snapshot.load(self.root_path)
        finally:
            snapshot.close()
        self.phase_times["directory_snapshot_load"] = time.perf_counter() - phase_started

        if not cached or not known:
            return self._full_scan()

        phase_started = time.perf_counter()

        scanner = IncrementalScan(
            self.root_path,
            cached,
            known,
            self.signals.progress.emit,
            self.cancel_event,
        )
        records = scanner.run()
        self.phase_times["incremental_walk"] = time.perf_counter() - phase_started
        self.incremental_used = True
        self.used_cached_data = bool(scanner.reused_files)
        self.reused_dirs = scanner.reused_dirs
        self.scanned_dirs = scanner.scanned_dirs
        self.summary = scanner.summary()
        self.dir_stats = scanner.stats
        return records

    def _full_scan(self) -> list:
        stats: dict = {}
        started = time.perf_counter()
        records = scan_files(
            self.root_path,
            self.signals.progress.emit,
            self.cancel_event,
            dir_stats=stats,
        )
        self.phase_times["full_walk"] = time.perf_counter() - started
        self.dir_stats = stats
        self.summary = f"full scan: {len(stats)} directories"
        return records

    def _persist(self, records: list) -> None:
        if not self.cache_path:
            return
        try:
            from lib.incscan import DirSnapshot, collect_dir_stats
            from lib.scan_cache import ScanCache

            phase_started = time.perf_counter()
            cache = ScanCache(self.cache_path)
            try:
                cache.save(self.root_path, records)
            finally:
                cache.close()
            self.phase_times["file_cache_save"] = time.perf_counter() - phase_started

            phase_started = time.perf_counter()
            stats = getattr(self, "dir_stats", None)
            if stats is None:
                stats = collect_dir_stats(records)
            snapshot = DirSnapshot(self.cache_path)
            try:
                snapshot.save(stats, self.root_path)
            finally:
                snapshot.close()
            self.phase_times["directory_snapshot_save"] = time.perf_counter() - phase_started
        except Exception as exc:
            # A broken cache must never lose a successful scan.
            self.cache_write_error = f"{type(exc).__name__}: {exc}"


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


class NsfwWorkerSignals(QObject):
    progress = Signal(int, int)
    finished = Signal(object)  # list[Judgement]
    canceled = Signal()
    error = Signal(str)


class NsfwWorker(QRunnable):
    """Run NSFW detection over a batch of paths on a background thread pool."""

    def __init__(
        self,
        paths: list[str],
        policy=None,
        threads: int | None = None,
        model_dir=None,
        cache_path=None,
    ):
        super().__init__()
        from lib.nsfw import make_policy

        self.paths = list(paths)
        self.policy = policy if policy is not None else make_policy()
        self.threads = threads or default_threads()
        self.model_dir = model_dir
        self.cache_path = cache_path
        self.cancel_event = Event()
        self.engine: NsfwEngine | None = None
        self.detections: list = []
        self.signals = NsfwWorkerSignals()

    def cancel(self):
        self.cancel_event.set()

    @Slot()
    def run(self):
        try:
            kwargs = {}
            if self.model_dir is not None:
                kwargs["model_dir"] = self.model_dir
            if self.cache_path is not None:
                from lib.nsfw import ScoreCache

                kwargs["cache"] = ScoreCache(self.cache_path)

            engine = NsfwEngine(
                model=self.policy.model,
                threads=self.threads,
                nsfw_threshold=self.policy.nsfw_threshold,
                review_threshold=self.policy.review_threshold,
                **kwargs,
            )
            self.engine = engine
            engine._ensure_sessions()

            def on_progress(current: int, total: int) -> None:
                self.signals.progress.emit(current, total)

            judgements = engine.detect_many(
                self.paths,
                on_progress,
                self.cancel_event,
            )
            # Keep the raw scores so the dialog can re-judge without inference.
            self.detections = [item.detection for item in judgements]

            if self.cancel_event.is_set():
                self.signals.canceled.emit()
            else:
                self.signals.finished.emit(judgements)
        except Exception:
            self.signals.error.emit(traceback.format_exc())


class ScreenshotWorkerSignals(QObject):
    progress = Signal(int, int)
    finished = Signal(object)  # list[ScreenHit]
    canceled = Signal()
    error = Signal(str)


class ScreenshotWorker(QRunnable):
    """Score a batch of paths for "this looks like a screen capture"."""

    def __init__(
        self,
        paths: list[str],
        policy=None,
        threads: int | None = None,
        cache_path=None,
    ):
        super().__init__()
        from lib import screenshots

        self.paths = list(paths)
        self.policy = policy if policy is not None else screenshots.Policy()
        self.threads = threads
        self.cache_path = cache_path
        self.cancel_event = Event()
        self.signals = ScreenshotWorkerSignals()

    def cancel(self):
        self.cancel_event.set()

    @Slot()
    def run(self):
        from lib import screenshots

        cache = None
        try:
            if self.cache_path is not None:
                cache = screenshots.ScreenshotCache(self.cache_path)
            hits = screenshots.scan_paths(
                self.paths,
                cache=cache,
                threads=self.threads,
                progress=self.signals.progress.emit,
                cancel=self.cancel_event,
            )
            if self.cancel_event.is_set():
                self.signals.canceled.emit()
            else:
                self.signals.finished.emit(hits)
        except Exception:
            self.signals.error.emit(traceback.format_exc())
        finally:
            if cache is not None:
                cache.close()


class CategoryWorkerSignals(QObject):
    progress = Signal(int, int)
    finished = Signal(object)  # list[CategoryHit]
    canceled = Signal()
    error = Signal(str)


class CategoryWorker(QRunnable):
    """Sort a batch of paths into one model-free category (long / gif / text)."""

    def __init__(
        self,
        paths: list[str],
        category: str,
        policy=None,
        threads: int | None = None,
        cache_path=None,
    ):
        super().__init__()
        from lib import categories

        self.paths = list(paths)
        self.category = category
        self.policy = policy if policy is not None else categories.Policy()
        self.threads = threads
        self.cache_path = cache_path
        self.cancel_event = Event()
        self.signals = CategoryWorkerSignals()

    def cancel(self):
        self.cancel_event.set()

    @Slot()
    def run(self):
        from lib import categories

        cache = None
        try:
            if self.cache_path is not None:
                cache = categories.CategoryCache(self.cache_path)
            hits = categories.scan_paths(
                self.paths,
                self.category,
                cache=cache,
                threads=self.threads,
                progress=self.signals.progress.emit,
                cancel=self.cancel_event,
            )
            if self.cancel_event.is_set():
                self.signals.canceled.emit()
            else:
                self.signals.finished.emit(hits)
        except Exception:
            self.signals.error.emit(traceback.format_exc())
        finally:
            if cache is not None:
                cache.close()


class MoveWorkerSignals(QObject):
    progress = Signal(int, int)
    finished = Signal(object)
    error = Signal(str)


class MoveWorker(QRunnable):
    def __init__(
        self,
        paths: list[str],
        target_dir: str,
        root_path: str | None = None,
        safety_error_message: str | None = None,
        copy: bool = False,
    ):
        super().__init__()
        self.paths = list(paths)
        self.target_dir = target_dir
        self.root_path = root_path
        self.safety_error_message = safety_error_message
        self.copy = copy
        self.signals = MoveWorkerSignals()

    @Slot()
    def run(self):
        try:
            transfer = copy_files_to_folder if self.copy else move_files_to_folder
            result = transfer(
                self.paths,
                self.target_dir,
                self.signals.progress.emit,
                root_path=self.root_path,
                safety_error_message=self.safety_error_message,
            )
            self.signals.finished.emit(result)
        except Exception:
            self.signals.error.emit(traceback.format_exc())
