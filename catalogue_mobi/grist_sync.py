"""Synchronisation des tables Grist par différence (logique pure, client
Grist injecté).

À chaque run, l'état réel du document est relu (clés, empreinte d'import,
validations), comparé aux lignes calculées, et seule la différence est
envoyée : ajouts, mises à jour, lignes obsolètes, suppressions.

Partage des colonnes : le code n'écrit que les colonnes qu'il calcule
(celles des vues, plus `empreinte_import` et, pour la table suivie,
`empreinte`, `apparu_le`, `obsolete_le`). Validations et formules du client
ne sont jamais écrites.

Table suivie (rattachements) : un couple qui disparaît des calculs est
supprimé s'il n'a jamais été validé ; validé, il est gardé et daté dans
`obsolete_le`. Tables parentes (jeux, organisations, ontologie) : une ligne
disparue est supprimée, sauf si une ligne gardée y fait référence.
"""

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from typing import Protocol

from catalogue_mobi.guards import GuardError

EMPREINTE_IMPORT = "empreinte_import"  # tout ce que le code écrit : ligne à jour ?
EMPREINTE = "empreinte"  # déclencheurs du rattachement : à revalider ?
APPARU_LE = "apparu_le"
OBSOLETE_LE = "obsolete_le"

# Type des colonnes créées par `grist-init` (sinon Any : Grist le devine)
CREATION_TYPES = {
    EMPREINTE_IMPORT: "Text",
    EMPREINTE: "Text",
    APPARU_LE: "Date",
    OBSOLETE_LE: "Date",
}


class SchemaError(RuntimeError):
    """Le document Grist n'a pas les colonnes attendues : rien n'est poussé."""


@dataclass(frozen=True)
class GristColumn:
    id: str
    type: str
    is_formula: bool = False

    @property
    def ref_table(self) -> str | None:
        return self.type[4:] if self.type.startswith("Ref:") else None


@dataclass(frozen=True)
class TableSpec:
    """Table Grist alimentée par le code. `refs` : colonne -> table visée
    (par sa clé, d'une seule colonne). Les tables sont listées parents
    d'abord."""

    id: str
    key: tuple[str, ...]
    refs: dict[str, str] = field(default_factory=dict)
    suivi: bool = False


@dataclass
class Desired:
    """Lignes calculées pour une table : valeurs texte (ou None), comme dans
    un CSV, que Grist convertit selon le type de chaque colonne."""

    columns: list[str]
    rows: list[dict]


@dataclass
class TableState:
    columns: dict[str, GristColumn]
    rows: list[dict]  # `id` + colonnes lues, références converties en clés


@dataclass
class TablePlan:
    table: str
    total: int = 0
    validated: int = 0
    duplicates: int = 0
    adds: list[dict] = field(default_factory=list)
    updates: list[tuple[int, dict]] = field(default_factory=list)
    obsoletes: list[tuple[int, tuple]] = field(default_factory=list)
    deletes: list[tuple[int, tuple]] = field(default_factory=list)

    @property
    def removals(self) -> int:
        return len(self.obsoletes) + len(self.deletes)

    @property
    def empty(self) -> bool:
        return not (self.adds or self.updates or self.obsoletes or self.deletes)


class GristClient(Protocol):
    def tables(self) -> list[str]: ...

    def columns(self, table: str) -> dict[str, GristColumn]: ...

    def fetch_rows(self, table: str, columns: list[str]) -> list[dict]: ...

    def add_records(self, table: str, records: list[dict]) -> list[int]: ...

    def update_records(self, table: str, records: list[tuple[int, dict]]) -> None: ...

    def delete_records(self, table: str, ids: list[int]) -> None: ...

    def add_table(self, table: str, columns: dict[str, str]) -> None: ...

    def add_columns(self, table: str, columns: dict[str, str]) -> None: ...


# --- Colonnes ---------------------------------------------------------------


def empreinte(row: dict) -> str:
    """Déclencheurs d'un rattachement, lisibles : ce qui, s'il change après
    une validation, la remet en question. La distance n'y est pas : son
    seuil est une règle métier de Grist."""
    parts = []
    if row.get("mots_cles"):
        parts.append("mots_cles")
    if row.get("regles_termes"):
        parts.append("regles")
    if row.get("regles_exclus"):
        parts.append(f"exclus : {row['regles_exclus']}")
    if row.get("contre_exemple_mieux_classe") == "true":
        parts.append("contre_exemple")
    return " + ".join(parts) or "embeddings"


