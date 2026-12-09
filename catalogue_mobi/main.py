"""Pipeline : catalogue data.gouv.fr -> embeddings -> rattachement à
l'ontologie (mots-clés baseline, règles, embeddings) -> enrichissement des
producteurs -> tables pour Grist.

Chaque étape est une sous-commande, rejouable et idempotente ; `update`
les enchaîne toutes jusqu'au push vers Grist (usage cron) et journalise le
run (table `imports`, en base et dans Grist).
"""

import argparse
import sys
from datetime import date, datetime, time, timezone

import polars as pl
from dotenv import load_dotenv

from catalogue_mobi.constants import (
    DATASET_TABLE,
    DEFAULT_DB_BATCH_SIZE,
    DEFAULT_ENCODE_BATCH_SIZE,
    DEFAULT_K,
    DEFAULT_MAX_SEQ_LENGTH,
    DEFAULT_MODEL,
    GRIST_DIR,
    GRIST_EXPORTS,
    GRIST_MAX_REMOVAL_RATIO,
    GRIST_MAX_REMOVALS,
    GRIST_PUSH_VIEWS,
    GRIST_TABLE_IMPORTS,
    GRIST_TABLE_JEUX,
    GRIST_TABLE_ONTOLOGIE,
    GRIST_TABLE_ORGANISATIONS,
    GRIST_TABLE_RATTACHEMENTS,
    GRIST_VALIDATION_COLUMN,
    IMPORT_COLUMNS,
    ONTOLOGY_TABLE,
    SIRENE_SAVE_EVERY,
)
from catalogue_mobi.grist_sync import Desired, SchemaError, TableSpec, push
from catalogue_mobi.guards import GuardError
from catalogue_mobi.infra_catalog import fetch_catalog
from catalogue_mobi.infra_grist import GristApi
from catalogue_mobi.infra_http import ApiUnavailable
from catalogue_mobi.infra_csv import (
    read_dataservices,
    read_datasets,
    read_ontology,
    read_organizations,
    read_resource_stats,
    read_reuses,
)
from catalogue_mobi.infra_postgres import (
    PostgresDatasetMatcher,
    PostgresPushStore,
    PostgresDocumentStore,
    connect,
    dataset_texts,
    export_view,
    init_db,
    last_export_counts,
    legal_categories,
    missing_legal_category_labels,
    missing_sirens,
    save_classifications,
    save_import,
    save_keyword_matches,
    save_rule_matches,
    save_legal_category_labels,
    save_sirens,
    update_dataset_metadata,
    update_organization_metadata,
    update_organizations,
    update_resource_stats,
    view_rows,
)
from catalogue_mobi.infra_sirene import lookup_legal_categories, lookup_sirens
from catalogue_mobi.mots_cles import KeywordIndex, RuleIndex
from catalogue_mobi.pipeline import (
    catalog_rows,
    dataset_documents,
    dataset_metadata,
    embed_pending,
    ontology_documents,
    ontology_id,
    organization_metadata,
    organizations,
)
from catalogue_mobi.producteurs import classification


def fetch(args, conn):
    return fetch_catalog(previous_counts=last_export_counts(conn), force=args.force)


def embed(args, conn):
    ontology_store = PostgresDocumentStore(conn, ONTOLOGY_TABLE)
    dataset_store = PostgresDocumentStore(conn, DATASET_TABLE)

    print("Chargement de l'ontologie...")
    ontology = ontology_documents(read_ontology())
    ontology_store.sync(ontology)
    ontology_store.delete_except({doc.id for doc in ontology})

    if not args.ontology_only:
        sync_datasets(args, conn, dataset_store)

    from catalogue_mobi.infra_embedder import SentenceTransformerEmbedder

    embedder = SentenceTransformerEmbedder(
        args.model,
        max_seq_length=args.max_seq_length,
        batch_size=args.encode_batch_size,
    )
    print("Embeddings de l'ontologie...")
    embed_pending(ontology_store, embedder, batch_size=args.db_batch_size)
    if not args.ontology_only:
        print("Embeddings des jeux de données...")
        embed_pending(dataset_store, embedder, batch_size=args.db_batch_size)


