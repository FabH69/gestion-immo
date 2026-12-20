"""Page Paramètres : tout ce qui se règle une fois, rangé en 4 cartes (Mon compte, Mes documents, Envois et
automatisations, Mes données) et un bloc « Avancé » replié. Chaque lien suit les droits de l'utilisateur ; en mode
simplifié, les liens experts (mode_simple.SOUS_LIENS_EXPERTS) sont masqués. Une carte sans lien disparaît."""

ADMIN = "admin"

# (code, titre, phrase, icône, [(libellé, nom d'url, droit)])
CARTES = [
    ("compte", "Mon compte", "Qui se connecte et comment.", "personne", [
        ("Mon profil", "profil", ADMIN), ("Mot de passe", "admin:password_change", None),
        ("Utilisateurs et droits", "admin:auth_user_changelist", ADMIN)]),
    ("documents", "Mes documents", "Les modèles qui servent à remplir baux, courriers et annonces.", "word", [
        ("Modèles location", "admin:patrimoine_modeledocument_changelist", "outils"),
        ("Documents annexes", "admin:patrimoine_documentannexe_changelist", "outils"),
        ("Modèles d'annonces", "admin:patrimoine_modeleannonce_changelist", "outils")]),
    ("envois", "Envois et automatisations", "Ce que l'appli envoie ou prépare pour vous.", "mail", [
        ("Envois automatiques", "envois_automatiques", ADMIN),
        ("Tâches entrée / sortie", "admin:patrimoine_tachepardefaut_changelist", ADMIN),
        ("Sites utiles", "admin:patrimoine_siteutile_changelist", "outils")]),
    ("donnees", "Mes données", "Importer et sauvegarder.", "donnees", [
        ("Import Excel", "import_excel", "biens"), ("Sauvegardes", "sauvegardes", ADMIN)]),
]
# repliés en bas de la page : rarement utiles, ou outils à part (Balles, articles du blog)
AVANCE = [("Liste des champs", "liste_champs", "outils"), ("Toutes les tables", "toutes_les_tables", None),
          ("Contrôles", "controles", "outils"), ("Balles", "balles:accueil", "balles"),
          ("Articles du blog", "admin:blog_article_changelist", ADMIN)]


def _permis(user, acces, simple, libelle, droit):
    from patrimoine import mode_simple

    admin = bool(user is not None and user.is_superuser)
    if droit == ADMIN:
        return admin
    if simple and libelle in mode_simple.SOUS_LIENS_EXPERTS:
        return False
    return droit is None or bool(acces.get(droit))


def _url(nom, user):
    from django.urls import reverse

    if nom == "profil":
        return reverse("admin:auth_user_change", args=[user.pk])
    return reverse(nom)


def cartes(user, acces, simple, avec_pastilles=False):
    """Cartes visibles, chacune avec ses liens ; la dernière, « avance », est la liste repliée."""
    res = []
    for code, titre, phrase, ico, liens in CARTES + [("avance", "Avancé", "", "", AVANCE)]:
        visibles = [{"libelle": l, "url": _url(n, user), "pastille": None} for l, n, d in liens if _permis(user, acces, simple, l, d)]
        if visibles:
            res.append({"code": code, "titre": titre, "phrase": phrase, "icone": ico, "liens": visibles})
    if avec_pastilles:
        for carte in res:
            for lien in carte["liens"]:
                lien["pastille"] = _pastille(lien["libelle"], user)
    return res


def _pastille(libelle, user):
    """Petit état à droite du lien : (texte, couleur) ou None."""
    if libelle == "Utilisateurs et droits":
        from django.contrib.auth.models import User

        return (str(User.objects.filter(is_active=True).count()), "gris")
    if libelle == "Modèles location":
        n = sum(len(m["inconnus"]) for m in etat_modeles())
        return (f"{n} champ{'s' if n > 1 else ''} à vérifier", "orange") if n else None
    if libelle == "Envois automatiques":
        from patrimoine import envois_auto
        from patrimoine.models import ParametresMail

        if not ParametresMail.objects.exists():
            return ("Gmail à connecter", "gris")
        n = envois_auto.a_valider().count()
        return (f"{n} à valider", "orange") if n else None
    if libelle == "Sauvegardes":
        from datetime import datetime

        from patrimoine import sauvegarde

        try:
            fichiers = sauvegarde.liste()
        except OSError:
            return None
        if fichiers:
            return (f"dernière le {datetime.fromtimestamp(fichiers[0].stat().st_mtime):%d/%m à %H:%M}", "gris")
    if libelle == "Contrôles":
        from patrimoine import controles

        n = controles.nombre_a_traiter(user)
        return (str(n), "orange") if n else None
    return None


def etat_modeles():
    """Modèles de location actifs et leurs champs inconnus (lus dans le fichier Word)."""
    from django.contrib import admin

    from patrimoine.models import ModeleDocument

    modele_admin = admin.site._registry[ModeleDocument]
    res = []
    for m in ModeleDocument.objects.filter(actif=True):
        noms, inconnus = modele_admin._champs(m)
        res.append({"modele": m, "inconnus": inconnus or []})
    return res
