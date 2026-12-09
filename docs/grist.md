# Document Grist

Monté à la main. Le push vérifie que ses colonnes existent (et ne sont pas des
formules), sinon il s'arrête sans rien écrire. Noms des tables et de la colonne
de validation : `GRIST_TABLE_*`, `GRIST_VALIDATION_COLUMN` dans `constants.py`.

## Colonnes du code

Celles des vues poussées (`grist_organisations`, `grist_jeux_court`,
`grist_couples_court`) et du CSV de l'ontologie (`url` de Jeux et Organisations
: formules Grist, préfixe + id), plus :

| Table         | Colonne       | Type     |
| ------------- | ------------- | -------- |
| Rattachements | `apparu_le`   | **Date** |
| Rattachements | `obsolete_le` | **Date** |

Clés : `id_organisation`, `id_jeu`, `id_sous_theme`, `jeu` + `sous_theme`.
Un « jeu » est une fiche data.gouv : `categorie` vaut `dataset`, `api` ou
`reutilisation` (Text ou Choice). `url` de Jeux :

```python
chemin = {"api": "dataservices", "reutilisation": "reuses"}.get($categorie, "datasets")
return "https://www.data.gouv.fr/%s/%s" % (chemin, $id_jeu)
```

Jeux : pas de `vues` (elles changent pour tous les jeux à chaque export, tout
serait réécrit chaque jour) ; seulement dans `make export`.
`jeu`, `sous_theme`, `organisation` : Référence ou Text.

## Colonnes Grist (Rattachements)

- `validation_manuelle` (`GRIST_VALIDATION_COLUMN`) : non vide = validé ; une
  ligne validée n'est jamais supprimée (datée dans `obsolete_le` si elle
  disparaît des calculs).
- `a_valider` :

  ```python
  not $validation_manuelle and not $obsolete_le and bool($apparu_le) and $score > 0
  ```

## Imports

| Colonne                                       | Type                 |
| --------------------------------------------- | -------------------- |
| `importe_le`                                  | **DateTime** (Paris) |
| `statut`, `etape_en_echec`, `message`         | Text                 |
| `nb_jeux_export`, `nb_api_export`,           | Integer              |
| `nb_reutilisations_export`, `nb_jeux`,        | Integer              |
| `nb_nouveaux`, `nb_modifies`, `nb_obsoletes`, | Integer              |
| `nb_supprimes`                                | Integer              |

Alerte : en rouge si le dernier `importe_le` a plus de 2 jours.
