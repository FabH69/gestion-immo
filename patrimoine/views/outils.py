"""Rappels et tâches, recherche, notes, fichiers privés, sauvegardes et test des mails."""
from datetime import datetime
from urllib.parse import quote

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from ..models import Bail, Candidature, JournalFait, Lot, Rappel, Tache


def _retour(request):
    """Retour à la page d'où vient le clic (page À faire ou accueil)."""
    suite = request.POST.get("next") or request.GET.get("next")
    if suite and url_has_allowed_host_and_scheme(suite, allowed_hosts={request.get_host()}):
        return redirect(suite)
    return redirect("admin:index")


def _lieu(bail):
    noms = ", ".join(str(l) for l in bail.locataires.all())
    return f"{bail.lot} – {noms}" if noms else str(bail.lot)


@staff_member_required
def rappel_agenda(request, pk):
    """Fichier .ics d'un rappel : « Ajouter à mon agenda » l'ouvre dans le calendrier du téléphone ou de l'ordinateur."""
    from django.http import HttpResponse, HttpResponseForbidden

    from ..agenda import fichier_ics

    if not request.user.has_perm("patrimoine.view_rappel"):
        return HttpResponseForbidden()
    rappel = get_object_or_404(Rappel.objects.select_related("bien"), pk=pk)
    lien = request.build_absolute_uri(reverse("admin:patrimoine_rappel_change", args=[pk]))
    reponse = HttpResponse(fichier_ics(rappel, lien), content_type="text/calendar; charset=utf-8")
    reponse["Content-Disposition"] = f'attachment; filename="rappel-{pk}.ics"'
    return reponse


@staff_member_required
@require_POST
def rappel_fait(request, type_rappel, pk):
    """Bouton « Fait » du bloc À faire de la page d'accueil."""
    aujourdhui = timezone.localdate()
    if type_rappel == "assurance":
        bail = get_object_or_404(Bail, pk=pk)
        Bail.objects.filter(pk=pk).update(date_attestation_assurance=aujourdhui)
        JournalFait.objects.create(titre="Attestation d'assurance habitation reçue", detail=_lieu(bail), categorie="Assurance",
                                   url=reverse("admin:patrimoine_bail_change", args=[pk]))
        messages.success(request, "Attestation d'assurance notée comme reçue aujourd'hui.")
    elif type_rappel == "chaudiere":
        lot = get_object_or_404(Lot, pk=pk)
        Lot.objects.filter(pk=pk).update(date_entretien_chaudiere=aujourdhui)
        JournalFait.objects.create(titre="Attestation d'entretien de la chaudière reçue", detail=str(lot), categorie="Chaudière",
                                   url=reverse("admin:patrimoine_lot_change", args=[pk]))
        messages.success(request, "Entretien de la chaudière noté à la date d'aujourd'hui.")
    elif type_rappel == "revision":
        # Révision traitée hors de l'appli (le choix de ne pas réviser a son propre bouton : ne_pas_reviser).
        bail = get_object_or_404(Bail, pk=pk)
        echeance = bail.prochaine_revision(aujourdhui)
        if echeance:
            Bail.objects.filter(pk=pk).update(date_derniere_revision=echeance)
            JournalFait.objects.create(titre=f"Révision du loyer du {echeance:%d/%m/%Y} traitée", detail=_lieu(bail), categorie="Révision",
                                       url=reverse("admin:patrimoine_bail_change", args=[pk]))
        messages.success(request, "Révision notée comme traitée.")
    elif type_rappel == "conge":
        # congé pour vente délivré, ou décision de ne pas vendre à cette échéance : le rappel passe à l'échéance suivante
        bail = get_object_or_404(Bail, pk=pk)
        conge = bail.conge_pour_vente(aujourdhui)
        if conge:
            Bail.objects.filter(pk=pk).update(conge_vente_traite=conge["echeance"])
            JournalFait.objects.create(titre=f"Congé pour vente de l'échéance du {conge['echeance']:%d/%m/%Y} traité", detail=_lieu(bail),
                                       categorie="Congé", url=reverse("admin:patrimoine_bail_change", args=[pk]))
        messages.success(request, "Congé pour vente noté comme traité : le rappel reviendra avant l'échéance suivante.")
    elif type_rappel == "rappel":
        rappel = get_object_or_404(Rappel, pk=pk)
        JournalFait.objects.create(titre=rappel.titre, detail=str(rappel.bien or ""), categorie=rappel.get_categorie_display(),
                                   url=reverse("admin:patrimoine_rappel_change", args=[pk]))
        rappel.marquer_fait()
        messages.success(request, "Rappel marqué comme fait.")
    elif type_rappel == "tache":
        tache = get_object_or_404(Tache, pk=pk)
        tache.faite = True
        tache.save()
        messages.success(request, tache.message or "Tâche cochée.")
    return _retour(request)


