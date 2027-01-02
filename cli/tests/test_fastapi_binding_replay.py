"""Acceptance tests for issue #258, through the CLI and the generated HTTP registry."""

from dataclasses import replace
import importlib
import json
import shutil
from pathlib import Path
import sys
from uuid import uuid4

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from arclith_cli.main import app
from arclith_cli.recipe import load_recipe, save_recipe, snapshot_project_files

PACKAGE = "notes_demo"
PORT = Path(f"src/{PACKAGE}/domain/ports/inbound/get_note.py")
ADAPTER = Path(f"src/{PACKAGE}/adapters/inbound/fastapi")
COMPONENT = ADAPTER / "contracts/explicit_note.py"
MODULE = f"{PACKAGE}.adapters.inbound.fastapi.contracts.explicit_note"
GENERATED = (
    Path(".arclith/bindings/fastapi.json"),
    ADAPTER / "bindings_generated.py",
    Path(f"src/{PACKAGE}/infrastructure/use_cases_generated.py"),
)
MINIMAL_PORT = """from typing import Protocol
from uuid import UUID
from pydantic import BaseModel

class GetNoteCommand(BaseModel):
    note_id: UUID

class GetNoteResult(BaseModel):
    title: str = 'Note'

class GetNotePort(Protocol):
    async def execute(self, command: GetNoteCommand) -> GetNoteResult: ...
"""
RICH_PORT = """from typing import Protocol
from uuid import UUID
from pydantic import BaseModel

class Actor(BaseModel):
    subject: str

class GetNoteCommand(BaseModel):
    org_id: UUID
    note_id: UUID
    count: int
    actor: Actor

class Item(BaseModel):
    title: str

class GetNoteResult(BaseModel):
    item: Item

class GetNotePort(Protocol):
    async def execute(self, command: GetNoteCommand) -> RETURN_TYPE: ...
"""
EXPLICIT_COMPONENT = """from typing import Annotated
from uuid import UUID
from fastapi import HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict
from notes_demo.domain.ports.inbound.get_note import Actor, GetNoteCommand, GetNoteResult

type PathParam_org_id = UUID
type PathParam_note_id = UUID
Context = Actor

class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    count: int

class ItemResponse(BaseModel):
    label: str

class NoteResponse(BaseModel):
    item: ItemResponse

type Response = RESPONSE_TYPE


def get_context(credentials: Annotated[HTTPAuthorizationCredentials, Security(HTTPBearer())]) -> Actor:
    if credentials.credentials != "valid-test-token":
        raise HTTPException(status_code=401)
    return Actor(subject="verified-server-actor")


def to_application(payload: Request, *, org_id: UUID, note_id: UUID, actor: Actor) -> GetNoteCommand:
    return GetNoteCommand(org_id=org_id, note_id=note_id, count=payload.count, actor=actor)


def present_result(result: RESULT_TYPE) -> Response:
    return PRESENTATION
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    runner = CliRunner()
    result = runner.invoke(app, ["init", "notes-demo", "--dir", str(tmp_path)])
    assert result.exit_code == 0, result.output
    root = tmp_path / "notes-demo"
    monkeypatch.chdir(root)
    monkeypatch.syspath_prepend(str(root / "src"))
    for args in (
        ["add-adapter", "--capability", "api", "--adapter", "fastapi", "--yes"],
        ["add-usecase", "GetNote", "--no-entity"],
    ):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
    yield root, runner
    for name in tuple(sys.modules):
        if name == PACKAGE or name.startswith(PACKAGE + "."):
            sys.modules.pop(name)


def _expose(runner, *args, path="/v1/notes/{note_id}", method="GET"):
    return runner.invoke(
        app,
        [
            "expose-usecase",
            "get_note",
            "--via",
            "fastapi",
            "--feature",
            "notes",
            "--method",
            method,
            "--path",
            path,
            *args,
        ],
    )


def _replay(root, runner, target):
    return runner.invoke(
        app,
        [
            "replay",
            str(root / "arclith.recipe.yaml"),
            "--dir",
            str(target),
            "--strict",
        ],
    )


def _assert_same_generated(root, target):
    for path in GENERATED:
        assert (root / path).read_bytes() == (target / path).read_bytes(), path


def test_minimal_path_replays_in_one_strict_pass(project, tmp_path):
    root, runner = project
    (root / PORT).write_text(MINIMAL_PORT)
    before = snapshot_project_files(root)
    assert _expose(runner, "--dry-run").exit_code == 0
    assert snapshot_project_files(root) == before
    result = _expose(runner)
    assert result.exit_code == 0, result.output
    recipe = load_recipe(root / "arclith.recipe.yaml")
    metadata = recipe.steps[-1].args["saved_entry"]["http_contract"]
    assert metadata["version"] == 1
    assert metadata["path_parameters"] == [{"name": "note_id", "type": "uuid.UUID"}]

    target = tmp_path / "clean" / "notes-demo"
    result = _replay(root, runner, target)
    assert result.exit_code == 0, result.output
    _assert_same_generated(root, target)

    # Re-exposing a restored port must validate the recorded type.
    (root / PORT).write_text(MINIMAL_PORT.replace("note_id: UUID", "note_id: int"))
    before = snapshot_project_files(root)
    result = _expose(runner)
    assert result.exit_code != 0
    assert "note_id" in result.output and "HTTP path contract changed" in " ".join(
        result.output.split()
    )
    assert snapshot_project_files(root) == before


def test_legacy_recipe_with_missing_path_has_migration_diagnostic(project, tmp_path):
    root, runner = project
    (root / PORT).write_text(MINIMAL_PORT)
    assert _expose(runner).exit_code == 0
    path = root / "arclith.recipe.yaml"
    recipe = load_recipe(path)
    step = recipe.steps[-1]
    legacy_args = {
        key: value
        for key, value in step.args.items()
        if key not in {"saved_entry", "source_scaffold"}
    }
    save_recipe(
        replace(recipe, steps=(*recipe.steps[:-1], replace(step, args=legacy_args))),
        path,
    )
    manifest_path = root / GENERATED[0]
    manifest = json.loads(manifest_path.read_text())
    manifest["bindings"][0].pop("http_contract")
    manifest_path.write_text(json.dumps(manifest))
    result = _replay(root, runner, tmp_path / "legacy")
    assert result.exit_code != 0
    for text in ("get_note", "note_id", "expose it again"):
        assert text in result.output

    result = _expose(runner)
    assert result.exit_code == 0, result.output
    upgraded = load_recipe(path)
    assert len(upgraded.steps) == len(recipe.steps)
    assert upgraded.steps[-1].args["saved_entry"]["http_contract"]["version"] == 1
    target = tmp_path / "migrated"
    result = _replay(root, runner, target)
    assert result.exit_code == 0, result.output
    _assert_same_generated(root, target)


def test_legacy_simple_recipe_still_replays(project, tmp_path):
    root, runner = project
    assert _expose(runner, path="/v1/notes").exit_code == 0
    path = root / "arclith.recipe.yaml"
    recipe = load_recipe(path)
    step = recipe.steps[-1]
    legacy_args = {
        key: value
        for key, value in step.args.items()
        if key
        not in {"saved_entry", "source_scaffold", "contract_module", "context_field"}
    }
    save_recipe(
        replace(recipe, steps=(*recipe.steps[:-1], replace(step, args=legacy_args))),
        path,
    )
    manifest_path = root / GENERATED[0]
    manifest = json.loads(manifest_path.read_text())
    manifest["bindings"][0].pop("http_contract")
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    target = tmp_path / "legacy"
    result = _replay(root, runner, target)
    assert result.exit_code == 0, result.output
    _assert_same_generated(root, target)


@pytest.mark.parametrize("collection", [False, True])
def test_explicit_contract_http_and_replay(project, tmp_path, monkeypatch, collection):
    root, runner = project
    result_type = "tuple[GetNoteResult, ...]" if collection else "GetNoteResult"
    response_type = "tuple[NoteResponse, ...]" if collection else "NoteResponse"
    presentation = (
        "tuple(NoteResponse(item=ItemResponse(label=note.item.title)) for note in result)"
        if collection
        else "NoteResponse(item=ItemResponse(label=result.item.title))"
    )
    (root / PORT).write_text(RICH_PORT.replace("RETURN_TYPE", result_type))
    component = (
        EXPLICIT_COMPONENT.replace("RESPONSE_TYPE", response_type)
        .replace("RESULT_TYPE", result_type)
        .replace("PRESENTATION", presentation)
    )
    # A top-level side effect would fail if the CLI imported this module.
    (root / COMPONENT).write_text(
        component + "\nraise RuntimeError('must not import during exposure')\n"
    )
    path = "/v1/orgs/{org_id}/notes/{note_id}"
    options = ["--contract-module", MODULE, "--context-field", "actor"]
    before = snapshot_project_files(root)
    result = _expose(runner, *options, "--dry-run", path=path, method="POST")
    assert result.exit_code == 0, result.output
    assert snapshot_project_files(root) == before
    result = _expose(runner, *options, path=path, method="POST")
    assert result.exit_code == 0, result.output
    (root / COMPONENT).write_text(component + "\n# developer update\n")
    before = snapshot_project_files(root)
    recipe_before = (root / "arclith.recipe.yaml").read_bytes()
    result = _expose(runner, *options, path=path, method="POST")
    assert result.exit_code == 0, result.output
    assert snapshot_project_files(root) == before
    assert (root / "arclith.recipe.yaml").read_bytes() == recipe_before

    target = tmp_path / "clean" / "notes-demo"
    result = _replay(root, runner, target)
    assert result.exit_code == 0, result.output
    _assert_same_generated(root, target)
    route = ADAPTER / "routers/v1/notes/routes/get_note.py"
    assert (root / route).read_bytes() == (target / route).read_bytes()

    # Simulate restoring developer-owned files from Git after a one-pass replay.
    for developer_path in (PORT, COMPONENT):
        shutil.copyfile(root / developer_path, target / developer_path)
    monkeypatch.syspath_prepend(str(target / "src"))
    contracts = importlib.import_module(f"{PACKAGE}.domain.ports.inbound.get_note")
    registry = importlib.import_module(
        f"{PACKAGE}.adapters.inbound.fastapi.bindings_generated"
    )
    received = []

    class FakePort:
        async def execute(self, command):
            received.append(command)
            result = contracts.GetNoteResult(
                item=contracts.Item(title=f"count={command.count}")
            )
            return (result, result) if collection else result

    api = FastAPI()
    router = APIRouter(prefix="/v1")
    registry.register(router, get_note=FakePort())
    api.include_router(router)
    schema = api.openapi()
    operation = schema["paths"][path]["post"]
    assert {
        (p["name"], p["in"], p["schema"]["format"]) for p in operation["parameters"]
    } == {("org_id", "path", "uuid"), ("note_id", "path", "uuid")}
    body_schema = schema["components"]["schemas"]["Request"]
    assert set(body_schema["properties"]) == {"count"}
    assert body_schema["additionalProperties"] is False
    assert operation["security"]
    org_id, note_id = uuid4(), uuid4()
    url = f"/v1/orgs/{org_id}/notes/{note_id}"
    client = TestClient(api)
    headers = {"Authorization": "Bearer valid-test-token"}
    assert client.post(url, json={"count": 2}).status_code == 401
    assert (
        client.post(
            url, json={"count": 2, "actor": {"subject": "forged"}}, headers=headers
        ).status_code
        == 422
    )
    assert (
        client.post(
            url + "?actor=forged", json={"count": 2}, headers=headers
        ).status_code
        == 422
    )
    assert received == []
    response = client.post(url, json={"count": 2}, headers=headers)
    assert response.status_code == 200, response.text
    expected = {"item": {"label": "count=2"}}
    assert response.json() == ([expected, expected] if collection else expected)
    assert len(received) == 1
    assert received[0].org_id == org_id
    assert received[0].note_id == note_id
    assert received[0].count == 2
    assert received[0].actor.subject == "verified-server-actor"


def test_explicit_validates_unknown_path_and_component_types(project):
    root, runner = project
    (root / PORT).write_text(RICH_PORT.replace("RETURN_TYPE", "GetNoteResult"))
    (root / COMPONENT).write_text(
        EXPLICIT_COMPONENT.replace(
            "type PathParam_note_id = UUID", "type PathParam_note_id = int"
        )
    )
    options = ["--contract-module", MODULE, "--context-field", "actor", "--dry-run"]
    before = snapshot_project_files(root)
    result = _expose(
        runner, *options, path="/v1/orgs/{org_id}/notes/{missing}", method="POST"
    )
    assert result.exit_code != 0 and "missing" in result.output
    result = _expose(
        runner, *options, path="/v1/orgs/{org_id}/notes/{note_id}", method="POST"
    )
    assert result.exit_code != 0 and "PathParam_note_id" in result.output
    assert snapshot_project_files(root) == before


def test_explicit_and_automatic_routes_share_collision_validation(project):
    root, runner = project
    (root / PORT).write_text(RICH_PORT.replace("RETURN_TYPE", "GetNoteResult"))
    component = (
        EXPLICIT_COMPONENT.replace("RESPONSE_TYPE", "NoteResponse")
        .replace("RESULT_TYPE", "GetNoteResult")
        .replace(
            "PRESENTATION", "NoteResponse(item=ItemResponse(label=result.item.title))"
        )
    )
    (root / COMPONENT).write_text(component)
    path = "/v1/orgs/{org_id}/notes/{note_id}"
    options = ["--contract-module", MODULE, "--context-field", "actor"]
    assert _expose(runner, *options, path=path, method="POST").exit_code == 0
    other = PORT.with_name("other_note.py")
    (root / other).write_text(
        MINIMAL_PORT.replace("GetNote", "OtherNote").replace(
            "note_id: UUID", "org_id: UUID\n    note_id: UUID"
        )
    )
    before = snapshot_project_files(root)
    result = runner.invoke(
        app,
        [
            "expose-usecase",
            "other_note",
            "--via",
            "fastapi",
            "--feature",
            "notes",
            "--method",
            "POST",
            "--path",
            path,
        ],
    )
    assert result.exit_code != 0 and "HTTP method and path shape" in " ".join(
        result.output.split()
    )
    assert snapshot_project_files(root) == before


def test_replay_does_not_ignore_drift_on_implemented_port(project):
    root, runner = project
    (root / PORT).write_text(MINIMAL_PORT)
    assert _expose(runner).exit_code == 0
    (root / PORT).write_text(MINIMAL_PORT.replace("note_id", "other_id"))
    before = snapshot_project_files(root)
    result = runner.invoke(
        app,
        [
            "replay",
            str(root / "arclith.recipe.yaml"),
            "--dir",
            str(root),
            "--from-step",
            "0004",
            "--strict",
        ],
    )
    assert result.exit_code != 0 and "note_id" in result.output
    assert snapshot_project_files(root) == before


def test_explicit_get_context_is_not_a_query_parameter(project):
    root, runner = project
    (root / PORT).write_text(RICH_PORT.replace("RETURN_TYPE", "GetNoteResult"))
    component = (
        EXPLICIT_COMPONENT.replace("RESPONSE_TYPE", "NoteResponse")
        .replace("RESULT_TYPE", "GetNoteResult")
        .replace(
            "PRESENTATION", "NoteResponse(item=ItemResponse(label=result.item.title))"
        )
    )
    (root / COMPONENT).write_text(component)
    path = "/v1/orgs/{org_id}/notes/{note_id}"
    result = _expose(
        runner, "--contract-module", MODULE, "--context-field", "actor", path=path
    )
    assert result.exit_code == 0, result.output
    contracts = importlib.import_module(f"{PACKAGE}.domain.ports.inbound.get_note")
    registry = importlib.import_module(
        f"{PACKAGE}.adapters.inbound.fastapi.bindings_generated"
    )
    received = []

    class FakePort:
        async def execute(self, command):
            received.append(command)
            return contracts.GetNoteResult(item=contracts.Item(title="Note"))

    api = FastAPI()
    router = APIRouter(prefix="/v1")
    registry.register(router, get_note=FakePort())
    api.include_router(router)
    params = api.openapi()["paths"][path]["get"]["parameters"]
    assert {(p["name"], p["in"]) for p in params} == {
        ("org_id", "path"),
        ("note_id", "path"),
        ("count", "query"),
    }
    client = TestClient(api)
    url = f"/v1/orgs/{uuid4()}/notes/{uuid4()}"
    headers = {"Authorization": "Bearer valid-test-token"}
    assert client.get(url + "?count=1&actor=forged", headers=headers).status_code == 422
    assert received == []
    response = client.get(url + "?count=1", headers=headers)
    assert response.status_code == 200, response.text
    assert received[0].actor.subject == "verified-server-actor"


def test_explicit_context_dependency_cannot_accept_client_identity(project):
    root, runner = project
    (root / PORT).write_text(RICH_PORT.replace("RETURN_TYPE", "GetNoteResult"))
    component = (
        EXPLICIT_COMPONENT.replace("RESPONSE_TYPE", "NoteResponse")
        .replace("RESULT_TYPE", "GetNoteResult")
        .replace(
            "PRESENTATION", "NoteResponse(item=ItemResponse(label=result.item.title))"
        )
    )
    component += "\n\ndef get_context(actor: Actor) -> Actor:\n    return actor\n"
    (root / COMPONENT).write_text(component)
    path = "/v1/orgs/{org_id}/notes/{note_id}"
    result = _expose(
        runner,
        "--contract-module",
        MODULE,
        "--context-field",
        "actor",
        path=path,
        method="POST",
    )
    assert result.exit_code == 0, result.output
    registry = importlib.import_module(
        f"{PACKAGE}.adapters.inbound.fastapi.bindings_generated"
    )
    router = APIRouter(prefix="/v1")
    with pytest.raises(ValueError, match="Server context dependency cannot declare"):
        registry.register(router, get_note=object())
    assert router.routes == []


def test_explicit_contract_without_context(project):
    root, runner = project
    (root / PORT).write_text(
        MINIMAL_PORT.replace("note_id: UUID", "note_id: UUID\n    count: int")
    )
    (root / COMPONENT).write_text(
        """from uuid import UUID
