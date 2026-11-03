"""Static page structure and the HTML fragments the callbacks re-render."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from dash import dcc, html

from nem_dashboard import __version__
from nem_dashboard.dashboard.theme import Theme
from nem_dashboard.fuels import FUEL_GROUP_LABELS, fuel_class
from nem_dashboard.metrics import FeedHealth, Kpis, RegionRow
from nem_dashboard.models import FacilityReading, MarketReading
from nem_dashboard.nem import NEM_TZ, REGIONS, region_label

GRAPH_CONFIG: Any = {"displayModeBar": False, "responsive": True}
MAP_CONFIG: Any = {**GRAPH_CONFIG, "scrollZoom": True}

#: Shown wherever a value is not available yet.
MISSING = "\u2014"


def aria(**attributes: str) -> dict[str, Any]:
    """``aria(label="x")`` -> ``{"aria-label": "x"}``, for Dash's wildcard attributes."""
    return {f"aria-{name}": value for name, value in attributes.items()}


# Formatting -------------------------------------------------------------------


def fmt_gw(mw: float | None) -> str:
    return MISSING if mw is None else f"{mw / 1000:,.1f} GW"


def fmt_mw(mw: float | None) -> str:
    return MISSING if mw is None else f"{mw:,.0f} MW"


def fmt_share(share: float | None) -> str:
    return MISSING if share is None else f"{share:.0%}"


def fmt_price(price: float | None) -> str:
    if price is None:
        return MISSING
    sign = "-" if price < 0 else ""
    return f"{sign}${abs(price):,.0f}/MWh"


def fmt_intensity(value: float | None) -> str:
    return MISSING if value is None else f"{value:.2f} t/MWh"


def fmt_time(value: datetime | None) -> str:
    return MISSING if value is None else value.astimezone(NEM_TZ).strftime("%H:%M AEST")


def fmt_age(seconds: float | None) -> str:
    if seconds is None:
        return "no data received yet"
    if seconds < 90:
        return f"updated {max(int(seconds), 0)} s ago"
    return f"updated {int(seconds // 60)} min ago"


# Building blocks --------------------------------------------------------------


def card(
    title: str, *children: Any, subtitle: str | None = None, class_name: str = ""
) -> html.Section:
    header: list[Any] = [html.H2(title)]
    if subtitle:
        header.append(html.P(subtitle, className="card-subtitle"))
    return html.Section(
        [html.Header(header, className="card-header"), *children],
        className=f"card {class_name}".strip(),
    )


def segmented(
    component_id: str, options: Sequence[tuple[str, str]], value: str, label: str
) -> html.Div:
    return html.Div(
        [
            html.Span(label, className="filter-label", id=f"{component_id}-label"),
            dcc.RadioItems(
                id=component_id,
                options=[{"label": text, "value": key} for key, text in options],
                value=value,
                inline=True,
                className="segmented",
            ),
        ],
        className="filter",
        role="group",
        **aria(labelledby=f"{component_id}-label"),
    )