@staff_member_required
def a_faire(request):
    """Page « À faire » : loyers, révisions, assurances, entrées et sorties et rappels saisis, en une seule liste."""
    from collections import Counter

    from .. import droits
    from ..rappels import GENRES, HISTORIQUE_JOURS, a_faire as calculer, deja_fait

    aujourdhui = timezone.localdate()
    jours = int(request.GET["jours"]) if request.GET.get("jours") in ("30", "90", "365") else 30
    vue = "fait" if request.GET.get("vue") == "fait" else ""
    genre = request.GET.get("type", "")
    relocation = droits.niveau(request.user, "relocation")
    items = calculer(aujourdhui, jours, avec_taches=bool(relocation))
    comptes = Counter(i["genre"] for i in items)
    filtres = [{"code": code, "libelle": libelle, "nombre": comptes[code]} for code, libelle in GENRES
               if comptes[code] or code in ("loyers", "revisions", "assurances", "rappels") or (code == "entrees" and relocation)]
    if genre not in comptes and genre not in {f["code"] for f in filtres}:
        genre = ""
    modifiable = {"outils": droits.niveau(request.user, "outils") == droits.MODIFICATION,
                  "entrees": relocation == droits.MODIFICATION}
    lignes = deja_fait(aujourdhui) if vue == "fait" else [i for i in items if not genre or i["genre"] == genre]
    for i in lignes:
        i["cochable"] = bool(i.get("action")) and modifiable["entrees" if i.get("genre") == "entrees" else "outils"]
    return render(request, "patrimoine/a_faire.html", {
        **admin.site.each_context(request), "title": "À faire", "lignes": lignes, "filtres": filtres, "genre": genre, "vue": vue,
        "jours": jours, "total": len(items), "retard": sum(i["en_retard"] for i in items), "historique_jours": HISTORIQUE_JOURS,
        "peut_ajouter": modifiable["outils"], "ici": request.get_full_path(),
    })


@require_POST
def ne_plus_rappeler(request, type_rappel, pk):
    """Lien « Ne plus rappeler » du bloc À faire : la révision ou l'assurance de ce bail quitte la liste pour de bon.
    Le rappel se réactive sur la fiche du bail (cases « Rappel de la révision annuelle » et « Rappel annuel de l'attestation »)."""
    bail = get_object_or_404(Bail, pk=pk)
    champ, libelle = {"revision": ("rappel_revision", "révision du loyer"),
                      "assurance": ("rappel_assurance", "attestation d'assurance"),
                      "conge": ("rappel_conge_vente", "congé pour vente")}.get(type_rappel, (None, None))
    if champ:
        Bail.objects.filter(pk=pk).update(**{champ: False})
        JournalFait.objects.create(titre=f"Rappel de {libelle} désactivé", detail=_lieu(bail), categorie={"revision": "Révision", "conge": "Congé"}.get(type_rappel, "Assurance"),
                                   url=reverse("admin:patrimoine_bail_change", args=[pk]))
        messages.success(request, f"{_lieu(bail)} : {'le' if type_rappel == 'conge' else 'la'} {libelle} ne sera plus rappelé{'' if type_rappel == 'conge' else 'e'}. Pour la réactiver, cochez la case sur la fiche du bail.")
    return _retour(request)


