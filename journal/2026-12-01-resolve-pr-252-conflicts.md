# Résolution Des Conflits De La PR 252

## Contexte

La PR #252 empêche l'export de logs OpenTelemetry après la fermeture du runtime
et retire les query strings et fragments des access logs Uvicorn. Depuis sa
création, `main` a extrait le bridge Uvicorn dans
`arclith.infrastructure.uvicorn_logging` et enrichi les logs avec leur
composant, ce qui a créé deux conflits textuels.

## Décision

- conserver le module, la configuration et le helper d'installation Uvicorn de
  `main` ;
- conserver la métadonnée `component` ajoutée par `main` ;
- appliquer la sanitization de la cible HTTP avant formatage sur une copie du
  `LogRecord`, afin de préserver le record original ;
- désactiver l'adapter d'export OTLP dès que le runtime est fermé, tout en
  laissant le logger local produire les derniers messages de cycle de vie.

## Validation Prévue

- tests unitaires ciblés du bridge Uvicorn et du runtime OpenTelemetry ;
- `make precommit` ;
- `make coverage` avec une couverture globale d'au moins 90 % ;
- build strict de la documentation et vérification de l'absence de marqueurs de
  conflit.

## Validation Locale

- 76 tests ciblés Uvicorn, logger et OpenTelemetry passent ;
- `make precommit` passe : Ruff, mypy sur 257 fichiers et Bandit sans issue ;
- le contrôle de complexité passe ;
- `make coverage` passe avec 2 875 tests réussis, 5 ignorés et 92,36 % de
  couverture ;
- `make docs` passe en mode strict ;
- `git diff --check` passe et aucun marqueur de conflit ne subsiste.
