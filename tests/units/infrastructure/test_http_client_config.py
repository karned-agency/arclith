from pathlib import Path

import pytest
from pydantic import ValidationError

from arclith.infrastructure.config import AppConfig, load_config_dir
from arclith.infrastructure.settings.http_client import HttpClientSettings


def test_load_config_dir_loads_named_http_clients(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    outbound = config_dir / "adapters" / "outbound"
    outbound.mkdir(parents=True)
    (outbound / "http_client.yaml").write_text(
        "adapter: httpx\n"
        "clients:\n"
        "  media_storage:\n"
        "    base_url: https://media.example/v1\n"
        "    timeout_seconds: 12.5\n"
        "    max_response_bytes: 4096\n"
        "    headers:\n"
        "      Accept: application/json\n",
        encoding="utf-8",
    )

    config = load_config_dir(config_dir)

    assert config.adapters.http_client is not None
    assert config.adapters.http_client.adapter == "httpx"
    client = config.adapters.http_client.clients["media_storage"]
    assert client.base_url == "https://media.example/v1"
    assert client.headers == {"Accept": "application/json"}


@pytest.mark.parametrize(
    "base_url",
    [
        "https://user:password@media.example/v1",
        "https://media.example/v1?token=secret",
        "https://media.example/v1?",
        "https://media.example/v1?/",
        "https://media.example/v1#fragment",
        'https://media.example/"invalid',
        "https://media.example/v1\\unexpected",
    ],
)
def test_http_client_settings_rejects_unsafe_base_urls(base_url: str) -> None:
    with pytest.raises(ValidationError, match="credential-free"):
        HttpClientSettings(base_url=base_url)


@pytest.mark.parametrize(
    "headers",
    [
        {"Bad Header": "value"},
        {"Authorization": "Bearer token\ninvalid"},
    ],
)
def test_http_client_settings_rejects_unsafe_header(headers: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="header"):
        HttpClientSettings(
            base_url="https://media.example/v1",
            headers=headers,
        )


def test_http_client_settings_normalizes_http_header_names() -> None:
    settings = HttpClientSettings(
        base_url="https://media.example/v1",
        headers={" Accept ": "application/json"},
    )

    assert settings.headers == {"Accept": "application/json"}


def test_http_client_settings_rejects_automatic_redirects() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        HttpClientSettings(
            base_url="https://media.example/v1",
            follow_redirects=True,
        )


def test_app_config_keeps_http_client_optional() -> None:
    assert AppConfig().adapters.http_client is None
