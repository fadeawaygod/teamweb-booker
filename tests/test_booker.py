from datetime import date, datetime, timedelta
from unittest.mock import Mock

import pytest

from teamweb_booker.booker import Booker, LoginFailedError
from teamweb_booker.client import LoginResult
from teamweb_booker.config import (
    AccountConfig,
    Config,
    LoginConfig,
    RequestConfig,
    RetryConfig,
    ScheduleConfig,
    TargetConfig,
)
from teamweb_booker.models import OutcomeStatus, Slot, parse_hhmm
from teamweb_booker.scheduler import TAIPEI

from .fakes import FakeClient, FakeClock, FakeSolver, FixedRandom

RUN_AT = datetime(2026, 12, 7, 6, 0, tzinfo=TAIPEI)


def make_config(**target_overrides) -> Config:
    target = dict(
        location_id="TMHK",
        courts=("A", "B"),
        start_times=(parse_hhmm("19:00"),),
        duration_minutes=120,
        days_ahead=3,
        date=None,
        allow_split_courts=True,
        fallback_to_any_time=False,
    )
    target.update(target_overrides)
    return Config(
        account=AccountConfig("user", "pw"),
        target=TargetConfig(**target),
        schedule=ScheduleConfig(run_at=RUN_AT.time(), login_lead_seconds=60, prefetch_lead_seconds=20),
        retry=RetryConfig(max_retries=3, interval_seconds=1.0, jitter_min_seconds=0.2, jitter_max_seconds=0.8),
        login=LoginConfig(max_attempts=3, retry_delay_seconds=5),
        request=RequestConfig(delay_min_seconds=0.1, delay_max_seconds=0.5),
    )


def s(court, start, end):
    return Slot(court, parse_hhmm(start), parse_hhmm(end))


def two_hours(court):
    return [s(court, "19:00", "20:00"), s(court, "20:00", "21:00")]


def make_booker(client, clock, config=None, solver=None, dry_run=False, rng=None):
    return Booker(
        client=client,
        solver=solver or FakeSolver(),
        config=config or make_config(),
        clock=clock,
        rng=rng or FixedRandom(0.5),
        dry_run=dry_run,
    )


@pytest.mark.parametrize("jitter", [0, 10, 20])
def test_given_scheduled_run_when_booking_then_login_prefetch_and_first_attempt_follow_timeline(jitter):
    clock = FakeClock(RUN_AT - timedelta(minutes=10))
    client = FakeClient(clock, availability_by_attempt=[{"A": two_hours("A")}])
    rng = Mock()
    rng.uniform.return_value = jitter

    outcome = make_booker(client, clock, rng=rng).run(RUN_AT)

    assert outcome.status is OutcomeStatus.SUCCESS
    login_at = next(e[1] for e in client.events if e[0] == "login")
    form_at = next(e[1] for e in client.events if e[0] == "form")
    first_query_at = client.query_times("A")[0]
    assert login_at == RUN_AT - timedelta(seconds=60 + jitter)
    rng.uniform.assert_called_once_with(0.0, 20.0)
    assert form_at == RUN_AT - timedelta(seconds=20)
    assert first_query_at == RUN_AT  # transport owns request pacing
    assert next(e[1] for e in client.events if e[0] == "skip_delay") == RUN_AT


@pytest.mark.parametrize("offset", [-30, 5])
def test_starting_after_login_deadline_logs_in_immediately_and_never_books_early(offset):
    started_at = RUN_AT + timedelta(seconds=offset)
    clock = FakeClock(started_at)
    client = FakeClient(clock, availability_by_attempt=[{"A": two_hours("A")}])

    outcome = make_booker(client, clock).run(RUN_AT)

    assert outcome.status is OutcomeStatus.SUCCESS
    assert next(e[1] for e in client.events if e[0] == "login") == started_at
    assert client.query_times("A")[0] >= RUN_AT


def test_immediate_booking_does_not_sample_login_jitter_or_wait_for_schedule():
    clock = FakeClock(RUN_AT)
    client = FakeClient(clock, availability_by_attempt=[{"A": two_hours("A")}])
    rng = Mock()

    outcome = make_booker(client, clock, rng=rng).run(None)

    assert outcome.status is OutcomeStatus.SUCCESS
    assert next(e[1] for e in client.events if e[0] == "login") == RUN_AT
    rng.uniform.assert_not_called()
    assert not any(e[0] == "skip_delay" for e in client.events)


