"""Typed bridge between generic CLI parameters and HTTP-client scaffolding."""

from __future__ import annotations

from typing import Any, Mapping

from pydantic import BaseModel, ConfigDict

from arclith.infrastructure.settings.http_client import (
    HttpClientName,
    HttpClientSettings,
)


class HttpClientScaffoldParameters(BaseModel):
    """Validated values rendered into the HTTP-client scaffold and recipe."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    client_name: HttpClientName
    settings: HttpClientSettings

    @classmethod
    def from_adapter_params(
        cls, params: Mapping[str, Any]
    ) -> "HttpClientScaffoldParameters":
        return cls.model_validate(
            {
                "client_name": params["client_name"],
                "settings": {
                    "base_url": params["base_url"],
                    "timeout_seconds": params["timeout_seconds"],
                    "max_response_bytes": params["max_response_bytes"],
                    "follow_redirects": params["follow_redirects"],
                },
            }
        )

    def template_values(self) -> dict[str, str | bool]:
        """Return replay-safe primitive values for templates and recipes."""
        return {
            "client_name": self.client_name,
            "base_url": self.settings.base_url,
            "timeout_seconds": str(self.settings.timeout_seconds),
            "max_response_bytes": str(self.settings.max_response_bytes),
            "follow_redirects": self.settings.follow_redirects,
        }
