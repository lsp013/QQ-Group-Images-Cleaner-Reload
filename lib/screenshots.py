"""Heuristic "this is a screen capture" detector.

There is no reliable pretrained model for this, so the decision is built from
signals that are cheap to compute and easy to explain:

* exact screen resolution (1280x720, 1080x2400, ...)
* large uniform bands  -> UI panels, title bars, chat bubbles
* a lot of pure white  -> documents, web pages, message lists
* letterbox bars       -> game captures / video frames

Cost is one downscaled decode, roughly 20-30 ms per image on this machine.
Results are cached by (path, size, mtime) so tuning the threshold never costs
another pass over the folder.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from lib.cache_budget import BUDGET_MB, maintain
from lib.core import app_data_dir

# numpy + Pillow take about a second to import and are only needed once a scan
# actually decodes an image, so they are loaded on first use instead of at
# startup.  Every entry point below calls _deps() before touching them.
np = None  # type: ignore[assignment]
Image = None  # type: ignore[assignment]


def _deps():
    global np, Image
    if np is None:
        import numpy as _np
        from PIL import Image as _pil_image

        np, Image = _np, _pil_image
    return np, Image

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_PATH = app_data_dir() / "screenshot_cache.sqlite3"

# Working resolution for the statistics. 256 keeps the cost dominated by the
# decode, not by numpy.
SAMPLE = 256

# Signals are combined with these weights; they sum to 1.0 so the score is a
# 0..1 "how capture-like does this look" value.
W_SCREEN = 0.40
W_FLAT = 0.30
W_WHITE = 0.18
W_BAR = 0.08
W_PALETTE = 0.04

DEFAULT_THRESHOLD = 0.55
THRESHOLD_MIN = 0.20
THRESHOLD_MAX = 0.95

SETTINGS_THRESHOLD = "screenshot_threshold"

# Common desktop, laptop, phone and tablet resolutions.  Aspect ratio matters
# more than the exact pixel count for game captures, but an exact hit is the
# strongest single signal we have.
SCREEN_SIZES = frozenset(
    {
        # 16:9 desktop
        (1280, 720), (1366, 768), (1600, 900), (1920, 1080), (2560, 1440),
        (3840, 2160), (2736, 1536), (3200, 1800), (5120, 2880),
        # 16:10 desktop
        (1280, 800), (1440, 900), (1680, 1050), (1920, 1200), (2560, 1600),
        (2880, 1800), (3840, 2400),
        # 4:3 / 5:4 legacy
        (1024, 768), (1152, 864), (1280, 960), (1280, 1024), (1600, 1200),
        (2048, 1536),
        # ultrawide
        (2560, 1080), (3440, 1440), (3840, 1080), (5120, 1440),
        # phones
        (720, 1280), (720, 1600), (750, 1334), (828, 1792), (1080, 1920),
        (1080, 2160), (1080, 2340), (1080, 2400), (1080, 2520), (1125, 2436),
        (1170, 2532), (1176, 2400), (1242, 2688), (1260, 2800), (1284, 2778),
        (1290, 2796), (1440, 2560), (1440, 3040), (1440, 3120), (1440, 3200),
        (2160, 3840),
        # tablets
        (1620, 2160), (1668, 2388), (2048, 2732), (2256, 1504), (2732, 2048),
    }
)


@dataclass(frozen=True)
class ScreenSignals:
    path: str
    width: int
    height: int
    screen_hit: bool
    flat: float
    white: float
    bar: float
    ncolors: int
    error: str = ""

    @property
    def score(self) -> float:
        if self.error:
            return 0.0
        return round(
            W_SCREEN * (1.0 if self.screen_hit else 0.0)
            + W_FLAT * _clamp((self.flat - 0.05) / 0.45)
            + W_WHITE * _clamp((self.white - 0.02) / 0.45)
            + W_BAR * _clamp(self.bar / 0.04)
            + W_PALETTE * _clamp((1200 - self.ncolors) / 900.0),
            4,
        )

    def reasons(self) -> list[str]:
        """Ordered signal keys that actually fired, for the UI to explain."""

        out = []
        if self.screen_hit:
            out.append("screen")
        if self.flat >= 0.25:
            out.append("flat")
        if self.white >= 0.25:
            out.append("white")
        if self.bar >= 0.02:
            out.append("bar")
        if self.ncolors <= 500:
            out.append("palette")
        return out


@dataclass
class ScreenHit:
    path: str
    score: float
    signals: ScreenSignals | None = None
    error: str = ""


def _clamp(value: float) -> float:
    if value != value:  # NaN
        return 0.0
    return 0.0 if value < 0.0 else (1.0 if value > 1.0 else value)


def _flat_ratio(gray: np.ndarray) -> tuple[float, float]:
    """Return (flat band ratio, letterbox ratio) for a HxW luminance array."""

    height, width = gray.shape[:2]
    if height < 8 or width < 8:
        return 0.0, 0.0
    _deps()
    dx = np.abs(np.diff(gray, axis=1)).mean(axis=0)  # per column
    dy = np.abs(np.diff(gray, axis=0)).mean(axis=1)  # per row
    flat_rows = int((dy <= 0.8).sum())
    flat_cols = int((dx <= 0.8).sum())
    flat = (flat_rows + flat_cols) / float(height + width)

    # Letterbox: leading rows that are dark *and* uniform.
    row_mean = gray.mean(axis=1)
    row_std = gray.std(axis=1)
    bar = 0
    for i in range(height):
        if row_mean[i] < 40.0 and row_std[i] <= 2.0:
            bar += 1
        else:
            break
    for i in range(height - 1, -1, -1):
        if row_mean[i] < 40.0 and row_std[i] <= 2.0:
            bar += 1
        else:
            break
    return flat, min(bar, height) / float(height)


def analyse(path: str) -> ScreenSignals:
    """Compute the cheap signals for one image file."""

    _deps()
    try:
        with Image.open(path) as im:
            width, height = im.size
            # White coverage must be measured at full resolution: downscaling a
            # page of thin dark text averages it into grey and the fraction of
            # true-white pixels collapses.  A histogram is a C loop over the
            # decoded buffer, so this stays cheap.
            try:
                luminance = im.convert("L")
                hist = luminance.histogram()
                total = float(sum(hist)) or 1.0
                white = sum(hist[240:]) / total
            except Exception:
                white = 0.0
            if max(im.size) > SAMPLE:
                im.draft("RGB", (SAMPLE, SAMPLE))
            rgb = im.convert("RGB")
            if max(rgb.size) > SAMPLE:
                rgb = rgb.resize((SAMPLE, SAMPLE), Image.BILINEAR)
    except Exception as exc:  # unreadable / truncated
        return ScreenSignals(
            path=path, width=0, height=0, screen_hit=False,
            flat=0.0, white=0.0, bar=0.0, ncolors=0, error=str(exc),
        )

    arr = np.asarray(rgb, dtype=np.float32)
    if arr.ndim == 2:
        arr = np.stack([arr] * 3, axis=-1)
    gray = arr.mean(axis=2)
    flat, bar = _flat_ratio(gray)
    quant = (arr // 16).astype(np.int32)
    keys = (quant[..., 0] << 8) | (quant[..., 1] << 4) | quant[..., 2]
    ncolors = int(np.unique(keys).size)

    return ScreenSignals(
        path=path,
        width=width,
        height=height,
        screen_hit=(width, height) in SCREEN_SIZES,
        flat=round(float(flat), 4),
        white=round(float(white), 4),
        bar=round(float(bar), 4),
        ncolors=ncolors,
    )


class ScreenshotCache:
    """SQLite cache of the raw signals, keyed on identity + mtime."""

    def __init__(self, path: str | os.PathLike = DEFAULT_CACHE_PATH):
        self.path = str(path)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS signals (
                path TEXT NOT NULL,
                size INTEGER NOT NULL,
                mtime_ns INTEGER NOT NULL,
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                screen_hit INTEGER NOT NULL,
                flat REAL NOT NULL,
                white REAL NOT NULL,
                bar REAL NOT NULL,
                ncolors INTEGER NOT NULL,
                PRIMARY KEY (path, size, mtime_ns)
            )
            """
        )
        self.conn.commit()
        self.lock = threading.Lock()

    @staticmethod
    def key(path: str) -> tuple[int, int]:
        info = os.stat(path)
        return info.st_size, info.st_mtime_ns

    def get(self, path: str) -> ScreenSignals | None:
        try:
            size, mtime_ns = self.key(path)
        except OSError:
            return None
        row = self.conn.execute(
            "SELECT width, height, screen_hit, flat, white, bar, ncolors"
            " FROM signals WHERE path=? AND size=? AND mtime_ns=?",
            (path, size, mtime_ns),
        ).fetchone()
        if row is None:
            return None
        return ScreenSignals(
            path=path,
            width=row[0],
            height=row[1],
            screen_hit=bool(row[2]),
            flat=row[3],
            white=row[4],
            bar=row[5],
            ncolors=row[6],
        )

    def put(self, signals: ScreenSignals) -> None:
        if signals.error:
            return
        try:
            size, mtime_ns = self.key(signals.path)
        except OSError:
            return
        self.conn.execute(
            "INSERT OR REPLACE INTO signals VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                signals.path, size, mtime_ns, signals.width, signals.height,
                int(signals.screen_hit), signals.flat, signals.white,
                signals.bar, signals.ncolors,
            ),
        )

    def commit(self) -> None:
        self.conn.commit()
        maintain(
            self.conn,
            self.path,
            BUDGET_MB["screenshot_cache"],
            "signals",
        )

    def count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0])

    def drop(self, paths) -> None:
        with self.lock:
            self.conn.executemany(
                "DELETE FROM signals WHERE path=?", [(p,) for p in paths]
            )
            self.conn.commit()

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass


