"""Cheap, model-free categories: long images, GIFs and text-heavy images.

Each category answers one yes/no question about a single file, and every file is
judged on its own — a tall chat screenshot can be both a "long image" and a
"capture", and it will show up in both runs.  That is intentional.

Only the fields a category actually needs are computed:

* ``gif``  — file extension, no decoding at all
* ``long`` — image header only
* ``text`` — one 400 px decode plus a row-structure statistic

Results are cached by (path, size, mtime) so switching categories, or changing a
threshold, never costs another pass over the folder.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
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
DEFAULT_CACHE_PATH = app_data_dir() / "category_cache.sqlite3"

CATEGORY_LONG = "long"
CATEGORY_GIF = "gif"
CATEGORY_TEXT = "text"

# "Long" is measured as height / width, never as an absolute pixel height: QQ
# images come in wildly different pixel sizes.  2.22 is a 9:20 phone
# screenshot, and the real population drops off sharply just past it, so 2.25
# means "longer than a phone screenshot".
LONG_DEFAULT_RATIO = 2.25
LONG_RATIO_MIN = 1.50
LONG_RATIO_MAX = 12.00

TEXT_DEFAULT_THRESHOLD = 0.60
TEXT_THRESHOLD_MIN = 0.20
TEXT_THRESHOLD_MAX = 0.95

GIF_THRESHOLD = 0.5

SETTINGS_LONG_RATIO = "category_long_ratio"
SETTINGS_TEXT_THRESHOLD = "category_text_threshold"

# Working width for the text statistic.  400 px is enough for the row profile
# and keeps the cost in the decode.
TEXT_SAMPLE = 400
TEXT_MIN_WIDTH = 240


def _clamp(value: float) -> float:
    if value != value:  # NaN
        return 0.0
    return 0.0 if value < 0.0 else (1.0 if value > 1.0 else value)


def _ramp(value: float, low: float, high: float) -> float:
    if high <= low:
        return 1.0 if value >= high else 0.0
    return _clamp((value - low) / (high - low))


def text_score(arr: np.ndarray) -> tuple[float, float, float, int]:
    """Return (score, stroke ratio, blank-row ratio, row bands).

    A page of writing has three properties a photo does not: strokes darker than
    the local paper colour, many *empty* rows between text lines, and a good
    number of alternating ink/blank bands down the page.  The product of the
    three is what keeps textured photos (gravel, grass) from scoring high: they
    have strokes but no blank rows.
    """

    if arr.ndim != 2 or arr.size == 0:
        return 0.0, 0.0, 0.0, 0
    _deps()
    median = np.median(arr, axis=1, keepdims=True)
    stroke = arr < median - 26.0
    row = stroke.mean(axis=1)
    total = float(row.mean())
    blank = float((row < max(0.002, total * 0.15)).mean())
    hot = row > max(0.004, total * 0.5)
    bands = int((np.diff(np.concatenate(([0], hot.astype(np.int8), [0]))) == 1).sum())

    enough_ink = _ramp(total, 0.02, 0.06) * (1.0 - _ramp(total, 0.13, 0.28))
    structure = _ramp(blank, 0.10, 0.35) * _ramp(bands, 5, 14)
    return round(_clamp(enough_ink * structure), 4), round(total, 4), round(blank, 4), bands


@dataclass(frozen=True)
class Meta:
    path: str
    width: int = 0
    height: int = 0
    text: float = -1.0
    ink: float = -1.0
    blank: float = -1.0
    bands: int = -1
    error: str = ""

    @property
    def ratio(self) -> float:
        if not self.width or not self.height:
            return 0.0
        return self.height / self.width


def analyse(path: str, need_text: bool = False) -> Meta:
    """Read the header, and (optionally) the text statistic, for one file."""

    _deps()
    try:
        with Image.open(path) as im:
            width, height = im.size
            if not need_text or width < TEXT_MIN_WIDTH:
                return Meta(path=path, width=width, height=height)
            im.draft("L", (TEXT_SAMPLE, TEXT_SAMPLE))
            gray = im.convert("L")
            if gray.size[0] > TEXT_SAMPLE:
                scaled = TEXT_SAMPLE / gray.size[0]
                gray = gray.resize(
                    (TEXT_SAMPLE, max(1, int(gray.size[1] * scaled))), Image.BILINEAR
                )
            if gray.size[1] > TEXT_SAMPLE * 5:
                gray = gray.crop((0, 0, gray.size[0], TEXT_SAMPLE * 5))
            arr = np.asarray(gray, dtype=np.float32)
    except Exception as exc:  # unreadable / truncated
        return Meta(path=path, error=str(exc))

    score, ink, blank, bands = text_score(arr)
    return Meta(
        path=path, width=width, height=height,
        text=score, ink=ink, blank=blank, bands=bands,
    )


class CategoryCache:
    """SQLite cache of the raw measurements, keyed on identity + mtime."""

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
                text REAL NOT NULL DEFAULT -1,
                ink REAL NOT NULL DEFAULT -1,
                blank REAL NOT NULL DEFAULT -1,
                bands INTEGER NOT NULL DEFAULT -1,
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

    def get(self, path: str) -> Meta | None:
        try:
            size, mtime_ns = self.key(path)
        except OSError:
            return None
        row = self.conn.execute(
            "SELECT width, height, text, ink, blank, bands FROM signals"
            " WHERE path=? AND size=? AND mtime_ns=?",
            (path, size, mtime_ns),
        ).fetchone()
        if row is None:
            return None
        return Meta(
            path=path, width=row[0], height=row[1],
            text=row[2], ink=row[3], blank=row[4], bands=row[5],
        )

    def put(self, meta: Meta) -> None:
        if meta.error:
            return
        try:
            size, mtime_ns = self.key(meta.path)
        except OSError:
            return
        self.conn.execute(
            "INSERT OR REPLACE INTO signals VALUES (?,?,?,?,?,?,?,?,?)",
            (
                meta.path, size, mtime_ns, meta.width, meta.height,
                meta.text, meta.ink, meta.blank, meta.bands,
            ),
        )

    def commit(self) -> None:
        self.conn.commit()
        maintain(
            self.conn,
            self.path,
            BUDGET_MB["category_cache"],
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


def is_gif(path: str) -> bool:
    return os.path.splitext(path)[1].lower() == ".gif"


@dataclass
class CategoryHit:
    path: str
    score: float
    meta: Meta | None = None
    error: str = ""


def score_for(meta: Meta, category: str) -> float:
    """The measured value the column splits on.

    These are the real numbers, not a normalised 0..1: the long-image column
    compares height/width against the user's ratio, so the badge can show
    "2.31" and the threshold can be "2.25".  GIFs are binary.
    """

    if category == CATEGORY_GIF:
        return 1.0 if is_gif(meta.path) else 0.0
    if category == CATEGORY_LONG:
        return round(meta.ratio, 3)
    if category == CATEGORY_TEXT:
        return _clamp(meta.text if meta.text >= 0.0 else 0.0)
    raise ValueError(f"unknown category: {category}")


def needs_text(category: str) -> bool:
    return category == CATEGORY_TEXT


def default_threads() -> int:
    cpu = os.cpu_count() or 4
    return max(1, min(8, cpu - 2))


def scan_paths(
    paths,
    category: str,
    cache: CategoryCache | None = None,
    threads: int | None = None,
    progress=None,
    cancel=None,
    commit_every: int = 400,
) -> list[CategoryHit]:
    """Measure ``paths`` for ``category`` in parallel."""

    paths = list(paths)
    total = len(paths)
    threads = threads or default_threads()
    want_text = needs_text(category)
    done = 0
    hits: list[CategoryHit] = []
    lock = threading.Lock()
    state = {"pending": 0}

    def work(path: str) -> CategoryHit:
        if category == CATEGORY_GIF:
            meta = Meta(path=path)
            return CategoryHit(path=path, score=score_for(meta, category), meta=meta)

        meta = cache.get(path) if cache is not None else None
        if meta is None or (want_text and meta.text < 0.0):
            meta = analyse(path, need_text=want_text)
            if cache is not None and not meta.error:
                with lock:
                    cache.put(meta)
                    state["pending"] += 1
                    if state["pending"] >= commit_every:
                        cache.commit()
                        state["pending"] = 0
        return CategoryHit(
            path=path,
            score=score_for(meta, category),
            meta=meta,
            error=meta.error,
        )

    if cancel is not None and cancel.is_set():
        return hits

    if category == CATEGORY_GIF:
        for path in paths:
            hits.append(work(path))
            done += 1
            if progress is not None:
                progress(done, total)
            if cancel is not None and cancel.is_set():
                break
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
    """Per-measure thresholds; each category has its own natural scale."""

    long_ratio: float = LONG_DEFAULT_RATIO
    text_threshold: float = TEXT_DEFAULT_THRESHOLD

    def threshold_for(self, category: str) -> float:
        if category == CATEGORY_LONG:
            return self.long_ratio
        if category == CATEGORY_TEXT:
            return self.text_threshold
        return GIF_THRESHOLD


def load_policy(settings) -> Policy:
    policy = Policy()
    if settings is None:
        return policy
    try:
        ratio = float(settings.value(SETTINGS_LONG_RATIO))
    except (TypeError, ValueError):
        ratio = LONG_DEFAULT_RATIO
    if not (LONG_RATIO_MIN <= ratio <= LONG_RATIO_MAX):
        ratio = LONG_DEFAULT_RATIO
    try:
        threshold = float(settings.value(SETTINGS_TEXT_THRESHOLD))
    except (TypeError, ValueError):
        threshold = TEXT_DEFAULT_THRESHOLD
    if not (TEXT_THRESHOLD_MIN <= threshold <= TEXT_THRESHOLD_MAX):
        threshold = TEXT_DEFAULT_THRESHOLD
    return Policy(long_ratio=round(ratio, 2), text_threshold=round(threshold, 2))


def save_policy(settings, policy: Policy) -> None:
    if settings is None:
        return
    try:
        settings.setValue(SETTINGS_LONG_RATIO, f"{policy.long_ratio:.2f}")
        settings.setValue(SETTINGS_TEXT_THRESHOLD, f"{policy.text_threshold:.2f}")
        settings.sync()
    except Exception:
        pass
