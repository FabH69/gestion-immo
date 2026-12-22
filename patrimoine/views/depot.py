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

from .. import chevauchement, retenue_depot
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

    arreter_loyer = forms.BooleanField(required=False, initial=True)
    rendre_trop_percu = forms.BooleanField(required=False, initial=True)

    def __init__(self, *args, sens, detenu, bail=None, chevauche=None, trop_percu=Decimal(0), **kwargs):
        super().__init__(*args, **kwargs)
        self.sens, self.detenu, self.bail = sens, detenu, bail
        self.chevauche, self.trop_percu = chevauche, trop_percu
        if sens == "encaisser" or not chevauche:
            del self.fields["arreter_loyer"]
        else:
            c = chevauche
            self.fields["arreter_loyer"].label = f"arrêter son loyer le {c['fin_loyer']:%d/%m/%Y}"
            self.fields["arreter_loyer"].help_text = (
                f"Nouveau locataire entré le {c['suivant'].date_debut:%d/%m/%Y}, avant la fin du préavis ({c['ancienne_fin']:%d/%m/%Y}) : "
                "le loyer s'arrête la veille (loi du 6 juillet 1989, art. 15). Le dernier loyer est recalculé au prorata et la "
                "date de sortie passe au " + f"{c['fin_loyer']:%d/%m/%Y}.")
        if sens == "encaisser" or trop_percu <= 0:
            del self.fields["rendre_trop_percu"]
        else:
            self.fields["rendre_trop_percu"].label = f"lui rendre le trop-perçu de loyer ({eur(trop_percu)}) dans le même virement"
            self.fields["rendre_trop_percu"].help_text = (
                "Décoché : le trop-perçu reste en avance sur ses paiements reçus, à rendre par un virement à part "
                "(Paiements reçus › « Rembourser l'avance au locataire »).")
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
            if not (montant or retenue or self.rend_trop_percu):
                self.add_error("montant", "Indiquez le montant restitué ou retenu.")
            if montant + retenue > self.detenu:
                self.add_error("montant", f"Restitution et retenue dépassent le dépôt détenu ({eur(self.detenu)}).")
            if retenue and self.bail:
                probleme = retenue_depot.erreur(self.bail, retenue, donnees.get("pour"), donnees.get("motif"))
                if probleme:
                    self.add_error("motif" if "motif" in probleme else "retenue", probleme)
        return donnees

    @property
    def rend_trop_percu(self):
        """Trop-perçu de loyer rendu avec le dépôt (case cochée, et loyer arrêté quand il vient du chevauchement)."""
        d = getattr(self, "cleaned_data", {})
        return "rendre_trop_percu" in self.fields and bool(d.get("rendre_trop_percu"))

    def trop_percu_rendu(self):
        """Montant du trop-perçu qui sera rendu (sans le chevauchement si « arrêter son loyer » est décoché)."""
        if not self.rend_trop_percu:
            return Decimal(0)
        if self.chevauche and not self.cleaned_data.get("arreter_loyer"):
            return self.trop_percu - self.chevauche["trop_percu"]
        return self.trop_percu


def _trop_percu(bail):
    """(calcul du chevauchement ou None, trop-perçu total à rendre : chevauchement + avances déjà là)."""
    c = chevauchement.calcul(bail)
    return c, (c["trop_percu"] if c else Decimal(0)) + chevauchement.avance_a_rendre(bail)


