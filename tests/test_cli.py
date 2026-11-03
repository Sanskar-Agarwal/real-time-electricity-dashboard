from __future__ import annotations

from pathlib import Path

import pytest

from nem_dashboard import __version__
from nem_dashboard.cli import main


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Run from an empty directory so a developer's .env is never picked up.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENELECTRICITY_API_KEY", raising=False)


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_a_command_is_required(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main([])
    assert excinfo.value.code == 2


def test_publish_without_an_api_key_explains_how_to_get_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["publish"]) == 2
    assert "OPENELECTRICITY_API_KEY is not set" in capsys.readouterr().out


def test_invalid_configuration_is_reported_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MQTT_PORT", "not-a-port")
    assert main(["publish"]) == 2
    assert "Invalid configuration" in capsys.readouterr().err