from pydantic import BaseModel, ConfigDict
from notes_demo.domain.ports.inbound.get_note import GetNoteCommand, GetNoteResult

type PathParam_note_id = UUID

class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    count: int

class Response(BaseModel):
    label: str

def to_application(payload: Request, *, note_id: UUID) -> GetNoteCommand:
    return GetNoteCommand(note_id=note_id, count=payload.count)

def present_result(result: GetNoteResult) -> Response:
    return Response(label=result.title)
"""
    )
    result = _expose(runner, "--contract-module", MODULE, method="POST")
    assert result.exit_code == 0, result.output
    contracts = importlib.import_module(f"{PACKAGE}.domain.ports.inbound.get_note")
    registry = importlib.import_module(
        f"{PACKAGE}.adapters.inbound.fastapi.bindings_generated"
    )

    class FakePort:
        async def execute(self, command):
            return contracts.GetNoteResult(title=f"count={command.count}")

    api = FastAPI()
    router = APIRouter(prefix="/v1")
    registry.register(router, get_note=FakePort())
    api.include_router(router)
    response = TestClient(api).post(f"/v1/notes/{uuid4()}", json={"count": 4})
    assert response.status_code == 200 and response.json() == {"label": "count=4"}


def test_automatic_nested_result_diagnostic_mentions_response(project):
    root, runner = project
    (root / PORT).write_text(RICH_PORT.replace("RETURN_TYPE", "GetNoteResult"))
    before = snapshot_project_files(root)
    result = _expose(
        runner, "--dry-run", path="/v1/orgs/{org_id}/notes/{note_id}", method="POST"
    )
    assert result.exit_code != 0
    assert "response dependencies require an explicit presenter: Item" in " ".join(
        result.output.split()
    )
    assert snapshot_project_files(root) == before


def _simple_component(
    port_name: str, class_name: str, path_type: str, *, extra_import: str = ""
) -> str:
    return f"""from uuid import UUID
{extra_import}
from pydantic import BaseModel, ConfigDict
from {PACKAGE}.domain.ports.inbound.{port_name} import {class_name}Command, {class_name}Result

