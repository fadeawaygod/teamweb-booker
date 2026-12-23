from dataclasses import replace
from datetime import datetime, timedelta
from email.utils import format_datetime

import pytest
import requests
import responses

from teamweb_booker.client import ApiError, ReserveForm, TeamwebClient
from teamweb_booker.config import RequestConfig
from teamweb_booker.scheduler import TAIPEI

from .fakes import FakeClock, FixedRandom
from .test_client import API, BASE, DAY, SLOT, availability_payload

LIMIT_MESSAGE = "請登入以獲得更佳體驗"


@pytest.fixture
def clock():
    return FakeClock(datetime(2026, 12, 7, 6, 0, tzinfo=TAIPEI))


def make_client(clock, **overrides):
    policy = replace(RequestConfig(0.1, 0.5), **overrides)
    return TeamwebClient(request_config=policy, clock=clock, rng=FixedRandom(0.1))


@responses.activate
def test_opening_request_skips_random_delay_once_then_restores_normal_pacing(clock):
    responses.post(API, json=availability_payload([]))
    client = make_client(clock)
    client.get_availability("TMHK", SLOT.court_id, DAY)
    clock.sleep(20)
    opening = clock.monotonic()

    client.skip_next_request_delay()
    client.get_availability("TMHK", SLOT.court_id, DAY)
    assert clock.monotonic() == opening
    clock.sleep(2)
    client.get_availability("TMHK", SLOT.court_id, DAY)
    assert clock.monotonic() == pytest.approx(opening + 2.1)


@pytest.mark.parametrize("limited, expected", [(False, 1.2), (True, 4.1)])
@responses.activate
def test_opening_delay_exemption_preserves_interval_and_cooldown(clock, limited, expected):
    client = make_client(clock, rate_limit_max_retries=0)
    if limited:
        responses.post(API, status=429)
        with pytest.raises(ApiError):
            client.get_availability("TMHK", SLOT.court_id, DAY)
    else:
        responses.post(API, json=availability_payload([]))
        client.get_availability("TMHK", SLOT.court_id, DAY)
    responses.get(f"{BASE}/", body="")
    client.skip_next_request_delay()
    client.list_locations()
    assert clock.monotonic() == pytest.approx(expected)


@responses.activate
def test_all_endpoints_share_start_interval_including_captcha_and_login(clock):
    starts = []

    def reply(request):
        starts.append(clock.monotonic())
        return 200, {}, '{"success": true, "Status": "1", "ResultData": {"Result": "Y", "LUID": "ok"}}'

    for method, url in [
        (responses.GET, f"{BASE}/login/"),
        (responses.GET, f"{BASE}/login/ajax/captcha.php"),
        (responses.POST, f"{BASE}/login/ajax/login.php"),
        (responses.POST, API),
    ]:
        responses.add_callback(method, url, callback=reply)
    client = make_client(clock)

    client.fetch_captcha()
    client.login("u", "p", "ab12")
    client.get_availability("TMHK", SLOT.court_id, DAY)
    client.check_allow_booking("TMHK", SLOT, DAY)
    client.reserve("TMHK", SLOT, DAY, ReserveForm("tok", "1"))

    assert starts == pytest.approx([0.1, 1.2, 2.3, 3.4, 4.5, 5.6])


@responses.activate
def test_slow_response_counts_toward_interval_and_wall_clock_changes_do_not_bypass_it(clock):
    def slow_reply(request):
        clock.sleep(2)
        return 200, {}, '{"Status":"1", "ResultData":{}}'

    responses.add_callback(responses.POST, API, callback=slow_reply)
    client = make_client(clock)
    client.get_availability("TMHK", SLOT.court_id, DAY)
    clock.current += timedelta(hours=1)
    client.get_availability("TMHK", SLOT.court_id, DAY)

    # No extra 1.1s wait after a slow response; random pause still applies.
    assert clock.monotonic() == pytest.approx(4.2)


