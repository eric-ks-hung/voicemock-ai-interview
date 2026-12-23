"""In-process sliding-window rate limiter for a single uvicorn worker."""

import time
from threading import Lock


class SlidingWindowLimiter:
    """Track hits per key inside a fixed time window."""

    def __init__(self) -> None:
        self._hits: dict[str, list[float]] = {}
        self._lock = Lock()

    def hit(self, key: str, limit: int, window_seconds: float = 60.0) -> tuple[bool, int]:
        """Record a hit and return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            stamps = [stamp for stamp in self._hits.get(key, []) if stamp > cutoff]
            if len(stamps) >= limit:
                retry_after = max(1, int(window_seconds - (now - stamps[0])) + 1)
                self._hits[key] = stamps
                return False, retry_after
            stamps.append(now)
            self._hits[key] = stamps
            if len(self._hits) > 10000:
                self._hits = {
                    hit_key: hit_stamps
                    for hit_key, hit_stamps in self._hits.items()
                    if hit_stamps and hit_stamps[-1] > cutoff
                }
            return True, 0

    def reset(self) -> None:
        """Clear all recorded hits. Used by tests."""
        with self._lock:
            self._hits.clear()


_limiter = SlidingWindowLimiter()


def get_rate_limiter() -> SlidingWindowLimiter:
    """Return the process-wide rate limiter."""
    return _limiter
