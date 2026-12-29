"""In-process background work and request throttling.

Both live in memory, so they assume one API process. Jobs lost to a restart are marked as failed
at startup (workflow.recover_interrupted) and can be retried.
"""

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol


class JobRunner(Protocol):
    def submit(self, job: Callable[[], None]) -> object: ...


class ThreadJobRunner:
    """A dedicated pool, so slow LLM calls can't use up the threads that serve requests."""

    def __init__(self, workers: int):
        self._pool = ThreadPoolExecutor(max(1, workers), thread_name_prefix="analysis")

    def submit(self, job: Callable[[], None]) -> object:
        return self._pool.submit(job)

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


class RateLimiter:
    """At most `limit` calls per key in a sliding window. A limit of 0 turns it off."""

    def __init__(
        self, limit: int, window_s: float = 60.0, clock: Callable[[], float] = time.monotonic
    ):
        self._limit = limit
        self._window = window_s
        self._clock = clock
        self._lock = threading.Lock()
        self._calls: dict[str, deque[float]] = {}

    def retry_after(self, key: str) -> int | None:
        """Record a call. Returns None if allowed, else the seconds to wait."""
        if self._limit <= 0:
            return None
        with self._lock:
            now = self._clock()
            for k in [k for k, calls in self._calls.items() if calls[-1] <= now - self._window]:
                del self._calls[k]
            calls = self._calls.setdefault(key, deque())
            while calls and calls[0] <= now - self._window:
                calls.popleft()
            if len(calls) >= self._limit:
                return max(1, math.ceil(calls[0] + self._window - now))
            calls.append(now)
            return None
