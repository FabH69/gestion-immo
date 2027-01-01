"""Location courte durée (Airbnb, Booking) et charges des biens en LMNP."""
from decimal import Decimal

from django.db import models

from .biens import Lot


class EncaissementLCD(models.Model):
    """Encaissements mensuels d'un logement en courte durée, saisis à la main (relevé de la plateforme ou de la conciergerie)."""

    lot = models.ForeignKey(Lot, on_delete=models.CASCADE, related_name="encaissements_lcd")
    mois = models.DateField(help_text="Premier jour du mois")
    ca = models.DecimalField("chiffre d'affaires (€)", max_digits=10, decimal_places=2, default=0)
    aircover = models.DecimalField("AirCover / indemnités (€)", max_digits=10, decimal_places=2, default=0)
    menage = models.DecimalField("ménage (€)", max_digits=10, decimal_places=2, default=0)
    commission = models.DecimalField("commission conciergerie (€)", max_digits=10, decimal_places=2, default=0)
    frais = models.DecimalField("frais (€)", max_digits=10, decimal_places=2, default=0)
    regul = models.DecimalField("régularisation (€)", max_digits=10, decimal_places=2, default=0, help_text="Positif si vous recevez, négatif si vous payez")
    notes = models.CharField(max_length=255, blank=True)
    import_fec = models.ForeignKey("ImportFEC", null=True, blank=True, on_delete=models.SET_NULL, related_name="encaissements_lcd",
                                   editable=False, verbose_name="reprise FEC", help_text="Créé par l'import de ce FEC")

    CHAMPS = ["ca", "aircover", "menage", "commission", "frais", "regul"]

    class Meta:
        verbose_name = "encaissement courte durée"
        verbose_name_plural = "encaissements courte durée"
        ordering = ["lot", "-mois"]
        constraints = [models.UniqueConstraint(fields=["lot", "mois"], name="encaissement_lcd_unique_par_mois")]

    def __str__(self):
        return f"{self.lot} – {self.mois:%m/%Y}"

    @property
    def versement(self):
        return self.ca + self.aircover + self.regul - self.menage - self.commission - self.frais


class ChargeLMNP(models.Model):
    """Charge annuelle ou amortissement d'un bien en LMNP (saisie manuelle, pour la déclaration 2031)."""

    class Categorie(models.TextChoices):
        TAXE_FONCIERE = "taxe_fonciere", "Taxe foncière"
        CFE = "cfe", "Impôts et taxes (CFE…)"
        COPROPRIETE = "copropriete", "Charges de copropriété non récupérées"
        ASSURANCE = "assurance", "Assurance PNO"
        ENTRETIEN = "entretien", "Entretien et réparations"
        GESTION = "gestion", "Frais de gestion, comptable, CGA"
        ENERGIE = "energie", "Électricité, eau, internet (non refacturés)"
        AUTRE = "autre", "Autre charge"
        AMORTISSEMENT = "amortissement", "Amortissements (selon le comptable)"

    lot = models.ForeignKey(Lot, on_delete=models.CASCADE, related_name="charges_lmnp")
    annee = models.PositiveSmallIntegerField("année")
    categorie = models.CharField("catégorie", max_length=20, choices=Categorie.choices)
    libelle = models.CharField("précision", max_length=150, blank=True)
    montant = models.DecimalField("montant (€)", max_digits=10, decimal_places=2)

    class Meta:
        verbose_name = "charge LMNP"
        verbose_name_plural = "charges LMNP"
        ordering = ["lot", "-annee", "categorie"]

    def __str__(self):
        return f"{self.get_categorie_display()} {self.annee} – {self.lot}"