@staff_member_required
@require_POST
def ne_pas_reviser(request, pk):
    """Bouton « Ne pas réviser cette année » : la révision en attente est fermée et repart pour un an.
    Trace : l'année passe « Non révisée » dans l'historique du bail, et la décision va dans « Déjà fait »."""
    from .. import droits
    from ..models import RevisionReportee

    bail = get_object_or_404(Bail, pk=pk)
    if droits.niveau(request.user, "outils") != droits.MODIFICATION and not request.user.has_perm("patrimoine.change_bail"):
        messages.error(request, "Vous n'avez pas le droit de modifier ce bail.")
        return _retour(request)
    from ..rappels import PREAVIS_JOURS

    anniversaire, prochaine = RevisionReportee.reporter(bail, timezone.localdate(), PREAVIS_JOURS)
    if anniversaire:
        JournalFait.objects.create(titre=f"Révision du loyer du {anniversaire:%d/%m/%Y} non appliquée",
                                   detail=f"{_lieu(bail)} · prochaine révision le {prochaine:%d/%m/%Y}", categorie="Révision",
                                   url=reverse("admin:patrimoine_bail_change", args=[pk]))
        messages.success(request, f"{_lieu(bail)} : loyer non révisé cette année. Prochaine révision le {prochaine:%d/%m/%Y}.")
    else:
        messages.info(request, "Aucune révision en attente sur ce bail.")
    return _retour(request)


@staff_member_required
@require_POST
def assurance_non_disponible(request, pk):
    """Bouton « Non disponible » de l'attestation d'assurance : elle n'est pas demandée pour l'échéance en cours (plus de ligne
    dans À faire, plus d'envoi automatique) et revient à l'échéance suivante. Trace dans « Déjà fait »."""
    from .. import droits
    from ..rappels import _ajouter_mois, echeance_assurance

    bail = get_object_or_404(Bail, pk=pk)
    if droits.niveau(request.user, "outils") != droits.MODIFICATION and not request.user.has_perm("patrimoine.change_bail"):
        messages.error(request, "Vous n'avez pas le droit de modifier ce bail.")
        return _retour(request)
    echeance = echeance_assurance(bail, timezone.localdate())
    Bail.objects.filter(pk=pk).update(assurance_non_disponible=echeance)
    suivante = _ajouter_mois(echeance, 12)
    JournalFait.objects.create(titre=f"Attestation d'assurance non disponible (échéance du {echeance:%d/%m/%Y})",
                               detail=f"{_lieu(bail)} · redemandée le {suivante:%d/%m/%Y}", categorie="Assurance",
                               url=reverse("admin:patrimoine_bail_change", args=[pk]))
    messages.success(request, f"{_lieu(bail)} : attestation d'assurance notée non disponible, elle ne sera pas demandée cette année. "
                              f"Elle sera redemandée le {suivante:%d/%m/%Y}.")
    return _retour(request)


@require_POST
def tache_faite(request, pk):
    """Case à cocher du bloc « Entrées et sorties de locataires » de l'accueil."""
    tache = get_object_or_404(Tache, pk=pk)
    tache.faite = True
    tache.save()
    messages.success(request, f"Tâche « {tache.libelle} » cochée." + (f" {tache.message}" if tache.message else ""))
    return _retour(request)


@require_POST
def visale_faite(request, pk):
    """Bouton « C'est fait » de l'alerte rouge Visale de l'accueil : le contrat est complété sur visale.fr."""
    from django.utils import timezone

    from ..models import Candidature

    c = get_object_or_404(Candidature, pk=pk)
    c.visale_faite_le = timezone.localdate()
    c.save(update_fields=["visale_faite_le"])
    messages.success(request, f"Contrat Visale de {c.prenom} {c.nom} noté comme complété sur visale.fr.")
    return _retour(request)


