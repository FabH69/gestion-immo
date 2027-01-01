"""Réception des factures électroniques par la plateforme agréée Super PDP (réforme de la facturation électronique).

Chaque propriétaire (SCI, SARL, nom propre…) a son compte Super PDP et son application (identifiant + secret,
accès OAuth2 « client_credentials », comme une clé d'API). L'appli :
1. demande un jeton (valable une trentaine de minutes) ;
2. liste les factures reçues (direction « in »), page par page ;
3. télécharge chaque nouvelle facture (Factur-X, UBL ou CII) et la lit avec factures_electroniques ;
4. l'affecte au propriétaire dont le SIREN est l'adresse électronique de l'acheteur (repli : celui de la connexion),
   puis la range en pièce comptable « à codifier » si le bien est connu : un seul bien au propriétaire, ou le bien des
   factures précédentes du même fournisseur. Sinon elle attend dans « Factures reçues » qu'on choisisse le bien ;
5. renvoie au fournisseur le statut « Prise en charge » (fr:204) ;
6. relève les statuts du cycle de vie (invoice_events) pour l'écran de suivi, d'où l'on envoie aussi Approuvée,
   En litige, Refusée ou Paiement transmis.

Une même facture n'est jamais créée deux fois : n° sur la plateforme (FactureRecue), empreinte du fichier et
n° de facture du fournisseur (comme l'import manuel). Rien d'autre que les identifiants ne part vers la plateforme."""
import logging

from django.core.cache import cache
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

API = "https://api.superpdp.tech"
DOMAINE = "api.superpdp.tech"
URL_JETON = f"{API}/oauth2/token"
PREFIXE = f"{API}/v1.beta"
STATUT_PRISE_EN_CHARGE = "fr:204"
# cycle de vie de la facture (norme AFNOR XP Z12-012) : obligatoires = 200 Déposée, 210 Refusée, 212 Encaissée, 213 Rejetée
STATUTS = {200: "Déposée", 201: "Émise par la plateforme", 202: "Reçue par la plateforme", 203: "Mise à disposition",
           204: "Prise en charge", 205: "Approuvée", 206: "Approuvée partiellement", 207: "En litige", 208: "Suspendue",
           209: "Complétée", 210: "Refusée", 211: "Paiement transmis", 212: "Encaissée", 213: "Rejetée", 214: "Visée"}
# statuts que l'acheteur (vous) envoie depuis l'écran de suivi ; 210 Refusée est obligatoire en cas de refus
ACTIONS_ACHETEUR = {205: "Approuver", 207: "Mettre en litige", 210: "Refuser", 211: "Paiement transmis"}
COULEURS = {205: "ok", 206: "ok", 211: "ok", 212: "ok", 207: "orange", 208: "orange", 210: "rouge", 213: "rouge"}
PAGE = 100
PAGES_MAX = 50  # 5 000 factures par relève au plus : largement assez pour quelques SCI
journal = logging.getLogger(__name__)


class ErreurPlateforme(Exception):
    pass


def _requests():
    import requests

    return requests


def _message_http(reponse):
    try:
        corps = reponse.json()
    except ValueError:
        corps = {}
    if isinstance(corps, dict):
        detail = corps.get("error_description") or corps.get("message") or corps.get("error") or corps.get("detail")
        if isinstance(detail, (dict, list)):
            detail = str(detail)
    else:
        detail = ""
    return f"HTTP {reponse.status_code}" + (f" : {detail}" if detail else "")


def jeton(connexion, renouveler=False):
    """Jeton d'accès OAuth2 (client_credentials), gardé en cache jusqu'à 30 s avant son expiration."""
    from . import base_essai

    cle = f"superpdp-jeton-{base_essai.active()}-{connexion.pk}-{connexion.client_id}"
    if not renouveler:
        deja = cache.get(cle)
        if deja:
            return deja
    if not connexion.complete:
        raise ErreurPlateforme("identifiant ou secret de l'application manquant.")
    requests = _requests()
    try:
        r = requests.post(URL_JETON, data={"grant_type": "client_credentials", "client_id": connexion.client_id,
                                           "client_secret": connexion.client_secret}, timeout=30)
    except requests.RequestException as e:
        raise ErreurPlateforme(_hors_ligne(e))
    if r.status_code in (400, 401, 403):
        raise ErreurPlateforme("identifiant ou secret refusé par Super PDP (" + _message_http(r) + "). Recopiez-les depuis "
                               "superpdp.tech/app › Développeurs › Applications.")
    if not r.ok:
        raise ErreurPlateforme(f"Super PDP ne répond pas comme prévu ({_message_http(r)}).")
    corps = r.json()
    valeur = corps.get("access_token")
    if not valeur:
        raise ErreurPlateforme("Super PDP n'a pas renvoyé de jeton d'accès.")
    duree = int(corps.get("expires_in") or 1800)
    cache.set(cle, valeur, max(duree - 30, 30))
    return valeur


