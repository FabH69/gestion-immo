"""Synchronisation des relevés par Enable Banking (accès DSP2 en lecture seule, mode « restreint » gratuit).

En mode restreint, Enable Banking ne rend que les comptes que vous avez vous-même liés à votre application dans leur
Control Panel : c'est fait pour récupérer les opérations de VOS comptes, sans contrat ni abonnement. Parcours :
1. Réglages : identifiant de l'application et clé privée (.pem) téléchargée à sa création (page « Connexion à la banque »).
2. Sur un compte bancaire : « Connecter ma banque » → page de la banque (identifiant, validation dans l'appli de la
   banque) → retour dans l'appli, qui garde la session (valable jusqu'à 180 jours selon la banque).
3. « Synchroniser » : les opérations comptabilisées arrivent dans le Relevé de banque, comme un fichier importé, sans
   doublon avec les lignes déjà importées (voir rapprochement.ajouter_lignes).

Aucune donnée ne quitte l'appli vers Enable Banking à part le nom de la banque et l'adresse de retour."""
import secrets
import time
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.core.cache import cache
from django.utils import timezone

from .releves import Ligne, Releve

API = "https://api.enablebanking.com"
DOMAINE = "api.enablebanking.com"
DUREE_MAX = timedelta(days=180)


class ErreurBanque(Exception):
    pass


def _requests():
    import requests

    return requests


def jeton(acces):
    """JWT signé avec la clé privée de l'application (RS256), valable une heure."""
    import jwt

    maintenant = int(time.time())
    try:
        return jwt.encode({"iss": "enablebanking.com", "aud": DOMAINE, "iat": maintenant, "exp": maintenant + 3600},
                          acces.cle_privee, algorithm="RS256", headers={"kid": acces.application_id})
    except Exception as e:  # clé abîmée ou pas une clé RSA
        raise ErreurBanque(f"la clé privée enregistrée n'est pas utilisable ({e}). Renvoyez le fichier .pem de l'application.")


def verifier_cle(texte):
    """Renvoie la taille de la clé RSA si le texte est une clé privée PEM valable, sinon lève ErreurBanque."""
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    try:
        cle = load_pem_private_key(texte.encode(), password=None)
    except Exception:
        raise ErreurBanque("ce fichier n'est pas une clé privée (.pem) lisible. Prenez le fichier téléchargé à la création "
                           "de l'application sur enablebanking.com (il commence par « -----BEGIN PRIVATE KEY----- »).")
    if not isinstance(cle, rsa.RSAPrivateKey):
        raise ErreurBanque("la clé doit être une clé RSA (celle générée par Enable Banking).")
    return cle.key_size


def appel(acces, methode, chemin, json=None, params=None, psu=None):
    """Appel de l'API ; les erreurs de réseau et de la banque deviennent des ErreurBanque en français."""
    requests = _requests()
    entetes = {"Authorization": f"Bearer {jeton(acces)}"}
    if psu:  # vous êtes devant l'écran : la banque ne compte pas l'appel dans ses 4 récupérations automatiques par jour
        entetes.update({"Psu-Ip-Address": psu.get("ip", ""), "Psu-User-Agent": psu.get("agent", "")[:255]})
    try:
        r = requests.request(methode, API + chemin, json=json, params=params, headers=entetes, timeout=40)
    except requests.exceptions.ProxyError:
        raise ErreurBanque(f"l'hébergeur bloque la connexion à {DOMAINE}. Sur un compte PythonAnywhere gratuit, il faut "
                           f"demander à PythonAnywhere d'ajouter {DOMAINE} à leur liste de sites autorisés (voir la page "
                           "« Connexion à la banque »).")
    except requests.exceptions.Timeout:
        raise ErreurBanque("la banque n'a pas répondu à temps. Réessayez dans quelques minutes.")
    except requests.exceptions.RequestException as e:
        raise ErreurBanque(f"connexion impossible à Enable Banking ({e.__class__.__name__}).")
    if r.status_code >= 400:
        try:
            corps = r.json()
        except ValueError:
            corps = {}
        detail = corps.get("message") or corps.get("detail") or r.text[:200]
        if isinstance(detail, (list, dict)):
            detail = str(detail)[:200]
        if r.status_code == 429:
            raise ErreurBanque("la banque limite le nombre de récupérations par jour (en général 4 par compte). "
                               "Réessayez dans quelques heures.")
        if r.status_code in (401, 403) and "session" in chemin:
            raise ErreurBanque(f"l'accord avec la banque n'est plus valable ({detail}). Cliquez sur « Renouveler l'accord ».")
        raise ErreurBanque(f"Enable Banking a refusé la demande (erreur {r.status_code} : {detail}).")
    return r.json() if r.content else {}


