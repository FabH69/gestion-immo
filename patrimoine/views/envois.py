"""Paramètres › Envois et automatisations › Envois automatiques, et liste des envois « Me demander » à valider."""
from django import forms
from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import redirect, render
from django.urls import reverse

from ..models import Bail, EnvoiAutomatique, ParametresMail, ReglagesEnvois
from ..models.location import ENVOIS_BAIL, MODES_ENVOI

CHAMPS_MAIL = [("alerte_rappels", "🔔 Mes rappels par mail",
                "Le jour choisi sur chaque rappel ; pour un rappel ★, aussi le jour même s'il n'est pas fait."),
               ("alerte_nouveau_dossier", "📥 Nouveau dossier de candidature reçu", "Un mail à chaque dossier déposé.")]


class ReglagesEnvoisForm(forms.ModelForm):
    class Meta:
        model = ReglagesEnvois
        fields = ["copie_a_moi", "quittance_quand", "quittance_jour", "texte_quittance", "avis_jours", "texte_avis", "relance_j1",
                  "relance_j2", "relance_garant", "relance_j3", "texte_rappel", "assurance_intervalle", "assurance_max",
                  "texte_assurance", "irl_actif"]

    def __init__(self, *args, **kwargs):
        from .. import envois_auto

        super().__init__(*args, **kwargs)
        for code in envois_auto.TEXTES:  # le texte proposé par l'appli s'affiche pour être modifié
            champ = f"texte_{code}"
            self.fields[champ].widget = forms.Textarea(attrs={"rows": 9})
            if not self.initial.get(champ):
                self.initial[champ] = envois_auto.TEXTES[code]
        for champ in ("quittance_jour",):
            self.fields[champ].widget.attrs.update(min=1, max=28)

    def clean(self):
        from .. import envois_auto

        donnees = super().clean()
        for code, defaut in envois_auto.TEXTES.items():  # texte inchangé : on garde celui de l'appli (suit ses évolutions)
            texte = (donnees.get(f"texte_{code}") or "").strip()
            if texte.replace("\r\n", "\n") == defaut:
                donnees[f"texte_{code}"] = ""
        if (donnees.get("relance_j1") or 0) >= (donnees.get("relance_j2") or 0) or \
                (donnees.get("relance_j2") or 0) >= (donnees.get("relance_j3") or 0):
            raise forms.ValidationError("Les paliers de relance doivent se suivre : rappel avant la relance, relance avant la mise en demeure.")
        return donnees


