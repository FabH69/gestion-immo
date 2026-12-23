"""Synchroniser le relevé d'un compte bancaire avec la banque (Enable Banking) : réglage de l'application, connexion
d'un compte (accord donné sur la page de la banque), retour de la banque et récupération des opérations."""
from datetime import date, timedelta

from django.conf import settings
from django.contrib import admin, messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .. import droits, enable_banking, rapprochement
from ..enable_banking import ErreurBanque
from ..models import AccesBanque, CompteBancaire, ExecutionTache, ExerciceBancaire, SynchroBancaire



def _psu(request):
    """Vous êtes devant l'écran : adresse IP et navigateur transmis à la banque (pas de limite de 4 par jour)."""
    ip = (request.META.get("HTTP_X_REAL_IP") or request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0]
          or request.META.get("REMOTE_ADDR", "")).strip()
    return {"ip": ip, "agent": request.META.get("HTTP_USER_AGENT", "")}


def adresse_retour(request):
    return request.build_absolute_uri(reverse("retour_banque"))


def _releve(compte):
    return f"{reverse('releve_banque')}?compte={compte.pk}"


def connexion_bancaire(request):
    """Réglages › Connexion à la banque : identifiant de l'application Enable Banking et sa clé privée (.pem)."""
    acces = AccesBanque.objects.filter(pk=1).first()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "enregistrer":
            acces = acces or AccesBanque()
            acces.application_id = request.POST.get("application_id", "").strip()
            fichier = request.FILES.get("cle")
            if fichier:
                texte = fichier.read().decode("utf-8", "ignore").strip()
                try:
                    taille = enable_banking.verifier_cle(texte)
                except ErreurBanque as e:
                    messages.error(request, f"Clé non enregistrée : {e}")
                    return redirect("connexion_bancaire")
                acces.cle_privee = texte
                messages.success(request, f"Clé privée enregistrée (RSA {taille} bits).")
            if not acces.application_id:
                messages.error(request, "Indiquez l'identifiant de l'application (Application ID).")
                return redirect("connexion_bancaire")
            acces.save()
            messages.success(request, "Réglage enregistré.")
        elif action == "tester":
            if not AccesBanque.actuel():
                messages.error(request, "Enregistrez d'abord l'identifiant et la clé de l'application.")
            else:
                try:
                    n = len(enable_banking.appel(AccesBanque.actuel(), "GET", "/aspsps", params={"country": "FR"}).get("aspsps", []))
                except ErreurBanque as e:
                    messages.error(request, f"Connexion impossible : {e}")
                else:
                    messages.success(request, f"Connexion à Enable Banking réussie : {n} banques françaises disponibles.")
        return redirect("connexion_bancaire")
    contexte = {**admin.site.each_context(request), "title": "Connexion à la banque", "acces": acces,
                "adresse_retour": adresse_retour(request), "domaine": enable_banking.DOMAINE,
                "comptes": CompteBancaire.objects.filter(actif=True).select_related("proprietaire", "synchro"),
                "tache": ExecutionTache.objects.filter(code="quotidienne").first(),
                "sur_vps": getattr(settings, "HEBERGEMENT", "") == "vps"}
    return render(request, "patrimoine/connexion_bancaire.html", contexte)


@require_POST
def synchro_compte(request, pk):
    """Boutons du Relevé de banque : connecter le compte à sa banque, synchroniser, renouveler l'accord, arrêter."""
    compte = get_object_or_404(CompteBancaire, pk=pk)
    retour = _releve(compte)
    if droits.niveau(request.user, "loyers") != droits.MODIFICATION:
        messages.error(request, "Vous n'avez pas le droit de modifier les relevés.")
        return redirect(retour)
    acces = AccesBanque.actuel()
    if acces is None:
        messages.error(request, "La connexion à la banque n'est pas encore réglée : identifiant et clé de l'application.")
        return redirect("connexion_bancaire")
    action = request.POST.get("action")
    synchro = SynchroBancaire.objects.filter(compte=compte).first()
    try:
        if action == "connecter":
            banque = request.POST.get("banque", "").strip() or (synchro.banque if synchro else "")
            if not banque:
                messages.error(request, "Choisissez votre banque dans la liste.")
                return redirect(retour)
            synchro = synchro or SynchroBancaire(compte=compte)
            synchro.banque = banque
            synchro.type_client = request.POST.get("type_client") or synchro.type_client
            if not synchro.pk:
                synchro.save()
            return redirect(enable_banking.demarrer(acces, synchro, adresse_retour(request), _psu(request)))
        if synchro is None:
            return redirect(retour)
        if action == "choisir":
            uid = request.POST.get("uid", "")
            if uid in {c["uid"] for c in synchro.comptes_proposes}:
                synchro.compte_uid = uid
                synchro.save(update_fields=["compte_uid"])
                action = "synchroniser"
        if action == "arreter":
            enable_banking.oublier(acces, synchro)
            messages.success(request, "Connexion à la banque arrêtée pour ce compte. Les lignes déjà reçues restent dans le relevé.")
        elif action == "synchroniser":
            imp = synchroniser(acces, synchro, psu=_psu(request), depuis=_date_choisie(request))
            _annoncer(request, imp)
    except ErreurBanque as e:
        messages.error(request, f"Banque : {e}")
        if synchro and synchro.pk:
            synchro.dernier_message = str(e)[:255]
            synchro.save(update_fields=["dernier_message"])
    return redirect(retour)


