"""Inspect inherited Pydantic request fields without importing project modules."""

import ast
from dataclasses import dataclass

from arclith_cli.binding_annotations import (
    BindingAnnotationReferences,
    model_annotation_references,
)
from arclith_cli.import_origins import (
    project_imported_symbol,
    project_qualified_imported_symbol,
)
from arclith_cli.binding_imports import bound_statement_before
from arclith_cli.module_bindings import node_line_or_module_end
from arclith_cli.project_paths import ProjectPaths


@dataclass(frozen=True)
class RequestField:
    name: str
    annotation: ast.expr
    references: BindingAnnotationReferences


@dataclass(frozen=True)
class _ModelSource:
    module: str
    tree: ast.Module
    model: ast.ClassDef

    @property
    def key(self) -> tuple[str, str, int]:
        return self.module, self.model.name, self.model.lineno


def declared_fields(model: ast.ClassDef) -> list[ast.AnnAssign]:
    """Return annotations declared directly on a model."""
    return [
        field
        for field in model.body
        if isinstance(field, ast.AnnAssign)
        and isinstance(field.target, ast.Name)
        and not field.target.id.startswith("_")
        and field.target.id != "model_config"
    ]


def inspect_declared_fields(
    model: ast.ClassDef, references: BindingAnnotationReferences
) -> tuple[RequestField, ...]:
    return tuple(
        RequestField(field.target.id, _annotation(field.annotation), references)
        for field in declared_fields(model)
        if isinstance(field.target, ast.Name)
    )


def inspect_inherited_fields(
    paths: ProjectPaths, tree: ast.Module, module: str, model: ast.ClassDef
) -> tuple[RequestField, ...]:
    """Collect fields using Pydantic's leftmost base and subclass precedence."""
    return tuple(
        _collect_fields(paths, _ModelSource(module, tree, model), frozenset()).values()
    )


def _collect_fields(
    paths: ProjectPaths,
    source: _ModelSource,
    ancestors: frozenset[tuple[str, str, int]],
) -> dict[str, RequestField]:
    if source.key in ancestors:
        raise ValueError(
            f"Cyclic request model inheritance: {source.module}.{source.model.name}"
        )
    references = model_annotation_references(
        paths, source.tree, source.module, before_line=source.model.lineno
    )
    fields: dict[str, RequestField] = {}
    for parent in _parent_models(paths, source, references):
        fields.update(_collect_fields(paths, parent, ancestors | {source.key}))
    for field in inspect_declared_fields(source.model, references):
        if _is_class_variable(field):
            fields.pop(field.name, None)
            continue
        fields[field.name] = field
    return fields


def _parent_models(
    paths: ProjectPaths,
    source: _ModelSource,
    references: BindingAnnotationReferences,
) -> tuple[_ModelSource, ...]:
    parents = []
    before_line = source.model.lineno - 1
    # Pydantic collects base.model_fields in reversed base order.
    for base in reversed(source.model.bases):
        target = base.value if isinstance(base, ast.Subscript) else base
        if (
            references.is_pydantic_base_model(target)
            or references.typing.kind(target) == "Generic"
        ):
            continue
        if isinstance(target, ast.Name) and target.id == "object":
            continue
        parents.append(
            _resolve_class(
                paths,
                source.tree,
                source.module,
                ast.unparse(target),
                before_line,
                frozenset(),
            )
        )
    return tuple(parents)


def _resolve_class(
    paths: ProjectPaths,
    tree: ast.Module,
    module: str,
    name: str,
    before_line: int,
    visited: frozenset[tuple[str, str]],
) -> _ModelSource:
    key = (module, name)
    if key in visited:
        raise ValueError(f"Cyclic request model reference: {module}.{name}")
    statement = bound_statement_before(tree, name, before_line)
    if isinstance(statement, ast.ClassDef):
        return _ModelSource(module, tree, statement)
    imported = _imported_class(paths, tree, module, name, before_line)
    if imported is None:
        raise ValueError(
            f"Cannot inspect inherited request model {name!r} in {module}; "
            "declare its fields in a project-owned model"
        )
    imported_tree, imported_module, imported_name = imported
    return _resolve_class(
        paths,
        imported_tree,
        imported_module,
        imported_name,
        node_line_or_module_end(imported_tree, imported_tree),
        visited | {key},
    )


def _imported_class(
    paths: ProjectPaths,
    tree: ast.Module,
    module: str,
    name: str,
    before_line: int,
) -> tuple[ast.Module, str, str] | None:
    if not all(part.isidentifier() for part in name.split(".")):
        return None
    if "." in name:
        return project_qualified_imported_symbol(
            paths,
            tree,
            module,
            name,
            before_line=before_line,
        )
    return project_imported_symbol(paths, tree, module, name, before_line=before_line)


def _is_class_variable(field: RequestField) -> bool:
    annotation = field.annotation
    return (
        isinstance(annotation, ast.Subscript)
        and field.references.typing.kind(annotation.value) == "ClassVar"
    )


def _annotation(node: ast.expr) -> ast.expr:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return ast.parse(node.value, mode="eval").body
    return node
