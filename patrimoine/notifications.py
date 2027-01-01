"""Notifications sur le téléphone (Web Push) : Paramètres › Notifications.

- Chaque utilisateur active ou coupe ses notifications et coche ce qu'il veut recevoir (TYPES).
- Le téléphone s'abonne depuis la page (bouton « Activer sur cet appareil ») : le navigateur donne une adresse d'envoi
  et des clés, gardées dans AppareilNotification. Sur iPhone, il faut d'abord ajouter l'appli à l'écran d'accueil.
- Un résumé par jour, à l'heure choisie (minuteur kozilou-notifications toutes les heures sur le serveur) : ce qui est à
  faire aujourd'hui ou en retard, dans les sujets cochés. Rien à signaler : pas de notification.
- Un dossier de candidature reçu, lui, part tout de suite.
Tout est rangé dans la vraie base (comme l'abonnement à l'agenda) : le téléphone n'a pas le cookie du mode test."""
import base64
import json
import logging

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

journal = logging.getLogger(__name__)
BASE = "default"

# (code, libellé, module de droits nécessaire, détail affiché sous la case)
TYPES = [
    ("releve", "Relevé de banque à saisir", "loyers", "Nouvelles lignes remontées par la banque, pas encore rangées."),
    ("taches", "Rappels et tâches", "outils", "Vos rappels, les tâches d'entrée / sortie et les dossiers de bail à traiter, le jour J ou en retard."),
    ("loyers", "Loyers impayés", "loyers", "Loyers non réglés plus de 5 jours après l'échéance."),
    ("echeances", "Échéances des baux", "outils", "Révision IRL, attestations d'assurance et de chaudière, DPE, congé pour vente, envois à valider, accord banque."),
    ("tresorerie", "Solde bancaire négatif", "loyers", "Un compte à découvert, ou qui le sera d'après la prévision de trésorerie."),
    ("candidatures", "Candidatures reçues", "relocation", "Tout de suite, quand un candidat envoie son dossier ou son dossier de bail."),
]
CODES = [c for c, *_ in TYPES]
PAR_DEFAUT = ["releve", "taches", "loyers", "candidatures"]
GENRES_TACHES = {"rappels", "entrees"}
GENRES_ECHEANCES = {"revisions", "assurances", "chaudieres", "dpe", "conges", "envois"}
HEURES = list(range(6, 23))


def types_permis(user):
    from . import droits

    return [t for t in TYPES if droits.niveau(user, t[2])]


def reglages(user, creer=False):
    from .models import ReglagesNotifications

    r = ReglagesNotifications.objects.using(BASE).filter(utilisateur_id=user.pk).first()
    if r is None and creer:
        r = ReglagesNotifications.objects.using(BASE).create(utilisateur_id=user.pk, types=",".join(PAR_DEFAUT))
    return r


def cles():
    """(clé publique pour le navigateur, clé privée PEM) ; créées au premier appel."""
    from .models import ClesNotifications

    c = ClesNotifications.objects.using(BASE).first()
    if c is None:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        k = ec.generate_private_key(ec.SECP256R1())
        brut = k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        c = ClesNotifications.objects.using(BASE).create(
            publique=base64.urlsafe_b64encode(brut).rstrip(b"=").decode(),
            privee=k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                   serialization.NoEncryption()).decode())
    return c.publique, c.privee


def nom_appareil(agent):
    """« iPhone · Safari », « Android · Chrome »… d'après le navigateur, pour reconnaître l'appareil dans la liste."""
    a = agent or ""
    systeme = ("iPhone" if "iPhone" in a else "iPad" if "iPad" in a else "Android" if "Android" in a else "Mac" if "Macintosh" in a
               else "Windows" if "Windows" in a else "Linux" if "Linux" in a else "Appareil")
    nav = ("Edge" if "Edg/" in a else "Firefox" if "Firefox" in a else "Samsung" if "SamsungBrowser" in a
           else "Chrome" if "Chrome" in a or "CriOS" in a else "Safari" if "Safari" in a else "")
    return f"{systeme} · {nav}" if nav else systeme


def adresse_du_site():
    hote = next((h for h in settings.ALLOWED_HOSTS if "." in h), "")
    return f"https://{hote}" if hote else ""


