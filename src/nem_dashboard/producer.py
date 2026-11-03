"""Poll OpenElectricity for new dispatch intervals and publish them over MQTT.

The notebook replayed one historical week from a CSV on a loop. This
module follows the live market instead: every few seconds it asks the API
for the latest market interval (one cheap request) and only fetches the
much larger facility data once a new interval has appeared. Watermarks
per region and per facility make every publish idempotent, so overlapping
query windows and restarts never emit the same interval twice.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from nem_dashboard import __version__
from nem_dashboard.config import Settings
from nem_dashboard.models import FacilityRegistry, PublisherStatus
from nem_dashboard.mqtt import Topics
from nem_dashboard.nem import INTERVAL, NETWORK_CODE
from nem_dashboard.openelectricity import OpenElectricityError
from nem_dashboard.transform import (
    FACILITY_METRICS,
    MARKET_METRICS,
    build_facility_readings,
    build_market_readings,
    build_registry,
)

log = logging.getLogger(__name__)

JsonDict = dict[str, Any]

#: How far behind the newest interval each query re-reads, so slow regions or
#: facilities are caught up. Readings at or before a watermark are skipped.
LAG_ALLOWANCE = 3 * INTERVAL

#: Longest wait between facility fetches while they keep coming back empty.
MAX_FACILITY_RETRY = INTERVAL.total_seconds()


class ElectricityApi(Protocol):
    def get_facilities(self, network: str, *, statuses: Iterable[str] = ...) -> list[JsonDict]: ...

    def get_facility_data(
        self,
        network: str,
        facility_codes: Sequence[str],
        metrics: Sequence[str],
        *,
        start: datetime,
        end: datetime | None = ...,
        interval: str = ...,
    ) -> list[JsonDict]: ...

    def get_market(
        self,
        network: str,
        metrics: Sequence[str],
        *,
        start: datetime,
        end: datetime | None = ...,
        interval: str = ...,
    ) -> list[JsonDict]: ...


class Publisher(Protocol):
    def publish(self, topic: str, payload: bytes, *, retain: bool = False) -> None: ...


@dataclass
class PollResult:
    market_readings: int = 0
    facility_readings: int = 0

    def __bool__(self) -> bool:
        return bool(self.market_readings or self.facility_readings)


class Producer:
    def __init__(
        self,
        api: ElectricityApi,
        publisher: Publisher,
        settings: Settings,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._api = api
        self._publisher = publisher
        self._settings = settings
        self._topics = Topics(settings.mqtt_topic_prefix)
        self._now = now
        self._monotonic = monotonic

        self.registry = FacilityRegistry()
        self._registry_loaded_at: float | None = None

        self._market_marks: dict[str, datetime] = {}
        self._facility_marks: dict[str, datetime] = {}
        self._latest_market: datetime | None = None
        self._latest_facility: datetime | None = None
        self._last_facility_fetch: float | None = None
        self._facility_retry = settings.facility_refetch_seconds

    # Public API ----------------------------------------------------------------

    def refresh_registry(self, *, force: bool = False) -> None:
        """Reload facility metadata when it is older than ``registry_refresh_hours``."""
        max_age = self._settings.registry_refresh_hours * 3600
        loaded_at = self._registry_loaded_at
        if not force and loaded_at is not None and self._monotonic() - loaded_at < max_age:
            return
        registry = build_registry(
            self._api.get_facilities(NETWORK_CODE), regions=self._settings.regions
        )
        if not registry:
            raise OpenElectricityError("the API returned no operating facilities")
        self.registry = registry
        self._registry_loaded_at = self._monotonic()
        mapped = sum(f.latitude is not None and f.longitude is not None for f in registry)
        log.info("Loaded %d operating facilities (%d with coordinates)", len(registry), mapped)

    def poll_once(self) -> PollResult:
        """Publish whatever is new since the last call."""
        try:
            self.refresh_registry()
        except OpenElectricityError as exc:
            if not self.registry or exc.is_auth_error:
                raise
            log.warning("Keeping the cached facility list; refresh failed: %s", exc)

        result = PollResult()
        try:
            result.market_readings = self._poll_market()
        except OpenElectricityError as exc:
            if exc.is_auth_error:
                raise
            # Facility data can still flow on a timer while market data is unavailable.
            log.warning("Market poll failed: %s", exc)
        if self._facility_fetch_due():
            result.facility_readings = self._poll_facilities()
        self.publish_status("online")
        return result

    def run(self, stop: threading.Event) -> None:
        """Poll until ``stop`` is set. Auth errors end the loop; anything else is retried."""
        log.info(
            "Publishing NEM data to %s/... every %.0fs",
            self._settings.mqtt_topic_prefix,
            self._settings.poll_seconds,
        )
        while not stop.is_set():
            started = self._monotonic()
            try:
                result = self.poll_once()
            except OpenElectricityError as exc:
                if exc.is_auth_error:
                    raise
                log.error("Poll failed: %s", exc)
            except Exception:
                log.exception("Unexpected error while polling")
            else:
                if result:
                    log.info(
                        "Published %d market and %d facility readings (latest interval %s)",
                        result.market_readings,
                        result.facility_readings,
                        self._format_interval(self._latest_facility or self._latest_market),
                    )
            stop.wait(max(0.0, self._settings.poll_seconds - (self._monotonic() - started)))

    def publish_status(self, state: Literal["online", "offline"]) -> None:
        status = PublisherStatus(
            state=state,
            updated_at=self._now(),
            version=__version__,
            facilities_tracked=len(self.registry),
            latest_market_interval=self._latest_market,
            latest_facility_interval=self._latest_facility,
        )
        self._publisher.publish(self._topics.status, status.to_bytes(), retain=True)

    # Internals -----------------------------------------------------------------

    def _window_start(self, latest: datetime | None) -> datetime:
        backfill_start = self._now() - timedelta(minutes=self._settings.backfill_minutes)
        if latest is None:
            return backfill_start
        return max(latest - LAG_ALLOWANCE, backfill_start)

    def _poll_market(self) -> int:
        series = self._api.get_market(
            NETWORK_CODE, MARKET_METRICS, start=self._window_start(self._latest_market)
        )
        regions = self._settings.regions
        published = 0
        for reading in build_market_readings(series):
            region = reading.network_region
            if regions and region not in regions:
                continue
            mark = self._market_marks.get(region)
            if mark is not None and reading.timestamp <= mark:
                continue
            self._publisher.publish(self._topics.market(region), reading.to_bytes(), retain=True)
            self._market_marks[region] = reading.timestamp
            published += 1
        if self._market_marks:
            self._latest_market = max(self._market_marks.values())
        return published

    def _facility_fetch_due(self) -> bool:
        if self._last_facility_fetch is None:
            return True
        elapsed = self._monotonic() - self._last_facility_fetch
        if elapsed < self._facility_retry:
            return False
        if self._latest_facility is None:
            return True
        if self._latest_market is None:
            # No market signal to follow, so fall back to one fetch per interval.
            return elapsed >= INTERVAL.total_seconds()
        return self._latest_facility < self._latest_market

    def _poll_facilities(self) -> int:
        self._last_facility_fetch = self._monotonic()
        series = self._api.get_facility_data(
            NETWORK_CODE,
            self.registry.codes(),
            FACILITY_METRICS,
            start=self._window_start(self._latest_facility),
        )
        published = 0
        for reading in build_facility_readings(series, self.registry):
            code = reading.facility_code
            mark = self._facility_marks.get(code)
            if mark is not None and reading.timestamp <= mark:
                continue
            topic = self._topics.facility(reading.network_region, code)
            self._publisher.publish(topic, reading.to_bytes(), retain=True)
            self._facility_marks[code] = reading.timestamp
            published += 1
        if self._facility_marks:
            self._latest_facility = max(self._facility_marks.values())

        # Back off while the API has nothing new, so a lagging feed is not hammered.
        if published:
            self._facility_retry = self._settings.facility_refetch_seconds
        else:
            self._facility_retry = min(
                MAX_FACILITY_RETRY, max(self._facility_retry * 2, self._settings.poll_seconds)
            )
        return published

    @staticmethod
    def _format_interval(value: datetime | None) -> str:
        return value.strftime("%Y-%m-%d %H:%M %Z") if value else "n/a"
