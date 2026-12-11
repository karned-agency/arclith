from collections.abc import AsyncIterator
from gzip import compress

import httpcore
import httpx
import pytest

from arclith.adapters.outbound.httpx import HttpxClient
from arclith.domain.ports.outbound.http_client import (
    HttpClientResponseTooLarge,
    HttpClientTimeout,
    HttpClientUnsupportedContentEncoding,
    HttpClientUnavailable,
    HttpRequest,
)
from arclith.infrastructure.settings.http_client import HttpClientSettings


def _settings(**updates: object) -> HttpClientSettings:
    values: dict[str, object] = {
        "base_url": "https://remote.example/v1",
        "timeout_seconds": 2.0,
        "max_response_bytes": 64,
        "headers": {"Accept": "application/json"},
    }
    values.update(updates)
    return HttpClientSettings.model_validate(values)


async def test_httpx_client_returns_status_without_business_interpretation() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://remote.example/v1/documents?page=2"
        assert request.headers["accept"] == "application/json"
        assert request.headers["x-request-id"] == "request-1"
        return httpx.Response(404, headers={"X-Reason": "missing"}, content=b"absent")

    client = HttpxClient(
        "documents",
        _settings(),
        transport=httpx.MockTransport(handler),
    )
    try:
        response = await client.request(
            HttpRequest(
                method="GET",
                path="/documents",
                query={"page": "2"},
                headers={"X-Request-Id": "request-1"},
            )
        )
    finally:
        await client.aclose()

    assert response.status_code == 404
    assert response.is_success is False
    assert response.headers["x-reason"] == "missing"
    assert response.content == b"absent"


async def test_httpx_client_rejects_response_larger_than_declared_limit() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-length": "65"}, content=b"x")

    client = HttpxClient(
        "documents",
        _settings(max_response_bytes=64),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(HttpClientResponseTooLarge, match="max_response_bytes=64"):
            await client.request(HttpRequest(method="GET", path="documents"))
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    ("method", "status_code"),
    [("HEAD", 200), ("GET", 304)],
)
async def test_httpx_client_keeps_bodyless_responses_with_large_content_length(
    method: str,
    status_code: int,
) -> None:
    stream = _UnreadResponse(b"")

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code,
            headers={"content-length": "65"},
            stream=stream,
        )

    client = HttpxClient(
        "documents",
        _settings(max_response_bytes=64),
        transport=httpx.MockTransport(handler),
    )
    try:
        response = await client.request(HttpRequest(method=method, path="documents"))
    finally:
        await client.aclose()

    assert response.status_code == status_code
    assert response.content == b""
    assert stream.was_read is True


@pytest.mark.parametrize(
    ("method", "status_code"),
    [("HEAD", 200), ("GET", 304)],
)
async def test_httpx_client_drains_bodyless_encoded_responses_without_decoding(
    method: str,
    status_code: int,
) -> None:
    stream = _UnreadResponse(b"")

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code,
            headers={"content-encoding": "gzip", "content-length": "8192"},
            stream=stream,
        )

    client = HttpxClient(
        "documents",
        _settings(max_response_bytes=64),
        transport=httpx.MockTransport(handler),
    )
    try:
        response = await client.request(HttpRequest(method=method, path="documents"))
    finally:
        await client.aclose()

    assert response.status_code == status_code
    assert response.headers["content-encoding"] == "gzip"
    assert response.content == b""
    assert stream.was_read is True


