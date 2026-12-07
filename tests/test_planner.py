from teamweb_booker.models import Slot, parse_hhmm
from teamweb_booker.planner import build_plans, remaining_intervals

COURTS = ["A", "B", "C"]


def slot(court: str, start: str, end: str) -> Slot:
    return Slot(court_id=court, start=parse_hhmm(start), end=parse_hhmm(end))


def labels(plan) -> list[str]:
    return [f"{s.court_id}:{s.label}" for s in plan]


def test_given_same_court_has_two_consecutive_slots_when_planning_then_same_court_plan_comes_first():
    available = {
        "A": [slot("A", "19:00", "20:00")],
        "B": [slot("B", "19:00", "20:00"), slot("B", "20:00", "21:00")],
        "C": [slot("C", "20:00", "21:00")],
    }

    plans = build_plans(available, COURTS, [parse_hhmm("19:00")], 120, allow_split_courts=True)

    assert labels(plans[0]) == ["B:19:00 - 20:00", "B:20:00 - 21:00"]


def test_given_no_single_court_has_full_window_when_split_allowed_then_cross_court_plan_is_returned():
    available = {
        "A": [slot("A", "19:00", "20:00")],
        "B": [],
        "C": [slot("C", "20:00", "21:00")],
    }

    plans = build_plans(available, COURTS, [parse_hhmm("19:00")], 120, allow_split_courts=True)

    assert [labels(p) for p in plans] == [["A:19:00 - 20:00", "C:20:00 - 21:00"]]


def test_given_split_not_allowed_when_no_single_court_has_full_window_then_no_plan():
    available = {"A": [slot("A", "19:00", "20:00")], "C": [slot("C", "20:00", "21:00")]}

    plans = build_plans(available, COURTS, [parse_hhmm("19:00")], 120, allow_split_courts=False)

    assert plans == []


def test_given_multiple_start_times_when_planning_then_plans_follow_start_time_priority():
    available = {
        "A": [slot("A", "18:00", "19:00"), slot("A", "19:00", "20:00"), slot("A", "20:00", "21:00")],
    }

    plans = build_plans(
        available, COURTS, [parse_hhmm("19:00"), parse_hhmm("18:00")], 120, allow_split_courts=True
    )

    assert [labels(p) for p in plans] == [
        ["A:19:00 - 20:00", "A:20:00 - 21:00"],
        ["A:18:00 - 19:00", "A:19:00 - 20:00"],
    ]


def test_given_one_slot_covers_whole_window_when_planning_then_single_slot_plan_is_valid():
    available = {"A": [slot("A", "19:00", "21:00")]}

    plans = build_plans(available, COURTS, [parse_hhmm("19:00")], 120, allow_split_courts=True)

    assert [labels(p) for p in plans] == [["A:19:00 - 21:00"]]


def test_given_slot_overruns_window_when_planning_then_it_is_not_used():
    available = {"A": [slot("A", "19:00", "20:00"), slot("A", "20:00", "22:00")]}

    plans = build_plans(available, COURTS, [parse_hhmm("19:00")], 120, allow_split_courts=True)

    assert plans == []


def test_given_fallback_to_any_time_when_preferred_unavailable_then_other_starts_follow_chronologically():
    available = {
        "A": [
            slot("A", "07:00", "08:00"),
            slot("A", "08:00", "09:00"),
            slot("A", "14:00", "15:00"),
            slot("A", "15:00", "16:00"),
        ]
    }

    plans = build_plans(
        available, COURTS, [parse_hhmm("19:00")], 120, allow_split_courts=True, fallback_to_any_time=True
    )

    assert [labels(p) for p in plans] == [
        ["A:07:00 - 08:00", "A:08:00 - 09:00"],
        ["A:14:00 - 15:00", "A:15:00 - 16:00"],
    ]


def test_given_courts_not_in_configured_list_when_planning_then_they_are_ignored():
    available = {"Z": [slot("Z", "19:00", "20:00"), slot("Z", "20:00", "21:00")]}

    plans = build_plans(available, COURTS, [parse_hhmm("19:00")], 120, allow_split_courts=True)

    assert plans == []


def test_given_split_candidates_when_planning_then_fewer_court_switches_rank_first():
    available = {
        "A": [slot("A", "19:00", "20:00"), slot("A", "21:00", "22:00")],
        "B": [slot("B", "20:00", "21:00")],
        "C": [slot("C", "20:00", "21:00"), slot("C", "21:00", "22:00")],
    }

    plans = build_plans(available, COURTS, [parse_hhmm("19:00")], 180, allow_split_courts=True)

    assert labels(plans[0]) == ["A:19:00 - 20:00", "C:20:00 - 21:00", "C:21:00 - 22:00"]


def test_given_part_of_window_booked_when_computing_remaining_then_gaps_are_returned():
    booked = [slot("A", "19:00", "20:00")]

    gaps = remaining_intervals(parse_hhmm("19:00"), parse_hhmm("21:00"), booked)

    assert gaps == [(parse_hhmm("20:00"), parse_hhmm("21:00"))]


def test_given_middle_booked_when_computing_remaining_then_both_sides_returned():
    booked = [slot("A", "20:00", "21:00")]

    gaps = remaining_intervals(parse_hhmm("19:00"), parse_hhmm("22:00"), booked)

    assert gaps == [(parse_hhmm("19:00"), parse_hhmm("20:00")), (parse_hhmm("21:00"), parse_hhmm("22:00"))]


def test_given_window_longer_than_duration_when_listing_start_times_then_hourly_starts_in_order():
    from teamweb_booker.planner import start_times_in_window

    assert start_times_in_window(parse_hhmm("18:00"), parse_hhmm("22:00"), 120) == [
        parse_hhmm("18:00"),
        parse_hhmm("19:00"),
        parse_hhmm("20:00"),
    ]


def test_given_window_equal_to_duration_when_listing_start_times_then_single_start():
    from teamweb_booker.planner import start_times_in_window

    assert start_times_in_window(parse_hhmm("20:00"), parse_hhmm("22:00"), 120) == [parse_hhmm("20:00")]


def test_given_duration_longer_than_window_when_listing_start_times_then_error():
    import pytest

    from teamweb_booker.planner import start_times_in_window

    with pytest.raises(ValueError):
        start_times_in_window(parse_hhmm("20:00"), parse_hhmm("21:00"), 120)
