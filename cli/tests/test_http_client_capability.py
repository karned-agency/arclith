import asyncio
from pathlib import Path

import pytest
import typer

from arclith_cli.add_adapter import add_adapter_and_record
from arclith_cli.capabilities import capability_catalog_as_dict, get_capability
from arclith_cli.recipe import load_recipe, replay_recipe


def _minimal_project(tmp_path: Path) -> Path:
    project_dir = tmp_path / "demo-service"
    (project_dir / "src" / "demo_service" / "domain" / "models").mkdir(parents=True)
    config_dir = project_dir / "config" / "adapters"
    config_dir.mkdir(parents=True)
    (config_dir / "adapters.yaml").write_text(
        "logger: console\nrepository: memory\nobservability:\n  enabled: []\n",
        encoding="utf-8",
    )
    (project_dir / "pyproject.toml").write_text(
        '[project]\nname = "demo-service"\nversion = "0.1.0"\n'
        'dependencies = ["arclith>=0.29.1"]\n',
        encoding="utf-8",
    )
    return project_dir


def test_http_client_capability_catalog_is_exposed() -> None:
    capability = get_capability("http-client")

    assert capability is not None
    assert capability.layer == "outbound"
    assert capability.activation_config_key is None
    assert capability.adapter_names() == ("httpx",)
    httpx = capability.get_adapter("httpx")
    assert httpx is not None
    assert httpx.entity_scoped is False
    assert httpx.dependency_extra == "http-client"
    assert httpx.merge_config_templates[0].path == (
        "config/adapters/outbound/http_client.yaml"
    )
    assert [parameter.name for parameter in httpx.parameters] == [
        "client_name",
        "base_url",
        "timeout_seconds",
        "max_response_bytes",
        "follow_redirects",
    ]


def test_http_client_capability_has_a_complete_json_blueprint() -> None:
    payload = {
        capability["name"]: capability for capability in capability_catalog_as_dict()
    }["http-client"]

    httpx = payload["adapters"][0]
    assert httpx["dependency_extra"] == "http-client"
    assert httpx["blueprint"]["root"] == "adapters/outbound/httpx"
    assert httpx["blueprint"]["roles"] == ["clients", "contracts", "policies"]


def test_add_http_client_scaffolds_multiple_named_clients_and_recipe(
    tmp_path: Path,
) -> None:
    project_dir = _minimal_project(tmp_path)
    media_params = {
        "client_name": "media_storage",
        "base_url": "https://media.example/v1",
        "timeout_seconds": "12.5",
        "max_response_bytes": "4096",
        "follow_redirects": "false",
    }
    billing_params = {
        "client_name": "billing",
        "base_url": "https://billing.example/api",
        "timeout_seconds": "5",
        "max_response_bytes": "2048",
        "follow_redirects": "true",
    }

    add_adapter_and_record(
        project_dir=project_dir,
        capability_name="http-client",
        adapter="httpx",
        entity_names=None,
        all_entities=False,
        activate=False,
        db_name=None,
        multitenant=None,
        duckdb_path=None,
        adapter_params=media_params,
        profile=None,
        yes=True,
        dry_run=False,
        record=True,
    )
    add_adapter_and_record(
        project_dir=project_dir,
        capability_name="http-client",
        adapter="httpx",
        entity_names=None,
        all_entities=False,
        activate=False,
        db_name=None,
        multitenant=None,
        duckdb_path=None,
        adapter_params=billing_params,
        profile=None,
        yes=True,
        dry_run=False,
        record=True,
    )

    config_path = project_dir / "config/adapters/outbound/http_client.yaml"
    config_text = config_path.read_text(encoding="utf-8")
    from arclith import Arclith
    from arclith.adapters.outbound.httpx import HttpxClient

    app = Arclith(project_dir / "config")
    recipe = load_recipe(project_dir / "arclith.recipe.yaml")

    assert "arclith[http-client]>=0.29.1" in (project_dir / "pyproject.toml").read_text(
        encoding="utf-8"
    )
    assert "media_storage:" in config_text
    assert "billing:" in config_text
    assert app.config.adapters.http_client is not None
    assert set(app.config.adapters.http_client.clients) == {"media_storage", "billing"}
    client = app.http_client("media_storage")
    assert isinstance(client, HttpxClient)
    asyncio.run(client.aclose())
    adapter_root = project_dir / "src/demo_service/adapters/outbound/httpx"
    assert (adapter_root / "README.md").is_file()
    assert (adapter_root / "clients/README.md").is_file()
    assert recipe.steps[-1].command == "add-adapter"
    assert recipe.steps[-1].args["capability"] == "http-client"
    assert [step.args["params"]["client_name"] for step in recipe.steps[-2:]] == [
        "media_storage",
        "billing",
    ]
    assert [step.args["params"]["timeout_seconds"] for step in recipe.steps[-2:]] == [
        "12.5",
        "5.0",
    ]
    assert [step.args["params"]["max_response_bytes"] for step in recipe.steps[-2:]] == [
        "4096",
        "2048",
    ]

    replay_project = _minimal_project(tmp_path / "replay")
    replay_recipe(recipe, recipe.steps, target_dir=replay_project, strict=True)

    assert (
        replay_project / "config/adapters/outbound/http_client.yaml"
    ).read_text(encoding="utf-8") == config_text


@pytest.mark.parametrize("client_name", ["on", "true", "null"])
def test_add_http_client_preserves_yaml_boolean_like_client_names(
    tmp_path: Path,
    client_name: str,
) -> None:
    project_dir = _minimal_project(tmp_path)

    add_adapter_and_record(
        project_dir=project_dir,
        capability_name="http-client",
        adapter="httpx",
        entity_names=None,
        all_entities=False,
        activate=False,
        db_name=None,
        multitenant=None,
        duckdb_path=None,
        adapter_params={
            "client_name": client_name,
            "base_url": "https://remote.example/v1",
            "timeout_seconds": "30",
            "max_response_bytes": "1024",
            "follow_redirects": "false",
        },
        profile=None,
        yes=True,
        dry_run=False,
        record=True,
    )

    from arclith import Arclith

    config_path = project_dir / "config/adapters/outbound/http_client.yaml"
    config_text = config_path.read_text(encoding="utf-8")

    assert f"  {client_name}:\n" not in config_text
    assert set(Arclith(project_dir / "config").config.adapters.http_client.clients) == {
        client_name
    }


def test_add_http_client_rejects_backslash_before_rendering_yaml(tmp_path: Path) -> None:
    project_dir = _minimal_project(tmp_path)

    with pytest.raises(typer.Exit):
        add_adapter_and_record(
            project_dir=project_dir,
            capability_name="http-client",
            adapter="httpx",
            entity_names=None,
            all_entities=False,
            activate=False,
            db_name=None,
            multitenant=None,
            duckdb_path=None,
            adapter_params={
                "client_name": "remote",
                "base_url": "https://remote.example/v1\\unexpected",
                "timeout_seconds": "30",
                "max_response_bytes": "1024",
                "follow_redirects": "false",
            },
            profile=None,
            yes=True,
            dry_run=False,
            record=True,
        )

    assert not (project_dir / "config/adapters/outbound/http_client.yaml").exists()
