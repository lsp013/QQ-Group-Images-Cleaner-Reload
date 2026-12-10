import ctypes
import os
import shutil
import stat
import sys
import time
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
NOT_AN_IMAGE_ERROR = "Skipped: not a supported image file."


def is_image_path(path: str) -> bool:
    """True when ``path`` looks like a supported image (extension check only).

    A belt for the delete path: the UI only ever shows images, but a stale
    record or a filter bug must never hand a .txt / .sqlite3 to os.remove().
    """

    return path.lower().endswith(IMAGE_EXTENSIONS)


class ScanCanceled(Exception):
    """Raised when a scan is canceled by the UI."""


@dataclass(frozen=True, slots=True)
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


@dataclass(frozen=True, slots=True)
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


@dataclass(frozen=True)
class MoveResult:
    moved_count: int
    error_count: int
    moved_paths: tuple[str, ...]
    errors: tuple[tuple[str, str], ...]
    target_dir: str


NSFW_FOLDER_NAME = "_NSFW"
REVIEW_FOLDER_NAME = "_REVIEW"
# Folders the app itself creates for triaged files; excluded from scans so a
# second scan does not re-flag what the user already looked at.
QUARANTINE_FOLDERS = frozenset({NSFW_FOLDER_NAME, REVIEW_FOLDER_NAME})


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


APP_DATA_DIR_NAME = "QQ-Group-Images-Cleaner"


def app_data_dir() -> Path:
    """Writable per-user folder for the caches (never inside the install dir).

    A PyInstaller onefile build extracts itself to a temporary ``_MEIPASS``
    directory, so writing sqlite caches next to the source would both slow the
    startup down and throw the cache away on every exit.
    """

    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or ""
        path = (
            Path(base) / APP_DATA_DIR_NAME
            if base
            else Path.home() / "AppData" / "Local" / APP_DATA_DIR_NAME
        )
    else:
        path = Path.home() / ".local" / "share" / APP_DATA_DIR_NAME

    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        import tempfile

        fallback = Path(tempfile.gettempdir()) / APP_DATA_DIR_NAME
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback
    return path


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


def default_scan_folder() -> str:
    """First QQ image folder found on this machine, or "" when there is none.

    The app never ships a hard-coded path: the folder is auto-detected from
    ``Documents\\Tencent Files`` and the previous choice is remembered in the
    settings, so a fresh install shows nothing that belongs to someone else.
    """

    accounts = discover_qq_accounts()
    if not accounts:
        return ""
    return str(resolve_qq_group_path(accounts[0]))


def dir_key(path: str) -> str:
    """Normalised key for a directory, used by the scan caches."""

    return os.path.normcase(os.path.normpath(path))


# Four walkers were fastest on the real QQ corpus (193s sequential, 93-96s with
# four, ~107s with eight and sixteen): opening a directory is the cost, so a few
# threads hide the latency, while more only add contention.
SCAN_WALK_THREADS = 4


def default_walk_threads() -> int:
    """Thread count for the directory walk, capped for small machines."""

    cpu = os.cpu_count() or 1
    if cpu <= 2:
        return 1
    return min(SCAN_WALK_THREADS, cpu - 1)


def entry_mtime(entry: os.DirEntry) -> float | None:
    # DirEntry.stat() is served from the enumeration on Windows, so this costs
    # nothing extra -- calling os.stat(path) instead would double the walk
    # (one open per directory on top of the scandir).
    try:
        return entry.stat(follow_symlinks=False).st_mtime
    except OSError:
        return None


def walk_subtree(
    path: str,
    mtime: float | None,
    raise_if_canceled: Callable[[], None],
) -> tuple[list[FileRecord], dict[str, tuple[float, int]]]:
    """Walk one subtree depth-first and return its files plus a dir snapshot.

    The snapshot maps each directory to ``(mtime, file count)`` so a later scan
    can skip directories whose contents did not change.  The function keeps no
    shared state, which lets several subtrees be walked at the same time.
    """

    records: list[FileRecord] = []
    stats: dict[str, tuple[float, int]] = {}
    stack: list[tuple[str, float | None]] = [(path, mtime)]
    while stack:
        current, current_mtime = stack.pop()
        raise_if_canceled()
        files = 0
        try:
            with os.scandir(current) as iterator:
                for entry in iterator:
                    raise_if_canceled()
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            # _NSFW / _REVIEW are our own parking lots; scanning
                            # them again would re-flag files the user already
                            # triaged (and could move them a second time).
                            if entry.name not in QUARANTINE_FOLDERS:
                                stack.append((entry.path, entry_mtime(entry)))
                        elif entry.is_file(follow_symlinks=False):
                            info = entry.stat(follow_symlinks=False)
                            records.append(
                                FileRecord(
                                    path=entry.path,
                                    size=info.st_size,
                                    created_time=info.st_ctime,
                                    modified_time=info.st_mtime,
                                    accessed_time=info.st_atime,
                                )
                            )
                            files += 1
                    except OSError:
                        continue
        except OSError:
            pass

        if current_mtime is None:
            try:
                current_mtime = os.stat(current).st_mtime
            except OSError:
                current_mtime = None
        if current_mtime is not None:
            stats[dir_key(current)] = (current_mtime, files)
    return records, stats


