from django import forms

from .models import Candidature, CotitulaireCandidature, GarantCandidature

TAILLE_MAX_PIECE = 10 * 1024 * 1024
EXTENSIONS_PIECE = (".pdf", ".jpg", ".jpeg", ".png", ".heic", ".webp")


class CandidatureForm(forms.ModelForm):
    """1re étape (sélection) : de quoi choisir le candidat, sans l'état civil complet ni le détail des garants."""

    consentement = forms.BooleanField(
        required=True,
        label="J'accepte que ces informations soient utilisées uniquement pour étudier ma candidature.",
    )

    class Meta:
        model = Candidature
        fields = [
            "civilite", "prenom", "nom", "email", "telephone",
            "situation", "employeur", "revenus_mensuels", "cotitulaire_revenus", "aides_logement", "nb_occupants",
            "date_entree_souhaitee", "type_garantie", "garant_lien", "garant_revenus", "garant_profession",
            "visale_numero", "visale_validite", "visale_montant_max", "message", "consentement",
        ]
        widgets = {
            "date_entree_souhaitee": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "visale_validite": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "message": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nom in ("nom", "prenom", "email", "telephone", "situation", "revenus_mensuels", "type_garantie"):
            self.fields[nom].required = True
        self.fields["type_garantie"].help_text = ""
        self.fields["garant_lien"].label = "Lien avec le garant"
        self.fields["garant_lien"].help_text = "ex. père, mère, famille, ami…"
        self.fields["garant_revenus"].label = "Revenus nets mensuels du garant (€)"
        self.fields["garant_revenus"].help_text = "S'il y a deux garants, leurs revenus cumulés."
        self.fields["garant_profession"].label = "Profession du garant"
        self.fields["visale_numero"].label = "N° de visa Visale"
        self.fields["visale_numero"].help_text = "Indiqué sur votre visa (espace locataire de visale.fr)"
        self.fields["visale_validite"].label = "Visa valable jusqu'au"
        self.fields["visale_montant_max"].label = "Loyer maximum garanti (€ charges comprises)"
        self.fields["visale_montant_max"].help_text = "Montant maximum indiqué sur votre visa"
        self.fields["message"].label = "Un mot pour le propriétaire (facultatif)"
        # type de caution choisi par le propriétaire avant l'envoi : affiché, non modifiable
        if self.instance.pk and self.instance.type_garantie:
            self.fields["type_garantie"].disabled = True

    def clean(self):
        donnees = super().clean()
        if donnees.get("type_garantie") == "garant":
            for nom in ("garant_lien", "garant_revenus", "garant_profession"):
                if not donnees.get(nom):
                    self.add_error(nom, "Ce champ est obligatoire.")
        if donnees.get("type_garantie") == "visale":
            for nom in ("visale_numero", "visale_validite", "visale_montant_max"):
                if not donnees.get(nom):
                    self.add_error(nom, "Ce champ est obligatoire.")
        else:
            donnees["visale_numero"], donnees["visale_validite"], donnees["visale_montant_max"] = "", None, None
        return donnees


class CandidatureBailForm(forms.ModelForm):
    """2e étape (candidat retenu) : ce qu'il faut pour rédiger le bail."""

    class Meta:
        model = Candidature
        fields = ["civilite", "date_naissance", "lieu_naissance", "adresse_rue", "adresse_code_postal", "adresse_ville"]
        widgets = {"date_naissance": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nom in self.fields:
            self.fields[nom].required = nom != "civilite"
        self.fields["adresse_rue"].label = "Adresse actuelle : n° et rue"


class GarantCandidatureForm(forms.ModelForm):
    class Meta:
        model = GarantCandidature
        fields = ["civilite", "prenom", "nom", "date_naissance", "lieu_naissance", "adresse_rue", "code_postal", "ville",
                  "email", "telephone", "lien", "profession", "revenus_mensuels", "piece_identite_numero", "piece_identite_fichier"]
        widgets = {"date_naissance": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "piece_identite_fichier": forms.ClearableFileInput(attrs={"accept": ",".join(EXTENSIONS_PIECE) + ",image/*"})}

    def clean_piece_identite_fichier(self):
        f = self.cleaned_data.get("piece_identite_fichier")
        if f and hasattr(f, "size"):
            if f.size > TAILLE_MAX_PIECE:
                raise forms.ValidationError("Fichier trop lourd : 10 Mo maximum.")
            if not f.name.lower().endswith(EXTENSIONS_PIECE):
                raise forms.ValidationError("Formats acceptés : PDF, JPG, PNG, HEIC.")
        return f


GarantsFormSet = forms.inlineformset_factory(
    Candidature, GarantCandidature, form=GarantCandidatureForm, extra=2, max_num=2, can_delete=False)


class CotitulaireForm(forms.ModelForm):
    class Meta:
        model = CotitulaireCandidature
        fields = ["civilite", "prenom", "nom", "date_naissance", "lieu_naissance", "email", "telephone"]
        widgets = {"date_naissance": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}


CotitulairesFormSet = forms.inlineformset_factory(
    Candidature, CotitulaireCandidature, form=CotitulaireForm, extra=2, max_num=2, can_delete=False)
