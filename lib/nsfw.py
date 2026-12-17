"""On-device NSFW detection for QQ group images.

Two models are supported and can be used together or one at a time:

* ``nudenet``  -- NudeNet v3 ``320n.onnx`` (12 MB, YOLOv8n).  Trained on photos;
  returns 18 body-part classes.
* ``anime``    -- ``anime-nsfw-segm-yolo26`` ``nsfw-anime-nano-x640.onnx``
  (5.9 MB, MIT).  Trained on illustrations; returns 7 classes.

Both models are decoded the same way: the ONNX graph already applies sigmoid,
so every class score is in ``[0, 1]``.  For one image and one model the score is

    model_score = max(weight[c] * score[c] for c in classes)

``max`` (not a sum) is used on purpose: summing 18 classes makes many weak
0.1-0.3 signals add up to a false 0.7+, which we measured on a 1000-image
sample.  The final score is ``max`` over the enabled models, so a photo caught
by NudeNet and an illustration caught by the anime model both survive.

Raw per-class scores are what gets cached, never the verdict -- changing a
weight or a threshold then costs milliseconds instead of hours of inference.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence

from lib.cache_budget import BUDGET_MB, maintain
from lib.core import app_data_dir
from lib.filter_tasks import ordered_filter_map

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

MODEL_BOTH = "both"
MODEL_NUDENET = "nudenet"
MODEL_ANIME = "anime"
MODEL_CHOICES = (MODEL_BOTH, MODEL_NUDENET, MODEL_ANIME)

VERDICT_NSFW = "nsfw"
VERDICT_REVIEW = "review"
VERDICT_SAFE = "safe"

NUDENET_CLASSES = (
    "FEMALE_GENITALIA_COVERED",
    "FACE_FEMALE",
    "BUTTOCKS_EXPOSED",
    "FEMALE_BREAST_EXPOSED",
    "FEMALE_GENITALIA_EXPOSED",
    "MALE_BREAST_EXPOSED",
    "ANUS_EXPOSED",
    "FEET_EXPOSED",
    "BELLY_COVERED",
    "FEET_COVERED",
    "ARMPITS_COVERED",
    "ARMPITS_EXPOSED",
    "FACE_MALE",
    "BELLY_EXPOSED",
    "MALE_GENITALIA_EXPOSED",
    "ANUS_COVERED",
    "FEMALE_BREAST_COVERED",
    "BUTTOCKS_COVERED",
)

ANIME_CLASSES = (
    "anus",
    "nipple",
    "penis",
    "vagina",
    "female face",
    "male face",
    "pubic hair",
)

# Default weights.  Only classes that really mean "exposed skin or genitalia"
# count; faces, covered body parts, feet, armpits and belly are 0 so they can
# never push a normal photo over a threshold.
DEFAULT_NUDENET_WEIGHTS = {
    "FEMALE_GENITALIA_COVERED": 0.0,
    "FACE_FEMALE": 0.0,
    "BUTTOCKS_EXPOSED": 0.55,
    "FEMALE_BREAST_EXPOSED": 1.0,
    "FEMALE_GENITALIA_EXPOSED": 1.0,
    "MALE_BREAST_EXPOSED": 0.10,
    "ANUS_EXPOSED": 1.0,
    "FEET_EXPOSED": 0.0,
    "BELLY_COVERED": 0.0,
    "FEET_COVERED": 0.0,
    "ARMPITS_COVERED": 0.0,
    "ARMPITS_EXPOSED": 0.0,
    "FACE_MALE": 0.0,
    "BELLY_EXPOSED": 0.05,
    "MALE_GENITALIA_EXPOSED": 1.0,
    "ANUS_COVERED": 0.0,
    "FEMALE_BREAST_COVERED": 0.0,
    "BUTTOCKS_COVERED": 0.0,
}

DEFAULT_ANIME_WEIGHTS = {
    "anus": 1.0,
    "nipple": 0.85,
    "penis": 1.0,
    "vagina": 1.0,
    "female face": 0.0,
    "male face": 0.0,
    "pubic hair": 0.60,
}

DEFAULT_NSFW_THRESHOLD = 0.50
DEFAULT_REVIEW_THRESHOLD = 0.30

CLASS_LABELS_ZH = {
    "FEMALE_GENITALIA_COVERED": "女阴(遮)",
    "FACE_FEMALE": "女脸",
    "BUTTOCKS_EXPOSED": "臀(露)",
    "FEMALE_BREAST_EXPOSED": "女胸(露)",
    "FEMALE_GENITALIA_EXPOSED": "女阴(露)",
    "MALE_BREAST_EXPOSED": "男胸(露)",
    "ANUS_EXPOSED": "肛门(露)",
    "FEET_EXPOSED": "脚(露)",
    "BELLY_COVERED": "腹(遮)",
    "FEET_COVERED": "脚(遮)",
    "ARMPITS_COVERED": "腋(遮)",
    "ARMPITS_EXPOSED": "腋(露)",
    "FACE_MALE": "男脸",
    "BELLY_EXPOSED": "腹(露)",
    "MALE_GENITALIA_EXPOSED": "男根(露)",
    "ANUS_COVERED": "肛门(遮)",
    "FEMALE_BREAST_COVERED": "女胸(遮)",
    "BUTTOCKS_COVERED": "臀(遮)",
    "anus": "肛门",
    "nipple": "乳首",
    "penis": "男根",
    "vagina": "女阴",
    "female face": "女脸",
    "male face": "男脸",
    "pubic hair": "阴毛",
}

CLASS_LABELS_EN = {
    "FEMALE_GENITALIA_COVERED": "female genitalia (covered)",
    "FACE_FEMALE": "female face",
    "BUTTOCKS_EXPOSED": "buttocks (exposed)",
    "FEMALE_BREAST_EXPOSED": "female breast (exposed)",
    "FEMALE_GENITALIA_EXPOSED": "female genitalia (exposed)",
    "MALE_BREAST_EXPOSED": "male chest (exposed)",
    "ANUS_EXPOSED": "anus (exposed)",
    "FEET_EXPOSED": "feet (exposed)",
    "BELLY_COVERED": "belly (covered)",
    "FEET_COVERED": "feet (covered)",
    "ARMPITS_COVERED": "armpits (covered)",
    "ARMPITS_EXPOSED": "armpits (exposed)",
    "FACE_MALE": "male face",
    "BELLY_EXPOSED": "belly (exposed)",
    "MALE_GENITALIA_EXPOSED": "male genitalia (exposed)",
    "ANUS_COVERED": "anus (covered)",
    "FEMALE_BREAST_COVERED": "female breast (covered)",
    "BUTTOCKS_COVERED": "buttocks (covered)",
    "anus": "anus",
    "nipple": "nipple",
    "penis": "penis",
    "vagina": "vagina",
    "female face": "female face",
    "male face": "male face",
    "pubic hair": "pubic hair",
}

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODEL_DIR = REPO_ROOT / "models"
DEFAULT_CACHE_PATH = app_data_dir() / "nsfw_cache.sqlite3"

NUDENET_MODEL_FILE = "320n.onnx"
ANIME_MODEL_FILE = "anime_nsfw_nano.onnx"
ANIME_INPUT_SIZE = 320  # 320 measured 100% agreement with 640 on a 120-image check


class NsfwError(RuntimeError):
    """Raised when the detection engine cannot start."""


# ---------------------------------------------------------------------------
# Policy: which model runs and where the two thresholds sit
# ---------------------------------------------------------------------------
SETTINGS_MODEL = "nsfw_model"
SETTINGS_THRESHOLD = "nsfw_threshold"
SETTINGS_REVIEW_THRESHOLD = "nsfw_review_threshold"

THRESHOLD_MIN = 0.05
THRESHOLD_MAX = 0.99


@dataclass(frozen=True)
class NsfwPolicy:
    model: str = MODEL_BOTH
    nsfw_threshold: float = DEFAULT_NSFW_THRESHOLD
    review_threshold: float = DEFAULT_REVIEW_THRESHOLD


def make_policy(model=None, nsfw_threshold=None, review_threshold=None) -> NsfwPolicy:
    """Coerce anything stored in the settings file into a usable policy."""

    if model not in MODEL_CHOICES:
        model = MODEL_BOTH
    try:
        threshold = float(nsfw_threshold)
    except (TypeError, ValueError):
        threshold = DEFAULT_NSFW_THRESHOLD
    try:
        review = float(review_threshold)
    except (TypeError, ValueError):
        review = DEFAULT_REVIEW_THRESHOLD

    threshold = min(max(threshold, THRESHOLD_MIN), THRESHOLD_MAX)
    review = min(max(review, THRESHOLD_MIN), THRESHOLD_MAX)
    if review > threshold:
        review = threshold
    return NsfwPolicy(model, round(threshold, 2), round(review, 2))


def load_policy(settings) -> NsfwPolicy:
    if settings is None:
        return NsfwPolicy()
    return make_policy(
        settings.value(SETTINGS_MODEL, MODEL_BOTH),
        settings.value(SETTINGS_THRESHOLD, DEFAULT_NSFW_THRESHOLD),
        settings.value(SETTINGS_REVIEW_THRESHOLD, DEFAULT_REVIEW_THRESHOLD),
    )


def save_policy(settings, policy: NsfwPolicy) -> None:
    if settings is None:
        return
    settings.setValue(SETTINGS_MODEL, policy.model)
    settings.setValue(SETTINGS_THRESHOLD, policy.nsfw_threshold)
    settings.setValue(SETTINGS_REVIEW_THRESHOLD, policy.review_threshold)


@dataclass(frozen=True)
class Detection:
    """Raw per-class scores for one image (what the cache stores)."""

    path: str
    nudenet: tuple[float, ...] = ()
    anime: tuple[float, ...] = ()
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error

    def has(self, model: str) -> bool:
        if model == MODEL_NUDENET:
            return bool(self.nudenet)
        if model == MODEL_ANIME:
            return bool(self.anime)
        return bool(self.nudenet) or bool(self.anime)


@dataclass(frozen=True)
class Judgement:
    path: str
    score: float
    verdict: str
    source: str  # which model produced the winning score
    reasons: tuple[tuple[str, float], ...]  # (class name, weighted score)
    detection: Detection

    @property
    def is_flagged(self) -> bool:
        return self.verdict != VERDICT_SAFE


def model_score(scores: Sequence[float], classes: Sequence[str], weights: dict) -> float:
    if not scores:
        return 0.0
    best = 0.0
    for name, value in zip(classes, scores):
        weight = weights.get(name, 0.0)
        if weight <= 0:
            continue
        weighted = weight * float(value)
        if weighted > best:
            best = weighted
    return best


def _top_reasons(
    scores: Sequence[float],
    classes: Sequence[str],
    weights: dict,
    limit: int = 3,
    floor: float = 0.05,
) -> list[tuple[str, float]]:
    items = []
    for name, value in zip(classes, scores):
        weight = weights.get(name, 0.0)
        if weight <= 0:
            continue
        weighted = weight * float(value)
        if weighted >= floor:
            items.append((name, weighted))
    items.sort(key=lambda item: item[1], reverse=True)
    return items[:limit]


def judge(
    detection: Detection,
    model: str = MODEL_BOTH,
    nudenet_weights: dict | None = None,
    anime_weights: dict | None = None,
    nsfw_threshold: float = DEFAULT_NSFW_THRESHOLD,
    review_threshold: float = DEFAULT_REVIEW_THRESHOLD,
) -> Judgement:
    """Turn raw cached scores into a verdict.  Pure arithmetic, no inference."""

    nn_weights = nudenet_weights or DEFAULT_NUDENET_WEIGHTS
    an_weights = anime_weights or DEFAULT_ANIME_WEIGHTS

    candidates: list[tuple[float, str]] = []
    reasons: list[tuple[str, float]] = []

    if model in (MODEL_BOTH, MODEL_NUDENET) and detection.nudenet:
        score = model_score(detection.nudenet, NUDENET_CLASSES, nn_weights)
        candidates.append((score, MODEL_NUDENET))
        reasons.extend(_top_reasons(detection.nudenet, NUDENET_CLASSES, nn_weights))

    if model in (MODEL_BOTH, MODEL_ANIME) and detection.anime:
        score = model_score(detection.anime, ANIME_CLASSES, an_weights)
        candidates.append((score, MODEL_ANIME))
        reasons.extend(_top_reasons(detection.anime, ANIME_CLASSES, an_weights))

    if not candidates:
        return Judgement(detection.path, 0.0, VERDICT_SAFE, "", (), detection)

    best_score, source = max(candidates, key=lambda item: item[0])
    reasons.sort(key=lambda item: item[1], reverse=True)

    if best_score >= nsfw_threshold:
        verdict = VERDICT_NSFW
    elif best_score >= review_threshold:
        verdict = VERDICT_REVIEW
    else:
        verdict = VERDICT_SAFE

    return Judgement(
        detection.path,
        best_score,
        verdict,
        source,
        tuple(reasons[:4]),
        detection,
    )


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------
class ScoreCache:
    """SQLite cache keyed by (path, size, mtime_ns).

    Only raw float32 class scores are stored, so weights and thresholds can be
    re-applied for free.
    """

    def __init__(self, path: str | Path = DEFAULT_CACHE_PATH):
        self.path = str(path)
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        # A cache that cannot be opened (read-only profile, sandbox, full
        # disk, corrupt file) must never fail the scan itself.
        self._disabled = False

    @property
    def disabled(self) -> bool:
        return self._disabled

    def _connection(self) -> sqlite3.Connection | None:
        if self._disabled:
            return None
        if self._conn is None:
            conn: sqlite3.Connection | None = None
            try:
                Path(self.path).parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(self.path, check_same_thread=False)
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS scores ("
                    " path TEXT NOT NULL,"
                    " size INTEGER NOT NULL,"
                    " mtime_ns INTEGER NOT NULL,"
                    " nn BLOB,"
                    " an BLOB,"
                    " PRIMARY KEY (path, size, mtime_ns))"
                )
                conn.commit()
            except (sqlite3.Error, OSError):
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass
                self._disabled = True
                return None
            self._conn = conn
        return self._conn

    @staticmethod
    def stat_key(path: str) -> tuple[int, int] | None:
        try:
            info = os.stat(path)
        except OSError:
            return None
        return info.st_size, info.st_mtime_ns

    def get(self, path: str, stat_key: tuple[int, int] | None = None) -> Detection | None:
        key = stat_key if stat_key is not None else self.stat_key(path)
        if key is None:
            return None
        with self._lock:
            conn = self._connection()
            if conn is None:
                return None
            row = conn.execute(
                "SELECT nn, an FROM scores WHERE path=? AND size=? AND mtime_ns=?",
                (path, key[0], key[1]),
            ).fetchone()
        if row is None:
            return None
        _deps()
        nn_blob, an_blob = row
        nudenet = tuple(np.frombuffer(nn_blob, dtype=np.float32).tolist()) if nn_blob else ()
        anime = tuple(np.frombuffer(an_blob, dtype=np.float32).tolist()) if an_blob else ()
        return Detection(path, nudenet, anime)

    def put(self, detection: Detection, stat_key: tuple[int, int]) -> None:
        if not detection.ok or not detection.has(MODEL_BOTH):
            return
        _deps()
        nn_blob = (
            np.asarray(detection.nudenet, dtype=np.float32).tobytes()
            if detection.nudenet
            else None
        )
        an_blob = (
            np.asarray(detection.anime, dtype=np.float32).tobytes()
            if detection.anime
            else None
        )
        with self._lock:
            conn = self._connection()
            if conn is None:
                return
            conn.execute(
                "INSERT INTO scores (path, size, mtime_ns, nn, an) VALUES (?,?,?,?,?) "
                "ON CONFLICT(path, size, mtime_ns) DO UPDATE SET nn=excluded.nn, an=excluded.an",
                (detection.path, stat_key[0], stat_key[1], nn_blob, an_blob),
            )

    def commit(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.commit()
                maintain(
                    self._conn,
                    self.path,
                    BUDGET_MB["nsfw_cache"],
                    "scores",
                )

    def count(self) -> int:
        with self._lock:
            conn = self._connection()
            if conn is None:
                return 0
            return int(conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0])

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.commit()
                self._conn.close()
                self._conn = None


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------
def _preprocess_nudenet(image: Image.Image, size: int = 320) -> np.ndarray:
    """Square-pad to the bottom/right with black, resize, /255, NCHW."""

    _deps()
    width, height = image.size
    side = max(width, height)
    canvas = Image.new("RGB", (side, side), (0, 0, 0))
    canvas.paste(image, (0, 0))
    canvas = canvas.resize((size, size), Image.BILINEAR)
    array = np.asarray(canvas, dtype=np.float32) / 255.0
    return array.transpose(2, 0, 1)[None, ...]


def _preprocess_letterbox(image: Image.Image, size: int, pad: int = 114) -> np.ndarray:
    _deps()
    width, height = image.size
    scale = min(size / width, size / height)
    new_w, new_h = max(1, round(width * scale)), max(1, round(height * scale))
    resized = image.resize((new_w, new_h), Image.BILINEAR)
    canvas = Image.new("RGB", (size, size), (pad, pad, pad))
    canvas.paste(resized, ((size - new_w) // 2, (size - new_h) // 2))
    array = np.asarray(canvas, dtype=np.float32) / 255.0
    return array.transpose(2, 0, 1)[None, ...]


class NsfwEngine:
    """Runs the enabled models on images; thread safe and cache backed."""

    def __init__(
        self,
        model_dir: str | Path = DEFAULT_MODEL_DIR,
        model: str = MODEL_BOTH,
        cache: ScoreCache | None = None,
        threads: int = 4,
        anime_size: int = ANIME_INPUT_SIZE,
        use_cache: bool = True,
        nsfw_threshold: float = DEFAULT_NSFW_THRESHOLD,
        review_threshold: float = DEFAULT_REVIEW_THRESHOLD,
        nudenet_weights: dict | None = None,
        anime_weights: dict | None = None,
    ):
        self.model_dir = Path(model_dir)
        self.model = model if model in MODEL_CHOICES else MODEL_BOTH
        self.cache = cache if cache is not None else ScoreCache()
        self.threads = max(1, int(threads))
        self.anime_size = anime_size
        self.use_cache = use_cache
        self.nsfw_threshold = nsfw_threshold
        self.review_threshold = review_threshold
        self.nudenet_weights = nudenet_weights or DEFAULT_NUDENET_WEIGHTS
        self.anime_weights = anime_weights or DEFAULT_ANIME_WEIGHTS
        self._nn_session = None
        self._nn_input = ""
        self._an_session = None
        self._an_input = ""
        self._init_lock = threading.Lock()

    def judge_detection(self, detection: Detection) -> Judgement:
        """Apply the current policy to raw scores (used when tweaking settings)."""

        return judge(
            detection,
            self.model,
            self.nudenet_weights,
            self.anime_weights,
            self.nsfw_threshold,
            self.review_threshold,
        )

    # -- model loading ---------------------------------------------------
    def _session_ok(self) -> None:
        if self.model in (MODEL_BOTH, MODEL_NUDENET):
            path = self.model_dir / NUDENET_MODEL_FILE
            if not path.is_file():
                raise NsfwError(f"missing model file: {path}")
        if self.model in (MODEL_BOTH, MODEL_ANIME):
            path = self.model_dir / ANIME_MODEL_FILE
            if not path.is_file():
                raise NsfwError(f"missing model file: {path}")

    def _ensure_sessions(self) -> None:
        with self._init_lock:
            if self._nn_session is not None or self._an_session is not None:
                return
            self._session_ok()
            import onnxruntime as ort

            options = ort.SessionOptions()
            options.intra_op_num_threads = 1  # we parallelise by threads instead
            options.inter_op_num_threads = 1
            options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            options.log_severity_level = 3

            if self.model in (MODEL_BOTH, MODEL_NUDENET):
                path = str(self.model_dir / NUDENET_MODEL_FILE)
                self._nn_session = ort.InferenceSession(
                    path, options, providers=["CPUExecutionProvider"]
                )
                self._nn_input = self._nn_session.get_inputs()[0].name

            if self.model in (MODEL_BOTH, MODEL_ANIME):
                path = str(self.model_dir / ANIME_MODEL_FILE)
                self._an_session = ort.InferenceSession(
                    path, options, providers=["CPUExecutionProvider"]
                )
                self._an_input = self._an_session.get_inputs()[0].name

    # -- single image ----------------------------------------------------
    def detect(self, path: str) -> Detection:
        stat_key = self.cache.stat_key(path)
        if stat_key is not None and self.use_cache:
            cached = self.cache.get(path, stat_key)
            if cached is not None and self._cache_covers(cached):
                return cached

        self._ensure_sessions()
        _deps()
        try:
            with Image.open(path) as handle:
                image = handle.convert("RGB")
        except Exception as exc:  # corrupt / unsupported / locked file
            return Detection(path, error=f"{type(exc).__name__}: {exc}")

        nudenet: tuple[float, ...] = ()
        anime: tuple[float, ...] = ()

        try:
            if self._nn_session is not None:
                tensor = _preprocess_nudenet(image)
                output = self._nn_session.run(None, {self._nn_input: tensor})[0][0]
                classes = output[4:22, :]
                nudenet = tuple(float(classes[index].max()) for index in range(18))

            if self._an_session is not None:
                tensor = _preprocess_letterbox(image, self.anime_size)
                output = self._an_session.run(None, {self._an_input: tensor})[0][0]
                classes = output[4:11, :]
                anime = tuple(float(classes[index].max()) for index in range(7))
        except Exception as exc:
            return Detection(path, error=f"{type(exc).__name__}: {exc}")

        detection = Detection(path, nudenet, anime)
        if stat_key is not None and self.use_cache:
            self.cache.put(detection, stat_key)
        return detection

    def _cache_covers(self, cached: Detection) -> bool:
        if self.model == MODEL_NUDENET:
            return bool(cached.nudenet)
        if self.model == MODEL_ANIME:
            return bool(cached.anime)
        return bool(cached.nudenet) and bool(cached.anime)

    # -- many images -----------------------------------------------------
    def detect_many(
        self,
        paths: Iterable[str],
        progress: Callable[[int, int], None] | None = None,
        cancel: threading.Event | None = None,
        commit_every: int = 200,
    ) -> list[Judgement]:
        path_list = list(paths)
        total = len(path_list)
        results: list[Judgement | None] = [None] * total
        seen = [0]
        lock = threading.Lock()

        self._ensure_sessions()

        def work(index: int) -> None:
            if cancel is not None and cancel.is_set():
                return
            detection = self.detect(path_list[index])
            if cancel is not None and cancel.is_set():
                return
            results[index] = self.judge_detection(detection)
            with lock:
                seen[0] += 1
                done = seen[0]
                if progress is not None:
                    progress(done, total)
                if done % commit_every == 0:
                    self.cache.commit()

        for _ in ordered_filter_map(
            work, range(total), threads=self.threads, cancel=cancel
        ):
            pass

        self.cache.commit()
        return [item for item in results if item is not None]

    def close(self) -> None:
        self.cache.close()
        self._nn_session = None
        self._an_session = None


def default_threads() -> int:
    cpu = os.cpu_count() or 4
    return max(1, min(6, cpu - 2))


def self_test(model_dir: str | Path = DEFAULT_MODEL_DIR, sample: int = 3) -> str:
    """Quick sanity check used by the smoke test; returns a one-line summary."""

    engine = NsfwEngine(model_dir, MODEL_BOTH, use_cache=False, threads=1)
    engine._ensure_sessions()
    started = time.perf_counter()
    engine.close()
    return f"models loaded in {(time.perf_counter() - started) * 1000:.0f} ms"
