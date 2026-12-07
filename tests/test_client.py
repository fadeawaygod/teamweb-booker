from datetime import date, datetime
from urllib.parse import parse_qs

import pytest
import responses

from teamweb_booker.client import ApiError, ReserveForm, SessionExpiredError, TeamwebClient
from teamweb_booker.models import Slot, parse_hhmm
from teamweb_booker.scheduler import TAIPEI

from .fakes import FakeClock

BASE = "https://teamweb.sporetrofit.com"
API = f"{BASE}/api/getRequestData.php"
CONFIRM = f"{BASE}/Location/LocationSubList/LocationSub/Reserve/confirm.php"
DAY = date(2026, 12, 10)
SLOT = Slot("HKBadmintonA", parse_hhmm("19:00"), parse_hhmm("20:00"))


@pytest.fixture(autouse=True)
def virtual_transport_clock(monkeypatch):
    clock = FakeClock(datetime(2026, 12, 7, tzinfo=TAIPEI))
    monkeypatch.setattr("teamweb_booker.client.SystemClock", lambda: clock)


def body_of(call) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(call.request.body, keep_blank_values=True).items()}


def availability_payload(rows):
    return {
        "Status": "1",
        "ResultData": {
            "ReservingStart": "2026-12-07",
            "ReservingEnd": "2026-12-10",
            "AvailableData": {"DataTable": {"DataRow": rows}},
        },
    }


def row(time_range, allow="Y", price="200"):
    return {"Time": time_range, "allowBooking": allow, "Price": price}


@responses.activate
def test_given_mixed_rows_when_getting_availability_then_only_bookable_slots_returned():
    responses.post(API, json=availability_payload([row("18:00 - 19:00", "N", ""), row("19:00 - 20:00")]))

    result = TeamwebClient().get_availability("TMHK", "HKBadmintonA", DAY)

    assert result.reserving_end == date(2026, 12, 10)
    assert result.reserving_start == date(2026, 12, 7)
    assert result.slots == [Slot("HKBadmintonA", 19 * 60, 20 * 60, "200")]
    sent = body_of(responses.calls[0])
    assert sent == {
        "serviceName": "getResLocationAvailableData",
        "LID": "TMHK",
        "LSID": "HKBadmintonA",
        "QueryDate": "2026-12-10",
    }
    assert responses.calls[0].request.headers["Origin"] == BASE


@responses.activate
def test_given_single_row_object_when_getting_availability_then_it_is_normalised_to_list():
    responses.post(API, json=availability_payload(row("19:00 - 20:00")))

    result = TeamwebClient().get_availability("TMHK", "HKBadmintonA", DAY)

    assert len(result.slots) == 1


@responses.activate
def test_given_no_available_data_when_getting_availability_then_empty_list():
    responses.post(API, json={"Status": "1", "ResultData": {"ReservingEnd": "2026-12-10"}})

    assert TeamwebClient().get_availability("TMHK", "HKBadmintonA", DAY).slots == []


@responses.activate
def test_given_error_status_when_getting_availability_then_api_error():
    responses.post(API, json={"Status": "0", "ResultData": {"ResultMsg": "Invalid request origin"}})

    with pytest.raises(ApiError, match="Invalid request origin"):
        TeamwebClient().get_availability("TMHK", "HKBadmintonA", DAY)


@responses.activate
def test_given_non_json_response_when_calling_api_then_api_error():
    responses.post(API, body="<html>oops</html>")

    with pytest.raises(ApiError):
        TeamwebClient().get_availability("TMHK", "HKBadmintonA", DAY)


@responses.activate
def test_given_valid_credentials_when_login_then_success():
    responses.post(f"{BASE}/login/ajax/login.php", json={"success": True})

    result = TeamwebClient().login("u@example.com", "pw", "ab12")

    assert result.success
    assert body_of(responses.calls[0]) == {
        "email_account": "u@example.com",
        "password": "pw",
        "verification_code": "ab12",
        "type": "password",
    }