def test_given_no_explicit_date_when_booking_then_target_is_run_date_plus_days_ahead():
    clock = FakeClock(RUN_AT - timedelta(minutes=1))
    client = FakeClient(clock, availability_by_attempt=[{"A": two_hours("A")}])

    make_booker(client, clock).run(RUN_AT)

    queried_day = next(e[3] for e in client.events if e[0] == "query")
    assert queried_day == date(2026, 12, 10)


def test_given_same_court_available_when_booking_then_both_slots_on_that_court():
    clock = FakeClock(RUN_AT)
    client = FakeClient(clock, availability_by_attempt=[{"A": [s("A", "19:00", "20:00")], "B": two_hours("B")}])

    outcome = make_booker(client, clock).run(RUN_AT)

    assert outcome.status is OutcomeStatus.SUCCESS
    assert client.reserved() == [("B", "19:00 - 20:00"), ("B", "20:00 - 21:00")]
    assert [b.luid for b in outcome.booked] == ["LUID-B-19:00", "LUID-B-20:00"]


def test_given_nothing_available_when_booking_then_retries_three_times_with_jittered_delay():
    clock = FakeClock(RUN_AT)
    client = FakeClient(clock, availability_by_attempt=[{}])

    outcome = make_booker(client, clock).run(RUN_AT)

    assert outcome.status is OutcomeStatus.FAILED
    query_times = client.query_times("A")
    assert len(query_times) == 4  # initial attempt + 3 retries
    gaps = [(b - a).total_seconds() for a, b in zip(query_times, query_times[1:])]
    # Transport owns request pacing; Booker only waits between booking attempts.
    assert gaps == [1.5, 1.5, 1.5]


def test_given_slots_open_on_second_attempt_when_booking_then_success_after_retry():
    clock = FakeClock(RUN_AT)
    client = FakeClient(clock, availability_by_attempt=[{}, {"A": two_hours("A")}])

    outcome = make_booker(client, clock).run(RUN_AT)

    assert outcome.status is OutcomeStatus.SUCCESS
    assert len(client.query_times("A")) == 2


def test_given_first_court_taken_during_race_when_booking_then_next_court_is_tried():
    clock = FakeClock(RUN_AT)
    client = FakeClient(
        clock,
        availability_by_attempt=[{"A": two_hours("A"), "B": two_hours("B")}],
        reserve_failures={("A", parse_hhmm("19:00"))},
    )

    outcome = make_booker(client, clock).run(RUN_AT)

    assert outcome.status is OutcomeStatus.SUCCESS
    assert client.reserved() == [("A", "19:00 - 20:00"), ("B", "19:00 - 20:00"), ("B", "20:00 - 21:00")]


def test_given_second_slot_taken_after_first_booked_when_booking_then_gap_filled_on_other_court():
    clock = FakeClock(RUN_AT)
    client = FakeClient(
        clock,
        availability_by_attempt=[{"A": two_hours("A"), "B": two_hours("B")}],
        reserve_failures={("A", parse_hhmm("20:00"))},
    )

    outcome = make_booker(client, clock).run(RUN_AT)

    assert outcome.status is OutcomeStatus.SUCCESS
    assert [(b.slot.court_id, b.slot.label) for b in outcome.booked] == [
        ("A", "19:00 - 20:00"),
        ("B", "20:00 - 21:00"),
    ]


def test_given_gap_never_fillable_when_retries_exhausted_then_partial_outcome():
    clock = FakeClock(RUN_AT)
    client = FakeClient(
        clock,
        availability_by_attempt=[{"A": two_hours("A")}],
        reserve_failures={("A", parse_hhmm("20:00"))},
    )

    outcome = make_booker(client, clock).run(RUN_AT)

    assert outcome.status is OutcomeStatus.PARTIAL
    assert [(b.slot.court_id, b.slot.label) for b in outcome.booked] == [("A", "19:00 - 20:00")]


def test_given_check_denied_when_booking_then_reserve_not_called_for_that_slot():
    clock = FakeClock(RUN_AT)
    client = FakeClient(
        clock,
        availability_by_attempt=[{"A": two_hours("A"), "B": two_hours("B")}],
        check_denials={("A", parse_hhmm("19:00"))},
    )

    make_booker(client, clock).run(RUN_AT)

    assert ("A", "19:00 - 20:00") not in client.reserved()


def test_given_dry_run_when_booking_then_reserve_is_never_called():
    clock = FakeClock(RUN_AT)
    client = FakeClient(clock, availability_by_attempt=[{"A": two_hours("A")}])

    outcome = make_booker(client, clock, dry_run=True).run(RUN_AT)

    assert outcome.status is OutcomeStatus.SUCCESS
    assert client.reserved() == []