@staff_member_required
def envois_automatiques(request):
    from .. import envois_auto

    reglages = ReglagesEnvois.charger()
    mail = ParametresMail.objects.filter(pk=1).first()
    form = ReglagesEnvoisForm(request.POST or None, instance=reglages)
    baux = list(Bail.objects.filter(actif=True).select_related("lot__bien__agence").prefetch_related("locataires")
                .order_by("lot__bien__nom", "lot__designation"))
    if request.method == "POST" and form.is_valid():
        form.save()
        if mail:
            mail.accuse_au_candidat = request.POST.get("accuse_au_candidat") == "seul"
            for champ, *_ in CHAMPS_MAIL:
                setattr(mail, champ, request.POST.get(champ) == "on")
            mail.save()
        modes = dict(MODES_ENVOI)
        for bail in baux:  # tableau « Bail par bail » : même réglage que sur la fiche du bail
            avant = {c: getattr(bail, f"{c}_auto") for c in ENVOIS_BAIL}
            for c in ENVOIS_BAIL:
                valeur = request.POST.get(f"{c}_auto_{bail.pk}")
                if valeur in modes:
                    setattr(bail, f"{c}_auto", valeur)
            if avant != {c: getattr(bail, f"{c}_auto") for c in ENVOIS_BAIL}:
                bail.save()
        messages.success(request, "Envois automatiques enregistrés. Ils partent une fois par jour, à la première page "
                                  "ouverte dans l'appli (ou à l'heure de la tâche planifiée).")
        return redirect("envois_automatiques")
    lignes = [{"bail": b, "agence": b.lot.bien.agence, "locataires": ", ".join(str(l) for l in b.locataires.all()),
               "modes": [{"code": c, "valeur": getattr(b, f"{c}_auto")} for c in ENVOIS_BAIL]} for b in baux]
    cartes = [
        {"code": "quittance", "titre": "🧾 Quittance de loyer",
         "phrase": "La quittance PDF est jointe au mail. Un loyer payé en partie ou soldé par une remise n'a pas de quittance."},
        {"code": "avis", "titre": "📅 Avis d'échéance",
         "phrase": "Rappel du montant et de la date du loyer, quelques jours avant la date de paiement du bail."},
        {"code": "relance", "titre": "⏰ Relances de loyer impayé",
         "phrase": "Le retard se compte à partir de la date de paiement du bail. Dès que le loyer est encaissé, les relances "
                   "s'arrêtent. Un impayé plus ancien que l'activation sur le bail reste à relancer à la main."},
        {"code": "assurance", "titre": "🛡️ Attestation d'assurance habitation",
         "phrase": "Demandée à la date anniversaire, puis relancée tant qu'elle n'est pas notée reçue sur le bail "
                   "(« Fait » dans À faire, ou date sur la fiche du bail)."},
    ]
    return render(request, "patrimoine/envois_automatiques.html", {
        **admin.site.each_context(request), "title": "Envois automatiques", "form": form, "cartes": cartes, "mail": mail,
        "champs_mail": [{"champ": c, "titre": t, "phrase": p, "actif": getattr(mail, c, False)} for c, t, p in CHAMPS_MAIL],
        "variables": envois_auto.VARIABLES, "lignes": lignes, "modes": MODES_ENVOI,
        "titres_envois": [("quittance", "Quittance"), ("avis", "Avis d'échéance"), ("relance", "Relances"), ("assurance", "Assurance")],
        "derniers": EnvoiAutomatique.objects.select_related("bail__lot__bien").prefetch_related("bail__locataires")[:8],
        "nb_a_valider": envois_auto.a_valider().count(),
    })


@staff_member_required
def envois_a_valider(request):
    """Envois « Me demander » (et mises en demeure) : on relit le mail, puis Envoyer ou Ne pas envoyer."""
    from .. import droits, envois_auto

    peut = droits.niveau(request.user, "loyers") == droits.MODIFICATION
    if request.method == "POST" and peut:
        ids = request.POST.getlist("envoi")
        action = request.POST.get("action")
        envois = list(envois_auto.a_valider().filter(pk__in=ids))
        if action == "ignorer":
            for e in envois:
                e.statut = EnvoiAutomatique.Statut.IGNORE
                e.save(update_fields=["statut"])
            messages.info(request, f"{len(envois)} envoi(s) écarté(s) : ils ne partiront pas.")
        elif action == "envoyer":
            statuts = [envois_auto.expedier(e) for e in envois]
            partis = statuts.count(EnvoiAutomatique.Statut.ENVOYE)
            sans_objet = statuts.count(EnvoiAutomatique.Statut.SANS_OBJET)
            erreurs = statuts.count(EnvoiAutomatique.Statut.ERREUR)
            if partis:
                messages.success(request, f"{partis} mail(s) envoyé(s).")
            if sans_objet:
                messages.info(request, f"{sans_objet} envoi(s) devenu(s) inutile(s) (loyer réglé ou attestation reçue entre-temps).")
            if erreurs:
                messages.error(request, f"{erreurs} mail(s) n'ont pas pu partir : vérifiez le compte Gmail dans Paramètres › Mails.")
        return redirect(request.POST.get("next") or reverse("envois_a_valider"))
    return render(request, "patrimoine/envois_a_valider.html", {
        **admin.site.each_context(request), "title": "Envois à valider", "envois": list(envois_auto.a_valider()
                                                                                       .prefetch_related("bail__locataires")),
        "peut_modifier": peut, "mail": ParametresMail.objects.filter(pk=1).exists()})