def scan_files(
    root_path: str,
    progress_callback: Callable[[int, int], None] | None = None,
    cancel_token=None,
    dir_stats: dict[str, tuple[float, int]] | None = None,
    workers: int | None = None,
) -> list[FileRecord]:
    """Walk ``root_path`` and return every file below it.

    Subfolders of the root are walked in parallel (``workers``, defaulting to
    :func:`default_walk_threads`), which roughly halves the wall time on a large
    QQ folder.  Progress keeps reporting completed root entries, so the caller's
    ``(done, total)`` contract does not change.
    """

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
    workers = default_walk_threads() if workers is None else max(1, int(workers))

    # A root file is one entry and is already done; a quarantine folder is one
    # entry that is deliberately skipped, so both move the progress counter.
    records: list[FileRecord] = []
    tasks: list[tuple[str, float | None]] = []
    settled = 0
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=False):
                if entry.name in QUARANTINE_FOLDERS:
                    settled += 1
                else:
                    tasks.append((entry.path, entry_mtime(entry)))
            elif entry.is_file(follow_symlinks=False):
                info = entry.stat(follow_symlinks=False)
                records.append(
                    FileRecord(
                        path=entry.path,
                        size=info.st_size,
                        created_time=info.st_ctime,
                        modified_time=info.st_mtime,
                        accessed_time=info.st_atime,
                    )
                )
                settled += 1
        except OSError:
            settled += 1

    root_files = len(records)
    stats: dict[str, tuple[float, int]] = {}

    if workers <= 1 or len(tasks) <= 1:
        done = settled
        for path, mtime in tasks:
            raise_if_canceled()
            sub_records, sub_stats = walk_subtree(path, mtime, raise_if_canceled)
            records.extend(sub_records)
            stats.update(sub_stats)
            done += 1
            if progress_callback:
                progress_callback(min(done, total), total)
    else:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        # Results are collected by submission slot and merged afterwards, so the
        # record order stays identical to a single-threaded walk.
        ordered: dict[int, tuple[list[FileRecord], dict[str, tuple[float, int]]]] = {}
        done = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(walk_subtree, path, mtime, raise_if_canceled): index
                for index, (path, mtime) in enumerate(tasks)
            }
            try:
                for future in as_completed(futures):
                    ordered[futures[future]] = future.result()
                    done += 1
                    if progress_callback:
                        progress_callback(min(settled + done, total), total)
                    raise_if_canceled()
            finally:
                for future in futures:
                    future.cancel()
        for index in range(len(tasks)):
            sub_records, sub_stats = ordered[index]
            records.extend(sub_records)
            stats.update(sub_stats)

    if dir_stats is not None:
        dir_stats.update(stats)
        try:
            dir_stats[dir_key(str(root))] = (os.stat(root).st_mtime, root_files)
        except OSError:
            pass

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


def _make_writable(path: str) -> None:
    """Clear the read-only attribute so that the file can be removed.

    os.remove() raises PermissionError [WinError 5] on a read-only file, which
    is by far the most common reason a delete "fails" with access denied.
    """

    try:
        mode = os.stat(path).st_mode
    except OSError:
        return

    if mode & stat.S_IWRITE:
        return

    try:
        os.chmod(path, mode | stat.S_IWRITE)
    except OSError:
        pass


def _remove_once(path: str, delete_mode: str, trash_func: Callable[[str], None] | None) -> None:
    if delete_mode == DELETE_MODE_TRASH and trash_func is not None:
        trash_func(path)
    else:
        os.remove(path)


def describe_delete_error(exc: BaseException) -> str:
    """Return a human readable reason for a failed delete."""

    message = str(exc)
    winerror = getattr(exc, "winerror", None)

    if isinstance(exc, PermissionError):
        if winerror == 5:
            return (
                f"{message} "
                "（文件可能为只读、被 QQ 或杀毒软件占用，"
                "或当前程序没有该目录的写权限）"
            )
        if winerror == 32:
            return f"{message} （文件正被其他程序使用，请关闭占用它的程序后重试）"

    return message


DELETE_LOG_PATH = Path(__file__).resolve().parent.parent / "delete.log"

_GENERIC_WRITE = 0x40000000
_DELETE_ACCESS = 0x00010000
_FILE_SHARE_ALL = 0x00000007
_OPEN_EXISTING = 3
_INVALID_HANDLE = ctypes.c_void_p(-1).value


