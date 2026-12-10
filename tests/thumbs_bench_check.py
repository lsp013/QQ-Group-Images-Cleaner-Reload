"""Ensure thumbnail benchmark samples only a bounded subset."""
import importlib.util
import os
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO, "tools", "thumbs_bench.py")

with tempfile.TemporaryDirectory(prefix="thumb_sample_") as root:
    for index in range(8):
        with open(os.path.join(root, f"image{index}.jpg"), "wb") as handle:
            handle.write(b"x")
    nested = os.path.join(root, "nested")
    os.makedirs(nested)
    with open(os.path.join(nested, "nested.png"), "wb") as handle:
        handle.write(b"x")
    quarantine = os.path.join(root, "_NSFW")
    os.makedirs(quarantine)
    with open(os.path.join(quarantine, "hidden.jpg"), "wb") as handle:
        handle.write(b"x")

    spec = importlib.util.spec_from_file_location("thumbs_bench", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    # Execute only declarations before argparse parses CLI args.
    source = open(SCRIPT, encoding="utf-8").read()
    namespace = {"__name__": "thumbs_bench_test", "__file__": SCRIPT}
    prefix = source.split("parser = argparse.ArgumentParser", 1)[0]
    exec(compile(prefix, SCRIPT, "exec"), namespace)
    sample = namespace["sample_images"](root, 3)
    assert len(sample) == 3, sample
    assert all(os.path.basename(path) != "hidden.jpg" for path in sample)
    print("THUMB SAMPLE CHECK OK")