@xframe_options_sameorigin  # aperçu des factures au survol (cadre sur la même adresse)
@staff_member_required
def fichier_prive(request, chemin):
    """Pièces d'identité des garants : visibles seulement une fois connecté à l'administration."""
    from django.core.exceptions import SuspiciousFileOperation
    from django.http import FileResponse, Http404

    from ..models import stockage_prive

    espace = getattr(request, "espace", None)
    dossier = chemin
    if chemin.startswith("espaces/"):
        # fichier d'un espace séparé (prive/espaces/<n>/<media|prive>/…) : seulement pour un membre de cet espace
        from django.conf import settings
        from django.core.files.storage import FileSystemStorage

        morceaux = chemin.split("/", 3)
        if (espace is None or len(morceaux) < 4 or morceaux[1] != str(espace.pk) or morceaux[2] not in ("media", "prive")):
            raise Http404
        stockage, dossier = FileSystemStorage(location=str(settings.PRIVE_ROOT)), morceaux[3]
    elif espace is not None:
        raise Http404  # les fichiers de l'espace principal ne s'ouvrent jamais depuis un espace séparé
    else:
        stockage = stockage_prive()
    try:
        if not stockage.exists(chemin):
            raise Http404
    except SuspiciousFileOperation:
        raise Http404
    if dossier.startswith("etats-des-lieux/"):
        # Photos d'état des lieux : nom tiré au hasard et jamais réécrit, le téléphone peut les garder en cache ;
        # ?vignette = petite image pour l'écran de saisie (la photo gardée, qui porte l'empreinte, n'est pas touchée)
        if request.GET.get("vignette"):
            from django.http import HttpResponse

            from ..edl import vignette

            reponse = HttpResponse(vignette(stockage, chemin), content_type="image/jpeg")
        else:
            reponse = FileResponse(stockage.open(chemin, "rb"), filename=chemin.rsplit("/", 1)[-1])
        reponse["Cache-Control"] = "private, max-age=2592000, immutable"
        return reponse
    return FileResponse(stockage.open(chemin, "rb"), filename=chemin.rsplit("/", 1)[-1])


@staff_member_required
def sauvegardes(request):
    """Paramètres › Sauvegardes : liste des sauvegardes du serveur, création et téléchargement."""
    from .. import sauvegarde

    if request.method == "POST" and request.POST.get("action") == "nettoyer_anciennes":
        effacees = sauvegarde.anciennes_a_effacer()
        for f in effacees:
            f.unlink(missing_ok=True)
        messages.success(request, f"{len(effacees)} ancienne(s) sauvegarde(s) effacée(s).")
        return redirect("sauvegardes")
    if request.method == "POST":
        fichier = sauvegarde.creer("manuelle")
        messages.success(request, f"Sauvegarde créée : {fichier.name}. Elle se télécharge, gardez-la sur votre ordinateur.")
        return redirect(f"{reverse('sauvegardes')}?telecharger={quote(fichier.name)}")
    fichiers = [{"nom": f.name, "date": datetime.fromtimestamp(f.stat().st_mtime), "taille": f.stat().st_size,
                 "sorte": sauvegarde.SORTES.get(sauvegarde.sorte(f), "Ancienne")} for f in sauvegarde.liste()]
    anciennes = [f for f in sauvegarde.liste() if sauvegarde.sorte(f) == sauvegarde.ANCIENNE]
    return render(request, "patrimoine/sauvegardes.html", {
        **admin.site.each_context(request), "title": "Sauvegardes", "fichiers": fichiers, "regles": sauvegarde.regles(),
        "anciennes": len(anciennes), "anciennes_a_effacer": len(sauvegarde.anciennes_a_effacer()),
        "telecharger": request.GET.get("telecharger", ""),
    })


@staff_member_required
def telecharger_sauvegarde(request, nom):
    from django.http import FileResponse, Http404

    from .. import sauvegarde

    fichier = next((f for f in sauvegarde.liste() if f.name == nom), None)
    if fichier is None:
        raise Http404
    return FileResponse(fichier.open("rb"), as_attachment=True, filename=fichier.name)


@staff_member_required
@require_POST
def tester_mail(request):
    from .. import mails

    r = mails.reglage()
    try:
        mails.envoyer([r.adresse], "Test – Gestion immobilière", "Ce mail confirme que l'application peut envoyer des mails.", r, lever=True)
        messages.success(request, f"Mail de test envoyé à {r.adresse} : vérifiez votre boîte.")
    except Exception as erreur:
        if mails.par_smtp_du_domaine():
            messages.error(request, f"Échec de l'envoi ({erreur.__class__.__name__}). Vérifiez la clé SMTP Brevo "
                                    "(sudo bash deploiement/vps/configurer_mails.sh sur le serveur).")
        else:
            messages.error(request, f"Échec de l'envoi ({erreur.__class__.__name__}). Vérifiez l'adresse et le mot de passe d'application (16 lettres).")
    return redirect("admin:patrimoine_parametresmail_change", 1)


