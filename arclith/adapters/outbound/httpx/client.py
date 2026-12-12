from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx

from arclith.domain.ports.outbound.http_client import (
    HttpClientInvalidRequest,
    HttpClientPort,
    HttpClientResponseTooLarge,
    HttpClientTimeout,
    HttpClientUnsupportedContentEncoding,
    HttpClientUnavailable,
    HttpRequest,
    HttpResponse,
)
from arclith.infrastructure.settings.http_client import HttpClientSettings


def _identity_encoding_headers(headers: Mapping[str, str]) -> httpx.Headers:
    """Return request headers that prevent automatic response decompression."""
    identity_headers = httpx.Headers(headers)
    identity_headers["Accept-Encoding"] = "identity"
    return identity_headers


class HttpxClient(HttpClientPort):
    """HTTPX implementation with identity encoding and a bounded response body."""

    def __init__(
        self,
        client_name: str,
        settings: HttpClientSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client_name = client_name
        self._max_response_bytes = settings.max_response_bytes
        self._client = httpx.AsyncClient(
            base_url=settings.base_url,
            headers=_identity_encoding_headers(settings.headers),
            timeout=settings.timeout_seconds,
            follow_redirects=False,
            transport=transport,
        )

    async def __aenter__(self) -> "HttpxClient":
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.aclose()

    async def request(self, request: HttpRequest) -> HttpResponse:
        try:
            async with self._client.stream(
                request.method,
                request.path,
                headers=_identity_encoding_headers(request.headers),
                params=request.query,
                content=request.content,
            ) as response:
                if self._has_no_body(request, response):
                    await self._drain_raw_response(response)
                    content = b""
                else:
                    self._assert_supported_content_encoding(response)
                    self._assert_declared_size(response)
                    content = await self._read_bounded_content(response)
        except HttpClientResponseTooLarge:
            raise
        except httpx.TimeoutException as exc:
            raise HttpClientTimeout(
                f"HTTP client '{self._client_name}' timed out"
            ) from exc
        except httpx.RequestError as exc:
            raise HttpClientUnavailable(
                f"HTTP client '{self._client_name}' is unavailable"
            ) from exc
        except (TypeError, ValueError) as exc:
            raise HttpClientInvalidRequest(
                f"HTTP client '{self._client_name}' received an invalid request"
            ) from exc

        return HttpResponse(
            status_code=response.status_code,
            headers=dict(response.headers),
            content=content,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    def _assert_supported_content_encoding(self, response: httpx.Response) -> None:
        content_encoding = response.headers.get("content-encoding", "identity")
        if content_encoding.strip().lower() not in {"", "identity"}:
            raise HttpClientUnsupportedContentEncoding(
                f"HTTP client '{self._client_name}' does not support "
                f"response Content-Encoding {content_encoding!r}"
            )

    @staticmethod
    def _has_no_body(request: HttpRequest, response: httpx.Response) -> bool:
        return request.method == "HEAD" or response.status_code == 304

    @staticmethod
    async def _drain_raw_response(response: httpx.Response) -> None:
        async for _ in response.aiter_raw():
            pass

    def _assert_declared_size(self, response: httpx.Response) -> None:
        content_length = response.headers.get("content-length")
        if content_length is None:
            return
        try:
            declared_size = int(content_length)
        except ValueError:
            return
        if declared_size > self._max_response_bytes:
            raise HttpClientResponseTooLarge(
                f"HTTP client '{self._client_name}' response exceeds "
                f"max_response_bytes={self._max_response_bytes}"
            )

    async def _read_bounded_content(self, response: httpx.Response) -> bytes:
        content = bytearray()
        async for chunk in response.aiter_bytes():
            if len(content) + len(chunk) > self._max_response_bytes:
                raise HttpClientResponseTooLarge(
                    f"HTTP client '{self._client_name}' response exceeds "
                    f"max_response_bytes={self._max_response_bytes}"
                )
            content.extend(chunk)
        return bytes(content)
