from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from typing import Any

import pytest

from nem_dashboard.config import Settings
from nem_dashboard.models import FacilityReading, MarketReading, PublisherStatus, parse_message
from nem_dashboard.nem import NEM_TZ
from nem_dashboard.openelectricity import OpenElectricityError
from nem_dashboard.producer import Producer

JsonDict = dict[str, Any]
T0 = datetime(2026, 11, 4, 0, 40, tzinfo=NEM_TZ)
T1 = T0 + timedelta(minutes=5)
T2 = T1 + timedelta(minutes=5)


def market_series(*points: tuple[str, datetime, float, float]) -> list[JsonDict]:
    """Build a market payload from ``(region, timestamp, price, demand)`` tuples."""
    data: dict[str, defaultdict[str, list[list[object]]]] = {
        "price": defaultdict(list),
        "demand": defaultdict(list),
    }
    for region, stamp, price, demand in points:
        data["price"][region].append([stamp.isoformat(), price])
        data["demand"][region].append([stamp.isoformat(), demand])
    return [
        {
            "metric": metric,
            "results": [
                {"name": f"{metric}_{region}", "columns": {"region": region}, "data": rows}
                for region, rows in by_region.items()
            ],
        }
        for metric, by_region in data.items()
    ]


def facility_series(*points: tuple[str, datetime, float, float]) -> list[JsonDict]:
    """Build a facility payload from ``(unit_code, timestamp, power, emissions)`` tuples."""
    data: dict[str, defaultdict[str, list[list[object]]]] = {
        "power": defaultdict(list),
        "emissions": defaultdict(list),
    }
    for unit, stamp, power, emissions in points:
        data["power"][unit].append([stamp.isoformat(), power])
        data["emissions"][unit].append([stamp.isoformat(), emissions])
    return [
        {
            "metric": metric,
            "results": [
                {"name": f"{metric}_{unit}", "columns": {"unit_code": unit}, "data": rows}
                for unit, rows in by_unit.items()
            ],
        }
        for metric, by_unit in data.items()
    ]


class FakeApi:
    def __init__(self, facilities: list[JsonDict]) -> None:
        self.facilities = facilities
        self.market: list[JsonDict] = []
        self.facility_data: list[JsonDict] = []
        self.market_error: OpenElectricityError | None = None
        self.facilities_error: OpenElectricityError | None = None
        self.calls: list[tuple[str, datetime | None]] = []
        self.requested_codes: list[str] = []

    def get_facilities(self, network: str, *, statuses: Iterable[str] = ()) -> list[JsonDict]:
        self.calls.append(("facilities", None))
        if self.facilities_error:
            raise self.facilities_error
        return self.facilities

    def get_facility_data(
        self,
        network: str,
        facility_codes: Sequence[str],
        metrics: Sequence[str],
        *,
        start: datetime,
        end: datetime | None = None,
        interval: str = "5m",
    ) -> list[JsonDict]:
        self.calls.append(("facility", start))
        self.requested_codes = list(facility_codes)
        return self.facility_data

    def get_market(
        self,
        network: str,
        metrics: Sequence[str],
        *,
        start: datetime,
        end: datetime | None = None,
        interval: str = "5m",
    ) -> list[JsonDict]:
        self.calls.append(("market", start))
        if self.market_error:
            raise self.market_error
        return self.market

    def count(self, kind: str) -> int:
        return sum(1 for call, _ in self.calls if call == kind)


class FakePublisher:
    def __init__(self) -> None:
        self.sent: list[tuple[str, bytes, bool]] = []

    def publish(self, topic: str, payload: bytes, *, retain: bool = False) -> None:
        self.sent.append((topic, payload, retain))

    def take(self) -> list[tuple[str, FacilityReading | MarketReading | PublisherStatus]]:
        sent, self.sent = self.sent, []
        assert all(retain for _, _, retain in sent), "every message should be retained"
        return [(topic, parse_message(payload)) for topic, payload, _ in sent]

    def readings(self) -> list[tuple[str, FacilityReading | MarketReading]]:
        return [(t, m) for t, m in self.take() if isinstance(m, FacilityReading | MarketReading)]


