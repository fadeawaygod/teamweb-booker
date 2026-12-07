"""Pure planning logic: turn court availability into ordered booking plans."""
from __future__ import annotations

from typing import Mapping, Sequence

from .models import Plan, Slot

MAX_SPLIT_PLANS_PER_START = 10


def build_plans(
    available: Mapping[str, Sequence[Slot]],
    courts: Sequence[str],
    start_times: Sequence[int],
    duration_minutes: int,
    allow_split_courts: bool,
    fallback_to_any_time: bool = False,
) -> list[Plan]:
    """Return candidate plans ordered by priority.

    Priority: start time order, then single-court plans (in court order),
    then cross-court plans (fewest court switches first).
    """
    if duration_minutes <= 0:
        raise ValueError("duration_minutes must be positive")

    slots_by_court = {court: _index_by_start(available.get(court, ())) for court in courts}
    plans: list[Plan] = []
    for start in _ordered_start_times(slots_by_court, start_times, fallback_to_any_time):
        end = start + duration_minutes
        plans.extend(_single_court_plans(slots_by_court, courts, start, end))
        if allow_split_courts:
            plans.extend(_split_court_plans(slots_by_court, courts, start, end))
    return plans


def start_times_in_window(window_start: int, window_end: int, duration_minutes: int) -> list[int]:
    """Hourly block start times that fit a duration inside [window_start, window_end]."""
    if duration_minutes <= 0 or window_start + duration_minutes > window_end:
        raise ValueError("duration must be positive and fit inside the time window")
    return list(range(window_start, window_end - duration_minutes + 1, 60))


def remaining_intervals(window_start: int, window_end: int, booked: Sequence[Slot]) -> list[tuple[int, int]]:
    """Return the sub-intervals of the window not covered by booked slots."""
    gaps: list[tuple[int, int]] = []
    cursor = window_start
    for slot in sorted(booked, key=lambda s: s.start):
        if slot.start > cursor:
            gaps.append((cursor, min(slot.start, window_end)))
        cursor = max(cursor, slot.end)
    if cursor < window_end:
        gaps.append((cursor, window_end))
    return gaps


def _index_by_start(slots: Sequence[Slot]) -> dict[int, Slot]:
    return {slot.start: slot for slot in slots}


def _ordered_start_times(
    slots_by_court: Mapping[str, Mapping[int, Slot]],
    preferred: Sequence[int],
    fallback_to_any_time: bool,
) -> list[int]:
    ordered = list(dict.fromkeys(preferred))
    if fallback_to_any_time:
        all_starts = sorted({start for slots in slots_by_court.values() for start in slots})
        ordered.extend(start for start in all_starts if start not in ordered)
    return ordered


def _single_court_plans(
    slots_by_court: Mapping[str, Mapping[int, Slot]], courts: Sequence[str], start: int, end: int
) -> list[Plan]:
    plans = []
    for court in courts:
        chain = _chain_on_court(slots_by_court[court], start, end)
        if chain:
            plans.append(chain)
    return plans


def _chain_on_court(slots: Mapping[int, Slot], start: int, end: int) -> Plan | None:
    chain: list[Slot] = []
    cursor = start
    while cursor < end:
        slot = slots.get(cursor)
        if slot is None or slot.end > end:
            return None
        chain.append(slot)
        cursor = slot.end
    return tuple(chain)


def _split_court_plans(
    slots_by_court: Mapping[str, Mapping[int, Slot]], courts: Sequence[str], start: int, end: int
) -> list[Plan]:
    court_rank = {court: index for index, court in enumerate(courts)}
    found: list[Plan] = []

    def search(cursor: int, chain: list[Slot]) -> None:
        if cursor == end:
            if len({s.court_id for s in chain}) > 1:
                found.append(tuple(chain))
            return
        for court in courts:
            slot = slots_by_court[court].get(cursor)
            if slot is not None and slot.end <= end:
                chain.append(slot)
                search(slot.end, chain)
                chain.pop()

    search(start, [])
    found.sort(key=lambda plan: (_court_switches(plan), [court_rank[s.court_id] for s in plan]))
    return found[:MAX_SPLIT_PLANS_PER_START]


def _court_switches(plan: Plan) -> int:
    return sum(1 for prev, cur in zip(plan, plan[1:]) if prev.court_id != cur.court_id)
