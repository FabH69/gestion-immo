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
            "type_personne", "denomination", "forme_juridique", "siren", "representant_qualite",
            "civilite", "prenom", "nom", "email", "telephone",
            "situation", "employeur", "revenus_mensuels", "cotitulaire_revenus", "aides_logement", "nb_occupants",
            "date_entree_souhaitee", "type_garantie", "garant_lien", "garant_revenus", "garant_profession",
            "visale_numero", "visale_validite", "visale_montant_max", "message", "consentement",
        ]
        widgets = {
            "date_entree_souhaitee": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "visale_validite": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "message": forms.Textarea(attrs={"rows": 3}),
            "type_personne": forms.RadioSelect,
        }

    # société : pas de situation professionnelle ni de revenus personnels (remplacés par le Kbis et les bilans)
    CHAMPS_PARTICULIER = ("situation", "revenus_mensuels")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nom in ("nom", "prenom", "email", "telephone", "situation", "revenus_mensuels", "type_garantie"):
            self.fields[nom].required = True
        for nom in self.CHAMPS_PARTICULIER:
            self.fields[nom].required = False  # vérifiés dans clean() selon particulier / société
        self.fields["type_personne"].label = "Vous louez"
        self.fields["type_personne"].choices = [("particulier", "en tant que particulier"),
                                                ("societe", "au nom d'une société (logement de fonction, salarié…)")]
        self.fields["type_personne"].help_text = ""
        self.fields["type_personne"].required = False  # rien de coché : particulier
        self.fields["representant_qualite"].label = "Votre fonction dans la société"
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
        donnees["type_personne"] = donnees.get("type_personne") or "particulier"
        societe = donnees["type_personne"] == "societe"
        if societe:
            for champ, message in Candidature(**{c: donnees.get(c) or "" for c in ["type_personne", *Candidature.CHAMPS_SOCIETE]}) \
                    .erreurs_societe(("denomination", "siren", "representant_qualite")).items():
                self.add_error(champ, message)
            if donnees.get("type_garantie") == "visale":
                self.add_error("type_garantie", "La garantie Visale n'est pas ouverte aux sociétés : choisissez une autre garantie.")
        else:
            for nom in self.CHAMPS_PARTICULIER:
                if not donnees.get(nom):
                    self.add_error(nom, "Ce champ est obligatoire.")
            for nom in ("denomination", "forme_juridique", "siren", "representant_qualite"):
                donnees[nom] = ""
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


AIDE_EMAIL_SIGNATURE = "Sert à la signature électronique du bail : il doit être différent de celui des autres personnes du dossier."
AIDE_PORTABLE = "Numéro de portable, différent de celui des autres personnes du dossier."


