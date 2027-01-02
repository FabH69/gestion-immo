"""Propriétaires, syndics, biens, lots et photos des lots."""
import re

from django.core.validators import FileExtensionValidator
from django.db import models

from .communs import stockage_prive


def _chemin_dpe(instance, nom):
    import secrets

    return f"dpe/{secrets.token_hex(6)}-{nom}"


# mentions de régime fiscal qu'on retire du nom du bailleur dans les documents du locataire
_REGIME = (r"(?:(?:SCI|SARL|soci[ée]t[ée])(?:\s+de\s+famille)?\s+)?(?:[àa]\s+l\s*['’]\s*|soumise?\s+[àa]\s+l\s*['’]\s*)?"
           r"(?:I\.?R\.?|I\.?S\.?|imp[ôo]t\s+sur\s+le\s+revenu|imp[ôo]t\s+sur\s+les\s+soci[ée]t[ée]s)"
           r"|L\.?M\.?N\.?P\.?|L\.?M\.?P\.?|nom\s+propre|SARL\s+de\s+famille|location\s+meubl[ée]e|micro[\s-]?(?:foncier|BIC)|r[ée]gime\s+r[ée]el")
_ENTRE_PARENTHESES = re.compile(r"\s*[(\[]\s*(?:" + _REGIME + r")(?:\s*[,/–-]\s*(?:" + _REGIME + r"))*\s*[)\]]", re.I)
_EN_FIN = re.compile(r"(?:\s*[-–—:,/]\s*|\s+)(?:" + _REGIME + r")\s*$", re.I)


_FONCTION_SEULE = re.compile(r"^(?:son\s+|sa\s+|le\s+|la\s+)?(?:co-?)?(?:g[ée]rante?|pr[ée]sidente?|directeur|directrice|associ[ée]e?|repr[ée]sentant(?:e)?\s+l[ée]gale?)s?\.?$", re.I)


def nom_sans_regime(nom):
    """Retire du nom d'un propriétaire les mentions de régime fiscal (IR, IS, LMNP, nom propre…)."""
    nom = (nom or "").strip()
    propre = _ENTRE_PARENTHESES.sub("", nom)
    for _ in range(3):
        avant = propre
        propre = _EN_FIN.sub("", propre).strip()
        if propre == avant:
            break
    return propre.strip(" -–—,:/") or nom


class Proprietaire(models.Model):
    """Entité qui détient des biens : nom propre, SCI, SARL de famille..."""

    class Type(models.TextChoices):
        NOM_PROPRE = "nom_propre", "Nom propre"
        SCI_IR = "sci_ir", "SCI à l'IR"
        SCI_IS = "sci_is", "SCI à l'IS"
        SARL_FAMILLE = "sarl_famille", "SARL de famille"
        AUTRE = "autre", "Autre"

    nom = models.CharField(max_length=200)
    type = models.CharField(max_length=20, choices=Type.choices)
    siret = models.CharField("SIRET", max_length=14, blank=True)
    rcs = models.CharField("RCS", max_length=60, blank=True, help_text="ex. « RCS Lyon 123 456 789 »")
    date_immatriculation = models.DateField("date d'immatriculation", null=True, blank=True)
    representant = models.CharField("représenté par", max_length=200, blank=True, help_text="Gérant de la SCI ou de la SARL, ex. « M. Fabien X, gérant »")
    adresse = models.TextField(blank=True, help_text="Numéro et rue (et complément éventuel)")
    code_postal = models.CharField("code postal", max_length=10, blank=True)
    ville = models.CharField(max_length=100, blank=True)
    iban = models.CharField("IBAN", max_length=34, blank=True)
    email = models.EmailField("adresse électronique", blank=True, help_text="Indiquée dans les baux")
    telephone = models.CharField("téléphone", max_length=30, blank=True)
    pourcentage_detention = models.DecimalField(
        "% de détention (foyer fiscal)", max_digits=5, decimal_places=2, default=100,
        help_text="Part détenue personnellement : sert uniquement à calculer la part à reporter dans votre déclaration de revenus "
                  "(page Annexe 2072).")
    notes = models.TextField(blank=True)
    # TVA (société soumise à la TVA : locaux professionnels ou commerciaux avec option, meublé avec services…)
    tva_regime = models.CharField(
        "régime de TVA", max_length=12, blank=True,
        choices=[("", "Pas de TVA (non assujettie)"), ("mensuel", "Réel normal – CA3 chaque mois"),
                 ("trimestriel", "Réel normal – CA3 chaque trimestre"), ("simplifie", "Réel simplifié – CA12 une fois par an")],
        help_text="Société assujettie à la TVA : ses factures comptent hors taxe, la TVA payée va en TVA déductible (44566), "
                  "celle des loyers soumis à la TVA en TVA collectée (44571), et la page Ma comptabilité › TVA prépare "
                  "chaque déclaration. CA3 trimestrielle : possible si la TVA due sur l'année est inférieure à 4 000 €.")
    tva_numero = models.CharField("n° de TVA intracommunautaire", max_length=20, blank=True, help_text="ex. FR12 123456789")
    tva_depuis = models.DateField("assujettie depuis le", null=True, blank=True,
                                  help_text="Date d'effet de l'option ou de l'assujettissement : avant cette date, rien n'est "
                                            "compté en TVA (vide : depuis toujours)")

    ordre_galerie = models.PositiveIntegerField(
        "ordre dans la galerie des biens", default=0, editable=False,
        help_text="Position de la colonne du propriétaire en vue galerie, réglée par glisser-déposer")

    class Meta:
        verbose_name = "propriétaire"
        ordering = ["nom"]

    def __str__(self):
        return self.nom

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # une SCI à l'IR (ou à l'IS) impose son régime à tous ses biens : on les réaligne quand son type change
        aligner_biens_sur_proprietaire(self)

    @property
    def tient_comptes_courants(self):
        """Comptes courants d'associés suivis dans l'appli : sociétés à l'IS et SARL ; pas les SCI à l'IR ni le nom propre
        (choix de Fabien, 2026-12-28). Les apports et remboursements restent classés sur le relevé."""
        return self.type not in (self.Type.NOM_PROPRE, self.Type.SCI_IR)

    @property
    def adresse_complete(self):
        return "\n".join(filter(None, [self.adresse, f"{self.code_postal} {self.ville}".strip()]))

    @property
    def representant_bailleur(self):
        """« Représenté par » des documents du bail : le champ « représenté par » de la fiche ; vide ou réduit à une
        fonction (« gérant ») pour une société, on prend le 1er associé de la fiche (ordre affiché), à défaut le nom
        d'expéditeur des réglages mail."""
        rep = (self.representant or "").strip()
        if self.type == self.Type.NOM_PROPRE:
            return rep
        if rep and not _FONCTION_SEULE.match(rep):
            return rep
        associe = self.associes.order_by("nom", "pk").first() if self.pk else None
        nom = associe.nom.strip() if associe else ""
        if not nom:
            from .outils import ParametresMail  # noqa: PLC0415

            r = ParametresMail.objects.filter(pk=1).first()
            nom = (r.nom_expediteur or "").strip() if r else ""
        if not nom:
            return rep
        return f"{nom}, {rep}" if rep else nom

    @property
    def nom_bailleur(self):
        """Nom à mettre dans les documents remis au locataire : sans la mention du régime fiscal
        (« SCI ALFAB (SCI à l'IR) », « SCI ALFAB – IR », « Fabien X LMNP » → « SCI ALFAB », « Fabien X »)."""
        return nom_sans_regime(self.nom)


