"""Test doubles for the booker."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from teamweb_booker.client import Availability, CheckResult, LoginResult, ReserveForm, ReserveResult
from teamweb_booker.models import Slot


class FakeClock:
    def __init__(self, start: datetime) -> None:
        self.current = start
        self.elapsed = 0.0
        self.sleeps: list[float] = []

    def now(self) -> datetime:
        return self.current

    def monotonic(self) -> float:
        return self.elapsed

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.elapsed += seconds
        self.current += timedelta(seconds=seconds)


class FixedRandom:
    def __init__(self, value: float) -> None:
        self.value = value

    def uniform(self, low: float, high: float) -> float:
        return self.value


@dataclass
class FakeClient:
    """Scriptable client. availability_by_attempt[i] is returned for the i-th query of each court."""

    clock: FakeClock
    availability_by_attempt: list[dict[str, list[Slot]]] = field(default_factory=list)
    login_results: list[LoginResult] = field(default_factory=lambda: [LoginResult(True, "")])
    reserve_failures: set[tuple[str, int]] = field(default_factory=set)
    check_denials: set[tuple[str, int]] = field(default_factory=set)
    events: list[tuple] = field(default_factory=list)
    _query_counts: dict[str, int] = field(default_factory=dict)

    def skip_next_request_delay(self) -> None:
        self.events.append(("skip_delay", self.clock.now()))

    def fetch_captcha(self) -> bytes:
        self.events.append(("captcha", self.clock.now()))
        return b"png"

    def login(self, username: str, password: str, code: str) -> LoginResult:
        self.events.append(("login", self.clock.now(), code))
        return self.login_results.pop(0) if len(self.login_results) > 1 else self.login_results[0]

    def fetch_reserve_form(self, location_id: str, slot: Slot, day: date) -> ReserveForm:
        self.events.append(("form", self.clock.now()))
        return ReserveForm("tok", "123")

    def get_availability(self, location_id: str, court_id: str, day: date) -> Availability:
        count = self._query_counts.get(court_id, 0)
        self._query_counts[court_id] = count + 1
        self.events.append(("query", court_id, self.clock.now(), day))
        index = min(count, len(self.availability_by_attempt) - 1)
        data = self.availability_by_attempt[index] if self.availability_by_attempt else {}
        return Availability(reserving_end=day, slots=list(data.get(court_id, [])))

    def check_allow_booking(self, location_id: str, slot: Slot, day: date) -> CheckResult:
        self.events.append(("check", slot.court_id, slot.label, self.clock.now()))
        allowed = (slot.court_id, slot.start) not in self.check_denials
        return CheckResult(allowed, "" if allowed else "denied")

    def reserve(self, location_id: str, slot: Slot, day: date, form: ReserveForm) -> ReserveResult:
        self.events.append(("reserve", slot.court_id, slot.label, self.clock.now()))
        key = (slot.court_id, slot.start)
        if key in self.reserve_failures:
            return ReserveResult(False, "", "taken")
        return ReserveResult(True, f"LUID-{slot.court_id}-{slot.start_text}", "")

    def queried_courts(self) -> list[str]:
        return [e[1] for e in self.events if e[0] == "query"]

    def query_times(self, court: str) -> list[datetime]:
        return [e[2] for e in self.events if e[0] == "query" and e[1] == court]

    def request_times(self) -> list[datetime]:
        return [e[-1] if e[0] != "query" else e[2] for e in self.events if e[0] in {"query", "check", "reserve"}]

    def reserved(self) -> list[tuple[str, str]]:
        return [(e[1], e[2]) for e in self.events if e[0] == "reserve"]


class FakeSolver:
    def __init__(self, codes: list[str] | None = None) -> None:
        self.codes = codes or ["ab12"]

    def solve(self, image: bytes) -> str:
        return self.codes.pop(0) if len(self.codes) > 1 else self.codes[0]
