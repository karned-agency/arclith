# Durcissement Des Migrations State-Machine

## Contexte

La migration additive d'une state-machine publie plusieurs fichiers et doit
compenser l'ensemble si une écriture ultérieure échoue. La première
implémentation vérifiait les octets avant `os.replace()` ou `unlink()`, mais une
sauvegarde concurrente pouvait encore intervenir entre cette vérification et la
mutation. Le replay validait aussi le digest source seulement au moment
d'exécuter la migration, après de possibles étapes de création.

## Décision

- détacher atomiquement chaque cible remplacée ou supprimée dans une
  quarantaine privée avant d'en valider l'identité et le contenu ;
- publier les remplacements par lien sans écrasement afin de préserver une
  cible recréée en concurrence ;
- conserver ou restaurer tout contenu dont la compensation ne peut pas prouver
  la propriété ;
- refuser dès la planification les ancêtres symlinkés, les fichiers préservés
  absents et les modules d'entité incohérents avec le projet ;
- valider la chaîne des digests source et cible sur toute la sélection de
  replay avant la première écriture, ou depuis le manifeste installé pour une
  migration rejouée seule.

## Contrats Préservés

- seules les transitions ajoutées entre des états existants sont automatisées ;
- les fichiers métier personnalisés restent préservés ;
- le dry-run, le manifeste V2 et le format de recette restent compatibles ;
- une compensation incertaine échoue explicitement en indiquant les chemins à
  inspecter, sans supprimer une sauvegarde concurrente.

## Suivi De Revue

- le nom d'entité enregistré est désormais validé et normalisé avec
  `StringConstraints(strip_whitespace=True, min_length=1)` de Pydantic ;
- le validateur local équivalent a été supprimé, sans introduire de module
  générique `types.py` ou `constants.py` pour des contrats utilisés uniquement
  par leur modèle de recette.

## Validation Prévue

- tests ciblés des races de remplacement et de rollback ;
- tests des symlinks, manifests incohérents, fichiers manquants et digests de
  replay invalides ;
- suite CLI complète, pre-commit et couverture globale supérieure à 90 % ;
- build strict de la documentation.