def _hors_ligne(e):
    texte = str(e)
    if ("403" in texte and "Tunnel" in texte) or "ProxyError" in e.__class__.__name__:
        return (f"l'hébergeur bloque la sortie vers {DOMAINE} (liste blanche). Sur PythonAnywhere gratuit, demandez "
                f"l'ajout de {DOMAINE}.")
    return f"Super PDP injoignable ({e.__class__.__name__})."


def appel(connexion, methode, chemin, params=None, json=None, brut=False):
    """Appel de l'API (chemin relatif à /v1.beta). brut=True : renvoie les octets (téléchargement)."""
    requests = _requests()
    for essai in (1, 2):
        entetes = {"Authorization": f"Bearer {jeton(connexion, renouveler=essai == 2)}", "User-Agent": "gestion-immo"}
        try:
            r = requests.request(methode, f"{PREFIXE}/{chemin.lstrip('/')}", params=params, json=json, headers=entetes,
                                 timeout=60)
        except requests.RequestException as e:
            raise ErreurPlateforme(_hors_ligne(e))
        if r.status_code == 401 and essai == 1:
            continue  # jeton expiré entre-temps : on en redemande un
        break
    if r.status_code == 403:
        raise ErreurPlateforme("accès refusé par Super PDP : la société n'est peut-être pas encore vérifiée sur "
                               f"superpdp.tech/app ({_message_http(r)}).")
    if not r.ok:
        raise ErreurPlateforme(f"Super PDP a répondu {_message_http(r)} sur {chemin}.")
    return r.content if brut else (r.json() if r.content else {})


def verifier(connexion):
    """Tester la connexion : société et SIREN liés à l'application, enregistrés sur la connexion."""
    societe = appel(connexion, "GET", "companies/me")
    connexion.societe = (societe.get("formal_name") or societe.get("trade_name") or "")[:200]
    connexion.siren = str(societe.get("number") or "")[:20]
    connexion.dernier_message = ""
    connexion.save(update_fields=["societe", "siren", "dernier_message", "modifie_le"])
    return connexion


def siren_du_proprietaire(proprietaire):
    chiffres = "".join(c for c in proprietaire.siret or "" if c.isdigit())
    return chiffres[:9] if len(chiffres) >= 9 else ""


def factures_recues(connexion):
    """Toutes les factures reçues (résumés), page par page avec le curseur starting_after_id."""
    resultat, apres = [], None
    for _ in range(PAGES_MAX):
        params = {"direction": "in", "limit": PAGE}
        if apres:
            params["starting_after_id"] = apres
        corps = appel(connexion, "GET", "invoices", params=params)
        page = corps.get("data", []) if isinstance(corps, dict) else (corps or [])
        resultat += page
        if not (isinstance(corps, dict) and corps.get("has_more")) or not page:
            break
        apres = page[-1].get("id")
    return resultat


def _nom_fichier(identifiant, contenu):
    return f"facture-{identifiant}.pdf" if contenu[:5] == b"%PDF-" else f"facture-{identifiant}.xml"


def proprietaire_pour(siren):
    """Propriétaire dont le SIRET commence par ce SIREN (adresse électronique de l'acheteur), s'il est le seul."""
    from .models import Proprietaire

    if not siren:
        return None
    trouves = [p for p in Proprietaire.objects.exclude(siret="") if siren_du_proprietaire(p) == siren]
    return trouves[0] if len(trouves) == 1 else None


