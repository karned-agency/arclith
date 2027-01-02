"""Replay helpers for adapter and public-binding recipe steps."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rich.console import Console

from arclith_cli.recipe_models import RecipeError, RecipeStep


def execute_adapter_step(
    step: RecipeStep,
    target_dir: Path,
    args: dict[str, Any],
) -> None:
    """Replay a validated adapter step without recording it again."""
    from arclith_cli.add_adapter import add_adapter_cmd

    raw_params = args.get("params") or {}
    if not isinstance(raw_params, dict):
        raise RecipeError(f"Step {step.id} add-adapter params must be a mapping.")
    raw_entities = args.get("entities") or []
    if not isinstance(raw_entities, list):
        raise RecipeError(f"Step {step.id} add-adapter entities must be a list.")
    add_adapter_cmd(
        project_dir=target_dir,
        capability_name=str(args.get("capability", "repository")),
        adapter=str(args["adapter"]),
        entity_names=[str(item) for item in raw_entities] or None,
        activate=bool(args.get("activate", True)),
        adapter_params=dict(raw_params),
        yes=True,
    )


def execute_binding_step(
    command: str,
    target_dir: Path,
    args: dict[str, Any],
) -> None:
    """Replay one isolated use-case or feature-level binding decision."""
    if command == "expose-usecase":
        from arclith_cli.usecase_binding import apply_binding, plan_binding

        try:
            plan = plan_binding(
                target_dir,
                **args,
                preserve_legacy_format=(
                    args.get("via") == "fastapi"
                    and "saved_entry" not in args
                    and args.get("contract_module") is None
                ),
            )
            apply_binding(plan)
            if plan.requires_developer_files:
                Console().print(
                    f"[yellow]Binding {plan.entry['usecase']}: CLI wiring restored. "
                    "Restore developer-owned application and transport contracts "
                    "from version control before running the service.[/yellow]"
                )
        except (ValueError, SyntaxError, TypeError) as exc:
            raise RecipeError(
                f"Cannot replay binding {args.get('usecase')}: {exc}. "
                "Restore the implemented port and expose it again with the current CLI "
                "to upgrade the legacy recipe before replaying (see FastAPI binding recipes in the documentation)."
            ) from exc
        return
    from arclith_cli.feature_projection import add_feature_projection_cmd

    add_feature_projection_cmd(
        target_dir,
        feature_name=str(args["feature"]),
        via=str(args["via"]),
        http_path=str(args["http_path"]),
        dry_run=False,
    )
