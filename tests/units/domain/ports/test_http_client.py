import pytest
from pydantic import ValidationError

from arclith.domain.ports.outbound.http_client import HttpRequest, HttpResponse


def test_http_request_normalizes_method_and_relative_path() -> None:
    request = HttpRequest(
        method=" get ",
        path="/v1/documents",
        query={"page": "1"},
        headers={" X-Request-Id ": "request-1"},
    )

    assert request.method == "GET"
    assert request.path == "v1/documents"
    assert request.query == {"page": "1"}
    assert request.headers == {"X-Request-Id": "request-1"}


@pytest.mark.parametrize(
    "path",
    [
        "https://untrusted.example/data",
        "/https://untrusted.example/data",
        "//untrusted.example/data",
        "items\\windows-style",
        "items?admin=true",
        "items#fragment",
        "../private",
        "items/%2e%2e/private",
    ],
)
def test_http_request_rejects_targets_that_can_escape_the_configured_client(
    path: str,
) -> None:
    with pytest.raises(ValidationError, match="relative|traversal"):
        HttpRequest(method="GET", path=path)


@pytest.mark.parametrize(
    "headers",
    [
        {"Bad Header": "value"},
        {"Authorization": "Bearer token\r\nX: bad"},
    ],
)
def test_http_request_rejects_invalid_headers(headers: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="header"):
        HttpRequest(method="GET", headers=headers)


def test_http_response_exposes_neutral_success_helper() -> None:
    assert HttpResponse(status_code=204).is_success is True
    assert HttpResponse(status_code=404).is_success is False
