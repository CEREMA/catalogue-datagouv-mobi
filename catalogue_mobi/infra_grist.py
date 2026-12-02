"""Client de l'API REST de Grist (bibliothèque standard).

Lecture par l'endpoint `/sql`, paginée sur `id` (quelques colonnes, pas de
formules recalculées) ; écritures par lots. Les chaînes envoyées sont
converties par Grist selon le type de chaque colonne, comme à l'import d'un
CSV. Documentation : https://support.getgrist.com/api/
"""

import http.client
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from itertools import groupby

from catalogue_mobi.constants import GRIST_BATCH_SIZE, GRIST_SQL_PAGE_SIZE, USER_AGENT
from catalogue_mobi.grist_sync import GristColumn
from catalogue_mobi.infra_http import RETRIES


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _batches(items: list, size: int = GRIST_BATCH_SIZE):
    for start in range(0, len(items), size):
        yield items[start:][:size]


class GristApi:
    def __init__(self, server: str, doc_id: str, api_key: str):
        self._base = f"{server.rstrip('/')}/api/docs/{doc_id}"
        self._api_key = api_key

    @classmethod
    def from_env(cls) -> "GristApi":
        missing = [
            name
            for name in ("GRIST_SERVER", "GRIST_DOC_ID", "GRIST_API_KEY")
            if not os.getenv(name)
        ]
        if missing:
            raise RuntimeError(f"Grist non configuré, variables manquantes : {missing}")
        return cls(
            os.environ["GRIST_SERVER"],
            os.environ["GRIST_DOC_ID"],
            os.environ["GRIST_API_KEY"],
        )

    def _call(self, method: str, path: str, body=None, idempotent: bool = True):
        """Requête JSON. Erreurs passagères retentées, sauf pour un ajout
        (une requête appliquée mais dont la réponse s'est perdue créerait des
        doublons) : seul le 429, refusé sans être appliqué, l'est alors."""
        data = None if body is None else json.dumps(body).encode()
        for essai in range(RETRIES):
            request = urllib.request.Request(
                self._base + path,
                data=data,
                method=method,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": USER_AGENT,
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=120) as reponse:
                    content = reponse.read()
                    return json.loads(content) if content else None
            except urllib.error.HTTPError as erreur:
                retry = erreur.code == 429 or (idempotent and erreur.code >= 500)
                if not retry:
                    detail = erreur.read().decode(errors="replace")[:500]
                    raise RuntimeError(
                        f"Grist {method} {path} : {erreur.code} {detail}"
                    )
            except (
                urllib.error.URLError,
                http.client.HTTPException,
                TimeoutError,
                ConnectionError,
            ):
                if not idempotent:
                    raise
            time.sleep(2**essai)
        raise RuntimeError(f"Grist injoignable : {method} {path}")

    def _table(self, table: str) -> str:
        return f"/tables/{urllib.parse.quote(table)}"

    def tables(self) -> list[str]:
        return [t["id"] for t in self._call("GET", "/tables")["tables"]]

    def columns(self, table: str) -> dict[str, GristColumn]:
        result = {}
        for column in self._call("GET", self._table(table) + "/columns")["columns"]:
            fields = column["fields"]
            # colonne vide créée dans l'interface : formule sans formule,
            # devient une colonne de données à la première écriture
            is_formula = bool(fields.get("isFormula")) and bool(fields.get("formula"))
            result[column["id"]] = GristColumn(column["id"], fields["type"], is_formula)
        return result

    def fetch_rows(self, table: str, columns: list[str]) -> list[dict]:
        select = ", ".join(["id", *(_quote(c) for c in columns)])
        query = f"SELECT {select} FROM {_quote(table)} WHERE id > ? ORDER BY id LIMIT ?"
        rows: list[dict] = []
        last = 0
        while True:
            body = {"sql": query, "args": [last, GRIST_SQL_PAGE_SIZE]}
            page = [r["fields"] for r in self._call("POST", "/sql", body)["records"]]
            rows += page
            if len(page) < GRIST_SQL_PAGE_SIZE:
                return rows
            last = page[-1]["id"]

    def add_records(self, table: str, records: list[dict]) -> list[int]:
        ids = []
        for batch in _batches(records):
            body = {"records": [{"fields": f} for f in batch]}
            reponse = self._call(
                "POST", self._table(table) + "/records", body, idempotent=False
            )
            ids += [r["id"] for r in reponse["records"]]
        print(f"{table} : {len(ids)} lignes ajoutées")
        return ids

    def update_records(self, table: str, records: list[tuple[int, dict]]) -> None:
        # un lot ne mélange pas des lignes aux colonnes différentes
        def columns(record):
            return tuple(sorted(record[1]))

        for _, group in groupby(sorted(records, key=columns), key=columns):
            for batch in _batches(list(group)):
                body = {"records": [{"id": i, "fields": f} for i, f in batch]}
                self._call("PATCH", self._table(table) + "/records", body)
        print(f"{table} : {len(records)} lignes mises à jour")

    def delete_records(self, table: str, ids: list[int]) -> None:
        for batch in _batches(ids):
            self._call("POST", self._table(table) + "/data/delete", batch)
        print(f"{table} : {len(ids)} lignes supprimées")

    def add_table(self, table: str, columns: dict[str, str]) -> None:
        body = {
            "tables": [
                {
                    "id": table,
                    "columns": [
                        {"id": c, "fields": {"type": t}} for c, t in columns.items()
                    ],
                }
            ]
        }
        self._call("POST", "/tables", body, idempotent=False)

    def add_columns(self, table: str, columns: dict[str, str]) -> None:
        body = {
            "columns": [{"id": c, "fields": {"type": t}} for c, t in columns.items()]
        }
        self._call("POST", self._table(table) + "/columns", body, idempotent=False)