@responses.activate
def test_given_wrong_captcha_when_login_then_failure_with_message():
    responses.post(f"{BASE}/login/ajax/login.php", json={"success": False, "msg": "驗證碼錯誤"})

    result = TeamwebClient().login("u", "pw", "zzzz")

    assert not result.success
    assert result.message == "驗證碼錯誤"


@responses.activate
def test_when_fetching_captcha_then_login_page_is_visited_first_and_png_returned():
    responses.get(f"{BASE}/login/", body="<html></html>")
    responses.get(f"{BASE}/login/ajax/captcha.php", body=b"\x89PNG", content_type="image/png")

    image = TeamwebClient().fetch_captcha()

    assert image == b"\x89PNG"
    assert [c.request.url for c in responses.calls] == [f"{BASE}/login/", f"{BASE}/login/ajax/captcha.php"]


@responses.activate
def test_given_confirm_page_when_fetching_reserve_form_then_tokens_are_extracted():
    html = """
        <input type="hidden" name="formStartTime" value="1796607128813">
        csrfToken: "f79b87dbaa945b517abc31f06f50f91dfe6b3d22374498ccf6556d74137631ae"
    """
    responses.post(CONFIRM, body=html)

    form = TeamwebClient().fetch_reserve_form("TMHK", SLOT, DAY)

    assert form == ReserveForm(
        csrf_token="f79b87dbaa945b517abc31f06f50f91dfe6b3d22374498ccf6556d74137631ae",
        form_start_time="1796607128813",
    )
    sent = body_of(responses.calls[0])
    assert sent["LSID"] == "HKBadmintonA"
    assert sent["timeSlot"] == "19:00 - 20:00"
    assert sent["date"] == "2026-12-10"


@responses.activate
def test_given_confirm_page_without_token_when_fetching_reserve_form_then_api_error():
    responses.post(CONFIRM, body="<html>login please</html>")

    with pytest.raises(ApiError, match="csrfToken"):
        TeamwebClient().fetch_reserve_form("TMHK", SLOT, DAY)


@responses.activate
def test_given_allowed_when_checking_booking_then_true():
    responses.post(API, json={"Status": "1", "ResultData": {"Result": "Y"}})

    result = TeamwebClient().check_allow_booking("TMHK", SLOT, DAY)

    assert result.allowed
    assert body_of(responses.calls[0]) == {
        "serviceName": "checkAllowBooking",
        "LID": "TMHK",
        "LSID": "HKBadmintonA",
        "useDate": "2026-12-10",
        "startTime": "19:00",
        "endTime": "20:00",
    }


@responses.activate
def test_given_not_allowed_when_checking_booking_then_false_with_message():
    responses.post(API, json={"Status": "1", "ResultData": {"Result": "N", "Message": "已額滿"}})

    result = TeamwebClient().check_allow_booking("TMHK", SLOT, DAY)

    assert not result.allowed
    assert result.message == "已額滿"


@responses.activate
def test_given_unauthorized_when_checking_booking_then_session_expired():
    responses.post(API, json={"Status": "0", "ResultData": {"ResultMsg": "Unauthorized"}})

    with pytest.raises(SessionExpiredError):
        TeamwebClient().check_allow_booking("TMHK", SLOT, DAY)


@responses.activate
def test_given_success_when_reserving_then_luid_returned_and_form_fields_sent():
    responses.post(API, json={"Status": "1", "ResultData": {"LUID": "ABC-123", "IsSupportPayment": "Y"}})
    form = ReserveForm(csrf_token="tok", form_start_time="1796607128813")

    result = TeamwebClient().reserve("TMHK", SLOT, DAY, form)

    assert result.success
    assert result.luid == "ABC-123"
    assert body_of(responses.calls[0]) == {
        "serviceName": "reserveLocation",
        "LID": "TMHK",
        "LSID": "HKBadmintonA",
        "useDate": "2026-12-10",
        "startTime": "19:00",
        "endTime": "20:00",
        "members": "",
        "LUID": "",
        "formStartTime": "1796607128813",
        "website": "",
        "csrfToken": "tok",
    }


