"""Mode simplifié : un réglage par utilisateur qui masque les écrans « expert » du menu et de l'accueil.

Périmètre validé par Fabien le 2026-12-20 (document « Périmètre du mode simplifié ») : on garde ce dont a besoin un bailleur
débutant en location nue, en direct ou en SCI à l'IR (biens, locataires, baux, loyers, relocation, factures, 2044/2072,
déclaration de revenus, relevé de banque, agences de gestion, simulations). Le LMNP, les sociétés à l'IS, la courte durée,
la clôture comptable et les outils d'analyse passent en « expert ».

Masquer n'est pas interdire : les pages restent accessibles par leur adresse, et l'utilisateur rebascule en mode complet
d'un clic (bas du menu). Toute nouvelle entrée de menu est « simple » par défaut : l'ajouter ici si elle est experte.
"""

# Liens masqués, par libellé : sous-liens du menu en 6 rubriques et liens de la page Paramètres. Ceux réservés aux
# administrateurs restent visibles pour eux.
SOUS_LIENS_EXPERTS = {
    "Courte durée", "Ma maison", "Plus-value", "Suivi des encaissements", "Syndics", "Toutes les déclarations", "Revue des comptes", "Juridique", "Contrôle conciergerie", "Trésorerie",
    "Connexion à la banque", "Règles de rapprochement", "Modèles location", "Documents annexes", "Modèles d'annonces",
    "Liste des champs", "Sites utiles", "Contrôles", "Balles", "Toutes les tables",
}
# blocs de l'accueil masqués, et données masquées dans les blocs restants (Comptabilité à faire, Actions rapides)
BLOCS_EXPERTS = {"tresorerie"}
DONNEES_EXPERTES = {"justificatifs", "soldes", "lcd_import", "reservation"}

_CACHE = "_mode_simplifie"


def actif(user):
    """L'utilisateur a-t-il choisi le mode simplifié ? (lu une fois par requête)"""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if not hasattr(user, _CACHE):
        from patrimoine.models import PreferencesAffichage

        setattr(user, _CACHE, PreferencesAffichage.objects.filter(utilisateur=user, mode_simplifie=True).exists())
    return getattr(user, _CACHE)


def regler(user, simplifie):
    from patrimoine.models import PreferencesAffichage

    PreferencesAffichage.objects.update_or_create(utilisateur=user, defaults={"mode_simplifie": bool(simplifie)})
    setattr(user, _CACHE, bool(simplifie))
