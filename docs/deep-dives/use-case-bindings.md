# Exposer Des Cas D'usage Et Des Features

`arclith-cli expose-usecase` prépare un contrat de transport, un mapper et un
enregistrement typé à partir d'un port inbound existant. FastAPI, FastMCP,
LangGraph et RabbitMQ exécutent ainsi le même `execute`, sans enveloppe JSON
intermédiaire pour les appels locaux.

`arclith-cli expose-feature` est le niveau supérieur pour prévalider puis
projeter en lot un blueprint applicatif complet. Il réutilise le même pipeline
de contrats et de bindings, sans déplacer la notion de CRUD dans l'adapter.

```bash
arclith-cli init todo-service
cd todo-service
arclith-cli add-entity Todo
arclith-cli add-usecase CreateTodo --entity Todo
arclith-cli add-adapter --capability repository --adapter memory --yes
arclith-cli add-adapter --capability api --adapter fastapi --yes
arclith-cli expose-usecase create-todo --via fastapi --feature todos \
  --path /v1/todos --method POST --status-code 201 --dry-run
arclith-cli expose-usecase create-todo --via fastapi --feature todos \
  --path /v1/todos --method POST --status-code 201
arclith-cli add-adapter --capability mcp --adapter fastmcp --yes
arclith-cli expose-usecase create-todo --via fastmcp --feature todos
arclith-cli add-adapter --capability agent --adapter langgraph --yes
arclith-cli expose-usecase create-todo --via langgraph --feature todos
arclith-cli add-adapter --capability command-bus --adapter rabbitmq --yes
arclith-cli expose-usecase create-todo --via rabbitmq --feature todos \
  --command-type todo.create.v1
```

Pour une feature CRUD déclarée :

```bash
arclith-cli add-entity Todo --profile crud
arclith-cli add-adapter --capability api --adapter fastapi --yes
arclith-cli expose-feature todo --via fastapi --path /v1/todos
```

Les cinq routes sont prévalidées contre un unique manifeste de bindings avant
toute écriture. Les use cases générés autour d'un `BaseService[Entity]` sont
composés depuis le container de la feature ; `expose-usecase` les refuse seuls,
car reconstruire cinq services indépendants casserait le partage du repository.

Chaque adapter dispose de son arborescence fermée dès son installation, dont
`contracts/`. Une exposition ajoute uniquement la feature et les fichiers nommés
de l'opération. Le contrat d'entrée est une copie du modèle Pydantic applicatif
au moment de la génération. Son mapper valide ensuite la Command ou Query attendue
par le port. Le résultat est projeté dans un DTO de réponse propre au transport :
un modèle de domaine n'est jamais publié directement.

## Composition explicite et typée

L'agrégateur `adapters/inbound/fastapi/bindings_generated.py` compose chaque
router de feature exactement une fois et reçoit les ports depuis
`ApplicationUseCases` :

```python
def register(target: APIRouter, use_cases: ApplicationUseCases) -> None:
    todos_router = build_todos_router()
    register_create_todo(todos_router, use_cases.create_todo)
    target.include_router(todos_router)
```

Le CLI régénère en parallèle `infrastructure/use_cases_generated.py` :

```python
def build_use_cases(arclith: Arclith) -> ApplicationUseCases:
    return ApplicationUseCases(
        create_todo=CreateTodoUseCase(arclith.repository(Todo)),
    )
```

Cette composition automatique est limitée aux cas sûrs générés par la CLI : un
use case sans dépendance, avec une unique dépendance `Repository[Entity]`, ou
les ports `BaseService[Entity]` réunis par le container déclaré d'une feature.
Une composition plus riche reste un bootstrap développeur explicite. Les autres
transports reçoivent le même port applicatif. Les lectures
`Query` utilisent GET par défaut dans FastAPI. Les commandes utilisent POST.
Les opérations FastMCP sont des tools ; resources et prompts restent des
primitives MCP distinctes dans les dossiers déjà créés.

Pour LangGraph, composer le `BindingState` généré dans l'état du graphe avant
d'enregistrer le node. Ses clés sont préfixées par le use case pour éviter les
collisions. Le registre ajoute le node ; `graph.py` définit explicitement ses
edges et sa politique de reprise. La sortie reste typée. Une query ne peut pas
être exposée sur le bus RabbitMQ sans contrat RPC explicite.

## Propriété, collisions et recettes

- Les contrats, routes, tools et nodes sont des fichiers développeur créés une fois.
- `bindings_generated.py`, `infrastructure/use_cases_generated.py` et
  `.arclith/bindings/<transport>.json` sont détenus par le CLI.
