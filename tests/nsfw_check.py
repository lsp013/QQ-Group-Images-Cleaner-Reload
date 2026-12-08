"""Headless checks for the NSFW engine and dialog.

Run:  repo\\.venv\\Scripts\\python.exe repo\\nsfw_check.py
"""
import json
import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(REPO)
sys.path.insert(0, REPO)

from PySide6.QtWidgets import QApplication  # noqa: E402

from lib import nsfw  # noqa: E402

failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"  PASS  {name} {detail}")
    else:
        print(f"  FAIL  {name} {detail}")
        failures.append(name)


def sample_paths(limit=40):
    for candidate in (
        os.path.join(ROOT, "bench", "sample.json"),
        os.path.join(REPO, "bench", "sample.json"),
    ):
        if os.path.isfile(candidate):
            with open(candidate, encoding="utf-8") as fh:
                paths = json.load(fh)["paths"]
            return [p for p in paths if os.path.isfile(p)][:limit]
    return []


print("== scoring arithmetic ==")
nn_scores = [0.0] * 18
nn_scores[3] = 0.90  # FEMALE_BREAST_EXPOSED
an_scores = [0.0] * 7
an_scores[1] = 0.80  # nipple

d_nn = nsfw.Detection("x.jpg", tuple(nn_scores), ())
d_an = nsfw.Detection("x.jpg", (), tuple(an_scores))
d_both = nsfw.Detection("x.jpg", tuple(nn_scores), tuple(an_scores))

check("nudenet weighs 0.9", abs(nsfw.model_score(nn_scores, nsfw.NUDENET_CLASSES,
                                                nsfw.DEFAULT_NUDENET_WEIGHTS) - 0.9) < 1e-6)
check("anime weighs 0.85*0.8", abs(nsfw.model_score(an_scores, nsfw.ANIME_CLASSES,
                                                    nsfw.DEFAULT_ANIME_WEIGHTS) - 0.68) < 1e-6)

j_both = nsfw.judge(d_both, nsfw.MODEL_BOTH)
j_nn = nsfw.judge(d_both, nsfw.MODEL_NUDENET)
j_an = nsfw.judge(d_both, nsfw.MODEL_ANIME)
check("both = max(0.90, 0.68)", abs(j_both.score - 0.9) < 1e-6, f"score={j_both.score:.3f}")
check("both verdict nsfw", j_both.verdict == nsfw.VERDICT_NSFW)
check("nudenet only = 0.90", abs(j_nn.score - 0.9) < 1e-6)
check("anime only = 0.68 -> nsfw", j_an.verdict == nsfw.VERDICT_NSFW, f"score={j_an.score:.3f}")

# Only-anime detection must still be flagged when the anime model fires alone.
j_an_only = nsfw.judge(d_an, nsfw.MODEL_BOTH)
check("anime alone still judged", abs(j_an_only.score - 0.68) < 1e-6, j_an_only.verdict)

# Zero-weight classes must never contribute.
face_only = [0.0] * 18
face_only[1] = 1.0  # FACE_FEMALE
check("face ignored", nsfw.model_score(face_only, nsfw.NUDENET_CLASSES,
                                       nsfw.DEFAULT_NUDENET_WEIGHTS) == 0.0)

print("== engine on real files ==")
paths = sample_paths(40)
if not paths:
    print("  SKIP  no sample images found")
