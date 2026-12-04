# Quickstart HTTP Client

Créer un client HTTP sortant nommé, charger sa configuration et vérifier le
bootstrap sans appeler un service réel.

## Prérequis

- Python 3.13 ;
- `uv` ;
- un projet Arclith existant.

## Ajouter Le Client

```bash
uvx --from arclith-cli arclith-cli add-adapter \
  --capability http-client \
  --adapter httpx \
  --param client_name=catalog \
  --param base_url=https://catalog.example/v1 \
  --yes
```

La commande ajoute l'extra `arclith[http-client]`, crée le blueprint
`adapters/outbound/httpx/` et écrit un premier client dans
`config/adapters/outbound/http_client.yaml`.

Ajouter un second endpoint ne crée pas un second adapter : relancer la même
commande avec un autre nom, par exemple `--param client_name=billing`. Les deux
clients restent dans le même fichier et sont sélectionnés explicitement au
moment de l'assemblage.

## Valider Le Bootstrap

```bash
uv run python - <<'PY'
import asyncio

from arclith import Arclith


async def main() -> None:
    app = Arclith("config")
    client = app.http_client("catalog")
    try:
        assert app.config.adapters.http_client is not None
        assert client is not None
        print("http client config: OK")
    finally:
        await client.aclose()


asyncio.run(main())
PY
```

Cette validation ne contacte pas `catalog.example`. Elle prouve que le fichier
scoped est lu, que `catalog` existe, que l'extra est installé et que le cycle de
vie asynchrone est respecté.

## Résultat

Le projet peut maintenant injecter le client dans un adapter métier :

```python
from arclith import HttpClientPort, HttpRequest


class CatalogReader:
    def __init__(self, client: HttpClientPort) -> None:
        self._client = client

    async def fetch(self, product_id: str) -> bytes:
        response = await self._client.request(
            HttpRequest(method="GET", path=f"products/{product_id}")
        )
        if response.status_code == 404:
            raise LookupError(product_id)
        if not response.is_success:
            raise RuntimeError(f"catalog status={response.status_code}")
        return response.content
```

Le use case dépend ensuite du port `CatalogReader` propre au domaine ; il ne
dépend pas de HTTP, HTTPX ni de statuts numériques.

## Suite

Lire la [capability HTTP Client](../capabilities/http-client.md) pour les
limites de taille, secrets, timeouts, retries et la stratégie de production.
