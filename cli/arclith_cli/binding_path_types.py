"""Canonical path types containing only trusted scalar names and public literals."""

import ast
import math
from collections.abc import Iterable

BUILTIN_SCALAR_TYPES = frozenset({"str", "int", "float", "bool", "bytes"})
IMPORTED_SCALAR_TYPES = {
    "uuid": frozenset({"UUID"}),
    "datetime": frozenset({"date", "datetime", "time", "timedelta"}),
    "decimal": frozenset({"Decimal"}),
}
SCALAR_PATH_TYPES = (
    BUILTIN_SCALAR_TYPES
    | {"None"}
    | {
        f"{module}.{name}"
        for module, names in IMPORTED_SCALAR_TYPES.items()
        for name in names
    }
)


def literal_path_type(arguments: Iterable[ast.expr]) -> str | None:
    """Preserve the exact public values while normalizing their order."""
    values: set[str] = set()
    for argument in arguments:
        value = _literal_value(argument)
        if value is None:
            return None
        values.add(repr(value))
    if not values:
        return None
    return f"Literal[{','.join(sorted(values))}]"


def url_literal_path_type(arguments: Iterable[ast.expr]) -> str | None:
    """FastAPI receives path segments as strings, including Literal values."""
    values = tuple(arguments)
    if not all(_usable_url_segment(_literal_value(argument)) for argument in values):
        return None
    return literal_path_type(values)


def _usable_url_segment(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and "/" not in value
        and value not in {".", ".."}
    )


def _literal_value(argument: ast.expr) -> str | int | float | bool | None:
    try:
        value = ast.literal_eval(argument)
    except (ValueError, SyntaxError, TypeError, RecursionError):
        return None
    if type(value) not in {str, int, float, bool}:
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def union_path_members(
    groups: Iterable[frozenset[str] | None],
) -> frozenset[str] | None:
    members: set[str] = set()
    for group in groups:
        if group is None:
            return None
        members.update(group)
    return frozenset(members)


def render_path_members(members: frozenset[str] | None) -> str | None:
    if not members or members == {"None"}:
        return None
    return "|".join(sorted(members))


def valid_saved_path_type(value: object) -> bool:
    """Validate metadata as a declarative AST, without evaluating any expression."""
    if not isinstance(value, str):
        return False
    try:
        tree = ast.parse(value, mode="eval")
        return render_path_members(_saved_path_members(tree.body)) == value
    except (SyntaxError, ValueError, RecursionError):
        return False


def _saved_path_members(node: ast.expr) -> frozenset[str] | None:
    if isinstance(node, (ast.Name, ast.Attribute, ast.Constant)):
        name = ast.unparse(node)
        return frozenset({name}) if name in SCALAR_PATH_TYPES else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return union_path_members(
            (_saved_path_members(node.left), _saved_path_members(node.right))
        )
    if (
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Name)
        and node.value.id == "Literal"
    ):
        args = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        literal = url_literal_path_type(args)
        return frozenset({literal}) if literal is not None else None
    return None
