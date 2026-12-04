from __future__ import annotations

from arclith_cli.capability_models import (
    AdapterSpec,
    CapabilitySpec,
    FileTemplateSpec,
    ParameterSpec,
)

HTTP_CLIENT_CAPABILITY = CapabilitySpec(
    name="http-client",
    layer="outbound",
    description=(
        "Client HTTP sortant HTTPX, multi-clients nommés, réponses bornées "
        "et erreurs techniques explicites."
    ),
    activation_config_key=None,
    adapters=(
        AdapterSpec(
            name="httpx",
            capability="http-client",
            layer="outbound",
            description=(
                "Client HTTP asynchrone réutilisable ; les statuts, retries et "
                "règles métier restent dans l'adapter du projet."
            ),
            merge_config_templates=(
                FileTemplateSpec(
                    path="config/adapters/outbound/http_client.yaml",
                    template="""\
adapter: httpx
clients:
  "{client_name}":
    base_url: "{base_url}"
    timeout_seconds: {timeout_seconds}
    max_response_bytes: {max_response_bytes}
    follow_redirects: {follow_redirects}
""",
                ),
            ),
            parameters=(
                ParameterSpec(
                    name="client_name",
                    kind="string",
                    prompt="Nom du client HTTP (snake_case)",
                    required=True,
                ),
                ParameterSpec(
                    name="base_url",
                    kind="string",
                    prompt="URL de base du service externe",
                    required=True,
                ),
                ParameterSpec(
                    name="timeout_seconds",
                    kind="string",
                    prompt="Timeout HTTP en secondes",
                    default="30.0",
                ),
                ParameterSpec(
                    name="max_response_bytes",
                    kind="string",
                    prompt="Taille maximale de réponse HTTP en octets",
                    default="10485760",
                ),
                ParameterSpec(
                    name="follow_redirects",
                    kind="boolean",
                    prompt="Suivre les redirections HTTP",
                    default=False,
                ),
            ),
            dependency_extra="http-client",
            entity_scoped=False,
        ),
    ),
)
