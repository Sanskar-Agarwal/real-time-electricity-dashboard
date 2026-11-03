"""Dash application: wires the live store to the page and exposes a health check.

Rendering lives in plain functions (``render_status``, ``render_views``,
``render_details``) so it can be tested without a browser; the callbacks only
take a snapshot, decide whether anything changed, and hand it over.
"""

from __future__ import annotations

import atexit
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from dash import Dash, Input, Output, State, no_update
from flask import Flask, Response, jsonify

from nem_dashboard import __version__
from nem_dashboard.config import Settings
from nem_dashboard.dashboard import figures, layout
from nem_dashboard.dashboard.theme import theme_for
from nem_dashboard.fuels import fuel_class
from nem_dashboard.live_state import LiveStore, Snapshot
from nem_dashboard.logging_setup import configure_logging
from nem_dashboard.metrics import (
    current_facilities,
    facility_trend,
    feed_health,
    generation_by_class,
    generation_by_fuel,
    kpis,
    price_series,
    region_rows,
)
from nem_dashboard.mqtt import MqttSubscriber

log = logging.getLogger(__name__)

ASSETS = Path(__file__).parent / "assets"

# Follows the operating system's light/dark preference, including live switches.
THEME_FROM_OS = """
function (_tick, current) {
    const dark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
    const theme = dark ? 'dark' : 'light';
    return theme === current ? window.dash_clientside.no_update : theme;
}
"""


def _count(number: int, singular: str, plural: str) -> str:
    return f"{number} {singular if number == 1 else plural}"


def _region(value: str | None) -> str | None:
    return None if value in (None, "ALL") else value


def render_status(snapshot: Snapshot, *, connected: bool, now: datetime) -> list[Any]:
    last = snapshot.last_message_at
    age = (now - last).total_seconds() if last else None
    return layout.feed_status(feed_health(snapshot, connected=connected, now=now), age)


def render_views(
    snapshot: Snapshot, *, region_value: str | None, metric: str, theme_name: str | None
) -> dict[str, Any]:
    """Everything below the header, for one region, bubble measure and theme."""
    theme = theme_for(theme_name)
    region = _region(region_value)
    facilities = current_facilities(snapshot, region)
    mapped = sum(r.latitude is not None and r.longitude is not None for r in facilities)
    note = f"{_count(mapped, 'facility', 'facilities')} on the map."
    if unmapped := len(facilities) - mapped:
        note += (
            f" {_count(unmapped, 'facility', 'facilities')} without published"
            " coordinates listed in the table."
        )

    times, by_class = generation_by_class(snapshot, region)
    fuel_rows = generation_by_fuel(facilities)
    return {
        "kpis": layout.kpi_tiles(kpis(snapshot, region), region),
        "map": figures.facility_map(
            facilities,
            metric="emissions" if metric == "emissions" else "power",
            region=region,
            theme=theme,
        ),
        "generation": figures.generation_area(times, by_class, theme),
        "fuels": figures.fuel_bars(fuel_rows, theme),
        # Size the bar chart to its rows so bars stay thin instead of filling the card.
        "fuels_style": {"height": f"{figures.fuel_bars_height(len(fuel_rows))}px"},
        "prices": figures.price_lines(price_series(snapshot, region), theme),
        "regions": layout.region_table(region_rows(snapshot), theme),
        "table": layout.facility_table(facilities, theme),
        "note": note,
    }


def render_details(
    snapshot: Snapshot, code: str | None, *, theme_name: str | None, region_value: str | None
) -> list[Any]:
    """The selected facility's live card, or the largest producers when none is selected."""
    theme = theme_for(theme_name)
    reading = snapshot.facilities.get(code) if code else None
    if reading is None:
        producing = [
            r for r in current_facilities(snapshot, _region(region_value)) if r.power_mw > 0
        ]
        return layout.details_placeholder(producing[:6], theme)
    times, values = facility_trend(snapshot, reading.facility_code)
    trend = figures.sparkline(times, values, theme, theme.classes[fuel_class(reading.fuel_group)])
    return layout.facility_details(
        reading, snapshot.market.get(reading.network_region), trend, theme
    )