class Clock:
    def __init__(self) -> None:
        self.wall = T1 + timedelta(minutes=2)
        self.mono = 1000.0

    def now(self) -> datetime:
        return self.wall

    def monotonic(self) -> float:
        return self.mono

    def advance(self, seconds: float) -> None:
        self.wall += timedelta(seconds=seconds)
        self.mono += seconds


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def api(raw_facilities: list[JsonDict]) -> FakeApi:
    api = FakeApi(raw_facilities)
    api.market = market_series(
        ("NSW1", T0, 104.9, 6925.0),
        ("NSW1", T1, 119.7, 6915.0),
        ("SA1", T0, -30.0, 1270.0),
        ("SA1", T1, -25.0, 1268.0),
    )
    api.facility_data = facility_series(
        ("BW01", T0, 510.0, 38.0),
        ("BW01", T1, 515.0, 38.4),
        ("HPRG1", T0, 50.0, 0.0),
        ("HPRG1", T1, 0.0, 0.0),
    )
    return api


@pytest.fixture
def publisher() -> FakePublisher:
    return FakePublisher()


def make_producer(
    api: FakeApi, publisher: FakePublisher, clock: Clock, **settings: Any
) -> Producer:
    config = Settings(_env_file=None, facility_refetch_seconds=60, poll_seconds=30, **settings)
    return Producer(api, publisher, config, now=clock.now, monotonic=clock.monotonic)


def test_first_poll_backfills_every_interval_in_order(
    api: FakeApi, publisher: FakePublisher, clock: Clock
) -> None:
    producer = make_producer(api, publisher, clock)
    result = producer.poll_once()

    assert (result.market_readings, result.facility_readings) == (4, 4)
    sent = publisher.take()
    topics = [topic for topic, _ in sent]
    assert topics[:4] == ["nem/v1/market/NSW1", "nem/v1/market/SA1"] * 2
    assert topics[4:8] == ["nem/v1/facility/NSW1/BAYSW", "nem/v1/facility/SA1/HPR"] * 2
    status = sent[-1][1]
    assert isinstance(status, PublisherStatus)
    assert status.state == "online"
    assert status.latest_market_interval == T1
    assert status.latest_facility_interval == T1
    assert status.facilities_tracked == 5

    backfill_start = clock.now() - timedelta(minutes=60)
    assert ("market", backfill_start) in api.calls
    assert ("facility", backfill_start) in api.calls


def test_repeat_polls_publish_nothing_and_skip_the_facility_query(
    api: FakeApi, publisher: FakePublisher, clock: Clock
) -> None:
    producer = make_producer(api, publisher, clock)
    producer.poll_once()
    publisher.take()

    clock.advance(120)
    result = producer.poll_once()

    assert not result
    assert publisher.readings() == []
    assert api.count("facility") == 1
    # Later market queries re-read only a short overlap behind the newest interval.
    assert api.calls[-1] == ("market", T1 - timedelta(minutes=15))


def test_a_new_market_interval_pulls_the_matching_facility_data(
    api: FakeApi, publisher: FakePublisher, clock: Clock
) -> None:
    producer = make_producer(api, publisher, clock)
    producer.poll_once()
    publisher.take()

    clock.advance(300)
    api.market += market_series(("NSW1", T2, 130.0, 7000.0), ("SA1", T2, 15.0, 1300.0))
    api.facility_data += facility_series(("BW01", T2, 520.0, 39.0), ("HPRG1", T2, 20.0, 0.0))
    result = producer.poll_once()

    assert (result.market_readings, result.facility_readings) == (2, 2)
    timestamps = {message.timestamp for _, message in publisher.readings()}
    assert timestamps == {T2}


