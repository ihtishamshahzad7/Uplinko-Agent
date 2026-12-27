"""Small in-process sliding-window limiter (the API runs as one process; nginx limits per IP as well)."""
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException


class Limiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window: int) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and q[0] < now - window:
                q.popleft()
            if len(q) >= limit:
                raise HTTPException(429, "Too many attempts. Wait a few minutes and try again.")
            q.append(now)
            if len(self._hits) > 10000:
                self._hits = defaultdict(deque, {k: v for k, v in self._hits.items() if v and v[-1] > now - 900})

    def clear(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


limiter = Limiter()
