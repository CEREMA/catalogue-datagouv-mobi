"""Lignes CSV -> documents et métadonnées, embedding par lots (logique pure)."""

import time
from typing import Iterable

from catalogue_mobi.constants import (
    BADGE_ASSOCIATION,
    BADGE_CERTIFIED,
    BADGE_COMPANY,
    BADGE_LOCAL_AUTHORITY,
    BADGE_PUBLIC_SERVICE,
    CATEGORIE_API,
    CATEGORIE_DATASET,
    CATEGORIE_REUTILISATION,
    DATASERVICE_AS_DATASET,
    EMBED_PROGRESS_DOCS,
    GRIST_DESCRIPTION_MAX_CHARS,
    REUSE_AS_DATASET,
)
from catalogue_mobi.ports import Document, DocumentStore, Embedder, Vector
from catalogue_mobi.producteurs import siren
from catalogue_mobi.texts import (
    archived_at,
    clean_description,
    dataset_text,
    is_archived,
    ontology_text,
)


def ontology_id(row: dict) -> str:
    return f"{row['theme']}/{row['sous_theme']}"


def ontology_documents(rows: Iterable[dict]) -> list[Document]:
    return [
        Document(
            id=ontology_id(row),
            label=row.get("sous_theme_label") or row["sous_theme"],
            text=ontology_text(row),
        )
        for row in rows
    ]


def _as_dataset(row: dict, mapping: dict[str, str | None]) -> dict:
    return {key: row[column] if column else None for key, column in mapping.items()}


def catalog_rows(
    datasets: Iterable[dict], dataservices: Iterable[dict], reuses: Iterable[dict]
) -> list[dict]:
    """Fiches data.gouv traitées comme des jeux de données : jeux, API et
    réutilisations, ces deux dernières aux colonnes de l'export des jeux
    (cf. `DATASERVICE_AS_DATASET`), chacune avec sa `categorie`."""
    return (
        [{**row, "categorie": CATEGORIE_DATASET} for row in datasets]
        + [
            {**_as_dataset(row, DATASERVICE_AS_DATASET), "categorie": CATEGORIE_API}
            for row in dataservices
        ]
        + [
            {**_as_dataset(row, REUSE_AS_DATASET), "categorie": CATEGORIE_REUTILISATION}
            for row in reuses
        ]
    )


def dataset_documents(
    rows: Iterable[dict], with_archived: bool = False
) -> list[Document]:
    """Jeux de données à embedder. Les archivés sont exclus par défaut ; avec
    `with_archived`, ils sont embeddés comme les autres et repérables par
    `archived_at`."""
    return [
        Document(id=row["id"], label=row["title"], text=dataset_text(row))
        for row in rows
        if with_archived or not is_archived(row)
    ]


def sorted_formats(cell: str | None) -> str | None:
    """Formats des ressources, sans doublon et triés : l'export data.gouv.fr
    ne les donne pas toujours dans le même ordre (faux changement poussé
    vers Grist sinon)."""
    formats = sorted({f.strip() for f in (cell or "").split(",") if f.strip()})
    return ",".join(formats) or cell


def dataset_metadata(rows: Iterable[dict]) -> list[dict]:
    """Métadonnées data.gouv d'un jeu de données (organisation par id,
    popularité, dates...), indépendantes du texte embeddé. La description
    nettoyée et tronquée sert à la lecture dans Grist."""
    return [
        {
            "id": row["id"],
            "categorie": row["categorie"],
            "url": row["url"],
            "organization_id": row["organization_id"],
            "quality_score": row["quality_score"],
            "reuses": row["metric.reuses"],
            "views": row["metric.views"],
            "created_at": row["created_at"],
            "last_modified": row["last_modified"],
            "harvest_modified_at": row["harvest.modified_at"],
            "archived_at": archived_at(row),
            "formats": sorted_formats(row["resources_formats"]),
            "tags": row["tags"],
            "description": clean_description(row["description"])[
                :GRIST_DESCRIPTION_MAX_CHARS
            ],
        }
        for row in rows
    ]


def organizations(rows: Iterable[dict]) -> list[dict]:
    """Organisations (id, nom) référencées par les jeux de données, à
    dédupliquer côté SQL (un id apparaît autant de fois que ses jeux)."""
    return [
        {"id": row["organization_id"], "name": row["organization"]}
        for row in rows
        if row["organization_id"]
    ]


def _badge_set(badges: str | None) -> set[str]:
    return {b.strip() for b in (badges or "").split(",") if b.strip()}


def organization_metadata(rows: Iterable[dict]) -> list[dict]:
    """Métadonnées du catalogue data.gouv des organisations (badges, SIREN,
    envergure), plus complet que ce qu'on tire des seules lignes dataset.

    `badges` est gardé tel quel (texte brut) en plus des booléens dérivés,
    pour ne rien perdre si data.gouv introduit un jour un nouveau badge."""
    result = []
    for row in rows:
        badges = _badge_set(row["badges"])
        result.append(
            {
                "id": row["id"],
                "name": row["name"],
                "badges": row["badges"],
                "is_certified": BADGE_CERTIFIED in badges,
                "is_public_service": BADGE_PUBLIC_SERVICE in badges,
                "is_local_authority": BADGE_LOCAL_AUTHORITY in badges,
                "is_company": BADGE_COMPANY in badges,
                "is_association": BADGE_ASSOCIATION in badges,
                "business_number_id": row["business_number_id"],
                "siren": siren(row["business_number_id"]),
                "datasets_count": row["metric.datasets"],
                "followers": row["metric.followers"],
            }
        )
    return result


def _duration(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} h {minutes:02d} min"
    return f"{minutes} min {secs:02d} s" if minutes else f"{secs} s"


def embed_pending(
    store: DocumentStore,
    embedder: Embedder,
    batch_size: int,
    progress_every: int = EMBED_PROGRESS_DOCS,
) -> int:
    """Embedde par lots les documents sans embedding.

    Interruptible : une relance reprend là où le traitement s'est arrêté
    (embeddings enregistrés par lots de `batch_size`). L'encodage est fait
    par paquets de `progress_every`, avec l'avancement et le temps restant.
    Retourne le nombre de documents embeddés.
    """
    total = store.count_pending()
    if total:
        print(f"{total} documents à embedder", flush=True)
    done = 0
    start = time.monotonic()
    while batch := store.pending(limit=batch_size):
        vectors: list[Vector] = []
        for i in range(0, len(batch), progress_every):
            chunk = batch[i:][:progress_every]
            encoded = list(embedder.encode([doc.text for doc in chunk]))
            if len(encoded) != len(chunk):
                raise ValueError(
                    f"{len(encoded)} embeddings reçus pour {len(chunk)} documents"
                )
            vectors += encoded
            current = done + len(vectors)
            elapsed = time.monotonic() - start
            left = elapsed / current * max(total - current, 0)
            print(
                f"{current}/{max(total, current)} documents embeddés "
                f"({_duration(elapsed)}, reste ~{_duration(left)})",
                flush=True,
            )
        store.save_embeddings({doc.id: vec for doc, vec in zip(batch, vectors)})
        done += len(batch)
    return done
