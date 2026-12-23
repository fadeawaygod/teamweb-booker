"""Booking orchestration: login, wait for opening time, book with retries."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable, Mapping, Protocol, Sequence

import requests

from .client import (
    ApiError,
    Availability,
    CheckResult,
    LoginResult,
    ReserveForm,
    ReserveResult,
    SessionExpiredError,
)
from .config import Config
from .models import BookedSlot, BookingOutcome, OutcomeStatus, Plan, Slot, format_hhmm
from .planner import build_plans, remaining_intervals
from .scheduler import Clock, RandomSource, RetryPolicy, wait_until

logger = logging.getLogger(__name__)

CAPTCHA_LENGTH = 4
FORM_MIN_AGE_SECONDS = 3.0  # the site enables the submit button 2.5s after agreeing
INVALID_OCR_RETRY_DELAY_SECONDS = 0.5
PREFETCH_ATTEMPTS = 3
PREFETCH_RETRY_DELAY_SECONDS = 2.0
RETRYABLE_LOGIN_MESSAGES = ("驗證碼錯誤", "請登入以獲得更佳體驗")
DRY_RUN_LUID = "DRY-RUN"

SlotKey = tuple[str, int]


class LoginFailedError(RuntimeError):
    """Raised when login cannot be completed."""


class BookingClient(Protocol):
    def skip_next_request_delay(self) -> None: ...
    def fetch_captcha(self) -> bytes: ...
    def login(self, username: str, password: str, captcha_code: str) -> LoginResult: ...
    def fetch_reserve_form(self, location_id: str, slot: Slot, day: date) -> ReserveForm: ...
    def get_availability(self, location_id: str, court_id: str, day: date) -> Availability: ...
    def check_allow_booking(self, location_id: str, slot: Slot, day: date) -> CheckResult: ...
    def reserve(self, location_id: str, slot: Slot, day: date, form: ReserveForm) -> ReserveResult: ...


class CaptchaSolver(Protocol):
    def solve(self, image: bytes) -> str: ...


Unit = list[BookedSlot]  # slots booked for one requested court


@dataclass
class _BookingState:
    """Booking progress. All units share the same time window, fixed by the first booked slot."""

    court_count: int
    window: tuple[int, int] | None = None
    units: list[Unit] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.units:
            self.units = [[] for _ in range(self.court_count)]

    def remaining(self, unit: Unit) -> list[tuple[int, int]]:
        if self.window is None:
            return []
        return remaining_intervals(*self.window, [b.slot for b in unit])

    def unit_complete(self, unit: Unit) -> bool:
        return self.window is not None and not self.remaining(unit)

    @property
    def complete(self) -> bool:
        return all(self.unit_complete(unit) for unit in self.units)

    @property
    def booked(self) -> list[BookedSlot]:
        return [booked for unit in self.units for booked in unit]

    def booked_keys(self) -> set[SlotKey]:
        return {(b.slot.court_id, b.slot.start) for b in self.booked}


@dataclass
class _AttemptContext:
    """Per-attempt scratch data: which courts were queried and which slots failed."""

    available: dict[str, list[Slot]] = field(default_factory=dict)
    failed: set[SlotKey] = field(default_factory=set)


class Booker:
    def __init__(
        self,
        client: BookingClient,
        solver: CaptchaSolver,
        config: Config,
        clock: Clock,
        rng: RandomSource,
        dry_run: bool = False,
        on_login_success: Callable[[], None] | None = None,
    ) -> None:
        self.on_login_success = on_login_success  # invoked once, after the first successful login
        self._login_reported = False
        self._client = client
        self._solver = solver
        self._config = config
        self._target = config.target
        self._clock = clock
        self._rng = rng
        self._dry_run = dry_run
        self._retry = RetryPolicy(
            max_retries=config.retry.max_retries,
            interval_seconds=config.retry.interval_seconds,
            jitter_min_seconds=config.retry.jitter_min_seconds,
            jitter_max_seconds=config.retry.jitter_max_seconds,
        )
        self._form: ReserveForm | None = None
        self._form_ready_at: datetime | None = None

    def run(self, run_at: datetime | None) -> BookingOutcome:
        """Book the configured target. run_at=None means start immediately."""
        day = self._target_day(run_at or self._clock.now())
        logger.info("Target date %s, location %s, courts %s", day, self._target.location_id, self._target.courts)
        schedule = self._config.schedule

        if run_at is not None:
            login_lead = schedule.login_lead_seconds + self._rng.uniform(0.0, schedule.login_jitter_max_seconds)
            login_at = run_at - timedelta(seconds=login_lead)
            logger.info("Waiting until %s to start login preparation (%.2fs before opening)", login_at, login_lead)
            wait_until(self._clock, login_at)
        self._login()

        if run_at is not None:
            wait_until(self._clock, run_at - timedelta(seconds=schedule.prefetch_lead_seconds))
        self._prefetch_form(day)

        start_at = self._form_ready_at if run_at is None else max(run_at, self._form_ready_at)
        logger.info("Booking starts at %s", start_at)
        wait_until(self._clock, start_at)
        if run_at is not None:
            self._client.skip_next_request_delay()
        return self._book_with_retries(day)

    # ---- preparation ----------------------------------------------------

    def _target_day(self, reference: datetime) -> date:
        return self._target.date or reference.date() + timedelta(days=self._target.days_ahead)

    def _login(self) -> None:
        attempts = self._config.login.max_attempts
        for attempt in range(1, attempts + 1):
            try:
                code = self._solver.solve(self._client.fetch_captcha())
                if len(code) != CAPTCHA_LENGTH:
                    logger.warning("Login %d/%d: OCR result %r is invalid, refreshing captcha", attempt, attempts, code)
                    self._clock.sleep(INVALID_OCR_RETRY_DELAY_SECONDS)
                    continue
                result = self._client.login(self._config.account.username, self._config.account.password, code)
            except (requests.RequestException, ApiError) as exc:
                logger.warning("Login %d/%d: request failed: %s", attempt, attempts, exc)
                self._clock.sleep(self._config.login.retry_delay_seconds)
                continue

            if result.success:
                logger.info("Login succeeded")
                self._report_login_success()
                return
            if result.message not in RETRYABLE_LOGIN_MESSAGES:
                raise LoginFailedError(f"Login rejected: {result.message}")
            logger.warning("Login %d/%d: %s", attempt, attempts, result.message)
            if attempt < attempts:
                self._clock.sleep(self._config.login.retry_delay_seconds)
        raise LoginFailedError(f"Login failed after {attempts} attempts")

    def _report_login_success(self) -> None:
        if self._login_reported or self.on_login_success is None:
            return
        self._login_reported = True
        try:
            self.on_login_success()
        except Exception as exc:  # a failing side effect must never abort the booking
            logger.warning("Login success callback failed: %s", exc)

    def _prefetch_form(self, day: date) -> None:
        start = self._target.start_times[0]
        probe = Slot(self._target.courts[0], start, start + 60)
        for attempt in range(1, PREFETCH_ATTEMPTS + 1):
            try:
                self._form = self._client.fetch_reserve_form(self._target.location_id, probe, day)
                self._form_ready_at = self._clock.now() + timedelta(seconds=FORM_MIN_AGE_SECONDS)
                logger.info("Reserve form tokens obtained")
                return
            except (requests.RequestException, ApiError) as exc:
                logger.warning("Fetching reserve form %d/%d failed: %s", attempt, PREFETCH_ATTEMPTS, exc)
                if attempt < PREFETCH_ATTEMPTS:
                    self._clock.sleep(PREFETCH_RETRY_DELAY_SECONDS)
        raise ApiError("Unable to obtain reserve form tokens")

    # ---- booking --------------------------------------------------------

    def _book_with_retries(self, day: date) -> BookingOutcome:
        state = _BookingState(court_count=self._target.court_count)
        total_attempts = 1 + self._retry.max_retries
        for attempt in range(1, total_attempts + 1):
            if attempt > 1:
                delay = self._retry.next_delay(self._rng)
                logger.info("Retrying in %.2fs", delay)
                self._clock.sleep(delay)
            logger.info("Attempt %d/%d", attempt, total_attempts)
            try:
                self._attempt(day, state)
            except SessionExpiredError:
                logger.warning("Session expired, logging in again")
                self._relogin(day)
            except (requests.RequestException, ApiError) as exc:
                logger.warning("Attempt %d failed: %s", attempt, exc)
            if state.complete:
                return BookingOutcome(OutcomeStatus.SUCCESS, tuple(state.booked), "All slots booked")

        if state.booked:
            booked_units = sum(1 for unit in state.units if unit)
            message = f"Only part was booked ({booked_units}/{state.court_count} court(s) started)"
            return BookingOutcome(OutcomeStatus.PARTIAL, tuple(state.booked), message)
        return BookingOutcome(OutcomeStatus.FAILED, (), "No slot could be booked")

    def _relogin(self, day: date) -> None:
        try:
            self._login()
            self._prefetch_form(day)
            wait_until(self._clock, self._form_ready_at)
        except (LoginFailedError, ApiError, requests.RequestException) as exc:
            logger.error("Re-login failed: %s", exc)

    def _attempt(self, day: date, state: _BookingState) -> None:
        ctx = _AttemptContext()
        for index, unit in enumerate(state.units, start=1):
            if state.unit_complete(unit):
                continue
            logger.info("Court %d/%d", index, state.court_count)
            self._fill_unit(day, state, unit, ctx)
            if state.window is None:
                return  # nothing bookable for the first court; later courts cannot do better

    def _fill_unit(self, day: date, state: _BookingState, unit: Unit, ctx: _AttemptContext) -> None:
        if not unit:
            self._book_same_court_while_querying(day, state, unit, ctx)
        if not unit:
            self._book_best_known_plan(day, state, unit, ctx)
        if unit and not state.unit_complete(unit):
            self._fill_gaps(day, state, unit, ctx)

    def _book_same_court_while_querying(
        self, day: date, state: _BookingState, unit: Unit, ctx: _AttemptContext
    ) -> None:
        """Walk courts in order (querying unknown ones); book as soon as one court has the whole block."""
        for court in self._target.courts:
            if court not in ctx.available:
                ctx.available[court] = self._query_court(court, day)
            usable = self._usable(state, ctx)
            plans = build_plans(
                {court: usable.get(court, [])},
                [court],
                self._candidate_start_times(state),
                self._duration(state),
                allow_split_courts=False,
            )
            for plan in plans:
                if not self._contains_failed(plan, ctx.failed) and self._book_plan(plan, day, state, unit, ctx):
                    return

    def _book_best_known_plan(self, day: date, state: _BookingState, unit: Unit, ctx: _AttemptContext) -> None:
        """No single court had the whole block: try cross-court / fallback plans."""
        plans = build_plans(
            self._usable(state, ctx),
            self._target.courts,
            self._candidate_start_times(state),
            self._duration(state),
            self._target.allow_split_courts,
            self._target.fallback_to_any_time and state.window is None,
        )
        logger.info("%d cross-court / fallback plan(s)", len(plans))
        for plan in plans:
            if not self._contains_failed(plan, ctx.failed) and self._book_plan(plan, day, state, unit, ctx):
                return

    def _fill_gaps(self, day: date, state: _BookingState, unit: Unit, ctx: _AttemptContext) -> None:
        """Fill the rest of the window, querying further courts only when known data is not enough."""
        while not state.unit_complete(unit):
            if self._fill_one_gap_from_known(day, state, unit, ctx):
                continue
            unqueried = [c for c in self._courts_preferring(unit) if c not in ctx.available]
            if not unqueried:
                return
            ctx.available[unqueried[0]] = self._query_court(unqueried[0], day)

    def _fill_one_gap_from_known(self, day: date, state: _BookingState, unit: Unit, ctx: _AttemptContext) -> bool:
        usable = self._usable(state, ctx)
        courts = self._courts_preferring(unit)
        for gap_start, gap_end in state.remaining(unit):
            logger.info("Filling gap %s-%s", format_hhmm(gap_start), format_hhmm(gap_end))
            for plan in build_plans(usable, courts, [gap_start], gap_end - gap_start, allow_split_courts=True):
                if not self._contains_failed(plan, ctx.failed) and self._book_plan(plan, day, state, unit, ctx):
                    return True
        return False

    def _book_plan(self, plan: Plan, day: date, state: _BookingState, unit: Unit, ctx: _AttemptContext) -> bool:
        """Book slots in order until one fails. Returns True if at least one slot was booked."""
        logger.info("Trying plan: %s", ", ".join(f"{s.court_id} {s.label}" for s in plan))
        booked_any = False
        for slot in plan:
            booked = self._book_slot(slot, day)
            if booked is None:
                ctx.failed.add((slot.court_id, slot.start))
                break
            if state.window is None:
                state.window = (plan[0].start, plan[-1].end)
            unit.append(booked)
            booked_any = True
        return booked_any

    def _candidate_start_times(self, state: _BookingState) -> list[int]:
        return list(self._target.start_times) if state.window is None else [state.window[0]]

    def _duration(self, state: _BookingState) -> int:
        return self._target.duration_minutes if state.window is None else state.window[1] - state.window[0]

    def _usable(self, state: _BookingState, ctx: _AttemptContext) -> dict[str, list[Slot]]:
        return _without(ctx.available, ctx.failed | state.booked_keys())

    def _book_slot(self, slot: Slot, day: date) -> BookedSlot | None:
        location_id = self._target.location_id
        check = self._client.check_allow_booking(location_id, slot, day)
        if not check.allowed:
            logger.info("Not allowed: %s %s (%s)", slot.court_id, slot.label, check.message)
            return None
        if self._dry_run:
            logger.info("[dry-run] Would reserve %s %s", slot.court_id, slot.label)
            return BookedSlot(slot, DRY_RUN_LUID)
        result = self._client.reserve(location_id, slot, day, self._form)
        if not result.success:
            logger.info("Reserve failed: %s %s (%s)", slot.court_id, slot.label, result.message)
            return None
        logger.info("Reserved %s %s (LUID %s)", slot.court_id, slot.label, result.luid)
        return BookedSlot(slot, result.luid)

    def _query_court(self, court: str, day: date) -> list[Slot]:
        try:
            slots = self._client.get_availability(self._target.location_id, court, day).slots
        except (requests.RequestException, ApiError) as exc:
            logger.warning("Availability query failed for %s: %s", court, exc)
            return []
        logger.info("%s available: %s", court, ", ".join(s.label for s in slots) or "none")
        return slots

    def _courts_preferring(self, unit: Unit) -> list[str]:
        """Configured court order, with courts already used by this unit first."""
        own = [c for c in dict.fromkeys(b.slot.court_id for b in unit) if c in self._target.courts]
        return own + [c for c in self._target.courts if c not in own]

    @staticmethod
    def _contains_failed(plan: Plan, failed: set[SlotKey]) -> bool:
        return any((slot.court_id, slot.start) in failed for slot in plan)


def _without(available: Mapping[str, Sequence[Slot]], excluded: set[SlotKey]) -> dict[str, list[Slot]]:
    return {court: [s for s in slots if (court, s.start) not in excluded] for court, slots in available.items()}