- Une deuxième exposition ajoute un import et un paramètre typé à l'agrégateur.
- Rejouer une exposition identique préserve les modifications manuelles.
- Un même nom public, type de commande ou couple méthode/chemin ne peut appartenir à deux bindings.
- `--dry-run` affiche les créations, mises à jour et fichiers préservés sans écrire de recette.
- La recette enregistre `expose-usecase` ou `expose-feature` et permet leur replay.
- Un test de contrat généré détecte la dérive du modèle applicatif depuis sa copie initiale.

Le scan est AST et n'exécute aucun module projet. Il prend en charge un port
`execute(self, request: CommandOrQuery) -> Result`, synchrone ou asynchrone,
avec un modèle Pydantic local héritant directement de `BaseModel`. Un modèle
hérité, générique, décoré ou comportant des méthodes/validateurs nécessite un
mapper explicite ; le mode automatique refuse ces cas avant toute écriture. Les imports
relatifs, annotations différées et constantes littérales de module sont pris en
charge. Les dépendances locales non résolues ne sont pas copiées silencieusement.
Les paramètres HTTP GET/DELETE doivent être scalaires ou des listes de scalaires ;
les objets imbriqués nécessitent une route explicite. Un paramètre de chemin
FastAPI peut cibler un champ scalaire de la Command ou Query : il est retiré du
DTO body/query et réinjecté par le mapper pur avant l'appel du port.

Les use cases synchrones conservent une fonction de transport synchrone pour
permettre l'exécution hors de la boucle événementielle par le framework. Le
handler RabbitMQ utilise `asyncio.to_thread` pour ce cas. Avant l'application du
plan, le CLI revalide les chemins et le contenu des fichiers existants : une
modification concurrente annule l'écriture, sans écraser le travail développeur.

Le runtime RabbitMQ conserve les enveloppes, ACK, retry et DLX. Le binding valide
le payload puis appelle le port typé ; il ne transmet pas les headers du broker
au métier. Les tests du CLI exécutent les bindings HTTP, MCP, RabbitMQ et un graphe
LangGraph avec interruption/reprise contre le même contrat applicatif.

## Contrat FastAPI explicite

Pour une identité vérifiée côté serveur, une réponse imbriquée ou une
collection typée, fournir un module applicatif de transport avec
`--contract-module`. Le CLI vérifie ses exports par analyse AST, puis génère
une route qui appelle le mapper, le port et le présentateur. La recette
enregistre uniquement les références et les métadonnées de composition.

Exemple de commande dans le port `reserve.py` :

```python
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel


class Actor(BaseModel):
    subject: str


class ReserveCommand(BaseModel):
    org_id: UUID
    item_id: UUID
    quantity: int
    actor: Actor


class Reservation(BaseModel):
    identifier: UUID


class ReserveResult(BaseModel):
    reservation: Reservation


class ReservePort(Protocol):
    async def execute(self, command: ReserveCommand) -> tuple[ReserveResult, ...]: ...
```

Dans `src/inventory/adapters/inbound/fastapi/contracts/reserve_http.py` :

```python
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from inventory.domain.ports.inbound.reserve import Actor, ReserveCommand, ReserveResult
from inventory.adapters.inbound.fastapi.auth import get_verified_actor as get_context

# Types des paramètres publics, vérifiés par le CLI avec ceux du port.
type PathParam_org_id = UUID
type PathParam_item_id = UUID
Context = Actor


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quantity: int


class ReservationResponse(BaseModel):
    id: UUID


class ReserveResponse(BaseModel):
    reservation: ReservationResponse


type Response = tuple[ReserveResponse, ...]


def to_application(
    payload: Request, *, org_id: UUID, item_id: UUID, actor: Actor
) -> ReserveCommand:
    return ReserveCommand(
        org_id=org_id, item_id=item_id, quantity=payload.quantity, actor=actor
    )


def present_result(result: tuple[ReserveResult, ...]) -> Response:
    return tuple(
        ReserveResponse(reservation=ReservationResponse(id=entry.reservation.identifier))
        for entry in result
    )
```

