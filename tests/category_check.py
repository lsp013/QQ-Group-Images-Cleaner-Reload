"""Regression: model-free categories (long image, GIF, text-heavy)."""

import os
import sys
import tempfile

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import categories

failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"  PASS  {name}")
    else:
        failures.append(name)
        print(f"  FAIL  {name}   {detail}")


workdir = tempfile.mkdtemp(prefix="cat_check_")


def blank(path, size, color=(255, 255, 255)):
    Image.new("RGB", size, color).save(path)


def writing(path, size, lines=26, dark=(25, 25, 25)):
    """Draw text-like rows.

    Real writing covers well under half of a text line, which is what keeps a
    row's *median* at the paper colour.  The bars here mimic that: short marks
    with wide gaps, so the local-median binarisation actually finds strokes.
    """

    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    step = max(12, size[1] // (lines + 2))
    unit = max(3, size[0] // 120)
    for row in range(step, size[1] - step, step):
        x = size[0] // 30
        index = 0
        while x < size[0] - size[0] // 10:
            width = unit * (1 + index % 2)
            draw.rectangle([x, row, x + width, row + max(3, step // 3)], fill=dark)
            x += width + unit * 4
            index += 1
    image.save(path)


def photo(path, size):
    image = Image.new("RGB", size)
    pixels = image.load()
    for y in range(size[1]):
        for x in range(size[0]):
            v = (x * 5 + y * 11) % 256
            pixels[x, y] = (v, (v * 2) % 256, (v * 7) % 256)
    image.save(path)


try:
    tall = os.path.join(workdir, "tall.png")
    blank(tall, (1080, 5000))
    wide = os.path.join(workdir, "wide.png")
    blank(wide, (1920, 1080))
    shot = os.path.join(workdir, "shot.png")
    blank(shot, (1080, 2400))

    print("== long image ==")
    tall_meta = categories.analyse(tall)
    check("tall ratio", abs(tall_meta.ratio - 5000 / 1080) < 1e-6, f"{tall_meta.ratio:.3f}")
    check("wide ratio is landscape", categories.analyse(wide).ratio < 1.0)
    phone = categories.analyse(shot)
    check("phone screenshot ratio", abs(phone.ratio - 2400 / 1080) < 1e-6, f"{phone.ratio:.3f}")
    check(
        "phone sits just under the default cut",
        phone.ratio < categories.LONG_DEFAULT_RATIO,
        f"{phone.ratio:.3f} vs {categories.LONG_DEFAULT_RATIO}",
    )
    check("tall clears the default cut", tall_meta.ratio > categories.LONG_DEFAULT_RATIO)
    policy = categories.Policy()
    check("long threshold is the ratio itself",
          policy.threshold_for(categories.CATEGORY_LONG) == categories.LONG_DEFAULT_RATIO)
    check("score for long is the ratio", categories.score_for(tall_meta, categories.CATEGORY_LONG) > 2.25)

    print("== gif ==")
    gif = os.path.join(workdir, "anim.gif")
    Image.new("P", (64, 64), 0).save(gif)
    check("gif extension detected", categories.is_gif(gif))
    check("gif score one", categories.score_for(categories.Meta(path=gif), categories.CATEGORY_GIF) == 1.0)
    check("png scores zero", categories.score_for(categories.Meta(path=tall), categories.CATEGORY_GIF) == 0.0)
    check("uppercase extension", categories.is_gif(os.path.join(workdir, "X.GIF")))

    print("== text ==")
    docs = os.path.join(workdir, "docs.png")
    writing(docs, (1080, 2400), lines=26)
    net = os.path.join(workdir, "photo.png")
    photo(net, (1080, 2400))
    dark = os.path.join(workdir, "dark.png")
    blank(dark, (1080, 2400), (12, 12, 12))
    tiny = os.path.join(workdir, "tiny.png")
    blank(tiny, (120, 120))

    doc_meta = categories.analyse(docs, need_text=True)
    photo_meta = categories.analyse(net, need_text=True)
    dark_meta = categories.analyse(dark, need_text=True)
    tiny_meta = categories.analyse(tiny, need_text=True)
    print(f"    docs  text={doc_meta.text:.2f} ink={doc_meta.ink:.2f} blank={doc_meta.blank:.2f} bands={doc_meta.bands}")
    print(f"    photo text={photo_meta.text:.2f} ink={photo_meta.ink:.2f} blank={photo_meta.blank:.2f} bands={photo_meta.bands}")
    print(f"    dark  text={dark_meta.text:.2f} ink={dark_meta.ink:.2f} blank={dark_meta.blank:.2f} bands={dark_meta.bands}")
    check("document scores high", doc_meta.text >= categories.TEXT_DEFAULT_THRESHOLD, f"{doc_meta.text}")
    check("texture does not score high", photo_meta.text < 0.5, f"{photo_meta.text}")
    check("all-dark page is not text", dark_meta.text < 0.2, f"{dark_meta.text}")
    check("tiny images skip the decode", tiny_meta.text < 0 and not tiny_meta.error)

    print("== cache ==")
    cache_path = os.path.join(workdir, "cache.sqlite3")
    cache = categories.CategoryCache(cache_path)
    hits = categories.scan_paths([tall, wide, shot], categories.CATEGORY_LONG, cache=cache, threads=2)
    check("scanned three", len(hits) == 3)
    check("cached three", cache.count() == 3, str(cache.count()))
    again = categories.scan_paths([tall, wide, shot], categories.CATEGORY_LONG, cache=cache, threads=2)
    check("cached ratios identical", [h.score for h in hits] == [h.score for h in again])

    # A cached header-only row has text=-1; the text category must compute it.
    text_hits = categories.scan_paths([docs], categories.CATEGORY_TEXT, cache=cache, threads=1)
    check("text computed on a cached row", text_hits[0].score > 0.5, str(text_hits[0].score))
    cache.close()

    print("== gif scan needs no decode ==")
    hits = categories.scan_paths([tall, gif, shot], categories.CATEGORY_GIF, threads=2)
    marked = sorted(h.path for h in hits if h.score >= 0.5)
    check("only the gif is marked", marked == [gif], str(marked))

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
    loaded = categories.load_policy(settings)
    check("default ratio", loaded.long_ratio == categories.LONG_DEFAULT_RATIO)
    check("default text threshold", loaded.text_threshold == categories.TEXT_DEFAULT_THRESHOLD)
    categories.save_policy(settings, categories.Policy(long_ratio=3.0, text_threshold=0.7))
    reloaded = categories.load_policy(settings)
    check("ratio persisted", reloaded.long_ratio == 3.0)
    check("threshold persisted", reloaded.text_threshold == 0.7)
    settings.data[categories.SETTINGS_LONG_RATIO] = "99"
    check("absurd ratio falls back", categories.load_policy(settings).long_ratio == categories.LONG_DEFAULT_RATIO)
    settings.data[categories.SETTINGS_LONG_RATIO] = "abc"
    check("garbage ratio falls back", categories.load_policy(settings).long_ratio == categories.LONG_DEFAULT_RATIO)

    print("== unreadable ==")
    broken = os.path.join(workdir, "broken.jpg")
    with open(broken, "wb") as handle:
        handle.write(b"not an image")
    meta = categories.analyse(broken, need_text=True)
    check("error recorded", bool(meta.error), meta.error)
    check("error scores zero", categories.score_for(meta, categories.CATEGORY_TEXT) == 0.0)
finally:
    import shutil

    shutil.rmtree(workdir, ignore_errors=True)

if failures:
    print(f"\nFAILURES: {failures}")
    raise SystemExit(1)
print("\nCATEGORY CHECK OK")
