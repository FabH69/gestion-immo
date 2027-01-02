"""Comptabilité par régime : récapitulatifs par rubrique (LMNP, société), récapitulatif 2044 et contrôle des factures
de la conciergerie."""
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from .. import compta, conciergerie
from ..admin.communs import garder_origine as _garder_origine
from ..declarations import annee_fiscale
from ..models import Bien, Lot, PieceComptable, Versement
from .communs import _pdf


def _annees():
    t = timezone.localdate().year
    return range(t - 10, t + 1)


def onglets(regime, actif, request=None):
    """Onglets en haut des pages d'une entrée de comptabilité (récapitulatif, factures, à codifier, bilan…)."""
    factures = reverse("admin:patrimoine_piececomptable_changelist") + f"?compta={regime}"
    liste = []
    if regime in compta.PAR_RUBRIQUE:
        liste.append(("recap", "Récapitulatif", reverse(f"compta_{regime}"), None))
    if regime == "foncier":
        if compta.biens_2072().exists():
            liste.append(("2072", "Annexe 2072 (SCI)", reverse("annexe_2072"), None))
        if compta.biens_2044().exists():
            liste.append(("2044", "Récapitulatif 2044", reverse("recap_2044"), None))
    liste += [("factures", "Factures", factures, None),
              ("codifier", "À classer", factures + "&a_codifier=oui", compta.a_codifier(regime).count() or None)]
    if regime in compta.PAR_RUBRIQUE and lots_conciergerie(regime).exists():
        liste.append(("conciergerie", "Contrôle conciergerie", reverse("conciergerie_ajouter") + f"?compta={regime}", None))
    if regime == "lmnp":
        liste += [("2031", "Bilan LMNP (2031)", reverse("biens_lmnp"), None),
                  ("amortissements", "Charges et amortissements", reverse("admin:patrimoine_chargelmnp_changelist"), None)]
    return [{"code": c, "libelle": l, "url": u, "compte": n, "actif": c == actif} for c, l, u, n in liste]


def lots_conciergerie(regime=None):
    """Logements en courte durée dont la comptabilité est tenue par rubrique (factures de conciergerie)."""
    # en courte durée, ou passé depuis en location classique (historique daté) : ses dernières factures restent contrôlées
    qs = Lot.objects.filter(Q(exploitation="courte") | Q(changements_exploitation__exploitation="courte"),
                            bien__comptabilite__in=compta.PAR_RUBRIQUE).distinct().select_related("bien")
    return qs.filter(bien__comptabilite=regime) if regime else qs


@staff_member_required
def compta_recap(request, regime):
    """Récapitulatif par rubrique (LMNP ou société), par bien ou mois par mois, comme le tableau de suivi."""
    if regime not in compta.PAR_RUBRIQUE:
        raise Http404
    aujourdhui = timezone.localdate()
    annee = annee_fiscale(request)
    biens = list(compta.biens(regime, annee))
    bien = next((b for b in biens if str(b.pk) == request.GET.get("bien")), None)
    par_mois = request.GET.get("vue") == "mois"
    recap = compta.recapitulatif(regime, annee, bien, par_mois)
    libelle = compta.libelle(regime)
    contexte = {"regime": regime, "libelle_regime": libelle, "annee": annee, "annees": _annees(), "biens": biens, "bien": bien,
                "par_mois": par_mois, "onglets": onglets(regime, "recap"), "aujourdhui": aujourdhui, **recap,
                "lien_import": reverse("admin:patrimoine_piececomptable_import") + f"?compta={regime}"}
    if request.GET.get("format") == "pdf":
        return _pdf(render_to_string("patrimoine/compta_recap_pdf.html", contexte), f"Comptabilite {libelle} {annee}")
    return render(request, "patrimoine/compta_recap.html",
                  {**admin.site.each_context(request), **contexte, "title": f"Comptabilité {libelle}"})


@staff_member_required
def recap_2044(request):
    """Récapitulatif 2044 des biens en location nue en nom propre, au réel (Pollionnay)."""
    aujourdhui = timezone.localdate()
    annee = annee_fiscale(request)
    contexte = {"annee": annee, "annees": _annees(), "onglets": onglets("foncier", "2044"), **compta.recap_2044(annee)}
    return render(request, "patrimoine/recap_2044.html",
                  {**admin.site.each_context(request), **contexte, "title": f"Récapitulatif 2044 – revenus {annee}"})


def _lot_de_la_piece(piece):
    return conciergerie.lot_de_la_facture(piece.bien) if piece.bien_id else None


def _pieces_liees(principale):
    """Pièces Ménage et Consommables créées avec la facture (elles renvoient à la pièce qui porte le PDF, ou en sont les parts
    quand la facture a été jointe à une sortie du relevé de banque)."""
    return list(PieceComptable.objects.filter(Q(bien=principale.bien, notes__contains=f"pièce n° {principale.pk} (PDF")
                                              | Q(piece_mere=principale)).order_by("rubrique"))


def factures_conciergerie(regime=None):
    """Factures de conciergerie enregistrées (pièce Commission qui porte le PDF), les plus récentes d'abord."""
    qs = PieceComptable.objects.filter(rubrique="commission", fournisseur__istartswith="concierg") \
        .filter(Q(bien__lots__exploitation="courte") | Q(bien__lots__changements_exploitation__exploitation="courte")) \
        .exclude(fichier="").select_related("bien").distinct()
    if regime:
        qs = qs.filter(bien__comptabilite=regime)
    return qs.order_by("-mois_concerne", "-date", "-pk")


