"""Typed persisted contracts for application-blueprint recipe steps."""

from __future__ import annotations

import re
from typing import Annotated, Literal, TypeAlias

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from arclith_cli.feature_names import NormalizedFeatureName
from arclith_cli.state_machine_migration import StateMachineMigrationKind

_SHA256_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


def _require_non_blank_string(value: str) -> str:
    """Reject strings which only contain whitespace."""

    if not value.strip():
        raise ValueError("must not be blank")
    return value


NonBlankString: TypeAlias = Annotated[
    str,
    Field(min_length=1),
    AfterValidator(_require_non_blank_string),
]
Sha256Digest: TypeAlias = Annotated[str, Field(pattern=_SHA256_DIGEST)]


class MigrateBlueprintRecipeArgs(BaseModel):
    """Arguments recorded for one additive state-machine migration."""

    model_config = ConfigDict(extra="forbid", strict=True)

    blueprint: Literal["state-machine"]
    entity: NonBlankString
    feature: NormalizedFeatureName
    migration: StateMachineMigrationKind
    from_parameters_digest: Sha256Digest
    operations: list[str]
    blueprint_version: int
    template_digest: Sha256Digest
    parameters: dict[str, object]
    parameters_digest: Sha256Digest
