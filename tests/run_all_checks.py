"""Run every regression script and report a single pass/fail table."""
import os
import subprocess
import sys

try:  # Windows consoles default to GBK, which trips over the check output
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.dirname(os.path.abspath(__file__))
VENV_PY = os.path.join(REPO, ".venv", "Scripts", "python.exe")
PY = VENV_PY if os.path.isfile(VENV_PY) else sys.executable

DEFAULT = [
    "smoke_test.py",
    "selection_check.py",
    "i18n_check.py",
    "scan_check.py",
    "move_check.py",
    "nsfw_check.py",
    "policy_check.py",
    "screenshot_check.py",
    "category_check.py",
    "scan_cache_check.py",
    "cache_ui_check.py",
    "date_widget_check.py",
    "filter_mode_check.py",
    "main_layout_check.py",
    "panel_row_check.py",
    "threshold_check.py",
    "layout_audit.py",
    "extras_check.py",
    "column_ink_check.py",
    "control_strip_check.py",
    "whitelist_check.py",
    "selection_whitelist_check.py",
    "incscan_check.py",
    "hint_check.py",
    "delete_guard_check.py",
    "paging_check.py",
    "sort_check.py",
    "cache_budget_check.py",
    "score_cache_check.py",
    "scan_worker_timing_check.py",
    "thumbs_bench_check.py",
    "preview_batch_check.py",
    "filter_tasks_check.py",
    "parallel_walk_check.py",
]

# These need the real QQ folder / a real window and fail on a clean machine.
# These suites also require the real QQ thumbnails referenced by bench/sample.json.
NEEDS_DATA = [
    "overlap_check.py",
    "layout_rows_check.py",
    "control_strip_check.py",
    "e2e_check.py",
]

names = sys.argv[1:] or DEFAULT
if "--all" in names:
    names = DEFAULT + NEEDS_DATA

failed = []
for name in names:
    path = os.path.join(TESTS, name)
    if not os.path.isfile(path):
        print(f"  MISSING {name}")
        failed.append(name)
        continue
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")

    def run_once():
        return subprocess.run(
            [PY, path],
            cwd=REPO,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=900,
        )

    done = run_once()
    # Qt teardown occasionally access-violates on this machine after the check
    # has already printed its verdict. A crash (anything that is not 0 or the
    # explicit failure code 1) gets one retry; a real assertion failure does not.
    attempts = 1
    while done.returncode not in (0, 1) and attempts < 3:
        print(f"  RETRY {name:<28} crashed with code {done.returncode:#x}")
        done = run_once()
        attempts += 1
    text = done.stdout.decode("utf-8", "replace")
    tail = [line for line in text.strip().splitlines() if line.strip()]
    marker = next(
        (line for line in reversed(tail) if "OK" in line or "FAIL" in line or "PASSED" in line),
        tail[-1] if tail else "",
    )
    status = "PASS" if done.returncode == 0 else "FAIL"
    print(f"  {status}  {name:<28} {marker.strip()[:70]}")
    if done.returncode != 0:
        failed.append(name)
        for line in tail[-12:]:
            print("        |", line)

print()
if failed:
    print("FAILED:", ", ".join(failed))
    sys.exit(1)
print(f"ALL {len(names)} SUITES PASSED")