@pytest.mark.parametrize("payload", [
    {"Status": "0", "ResultData": {"ResultMsg": LIMIT_MESSAGE}},
    {"Status": "0", "ResultData": {"ErrorMsg": LIMIT_MESSAGE}},
    {"Status": "0", "ResultData": {"Message": LIMIT_MESSAGE}},
    {"Status": "0", "Dialog": {"Message": LIMIT_MESSAGE}},
])
@responses.activate
def test_api_rate_limit_is_retried_after_backoff(clock, payload):
    responses.post(API, json=payload)
    responses.post(API, json=availability_payload([]))

    assert make_client(clock).get_availability("TMHK", SLOT.court_id, DAY).slots == []
    assert len(responses.calls) == 2
    assert clock.monotonic() == pytest.approx(4.1)


@responses.activate
def test_login_rate_limit_retries_same_captcha_after_cooldown(clock):
    url = f"{BASE}/login/ajax/login.php"
    responses.post(url, json={"success": False, "msg": LIMIT_MESSAGE})
    responses.post(url, json={"success": True})

    assert make_client(clock).login("u", "p", "ab12").success
    assert clock.monotonic() == pytest.approx(4.1)
    assert responses.calls[0].request.body == responses.calls[1].request.body


@responses.activate
def test_explicit_reserve_rate_limit_retries_same_slot(clock):
    responses.post(API, json={"Status": "0", "ResultData": {"ResultMsg": LIMIT_MESSAGE}})
    responses.post(API, json={"Status": "1", "ResultData": {"LUID": "booked"}})

    result = make_client(clock).reserve("TMHK", SLOT, DAY, ReserveForm("tok", "1"))

    assert result.luid == "booked"
    assert responses.calls[0].request.body == responses.calls[1].request.body
    assert clock.monotonic() == pytest.approx(4.1)


@pytest.mark.parametrize("header, wait", [("10", 10), ("bad", 4), ("-2", 4), ("nan", 4)])
@responses.activate
def test_http_429_honors_retry_after_or_falls_back_to_backoff(clock, header, wait):
    responses.get(f"{BASE}/", status=429, headers={"Retry-After": header})
    responses.get(f"{BASE}/", body="")

    assert make_client(clock).list_locations() == []
    assert clock.monotonic() == pytest.approx(0.1 + wait)


@responses.activate
def test_retry_after_http_date_is_honored_even_above_backoff_cap(clock):
    retry_at = format_datetime(clock.now() + timedelta(seconds=60))
    responses.post(API, status=429, headers={"Retry-After": retry_at})
    responses.post(API, json=availability_payload([]))

    make_client(clock).get_availability("TMHK", SLOT.court_id, DAY)

    assert clock.monotonic() == pytest.approx(60)


@responses.activate
def test_exponential_backoff_is_capped_and_exhaustion_keeps_shared_cooldown(clock):
    responses.post(API, status=429)
    client = make_client(clock, rate_limit_max_retries=4, backoff_initial_seconds=4, backoff_max_seconds=10)

    with pytest.raises(ApiError, match="[Rr]ate limit"):
        client.get_availability("TMHK", SLOT.court_id, DAY)

    assert len(responses.calls) == 5
    assert clock.monotonic() == pytest.approx(32.1)  # 4 + 8 + 10 + 10
    responses.get(f"{BASE}/", body="")
    client.list_locations()
    assert clock.monotonic() == pytest.approx(42.1)  # cooldown survives the error


@pytest.mark.parametrize("failure", [
    {"body": requests.Timeout("timed out")},
    {"status": 500},
    {"body": "not json"},
    {"json": {"Status": "0", "ResultData": {"ResultMsg": "超過預約上限"}}},
])
@responses.activate
def test_transport_does_not_retry_ambiguous_or_ordinary_reserve_failures(clock, failure):
    responses.post(API, **failure)
    client = make_client(clock)
    try:
        result = client.reserve("TMHK", SLOT, DAY, ReserveForm("tok", "1"))
        assert not result.success
    except (requests.RequestException, ApiError):
        pass
    assert len(responses.calls) == 1


