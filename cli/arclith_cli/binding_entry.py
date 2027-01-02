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
    _validate_mode(request)
    saved = _validated_saved_entry(paths, request, prefix)
    scaffold_entry = (
        saved if saved is not None and is_scaffold_port(paths, saved) else None
    )
    scaffold = scaffold_entry is not None
    contract = inspect_usecase(
        paths, request.usecase, explicit=request.contract_module is not None or scaffold
    )
    options = _resolve_options(contract, request, scaffold)
    if not scaffold:
        _validate_container(contract, request.container)
    entry = _build_entry(contract, options, request.container, prefix)

    if scaffold_entry is not None and _restore_from_scaffold(
        scaffold_entry, entry, request, contract
    ):
        return contract, options, scaffold_entry, True
    if scaffold:
        contract = inspect_usecase(paths, request.usecase)

    _attach_http_contract(paths, request, contract, options, entry, prefix)
    if saved is not None and saved != entry:
        reject_contract_drift(saved, entry)
    return contract, options, entry, False


def _validate_mode(request: BindingRequest) -> None:
    explicit = request.contract_module is not None
    if (explicit or request.context_field is not None) and request.via != "fastapi":
        raise ValueError("Explicit HTTP contracts are supported only by FastAPI")
    if request.context_field is not None and not explicit:
        raise ValueError("--context-field requires --contract-module")


def _validated_saved_entry(
    paths: ProjectPaths,
    request: BindingRequest,
    prefix: str,
) -> dict | None:
    saved = request.saved_entry
    if request.source_scaffold is not None and (
        saved is None or not isinstance(request.source_scaffold, bool)
    ):
        raise ValueError("Invalid source scaffold metadata")
    if saved is None:
        return None
    validate_manifest_entry(
        saved, request.via, prefix, paths.import_path("domain", "ports", "inbound")
    )
    if "http_contract" not in saved or saved["usecase"] != public_identifier(
        request.usecase
    ):
        raise ValueError("Invalid saved use case binding contract")
    return saved


def _resolve_options(
    contract: UseCaseContract,
    request: BindingRequest,
    scaffold: bool,
) -> BindingOptions:
    return resolve_binding_options(
        contract,
        via=request.via,
        feature=request.feature,
        public_name=request.public_name,
        http_path=request.http_path,
        method=request.method,
        status_code=request.status_code,
        command_type=request.command_type,
        explicit=request.contract_module is not None,
        validate_request=not scaffold,
    )


def _validate_container(
    contract: UseCaseContract, container: BindingContainer | None
) -> None:
    if contract.requires_container and container is None:
        raise ValueError(
            f"Use case {contract.name} requires its application feature container; "
            "use expose-feature"
        )
    if not contract.requires_container and container is not None:
        raise ValueError(
            f"Use case {contract.name} does not declare a container-managed dependency"
        )


def _build_entry(
    contract: UseCaseContract,
    options: BindingOptions,
    container: BindingContainer | None,
    prefix: str,
) -> dict:
    factory: dict[str, object] = {
        "module": contract.implementation_module,
        "class": contract.implementation,
        "repository_entity_module": contract.repository_entity_module,
        "repository_entity": contract.repository_entity,
    }
    if container is not None:
        factory["container"] = asdict(container)
    return {
        "usecase": contract.name,
        "port_module": contract.module,
        "port": contract.port,
        "binding_module": prefix
        + "."
        + native_module(contract, options).replace("/", "."),
        "options": asdict(options),
        "factory": factory,
    }


def _validate_scaffold_entry(saved: dict, entry: dict, request: BindingRequest) -> None:
    for key in ("usecase", "port_module", "binding_module", "options"):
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


def _restore_from_scaffold(
    saved: dict,
    entry: dict,
    request: BindingRequest,
    contract: UseCaseContract,
) -> bool:
    """Validate a pristine scaffold and decide whether its sources must return."""
    _validate_scaffold_entry(saved, entry, request)
    metadata = saved["http_contract"]
    return (
        request.source_scaffold is False
        or bool(metadata["path_parameters"])
        or request.contract_module is not None
        or saved["port"] != entry["port"]
        or saved["factory"] != entry["factory"]
        or metadata["asynchronous"] != contract.asynchronous
    )


def _attach_http_contract(
    paths: ProjectPaths,
    request: BindingRequest,
    contract: UseCaseContract,
    options: BindingOptions,
    entry: dict,
    prefix: str,
) -> None:
    if request.via != "fastapi":
        return
    metadata = describe_http_contract(
        contract, options.http_path, request.contract_module, request.context_field
    )
    validate_http_contract(metadata, options.http_path, prefix)
    _validate_component_reference(
        paths, request.contract_module, entry["binding_module"], metadata
    )
    entry["http_contract"] = metadata


def _validate_component_reference(
    paths: ProjectPaths,
    component: str | None,
    binding_module: str,
    metadata: dict,
) -> None:
    if component is None:
        return
    if component == binding_module:
        raise ValueError("The explicit contract cannot be its own route module")
    validate_component(paths, metadata)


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