def page(refresh_ms: int = 2000) -> html.Div:
    region_options = [("ALL", "All NEM")] + [(code, region_label(code)) for code in REGIONS]
    return html.Div(
        [
            dcc.Interval(id="tick", interval=refresh_ms),
            dcc.Store(id="theme"),
            dcc.Store(id="rendered"),
            dcc.Store(id="selected"),
            html.Header(
                [
                    html.Div(
                        [
                            html.H1("NEM live electricity"),
                            html.P(
                                "Facility output, emissions and spot prices across Australia's "
                                "National Electricity Market, refreshed every 5-minute dispatch "
                                "interval.",
                                className="subtitle",
                            ),
                        ]
                    ),
                    html.Div(id="feed-status", className="feed-status", **aria(live="polite")),
                ],
                className="topbar",
            ),
            html.Div(
                [
                    segmented("region", region_options, "ALL", "Region"),
                    segmented(
                        "metric",
                        [("power", "Output"), ("emissions", "Emissions")],
                        "power",
                        "Bubble size",
                    ),
                ],
                className="filters",
            ),
            html.Section(id="kpis", className="kpis", **aria(label="Key figures")),
            html.Div(
                [
                    card(
                        "Facilities",
                        dcc.Tabs(
                            id="facility-view",
                            value="map",
                            mobile_breakpoint=0,
                            className="view-tabs",
                            children=[
                                dcc.Tab(
                                    label="Map",
                                    value="map",
                                    className="view-tab",
                                    selected_className="view-tab--selected",
                                ),
                                dcc.Tab(
                                    label="Table",
                                    value="table",
                                    className="view-tab",
                                    selected_className="view-tab--selected",
                                ),
                            ],
                        ),
                        dcc.Graph(id="facility-map", config=MAP_CONFIG, className="map"),
                        html.Div(id="facility-table", className="table-scroll", hidden=True),
                        html.P(id="map-note", className="note"),
                        subtitle="Bubble area shows the selected measure; colour, the fuel class.",
                    ),
                    card("Facility details", html.Div(id="details"), class_name="details-card"),
                ],
                className="grid grid-main",
            ),
            html.Div(
                [
                    card(
                        "Generation by source",
                        dcc.Graph(id="generation", config=GRAPH_CONFIG),
                        subtitle="Facility output stacked by fuel class, AEST.",
                    ),
                    card(
                        "Output by fuel",
                        dcc.Graph(id="fuels", config=GRAPH_CONFIG),
                        subtitle="Current interval.",
                    ),
                ],
                className="grid grid-even",
            ),
            html.Div(
                [
                    card(
                        "Spot price by region",
                        dcc.Graph(id="prices", config=GRAPH_CONFIG),
                        subtitle="$/MWh, AEST.",
                    ),
                    card(
                        "Regions",
                        html.Div(id="regions", className="table-scroll"),
                        subtitle="Current interval.",
                    ),
                ],
                className="grid grid-even",
            ),
            html.Footer(
                [
                    html.Span("Data: "),
                    html.A(
                        "OpenElectricity",
                        href="https://openelectricity.org.au",
                        target="_blank",
                        rel="noopener",
                    ),
                    html.Span(
                        " (CC BY-NC 4.0). Facility generation excludes rooftop solar, so it "
                        f"runs below operational demand. nem-dashboard {__version__}."
                    ),
                ],
                className="footer",
            ),
        ],
        className="app",
    )


# Fragments re-rendered by callbacks -------------------------------------------


def feed_status(health: FeedHealth, age_seconds: float | None) -> list[Any]:
    labels = {"live": "Live", "delayed": "Delayed", "offline": "Offline", "waiting": "Waiting"}
    return [
        html.Span(
            [html.Span(className="status-dot", **aria(hidden="true")), labels[health.state]],
            className=f"status-pill status-{health.state}",
        ),
        html.Span(f"{health.detail} · {fmt_age(age_seconds)}", className="status-detail"),
    ]


def stat_tile(label: str, value: str, note: str) -> html.Div:
    return html.Div(
        [
            html.Span(label, className="tile-label"),
            html.Span(value, className="tile-value"),
            html.Span(note, className="tile-note"),
        ],
        className="tile",
    )


def kpi_tiles(stats: Kpis, region: str | None) -> list[html.Div]:
    scope = region_label(region) if region else "NEM"
    return [
        stat_tile(
            "Generation",
            fmt_gw(stats.generation_mw),
            f"{stats.facilities_reporting} facilities reporting",
        ),
        stat_tile("Operational demand", fmt_gw(stats.demand_mw), f"{scope} total"),
        stat_tile("Renewable share", fmt_share(stats.renewable_share), "of facility generation"),
        stat_tile(
            "Emissions intensity",
            fmt_intensity(stats.intensity_t_per_mwh),
            "tCO₂e per MWh generated",
        ),
        stat_tile(
            "Spot price",
            fmt_price(stats.price_per_mwh),
            "demand-weighted" if region is None else f"{scope} region",
        ),
    ]


def region_table(rows: Sequence[RegionRow], theme: Theme) -> html.Table | html.P:
    if not rows:
        return html.P("Waiting for market data.", className="empty")
    header = ["Region", "Price", "Demand", "Generation", "Renewables", "Intensity"]
    return html.Table(
        [
            html.Thead(html.Tr([html.Th(text, scope="col") for text in header])),
            html.Tbody(
                [
                    html.Tr(
                        [
                            html.Th(
                                [
                                    html.Span(
                                        className="line-key",
                                        style={"background": theme.regions.get(row.region)},
                                    ),
                                    region_label(row.region),
                                ],
                                scope="row",
                            ),
                            html.Td(fmt_price(row.price_per_mwh)),
                            html.Td(fmt_gw(row.demand_mw)),
                            html.Td(fmt_gw(row.generation_mw)),
                            html.Td(fmt_share(row.renewable_share)),
                            html.Td(fmt_intensity(row.intensity_t_per_mwh)),
                        ]
                    )
                    for row in rows
                ]
            ),
        ],
        className="data-table",
    )


