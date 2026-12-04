from __future__ import annotations

import re
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import (
    Field,
    PositiveFloat,
    PositiveInt,
    StringConstraints,
    field_validator,
)

from arclith.infrastructure.settings._base import SettingsModel

HttpClientName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        pattern=r"^[a-z][a-z0-9_]*$",
        min_length=1,
    ),
]
HttpClientAdapter = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
]
_HEADER_NAME = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")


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


class HttpClientSettings(SettingsModel):
    """One named remote endpoint, shared by a project-specific adapter."""

    base_url: str
    timeout_seconds: PositiveFloat = 30.0
    max_response_bytes: PositiveInt = 10 * 1024 * 1024
    follow_redirects: bool = False
    headers: dict[str, str] = Field(default_factory=dict)

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        normalized = value.strip().rstrip("/")
        if not _is_safe_base_url(normalized):
            raise ValueError(
                "http-client base_url must be a credential-free HTTP URL without query or fragment"
            )
        return normalized

    @field_validator("headers")
    @classmethod
    def validate_headers(cls, value: dict[str, str]) -> dict[str, str]:
        normalized: dict[str, str] = {}
        for name, header_value in value.items():
            key = name.strip()
            if not _HEADER_NAME.fullmatch(key):
                raise ValueError("http-client header names must be valid HTTP tokens")
            if "\r" in header_value or "\n" in header_value:
                raise ValueError("http-client header values must not contain newlines")
            normalized[key] = header_value
        return normalized


class HttpClientsSettings(SettingsModel):
    """Configuration of one HTTP transport adapter and its named remote clients."""

    adapter: HttpClientAdapter = "httpx"
    clients: dict[HttpClientName, HttpClientSettings] = Field(min_length=1)