def bien_pour(proprietaire, donnees):
    """Bien où ranger la facture : le seul bien (non vendu) du propriétaire, sinon le bien de la dernière facture du
    même fournisseur chez ce propriétaire. None : à choisir à la main."""
    from .models import Bien, PieceComptable

    biens = Bien.objects.filter(proprietaire=proprietaire, vendu=False)
    ids = list(biens.values_list("pk", flat=True)[:2])
    if len(ids) == 1:
        return biens.first()
    pieces = PieceComptable.objects.filter(bien__proprietaire=proprietaire, bien__vendu=False)
    if donnees.get("siren"):
        precedente = pieces.filter(siren_fournisseur=donnees["siren"]).order_by("-date", "-pk").first()
    elif donnees.get("fournisseur"):
        precedente = pieces.filter(fournisseur__iexact=donnees["fournisseur"]).order_by("-date", "-pk").first()
    else:
        precedente = None
    return precedente.bien if precedente else None


def ranger(recue, bien):
    """Crée la pièce comptable « à codifier » de la facture reçue, dans le bien choisi. Renvoie la pièce (ou None si
    elle était déjà dans les factures : l'état passe alors à « doublon »)."""
    from . import compta
    from . import factures_electroniques as fe
    from .admin.finances import _facture_electronique_existante, _piece_electronique
    from .lecture_factures import analyser
    from .models import FactureRecue, PieceComptable

    recue.fichier.open("rb")
    try:
        contenu = recue.fichier.read()
    finally:
        recue.fichier.close()
    nom = recue.fichier.name.rsplit("/", 1)[-1].split("-", 1)[-1]
    fichier = ContentFile(contenu, name=nom)
    lu = fe.lire(fichier, nom)
    if not lu:
        raise ErreurPlateforme("le fichier reçu n'est pas une facture électronique lisible.")
    fmt, donnees = lu
    empreinte = PieceComptable.calculer_empreinte(fichier)
    deja = (PieceComptable.objects.filter(empreinte=empreinte).first() or _facture_electronique_existante(donnees))
    if deja:
        recue.etat, recue.piece, recue.message = FactureRecue.Etat.DOUBLON, deja, f"Déjà dans les factures ({deja.bien.nom})."
        recue.save(update_fields=["etat", "piece", "message"])
        return None
    par_rubrique = bien.comptabilite in compta.PAR_RUBRIQUE
    propositions = {**analyser(fe.texte_pour_codifier(donnees), par_rubrique=par_rubrique),
                    **compta.code_du_fournisseur(donnees["fournisseur"], par_rubrique)}
    piece = _piece_electronique(bien, fichier, empreinte, fmt, donnees, propositions)
    piece.notes = "\n".join(filter(None, [piece.notes, f"Reçue par Super PDP (n° {recue.id_plateforme})."]))
    with transaction.atomic():
        piece.save()
        recue.etat, recue.piece = FactureRecue.Etat.RANGEE, piece  # le message (SIREN inconnu…) reste visible
        recue.save(update_fields=["etat", "piece"])
    return piece


def prise_en_charge(recue):
    """Statut « Prise en charge » renvoyé au fournisseur (sans bloquer si la plateforme le refuse)."""
    if recue.prise_en_charge:
        return
    try:
        reponse = appel(recue.connexion, "POST", "invoice_events",
                        json={"invoice_id": _id_api(recue.id_plateforme), "status_code": STATUT_PRISE_EN_CHARGE})
    except ErreurPlateforme as e:
        journal.info("Statut Prise en charge refusé pour %s : %s", recue.id_plateforme, e)
        return
    recue.prise_en_charge = True
    recue.save(update_fields=["prise_en_charge"])
    noter_statut(recue, STATUT_PRISE_EN_CHARGE, le=_date_evenement(reponse), par="Kozilou",
                 evenement=reponse.get("id", "") if isinstance(reponse, dict) else "")


def _date_evenement(reponse):
    """Date que la plateforme a donnée au statut envoyé (created_at), sinon maintenant. Les statuts se rangent tous à
    l'heure de la plateforme : un statut du fournisseur relevé plus tard ne passe pas derrière le nôtre à cause d'un écart
    d'horloge ou d'une relève faite quelques jours après."""
    from django.utils.dateparse import parse_datetime

    if isinstance(reponse, dict) and reponse.get("created_at"):
        return parse_datetime(str(reponse["created_at"])) or None
    return None


def numero_statut(code):
    """204 pour « fr:204 », « 204 » ou « fr_204 » ; None si le code n'a pas de numéro."""
    import re

    m = re.search(r"(\d{3})", str(code or ""))
    return int(m.group(1)) if m else None


