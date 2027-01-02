"""Plan and install deterministic, typed use case bindings without overwriting code."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from arclith_cli.adapter_blueprints import BLUEPRINT_VERSION, render_feature_blueprint
from arclith_cli.binding_contract import UseCaseContract
from arclith_cli.binding_composition import (
    GENERATED_COMPOSITION_HEADER,
    GENERATED_REGISTRY_HEADER,
    LEGACY_COMPOSITION_HEADER,
    LEGACY_REGISTRY_HEADER,
    render_composition,
    render_registry,
)
from arclith_cli.binding_explicit import render_explicit_binding
from arclith_cli.binding_entry import (
    BindingContainer,
    BindingRequest,
    reject_contract_drift,
    resolve_binding_entry,
)
from arclith_cli.binding_http_contract import is_scaffold_port
from arclith_cli.binding_manifest import load_manifest
from arclith_cli.binding_rendering import (
    ApplicationErrorMapping,
    BindingOptions,
    native_module,
    render_binding,
    render_contract,
)
from arclith_cli.http_paths import http_path_parameters, http_route_shape
from arclith_cli.project_paths import ProjectPaths, detect_project_paths

__all__ = [
    "BindingBatchPlan",
    "BindingContainer",
    "BindingPlan",
    "BindingRequest",
    "TRANSPORTS",
    "apply_binding",
    "binding_recipe_args",
    "plan_binding",
    "plan_bindings",
]

TRANSPORTS = ("fastapi", "fastmcp", "langgraph", "rabbitmq")


@dataclass(frozen=True)
class BindingPlan:
    files: dict[Path, str]
    preserved: tuple[Path, ...]
    options: BindingOptions
    project_dir: Path
    originals: dict[Path, bytes | None]
    entry: dict
    requires_developer_files: bool


@dataclass(frozen=True)
class BindingBatchPlan:
    files: dict[Path, str]
    preserved: tuple[Path, ...]
    options: tuple[BindingOptions, ...]
    entries: tuple[dict, ...]
    requires_developer_files: tuple[bool, ...]
    project_dir: Path
    originals: dict[Path, bytes | None]


def plan_binding(
    project_dir: Path,
    usecase: str,
    *,
    via: str,
    feature: str | None = None,
    public_name: str | None = None,
    http_path: str | None = None,
    method: str | None = None,
    status_code: int = 200,
    command_type: str | None = None,
    contract_module: str | None = None,
    context_field: str | None = None,
    saved_entry: dict | None = None,
    source_scaffold: bool | None = None,
    preserve_legacy_format: bool = False,
) -> BindingPlan:
    """Validate all choices and collisions before any filesystem mutation."""
    batch = plan_bindings(
        project_dir,
        (
            BindingRequest(
                usecase=usecase,
                via=via,
                feature=feature,
                public_name=public_name,
                http_path=http_path,
                method=method,
                status_code=status_code,
                command_type=command_type,
                container=None,
                error_mappings=(),
                contract_module=contract_module,
                context_field=context_field,
                saved_entry=saved_entry,
                source_scaffold=source_scaffold,
            ),
        ),
        preserve_legacy_format=preserve_legacy_format,
    )
    return BindingPlan(
        files=batch.files,
        preserved=batch.preserved,
        options=batch.options[0],
        project_dir=batch.project_dir,
        originals=batch.originals,
        entry=batch.entries[0],
        requires_developer_files=batch.requires_developer_files[0],
    )


def plan_bindings(
    project_dir: Path,
    requests: tuple[BindingRequest, ...],
    *,
    preserve_legacy_format: bool = False,
) -> BindingBatchPlan:
    """Preflight multiple bindings against one cumulative manifest before writes."""
    if not requests:
        raise ValueError("At least one binding request is required")
    transports = {request.via for request in requests}
    if len(transports) != 1:
        raise ValueError("A binding batch must target exactly one transport")
    via = requests[0].via
    if via not in TRANSPORTS:
        raise ValueError(f"via must be one of {', '.join(TRANSPORTS)}")
    if not project_dir.is_dir():
        raise ValueError("Project directory does not exist")
    paths = detect_project_paths(project_dir)
    _check_containment(project_dir, (paths.inbound_ports,))
    layer = "bidirectional" if via == "rabbitmq" else "inbound"
    root = paths.package_root / "adapters" / layer / via
    if not root.is_dir():
        raise ValueError(
            f"Install the {via} adapter with add-adapter before exposing its use cases"
        )
    prefix = paths.import_path("adapters", layer, via)
    manifest_path = project_dir / ".arclith/bindings" / f"{via}.json"
    _check_containment(project_dir, (root, manifest_path))
    entries = load_manifest(
        manifest_path, via, prefix, paths.import_path("domain", "ports", "inbound")
    )
    planned: dict[Path, str] = {}
    preserved: set[Path] = set()
    resolved_options: list[BindingOptions] = []
    resolved_entries: list[dict] = []
    requires_developer_files: list[bool] = []
    for request in requests:
        try:
            contract, options, entry, restore_only = resolve_binding_entry(
                paths, request, prefix
            )
            if preserve_legacy_format:
                entry = _legacy_binding_entry(entries, entry)
            entries = _merge_entry(entries, entry, root, contract, options)
            developer_files, developer_preserved = _developer_files(
                project_dir,
                root,
                contract,
                options,
                prefix,
                paths.package_name or "",
                request.error_mappings,
                entry=entry,
                restore_only=restore_only,
            )
            _merge_planned_files(planned, developer_files)
            preserved.update(developer_preserved)
            if not restore_only and request.contract_module is None:
                _merge_planned_files(
                    planned,
                    _contract_test_files(project_dir, via, prefix, contract, options),
                )
        except ValueError as exc:
            raise ValueError(f"{request.usecase}: {exc}") from exc
        resolved_options.append(options)
        resolved_entries.append(entry)
        requires_developer_files.append(restore_only)
    composition_entries = _composition_entries(paths, manifest_path, entries)
    _merge_planned_files(
        planned,
        _generated_files(
            root,
            manifest_path,
            entries,
            via,
            paths.import_path("infrastructure", "use_cases_generated"),
            paths.package_root / "infrastructure" / "use_cases_generated.py",
            composition_entries,
        ),
    )
    planned = _changed_files(planned)
    _check_containment(project_dir, (*planned, *preserved))
    originals = {path: path.read_bytes() if path.exists() else None for path in planned}
    return BindingBatchPlan(
        files=planned,
        preserved=tuple(sorted(preserved)),
        options=tuple(resolved_options),
        entries=tuple(resolved_entries),
        requires_developer_files=tuple(requires_developer_files),
        project_dir=project_dir,
        originals=originals,
    )


def binding_recipe_args(plan: BindingPlan, args: dict) -> dict:
    """Record resolved HTTP choices and only the validated composition metadata."""
    if plan.options.via != "fastapi":
        return args
    return {
        **args,
        **asdict(plan.options),
        "saved_entry": plan.entry,
        "source_scaffold": is_scaffold_port(
            detect_project_paths(plan.project_dir), plan.entry
        ),
    }


def _merge_planned_files(target: dict[Path, str], source: dict[Path, str]) -> None:
    for path, content in source.items():
        existing = target.get(path)
        if existing is not None and existing != content:
            raise ValueError(f"Binding batch renders conflicting content for {path}")
        target[path] = content


def _changed_files(planned: dict[Path, str]) -> dict[Path, str]:
    return {
        path: content
        for path, content in planned.items()
        if not path.exists() or path.read_text(encoding="utf-8") != content
    }


def _legacy_binding_entry(entries: list[dict], entry: dict) -> dict:
    """Replay historical entries without migrating their manifest format."""
    if entry.get("http_contract", {}).get("component") is not None:
        return entry
    if any(
        item["usecase"] == entry["usecase"] and "http_contract" in item
        for item in entries
    ):
        return entry
    return {key: value for key, value in entry.items() if key != "http_contract"}


def _merge_entry(
    entries: list[dict],
    entry: dict,
    root: Path,
    contract: UseCaseContract,
    options: BindingOptions,
) -> list[dict]:
    registered = next(
        (item for item in entries if item["usecase"] == contract.name),
        None,
    )
    if registered is not None and registered != entry:
        legacy_entry = {
            key: value for key, value in entry.items() if key != "http_contract"
        }
        if (
            registered != legacy_entry
            or entry.get("http_contract", {}).get("component") is not None
        ):
            reject_contract_drift(registered, entry)
    _check_collisions(entries, entry)
    operation_files = (
        root / f"contracts/{contract.name}.py",
        root / (native_module(contract, options) + ".py"),
    )
    if entry.get("http_contract", {}).get("component") is not None:
        operation_files = operation_files[1:]
    if registered is None and any(path.exists() for path in operation_files):
        raise ValueError(
            "A developer file already occupies this binding; select a distinct use case name"
        )
    entries = sorted(
        [item for item in entries if item["usecase"] != contract.name] + [entry],
        key=lambda item: item["usecase"],
    )
    return entries


def _developer_files(
    project_dir: Path,
    root: Path,
    contract: UseCaseContract,
    options: BindingOptions,
    prefix: str,
    package: str,
    error_mappings: tuple[ApplicationErrorMapping, ...],
    *,
    entry: dict,
    restore_only: bool,
) -> tuple[dict[Path, str], tuple[Path, ...]]:
    via = options.via
    rendered = (
        render_feature_blueprint(via, options.feature, package)
        if via in {"fastapi", "fastmcp"}
        else {}
    )
    if entry.get("http_contract", {}).get("component") is not None:
        rendered[native_module(contract, options) + ".py"] = render_explicit_binding(
            entry
        )
    elif not restore_only:
        rendered.update(
            {
                "contracts/__init__.py": '"""Transport contracts snapshotted from typed application requests."""\n',
                f"contracts/{contract.name}.py": render_contract(
                    contract,
                    _binding_path_parameters(options),
                ),
                native_module(contract, options) + ".py": render_binding(
                    contract,
                    options,
                    prefix,
                    error_mappings,
                ),
            }
        )
    planned = {root / relative: content for relative, content in rendered.items()}
    _ensure_packages(project_dir, root, planned)
    preserved = tuple(sorted(path for path in planned if path.exists()))
    planned = {path: content for path, content in planned.items() if not path.exists()}
    return planned, preserved


def _generated_files(
    root: Path,
    manifest_path: Path,
    entries: list[dict],
    via: str,
    composition_import: str,
    composition_path: Path,
    composition_entries: list[dict],
) -> dict[Path, str]:
    planned: dict[Path, str] = {}
    registry = root / "bindings_generated.py"
    registry_headers = (GENERATED_REGISTRY_HEADER, LEGACY_REGISTRY_HEADER)
    if registry.exists() and not registry.read_text(encoding="utf-8").startswith(
        registry_headers
    ):
        raise ValueError(f"Refusing to replace developer-owned registry {registry}")
    planned[registry] = render_registry(entries, via, composition_import)
    composition_headers = (GENERATED_COMPOSITION_HEADER, LEGACY_COMPOSITION_HEADER)
    if composition_path.exists() and not composition_path.read_text(
        encoding="utf-8"
    ).startswith(composition_headers):
        raise ValueError(
            f"Refusing to replace developer-owned composition {composition_path}"
        )
    planned[composition_path] = render_composition(composition_entries)
    planned[manifest_path] = (
        json.dumps(
            {"version": BLUEPRINT_VERSION, "bindings": entries},
            indent=2,
            ensure_ascii=False,
        )
        + "\n"
    )
    return planned


def _composition_entries(
    paths: ProjectPaths,
    current_manifest: Path,
    current_entries: list[dict],
) -> list[dict]:
    by_usecase = {entry["usecase"]: entry for entry in current_entries}
    manifests = current_manifest.parent
    if not manifests.is_dir():
        return list(by_usecase.values())
    for path in sorted(manifests.glob("*.json")):
        if path == current_manifest or path.stem not in TRANSPORTS:
            continue
        layer = "bidirectional" if path.stem == "rabbitmq" else "inbound"
        prefix = paths.import_path("adapters", layer, path.stem)
        entries = load_manifest(
            path,
            path.stem,
            prefix,
            paths.import_path("domain", "ports", "inbound"),
        )
        for entry in entries:
            existing = by_usecase.get(entry["usecase"])
            if existing is not None and (
                existing["port_module"],
                existing["port"],
                existing["factory"],
            ) != (entry["port_module"], entry["port"], entry["factory"]):
                raise ValueError(
                    "A use case has inconsistent composition across transport manifests"
                )
            by_usecase.setdefault(entry["usecase"], entry)
    return [by_usecase[name] for name in sorted(by_usecase)]


def _contract_test_files(
    project_dir: Path,
    via: str,
    prefix: str,
    contract: UseCaseContract,
    options: BindingOptions,
) -> dict[Path, str]:
    planned: dict[Path, str] = {}
    test_path = (
        project_dir / "tests" / "adapters" / via / f"test_{contract.name}_contract.py"
    )
    if not test_path.exists():
        test_files = {
            test_path: _render_contract_test(
                prefix,
                contract.name,
                contract.module,
                contract.request,
                contract.transport_request,
                _binding_path_parameters(options),
            )
        }
        _ensure_packages(project_dir, project_dir / "tests", test_files)
        planned.update(test_files)
    return planned


def _render_contract_test(
    adapter_import: str,
    name: str,
    module: str,
    request: str,
    transport: str,
    path_parameters: tuple[str, ...],
) -> str:
    path_parameter_assertions = "".join(
        f'    application["properties"].pop({parameter!r})\n'
        for parameter in path_parameters
    )
    if path_parameters:
        path_parameter_assertions += (
            f"    path_parameters = {path_parameters!r}\n"
            '    application["required"] = [\n'
            '        field for field in application.get("required", [])\n'
            "        if field not in path_parameters\n"
            "    ]\n"
            '    if not application["required"]:\n'
            '        application.pop("required", None)\n'
        )
    return (
        '"""Detect application input drift after the initial transport snapshot.\n\n'
        "When intentionally versioning a transport, replace this guard with examples\n"
        'covering the explicit migration mapper.\n"""\n\n'
        f"from {module} import (\n    {request},\n)\n"
        f"from {adapter_import}.contracts.{name} import (\n    {transport},\n)\n\n\n"
        f"def test_{name}_input_contract_has_not_drifted() -> None:\n"
        f"    application = {request}.model_json_schema(by_alias=False)\n"
        f"    transport = {transport}.model_json_schema(by_alias=False)\n"
        + path_parameter_assertions
        + '    application.pop("title", None)\n'
        '    transport.pop("title", None)\n'
        "    assert transport == application\n"
    )