def test_given_wrong_captcha_then_success_when_logging_in_then_retries_after_delay():
    clock = FakeClock(RUN_AT)
    client = FakeClient(
        clock,
        availability_by_attempt=[{"A": two_hours("A")}],
        login_results=[LoginResult(False, "驗證碼錯誤"), LoginResult(True, "")],
    )

    outcome = make_booker(client, clock).run(None)

    assert outcome.status is OutcomeStatus.SUCCESS
    logins = [e for e in client.events if e[0] == "login"]
    assert len(logins) == 2
    assert (logins[1][1] - logins[0][1]).total_seconds() >= 5


def test_given_ocr_returns_invalid_length_when_logging_in_then_login_not_submitted_for_it():
    clock = FakeClock(RUN_AT)
    client = FakeClient(clock, availability_by_attempt=[{"A": two_hours("A")}])

    make_booker(client, clock, solver=FakeSolver(["ab", "ab12"])).run(None)

    assert [e[2] for e in client.events if e[0] == "login"] == ["ab12"]


def test_given_wrong_password_when_logging_in_then_fails_immediately():
    clock = FakeClock(RUN_AT)
    client = FakeClient(clock, login_results=[LoginResult(False, "密碼錯誤")])

    with pytest.raises(LoginFailedError, match="密碼錯誤"):
        make_booker(client, clock).run(None)

    assert len([e for e in client.events if e[0] == "login"]) == 1


def test_given_captcha_always_wrong_when_attempts_exhausted_then_login_failed():
    clock = FakeClock(RUN_AT)
    client = FakeClient(clock, login_results=[LoginResult(False, "驗證碼錯誤")])

    with pytest.raises(LoginFailedError):
        make_booker(client, clock).run(None)

    assert len([e for e in client.events if e[0] == "login"]) == 3


def test_given_immediate_run_when_booking_then_waits_for_form_minimum_age_before_reserving():
    clock = FakeClock(RUN_AT)
    client = FakeClient(clock, availability_by_attempt=[{"A": two_hours("A")}])

    make_booker(client, clock).run(None)

    form_at = next(e[1] for e in client.events if e[0] == "form")
    first_reserve_at = next(e[3] for e in client.events if e[0] == "reserve")
    assert (first_reserve_at - form_at).total_seconds() >= 3


def test_given_first_court_has_consecutive_window_when_booking_then_other_courts_are_not_queried():
    clock = FakeClock(RUN_AT)
    config = make_config(courts=("D", "C", "B", "A"))
    client = FakeClient(clock, availability_by_attempt=[{c: two_hours(c) for c in "ABCD"}])

    outcome = make_booker(client, clock, config=config).run(RUN_AT)

    assert outcome.status is OutcomeStatus.SUCCESS
    assert client.queried_courts() == ["D"]
    assert client.reserved() == [("D", "19:00 - 20:00"), ("D", "20:00 - 21:00")]


def test_given_window_only_on_later_court_when_booking_then_courts_are_queried_in_order_until_found():
    clock = FakeClock(RUN_AT)
    config = make_config(courts=("D", "C", "B", "A"))
    client = FakeClient(clock, availability_by_attempt=[{"D": [s("D", "19:00", "20:00")], "B": two_hours("B")}])

    make_booker(client, clock, config=config).run(RUN_AT)

    assert client.queried_courts() == ["D", "C", "B"]
    assert client.reserved() == [("B", "19:00 - 20:00"), ("B", "20:00 - 21:00")]


def test_given_no_same_court_window_when_booking_then_all_courts_queried_and_cross_court_plan_booked():
    clock = FakeClock(RUN_AT)
    config = make_config(courts=("D", "C"))
    client = FakeClient(
        clock, availability_by_attempt=[{"D": [s("D", "20:00", "21:00")], "C": [s("C", "19:00", "20:00")]}]
    )

    outcome = make_booker(client, clock, config=config).run(RUN_AT)

    assert outcome.status is OutcomeStatus.SUCCESS
    assert client.queried_courts() == ["D", "C"]
    assert client.reserved() == [("C", "19:00 - 20:00"), ("D", "20:00 - 21:00")]


