"""Infrastructure testable sans base ni réseau : lecture des exports."""

import pytest

from catalogue_mobi.infra_catalog import latest_export_urls
from catalogue_mobi.infra_csv import read_resource_stats
from catalogue_mobi.infra_grist import decode_cell


def _resource(title, fmt="csv"):
    return {"title": title, "format": fmt, "url": f"https://static/{title}"}


def test_latest_export_urls_takes_most_recent_of_each_export():
    resources = [
        _resource("export-dataset-20261116-055149.csv"),
        _resource("export-dataset-20261117-055149.csv"),
        _resource("export-dataservice-20261117-061516.csv"),
        _resource("export-reuse-20261117-061003.csv"),
        _resource("export-discussion-20261117-060712.csv"),  # pas suivi
        _resource("export-organization-20261117-061335.csv"),
        _resource("export-resource-20261117-060441.csv"),
    ]

    assert latest_export_urls(resources) == {
        "export-dataset.csv": "https://static/export-dataset-20261117-055149.csv",
        "export-dataservice.csv": "https://static/export-dataservice-20261117-061516.csv",
        "export-reuse.csv": "https://static/export-reuse-20261117-061003.csv",
        "export-organization.csv": "https://static/export-organization-20261117-061335.csv",
        "export-resource.csv": "https://static/export-resource-20261117-060441.csv",
    }


def test_latest_export_urls_fails_if_an_export_is_missing():
    with pytest.raises(RuntimeError):
        latest_export_urls([_resource("export-dataset-20261117-055149.csv")])


def test_read_resource_stats(tmp_path):
    path = tmp_path / "export-resource.csv"
    header = '"dataset.id";"title";"modified";"harvest.modified_at";"schema_name";"extras"\n'
    path.write_text(
        header
        + '"a";"r1";"2026-11-13T15:23:14";"";"etalab/schema-irve-statique";"{}"\n'
        + '"a";"r2\nsur deux lignes";"2026-11-15T08:00:00.123000";"";"";""\n'
        + '"a";"r3";"2026-01-01T00:00:00";"";"etalab/schema-irve-dynamique";"{}"\n'
        + '"b";"r4";"";"";"";""\n'
        # moissonnée : la date du moissonnage prime sur `modified`
        + '"c";"r5";"2026-11-17T00:00:00";"2023-06-29T00:00:00+00:00";"";"{}"\n'
        # fichier distant : la date détectée par l'analyse prime sur `modified`
        + '"d";"r6";"2026-11-17T00:00:00";"";"";'
        + '"{""analysis:last-modified-at"": ""2025-02-03T04:05:06Z""}"\n'
    )

    stats = sorted(read_resource_stats(path), key=lambda r: r["id"])

    assert stats == [
        {
            "id": "a",
            "last_update": "2026-11-15T08:00:00",
            "schemas": "etalab/schema-irve-dynamique,etalab/schema-irve-statique",
        },
        {"id": "b", "last_update": None, "schemas": None},
        {"id": "c", "last_update": "2023-06-29T00:00:00", "schemas": None},
        {"id": "d", "last_update": "2025-02-03T04:05:06", "schemas": None},
    ]


@pytest.mark.parametrize(
    "value, expected",
    [
        ({"type": "Buffer", "data": [105, 0, 0, 0, 0]}, 0),  # référence vide encodée
        ({"type": "Buffer", "data": [105, 7, 1, 0, 0]}, 263),
        ({"type": "Buffer", "data": [91, 1, 2]}, b"[\x01\x02"),  # autre encodage : brut
        (12, 12),
        ("texte", "texte"),
        (None, None),
    ],
)
def test_decode_cell(value, expected):
    assert decode_cell(value) == expected


def test_progress_prints_every_n_rows_and_at_end(capsys, monkeypatch):
    from catalogue_mobi import infra_grist

    monkeypatch.setattr(infra_grist, "GRIST_PROGRESS_ROWS", 1000)
    progress = infra_grist._Progress("Jeux", "ajouts", 2500)
    for _ in range(5):
        progress.advance(500)
    progress.end()

    lines = capsys.readouterr().out.splitlines()
    assert [line.split(" (")[0] for line in lines] == [
        "Jeux : ajouts 1000/2500 lignes",
        "Jeux : ajouts 2000/2500 lignes",
        "Jeux : ajouts 2500/2500 lignes",
    ]


