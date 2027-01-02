"""Resolve annotation spellings accepted by automatic transport bindings."""

import ast
from collections.abc import Iterable
from dataclasses import dataclass

from arclith_cli.binding_path_types import (
    BUILTIN_SCALAR_TYPES,
    IMPORTED_SCALAR_TYPES,
    literal_path_type,
    render_path_members,
    union_path_members,
    url_literal_path_type,
)
from arclith_cli.import_origins import pydantic_base_model_references
from arclith_cli.project_paths import ProjectPaths
from arclith_cli.module_bindings import (
    conditional_module_bindings,
    module_imports,
)
from arclith_cli.entity_contract_validation import TypingReferences, typing_references


@dataclass(frozen=True)
class BindingAnnotationReferences:
    """Imported names needed to inspect Pydantic and scalar annotations."""

    scalar_types: dict[str, str]
    pydantic_base_names: frozenset[str]
    pydantic_modules: frozenset[str]
    typing: TypingReferences

    @classmethod
    def from_tree(
        cls,
        tree: ast.Module,
        *,
        pydantic_base_names: Iterable[str] = (),
        pydantic_modules: Iterable[str] = (),
        before_line: int | None = None,
    ) -> "BindingAnnotationReferences":
        scalar_types = {name: name for name in BUILTIN_SCALAR_TYPES}
        resolved_base_names = set(pydantic_base_names)
        resolved_pydantic_modules = set(pydantic_modules)
        imports = set(module_imports(tree))
        statements = list(tree.body)
        statements.extend(
            statement for statement in imports if statement not in tree.body
        )
        events: list[tuple[int, int, ast.stmt | str]] = [
            (statement.lineno, statement.col_offset, statement)
            for statement in statements
        ]
        events.extend(conditional_module_bindings(tree))
        for line, _, statement in sorted(events, key=lambda item: item[:2]):
            if before_line is not None and line > before_line:
                continue
            _apply_scalar_binding(scalar_types, statement, imports)
        return cls(
            scalar_types=scalar_types,
            pydantic_base_names=frozenset(resolved_base_names),
            pydantic_modules=frozenset(resolved_pydantic_modules),
            typing=typing_references(tree, before_line=before_line),
        )

    def is_pydantic_base_model(self, base: ast.expr) -> bool:
        """Return whether ``base`` resolves to Pydantic's BaseModel."""
        if isinstance(base, ast.Name):
            return base.id in self.pydantic_base_names
        return (
            isinstance(base, ast.Attribute)
            and base.attr == "BaseModel"
            and _root_name(base.value) in self.pydantic_modules
        )

    def query_compatible(self, node: ast.expr) -> bool:
        """Return whether FastAPI can decode the annotation from a query."""
        node = _annotation(node)
        if isinstance(node, ast.Name):
            return node.id in self.scalar_types
        if isinstance(node, ast.Constant):
            return node.value is None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return self.query_compatible(node.left) and self.query_compatible(
                node.right
            )
        if isinstance(node, ast.Subscript):
            return self._query_generic(node)
        return False

    def path_compatible(self, node: ast.expr) -> bool:
        """Return whether FastAPI can decode the annotation from one path segment."""
        return self.path_type(node) is not None

    def path_type(self, node: ast.expr) -> str | None:
        """Describe a path type including its public Literal values."""
        return render_path_members(self._path_members(node))

    def _path_members(self, node: ast.expr) -> frozenset[str] | None:
        node = _annotation(node)
        if isinstance(node, ast.Name):
            scalar = self.scalar_types.get(node.id)
            return frozenset({scalar}) if scalar is not None else None
        if isinstance(node, ast.Constant) and node.value is None:
            return frozenset({"None"})
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return union_path_members(
                (self._path_members(node.left), self._path_members(node.right))
            )
        if isinstance(node, ast.Subscript):
            return self._generic_path_members(node)
        return None

    def _generic_path_members(self, node: ast.Subscript) -> frozenset[str] | None:
        name = self.typing.kind(node.value)
        args = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        if not args:
            return None
        if name == "Annotated":
            return self._path_members(args[0])
        if name == "Literal":
            literal = url_literal_path_type(args)
            return frozenset({literal}) if literal is not None else None
        if name == "Optional" and len(args) == 1:
            return union_path_members(
                (self._path_members(args[0]), frozenset({"None"}))
            )
        if name == "Union":
            return union_path_members(self._path_members(arg) for arg in args)
        return None

    def _query_generic(self, node: ast.Subscript) -> bool:
        name = self.typing.kind(node.value)
        args = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        if name == "Annotated":
            return self.query_compatible(args[0])
        if name == "Literal":
            return literal_path_type(args) is not None
        builtin_name = node.value.id if isinstance(node.value, ast.Name) else ""
        if name in {"List", "Set", "Optional", "Union"} or builtin_name in {
            "list",
            "set",
            "frozenset",
        }:
            return all(self.query_compatible(value) for value in args)
        return False


def model_annotation_references(
    paths: ProjectPaths,
    tree: ast.Module,
    module: str,
    *,
    before_line: int,
) -> BindingAnnotationReferences:
    """Resolve the names visible in the model's declaring module."""
    bases, modules = pydantic_base_model_references(
        paths, tree, module, before_line=before_line
    )
    return BindingAnnotationReferences.from_tree(
        tree,
        pydantic_base_names=bases,
        pydantic_modules=modules,
        before_line=before_line,
    )


def _annotation(node: ast.expr) -> ast.expr:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return ast.parse(node.value, mode="eval").body
    return node


def _root_name(node: ast.expr) -> str | None:
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def _apply_scalar_binding(
    scalar_types: dict[str, str],
    statement: ast.stmt | str,
    imports: set[ast.Import | ast.ImportFrom],
) -> None:
    if isinstance(statement, str):
        scalar_types.pop(statement, None)
        return
    if isinstance(statement, (ast.Import, ast.ImportFrom)) and statement not in imports:
        return
    if isinstance(statement, ast.ImportFrom):
        _bind_scalar_import(scalar_types, statement)
        return
    if isinstance(statement, ast.Import):
        for alias in statement.names:
            scalar_types.pop(alias.asname or alias.name.split(".")[0], None)
        return
    if isinstance(statement, ast.Assign):
        _bind_scalar_alias(scalar_types, statement.targets, statement.value)
        return
    if isinstance(statement, (ast.AnnAssign, ast.TypeAlias)):
        target = (
            statement.target if isinstance(statement, ast.AnnAssign) else statement.name
        )
        _bind_scalar_alias(scalar_types, [target], statement.value)
        return
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        scalar_types.pop(statement.name, None)


def _bind_scalar_import(
    scalar_types: dict[str, str], statement: ast.ImportFrom
) -> None:
    exported = (
        IMPORTED_SCALAR_TYPES.get(statement.module or "", frozenset())
        if statement.level == 0
        else set()
    )
    for alias in statement.names:
        local = alias.asname or alias.name
        scalar_types.pop(local, None)
        if alias.name in exported:
            scalar_types[local] = f"{statement.module}.{alias.name}"


def _bind_scalar_alias(
    scalar_types: dict[str, str],
    targets: Iterable[ast.expr],
    value: ast.expr | None,
) -> None:
    scalar = scalar_types.get(value.id) if isinstance(value, ast.Name) else None
    for target in targets:
        if not isinstance(target, ast.Name):
            continue
        scalar_types.pop(target.id, None)
        if scalar is not None:
            scalar_types[target.id] = scalar