def test_lagging_facility_data_is_retried_with_backoff(
    api: FakeApi, publisher: FakePublisher, clock: Clock
) -> None:
    producer = make_producer(api, publisher, clock)
    producer.poll_once()
    api.market += market_series(("NSW1", T2, 130.0, 7000.0))

    clock.advance(60)
    producer.poll_once()  # facility data has not caught up: empty fetch
    assert api.count("facility") == 2

    clock.advance(60)
    producer.poll_once()  # backed off to 120 s, so no fetch yet
    assert api.count("facility") == 2

    clock.advance(60)
    api.facility_data += facility_series(("BW01", T2, 520.0, 39.0))
    result = producer.poll_once()
    assert api.count("facility") == 3
    assert result.facility_readings == 1


def test_region_filter_applies_to_market_and_facilities(
    api: FakeApi, publisher: FakePublisher, clock: Clock
) -> None:
    producer = make_producer(api, publisher, clock, regions="NSW1")
    producer.poll_once()

    topics = {topic for topic, _ in publisher.readings()}
    assert topics == {"nem/v1/market/NSW1", "nem/v1/facility/NSW1/BAYSW"}
    assert api.requested_codes == ["BAYSW"]


def test_market_outage_falls_back_to_one_facility_fetch_per_interval(
    api: FakeApi, publisher: FakePublisher, clock: Clock
) -> None:
    api.market_error = OpenElectricityError("service unavailable", status_code=503)
    producer = make_producer(api, publisher, clock)

    assert producer.poll_once().facility_readings == 4
    clock.advance(120)
    producer.poll_once()
    assert api.count("facility") == 1
    clock.advance(180)
    producer.poll_once()
    assert api.count("facility") == 2


def test_auth_errors_are_not_swallowed(
    api: FakeApi, publisher: FakePublisher, clock: Clock
) -> None:
    producer = make_producer(api, publisher, clock)
    producer.poll_once()
    api.market_error = OpenElectricityError("Invalid API key", status_code=401)
    with pytest.raises(OpenElectricityError):
        producer.poll_once()


def test_registry_refresh_failures_keep_the_cached_registry(
    api: FakeApi, publisher: FakePublisher, clock: Clock
) -> None:
    producer = make_producer(api, publisher, clock)
    producer.poll_once()
    registry = producer.registry

    clock.advance(11 * 3600)
    producer.poll_once()
    assert api.count("facilities") == 1  # not due yet

    clock.advance(2 * 3600)
    api.facilities_error = OpenElectricityError("gateway timeout", status_code=504)
    producer.poll_once()
    assert api.count("facilities") == 2
    assert producer.registry is registry


def test_an_empty_facility_list_is_an_error(
    api: FakeApi, publisher: FakePublisher, clock: Clock
) -> None:
    api.facilities = []
    with pytest.raises(OpenElectricityError, match="no operating facilities"):
        make_producer(api, publisher, clock).refresh_registry(force=True)


def test_run_polls_until_stopped(api: FakeApi, clock: Clock) -> None:
    stop = threading.Event()

    class StoppingPublisher(FakePublisher):
        def publish(self, topic: str, payload: bytes, *, retain: bool = False) -> None:
            super().publish(topic, payload, retain=retain)
            if topic.endswith("/status/publisher"):
                stop.set()

    publisher = StoppingPublisher()
    make_producer(api, publisher, clock).run(stop)
    assert api.count("market") == 1


def test_run_stops_on_auth_errors(api: FakeApi, publisher: FakePublisher, clock: Clock) -> None:
    api.market_error = OpenElectricityError("Invalid API key", status_code=401)
    with pytest.raises(OpenElectricityError):
        make_producer(api, publisher, clock).run(threading.Event())


def test_offline_status_reports_what_was_last_published(
    api: FakeApi, publisher: FakePublisher, clock: Clock
) -> None:
    producer = make_producer(api, publisher, clock)
    producer.poll_once()
    publisher.take()
    producer.publish_status("offline")
    ((topic, status),) = publisher.take()
    assert topic == "nem/v1/status/publisher"
    assert isinstance(status, PublisherStatus)
    assert (status.state, status.latest_facility_interval) == ("offline", T1)
