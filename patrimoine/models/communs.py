"""Outils partagés par les modèles : stockage privé des pièces, chemins de fichiers, calcul de dates."""
import calendar


def stockage_prive():
    """Pièces d'identité, factures… : rangées hors du dossier media public (réglage PRIVE_ROOT), servies seulement par
    l'appli à une personne connectée. Dans un espace séparé, elles vont dans le dossier de cet espace (espaces/stockage.py)."""
    from espaces.stockage import StockagePrive

    return StockagePrive()


def _chemin_piece(instance, nom):
    import secrets

    return f"pieces-identite/{secrets.token_hex(8)}-{nom}"


def _ajouter_mois(d, n):
    mois = d.month - 1 + n
    annee, mois = d.year + mois // 12, mois % 12 + 1
    return d.replace(year=annee, month=mois, day=min(d.day, calendar.monthrange(annee, mois)[1]))