def _envoyer_a(appareil, message, privee):
    """Envoie à un appareil. False si l'appareil n'existe plus (désabonné, appli supprimée) : il est alors retiré."""
    from py_vapid import Vapid
    from pywebpush import WebPushException, webpush

    try:
        webpush({"endpoint": appareil.endpoint, "keys": {"p256dh": appareil.p256dh, "auth": appareil.auth}},
                json.dumps(message), vapid_private_key=Vapid.from_pem(privee.encode()),
                vapid_claims={"sub": f"mailto:{settings.SITE_EDITEUR.get('email') or 'contact@kozilou.fr'}"},
                ttl=12 * 3600, timeout=10)
    except WebPushException as e:
        code = getattr(getattr(e, "response", None), "status_code", None)
        if code in (404, 410):
            appareil.delete(using=BASE)
            return False
        appareil.derniere_erreur = f"{code or ''} {e}".strip()[:300]
        appareil.save(using=BASE, update_fields=["derniere_erreur"])
        return False
    except Exception as e:  # noqa: BLE001 — réseau coupé, clé refusée : noté sur l'appareil, rien ne casse
        journal.exception("Notification impossible")
        appareil.derniere_erreur = f"{e.__class__.__name__} : {e}"[:300]
        appareil.save(using=BASE, update_fields=["derniere_erreur"])
        return False
    appareil.dernier_envoi, appareil.derniere_erreur = timezone.now(), ""
    appareil.save(using=BASE, update_fields=["dernier_envoi", "derniere_erreur"])
    return True


def envoyer(user, titre, texte, url="/admin/", tag="kozilou"):
    """Envoie une notification à tous les appareils de l'utilisateur. Rend le nombre d'appareils atteints."""
    from .models import AppareilNotification

    appareils = list(AppareilNotification.objects.using(BASE).filter(utilisateur_id=user.pk))
    if not appareils:
        return 0
    _, privee = cles()
    message = {"title": titre, "body": texte, "url": url, "tag": tag}
    return sum(_envoyer_a(a, message, privee) for a in appareils)


def _pluriel(n, mot, mots=None):
    return f"{n} {mot if n == 1 else (mots or mot + 's')}"


def resume(user, aujourdhui=None):
    """Lignes du résumé du jour pour cet utilisateur, d'après les sujets cochés et ses droits : [(texte, url)]."""
    r = reglages(user)
    if r is None or not r.actif:
        return []
    aujourdhui = aujourdhui or timezone.localdate()
    choisis = set(r.liste_types) & {c for c, *_ in types_permis(user)}
    lignes = []
    if "releve" in choisis:
        from . import tresorerie
        from .models import LigneReleve

        n = LigneReleve.objects.filter(statut="a_traiter", compte__in=tresorerie.comptes_suivis()).count()
        if n:
            lignes.append((f"🏦 {_pluriel(n, 'ligne')} du relevé à saisir", reverse("releve_banque")))
    if choisis & {"taches", "loyers", "echeances"}:
        from . import rappels

        items = [i for i in rappels.a_faire(aujourdhui, horizon_jours=0, avec_taches=True) if i["date"] <= aujourdhui]
        taches = [i for i in items if i["genre"] in GENRES_TACHES]
        loyers = [i for i in items if i["genre"] == "loyers"]
        echeances = [i for i in items if i["genre"] in GENRES_ECHEANCES or i["categorie"] == "Banque"]
        if "taches" in choisis and taches:
            retard = sum(1 for i in taches if i["en_retard"])
            texte = f"✅ {_pluriel(len(taches), 'rappel ou tâche', 'rappels ou tâches')}"
            texte += f" (dont {retard} en retard)" if retard and retard < len(taches) else " en retard" if retard else " pour aujourd'hui"
            if len(taches) == 1:
                texte = f"✅ {taches[0]['titre']}" + (" (en retard)" if retard else "")
            lignes.append((texte, reverse("a_faire")))
        if "loyers" in choisis and loyers:
            total = sum((i["montant"] or 0) for i in loyers)
            lignes.append((f"💶 {_pluriel(len(loyers), 'loyer impayé', 'loyers impayés')} : {total:,.2f} €".replace(",", " ").replace(".", ","),
                           reverse("a_faire")))
        if "echeances" in choisis and echeances:
            texte = f"📅 {echeances[0]['titre']}" if len(echeances) == 1 else f"📅 {_pluriel(len(echeances), 'échéance')} de bail à traiter"
            lignes.append((texte, reverse("a_faire")))
    if "tresorerie" in choisis:
        from . import tresorerie

        try:
            alertes = tresorerie.alertes(aujourdhui)
        except Exception:  # noqa: BLE001 — la prévision ne doit pas empêcher le reste du résumé
            journal.exception("Notifications : prévision de trésorerie")
            alertes = []
        if alertes:
            a = alertes[0]
            quand = "aujourd'hui" if a["genre"] != "prevu" else f"le {a['date']:%d/%m}"
            texte = f"⚠️ {a['compte'].nom} : solde négatif {quand}"
            if len(alertes) > 1:
                texte += f" (+{len(alertes) - 1} autre{'s' if len(alertes) > 2 else ''})"
            lignes.append((texte, reverse("tresorerie_prevision")))
    lignes += _ligne_indexation(user)
    return lignes