# --- banques ---------------------------------------------------------------------------------------------------------
def banques(acces, pays="FR"):
    """Banques proposées par Enable Banking pour un pays (gardées en cache une journée)."""
    cle = f"enable_banking_aspsps_{pays}"
    liste = cache.get(cle)
    if liste is None:
        liste = appel(acces, "GET", "/aspsps", params={"country": pays}).get("aspsps", [])
        cache.set(cle, liste, 24 * 3600)
    return liste


def duree_accord(acces, nom, pays="FR"):
    """Durée maximale de l'accord pour cette banque (180 jours au plus)."""
    try:
        infos = next((b for b in banques(acces, pays) if b.get("name") == nom), None)
    except ErreurBanque:
        infos = None
    secondes = (infos or {}).get("maximum_consent_validity")
    return min(DUREE_MAX, timedelta(seconds=int(secondes))) if secondes else timedelta(days=90)


# --- connexion -------------------------------------------------------------------------------------------------------
def demarrer(acces, synchro, adresse_retour, psu=None):
    """Prépare l'accord et renvoie l'adresse de la page de la banque où valider."""
    synchro.etat = secrets.token_urlsafe(24)
    valide = timezone.now() + duree_accord(acces, synchro.banque, synchro.pays)
    r = appel(acces, "POST", "/auth", psu=psu, json={
        "access": {"valid_until": valide.isoformat()},
        "aspsp": {"name": synchro.banque, "country": synchro.pays},
        "state": synchro.etat, "redirect_url": adresse_retour, "psu_type": synchro.type_client})
    synchro.save(update_fields=["etat", "banque", "pays", "type_client"])
    if not r.get("url"):
        raise ErreurBanque("Enable Banking n'a pas donné l'adresse de la banque.")
    return r["url"]


def _compte(c):
    """Compte rendu par /sessions → {uid, iban, nom}."""
    if isinstance(c, str):
        return {"uid": c, "iban": "", "nom": ""}
    ident = c.get("account_id") or {}
    nom = c.get("name") or c.get("product") or c.get("details") or ""
    return {"uid": c.get("uid", ""), "iban": (ident.get("iban") or "").replace(" ", ""), "nom": nom}


def terminer(acces, synchro, code, psu=None):
    """Retour de la banque : ouvre la session et choisit le compte (celui dont l'IBAN correspond, ou le seul rendu).
    Renvoie la liste des comptes rendus ; synchro.compte_uid reste vide s'il faut choisir."""
    r = appel(acces, "POST", "/sessions", json={"code": code}, psu=psu)
    comptes = [_compte(c) for c in r.get("accounts", [])]
    comptes = [c for c in comptes if c["uid"]]
    synchro.session_id = r.get("session_id", "")
    fin = (r.get("access") or {}).get("valid_until")
    synchro.valide_jusqu = _date_heure(fin) or (timezone.now() + duree_accord(acces, synchro.banque, synchro.pays))
    synchro.etat = ""
    synchro.comptes_proposes = comptes
    iban = synchro.compte.chiffres_iban
    bons = [c for c in comptes if iban and c["iban"] and "".join(filter(str.isdigit, c["iban"])) == iban]
    choisi = bons[0] if len(bons) == 1 else comptes[0] if len(comptes) == 1 else None
    synchro.compte_uid = choisi["uid"] if choisi else ""
    synchro.dernier_message = "Accord donné par la banque." if comptes else "La banque n'a rendu aucun compte."
    synchro.save()
    return comptes


