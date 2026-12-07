from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, create_autospec

import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from nem_dashboard.config import Settings
from nem_dashboard.mqtt import MqttPublisher, MqttSubscriber, Topics


def make_settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


def fake_client() -> MagicMock:
    client: MagicMock = create_autospec(mqtt.Client, instance=True)
    client.publish.return_value = MagicMock(rc=mqtt.MQTT_ERR_SUCCESS)
    return client


def connack(success: bool) -> ReasonCode:
    return ReasonCode(PacketTypes.CONNACK, "Success" if success else "Not authorized")


def test_topic_layout() -> None:
    topics = Topics("nem/v1")
    assert topics.facility("NSW1", "BAYSW") == "nem/v1/facility/NSW1/BAYSW"
    assert topics.market("SA1") == "nem/v1/market/SA1"
    assert topics.status == "nem/v1/status/publisher"
    assert topics.everything == "nem/v1/#"


def test_codes_cannot_escape_their_topic_level() -> None:
    assert Topics("p").facility("NSW1", "A/B+#") == "p/facility/NSW1/A_B__"


def test_publisher_registers_a_retained_last_will() -> None:
    client = fake_client()
    MqttPublisher(make_settings(), will=("nem/v1/status/publisher", b"offline"), client=client)
    client.will_set.assert_called_once_with(
        "nem/v1/status/publisher", b"offline", qos=1, retain=True
    )


def test_publisher_uses_the_configured_qos() -> None:
    client = fake_client()
    MqttPublisher(make_settings(mqtt_qos=2), client=client).publish("t", b"x", retain=True)
    client.publish.assert_called_once_with("t", b"x", qos=2, retain=True)


def test_publish_failures_are_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    client = fake_client()
    client.publish.return_value = MagicMock(rc=mqtt.MQTT_ERR_QUEUE_SIZE)
    MqttPublisher(make_settings(), client=client).publish("t", b"x")
    assert "Publishing to t failed" in caplog.text


def test_start_connects_in_the_background() -> None:
    client = fake_client()
    publisher = MqttPublisher(make_settings(mqtt_host="broker", mqtt_port=1884), client=client)
    assert publisher.start(wait=0) is False  # the fake never fires on_connect
    client.connect_async.assert_called_once_with("broker", 1884, keepalive=60)
    client.loop_start.assert_called_once()


def test_subscriber_resubscribes_on_every_connect() -> None:
    client = fake_client()
    subscriber = MqttSubscriber(make_settings(), lambda topic, payload: None, client=client)
    for _ in range(2):
        subscriber._on_connect(client, None, MagicMock(), connack(True), None)
    assert client.subscribe.call_count == 2
    client.subscribe.assert_called_with("nem/v1/#", qos=1)
    assert subscriber.is_connected


def test_refused_connections_do_not_subscribe() -> None:
    client = fake_client()
    subscriber = MqttSubscriber(make_settings(), lambda topic, payload: None, client=client)
    subscriber._on_connect(client, None, MagicMock(), connack(False), None)
    client.subscribe.assert_not_called()
    assert not subscriber.is_connected


def test_disconnects_clear_the_connected_flag() -> None:
    client = fake_client()
    subscriber = MqttSubscriber(make_settings(), lambda topic, payload: None, client=client)
    subscriber._on_connect(client, None, MagicMock(), connack(True), None)
    lost = ReasonCode(PacketTypes.DISCONNECT, "Unspecified error")
    subscriber._on_disconnect(client, None, MagicMock(), lost, None)
    assert not subscriber.is_connected


@pytest.mark.parametrize("payload", [b"{}", bytearray(b"{}"), b"", bytearray()])
def test_subscriber_delivers_immutable_bytes(payload: bytes | bytearray) -> None:
    received: list[tuple[str, bytes]] = []

    def handler(topic: str, data: bytes) -> None:
        received.append((topic, data))

    client = fake_client()
    subscriber = MqttSubscriber(make_settings(), handler, client=client)
    message = MagicMock(spec=mqtt.MQTTMessage, topic="nem/v1/market/NSW1", payload=payload)
    expected = bytes(payload)

    subscriber._on_message(client, None, message)
    if isinstance(payload, bytearray):
        payload.extend(b"changed after delivery")

    assert received == [("nem/v1/market/NSW1", expected)]
    assert isinstance(received[0][1], bytes)


def test_handler_errors_do_not_kill_the_network_thread(caplog: pytest.LogCaptureFixture) -> None:
    received: list[tuple[str, bytes]] = []

    def handler(topic: str, payload: bytes) -> None:
        received.append((topic, payload))
        raise ValueError("bad payload")

    client = fake_client()
    subscriber = MqttSubscriber(make_settings(), handler, client=client)
    message = mqtt.MQTTMessage(topic=b"nem/v1/market/NSW1")
    message.payload = b"{}"
    subscriber._on_message(client, None, message)

    assert received == [("nem/v1/market/NSW1", b"{}")]
    assert "Failed to handle message on nem/v1/market/NSW1" in caplog.text