def code_columns(spec: TableSpec, view_columns: list[str]) -> list[str]:
    """Colonnes écrites à chaque ajout ou mise à jour."""
    extras = [EMPREINTE] if spec.suivi else []
    return list(view_columns) + extras + [EMPREINTE_IMPORT]


def required_columns(spec: TableSpec, view_columns: list[str]) -> list[str]:
    """Colonnes possédées par le code, qui doivent exister dans Grist."""
    extras = [APPARU_LE, OBSOLETE_LE] if spec.suivi else []
    return code_columns(spec, view_columns) + extras


def creation_type(spec: TableSpec, column: str) -> str:
    if column in spec.refs:
        return f"Ref:{spec.refs[column]}"
    return CREATION_TYPES.get(column, "Any")


def _digest(row: dict) -> str:
    payload = json.dumps(sorted(row.items()), ensure_ascii=False)
    return hashlib.sha1(payload.encode()).hexdigest()[:16]


def prepare_rows(spec: TableSpec, rows: list[dict]) -> list[dict]:
    """Ajoute aux lignes calculées `empreinte` (table suivie) et
    `empreinte_import`."""
    result = []
    for row in rows:
        row = dict(row)
        if spec.suivi:
            row[EMPREINTE] = empreinte(row)
        row[EMPREINTE_IMPORT] = _digest(row)
        result.append(row)
    return result


def check_schema(
    spec: TableSpec,
    view_columns: list[str],
    columns: dict[str, GristColumn],
    validation_column: str,
) -> list[str]:
    """Problèmes bloquants du schéma Grist d'une table (liste vide si aucun)."""
    problems = []
    for name in required_columns(spec, view_columns):
        column = columns.get(name)
        if column is None:
            problems.append(f"{spec.id}.{name} : colonne manquante")
        elif column.is_formula:
            problems.append(
                f"{spec.id}.{name} : colonne formule, le code ne peut l'écrire"
            )
    for name, target in spec.refs.items():
        column = columns.get(name)
        if column is not None and column.ref_table not in (None, target):
            problems.append(
                f"{spec.id}.{name} : référence vers {column.ref_table}, {target} attendu"
            )
    if spec.suivi and validation_column not in columns:
        problems.append(
            f"{spec.id}.{validation_column} : colonne de validation introuvable "
            "(nom réglé par GRIST_VALIDATION_COLUMN)"
        )
    return problems


# --- Lecture de l'état Grist -----------------------------------------------


def _logical(value, column: GristColumn | None, keys_by_id: dict[str, dict]):
    """Valeur d'une clé ou d'une référence telle que le code la connaît :
    l'id du jeu, du sous-thème... (Grist stocke un numéro de ligne pour une
    colonne Référence)."""
    if column is not None and column.ref_table:
        return keys_by_id.get(column.ref_table, {}).get(value) if value else None
    return None if value in (None, "") else str(value)


def read_state(
    client: GristClient,
    specs: list[TableSpec],
    columns: dict[str, dict[str, GristColumn]],
    validation_column: str,
) -> dict[str, TableState]:
    keys_by_id: dict[str, dict] = {}
    states = {}
    for spec in specs:
        cols = columns[spec.id]
        wanted = list(dict.fromkeys([*spec.key, *spec.refs, EMPREINTE_IMPORT]))
        if spec.suivi:
            wanted += [OBSOLETE_LE, validation_column]
        rows = client.fetch_rows(spec.id, wanted)
        for row in rows:
            for name in dict.fromkeys([*spec.key, *spec.refs]):
                row[name] = _logical(row.get(name), cols.get(name), keys_by_id)
        if len(spec.key) == 1:
            keys_by_id[spec.id] = {row["id"]: row[spec.key[0]] for row in rows}
        states[spec.id] = TableState(cols, rows)
    return states


# --- Plan --------------------------------------------------------------------