else:
    with tempfile.TemporaryDirectory() as tmp:
        cache = nsfw.ScoreCache(os.path.join(tmp, "cache.sqlite3"))
        engine = nsfw.NsfwEngine(model=nsfw.MODEL_BOTH, cache=cache, threads=4)
        engine._ensure_sessions()

        t0 = time.perf_counter()
        results = engine.detect_many(paths)
        first = time.perf_counter() - t0
        check("all images judged", len(results) == len(paths), f"{len(results)} results")
        check("no detection errors", all(r.detection.ok for r in results),
              f"errors={sum(1 for r in results if not r.detection.ok)}")
        check("cache populated", cache.count() == len(paths), f"rows={cache.count()}")

        t0 = time.perf_counter()
        cached = engine.detect_many(paths)
        second = time.perf_counter() - t0
        check("cached run is faster", second < first * 0.6,
              f"{first * 1000:.0f}ms -> {second * 1000:.0f}ms")
        same = all(
            abs(a.score - b.score) < 1e-6
            for a, b in zip(results, cached)
            if a.detection.ok and b.detection.ok
        )
        check("cache returns identical scores", same)

        # Switching the model re-judges without new inference.
        nn_only = [nsfw.judge(r.detection, nsfw.MODEL_NUDENET) for r in results]
        an_only = [nsfw.judge(r.detection, nsfw.MODEL_ANIME) for r in results]
        t0 = time.perf_counter()
        both = [nsfw.judge(r.detection, nsfw.MODEL_BOTH) for r in results]
        rej_time = time.perf_counter() - t0
        check("re-judge is fast", rej_time < 0.05, f"{rej_time * 1000:.1f}ms for {len(both)}")
        check(
            "both >= each single model",
            all(
                b.score >= max(n.score, a.score) - 1e-6
                for b, n, a in zip(both, nn_only, an_only)
            ),
        )
        changed = sum(1 for n, a in zip(nn_only, an_only) if abs(n.score - a.score) > 1e-6)
        check("models disagree on some images", changed > 0, f"{changed}/{len(both)}")

        print("   sample top scores (both model):")
        for item in sorted(both, key=lambda x: -x.score)[:5]:
            reasons = ", ".join(f"{n}={v:.2f}" for n, v in item.reasons[:2])
            print(f"     {item.score:.2f} {item.verdict:<6} {reasons}  {os.path.basename(item.path)[:38]}")
        engine.close()

    # Missing model directory must raise a clear error.
    try:
        bad = nsfw.NsfwEngine(model_dir=os.path.join(ROOT, "nope"), model=nsfw.MODEL_BOTH)
        bad._ensure_sessions()
        check("missing model raises", False)
    except nsfw.NsfwError as exc:
        check("missing model raises", "missing model file" in str(exc), str(exc)[:60])

print("== filter view (offscreen) ==")
app = QApplication.instance() or QApplication(sys.argv)

from lib.core import FileRecord, MoveResult  # noqa: E402
from lib.FilterView import FilterModeView  # noqa: E402


class FakeSettings:
    def __init__(self):
        self.store = {}

    def value(self, key, default=None, type=None):
        return self.store.get(key, default)

    def setValue(self, key, value):
        self.store[key] = value


class FakeApp:
    lang = "zh"
    root_path = os.path.dirname(paths[0]) if paths else ""
    settings = FakeSettings()
    removed = []

    def i18n(self, key, *args, **kwargs):
        from lib.i18n import I18N_STRINGS

        return I18N_STRINGS["zh"].get(key, key).format(*args, **kwargs)

    def open_path(self, path):
        pass

    def open_folder(self, path):
        pass

    def remove_deleted_paths(self, moved):
        self.removed.extend(moved)

    def delete_image_paths(self, paths, on_finished=None):
        pass

    def apply_filter_hits(self, records, hits, policy):
        pass


