from __future__ import annotations

from collections.abc import Callable

from arclith.domain.ports.outbound.http_client import HttpClientPort
from arclith.domain.ports.outbound.logger import Logger
from arclith.infrastructure.config import AppConfig
from arclith.infrastructure.settings.http_client import HttpClientSettings

HttpClientFactory = Callable[[str, HttpClientSettings, Logger], HttpClientPort]


class HttpClientRegistry:
    """Registry mapping a configured transport adapter to a client factory."""

    def __init__(self) -> None:
        self._factories: dict[str, HttpClientFactory] = {}

    def register(self, name: str, factory: HttpClientFactory) -> "HttpClientRegistry":
        self._factories[name] = factory
        return self

    def build(
        self, config: AppConfig, client_name: str, logger: Logger
    ) -> HttpClientPort:
        configured = config.adapters.http_client
        if configured is None:
            raise ValueError(
                "adapters.http_client is required to build an outbound HTTP client"
            )
        settings = configured.clients.get(client_name)
        if settings is None:
            available = ", ".join(sorted(configured.clients)) or "(none)"
            raise ValueError(
                f"HTTP client '{client_name}' is not configured. Available: {available}."
            )
        factory = self._factories.get(configured.adapter)
        if factory is None:
            raise ValueError(
                f"HTTP client adapter '{configured.adapter}' not registered. "
                f"Available: {sorted(self._factories)}."
            )
        return factory(client_name, settings, logger)


def build_http_client(
    config: AppConfig,
    client_name: str,
    logger: Logger,
    *,
    registry: HttpClientRegistry | None = None,
) -> HttpClientPort:
    """Build one named client; callers own its async shutdown lifecycle."""
    active_registry = registry or default_http_client_registry()
    return active_registry.build(config, client_name, logger)


def default_http_client_registry() -> HttpClientRegistry:
    return HttpClientRegistry().register("httpx", _build_httpx)


def _build_httpx(
    client_name: str,
    settings: HttpClientSettings,
    _logger: Logger,
) -> HttpClientPort:
    from arclith.adapters.outbound.httpx import HttpxClient

    return HttpxClient(client_name, settings)
