"""Run-local admission controls. Count slot outcomes, never billable steps."""
import signal
import threading
from collections import Counter
from contextlib import contextmanager


CONSECUTIVE = 5
WINDOW = 10
MAJORITY = WINDOW // 2 + 1


class CircuitBreaker:
    """Call under the meter lock immediately after publishing a slot."""
    def __init__(self):
        self.failed = set()
        self.early_counts = Counter()

    def record(self, slot, reason):
        if not reason:
            return None
        self.failed.add(slot)
        # A new five-slot sequence must include this slot. An unfinished
        # neighbor is a gap, even if all recent completions were failures.
        for start in range(max(0, slot - CONSECUTIVE + 1), slot + 1):
            if self.failed.issuperset(range(start, start + CONSECUTIVE)):
                return dict(reason="five_consecutive_failures", first_slot=start,
                            last_slot=start + CONSECUTIVE - 1)
        if slot < WINDOW:
            self.early_counts[reason] += 1
            if self.early_counts[reason] >= MAJORITY:
                return dict(reason="same_reason_first_ten", code=reason, count=self.early_counts[reason])
        return None


@contextmanager
def graceful_signals(meter):
    """Do not interrupt a worker, fsync or settlement with an asynchronous exception."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def request_stop(signum, frame):
        # No locking or I/O in the signal handler. Admission observes the
        # flag, and the existing drain path waits for already admitted calls.
        if not meter.stop_reason:
            meter.stop_reason = "SIGINT" if signum == signal.SIGINT else "SIGTERM"

    previous = {}
    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.signal(sig, request_stop)
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