class Associe(models.Model):
    """Associé d'une SCI ou d'une société propriétaire : créé sur la fiche du propriétaire, puis proposé en liste dans la
    partie Banque (associés d'un compte, apports et remboursements en compte courant)."""
    proprietaire = models.ForeignKey(Proprietaire, on_delete=models.CASCADE, related_name="associes", verbose_name="propriétaire")
    nom = models.CharField("nom et prénom", max_length=120,
                           help_text="Tel qu'il apparaît dans les libellés de la banque, ex. « Martin Paul »")
    parts = models.DecimalField("% des parts", max_digits=5, decimal_places=2, null=True, blank=True)

    class Meta:
        verbose_name = "associé"
        ordering = ["nom"]
        constraints = [models.UniqueConstraint(fields=["proprietaire", "nom"], name="associe_unique_par_proprietaire")]

    def __str__(self):
        return self.nom


def aligner_biens_sur_proprietaire(proprietaire):
    """Réenregistre les biens dont le régime ou l'option ne suit pas celui imposé par leur SCI. Renvoie leur nombre."""
    regime = Bien.REGIME_DU_PROPRIETAIRE.get(proprietaire.type)
    if not regime:
        return 0
    biens = proprietaire.biens.exclude(regime_fiscal=regime, option_fiscale=Bien.OptionFiscale.REEL, regime_a_verifier=False)
    n = 0
    for bien in biens:
        bien.proprietaire = proprietaire
        bien.save()
        n += 1
    return n