type PathParam_note_id = {path_type}

class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")

class Response(BaseModel):
    title: str

def to_application(payload: Request, *, note_id: {path_type}) -> {class_name}Command:
    return {class_name}Command(note_id=note_id)

def present_result(result: {class_name}Result) -> Response:
    return Response(title=result.title)
"""


def test_literal_component_validation_and_drift(project, tmp_path):
    root, runner = project
    literal_port = MINIMAL_PORT.replace(
        "from typing import Protocol", "from typing import Literal, Protocol"
    ).replace("note_id: UUID", "note_id: Literal['open', 'closed']")
    (root / PORT).write_text(literal_port)
    component = _simple_component(
        "get_note",
        "GetNote",
        "Literal['pending']",
        extra_import="from typing import Literal",
    )
    (root / COMPONENT).write_text(component)
    options = ["--contract-module", MODULE]
    before = snapshot_project_files(root)
    result = _expose(runner, *options, "--dry-run", method="POST")
    assert result.exit_code != 0
    assert "Literal['closed','open']" in result.output
    assert snapshot_project_files(root) == before

    component = component.replace("Literal['pending']", "Literal['closed', 'open']")
    (root / COMPONENT).write_text(component)
    result = _expose(runner, *options, method="POST")
    assert result.exit_code == 0, result.output
    metadata = (
        load_recipe(root / "arclith.recipe.yaml")
        .steps[-1]
        .args["saved_entry"]["http_contract"]
    )
    assert metadata["path_parameters"] == [
        {"name": "note_id", "type": "Literal['closed','open']"}
    ]
    target = tmp_path / "literal-replayed"
    result = _replay(root, runner, target)
    assert result.exit_code == 0, result.output
    _assert_same_generated(root, target)

    contracts = importlib.import_module(f"{PACKAGE}.domain.ports.inbound.get_note")
    registry = importlib.import_module(
        f"{PACKAGE}.adapters.inbound.fastapi.bindings_generated"
    )

    class FakePort:
        async def execute(self, command):
            return contracts.GetNoteResult(title=command.note_id)

    api = FastAPI()
    router = APIRouter(prefix="/v1")
    registry.register(router, get_note=FakePort())
    api.include_router(router)
    client = TestClient(api)
    assert client.post("/v1/notes/open", json={}).json() == {"title": "open"}
    assert client.post("/v1/notes/pending", json={}).status_code == 422

    (root / PORT).write_text(literal_port.replace("'open', 'closed'", "'pending'"))
    (root / COMPONENT).write_text(component.replace("'closed', 'open'", "'pending'"))
    before = snapshot_project_files(root)
    result = _expose(runner, *options, method="POST")
    assert result.exit_code != 0 and "HTTP path contract changed" in " ".join(
        result.output.split()
    )
    assert snapshot_project_files(root) == before


@pytest.mark.parametrize("imported", [False, True])
def test_explicit_inherited_path_and_context_fields(project, imported):
    root, runner = project
    port = RICH_PORT.replace("RETURN_TYPE", "GetNoteResult")
    old = """class GetNoteCommand(BaseModel):
    org_id: UUID
    note_id: UUID
    count: int
    actor: Actor"""
    inherited = """class BaseActorCommand(BaseModel):
    actor: Actor

