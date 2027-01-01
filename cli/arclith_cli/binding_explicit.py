"""Render FastAPI wiring around a developer-owned explicit transport contract."""

from arclith_cli.binding_rendering import BindingOptions
from arclith_cli.http_paths import http_path_parameters


def render_explicit_binding(entry: dict) -> str:
    """The CLI owns the wiring decisions; application conversions stay in the component."""
    options = BindingOptions(**entry["options"])
    metadata = entry["http_contract"]
    names = http_path_parameters(options.http_path)
    context = metadata["context_field"]
    query = options.method in {"GET", "DELETE"}
    imports = [
        "    Request as _Request,",
        "    Response as _Response,",
        "    to_application as _to_application,",
        "    present_result as _present_result,",
        *(f"    PathParam_{name} as _PathParam_{name}," for name in names),
    ]
    signature = [f"{name}: _PathParam_{name}" for name in names]
    payload = "_Annotated[_Request, _Query()]" if query else "_Request"
    signature.append(f"_payload: {payload}")
    arguments = [f"{name}={name}" for name in names]
    if context is not None:
        imports.extend(("    Context as _Context,", "    get_context as _get_context,"))
        signature.append("_context: _Annotated[_Context, _Depends(_get_context)]")
        signature.append("_http_request: _HTTPRequest")
        arguments.append(f"{context}=_context")
    disallowed = (*names, *((context,) if context else ()))
    responses = {422: {"description": "Invalid request"}}
    if context is not None:
        responses.update(
            {
                401: {"description": "Authentication required"},
                403: {"description": "Access denied"},
            }
        )
    call = ", ".join(["_payload", *arguments])
    definition = "async def" if metadata["asynchronous"] else "def"
    await_call = "await " if metadata["asynchronous"] else ""
    fastapi_imports = ["APIRouter"]
    if query:
        fastapi_imports.append("Query as _Query")
    if context is not None:
        fastapi_imports.append("Depends as _Depends")
    return "\n".join(
        [
            '"""Developer-owned FastAPI binding around an explicit transport contract."""',
            "",
            *(
                ["from typing import Annotated as _Annotated"]
                if query or context
                else []
            ),
            f"from fastapi import {', '.join(fastapi_imports)}",
            *(
                [
                    "from fastapi import Request as _HTTPRequest, HTTPException as _HTTPException",
                    "from fastapi.dependencies.utils import (",
                    "    get_dependant as _get_dependant,",
                    "    get_flat_dependant as _flatten_dependency,",
                    "    get_flat_params as _dependency_parameters,",
                    ")",
                ]
                if context is not None
                else []
            ),
            "from fastapi.exceptions import RequestValidationError as _RequestValidationError",
            "from pydantic import AliasChoices, AliasPath, ValidationError as _ValidationError",
            f"from {entry['port_module']} import {entry['port']} as _Port",
            f"from {metadata['component']} import (",
            *imports,
            ")",
            "",
            "",
            "def register(router: APIRouter, use_case: _Port) -> None:",
            '    if _Request.model_config.get("extra") != "forbid":',
            '        raise ValueError("Explicit transport Request must forbid extra fields")',
            f"    reserved = {disallowed!r}",
            "    for name, field in _Request.model_fields.items():",
            "        alias = field.validation_alias",
            "        aliases: list[list[str | int]] = [[alias]] if isinstance(alias, str) else []",
            "        if isinstance(alias, AliasChoices):",
            "            aliases = alias.convert_to_aliases()",
            "        elif isinstance(alias, AliasPath):",
            "            aliases = [alias.convert_to_aliases()]",
            "        if name in reserved or any(parts[0] in reserved for parts in aliases):",
            '            raise ValueError(f"Explicit Request contains a path or context field: {name}")',
            *(
                [
                    f"    dependency = _get_dependant(path={options.http_path!r}, call=_get_context)",
                    "    if _flatten_dependency(dependency).body_params or any(",
                    f"        {context!r} in (field.name, field.alias)",
                    "        for field in _dependency_parameters(dependency)",
                    "    ):",
                    '        raise ValueError("Server context dependency cannot declare a body or client context field")',
                ]
                if context is not None
                else []
            ),
            "    _port = use_case",
            "",
            f"    {definition} {entry['usecase']}({', '.join(signature)}) -> _Response:",
            *(
                [
                    f"        if {context!r} in _http_request.query_params:",
                    '            raise _HTTPException(status_code=422, detail="Server context cannot be supplied by the client")',
                ]
                if context is not None
                else []
            ),
            "        try:",
            f"            _command = _to_application({call})",
            f"            _result = {await_call}_port.execute(_command)",
            "        except _ValidationError as exc:",
            "            raise _RequestValidationError(exc.errors()) from exc",
            "        return _present_result(_result)",
            "",
            "    router.add_api_route(",
            f"        {options.http_path.removeprefix('/v1')!r},",
            f"        {entry['usecase']},",
            f"        methods=[{options.method!r}],",
            "        response_model=_Response,",
            f"        status_code={options.status_code},",
            f"        operation_id={options.public_name!r},",
            f"        responses={responses!r},",
            "    )",
            "",
        ]
    )