def sync_datasets(args, conn, dataset_store):
    print("Chargement des jeux de données, API et réutilisations...")
    rows = catalog_rows(read_datasets(), read_dataservices(), read_reuses())
    if args.limit:
        rows = rows[: args.limit]
    dataset_store.sync(dataset_documents(rows, with_archived=args.with_archived))
    if not args.limit:
        # Supprimés de data.gouv. Les jeux archivés depuis restent en base
        # (avec leur date d'archivage) : utile pour un jeu déjà validé.
        dataset_store.delete_except({row["id"] for row in rows})

    if not args.skip_metadata:
        print("Mise à jour des organisations...")
        update_organizations(conn, organizations(rows))
        update_organization_metadata(conn, organization_metadata(read_organizations()))
        print("Mise à jour des métadonnées des jeux...")
        print(f"{update_dataset_metadata(conn, dataset_metadata(rows))} jeux mis à jour")
        print("Lecture des ressources (fraîcheur des données, schémas)...")
        print(f"{update_resource_stats(conn, read_resource_stats())} jeux mis à jour")


def attach(args, conn):
    print("Rattachement par mots-clés (baseline) et par règles...")
    ontology = read_ontology()
    keyword_index, rule_index = KeywordIndex(ontology), RuleIndex(ontology)
    keywords, rules = [], []
    for id, text in dataset_texts(conn):
        keywords += keyword_index.matches(id, text)
        rules += rule_index.matches(id, text)
    print(f"{save_keyword_matches(conn, keywords)} rattachements par mots-clés")
    print(f"{save_rule_matches(conn, rules)} rattachements par règles")

    print(f"Rattachement par embeddings (k={args.k})...")
    count = PostgresDatasetMatcher(conn).attach(k=args.k)
    print(f"{count} rattachements enregistrés")


def enrich(args, conn):
    """Catégorie juridique des producteurs. Une API saturée n'arrête pas le
    run : ce qui manque au cache est réinterrogé au run suivant."""
    sirens = missing_sirens(conn)
    print(f"{len(sirens)} SIREN à interroger")
    batch, done = [], 0
    try:
        for row in lookup_sirens(sirens):
            batch.append(row)
            if len(batch) == SIRENE_SAVE_EVERY:
                save_sirens(conn, batch)
                done += len(batch)
                batch = []
                print(f"{done} / {len(sirens)} SIREN interrogés")
    except ApiUnavailable as erreur:
        print(f"SIRENE incomplet ({erreur}) : le reste au prochain run")
    if batch:
        save_sirens(conn, batch)
        done += len(batch)
    if sirens:
        print(f"{done} / {len(sirens)} SIREN enregistrés en cache")
    save_classifications(
        conn,
        [{"siren": s, **classification(nj)} for s, nj in legal_categories(conn)],
    )
    codes = missing_legal_category_labels(conn)
    print(f"{len(codes)} libellés de catégorie juridique à interroger")
    try:
        if codes:
            save_legal_category_labels(conn, lookup_legal_categories(codes))
    except ApiUnavailable as erreur:
        print(f"Libellés incomplets ({erreur}) : le reste au prochain run")


# Vues allégées de `export --short`, pour l'import manuel dans Grist
SHORT_VIEWS = {
    "grist_jeux": "grist_jeux_court",
    "grist_rattachements": "grist_rattachements_court",
    "grist_couples": "grist_couples_court",
}


def ontology_table() -> pl.DataFrame:
    """Ontologie source précédée de son id, telle qu'exportée vers Grist."""
    ontology = pl.DataFrame(read_ontology())
    return ontology.select(
        pl.Series("id_sous_theme", [ontology_id(r) for r in ontology.to_dicts()]),
        pl.all(),
    )


