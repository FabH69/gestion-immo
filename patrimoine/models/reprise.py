"""Reprise des données d'un ancien logiciel ou d'un expert-comptable : import d'un FEC (fichier des écritures comptables,
article A47 A-1 du livre des procédures fiscales). Le traitement est dans patrimoine/fec.py."""
from django.db import models

from .communs import stockage_prive


def _chemin_fec(instance, nom):
    import secrets

    return f"fec/{secrets.token_hex(6)}-{nom}"


class ImportFEC(models.Model):
    """Un FEC déposé pour un dossier comptable : correspondance des comptes, simulation, puis enregistrement.
    Ce qui a été créé garde un lien vers l'import, pour pouvoir l'annuler."""

    class Etat(models.TextChoices):
        BROUILLON = "brouillon", "En préparation"
        IMPORTE = "importe", "Importé"
        ANNULE = "annule", "Annulé"

    dossier = models.CharField(max_length=30, help_text="Code du dossier comptable : 2031, 2072-<id>, societe-<id>")
    fichier = models.FileField(upload_to=_chemin_fec, storage=stockage_prive)
    nom_fichier = models.CharField("fichier", max_length=200)
    empreinte = models.CharField(max_length=64, db_index=True)
    siren = models.CharField("SIREN", max_length=9, blank=True)
    debut = models.DateField("première écriture", null=True, blank=True)
    fin = models.DateField("dernière écriture", null=True, blank=True)
    date_cloture = models.DateField("clôture de l'exercice", null=True, blank=True)
    nb_lignes = models.PositiveIntegerField(default=0)
    etat = models.CharField(max_length=10, choices=Etat.choices, default=Etat.BROUILLON)
    correspondances = models.JSONField(default=dict, blank=True,
                                       help_text="{compte: {cible, bien}} pour les charges et les recettes")
    reglages_immos = models.JSONField(default=dict, blank=True, help_text="{compte: réglages de la fiche à créer}")
    options = models.JSONField(default=dict, blank=True)
    resume = models.JSONField(default=dict, blank=True, help_text="Ce qui a été créé à l'enregistrement")
    cree_le = models.DateTimeField(auto_now_add=True)
    importe_le = models.DateTimeField(null=True, blank=True)
    annule_le = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "import FEC"
        verbose_name_plural = "imports FEC"
        ordering = ["-cree_le"]

    def __str__(self):
        return f"FEC {self.nom_fichier} ({self.get_etat_display().lower()})"


class SoldeFEC(models.Model):
    """Solde d'un compte de bilan (classes 1 à 5) à la fin de l'exercice importé : capital, emprunts, comptes courants
    d'associés, fournisseurs, banque. L'appli ne tient pas de bilan : ces soldes sont gardés pour mémoire et contrôlés."""

    import_fec = models.ForeignKey(ImportFEC, on_delete=models.CASCADE, related_name="soldes")
    compte = models.CharField(max_length=20)
    libelle = models.CharField("libellé", max_length=200, blank=True)
    debit = models.DecimalField("total débit (€)", max_digits=14, decimal_places=2, default=0)
    credit = models.DecimalField("total crédit (€)", max_digits=14, decimal_places=2, default=0)

    class Meta:
        verbose_name = "solde repris du FEC"
        verbose_name_plural = "soldes repris du FEC"
        ordering = ["import_fec", "compte"]

    def __str__(self):
        return f"{self.compte} {self.libelle} : {self.solde} €"

    @property
    def solde(self):
        return self.debit - self.credit


class LigneBilanOuverture(models.Model):
    """Reprise de l'historique sans FEC, ou complément d'un FEC : une ligne du bilan au 31/12 de l'année précédant la
    première année tenue dans l'appli (dossiers qui ont un bilan : LMNP, sociétés). Les immobilisations et leurs
    amortissements viennent du registre (reprise de l'existant ou FEC) ; la banque de chaque compte devient son solde
    au 1/1 dans le contrôle du solde."""

    class Rubrique(models.TextChoices):
        TRESORERIE = "tresorerie", "Banque (disponibilités)"
        CREANCES = "creances", "Loyers et créances à recevoir"
        AUTRE_ACTIF = "autre_actif", "Autres éléments d'actif (charges d'avance, TVA à récupérer…)"
        CAPITAUX = "capitaux", "Capital, réserves, report à nouveau"
        ASSOCIES = "associes", "Comptes courants d'associés ou de l'exploitant"
        EMPRUNTS = "emprunts", "Emprunts (capital restant dû)"
        DEPOTS = "depots", "Dépôts de garantie reçus"
        DETTES = "dettes", "Fournisseurs et autres dettes"

    ACTIF = (Rubrique.TRESORERIE, Rubrique.CREANCES, Rubrique.AUTRE_ACTIF)

    dossier = models.CharField(max_length=30, help_text="Code du dossier comptable : 2031 ou societe-<id>")
    annee = models.PositiveSmallIntegerField("première année tenue dans l'appli",
                                             help_text="Le bilan d'ouverture est celui du 31/12 de l'année d'avant")
    rubrique = models.CharField(max_length=12, choices=Rubrique.choices)
    libelle = models.CharField("libellé", max_length=200, blank=True)
    montant = models.DecimalField("montant (€)", max_digits=14, decimal_places=2)
    compte_bancaire = models.ForeignKey("CompteBancaire", on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name="lignes_bilan_ouverture", verbose_name="compte bancaire")
    compte_fec = models.CharField("compte du FEC", max_length=20, blank=True)
    bien = models.ForeignKey("Bien", on_delete=models.SET_NULL, null=True, blank=True, related_name="lignes_bilan_ouverture",
                             help_text="Bien financé par cet emprunt (ou concerné par ce dépôt) : ventilation du bilan par bien")
    import_fec = models.ForeignKey(ImportFEC, on_delete=models.CASCADE, null=True, blank=True, related_name="lignes_bilan",
                                   verbose_name="repris du FEC")

    class Meta:
        verbose_name = "ligne du bilan d'ouverture"
        verbose_name_plural = "bilan d'ouverture (reprise)"
        ordering = ["dossier", "annee", "rubrique", "pk"]

    def __str__(self):
        return f"{self.get_rubrique_display()} {self.libelle} : {self.montant} €"

    @property
    def actif(self):
        return self.rubrique in self.ACTIF