def _date_choisie(request):
    from datetime import date

    try:
        return date.fromisoformat(request.POST.get("depuis", ""))
    except ValueError:
        return None


def _annoncer(request, imp):
    texte = f"Synchronisation : {imp.nb_lignes} opération(s) reçue(s) de la banque, {imp.nb_nouvelles} nouvelle(s)"
    deja = imp.nb_lignes - imp.nb_nouvelles - sum(imp.ecartees.values())
    texte += f" ({deja} déjà dans le relevé)." if deja > 0 else "."
    messages.success(request, f"{texte} {imp.controle}")
    limite = getattr(imp, "historique_limite", None)
    if limite:
        depuis, premiere = limite
        debut = f"à partir du {premiere:%d/%m/%Y} seulement" if premiere else "aucune opération de cette période"
        messages.warning(request, f"Vous avez demandé les opérations depuis le {depuis:%d/%m/%Y}, la banque a rendu {debut}. "
                                  "Beaucoup de banques ne donnent que les 90 derniers jours, sauf dans l'heure qui suit votre "
                                  "accord. Pour la période manquante : cliquez « Redonner l'accord » (la synchronisation qui "
                                  "suit le retour de la banque remonte au 1er janvier), ou importez le relevé de la banque "
                                  "(fichier CSV, OFX ou PDF) de ces mois-là ; les lignes déjà là ne sont pas reprises.")
    for annee, n in sorted(imp.ecartees.items()):
        messages.warning(request, f"{n} ligne(s) de {annee} non ajoutée(s) : la saisie {annee} de ce compte est verrouillée. "
                                  f"Pour les ajouter, {ExerciceBancaire.comment_debloquer}.")


HISTORIQUE_COURT = 80  # jours : au-delà, on demande « tout ce que la banque a » (stratégie longest)


def debut_annee():
    """1er janvier de l'année en cours (de l'année d'avant en tout début d'année, pour ne pas perdre décembre)."""
    return date((timezone.localdate() - timedelta(days=90)).year, 1, 1)


def debut_synchro(synchro):
    """Depuis quand récupérer : une semaine avant la dernière ligne reçue de la banque (une opération peut être
    comptabilisée quelques jours après), sinon depuis le 1er janvier (première synchro du compte)."""
    derniere = synchro.compte.lignes.filter(releve__format="API").order_by("-date").values_list("date", flat=True).first()
    return (derniere - timedelta(days=7)) if derniere else debut_annee()


