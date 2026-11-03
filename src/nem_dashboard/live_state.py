"""Thread-safe live state, written by the MQTT thread and read by Dash callbacks.

This replaces the module-level lists and dicts the subscriber notebook
mutated from two threads without a lock.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import NamedTuple, TypeVar

from pydantic import ValidationError

from nem_dashboard.models import FacilityReading, MarketReading, PublisherStatus, parse_message

log = logging.getLogger(__name__)

_V = TypeVar("_V")


class HistoryPoint(NamedTuple):
    """The slice of a facility reading kept for charts over time."""

    region: str
    fuel_group: str
    power_mw: float
    emissions_t: float


@dataclass(frozen=True, slots=True)
class Snapshot:
    """A consistent copy of the live state for one render."""

    version: int
    facilities: dict[str, FacilityReading]
    market: dict[str, MarketReading]
    facility_history: dict[datetime, dict[str, HistoryPoint]]
    market_history: dict[str, dict[datetime, MarketReading]]
    publisher: PublisherStatus | None
    last_message_at: datetime | None
    messages_received: int
    messages_rejected: int


class LiveStore:
    def __init__(
        self,
        history: timedelta = timedelta(hours=6),
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._history = history
        self._now = now
        self._lock = threading.Lock()
        self._version = 0
        self._facilities: dict[str, FacilityReading] = {}
        self._market: dict[str, MarketReading] = {}
        self._facility_history: dict[datetime, dict[str, HistoryPoint]] = {}
        self._market_history: dict[str, dict[datetime, MarketReading]] = {}
        self._publisher: PublisherStatus | None = None
        self._last_message_at: datetime | None = None
        self._received = 0
        self._rejected = 0

    @property
    def version(self) -> int:
        """Increments on every accepted message; lets renders skip unchanged state."""
        return self._version

    def handle(self, topic: str, payload: bytes) -> None:
        """MQTT message handler: decode, validate and apply one payload."""
        try:
            message = parse_message(payload)
        except ValidationError as exc:
            with self._lock:
                self._rejected += 1
            log.debug("Rejected malformed message on %s: %s", topic, exc.errors()[:1])
            return
        self.apply(message)

    def apply(self, message: FacilityReading | MarketReading | PublisherStatus) -> None:
        with self._lock:
            if isinstance(message, FacilityReading):
                self._apply_facility(message)
            elif isinstance(message, MarketReading):
                self._apply_market(message)
            else:
                self._publisher = message
            self._received += 1
            self._version += 1
            self._last_message_at = self._now()

    def snapshot(self) -> Snapshot:
        with self._lock:
            return Snapshot(
                version=self._version,
                facilities=dict(self._facilities),
                market=dict(self._market),
                facility_history={t: dict(v) for t, v in self._facility_history.items()},
                market_history={r: dict(v) for r, v in self._market_history.items()},
                publisher=self._publisher,
                last_message_at=self._last_message_at,
                messages_received=self._received,
                messages_rejected=self._rejected,
            )

    # Called with the lock held -------------------------------------------------

    def _apply_facility(self, reading: FacilityReading) -> None:
        code = reading.facility_code
        current = self._facilities.get(code)
        # Retained messages are replayed on reconnect, so older readings can arrive late.
        if current is None or reading.timestamp >= current.timestamp:
            self._facilities[code] = reading
        self._facility_history.setdefault(reading.timestamp, {})[code] = HistoryPoint(
            reading.network_region, reading.fuel_group, reading.power_mw, reading.emissions_t
        )
        self._prune(self._facility_history)

    def _apply_market(self, reading: MarketReading) -> None:
        region = reading.network_region
        current = self._market.get(region)
        if current is None or reading.timestamp >= current.timestamp:
            self._market[region] = reading
        history = self._market_history.setdefault(region, {})
        history[reading.timestamp] = reading
        self._prune(history)

    def _prune(self, history: dict[datetime, _V]) -> None:
        if not history:
            return
        cutoff = max(history) - self._history
        for stamp in [t for t in history if t < cutoff]:
            del history[stamp]
