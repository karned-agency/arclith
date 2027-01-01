"""Versioned FastAPI binding metadata and project-owned component references."""

import ast
import keyword
import re

from arclith_cli.binding_annotations import BindingAnnotationReferences
from arclith_cli.binding_contract import UseCaseContract
from arclith_cli.http_paths import http_path_parameters
from arclith_cli.module_bindings import module_bindings_before, node_line_or_module_end
from arclith_cli.project_paths import ProjectPaths
from arclith_cli.scaffold_templates import (
    render_entity_inbound_port_template,
    render_transverse_inbound_port_template,
)

_VERSION = 1
_SCALAR = r"(?:str|int|float|bool|bytes|None|uuid\.UUID|datetime\.(?:date|datetime|time|timedelta)|decimal\.Decimal)"
_LITERAL = r"Literal\[(?:str|int|float|bool)(?:,(?:str|int|float|bool))*\]"
_PATH_TYPE = re.compile(rf"(?:{_SCALAR}|{_LITERAL})(?:\|(?:{_SCALAR}|{_LITERAL}))*")


def describe_http_contract(
    contract: UseCaseContract,
    path: str,
    component: str | None,
    context_field: str | None,
) -> dict:
    parameters = http_path_parameters(path)
    if context_field is not None and (
        context_field not in dict(contract.request_fields)
        or context_field in parameters
        or context_field == "payload"
    ):
        raise ValueError(
            f"{contract.name}: invalid server context field {context_field!r}"
        )
    types = dict(contract.path_types)
    return {
        "version": _VERSION,
        "path_parameters": [{"name": name, "type": types[name]} for name in parameters],
        "component": component,
        "context_field": context_field,
        "asynchronous": contract.asynchronous,
    }


def validate_http_contract(metadata: object, path: str, adapter_import: str) -> None:
    if (
        not isinstance(metadata, dict)
        or set(metadata)
        != {"version", "path_parameters", "component", "context_field", "asynchronous"}
        or type(metadata["version"]) is not int
        or metadata["version"] != _VERSION
        or not isinstance(metadata["asynchronous"], bool)
    ):
        raise ValueError("Invalid or unsupported FastAPI binding contract version")
    fields = metadata["path_parameters"]
    parameters = http_path_parameters(path)
    if not isinstance(fields, list) or len(fields) != len(parameters):
        raise ValueError(
            "FastAPI binding contract path parameters do not match the route"
        )
    for field, name in zip(fields, parameters, strict=True):
        if (
            not isinstance(field, dict)
            or set(field) != {"name", "type"}
            or field["name"] != name
            or not isinstance(field["type"], str)
            or not _PATH_TYPE.fullmatch(field["type"])
            or all(member == "None" for member in field["type"].split("|"))
        ):
            raise ValueError(f"Invalid FastAPI binding contract path field {name!r}")
    component = metadata["component"]
    context = metadata["context_field"]
    if component is not None:
        if (
            not isinstance(component, str)
            or not component.startswith(adapter_import + ".")
            or any(not _public_name(part) for part in component.split("."))
        ):
            raise ValueError(
                "Explicit contract module must belong to the FastAPI adapter"
            )
    if context is not None and (
        component is None
        or not _public_name(context)
        or context in parameters
        or context == "payload"
    ):
        raise ValueError("Invalid FastAPI binding contract server context field")


def _public_name(value: object) -> bool:
    return (
        isinstance(value, str)
        and value.isidentifier()
        and not value.startswith("_")
        and not keyword.iskeyword(value)
    )


def validate_component(paths: ProjectPaths, metadata: dict) -> None:
    """Check the component's public symbols without importing application modules."""
    module = metadata["component"]
    relative = (
        module.removeprefix(f"{paths.package_name}.") if paths.package_name else module
    )
    path = paths.package_root.joinpath(*relative.split(".")).with_suffix(".py")
    if not path.resolve().is_relative_to(paths.root.resolve()) or not path.is_file():
        raise ValueError(
            f"Explicit contract module {module!r} is missing from the project"
        )
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    bindings = module_bindings_before(tree, node_line_or_module_end(tree, tree))
    required = {"Request", "Response", "to_application", "present_result"}
    if metadata["context_field"] is not None:
        required.update(("Context", "get_context"))
    required.update(
        f"PathParam_{field['name']}" for field in metadata["path_parameters"]
    )
    if missing := sorted(required - bindings.keys()):
        raise ValueError(f"Explicit contract {module} is missing: {', '.join(missing)}")
    for field in metadata["path_parameters"]:
        _validate_path_alias(tree, field, module)


def _validate_path_alias(tree: ast.Module, field: dict, module: str) -> None:
    name = f"PathParam_{field['name']}"
    references = BindingAnnotationReferences.from_tree(tree)
    value = ast.Name(id=name, ctx=ast.Load())
    for statement in reversed(tree.body):
        if isinstance(statement, ast.TypeAlias) and statement.name.id == name:
            value = statement.value
            references = BindingAnnotationReferences.from_tree(
                tree, before_line=statement.lineno
            )
            break
        if isinstance(statement, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name
            for target in statement.targets
        ):
            value = statement.value
            references = BindingAnnotationReferences.from_tree(
                tree, before_line=statement.lineno
            )
            break
    if (
        not references.path_compatible(value)
        or references.path_type(value) != field["type"]
    ):
        raise ValueError(
            f"Explicit contract {module}: {name} must have path type {field['type']}"
        )


def is_scaffold_port(paths: ProjectPaths, entry: dict) -> bool:
    """Recognize only a pristine add-usecase template, including its entity form."""
    relative = entry["port_module"]
    if paths.package_name:
        relative = relative.removeprefix(f"{paths.package_name}.")
    path = paths.package_root.joinpath(*relative.split(".")).with_suffix(".py")
    if not path.resolve().is_relative_to(paths.root.resolve()) or not path.is_file():
        return False
    name = entry["port"].removesuffix("Port")
    source = path.read_text(encoding="utf-8")
    if source == render_transverse_inbound_port_template(class_name=name):
        return True
    for statement in ast.parse(source).body:
        if not isinstance(statement, ast.ImportFrom) or statement.module is None:
            continue
        if not statement.module.startswith(paths.import_path("domain", "models") + "."):
            continue
        for alias in statement.names:
            if source == render_entity_inbound_port_template(
                class_name=name,
                entity_class=alias.name,
                entity_module=statement.module,
            ):
                return True
    return False
