"""Normalization rules for public application feature names."""

from __future__ import annotations

import keyword
from typing import Annotated, TypeAlias

from pydantic import AfterValidator


def normalize_public_feature_name(raw: str) -> str:
    """Normalize a feature name and reject non-public Python identifiers."""

    feature = raw.strip().lower().replace("-", "_")
    if not feature.isidentifier() or feature.startswith("_") or keyword.iskeyword(feature):
        raise ValueError(f"Invalid public feature name: {raw!r}")
    return feature


NormalizedFeatureName: TypeAlias = Annotated[
    str,
    AfterValidator(normalize_public_feature_name),
]