@staff_member_required
def conciergerie_ajouter(request):
    """Dépôt d'une facture de conciergerie : elle est lue, contrôlée avec les réservations du mois et enregistrée."""
    from ..lecture_factures import texte_pdf

    regime = request.GET.get("compta") or request.POST.get("compta") or ""
    lots = list(lots_conciergerie(regime if regime in compta.PAR_RUBRIQUE else None))
    if request.method == "POST":
        lot = next((l for l in lots if str(l.pk) == request.POST.get("lot")), lots[0] if len(lots) == 1 else None)
        fichier = request.FILES.get("fichier")
        if not lot or not fichier:
            messages.error(request, "Choisissez le logement et la facture (PDF).")
            return redirect(request.get_full_path())
        empreinte = PieceComptable.calculer_empreinte(fichier)
        deja = PieceComptable.objects.filter(empreinte=empreinte).first()
        if deja:
            messages.warning(request, f"Cette facture est déjà enregistrée{f' en {deja.annee}' if deja.annee else ''} : voici son contrôle.")
            return redirect(_garder_origine(request, reverse("controle_conciergerie", args=[deja.pk])))
        texte = texte_pdf(fichier) if fichier.name.lower().endswith(".pdf") else ""
        if not conciergerie.est_une_facture(texte):
            messages.error(request, "Ce fichier ne ressemble pas à une facture de conciergerie (aucun séjour avec son honoraire "
                                    "n'a pu être lu). Ajoutez-la avec « Ajouter des factures » pour la codifier à la main.")
            return redirect(request.get_full_path())
        principale = conciergerie.enregistrer(lot, fichier, texte)
        return redirect(_garder_origine(request, reverse("controle_conciergerie", args=[principale.pk])))
    regime_affiche = regime if regime in compta.PAR_RUBRIQUE else (lots[0].bien.comptabilite if lots else "lmnp")
    historique = []
    for p in factures_conciergerie(regime if regime in compta.PAR_RUBRIQUE else None)[:12]:
        historique.append({"piece": p, "lot": _lot_de_la_piece(p)})
    return render(request, "patrimoine/conciergerie_ajouter.html", {
        **admin.site.each_context(request), "lots": lots, "regime": regime_affiche, "libelle_regime": compta.libelle(regime_affiche),
        "onglets": onglets(regime_affiche, "conciergerie"), "historique": historique, "title": "Contrôle de la facture de conciergerie"})


@staff_member_required
def controle_conciergerie(request, pk):
    """Rapport de contrôle d'une facture de conciergerie, recalculé à chaque ouverture : après un import Booking ou l'ajout
    d'une réservation directe, les écarts corrigés disparaissent."""
    from ..lecture_factures import texte_pdf

    piece = get_object_or_404(PieceComptable.objects.select_related("bien"), pk=pk)
    lot = _lot_de_la_piece(piece)
    texte = ""
    if piece.fichier:
        try:
            with piece.fichier.open("rb") as f:
                texte = texte_pdf(f)
        except (FileNotFoundError, OSError):
            texte = ""
    if not lot or not conciergerie.est_une_facture(texte):
        messages.warning(request, "Cette pièce n'est pas une facture de conciergerie lisible : elle s'ouvre comme une facture ordinaire.")
        return redirect("admin:patrimoine_piececomptable_change", pk)
    facture = conciergerie.lire(texte)
    resultat = conciergerie.controler(lot, facture)
    regime = piece.bien.comptabilite or "lmnp"
    plateformes_absentes = sorted({l["plateforme"] for l in resultat["lignes"] if not l["reservation"] and l["plateforme"]})
    return render(request, "patrimoine/controle_conciergerie.html", {
        **admin.site.each_context(request), "piece": piece, "lot": lot, "facture": facture, **resultat,
        "pieces_liees": _pieces_liees(piece), "regime": regime, "libelle_regime": compta.libelle(regime),
        "onglets": onglets(regime, "conciergerie"), "plateformes_absentes": plateformes_absentes,
        "lien_suivi": reverse("suivi_lcd") + f"?lot={lot.pk}" + (f"&annee={resultat['mois'].year}" if resultat["mois"] else ""),
        "lien_reservation": reverse("admin:patrimoine_reservationlcd_add") + f"?lot={lot.pk}",
        "title": f"Contrôle de la facture {facture['numero'] or ''}".strip()})


@staff_member_required
def regimes_fiscaux(request):
    """Tableau récapitulatif : régime de chaque bien, recettes, charges, formulaire à remplir et alertes de seuils."""
    from .. import regimes

    aujourdhui = timezone.localdate()
    annee = annee_fiscale(request)
    contexte = {"annee": annee, "annees": _annees(), "en_cours": annee == aujourdhui.year, **regimes.synthese(annee),
                "seuils_reference": regimes}
    return render(request, "patrimoine/regimes_fiscaux.html",
                  {**admin.site.each_context(request), **contexte, "title": f"Régimes fiscaux – revenus {annee}"})


