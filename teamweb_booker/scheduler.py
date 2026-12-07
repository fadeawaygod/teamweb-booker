"""Time helpers: Taipei clock, waiting until a moment, retry delays."""
from __future__ import annotations

import time as _time
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Protocol

# Taiwan has no DST, so a fixed offset avoids needing the tzdata package on Windows.
TAIPEI = timezone(timedelta(hours=8), "Asia/Taipei")
MAX_SLEEP_STEP_SECONDS = 30.0


class Clock(Protocol):
    def now(self) -> datetime: ...

    def monotonic(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...


class RandomSource(Protocol):
    def uniform(self, low: float, high: float) -> float: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(TAIPEI)

    def monotonic(self) -> float:
        return _time.monotonic()

    def sleep(self, seconds: float) -> None:
        _time.sleep(seconds)


def next_run_at(now: datetime, run_at: time) -> datetime:
    """Return the next occurrence of run_at (Taipei time) strictly after now."""
    local_now = now.astimezone(TAIPEI)
    candidate = datetime.combine(local_now.date(), run_at, tzinfo=TAIPEI)
    return candidate if candidate > local_now else candidate + timedelta(days=1)


def wait_until(clock: Clock, target: datetime) -> None:
    """Sleep in bounded steps until the clock reaches target."""
    while True:
        remaining = (target - clock.now()).total_seconds()
        if remaining <= 0:
            return
        clock.sleep(min(remaining, MAX_SLEEP_STEP_SECONDS))


@dataclass(frozen=True)
class RetryPolicy:
    max_retries: int
    interval_seconds: float
    jitter_min_seconds: float
    jitter_max_seconds: float

    def next_delay(self, rng: RandomSource) -> float:
        return self.interval_seconds + rng.uniform(self.jitter_min_seconds, self.jitter_max_seconds)
