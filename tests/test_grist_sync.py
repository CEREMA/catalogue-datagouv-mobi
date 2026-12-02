"""Push vers Grist par différence, sur un document Grist en mémoire."""

import pytest

from catalogue_mobi.grist_sync import (
    Desired,
    GristColumn,
    SchemaError,
    TableSpec,
    push,
    required_columns,
)
from catalogue_mobi.guards import GuardError, check_export_count
from tests.fakes import FakeGrist, FakePushStore

TODAY = 1_764_633_600  # 2025-12-02, minuit UTC
SPECS = [
    TableSpec("Organisations", key=("id_organisation",)),
    TableSpec("Jeux", key=("id_jeu",), refs={"organisation": "Organisations"}),
    TableSpec("Ontologie", key=("id_sous_theme",)),
    TableSpec(
        "Rattachements",
        key=("jeu", "sous_theme"),
        refs={"jeu": "Jeux", "sous_theme": "Ontologie"},
        suivi=True,
    ),
]
COUPLE_COLUMNS = [
    "jeu",
    "sous_theme",
    "distance_embeddings",
    "mots_cles",
    "regles_termes",
    "regles_exclus",
    "contre_exemple_mieux_classe",
]


def couple(jeu, sous_theme, distance="0.3", **fields):
    row = dict.fromkeys(COUPLE_COLUMNS)
    row.update(jeu=jeu, sous_theme=sous_theme, distance_embeddings=distance)
    row["contre_exemple_mieux_classe"] = "false"
    row.update(fields)
    return row


def desired(couples, jeux=("j1", "j2")):
    return {
        "Organisations": Desired(
            ["id_organisation", "nom"], [{"id_organisation": "o1", "nom": "Org"}]
        ),
        "Jeux": Desired(
            ["id_jeu", "titre", "organisation"],
            [{"id_jeu": j, "titre": f"Jeu {j}", "organisation": "o1"} for j in jeux],
        ),
        "Ontologie": Desired(
            ["id_sous_theme", "sous_theme_label"],
            [
                {"id_sous_theme": "t/a", "sous_theme_label": "A"},
                {"id_sous_theme": "t/b", "sous_theme_label": "B"},
            ],
        ),
        "Rattachements": Desired(COUPLE_COLUMNS, couples),
    }


def make_grist(text_keys=False):
    """Document dont les colonnes ont été créées à la main (docs/grist.md),
    avec ses empreintes en base (`grist.store`)."""
    grist = FakeGrist()
    grist.store = FakePushStore()
    for spec in SPECS:
        names = required_columns(spec, desired([])[spec.id].columns)
        grist.add_table(
            spec.id,
            {n: f"Ref:{spec.refs[n]}" if n in spec.refs else "Any" for n in names},
        )
    grist.add_columns("Rattachements", {"validation": "Choice"})
    if text_keys:  # document importé de CSV : clés en texte, sans référence
        for table, name in [
            ("Jeux", "organisation"),
            ("Rattachements", "jeu"),
            ("Rattachements", "sous_theme"),
        ]:
            grist.data[table]["columns"][name] = GristColumn(name, "Text")
    return grist


def run(grist, data, **options):
    options.setdefault("max_removals", 100)
    options.setdefault("max_ratio", 0.5)
    return push(grist, grist.store, SPECS, data, "validation", today=TODAY, **options)


def couples_in(grist):
    """Rattachements de Grist par (id jeu, id sous-thème)."""
    jeux = {r["id"]: r["id_jeu"] for r in grist.rows("Jeux")}
    themes = {r["id"]: r["id_sous_theme"] for r in grist.rows("Ontologie")}
    return {
        (jeux[r["jeu"]], themes[r["sous_theme"]]): r
        for r in grist.rows("Rattachements")
    }


BASE = [couple("j1", "t/a"), couple("j1", "t/b"), couple("j2", "t/a")]


def test_first_push_adds_rows_with_resolved_references():
    grist = make_grist()

    run(grist, desired(BASE))

    jeux = {r["id_jeu"]: r for r in grist.rows("Jeux")}
    organisation = grist.rows("Organisations")[0]["id"]
    assert jeux["j1"]["organisation"] == organisation
    couples = couples_in(grist)
    assert set(couples) == {("j1", "t/a"), ("j1", "t/b"), ("j2", "t/a")}
    assert all(r["apparu_le"] == TODAY for r in couples.values())


def test_second_push_writes_nothing():
    grist = make_grist()
    run(grist, desired(BASE))
    grist.writes.clear()

    plans = run(grist, desired(BASE))

    assert grist.writes == []
    assert all(plan.empty for plan in plans.values())


def test_only_changed_rows_are_updated():
    grist = make_grist()
    run(grist, desired(BASE))
    grist.writes.clear()

    changed = [couple("j1", "t/a", distance="0.35"), *BASE[1:]]
    run(grist, desired(changed))

    assert grist.writes == [("update", "Rattachements", 1)]
    assert couples_in(grist)[("j1", "t/a")]["distance_embeddings"] == "0.35"


def test_vanished_couple_validated_is_kept_obsolete_unvalidated_is_deleted():
    grist = make_grist()
    run(grist, desired(BASE))
    validated = couples_in(grist)[("j1", "t/a")]["id"]
    grist.set("Rattachements", validated, validation="accepté")

    run(grist, desired([couple("j2", "t/a")]))

    couples = couples_in(grist)
    assert set(couples) == {("j1", "t/a"), ("j2", "t/a")}
    assert couples[("j1", "t/a")]["obsolete_le"] == TODAY
    assert couples[("j2", "t/a")].get("obsolete_le") is None


