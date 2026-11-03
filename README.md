# Real-Time Electricity Dashboard

[![CI](https://github.com/Sanskar-Agarwal/real-time-electricity-dashboard/actions/workflows/ci.yml/badge.svg)](https://github.com/Sanskar-Agarwal/real-time-electricity-dashboard/actions/workflows/ci.yml)

A streaming data pipeline and live dashboard for Australia's National Electricity Market (NEM). A publisher follows the market interval by interval: it pulls facility generation, CO₂ emissions, spot prices and demand from the OpenElectricity API, cleans and joins them, and streams them over MQTT. A Dash web app subscribes to the stream and renders a live map and charts.

Data arrives a few minutes after each 5-minute dispatch interval closes, which is as fresh as OpenElectricity publishes it. Nothing is replayed from files.

---

## Features

- **Live map** of every operating facility. Bubble area shows current output or emissions, and colour shows the fuel class. Click a facility for its live output, utilisation, emissions intensity and recent trend. A table view lists every facility.
- **Headline figures**: generation, operational demand, renewable share, emissions intensity and demand-weighted spot price, for the whole NEM or one region.
- **Charts**: generation by source over the last few hours, output by fuel this interval, spot price by region, and a region summary table.
- **Resilient ingestion**: batched API requests, throttling, retries with backoff that honours `Retry-After`, and watermarks that make publishing idempotent across restarts.
- **Reliable streaming**: retained MQTT messages, so a new dashboard shows the current state immediately. A last-will status topic marks the publisher online or offline, and clients reconnect on their own.
- **Operations**: Docker Compose stack, `/healthz` endpoint, JSON logging, typed configuration from environment variables, and CI running lint, type checks and tests (including tests against a real broker).

---

## Architecture

```mermaid
flowchart LR
    API["OpenElectricity API<br/>facilities · facility data · market"]
    P["Publisher<br/><code>nem-dashboard publish</code>"]
    B[("MQTT broker<br/>Mosquitto")]
    D["Dashboard<br/><code>nem-dashboard serve</code>"]
    API -- "poll each interval" --> P
    P -- "retained JSON messages" --> B
    B -- "subscribe nem/v1/#" --> D
    D --> Browser
```

1. **Ingest**: load the operating facilities once (refreshed every 12 hours), then poll the market endpoint. Facility data is only fetched once a new interval appears, in batches of 30 facilities, the API's limit.
2. **Clean**: roll per-unit power and emissions up to one reading per facility and interval. Battery charging and pumping stay as negative output, and idle facilities report 0 MW so the map never freezes on a stale value.
3. **Publish**: send each new reading to MQTT exactly once, tracked by per-region and per-facility watermarks.
4. **Subscribe and visualise**: a thread-safe store keeps the latest state and a rolling history, and the Dash app re-renders only when new data has arrived.

---

## Quick start

You need a free OpenElectricity API key from [platform.openelectricity.org.au](https://platform.openelectricity.org.au).

### Docker Compose

```bash
cp .env.example .env    # then set OPENELECTRICITY_API_KEY
docker compose up --build -d
```

Open <http://localhost:8050>. The stack runs Mosquitto, the publisher and the dashboard. `docker compose logs -f publisher` shows each interval as it is published.

### Local Python

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
docker compose up -d broker     # or point MQTT_HOST at any broker
nem-dashboard publish           # terminal 1
nem-dashboard serve             # terminal 2
```

`nem-dashboard serve` uses Flask's development server. In production, run `gunicorn --workers 1 --threads 8 nem_dashboard.dashboard.wsgi:server`, as the Docker image does. Live state is held in process memory, so use one worker and scale with threads.

---

## Configuration

Settings come from environment variables or a `.env` file. [`.env.example`](.env.example) lists them all.

| Variable | Default | Purpose |
|---|---|---|
| `OPENELECTRICITY_API_KEY` | (required) | API key for the publisher |
| `REGIONS` | all | Comma-separated regions to track, e.g. `NSW1,VIC1` |
| `POLL_SECONDS` | `30` | How often to check for a new interval |
| `BACKFILL_MINUTES` | `60` | History published on start-up |
| `MQTT_HOST` / `MQTT_PORT` | `localhost` / `1883` | Broker address |
| `MQTT_USERNAME` / `MQTT_PASSWORD` / `MQTT_TLS` | unset / unset / `false` | Broker authentication and TLS |
| `MQTT_TOPIC_PREFIX` | `nem/v1` | Namespace for all topics |
| `DASHBOARD_HOST` / `DASHBOARD_PORT` | `127.0.0.1` / `8050` | Dashboard bind address |
| `HISTORY_HOURS` | `6` | Window kept for the time-series charts |
| `LOG_LEVEL` / `LOG_FORMAT` | `INFO` / `text` | `LOG_FORMAT=json` for log shippers |

---

## MQTT topics

| Topic | Payload | Retained |
|---|---|---|
| `nem/v1/facility/{region}/{facility_code}` | One facility's reading for one interval | yes |
| `nem/v1/market/{region}` | Spot price and demand for one interval | yes |
| `nem/v1/status/publisher` | Publisher heartbeat; the broker sends `offline` if it disconnects | yes |

A facility reading looks like this:

```json
{
  "kind": "facility",
  "facility_code": "BAYSW",
  "facility_name": "Bayswater",
  "network_region": "NSW1",
  "fuel_tech": "coal_black",
  "fuel_group": "coal",
  "latitude": -32.3957,
  "longitude": 150.9497,
  "capacity_mw": 2740.0,
  "timestamp": "2026-11-04T12:00:00+10:00",
  "power_mw": 1984.5,
  "emissions_t": 150.2,
  "unit_codes": ["BW01", "BW02", "BW03", "BW04"]
}
```

Timestamps are NEM market time (AEST, UTC+10). `power_mw` is net output and is negative while a battery charges. `emissions_t` is tonnes of CO₂-equivalent over the 5-minute interval.

---

## Development

```bash
make install     # editable install with dev and server extras
make check       # ruff, mypy (strict) and pytest with coverage
pre-commit install
```

The integration tests run against a real broker and are skipped unless one is available:

```bash
docker compose up -d broker
MQTT_INTEGRATION_HOST=localhost pytest tests/integration
```

---

## Project structure

```
real-time-electricity-dashboard
├── src/nem_dashboard
│   ├── openelectricity.py   API client: batching, throttling, retries
│   ├── transform.py         facility registry and per-interval readings
│   ├── producer.py          polling loop, watermarks, MQTT publishing
│   ├── mqtt.py              topics and reconnecting MQTT clients
│   ├── live_state.py        thread-safe store behind the dashboard
│   ├── metrics.py           KPIs and chart series from a snapshot
│   ├── dashboard/           Dash app, figures, layout, styles
│   ├── models.py            message schemas
│   ├── config.py            settings from environment variables
│   └── cli.py               `nem-dashboard publish | serve`
├── tests                    unit and broker integration tests
├── deploy/mosquitto         broker configuration
├── Dockerfile
├── docker-compose.yml
└── pyproject.toml
```

---

## Data

Electricity data is provided by [OpenElectricity](https://openelectricity.org.au) under CC BY-NC 4.0, for non-commercial use. Facility-level generation covers scheduled and semi-scheduled facilities and excludes rooftop solar, so it runs below operational demand.

---

## Author

Sanskar Agarwal
