# Capability HTTP Client

`http-client` fournit une primitive HTTP sortante réutilisable pour appeler des
services externes. Le CLI installe son [blueprint complet](../deep-dives/adapter-blueprints.md)
et préserve les fichiers déjà écrits par le projet lors d'une relance.

## Intention

Utiliser cette capability quand un adapter projet doit appeler une API externe :
stockage média, facturation, moteur de recherche, service IA, webhook ou API
partenaire.

Elle ne remplace pas un port métier. Un use case ne doit pas décider qu'un
`404`, un `409` ou un `503` est acceptable en manipulant directement HTTP : son
port outbound porte le vocabulaire du domaine, et son adapter projet traduit la
réponse HTTP vers ce vocabulaire.

Ne pas l'utiliser pour exposer une API FastAPI. Les middlewares HTTP entrants
sont couverts par la capability [HTTP](http.md), distincte de celle-ci.

## Position Hexagonale

```text
use case -> port métier du projet -> adapter outbound du projet
                                        |
                                        v
                              HttpClientPort (Arclith)
                                        |
                                        v
                                  HTTPX / service distant
```

`HttpClientPort` est un contrat technique provider-neutral. L'adapter outbound
du projet lui fournit un chemin relatif et transforme explicitement le résultat
en erreur ou résultat métier. Aucun SDK HTTP ne remonte dans le domaine.

## Quickstart

Suivre le [quickstart HTTP Client](../quickstarts/http-client.md) pour créer un
premier client nommé et vérifier que sa configuration est chargée.

## Formation

Le geste de scaffold est décrit dans le [deep dive CLI](../deep-dives/cli-scaffold.md).
Le blueprint créé place l'adapter projet sous
`adapters/outbound/httpx/`, sans générer de règle métier.

## Contrat

Le contrat public comporte trois éléments :

- `HttpRequest` : méthode, chemin relatif, query, headers et contenu binaire ;
- `HttpResponse` : statut, headers et contenu binaire borné ;
- `HttpClientPort` : `request()` et `aclose()`.

`HttpRequest`, `HttpResponse` et la configuration des clients sont des contrats
Pydantic : les primitives HTTP et les valeurs de configuration sont validées à
la construction, avant que l'adapter HTTPX ne fasse un appel réseau.

Un chemin est relatif à `base_url`. Les URLs absolues, query strings, fragments
et segments `.` ou `..` sont refusés avant I/O. Cela évite de contourner
accidentellement le service configuré ou son préfixe API.

```python
from arclith import Arclith, HttpRequest


async def fetch_document() -> bytes:
    app = Arclith("config")
    client = app.http_client("media_storage")
    try:
        response = await client.request(
            HttpRequest(
                method="GET",
                path="documents/42",
                headers={"X-Correlation-Id": "request-42"},
            )
        )
    finally:
        await client.aclose()

    # Le statut est conservé : l'adapter projet décide ce que signifie un 404.
    if response.status_code == 404:
        raise FileNotFoundError("Le document demandé n'existe pas")
    if not response.is_success:
        raise RuntimeError(f"Le service média a répondu {response.status_code}")
    return response.content
```

`HttpxClient` propose aussi un context manager asynchrone quand le projet
choisit de dépendre de l'implémentation concrète. Pour une application longue
durée, construire le client à l'assemblage et appeler `aclose()` dans le
lifespan d'arrêt afin de libérer le pool de connexions.

Les erreurs techniques ne contiennent ni URL avec credentials, ni headers, ni
payload :

| Erreur | Sens |
|---|---|
| `HttpClientTimeout` | le timeout configuré a expiré |
| `HttpClientUnavailable` | DNS, connexion ou transport indisponible |
| `HttpClientResponseTooLarge` | le body dépasse `max_response_bytes` |
| `HttpClientUnsupportedContentEncoding` | la réponse est compressée, donc refusée avant lecture |
| `HttpClientInvalidRequest` | requête locale invalide avant envoi |

Les réponses `4xx` et `5xx` restent des `HttpResponse`. Cette neutralité évite
de décréter globalement qu'un statut est retryable ou terminal sans connaître
l'opération métier, son idempotence et les garanties du service distant.

## Adapters

| Adapter | Rôle | Dépendance |
|---|---|---|
| `httpx` | HTTP asynchrone, pool de connexions, timeout et body borné | `arclith[http-client]` |

Le registry est injectable : un projet peut enregistrer un adapter propre pour
un transport particulier sans importer ce SDK dans le domaine.

## Configuration

Une capability installe un adaptateur HTTP unique et autant de clients nommés
que nécessaire. Réexécuter la commande avec un autre `client_name` ajoute ou
met à jour uniquement cette entrée.

