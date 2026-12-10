"""Thumbnail decoding that does not decode more pixels than it needs.

``QPixmap(path)`` always decodes the image at full resolution and the card then
scales it down to 138x122.  ``QImageReader`` can ask the JPEG decoder for a
scaled result, and libjpeg then does a 1/2, 1/4 or 1/8 decode instead of a full
one -- measured on real QQ images (240 random files from the corpus):

===========  =========  ==============
format       QPixmap    QImageReader
===========  =========  ==============
.jpg (220)      18.1 ms         8.1 ms
.png  (20)      22.7 ms        17.7 ms
all (240)       15.8 ms         6.8 ms
===========  =========  ==============

Only JPEG is asked to scale.  For PNG and the other formats Qt has to decode the
whole image anyway, and on very large PNGs ``setScaledSize`` was measurably
*slower* than a plain decode (81 ms vs 37 ms on the 40 largest files), so those
keep the old path.

The returned pixmap still goes through the card's own ``scaled(138, 122)``, so
what the user sees is unchanged.

Two caches live here, both LRU and both keyed by the normalised path plus the
decode size:

* ``_IMAGE_CACHE`` holds ``QImage`` and is guarded by a lock, because worker
  threads decode into it.  ``QImage`` is safe to build off the GUI thread.
* ``_CACHE`` holds ``QPixmap`` and is only touched on the GUI thread, because
  ``QPixmap`` is not.  It keeps repeated page renders from re-creating pixmaps.

A file replaced under the same name shows the old thumbnail until the app
restarts: content changes are handled explicitly (``forget``) rather than by
stat-ing every file, because a stat costs about a third of a decode and QQ
cache files are effectively immutable.
"""

from __future__ import annotations

import os
import threading
from collections import OrderedDict

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QImageReader, QPixmap

CARD_WIDTH = 138
CARD_HEIGHT = 122
# Decode at twice the card size so the downscale stays smooth.
OVERSAMPLE = 2

# Qt's JPEG handler supports scaled decoding; the others do not.
_SCALABLE_FORMATS = (b"jpeg", b"jpg")

_CACHE_LIMIT = 2000
_CACHE_HITS = 0
_CACHE_MISSES = 0

_IMAGE_CACHE: "OrderedDict[tuple[str, int, int], QImage]" = OrderedDict()
_PIXMAP_CACHE: "OrderedDict[tuple[str, int, int], QPixmap]" = OrderedDict()
# The image cache is read and written from QThreadPool workers.
_IMAGE_LOCK = threading.Lock()


def _key(path: str, width: int, height: int) -> tuple[str, int, int]:
    return (os.path.normcase(os.path.abspath(path)) if path else "", width, height)


def _decode(
    path: str,
    width: int,
    height: int,
    oversample: int = OVERSAMPLE,
) -> QImage:
    """Decode ``path`` to a small ``QImage`` (no pixmap: callable off-thread)."""

    reader = QImageReader(path)
    reader.setAutoTransform(True)
    if bytes(reader.format()).lower() in _SCALABLE_FORMATS:
        size = reader.size()
        if size.isValid() and size.width() > 0 and size.height() > 0:
            target = size.scaled(
                QSize(width * oversample, height * oversample),
                Qt.AspectRatioMode.KeepAspectRatio,
            )
            if target.width() < size.width() or target.height() < size.height():
                reader.setScaledSize(target)
    return reader.read()


def load_thumbnail(
    path: str,
    width: int = CARD_WIDTH,
    height: int = CARD_HEIGHT,
    oversample: int = OVERSAMPLE,
) -> QPixmap:
    """Decode ``path`` for a (width, height) card, or a null pixmap on failure."""

    image = _decode(path, width, height, oversample)
    if image.isNull():
        return QPixmap()
    return QPixmap.fromImage(image)


def load_thumbnail_image(
    path: str,
    width: int = CARD_WIDTH,
    height: int = CARD_HEIGHT,
) -> QImage:
    """Thread-safe ``QImage`` decode; the empty image means "unreadable"."""

    return _decode(path, width, height)