def build_plan(
    spec: TableSpec,
    desired_rows: list[dict],
    state: TableState,
    validation_column: str,
    apparu_le: int | None,
) -> TablePlan:
    """Différence entre les lignes calculées (préparées) et l'état Grist."""
    plan = TablePlan(spec.id, total=len(state.rows))
    current: dict[tuple, dict] = {}
    for row in sorted(state.rows, key=lambda r: r["id"]):
        key = tuple(row[c] for c in spec.key)
        if key in current:
            plan.duplicates += 1  # jamais touchés : à corriger à la main
            continue
        current[key] = row

    desired_keys = set()
    for row in desired_rows:
        key = tuple(row[c] for c in spec.key)
        desired_keys.add(key)
        old = current.get(key)
        if old is None:
            fields = dict(row)
            if spec.suivi:
                fields[APPARU_LE] = apparu_le
            plan.adds.append(fields)
            continue
        fields = {}
        if old.get(EMPREINTE_IMPORT) != row[EMPREINTE_IMPORT]:
            fields = dict(row)
        if spec.suivi and old.get(OBSOLETE_LE):
            fields[OBSOLETE_LE] = None  # revenu dans les calculs
        if fields:
            plan.updates.append((old["id"], fields))

    for key, old in current.items():
        validated = spec.suivi and bool(old.get(validation_column))
        plan.validated += validated
        if key in desired_keys:
            continue
        if not validated:
            plan.deletes.append((old["id"], key))
        elif not old.get(OBSOLETE_LE):
            plan.obsoletes.append((old["id"], key))
    return plan


def protect_referenced(
    specs: list[TableSpec],
    plans: dict[str, TablePlan],
    states: dict[str, TableState],
    desired: dict[str, list[dict]],
) -> None:
    """Retire des suppressions les lignes parentes encore référencées par une
    ligne gardée (rattachement validé devenu obsolète, par exemple), des
    enfants vers les parents."""
    for spec in reversed(specs):
        plan = plans[spec.id]
        if spec.suivi or not plan.deletes:
            continue
        referenced = set()
        for child in specs:
            for name, target in child.refs.items():
                if target != spec.id:
                    continue
                deleted = {row_id for row_id, _ in plans[child.id].deletes}
                referenced |= {
                    row[name]
                    for row in states[child.id].rows
                    if row["id"] not in deleted
                }
                referenced |= {row[name] for row in desired[child.id]}
        plan.deletes = [(i, k) for i, k in plan.deletes if k[0] not in referenced]


def check_removals(
    plans: dict[str, TablePlan], max_removals: int, max_ratio: float
) -> list[str]:
    """Tables dont les lignes retirées (obsolètes + supprimées) dépassent le
    plafond : max(max_removals, max_ratio x lignes de la table)."""
    violations = []
    for plan in plans.values():
        limit = max(max_removals, int(max_ratio * plan.total))
        if plan.removals > limit:
            violations.append(
                f"{plan.table} : {plan.removals} lignes retirées, plafond {limit}"
            )
    return violations


def summary(specs: list[TableSpec], plans: dict[str, TablePlan]) -> str:
    lines = []
    for spec in specs:
        plan = plans[spec.id]
        line = (
            f"{plan.table} : {len(plan.adds)} ajouts, {len(plan.updates)} mises à jour, "
            f"{len(plan.obsoletes)} obsolètes, {len(plan.deletes)} suppressions "
            f"(sur {plan.total} lignes"
        )
        if spec.suivi:
            line += f", {plan.validated} validées"
        line += ")"
        if plan.duplicates:
            line += f" ; {plan.duplicates} doublons de clé ignorés"
        lines.append(line)
        if spec.suivi and plan.removals:
            # par sous-thème : une fusion d'ontologie se reconnaît ici
            counts = Counter(key[-1] for _, key in plan.obsoletes + plan.deletes)
            top = ", ".join(f"{k} : {n}" for k, n in counts.most_common(5))
            lines.append(f"  retirées, par {spec.key[-1]} : {top}")
    return "\n".join(lines)


# --- Application -------------------------------------------------------------


def _resolve(
    fields: dict,
    spec: TableSpec,
    columns: dict[str, GristColumn],
    ids: dict[str, dict],
    unresolved: Counter,
) -> dict:
    """Clés -> numéros de ligne, pour les colonnes Référence de Grist."""
    fields = dict(fields)
    for name, target in spec.refs.items():
        column = columns.get(name)
        if name not in fields or column is None or not column.ref_table:
            continue
        key = fields[name]
        row_id = ids[target].get(key, 0) if key else 0
        if key and not row_id:
            unresolved[f"{spec.id}.{name}"] += 1
        fields[name] = row_id
    return fields


