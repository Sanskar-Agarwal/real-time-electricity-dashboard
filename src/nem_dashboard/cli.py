"""Command-line entry point: ``nem-dashboard <command>``."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from collections.abc import Sequence
from datetime import UTC, datetime

from pydantic import ValidationError

from nem_dashboard import __version__
from nem_dashboard.config import Settings
from nem_dashboard.logging_setup import configure_logging
from nem_dashboard.models import PublisherStatus
from nem_dashboard.mqtt import MqttPublisher, Topics
from nem_dashboard.openelectricity import OpenElectricityClient, OpenElectricityError
from nem_dashboard.producer import Producer

log = logging.getLogger("nem_dashboard")

API_KEY_HELP = (
    "Create a free key at https://platform.openelectricity.org.au and set OPENELECTRICITY_API_KEY."
)


def _stop_on_signals() -> threading.Event:
    stop = threading.Event()

    def handle(signum: int, _frame: object) -> None:
        log.info("Received %s; shutting down", signal.Signals(signum).name)
        stop.set()

    signal.signal(signal.SIGINT, handle)
    signal.signal(signal.SIGTERM, handle)
    return stop


def run_publisher(settings: Settings) -> int:
    if not settings.api_key:
        log.error("OPENELECTRICITY_API_KEY is not set. %s", API_KEY_HELP)
        return 2

    topics = Topics(settings.mqtt_topic_prefix)
    last_will = PublisherStatus(
        state="offline", updated_at=datetime.now(UTC), version=__version__
    ).to_bytes()
    stop = _stop_on_signals()

    with OpenElectricityClient(
        api_key=settings.api_key,
        base_url=settings.openelectricity_base_url,
        timeout=settings.http_timeout_seconds,
        max_retries=settings.http_max_retries,
        min_request_interval=settings.request_spacing_seconds,
        # Waiting on the stop event lets a shutdown cut a retry backoff short.
        sleep=stop.wait,
    ) as api:
        publisher = MqttPublisher(settings, will=(topics.status, last_will))
        publisher.start()
        producer = Producer(api, publisher, settings)
        try:
            producer.refresh_registry(force=True)
            producer.run(stop)
        except OpenElectricityError as exc:
            if exc.is_auth_error:
                log.error("The OpenElectricity API rejected the key: %s. %s", exc, API_KEY_HELP)
                return 2
            log.error("Could not load facility metadata: %s", exc)
            return 1
        finally:
            producer.publish_status("offline")
            publisher.stop()
    return 0


def run_dashboard(settings: Settings) -> int:
    # Imported lazily so the publisher does not pay for loading Dash and Plotly.
    from nem_dashboard.dashboard import build_app

    app = build_app(settings)
    log.info("Dashboard on http://%s:%s", settings.dashboard_host, settings.dashboard_port)
    app.run(host=settings.dashboard_host, port=settings.dashboard_port, debug=False)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nem-dashboard",
        description="Stream live NEM electricity data over MQTT and visualise it.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "publish", help="poll the OpenElectricity API and publish new intervals to MQTT"
    )
    commands.add_parser(
        "serve", help="run the dashboard (development server; use gunicorn in production)"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = Settings()
    except ValidationError as exc:
        print(f"Invalid configuration:\n{exc}", file=sys.stderr)
        return 2
    configure_logging(settings.log_level, settings.log_format)
    if args.command == "publish":
        return run_publisher(settings)
    if args.command == "serve":
        return run_dashboard(settings)
    raise AssertionError(f"unhandled command {args.command!r}")


if __name__ == "__main__":
    raise SystemExit(main())