def resultats_recherche(q, user, par_groupe=15):
    """Recherche globale : locataires, baux, loyers, biens et lots, garants, candidatures, prêts, syndics.
    Les éléments en cours (locataire présent, bail actif, lot non vendu) passent devant."""
    from django.db.models import Q

    from .. import droits
    from ..fiches import MOIS
    from ..models import Bien, Echeance, Garant, Locataire, Lot, Pret, Syndic

    q = (q or "").strip()
    if len(q) < 2:
        return []
    mots = q.split()

    def filtre(champs):
        condition = Q()
        for mot in mots:
            sous = Q()
            for c in champs:
                sous |= Q(**{f"{c}__icontains": mot})
            condition &= sous
        return condition

    acces = droits.niveaux(user)
    groupes = []

    def ajouter(titre, module, objets, url, detail=lambda o: "", libelle=str):
        if not acces.get(module):
            return
        lignes = [{"titre": libelle(o), "detail": detail(o), "url": url(o)} for o in objets[:par_groupe]]
        if lignes:
            groupes.append({"titre": titre, "lignes": lignes})

    change = lambda modele: (lambda o: reverse(f"admin:patrimoine_{modele}_change", args=[o.pk]))
    locataires = sorted(Locataire.objects.filter(filtre(["nom", "prenom", "email", "telephone"])).prefetch_related("baux__lot__bien"),
                        key=lambda o: (not any(b.actif for b in o.baux.all()), o.nom))

    def detail_locataire(o):
        baux = sorted(o.baux.all(), key=lambda b: (not b.actif, b.date_debut))
        if not baux:
            return o.email
        return f"{baux[0].lot} · {'bail en cours' if baux[0].actif else 'parti'}"

    ajouter("Locataires", "locataires", locataires, change("locataire"), detail_locataire)
    baux = (Bail.objects.filter(filtre(["locataires__nom", "locataires__prenom", "lot__designation", "lot__bien__nom"]))
            .distinct().select_related("lot__bien").prefetch_related("locataires").order_by("-actif", "-date_debut"))
    ajouter("Baux", "baux", baux, change("bail"),
            lambda o: (f"depuis le {o.date_debut:%d/%m/%Y} · {o.loyer_cc:.0f} € CC" if o.actif else f"terminé · {', '.join(str(l) for l in o.locataires.all())}"),
            lambda o: f"{o.lot} – {o.get_type_display()}")
    actifs = [b.pk for b in baux if b.actif][:par_groupe]
    mois = timezone.localdate().replace(day=1)
    loyers = [e for e in (Echeance.objects.filter(bail_id=pk, periode__lte=mois, nature="loyer").select_related("bail__lot__bien").order_by("-periode").first()
                          for pk in actifs) if e]
    ajouter("Loyers", "loyers", loyers, change("echeance"), lambda e: f"{e.bail.lot} · {e.get_statut_display().lower()}",
            lambda e: f"{MOIS[e.periode.month - 1].capitalize()} {e.periode.year} · {e.total:.0f} €")
    ajouter("Biens", "biens", Bien.objects.filter(filtre(["nom", "adresse", "ville", "code_postal"])).select_related("proprietaire").order_by("vendu", "nom"),
            change("bien"), lambda o: f"{o.adresse}, {o.ville} · {o.proprietaire}{' · vendu' if o.vendu else ''}")
    ajouter("Lots", "biens", Lot.objects.filter(filtre(["designation", "bien__nom", "bien__ville"])).select_related("bien").order_by("vendu", "bien__nom", "designation"),
            change("lot"), lambda o: f"{o.get_type_display()}{' · vendu' if o.vendu else ''}")
    ajouter("Garants", "baux", Garant.objects.filter(filtre(["nom", "prenom", "email"])).select_related("locataire"),
            change("garant"), lambda o: f"garant de {o.locataire}")
    ajouter("Candidatures", "relocation", Candidature.objects.filter(filtre(["nom", "prenom", "email"])).select_related("lot__bien"),
            change("candidature"), lambda o: f"{o.lot} · {o.get_statut_display()}")
    ajouter("Prêts", "finances", Pret.objects.filter(filtre(["banque", "reference", "bien__nom"])).select_related("proprietaire"),
            change("pret"), lambda o: str(o.proprietaire))
    ajouter("Syndics", "biens", Syndic.objects.filter(filtre(["nom", "ville"])), change("syndic"))
    # lignes des relevés de banque : mots du libellé ou du détail, ou montant (« 47 », « -3,27 », au signe près)
    from ..models import LigneReleve
    from .banque import _montant_cherche

    condition = Q()
    for mot in mots:
        sous = Q(libelle__icontains=mot) | Q(detail__icontains=mot)
        montant = _montant_cherche(mot)
        if montant is not None:
            sous |= Q(montant=montant) | Q(montant=-montant)
        condition &= sous
    releve = reverse("releve_banque")
    ajouter("Relevés de banque", "loyers", LigneReleve.objects.filter(condition).select_related("compte").order_by("-date", "-pk"),
            lambda o: f"{releve}?compte={o.compte_id}&onglet=toutes&q={quote(q)}#ligne-{o.pk}",
            lambda o: f"{o.compte.nom} · {o.get_statut_display().lower()}",
            lambda o: f"{o.date:%d/%m/%Y} {o.libelle} · {'+' if o.montant > 0 else ''}{str(o.montant).replace('.', ',')} €")
    return groupes