def _probe_open_access(path: str, access: int, share: int) -> str:
    """Best-effort: can this process open the file with the given access?"""

    if sys.platform != "win32":
        return "n/a"

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.CreateFileW(
            path, access, share, None, _OPEN_EXISTING, 0x80, None
        )
        if not handle or handle == _INVALID_HANDLE:
            return f"denied({ctypes.get_last_error()})"
        kernel32.CloseHandle(handle)
        return "ok"
    except Exception as exc:  # pragma: no cover - diagnostics only
        return f"probe-error({exc})"


INTEGRITY_NAMES = {
    0: "Untrusted",
    4096: "Low",
    8192: "Medium",
    12288: "High",
    16384: "System",
}


def current_integrity_level() -> tuple[int | None, str]:
    """Return (rid, name) for the integrity level of THIS process.

    A Low-integrity process cannot delete a Medium-integrity user's files: the
    OS fails the delete with WinError 5 even though the ACL grants Modify.
    """

    if sys.platform != "win32":
        return None, "n/a"

    try:
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        token_query = 0x0008
        token_integrity_level = 25

        advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        advapi32.GetSidSubAuthorityCount.argtypes = [wintypes.LPVOID]
        advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        advapi32.GetSidSubAuthority.argtypes = [wintypes.LPVOID, wintypes.DWORD]
        advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)

        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(
            kernel32.GetCurrentProcess(), token_query, ctypes.byref(token)
        ):
            return None, f"open-token-failed({ctypes.get_last_error()})"

        try:
            size = wintypes.DWORD(0)
            advapi32.GetTokenInformation(
                token, token_integrity_level, None, 0, ctypes.byref(size)
            )
            if not size.value:
                return None, "size-unknown"
            buffer = ctypes.create_string_buffer(size.value)
            if not advapi32.GetTokenInformation(
                token,
                token_integrity_level,
                ctypes.cast(buffer, wintypes.LPVOID),
                size,
                ctypes.byref(size),
            ):
                return None, f"query-failed({ctypes.get_last_error()})"

            sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
            count = advapi32.GetSidSubAuthorityCount(ctypes.c_void_p(sid))[0]
            rid = int(advapi32.GetSidSubAuthority(ctypes.c_void_p(sid), count - 1)[0])
        finally:
            kernel32.CloseHandle(token)
    except Exception as exc:  # pragma: no cover
        return None, f"error({exc})"

    return rid, INTEGRITY_NAMES.get(rid, f"level-{rid}")


def _process_context() -> str:
    """Describe who is deleting: user + Windows integrity level."""

    rid, name = current_integrity_level()
    return (
        f"user={os.environ.get('USERNAME')} "
        f"il={name}(S-1-16-{rid if rid is not None else '?'})"
    )