@staff_member_required
def declarations(request):
    """Comptabilité › Déclarations : une carte par cerfa ; « Déclaration effectuée le … » verrouille la saisie qui l'alimente."""
    from datetime import datetime

    from .. import declarations as decl, droits
    from ..models import DeclarationFaite, Proprietaire

    annee = decl.annee_fiscale(request)
    if request.method == "POST":
        annee = int(request.POST.get("annee") or annee)
        retour = reverse("declarations") + f"?annee={annee}"
        if request.POST.get("retour", "").startswith("/comptabilite/"):
            retour = request.POST["retour"]  # case cochée depuis la page d'un dossier : on y revient
        if request.POST.get("action") == "decocher":
            d = get_object_or_404(DeclarationFaite, pk=request.POST.get("declaration"), active=True)
            decl.decocher(d)
            messages.success(request, f"{d.libelle_court} {d.annee} : case décochée, la saisie est de nouveau modifiable "
                                      "(déclaration rectificative). La déclaration reste dans l'historique.")
            return redirect(retour)
        formulaire = request.POST.get("formulaire", "")
        if formulaire not in DeclarationFaite.Formulaire.values:
            raise Http404
        proprietaire = get_object_or_404(Proprietaire, pk=request.POST["proprietaire"]) if request.POST.get("proprietaire") else None
        try:
            le = datetime.strptime(request.POST.get("date", ""), "%Y-%m-%d").date()
        except ValueError:
            messages.error(request, "Indiquez la date à laquelle la déclaration a été faite.")
            return redirect(retour)
        d = decl.cocher(formulaire, proprietaire.pk if proprietaire else None, annee, le)
        messages.success(request, f"{d.libelle_court} {annee} déclarée le {le:%d/%m/%Y} : la saisie qui l'alimente est verrouillée.")
        return redirect(retour)

    acces = None if request.user.is_superuser else droits.niveaux(request.user)
    contexte = {"annee": annee, "annees": _annees(), "cartes": decl.cartes(annee, acces), "aujourdhui": timezone.localdate(),
                "lien_saisie": reverse("admin:patrimoine_piececomptable_changelist") + f"?annee={annee}",
                "historique": DeclarationFaite.objects.exclude(annee=annee).filter(active=True).select_related("proprietaire")[:12]}
    return render(request, "patrimoine/declarations.html",
                  {**admin.site.each_context(request), **contexte, "title": f"Déclarations – revenus {annee}"})


@staff_member_required
def compta_accueil(request):
    """Comptabilité › Mes dossiers : une tuile par dossier, avec où en est son parcours de clôture de l'année. Le détail
    (calendrier du dossier, étapes, paramètres des comptes bancaires) est dans le dossier."""
    from .. import droits, dossiers, parcours_dossier
    from ..models import DepenseRecurrente

    DepenseRecurrente.generer_toutes()  # les échéances passées comptent dans les étapes
    annee = annee_fiscale(request)
    acces = None if request.user.is_superuser else droits.niveaux(request.user)
    banque = acces is None or bool(acces.get("loyers"))
    factures = acces is None or bool(acces.get("compta"))
    from .. import a_traiter as at

    a_traiter_par_dossier = at.nombres_par_dossier(banque=banque, factures=factures)
    cartes = []
    for d in dossiers.tous():
        c = dossiers.resume(d, annee, acces)
        etapes = parcours_dossier.etapes(d, annee, c, banque)
        c["faites"], c["total"] = parcours_dossier.resume(etapes)
        c["pct"] = int(c["faites"] * 100 / c["total"]) if c["total"] else 100
        c["prochaine"] = next((e for e in etapes if e["etat"] != "ok"), None)
        c["bloquant"] = any(e["etat"] == "ko" for e in etapes)
        c["cloture"] = next((e["cloture"] for e in etapes if e["code"] == "cloture"), None)
        c["url_annee"] = c["url"] + f"?annee={annee}"
        c["nb_a_traiter"] = a_traiter_par_dossier.get(d["code"], 0)
        c["url_a_traiter"] = reverse("dossier_a_traiter", args=[d["code"]])
        cartes.append(c)
    contexte = {"annee": annee, "annees": _annees(), "cartes": cartes,
                "tout_traiter": at.nombre(banque=banque, factures=factures)}  # bandeau « Tout traiter · N »
    if banque:
        from ..models import LigneReleve

        contexte["lien_releve"] = reverse("releve_banque")
        contexte["releve_a_traiter"] = LigneReleve.objects.filter(statut=LigneReleve.Statut.A_TRAITER, compte__actif=True).count()
    contexte["lien_import"] = reverse("admin:patrimoine_piececomptable_import")
    return render(request, "patrimoine/compta_accueil.html",
                  {**admin.site.each_context(request), **contexte, "title": "Ma comptabilité"})


