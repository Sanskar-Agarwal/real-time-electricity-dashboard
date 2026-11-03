"""Domain models: the facility registry and the messages that travel over MQTT."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter


@dataclass(frozen=True, slots=True)
class Unit:
    code: str
    fuel_tech: str
    status: str
    capacity_mw: float | None
    #: True for units that consume power (battery charging, pumped-hydro pumps).
    is_load: bool


@dataclass(frozen=True, slots=True)
class Facility:
    code: str
    name: str
    region: str
    latitude: float | None
    longitude: float | None
    #: Fuel technology of the facility's largest generating unit.
    fuel_tech: str
    fuel_group: str
    #: Registered capacity of the operating generating units.
    capacity_mw: float | None
    units: tuple[Unit, ...]

    @property
    def unit_codes(self) -> tuple[str, ...]:
        return tuple(unit.code for unit in self.units)


class FacilityRegistry:
    """Facilities indexed by facility code and by unit code."""

    def __init__(self, facilities: Iterable[Facility] = ()) -> None:
        self._by_code = {facility.code: facility for facility in facilities}
        self._by_unit = {
            unit.code: (facility, unit)
            for facility in self._by_code.values()
            for unit in facility.units
        }

    def __len__(self) -> int:
        return len(self._by_code)

    def __iter__(self) -> Iterator[Facility]:
        return iter(self._by_code.values())

    def get(self, code: str) -> Facility | None:
        return self._by_code.get(code)

    def unit(self, code: str) -> tuple[Facility, Unit] | None:
        return self._by_unit.get(code)

    def codes(self, regions: Sequence[str] = ()) -> list[str]:
        return sorted(f.code for f in self if not regions or f.region in regions)


class Message(BaseModel):
    """Base for MQTT payloads: immutable, JSON on the wire, tolerant of new fields."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    def to_bytes(self) -> bytes:
        return self.model_dump_json().encode()


class FacilityReading(Message):
    """One facility's output for one dispatch interval, summed across its units."""

    kind: Literal["facility"] = "facility"
    facility_code: str
    facility_name: str
    network_region: str
    fuel_tech: str
    fuel_group: str
    latitude: float | None
    longitude: float | None
    capacity_mw: float | None
    timestamp: AwareDatetime
    #: Net output in MW. Negative while a battery charges or a pump runs.
    power_mw: float
    #: Emissions over the interval, in tonnes of CO2-equivalent.
    emissions_t: float
    unit_codes: tuple[str, ...] = ()


class MarketReading(Message):
    """Spot price and operational demand for one region and interval."""

    kind: Literal["market"] = "market"
    network_region: str
    timestamp: AwareDatetime
    price_per_mwh: float | None = None
    demand_mw: float | None = None


class PublisherStatus(Message):
    """Heartbeat from the publisher; the broker sends the offline variant if it dies."""

    kind: Literal["status"] = "status"
    state: Literal["online", "offline"]
    updated_at: AwareDatetime
    version: str
    facilities_tracked: int = 0
    latest_market_interval: AwareDatetime | None = None
    latest_facility_interval: AwareDatetime | None = None


InboundMessage = Annotated[
    FacilityReading | MarketReading | PublisherStatus, Field(discriminator="kind")
]
_INBOUND: TypeAdapter[InboundMessage] = TypeAdapter(InboundMessage)


def parse_message(payload: bytes | str) -> FacilityReading | MarketReading | PublisherStatus:
    """Decode an MQTT payload; raises ``pydantic.ValidationError`` if it is malformed."""
    return _INBOUND.validate_json(payload)
