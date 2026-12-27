"""Sauvegardes : un fichier zip avec la base de données, les photos (media) et les pièces privées.

Trois sortes de sauvegardes, reconnues à leur nom, chacune avec sa règle de nettoyage :
- « jour » : celle de chaque nuit (VPS) ou de la première page après 24 h (PythonAnywhere). On garde la plus récente
  de chacun des SAUVEGARDES_JOURS derniers jours, plus la plus récente de chacune des SAUVEGARDES_SEMAINES dernières
  semaines ;
- « maj » : faite juste avant chaque mise à jour de l'appli (sudo kozilou-maj). On garde les SAUVEGARDES_MAJ dernières ;
- « manuelle » : bouton de Paramètres › Sauvegardes (elle est téléchargée). On garde les SAUVEGARDES_MANUELLES dernières.
Les sauvegardes d'avant cette règle (nom sans sorte) ne sont jamais effacées toutes seules : la page Paramètres ›
Sauvegardes propose de les nettoyer avec la règle « jour », sur un clic.
"""
import sqlite3
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path

from django.conf import settings

INTERVALLE = 24 * 3600
PREFIXE = "sauvegarde-gestion-immo-"
SORTES = {"jour": "Du jour", "maj": "Avant mise à jour", "manuelle": "Manuelle"}
ANCIENNE = "ancienne"  # nom d'avant la règle : sauvegarde-gestion-immo-AAAA-MM-JJ-…


