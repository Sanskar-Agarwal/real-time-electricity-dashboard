from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime

import httpx
import pytest

from nem_dashboard.openelectricity import (
    MAX_CODES_PER_REQUEST,
    OpenElectricityClient,
    OpenElectricityError,
)

Handler = Callable[[httpx.Request], httpx.Response]
START = datetime(2026, 11, 3, 14, 0, tzinfo=UTC)  # 2026-11-04 00:00 AEST


def ok(data: list[dict[str, object]] | None = None) -> httpx.Response:
    return httpx.Response(200, json={"success": True, "data": data or []})


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def make_client(
    handler: Handler, clock: FakeClock, *, max_retries: int = 3, spacing: float = 0.0
) -> OpenElectricityClient:
    return OpenElectricityClient(
        api_key="oe_test",
        base_url="https://api.test/v4",
        max_retries=max_retries,
        min_request_interval=spacing,
        transport=httpx.MockTransport(handler),
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def requests() -> list[httpx.Request]:
    return []


def recording(requests: list[httpx.Request], responses: Iterator[httpx.Response]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return next(responses)

    return handler


def test_requests_are_authenticated_and_identify_the_client(
    clock: FakeClock, requests: list[httpx.Request]
) -> None:
    client = make_client(recording(requests, iter([ok()])), clock)
    client.get_facilities("NEM")
    (request,) = requests
    assert request.headers["Authorization"] == "Bearer oe_test"
    assert request.headers["User-Agent"].startswith("nem-dashboard/")
    assert request.url.path == "/v4/facilities/"
    assert request.url.params.get_list("status_id") == ["operating"]
    assert request.url.params["network_id"] == "NEM"


def test_facility_data_is_batched_to_the_api_limit(
    clock: FakeClock, requests: list[httpx.Request]
) -> None:
    codes = [f"F{i:03d}" for i in range(MAX_CODES_PER_REQUEST * 2 + 5)]
    responses = iter([ok([{"metric": "power", "batch": i}]) for i in range(3)])
    client = make_client(recording(requests, responses), clock)

    series = client.get_facility_data("NEM", codes, ["power", "emissions"], start=START)

    assert [len(r.url.params.get_list("facility_code")) for r in requests] == [30, 30, 5]
    assert [s["batch"] for s in series] == [0, 1, 2]
    first = requests[0].url.params
    assert first.get_list("metrics") == ["power", "emissions"]
    assert first["interval"] == "5m"
    assert first["date_start"] == "2026-11-04T00:00:00"
    assert "date_end" not in first


def test_market_is_grouped_by_region(clock: FakeClock, requests: list[httpx.Request]) -> None:
    client = make_client(recording(requests, iter([ok()])), clock)
    client.get_market("NEM", ["price", "demand"], start=START, end=START)
    params = requests[0].url.params
    assert requests[0].url.path == "/v4/market/network/NEM"
    assert params["primary_grouping"] == "network_region"
    assert params["date_end"] == "2026-11-04T00:00:00"


def test_not_found_means_no_rows(clock: FakeClock, requests: list[httpx.Request]) -> None:
    missing = httpx.Response(404, json={"success": False, "error": "No records"})
    client = make_client(recording(requests, iter([missing])), clock)
    assert client.get_market("NEM", ["price"], start=START) == []


def test_rate_limits_honour_retry_after(clock: FakeClock, requests: list[httpx.Request]) -> None:
    limited = httpx.Response(429, headers={"Retry-After": "7"})
    client = make_client(recording(requests, iter([limited, ok([{"x": 1}])])), clock)
    assert client.get_market("NEM", ["price"], start=START) == [{"x": 1}]
    assert clock.sleeps == [7.0]


def test_server_errors_back_off_exponentially(
    clock: FakeClock, requests: list[httpx.Request]
) -> None:
    responses = iter([httpx.Response(503), httpx.Response(502), ok()])
    client = make_client(recording(requests, responses), clock)
    client.get_market("NEM", ["price"], start=START)
    assert clock.sleeps == [1.0, 2.0]


def test_gives_up_after_max_retries(clock: FakeClock, requests: list[httpx.Request]) -> None:
    responses = iter([httpx.Response(500)] * 3)
    client = make_client(recording(requests, responses), clock, max_retries=2)
    with pytest.raises(OpenElectricityError) as excinfo:
        client.get_market("NEM", ["price"], start=START)
    assert excinfo.value.status_code == 500
    assert len(requests) == 3


def test_network_errors_are_retried(clock: FakeClock) -> None:
    attempts = iter([httpx.ConnectError("boom"), None])

    def handler(request: httpx.Request) -> httpx.Response:
        error = next(attempts)
        if error is not None:
            raise error
        return ok()

    assert make_client(handler, clock).get_market("NEM", ["price"], start=START) == []
    assert clock.sleeps == [1.0]


def test_auth_failures_are_not_retried(clock: FakeClock, requests: list[httpx.Request]) -> None:
    denied = httpx.Response(401, json={"success": False, "error": "Invalid API key"})
    client = make_client(recording(requests, iter([denied])), clock)
    with pytest.raises(OpenElectricityError, match="Invalid API key") as excinfo:
        client.get_facilities("NEM")
    assert excinfo.value.is_auth_error
    assert len(requests) == 1


def test_unsuccessful_payloads_raise(clock: FakeClock, requests: list[httpx.Request]) -> None:
    failed = httpx.Response(200, json={"success": False, "error": "bad metric"})
    client = make_client(recording(requests, iter([failed])), clock)
    with pytest.raises(OpenElectricityError, match="bad metric"):
        client.get_market("NEM", ["nope"], start=START)


def test_requests_are_spaced_out(clock: FakeClock, requests: list[httpx.Request]) -> None:
    client = make_client(recording(requests, iter([ok(), ok()])), clock, spacing=0.5)
    client.get_market("NEM", ["price"], start=START)
    client.get_market("NEM", ["price"], start=START)
    assert clock.sleeps == [0.5]


def test_without_a_key_no_authorization_header_is_sent(requests: list[httpx.Request]) -> None:
    client = OpenElectricityClient(
        api_key=None, transport=httpx.MockTransport(recording(requests, iter([ok()])))
    )
    with client:
        client.get_market("NEM", ["price"], start=START)
    assert "Authorization" not in requests[0].headers
