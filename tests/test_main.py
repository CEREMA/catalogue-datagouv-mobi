"""Journal des runs de `update` : statut et étape en échec."""

from argparse import Namespace

import pytest

from catalogue_mobi import main
from catalogue_mobi.guards import GuardError

EXPORT_COUNTS = {
    "nb_jeux_export": 1000,
    "nb_api_export": 20,
    "nb_reutilisations_export": 50,
}
PUSH_COUNTS = {"nb_jeux": 10, "nb_nouveaux": 2, "nb_modifies": 1}


def run_update(monkeypatch, failing=None, error=None, force=False) -> dict:
    """`update` avec des étapes factices (`failing` lève `error`, qui doit
    remonter) ; retourne la ligne journalisée."""
    journal = []

    def step(name, result=None):
        def func(args, conn):
            if name == failing:
                raise error
            return result

        return name, func

    monkeypatch.setattr(
        main,
        "UPDATE_STEPS",
        [
            step("fetch", EXPORT_COUNTS),
            step("embed"),
            step("attach"),
            step("enrich"),
            step("push-grist", PUSH_COUNTS),
        ],
    )
    monkeypatch.setattr(main, "journal", lambda conn, record: journal.append(record))
    if error is None:
        main.update(Namespace(force=force), conn=None)
    else:
        with pytest.raises(type(error)):
            main.update(Namespace(force=force), conn=None)
    assert len(journal) == 1  # toujours journalisé, même en échec
    return journal[0]


@pytest.mark.parametrize("force, statut", [(False, "ok"), (True, "forcé")])
def test_update_success(monkeypatch, force, statut):
    record = run_update(monkeypatch, force=force)

    assert record == {**EXPORT_COUNTS, **PUSH_COUNTS, "statut": statut}


def test_update_blocked_by_guard_keeps_accepted_export(monkeypatch):
    record = run_update(monkeypatch, failing="push-grist", error=GuardError("trop"))

    assert record == {
        **EXPORT_COUNTS,  # exports acceptés : nouvelles références de `fetch`
        "statut": "bloqué",
        "etape_en_echec": "push-grist",
        "message": "trop",
    }


def test_update_blocked_fetch_has_no_export_count(monkeypatch):
    record = run_update(monkeypatch, failing="fetch", error=GuardError("tronqué"))

    assert record["statut"] == "bloqué"
    # les références restent les derniers exports acceptés
    assert not EXPORT_COUNTS.keys() & record.keys()


def test_update_error_records_failed_step(monkeypatch):
    record = run_update(monkeypatch, failing="embed", error=RuntimeError("boum"))

    assert record["statut"] == "erreur"
    assert record["etape_en_echec"] == "embed"
    assert record["message"] == "RuntimeError: boum"


def test_enrich_keeps_saved_batches_when_api_stays_saturated(monkeypatch, capsys):
    from catalogue_mobi.infra_http import ApiUnavailable

    sirens = [f"{i:09d}" for i in range(120)]
    saved = []

    def lookup(numeros):
        for n in numeros:
            if n == sirens[110]:
                raise ApiUnavailable("API injoignable")
            yield {"siren": n}

    monkeypatch.setattr(main, "SIRENE_SAVE_EVERY", 50)
    monkeypatch.setattr(main, "missing_sirens", lambda conn: sirens)
    monkeypatch.setattr(main, "lookup_sirens", lookup)
    monkeypatch.setattr(main, "save_sirens", lambda conn, rows: saved.extend(rows))
    monkeypatch.setattr(main, "legal_categories", lambda conn: [])
    monkeypatch.setattr(main, "save_classifications", lambda conn, rows: None)
    monkeypatch.setattr(main, "missing_legal_category_labels", lambda conn: [])

    main.enrich(Namespace(), conn=None)  # ne lève pas : le reste au prochain run

    assert len(saved) == 110  # 2 lots complets et le lot en cours
    assert "SIRENE incomplet" in capsys.readouterr().out
