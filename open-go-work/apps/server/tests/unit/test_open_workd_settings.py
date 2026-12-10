import pytest
from pydantic import ValidationError

from config import Settings
from modules.open_workd.domain.protocol import HEARTBEAT_INTERVAL_SECONDS

MIN_STALE_AFTER_SEC = 2 * HEARTBEAT_INTERVAL_SECONDS


def test_should_reject_stale_threshold_when_below_two_heartbeat_intervals() -> None:
    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None, open_workd_stale_after_sec=MIN_STALE_AFTER_SEC - 1)
    message = str(excinfo.value)
    assert "OGW_OPEN_WORKD_STALE_AFTER_SEC" in message
    assert str(MIN_STALE_AFTER_SEC - 1) in message
    assert str(MIN_STALE_AFTER_SEC) in message


def test_should_accept_stale_threshold_when_exactly_minimum() -> None:
    settings = Settings(_env_file=None, open_workd_stale_after_sec=MIN_STALE_AFTER_SEC)
    assert settings.open_workd_stale_after_sec == MIN_STALE_AFTER_SEC


def test_should_accept_default_stale_threshold() -> None:
    assert Settings(_env_file=None).open_workd_stale_after_sec >= MIN_STALE_AFTER_SEC


def test_should_default_tunnel_upstream_overrides_to_empty() -> None:
    settings = Settings(_env_file=None)
    assert settings.open_workd_tunnel_gateway_url == ""
    assert settings.open_workd_tunnel_approvals_url == ""


def test_should_read_tunnel_gateway_url_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OGW_OPEN_WORKD_TUNNEL_GATEWAY_URL", "http://127.0.0.1:9")
    assert Settings(_env_file=None).open_workd_tunnel_gateway_url == "http://127.0.0.1:9"
