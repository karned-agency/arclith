"""Versioned FastAPI binding metadata and project-owned component references."""

import ast
import keyword

from arclith_cli.binding_annotations import BindingAnnotationReferences
from arclith_cli.binding_contract import UseCaseContract
from arclith_cli.binding_path_types import valid_saved_path_type
from arclith_cli.http_paths import http_path_parameters
from arclith_cli.binding_imports import bound_statement_before
from arclith_cli.module_bindings import (
    module_bindings_before,
    node_line_or_module_end,
)
from arclith_cli.project_paths import ProjectPaths
from arclith_cli.rename import EntityNames
from arclith_cli.scaffold_templates import (
    render_entity_inbound_port_template,
    render_transverse_inbound_port_template,
)

_VERSION = 1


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
        _validate_path_field(field, name)
    component = metadata["component"]
    context = metadata["context_field"]
    if component is not None and not _project_component_name(component, adapter_import):
        raise ValueError("Explicit contract module must belong to the FastAPI adapter")
    if context is not None and (
        component is None
        or not _public_name(context)
        or context in parameters
        or context == "payload"
    ):
        raise ValueError("Invalid FastAPI binding contract server context field")


def _validate_path_field(field: object, name: str) -> None:
    if (
        not isinstance(field, dict)
        or set(field) != {"name", "type"}
        or field["name"] != name
        or not valid_saved_path_type(field["type"])
    ):
        raise ValueError(f"Invalid FastAPI binding contract path field {name!r}")


def _project_component_name(component: object, adapter_import: str) -> bool:
    return (
        isinstance(component, str)
        and component.startswith(adapter_import + ".")
        and all(_public_name(part) for part in component.split("."))
    )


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
    statement = bound_statement_before(tree, name, node_line_or_module_end(tree, tree))
    value: ast.expr = ast.Name(id=name, ctx=ast.Load())
    before_line = None
    if (
        isinstance(statement, (ast.Assign, ast.AnnAssign, ast.TypeAlias))
        and statement.value is not None
    ):
        value = statement.value
        before_line = statement.lineno - 1
    references = BindingAnnotationReferences.from_tree(tree, before_line=before_line)
    if references.path_type(value) != field["type"]:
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
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    name = _scaffold_class_name(tree, entry["usecase"])
    if name is None:
        return False
    if source == render_transverse_inbound_port_template(class_name=name):
        return True
    model_prefix = paths.import_path("domain", "models") + "."
    return any(
        _matches_entity_scaffold(statement, source, name, model_prefix)
        for statement in tree.body
    )


def _matches_entity_scaffold(
    statement: ast.stmt, source: str, name: str, model_prefix: str
) -> bool:
    if not isinstance(statement, ast.ImportFrom) or statement.module is None:
        return False
    if not statement.module.startswith(model_prefix):
        return False
    return any(
        source
        == render_entity_inbound_port_template(
            class_name=name,
            entity_class=alias.name,
            entity_module=statement.module,
        )
        for alias in statement.names
    )


def _scaffold_class_name(tree: ast.Module, usecase: str) -> str | None:
    """Get the original scaffold name from its module and port declaration."""
    names = [
        node.name.removesuffix("Port")
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name.endswith("Port")
    ]
    if len(names) != 1:
        return None
    name = names[0]
    if name == EntityNames.from_input(usecase).pascal:
        return name
    return name if EntityNames.from_input(name).snake == usecase else None
