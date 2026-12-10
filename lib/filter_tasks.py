"""Ordered, bounded submission for image filters."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import islice


def ordered_filter_map(work, items, *, threads, cancel=None):
    """Yield results in input order and discard queued work on cancellation."""
    if threads < 1:
        raise ValueError("threads must be at least 1")
    remaining = iter(items)
    pool = ThreadPoolExecutor(max_workers=threads)
    pending = deque()
    try:
        for item in islice(remaining, 2 * threads):
            if cancel is not None and cancel.is_set():
                return
            pending.append(pool.submit(work, item))

        while pending:
            if cancel is not None and cancel.is_set():
                return
            result = pending.popleft().result()
            if cancel is not None and cancel.is_set():
                return
            yield result
            if cancel is not None and cancel.is_set():
                return
            for item in islice(remaining, 1):
                pending.append(pool.submit(work, item))
    finally:
        for future in pending:
            future.cancel()
        # Join started tasks before the caller commits or closes their cache.
        pool.shutdown(wait=True, cancel_futures=True)