def oublier(acces, synchro):
    """Supprime la session chez Enable Banking (l'accord avec la banque prend fin)."""
    if synchro.session_id:
        try:
            appel(acces, "DELETE", f"/sessions/{synchro.session_id}")
        except ErreurBanque:
            pass  # session déjà expirée : rien à faire de plus
    synchro.session_id = synchro.compte_uid = synchro.etat = ""
    synchro.valide_jusqu = None
    synchro.comptes_proposes = []
    synchro.dernier_message = "Connexion à la banque arrêtée."
    synchro.save()


# --- opérations ------------------------------------------------------------------------------------------------------
def _date(texte):
    try:
        return date.fromisoformat((texte or "")[:10])
    except ValueError:
        return None


def _date_heure(texte):
    if not texte:
        return None
    try:
        d = datetime.fromisoformat(texte.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if timezone.is_aware(d) else timezone.make_aware(d)


def _montant(bloc):
    try:
        return Decimal(str((bloc or {}).get("amount", "")))
    except InvalidOperation:
        return None


def en_ligne(t):
    """Opération Enable Banking → ligne de relevé (None si elle est en attente ou illisible). Le libellé reprend le
    motif du virement (comme le relevé de la banque) ; le nom de l'émetteur ou du bénéficiaire va dans le détail."""
    if t.get("status") not in (None, "", "BOOK"):
        return None  # opération en attente : elle reviendra comptabilisée, avec sa date définitive
    montant = _montant(t.get("transaction_amount"))
    jour = _date(t.get("booking_date")) or _date(t.get("value_date")) or _date(t.get("transaction_date"))
    if montant is None or jour is None:
        return None
    montant = -abs(montant) if t.get("credit_debit_indicator") == "DBIT" else abs(montant)
    motif = " ".join(x.strip() for x in (t.get("remittance_information") or []) if x and x.strip())
    autre = (t.get("creditor") if montant < 0 else t.get("debtor")) or {}
    nom = (autre.get("name") or "").strip()
    code = ((t.get("bank_transaction_code") or {}).get("description") or "").strip()
    libelle = motif or nom or code or t.get("note") or "Opération"
    detail = " | ".join(x for x in (nom if nom and nom not in libelle else "", code if code and code not in libelle else "",
                                    (t.get("note") or "").strip()) if x)
    return Ligne(jour, " ".join(libelle.split()), montant, detail)


def recuperer(acces, synchro, depuis, psu=None, jusqu_a=None, plus_long=False):
    """Opérations comptabilisées du compte depuis une date (toutes les pages) et solde du jour → Releve « API ».

    plus_long : stratégie « longest » d'Enable Banking, pour remonter loin (1er janvier…). Beaucoup de banques ne
    donnent que 90 jours d'historique passé l'heure qui suit l'accord : en stratégie normale, demander plus loin fait
    une erreur (WRONG_TRANSACTIONS_PERIOD) ; en « longest », la banque rend ce qu'elle a, depuis sa première opération
    disponible. Les opérations d'avant « depuis » sont écartées. releve.premiere_dispo = date de la première reçue."""
    params = {"date_from": depuis.isoformat()}
    if plus_long:
        params["strategy"] = "longest"  # date_to ignoré par la banque dans ce mode
    elif jusqu_a:
        params["date_to"] = jusqu_a.isoformat()
    releve, suite, pages = Releve("API"), None, 0
    while True:
        if suite:
            params["continuation_key"] = suite
        r = appel(acces, "GET", f"/accounts/{synchro.compte_uid}/transactions", params=params, psu=psu)
        for t in r.get("transactions", []):
            ligne = en_ligne(t)
            if ligne and ligne.date >= depuis:
                releve.lignes.append(ligne)
        # une page vide peut avoir une clé de suite : la banque en a d'autres à rendre, il faut continuer
        suite, pages = r.get("continuation_key"), pages + 1
        if not suite or pages >= 300:
            break
    releve.premiere_dispo = min((l.date for l in releve.lignes), default=None)
    try:
        soldes = appel(acces, "GET", f"/accounts/{synchro.compte_uid}/balances", psu=psu).get("balances", [])
    except ErreurBanque:
        soldes = []
    prefere = ("CLBD", "ITBD", "XPCD", "CLAV", "ITAV")
    soldes.sort(key=lambda s: prefere.index(s.get("balance_type")) if s.get("balance_type") in prefere else 99)
    if soldes:
        releve.solde_fin = _montant(soldes[0].get("balance_amount"))
    return releve