def default_threads() -> int:
    cpu = os.cpu_count() or 4
    return max(1, min(8, cpu - 2))


def scan_paths(
    paths,
    cache: ScreenshotCache | None = None,
    threads: int | None = None,
    progress=None,
    cancel=None,
    commit_every: int = 400,
) -> list[ScreenHit]:
    """Analyse ``paths`` in parallel; ``progress(done, total)`` is optional."""

    paths = list(paths)
    total = len(paths)
    threads = threads or default_threads()
    done = 0
    hits: list[ScreenHit] = []
    lock = threading.Lock()
    state = {"pending": 0}

    def work(path: str) -> ScreenHit:
        signals = cache.get(path) if cache is not None else None
        if signals is None:
            signals = analyse(path)
            if cache is not None and not signals.error:
                with lock:
                    cache.put(signals)
                    state["pending"] += 1
                    if state["pending"] >= commit_every:
                        cache.commit()
                        state["pending"] = 0
        return ScreenHit(path=path, score=signals.score, signals=signals, error=signals.error)

    if cancel is not None and cancel.is_set():
        return hits

    with ThreadPoolExecutor(max_workers=threads) as pool:
        for hit in pool.map(work, paths):
            hits.append(hit)
            done += 1
            if progress is not None:
                progress(done, total)
            if cancel is not None and cancel.is_set():
                break

    if cache is not None:
        cache.commit()
    return hits


@dataclass
class Policy:
    threshold: float = DEFAULT_THRESHOLD

    # The filter view renders columns generically: it only asks for a cut
    # point.  Exposing the NSFW names lets one view drive both detectors
    # without a second copy of the column code.
    @property
    def nsfw_threshold(self) -> float:
        return self.threshold

    @property
    def review_threshold(self) -> float:
        return self.threshold


def load_policy(settings) -> Policy:
    value = None
    if settings is not None:
        try:
            value = settings.value(SETTINGS_THRESHOLD)
        except Exception:
            value = None
    try:
        threshold = float(value)
    except (TypeError, ValueError):
        threshold = DEFAULT_THRESHOLD
    if not (THRESHOLD_MIN <= threshold <= THRESHOLD_MAX):
        threshold = min(THRESHOLD_MAX, max(THRESHOLD_MIN, threshold))
    return Policy(threshold=threshold)


def save_policy(settings, policy: Policy) -> None:
    if settings is None:
        return
    try:
        settings.setValue(SETTINGS_THRESHOLD, f"{policy.threshold:.2f}")
        settings.sync()
    except Exception:
        pass