@staff_member_required
def recherche(request):
    """Barre de recherche du haut : page de résultats, ou aperçu sous la barre pendant la frappe (?apercu=1)."""
    q = (request.GET.get("q") or "").strip()
    if request.GET.get("apercu"):
        from django.http import JsonResponse

        groupes = resultats_recherche(q, request.user, par_groupe=3)
        # au plus 8 lignes dans l'aperçu, groupes dans l'ordre
        reste, apercu = 8, []
        for g in groupes:
            if reste <= 0:
                break
            apercu.append({"titre": g["titre"], "lignes": g["lignes"][:reste]})
            reste -= len(apercu[-1]["lignes"])
        return JsonResponse({"groupes": apercu, "tout": f"{reverse('recherche')}?q={quote(q)}"})
    groupes = resultats_recherche(q, request.user)
    return render(request, "patrimoine/recherche.html", {
        **admin.site.each_context(request), "title": f"Recherche : {q}" if q else "Recherche", "q": q, "groupes": groupes,
        "nb": sum(len(g["lignes"]) for g in groupes),
    })


@staff_member_required
@require_POST
def enregistrer_note(request):
    """Bloc-notes du tableau de bord (chaque utilisateur a le sien)."""
    from django.http import JsonResponse

    from ..models import NoteRapide

    note, _ = NoteRapide.objects.get_or_create(utilisateur=request.user)
    note.texte = request.POST.get("texte", "")[:20000]
    note.save()
    return JsonResponse({"ok": True, "heure": timezone.localtime(note.modifie_le).strftime("%H:%M")})


@staff_member_required
def toutes_les_tables(request):
    """Paramètres › Toutes les tables : chaque table de l'application, rangée par module, pour y aller directement.
    Comme l'accueil de l'administration : on ne voit que les tables que ses droits permettent d'ouvrir."""
    apps = [{"nom": a["name"], "tables": sorted((m for m in a["models"] if m.get("admin_url")), key=lambda m: str(m["name"]).lower())}
            for a in admin.site.get_app_list(request)]
    return render(request, "patrimoine/toutes_les_tables.html", {
        **admin.site.each_context(request), "title": "Toutes les tables", "apps": [a for a in apps if a["tables"]]})


def _abonnement(user):
    """Abonnement agenda de l'utilisateur, toujours lu dans la vraie base (le téléphone n'a pas le cookie du mode test)."""
    from ..models import AbonnementAgenda

    return AbonnementAgenda.objects.using("default").filter(utilisateur=user).first()


