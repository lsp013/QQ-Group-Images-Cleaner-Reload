"""Check bounded scheduling, order, and cancellation behavior."""
import os
import sys
import threading

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from lib.filter_tasks import ordered_filter_map  # noqa: E402

started = []
lock = threading.Lock()
gate = threading.Event()
ready = threading.Event()


def slow(item):
    with lock:
        started.append(item)
        if len(started) >= 3:
            ready.set()
    gate.wait(2)
    return item

cancel = threading.Event()
results = []

def consume():
    for result in ordered_filter_map(slow, range(100), threads=3, cancel=cancel):
        results.append(result)

thread = threading.Thread(target=consume)
thread.start()
try:
    assert ready.wait(1), started
    cancel.set()
finally:
    gate.set()
    thread.join(3)
assert not thread.is_alive(), "canceled scheduler failed to join workers"
with lock:
    assert len(started) <= 6, started
assert results == []

# No-cancel path preserves order and visits all items.
assert list(ordered_filter_map(lambda value: value * 2, range(12), threads=3)) == [
    value * 2 for value in range(12)
]
print("FILTER TASK SCHEDULER CHECK OK")