def export(args, conn):
    GRIST_DIR.mkdir(parents=True, exist_ok=True)
    ontology = ontology_table()
    ontology.write_csv(GRIST_DIR / "ontologie.csv")
    print(f"ontologie.csv : {ontology.height} lignes")
    for view, filename in GRIST_EXPORTS.items():
        if getattr(args, "short", False) and view in SHORT_VIEWS:
            view = SHORT_VIEWS[view]
        count = export_view(conn, view, GRIST_DIR / filename)
        print(f"{filename} : {count} lignes")


# Tables Grist alimentées par le code, parents d'abord
GRIST_SPECS = [
    TableSpec(GRIST_TABLE_ORGANISATIONS, key=("id_organisation",)),
    TableSpec(
        GRIST_TABLE_JEUX,
        key=("id_jeu",),
        refs={"organisation": GRIST_TABLE_ORGANISATIONS},
    ),
    TableSpec(GRIST_TABLE_ONTOLOGIE, key=("id_sous_theme",)),
    TableSpec(
        GRIST_TABLE_RATTACHEMENTS,
        key=("jeu", "sous_theme"),
        refs={"jeu": GRIST_TABLE_JEUX, "sous_theme": GRIST_TABLE_ONTOLOGIE},
        suivi=True,
    ),
]


def grist_desired(conn) -> dict[str, Desired]:
    desired = {}
    for table, view in GRIST_PUSH_VIEWS.items():
        columns, rows = view_rows(conn, view)
        desired[table] = Desired(columns, rows)
    ontology = ontology_table()
    desired[GRIST_TABLE_ONTOLOGIE] = Desired(ontology.columns, ontology.to_dicts())
    return desired


def epoch(day: date) -> int:
    """Date au format de Grist : secondes epoch à minuit UTC."""
    return int(datetime.combine(day, time(), tzinfo=timezone.utc).timestamp())


def push_grist(args, conn) -> dict:
    """Pousse la différence vers Grist ; retourne les compteurs du journal."""
    desired = grist_desired(conn)
    client = GristApi.from_env()
    plans = push(
        client,
        PostgresPushStore(conn, client.doc_id),
        GRIST_SPECS,
        desired,
        GRIST_VALIDATION_COLUMN,
        today=epoch(date.today()),
        max_removals=GRIST_MAX_REMOVALS,
        max_ratio=GRIST_MAX_REMOVAL_RATIO,
        initial=getattr(args, "initial", False),
        force=args.force,
        dry_run=getattr(args, "dry_run", False),
    )
    couples = plans[GRIST_TABLE_RATTACHEMENTS]
    return {
        "nb_jeux": len(desired[GRIST_TABLE_JEUX].rows),
        "nb_nouveaux": len(couples.adds),
        "nb_modifies": len(couples.updates),
        "nb_obsoletes": len(couples.obsoletes),
        "nb_supprimes": len(couples.deletes),
    }


UPDATE_STEPS = [
    ("fetch", fetch),
    ("embed", embed),
    ("attach", attach),
    ("enrich", enrich),
    ("push-grist", push_grist),
]


def update(args, conn):
    """Toutes les étapes, journalisées : ok, forcé, bloqué (garde-fou) ou
    erreur, avec l'étape en échec."""
    record = {}
    step = None
    try:
        for step, func in UPDATE_STEPS:
            result = func(args, conn)
            if step in ("fetch", "push-grist"):
                record.update(result)
        record["statut"] = "forcé" if args.force else "ok"
    except GuardError as erreur:
        record.update(statut="bloqué", etape_en_echec=step, message=str(erreur))
        raise
    except BaseException as erreur:
        record.update(
            statut="erreur",
            etape_en_echec=step,
            message=f"{type(erreur).__name__}: {erreur}",
        )
        raise
    finally:
        journal(conn, record)