def libelle_statut(code):
    if not code:
        return "–"
    n = numero_statut(code)
    return STATUTS.get(n, str(code)) if n else str(code)


def couleur_statut(code):
    return COULEURS.get(numero_statut(code), "bleu")


def noter_statut(recue, code, le=None, par="plateforme", motif="", evenement=""):
    """Ajoute le statut à l'historique (sans doublon d'événement) et le garde comme statut actuel s'il est le plus récent."""
    le = le or timezone.now()
    historique = list(recue.statuts or [])
    if evenement and any(h.get("evenement") == str(evenement) for h in historique):
        return False
    texte_le = le.isoformat() if hasattr(le, "isoformat") else str(le)
    historique.append({k: v for k, v in {"code": str(code), "le": texte_le, "par": par, "motif": motif[:200],
                                         "evenement": str(evenement)}.items() if v})
    historique.sort(key=lambda h: h.get("le", ""))
    recue.statuts = historique
    dernier = historique[-1]
    recue.statut_code = dernier["code"][:20]
    from django.utils.dateparse import parse_datetime

    recue.statut_le = parse_datetime(dernier["le"]) if isinstance(dernier["le"], str) else dernier["le"]
    recue.save(update_fields=["statuts", "statut_code", "statut_le"])
    return True


def relever_statuts(connexion):
    """Statuts du cycle de vie arrivés depuis la dernière relève (invoice_events, curseur starting_after_id),
    rangés sur les factures reçues correspondantes. Renvoie le nombre de statuts nouveaux."""
    from django.utils.dateparse import parse_datetime

    par_id = {r.id_plateforme: r for r in connexion.factures.all()}
    nouveaux, apres = 0, connexion.dernier_evenement or None
    for _ in range(PAGES_MAX):
        params = {"limit": PAGE}
        if apres:
            params["starting_after_id"] = apres
        corps = appel(connexion, "GET", "invoice_events", params=params)
        page = corps.get("data", []) if isinstance(corps, dict) else (corps or [])
        for ev in page:
            recue = par_id.get(str(ev.get("invoice_id") or ""))
            code = ev.get("status_code") or ev.get("code")
            if recue is not None and code:
                le = parse_datetime(str(ev.get("created_at") or "")) or timezone.now()
                if noter_statut(recue, code, le=le, evenement=ev.get("id") or ""):
                    nouveaux += 1
        if page and page[-1].get("id"):
            apres = str(page[-1]["id"])
        if not (isinstance(corps, dict) and corps.get("has_more")) or not page:
            break
    if apres and apres != connexion.dernier_evenement:
        connexion.dernier_evenement = apres[:64]
        connexion.save(update_fields=["dernier_evenement"])
    return nouveaux


def envoyer_statut(recue, numero, motif=""):
    """Envoie au fournisseur un statut de l'acheteur (Approuvée, En litige, Refusée, Paiement transmis) et le note."""
    if numero not in ACTIONS_ACHETEUR:
        raise ErreurPlateforme("statut non prévu pour l'acheteur.")
    if numero in (207, 210) and not motif.strip():
        raise ErreurPlateforme("indiquez le motif du refus ou du litige : il est transmis au fournisseur.")
    corps = {"invoice_id": _id_api(recue.id_plateforme), "status_code": f"fr:{numero}"}
    if motif.strip():
        corps["reason"] = motif.strip()[:500]
    reponse = appel(recue.connexion, "POST", "invoice_events", json=corps)
    noter_statut(recue, f"fr:{numero}", le=_date_evenement(reponse), par="Kozilou", motif=motif.strip(),
                 evenement=(reponse or {}).get("id") if isinstance(reponse, dict) else "")


def _id_api(identifiant):
    return int(identifiant) if str(identifiant).isdigit() else identifiant


