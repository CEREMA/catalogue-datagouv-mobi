"""Garde-fous du pipeline automatique : bloquer plutôt qu'appliquer un
changement massif suspect (export data.gouv.fr tronqué, suppressions en
masse dans Grist). `--force` passe outre, une fois, explicitement."""


class GuardError(RuntimeError):
    """Un garde-fou s'est déclenché : rien n'a été appliqué."""


def check_export_count(
    count: int, previous: int | None, min_ratio: float, export: str = "des jeux"
) -> None:
    """Refuse un export qui compte nettement moins de lignes que le dernier
    export accepté (`previous`, None au premier run)."""
    if previous and count < min_ratio * previous:
        raise GuardError(
            f"Export {export} refusé : {count} lignes contre {previous} au dernier "
            f"export accepté (minimum {min_ratio:.0%})."
        )
