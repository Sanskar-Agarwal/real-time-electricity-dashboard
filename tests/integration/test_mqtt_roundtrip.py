"""Round trips through a real MQTT broker.

Skipped unless ``MQTT_INTEGRATION_HOST`` points at a broker, e.g.::

    docker run -d -p 1883:1883 eclipse-mosquitto:2 mosquitto -c /mosquitto-no-auth.conf
    MQTT_INTEGRATION_HOST=localhost pytest tests/integration
"""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Callable, Iterator

import pytest

from nem_dashboard.config import Settings
from nem_dashboard.live_state import LiveStore
from nem_dashboard.models import PublisherStatus
from nem_dashboard.mqtt import MqttPublisher, MqttSubscriber, Topics
from tests.factories import T0, facility, market

HOST = os.environ.get("MQTT_INTEGRATION_HOST")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HOST, reason="set MQTT_INTEGRATION_HOST to run against a broker"),
]


def wait_for(condition: Callable[[], bool], timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return condition()


@pytest.fixture
def settings() -> Settings:
    # A unique prefix keeps parallel runs and leftover retained messages apart.
    return Settings(
        _env_file=None,
        mqtt_host=HOST or "localhost",
        mqtt_port=int(os.environ.get("MQTT_INTEGRATION_PORT", "1883")),
        mqtt_topic_prefix=f"nem-test/{uuid.uuid4().hex}",
    )


@pytest.fixture
def publisher(settings: Settings) -> Iterator[MqttPublisher]:
    publisher = MqttPublisher(settings)
    assert publisher.start(wait=10), "broker not reachable"
    yield publisher
    publisher.stop()


def test_live_readings_reach_the_dashboard_store(
    settings: Settings, publisher: MqttPublisher
) -> None:
    store = LiveStore()
    subscriber = MqttSubscriber(settings, store.handle)
    assert subscriber.start(wait=10)
    try:
        topics = Topics(settings.mqtt_topic_prefix)
        # The subscription is made in the connect callback; give the SUBACK a moment.
        time.sleep(0.5)
        publisher.publish(topics.facility("NSW1", "LIVE"), facility("LIVE").to_bytes())
        publisher.publish(topics.market("NSW1"), market().to_bytes())
        assert wait_for(lambda: store.version == 2)
        snapshot = store.snapshot()
        assert snapshot.facilities["LIVE"].power_mw == 100.0
        assert snapshot.market["NSW1"].timestamp == T0
    finally:
        subscriber.stop()


def test_retained_state_reaches_a_subscriber_that_connects_later(
    settings: Settings, publisher: MqttPublisher
) -> None:
    topics = Topics(settings.mqtt_topic_prefix)
    status = PublisherStatus(state="online", updated_at=T0, version="test")
    publisher.publish(topics.facility("SA1", "LATE"), facility("LATE").to_bytes(), retain=True)
    publisher.publish(topics.status, status.to_bytes(), retain=True)
    time.sleep(0.5)  # let QoS 1 publishes complete before the late subscriber arrives

    store = LiveStore()
    subscriber = MqttSubscriber(settings, store.handle)
    assert subscriber.start(wait=10)
    try:
        assert wait_for(lambda: store.version == 2)
        assert store.snapshot().publisher == status
    finally:
        subscriber.stop()
        # Clear the retained messages so the broker is left as it was found.
        publisher.publish(topics.facility("SA1", "LATE"), b"", retain=True)
        publisher.publish(topics.status, b"", retain=True)
        time.sleep(0.5)
