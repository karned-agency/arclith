"""Typed persisted contracts for application-blueprint recipe steps."""

from __future__ import annotations

from typing import Annotated, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from arclith_cli.feature_names import NormalizedFeatureName
from arclith_cli.state_machine_migration import StateMachineMigrationKind

_SHA256_DIGEST_PATTERN = r"^sha256:[0-9a-f]{64}$"


NonBlankString: TypeAlias = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
]
Sha256Digest: TypeAlias = Annotated[str, Field(pattern=_SHA256_DIGEST_PATTERN)]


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
