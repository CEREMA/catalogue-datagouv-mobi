from pathlib import Path

DATA = Path("data")

# Ontologie (source éditée à la main, cf. data/ontology/)
ONTOLOGY_PATH = DATA / "ontology" / "ontologie_v3.csv"

# Exports du catalogue data.gouv.fr, téléchargés par `fetch` sous un nom stable
CATALOG_DIR = DATA / "catalog"
CATALOG_API_URL = (
    "https://www.data.gouv.fr/api/1/datasets/catalogue-des-donnees-de-data-gouv-fr/"
)
# préfixe du titre de la ressource data.gouv -> nom du fichier local
CATALOG_EXPORTS = {
    "export-dataset": "export-dataset.csv",
    "export-dataservice": "export-dataservice.csv",
    "export-reuse": "export-reuse.csv",
    "export-organization": "export-organization.csv",
    "export-resource": "export-resource.csv",
}
DATASET_PATH = CATALOG_DIR / "export-dataset.csv"
DATASERVICE_PATH = CATALOG_DIR / "export-dataservice.csv"
REUSE_PATH = CATALOG_DIR / "export-reuse.csv"
ORGANIZATION_PATH = CATALOG_DIR / "export-organization.csv"
RESOURCE_PATH = CATALOG_DIR / "export-resource.csv"

# Catégorie d'une fiche data.gouv
CATEGORIE_DATASET = "dataset"
CATEGORIE_API = "api"
CATEGORIE_REUTILISATION = "reutilisation"

DATASET_COLUMNS = ["id", "title", "description", "tags", "archived"]
DATASET_METADATA_COLUMNS = [
    "url",
    "organization",
    "organization_id",
    "quality_score",
    "metric.reuses",
    "metric.views",
    "created_at",
    "last_modified",
    "harvest.modified_at",
    "resources_formats",
]

# Mapping colonnes API et réutilisations
DATASERVICE_AS_DATASET = {
    "id": "id",
    "title": "title",
    "description": "description",
    "tags": "tags",
    "archived": "archived",
    "url": "url",
    "organization": "organization",
    "organization_id": "organization_id",
    "quality_score": "quality_score",
    "metric.reuses": "metric.reuses",
    "metric.views": "metric.views",
    "created_at": "created_at",
    "last_modified": "metadata_modified_at",
    "harvest.modified_at": None,
    "resources_formats": None,
}
REUSE_AS_DATASET = {
    **DATASERVICE_AS_DATASET,
    "quality_score": None,
    "metric.reuses": None,
    "last_modified": "last_modified",
}

ORGANIZATION_COLUMNS = [
    "id",
    "name",
    "badges",
    "business_number_id",
    "metric.datasets",
    "metric.followers",
]

# Colonnes de l'export des ressources utilisées pour la fraîcheur et les schémas
RESOURCE_DATASET_ID = "dataset.id"
RESOURCE_MODIFIED = "modified"
RESOURCE_HARVEST_MODIFIED = "harvest.modified_at"
RESOURCE_EXTRAS = "extras"
RESOURCE_ANALYSIS_MODIFIED = "$['analysis:last-modified-at']"  # dans `extras`
RESOURCE_SCHEMA = "schema_name"

# Valeur des badges data.gouv
BADGE_CERTIFIED = "certified"
BADGE_PUBLIC_SERVICE = "public-service"
BADGE_LOCAL_AUTHORITY = "local-authority"
BADGE_COMPANY = "company"
BADGE_ASSOCIATION = "association"

# APIs SIRENE (sans clé)
SIRENE_API_URL = "https://recherche-entreprises.api.gouv.fr/search"
INSEE_CJ_API_URL = "https://api.insee.fr/metadonnees/V1/codes/cj/n3"
SIRENE_DELAY = 0.2  # secondes entre deux requêtes : l'API en accepte 7 par seconde
SIRENE_SAVE_EVERY = 50  # SIREN enregistrés en cache par lot : une coupure garde les lots faits
USER_AGENT = "catalogue-mobi (+https://github.com/CEREMA/catalogue-datagouv-mobi)"

# Tables PostgreSQL
ONTOLOGY_TABLE = "ontology"
DATASET_TABLE = "dataset"
ORGANIZATION_TABLE = "organization"
MATCH_TABLE = "dataset_ontology"
KEYWORD_TABLE = "dataset_keyword"
RULE_TABLE = "dataset_rule"
SIRENE_TABLE = "sirene"
LEGAL_CATEGORY_TABLE = "categorie_juridique"
EMBEDDING_DIM = 1024  # dimension de BAAI/bge-m3

