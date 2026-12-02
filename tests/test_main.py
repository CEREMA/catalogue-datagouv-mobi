"""Journal des runs de `update` : statut et étape en échec."""

from argparse import Namespace

import pytest

from catalogue_mobi import main
from catalogue_mobi.guards import GuardError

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
            step("fetch", 1000),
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

    assert record == {"nb_jeux_export": 1000, **PUSH_COUNTS, "statut": statut}


def test_update_blocked_by_guard_keeps_accepted_export(monkeypatch):
    record = run_update(monkeypatch, failing="push-grist", error=GuardError("trop"))

    assert record == {
        "nb_jeux_export": 1000,  # export accepté : nouvelle référence de `fetch`
        "statut": "bloqué",
        "etape_en_echec": "push-grist",
        "message": "trop",
    }


def test_update_blocked_fetch_has_no_export_count(monkeypatch):
    record = run_update(monkeypatch, failing="fetch", error=GuardError("tronqué"))

    assert record["statut"] == "bloqué"
    assert "nb_jeux_export" not in record  # la référence reste le dernier accepté


def test_update_error_records_failed_step(monkeypatch):
    record = run_update(monkeypatch, failing="embed", error=RuntimeError("boum"))

    assert record["statut"] == "erreur"
    assert record["etape_en_echec"] == "embed"
    assert record["message"] == "RuntimeError: boum"
