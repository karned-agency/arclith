import pytest
from pydantic import ValidationError

from arclith_cli.http_client_parameters import HttpClientScaffoldParameters


def test_http_client_scaffold_parameters_normalize_template_values() -> None:
    params = HttpClientScaffoldParameters.from_adapter_params(
        {
            "client_name": " media_storage ",
            "base_url": "https://media.example/v1/",
            "timeout_seconds": "12.5",
            "max_response_bytes": "4096",
            "follow_redirects": "false",
        }
    )

    assert params.template_values() == {
        "client_name": "media_storage",
        "base_url": "https://media.example/v1",
        "timeout_seconds": "12.5",
        "max_response_bytes": "4096",
        "follow_redirects": False,
    }


def test_http_client_scaffold_parameters_reject_invalid_settings() -> None:
    with pytest.raises(ValidationError, match="credential-free"):
        HttpClientScaffoldParameters.from_adapter_params(
            {
                "client_name": "media_storage",
                "base_url": "https://media.example/v1\\unexpected",
                "timeout_seconds": "12.5",
                "max_response_bytes": "4096",
                "follow_redirects": "false",
            }
        )
