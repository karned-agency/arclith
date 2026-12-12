import asyncio
from pathlib import Path

import pytest

from arclith import Arclith
from arclith.adapters.outbound.httpx import HttpxClient
from arclith.domain.ports.outbound.http_client import (
    HttpClientPort,
    HttpRequest,
    HttpResponse,
)
from arclith.infrastructure.config import AppConfig
from arclith.infrastructure.http_client_factory import (
    HttpClientRegistry,
    build_http_client,
)


class StubHttpClient(HttpClientPort):
    async def request(self, request: HttpRequest) -> HttpResponse:
        return HttpResponse(status_code=204, headers={}, content=request.content or b"")

    async def aclose(self) -> None:
        return None


def _config(adapter: str = "httpx") -> AppConfig:
    return AppConfig.model_validate(
        {
            "adapters": {
                "http_client": {
                    "adapter": adapter,
                    "clients": {
                        "media_storage": {
                            "base_url": "https://media.example/v1",
                        }
                    },
                }
            }
        }
    )


def test_default_registry_builds_httpx_client(logger) -> None:
    client = build_http_client(_config(), "media_storage", logger)

    assert isinstance(client, HttpxClient)
    asyncio.run(client.aclose())


def test_custom_registry_builds_project_client(logger) -> None:
    expected = StubHttpClient()
    registry = HttpClientRegistry().register(
        "project", lambda _name, _settings, _logger: expected
    )

    assert (
        build_http_client(
            _config("project"), "media_storage", logger, registry=registry
        )
        is expected
    )


def test_http_client_factory_requires_known_client(logger) -> None:
    with pytest.raises(ValueError, match="not configured"):
        build_http_client(_config(), "unknown", logger)


def test_http_client_factory_requires_registered_adapter(logger) -> None:
    with pytest.raises(ValueError, match="not registered"):
        build_http_client(_config("unknown"), "media_storage", logger)


def test_http_client_factory_requires_configuration(logger) -> None:
    with pytest.raises(ValueError, match="adapters.http_client"):
        build_http_client(AppConfig(), "media_storage", logger)


def test_arclith_facade_builds_named_http_client(tmp_path: Path) -> None:
    config_dir = tmp_path / "config" / "adapters" / "outbound"
    config_dir.mkdir(parents=True)
    (config_dir / "http_client.yaml").write_text(
        "adapter: httpx\nclients:\n  media_storage:\n    base_url: https://media.example/v1\n",
        encoding="utf-8",
    )

    client = Arclith(tmp_path / "config").http_client("media_storage")

    assert isinstance(client, HttpxClient)
    asyncio.run(client.aclose())