def _log_delete_failure(path: str, exc: BaseException) -> None:
    """Append a diagnostic record so a failed delete can be explained later."""

    try:
        if os.path.exists(path):
            try:
                info = os.stat(path)
                mode = oct(info.st_mode)
                attributes = getattr(info, "st_file_attributes", 0)
            except OSError as stat_exc:
                mode, attributes = f"stat-error({stat_exc})", 0
            exists = "yes"
        else:
            mode, attributes, exists = "-", 0, "no"

        parent = os.path.dirname(path)
        parent_writable = "unknown"
        probe = os.path.join(parent, f".dsh_del_probe_{os.getpid()}.tmp")
        try:
            with open(probe, "wb") as handle:
                handle.write(b"x")
            os.remove(probe)
            parent_writable = "yes"
        except OSError as probe_exc:
            parent_writable = f"no({getattr(probe_exc, 'winerror', probe_exc)})"

        block = [
            "=" * 70,
            f"time      : {datetime.now().isoformat(timespec='seconds')}",
            f"process   : {_process_context()}",
            f"path      : {path}",
            f"exists    : {exists}",
            f"st_mode   : {mode}",
            f"attrs     : 0x{attributes:x}" if isinstance(attributes, int) else f"attrs: {attributes}",
            f"parent    : {parent} writable={parent_writable}",
            f"errno     : {getattr(exc, 'errno', None)}",
            f"winerror  : {getattr(exc, 'winerror', None)}",
            f"exception : {type(exc).__name__}: {exc}",
            f"open(DELETE,share=all)  : {_probe_open_access(path, _DELETE_ACCESS, _FILE_SHARE_ALL)}",
            f"open(DELETE,share=0)    : {_probe_open_access(path, _DELETE_ACCESS, 0)}",
            f"open(WRITE,share=all)   : {_probe_open_access(path, _GENERIC_WRITE, _FILE_SHARE_ALL)}",
            "",
        ]
        with open(DELETE_LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write("\n".join(block) + "\n")
    except Exception:  # pragma: no cover - never break deletion for logging
        pass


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

    # One progress signal per file floods the GUI event queue: deleting a few
    # thousand images queued thousands of repaints and froze the window for
    # seconds.  Ten ticks a second is plenty for a progress bar, plus a final
    # tick so the count always lands exactly on the total.
    min_interval = 0.1
    last_emit = 0.0

    for index, path in enumerate(path_list, start=1):
        try:
            if not is_path_inside_root(path, root_path):
                errors.append((path, safety_error))
            elif not is_image_path(path):
                # Second line of defence: a wrongly deferred record (or a
                # filter bug) must not be able to delete a document.
                errors.append((path, NOT_AN_IMAGE_ERROR))
            else:
                _make_writable(path)
                try:
                    _remove_once(path, delete_mode, trash_func)
                except PermissionError:
                    # Antivirus / thumbnail cache may still hold the handle for
                    # a moment; force the attribute off, wait, then retry once.
                    _make_writable(path)
                    time.sleep(0.2)
                    _remove_once(path, delete_mode, trash_func)

                deleted_paths.append(path)
        except Exception as exc:
            _log_delete_failure(path, exc)
            errors.append((path, describe_delete_error(exc)))

        if progress_callback:
            now = time.monotonic()
            if index == total or now - last_emit >= min_interval:
                last_emit = now
                progress_callback(index, total)

    return DeleteResult(
        deleted_count=len(deleted_paths),
        error_count=len(errors),
        deleted_paths=tuple(deleted_paths),
        errors=tuple(errors),
    )


def _unique_target(target: Path) -> Path:
    """Return a path in the same folder that does not exist yet."""

    if not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    for index in range(1, 10000):
        candidate = target.with_name(f"{stem} ({index}){suffix}")
        if not candidate.exists():
            return candidate
    raise OSError(f"cannot find a free file name for {target}")


def _transfer_files(
    paths: Iterable[str],
    target_dir: str | Path,
    progress_callback: Callable[[int, int], None] | None = None,
    root_path: str | None = None,
    safety_error_message: str | None = None,
    copy: bool = False,
) -> MoveResult:
    """Shared body of move / copy: ``copy=False`` moves, ``copy=True`` copies."""

    path_list = list(paths)
    total = max(len(path_list), 1)
    folder = Path(target_dir)
    done: list[str] = []
    errors: list[tuple[str, str]] = []
    safety_error = safety_error_message or DEFAULT_DELETE_OUTSIDE_ROOT_ERROR

    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return MoveResult(
            0,
            len(path_list),
            (),
            tuple((path, str(exc)) for path in path_list),
            str(folder),
        )

    for index, path in enumerate(path_list, start=1):
        try:
            if not is_path_inside_root(path, root_path):
                errors.append((path, safety_error))
                continue

            source = Path(path)
            target = _unique_target(folder / source.name)
            if copy:
                shutil.copy2(str(source), str(target))
            else:
                _make_writable(path)
                try:
                    os.replace(source, target)
                except OSError:
                    # Different volume / share violation: copy then delete.
                    shutil.move(str(source), str(target))
            done.append(str(source))
        except Exception as exc:
            errors.append((path, describe_delete_error(exc)))

        if progress_callback:
            progress_callback(index, total)

    return MoveResult(
        moved_count=len(done),
        error_count=len(errors),
        moved_paths=tuple(done),
        errors=tuple(errors),
        target_dir=str(folder),
    )


def copy_files_to_folder(
    paths: Iterable[str],
    target_dir: str | Path,
    progress_callback: Callable[[int, int], None] | None = None,
    root_path: str | None = None,
    safety_error_message: str | None = None,
) -> MoveResult:
    """Copy files into ``target_dir``; the originals stay where they are."""

    return _transfer_files(
        paths,
        target_dir,
        progress_callback,
        root_path,
        safety_error_message,
        copy=True,
    )


def move_files_to_folder(
    paths: Iterable[str],
    target_dir: str | Path,
    progress_callback: Callable[[int, int], None] | None = None,
    root_path: str | None = None,
    safety_error_message: str | None = None,
) -> MoveResult:
    """Move files into ``target_dir`` (created if needed).

    Moving is reversible, so it is the safe default for content filtering:
    nothing is destroyed until the user looks at the folder themselves.

    ``MoveResult.moved_paths`` holds the **source** paths (the ones that no
    longer exist), matching ``DeleteResult.deleted_paths`` so callers can drop
    them from their lists; derive the destination from ``target_dir``.
    For copies the source still exists, so callers must not drop anything.
    """

    return _transfer_files(
        paths,
        target_dir,
        progress_callback,
        root_path,
        safety_error_message,
        copy=False,
    )


def format_size(size: int) -> str:
    units = ("B", "KB", "MB", "GB", "TB")
    value = float(size)

    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
