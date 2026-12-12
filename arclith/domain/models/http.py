"""Pydantic value types shared by provider-neutral HTTP contracts."""

from __future__ import annotations

import re
from typing import Annotated, TypeAlias

from pydantic import AfterValidator

_HTTP_TOKEN = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")


def _normalize_http_method(value: str) -> str:
    normalized = value.strip().upper()
    if not _HTTP_TOKEN.fullmatch(normalized):
        raise ValueError("HTTP method must be a valid token")
    return normalized


def _normalize_http_header_name(value: str) -> str:
    normalized = value.strip()
    if not _HTTP_TOKEN.fullmatch(normalized):
        raise ValueError("HTTP header names must be valid HTTP tokens")
    return normalized


def _validate_http_header_value(value: str) -> str:
    if "\r" in value or "\n" in value:
        raise ValueError("HTTP header values must not contain newlines")
    return value


HttpMethod: TypeAlias = Annotated[str, AfterValidator(_normalize_http_method)]
HttpHeaderName: TypeAlias = Annotated[str, AfterValidator(_normalize_http_header_name)]
HttpHeaderValue: TypeAlias = Annotated[str, AfterValidator(_validate_http_header_value)]
HttpHeaders: TypeAlias = dict[HttpHeaderName, HttpHeaderValue]