```bash
arclith-cli add-adapter \
  --capability http-client \
  --adapter httpx \
  --param client_name=media_storage \
  --param base_url=https://media.internal/v1 \
  --param timeout_seconds=15 \
  --param max_response_bytes=10485760 \
  --param follow_redirects=false \
  --yes
```

Le scaffold écrit `config/adapters/outbound/http_client.yaml` :

```yaml
adapter: httpx
clients:
  media_storage:
    base_url: https://media.internal/v1
    timeout_seconds: 15.0
    max_response_bytes: 10485760
    follow_redirects: false
    headers:
      Accept: application/json
  billing:
    base_url: https://billing.internal/api
    timeout_seconds: 5.0
    max_response_bytes: 1048576
    follow_redirects: false
```

`base_url` doit être une URL HTTP(S) sans credentials, query, fragment ni
antislash. En production, préférer HTTPS. Le timeout couvre les phases HTTPX et les
redirections sont désactivées par défaut : les suivre peut changer d'origine ou
masquer une erreur de protocole.

Les headers statiques non sensibles, par exemple `Accept` ou `User-Agent`,
peuvent être configurés par client. Ne passer aucun token au scaffold. Pour un
secret, utiliser la capability [secrets](secrets.md) :

```yaml
# config/secrets.yaml
resolver: env
mappings:
  adapters.http_client.clients.media_storage.headers.Authorization: MEDIA_STORAGE_AUTHORIZATION
```

La variable contient alors la valeur entière du header, par exemple
`Bearer ...`; elle reste hors Git, hors YAML et hors recette CLI.

## Production

- Fixer `max_response_bytes` au besoin réel de l'appel. Ce client lit un body
  entièrement en mémoire, avec une limite vérifiée dès `Content-Length` puis à
  chaque chunk.
- Le client impose `Accept-Encoding: identity` et refuse tout
  `Content-Encoding` différent avant de lire le body. Cela empêche une
  décompression automatique de dépasser la limite mémoire. Un projet qui a
  besoin de réponses compressées doit implémenter un décodage borné dans son
  adapter, avec une limite explicite sur la taille décompressée.
- Configurer `follow_redirects: false` sauf décision explicite et testée ; le
  comportement par défaut rend les redirections visibles à l'adapter projet.
- Définir les retries dans l'adapter projet, uniquement après avoir qualifié
  l'opération comme sûre ou protégée par une clé d'idempotence.
- Traduire explicitement les erreurs techniques vers la taxonomie métier sans
  enregistrer les tokens, headers ou payloads dans les logs.
- Réutiliser un client construit à l'assemblage et le fermer au shutdown afin
  de bénéficier du pool HTTPX sans fuite de sockets.
- Prévoir tests `httpx.MockTransport` pour le mapping 404/409/429/5xx propre au
  service ; un test unitaire ne contacte aucun endpoint réel.

## Validation

```bash
uv run pytest \
  tests/units/domain/ports/test_http_client.py \
  tests/units/adapters/outbound/test_httpx_client.py \
  tests/units/infrastructure/test_http_client_config.py \
  tests/units/infrastructure/test_http_client_factory.py
uv run --directory cli pytest cli/tests/test_http_client_capability.py
uv run --directory cli arclith-cli capabilities --json
make docs
```

Vérifier au minimum : le client voulu est chargé, une réponse `404` est
retournée sans exception générique, un timeout est traduit, le body trop grand
est rejeté, et `aclose()` est appelé au shutdown.

## Troubleshooting

| Symptôme | Diagnostic | Correctif |
|---|---|---|
| `adapters.http_client is required` | aucune configuration scoped n'est chargée | installer l'adapter ou créer `config/adapters/outbound/http_client.yaml` |
| client `not configured` | le nom passé à `app.http_client()` ne correspond pas à `clients` | conserver un nom `snake_case` identique |
| `HttpClientTimeout` | service lent, indisponible ou timeout trop faible | mesurer puis ajuster le timeout ; ne pas activer un retry aveugle |
| `HttpClientResponseTooLarge` | réponse trop volumineuse pour le contrat | réduire la réponse ou fixer une limite justifiée |
| `HttpClientUnsupportedContentEncoding` | réponse compressée | demander une réponse non compressée, ou implémenter un décodage borné dans l'adapter projet |
| erreur de secret au chargement | mapping `Authorization` non résolu | vérifier la variable ou le resolver, sans écrire le token dans le YAML |

## Projet

Dans un service de transcription, `media_storage` peut être un client nommé.
L'adapter `MediaStorageHttpReader` du projet appelle `HttpClientPort`, convertit
un `404` en erreur terminale et un timeout ou un `5xx` en erreur retryable. Le
job, l'outbox et la décision de retry restent ainsi dans l'application ; la
capability ne fait que transporter l'appel externe de manière bornée et typée.