def create_app(
    store: LiveStore,
    settings: Settings,
    *,
    is_connected: Callable[[], bool],
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Dash:
    app = Dash(
        __name__,
        title="NEM live electricity",
        update_title="",
        assets_folder=str(ASSETS),
        meta_tags=[{"name": "viewport", "content": "width=device-width, initial-scale=1"}],
    )
    app.layout = layout.page(refresh_ms=int(settings.dashboard_refresh_seconds * 1000))

    server = cast(Flask, app.server)

    @server.get("/healthz")
    def healthz() -> Response:
        snapshot = store.snapshot()
        last = snapshot.last_message_at
        return jsonify(
            status="ok",
            version=__version__,
            mqtt_connected=is_connected(),
            facilities=len(snapshot.facilities),
            messages_received=snapshot.messages_received,
            messages_rejected=snapshot.messages_rejected,
            last_message_age_seconds=(now() - last).total_seconds() if last else None,
        )

    app.clientside_callback(  # type: ignore[no-untyped-call]
        THEME_FROM_OS,
        Output("theme", "data"),
        Input("tick", "n_intervals"),
        State("theme", "data"),
    )

    outputs = {
        "status": Output("feed-status", "children"),
        "kpis": Output("kpis", "children"),
        "map": Output("facility-map", "figure"),
        "generation": Output("generation", "figure"),
        "fuels": Output("fuels", "figure"),
        "fuels_style": Output("fuels", "style"),
        "prices": Output("prices", "figure"),
        "regions": Output("regions", "children"),
        "table": Output("facility-table", "children"),
        "note": Output("map-note", "children"),
        "rendered": Output("rendered", "data"),
    }
    unchanged = dict.fromkeys(outputs, no_update)

    @app.callback(
        output=outputs,
        inputs={
            "tick": Input("tick", "n_intervals"),
            "region_value": Input("region", "value"),
            "metric": Input("metric", "value"),
            "theme_name": Input("theme", "data"),
            "rendered": State("rendered", "data"),
        },
    )
    def refresh(
        tick: int | None, region_value: str, metric: str, theme_name: str | None, rendered: Any
    ) -> dict[str, Any]:
        if theme_name is None:
            # Wait for the browser to report its colour scheme so the map renders once;
            # replacing a map figure while its style is still loading breaks the basemap.
            return unchanged
        snapshot = store.snapshot()
        status = render_status(snapshot, connected=is_connected(), now=now())
        key = {
            "version": snapshot.version,
            "region": region_value,
            "metric": metric,
            "theme": theme_name,
        }
        if rendered == key:
            # Nothing new since the last render: only the "updated N s ago" text moves.
            return {**unchanged, "status": status}
        views = render_views(
            snapshot, region_value=region_value, metric=metric, theme_name=theme_name
        )
        return {"status": status, **views, "rendered": key}

    @app.callback(
        Output("facility-map", "style"),
        Output("facility-table", "hidden"),
        Input("facility-view", "value"),
    )
    def switch_view(view: str) -> tuple[dict[str, str], bool]:
        show_map = view != "table"
        return ({} if show_map else {"display": "none"}), show_map

    @app.callback(
        Output("selected", "data"),
        Input("facility-map", "clickData"),
        prevent_initial_call=True,
    )
    def select_facility(click: dict[str, Any] | None) -> Any:
        points = (click or {}).get("points") or []
        if not points or not points[0].get("customdata"):
            return no_update
        return points[0]["customdata"][0]

    @app.callback(
        Output("details", "children"),
        Input("selected", "data"),
        Input("rendered", "data"),
        State("theme", "data"),
        State("region", "value"),
    )
    def show_details(
        code: str | None, _rendered: Any, theme_name: str | None, region_value: str | None
    ) -> list[Any]:
        return render_details(
            store.snapshot(), code, theme_name=theme_name, region_value=region_value
        )

    return app


def build_app(settings: Settings | None = None) -> Dash:
    """Create the store, start the MQTT subscriber and return the wired-up app."""
    settings = settings or Settings()
    configure_logging(settings.log_level, settings.log_format)
    store = LiveStore(history=timedelta(hours=settings.history_hours))
    subscriber = MqttSubscriber(settings, store.handle)
    subscriber.start(wait=5)
    atexit.register(subscriber.stop)
    return create_app(store, settings, is_connected=lambda: subscriber.is_connected)
