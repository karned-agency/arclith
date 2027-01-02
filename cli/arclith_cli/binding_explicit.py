"""Render FastAPI wiring around a developer-owned explicit transport contract."""

from textwrap import dedent, indent

from arclith_cli.binding_rendering import BindingOptions
from arclith_cli.http_paths import http_path_parameters


def render_explicit_binding(entry: dict) -> str:
    """Compose readable imports, validators and registration for one explicit route."""
    options = BindingOptions(**entry["options"])
    metadata = entry["http_contract"]
    names = http_path_parameters(options.http_path)
    context = metadata["context_field"]
    query = options.method in {"GET", "DELETE"}
    sections = [
        _render_imports(entry, names, context, query),
        _render_request_validation(names, context),
    ]
    if context is not None:
        sections.append(_render_context_validation(options, context, query))
    sections.append(_render_registration(entry, options, names, context, query))
    return "\n\n\n".join(sections) + "\n"


def _render_imports(
    entry: dict,
    names: tuple[str, ...],
    context: str | None,
    query: bool,
) -> str:
    fastapi_imports = ["APIRouter"]
    component_imports = [
        "    Request as _Request,",
        "    Response as _Response,",
        "    to_application as _to_application,",
        "    present_result as _present_result,",
        *(f"    PathParam_{name} as _PathParam_{name}," for name in names),
    ]
    if query:
        fastapi_imports.append("Query as _Query")
    if context is not None:
        fastapi_imports.append("Depends as _Depends")
        component_imports.extend(
            ("    Context as _Context,", "    get_context as _get_context,")
        )
    lines = [
        '"""Developer-owned FastAPI binding around an explicit transport contract."""',
        "",
    ]
    if query or context is not None:
        lines.append("from typing import Annotated as _Annotated")
    lines.append(f"from fastapi import {', '.join(fastapi_imports)}")
    if context is not None:
        lines.extend(
            [
                "from fastapi import Request as _HTTPRequest, HTTPException as _HTTPException",
                "from fastapi.dependencies.utils import (",
                "    get_dependant as _get_dependant,",
                "    get_flat_dependant as _flatten_dependency,",
                "    get_flat_params as _dependency_parameters,",
                ")",
            ]
        )
    if query and context is not None:
        lines.append(
            "from fastapi.openapi.models import APIKey as _APIKey, APIKeyIn as _APIKeyIn"
        )
    lines.extend(
        [
            "from fastapi.exceptions import RequestValidationError as _RequestValidationError",
            "from pydantic import AliasChoices, AliasPath, ValidationError as _ValidationError",
            f"from {entry['port_module']} import {entry['port']} as _Port",
            f"from {entry['http_contract']['component']} import (",
            *component_imports,
            ")",
        ]
    )
    return "\n".join(lines)


def _render_request_validation(names: tuple[str, ...], context: str | None) -> str:
    reserved = (*names, context) if context is not None else names
    return dedent(f"""
        def _alias_names(alias: str | AliasChoices | AliasPath | None) -> set[str | int]:
            if isinstance(alias, str):
                return {{alias}}
            if isinstance(alias, AliasChoices):
                return {{parts[0] for parts in alias.convert_to_aliases()}}
            if isinstance(alias, AliasPath):
                return {{alias.path[0]}}
            return set()


        def _validate_request() -> None:
            if _Request.model_config.get("extra") != "forbid":
                raise ValueError("Explicit transport Request must forbid extra fields")
            reserved = {reserved!r}
            for name, field in _Request.model_fields.items():
                aliases = _alias_names(field.validation_alias)
                if name in reserved or aliases.intersection(reserved):
                    raise ValueError(f"Explicit Request contains a path or context field: {{name}}")
    """).strip()


def _render_context_validation(
    options: BindingOptions,
    context: str,
    query: bool,
) -> str:
    lines = dedent(f"""
        def _validate_context() -> None:
            dependency = _get_dependant(path={options.http_path!r}, call=_get_context)
            flat_dependency = _flatten_dependency(dependency)
            parameters = _dependency_parameters(dependency)
            accepts_context = any({context!r} in (field.name, field.alias) for field in parameters)
            if flat_dependency.body_params or accepts_context:
                raise ValueError("Server context dependency cannot declare a body or client context field")
    """).strip()
    if not query:
        return lines
    helper = dedent("""
        def _is_query_security(call: object) -> bool:
            model = getattr(call, "model", None)
            return isinstance(model, _APIKey) and model.in_ == _APIKeyIn.query
    """).strip()
    guard = dedent("""
        query_security = any(
            _is_query_security(item.call)
            for item in (flat_dependency, *flat_dependency.dependencies)
        )
        if flat_dependency.query_params or query_security:
            raise ValueError(
                "GET/DELETE explicit context cannot consume query parameters; "
                "use header or cookie authentication"
            )
    """).strip()
    validation = "\n".join((lines, indent(guard, "    ")))
    return "\n\n\n".join((helper, validation))


def _render_registration(
    entry: dict,
    options: BindingOptions,
    names: tuple[str, ...],
    context: str | None,
    query: bool,
) -> str:
    lines = [
        "def register(router: APIRouter, use_case: _Port) -> None:",
        "    _validate_request()",
    ]
    if context is not None:
        lines.append("    _validate_context()")
    lines.append("")
    handler = _render_handler(
        names, context, query, entry["http_contract"]["asynchronous"]
    )
    lines.extend([indent(handler, "    "), ""])
    responses = {422: {"description": "Invalid request"}}
    if context is not None:
        responses.update(
            {
                401: {"description": "Authentication required"},
                403: {"description": "Access denied"},
            }
        )
    lines.extend(
        [
            "    router.add_api_route(",
            f"        {options.http_path.removeprefix('/v1')!r},",
            "        _endpoint,",
            f"        methods=[{options.method!r}],",
            "        response_model=_Response,",
            f"        status_code={options.status_code},",
            f"        name={entry['usecase']!r},",
            f"        operation_id={options.public_name!r},",
            f"        responses={responses!r},",
            "    )",
        ]
    )
    return "\n".join(lines)


def _render_handler(
    names: tuple[str, ...],
    context: str | None,
    query: bool,
    asynchronous: bool,
) -> str:
    payload = "_Annotated[_Request, _Query()]" if query else "_Request"
    signature = [f"{name}: _PathParam_{name}" for name in names]
    signature.append(f"_payload: {payload}")
    arguments = ["_payload", *(f"{name}={name}" for name in names)]
    if context is not None:
        signature.extend(
            [
                "_context: _Annotated[_Context, _Depends(_get_context)]",
                "_http_request: _HTTPRequest",
            ]
        )
        arguments.append(f"{context}=_context")
    definition = "async def" if asynchronous else "def"
    await_call = "await " if asynchronous else ""
    lines = [f"{definition} _endpoint({', '.join(signature)}) -> _Response:"]
    if context is not None:
        lines.extend(
            [
                f"    if {context!r} in _http_request.query_params:",
                '        raise _HTTPException(status_code=422, detail="Server context cannot be supplied by the client")',
            ]
        )
    lines.extend(
        [
            "    try:",
            f"        _command = _to_application({', '.join(arguments)})",
            "    except _ValidationError:",
            "        raise _RequestValidationError([",
            '            {"loc": ("request",), "msg": "Invalid request", "type": "value_error"},',
            "        ]) from None",
            f"    _result = {await_call}use_case.execute(_command)",
            "    return _present_result(_result)",
        ]
    )
    return "\n".join(lines)