def facility_table(facilities: Sequence[FacilityReading], theme: Theme) -> html.Table | html.P:
    if not facilities:
        return html.P("No facilities reporting yet.", className="empty")
    header = ["Facility", "Region", "Fuel", "Output", "Utilisation", "Emissions"]
    rows = []
    for reading in facilities:
        utilisation = (
            max(reading.power_mw, 0.0) / reading.capacity_mw if reading.capacity_mw else None
        )
        rows.append(
            html.Tr(
                [
                    html.Th(
                        [
                            html.Span(
                                className="swatch",
                                style={"background": theme.classes[fuel_class(reading.fuel_group)]},
                            ),
                            reading.facility_name,
                        ],
                        scope="row",
                    ),
                    html.Td(region_label(reading.network_region)),
                    html.Td(FUEL_GROUP_LABELS.get(reading.fuel_group, "Other")),
                    html.Td(fmt_mw(reading.power_mw)),
                    html.Td(fmt_share(utilisation)),
                    html.Td(f"{reading.emissions_t:,.1f} t"),
                ]
            )
        )
    return html.Table(
        [html.Thead(html.Tr([html.Th(text, scope="col") for text in header])), html.Tbody(rows)],
        className="data-table",
    )


def details_placeholder(top: Sequence[FacilityReading], theme: Theme) -> list[Any]:
    items = [
        html.Li(
            [
                html.Span(
                    className="swatch",
                    style={"background": theme.classes[fuel_class(r.fuel_group)]},
                ),
                html.Span(r.facility_name, className="top-name"),
                html.Span(fmt_mw(r.power_mw), className="top-value"),
            ]
        )
        for r in top
    ]
    return [
        html.P("Select a facility on the map to see its live output.", className="muted"),
        html.H3("Largest producers now", className="list-title"),
        html.Ol(items, className="top-list")
        if items
        else html.P("No facilities reporting yet.", className="empty"),
    ]


def facility_details(
    reading: FacilityReading,
    market: MarketReading | None,
    trend: Any,
    theme: Theme,
) -> list[Any]:
    utilisation = max(reading.power_mw, 0.0) / reading.capacity_mw if reading.capacity_mw else None
    output = reading.power_mw
    state = "Charging" if output < 0 else "Output"
    energy_mwh = max(output, 0.0) / 12
    intensity = reading.emissions_t / energy_mwh if energy_mwh > 0 else None
    facts = [
        (state, fmt_mw(abs(output))),
        ("Capacity", fmt_mw(reading.capacity_mw)),
        ("Utilisation", fmt_share(utilisation)),
        ("Emissions", f"{reading.emissions_t:,.1f} tCO₂e"),
        ("Intensity", fmt_intensity(intensity)),
        ("Region price", fmt_price(market.price_per_mwh if market else None)),
        ("Interval", fmt_time(reading.timestamp)),
    ]
    meter = []
    if utilisation is not None:
        meter = [
            html.Div(
                html.Div(className="meter-fill", style={"width": f"{min(utilisation, 1.0):.0%}"}),
                className="meter",
                role="meter",
                **aria(
                    valuenow=f"{utilisation:.2f}", valuemin="0", valuemax="1", label="Utilisation"
                ),
            )
        ]
    return [
        html.Div(
            [
                html.Span(
                    className="swatch swatch-lg",
                    style={"background": theme.classes[fuel_class(reading.fuel_group)]},
                ),
                html.H3(reading.facility_name),
            ],
            className="details-head",
        ),
        html.P(
            " · ".join(
                [
                    FUEL_GROUP_LABELS.get(reading.fuel_group, "Other"),
                    region_label(reading.network_region),
                    f"units {', '.join(reading.unit_codes) or MISSING}",
                ]
            ),
            className="muted",
        ),
        *meter,
        html.Dl(
            [item for label, value in facts for item in (html.Dt(label), html.Dd(value))],
            className="facts",
        ),
        html.H3("Output, last few hours", className="list-title"),
        dcc.Graph(
            figure=trend,
            config={"displayModeBar": False, "staticPlot": False},
            className="sparkline",
        ),
    ]
