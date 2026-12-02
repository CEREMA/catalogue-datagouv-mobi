# Document Grist

Monté à la main. Le push vérifie que ses colonnes existent (et ne sont pas des
formules), sinon il s'arrête sans rien écrire. Noms des tables et de la colonne
de validation : `GRIST_TABLE_*`, `GRIST_VALIDATION_COLUMN` dans `constants.py`.

## Colonnes du code

Celles des vues poussées (`grist_organisations`, `grist_jeux_court`,
`grist_couples_court`) et du CSV de l'ontologie, plus :

| Table          | Colonne            | Type     |
| -------------- | ------------------ | -------- |
| toutes         | `empreinte_import` | Text     |
| Rattachements  | `empreinte`        | Text     |
| Rattachements  | `apparu_le`        | **Date** |
| Rattachements  | `obsolete_le`      | **Date** |

Clés : `id_organisation`, `id_jeu`, `id_sous_theme`, `jeu` + `sous_theme`.
`jeu`, `sous_theme`, `organisation` : Référence ou Text.

## Colonnes Grist (Rattachements)

- `validation` : non vide = validé.
- `empreinte_validee` : formule d'initialisation, sur changement de
  `validation` :

  ```python
  f"{$empreinte}|{bool($regle_metier)}"
  ```

- `a_valider` :

  ```python
  if $obsolete_le:
    return False
  if not $validation:
    return bool($apparu_le) and bool($regle_metier)
  return bool($empreinte_validee) and $empreinte_validee != f"{$empreinte}|{bool($regle_metier)}"
  ```

## Imports

| Colonne                                       | Type                 |
| --------------------------------------------- | -------------------- |
| `importe_le`                                  | **DateTime** (Paris) |
| `statut`, `etape_en_echec`, `message`         | Text                 |
| `nb_jeux_export`, `nb_jeux`, `nb_nouveaux`,   | Integer              |
| `nb_modifies`, `nb_obsoletes`, `nb_supprimes` | Integer              |

Alerte : en rouge si le dernier `importe_le` a plus de 2 jours.