class BaseNoteCommand(BaseActorCommand):
    org_id: UUID
    note_id: UUID

class GetNoteCommand(BaseNoteCommand):
    count: int"""
    if imported:
        shared = PORT.with_name("shared_commands.py")
        (root / shared).write_text(
            "from uuid import UUID as Identifier\nfrom pydantic import BaseModel\n"
            "class Actor(BaseModel):\n    subject: str\n\n"
            "class BaseActorCommand(BaseModel):\n    actor: Actor\n\n"
            "class BaseNoteCommand(BaseActorCommand):\n    org_id: Identifier\n    note_id: Identifier\n"
        )
        port = port.replace(
            "class Actor(BaseModel):\n    subject: str",
            "from .shared_commands import Actor, BaseNoteCommand as Parent",
        )
        inherited = "class GetNoteCommand(Parent):\n    count: int"
    (root / PORT).write_text(port.replace(old, inherited))
    component = (
        EXPLICIT_COMPONENT.replace("RESPONSE_TYPE", "NoteResponse")
        .replace("RESULT_TYPE", "GetNoteResult")
        .replace(
            "PRESENTATION", "NoteResponse(item=ItemResponse(label=result.item.title))"
        )
    )
    (root / COMPONENT).write_text(component)
    path = "/v1/orgs/{org_id}/notes/{note_id}"
    options = ["--contract-module", MODULE, "--context-field", "actor"]
    result = _expose(runner, *options, path=path, method="POST")
    assert result.exit_code == 0, result.output
    metadata = (
        load_recipe(root / "arclith.recipe.yaml")
        .steps[-1]
        .args["saved_entry"]["http_contract"]
    )
    assert metadata["path_parameters"] == [
        {"name": "org_id", "type": "uuid.UUID"},
        {"name": "note_id", "type": "uuid.UUID"},
    ]
    assert metadata["context_field"] == "actor"
    schema = importlib.import_module(f"{PACKAGE}.domain.ports.inbound.get_note")
    registry = importlib.import_module(
        f"{PACKAGE}.adapters.inbound.fastapi.bindings_generated"
    )
    received = []

    class FakePort:
        async def execute(self, command):
            received.append(command)
            return schema.GetNoteResult(item=schema.Item(title="inherited"))

    api = FastAPI()
    router = APIRouter(prefix="/v1")
    registry.register(router, get_note=FakePort())
    api.include_router(router)
    org_id, note_id = uuid4(), uuid4()
    operation = api.openapi()["paths"][path]["post"]
    assert {param["name"] for param in operation["parameters"]} == {"org_id", "note_id"}
    response = TestClient(api).post(
        f"/v1/orgs/{org_id}/notes/{note_id}",
        json={"count": 2},
        headers={"Authorization": "Bearer valid-test-token"},
    )
    assert response.status_code == 200 and response.json() == {
        "item": {"label": "inherited"}
    }
    assert received[0].actor.subject == "verified-server-actor"
    assert received[0].note_id == note_id


@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize(
    ("usecase", "class_name"), [("router", "Router"), ("use_case", "UseCase")]
)
def test_route_name_does_not_shadow_registration_locals(
    project, explicit, usecase, class_name
):
    root, runner = project
    port = PORT.with_name(f"{usecase}.py")
    (root / port).write_text(MINIMAL_PORT.replace("GetNote", class_name))
    args = [
        "expose-usecase",
        usecase,
        "--via",
        "fastapi",
        "--feature",
        "notes",
        "--method",
        "POST",
        "--path",
        "/v1/notes/{note_id}",
    ]
    if explicit:
        (root / COMPONENT).write_text(_simple_component(usecase, class_name, "UUID"))
        args.extend(("--contract-module", MODULE))
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    contracts = importlib.import_module(f"{PACKAGE}.domain.ports.inbound.{usecase}")
    registry = importlib.import_module(
        f"{PACKAGE}.adapters.inbound.fastapi.bindings_generated"
    )

    class FakePort:
        async def execute(self, command):
            result_type = getattr(contracts, f"{class_name}Result")
            return result_type(title=str(command.note_id))

    api = FastAPI()
    router = APIRouter(prefix="/v1")
    registry.register(router, **{usecase: FakePort()})
    api.include_router(router)
    note_id = uuid4()
    path = f"/v1/notes/{note_id}"
    assert api.url_path_for(usecase, note_id=str(note_id)) == path
    assert (
        api.openapi()["paths"]["/v1/notes/{note_id}"]["post"]["operationId"] == usecase
    )
    response = TestClient(api).post(path, json={})
    assert response.status_code == 200 and response.json() == {"title": str(note_id)}


def test_inherited_field_precedence_matches_pydantic(project):
    root, runner = project
    port = MINIMAL_PORT.replace(
        "class GetNoteCommand(BaseModel):\n    note_id: UUID",
        """class Left(BaseModel):
    note_id: UUID