class ReservationLCD(models.Model):
    """Réservation de location courte durée importée depuis Airbnb, Booking ou saisie (réservation directe)."""

    class Plateforme(models.TextChoices):
        AIRBNB = "airbnb", "Airbnb"
        BOOKING = "booking", "Booking"
        DIRECT = "direct", "Direct"

    lot = models.ForeignKey(Lot, on_delete=models.PROTECT, related_name="reservations_lcd")
    plateforme = models.CharField(max_length=10, choices=Plateforme.choices)
    reference = models.CharField("n° de réservation", max_length=40)
    voyageur = models.CharField(max_length=150, blank=True)
    arrivee = models.DateField("arrivée")
    depart = models.DateField("départ")
    montant_brut = models.DecimalField("montant brut (€)", max_digits=10, decimal_places=2, default=0)
    commission = models.DecimalField("commission plateforme (€)", max_digits=10, decimal_places=2, default=0)
    frais_service = models.DecimalField("frais de paiement (€)", max_digits=10, decimal_places=2, default=0)
    taxe_sejour = models.DecimalField("taxe de séjour (€)", max_digits=10, decimal_places=2, default=0)
    date_versement = models.DateField("versée le", null=True, blank=True)
    annulee = models.BooleanField("annulée", default=False)
    ligne_releve = models.ForeignKey("LigneReleve", null=True, blank=True, on_delete=models.SET_NULL, related_name="reservations_lcd",
                                     verbose_name="ligne du relevé",
                                     help_text="Virement de la plateforme (net) rapproché de cette réservation")

    class Meta:
        verbose_name = "réservation courte durée"
        verbose_name_plural = "réservations courte durée"
        ordering = ["-arrivee"]
        constraints = [models.UniqueConstraint(fields=["plateforme", "reference"], name="reservation_lcd_unique")]

    def __str__(self):
        return f"{self.get_plateforme_display()} {self.reference} – {self.voyageur} ({self.arrivee:%d/%m/%Y})"

    @property
    def nuits(self):
        return (self.depart - self.arrivee).days

    @property
    def taxe_retenue(self):
        """Taxe de séjour retenue sur le virement. Airbnb l'encaisse et la reverse lui-même à la commune, en plus du
        montant brut : elle ne passe jamais par le virement (Airbnb verse « brut − frais de service »)."""
        return Decimal(0) if self.plateforme == self.Plateforme.AIRBNB else self.taxe_sejour

    @property
    def net(self):
        """Ce qui revient au propriétaire : brut moins commission, frais et taxe de séjour retenue sur le virement."""
        return self.montant_brut - self.commission - self.frais_service - self.taxe_retenue


class ParametresLCD(models.Model):
    """Frais de gestion d'un logement en courte durée, appliqués à chaque séjour ou au revenu."""

    lot = models.OneToOneField(Lot, on_delete=models.CASCADE, related_name="parametres_lcd")
    menage_par_sejour = models.DecimalField("ménage par séjour (€)", max_digits=8, decimal_places=2, default=0)
    consommables_par_sejour = models.DecimalField("consommables par séjour (€)", max_digits=8, decimal_places=2, default=0)
    commission_gestion = models.DecimalField(
        "commission de conciergerie (% du revenu net)", max_digits=5, decimal_places=2, default=0,
        help_text="Laisser 0 si vous gérez vous-même",
    )
    commission_hors_menage = models.BooleanField(
        "commission calculée après déduction du ménage", default=True,
        help_text="Comme la facture de la conciergerie : (net versé par la plateforme − ménage) × taux.")

    class Meta:
        verbose_name = "paramètres courte durée"
        verbose_name_plural = "paramètres courte durée"

    def __str__(self):
        return f"Paramètres LCD – {self.lot}"


class ChargeLCD(models.Model):
    """Charge mensuelle d'un logement en courte durée (électricité, eau, internet, assurance PNO, copropriété…)."""

    lot = models.ForeignKey(Lot, on_delete=models.CASCADE, related_name="charges_lcd")
    libelle = models.CharField("libellé", max_length=100)
    montant_mensuel = models.DecimalField("montant mensuel (€)", max_digits=8, decimal_places=2,
                                          help_text="Pour une charge annuelle (taxe foncière…), indiquez le montant divisé par 12")
    debut = models.DateField("à partir du", null=True, blank=True)
    fin = models.DateField("jusqu'au", null=True, blank=True)

    class Meta:
        verbose_name = "charge courte durée"
        verbose_name_plural = "charges courte durée"
        ordering = ["lot", "libelle"]

    def __str__(self):
        return f"{self.libelle} – {self.montant_mensuel} €/mois"

    def active_en(self, premier_jour, dernier_jour):
        return (not self.debut or self.debut <= dernier_jour) and (not self.fin or self.fin >= premier_jour)