@responses.activate
def test_given_dialog_when_reserving_then_failure_with_dialog_message():
    responses.post(
        API, json={"Status": "1", "Dialog": {"Title": "預約失敗", "Message": "時段已被預約"}, "ResultData": {}}
    )

    result = TeamwebClient().reserve("TMHK", SLOT, DAY, ReserveForm("tok", "1"))

    assert not result.success
    assert "時段已被預約" in result.message


@responses.activate
def test_given_error_status_when_reserving_then_failure_with_result_message():
    responses.post(API, json={"Status": "0", "ResultData": {"ResultMsg": "超過預約上限"}})

    result = TeamwebClient().reserve("TMHK", SLOT, DAY, ReserveForm("tok", "1"))

    assert not result.success
    assert result.message == "超過預約上限"


@responses.activate
def test_given_court_list_html_when_listing_courts_then_ids_and_names_parsed():
    html = """
        <input type='hidden' name='LSID' value='HKBadmintonA'>
        <input type='hidden' name='LSIDName' value='羽球場A'>
        <input type='hidden' name='LSID' value='HKBadmintonB'>
        <input type='hidden' name='LSIDName' value='羽球場B'>
    """
    responses.post(f"{BASE}/Location/LocationSubList/ajax/createTable/", body=html)

    courts = TeamwebClient().list_courts("TMHK", "Badminton")

    assert courts == [("HKBadmintonA", "羽球場A"), ("HKBadmintonB", "羽球場B")]


@responses.activate
def test_given_index_page_when_listing_locations_then_ids_and_names_parsed():
    html = """
        <form id='YHSCForm' action='Location/' method='post' style='display: none;'>
            <input type='hidden' name='LID' value='YHSC'>
            <input type='hidden' name='LIDName' value='永華國民運動中心'>
        </form>
        <form id='TMHKForm' action='Location/' method='post' style='display: none;'>
            <input type='hidden' name='LID' value='TMHK'>
            <input type='hidden' name='LIDName' value='新科國民運動中心'>
        </form>
        <form id='other' action='htmlContent/'><input type='hidden' name='LID' value='XX'></form>
    """
    responses.get(f"{BASE}/", body=html)

    assert TeamwebClient().list_locations() == [("YHSC", "永華國民運動中心"), ("TMHK", "新科國民運動中心")]


@responses.activate
def test_given_location_page_when_listing_categories_then_only_court_categories_in_list_order():
    array = (
        '[{&quot;LID&quot;:&quot;TMHK&quot;,&quot;ItemID&quot;:&quot;Basketball&quot;,&quot;Name&quot;:&quot;籃球&quot;,'
        '&quot;ListOrder&quot;:&quot;1&quot;},{&quot;LID&quot;:&quot;TMHK&quot;,&quot;ItemID&quot;:&quot;Badminton&quot;,'
        '&quot;Name&quot;:&quot;\\u7fbd\\u7403&quot;,&quot;ListOrder&quot;:&quot;0&quot;}]'
    )
    html = f"""
        <form id='TMHK_LocationSub_BADMINTONForm' action='LocationSubList/' method='post'>
            <input type='hidden' name='CategoryArrayStr' value='{array}'>
        </form>
        <form id='TMHK_LocationSub_BASKETBALLForm' action='LocationSubList/' method='post'>
            <input type='hidden' name='CategoryArrayStr' value='{array}'>
        </form>
        <form id='TMHK_Merchant_GYMForm' action='MerchantList/' method='post'>
            <input type='hidden' name='CategoryArrayStr' value='[{{"ItemID":"GYM","Name":"體適能"}}]'>
        </form>
    """
    responses.post(f"{BASE}/Location/", body=html)

    categories = TeamwebClient().list_categories("TMHK")

    assert categories == [("Badminton", "羽球"), ("Basketball", "籃球")]
    assert body_of(responses.calls[0])["LID"] == "TMHK"