@staff_member_required
def dossier_compta(request, code):
    """Vue d'ensemble d'un dossier : le calendrier du dossier, le parcours de clôture de l'année (étapes dans l'ordre, à
    valider), l'aperçu de sa déclaration et la case « Déclaration effectuée »."""
    from .. import droits, dossiers, parcours_dossier

    dossier = dossiers.trouver(code)
    if dossier is None:
        raise Http404
    annee = annee_fiscale(request)
    acces = None if request.user.is_superuser else droits.niveaux(request.user)
    peut_valider = droits.niveau(request.user, "compta") == droits.MODIFICATION
    if request.method == "POST":  # « Valider l'étape » / « Annuler la validation » d'une revue
        etape = request.POST.get("etape", "")
        if not peut_valider or etape not in parcours_dossier.A_VALIDER:
            raise Http404
        retour = reverse("dossier_compta", args=[code]) + f"?annee={annee}#etape-{etape}"
        if request.POST.get("action") == "devalider":
            parcours_dossier.devalider(dossier, annee, etape)
            messages.success(request, "Validation annulée : l'étape est de nouveau à faire.")
        else:
            e = next((x for x in parcours_dossier.etapes(dossier, annee) if x["code"] == etape), None)
            if e is None or e["bloquant"]:
                messages.error(request, "Il reste un point bloquant sur cette étape : traitez-le avant de la valider.")
            else:
                parcours_dossier.valider(dossier, annee, etape, e["titre"])
                messages.success(request, f"« {e['titre']} » validée pour {annee}.")
        return redirect(retour)
    r = dossiers.resume(dossier, annee, acces)
    biens_dossier = list(dossiers.biens(dossier, annee))
    bien = next((b for b in biens_dossier if str(b.pk) == request.GET.get("bien")), None)
    if bien:  # filtre « Bien » : aperçu de ce bien seulement
        r["apercu"], r["resultat"] = dossiers.apercu(dossier, annee, bien)
        if dossier["formulaire"] == "2072":  # « Voir la 2072 » : seul ce bien coché, les autres restent cochables
            r["lien"] += f"&bien={bien.pk}"
    url = reverse("dossier_compta", args=[code])
    from ..models import SaisieBloquee

    bloquees = SaisieBloquee.bloquees(annee) if dossier["formulaire"] == "2072" else {}
    contexte = {"blocage_bien": bloquees.get(bien.pk) if bien else None, "peut_bloquer": dossier["formulaire"] == "2072",
                "nb_bloques": sum(1 for b in biens_dossier if b.pk in bloquees),
                "annee": annee, "annees": _annees(), "d": r, "dossiers": dossiers.tous(), "aujourdhui": timezone.localdate(),
                "biens_dossier": biens_dossier, "bien_choisi": bien,
                "filtre_biens": [{"libelle": "Tous les biens", "url": f"{url}?annee={annee}", "actif": bien is None}]
                + [{"libelle": ("🔒 " if b.pk in bloquees else "") + b.nom, "url": f"{url}?annee={annee}&bien={b.pk}", "actif": b == bien}
                   for b in biens_dossier],
                "onglets": dossiers.onglets(dossier, "accueil", annee), "libelle_regime": dossier["titre"],
                "retour": request.get_full_path()}
    banque = acces is None or bool(acces.get("loyers"))
    from .. import parcours_declaration

    contexte["calendrier"] = parcours_declaration.calendrier(annee, [dossier])
    contexte["parcours"] = parcours_dossier.etapes(dossier, annee, r, banque)
    contexte["faites"], contexte["total"] = parcours_dossier.resume(contexte["parcours"])
    contexte["pct"] = int(contexte["faites"] * 100 / contexte["total"]) if contexte["total"] else 100
    contexte["peut_valider"] = peut_valider
    if banque:  # bilan au 31/12 (LMNP, société) : soldes des comptes bancaires du dossier ; mode de chaque compte
        from .. import cloture, soldes

        contexte["disponibilites"] = soldes.disponibilites(dossier, annee)
        comptes = cloture._comptes_par_dossier().get(code, [])
        for compte in comptes:
            compte.controle = soldes.controle(compte, annee)
        contexte["comptes"] = comptes
        contexte["modes_modifiables"] = acces is None or acces.get("loyers") == droits.MODIFICATION
    return render(request, "patrimoine/dossier_compta.html",
                  {**admin.site.each_context(request), **contexte, "title": f"{dossier['titre']} · comptabilité {annee}"})


@staff_member_required
def evolution_depenses(request):
    """Comptabilité › Revue des comptes : recettes et dépenses par nature sur plusieurs années (ou mois par mois), avec
    l'écart d'une année sur l'autre. Filtres : dossier, propriétaire, bien et plage d'années. Chaque montant s'ouvre
    sur son détail, où l'on corrige un doublon ou le bien d'une facture."""
    from .. import dossiers, synthese_depenses as sd
    from ..models import Proprietaire

    t = timezone.localdate().year

    def entier_valeur(v, t):
        return int(v) if v.isdigit() and t - 15 <= int(v) <= t else None

    def entier(nom, defaut):
        v = entier_valeur(request.GET.get(nom, ""), t)
        return defaut if v is None else v

    fin = entier("fin", t - 1)  # par défaut la dernière année complète : l'année en cours fausserait l'écart
    debut = min(entier("debut", fin - 3), fin)
    annees = list(range(max(debut, fin - 7), fin + 1))  # 8 années au plus, pour que le tableau reste lisible
    liste = dossiers.tous()
    dossier = dossiers.trouver(request.GET.get("dossier"))
    tous_biens = sd.biens_du_perimetre(dossier)
    proprietaires = sorted({b.proprietaire for b in tous_biens}, key=lambda p: p.nom)
    proprietaire = next((p for p in proprietaires if str(p.pk) == request.GET.get("proprietaire")), None)
    biens_choix = [b for b in tous_biens if proprietaire is None or b.proprietaire_id == proprietaire.pk]
    bien = next((b for b in biens_choix if str(b.pk) == request.GET.get("bien")), None)
    biens = sd.biens_du_perimetre(dossier, proprietaire, bien)
    contexte = {"dossiers": liste, "dossier": dossier, "proprietaires": proprietaires, "proprietaire": proprietaire,
                "biens_choix": biens_choix, "bien": bien, "debut": annees[0], "fin": fin, "choix_annees": range(t, t - 16, -1),
                "biens": biens}
    # vue « Par mois » : une année choisie, mois par mois, et jusqu'à 2 autres années en comparaison (3 au plus)
    vue = "mois" if request.GET.get("vue") == "mois" else "annees"
    filtres = {k: request.GET[k] for k in ("dossier", "proprietaire", "bien") if request.GET.get(k)}
    contexte["lien_annees"] = "?" + urlencode(filtres)
    contexte["lien_mois"] = "?" + urlencode({**filtres, "vue": "mois"})
    contexte["lien_detail"] = reverse("evolution_depenses_detail") + "?" + urlencode(filtres)
    if vue == "mois":
        annee = entier("annee", t)
        comparer = []
        for v in request.GET.getlist("comparer")[:sd.MAX_ANNEES_COMPAREES - 1]:
            a = entier_valeur(v, t)
            if a is not None and a != annee and a not in comparer:
                comparer.append(a)
        comparer += [None] * (sd.MAX_ANNEES_COMPAREES - 1 - len(comparer))
        contexte.update({"vue": "mois", "annee": annee, "comparer": comparer,
                         **sd.par_mois([annee] + [a for a in comparer if a], biens)})
    else:
        contexte.update({"vue": "annees", **sd.synthese(annees, biens)})
    return render(request, "patrimoine/evolution_depenses.html",
                  {**admin.site.each_context(request), **contexte, "title": "Revue des comptes"})


