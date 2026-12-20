"""Suivi de la location courte durée (Airbnb, Booking)."""
import csv
from decimal import Decimal

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from ..admin.communs import garder_origine as _garder_origine
from ..models import Lot


def _comparaison_lcd(periodes):
    lignes = [("Chiffre d'affaires", "brut", "€"), ("Revenu net", "net", "€"), ("Nuits louées", "nuits", ""),
              ("Taux de remplissage", "remplissage", "%"), ("Prix moyen / nuit", "prix_nuit", "€"), ("Cash-flow", "cash_flow", "€")]
    resultat = []
    for titre, n, n1 in periodes:
        bloc = {"titre": titre, "lignes": []}
        for libelle, cle, unite in lignes:
            a, b = n1[cle], n[cle]
            ecart = (Decimal(b) - Decimal(a)) / abs(Decimal(a)) * 100 if a else None
            bloc["lignes"].append({"libelle": libelle, "n1": a, "n": b, "ecart": ecart, "unite": unite})
        resultat.append(bloc)
    return resultat


@staff_member_required
def suivi_lcd(request):
    """Suivi mensuel d'un logement en location courte durée, avec import des exports Airbnb et Booking."""
    from .. import lcd

    lots = Lot.objects.filter(vendu=False, bien__vendu=False).select_related("bien").order_by("bien__nom", "designation")
    lots_lcd = [l for l in lots if l.exploitation == "courte" or l.reservations_lcd.exists() or hasattr(l, "parametres_lcd")]
    lot = lots.filter(pk=request.GET.get("lot") or request.POST.get("lot")).first() if (request.GET.get("lot") or request.POST.get("lot")) else (lots_lcd[0] if lots_lcd else None)
    aujourdhui = timezone.localdate()
    annee = int(request.GET.get("annee") or aujourdhui.year)

    if request.method == "POST" and lot and request.POST.get("action") == "charges_excel":
        n = lcd.reprendre_charges_excel(lot)
        messages.success(request, f"{lot} : charges mensuelles remplacées par le détail de l'Excel de suivi ({n} lignes).")
        return redirect(_garder_origine(request, f"{reverse('suivi_lcd')}?lot={lot.pk}&annee={annee}#charges"))

    if request.method == "POST" and lot:
        fichiers = request.FILES.getlist("fichiers")
        if not fichiers:
            messages.error(request, "Choisissez un ou plusieurs fichiers exportés depuis Airbnb ou Booking.")
        for f in fichiers:
            try:
                plateforme, creees, maj, ignorees = lcd.importer(lot, f, f.name, request.POST.get("plateforme") or None)
            except (ValueError, KeyError, csv.Error) as erreur:
                messages.error(request, f"{f.name} : {erreur}")
            else:
                messages.success(request, f"{f.name} ({plateforme.label if hasattr(plateforme, 'label') else plateforme}) : "
                                          f"{creees} réservation(s) ajoutée(s), {maj} mise(s) à jour, {ignorees} ligne(s) ignorée(s).")
        return redirect(_garder_origine(request, f"{reverse('suivi_lcd')}?lot={lot.pk}&annee={annee}"))

    contexte = {**admin.site.each_context(request), "title": "Suivi location courte durée", "lots": lots_lcd or lots, "lot": lot, "annee": annee,
                "annees": range(aujourdhui.year - 3, aujourdhui.year + 2)}
    if lot:
        mois = lcd.suivi_annuel(lot, annee)
        precedente = lcd.suivi_annuel(lot, annee - 1)
        mois_ref = int(request.GET.get("mois") or (aujourdhui.month if annee == aujourdhui.year else 12))
        contexte.update(
            mois=mois, total=lcd.totaliser(mois), charges_natures=lcd.charges_par_nature(mois),
            charges_excel=[(libelle, montant, debut, fin) for libelle, montant, debut, fin in lcd.CHARGES_EXCEL],
            plateformes=lcd.PLATEFORMES.choices,
            mois_ref=mois_ref,
            comparaison=_comparaison_lcd([
                (f"cumul à fin {mois_ref:02d}/{annee}", lcd.totaliser(mois, mois_ref), lcd.totaliser(precedente, mois_ref)),
            ]),
            parametres=getattr(lot, "parametres_lcd", None),
            nb_reservations=lot.reservations_lcd.filter(arrivee__year=annee).count(),
        )
    return render(request, "patrimoine/suivi_lcd.html", contexte)


