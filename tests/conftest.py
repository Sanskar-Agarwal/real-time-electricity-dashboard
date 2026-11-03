from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from nem_dashboard.models import FacilityRegistry
from nem_dashboard.transform import build_registry

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture
def raw_facilities() -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = load_fixture("facilities.json")["data"]
    return data


@pytest.fixture
def registry(raw_facilities: list[dict[str, Any]]) -> FacilityRegistry:
    return build_registry(raw_facilities)


@pytest.fixture
def facility_series() -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = load_fixture("facility_data.json")["data"]
    return data


@pytest.fixture
def market_series() -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = load_fixture("market.json")["data"]
    return data