class Right(BaseModel):
    note_id: int

class GetNoteCommand(Left, Right):
    pass""",
    )
    (root / PORT).write_text(port)
    (root / COMPONENT).write_text(_simple_component("get_note", "GetNote", "UUID"))
    result = _expose(runner, "--contract-module", MODULE, method="POST")
    assert result.exit_code == 0, result.output
    metadata = (
        load_recipe(root / "arclith.recipe.yaml")
        .steps[-1]
        .args["saved_entry"]["http_contract"]
    )
    model = importlib.import_module(
        f"{PACKAGE}.domain.ports.inbound.get_note"
    ).GetNoteCommand
    assert metadata["path_parameters"] == [{"name": "note_id", "type": "uuid.UUID"}]
    assert model.model_fields["note_id"].annotation.__name__ == "UUID"


def test_subclass_override_of_inherited_path_type_is_validated(project):
    root, runner = project
    (root / PORT).write_text(
        MINIMAL_PORT.replace(
            "class GetNoteCommand(BaseModel):\n    note_id: UUID",
            """class BaseCommand(BaseModel):
    note_id: UUID

class GetNoteCommand(BaseCommand):
    note_id: int""",
        )
    )
    component = _simple_component("get_note", "GetNote", "UUID")
    (root / COMPONENT).write_text(component)
    result = _expose(runner, "--contract-module", MODULE, method="POST")
    assert result.exit_code != 0 and "must have path type int" in " ".join(
        result.output.split()
    )
    (root / COMPONENT).write_text(_simple_component("get_note", "GetNote", "int"))
    result = _expose(runner, "--contract-module", MODULE, method="POST")
    assert result.exit_code == 0, result.output
    metadata = (
        load_recipe(root / "arclith.recipe.yaml")
        .steps[-1]
        .args["saved_entry"]["http_contract"]
    )
    assert metadata["path_parameters"] == [{"name": "note_id", "type": "int"}]


def _rich_component() -> str:
    return (
        EXPLICIT_COMPONENT.replace("RESPONSE_TYPE", "NoteResponse")
        .replace("RESULT_TYPE", "GetNoteResult")
        .replace(
            "PRESENTATION", "NoteResponse(item=ItemResponse(label=result.item.title))"
        )
    )


def _register_context_route(root, runner, method="POST"):
    result = _expose(
        runner,
        "--contract-module",
        MODULE,
        "--context-field",
        "actor",
        path="/v1/orgs/{org_id}/notes/{note_id}",
        method=method,
    )
    assert result.exit_code == 0, result.output
    return importlib.import_module(
        f"{PACKAGE}.adapters.inbound.fastapi.bindings_generated"
    )


def test_mapper_validation_does_not_disclose_injected_context(project):
    root, runner = project
    port = (
        RICH_PORT.replace("RETURN_TYPE", "GetNoteResult")
        .replace(
            "from pydantic import BaseModel",
            "from pydantic import BaseModel, model_validator",
        )
        .replace(
            "    actor: Actor",
            """    actor: Actor

    @model_validator(mode="after")
    def validate_request(self):
        if self.count < 0:
            raise ValueError(f"actor {self.actor.subject} cannot reserve this count")
        return self""",
        )
    )
    (root / PORT).write_text(port)
    (root / COMPONENT).write_text(_rich_component())
    registry = _register_context_route(root, runner)
    received = []

    class FakePort:
        async def execute(self, command):
            received.append(command)
            raise AssertionError("Invalid input must not reach the port")

    api = FastAPI()
    router = APIRouter(prefix="/v1")
    registry.register(router, get_note=FakePort())
    api.include_router(router)
    response = TestClient(api).post(
        f"/v1/orgs/{uuid4()}/notes/{uuid4()}",
        json={"count": -1},
        headers={"Authorization": "Bearer valid-test-token"},
    )
    assert response.status_code == 422
    assert response.json() == {
        "detail": [
            {"loc": ["request"], "msg": "Invalid request", "type": "value_error"}
        ]
    }
    assert "actor" not in response.text and "verified-server-actor" not in response.text
    assert received == []


def test_port_validation_error_remains_an_internal_error(project):
    root, runner = project
    (root / PORT).write_text(RICH_PORT.replace("RETURN_TYPE", "GetNoteResult"))
    (root / COMPONENT).write_text(_rich_component())
    registry = _register_context_route(root, runner)
    contracts = importlib.import_module(f"{PACKAGE}.domain.ports.inbound.get_note")

    class FakePort:
        async def execute(self, command):
            return contracts.GetNoteResult.model_validate(
                {"internal": command.actor.subject}
            )

    api = FastAPI()
    router = APIRouter(prefix="/v1")
    registry.register(router, get_note=FakePort())
    api.include_router(router)
    response = TestClient(api, raise_server_exceptions=False).post(
        f"/v1/orgs/{uuid4()}/notes/{uuid4()}",
        json={"count": 2},
        headers={"Authorization": "Bearer valid-test-token"},
    )
    assert response.status_code == 500
    assert "verified-server-actor" not in response.text


@pytest.mark.parametrize("method", ["GET", "DELETE"])
@pytest.mark.parametrize("query_security", [False, True])
def test_query_context_dependency_is_rejected_at_registration(
    project, method, query_security
):
    root, runner = project
    (root / PORT).write_text(RICH_PORT.replace("RETURN_TYPE", "GetNoteResult"))
    component = _rich_component()
    if query_security:
        component += """