@staff_member_required
def evolution_depenses_detail(request):
    """Revue des comptes › détail d'une case (catégorie × mois × année, ou toute l'année) : les factures, avec un lien
    vers leur fiche et vers leur ligne du relevé de banque, puis les autres sources (réservations, prêts…) ; ou les
    recettes (paiements des loyers, courte durée, autres recettes). Sur chaque ligne : supprimer un doublon, changer
    le bien d'une facture, sauf si la saisie de l'année est verrouillée (le motif est affiché)."""
    from .. import dossiers, revue_comptes as rc, synthese_depenses as sd
    from ..rapprochement import famille_depense

    t = timezone.localdate().year
    a = request.GET.get("annee", "")
    annee = int(a) if a.isdigit() and t - 15 <= int(a) <= t else t
    m = request.GET.get("mois", "")
    mois = int(m) if m.isdigit() and 0 <= int(m) <= 12 else None
    natures = ({code: libelle for code, libelle, _, _ in sd.NATURES} | {"hors": sd.HORS[1], "tout": "Toutes les dépenses"}
               | dict(sd.RECETTES) | {"recettes": "Toutes les recettes"})
    code = request.GET.get("nature") if request.GET.get("nature") in natures else "tout"
    dossier = dossiers.trouver(request.GET.get("dossier"))
    tous_biens = sd.biens_du_perimetre(dossier)
    proprietaire = next((b.proprietaire for b in tous_biens if str(b.proprietaire_id) == request.GET.get("proprietaire")), None)
    bien = next((b for b in tous_biens if str(b.pk) == request.GET.get("bien")
                 and (proprietaire is None or b.proprietaire_id == proprietaire.pk)), None)
    biens = sd.biens_du_perimetre(dossier, proprietaire, bien)
    filtres = {k: request.GET[k] for k in ("dossier", "proprietaire", "bien") if request.GET.get(k)}
    periode = "toute l'année" if mois is None else "sans mois (à l'année)" if mois == 0 else compta.MOIS[mois - 1]
    vue = request.GET.get("vue") if request.GET.get("vue") in ("annees", "mois") else ("annees" if mois is None else "mois")
    retour = {**filtres, "vue": "mois", "annee": annee} if vue == "mois" else {**filtres, "debut": annee - 3, "fin": annee}
    detail = sd.detail_case(biens, annee, mois, code)

    # corrections possibles : verrou de l'année, double probable, biens vers lesquels passer la facture
    peut_modifier = request.user.has_perm("patrimoine.change_piececomptable")
    peut_supprimer = request.user.has_perm("patrimoine.delete_piececomptable")
    tous = list(Bien.objects.select_related("proprietaire").order_by("nom"))
    familles = {}
    for b in tous:
        if not b.vendu or not b.date_vente or b.date_vente.year >= annee:
            familles.setdefault(famille_depense(b), []).append(b)
    pieces = [l["piece"] for l in detail["lignes"]] + [r["piece"] for r in detail["recettes"] if r["type"] == "piece"]
    doubles = rc.doublons_pieces(pieces)
    for l in detail["lignes"] + [r for r in detail["recettes"] if r["type"] == "piece"]:
        p = l["piece"]
        l["verrou"] = rc.verrou_piece(p)
        l["double"] = doubles.get(p.pk)
        l["choix_biens"] = [b for b in familles.get(famille_depense(p.bien), []) if b.pk != p.bien_id] if p.bien_id else []
    doubles_v = rc.doublons_versements(detail["recettes"])
    versements = {v.pk: v for v in Versement.objects.filter(pk__in=[r["versement_id"] for r in detail["recettes"] if r.get("versement_id")])
                  .select_related("bail__lot__bien").prefetch_related("lignes_releve")}
    for r in detail["recettes"]:
        v = versements.get(r.get("versement_id"))
        if v is not None:
            r["verrou"] = rc.verrou_versement(v)
            r["double"] = doubles_v.get(v.pk)
            r["releve"] = list(v.lignes_releve.all())
    contexte = {"annee": annee, "mois": mois, "periode": periode, "libelle": natures[code], "code": code,
                "est_recette": code == "recettes" or code in sd.CODES_RECETTES,
                "perimetre": bien.nom if bien else proprietaire.nom if proprietaire else dossier["titre"] if dossier else "tous les biens",
                "retour": reverse("evolution_depenses") + "?" + urlencode(retour), "vue": vue,
                "peut_modifier": peut_modifier, "peut_supprimer": peut_supprimer,
                "peut_supprimer_paiement": request.user.has_perm("patrimoine.delete_versement"),
                "ici": request.get_full_path(), **detail}
    return render(request, "patrimoine/evolution_depenses_detail.html",
                  {**admin.site.each_context(request), **contexte, "title": f"{natures[code]} · {periode} {annee}"})


