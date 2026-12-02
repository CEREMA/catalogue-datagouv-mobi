from catalogue_mobi.grist_sync import GristColumn
from catalogue_mobi.ports import Document


class FakeGrist:
    """Document Grist en mémoire : colonnes typées, lignes numérotées, et
    journal des écritures. Les références sont des numéros de ligne."""

    def __init__(self):
        self.data: dict[str, dict] = {}
        self.writes: list[tuple[str, str, int]] = []  # (opération, table, lignes)
        self._next_id = 1

    def tables(self) -> list[str]:
        return list(self.data)

    def columns(self, table):
        return dict(self.data[table]["columns"])

    def fetch_rows(self, table, columns):
        known = self.data[table]["columns"]
        for name in columns:
            if name not in known:
                raise KeyError(f"no such column: {name}")
        return [
            {"id": row_id, **{c: row.get(c) for c in columns}}
            for row_id, row in sorted(self.data[table]["rows"].items())
        ]

    def add_records(self, table, records):
        ids = []
        for fields in records:
            self.data[table]["rows"][self._next_id] = dict(fields)
            ids.append(self._next_id)
            self._next_id += 1
        self.writes.append(("add", table, len(records)))
        return ids

    def update_records(self, table, records):
        for row_id, fields in records:
            self.data[table]["rows"][row_id].update(fields)
        self.writes.append(("update", table, len(records)))

    def delete_records(self, table, ids):
        for row_id in ids:
            del self.data[table]["rows"][row_id]
        self.writes.append(("delete", table, len(ids)))

    def add_table(self, table, columns):
        self.data[table] = {"columns": {}, "rows": {}}
        self.add_columns(table, columns)

    def add_columns(self, table, columns):
        for name, type_ in columns.items():
            self.data[table]["columns"][name] = GristColumn(name, type_)

    # --- aides aux tests ---

    def rows(self, table) -> list[dict]:
        return [{"id": i, **r} for i, r in sorted(self.data[table]["rows"].items())]

    def set(self, table, row_id, **fields):
        self.data[table]["rows"][row_id].update(fields)


class FakePushStore:
    def __init__(self):
        self.tables: dict[str, dict] = {}

    def load(self, table):
        return dict(self.tables.get(table, {}))

    def save(self, table, digests):
        self.tables.setdefault(table, {}).update(digests)

    def forget(self, table, keys):
        for key in keys:
            self.tables.get(table, {}).pop(key, None)


class FakeEmbedder:
    """Encode un texte en [longueur du texte] et mémorise les lots reçus."""

    def __init__(self):
        self.batches: list[list[str]] = []

    def encode(self, texts: list[str]) -> list[list[float]]:
        self.batches.append(list(texts))
        return [[float(len(t))] for t in texts]


class InMemoryDocumentStore:
    def __init__(self):
        self.documents: dict[str, Document] = {}
        self.embeddings: dict[str, list[float]] = {}

    def sync(self, documents: list[Document]) -> None:
        for doc in documents:
            old = self.documents.get(doc.id)
            if old is not None and old.text != doc.text:
                self.embeddings.pop(doc.id, None)
            self.documents[doc.id] = doc

    def delete_except(self, ids: set[str]) -> int:
        removed = [i for i in self.documents if i not in ids]
        for i in removed:
            del self.documents[i]
            self.embeddings.pop(i, None)
        return len(removed)

    def pending(self, limit: int) -> list[Document]:
        todo = [d for d in self.documents.values() if d.id not in self.embeddings]
        return todo[:limit]

    def count_pending(self) -> int:
        return sum(d.id not in self.embeddings for d in self.documents.values())

    def save_embeddings(self, embeddings: dict[str, list[float]]) -> None:
        self.embeddings.update(embeddings)
