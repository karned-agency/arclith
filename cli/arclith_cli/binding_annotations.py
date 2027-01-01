"""Resolve annotation spellings accepted by automatic transport bindings."""

import ast
from collections.abc import Iterable
from dataclasses import dataclass

from arclith_cli.module_bindings import (
    conditional_module_bindings,
    module_imports,
)
from arclith_cli.entity_contract_validation import TypingReferences, typing_references

_BUILTIN_SCALAR_ANNOTATIONS = frozenset(
    {
        "str",
        "int",
        "float",
        "bool",
        "bytes",
    }
)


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
        scalar_types = {name: name for name in _BUILTIN_SCALAR_ANNOTATIONS}
        resolved_base_names = set(pydantic_base_names)
        resolved_pydantic_modules = set(pydantic_modules)
        scalar_modules = {
            "uuid": {"UUID"},
            "datetime": {"date", "datetime", "time", "timedelta"},
            "decimal": {"Decimal"},
        }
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
            if isinstance(statement, str):
                scalar_types.pop(statement, None)
                continue
            if isinstance(statement, ast.ImportFrom):
                if statement not in imports:
                    continue
                exported = (
                    scalar_modules.get(statement.module or "", set())
                    if statement.level == 0
                    else set()
                )
                for alias in statement.names:
                    local = alias.asname or alias.name
                    scalar_types.pop(local, None)
                    if alias.name in exported:
                        scalar_types[local] = f"{statement.module}.{alias.name}"
            elif isinstance(statement, ast.Import):
                if statement not in imports:
                    continue
                for alias in statement.names:
                    local = alias.asname or alias.name.split(".")[0]
                    scalar_types.pop(local, None)
            elif isinstance(statement, (ast.Assign, ast.AnnAssign)):
                targets = (
                    statement.targets
                    if isinstance(statement, ast.Assign)
                    else [statement.target]
                )
                value = statement.value
                scalar_alias = (
                    scalar_types.get(value.id) if isinstance(value, ast.Name) else None
                )
                for target in targets:
                    if isinstance(target, ast.Name):
                        scalar_types.pop(target.id, None)
                        if scalar_alias:
                            scalar_types[target.id] = scalar_alias
            elif isinstance(statement, ast.TypeAlias) and isinstance(
                statement.name, ast.Name
            ):
                value = statement.value
                scalar_alias = (
                    scalar_types.get(value.id) if isinstance(value, ast.Name) else None
                )
                scalar_types.pop(statement.name.id, None)
                if scalar_alias:
                    scalar_types[statement.name.id] = scalar_alias
            elif isinstance(
                statement,
                (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
            ):
                scalar_types.pop(statement.name, None)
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
        node = _annotation(node)
        if isinstance(node, ast.Name):
            return node.id in self.scalar_types
        if isinstance(node, ast.Constant):
            return False
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return self._path_union((node.left, node.right))
        if not isinstance(node, ast.Subscript):
            return False
        name = self.typing.kind(node.value)
        args = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        if name == "Annotated":
            return self.path_compatible(args[0])
        if name == "Literal":
            return all(
                isinstance(value, ast.Constant)
                and isinstance(value.value, (str, int, float, bool))
                for value in args
            )
        if name in {"Optional", "Union"}:
            return self._path_union(tuple(args))
        return False

    def path_type(self, node: ast.expr) -> str:
        """Describe a validated path type without persisting user expressions."""
        node = _annotation(node)
        if isinstance(node, ast.Name):
            return self.scalar_types[node.id]
        if isinstance(node, ast.Constant) and node.value is None:
            return "None"
        if isinstance(node, ast.BinOp):
            return _union_type((self.path_type(node.left), self.path_type(node.right)))
        if isinstance(node, ast.Subscript):
            name = self.typing.kind(node.value)
            args = (
                node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            )
            if name == "Annotated":
                return self.path_type(args[0])
            if name == "Literal":
                types = sorted({type(value.value).__name__ for value in args})
                return f"Literal[{','.join(types)}]"
            members = [self.path_type(value) for value in args]
            if name == "Optional":
                members.append("None")
            return _union_type(members)
        raise ValueError("Unsupported HTTP path type")

    def _path_union(self, nodes: tuple[ast.expr, ...]) -> bool:
        members = [
            node
            for node in nodes
            if not (
                isinstance(normalized := _annotation(node), ast.Constant)
                and normalized.value is None
            )
        ]
        return bool(members) and all(self.path_compatible(node) for node in members)

    def _query_generic(self, node: ast.Subscript) -> bool:
        name = self.typing.kind(node.value)
        args = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        if name == "Annotated":
            return self.query_compatible(args[0])
        if name == "Literal":
            return all(
                isinstance(value, ast.Constant)
                and isinstance(value.value, (str, int, float, bool))
                for value in args
            )
        builtin_name = node.value.id if isinstance(node.value, ast.Name) else ""
        if name in {"List", "Set", "Optional", "Union"} or builtin_name in {
            "list",
            "set",
            "frozenset",
        }:
            return all(self.query_compatible(value) for value in args)
        return False


def _annotation(node: ast.expr) -> ast.expr:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return ast.parse(node.value, mode="eval").body
    return node


def _root_name(node: ast.expr) -> str | None:
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def _union_type(members: Iterable[str]) -> str:
    return "|".join(sorted({kind for member in members for kind in member.split("|")}))