@staff_member_required
def revue_comptes_corriger(request):
    """Revue des comptes : supprimer une facture ou un paiement en double, changer le bien d'une facture (POST).
    Revient sur la page du détail avec un message ; rien n'est changé si la saisie de l'année est verrouillée."""
    from django.http import HttpResponseNotAllowed

    from .. import revue_comptes as rc

    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    retour = request.POST.get("next", "")
    if not retour.startswith("/") or retour.startswith("//"):
        retour = reverse("evolution_depenses")
    action, pk = request.POST.get("action"), request.POST.get("pk", "")
    try:
        if action in ("supprimer_piece", "changer_bien"):
            piece = PieceComptable.objects.select_related("bien").filter(pk=pk if pk.isdigit() else 0).first()
            if piece is None:
                raise rc.Refus("Facture introuvable (déjà supprimée ?).")
            if action == "supprimer_piece":
                if not request.user.has_perm("patrimoine.delete_piececomptable"):
                    raise rc.Refus("Vous n'avez pas le droit de supprimer des factures.")
                texte = rc.supprimer_piece(piece)
            else:
                if not request.user.has_perm("patrimoine.change_piececomptable"):
                    raise rc.Refus("Vous n'avez pas le droit de modifier des factures.")
                b = request.POST.get("bien", "")
                cible = Bien.objects.filter(pk=b if b.isdigit() else 0).first()
                if cible is None:
                    raise rc.Refus("Choisissez le bien sur lequel passer la facture.")
                texte = rc.changer_bien(piece, cible)
        elif action == "supprimer_versement":
            if not request.user.has_perm("patrimoine.delete_versement"):
                raise rc.Refus("Vous n'avez pas le droit de supprimer des paiements.")
            v = rc.trouver_versement(pk if pk.isdigit() else 0)
            if v is None:
                raise rc.Refus("Paiement introuvable (déjà supprimé ?).")
            texte = rc.supprimer_versement(v)
        else:
            raise rc.Refus("Action inconnue.")
    except rc.Refus as e:
        messages.error(request, str(e))
    else:
        messages.success(request, texte)
    return redirect(retour)


@staff_member_required
def declaration_revenus(request):
    """Comptabilité › Ma déclaration de revenus : cases de la 2042 et de la 2042-C-PRO à recopier, correspondance avec
    les lignes de la 2044, des 2072 et du bilan LMNP, et suivi des déficits antérieurs (foncier et LMNP)."""
    from .. import declaration_revenus as dr

    annee = annee_fiscale(request)
    if request.method == "POST":
        annee = int(request.POST.get("annee") or annee)
        nature = request.POST.get("nature")
        if nature not in ("foncier", "lmnp"):
            raise Http404
        au = annee - 1
        montants, erreurs = {}, []
        for origine in range(au - dr.DUREE_REPORT + 1, au + 1):
            brut = request.POST.get(f"montant_{origine}", "").replace(" ", "").replace(" ", "").replace("€", "").replace(",", ".")
            if not brut:
                continue
            try:
                montants[origine] = Decimal(brut)
            except InvalidOperation:
                erreurs.append(str(origine))
        if erreurs or any(m < 0 for m in montants.values()):
            messages.error(request, "Montant illisible ou négatif pour " + (", ".join(erreurs) or "une année")
                           + " : saisissez un nombre positif, par exemple 1250 ou 1 250,50.")
        else:
            dr.enregistrer_stock(nature, au, montants)
            quoi = "fonciers" if nature == "foncier" else "LMNP"
            messages.success(request, f"Déficits {quoi} restant à reporter au 31/12/{au} enregistrés ; "
                                      f"les années suivantes sont recalculées à partir de ces montants.")
        return redirect(reverse("declaration_revenus") + f"?annee={annee}#deficits-{nature}")
    from .. import parcours_declaration as pd

    sources = pd.sources_2042(annee)
    contexte = {"annee": annee, "annees": _annees(), **dr.aide(annee), "sources": sources,
                "provisoires": [x for v in sources.values() for x in v if x["etat"] == "todo"],
                "origines_saisie": list(range(annee - dr.DUREE_REPORT, annee))}
    return render(request, "patrimoine/declaration_revenus.html",
                  {**admin.site.each_context(request), **contexte, "title": f"Ma déclaration de revenus {annee}"})


@staff_member_required
def declaration_revenus_detail(request):
    """Ma déclaration de revenus › Détail des montants : chaque case, ses lignes, ses immeubles et ses pièces."""
    from .. import declaration_revenus as dr

    annee = annee_fiscale(request)
    return render(request, "patrimoine/declaration_revenus_detail.html",
                  {**admin.site.each_context(request), **dr.detail(annee), "annee": annee, "annees": _annees(),
                   "title": f"Détail des montants – revenus {annee}"})