def apply(
    client: GristClient,
    specs: list[TableSpec],
    plans: dict[str, TablePlan],
    states: dict[str, TableState],
    today: int,
) -> None:
    ids: dict[str, dict] = {spec.id: {} for spec in specs}
    for spec in specs:
        if len(spec.key) == 1:
            for row in sorted(states[spec.id].rows, key=lambda r: r["id"]):
                ids[spec.id].setdefault(row[spec.key[0]], row["id"])
    unresolved: Counter = Counter()

    for spec in specs:  # parents d'abord : les nouveaux enfants y font référence
        plan, columns = plans[spec.id], states[spec.id].columns
        if plan.adds:
            records = [_resolve(f, spec, columns, ids, unresolved) for f in plan.adds]
            new_ids = client.add_records(spec.id, records)
            if len(spec.key) == 1:
                for fields, row_id in zip(plan.adds, new_ids):
                    ids[spec.id][fields[spec.key[0]]] = row_id
        if plan.updates:
            client.update_records(
                spec.id,
                [
                    (i, _resolve(f, spec, columns, ids, unresolved))
                    for i, f in plan.updates
                ],
            )
        if plan.obsoletes:
            client.update_records(
                spec.id, [(i, {OBSOLETE_LE: today}) for i, _ in plan.obsoletes]
            )
    for spec in reversed(specs):  # enfants d'abord
        if plans[spec.id].deletes:
            client.delete_records(spec.id, [i for i, _ in plans[spec.id].deletes])

    for name, count in unresolved.items():
        print(f"Attention : {count} références introuvables dans {name}")


def push(
    client: GristClient,
    specs: list[TableSpec],
    desired: dict[str, Desired],
    validation_column: str,
    today: int,
    max_removals: int,
    max_ratio: float,
    initial: bool = False,
    force: bool = False,
    dry_run: bool = False,
) -> dict[str, TablePlan]:
    """Pousse la différence vers Grist et retourne le plan appliqué.

    `today` : date du jour (secondes epoch, minuit UTC, format Date de
    Grist). `initial` : document rempli avant le suivi, les ajouts n'ont pas
    de date d'apparition (ils n'entrent pas dans la file à valider).
    Lève SchemaError (colonnes manquantes) ou GuardError (plafond de lignes
    retirées dépassé, sauf `force`) avant toute écriture."""
    columns = {spec.id: client.columns(spec.id) for spec in specs}
    problems = [
        problem
        for spec in specs
        for problem in check_schema(
            spec, desired[spec.id].columns, columns[spec.id], validation_column
        )
    ]
    if problems:
        raise SchemaError(
            "Schéma Grist inattendu (`make grist-init` crée les colonnes manquantes) :\n"
            + "\n".join(problems)
        )

    states = read_state(client, specs, columns, validation_column)
    rows = {spec.id: prepare_rows(spec, desired[spec.id].rows) for spec in specs}
    apparu_le = None if initial else today
    plans = {
        spec.id: build_plan(
            spec, rows[spec.id], states[spec.id], validation_column, apparu_le
        )
        for spec in specs
    }
    protect_referenced(specs, plans, states, rows)
    text = summary(specs, plans)
    print(text)

    violations = check_removals(plans, max_removals, max_ratio)
    if violations and not force:
        raise GuardError(
            "Push Grist bloqué, trop de lignes retirées (`--force` pour appliquer) :\n"
            + "\n".join(violations)
            + "\n"
            + text
        )
    if not dry_run:
        apply(client, specs, plans, states, today)
    return plans


def grist_init(
    client: GristClient,
    specs: list[TableSpec],
    view_columns: dict[str, list[str]],
    extra_tables: dict[str, dict[str, str]],
    dry_run: bool = False,
) -> list[str]:
    """Crée les tables et colonnes possédées par le code qui manquent (jamais
    de suppression ni de renommage). Retourne ce qui a été (ou serait) créé.

    `extra_tables` : autres tables (journal des imports), colonne -> type."""
    wanted = {
        spec.id: {
            name: creation_type(spec, name)
            for name in required_columns(spec, view_columns[spec.id])
        }
        for spec in specs
    }
    wanted.update(extra_tables)
    existing = set(client.tables())
    created = []
    for table, types in wanted.items():
        if table not in existing:
            created.append(f"table {table} ({', '.join(types)})")
            if not dry_run:
                client.add_table(table, types)
            continue
        current = client.columns(table)
        missing = {name: t for name, t in types.items() if name not in current}
        if missing:
            created.append(f"{table} : {', '.join(missing)}")
            if not dry_run:
                client.add_columns(table, missing)
    return created
