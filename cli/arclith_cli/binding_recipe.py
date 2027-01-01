"""Upgrade legacy exposure steps after validating their live FastAPI binding."""

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from arclith_cli import __version__
from arclith_cli.binding_contract import public_identifier
from arclith_cli.recipe import redact_recipe_args
from arclith_cli.recipe_models import (
    RECIPE_FILENAME,
    RecipeStep,
    load_recipe,
    save_recipe,
)


def upgrade_legacy_binding_steps(project_dir: Path, args: dict) -> bool:
    """Replace matching old decisions in place, before replay would reach them."""
    if args.get("via") != "fastapi" or "saved_entry" not in args:
        return False
    path = project_dir / RECIPE_FILENAME
    if not path.is_file():
        return False
    recipe = load_recipe(path)
    steps = tuple(_upgrade_step(step, args) for step in recipe.steps)
    if steps == recipe.steps:
        return False
    save_recipe(
        replace(recipe, updated_at=datetime.now(timezone.utc).isoformat(), steps=steps),
        path,
    )
    return True


def _upgrade_step(step: RecipeStep, args: dict) -> RecipeStep:
    old = step.args
    if (
        step.command != "expose-usecase"
        or old.get("via") != args["via"]
        or "saved_entry" in old
        or not isinstance(old.get("usecase"), str)
        or public_identifier(old["usecase"]) != args["saved_entry"]["usecase"]
        or not _compatible_options(old, args)
    ):
        return step
    safe_args, secrets = redact_recipe_args(args)
    return replace(step, args=safe_args, secrets=secrets, cli_version=__version__)


def _compatible_options(old: dict, new: dict) -> bool:
    """Old optional defaults have already been resolved against the live manifest."""
    if new.get("contract_module") is not None:
        return False
    feature = old.get("feature")
    if feature is not None and (
        not isinstance(feature, str) or public_identifier(feature) != new["feature"]
    ):
        return False
    method = old.get("method")
    if method is not None and (
        not isinstance(method, str) or method.upper() != new["method"]
    ):
        return False
    return all(
        old.get(key) is None or old[key] == new[key]
        for key in ("public_name", "http_path", "status_code", "command_type")
    )
