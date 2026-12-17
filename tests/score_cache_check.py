"""The NSFW score cache must degrade to a no-op when it cannot be opened.

A read-only profile, a sandboxed process, a full disk or a corrupt file all
raise ``sqlite3.OperationalError`` from ``ScoreCache._connection``.  Before
this check existed the exception travelled up through ``detect_many`` and the
whole scan reported an error, which is far worse than losing the cache.
"""

import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from lib import nsfw  # noqa: E402

FAILURES: list[str] = []


def check(condition: bool, label: str) -> None:
    if condition:
        print(f"  ok   {label}")
    else:
        print(f"  FAIL {label}")
        FAILURES.append(label)


def sample(path: str) -> "nsfw.Detection":
    return nsfw.Detection(path, (0.1, 0.2), (0.3,))


print("unopenable cache")
with tempfile.TemporaryDirectory(prefix="score_cache_") as tmp:
    # A file where the parent directory should be: mkdir() fails with OSError.
    blocker = os.path.join(tmp, "blocked")
    with open(blocker, "w", encoding="utf-8") as handle:
        handle.write("not a directory")
    broken = nsfw.ScoreCache(os.path.join(blocker, "cache.sqlite3"))
    check(broken.get("C:/x/none.jpg") is None, "get returns None instead of raising")
    broken.put(sample("C:/x/none.jpg"), (10, 20))
    check(broken.count() == 0, "put on a disabled cache is a no-op")
    broken.commit()
    broken.close()
    check(broken.disabled, "cache reports itself disabled")

print("healthy cache still roundtrips")
with tempfile.TemporaryDirectory(prefix="score_cache_ok_") as tmp:
    good = nsfw.ScoreCache(os.path.join(tmp, "good.sqlite3"))
    detection = sample("C:/x/a.jpg")
    good.put(detection, (100, 200))
    good.commit()
    got = good.get("C:/x/a.jpg", (100, 200))
    check(got is not None and got.path == detection.path, "row roundtrips")
    check(
        len(got.nudenet) == len(detection.nudenet)
        and all(abs(a - b) < 1e-6 for a, b in zip(got.nudenet, detection.nudenet)),
        "nudenet scores survive (float32 precision)",
    )
    check(
        len(got.anime) == len(detection.anime)
        and all(abs(a - b) < 1e-6 for a, b in zip(got.anime, detection.anime)),
        "anime scores survive (float32 precision)",
    )
    check(good.get("C:/x/a.jpg", (999, 1)) is None, "stat key change is a miss")
    check(good.count() == 1, "count sees the row")
    check(not good.disabled, "healthy cache is enabled")
    good.close()

if FAILURES:
    print(f"\n{len(FAILURES)} FAILURE(S):")
    for failure in FAILURES:
        print(f"  - {failure}")
    raise SystemExit(1)
print("\nSCORE CACHE CHECK OK")
