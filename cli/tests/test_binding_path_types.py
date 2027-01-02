"""Public path type metadata is canonical, exact and inert."""

import ast

import pytest

from arclith_cli.binding_annotations import BindingAnnotationReferences
from arclith_cli.binding_path_types import valid_saved_path_type


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [
        ("Literal['open', 'closed']", "Literal['closed','open']"),
        ("Literal['a|b'] | str", "Literal['a|b']|str"),
        ("Union[Literal['x'], UUID, None]", "Literal['x']|None|uuid.UUID"),
        ("Literal['1', '2']", "Literal['1','2']"),
        ("Annotated[Literal['x,y', 'a|b'], 'metadata']", "Literal['a|b','x,y']"),
        ("Optional[UUID]", "None|uuid.UUID"),
        ("Literal['a', 'a']", "Literal['a']"),
    ],
)
def test_canonical_path_type(annotation, expected):
    tree = ast.parse(
        "from typing import Annotated, Literal, Optional, Union\nfrom uuid import UUID"
    )
    references = BindingAnnotationReferences.from_tree(tree)
    value = references.path_type(ast.parse(annotation, mode="eval").body)
    assert value == expected
    assert valid_saved_path_type(value)


@pytest.mark.parametrize(
    "value",
    [
        "Literal[str]",
        "Literal[__import__('os').system('bad')]",
        "Literal[1e309]",
        "Literal[None]",
        "Literal[1,2]",
        "Literal[True]",
        "Literal[1.5]",
        "Literal['']",
        "Literal['a/b']",
        "Literal['..']",
        "Literal[[]]",
        "Literal['open', 'closed']",  # non-canonical order/spacing
        "uuid.UUID|None",  # non-canonical order
        "None",
        "int|None|None",
        "str; print('bad')",
    ],
)
def test_saved_path_types_reject_invalid_or_noncanonical_metadata(value):
    assert not valid_saved_path_type(value)


@pytest.mark.parametrize(
    "annotation",
    [
        "Literal[1, 2]",
        "Literal[True]",
        "Literal[1.5]",
        "Literal['']",
        "Literal['a/b']",
        "Literal['..']",
    ],
)
def test_non_segment_literal_is_not_path_compatible(annotation):
    tree = ast.parse("from typing import Literal")
    references = BindingAnnotationReferences.from_tree(tree)
    assert references.path_type(ast.parse(annotation, mode="eval").body) is None
