"""Resolve an individual use-case binding and validate saved HTTP decisions."""

from dataclasses import asdict, dataclass

from arclith_cli.binding_contract import (
    UseCaseContract,
    inspect_usecase,
    public_identifier,
)
from arclith_cli.binding_http_contract import (
    describe_http_contract,
    is_scaffold_port,
    validate_component,
    validate_http_contract,
)
from arclith_cli.binding_manifest import validate_manifest_entry
from arclith_cli.binding_options import resolve_binding_options
from arclith_cli.binding_rendering import (
    ApplicationErrorMapping,
    BindingOptions,
    native_module,
)
from arclith_cli.project_paths import ProjectPaths


@dataclass(frozen=True)
class BindingContainer:
    module: str
    builder: str
    attribute: str


@dataclass(frozen=True)
class BindingRequest:
    usecase: str
    via: str
    feature: str | None
    public_name: str | None
    http_path: str | None
    method: str | None
    status_code: int
    command_type: str | None
    container: BindingContainer | None
    error_mappings: tuple[ApplicationErrorMapping, ...]
    contract_module: str | None = None
    context_field: str | None = None
    saved_entry: dict | None = None
    source_scaffold: bool | None = None


def resolve_binding_entry(
    paths: ProjectPaths,
    request: BindingRequest,
    prefix: str,
) -> tuple[UseCaseContract, BindingOptions, dict, bool]:
    explicit = request.contract_module is not None
    if (explicit or request.context_field is not None) and request.via != "fastapi":
        raise ValueError("Explicit HTTP contracts are supported only by FastAPI")
    if request.context_field is not None and not explicit:
        raise ValueError("--context-field requires --contract-module")
    saved = request.saved_entry
    if request.source_scaffold is not None and (
        saved is None or not isinstance(request.source_scaffold, bool)
    ):
        raise ValueError("Invalid source scaffold metadata")
    if saved is not None:
        validate_manifest_entry(
            saved, request.via, prefix, paths.import_path("domain", "ports", "inbound")
        )
        if "http_contract" not in saved or saved["usecase"] != public_identifier(
            request.usecase
        ):
            raise ValueError("Invalid saved use case binding contract")
    scaffold = saved is not None and is_scaffold_port(paths, saved)
    contract = inspect_usecase(paths, request.usecase, explicit=explicit or scaffold)
    options = resolve_binding_options(
        contract,
        via=request.via,
        feature=request.feature,
        public_name=request.public_name,
        http_path=request.http_path,
        method=request.method,
        status_code=request.status_code,
        command_type=request.command_type,
        explicit=explicit,
        validate_request=not scaffold,
    )
    if contract.requires_container != (request.container is not None) and not scaffold:
        if contract.requires_container:
            raise ValueError(
                f"Use case {contract.name} requires its application feature container; "
                "use expose-feature"
            )
        raise ValueError(
            f"Use case {contract.name} does not declare a container-managed dependency"
        )
    factory: dict[str, object] = {
        "module": contract.implementation_module,
        "class": contract.implementation,
        "repository_entity_module": contract.repository_entity_module,
        "repository_entity": contract.repository_entity,
    }
    if request.container is not None:
        factory["container"] = asdict(request.container)
    entry = {
        "usecase": contract.name,
        "port_module": contract.module,
        "port": contract.port,
        "binding_module": prefix
        + "."
        + native_module(contract, options).replace("/", "."),
        "options": asdict(options),
        "factory": factory,
    }
    if scaffold:
        for key in ("usecase", "port_module", "port", "binding_module", "options"):
            if saved[key] != entry[key]:
                raise ValueError(
                    f"Saved binding {key} does not match the replayed use case"
                )
        metadata = saved["http_contract"]
        if (metadata["component"], metadata["context_field"]) != (
            request.contract_module,
            request.context_field,
        ):
            raise ValueError(
                "Saved explicit component or context field does not match the recipe"
            )
        # A pristine template has no application contract to infer. Only recreate
        # CLI-owned wiring until the project restores its developer-owned files.
        if (
            request.source_scaffold is False
            or metadata["path_parameters"]
            or explicit
            or saved["factory"] != factory
            or metadata["asynchronous"] != contract.asynchronous
        ):
            return contract, options, saved, True
        contract = inspect_usecase(paths, request.usecase)
    if request.via == "fastapi":
        metadata = describe_http_contract(
            contract, options.http_path, request.contract_module, request.context_field
        )
        validate_http_contract(metadata, options.http_path, prefix)
        if explicit:
            if request.contract_module == entry["binding_module"]:
                raise ValueError("The explicit contract cannot be its own route module")
            validate_component(paths, metadata)
        entry["http_contract"] = metadata
    if saved is not None and saved != entry:
        reject_contract_drift(saved, entry)
    return contract, options, entry, False


def reject_contract_drift(previous: dict, current: dict) -> None:
    old = previous.get("http_contract", {})
    new = current.get("http_contract", {})
    if old.get("path_parameters") != new.get("path_parameters"):
        raise ValueError(
            f"This use case already has a different binding: HTTP path contract changed from {old.get('path_parameters')} "
            f"to {new.get('path_parameters')}; migrate the binding explicitly"
        )
    raise ValueError(
        "This use case already has a different binding; preserve and edit "
        "its public contract explicitly"
    )