@responses.activate
def test_success_with_order_id_is_not_retried_even_if_message_mentions_rate_limit(clock):
    responses.post(API, json={"Status": "1", "ResultData": {"LUID": "ok", "Message": LIMIT_MESSAGE}})

    assert make_client(clock).reserve("TMHK", SLOT, DAY, ReserveForm("tok", "1")).luid == "ok"
    assert len(responses.calls) == 1


@responses.activate
def test_zero_retry_budget_still_applies_cooldown_to_next_request(clock):
    responses.post(API, status=429)
    responses.get(f"{BASE}/", body="")
    client = make_client(clock, rate_limit_max_retries=0)

    with pytest.raises(ApiError, match="Rate limit"):
        client.get_availability("TMHK", SLOT.court_id, DAY)
    assert len(responses.calls) == 1
    client.list_locations()
    assert clock.monotonic() == pytest.approx(4.1)


@responses.activate
def test_success_resets_backoff_for_next_request(clock):
    for payload in [
        {"Status": "0", "ResultData": {"ResultMsg": LIMIT_MESSAGE}},
        availability_payload([]),
        {"Status": "0", "ResultData": {"ResultMsg": LIMIT_MESSAGE}},
        availability_payload([]),
    ]:
        responses.post(API, json=payload)
    client = make_client(clock)

    client.get_availability("TMHK", SLOT.court_id, DAY)
    client.get_availability("TMHK", SLOT.court_id, DAY)

    assert clock.monotonic() == pytest.approx(9.2)  # 0.1 + 4 + 1.1 + 4


@pytest.mark.parametrize("reuse_client", [False, True])
@responses.activate
def test_cli_booking_applies_configured_policy_and_reuses_interactive_client(clock, monkeypatch, reuse_client):
    import json
    from urllib.parse import parse_qs

    from teamweb_booker.cli import EXIT_SUCCESS, _execute_booking
    from .fakes import FakeSolver
    from .test_booker import make_config
    from .test_client import CONFIRM

    starts = []

    def reply(request):
        starts.append(clock.monotonic())
        if request.url == CONFIRM:
            return 200, {}, 'csrfToken: "abc" <input name="formStartTime" value="1">'
        if request.url == API:
            service = parse_qs(request.body)["serviceName"][0]
            payload = {
                "getResLocationAvailableData": availability_payload([
                    {"Time": "19:00 - 20:00", "allowBooking": "Y"},
                    {"Time": "20:00 - 21:00", "allowBooking": "Y"},
                ]),
                "checkAllowBooking": {"Status": "1", "ResultData": {"Result": "Y"}},
                "reserveLocation": {"Status": "1", "ResultData": {"LUID": "booked"}},
            }[service]
            return 200, {}, json.dumps(payload)
        return 200, {}, '{"success": true}'

    for method, url in [
        (responses.GET, f"{BASE}/"),
        (responses.GET, f"{BASE}/login/"),
        (responses.GET, f"{BASE}/login/ajax/captcha.php"),
        (responses.POST, f"{BASE}/login/ajax/login.php"),
        (responses.POST, CONFIRM),
        (responses.POST, API),
    ]:
        responses.add_callback(method, url, callback=reply)
    monkeypatch.setattr("teamweb_booker.client.SystemClock", lambda: clock)
    monkeypatch.setattr("teamweb_booker.scheduler.SystemClock", lambda: clock)
    monkeypatch.setattr("teamweb_booker.captcha.OcrCaptchaSolver", FakeSolver)
    config = replace(make_config(), request=RequestConfig(0, 0, min_interval_seconds=2.5))
    client = TeamwebClient(request_config=config.request) if reuse_client else None
    if client:
        client.list_locations()  # state from the interactive catalog must survive

    assert _execute_booking(config, run_immediately=True, dry_run=False, client=client) == EXIT_SUCCESS

    assert len(starts) == (10 if reuse_client else 9)
    assert all(b - a >= 2.5 for a, b in zip(starts, starts[1:]))