class CandidatureBailForm(forms.ModelForm):
    """2e étape (candidat retenu) : ce qu'il faut pour rédiger le bail."""

    class Meta:
        model = Candidature
        fields = ["denomination", "forme_juridique", "siren", "rcs", "siege_rue", "siege_code_postal", "siege_ville",
                  "representant_qualite", "civilite", "prenom", "nom", "email", "telephone",
                  "date_naissance", "lieu_naissance", "adresse_rue", "adresse_code_postal", "adresse_ville"]
        widgets = {"date_naissance": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    CHAMPS_SOCIETE = ["denomination", "forme_juridique", "siren", "rcs", "siege_rue", "siege_code_postal", "siege_ville",
                      "representant_qualite"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # nom, prénom, e-mail, téléphone : déjà saisis à la 1re étape, repris ici (le candidat corrige s'il le faut)
        for nom in self.fields:
            self.fields[nom].required = nom not in ("civilite", "rcs")
        self.fields["adresse_rue"].label = "Adresse actuelle : n° et rue"
        # société : l'identité de la société et son siège ; le représentant légal n'a pas à donner sa naissance ni son adresse
        enlever = ("date_naissance", "lieu_naissance", "adresse_rue", "adresse_code_postal", "adresse_ville") \
            if self.instance.est_societe else self.CHAMPS_SOCIETE
        for nom in enlever:
            del self.fields[nom]
        if "representant_qualite" in self.fields:
            self.fields["representant_qualite"].label = "Votre fonction dans la société"
        _aides_signature(self)

    def clean(self):
        donnees = super().clean()
        if self.instance.est_societe:
            essai = Candidature(type_personne="societe", **{c: donnees.get(c) or "" for c in self.CHAMPS_SOCIETE})
            for champ, message in essai.erreurs_societe(()).items():
                self.add_error(champ, message)
        return donnees


def _aides_signature(form):
    """E-mail et portable propres à chaque signataire ; repérés par le script d'alerte pendant la saisie."""
    form.fields["email"].help_text = AIDE_EMAIL_SIGNATURE
    form.fields["email"].widget.attrs["data-unique"] = "email"
    form.fields["telephone"].label = "téléphone portable"
    form.fields["telephone"].help_text = AIDE_PORTABLE
    form.fields["telephone"].widget.attrs["data-unique"] = "telephone"


class GarantCandidatureForm(forms.ModelForm):
    class Meta:
        model = GarantCandidature
        fields = ["civilite", "prenom", "nom", "date_naissance", "lieu_naissance", "adresse_rue", "code_postal", "ville",
                  "email", "telephone", "lien", "profession", "revenus_mensuels", "piece_identite_numero", "piece_identite_fichier"]
        widgets = {"date_naissance": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "piece_identite_fichier": forms.ClearableFileInput(attrs={"accept": ",".join(EXTENSIONS_PIECE) + ",image/*"})}

    def __init__(self, *args, fichier_deja_recu=False, **kwargs):
        super().__init__(*args, **kwargs)
        # tous les champs du garant sont obligatoires (le second garant reste facultatif : ignoré s'il est laissé vide) ;
        # la copie de la pièce d'identité déjà reçue n'a pas à être redéposée
        for nom, champ in self.fields.items():
            champ.required = nom != "piece_identite_fichier" or not fichier_deja_recu
        _aides_signature(self)
        self.fields["piece_identite_fichier"].label = "copie de la pièce d'identité du garant (obligatoire)"
        self.fields["piece_identite_fichier"].help_text = "Carte d'identité recto-verso ou passeport, photo ou PDF, 10 Mo maximum"

    def clean_piece_identite_fichier(self):
        f = self.cleaned_data.get("piece_identite_fichier")
        if f and hasattr(f, "size"):
            if f.size > TAILLE_MAX_PIECE:
                raise forms.ValidationError("Fichier trop lourd : 10 Mo maximum.")
            if not f.name.lower().endswith(EXTENSIONS_PIECE):
                raise forms.ValidationError("Formats acceptés : PDF, JPG, PNG, HEIC.")
        return f


class _GarantsBaseFormSet(forms.BaseInlineFormSet):
    """fichiers_recus[i] : la copie de pièce d'identité du garant de rang i est déjà reçue (pas à redéposer)."""

    def __init__(self, *args, fichiers_recus=(), **kwargs):
        self.fichiers_recus = list(fichiers_recus)
        super().__init__(*args, **kwargs)

    def get_form_kwargs(self, index):
        kwargs = super().get_form_kwargs(index)
        kwargs["fichier_deja_recu"] = index is not None and index < len(self.fichiers_recus) and self.fichiers_recus[index]
        return kwargs


GarantsFormSet = forms.inlineformset_factory(
    Candidature, GarantCandidature, form=GarantCandidatureForm, formset=_GarantsBaseFormSet, extra=2, max_num=2, can_delete=False)


class CotitulaireForm(forms.ModelForm):
    class Meta:
        model = CotitulaireCandidature
        fields = ["civilite", "prenom", "nom", "date_naissance", "lieu_naissance", "email", "telephone"]
        widgets = {"date_naissance": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _aides_signature(self)


CotitulairesFormSet = forms.inlineformset_factory(
    Candidature, CotitulaireCandidature, form=CotitulaireForm, extra=1, max_num=1, can_delete=False)