def test_booker_leaves_request_pacing_to_transport_without_extra_sleeps():
    clock = FakeClock(RUN_AT - timedelta(minutes=5))
    client = FakeClient(clock, availability_by_attempt=[{"A": two_hours("A")}])

    make_booker(client, clock).run(RUN_AT)

    times = client.request_times()  # query, check, reserve, check, reserve
    assert times == [RUN_AT] * 5


def test_given_two_courts_requested_when_both_have_window_then_each_court_booked_for_same_window():
    clock = FakeClock(RUN_AT)
    config = make_config(courts=("D", "C", "B"), court_count=2)
    client = FakeClient(clock, availability_by_attempt=[{c: two_hours(c) for c in "BCD"}])

    outcome = make_booker(client, clock, config=config).run(RUN_AT)

    assert outcome.status is OutcomeStatus.SUCCESS
    assert client.queried_courts() == ["D", "C"]
    assert client.reserved() == [
        ("D", "19:00 - 20:00"),
        ("D", "20:00 - 21:00"),
        ("C", "19:00 - 20:00"),
        ("C", "20:00 - 21:00"),
    ]


def test_given_two_courts_requested_when_second_has_no_full_window_then_split_courts_used_for_second():
    clock = FakeClock(RUN_AT)
    config = make_config(courts=("D", "C", "B"), court_count=2)
    client = FakeClient(
        clock,
        availability_by_attempt=[
            {"D": two_hours("D"), "C": [s("C", "19:00", "20:00")], "B": [s("B", "20:00", "21:00")]}
        ],
    )

    outcome = make_booker(client, clock, config=config).run(RUN_AT)

    assert outcome.status is OutcomeStatus.SUCCESS
    assert client.reserved()[2:] == [("C", "19:00 - 20:00"), ("B", "20:00 - 21:00")]


def test_given_two_courts_requested_when_only_one_available_then_partial():
    clock = FakeClock(RUN_AT)
    config = make_config(courts=("D", "C"), court_count=2)
    client = FakeClient(clock, availability_by_attempt=[{"D": two_hours("D")}])

    outcome = make_booker(client, clock, config=config).run(RUN_AT)

    assert outcome.status is OutcomeStatus.PARTIAL
    assert [(b.slot.court_id, b.slot.label) for b in outcome.booked] == [
        ("D", "19:00 - 20:00"),
        ("D", "20:00 - 21:00"),
    ]


def test_given_second_court_opens_on_retry_when_two_courts_requested_then_success_without_rebooking_first():
    clock = FakeClock(RUN_AT)
    config = make_config(courts=("D", "C"), court_count=2)
    client = FakeClient(
        clock, availability_by_attempt=[{"D": two_hours("D")}, {"C": two_hours("C")}]
    )

    outcome = make_booker(client, clock, config=config).run(RUN_AT)

    assert outcome.status is OutcomeStatus.SUCCESS
    assert client.reserved() == [
        ("D", "19:00 - 20:00"),
        ("D", "20:00 - 21:00"),
        ("C", "19:00 - 20:00"),
        ("C", "20:00 - 21:00"),
    ]


def test_given_second_court_must_match_window_when_first_window_fixed_then_other_times_ignored():
    clock = FakeClock(RUN_AT)
    config = make_config(
        courts=("D", "C"), court_count=2, start_times=(parse_hhmm("19:00"), parse_hhmm("20:00"))
    )
    client = FakeClient(
        clock,
        availability_by_attempt=[{"D": two_hours("D"), "C": [s("C", "20:00", "21:00"), s("C", "21:00", "22:00")]}],
    )

    outcome = make_booker(client, clock, config=config).run(RUN_AT)

    assert outcome.status is OutcomeStatus.PARTIAL
    assert all(court == "D" for court, _ in client.reserved())


def test_given_login_succeeds_when_running_then_login_success_callback_called_once():
    clock = FakeClock(RUN_AT)
    client = FakeClient(
        clock,
        availability_by_attempt=[{"A": two_hours("A")}],
        login_results=[LoginResult(False, "驗證碼錯誤"), LoginResult(True, "")],
    )
    calls = []
    booker = make_booker(client, clock)
    booker.on_login_success = lambda: calls.append("saved")

    booker.run(None)

    assert calls == ["saved"]


def test_given_login_rejected_when_running_then_login_success_callback_not_called():
    clock = FakeClock(RUN_AT)
    client = FakeClient(clock, login_results=[LoginResult(False, "密碼錯誤")])
    calls = []
    booker = make_booker(client, clock)
    booker.on_login_success = lambda: calls.append("saved")

    with pytest.raises(LoginFailedError):
        booker.run(None)

    assert calls == []