class ClotureExercice(models.Model):
    """Clôture d'un exercice d'un dossier qui a un bilan (LMNP 2031, sociétés) : affectation du résultat (passée dans
    les comptes au 1er janvier suivant) et, pour une société, l'assemblée annuelle qui approuve les comptes.

    LMNP (entreprise individuelle) : tout le résultat va au compte de l'exploitant, sans assemblée. Société : réserve
    légale, autres réserves, report à nouveau et distribution décidés par l'assemblée ; « poursuite » note la décision
    de continuer l'activité quand les capitaux propres sont devenus inférieurs à la moitié du capital (art. L. 223-42)."""

    dossier = models.CharField(max_length=30, help_text="Code du dossier comptable : 2031 ou societe-<id>")
    annee = models.PositiveSmallIntegerField("exercice", help_text="Année dont on affecte le résultat")
    resultat = models.DecimalField("résultat affecté (€)", max_digits=14, decimal_places=2, default=0)
    reserve_legale = models.DecimalField("réserve légale (€)", max_digits=14, decimal_places=2, default=0)
    reserves = models.DecimalField("autres réserves (€)", max_digits=14, decimal_places=2, default=0)
    report_a_nouveau = models.DecimalField("report à nouveau (€)", max_digits=14, decimal_places=2, default=0)
    distribution = models.DecimalField("distribution aux associés (€)", max_digits=14, decimal_places=2, default=0)
    exploitant = models.DecimalField("compte de l'exploitant (€)", max_digits=14, decimal_places=2, default=0)
    validee_le = models.DateTimeField("affectation validée le", null=True, blank=True)
    # assemblée annuelle (sociétés)
    date_ag = models.DateField("date de l'assemblée", null=True, blank=True)
    heure_ag = models.CharField("heure", max_length=10, blank=True)
    lieu_ag = models.CharField("lieu", max_length=200, blank=True)
    president = models.CharField("président de séance", max_length=120, blank=True)
    quitus = models.BooleanField("quitus au gérant", default=True)
    conventions = models.TextField("conventions réglementées (L. 223-19)", blank=True,
                                   help_text="Vide : aucune convention entre la société et un gérant ou un associé")
    faits_marquants = models.TextField("faits marquants et perspectives (rapport de gestion)", blank=True)
    poursuite = models.BooleanField("poursuite de l'activité décidée (capitaux propres < moitié du capital)", null=True, blank=True)
    date_poursuite = models.DateField("date de la décision de poursuite", null=True, blank=True)
    depot_greffe_le = models.DateField("comptes déposés au greffe le", null=True, blank=True)
    efi_declaree_le = models.DateField("liasse 2031 déclarée en EFI le", null=True, blank=True)

    class Meta:
        verbose_name = "clôture d'exercice"
        verbose_name_plural = "clôtures d'exercice"
        constraints = [models.UniqueConstraint(fields=["dossier", "annee"], name="cloture_unique_par_dossier")]

    def __str__(self):
        return f"Clôture {self.dossier} {self.annee}"


def _chemin_plaquette(instance, nom):
    import secrets

    return f"plaquettes/{secrets.token_hex(6)}-{nom}"


class EditionPlaquette(models.Model):
    """Une plaquette des comptes éditée en PDF : gardée telle quelle (la banque reçoit le document validé)."""

    dossier = models.CharField(max_length=30)
    annee = models.PositiveSmallIntegerField()
    fichier = models.FileField(upload_to=_chemin_plaquette, storage=stockage_prive)
    cree_le = models.DateTimeField(auto_now_add=True)
    parties = models.CharField(max_length=300, blank=True)

    class Meta:
        verbose_name = "plaquette éditée"
        verbose_name_plural = "plaquettes éditées"
        ordering = ["-cree_le"]


class AjustementComptable(models.Model):
    """Écriture d'ajustement d'un poste du compte de résultat, pour caler une année sur les comptes du comptable quand des
    pièces manquent dans l'appli (ex. année déjà déclarée par l'expert-comptable). Visible dans la plaquette."""

    class Poste(models.TextChoices):
        CA = "ca", "Chiffre d'affaires"
        AUTRES_PRODUITS = "autres_produits", "Autres produits"
        ACHATS = "achats", "Achats"
        EXTERNES = "externes", "Services extérieurs"
        IMPOTS = "impots", "Impôts et taxes"
        FINANCIERES = "financieres", "Intérêts des emprunts"
        PRODUITS_FINANCIERS = "produits_financiers", "Produits financiers"

    dossier = models.CharField(max_length=30, help_text="Code du dossier comptable : 2031 ou societe-<id>")
    annee = models.PositiveSmallIntegerField("année")
    poste = models.CharField(max_length=20, choices=Poste.choices)
    montant = models.DecimalField("montant (€)", max_digits=14, decimal_places=2, help_text="Positif : le poste augmente")
    libelle = models.CharField("libellé", max_length=200)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "ajustement selon le comptable"
        verbose_name_plural = "ajustements selon le comptable"
        ordering = ["dossier", "annee", "poste"]

    def __str__(self):
        return f"{self.dossier} {self.annee} – {self.get_poste_display()} {self.montant} €"
