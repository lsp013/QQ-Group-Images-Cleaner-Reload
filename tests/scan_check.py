"""Scan must skip the app's own _NSFW / _REVIEW parking lots."""
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from lib.core import (  # noqa: E402
    NSFW_FOLDER_NAME,
    REVIEW_FOLDER_NAME,
    scan_files,
)

failures = []


def check(name, condition, detail=""):
    print(("  PASS  " if condition else "  FAIL  ") + name + (" " + str(detail) if detail else ""))
    if not condition:
        failures.append(name)


tmp = tempfile.mkdtemp(prefix="qq_scan_")
root = os.path.join(tmp, "Image")
for bucket in ("Group2/a", "Group2/b", NSFW_FOLDER_NAME, REVIEW_FOLDER_NAME):
    os.makedirs(os.path.join(root, bucket), exist_ok=True)

live = []
for bucket, count in (("Group2/a", 3), ("Group2/b", 2)):
    for index in range(count):
        path = os.path.join(root, bucket, f"{bucket[-1]}{index}.jpg")
        with open(path, "wb") as fh:
            fh.write(b"\xff\xd8" + b"0" * 32)
        live.append(path)

parked = []
for folder in (NSFW_FOLDER_NAME, REVIEW_FOLDER_NAME):
    for index in range(2):
        path = os.path.join(root, folder, f"parked{index}.jpg")
        with open(path, "wb") as fh:
            fh.write(b"\xff\xd8" + b"1" * 32)
        parked.append(path)

# A non-image file must never show up either.
with open(os.path.join(root, "notes.txt"), "w", encoding="utf-8") as fh:
    fh.write("x")

records = scan_files(root)
paths = {os.path.normcase(record.path) for record in records}

check("live images found", all(os.path.normcase(p) in paths for p in live), f"{len(records)} records")
check("_NSFW skipped", not any(os.path.normcase(p) in paths for p in parked[:2]))
check("_REVIEW skipped", not any(os.path.normcase(p) in paths for p in parked[2:]))
check("exactly the live files plus loose files",
      len(records) == len(live) + 1, f"{len(records)} vs {len(live)} + 1")
# scan_files walks everything; the window keeps only FileRecord.is_image.
text_records = [r for r in records if r.path.lower().endswith(".txt")]
check("non-images reported separately", len(text_records) == 1 and not text_records[0].is_image)

# A folder with a similar name is still scanned.
os.makedirs(os.path.join(root, "_NSFW_backup"), exist_ok=True)
extra = os.path.join(root, "_NSFW_backup", "keep.jpg")
with open(extra, "wb") as fh:
    fh.write(b"\xff\xd8" + b"2" * 32)
records = scan_files(root)
check("similarly named folder still scanned",
      any(os.path.normcase(r.path) == os.path.normcase(extra) for r in records),
      f"{len(records)} records")

# Cancellation still raises.
from lib.core import ScanCanceled  # noqa: E402

try:
    scan_files(root, cancel_token=lambda: True)
    check("cancel raises", False)
except ScanCanceled:
    check("cancel raises", True)

shutil.rmtree(tmp, ignore_errors=True)

print()
if failures:
    print("SCAN CHECK FAILED: " + "; ".join(failures))
    raise SystemExit(1)
print("SCAN CHECK OK")