@staff_member_required
def agenda_abonnement(request):
    """Page « 📅 Mon agenda » : lien secret d'abonnement, ce qu'il contient, rappels de base en un clic, aide iPhone / Android / Google."""
    from urllib.parse import quote as quote_url

    from django.core.exceptions import PermissionDenied

    from .. import droits
    from ..agenda import TYPES_CALCULES
    from ..models import AbonnementAgenda
    from ..rappels import creer_rappels_de_base, rappels_de_base

    outils = droits.niveau(request.user, "outils")
    if not outils:
        raise PermissionDenied("Vous n'avez pas accès aux rappels.")
    aujourdhui = timezone.localdate()
    abonnement = _abonnement(request.user)
    if request.method == "POST":
        quoi = request.POST.get("action")
        if quoi in ("activer", "regenerer"):
            if abonnement:
                abonnement.jeton = AbonnementAgenda.nouveau_jeton()
                abonnement.dernier_acces = None
                abonnement.save(using="default")
                messages.success(request, "Nouveau lien créé : l'ancien ne marche plus. Abonnez à nouveau votre téléphone avec le lien ci-dessous.")
            else:
                AbonnementAgenda.objects.using("default").create(utilisateur_id=request.user.pk, jeton=AbonnementAgenda.nouveau_jeton(),
                                                                types="")
                messages.success(request, "Votre lien d'agenda est prêt. Suivez les étapes ci-dessous pour votre téléphone.")
        elif quoi == "desactiver" and abonnement:
            abonnement.delete(using="default")
            messages.success(request, "Abonnement arrêté : l'agenda du téléphone ne reçoit plus rien (vous pouvez supprimer l'agenda « Gestion immo »).")
        elif quoi == "types" and abonnement:
            codes = {c for c, _ in TYPES_CALCULES}
            abonnement.types = ",".join(c for c in request.POST.getlist("types") if c in codes)
            abonnement.save(using="default")
            messages.success(request, "Contenu de l'agenda enregistré. Il arrivera au prochain rafraîchissement du téléphone.")
        elif quoi == "base":
            if outils != droits.MODIFICATION:
                raise PermissionDenied("Il faut pouvoir modifier les rappels.")
            n = creer_rappels_de_base(set(request.POST.getlist("base")), aujourdhui)
            messages.success(request, f"{n} rappel{'s' if n > 1 else ''} annuel{'s' if n > 1 else ''} créé{'s' if n > 1 else ''}, case « 📅 dans mon agenda » cochée."
                             if n else "Aucun rappel créé : rien de coché, ou déjà présents.")
        return redirect("agenda_abonnement")

    lien = webcal = google = ""
    if abonnement:
        lien = request.build_absolute_uri(reverse("agenda_flux", args=[abonnement.jeton]))
        if not request.is_secure() and lien.startswith("http://") and not request.get_host().startswith(("localhost", "127.0.0.1", "testserver")):
            lien = "https://" + lien[len("http://"):]
        webcal = "webcal://" + lien.split("://", 1)[1]
        google = "https://calendar.google.com/calendar/r?cid=" + quote_url(webcal, safe="")
    choisis = abonnement.liste_types if abonnement else []
    return render(request, "patrimoine/agenda_abonnement.html", {
        **admin.site.each_context(request), "title": "Mon agenda", "abonnement": abonnement, "lien": lien, "webcal": webcal,
        "google": google, "types": [{"code": c, "libelle": l, "coche": c in choisis} for c, l in TYPES_CALCULES],
        "nb_coches": Rappel.objects.filter(fait=False, actif=True, dans_agenda=True).count(),
        "nb_rappels": Rappel.objects.filter(fait=False, actif=True).count(),
        "base": rappels_de_base(aujourdhui), "peut_modifier": outils == droits.MODIFICATION,
    })


def agenda_flux(request, jeton):
    """Flux .ics lu par l'agenda du téléphone ou Google Agenda, sans connexion : le jeton secret identifie l'utilisateur.
    Lien arrêté ou remplacé, compte désactivé : 404."""
    from django.http import Http404, HttpResponse

    from ..agenda import flux_ics
    from ..models import AbonnementAgenda

    abonnement = (AbonnementAgenda.objects.using("default").select_related("utilisateur")
                  .filter(jeton=jeton, utilisateur__is_active=True, utilisateur__is_staff=True).first())
    if not abonnement or len(jeton) < 20:
        raise Http404
    AbonnementAgenda.objects.using("default").filter(pk=abonnement.pk).update(dernier_acces=timezone.now())
    base = request.build_absolute_uri("/").rstrip("/")
    from espaces.aiguillage import espace_de

    with espace_de(abonnement.utilisateur):  # les rappels de l'espace de cette personne, jamais d'un autre
        contenu = flux_ics(abonnement.utilisateur, abonnement.liste_types, base)
    reponse = HttpResponse(contenu, content_type="text/calendar; charset=utf-8")
    reponse["Content-Disposition"] = 'inline; filename="gestion-immo.ics"'
    reponse["Cache-Control"] = "private, max-age=900"
    return reponse


