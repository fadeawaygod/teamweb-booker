from datetime import date

import requests

from teamweb_booker.client import ApiError, Availability
from teamweb_booker.opening import is_open_for_booking


class StubClient:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error

    def get_availability(self, location_id, court_id, day):
        if self.error:
            raise self.error
        return self.result


WINDOW = Availability(reserving_end=date(2026, 12, 10), slots=[], reserving_start=date(2026, 12, 7))


def test_given_day_inside_reserving_window_when_checking_then_open():
    assert is_open_for_booking(StubClient(WINDOW), "TMHK", "A", date(2026, 12, 9)) is True


def test_given_day_after_reserving_end_when_checking_then_not_open():
    assert is_open_for_booking(StubClient(WINDOW), "TMHK", "A", date(2026, 12, 11)) is False


def test_given_day_before_reserving_start_when_checking_then_not_open():
    assert is_open_for_booking(StubClient(WINDOW), "TMHK", "A", date(2026, 12, 6)) is False


def test_given_missing_reserving_end_when_checking_then_unknown():
    result = Availability(reserving_end=None, slots=[])

    assert is_open_for_booking(StubClient(result), "TMHK", "A", date(2026, 12, 9)) is None


def test_given_request_error_when_checking_then_unknown():
    assert is_open_for_booking(StubClient(error=requests.ConnectionError()), "TMHK", "A", date(2026, 12, 9)) is None
    assert is_open_for_booking(StubClient(error=ApiError("x")), "TMHK", "A", date(2026, 12, 9)) is None
