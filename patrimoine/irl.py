"""Indice de référence des loyers (IRL) récupéré tout seul sur l'API de l'Insee.

- Source : série 001515333 de la Banque de données macro-économiques (BDM), API ouverte sans clé
  (https://api.insee.fr/series/BDM/V1/data/SERIES_BDM/001515333, format SDMX/XML, 30 appels par minute).
  Chaque observation donne le trimestre (TIME_PERIOD « 2026-Q3 »), la valeur (OBS_VALUE) et, depuis 2023,
  la date de parution au Journal officiel (DATE_JO). Rien n'est inventé : sans DATE_JO, la date reste vide.
- Appel une fois par jour dans la tâche quotidienne (commande recuperer_irl) et, si besoin, à l'ouverture de la
  page « Réviser le loyer » quand l'indice attendu manque encore.
- L'Insee ne répond pas : rien n'est cassé, les indices déjà connus restent et la saisie à la main reste possible
  (Paramètres › Indices IRL, ou directement sur la page de révision).
- Ne touche jamais aux baux ni aux loyers : la table sert seulement à préremplir ; la révision reste validée à la main."""
import logging
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal, InvalidOperation

from django.utils import timezone

URL_API = "https://api.insee.fr/series/BDM/V1/data/SERIES_BDM/001515333"
MOIS_PUBLICATION = {"T1": 4, "T2": 7, "T3": 10, "T4": 1}  # l'Insee publie vers le 15 du mois qui suit le trimestre
journal = logging.getLogger(__name__)


def lire_sdmx(contenu):
    """Texte SDMX de l'Insee → liste de (annee, trimestre, valeur, date_parution ou None)."""
    racine = ET.fromstring(contenu)
    indices = []
    for obs in racine.iter():
        if not obs.tag.endswith("Obs"):
            continue
        periode = re.fullmatch(r"(\d{4})-Q([1-4])", obs.get("TIME_PERIOD", ""))
        try:
            valeur = Decimal(obs.get("OBS_VALUE", "")).quantize(Decimal("0.01"))
        except InvalidOperation:
            continue
        if not periode:
            continue
        try:
            parution = date.fromisoformat(obs.get("DATE_JO", ""))
        except ValueError:
            parution = None
        indices.append((int(periode.group(1)), f"T{periode.group(2)}", valeur, parution))
    return indices


def telecharger(delai=20):
    requete = urllib.request.Request(URL_API, headers={"Accept": "application/xml", "User-Agent": "gestion-immo"})
    with urllib.request.urlopen(requete, timeout=delai) as reponse:  # noqa: S310 — adresse fixe en https
        return reponse.read()


def enregistrer(indices):
    """Range les indices de l'Insee dans la table ; une valeur saisie à la main est remplacée par celle de l'Insee.
    Renvoie la liste des nouveaux trimestres (libellés)."""
    from .models import IndiceIRL

    nouveaux = []
    for annee, trimestre, valeur, parution in indices:
        existant = IndiceIRL.objects.filter(annee=annee, trimestre=trimestre).first()
        if existant is None:
            IndiceIRL.objects.create(annee=annee, trimestre=trimestre, valeur=valeur, date_parution=parution, source="insee")
            nouveaux.append(f"{trimestre} {annee}")
        elif existant.valeur != valeur or existant.source != "insee" or (parution and parution != existant.date_parution):
            existant.valeur, existant.source = valeur, "insee"
            existant.date_parution = parution or existant.date_parution  # date saisie gardée si l'Insee n'en donne pas
            existant.save()
    return nouveaux


def recuperer(delai=20):
    """Télécharge la série et la range. Renvoie un compte rendu d'une ligne ; lève l'erreur si l'Insee ne répond pas."""
    indices = lire_sdmx(telecharger(delai))
    if not indices:
        raise ValueError("réponse de l'Insee sans indice")
    nouveaux = enregistrer(indices)
    from .models import IndiceIRL

    dernier = IndiceIRL.objects.first()
    texte = f"dernier IRL {dernier.libelle} : {dernier.valeur}"
    return f"{len(nouveaux)} nouvel(s) indice(s) ({', '.join(nouveaux[:4])}), {texte}" if nouveaux else f"à jour, {texte}"


_dernier_essai = {}  # au plus un essai par heure depuis une page : l'Insee injoignable ne ralentit pas chaque ouverture


def essayer_de_recuperer(delai=8):
    """Comme recuperer, sans jamais lever d'erreur (page ouverte par une personne) ; True si ça a marché."""
    from django.conf import settings

    maintenant = timezone.now()
    if not getattr(settings, "IRL_INSEE_AUTO", True) or (
            _dernier_essai.get("t") and (maintenant - _dernier_essai["t"]).total_seconds() < 3600):
        return False
    _dernier_essai["t"] = maintenant
    try:
        recuperer(delai)
    except Exception:  # noqa: BLE001 — l'Insee injoignable ne doit pas casser la page
        journal.warning("IRL : l'Insee ne répond pas", exc_info=True)
        return False
    return True


def libelle_attendu(trimestre, a_date):
    """« T3 2026 » : trimestre du dernier IRL publié à cette date pour un bail indexé sur ce trimestre
    (publication vers le 15 du mois suivant le trimestre). Vide sans trimestre."""
    if not trimestre:
        return ""
    annee = a_date.year
    while date(annee + (1 if trimestre == "T4" else 0), MOIS_PUBLICATION[trimestre], 15) > a_date:
        annee -= 1
    return f"{trimestre} {annee}"


def lire_libelle(libelle):
    """« T3 2026 » (ou « IRL T3 2026 ») → ("T3", 2026) ; (None, None) si illisible."""
    m = re.search(r"T([1-4])\s*(\d{4})", libelle or "")
    return (f"T{m.group(1)}", int(m.group(2))) if m else (None, None)


def indice(trimestre, annee):
    from .models import IndiceIRL

    return IndiceIRL.objects.filter(trimestre=trimestre, annee=annee).first() if trimestre and annee else None


def indice_du_libelle(libelle, valeur=None):
    """Indice de la table pour « T3 2026 » ; avec une valeur, seulement s'il a bien cette valeur."""
    trimestre, annee = lire_libelle(libelle)
    trouve = indice(trimestre, annee)
    if trouve and valeur is not None and trouve.valeur != Decimal(valeur).quantize(Decimal("0.01")):
        return None
    return trouve


def dernier_publie(a_date=None):
    """Dernier IRL connu publié à cette date (pour un nouveau bail) ; None si la table est vide."""
    from .models import IndiceIRL

    a_date = a_date or timezone.localdate()
    for i in IndiceIRL.objects.all()[:8]:
        publication = i.date_parution or date(i.annee + (1 if i.trimestre == "T4" else 0), MOIS_PUBLICATION[i.trimestre], 15)
        if publication <= a_date:
            return i
    return None
