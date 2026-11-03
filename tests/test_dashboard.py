from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from nem_dashboard.config import Settings
from nem_dashboard.dashboard import create_app, figures, layout
from nem_dashboard.dashboard.app import render_details, render_status, render_views
from nem_dashboard.dashboard.theme import DARK, LIGHT, theme_for
from nem_dashboard.live_state import LiveStore
from tests.factories import STEP, T0, facility, market, store_with

NOW = T0 + timedelta(minutes=8)


def text_of(component: Any) -> str:
    """Flatten a Dash component tree to its visible text."""
    if component is None:
        return ""
    if isinstance(component, str | int | float):
        return str(component)
    if isinstance(component, list | tuple):
        return " ".join(text for text in map(text_of, component) if text)
    return text_of(getattr(component, "children", None))


@pytest.fixture
def store() -> LiveStore:
    return store_with(
        facility("COAL", power=1000, emissions=80),
        facility("COAL", power=990, emissions=79, at=T0 - STEP),
        facility("WIND", group="wind", power=300),
        facility("BATT", region="SA1", group="battery", power=-50),
        facility("HIDDEN", group="gas", power=40, located=False),
        market("NSW1", price=100, demand=7000),
        market("SA1", price=-20, demand=1000),
        now=NOW,
    )


class TestFigures:
    def test_map_draws_one_trace_per_fuel_class_and_skips_unlocated(self, store: LiveStore) -> None:
        readings = list(store.snapshot().facilities.values())
        figure = figures.facility_map(readings, metric="power", region=None, theme=LIGHT)
        traces = {trace.name: trace for trace in figure.data}
        assert set(traces) == {"Fossil", "Renewable", "Storage"}
        assert [row[0] for row in traces["Fossil"].customdata] == ["COAL"]
        assert traces["Fossil"].marker.color == LIGHT.classes["fossil"]
        sizes = [s for trace in figure.data for s in trace.marker.size]
        assert min(sizes) >= figures.MIN_MARKER_PX
        assert max(sizes) == pytest.approx(figures.MAX_MARKER_PX)
        assert figure.layout.uirevision == "map-None"

    def test_map_zooms_to_the_selected_region(self) -> None:
        figure = figures.facility_map([], metric="emissions", region="TAS1", theme=DARK)
        assert figure.layout.map.zoom == figures.MAP_VIEWS["TAS1"][2]
        assert figure.layout.map.style == DARK.map_style

    def test_empty_states_explain_themselves(self) -> None:
        for figure in (
            figures.generation_area([], {}, LIGHT),
            figures.fuel_bars([], LIGHT),
            figures.price_lines({}, LIGHT),
            figures.sparkline([T0], [1.0], LIGHT, "#000000"),
        ):
            assert figure.layout.annotations[0].text

    def test_generation_stacks_baseload_first_in_gigawatts(self) -> None:
        series = {"renewable": [500.0], "fossil": [1500.0]}
        figure = figures.generation_area([T0], series, LIGHT)
        assert [trace.name for trace in figure.data] == ["Fossil", "Renewable"]
        assert figure.data[0].y == (1.5,)
        assert figure.data[0].x[0].tzinfo is None  # plotted as naive AEST

    def test_fuel_bars_are_coloured_by_class_and_sized_by_rows(self) -> None:
        figure = figures.fuel_bars([("coal", 1000.0), ("wind", 300.0)], LIGHT)
        bar = figure.data[0]
        assert bar.y == ("Coal", "Wind")
        assert bar.marker.color == (LIGHT.classes["fossil"], LIGHT.classes["renewable"])
        assert figure.layout.height == figures.fuel_bars_height(2)

    def test_price_lines_keep_each_region_colour(self) -> None:
        figure = figures.price_lines({"VIC1": ([T0], [90.0]), "NSW1": ([T0], [100.0])}, DARK)
        assert {trace.name: trace.line.color for trace in figure.data} == {
            "VIC": DARK.regions["VIC1"],
            "NSW": DARK.regions["NSW1"],
        }