@staff_member_required
def a_traiter(request, code=None):
    """À traiter : lignes de relevé, factures déposées et justificatifs manquants, au même endroit. Onglet « À traiter »
    d'un dossier (code : ceux de ses comptes et de ses biens) ou page complète « Tout traiter », ouverte depuis le
    bandeau de Mes dossiers (tous les dossiers, plus les factures d'un bien hors dossier). Les gestes simples (valider,
    relier, annuler une validation automatique, « Pas de facture ») se font ici ; un choix détaillé s'ouvre sur la ligne
    du relevé."""
    from .. import a_traiter as at, dossiers, droits, rapprochement, soldes
    from ..banque_tresorerie import JOURS_LOYER
    from ..models import LigneReleve
    from .banque import _ignorer_justificatif

    if code is None and request.GET.get("dossier") and request.method == "GET":  # ancien lien ?dossier= : onglet du dossier
        return redirect(reverse("dossier_a_traiter", args=[request.GET["dossier"]]))
    dossier = None
    if code is not None:
        dossier = dossiers.trouver(code)
        if dossier is None:
            raise Http404
    code = code or request.GET.get("dossier", "")
    banque = droits.niveau(request.user, "loyers") != droits.AUCUN
    factures = droits.niveau(request.user, "compta") != droits.AUCUN
    peut_modifier = droits.niveau(request.user, "loyers") == droits.MODIFICATION
    ici = reverse("dossier_a_traiter", args=[code]) if dossier else reverse("a_traiter") + (f"?dossier={code}" if code else "")
    if request.method == "POST":
        if not peut_modifier:
            raise Http404
        action = request.POST.get("action")
        if action in ("valider_sures", "relier_tous"):
            ids = [x for x in request.POST.getlist("lignes") if x.isdigit()]
            lignes = LigneReleve.objects.filter(pk__in=ids, statut=LigneReleve.Statut.A_TRAITER, compte__actif=True)
            n = sum(rapprochement.valider_sures(c, lignes.filter(compte=c)) for c in {l.compte for l in lignes.select_related("compte")})
            messages.success(request, f"{n} ligne(s) {'reliée(s) à leur facture' if action == 'relier_tous' else 'sûre(s) validée(s)'}.")
            return redirect(ici)
        ligne = get_object_or_404(LigneReleve.objects.select_related("compte"), pk=request.POST.get("ligne"), compte__actif=True)
        try:
            soldes.verifier(ligne.compte_id, ligne.date)
            if action == "valider" and ligne.statut == LigneReleve.Statut.A_TRAITER:
                ctx = rapprochement.Contexte(ligne.compte)
                p = rapprochement.proposer(ligne, ctx)
                if not p.validable:
                    messages.error(request, f"Ligne du {ligne.date:%d/%m/%Y} : choix incomplet, ouvrez-la sur le relevé pour choisir.")
                    return redirect(ici)
                alertes = rapprochement.controles(ligne, p, ctx)
                rapprochement.appliquer(ligne, p)
                messages.success(request, f"Ligne du {ligne.date:%d/%m/%Y} rapprochée : {p.titre}.")
                for a in alertes:
                    messages.warning(request, f"À vérifier (ligne du {ligne.date:%d/%m/%Y}) : {a}")
            elif action == "annuler" and ligne.validee_auto:
                rapprochement.derapprocher(ligne)
                messages.success(request, f"Validation automatique annulée : la ligne du {ligne.date:%d/%m/%Y} est de nouveau à traiter.")
            elif action == "pas_de_facture":
                _ignorer_justificatif(request, ligne, True)
            elif action == "photo":
                f = request.FILES.get("piece")
                if not f:
                    messages.error(request, "Choisissez la photo ou le PDF de la facture.")
                else:
                    try:
                        piece = rapprochement.joindre_piece(ligne, f)
                    except rapprochement.PieceRefusee as e:
                        messages.error(request, f"Ligne du {ligne.date:%d/%m/%Y} : pièce non jointe, {e}. Ouvrez-la sur le relevé.")
                    else:
                        messages.success(request, f"Facture jointe à la sortie du {ligne.date:%d/%m/%Y} ({piece}).")
        except soldes.AnneeVerrouillee as e:
            messages.error(request, f"Ligne du {ligne.date:%d/%m/%Y} non modifiée : {e}")
        return redirect(ici)
    contexte = at.contenu(code, banque=banque, factures=factures)
    contexte.update({"peut_modifier": peut_modifier, "voir_banque": banque, "voir_factures": factures, "ici": ici,
                     "lien_factures": reverse("admin:patrimoine_piececomptable_changelist") + "?a_codifier=oui"
                     + (f"&dossier={code}" if code else ""),
                     "lien_import": reverse("admin:patrimoine_piececomptable_import") + (f"?dossier={code}" if code else ""),
                     "jours_auto": at.JOURS_AUTO, "jours_loyer": JOURS_LOYER})
    if dossier:  # onglet du dossier : en-tête et onglets du dossier, pas de filtre par dossier
        annee = annee_fiscale(request)
        contexte.update({"dans_dossier": True, "d": dossier, "annee": annee, "dossiers": dossiers.tous(),
                         "onglets": dossiers.onglets(dossier, "a_traiter", annee), "libelle_regime": dossier["titre"]})
        return render(request, "patrimoine/a_traiter.html",
                      {**admin.site.each_context(request), **contexte, "title": f"{dossier['titre']} · à traiter"})
    return render(request, "patrimoine/a_traiter.html", {**admin.site.each_context(request), **contexte, "title": "Tout traiter"})