Le projet définit `get_verified_actor` comme une dépendance FastAPI qui valide
l'identité (par exemple à l'aide de [l'authentification Arclith](../auth.md)).
Elle renvoie un `Actor` construit depuis l'identité authentifiée et lève une
erreur HTTP si l'accès est refusé. Le type `Context` est le type de ce retour.
Lors de l'enregistrement de la route, une dépendance qui déclare un body ou
un paramètre client portant le nom du champ de contexte est refusée.
Le CLI n'exécute pas la dépendance et sa mise en œuvre reste dans le projet.

```bash
arclith-cli expose-usecase reserve --via fastapi --feature reservations \
  --method POST --status-code 201 --path '/v1/orgs/{org_id}/items/{item_id}/reservations' \
  --contract-module inventory.adapters.inbound.fastapi.contracts.reserve_http \
  --context-field actor
```

- `Request` est un DTO Pydantic dédié aux champs clients (body pour POST, PUT
  et PATCH, query pour GET et DELETE). Il doit déclarer `extra="forbid"`.
- Chaque paramètre du chemin correspond à un champ scalaire du port. Le module
  exporte son type `PathParam_<champ>`. Les champs hérités des modèles du
  projet sont résolus par AST, avec les imports et la priorité de la
  sous-classe. Les valeurs d'un `Literal` de chemin font partie du contrat
  public ; seules les chaînes non vides utilisables dans un segment d'URL
  sont acceptées. La recette vérifie leur égalité indépendamment de leur ordre.
- `--context-field actor` réserve ce champ applicatif à `Depends(get_context)`.
  La route injecte le résultat de la dépendance dans le mapper. Le DTO ne
  peut déclarer ce champ ni ses alias ; un champ supplémentaire fourni par le
  client est refusé. OpenAPI décrit le DTO, les chemins et le mécanisme de
  sécurité déclaré par la dépendance. Pour GET et DELETE, une dépendance
  de contexte qui déclare des paramètres ou une clé de sécurité dans la query
  est refusée lors de l'enregistrement de la route. Utiliser une authentification
  par en-tête ou cookie afin que la query reste réservée au DTO strict.
- `to_application(payload, *, ...)` reçoit les chemins et le contexte par
  leurs noms applicatifs. Une erreur de validation du mapper produit une 422
  générique, sans les données de la commande enrichie. Les erreurs internes du
  port et du présentateur suivent le traitement applicatif. `present_result(result)`
  renvoie le type `Response`, qui peut être un DTO ou une collection typée de DTO.
- Le mode explicite fonctionne aussi sans contexte serveur en omettant
  `--context-field`, `Context` et `get_context`.

Le composant et la route se conservent dans Git comme le port et son
implémentation. Une seconde exposition préserve les fichiers existants, et
`--dry-run` valide les choix et collisions avant toute écriture.

## Rejeu FastAPI en CI

Une exposition isolée enregistre dans la recette le manifeste résolu et
`http_contract.version: 1`. Les paramètres de chemin sont décrits par leur
nom et leur type scalaire canonique (par exemple `uuid.UUID`), la référence
éventuelle au composant explicite et le champ de contexte serveur. Les choix
HTTP et la composition sont enregistrés avec eux. Le CLI revalide les types
des chemins lors d'une réexposition d'un port implémenté.

Depuis un checkout du service :

```bash
target="$(mktemp -d)/inventory"
arclith-cli replay arclith.recipe.yaml --dir "$target" --strict

# Vérifier les artefacts dont le CLI assure la reproductibilité.
diff .arclith/bindings/fastapi.json "$target/.arclith/bindings/fastapi.json"
diff src/inventory/adapters/inbound/fastapi/bindings_generated.py \
     "$target/src/inventory/adapters/inbound/fastapi/bindings_generated.py"
diff src/inventory/infrastructure/use_cases_generated.py \
     "$target/src/inventory/infrastructure/use_cases_generated.py"
```

Si le rejeu retrouve un port vierge créé par `add-usecase` alors que le port
d'origine avait été implémenté, il reconstruit les artefacts détenus par le CLI
à partir de la décision enregistrée. Le replay signale alors que les fichiers
applicatifs sont à restaurer depuis le checkout du service avant son exécution.
En mode automatique, restaurer aussi le contrat de transport, la route et les
tests de contrat appartenant au développeur (ou relancer l'exposition sur le
port restauré pour générer les fichiers absents). En mode explicite, la route
standard est reconstruite et le module référencé doit être restauré depuis Git.
Les champs métier, les validateurs, les valeurs par défaut et les secrets
restent dans le code applicatif.

Le test d'acceptation `cli/tests/test_fastapi_binding_replay.py` est exécuté
par le job `CLI E2E Tests` sur chaque PR CLI. Il rejoue directement dans un
dossier vide, compare ces trois artefacts octet par octet et exerce le mapping
HTTP avec un faux port (deux UUID dans le chemin, un entier dans le body,
identité injectée, résultat imbriqué et collection, tentative d'usurpation).

Pour migrer une recette antérieure qui échoue sur un champ de chemin absent,
relancer la même commande `expose-usecase` avec la version courante du CLI
dans le checkout où le port est implémenté. Le manifeste est enrichi et
l'étape de recette correspondante est mise à niveau en place. Relancer ensuite
`replay --strict`. Les recettes simples antérieures restent rejouables et
leurs entrées historiques conservent leur format dans le manifeste, y compris
lorsqu'une autre liaison a déjà été migrée.