def synchroniser(acces, synchro, psu=None, depuis=None, apres_accord=False):
    """apres_accord : on revient de la page de la banque. C'est le seul moment où beaucoup de banques donnent plus de
    90 jours d'historique : on remonte alors au 1er janvier, les lignes déjà là n'étant pas reprises."""
    if not synchro.connecte:
        raise ErreurBanque("l'accord avec la banque a pris fin. Cliquez sur « Renouveler l'accord »." if synchro.expire
                           else "ce compte n'est pas connecté à la banque.")
    depuis = depuis or debut_synchro(synchro)
    if apres_accord:
        depuis = min(depuis, debut_annee())
    loin = (timezone.localdate() - depuis).days > HISTORIQUE_COURT
    lu = enable_banking.recuperer(acces, synchro, depuis, psu=psu, plus_long=loin)
    imp, _ = rapprochement.ajouter_lignes(synchro.compte, f"Synchro {synchro.banque}", lu)
    synchro.derniere_synchro = timezone.now()
    synchro.dernier_message = f"{imp.nb_nouvelles} nouvelle(s) ligne(s) le {timezone.localtime():%d/%m/%Y à %H:%M}."
    if synchro.compte.validation_auto and imp.nb_nouvelles:  # option du compte : les sûres validées sans attendre
        n = rapprochement.valider_sures(synchro.compte, auto=True)
        imp.validees_auto = n
        if n:
            synchro.dernier_message = synchro.dernier_message[:-1] + f", dont {n} sûre(s) validée(s) toute(s) seule(s)."
    imp.historique_limite = None
    premiere = getattr(lu, "premiere_dispo", None)
    if loin and (premiere is None or (premiere - depuis).days > 31):
        # la banque n'a pas rendu le début de la période demandée : en général, plus de 90 jours après l'accord
        imp.historique_limite = (depuis, premiere)
        synchro.dernier_message += (f" Opérations rendues par la banque à partir du {premiere:%d/%m/%Y} seulement (demandé depuis "
                                    f"le {depuis:%d/%m/%Y})." if premiere else
                                    f" La banque n'a rendu aucune opération depuis le {depuis:%d/%m/%Y}.")
    synchro.dernier_message = synchro.dernier_message[:255]
    synchro.save(update_fields=["derniere_synchro", "dernier_message"])
    return imp


def retour_banque(request):
    """La banque renvoie ici après l'accord (?code=…&state=…) ou un refus (?error=…)."""
    etat = request.GET.get("state", "")
    synchro = SynchroBancaire.objects.filter(etat=etat).select_related("compte").first() if etat else None
    if synchro is None:
        messages.error(request, "Retour de la banque non reconnu (lien expiré ou déjà utilisé). Recommencez la connexion "
                                "depuis le Relevé de banque.")
        return redirect("releve_banque")
    retour = _releve(synchro.compte)
    if request.GET.get("error") or not request.GET.get("code"):
        synchro.etat = ""
        synchro.dernier_message = f"Accord refusé ou annulé à la banque ({request.GET.get('error_description') or request.GET.get('error') or 'sans code'})."[:255]
        synchro.save(update_fields=["etat", "dernier_message"])
        messages.error(request, synchro.dernier_message)
        return redirect(retour)
    acces = AccesBanque.actuel()
    try:
        comptes = enable_banking.terminer(acces, synchro, request.GET["code"], psu=_psu(request))
    except ErreurBanque as e:
        messages.error(request, f"Banque : {e}")
        return redirect(retour)
    if not comptes:
        messages.error(request, "La banque n'a rendu aucun compte. En mode gratuit (restreint), le compte doit d'abord être "
                                "lié à votre application sur enablebanking.com (« Link accounts »).")
        return redirect(retour)
    if synchro.a_choisir:
        messages.warning(request, f"La banque a rendu {len(comptes)} comptes : choisissez celui qui correspond à « {synchro.compte.nom} ».")
        return redirect(retour + "#synchro")
    messages.success(request, f"Compte connecté à {synchro.banque} jusqu'au {timezone.localtime(synchro.valide_jusqu):%d/%m/%Y}.")
    try:
        _annoncer(request, synchroniser(acces, synchro, psu=_psu(request), apres_accord=True))
    except ErreurBanque as e:
        messages.error(request, f"Banque : {e}")
    return redirect(retour)


def contexte_releve(request, compte):
    """Bloc « Synchroniser avec la banque » du Relevé de banque."""
    acces = AccesBanque.actuel()
    synchro = SynchroBancaire.objects.filter(compte=compte).first()
    liste = []
    if acces and not (synchro and synchro.connecte):
        try:
            liste = sorted({b.get("name", "") for b in enable_banking.banques(acces, synchro.pays if synchro else "FR")} - {""})
        except ErreurBanque as e:
            messages.warning(request, f"Liste des banques indisponible : {e}")
    return {"acces_banque": acces, "synchro": synchro, "banques_eb": liste,
            "depuis_synchro": debut_synchro(synchro) if synchro and synchro.connecte else None,
            "types_client": SynchroBancaire.TypeClient.choices,
            "type_conseille": SynchroBancaire.TypeClient.PERSONNEL if compte.proprietaire.type == "nom_propre" else SynchroBancaire.TypeClient.PRO,
            "url_connexion_bancaire": reverse("connexion_bancaire"), "url_synchro": reverse("synchro_compte", args=[compte.pk])}
