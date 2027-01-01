"""Paramètres › Indexation Google : quelles pages publiques de kozilou.fr Google a indexées.

Lecture seule, par l'API « URL Inspection » de Google Search Console, avec un compte de service Google ajouté comme
utilisateur de la propriété (pas à pas sur la page). L'appli ne peut rien changer dans Search Console : le jeton
demandé n'a que la portée « webmasters.readonly ». Google ne permet pas de demander l'indexation de ces pages par
l'API : le clic « Demander une indexation » reste à faire dans Search Console, la page donne le lien direct.

La clé du compte de service (fichier .json) n'est jamais dans le dépôt, la base ou les sauvegardes : elle est
déposée sur le serveur dans /etc/kozilou (deploiement/vps/configurer_search_console.sh), lisible par l'appli seule.
Le dernier résultat est gardé dans un petit fichier (donnees/search-console.json) pour s'afficher sans rappeler Google.
"""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import jwt
import requests
from django.conf import settings
from django.utils import timezone

PORTEE = "https://www.googleapis.com/auth/webmasters.readonly"
# Mise en place seulement (commande relier_search_console), quand Search Console refuse d'ajouter le compte de service
# comme utilisateur (« adresse e-mail introuvable ») : le compte prouve lui-même qu'il gère le domaine (API Site
# Verification, ligne TXT dans le DNS), puis s'ajoute la propriété. La vérification de chaque nuit reste en lecture seule.
PORTEE_VALIDATION = "https://www.googleapis.com/auth/siteverification"
PORTEE_ECRITURE = "https://www.googleapis.com/auth/webmasters"
URL_JETON_DNS = "https://www.googleapis.com/siteVerification/v1/token"
URL_VALIDATION = "https://www.googleapis.com/siteVerification/v1/webResource"
URL_SITE = "https://www.googleapis.com/webmasters/v3/sites/{site}"
URL_JETON = "https://oauth2.googleapis.com/token"
URL_INSPECTION = "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect"
URL_PLANS = "https://www.googleapis.com/webmasters/v3/sites/{site}/sitemaps"
DELAI = 30  # secondes par appel à Google
EN_PARALLELE = 4  # Google accepte 600 inspections par minute et 2 000 par jour pour une propriété

INDEXEE, A_DEMANDER, A_CORRIGER, ERREUR = "indexee", "a_demander", "a_corriger", "erreur"


class ErreurGoogle(Exception):
    pass


def chemin_cle():
    return Path(settings.SEARCH_CONSOLE_CLE)


def chemin_etat():
    return Path(settings.SEARCH_CONSOLE_ETAT)


def propriete():
    return settings.SEARCH_CONSOLE_PROPRIETE


def lire_cle():
    """Le contenu de la clé, ou None si aucune clé n'est déposée. ErreurGoogle si le fichier n'est pas une clé."""
    chemin = chemin_cle()
    try:
        texte = chemin.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except PermissionError:
        raise ErreurGoogle(f"l'appli ne peut pas lire {chemin} (droits du fichier). Relancez le script "
                           "configurer_search_console.sh, il remet les bons droits.")
    try:
        cle = json.loads(texte)
    except ValueError:
        raise ErreurGoogle(f"{chemin} n'est pas un fichier .json lisible.")
    if not isinstance(cle, dict) or cle.get("type") != "service_account" or not cle.get("client_email") or not cle.get("private_key"):
        raise ErreurGoogle("le fichier déposé n'est pas une clé de compte de service Google (il doit contenir "
                           "« \"type\": \"service_account\" »). Reprenez l'étape 3 du pas à pas.")
    return cle


def configuration():
    """Ce que la page affiche sur l'accès : (adresse du compte de service ou None, message d'erreur ou "")."""
    try:
        cle = lire_cle()
    except ErreurGoogle as e:
        return None, str(e)
    return (cle["client_email"] if cle else None), ""


