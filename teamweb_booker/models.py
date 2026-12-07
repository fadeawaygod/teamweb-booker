"""Domain models shared across the booker."""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

_HHMM_PATTERN = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_RANGE_PATTERN = re.compile(r"^\s*(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})\s*$")


def parse_hhmm(text: str) -> int:
    """Convert 'HH:MM' into minutes since midnight."""
    match = _HHMM_PATTERN.match(text.strip())
    if not match:
        raise ValueError(f"Invalid time format (expected HH:MM): {text!r}")
    return int(match.group(1)) * 60 + int(match.group(2))


def format_hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def parse_time_range(text: str) -> tuple[int, int]:
    """Convert 'HH:MM - HH:MM' into a (start, end) minute tuple."""
    match = _RANGE_PATTERN.match(text)
    if not match:
        raise ValueError(f"Invalid time range: {text!r}")
    start, end = parse_hhmm(match.group(1)), parse_hhmm(match.group(2))
    if end <= start:
        raise ValueError(f"Time range end must be after start: {text!r}")
    return start, end


@dataclass(frozen=True)
class Slot:
    """A bookable time slot on a specific court (minutes since midnight)."""

    court_id: str
    start: int
    end: int
    price: str = ""

    @property
    def start_text(self) -> str:
        return format_hhmm(self.start)

    @property
    def end_text(self) -> str:
        return format_hhmm(self.end)

    @property
    def label(self) -> str:
        return f"{self.start_text} - {self.end_text}"


Plan = tuple[Slot, ...]


@dataclass(frozen=True)
class BookedSlot:
    slot: Slot
    luid: str


class OutcomeStatus(str, Enum):
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"


@dataclass(frozen=True)
class BookingOutcome:
    status: OutcomeStatus
    booked: tuple[BookedSlot, ...]
    message: str = ""
