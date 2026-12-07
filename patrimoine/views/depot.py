"""Dépôt de garantie depuis la fiche du bail : « Encaisser » ou « Restituer » (avec retenues), en un petit formulaire."""
from decimal import Decimal

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from .. import retenue_depot
from ..fiches import eur
from ..models import Bail, MouvementDepot
from ..models.loyers import MODES_SAISIE, ModePaiement


class DepotForm(forms.Form):
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    montant = forms.DecimalField(label="montant (€)", min_value=0, max_digits=10, decimal_places=2)
    mode = forms.ChoiceField(choices=MODES_SAISIE, initial=ModePaiement.VIREMENT)
    retenue = forms.DecimalField(label="retenue sur caution (€)", min_value=0, max_digits=10, decimal_places=2, required=False,
                                 help_text="Si besoin : montant rendu + retenue = dépôt détenu, le dépôt est alors soldé")
    pour = forms.ChoiceField(label="retenue pour", choices=retenue_depot.CHOIX, required=False,
                             help_text="Impayés : la retenue paie les loyers dus (recette loyer). Dégradations : produit "
                                       "(compte 758) en LMNP ou société, recette ligne 3 de la 2072 / 213 de la 2044 en location nue")
    motif = forms.CharField(label="motif (dégradations)", max_length=255, required=False,
                            help_text="Ex. peinture du séjour, sur devis ou facture")

    def __init__(self, *args, sens, detenu, bail=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.sens, self.detenu, self.bail = sens, detenu, bail
        if sens == "encaisser":
            del self.fields["retenue"], self.fields["pour"], self.fields["motif"]
        else:
            self.fields["montant"].label = "montant rendu (€)"
            du = retenue_depot.impayes(bail) if bail else 0
            if du:
                self.fields["pour"].help_text = f"Loyers et charges impayés du bail : {eur(du)}. " + self.fields["pour"].help_text

    def clean(self):
        donnees = super().clean()
        montant, retenue = donnees.get("montant") or Decimal(0), donnees.get("retenue") or Decimal(0)
        if self.sens == "encaisser" and not montant:
            self.add_error("montant", "Indiquez le montant encaissé.")
        if self.sens == "encaisser" and self.bail and donnees.get("date"):
            hors_bail = self.bail.erreur_paiement_hors_bail(donnees["date"])
            if hors_bail:
                self.add_error("date", hors_bail)
        if self.sens == "restituer":
            if not (montant or retenue):
                self.add_error("montant", "Indiquez le montant restitué ou retenu.")
            if montant + retenue > self.detenu:
                self.add_error("montant", f"Restitution et retenue dépassent le dépôt détenu ({eur(self.detenu)}).")
            if retenue and self.bail:
                probleme = retenue_depot.erreur(self.bail, retenue, donnees.get("pour"), donnees.get("motif"))
                if probleme:
                    self.add_error("motif" if "motif" in probleme else "retenue", probleme)
        return donnees


@staff_member_required
def depot_bail(request, pk, sens):
    if sens not in ("encaisser", "restituer"):
        raise Http404
    bail = get_object_or_404(Bail.objects.select_related("lot__bien"), pk=pk)
    detenu = bail.depot_detenu
    retour = reverse("admin:patrimoine_bail_change", args=[bail.pk]) + "#argent"
    if request.method == "POST":
        form = DepotForm(request.POST, sens=sens, detenu=detenu, bail=bail)
        if form.is_valid():
            d = form.cleaned_data
            if sens == "encaisser":
                m = MouvementDepot.objects.create(bail=bail, type=MouvementDepot.Type.ENCAISSEMENT, date=d["date"], montant=d["montant"],
                                                  mode=d["mode"])
                messages.success(request, format_html('Dépôt de garantie de {} encaissé le {}. <a href="{}">Créer le reçu (Word)</a>',
                                                      eur(m.montant), f"{m.date:%d/%m/%Y}", reverse("recu_depot_mouvement", args=[m.pk])))
            else:
                rendu = None
                if d["montant"]:
                    rendu = MouvementDepot.objects.create(bail=bail, type=MouvementDepot.Type.RESTITUTION, date=d["date"],
                                                          montant=d["montant"], mode=d["mode"])
                retenues = retenue_depot.enregistrer(bail, d["date"], d.get("retenue"), d.get("pour"), d.get("motif", ""),
                                                     d["mode"], restitution=rendu) if d.get("retenue") else []
                texte = f"Dépôt de garantie : {eur(d['montant'])} rendu le {d['date']:%d/%m/%Y}"
                if retenues:
                    texte += ", " + retenue_depot.texte(retenues)
                messages.success(request, texte + f". Reste détenu : {eur(bail.depot_detenu)}.")
            return redirect(retour)
    else:
        montant = max(bail.depot_garantie - detenu, Decimal(0)) if sens == "encaisser" else detenu
        form = DepotForm(initial={"date": timezone.localdate(), "montant": montant}, sens=sens, detenu=detenu, bail=bail)
    titre = "Encaisser le dépôt de garantie" if sens == "encaisser" else "Restituer le dépôt de garantie"
    return render(request, "patrimoine/depot_bail.html", {
        **admin.site.each_context(request), "title": titre, "bail": bail, "form": form, "sens": sens, "detenu": detenu,
        "retour": retour, "mouvements": bail.mouvements_depot.order_by("date")})
