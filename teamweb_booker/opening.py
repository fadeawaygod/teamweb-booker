"""Check whether a date is already inside the site's reservable window."""
from __future__ import annotations

import logging
from datetime import date
from typing import Protocol

import requests

from .client import ApiError, Availability

logger = logging.getLogger(__name__)


class AvailabilitySource(Protocol):
    def get_availability(self, location_id: str, court_id: str, day: date) -> Availability: ...


def is_open_for_booking(client: AvailabilitySource, location_id: str, court_id: str, day: date) -> bool | None:
    """True/False from the server's ReservingStart~ReservingEnd; None when it cannot be determined."""
    try:
        availability = client.get_availability(location_id, court_id, day)
    except (requests.RequestException, ApiError) as exc:
        logger.warning("Unable to check reservable window: %s", exc)
        return None
    if availability.reserving_end is None:
        return None
    starts_ok = availability.reserving_start is None or availability.reserving_start <= day
    return starts_ok and day <= availability.reserving_end