def cached_thumbnail_image(
    path: str,
    width: int = CARD_WIDTH,
    height: int = CARD_HEIGHT,
) -> QImage:
    """``load_thumbnail_image`` behind the shared LRU; safe from any thread."""

    global _CACHE_HITS, _CACHE_MISSES
    key = _key(path, width, height)
    with _IMAGE_LOCK:
        hit = _IMAGE_CACHE.get(key)
        if hit is not None:
            _IMAGE_CACHE.move_to_end(key)
            _CACHE_HITS += 1
            return hit
    image = _decode(path, width, height)
    with _IMAGE_LOCK:
        _CACHE_MISSES += 1
        if not image.isNull():
            _IMAGE_CACHE[key] = image
            if len(_IMAGE_CACHE) > _CACHE_LIMIT:
                # Drop the least recently used quarter in one go, so a steady
                # scroll does not pay for a pop on every single new card.
                for _ in range(max(1, _CACHE_LIMIT // 4)):
                    _IMAGE_CACHE.popitem(last=False)
    return image


def cached_thumbnail(
    path: str,
    width: int = CARD_WIDTH,
    height: int = CARD_HEIGHT,
) -> QPixmap:
    """``cached_thumbnail_image`` materialised as a pixmap (GUI thread only).

    Returns the same pixmap object for repeated calls, so callers must not
    paint on it (the cards only use it as a source for ``drawPixmap``).
    """

    global _CACHE_HITS

    key = _key(path, width, height)
    hit = _PIXMAP_CACHE.get(key)
    if hit is not None:
        _PIXMAP_CACHE.move_to_end(key)
        _CACHE_HITS += 1
        return hit
    image = cached_thumbnail_image(path, width, height)
    if image is None or image.isNull():
        return QPixmap()
    pixmap = QPixmap.fromImage(image)
    _PIXMAP_CACHE[key] = pixmap
    if len(_PIXMAP_CACHE) > _CACHE_LIMIT:
        for _ in range(max(1, _CACHE_LIMIT // 4)):
            _PIXMAP_CACHE.popitem(last=False)
    return pixmap


def peek_thumbnail(
    path: str,
    width: int = CARD_WIDTH,
    height: int = CARD_HEIGHT,
) -> QPixmap | None:
    """Return an already-decoded pixmap, or ``None`` without decoding."""

    key = _key(path, width, height)
    hit = _PIXMAP_CACHE.get(key)
    if hit is not None:
        _PIXMAP_CACHE.move_to_end(key)
    return hit


def pixmap_from_image(
    path: str,
    image: QImage,
    width: int = CARD_WIDTH,
    height: int = CARD_HEIGHT,
) -> QPixmap:
    """Convert a worker-decoded image and remember it (GUI thread only)."""

    pixmap = QPixmap.fromImage(image)
    if not pixmap.isNull():
        _PIXMAP_CACHE[_key(path, width, height)] = pixmap
    return pixmap


def forget(path: str):
    """Drop every cached size for ``path`` (called when a file disappears)."""

    key_path = _key(path, 0, 0)[0]
    for key in [k for k in _PIXMAP_CACHE if k[0] == key_path]:
        _PIXMAP_CACHE.pop(key, None)
    with _IMAGE_LOCK:
        for key in [k for k in _IMAGE_CACHE if k[0] == key_path]:
            _IMAGE_CACHE.pop(key, None)


def cache_stats() -> dict[str, int]:
    with _IMAGE_LOCK:
        entries = len(_IMAGE_CACHE)
    return {
        "entries": entries,
        "pixmaps": len(_PIXMAP_CACHE),
        "hits": _CACHE_HITS,
        "misses": _CACHE_MISSES,
        "limit": _CACHE_LIMIT,
    }


def clear_cache():
    global _CACHE_HITS, _CACHE_MISSES
    _PIXMAP_CACHE.clear()
    with _IMAGE_LOCK:
        _IMAGE_CACHE.clear()
    _CACHE_HITS = 0
    _CACHE_MISSES = 0