class ComparatifNue(models.Model):
    """Hypothèses de location nue (revenus fonciers) d'un logement exploité en courte durée, pour les comparer."""

    TRAITEMENTS = [("charge", "À ma charge"), ("recuperable", "Récupérée sur le locataire"), ("partielle", "En partie récupérée"),
                   ("supprimee", "Supprimée en location nue")]
    # charge de la courte durée → ce qu'elle devient en location nue (modifiable logement par logement)
    TRAITEMENTS_PAR_DEFAUT = {"commission": ("supprimee", 0), "menage": ("supprimee", 0), "consommables": ("supprimee", 0), "petit_materiel": ("charge", 0),
                              "electricite": ("supprimee", 0), "fibre": ("supprimee", 0), "eau": ("recuperable", 100),
                              "comptable": ("supprimee", 0), "gestion_loc": ("charge", 0), "honoraires_jur": ("charge", 0), "diagnostics": ("charge", 0), "impots_taxes": ("supprimee", 0), "copro": ("partielle", 50),
                              "pno": ("charge", 0), "taxe_fonciere": ("charge", 0), "entretien": ("charge", 0), "interets_debit": ("charge", 0),
                              "produits_fin": ("charge", 0), "autre": ("charge", 0)}

    lot = models.OneToOneField(Lot, on_delete=models.CASCADE, related_name="comparatif_nue")
    loyer_hc = models.DecimalField("loyer mensuel hors charges (€)", max_digits=10, decimal_places=2, default=0)
    charges = models.DecimalField("provision mensuelle sur charges (€)", max_digits=10, decimal_places=2, default=0,
                                  help_text="Payée par le locataire : sert au calcul de la GLI")
    vacance_mois = models.DecimalField("vacance locative (mois par an)", max_digits=4, decimal_places=1, default=1)
    gli = models.DecimalField("GLI (% des loyers et charges)", max_digits=5, decimal_places=2, default=3,
                              help_text="Assurance loyers impayés ; 0 si vous n'en prenez pas")
    traitements = models.JSONField(default=dict, blank=True, help_text="{rubrique: [traitement, % récupéré]}")
    notes = models.TextField(blank=True)

    class Meta:
        verbose_name = "comparatif location nue"
        verbose_name_plural = "comparatifs location nue"

    def __str__(self):
        return f"Comparatif location nue – {self.lot}"

    def traitement(self, rubrique):
        t = self.traitements.get(rubrique) or self.TRAITEMENTS_PAR_DEFAUT.get(rubrique) or ("charge", 0)
        return t[0], Decimal(str(t[1] or 0))


class LigneComparatif(models.Model):
    """Dépense ajoutée à la main dans le comparatif (ex. frais de relocation, travaux, mobilier à renouveler)."""

    comparatif = models.ForeignKey(ComparatifNue, on_delete=models.CASCADE, related_name="lignes")
    cote = models.CharField("côté", max_length=6, choices=[("nue", "Location nue"), ("courte", "Courte durée"), ("deux", "Les deux")], default="nue")
    libelle = models.CharField("libellé", max_length=100)
    montant_annuel = models.DecimalField("montant par an (€)", max_digits=10, decimal_places=2)
    recuperable = models.BooleanField("récupérable sur le locataire", default=False)

    class Meta:
        verbose_name = "dépense du comparatif"
        verbose_name_plural = "dépenses du comparatif"
        ordering = ["cote", "pk"]

    def __str__(self):
        return f"{self.libelle} ({self.montant_annuel} €/an)"


