from __future__ import annotations

from typing import Annotated, TypeAlias
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator,
    Field,
    PositiveFloat,
    PositiveInt,
    StringConstraints,
)

from arclith.domain.models.http import HttpHeaders
from arclith.infrastructure.settings._base import SettingsModel

HttpClientName: TypeAlias = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        pattern=r"^[a-z][a-z0-9_]*$",
        min_length=1,
    ),
]
HttpClientAdapter: TypeAlias = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
]


def _normalize_http_client_base_url(value: str) -> str:
    normalized = value.strip().rstrip("/")
    if not _is_safe_base_url(normalized):
        raise ValueError(
            "http-client base_url must be a credential-free HTTP URL without query or fragment"
        )
    return normalized


def _is_safe_base_url(value: str) -> bool:
    parsed = urlsplit(value)
    return not any(
        (
            any(character.isspace() for character in value),
            '"' in value,
            "\\" in value,
            parsed.scheme not in {"http", "https"},
            not parsed.hostname,
            parsed.username is not None,
            parsed.password is not None,
            parsed.query,
            parsed.fragment,
        )
    )


HttpClientBaseUrl: TypeAlias = Annotated[
    str, AfterValidator(_normalize_http_client_base_url)
]


class HttpClientSettings(SettingsModel):
    """One named remote endpoint, shared by a project-specific adapter."""

    base_url: HttpClientBaseUrl
    timeout_seconds: PositiveFloat = 30.0
    max_response_bytes: PositiveInt = 10 * 1024 * 1024
    follow_redirects: bool = False
    headers: HttpHeaders = Field(default_factory=dict)


class HttpClientsSettings(SettingsModel):
    """Configuration of one HTTP transport adapter and its named remote clients."""

    adapter: HttpClientAdapter = "httpx"
    clients: dict[HttpClientName, HttpClientSettings] = Field(min_length=1)