def test_obsolete_couple_back_in_results_is_reactivated():
    grist = make_grist()
    run(grist, desired(BASE))
    grist.set(
        "Rattachements", couples_in(grist)[("j1", "t/a")]["id"], validation="rejeté"
    )
    run(grist, desired(BASE[1:]))

    run(grist, desired(BASE))

    assert couples_in(grist)[("j1", "t/a")]["obsolete_le"] is None


def test_parent_row_referenced_by_kept_couple_is_not_deleted():
    grist = make_grist()
    run(grist, desired(BASE))
    grist.set(
        "Rattachements", couples_in(grist)[("j1", "t/a")]["id"], validation="accepté"
    )

    # j1 supprimé de data.gouv.fr ; son rattachement validé reste, donc j1 aussi
    run(grist, desired([couple("j2", "t/a")], jeux=("j2",)))

    assert {r["id_jeu"] for r in grist.rows("Jeux")} == {"j1", "j2"}

    # plus rien ne référence j1 une fois la validation retirée
    grist.set("Rattachements", couples_in(grist)[("j1", "t/a")]["id"], validation=None)
    run(grist, desired([couple("j2", "t/a")], jeux=("j2",)))

    assert {r["id_jeu"] for r in grist.rows("Jeux")} == {"j2"}


def test_guard_blocks_mass_removals_unless_forced():
    grist = make_grist()
    run(grist, desired(BASE))
    grist.writes.clear()

    with pytest.raises(GuardError, match="Rattachements : 2 lignes retirées"):
        run(grist, desired(BASE[:1]), max_removals=1, max_ratio=0)
    assert grist.writes == []

    run(grist, desired(BASE[:1]), max_removals=1, max_ratio=0, force=True)
    assert set(couples_in(grist)) == {("j1", "t/a")}


def test_dry_run_writes_nothing():
    grist = make_grist()

    plans = run(grist, desired(BASE), dry_run=True)

    assert grist.writes == []
    assert len(plans["Rattachements"].adds) == 3


def test_dry_run_reports_guard_without_raising(capsys):
    grist = make_grist()
    run(grist, desired(BASE))
    grist.writes.clear()

    plans = run(grist, desired(BASE[:1]), max_removals=1, max_ratio=0, dry_run=True)

    assert "Push Grist bloqué" in capsys.readouterr().out
    assert len(plans["Rattachements"].deletes) == 2
    assert grist.writes == []


def test_initial_push_leaves_apparu_le_empty():
    grist = make_grist()

    run(grist, desired(BASE), initial=True)

    assert all(r["apparu_le"] is None for r in couples_in(grist).values())


def test_text_keys_without_reference_columns():
    grist = make_grist(text_keys=True)
    run(grist, desired(BASE))
    grist.writes.clear()

    run(grist, desired(BASE[:2]))

    rows = grist.rows("Rattachements")
    assert {(r["jeu"], r["sous_theme"]) for r in rows} == {("j1", "t/a"), ("j1", "t/b")}
    assert grist.writes == [("delete", "Rattachements", 1)]


def test_lost_digests_rows_are_updated_once():
    grist = make_grist()
    run(grist, desired(BASE))
    grist.store = FakePushStore()  # reset-db, ou document importé avant le suivi
    grist.writes.clear()

    run(grist, desired(BASE))
    run(grist, desired(BASE))

    assert ("add", "Rattachements", 3) not in grist.writes
    assert ("update", "Rattachements", 3) in grist.writes
    assert len(grist.writes) == 4  # une mise à jour par table, une seule fois


def test_row_deleted_in_grist_is_added_back():
    grist = make_grist()
    run(grist, desired(BASE))
    first = grist.rows("Rattachements")[0]["id"]
    grist.delete_records("Rattachements", [first])
    grist.writes.clear()

    run(grist, desired(BASE))

    assert grist.writes == [("add", "Rattachements", 1)]
    assert len(couples_in(grist)) == 3


def test_duplicate_keys_are_left_untouched():
    grist = make_grist()
    run(grist, desired(BASE))
    first = grist.rows("Rattachements")[0]
    grist.add_records("Rattachements", [{k: v for k, v in first.items() if k != "id"}])
    grist.writes.clear()

    plans = run(grist, desired(BASE))

    assert plans["Rattachements"].duplicates == 1
    assert grist.writes == []


def test_schema_problems_block_the_push():
    grist = make_grist()
    del grist.data["Rattachements"]["columns"]["validation"]
    grist.data["Jeux"]["columns"]["titre"] = GristColumn(
        "titre", "Text", is_formula=True
    )

    with pytest.raises(SchemaError) as erreur:
        run(grist, desired(BASE))

    assert "Rattachements.validation" in str(erreur.value)
    assert "Jeux.titre : colonne formule" in str(erreur.value)
    assert grist.writes == []


@pytest.mark.parametrize(
    "count, previous, blocked",
    [(1000, None, False), (960, 1000, False), (949, 1000, True), (1200, 1000, False)],
)
def test_check_export_count(count, previous, blocked):
    if blocked:
        with pytest.raises(GuardError):
            check_export_count(count, previous, 0.95)
    else:
        check_export_count(count, previous, 0.95)


def test_broken_reference_is_replaced():
    grist = make_grist()
    run(grist, desired(BASE))
    broken = grist.rows("Rattachements")[0]["id"]
    grist.set("Rattachements", broken, jeu=6.86e23)  # id tout en chiffres lu comme un nombre
    grist.writes.clear()

    run(grist, desired(BASE))

    assert grist.writes == [("add", "Rattachements", 1), ("delete", "Rattachements", 1)]
    assert len(couples_in(grist)) == 3