@staff_member_required
def depot_bail(request, pk, sens):
    if sens not in ("encaisser", "restituer"):
        raise Http404
    bail = get_object_or_404(Bail.objects.select_related("lot__bien"), pk=pk)
    detenu = bail.depot_detenu
    retour = reverse("admin:patrimoine_bail_change", args=[bail.pk]) + "#argent"
    c, trop = _trop_percu(bail) if sens == "restituer" else (None, Decimal(0))
    options = {"sens": sens, "detenu": detenu, "bail": bail, "chevauche": c, "trop_percu": trop}
    if request.method == "POST":
        form = DepotForm(request.POST, **options)
        if form.is_valid():
            d = form.cleaned_data
            if sens == "encaisser":
                m = MouvementDepot.objects.create(bail=bail, type=MouvementDepot.Type.ENCAISSEMENT, date=d["date"], montant=d["montant"],
                                                  mode=d["mode"])
                messages.success(request, format_html('Dépôt de garantie de {} encaissé le {}. <a href="{}">Créer le reçu (Word)</a> · '
                                                      '<a href="{}">Envoyer le reçu au locataire</a>',
                                                      eur(m.montant), f"{m.date:%d/%m/%Y}", reverse("recu_depot_mouvement", args=[m.pk]),
                                                      reverse("envoyer_recu_depot", args=[bail.pk]) + f"?mouvement={m.pk}"))
            else:
                rendre = form.trop_percu_rendu()
                if c and d.get("arreter_loyer"):
                    chevauchement.appliquer(bail)
                trop_rendu = chevauchement.rembourser(bail, d["date"], plafond=rendre) if rendre > 0 else Decimal(0)
                rendu = None
                if d["montant"]:
                    rendu = MouvementDepot.objects.create(bail=bail, type=MouvementDepot.Type.RESTITUTION, date=d["date"],
                                                          montant=d["montant"], mode=d["mode"])
                retenues = retenue_depot.enregistrer(bail, d["date"], d.get("retenue"), d.get("pour"), d.get("motif", ""),
                                                     d["mode"], restitution=rendu) if d.get("retenue") else []
                texte = f"Dépôt de garantie : {eur(d['montant'])} rendu le {d['date']:%d/%m/%Y}"
                if retenues:
                    texte += ", " + retenue_depot.texte(retenues)
                if c and d.get("arreter_loyer"):
                    texte += (f". Loyer arrêté le {c['fin_loyer']:%d/%m/%Y} (entrée du locataire suivant), trop-perçu de "
                              f"{eur(c['trop_percu'])}")
                if trop_rendu:
                    texte += (f". Trop-perçu de loyer rendu : {eur(trop_rendu)}, virement total à faire au locataire : "
                              f"{eur(d['montant'] + trop_rendu)}")
                elif c and d.get("arreter_loyer") and c["trop_percu"]:
                    texte += " gardé en avance, à rendre par un virement à part"
                messages.success(request, texte + f". Reste détenu : {eur(bail.depot_detenu)}.")
            return redirect(retour)
    else:
        montant = max(bail.depot_garantie - detenu, Decimal(0)) if sens == "encaisser" else detenu
        form = DepotForm(initial={"date": timezone.localdate(), "montant": montant}, **options)
    titre = "Encaisser le dépôt de garantie" if sens == "encaisser" else "Restituer le dépôt de garantie"
    return render(request, "patrimoine/depot_bail.html", {
        **admin.site.each_context(request), "title": titre, "bail": bail, "form": form, "sens": sens, "detenu": detenu,
        "retour": retour, "mouvements": bail.mouvements_depot.order_by("date"), "chevauche": c, "trop_percu": trop,
        "conserver_permis": chevauchement.conserver_permis()})


@staff_member_required
def arreter_loyer_bail(request, pk):
    """Bouton de la fiche du bail : arrête le loyer la veille de l'entrée du locataire suivant (art. 15) ; le trop-perçu
    reste en avance sur ses paiements reçus, à rendre avec le dépôt ou par un virement à part."""
    bail = get_object_or_404(Bail, pk=pk)
    retour = reverse("admin:patrimoine_bail_change", args=[bail.pk])
    if request.method != "POST":
        return redirect(retour)
    c = chevauchement.appliquer(bail)
    if not c:
        messages.info(request, "Aucun bail suivant ne commence avant la sortie de ce locataire : rien à changer.")
    else:
        texte = f"Loyer arrêté le {c['fin_loyer']:%d/%m/%Y} (entrée du locataire suivant le {c['suivant'].date_debut:%d/%m/%Y})."
        if c["trop_percu"]:
            messages.success(request, format_html(
                '{} Trop-perçu à lui rendre : {}. <a href="{}">Le rendre avec le dépôt de garantie</a> ou par un virement à '
                "part (Paiements reçus › « Rembourser l'avance au locataire »).", texte, eur(c["trop_percu"]),
                reverse("depot_bail", args=[bail.pk, "restituer"])))
        else:
            messages.success(request, texte + " Rien n'avait été payé en trop.")
    return redirect(retour)


@staff_member_required
def conserver_loyer_bail(request, pk):
    """Bouton « Conserver » : le loyer de l'ancien locataire reste dû (et compté en loyer) jusqu'à la date de fin de son
    bail, même si le suivant est entré avant. « annuler » revient sur ce choix. Réglage OPTION_CONSERVER_LOYER_PREAVIS."""
    bail = get_object_or_404(Bail, pk=pk)
    retour = reverse("admin:patrimoine_bail_change", args=[bail.pk])
    if request.method != "POST" or not chevauchement.conserver_permis():
        return redirect(retour)
    if request.POST.get("annuler"):
        chevauchement.conserver(bail, False)
        messages.info(request, "Choix « Conserver » annulé : l'arrêt du loyer à l'entrée du locataire suivant est de nouveau proposé.")
    else:
        chevauchement.conserver(bail, True)
        messages.success(request, f"Loyer conservé jusqu'au {bail.date_fin:%d/%m/%Y} (date de fin du bail) : il reste compté en "
                                  "loyer, aucun trop-perçu n'est proposé.")
    return redirect(retour)