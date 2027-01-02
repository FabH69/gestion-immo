"""Guide de première connexion : une fenêtre de bienvenue en 3 écrans, puis la carte « Vos premiers pas » sur l'accueil tant
que l'installation n'est pas finie, et une visite rapide en bulles à la demande.

Rien de nouveau en base : l'avancement du guide est rangé dans les préférences de l'accueil de l'utilisateur
(PreferencesAccueil.reglages["guide"]). Les étapes se cochent toutes seules d'après les données (un bien, un bail, un compte
bancaire, un envoi automatique réglé).

La fenêtre s'ouvre seule à un utilisateur qui n'a jamais vu le guide et dont l'espace est vide (aucun bien) : un utilisateur
qui a déjà des données ne la voit pas, mais la retrouve par « Aide · revoir le guide » en bas du menu.
"""

from django.urls import reverse
from django.utils import timezone

NOUVEAU, EN_COURS, MASQUE = "nouveau", "en_cours", "masque"

# Écran « Parlez-nous de vous » : (code, titre, précision, mode simplifié proposé)
PROFILS = [
    ("direct", "En direct, logement vide", "location nue, revenus fonciers", True),
    ("sci", "Via une SCI", "SCI à l'impôt sur le revenu", True),
    ("meuble", "En meublé", "LMNP, courte durée", False),
    ("pas_encore", "Pas encore", "je prépare mon premier achat", True),
]
LOGEMENTS = [("1", "1"), ("2-5", "2 à 5"), ("6-15", "6 à 15"), ("16+", "Plus de 15")]

# Visite rapide : (libellé de l'entrée du menu à mettre en avant, titre, texte)
VISITE = [
    ("Biens et lots", "Vos biens et leurs lots",
     "Tout commence ici : un immeuble ou une maison = un bien, chaque appartement ou garage loué = un lot. "
     "Les locataires, baux et loyers se rattachent ensuite au lot."),
    ("Baux", "Les baux",
     "Un bail relie un locataire à un lot. Dès qu'il est enregistré, les loyers de chaque mois se créent tout seuls, "
     "avec la révision annuelle et les documents (bail, état des lieux, quittances)."),
    ("Loyers", "Les loyers du mois",
     "Qui a payé, qui est en retard. « Encaisser le mois » note les paiements en un clic ; la pastille rouge compte "
     "les loyers en retard."),
    ("Mes dossiers", "Votre comptabilité",
     "Un dossier par propriétaire et par année : factures, intérêts d'emprunt et loyers sont rassemblés pour préparer "
     "la déclaration (2044 en direct, 2072 pour une SCI)."),
    ("Tableau de bord", "Votre tableau de bord",
     "Chaque matin, ce qui demande votre attention : impayés, révisions, rappels. « Personnaliser l'accueil » range "
     "les blocs comme vous voulez."),
]


def _preferences(user):
    from patrimoine.models import PreferencesAccueil

    return PreferencesAccueil.objects.filter(utilisateur=user).first()


def etat(user):
    """Avancement du guide de l'utilisateur : {"etat": nouveau / en_cours / masque, "profil", "logements", …}."""
    p = _preferences(user) if user is not None and user.is_authenticated else None
    guide = (p.reglages or {}).get("guide") if p else None
    return dict(guide) if isinstance(guide, dict) else {"etat": NOUVEAU}


def enregistrer(user, **valeurs):
    from patrimoine.models import PreferencesAccueil

    p, _ = PreferencesAccueil.objects.get_or_create(utilisateur=user, defaults={"reglages": {}})
    reglages = dict(p.reglages or {})
    reglages["guide"] = {**etat(user), **valeurs, "modifie_le": timezone.now().isoformat(timespec="seconds")}
    p.reglages = reglages
    p.save(update_fields=["reglages", "modifie_le"])


def espace_vide():
    from patrimoine.models import Bien

    return not Bien.objects.exists()


def ouvrir_bienvenue(user):
    """La fenêtre de bienvenue s'ouvre seule : guide jamais vu et espace encore vide."""
    return etat(user).get("etat") == NOUVEAU and espace_vide()


def etapes(user, droits):
    """Les 5 premiers pas, cochés d'après les données. Une étape que l'utilisateur n'a pas le droit de faire est retirée."""
    from patrimoine.models import Bail, Bien, CompteBancaire
    from patrimoine.models.location import ENVOIS_BAIL

    d = droits or {}
    lignes = [{"code": "compte", "titre": "Créer mon compte", "texte": "C'est fait !", "fait": True}]
    if d.get("biens") == "modification":
        lignes.append({"code": "bien", "titre": "Ajouter mon premier bien", "duree": "2 min", "bouton": "Ajouter un bien",
                       "texte": "Adresse, type et lots (un appartement, un garage…)",
                       "url": reverse("admin:patrimoine_bien_add"), "fait": Bien.objects.exists()})
    if d.get("baux") == "modification":
        lignes.append({"code": "bail", "titre": "Ajouter mon locataire et son bail", "duree": "3 min", "bouton": "Ajouter un bail",
                       "texte": "Le locataire se crée avec le bail ; les loyers de chaque mois se créent tout seuls",
                       "url": reverse("admin:patrimoine_bail_add"), "fait": Bail.objects.exists()})
    if d.get("loyers") == "modification":
        lignes.append({"code": "banque", "titre": "Ajouter mon compte bancaire", "duree": "2 min", "bouton": "Ajouter un compte",
                       "texte": "Pour suivre les loyers reçus et importer vos relevés", "facultatif": True,
                       "url": reverse("admin:patrimoine_comptebancaire_add"), "fait": CompteBancaire.objects.exists()})
    if d.get("admin"):
        envoi_regle = any(Bail.objects.exclude(**{f"{c}_auto": "eteint"}).exists() for c in ENVOIS_BAIL)
        lignes.append({"code": "envois", "titre": "Choisir mes envois automatiques", "duree": "1 min", "bouton": "Choisir",
                       "texte": "Quittance chaque mois, relance en cas de retard",
                       "url": reverse("envois_automatiques"), "fait": envoi_regle})
    prochaine = next((l for l in lignes if not l["fait"]), None)
    for i, l in enumerate(lignes, 1):
        l["numero"] = i
        l["en_cours"] = l is prochaine
    return lignes


def carte(user, droits):
    """Données de la carte « Vos premiers pas », ou None quand elle n'a pas à s'afficher."""
    guide = etat(user)
    if guide.get("etat") != EN_COURS:
        return None
    lignes = etapes(user, droits)
    faits = sum(1 for l in lignes if l["fait"])
    if lignes and faits == len(lignes) and not guide.get("revu"):
        return None  # guide terminé : la carte s'efface seule (elle ne revient que par « Aide · revoir le guide »)
    return {"etapes": lignes, "faits": faits, "total": len(lignes), "fini": faits == len(lignes),
            "pourcentage": round(100 * faits / len(lignes)) if lignes else 100}


def visite(droits):
    """Bulles de la visite rapide (les entrées du menu que l'utilisateur ne voit pas sont sautées par le navigateur)."""
    return [{"entree": entree, "titre": titre, "texte": texte} for entree, titre, texte in VISITE]