def dossier():
    d = Path(getattr(settings, "SAUVEGARDES_ROOT", settings.BASE_DIR / "sauvegardes"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def liste():
    """Sauvegardes présentes sur le serveur, la plus récente d'abord."""
    return sorted(dossier().glob(PREFIXE + "*.zip"), key=lambda f: f.stat().st_mtime, reverse=True)


def sorte(fichier):
    reste = Path(fichier).name[len(PREFIXE):]
    for s in SORTES:
        if reste.startswith(s + "-"):
            return s
    return ANCIENNE


def regles():
    def n(nom, defaut):
        return max(0, int(getattr(settings, nom, defaut)))
    return {"jours": max(1, n("SAUVEGARDES_JOURS", 7)), "semaines": n("SAUVEGARDES_SEMAINES", 4),
            "maj": max(1, n("SAUVEGARDES_MAJ", 2)), "manuelles": max(1, n("SAUVEGARDES_MANUELLES", 2))}


def _a_effacer(entrees, sorte_visee):
    """entrees : (chemin ou None, sorte, datetime). Renvoie les chemins de la sorte visée à effacer selon sa règle."""
    r = regles()
    du_type = sorted([e for e in entrees if e[1] == sorte_visee], key=lambda e: e[2], reverse=True)
    if sorte_visee in ("maj", "manuelle"):
        garder = r["maj"] if sorte_visee == "maj" else r["manuelles"]
        return [e[0] for e in du_type[garder:] if e[0] is not None]
    # « jour » (et anciennes, sur demande) : la plus récente de chaque jour sur N jours + de chaque semaine sur M semaines
    gardees, jours, semaines = set(), [], []
    for e in du_type:
        jour, semaine = e[2].date(), e[2].isocalendar()[:2]
        if jour not in jours:
            jours.append(jour)
            if len(jours) <= r["jours"]:
                gardees.add(id(e))
        if semaine not in semaines:
            semaines.append(semaine)
            if len(semaines) <= r["semaines"]:
                gardees.add(id(e))
    return [e[0] for e in du_type if id(e) not in gardees and e[0] is not None]


def _entrees():
    return [(f, sorte(f), datetime.fromtimestamp(f.stat().st_mtime)) for f in liste()]


def nettoyer(sorte_visee, avec_nouvelle=False):
    """Efface les sauvegardes de cette sorte en trop. avec_nouvelle : place faite pour celle qu'on va écrire."""
    entrees = _entrees()
    if avec_nouvelle:
        entrees.append((None, sorte_visee, datetime.now()))
    effacees = _a_effacer(entrees, sorte_visee)
    for f in effacees:
        f.unlink(missing_ok=True)
    return effacees


def anciennes_a_effacer():
    """Sauvegardes d'avant la règle que le bouton « Nettoyer » effacerait (même règle que « jour »)."""
    return _a_effacer(_entrees(), ANCIENNE)


def _ajouter_dossier(archive, racine, nom):
    racine = Path(racine)
    if racine.is_dir():
        for f in sorted(racine.rglob("*")):
            if f.is_file():
                archive.write(f, f"{nom}/{f.relative_to(racine)}")


def creer(sorte_voulue="jour"):
    """Crée une sauvegarde complète, nettoie celles de la même sorte en trop ; renvoie le chemin du zip."""
    if sorte_voulue not in SORTES:
        raise ValueError(sorte_voulue)
    base = f"{PREFIXE}{sorte_voulue}-{datetime.now():%Y-%m-%d-%Hh%M-%S}"
    cible, n = dossier() / f"{base}.zip", 1
    while cible.exists():
        n += 1
        cible = dossier() / f"{base}-{n}.zip"
    temporaire = cible.with_suffix(".tmp")
    for reste in dossier().glob("*.tmp"):  # zip d'une sauvegarde interrompue : place perdue
        reste.unlink(missing_ok=True)
    # place faite avant d'écrire la nouvelle (disque presque plein) : la règle est appliquée en comptant la nouvelle
    nettoyer(sorte_voulue, avec_nouvelle=True)
    # copie de la base dans le dossier des sauvegardes, pas dans /tmp : sur PythonAnywhere, /tmp est petit et partagé
    # (« disk I/O error » quand il est plein)
    with tempfile.TemporaryDirectory(dir=dossier(), ignore_cleanup_errors=True) as tmp:
        # copie cohérente de la base, même si quelqu'un l'utilise au même moment
        copie = Path(tmp) / "db.sqlite3"
        from django.db import connection

        connection.ensure_connection()
        destination = sqlite3.connect(str(copie))
        with destination:
            connection.connection.backup(destination)  # même connexion que l'appli : pas de blocage
        destination.close()
        espaces = _copier_espaces(Path(tmp))
        with zipfile.ZipFile(temporaire, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(copie, "db.sqlite3")
            for chemin in espaces:  # un fichier par espace séparé (leurs photos et pièces sont dans prive/espaces/)
                archive.write(chemin, f"donnees-espaces/{chemin.name}")
            _ajouter_dossier(archive, settings.MEDIA_ROOT, "media")
            _ajouter_dossier(archive, settings.PRIVE_ROOT, "prive")
            archive.writestr("LISEZMOI.txt", (
                "Sauvegarde de Gestion immobilière.\n"
                "db.sqlite3 : toutes les données de l'espace principal et les comptes. donnees-espaces : un fichier par espace séparé.\n"
                "media : photos. prive : pièces d'identité (confidentiel), et photos et pièces des espaces séparés (prive/espaces).\n"
                "Pour restaurer : remplacer db.sqlite3, donnees-espaces, media et prive dans le dossier gestion-immo, puis recharger l'application.\n"))
    temporaire.rename(cible)
    nettoyer(sorte_voulue)
    return cible


def _copier_espaces(tmp):
    """Copie cohérente du fichier de chaque espace séparé ; rend la liste des copies."""
    from django.db import connections

    from espaces import aiguillage

    copies = []
    for nom in aiguillage.tous_les_alias():
        connexion = connections[nom]
        connexion.ensure_connection()
        cible = tmp / f"espace-{aiguillage.id_de(nom)}.sqlite3"
        destination = sqlite3.connect(str(cible))
        with destination:
            connexion.connection.backup(destination)
        destination.close()
        copies.append(cible)
    return copies


_derniere_verification = 0.0


def si_necessaire():
    """Sauvegarde automatique : au plus une vérification par heure, une sauvegarde si la dernière date de plus de 24 h."""
    global _derniere_verification
    maintenant = time.time()
    if maintenant - _derniere_verification < 3600:
        return None
    _derniere_verification = maintenant
    existantes = [f for f in liste() if sorte(f) == "jour"]
    if existantes and maintenant - existantes[0].stat().st_mtime < INTERVALLE:
        return None
    return creer()


class SauvegardeAutomatiqueMiddleware:
    """Déclenche la sauvegarde automatique quand une personne connectée utilise l'application."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, "user", None)
        if getattr(settings, "SAUVEGARDE_AUTO", True) and user is not None and user.is_authenticated and user.is_staff:
            closers = getattr(response, "_resource_closers", None)
            if closers is not None:
                closers.append(_sauvegarder_sans_erreur)  # une fois la page envoyée : la page n'attend pas le zip
            else:
                _sauvegarder_sans_erreur()
        return response


def _sauvegarder_sans_erreur():
    try:
        si_necessaire()
    except Exception:  # une sauvegarde ratée ne doit jamais bloquer l'application
        import logging

        logging.getLogger(__name__).exception("Sauvegarde automatique impossible")