from fastapi.security import APIKeyQuery


def verify_key(api_key: Annotated[str, Security(APIKeyQuery(name="api_key"))]) -> Actor:
    return Actor(subject=api_key)


def get_context(context: Annotated[Actor, Security(verify_key)]) -> Actor:
    return context
"""
    else:
        component += """

def get_context(api_key: str) -> Actor:
    return Actor(subject=api_key)
"""
    (root / COMPONENT).write_text(component)
    registry = _register_context_route(root, runner, method=method)
    router = APIRouter(prefix="/v1")
    with pytest.raises(
        ValueError, match="GET/DELETE explicit context cannot consume query parameters"
    ):
        registry.register(router, get_note=object())
    assert router.routes == []


@pytest.mark.parametrize("explicit", [False, True])
def test_renamed_port_replays_from_the_original_usecase_scaffold(
    project, tmp_path, explicit
):
    root, runner = project
    (root / PORT).write_text(MINIMAL_PORT.replace("GetNotePort", "ReadNotePort"))
    implementation = root / f"src/{PACKAGE}/application/use_cases/get_note.py"
    implementation.write_text(
        implementation.read_text().replace("GetNotePort", "ReadNotePort")
    )
    options = []
    if explicit:
        (root / COMPONENT).write_text(_simple_component("get_note", "GetNote", "UUID"))
        options = ["--contract-module", MODULE]
    result = _expose(runner, *options)
    assert result.exit_code == 0, result.output
    target = tmp_path / "renamed-port"
    result = _replay(root, runner, target)
    assert result.exit_code == 0, result.output
    _assert_same_generated(root, target)
    assert "ReadNotePort" in (target / GENERATED[1]).read_text()
    assert "ReadNotePort" in (target / GENERATED[2]).read_text()
    assert "GetNotePort" in (target / PORT).read_text()

    (root / PORT).write_text(MINIMAL_PORT.replace("GetNotePort", "OtherNotePort"))
    implementation.write_text(
        implementation.read_text().replace("ReadNotePort", "OtherNotePort")
    )
    before = snapshot_project_files(root)
    result = _expose(runner, *options)
    assert result.exit_code != 0
    assert "different binding" in " ".join(result.output.split())
    assert snapshot_project_files(root) == before


@pytest.mark.parametrize("explicit", [False, True])
def test_numeric_literal_path_is_rejected_before_writing(project, explicit):
    root, runner = project
    port = MINIMAL_PORT.replace(
        "from typing import Protocol", "from typing import Literal, Protocol"
    )
    (root / PORT).write_text(port.replace("note_id: UUID", "note_id: Literal[1, 2]"))
    options = []
    if explicit:
        (root / COMPONENT).write_text(
            _simple_component(
                "get_note",
                "GetNote",
                "Literal[1, 2]",
                extra_import="from typing import Literal",
            )
        )
        options = ["--contract-module", MODULE]
    before = snapshot_project_files(root)
    result = _expose(runner, *options, method="POST")
    assert result.exit_code != 0
    assert "Literal path values must be non-empty single-segment strings" in " ".join(
        result.output.split()
    )
    assert snapshot_project_files(root) == before


def test_string_literal_path_accepts_both_values_over_http(project):
    root, runner = project
    port = MINIMAL_PORT.replace(
        "from typing import Protocol", "from typing import Literal, Protocol"
    )
    (root / PORT).write_text(
        port.replace("note_id: UUID", "note_id: Literal['1', '2']")
    )
    (root / COMPONENT).write_text(
        _simple_component(
            "get_note",
            "GetNote",
            "Literal['1', '2']",
            extra_import="from typing import Literal",
        )
    )
    result = _expose(runner, "--contract-module", MODULE, method="POST")
    assert result.exit_code == 0, result.output
    contracts = importlib.import_module(f"{PACKAGE}.domain.ports.inbound.get_note")
    registry = importlib.import_module(
        f"{PACKAGE}.adapters.inbound.fastapi.bindings_generated"
    )

    class FakePort:
        async def execute(self, command):
            return contracts.GetNoteResult(title=command.note_id)

    api = FastAPI()
    router = APIRouter(prefix="/v1")
    registry.register(router, get_note=FakePort())
    api.include_router(router)
    client = TestClient(api)
    for value in ("1", "2"):
        response = client.post(f"/v1/notes/{value}", json={})
        assert response.status_code == 200 and response.json() == {"title": value}
    assert client.post("/v1/notes/3", json={}).status_code == 422


def test_partial_legacy_migration_preserves_all_generated_artifacts(project, tmp_path):
    root, runner = project
    result = runner.invoke(app, ["add-usecase", "ListNotes", "--no-entity"])
    assert result.exit_code == 0, result.output
    result = runner.invoke(
        app,
        [
            "expose-usecase",
            "list_notes",
            "--via",
            "fastapi",
            "--feature",
            "notes",
            "--method",
            "GET",
            "--path",
            "/v1/notes",
        ],
    )
    assert result.exit_code == 0, result.output
    (root / PORT).write_text(MINIMAL_PORT)
    assert _expose(runner).exit_code == 0

    # Recreate the historical source manifest and recipe before migrating get_note.
    manifest_path = root / GENERATED[0]
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest["bindings"]:
        entry.pop("http_contract")
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    recipe_path = root / "arclith.recipe.yaml"
    recipe = load_recipe(recipe_path)
    steps = tuple(
        replace(
            step,
            args={
                key: value
                for key, value in step.args.items()
                if key not in {"saved_entry", "source_scaffold"}
            },
        )
        if step.command == "expose-usecase"
        else step
        for step in recipe.steps
    )
    save_recipe(replace(recipe, steps=steps), recipe_path)

    result = _expose(runner)
    assert result.exit_code == 0, result.output
    manifest = json.loads(manifest_path.read_text())
    by_usecase = {entry["usecase"]: entry for entry in manifest["bindings"]}
    assert "http_contract" not in by_usecase["list_notes"]
    assert by_usecase["get_note"]["http_contract"]["version"] == 1
    target = tmp_path / "partial"
    result = _replay(root, runner, target)
    assert result.exit_code == 0, result.output
    _assert_same_generated(root, target)


@pytest.mark.parametrize(
    ("raw_name", "usecase", "class_name"),
    [("GetURL", "get_url", "GetURL"), ("get__note", "get__note", "GetNote")],
)
def test_renamed_port_recognizes_nonbijective_scaffold_names(
    project, tmp_path, raw_name, usecase, class_name
):
    root, runner = project
    result = runner.invoke(app, ["add-usecase", raw_name, "--no-entity"])
    assert result.exit_code == 0, result.output
    port = root / PORT.with_name(f"{usecase}.py")
    port.write_text(
        MINIMAL_PORT.replace("GetNote", class_name).replace(
            f"{class_name}Port", "RenamedPort"
        )
    )
    implementation = root / f"src/{PACKAGE}/application/use_cases/{usecase}.py"
    implementation.write_text(
        implementation.read_text().replace(f"{class_name}Port", "RenamedPort")
    )
    result = runner.invoke(
        app,
        [
            "expose-usecase",
            usecase,
            "--via",
            "fastapi",
            "--feature",
            "notes",
            "--method",
            "GET",
            "--path",
            "/v1/notes/{note_id}",
        ],
    )
    assert result.exit_code == 0, result.output
    target = tmp_path / "scaffold-name"
    result = _replay(root, runner, target)
    assert result.exit_code == 0, result.output
    _assert_same_generated(root, target)
