# Performance optimization notes

This repository's scan has three separate goals: show a usable result quickly, verify the current folder contents, and persist metadata for the next run. Timing only the directory walk hides both cache I/O and the time until the UI is ready.

## Current instrumentation

- Scan completion shows total elapsed time and the file-cache load, directory-snapshot load, walk, and persistence phases.
- A cached result remains visible while a refresh verifies the folder. The status explicitly says the list is cached; destructive actions are disabled until verification completes.
- `python tools/rebuild_scan_cache.py <image-root> --cache <temporary-db>` measures a full walk, cache loads, an unchanged incremental walk when a complete prior cache exists, and both cache writes. Use a temporary cache to keep the application's normal scan database untouched.
- `python tools/walk_bench.py <image-root> --threads 4 8` compares the sequential walk with a root-parallel walk and a fine-grained work-queue walk. `--verify` walks the same tree twice and compares the sorted path lists, so a threaded walker can be proven equivalent before it is trusted.
- `python tools/thumbs_bench.py <image-root> --limit 200` measures per-thumbnail decode median/P95 on the current system cache state. It does not include widget layout or cold-cache I/O.
- `python tools/cache_read_bench.py <image-root>` reads the existing application cache without modifying it and times file records, directory snapshot, incremental indexes, and month aggregation separately.

## Parallel directory walk

`lib/core.py` walks the subfolders of the scan root with four threads (`SCAN_WALK_THREADS`), each walking one subtree depth-first, and merges the per-subtree results in submission order so the record order stays identical to a single-threaded walk. Progress still counts completed root entries, and a cancellation raised in any walker is re-raised on the caller's thread after the pool drains.

On the real QQ corpus (307k files / 489k directories) the sequential walk took 193.0s; four workers took 93.2–96.4s (about 2.0x); eight and sixteen workers took 107.5s and 107.8s because opening directories in parallel only pays off up to a point on that volume. `tools/walk_bench.py --verify` walked a 10,727-file tree and produced an identical sorted path set, and `tests/parallel_walk_check.py` repeats that comparison on a generated tree (records, order, directory snapshot, quarantine skipping, progress, cancellation).

The fine-grained variant, which queues every directory instead of every root entry, measured the same 93–96s and gives up the root-entry progress contract, so it was not adopted.

## Cache and incremental scan behavior

Cache reads iterate SQLite cursors instead of materializing a second `fetchall()` list. Writes consume `FileRecord` objects in bounded 5,000-row batches and roll back on failure. This reduces temporary Python memory and preserves a previously valid cache on serialization failure. The current cache save still replaces the complete root entry transactionally; it does not yet update only changed rows.

Incremental scanning checks directory mtimes and reuses file records from unchanged directories. If a directory changes, its immediate child names are matched against the saved child index; stale cached children are dropped, and new child folders are scanned. This avoids an extra `stat()` per child before traversal. Any ambiguous or unavailable snapshot still falls back to the normal full scan.

On Windows, an NTFS USN Journal fast path remains a possible future experiment. It is not used because this project has not yet validated journal continuity, overflow, volume changes, permissions, and correct fallback against a full scan. Manual refresh deliberately performs a full verification scan: the real-folder benchmark found the current incremental strategy slower than the full walk, and directory mtimes alone can miss in-place file overwrites.

## Measurements and limitations

Use a fixed folder and temporary cache. Record disk type, warm/cold OS cache, antivirus state, file/directory counts, repeated-run median/P95, and the phase timings above. `rebuild_scan_cache.py --repeat 2` reports cache materialization, index-build, incremental validation, full walk, and write phases separately. Existing real-folder observations vary by run: 310k files / 489k dirs took 204.8–300.7s for a full walk; incremental validation took 331.4s while reusing ~309k cached files. Do not treat those single runs as a stable comparison; benchmark a valid same-root temporary DB, because a mismatched/empty cache can silently skip incremental comparison.

A warm-cache read-only sample of the application database (309,579 file rows / 488,636 directories) took 1.84s to materialize file records, 3.79s for the directory snapshot, 6.40s to build incremental indexes, and 0.33s to aggregate months. The GUI's current full refresh does not load the directory snapshot or build incremental indexes; its cached first view uses the file records and month aggregation. On 200 bounded real images, thumbnail decode median was 5.78ms and P95 was 24.20ms (1.636s total); the sample was taken under the current OS cache state. The default 20-card page was previously synchronous, so the main preview and filter columns now yield after each batch of 8 cards. Filter analysis also submits at most twice the worker count at once, preserves input order, and stops refilling the queue on cancellation. These are single warm-state observations, not stable performance guarantees.

Peak process memory is not reported by the Python benchmark; the project's environment has no `psutil`, and the Windows Python runtime has no `resource` module. Measure process peak working set with an external Windows performance tool if memory is an acceptance criterion.

## Preview page rendering

`python tools/preview_perf.py <image-root>` renders one page of real images at each page size and reports three numbers: how long until the first cards are visible, how long until every card widget exists, and how long until every thumbnail has pixels. `python tools/card_cost_probe.py` breaks a single card down into construction, layout insertion, and `show()`, at increasing page depth.

What the numbers showed:

- Thumbnail decoding was never the problem — painting a finished 1000-card page took ~30 ms.
- Building card widgets was. `card.show()` inside a live scroll area costs more as the page deepens (0.7 ms at card 1, 3.9 ms at card 400), so a fixed "24 cards per event-loop turn" turned into a 300 ms freeze per turn on a 1000-card page, and a full page took ~28 s to appear.
- The cause is layout activation: every added child invalidated the flow layout, and each activation re-positioned every existing card.

The current implementation:

- fills a page inside a fixed time slice (`PreviewPanel.CARD_BUDGET_MS`, 26 ms ≈ 1.5 frames) instead of a fixed card count, so no single turn blocks the window;
- gives the scroll area its final page height up front and places each card on its grid cell by hand (`_place_card`), so filling no longer triggers a full flow-layout pass per card;
- decodes every thumbnail on a `QThreadPool` worker (`ThumbnailJob`) and hands the pixels back through `PreviewPanel.thumbnailReady`, with a two-level cache in `lib/thumbs.py` (`QImage` cache usable from worker threads, `QPixmap` cache for the GUI thread, 2000 entries).

Measured offscreen on 1000 real images, with 20 ms slices: first cards after ~54 ms, all 1000 cards after 14.0 s, all pixels after 28 ms. First paint is what matters for responsiveness — the page stays scrollable while the rest fills in. Offscreen raster paints the whole widget, so absolute fill times overstate a real window, which only paints the visible viewport.

Deleting images does not rebuild the page: `PreviewPanel.drop_paths()` removes the cards that are gone, keeps the rest, and only re-flows the page when the row count actually shrinks.


The E2E suite uses image paths listed in `bench/sample.json`. On a machine without those QQ files, run it explicitly after setting up the sample corpus; it is listed under `NEEDS_DATA` and excluded from the default regression set.