@staff_member_required
def personnaliser_accueil(request):
    """Accueil › Personnaliser : chacun range ses blocs (ordre, place), les affiche ou non et choisit les données montrées."""
    from .. import accueil, droits, mode_simple

    acces = {**droits.niveaux(request.user), "admin": droits.est_admin(request.user), "mode_simple": mode_simple.actif(request.user)}
    if request.method == "POST":
        if request.POST.get("action") == "origine":
            accueil.enregistrer(request.user, accueil.reglages_d_origine())
            messages.success(request, "L'accueil a retrouvé sa présentation d'origine.")
            return redirect("personnaliser_accueil")
        accueil.enregistrer(request.user, accueil.depuis_formulaire(request.POST, accueil.reglages(request.user)))
        messages.success(request, "Votre accueil est enregistré.")
        return redirect("admin:index" if request.POST.get("action") == "voir" else "personnaliser_accueil")
    return render(request, "patrimoine/personnaliser_accueil.html", {
        **admin.site.each_context(request), "title": "Personnaliser l'accueil",
        "blocs": accueil.pour_l_ecran(request.user, acces), "places": accueil.PLACES,
    })


@staff_member_required
@require_POST
def basculer_mode_simple(request):
    """Bas du menu : passe du mode complet au mode simplifié (écrans experts masqués) et inversement, puis revient à la page."""
    from .. import mode_simple

    simplifie = not mode_simple.actif(request.user)
    mode_simple.regler(request.user, simplifie)
    messages.success(request, "Mode simplifié : les écrans experts sont masqués. Vous pouvez revenir au mode complet en bas du menu."
                     if simplifie else "Mode complet : tous les écrans sont de nouveau visibles.")
    suite = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(suite, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        suite = reverse("admin:index")
    return redirect(suite)


@staff_member_required
@require_POST
def guide_premiers_pas(request):
    """Guide de première connexion (patrimoine/premiers_pas.py) : boutons de la fenêtre de bienvenue, de la carte
    « Vos premiers pas » et du lien « Aide · revoir le guide » du menu."""
    from .. import mode_simple, premiers_pas

    actions = request.POST.getlist("action")
    action = "passer" if "passer" in actions else request.POST.get("action")
    user = request.user
    if action == "commencer":  # dernier écran de la fenêtre : profil choisi, plan de démarrage affiché sur l'accueil
        profil = request.POST.get("profil", "")
        profils = {code: simple for code, _, _, simple in premiers_pas.PROFILS}
        logements = request.POST.get("logements", "")
        premiers_pas.enregistrer(user, etat=premiers_pas.EN_COURS, revu=False, profil=profil if profil in profils else "",
                                 logements=logements if logements in dict(premiers_pas.LOGEMENTS) else "")
        if profil in profils:
            mode_simple.regler(user, profils[profil])
        suite = request.POST.get("suite")
        if suite == "bien" and request.user.has_perm("patrimoine.add_bien"):
            return redirect("admin:patrimoine_bien_add")
        if suite == "visite":
            return redirect(reverse("admin:index") + "?visite=1")
        return redirect("admin:index")
    if action in ("passer", "masquer"):
        premiers_pas.enregistrer(user, etat=premiers_pas.MASQUE)
        messages.info(request, "Guide masqué. Vous le retrouvez à tout moment par « Aide · revoir le guide », en bas du menu.")
        return redirect("admin:index")
    if action == "revoir":
        premiers_pas.enregistrer(user, etat=premiers_pas.EN_COURS, revu=True)
        return redirect(reverse("admin:index") + "?bienvenue=1")
    return redirect("admin:index")


@staff_member_required
def modes_emploi(request):
    """Page « Modes d'emploi » : un mode d'emploi par écran, rangés par rubrique, ceux que l'utilisateur peut ouvrir.
    ?ecran=<chemin> ouvre celui de cet écran (lien de la bulle d'aide)."""
    from .. import droits, modes_emploi as me

    d = droits.contexte(request)["droits"]
    ecran = me.guide_de_l_ecran(request.GET.get("ecran", ""), d) if request.GET.get("ecran") else None
    return render(request, "patrimoine/modes_emploi.html",
                  {"title": "Modes d'emploi", "rubriques": me.par_rubrique(d), "ouvert": ecran["id"] if ecran else ""})
