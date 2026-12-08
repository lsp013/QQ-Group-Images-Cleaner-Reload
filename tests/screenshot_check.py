"""Regression: the "looks like a screen capture" heuristic.

No pretrained model exists for this, so the detector is a weighted mix of cheap
signals.  These tests pin down the arithmetic, the cache, and the two signals
that matter most on this corpus: an exact screen resolution and a flat white
image (documents, message lists).
"""

import os
import sqlite3
import sys
import tempfile

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import screenshots

failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"  PASS  {name}")
    else:
        failures.append(name)
        print(f"  FAIL  {name}   {detail}")


def solid(path, size, color):
    Image.new("RGB", size, color).save(path)


def document(path, size):
    """White page with dark text-like rows: a stand-in for a screenshot."""

    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    for row in range(20, size[1] - 20, 26):
        draw.rectangle([24, row, size[0] - 24, row + 9], fill=(30, 30, 30))
    image.save(path)


def noise(path, size):
    """Fine-grained gradient: a stand-in for a photo."""

    image = Image.new("RGB", size)
    pixels = image.load()
    for y in range(size[1]):
        for x in range(size[0]):
            v = (x * 7 + y * 13) % 256
            pixels[x, y] = (v, (v * 3) % 256, (v * 5) % 256)
    image.save(path)


workdir = tempfile.mkdtemp(prefix="shot_check_")
try:
    print("== signals ==")
    doc = os.path.join(workdir, "doc.png")
    document(doc, (1170, 2532))
    sig = screenshots.analyse(doc)
    check("screen size recognised", sig.screen_hit, f"{sig.width}x{sig.height}")
    check("white coverage high", sig.white >= 0.25, f"white={sig.white}")
    check("flat bands high", sig.flat >= 0.20, f"flat={sig.flat}")
    check("score clears default threshold", sig.score >= screenshots.DEFAULT_THRESHOLD, f"{sig.score}")
    check("reasons explain the score", "screen" in sig.reasons() and "white" in sig.reasons(), str(sig.reasons()))

    photo = os.path.join(workdir, "photo.png")
    noise(photo, (1000, 1000))
    psig = screenshots.analyse(photo)
    check("odd size not a screen", not psig.screen_hit)
    check("photo scores low", psig.score < screenshots.DEFAULT_THRESHOLD, f"{psig.score}")

    game = os.path.join(workdir, "game.png")
    image = Image.new("RGB", (1280, 720))
    draw = ImageDraw.Draw(image)
    for y in range(720):
        draw.line([0, y, 1280, y], fill=(20 + y // 8, 30, 60 + y // 6))
    draw.rectangle([0, 660, 1280, 720], fill=(10, 10, 10))
    draw.rectangle([0, 0, 1280, 18], fill=(15, 15, 15))
    image.save(game)
    gsig = screenshots.analyse(game)
    check("game resolution recognised", gsig.screen_hit, f"{gsig.width}x{gsig.height}")
    check("letterbox bars detected", gsig.bar >= 0.01, f"bar={gsig.bar}")
    check("game score above photo", gsig.score > psig.score, f"{gsig.score} vs {psig.score}")

    print("== score arithmetic ==")
    base = screenshots.ScreenSignals(
        path="x", width=1920, height=1080, screen_hit=False,
        flat=0.0, white=0.0, bar=0.0, ncolors=5000,
    )
    check("no signal scores zero", base.score == 0.0, f"{base.score}")
    only_screen = screenshots.ScreenSignals(
        path="x", width=1920, height=1080, screen_hit=True,
        flat=0.0, white=0.0, bar=0.0, ncolors=5000,
    )
    check("screen alone is weighted", abs(only_screen.score - screenshots.W_SCREEN) < 1e-6,
          f"{only_screen.score}")
    rich = screenshots.ScreenSignals(
        path="x", width=1920, height=1080, screen_hit=True,
        flat=0.9, white=0.9, bar=0.2, ncolors=100,
    )
    check("all signals clamp to 1.0", rich.score == 1.0, f"{rich.score}")
    err = screenshots.ScreenSignals(
        path="x", width=0, height=0, screen_hit=False,
        flat=0.9, white=0.9, bar=0.2, ncolors=10, error="boom",
    )
    check("unreadable file scores zero", err.score == 0.0, f"{err.score}")

    print("== cache ==")
    cache_path = os.path.join(workdir, "cache.sqlite3")
    cache = screenshots.ScreenshotCache(cache_path)
    hits = screenshots.scan_paths([doc, photo, game], cache=cache, threads=2)
    check("scanned all three", len(hits) == 3, str(len(hits)))
    check("cache stored three rows", cache.count() == 3, str(cache.count()))
    first = [h.score for h in hits]
    hits2 = screenshots.scan_paths([doc, photo, game], cache=cache, threads=2)
    second = [h.score for h in hits2]
    check("cached scores identical", first == second, f"{first} vs {second}")

    with open(doc, "ab") as handle:
        handle.write(b"\0\0")
    os.utime(doc, (1, 1))
    reshaped = screenshots.scan_paths([doc], cache=cache, threads=1)
    check("changed file is re-analysed", reshaped and reshaped[0].error == "", str(reshaped[0].error))

    cache.drop([doc])
    check("drop removes the row", cache.count() == 2, str(cache.count()))
    cache.close()

    print("== policy ==")
    class FakeSettings:
        def __init__(self):
            self.data = {}

        def value(self, key, default=None):
            return self.data.get(key, default)

        def setValue(self, key, value):
            self.data[key] = value

        def sync(self):
            pass

    settings = FakeSettings()
    policy = screenshots.load_policy(settings)
    check("default threshold", policy.threshold == screenshots.DEFAULT_THRESHOLD, str(policy.threshold))
    check("nsfw alias matches", policy.nsfw_threshold == policy.threshold)

    policy.threshold = 0.71
    screenshots.save_policy(settings, policy)
    check("threshold persisted", abs(screenshots.load_policy(settings).threshold - 0.71) < 1e-9)

    settings.data[screenshots.SETTINGS_THRESHOLD] = "999"
    check("out of range clamped", screenshots.load_policy(settings).threshold == screenshots.THRESHOLD_MAX)
    settings.data[screenshots.SETTINGS_THRESHOLD] = "abc"
    check("garbage falls back", screenshots.load_policy(settings).threshold == screenshots.DEFAULT_THRESHOLD)
finally:
    import shutil

    shutil.rmtree(workdir, ignore_errors=True)

if failures:
    print(f"\nFAILURES: {failures}")
    raise SystemExit(1)
print("\nSCREENSHOT CHECK OK")
