import ctypes
import os
import sys
from collections import defaultdict
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable


TIME_POLICY_EARLIEST = "earliest"
TIME_POLICY_MODIFIED = "modified"

DELETE_MODE_PERMANENT = "permanent"
DELETE_MODE_TRASH = "trash"

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp")
DEFAULT_DELETE_OUTSIDE_ROOT_ERROR = (
    "Blocked deleting a file outside the current scan folder."
)


class ScanCanceled(Exception):
    """Raised when a scan is canceled by the UI."""


@dataclass(frozen=True)
class FileRecord:
    path: str
    size: int
    created_time: float
    modified_time: float
    accessed_time: float

    def timestamp(self, policy: str) -> float:
        if policy == TIME_POLICY_MODIFIED:
            return self.modified_time
        return min(self.created_time, self.modified_time, self.accessed_time)

    @property
    def is_image(self) -> bool:
        return self.path.lower().endswith(IMAGE_EXTENSIONS)


@dataclass(frozen=True)
class MonthGroup:
    year: int
    month: int
    size: int
    records: tuple[FileRecord, ...]

    @property
    def count(self) -> int:
        return len(self.records)

    @property
    def paths(self) -> list[str]:
        return [record.path for record in self.records]


@dataclass(frozen=True)
class DeleteResult:
    deleted_count: int
    error_count: int
    deleted_paths: tuple[str, ...]
    errors: tuple[tuple[str, str], ...]


def get_documents_path() -> str:
    """Return the current user's Documents folder."""
    if sys.platform == "win32":
        csidl_personal = 5
        shgfp_type_current = 0
        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        ctypes.windll.shell32.SHGetFolderPathW(
            None, csidl_personal, None, shgfp_type_current, buf
        )
        return buf.value

    return str(Path.home() / "Documents")


def resolve_qq_group_path(qq_number: str) -> Path:
    return Path(get_documents_path()) / "Tencent Files" / qq_number / "Image" / "Group2"


def discover_qq_accounts() -> list[str]:
    tencent_files_path = Path(get_documents_path()) / "Tencent Files"
    if not tencent_files_path.is_dir():
        return []

    accounts: list[str] = []
    try:
        for entry in tencent_files_path.iterdir():
            if not entry.is_dir() or not entry.name.isdigit():
                continue
            if (entry / "Image" / "Group2").is_dir():
                accounts.append(entry.name)
    except OSError:
        return []

    return sorted(accounts, key=lambda value: (len(value), value))


def scan_files(
    root_path: str,
    progress_callback: Callable[[int, int], None] | None = None,
    cancel_token=None,
) -> list[FileRecord]:
    def raise_if_canceled() -> None:
        if cancel_token is None:
            return
        if callable(cancel_token) and cancel_token():
            raise ScanCanceled()
        if hasattr(cancel_token, "is_set") and cancel_token.is_set():
            raise ScanCanceled()

    raise_if_canceled()
    root = Path(root_path)
    entries = list(os.scandir(root))
    total = max(len(entries), 1)
    records: list[FileRecord] = []

    def process_file(entry: os.DirEntry) -> None:
        raise_if_canceled()
        try:
            stat = entry.stat(follow_symlinks=False)
        except OSError:
            return

        records.append(
            FileRecord(
                path=entry.path,
                size=stat.st_size,
                created_time=stat.st_ctime,
                modified_time=stat.st_mtime,
                accessed_time=stat.st_atime,
            )
        )

    def recursive_scan(path: str) -> None:
        raise_if_canceled()
        try:
            with os.scandir(path) as iterator:
                for entry in iterator:
                    raise_if_canceled()
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            recursive_scan(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            process_file(entry)
                    except OSError:
                        continue
        except OSError:
            return

    for index, entry in enumerate(entries, start=1):
        raise_if_canceled()
        try:
            if entry.is_dir(follow_symlinks=False):
                recursive_scan(entry.path)
            elif entry.is_file(follow_symlinks=False):
                process_file(entry)
        except OSError:
            pass

        if progress_callback:
            progress_callback(index, total)

    return records


def aggregate_records(records: Iterable[FileRecord], time_policy: str) -> list[MonthGroup]:
    grouped: dict[tuple[int, int], list[FileRecord]] = defaultdict(list)

    for record in records:
        dt = datetime.fromtimestamp(record.timestamp(time_policy))
        grouped[(dt.year, dt.month)].append(record)

    groups = [
        MonthGroup(
            year=year,
            month=month,
            size=sum(record.size for record in group_records),
            records=tuple(group_records),
        )
        for (year, month), group_records in grouped.items()
    ]
    return sorted(groups, key=lambda group: (group.year, group.month), reverse=True)


def records_for_cutoff(
    groups: Iterable[MonthGroup],
    target_year: int,
    target_month: int,
) -> list[FileRecord]:
    selected: list[FileRecord] = []

    for group in groups:
        if group.year < target_year or (
            group.year == target_year and group.month <= target_month
        ):
            selected.extend(group.records)

    return selected


def records_for_range(
    groups: Iterable[MonthGroup],
    start_year: int,
    start_month: int,
    end_year: int,
    end_month: int,
) -> list[FileRecord]:
    start_key = (start_year, start_month)
    end_key = (end_year, end_month)
    selected: list[FileRecord] = []

    for group in groups:
        group_key = (group.year, group.month)
        if start_key <= group_key <= end_key:
            selected.extend(group.records)

    return selected


def records_for_month_keys(
    groups: Iterable[MonthGroup],
    month_keys: Iterable[tuple[int, int]],
) -> list[FileRecord]:
    key_set = set(month_keys)
    selected: list[FileRecord] = []

    for group in groups:
        if (group.year, group.month) in key_set:
            selected.extend(group.records)

    return selected


def is_path_inside_root(path: str, root_path: str | None) -> bool:
    if not root_path:
        return True

    try:
        target = Path(path).resolve(strict=False)
        root = Path(root_path).resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return False

    return target != root and target.is_relative_to(root)


def delete_files(
    paths: Iterable[str],
    delete_mode: str,
    progress_callback: Callable[[int, int], None] | None = None,
    root_path: str | None = None,
    safety_error_message: str | None = None,
) -> DeleteResult:
    path_list = list(paths)
    total = max(len(path_list), 1)
    deleted_paths: list[str] = []
    errors: list[tuple[str, str]] = []
    safety_error = safety_error_message or DEFAULT_DELETE_OUTSIDE_ROOT_ERROR

    trash_func = None
    if delete_mode == DELETE_MODE_TRASH:
        from send2trash import send2trash

        trash_func = send2trash

    for index, path in enumerate(path_list, start=1):
        try:
            if not is_path_inside_root(path, root_path):
                errors.append((path, safety_error))
                continue

            if delete_mode == DELETE_MODE_TRASH and trash_func:
                trash_func(path)
            else:
                os.remove(path)
            deleted_paths.append(path)
        except Exception as exc:
            errors.append((path, str(exc)))

        if progress_callback:
            progress_callback(index, total)

    return DeleteResult(
        deleted_count=len(deleted_paths),
        error_count=len(errors),
        deleted_paths=tuple(deleted_paths),
        errors=tuple(errors),
    )


def format_size(size: int) -> str:
    units = ("B", "KB", "MB", "GB", "TB")
    value = float(size)

    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
