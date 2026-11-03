from __future__ import annotations

import json
from datetime import datetime

import pytest
from pydantic import ValidationError

from nem_dashboard.fuels import FUEL_GROUP_LABELS, FUEL_GROUPS, fuel_group
from nem_dashboard.models import (
    FacilityReading,
    MarketReading,
    PublisherStatus,
    parse_message,
)
from nem_dashboard.nem import NEM_TZ

T0 = datetime(2026, 11, 4, 0, 40, tzinfo=NEM_TZ)


def facility_reading() -> FacilityReading:
    return FacilityReading(
        facility_code="BAYSW",
        facility_name="Bayswater",
        network_region="NSW1",
        fuel_tech="coal_black",
        fuel_group="coal",
        latitude=-32.39,
        longitude=150.95,
        capacity_mw=1370.0,
        timestamp=T0,
        power_mw=992.25,
        emissions_t=73.8,
        unit_codes=("BW01", "BW02"),
    )


@pytest.mark.parametrize(
    "message",
    [
        facility_reading(),
        MarketReading(network_region="SA1", timestamp=T0, price_per_mwh=-40.0, demand_mw=1200),
        PublisherStatus(state="online", updated_at=T0, version="1.0.0", facilities_tracked=5),
    ],
)
def test_messages_round_trip_through_json(
    message: FacilityReading | MarketReading | PublisherStatus,
) -> None:
    assert parse_message(message.to_bytes()) == message


def test_unknown_fields_are_tolerated_for_forward_compatibility() -> None:
    payload = facility_reading().model_dump(mode="json") | {"new_field": 1}
    assert parse_message(json.dumps(payload)) == facility_reading()


@pytest.mark.parametrize(
    "payload",
    [
        b"not json",
        b'{"kind": "weather"}',
        b'{"kind": "market", "network_region": "NSW1"}',
        b'{"kind": "market", "network_region": "NSW1", "timestamp": "2026-11-04T00:40:00"}',
    ],
)
def test_malformed_payloads_are_rejected(payload: bytes) -> None:
    with pytest.raises(ValidationError):
        parse_message(payload)


def test_every_fuel_group_has_a_label() -> None:
    assert set(FUEL_GROUPS) == set(FUEL_GROUP_LABELS)


@pytest.mark.parametrize(
    ("fueltech", "group"),
    [
        ("coal_brown", "coal"),
        ("gas_recip", "gas"),
        ("pumps", "pumps"),
        ("nuclear", "other"),
        (None, "other"),
    ],
)
def test_fuel_group(fueltech: str | None, group: str) -> None:
    assert fuel_group(fueltech) == group