class _ChunkedResponse(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"a" * 32
        yield b"b" * 33


async def test_httpx_client_rejects_streamed_response_larger_than_limit() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_ChunkedResponse())

    client = HttpxClient(
        "documents",
        _settings(max_response_bytes=64),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(HttpClientResponseTooLarge, match="max_response_bytes=64"):
            await client.request(HttpRequest(method="GET", path="documents"))
    finally:
        await client.aclose()


class _UnreadResponse(httpx.AsyncByteStream):
    def __init__(self, content: bytes) -> None:
        self.content = content
        self.was_read = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        self.was_read = True
        yield self.content


class _Http11ResponseStream(httpcore.AsyncNetworkStream):
    def __init__(self, status_code: int) -> None:
        reason = "OK" if status_code == 200 else "Not Modified"
        response = (
            f"HTTP/1.1 {status_code} {reason}\r\n"
            "Content-Encoding: gzip\r\n"
            "Content-Length: 8192\r\n"
            "\r\n"
        ).encode()
        self._responses = [response, response]

    async def read(self, _max_bytes: int, timeout: float | None = None) -> bytes:
        return self._responses.pop(0)

    async def write(self, _buffer: bytes, timeout: float | None = None) -> None:
        return None

    async def aclose(self) -> None:
        return None

    async def start_tls(self, **_kwargs: object) -> "_Http11ResponseStream":
        raise AssertionError("HTTP/1.1 test transport must not negotiate TLS")

    def get_extra_info(self, _info: str) -> None:
        return None


class _CountingHttp11Backend(httpcore.AsyncNetworkBackend):
    def __init__(self, status_code: int) -> None:
        self.connect_tcp_calls = 0
        self._status_code = status_code

    async def connect_tcp(self, **_kwargs: object) -> _Http11ResponseStream:
        self.connect_tcp_calls += 1
        return _Http11ResponseStream(self._status_code)

    async def connect_unix_socket(
        self, **_kwargs: object
    ) -> httpcore.AsyncNetworkStream:
        raise AssertionError("HTTP/1.1 test transport must use TCP")


class _Http11Transport(httpx.AsyncHTTPTransport):
    def __init__(self, backend: _CountingHttp11Backend) -> None:
        super().__init__(http1=True, http2=False)
        self._pool = httpcore.AsyncConnectionPool(
            network_backend=backend,
            max_keepalive_connections=1,
            http1=True,
            http2=False,
        )


@pytest.mark.parametrize(
    ("method", "status_code"),
    [("HEAD", 200), ("GET", 304)],
)
async def test_httpx_client_reuses_http11_connection_for_bodyless_responses(
    method: str,
    status_code: int,
) -> None:
    backend = _CountingHttp11Backend(status_code)
    client = HttpxClient(
        "documents",
        _settings(base_url="http://remote.example/v1"),
        transport=_Http11Transport(backend),
    )
    try:
        for _ in range(2):
            response = await client.request(
                HttpRequest(method=method, path="documents")
            )
            assert response.content == b""
    finally:
        await client.aclose()

    assert backend.connect_tcp_calls == 1


async def test_httpx_client_rejects_compressed_response_before_decompression() -> None:
    compressed_content = compress(b"a" * 8 * 1024 * 1024)
    stream = _UnreadResponse(compressed_content)

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(
            200,
            headers={
                "content-encoding": "gzip",
                "content-length": str(len(compressed_content)),
            },
            stream=stream,
        )

    client = HttpxClient(
        "documents",
        _settings(
            max_response_bytes=65536,
            headers={"Accept-Encoding": "gzip"},
        ),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(
            HttpClientUnsupportedContentEncoding, match="Content-Encoding"
        ):
            await client.request(
                HttpRequest(
                    method="GET",
                    path="documents",
                    headers={"Accept-Encoding": "br"},
                )
            )
    finally:
        await client.aclose()

    assert stream.was_read is False


@pytest.mark.parametrize("content_encoding", [None, "gzip"])
async def test_httpx_client_rejects_oversized_or_encoded_redirect_before_reading(
    content_encoding: str | None,
) -> None:
    identity_content = b"a" * 8 * 1024 * 1024
    content = compress(identity_content) if content_encoding else identity_content
    stream = _UnreadResponse(content)
    headers = {"content-length": str(len(content)), "location": "/done"}
    expected_error: type[Exception] = HttpClientResponseTooLarge
    if content_encoding:
        headers["content-encoding"] = content_encoding
        expected_error = HttpClientUnsupportedContentEncoding
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(302, headers=headers, stream=stream)

    client = HttpxClient(
        "documents",
        _settings(max_response_bytes=65536),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(expected_error):
            await client.request(HttpRequest(method="GET", path="documents"))
    finally:
        await client.aclose()

    assert stream.was_read is False
    assert calls == ["https://remote.example/v1/documents"]


async def test_httpx_client_does_not_follow_redirects_by_default() -> None:
    seen_paths: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        return httpx.Response(302, headers={"location": "/login"})

    client = HttpxClient(
        "documents",
        _settings(),
        transport=httpx.MockTransport(handler),
    )
    try:
        response = await client.request(HttpRequest(method="GET", path="documents"))
    finally:
        await client.aclose()

    assert response.status_code == 302
    assert seen_paths == ["/v1/documents"]


async def test_httpx_client_can_be_used_as_an_async_context_manager() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(204)

    async with HttpxClient(
        "documents",
        _settings(),
        transport=httpx.MockTransport(handler),
    ) as client:
        response = await client.request(
            HttpRequest(method="DELETE", path="documents/42")
        )

    assert response.status_code == 204


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (httpx.ReadTimeout("slow"), HttpClientTimeout),
        (httpx.ConnectError("offline"), HttpClientUnavailable),
    ],
)
async def test_httpx_client_translates_transport_errors(
    error: httpx.RequestError,
    expected: type[Exception],
) -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        raise error

    client = HttpxClient(
        "documents",
        _settings(),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(expected, match="documents"):
            await client.request(HttpRequest(method="GET", path="documents"))
    finally:
        await client.aclose()