def _message(reponse, email=""):
    """Traduit une réponse d'erreur de Google en phrase utile."""
    try:
        corps = reponse.json()
    except ValueError:
        corps = {}
    err = corps.get("error")
    detail = (err.get("message") if isinstance(err, dict) else corps.get("error_description") or err) or reponse.text[:200]
    texte = str(detail)
    if reponse.status_code == 400 and "invalid_grant" in json.dumps(corps):
        return ("Google refuse la clé (clé supprimée dans Google Cloud, ou horloge du serveur décalée). Créez une nouvelle "
                f"clé (étape 3) et déposez-la à nouveau. Détail : {texte}")
    if reponse.status_code == 403 and "siteverification" in texte.lower() and ("has not been used" in texte or "is disabled" in texte):
        return ("L'API « Google Site Verification API » n'est pas activée dans le projet Google Cloud : activez-la "
                "(lien dans le plan B de la page), attendez quelques minutes et relancez la commande.")
    if reponse.status_code == 403 and ("has not been used" in texte or "is disabled" in texte or "SERVICE_DISABLED" in json.dumps(corps)):
        return ("L'API « Google Search Console API » n'est pas activée dans le projet Google Cloud : faites l'étape 2 "
                "du pas à pas, puis attendez quelques minutes.")
    if reponse.status_code == 403:
        return (f"Le compte de service {email or ''} n'a pas accès à la propriété {propriete()} dans Search Console : "
                "ajoutez-le comme utilisateur « Complet » (étape 4 du pas à pas). Si Search Console répond « adresse e-mail "
                "introuvable », suivez le plan B de la page.").replace("  ", " ")
    if reponse.status_code == 429:
        return "Google a reçu trop de demandes aujourd'hui (2 000 par jour au plus). Réessayez demain."
    return f"Google a répondu {reponse.status_code} : {texte}"