@staff_member_required
def facture_sejour_pdf(request, pk):
    """Facture de séjour au format PDF, sur le modèle fourni (logo Airbnb ou Booking.com dans le cadre Séjour)."""
    from django.core.exceptions import PermissionDenied
    from django.shortcuts import get_object_or_404
    from django.template.loader import render_to_string

    from .. import factures_sejour
    from ..champs import euros_en_lettres
    from ..models import FactureSejour
    from .communs import _pdf

    if not request.user.has_perm("patrimoine.view_facturesejour"):
        raise PermissionDenied
    f = get_object_or_404(FactureSejour, pk=pk)
    lignes = list(f.lignes.all())
    total = sum((l.montant for l in lignes), Decimal("0"))
    siren = factures_sejour.identifiant_loueur(f.loueur_siren) if f.loueur_siren else ""
    adresse = ", ".join(x.strip() for x in f.loueur_adresse.splitlines() if x.strip())
    pied = " · ".join(filter(None, [f.loueur_nom, f.loueur_activite, adresse, siren])).replace('"', "'").replace("\\", "")
    reglement = f.reglement
    if reglement.startswith("Facture acquittée"):
        from django.utils.html import format_html
        reglement_html = format_html("<b>Facture acquittée</b>{}", reglement[len("Facture acquittée"):])
    else:
        reglement_html = reglement
    contexte = {"f": f, "lignes": lignes, "total": total, "total_lettres": euros_en_lettres(total), "siren_loueur": siren,
                "pied": pied, "logo": factures_sejour.logo_data_uri(f.plateforme), "reglement_html": reglement_html}
    return _pdf(render_to_string("patrimoine/facture_sejour_pdf.html", contexte), f"Facture {f.numero} {f.client_nom}")


@staff_member_required
def lcd_versements(request):
    """Courte durée › Récap des versements par mois de versement (pour le comptable) : écran imprimable et CSV."""
    from django.http import HttpResponse

    from .. import lcd_versements as lv

    lots = Lot.objects.select_related("bien").order_by("bien__nom", "designation")
    lots_lcd = [l for l in lots if l.exploitation == "courte" or l.reservations_lcd.exists()]
    choisi = request.GET.get("lot", "")
    lot = next((l for l in lots_lcd if str(l.pk) == choisi), lots_lcd[0] if lots_lcd else None)
    aujourdhui = timezone.localdate()
    a, m = request.GET.get("annee", ""), request.GET.get("mois", "")
    annee = int(a) if a.isdigit() and aujourdhui.year - 15 <= int(a) <= aujourdhui.year + 1 else aujourdhui.year
    mois = int(m) if m.isdigit() and 1 <= int(m) <= 12 else None
    if lot and request.GET.get("format") == "csv":
        reponse = HttpResponse(content_type="text/csv; charset=utf-8")
        nom = f"versements-{lot.bien.nom}-{lot.designation}-{annee}{f'-{mois:02d}' if mois else ''}".replace(" ", "-")
        reponse["Content-Disposition"] = f'attachment; filename="{nom}.csv"'
        reponse.write("\ufeff")  # Excel reconnaît l'UTF-8
        csv.writer(reponse, delimiter=";").writerows(lv.lignes_csv(lot, annee, mois))
        return reponse
    contexte = {**admin.site.each_context(request), "title": "Récap des versements courte durée", "lots": lots_lcd, "lot": lot,
                "annee": annee, "mois": mois, "annees": range(aujourdhui.year - 3, aujourdhui.year + 1),
                "noms_mois": list(enumerate(lv.MOIS, 1))}
    if lot:
        r = lv.versements(lot, annee, mois)
        contexte.update(mois_liste=r["mois"], non_versees=r["non_versees"], totaux=r["totaux"])
    return render(request, "patrimoine/lcd_versements.html", contexte)