RESOURCES = [
    _resource("export-dataset-20261117-055149.csv"),
    _resource("export-dataservice-20261117-061516.csv"),
    _resource("export-reuse-20261117-061003.csv"),
    _resource("export-organization-20261117-061335.csv"),
    _resource("export-resource-20261117-060441.csv"),
]
PREVIOUS = {"nb_jeux_export": 100, "nb_api_export": 20, "nb_reutilisations_export": 50}


def fake_downloads(monkeypatch, dataset_rows=96, api_rows=20, reuse_rows=50):
    from catalogue_mobi import infra_catalog

    def download(url, path):
        rows = 1
        for prefix, n in [
            ("export-dataset-", dataset_rows),
            ("export-dataservice-", api_rows),
            ("export-reuse-", reuse_rows),
        ]:
            if prefix in url:
                rows = n
        path.write_text("id\n" + "".join(f"{i}\n" for i in range(rows)))

    monkeypatch.setattr(infra_catalog, "get_json", lambda url: {"resources": RESOURCES})
    monkeypatch.setattr(infra_catalog, "download", download)


def test_fetch_catalog_accepts_export_and_replaces_files(tmp_path, monkeypatch):
    from catalogue_mobi.infra_catalog import fetch_catalog

    fake_downloads(monkeypatch)

    assert fetch_catalog(tmp_path, previous_counts=PREVIOUS) == {
        "nb_jeux_export": 96,
        "nb_api_export": 20,
        "nb_reutilisations_export": 50,
    }
    assert (tmp_path / "export-dataset.csv").read_text().count("\n") == 97


def test_fetch_catalog_first_run_has_no_reference(tmp_path, monkeypatch):
    from catalogue_mobi.infra_catalog import fetch_catalog

    fake_downloads(monkeypatch, api_rows=1)

    assert fetch_catalog(tmp_path, previous_counts={"nb_api_export": None})[
        "nb_api_export"
    ] == 1


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize(
    "truncated",
    [{"dataset_rows": 94}, {"api_rows": 0}, {"reuse_rows": 47}],
    ids=["jeux", "api", "reutilisations"],
)
def test_fetch_catalog_truncated_export_keeps_old_files_unless_forced(
    tmp_path, monkeypatch, force, truncated
):
    from catalogue_mobi.guards import GuardError
    from catalogue_mobi.infra_catalog import fetch_catalog

    for name in ("export-dataset.csv", "export-dataservice.csv", "export-reuse.csv"):
        (tmp_path / name).write_text("ancien")
    fake_downloads(monkeypatch, **truncated)

    if force:
        fetch_catalog(tmp_path, previous_counts=PREVIOUS, force=True)
        assert (tmp_path / "export-dataset.csv").read_text() != "ancien"
    else:
        with pytest.raises(GuardError):
            fetch_catalog(tmp_path, previous_counts=PREVIOUS)
        # un export refusé : tous les anciens fichiers restent
        for name in ("export-dataset.csv", "export-dataservice.csv", "export-reuse.csv"):
            assert (tmp_path / name).read_text() == "ancien"


def test_get_json_waits_retry_after_then_gives_up(monkeypatch):
    import urllib.error
    from email.message import Message

    from catalogue_mobi import infra_http

    def saturated(request, timeout):
        headers = Message()
        headers["Retry-After"] = "30"
        raise urllib.error.HTTPError(request.full_url, 429, "Too Many", headers, None)

    sleeps = []
    monkeypatch.setattr(infra_http.urllib.request, "urlopen", saturated)
    monkeypatch.setattr(infra_http.time, "sleep", sleeps.append)

    with pytest.raises(infra_http.ApiUnavailable):
        infra_http.get_json("https://api/search", retries=4)
    assert sleeps == [30, 30, 30, 30]  # l'attente demandée, pas plus


def test_get_json_backoff_is_capped(monkeypatch):
    import urllib.error

    from catalogue_mobi import infra_http

    def down(request, timeout):
        raise urllib.error.URLError("coupure")

    sleeps = []
    monkeypatch.setattr(infra_http.urllib.request, "urlopen", down)
    monkeypatch.setattr(infra_http.time, "sleep", sleeps.append)

    with pytest.raises(infra_http.ApiUnavailable):
        infra_http.get_json("https://api/search", retries=8)
    assert sleeps == [1, 2, 4, 8, 16, 32, 60, 60]