def jeton(cle, portee=PORTEE):
    """Jeton d'accès Google (lecture seule par défaut) obtenu en signant une demande avec la clé du compte de service."""
    maintenant = int(time.time())
    demande = jwt.encode(
        {"iss": cle["client_email"], "scope": portee, "aud": cle.get("token_uri") or URL_JETON,
         "iat": maintenant, "exp": maintenant + 3600},
        cle["private_key"], algorithm="RS256", headers={"kid": cle.get("private_key_id", "")})
    try:
        r = requests.post(cle.get("token_uri") or URL_JETON, timeout=DELAI,
                          data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": demande})
    except requests.RequestException as e:
        raise ErreurGoogle(f"Google ne répond pas ({e.__class__.__name__}). Réessayez dans un moment.")
    if r.status_code != 200:
        raise ErreurGoogle(_message(r, cle["client_email"]))
    return r.json()["access_token"]


def _date(texte):
    if not texte:
        return None
    try:
        return datetime.fromisoformat(texte.replace("Z", "+00:00"))
    except ValueError:
        return None


def classer(resultat):
    """INDEXEE si Google dit la page indexée ; A_CORRIGER si Google n'a pas pu la lire (robots.txt, erreur, 404…) ;
    A_DEMANDER sinon (inconnue, découverte ou explorée mais pas encore indexée)."""
    statut = resultat.get("indexStatusResult") or {}
    if statut.get("verdict") == "PASS":
        return INDEXEE
    lecture = statut.get("pageFetchState")
    if (lecture and lecture not in ("SUCCESSFUL", "PAGE_FETCH_STATE_UNSPECIFIED")) or statut.get("robotsTxtState") == "DISALLOWED" \
            or statut.get("indexingState", "INDEXING_ALLOWED") not in ("INDEXING_ALLOWED", "INDEXING_STATE_UNSPECIFIED"):
        return A_CORRIGER
    return A_DEMANDER


LECTURES = {
    "SOFT_404": "page vue comme vide (soft 404)", "BLOCKED_ROBOTS_TXT": "bloquée par robots.txt", "NOT_FOUND": "page introuvable (404)",
    "ACCESS_DENIED": "accès refusé (401)", "SERVER_ERROR": "erreur du serveur (5xx)", "REDIRECT_ERROR": "erreur de redirection",
    "ACCESS_FORBIDDEN": "accès interdit (403)", "BLOCKED_4XX": "erreur 4xx", "INTERNAL_CRAWL_ERROR": "erreur interne de Google",
    "INVALID_URL": "adresse non valide",
}


def inspecter(adresse, acces, email=""):
    try:
        r = requests.post(URL_INSPECTION, timeout=DELAI, headers={"Authorization": f"Bearer {acces}"},
                          json={"inspectionUrl": adresse, "siteUrl": propriete(), "languageCode": "fr-FR"})
    except requests.RequestException as e:
        return {"url": adresse, "etat": ERREUR, "couverture": f"Google ne répond pas ({e.__class__.__name__})"}
    if r.status_code != 200:
        return {"url": adresse, "etat": ERREUR, "couverture": _message(r, email), "code": r.status_code}
    resultat = r.json().get("inspectionResult") or {}
    statut = resultat.get("indexStatusResult") or {}
    probleme = LECTURES.get(statut.get("pageFetchState"), "")
    if statut.get("indexingState") in ("BLOCKED_BY_META_TAG", "BLOCKED_BY_HTTP_HEADER"):
        probleme = "balise « noindex » sur la page"
    return {"url": adresse, "etat": classer(resultat), "couverture": statut.get("coverageState", ""),
            "probleme": probleme, "dernier_passage": statut.get("lastCrawlTime", ""),
            "lien": resultat.get("inspectionResultLink", "")}


def lire_plans(acces):
    """Plans du site déclarés dans Search Console, avec la date de dernière lecture par Google."""
    try:
        r = requests.get(URL_PLANS.format(site=requests.utils.quote(propriete(), safe="")), timeout=DELAI,
                         headers={"Authorization": f"Bearer {acces}"})
    except requests.RequestException:
        return []
    if r.status_code != 200:
        return []
    return [{"adresse": p.get("path", ""), "lu_le": p.get("lastDownloaded", ""), "envoye_le": p.get("lastSubmitted", ""),
             "en_attente": bool(p.get("isPending")), "erreurs": int(p.get("errors") or 0)}
            for p in r.json().get("sitemap", [])]


def verifier(adresses):
    """Interroge Google sur chaque adresse et enregistre le résultat. ErreurGoogle si l'accès ne marche pas."""
    cle = lire_cle()
    if not cle:
        raise ErreurGoogle("aucune clé Google n'est déposée sur le serveur (pas à pas ci-dessous).")
    acces = jeton(cle)
    with ThreadPoolExecutor(max_workers=EN_PARALLELE) as groupe:
        pages = list(groupe.map(lambda a: inspecter(a, acces, cle["client_email"]), adresses))
    # toutes en erreur 403 : c'est l'accès à la propriété, pas les pages
    if pages and all(p["etat"] == ERREUR for p in pages) and pages[0].get("code") in (401, 403):
        raise ErreurGoogle(pages[0]["couverture"])
    avant = dernier_etat() or {}
    premieres = {p["url"]: p.get("premiere_vue") for p in avant.get("pages", [])}
    aujourdhui = timezone.localdate().isoformat()
    for p in pages:
        p["premiere_vue"] = premieres.get(p["url"]) or aujourdhui
    etat = {"le": timezone.now().isoformat(), "propriete": propriete(), "pages": pages, "plans": lire_plans(acces),
            "vues": avant.get("vues", []), "notifiees": avant.get("notifiees", [])}
    # une page revenue à la normale sort des listes « déjà vue / déjà signalée » : si elle retombe, on le redit
    en_alerte = set(pages_en_alerte(etat))
    etat["vues"] = [u for u in etat["vues"] if u in en_alerte]
    etat["notifiees"] = [u for u in etat["notifiees"] if u in en_alerte]
    _enregistrer(etat)
    return etat


def _enregistrer(etat):
    chemin = chemin_etat()
    chemin.parent.mkdir(parents=True, exist_ok=True)
    temporaire = chemin.with_suffix(".tmp")
    temporaire.write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")
    temporaire.replace(chemin)


# Alertes (accueil de l'administrateur + résumé du jour sur le téléphone). Une page tout juste publiée a un délai :
# Google met souvent quelques jours à la découvrir, inutile d'alerter avant.
DELAI_NOUVELLE_PAGE = 7  # jours


def pages_en_alerte(etat, aujourdhui=None):
    """Adresses à signaler : pages à corriger ou en erreur tout de suite ; pages pas encore indexées une fois passé
    le délai laissé aux pages nouvelles."""
    if not etat:
        return []
    from datetime import date, timedelta

    limite = (aujourdhui or timezone.localdate()) - timedelta(days=DELAI_NOUVELLE_PAGE)
    resultat = []
    for p in etat.get("pages", []):
        if p["etat"] in (A_CORRIGER, ERREUR):
            resultat.append(p["url"])
        elif p["etat"] == A_DEMANDER:
            try:
                vue = date.fromisoformat(p.get("premiere_vue") or "")
            except ValueError:
                vue = limite
            if vue <= limite:
                resultat.append(p["url"])
    return resultat


def _compter(etat, adresses):
    pages = {p["url"]: p for p in etat.get("pages", [])}
    a_corriger = sum(1 for u in adresses if pages[u]["etat"] in (A_CORRIGER, ERREUR))
    return {"a_demander": len(adresses) - a_corriger, "a_corriger": a_corriger, "total": len(adresses)}


def alerte_accueil():
    """Pour le bandeau de l'accueil : pages en alerte que l'administrateur n'a pas encore marquées « vues »."""
    etat = dernier_etat()
    nouvelles = [u for u in pages_en_alerte(etat) if u not in (etat or {}).get("vues", [])]
    return _compter(etat, nouvelles) if nouvelles else None


def marquer_vues():
    etat = dernier_etat()
    if etat:
        etat["vues"] = sorted(set(etat.get("vues", [])) | set(pages_en_alerte(etat)))
        _enregistrer(etat)


def alerte_telephone():
    """Pour le résumé du jour : pages en alerte pas encore signalées sur le téléphone (une seule fois par page)."""
    etat = dernier_etat()
    nouvelles = [u for u in pages_en_alerte(etat) if u not in (etat or {}).get("notifiees", [])]
    return ({**_compter(etat, nouvelles), "adresses": nouvelles}) if nouvelles else None


def marquer_notifiees(adresses):
    etat = dernier_etat()
    if etat and adresses:
        etat["notifiees"] = sorted(set(etat.get("notifiees", [])) | set(adresses))
        _enregistrer(etat)


def texte_alerte(compte):
    morceaux = []
    if compte["a_demander"]:
        n = compte["a_demander"]
        morceaux.append(f"{n} page{'s' if n > 1 else ''} pas encore indexée{'s' if n > 1 else ''}")
    if compte["a_corriger"]:
        n = compte["a_corriger"]
        morceaux.append(f"{n} page{'s' if n > 1 else ''} à corriger")
    return "Google : " + ", ".join(morceaux)


def dernier_etat():
    try:
        return json.loads(chemin_etat().read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


ORDRE = {A_CORRIGER: 0, ERREUR: 1, A_DEMANDER: 2, INDEXEE: 3}


def pour_affichage(etat, adresses):
    """Lignes prêtes pour la page : les pages à traiter d'abord, dates en heure de Paris, pages nouvelles du plan
    (pas encore vérifiées) signalées."""
    if not etat:
        return None
    vues = {p["url"] for p in etat["pages"]}
    lignes = []
    for p in etat["pages"]:
        quand = _date(p.get("dernier_passage"))
        lignes.append({**p, "dernier_passage": timezone.localtime(quand) if quand else None,
                       "retiree": p["url"] not in adresses})
    lignes.sort(key=lambda p: (ORDRE.get(p["etat"], 9), p["url"]))
    compte = {k: sum(1 for p in lignes if p["etat"] == k and not p["retiree"]) for k in ORDRE}
    plans = [{**p, "lu_le": timezone.localtime(_date(p["lu_le"])) if _date(p["lu_le"]) else None} for p in etat.get("plans", [])]
    le = _date(etat.get("le"))
    return {"le": timezone.localtime(le) if le else None, "lignes": lignes, "compte": compte, "plans": plans,
            "nouvelles": [a for a in adresses if a not in vues], "total": len(adresses)}


def domaine():
    return propriete().removeprefix("sc-domain:")


def _site_dns():
    return {"type": "INET_DOMAIN", "identifier": domaine()}


def ligne_dns(cle):
    """Valeur de la ligne TXT à ajouter dans le DNS du domaine pour que le compte de service prouve qu'il le gère."""
    acces = jeton(cle, PORTEE_VALIDATION)
    try:
        r = requests.post(URL_JETON_DNS, timeout=DELAI, headers={"Authorization": f"Bearer {acces}"},
                          json={"site": _site_dns(), "verificationMethod": "DNS_TXT"})
    except requests.RequestException as e:
        raise ErreurGoogle(f"Google ne répond pas ({e.__class__.__name__}). Réessayez dans un moment.")
    if r.status_code != 200:
        raise ErreurGoogle(_message(r, cle["client_email"]))
    return r.json()["token"]


def valider_domaine(cle):
    """Demande à Google de lire la ligne TXT : True si le compte de service est désormais propriétaire validé du
    domaine, False si Google ne voit pas encore la ligne (DNS pas encore à jour)."""
    acces = jeton(cle, PORTEE_VALIDATION)
    try:
        r = requests.post(URL_VALIDATION, params={"verificationMethod": "DNS_TXT"}, timeout=DELAI,
                          headers={"Authorization": f"Bearer {acces}"}, json={"site": _site_dns()})
    except requests.RequestException as e:
        raise ErreurGoogle(f"Google ne répond pas ({e.__class__.__name__}). Réessayez dans un moment.")
    if r.status_code == 200:
        return True
    if r.status_code == 400:  # « The necessary verification token could not be found on your site »
        return False
    raise ErreurGoogle(_message(r, cle["client_email"]))


def ajouter_propriete(cle):
    """Ajoute la propriété de domaine à la liste Search Console du compte de service (une fois validé)."""
    acces = jeton(cle, PORTEE_ECRITURE)
    try:
        r = requests.put(URL_SITE.format(site=requests.utils.quote(propriete(), safe="")), timeout=DELAI,
                         headers={"Authorization": f"Bearer {acces}"})
    except requests.RequestException as e:
        raise ErreurGoogle(f"Google ne répond pas ({e.__class__.__name__}). Réessayez dans un moment.")
    if r.status_code not in (200, 204):
        raise ErreurGoogle(_message(r, cle["client_email"]))