class CalendrierICS(models.Model):
    """Calendrier exporté par Airbnb, Booking ou un autre site (format .ics) : lien relu chaque jour, ou fichier importé à la main."""

    class Plateforme(models.TextChoices):
        AIRBNB = "airbnb", "Airbnb"
        BOOKING = "booking", "Booking"
        DIRECT = "direct", "Direct"
        AUTRE = "autre", "Autre"

    lot = models.ForeignKey(Lot, on_delete=models.CASCADE, related_name="calendriers_ics")
    nom = models.CharField(max_length=80, help_text="ex. « Airbnb », « Booking », « Abritel »")
    plateforme = models.CharField(max_length=10, choices=Plateforme.choices, default=Plateforme.AIRBNB)
    url = models.URLField("lien du calendrier (.ics)", max_length=1000, blank=True,
                          help_text="Lien « Exporter le calendrier » de la plateforme. Sans lien, importez le fichier .ics à la main.")
    actif = models.BooleanField(default=True)
    derniere_synchro = models.DateTimeField("dernière mise à jour", null=True, blank=True)
    dernier_message = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = "calendrier .ics"
        verbose_name_plural = "calendriers .ics"
        ordering = ["lot", "nom"]

    def __str__(self):
        return f"{self.nom} – {self.lot}"


class EvenementICS(models.Model):
    """Période lue dans un calendrier .ics : réservée, ou bloquée par le propriétaire."""

    calendrier = models.ForeignKey(CalendrierICS, on_delete=models.CASCADE, related_name="evenements")
    uid = models.CharField(max_length=255)
    debut = models.DateField("arrivée")
    fin = models.DateField("départ")
    resume = models.CharField("intitulé", max_length=255, blank=True)
    reference = models.CharField("n° de réservation", max_length=40, blank=True)
    bloque = models.BooleanField("bloqué (pas une réservation)", default=False)

    class Meta:
        verbose_name = "période de calendrier"
        verbose_name_plural = "périodes de calendrier"
        ordering = ["debut"]
        constraints = [models.UniqueConstraint(fields=["calendrier", "uid"], name="evenement_ics_unique")]

    def __str__(self):
        return f"{self.calendrier.nom} {self.debut:%d/%m} → {self.fin:%d/%m/%Y}"

    @property
    def nuits(self):
        return (self.fin - self.debut).days


MENTIONS_FACTURE_SEJOUR = (
    "TVA non applicable, art. 293 B du code général des impôts.\n"
    "Taxe de séjour hors champ de la TVA, perçue pour le compte de la commune{commune}.\n"
    "Pas d'escompte pour paiement anticipé. Clients professionnels : en cas de retard de paiement, pénalités au taux de trois fois "
    "le taux d'intérêt légal et indemnité forfaitaire de 40 € pour frais de recouvrement (art. L441-10 du code de commerce).")


