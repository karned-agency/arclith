from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Annotated, TypeAlias
from urllib.parse import unquote, urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from arclith.domain.models.http import HttpHeaders, HttpMethod


def _is_relative_http_path(value: str) -> bool:
    parsed = urlsplit(value)
    return not any(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.query,
            parsed.fragment,
            value.startswith("//"),
            "\\" in value,
        )
    )


def _normalize_relative_http_path(value: str) -> str:
    normalized = value.strip()
    if not _is_relative_http_path(normalized):
        raise ValueError("HTTP request path must be relative to the configured client")

    relative = urlsplit(normalized).path.lstrip("/")
    if not _is_relative_http_path(relative):
        raise ValueError("HTTP request path must be relative to the configured client")
    decoded_segments = unquote(relative).split("/")
    if any(segment in {".", ".."} for segment in decoded_segments):
        raise ValueError("HTTP request path must not contain traversal segments")
    return relative


RelativeHttpPath: TypeAlias = Annotated[
    str, AfterValidator(_normalize_relative_http_path)
]


class HttpClientError(Exception):
    """Base error raised by the technical outbound HTTP client."""


class HttpClientInvalidRequest(HttpClientError):
    """Raised before I/O when a request would escape its configured client."""


class HttpClientTimeout(HttpClientError):
    """Raised when the configured timeout expires during an outbound call."""


class HttpClientUnavailable(HttpClientError):
    """Raised when the configured remote service cannot be reached."""


class HttpClientResponseTooLarge(HttpClientError):
    """Raised when a response exceeds the configured byte limit."""


class HttpClientUnsupportedContentEncoding(HttpClientError):
    """Raised before reading a response with an unsupported content encoding."""


class _HttpModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class HttpRequest(_HttpModel):
    """One provider-neutral HTTP request relative to a configured base URL.

    ``path`` is intentionally relative: a client configuration owns the remote
    origin and optional API prefix. Leading slashes are accepted for ergonomic
    use and normalized as relative paths; absolute URLs, query strings,
    fragments and traversal segments are rejected.
    """

    method: HttpMethod
    path: RelativeHttpPath = ""
    headers: HttpHeaders = Field(default_factory=dict)
    query: dict[str, str | tuple[str, ...]] = Field(default_factory=dict)
    content: bytes | None = None


class HttpResponse(_HttpModel):
    """A bounded HTTP response returned without business-status interpretation."""

    status_code: Annotated[int, Field(ge=100, le=599)]
    headers: HttpHeaders = Field(default_factory=dict)
    content: bytes = b""

    @property
    def is_success(self) -> bool:
        """Return whether the response carries a 2xx status code."""
        return 200 <= self.status_code < 300


class HttpClientPort(ABC):
    """Technical outbound port for a configured remote HTTP service.

    Status codes are returned in :class:`HttpResponse`; a project adapter maps
    them to its own business errors. This keeps retry, idempotency and terminal
    failure policy with the calling use case.
    """

    @abstractmethod
    async def request(self, request: HttpRequest) -> HttpResponse:
        """Send one request relative to this client's configured base URL."""
        raise NotImplementedError  # pragma: no cover

    @abstractmethod
    async def aclose(self) -> None:
        """Release transport resources when the application shuts down."""
        raise NotImplementedError  # pragma: no cover