class TestFormatting:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [(None, layout.MISSING), (-42.4, "-$42/MWh"), (12345.0, "$12,345/MWh")],
    )
    def test_prices(self, value: float | None, expected: str) -> None:
        assert layout.fmt_price(value) == expected

    def test_units(self) -> None:
        assert layout.fmt_gw(21456) == "21.5 GW"
        assert layout.fmt_mw(1234.4) == "1,234 MW"
        assert layout.fmt_share(0.384) == "38%"
        assert layout.fmt_intensity(0.6123) == "0.61 t/MWh"
        assert layout.fmt_time(T0) == "12:00 AEST"

    @pytest.mark.parametrize(
        ("seconds", "expected"),
        [(None, "no data received yet"), (12.7, "updated 12 s ago"), (600, "updated 10 min ago")],
    )
    def test_age(self, seconds: float | None, expected: str) -> None:
        assert layout.fmt_age(seconds) == expected


class TestRendering:
    def test_status_shows_state_interval_and_age(self, store: LiveStore) -> None:
        status = render_status(store.snapshot(), connected=True, now=NOW)
        assert status[0].className == "status-pill status-live"
        assert text_of(status) == "Live Interval 12:00 AEST · updated 0 s ago"

    def test_views_for_the_whole_nem(self, store: LiveStore) -> None:
        views = render_views(
            store.snapshot(), region_value="ALL", metric="power", theme_name="light"
        )
        tiles = text_of(views["kpis"])
        assert "1.3 GW" in tiles  # 1,000 + 300 + 40 MW; the charging battery is load
        assert "8.0 GW" in tiles
        assert views["note"] == (
            "3 facilities on the map. 1 facility without published coordinates listed in the table."
        )
        assert "Hidden" in text_of(views["table"])
        assert views["fuels_style"] == {"height": f"{figures.fuel_bars_height(3)}px"}

    def test_views_follow_the_region_filter(self, store: LiveStore) -> None:
        views = render_views(
            store.snapshot(), region_value="SA1", metric="emissions", theme_name="dark"
        )
        assert "SA region" in text_of(views["kpis"])
        assert views["note"] == "1 facility on the map."
        assert views["map"].layout.map.style == DARK.map_style

    def test_details_for_a_selected_facility(self, store: LiveStore) -> None:
        details = text_of(
            render_details(store.snapshot(), "COAL", theme_name="light", region_value="ALL")
        )
        assert "Coal" in details
        assert "1,000 MW" in details
        assert "200%" in details  # 1,000 MW from 500 MW registered capacity
        assert "$100/MWh" in details

    def test_details_show_charging_batteries_as_charging(self, store: LiveStore) -> None:
        details = text_of(
            render_details(store.snapshot(), "BATT", theme_name="light", region_value="ALL")
        )
        assert "Charging" in details
        assert "50 MW" in details

    def test_without_a_selection_the_largest_producers_are_listed(self, store: LiveStore) -> None:
        details = text_of(
            render_details(store.snapshot(), None, theme_name=None, region_value="ALL")
        )
        assert details.index("Coal") < details.index("Wind")
        assert "Batt" not in details  # charging, so not producing


def test_health_endpoint_reports_feed_state(store: LiveStore) -> None:
    app = create_app(store, Settings(_env_file=None), is_connected=lambda: True, now=lambda: NOW)
    response = app.server.test_client().get("/healthz")
    assert response.status_code == 200
    body = response.get_json()
    assert body["mqtt_connected"] is True
    assert body["facilities"] == 4
    assert body["last_message_age_seconds"] == 0.0


def test_layout_contains_every_callback_target(store: LiveStore) -> None:
    app = create_app(store, Settings(_env_file=None), is_connected=lambda: False)
    ids = set()

    def collect(component: Any) -> None:
        if isinstance(component, list | tuple):
            for child in component:
                collect(child)
            return
        if component_id := getattr(component, "id", None):
            ids.add(component_id)
        collect(getattr(component, "children", None) or [])

    collect(app.layout)
    expected = {"tick", "theme", "rendered", "selected", "region", "metric", "facility-map"}
    assert expected | {"generation", "fuels", "prices", "regions", "details", "kpis"} <= ids


def test_unknown_theme_names_fall_back_to_light() -> None:
    assert theme_for(None) is LIGHT
    assert theme_for("dark") is DARK
