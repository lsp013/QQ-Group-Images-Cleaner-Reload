"""Functional checks for moving detected images out of the way.

Run:  repo\\.venv\\Scripts\\python.exe repo\\move_check.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from lib.core import (  # noqa: E402
    NSFW_FOLDER_NAME,
    REVIEW_FOLDER_NAME,
    move_files_to_folder,
)

failures = []


def check(name, condition, detail=""):
    print(("  PASS  " if condition else "  FAIL  ") + name + (" " + detail if detail else ""))
    if not condition:
        failures.append(name)


def make_tree(root, count=5):
    src = os.path.join(root, "Image")
    os.makedirs(src, exist_ok=True)
    paths = []
    for i in range(count):
        path = os.path.join(src, f"img{i}.jpg")
        with open(path, "wb") as fh:
            fh.write(b"\xff\xd8\xff\xe0" + bytes([i]) * 64)
        paths.append(path)
    return src, paths


print("== move_files_to_folder ==")
with tempfile.TemporaryDirectory() as tmp:
    src, paths = make_tree(tmp)
    target = os.path.join(tmp, NSFW_FOLDER_NAME)

    progress = []
    result = move_files_to_folder(
        paths, target, lambda cur, total: progress.append((cur, total)), root_path=src
    )
    check("moved all", result.moved_count == len(paths), f"{result.moved_count}/{len(paths)}")
    check("no errors", not result.errors, str(result.errors[:1]))
    check("source empty", not any(os.path.exists(p) for p in paths))
    check("reports source paths", set(result.moved_paths) == set(paths),
          str(result.moved_paths[:1]))
    check("files at target",
          all(os.path.isfile(os.path.join(target, os.path.basename(p))) for p in paths))
    check("target dir created", os.path.isdir(target))
    check("progress reported", len(progress) >= len(paths), f"{len(progress)} callbacks")

    # Moving the same names again must not overwrite the first batch.
    _, paths2 = make_tree(os.path.join(tmp, "second"))
    result2 = move_files_to_folder(
        paths2, target, None, root_path=os.path.join(tmp, "second")
    )
    check("second batch moved", result2.moved_count == len(paths2))
    names = sorted(os.listdir(target))
    check("no overwrite", len(names) == len(paths) + len(paths2), f"{len(names)} files")
    check("collision renamed", any("(1)" in name for name in names),
          ", ".join(names[:3]))

print("== safety ==")
with tempfile.TemporaryDirectory() as root_a, tempfile.TemporaryDirectory() as root_b:
    _, inside = make_tree(root_a)
    outside_src, outside = make_tree(root_b)

    result = move_files_to_folder(
        outside, os.path.join(root_a, REVIEW_FOLDER_NAME),
        root_path=root_a, safety_error_message="outside root",
    )
    check("outside files rejected", result.moved_count == 0 and result.error_count == len(outside),
          f"moved={result.moved_count} errors={result.error_count}")
    check("outside files untouched", all(os.path.exists(p) for p in outside))
    check("safety message used", result.errors and "outside root" in result.errors[0][1],
          result.errors[0][1] if result.errors else "")

    mixed = inside[:2] + outside[:2]
    result = move_files_to_folder(
        mixed, os.path.join(root_a, NSFW_FOLDER_NAME), root_path=root_a
    )
    check("mixed batch moves only allowed files",
          result.moved_count == 2 and result.error_count == 2,
          f"moved={result.moved_count} errors={result.error_count}")

print("== missing / repeat ==")
with tempfile.TemporaryDirectory() as tmp:
    src, paths = make_tree(tmp, 3)
    result = move_files_to_folder(
        paths + [os.path.join(src, "ghost.jpg")], os.path.join(tmp, NSFW_FOLDER_NAME)
    )
    check("missing file counted as error",
          result.moved_count == 3 and result.error_count == 1,
          f"moved={result.moved_count} errors={result.error_count}")

print()
if failures:
    print("MOVE CHECK FAILED: " + ", ".join(failures))
    raise SystemExit(1)
print("MOVE CHECK OK")
