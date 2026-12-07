from datetime import datetime, time

from teamweb_booker.scheduler import TAIPEI, RetryPolicy, next_run_at, wait_until

from .fakes import FakeClock, FixedRandom


def test_given_before_run_time_when_computing_next_run_then_today():
    now = datetime(2026, 12, 7, 5, 30, tzinfo=TAIPEI)

    assert next_run_at(now, time(6, 0)) == datetime(2026, 12, 7, 6, 0, tzinfo=TAIPEI)


def test_given_after_run_time_when_computing_next_run_then_tomorrow():
    now = datetime(2026, 12, 7, 6, 0, 1, tzinfo=TAIPEI)

    assert next_run_at(now, time(6, 0)) == datetime(2026, 12, 8, 6, 0, tzinfo=TAIPEI)


def test_given_target_in_future_when_waiting_then_clock_reaches_target_exactly():
    clock = FakeClock(datetime(2026, 12, 7, 5, 0, tzinfo=TAIPEI))
    target = datetime(2026, 12, 7, 6, 0, tzinfo=TAIPEI)

    wait_until(clock, target)

    assert clock.now() == target
    assert max(clock.sleeps) <= 60


def test_given_target_in_past_when_waiting_then_no_sleep():
    clock = FakeClock(datetime(2026, 12, 7, 7, 0, tzinfo=TAIPEI))

    wait_until(clock, datetime(2026, 12, 7, 6, 0, tzinfo=TAIPEI))

    assert clock.sleeps == []


def test_when_computing_retry_delay_then_interval_plus_jitter():
    policy = RetryPolicy(max_retries=3, interval_seconds=1.0, jitter_min_seconds=0.2, jitter_max_seconds=0.8)

    assert policy.next_delay(FixedRandom(0.5)) == 1.5