class Syndic(models.Model):
    """Syndic de copropriété ou régie."""

    nom = models.CharField(max_length=150)
    adresse = models.CharField(max_length=255, blank=True)
    code_postal = models.CharField("code postal", max_length=10, blank=True)
    ville = models.CharField(max_length=100, blank=True)
    email = models.EmailField("e-mail", blank=True)
    telephone = models.CharField("téléphone", max_length=20, blank=True)
    site = models.URLField("site internet / espace copropriétaire", blank=True)
    contact_nom = models.CharField("contact principal", max_length=150, blank=True, help_text="Gestionnaire de la copropriété")
    contact_email = models.EmailField("e-mail du contact", blank=True)
    contact_telephone = models.CharField("téléphone du contact", max_length=20, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["nom", "ville"]

    def __str__(self):
        return f"{self.nom} ({self.ville})" if self.ville else self.nom


class AgenceGestion(models.Model):
    """Agence immobilière à qui la gestion d'un bien est confiée : elle encaisse les loyers, paie certaines charges,
    verse un acompte chaque mois et régularise en fin d'année avec un récapitulatif."""

    nom = models.CharField(max_length=150)
    mot_releve = models.CharField(
        "mot du relevé de banque", max_length=100, blank=True,
        help_text="Mot qui figure dans le libellé de ses virements sur votre relevé (ex. « FONCIA » ou « AGENCE DU PARC »). "
                  "Sans ce mot, l'appli cherche le nom de l'agence.")
    contact_nom = models.CharField("gestionnaire", max_length=150, blank=True)
    email = models.EmailField("e-mail", blank=True)
    telephone = models.CharField("téléphone", max_length=20, blank=True)
    adresse = models.CharField(max_length=255, blank=True)
    code_postal = models.CharField("code postal", max_length=10, blank=True)
    ville = models.CharField(max_length=100, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        verbose_name = "agence de gestion"
        verbose_name_plural = "agences de gestion"
        ordering = ["nom"]

    def __str__(self):
        return self.nom

    @property
    def motifs_releve(self):
        """Textes normalisés cherchés dans le libellé du relevé : le mot choisi, sinon le nom de l'agence."""
        from .banque import normaliser

        return [m for m in (normaliser(self.mot_releve), normaliser(self.nom)) if m]


def _chemin_photo_bien(instance, nom):
    return f"photos/biens/{nom}"


class Bien(models.Model):
    """Immeuble ou adresse physique, qui contient un ou plusieurs lots."""

    proprietaire = models.ForeignKey(
        Proprietaire, on_delete=models.PROTECT, related_name="biens", verbose_name="propriétaire"
    )
    nom = models.CharField(max_length=200, help_text="Nom court, ex. « Immeuble rue Victor Hugo »")
    adresse = models.CharField(max_length=255)
    code_postal = models.CharField(max_length=10)
    ville = models.CharField(max_length=100)
    syndic = models.ForeignKey(Syndic, on_delete=models.SET_NULL, null=True, blank=True, related_name="biens", help_text="Syndic de copropriété ou régie")
    date_acquisition = models.DateField("date d'acquisition", null=True, blank=True)
    prix_acquisition = models.DecimalField(
        "prix d'acquisition (€)", max_digits=12, decimal_places=2, null=True, blank=True
    )
    # caractéristiques de l'immeuble, reprises dans les baux
    type_habitat = models.CharField("type d'habitat", max_length=12, blank=True,
                                    choices=[("collectif", "Immeuble collectif"), ("individuel", "Immeuble individuel (maison)")])
    regime_juridique = models.CharField("régime juridique", max_length=15, blank=True,
                                        choices=[("copropriete", "Copropriété"), ("monopropriete", "Monopropriété")])
    gardiennage = models.BooleanField(default=False)
    ascenseur = models.BooleanField(default=False)
    chauffage_collectif = models.BooleanField("chauffage collectif", default=False)
    antenne_tv = models.BooleanField("antenne TV collective", default=False)
    vide_ordures = models.BooleanField("vide-ordures", default=False)
    interphone = models.BooleanField("interphone / digicode", default=False)
    espaces_verts = models.BooleanField("espace(s) vert(s)", default=False)
    eau_chaude_collective = models.BooleanField("eau chaude collective", default=False)
    local_velos = models.BooleanField("local vélos", default=False)
    fibre = models.BooleanField("fibre optique", default=False)
    # zone tendue
    zone_tendue = models.BooleanField("zone tendue", default=False)
    encadrement_loyers = models.BooleanField("encadrement des loyers", default=False)
    residence_principale = models.BooleanField(
        "résidence principale", default=False,
        help_text="Logement que vous habitez (non loué) : ses prêts sont présentés à part du locatif.")
    agence = models.ForeignKey(
        AgenceGestion, on_delete=models.PROTECT, null=True, blank=True, related_name="biens", verbose_name="géré par l'agence",
        help_text="Gestion confiée à une agence : ses loyers sont marqués « encaissés par l'agence » à leur échéance (jamais en "
                  "retard ni à relancer), ses virements mensuels sont des acomptes, et le récap annuel de l'agence donne les "
                  "loyers et les charges à déclarer.")
    agence_depuis = models.DateField(
        "gestion par l'agence depuis le", null=True, blank=True,
        help_text="Les loyers à partir de ce mois sont encaissés par l'agence. Vide : tous les loyers non payés du bien.")
    vendu = models.BooleanField("bien vendu", default=False)
    date_vente = models.DateField("date de vente", null=True, blank=True)
    prix_vente = models.DecimalField("prix de vente (€)", max_digits=12, decimal_places=2, null=True, blank=True,
                                     help_text="Prix de l'acte, sans les remboursements de l'acquéreur. Facultatif.")
    # remboursements de l'acquéreur à la vente (décompte du notaire) : déduits des charges de l'année de la vente
    remb_taxe_fonciere = models.DecimalField("prorata de taxe foncière (€)", max_digits=10, decimal_places=2, null=True, blank=True)
    remb_copro = models.DecimalField("prorata de charges de copropriété (€)", max_digits=10, decimal_places=2, null=True, blank=True)
    remb_autres = models.DecimalField("autres remboursements (€)", max_digits=10, decimal_places=2, null=True, blank=True)
    remb_autres_libelle = models.CharField("objet des autres remboursements", max_length=150, blank=True,
                                           help_text="Ex. fioul laissé dans la cuve")

    @property
    def total_remboursements(self):
        """Remboursements de l'acquéreur saisis sur la fiche (taxe foncière, copropriété, autres)."""
        from decimal import Decimal

        return sum((m for m in (self.remb_taxe_fonciere, self.remb_copro, self.remb_autres) if m), Decimal("0.00"))

    @property
    def est_maison(self):
        """Résidence principale hors comptabilité locative : ses dépenses sont suivies dans « Ma maison »."""
        return self.residence_principale and not self.comptabilite

    class Comptabilite(models.TextChoices):
        FONCIER = "foncier", "Revenus fonciers (2072 ou 2044)"
        LMNP = "lmnp", "LMNP (rubriques)"
        SOCIETE = "societe", "Société à l'IR, BIC (rubriques)"
        AUCUNE = "", "Aucune (résidence principale)"

    comptabilite = models.CharField(
        "comptabilité", max_length=10, choices=Comptabilite.choices, default=Comptabilite.FONCIER, blank=True,
        help_text="Déduite du régime fiscal : range le bien dans le bon menu Comptabilité et choisit la codification de "
                  "ses factures (lignes 2072 / 2044 pour les revenus fonciers, rubriques pour le meublé et les sociétés).")

    class RegimeFiscal(models.TextChoices):
        NU = "nu", "Location nue en nom propre (revenus fonciers)"
        SCI_IR = "sci_ir", "SCI à l'IR (revenus fonciers, déclaration 2072)"
        LMNP = "lmnp", "Meublé en nom propre : LMNP (non professionnel)"
        LMP = "lmp", "Meublé en nom propre : LMP (professionnel)"
        SOCIETE_IR = "societe_ir", "SARL de famille ou société à l'IR (BIC)"
        SOCIETE_IS = "societe_is", "Société à l'IS (SCI ou SARL)"
        NON_LOUE = "non_loue", "Non loué (résidence principale, bien vide)"

    class OptionFiscale(models.TextChoices):
        REEL = "reel", "Réel (charges réelles)"
        MICRO = "micro", "Micro (abattement forfaitaire)"

    # comptabilité tenue pour chaque régime
    COMPTA_DU_REGIME = {"nu": "foncier", "sci_ir": "foncier", "lmnp": "lmnp", "lmp": "lmnp", "societe_ir": "societe",
                        "societe_is": "societe", "non_loue": ""}
    REGIMES_MICRO_POSSIBLE = ("nu", "lmnp", "lmp")
    # régime imposé par le type du propriétaire : les biens d'une SCI à l'IR suivent la SCI (revenus fonciers, réel, 2072),
    # ceux d'une SCI à l'IS sont à l'IS ; pas de choix bien par bien
    REGIME_DU_PROPRIETAIRE = {"sci_ir": "sci_ir", "sci_is": "societe_is"}

    regime_fiscal = models.CharField(
        "régime fiscal", max_length=12, choices=RegimeFiscal.choices, blank=True,
        help_text="Choisit la comptabilité du bien, ses formulaires (2044, 2072, BIC) et les alertes de seuils. "
                  "La courte durée (Airbnb…) est un meublé : choisissez LMNP ou LMP, puis réglez le lot en courte durée.")
    option_fiscale = models.CharField(
        "micro ou réel", max_length=5, choices=OptionFiscale.choices, default=OptionFiscale.REEL,
        help_text="Micro : abattement forfaitaire (micro-foncier 30 %, micro-BIC 50 % ou 30 %). Réel : charges, intérêts "
                  "et amortissements déduits. Les SCI et les sociétés sont toujours au réel.")
    regime_a_verifier = models.BooleanField(
        "régime à vérifier", default=False, editable=False,
        help_text="Régime déduit automatiquement de l'ancienne comptabilité : à confirmer en enregistrant la fiche du bien.")
    notes = models.TextField(blank=True)
    photo = models.ImageField("photo du bien", upload_to=_chemin_photo_bien, blank=True,
                              help_text="Affichée sur la carte du bien en vue galerie. Sans photo, la galerie reprend la "
                                        "photo principale d'un de ses lots.")

    EQUIPEMENTS_COMMUNS = ["gardiennage", "ascenseur", "chauffage_collectif", "antenne_tv", "vide_ordures", "interphone",
                           "espaces_verts", "eau_chaude_collective", "local_velos", "fibre"]

    ordre_galerie = models.PositiveIntegerField(
        "ordre dans la galerie", default=0, editable=False,
        help_text="Position du bien dans la colonne de son propriétaire en vue galerie, réglée par glisser-déposer")

    class Meta:
        ordering = ["proprietaire__nom", "nom"]

    @property
    def equipements_communs(self):
        return [self._meta.get_field(c).verbose_name for c in self.EQUIPEMENTS_COMMUNS if getattr(self, c)]

    def __str__(self):
        return f"{self.nom} ({self.ville})"

    def regime_impose(self):
        """Régime fixé par le propriétaire (SCI à l'IR ou à l'IS), sinon chaîne vide."""
        if not self.proprietaire_id:
            return ""
        return self.REGIME_DU_PROPRIETAIRE.get(self.proprietaire.type, "")

    def regime_deduit(self):
        """Régime qui correspond à l'ancienne « comptabilité » du bien et au type de son propriétaire."""
        type_proprio = self.proprietaire.type if self.proprietaire_id else ""
        societe = type_proprio not in ("", Proprietaire.Type.NOM_PROPRE)
        if type_proprio in (Proprietaire.Type.SCI_IS,):
            return self.RegimeFiscal.SOCIETE_IS
        if self.comptabilite == self.Comptabilite.FONCIER:
            return self.RegimeFiscal.SCI_IR if societe else self.RegimeFiscal.NU
        if self.comptabilite == self.Comptabilite.LMNP:
            return self.RegimeFiscal.SOCIETE_IR if societe else self.RegimeFiscal.LMNP
        if self.comptabilite == self.Comptabilite.SOCIETE:
            return self.RegimeFiscal.SOCIETE_IR
        return self.RegimeFiscal.NON_LOUE

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        instance._charge = {f: getattr(instance, f) for f in ("regime_fiscal", "comptabilite") if f in field_names}
        return instance

    def save(self, *args, **kwargs):
        # le régime fiscal commande la comptabilité ; sans régime (ancienne fiche), il se déduit de la comptabilité,
        # de même quand seule la comptabilité a été changée par le code
        charge = getattr(self, "_charge", {})
        if charge and self.regime_fiscal == charge.get("regime_fiscal") and self.comptabilite != charge.get("comptabilite"):
            self.regime_fiscal = ""
        if not self.regime_fiscal:
            self.regime_fiscal = self.regime_deduit()
        impose = self.regime_impose()
        if impose:
            self.regime_fiscal = impose
            self.regime_a_verifier = False  # aucun doute possible : c'est le régime de la SCI
        self.comptabilite = self.COMPTA_DU_REGIME[self.regime_fiscal]
        if self.regime_fiscal not in self.REGIMES_MICRO_POSSIBLE:
            self.option_fiscale = self.OptionFiscale.REEL
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"regime_fiscal", "comptabilite", "option_fiscale",
                                                                      "regime_a_verifier"}
        super().save(*args, **kwargs)
        self._charge = {"regime_fiscal": self.regime_fiscal, "comptabilite": self.comptabilite}

    REGIMES_COURTS = {"nu": "Location nue", "sci_ir": "SCI à l'IR", "lmnp": "LMNP", "lmp": "LMP",
                      "societe_ir": "Société à l'IR (BIC)", "societe_is": "Société à l'IS", "non_loue": "Non loué"}

    @property
    def regime_court(self):
        return self.REGIMES_COURTS.get(self.regime_fiscal, "–")

    @property
    def micro(self):
        return self.option_fiscale == self.OptionFiscale.MICRO and self.regime_fiscal in self.REGIMES_MICRO_POSSIBLE

    @property
    def photo_carte(self):
        """URL de la photo de la carte en galerie : celle du bien, sinon la photo principale du premier lot qui en a une."""
        if self.photo:
            return self.photo.url
        for lot in self.lots.all():
            photos = list(lot.photos.all())
            if photos:
                return photos[0].image.url
        return ""

    @property
    def meuble_fiscal(self):
        """Vrai si le bien est déclaré en meublé (BIC) : LMNP, LMP ou société à l'IR."""
        return self.regime_fiscal in ("lmnp", "lmp", "societe_ir")


class Lot(models.Model):
    """Unité louable : appartement, maison, parking, local..."""

    class Type(models.TextChoices):
        APPARTEMENT = "appartement", "Appartement"
        MAISON = "maison", "Maison"
        STUDIO = "studio", "Studio"
        GARAGE = "garage", "Garage"
        PARKING = "parking", "Place de parking"
        CAVE = "cave", "Cave"
        LOCAL_COMMERCIAL = "local_commercial", "Local commercial"
        BUREAU = "bureau", "Bureau"

    bien = models.ForeignKey(Bien, on_delete=models.PROTECT, related_name="lots")
    designation = models.CharField("désignation", max_length=100, help_text="ex. « Apt 2e gauche »")
    type = models.CharField(max_length=20, choices=Type.choices, default=Type.APPARTEMENT)
    surface = models.DecimalField("surface Carrez (m²)", max_digits=7, decimal_places=2, null=True, blank=True)
    surface_sol = models.DecimalField("surface au sol (m²)", max_digits=7, decimal_places=2, null=True, blank=True,
                                      help_text="Facultatif. Si elle est remplie, c'est elle qui figure dans le bail et l'annonce "
                                                "(sinon la surface Carrez).")
    nb_pieces = models.PositiveSmallIntegerField("nombre de pièces", null=True, blank=True)
    meuble = models.BooleanField("meublé", default=False)
    etage = models.CharField("étage / porte", max_length=50, blank=True)
    annee_construction = models.CharField("période de construction", max_length=30, blank=True, help_text="ex. « avant 1949 », « 1975 »")
    mode_chauffage = models.CharField("chauffage", max_length=10, blank=True, choices=[("individuel", "Individuel"), ("collectif", "Collectif")])
    chauffage = models.CharField("précision chauffage", max_length=100, blank=True, help_text="ex. « gaz », « électrique »")
    mode_eau_chaude = models.CharField("eau chaude", max_length=12, blank=True, choices=[("individuelle", "Individuelle"), ("collective", "Collective")])
    eau_chaude = models.CharField("précision eau chaude", max_length=100, blank=True, help_text="ex. « électrique (ballon) »")
    code_porte = models.CharField("code porte", max_length=30, blank=True)
    cave = models.CharField("cave n°", max_length=30, blank=True, help_text="Vide s'il n'y en a pas")
    parking = models.CharField("parking n°", max_length=30, blank=True, help_text="Vide s'il n'y en a pas")
    clause_particuliere = models.TextField("clause particulière du bail", blank=True,
                                           help_text="Reprise dans le bail, ex. WC broyeur : ne rien jeter d'autre que du papier toilette…")
    classe_dpe = models.CharField("classe DPE", max_length=1, blank=True, choices=[(c, c) for c in "ABCDEFG"])
    classe_ges = models.CharField("classe GES", max_length=1, blank=True, choices=[(c, c) for c in "ABCDEFG"])
    numero_dpe = models.CharField("n° du DPE", max_length=13, blank=True,
                                  help_text="13 caractères, en haut à droite du DPE (ex. 2369E0123456X) : sert à le vérifier sur l'ADEME")
    date_dpe = models.DateField("date du DPE", null=True, blank=True, help_text="Date de réalisation (« établi le »)")
    fin_validite_dpe = models.DateField("fin de validité du DPE", null=True, blank=True,
                                        help_text="Calculée depuis la date du DPE si vide (10 ans ; DPE d'avant juillet 2021 : plus valables)")
    fichier_dpe = models.FileField("document du DPE", upload_to=_chemin_dpe, storage=stockage_prive, blank=True,
                                   validators=[FileExtensionValidator(["pdf", "jpg", "jpeg", "png"], "Fichier PDF ou photo attendu.")],
                                   help_text="Le DPE remis par le diagnostiqueur (PDF) : joint aux annexes des baux de ce logement, ligne « Diagnostics »")
    attestation_dpe = models.FileField("attestation ADEME (nouvelle étiquette)", upload_to=_chemin_dpe, storage=stockage_prive, blank=True,
                                       validators=[FileExtensionValidator(["pdf", "jpg", "jpeg", "png"], "Fichier PDF ou photo attendu.")],
                                       help_text="Facultatif : attestation de l'ADEME avec la nouvelle classe, jointe au bail avec le DPE")
    energie_min = models.PositiveIntegerField("dépenses d'énergie annuelles estimées, min (€)", null=True, blank=True, help_text="Indiquées sur le DPE")
    energie_max = models.PositiveIntegerField("dépenses d'énergie annuelles estimées, max (€)", null=True, blank=True)
    energie_annee = models.PositiveSmallIntegerField("année de référence des prix de l'énergie", null=True, blank=True, help_text="ex. 2023, indiquée sur le DPE")
    equipements = models.TextField("équipements", blank=True, help_text="Cuisine équipée, interphone, fibre…")
    annexes = models.TextField("annexes privatives", blank=True, help_text="Cave, parking, jardin…")
    configuration = models.JSONField(
        "configuration du logement", default=dict, blank=True,
        help_text="{type de pièce: nombre}, ex. {\"chambre\": 2, \"wc\": 1} : génère le modèle de l'état des lieux (pièces et éléments à contrôler)",
    )
    pieces = models.TextField(
        "autres pièces (pour l'état des lieux)", blank=True,
        help_text="Une pièce par ligne. Elles s'ajoutent aux pièces de la configuration ; sans configuration, cette liste est utilisée telle quelle "
                  "(et si elle est vide, une liste standard est proposée selon le nombre de pièces).",
    )
    pdl = models.CharField("n° PDL électricité", max_length=20, blank=True)
    exploitation = models.CharField(
        "mode d'exploitation", max_length=10, default="longue",
        choices=[("longue", "Location classique (bail)"), ("courte", "Location courte durée (Airbnb, Booking…)")],
        help_text="Courte durée : suivi dans Courte durée et bloc à compléter dans Finances › Suivi des encaissements",
    )
    taux_tva = models.CharField(
        "TVA sur les loyers", max_length=4, blank=True,
        choices=[("", "Pas de TVA (loyers exonérés)"), ("20", "20 % (local professionnel ou commercial, option)"),
                 ("10", "10 % (meublé avec services, para-hôtelier)"), ("5.5", "5,5 %")],
        help_text="Seulement si le propriétaire est une société soumise à la TVA. Les montants encaissés sont TTC : "
                  "l'appli en retire la TVA collectée (44571), le chiffre d'affaires compte hors taxe.")
    lmnp = models.BooleanField("exploité en LMNP", default=False, help_text="Location meublée non professionnelle : suivi dans Courte durée › Biens en LMNP")
    tourisme_classe = models.BooleanField(
        "meublé de tourisme classé", default=False,
        help_text="Courte durée avec classement en étoiles (Atout France) : micro-BIC à 50 % jusqu'à 77 700 €. "
                  "Non classé : 30 % jusqu'à 15 000 € (règles depuis les revenus 2025).")
    vendu = models.BooleanField(default=False, help_text="Lot vendu : conservé pour l'historique")
    date_vente = models.DateField("date de vente", null=True, blank=True)
    ref_import = models.CharField("référence d'import", max_length=40, blank=True, editable=False, help_text="Identifiant Airtable d'origine")
    loyer_propose = models.DecimalField(
        "loyer proposé à la location, charges comprises (€)", max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="Affiché aux candidats et utilisé pour le taux d'effort quand le lot est vacant",
    )
    chaudiere_gaz = models.BooleanField("chaudière gaz individuelle", default=False, help_text="Entretien annuel obligatoire à la charge du locataire")
    date_entretien_chaudiere = models.DateField("dernier entretien de la chaudière", null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["bien__nom", "designation"]

    def __str__(self):
        if self.designation.strip().lower() == self.bien.nom.strip().lower():
            return self.designation  # « Chazay » plutôt que « Chazay – Chazay »
        return f"{self.bien.nom} – {self.designation}"

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        if "exploitation" in field_names:
            instance._exploitation_chargee = instance.exploitation
        return instance

    def save(self, *args, **kwargs):
        """Chaque changement de mode d'exploitation est gardé, daté, dans l'historique du lot (ChangementExploitation) :
        les comptes d'une année passée suivent le mode de l'époque. La date vient de la fiche (« à partir du »),
        sinon c'est aujourd'hui ; un changement daté dans le futur ne s'applique au lot qu'à cette date."""
        from django.utils import timezone

        ancien = getattr(self, "_exploitation_chargee", None)
        depuis = getattr(self, "_exploitation_depuis", None)
        super().save(*args, **kwargs)
        historique = self.changements_exploitation
        if not historique.exists():
            historique.create(date=None, exploitation=ancien or self.exploitation)
            if ancien and ancien != self.exploitation:
                historique.create(date=depuis or timezone.localdate(), exploitation=self.exploitation)
        elif ancien is not None and ancien != self.exploitation:
            jour = depuis or timezone.localdate()
            historique.filter(date=jour).delete()
            historique.create(date=jour, exploitation=self.exploitation)
        self._exploitation_depuis = None
        self.aligner_exploitation()

    def aligner_exploitation(self, aujourdhui=None):
        """Met le mode d'exploitation de la fiche sur celui de l'historique à la date du jour (changement daté dans le
        futur, ou historique corrigé à la main). Renvoie True si la fiche a changé."""
        from django.utils import timezone

        actuel = self.exploitation_au(aujourdhui or timezone.localdate())
        self._exploitation_chargee = actuel
        if actuel and actuel != self.exploitation:
            Lot.objects.filter(pk=self.pk).update(exploitation=actuel)
            self.exploitation = actuel
            return True
        return False

    def _historique_exploitation(self):
        return list(self.changements_exploitation.all()) if self.pk else []  # ordre : date (origine d'abord), puis saisie

    def exploitation_au(self, jour):
        """Mode d'exploitation (« courte » ou « longue ») du lot à une date, d'après l'historique des changements."""
        historique = self._historique_exploitation()
        if not historique:
            return self.exploitation
        mode = historique[0].exploitation
        for c in historique:
            if c.date is None or c.date <= jour:
                mode = c.exploitation
        return mode

    def periodes_exploitation(self):
        """[(mode, début ou None, fin ou None)] : les périodes successives de l'historique, la dernière sans fin."""
        from datetime import timedelta

        historique = self._historique_exploitation()
        if not historique:
            return [(self.exploitation, None, None)]
        periodes = []
        for i, c in enumerate(historique):
            suivant = historique[i + 1].date if i + 1 < len(historique) else None
            fin = suivant - timedelta(days=1) if suivant else None
            if periodes and periodes[-1][0] == c.exploitation:
                periodes[-1] = (c.exploitation, periodes[-1][1], fin)
            else:
                periodes.append((c.exploitation, c.date, fin))
        return periodes

    def en_courte_duree_pendant(self, debut, fin):
        """Le lot était-il en courte durée, d'après son historique, à un moment entre ces deux dates ?"""
        return any(mode == "courte" and (d is None or d <= fin) and (f is None or f >= debut)
                   for mode, d, f in self.periodes_exploitation())

    def a_ete_en_courte_duree(self):
        return any(mode == "courte" for mode, _, _ in self.periodes_exploitation())

    @property
    def surface_affichee(self):
        """Surface reprise dans le bail et l'annonce : la surface au sol si elle est remplie, sinon la surface Carrez."""
        return self.surface_sol or self.surface

    @property
    def libelle_surface(self):
        return "surface au sol" if self.surface_sol else "surface habitable"

    @property
    def bail_actif(self):
        deja = getattr(self, "baux_actifs_charges", None)  # chargés d'avance par la liste des lots : pas de requête par ligne
        if deja is not None:
            return deja[0] if deja else None
        return self.baux.filter(actif=True).first()

    @property
    def dpe_fin_validite(self):
        """Fin de validité du DPE : saisie, sinon calculée depuis sa date (None si on ne sait pas)."""
        from .. import dpe

        return self.fin_validite_dpe or dpe.fin_validite(self.date_dpe)

    def dpe_alertes(self, aujourdhui=None):
        """Validité du DPE et conséquences de la classe (loi Climat) : liste de {niveau, texte}, la plus grave d'abord."""
        from datetime import timedelta

        from django.utils import timezone

        from .. import dpe

        aujourdhui = aujourdhui or timezone.localdate()
        alertes = []
        fin = self.dpe_fin_validite
        if fin and fin < aujourdhui:
            alertes.append({"niveau": "rouge", "texte": f"DPE expiré depuis le {fin:%d/%m/%Y} : à refaire avant tout nouveau bail ou annonce."})
        elif fin and fin <= aujourdhui + timedelta(days=dpe.PREVENIR_JOURS):
            alertes.append({"niveau": "orange", "texte": f"DPE valable jusqu'au {fin:%d/%m/%Y} : à refaire avant la prochaine relocation."})
        alertes += dpe.loi_climat(self.classe_dpe, self.bien.code_postal, aujourdhui)
        ordre = {"rouge": 0, "orange": 1, "info": 2}
        return sorted(alertes, key=lambda a: ordre[a["niveau"]])

    @property
    def loyer_reference(self):
        """Loyer charges comprises à comparer aux revenus d'un candidat."""
        if self.loyer_propose:
            return self.loyer_propose
        bail = self.bail_actif
        return bail.loyer_cc if bail else None

    def liste_pieces(self):
        from ..modele_edl import pieces_configurees

        autres = [p.strip() for p in self.pieces.splitlines() if p.strip()]
        configurees = pieces_configurees(self.configuration)
        if configurees:
            return configurees + [p for p in autres if p not in configurees]
        if autres:
            return autres
        if self.type in (self.Type.PARKING, self.Type.CAVE):
            return [self.get_type_display()]
        if self.type in (self.Type.LOCAL_COMMERCIAL, self.Type.BUREAU):
            return ["Entrée", "Espace principal", "Sanitaires"]
        pieces = ["Entrée", "Séjour", "Cuisine"]
        nb_chambres = max((self.nb_pieces or 1) - 1, 0)
        pieces += ["Chambre" if nb_chambres == 1 else f"Chambre {i}" for i in range(1, nb_chambres + 1)]
        return pieces + ["Salle de bains", "WC"]


def _chemin_photo(instance, nom):
    return f"photos/lot-{instance.lot_id}/{nom}"


class ChangementExploitation(models.Model):
    """Historique daté du mode d'exploitation d'un lot (courte durée ou location classique avec un bail). La première
    ligne, sans date, est le mode d'origine ; chaque ligne suivante vaut à partir de sa date."""
    lot = models.ForeignKey(Lot, on_delete=models.CASCADE, related_name="changements_exploitation")
    date = models.DateField("à partir du", null=True, blank=True, help_text="Vide : mode d'origine du logement")
    exploitation = models.CharField("mode d'exploitation", max_length=10, choices=Lot._meta.get_field("exploitation").choices)
    cree_le = models.DateTimeField("noté le", auto_now_add=True)

    class Meta:
        ordering = [models.F("date").asc(nulls_first=True), "pk"]
        verbose_name = "changement d'exploitation"
        verbose_name_plural = "historique de l'exploitation"

    def __str__(self):
        mode = self.get_exploitation_display()
        return f"{mode} à partir du {self.date:%d/%m/%Y}" if self.date else f"{mode} (à l'origine)"


class PhotoLot(models.Model):
    lot = models.ForeignKey(Lot, on_delete=models.CASCADE, related_name="photos")
    image = models.ImageField(upload_to=_chemin_photo)
    legende = models.CharField("légende", max_length=150, blank=True, help_text="ex. « Séjour lumineux »")
    ordre = models.PositiveSmallIntegerField(default=0, help_text="La photo n° 0 sert de photo principale")

    class Meta:
        verbose_name = "photo"
        ordering = ["lot", "ordre", "pk"]

    def __str__(self):
        return self.legende or self.image.name.rsplit("/", 1)[-1]