# Tables à importer dans Grist : vue SQL -> fichier de data/grist/
# (plus ontologie.csv, copie de l'ontologie source avec son id)
GRIST_DIR = DATA / "grist"
GRIST_EXPORTS = {
    "grist_organisations": "organisations.csv",
    "grist_jeux": "jeux.csv",
    "grist_couples": "rattachements.csv",
    "grist_rattachements_mots_cles": "rattachements_mots_cles.csv",
    "grist_rattachements_regles": "rattachements_regles.csv",
    "grist_rattachements": "rattachements_embeddings.csv",
}
GRIST_DESCRIPTION_MAX_CHARS = 1000
# Rattachements par embeddings gardés par `push-grist` et `export --short` ;
# `attach` en calcule DEFAULT_K par jeu
SHORT_MAX_RANK = 3
SHORT_MAX_DISTANCE = 0.5

# Modèle d'embeddings
DEFAULT_MODEL = "BAAI/bge-m3"
DEFAULT_MAX_SEQ_LENGTH = 1024

# Instruction BGE pour le côté "requête courte" d'une recherche asymétrique
# requête courte / document long (recommandation BAAI, cf. README "Modèle").
# Appliquée uniquement au texte de l'ontologie, jamais à celui des jeux.
BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "

# Valeurs par défaut de la ligne de commande
DEFAULT_K = 5  # >= SHORT_MAX_RANK : seuil relevable sans recalcul
DEFAULT_ENCODE_BATCH_SIZE = 32
DEFAULT_DB_BATCH_SIZE = 1024
EMBED_PROGRESS_DOCS = 256  # avancement affiché tous les N documents embeddés

# Garde-fou de `fetch` : exports refusés si l'un d'eux compte moins de ce
# ratio de lignes du dernier export accepté. Export contrôlé -> colonne du
# journal `imports` qui garde son nombre de lignes
FETCH_MIN_RATIO = 0.95
EXPORT_COUNT_COLUMNS = {
    DATASET_PATH.name: "nb_jeux_export",
    DATASERVICE_PATH.name: "nb_api_export",
    REUSE_PATH.name: "nb_reutilisations_export",
}

# Push vers Grist (`push-grist`) : ids des tables dans le document Grist
GRIST_TABLE_ORGANISATIONS = "Organisations"
GRIST_TABLE_JEUX = "Jeux"
GRIST_TABLE_ONTOLOGIE = "Ontologie"
GRIST_TABLE_RATTACHEMENTS = "Rattachements"
GRIST_TABLE_IMPORTS = "Imports"
# table Grist -> vue SQL poussée (l'ontologie vient du CSV source)
GRIST_PUSH_VIEWS = {
    GRIST_TABLE_ORGANISATIONS: "grist_organisations",
    GRIST_TABLE_JEUX: "grist_jeux_court",
    GRIST_TABLE_RATTACHEMENTS: "grist_couples_court",
}
# Colonne Grist remplie par le client : non vide = rattachement validé
GRIST_VALIDATION_COLUMN = "validation_manuelle"
GRIST_BATCH_SIZE = 500  # lignes par requête d'écriture
GRIST_SQL_PAGE_SIZE = 5000  # lignes par requête de lecture
GRIST_PROGRESS_ROWS = 10000  # avancement affiché toutes les N lignes lues ou écrites
# Garde-fou du push : refusé si une table perd (obsolètes + suppressions) plus
# de max(GRIST_MAX_REMOVALS, GRIST_MAX_REMOVAL_RATIO x ses lignes)
GRIST_MAX_REMOVALS = 500
GRIST_MAX_REMOVAL_RATIO = 0.02
# Journal des runs de `update` (table `imports` en base et Imports dans Grist)
IMPORT_COLUMNS = [
    "importe_le",
    "statut",  # ok, forcé, bloqué, erreur
    "etape_en_echec",
    "message",
    "nb_jeux_export",
    "nb_api_export",
    "nb_reutilisations_export",
    "nb_jeux",
    "nb_nouveaux",
    "nb_modifies",
    "nb_obsoletes",
    "nb_supprimes",
]