def _ligne_indexation(user):
    """Administrateur du site seulement : pages du site que Google n'a pas indexées ou n'arrive pas à lire (une seule
    fois par page, d'après la vérification de la nuit ; Paramètres › Indexation Google)."""
    from espaces import aiguillage

    if not (user.is_superuser and aiguillage.principal()):
        return []
    from blog import search_console

    try:
        alerte = search_console.alerte_telephone()
    except Exception:  # noqa: BLE001 — l'indexation ne doit pas empêcher le reste du résumé
        journal.exception("Notifications : indexation Google")
        return []
    return [("🔎 " + search_console.texte_alerte(alerte), reverse("indexation_google"))] if alerte else []


def envoyer_resume(user, aujourdhui=None):
    """Envoie le résumé du jour s'il y a quelque chose à signaler. Rend le nombre d'appareils atteints."""
    lignes = resume(user, aujourdhui)
    if not lignes:
        return 0
    url = lignes[0][1] if len({u for _, u in lignes}) == 1 else "/admin/"
    titre = "Kozilou : " + ("1 chose à voir" if len(lignes) == 1 else f"{len(lignes)} choses à voir")
    n = envoyer(user, titre, "\n".join(t for t, _ in lignes), url=url, tag="resume")
    if n and any(u == reverse("indexation_google") for _, u in lignes):
        from blog import search_console

        alerte = search_console.alerte_telephone()
        search_console.marquer_notifiees(alerte["adresses"] if alerte else [])
    return n


def envoyer_resumes(maintenant=None):
    """Appelé toutes les heures : résumé du jour à chaque utilisateur dont l'heure est passée et qui ne l'a pas encore eu."""
    from .models import ReglagesNotifications

    maintenant = timezone.localtime(maintenant or timezone.now())
    aujourdhui = maintenant.date()
    envoyes = 0
    a_faire = (ReglagesNotifications.objects.using(BASE).filter(actif=True, heure__lte=maintenant.hour, utilisateur__is_active=True,
                                                                  utilisateur__appareils_notification__isnull=False)
               .exclude(dernier_resume=aujourdhui).select_related("utilisateur").distinct())
    for r in a_faire:
        # noté avant l'envoi : une erreur ne fait pas repartir le résumé toutes les heures
        ReglagesNotifications.objects.using(BASE).filter(pk=r.pk).update(dernier_resume=aujourdhui)
        from espaces.aiguillage import espace_de

        with espace_de(r.utilisateur):  # résumé calculé dans l'espace de la personne, jamais dans celui d'un autre
            envoyes += 1 if envoyer_resume(r.utilisateur, aujourdhui) else 0
    return envoyes


def candidature_recue(candidature, etape="dossier"):
    """Tout de suite : un candidat vient d'envoyer son dossier (ou son dossier de bail)."""
    from django.contrib.auth.models import User

    from . import droits

    nom = f"{candidature.prenom} {candidature.nom}".strip() or "Un candidat"
    titre = "Dossier de bail reçu" if etape == "bail" else "Nouvelle candidature"
    texte = f"{nom} · {candidature.lot}" + (" : le bail est à créer" if etape == "bail" else "")
    url = reverse("admin:patrimoine_candidature_change", args=[candidature.pk])
    from espaces.aiguillage import utilisateurs_de_l_espace

    # seulement les comptes de l'espace où la candidature est arrivée
    for user in utilisateurs_de_l_espace(User.objects.using(BASE).filter(is_active=True, is_staff=True, reglages_notifications__actif=True,
                                                                         reglages_notifications__types__contains="candidatures")):
        if droits.niveau(user, "relocation"):
            try:
                envoyer(user, titre, texte, url=url, tag=f"candidature-{candidature.pk}")
            except Exception:  # noqa: BLE001 — jamais bloquant pour le candidat
                journal.exception("Notification de candidature impossible")