@staff_member_required
def dossier_cloture(request, code):
    """Onglet « Clôture » d'un dossier : la checklist de l'année dans l'ordre, la revue par rapport à l'année d'avant
    et le bouton unique « Clôturer l'exercice » (ou « Rouvrir »)."""
    from .. import cloture, droits, dossiers
    from ..models import ClotureSaisie, ControleIgnore

    dossier = dossiers.trouver(code)
    if dossier is None:
        raise Http404
    annee = annee_fiscale(request)
    ici = reverse("dossier_cloture", args=[code]) + f"?annee={annee}"
    peut_modifier = droits.niveau(request.user, "compta") == droits.MODIFICATION
    if request.method == "POST":
        if not peut_modifier:
            raise Http404
        action = request.POST.get("action")
        if action == "normal":
            cle = request.POST.get("cle", "")[:60]
            if cle.startswith(f"{code}:{annee}:"):
                ControleIgnore.objects.get_or_create(code=cloture.CODE_REVUE, cle=cle,
                                                     defaults={"libelle": request.POST.get("texte", "")[:200]})
                messages.success(request, "Noté comme normal : ce point ne ressortira plus (trace dans Contrôles).")
        elif action == "cloturer":
            if cloture.peut_cloturer(cloture.etapes(dossier, annee), annee):
                cl = cloture.cloturer(dossier, annee)
                n = cl.comptes.count()
                messages.success(request, f"Exercice {annee} clôturé : saisie des biens bloquée"
                                          + (f", {n} compte{'s' if n > 1 else ''} bancaire{'s' if n > 1 else ''} verrouillé{'s' if n > 1 else ''}" if n else "")
                                          + ". Prochaine étape : la déclaration.")
            else:
                messages.error(request, "Il reste une étape bloquante : terminez-la avant de clôturer.")
        elif action == "rouvrir":
            if cloture.rouvrir(dossier, annee):
                messages.success(request, f"Exercice {annee} rouvert : la saisie est de nouveau modifiable (la clôture reste dans l'historique).")
        retour = request.POST.get("retour", "")
        return redirect(retour if retour.startswith(reverse("dossier_compta", args=[code])) else ici)
    r = dossiers.resume(dossier, annee)
    etapes = cloture.etapes(dossier, annee, r)
    faites = sum(1 for e in etapes if e["etat"] in ("ok", "na"))
    contexte = {"annee": annee, "annees": _annees(), "d": r, "etapes": etapes, "faites": faites,
                "pct": int(faites * 100 / len(etapes)) if etapes else 100,
                "nb_bloquantes": sum(1 for e in etapes if e["bloquant"]), "nb_a_verifier": sum(1 for e in etapes if e["etat"] == "todo"),
                "revue": cloture.revue(dossier, annee), "cloture": ClotureSaisie.active_de(code, annee),
                "historique": ClotureSaisie.objects.filter(dossier=code, annee=annee, active=False)[:5],
                "peut_cloturer": cloture.peut_cloturer(etapes, annee), "annee_en_cours": annee >= timezone.localdate().year,
                "peut_modifier": peut_modifier, "onglets": dossiers.onglets(dossier, "cloture", annee),
                "libelle_regime": dossier["titre"], "dossiers": dossiers.tous()}
    return render(request, "patrimoine/dossier_cloture.html",
                  {**admin.site.each_context(request), **contexte, "title": f"{dossier['titre']} · clôture {annee}"})


def _comptes_du_dossier(dossier):
    from ..a_traiter import _comptes_par_dossier
    from .. import dossiers

    liste = dossiers.tous()
    par_dossier, _ = _comptes_par_dossier(liste)
    return par_dossier.get(dossier["code"], [])


@staff_member_required
def dossier_declaration(request, code):
    """Onglet « Déclaration » d'un dossier : la suite après la clôture (cerfa, « Déclaration effectuée le … », 2042,
    plaquette, assemblée et greffe pour une société, archive de l'année)."""
    from .. import droits, dossiers, parcours_declaration as pd

    dossier = dossiers.trouver(code)
    if dossier is None:
        raise Http404
    annee = annee_fiscale(request)
    acces = None if request.user.is_superuser else droits.niveaux(request.user)
    r = dossiers.resume(dossier, annee, acces)
    etapes = pd.chaine(dossier, annee, r)
    contexte = {"annee": annee, "annees": _annees(), "d": r, "etapes": etapes, "dossiers": dossiers.tous(),
                "faites": sum(1 for e in etapes if e["etat"] == "ok"), "a_compter": sum(1 for e in etapes if e["etat"] != "info"),
                "aujourdhui": timezone.localdate(), "retour": request.get_full_path(),
                "peut_modifier": droits.niveau(request.user, "compta") == droits.MODIFICATION,
                "onglets": dossiers.onglets(dossier, "declaration", annee), "libelle_regime": dossier["titre"]}
    return render(request, "patrimoine/dossier_declaration.html",
                  {**admin.site.each_context(request), **contexte, "title": f"{dossier['titre']} · déclaration {annee}"})


@staff_member_required
def dossier_archive(request, code):
    """Archive de l'année d'un dossier en zip : factures (fichiers + tableau), relevé, attestations, aperçu."""
    from django.http import HttpResponse

    from .. import droits, dossiers, parcours_declaration as pd

    dossier = dossiers.trouver(code)
    if dossier is None or droits.niveau(request.user, "compta") == droits.AUCUN:
        raise Http404
    annee = annee_fiscale(request)
    comptes = _comptes_du_dossier(dossier) if droits.niveau(request.user, "loyers") != droits.AUCUN else None
    nom, contenu = pd.archive(dossier, annee, comptes)
    rep = HttpResponse(contenu, content_type="application/zip")
    rep["Content-Disposition"] = f'attachment; filename="{nom}"'
    return rep