def relever(connexion):
    """Relève les nouvelles factures reçues par la connexion. Renvoie {"nouvelles", "rangees", "a_ranger", "illisibles"}."""
    from . import factures_electroniques as fe
    from .models import FactureRecue

    bilan = {"nouvelles": 0, "rangees": 0, "a_ranger": 0, "illisibles": 0, "statuts": 0}
    connues = set(connexion.factures.values_list("id_plateforme", flat=True))
    for resume in factures_recues(connexion):
        identifiant = str(resume.get("id") or "")
        if not identifiant or identifiant in connues:
            continue
        contenu = appel(connexion, "GET", f"invoices/{identifiant}/download", brut=True)
        nom = _nom_fichier(identifiant, contenu)
        recue = FactureRecue(connexion=connexion, id_plateforme=identifiant)
        recue.fichier.save(nom, ContentFile(contenu), save=False)
        try:
            lu = fe.lire(ContentFile(contenu, name=nom), nom)
        except fe.FactureIllisible as e:
            lu, recue.message = None, str(e)[:255]
        if lu:
            recue.format_electronique, donnees = lu
            recue.numero, recue.fournisseur = donnees["numero"], donnees["fournisseur"]
            recue.siren_fournisseur, recue.date_facture = donnees["siren"] or "", donnees["date"]
            recue.montant_ttc = donnees["montant_ttc"]
            recue.siren_destinataire = donnees.get("siren_acheteur") or ""
            # affectation par le SIREN de l'adresse électronique du destinataire (repli : propriétaire de la connexion)
            recue.proprietaire = proprietaire_pour(recue.siren_destinataire) or connexion.proprietaire
            if recue.siren_destinataire and recue.siren_destinataire != siren_du_proprietaire(recue.proprietaire):
                recue.message = (f"SIREN destinataire {recue.siren_destinataire} : aucun propriétaire avec ce SIRET, "
                                 f"affectée à {connexion.proprietaire.nom}.")
        else:
            recue.etat = FactureRecue.Etat.ILLISIBLE
            recue.message = recue.message or "Fichier sans données de facture électronique lisibles."
            bilan["illisibles"] += 1
        recue.save()
        connues.add(identifiant)
        bilan["nouvelles"] += 1
        if lu:
            bien = bien_pour(recue.proprietaire, donnees)
            if bien:
                try:
                    if ranger(recue, bien):
                        bilan["rangees"] += 1
                except ErreurPlateforme as e:
                    recue.message = str(e)[:255]
                    recue.save(update_fields=["message"])
            else:
                bilan["a_ranger"] += 1
        prise_en_charge(recue)
    bilan["statuts"] = relever_statuts(connexion)
    connexion.derniere_releve, connexion.dernier_message = timezone.now(), ""
    connexion.save(update_fields=["derniere_releve", "dernier_message", "modifie_le"])
    return bilan


def resume(bilan):
    morceaux = [f"{bilan['nouvelles']} nouvelle{'s' if bilan['nouvelles'] > 1 else ''} facture{'s' if bilan['nouvelles'] > 1 else ''}"]
    if bilan["rangees"]:
        morceaux.append(f"{bilan['rangees']} rangée{'s' if bilan['rangees'] > 1 else ''} dans « À classer »")
    if bilan["a_ranger"]:
        morceaux.append(f"{bilan['a_ranger']} attend{'ent' if bilan['a_ranger'] > 1 else ''} le choix du bien")
    if bilan.get("statuts"):
        morceaux.append(f"{bilan['statuts']} statut{'s' if bilan['statuts'] > 1 else ''} mis à jour")
    if bilan["illisibles"]:
        morceaux.append(f"{bilan['illisibles']} illisible{'s' if bilan['illisibles'] > 1 else ''}")
    return ", ".join(morceaux) + "."


def relever_tout():
    """Tâche quotidienne : chaque connexion active, une ligne de compte rendu par propriétaire."""
    from .models import ConnexionPlateforme

    lignes = []
    for connexion in ConnexionPlateforme.objects.filter(actif=True).select_related("proprietaire"):
        if not connexion.complete:
            continue
        try:
            bilan = relever(connexion)
        except Exception as e:  # noqa: BLE001 — un propriétaire en erreur n'empêche pas les suivants
            if not isinstance(e, ErreurPlateforme):
                journal.exception("Relève Super PDP : %s", connexion)
                e = f"erreur inattendue ({e.__class__.__name__} : {e})"
            connexion.dernier_message = f"Relève automatique : {e}"[:255]
            connexion.save(update_fields=["dernier_message"])
            lignes.append(f"{connexion.proprietaire.nom} : {e}")
        else:
            lignes.append(f"{connexion.proprietaire.nom} : {resume(bilan)}")
    return lignes


def nombre_a_ranger():
    from .models import FactureRecue

    return FactureRecue.objects.filter(etat=FactureRecue.Etat.A_RANGER).count()