if paths:
    records = [
        FileRecord(p, os.path.getsize(p), 0.0, 0.0, 0.0) for p in paths[:12]
    ]
    fake = FakeApp()
    view = FilterModeView(fake)
    view.update_language()
    view.prepare(records, None)
    check("view builds both columns", len(view.columns()) == 2)

    # Feed the raw detections straight in, the same way a finished scan does.
    hits = {}
    for item in results[:12]:
        hits[item.path] = item.score
    view.set_results(records, hits, view.current_policy())
    total_rows = len(view.nsfw_column.records) + len(view.sfw_column.records)
    check("all judged images land in a column", total_rows == len(hits),
          f"{total_rows}/{len(hits)}")
    check("columns split by threshold",
          all(score >= view.current_policy().nsfw_threshold
              for score in (view.hits[p] for p in [r.path for r in view.nsfw_column.records])),
          f"flagged={len(view.nsfw_column.records)}")

    # Changing the threshold re-splits without re-running the models.
    before = len(view.nsfw_column.records)
    view.threshold_spin.setValue(0.99)
    after = len(view.nsfw_column.records)
    check("raising the threshold empties the flagged column",
          after == 0 and before >= 0, f"{before} -> {after}")
    view.threshold_spin.setValue(0.05)
    check("lowering it brings images back", len(view.nsfw_column.records) >= before)

    # Selection is per column and feeds delete.
    view.nsfw_column.select_all()
    picked = view.nsfw_column.selected_paths
    check("select all in the flagged column", len(picked) == len(view.nsfw_column.records),
          f"{len(picked)}")
    view.nsfw_column.clear_selection()
    check("clear selection", view.nsfw_column.selected_paths == set())

    # A moved/deleted image leaves its column but keeps the scope list.
    victim = records[0].path
    view.set_results(records, {p: 0.9 for p in paths[:12]}, view.current_policy())
    flagged_before = len(view.nsfw_column.records)
    view.drop_paths([victim])
    check("dropped image leaves its column",
          victim not in [r.path for r in view.nsfw_column.records],
          f"{flagged_before} -> {len(view.nsfw_column.records)}")
    check("dropped image leaves the scope", victim not in
          [r.path for r in view.all_records], f"{len(view.all_records)}")
    view.close()

print("== worker thread ==")
from PySide6.QtCore import QThreadPool  # noqa: E402

from lib.workers import NsfwWorker  # noqa: E402

if paths:
    pool = QThreadPool()
    worker = NsfwWorker(
        paths[:20],
        policy=nsfw.make_policy(
            nsfw.MODEL_BOTH,
            nsfw.DEFAULT_NSFW_THRESHOLD,
            nsfw.DEFAULT_REVIEW_THRESHOLD,
        ),
        threads=2,
        cache_path=os.path.join(tempfile.gettempdir(), "nsfw_check_worker.sqlite3"),
    )
    seen = {"progress": [], "judged": None, "canceled": False, "error": None}
    worker.signals.progress.connect(lambda c, t: seen["progress"].append((c, t)))
    worker.signals.finished.connect(lambda items: seen.__setitem__("judged", items))
    worker.signals.canceled.connect(lambda: seen.__setitem__("canceled", True))
    worker.signals.error.connect(lambda d: seen.__setitem__("error", d))
    pool.start(worker)

    deadline = time.time() + 120
    while seen["judged"] is None and seen["error"] is None and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)

    check("worker finished", seen["judged"] is not None, f"error={seen['error']}")
    check("worker emitted progress", len(seen["progress"]) >= 20, f"{len(seen['progress'])} events")
    check("worker kept raw detections", len(worker.detections) == 20, f"{len(worker.detections)}")
    if seen["judged"]:
        check("worker keeps input order",
              [item.path for item in seen["judged"]] == list(paths[:20]))

    # Cancelling a running scan must report canceled, not finished.
    slow = NsfwWorker(
        paths[:60],
        policy=nsfw.make_policy(
            nsfw.MODEL_BOTH,
            nsfw.DEFAULT_NSFW_THRESHOLD,
            nsfw.DEFAULT_REVIEW_THRESHOLD,
        ),
        threads=1,
        model_dir=nsfw.DEFAULT_MODEL_DIR,
        cache_path=os.path.join(tempfile.gettempdir(), "nsfw_check_cancel.sqlite3"),
    )
    state = {"finished": False, "canceled": False, "error": None}
    slow.signals.finished.connect(lambda items: state.__setitem__("finished", True))
    slow.signals.canceled.connect(lambda: state.__setitem__("canceled", True))
    slow.signals.error.connect(lambda d: state.__setitem__("error", d))
    pool.start(slow)
    time.sleep(0.15)
    slow.cancel()
    deadline = time.time() + 120
    while not (state["finished"] or state["canceled"] or state["error"]) and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    check("cancel path reports canceled", state["canceled"] and not state["finished"],
          str(state))
    pool.waitForDone(30000)

print()
if failures:
    print(f"NSFW CHECK FAILED: {', '.join(failures)}")
    raise SystemExit(1)
print("NSFW CHECK OK")