class FactureSejour(models.Model):
    """Facture remise au voyageur après un séjour en courte durée. Tous les champs sont recopiés depuis la réservation et
    le propriétaire à la création, puis restent modifiables librement : la facture garde ce qui a été imprimé."""

    class Plateforme(models.TextChoices):
        AIRBNB = "airbnb", "Airbnb"
        BOOKING = "booking", "Booking.com"
        DIRECT = "direct", "Réservation directe"

    reservation = models.ForeignKey(ReservationLCD, on_delete=models.SET_NULL, null=True, blank=True, related_name="factures",
                                    verbose_name="réservation")
    lot = models.ForeignKey(Lot, on_delete=models.SET_NULL, null=True, blank=True, related_name="factures_sejour", verbose_name="logement")
    numero = models.CharField("n° de facture", max_length=30, unique=True,
                              help_text="Proposé à la suite de la dernière facture de l'année (ex. 2026-005), modifiable")
    date_emission = models.DateField("date d'émission")

    loueur_nom = models.CharField("nom du loueur", max_length=150, blank=True,
                                  help_text="Repris automatiquement du propriétaire du logement (SCI, nom propre…) ; modifiable")
    loueur_activite = models.CharField("activité", max_length=100, blank=True, default="Location meublée de tourisme")
    loueur_adresse = models.TextField("adresse du loueur", blank=True)
    loueur_siren = models.CharField("SIREN / SIRET", max_length=20, blank=True)
    loueur_email = models.CharField("adresse électronique", max_length=150, blank=True)

    client_nom = models.CharField("facturé à", max_length=150, help_text="Voyageur, ou société si le séjour est professionnel")
    client_adresse = models.TextField("adresse du client", blank=True)
    client_siren = models.CharField("SIREN du client", max_length=20, blank=True, help_text="À indiquer si le client est un professionnel")

    logement = models.CharField("logement", max_length=150, blank=True, help_text="ex. « Appartement 2 pièces meublé »")
    logement_adresse = models.CharField("adresse du logement", max_length=255, blank=True)
    arrivee = models.DateField("arrivée", null=True, blank=True)
    depart = models.DateField("départ", null=True, blank=True)
    voyageurs = models.PositiveSmallIntegerField("nombre de voyageurs", default=1)
    plateforme = models.CharField(max_length=10, choices=Plateforme.choices, default=Plateforme.DIRECT,
                                  help_text="Le logo d'Airbnb ou de Booking.com apparaît sur la facture")
    reference = models.CharField("n° de réservation", max_length=40, blank=True)

    reglement = models.TextField("règlement", blank=True,
                                 help_text="ex. « Facture acquittée : réglée le 05/10/2026 par l'intermédiaire d'Airbnb. »")
    reglement_virement = models.CharField("si règlement par virement", max_length=255, blank=True,
                                          help_text="ex. « IBAN FR76 … · BIC … · à régler avant le … » ; laissez vide si la facture est déjà réglée")
    mentions = models.TextField("mentions légales", blank=True)

    class Meta:
        verbose_name = "facture de séjour"
        verbose_name_plural = "factures de séjour"
        ordering = ["-date_emission", "-numero"]

    def __str__(self):
        return f"Facture {self.numero} – {self.client_nom}"

    @property
    def nuits(self):
        return (self.depart - self.arrivee).days if self.arrivee and self.depart else None

    @property
    def total(self):
        return sum((l.montant for l in self.lignes.all()), Decimal("0"))

    @classmethod
    def numero_suivant(cls, annee):
        """Numéro suivant pour l'année : 2026-001, 2026-002… (le plus grand numéro « AAAA-NNN » existant + 1)."""
        rangs = [int(n.split("-", 1)[1]) for n in cls.objects.filter(numero__startswith=f"{annee}-").values_list("numero", flat=True)
                 if n.split("-", 1)[1].isdigit()]
        return f"{annee}-{max(rangs, default=0) + 1:03d}"


class LigneFactureSejour(models.Model):
    facture = models.ForeignKey(FactureSejour, on_delete=models.CASCADE, related_name="lignes")
    ordre = models.PositiveSmallIntegerField(default=0)
    designation = models.CharField("désignation", max_length=150)
    detail = models.CharField("précision", max_length=255, blank=True, help_text="Petite ligne sous la désignation")
    quantite = models.DecimalField("quantité", max_digits=8, decimal_places=2, default=1)
    unite = models.CharField("unité", max_length=20, blank=True, help_text="ex. « nuits »")
    prix_unitaire = models.DecimalField("prix unitaire (€)", max_digits=10, decimal_places=2, default=0)

    class Meta:
        verbose_name = "ligne"
        ordering = ["ordre", "pk"]

    def __str__(self):
        return self.designation

    @property
    def montant(self):
        return (self.quantite * self.prix_unitaire).quantize(Decimal("0.01"))

    @property
    def quantite_affichee(self):
        q = self.quantite.normalize()
        texte = f"{q:f}".replace(".", ",")
        return f"{texte} {self.unite}".strip()
