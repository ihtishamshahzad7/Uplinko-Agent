"""Waiting line for the AI and speech models.

The models work on one request at a time. The line is fair: each person has at most a few places, and the people who wait take turns, so
that many questions of one person never stand in front of the single question of another."""
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException


class FairQueue:
    def __init__(self, what: str, slots: int = 1, per_user: int = 3, total: int = 24, max_wait: float = 300):
        self.what, self.slots, self.per_user, self.total, self.max_wait = what, slots, per_user, total, max_wait
        self._cond = threading.Condition()
        self._waiting: dict[int, deque[object]] = {}
        self._served: dict[int, float] = {}           # who had a turn, and when; the next turn goes to whoever waits longest for one
        self._mine: dict[int, int] = {}               # waiting and running requests of each person
        self._running = 0

    def _next(self) -> object | None:
        if not self._waiting or self._running >= self.slots:
            return None
        return self._waiting[min(self._waiting, key=lambda u: self._served.get(u, 0.0))][0]

    def _leave_line(self, user: int, ticket: object) -> None:
        q = self._waiting[user]
        q.remove(ticket)
        if not q:
            del self._waiting[user]

    @contextmanager
    def turn(self, user: int) -> Iterator[None]:
        ticket, until = object(), time.monotonic() + self.max_wait
        with self._cond:
            if self._mine.get(user, 0) >= self.per_user:
                raise HTTPException(429, f"{self.per_user} of your requests are already waiting for {self.what}. Wait for an answer, then try again.")
            if sum(map(len, self._waiting.values())) >= self.total:
                raise HTTPException(503, f"Too many people are waiting for {self.what}. Try again in a few minutes.")
            self._mine[user] = self._mine.get(user, 0) + 1
            self._waiting.setdefault(user, deque()).append(ticket)
            while self._next() is not ticket:
                left = until - time.monotonic()
                if left <= 0 or not self._cond.wait(left) and self._next() is not ticket:
                    self._leave_line(user, ticket)
                    self._done(user)
                    raise HTTPException(503, f"The waiting time for {self.what} was too long. Try again later.")
            self._leave_line(user, ticket)
            t = time.monotonic()
            self._served = {u: at for u, at in self._served.items() if at > t - 900} | {user: t}
            self._running += 1
            self._cond.notify_all()
        try:
            yield
        finally:
            with self._cond:
                self._running -= 1
                self._done(user)

    def _done(self, user: int) -> None:
        self._mine[user] -= 1
        if not self._mine[user]:
            del self._mine[user]
        self._cond.notify_all()

    def state(self) -> dict[str, int]:
        with self._cond:
            return {"running": self._running, "waiting": sum(map(len, self._waiting.values()))}


# Together fewer places than the process has threads (40), so that it can always answer "busy".
model = FairQueue("the AI", total=24)
speech = FairQueue("speech recognition", total=8)