def journal(conn, record: dict) -> None:
    """Enregistre le run en base, puis dans la table Imports de Grist (si
    Grist est joignable : son absence de ligne se voit alors dans Grist)."""
    row = save_import(conn, record)
    print(f"Run {row['statut']} enregistré dans le journal")
    try:
        fields = {k: v for k, v in row.items() if k in IMPORT_COLUMNS}
        fields["importe_le"] = int(row["importe_le"].timestamp())
        GristApi.from_env().add_records(GRIST_TABLE_IMPORTS, [fields])
    except Exception as erreur:  # le journal ne doit pas masquer l'erreur du run
        print(f"Journal non écrit dans Grist : {erreur}")


def reset_db(args, conn):
    init_db(conn, reset=True)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, func, help, needs_db=True):
        sub = commands.add_parser(name, help=help)
        sub.set_defaults(func=func, needs_db=needs_db)
        return sub

    def embed_options(sub):
        sub.add_argument(
            "--ontology-only",
            action="store_true",
            help="Ne traite que l'ontologie : catalogue ni relu ni réembeddé (sans GPU)",
        )
        sub.add_argument("--limit", type=int, help="Ne charge que N jeux (essai)")
        sub.add_argument(
            "--with-archived",
            action="store_true",
            help="Embedde aussi les jeux archivés (~56k de plus)",
        )
        sub.add_argument(
            "--skip-metadata",
            action="store_true",
            help="Ne met pas à jour organisations, métadonnées et ressources",
        )
        sub.add_argument("--model", default=DEFAULT_MODEL)
        sub.add_argument(
            "--max-seq-length", type=int, default=DEFAULT_MAX_SEQ_LENGTH
        )
        sub.add_argument(
            "--encode-batch-size",
            type=int,
            default=DEFAULT_ENCODE_BATCH_SIZE,
            help="Lot envoyé au modèle",
        )
        sub.add_argument(
            "--db-batch-size",
            type=int,
            default=DEFAULT_DB_BATCH_SIZE,
            help="Lot écrit en base (et point de reprise)",
        )

    def attach_options(sub):
        sub.add_argument(
            "--k", type=int, default=DEFAULT_K, help="Sous-thèmes retenus par jeu"
        )

    def force_option(sub):
        sub.add_argument(
            "--force",
            action="store_true",
            help="Passe outre les garde-fous (export tronqué, lignes retirées en masse)",
        )

    force_option(command("fetch", fetch, "Télécharge les exports data.gouv.fr"))
    embed_options(command("embed", embed, "Charge le catalogue et calcule les embeddings"))
    attach_options(
        command("attach", attach, "Rattache les jeux à l'ontologie (mots-clés, règles, embeddings)")
    )
    command("enrich", enrich, "Catégorie juridique des producteurs (SIRENE)")
    command("export", export, "Écrit les tables pour Grist dans data/grist/").add_argument(
        "--short",
        action="store_true",
        help="Version allégée pour l'import manuel : jeux.csv sans url, description à "
        "50 caractères ; rattachements embeddings filtrés",
    )
    sub = command(
        "push-grist", push_grist, "Pousse la différence vers le document Grist"
    )
    force_option(sub)
    sub.add_argument(
        "--dry-run", action="store_true", help="Affiche le plan sans rien écrire"
    )
    sub.add_argument(
        "--initial",
        action="store_true",
        help="Document rempli avant le suivi : lignes ajoutées sans date d'apparition "
        "(hors de la file à valider)",
    )
    command("reset-db", reset_db, "Supprime et recrée les tables")
    sub = command("update", update, "Enchaîne toutes les étapes jusqu'à Grist (cron)")
    embed_options(sub)
    attach_options(sub)
    force_option(sub)
    return parser.parse_args()


def main():
    load_dotenv()
    args = parse_args()
    if not args.needs_db:
        args.func(args)
        return
    conn = connect()
    try:
        init_db(conn)
        args.func(args, conn)
    except (GuardError, SchemaError) as erreur:  # refus attendu, pas un bug
        sys.exit(str(erreur))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