def _binding_path_parameters(options: BindingOptions) -> tuple[str, ...]:
    return http_path_parameters(options.http_path) if options.via == "fastapi" else ()


def apply_binding(plan: BindingPlan | BindingBatchPlan) -> tuple[Path, ...]:
    _check_containment(plan.project_dir, (*plan.files, *plan.preserved))
    for path, original in plan.originals.items():
        current = path.read_bytes() if path.is_file() else None
        if current != original or (path.exists() and not path.is_file()):
            raise ValueError(
                f"File changed after binding planning; rerun the command: {path}"
            )
    for path, content in plan.files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return tuple(plan.files)


def _check_collisions(entries: list[dict], entry: dict) -> None:
    for current in entries:
        if current["usecase"] == entry["usecase"]:
            continue
        options = entry["options"]
        previous = current["options"]
        keys = (
            ("public_name", "command_type")
            if options["via"] == "rabbitmq"
            else ("public_name",)
        )
        if any(options[key] == previous[key] for key in keys):
            raise ValueError(
                "A binding already owns this public component name or command type"
            )
        if options["via"] == "fastapi" and (
            http_route_shape(options["http_path"]),
            options["method"],
        ) == (http_route_shape(previous["http_path"]), previous["method"]):
            raise ValueError("A binding already owns this HTTP method and path shape")


def _ensure_packages(project_dir: Path, root: Path, planned: dict[Path, str]) -> None:
    for path in list(planned):
        for parent in path.parents:
            if parent == root.parent or parent == project_dir:
                break
            init = parent / "__init__.py"
            if not init.exists():
                planned.setdefault(
                    init,
                    '"""Explicit adapter package; no import-time registrations."""\n',
                )


def _check_containment(project_dir: Path, paths: tuple[Path, ...]) -> None:
    resolved = project_dir.resolve()
    for path in paths:
        if not path.resolve().is_relative_to(resolved):
            raise ValueError(f"Binding path escapes the project: {path}")
