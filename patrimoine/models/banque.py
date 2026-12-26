"""Comptes bancaires, relevés importés et rapprochement des lignes du relevé.

Deux façons de suivre l'argent, compte par compte :
- « saisie » : on encaisse les loyers à la main (page « Encaisser le mois ») et on marque les factures payées à la main ;
- « relevé » : on importe le relevé de la banque (OFX, CSV, CAMT.053 ou PDF) ; chaque ligne est rapprochée d'un loyer,
  d'une facture, d'une échéance de prêt, d'une dépense, d'un mouvement de trésorerie (apport ou remboursement de
  l'associé), ou ignorée. Le moteur des loyers reste le même : une ligne de loyer crée un « paiement reçu »."""
import hashlib
import re
import unicodedata
from functools import cached_property

from django.db import models

from .biens import AgenceGestion, Associe, Bien, Proprietaire
from .finances import PieceComptable, Pret
from .location import Bail
from .loyers import MouvementDepot, Versement


def normaliser(texte):
    """Majuscules sans accents ni ponctuation, espaces simples : pour comparer libellés et noms."""
    t = unicodedata.normalize("NFKD", texte or "").encode("ascii", "ignore").decode().upper()
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", t).split())


class CompteBancaire(models.Model):
    class Mode(models.TextChoices):
        SAISIE = "saisie", "Saisie : j'encaisse les loyers à la main"
        RELEVE = "releve", "Relevé de banque : j'importe le relevé et je valide les propositions"

    proprietaire = models.ForeignKey(Proprietaire, on_delete=models.PROTECT, related_name="comptes_bancaires", verbose_name="titulaire",
                                     help_text="Propriétaire (nom propre, SCI, SARL…) à qui appartient le compte : ses loyers, "
                                               "ses factures et ses prêts sont cherchés sur ce compte.")
    nom = models.CharField("nom du compte", max_length=100, help_text="Comme vous l'appelez, ex. « Compte courant SCI Lilas »")
    banque = models.CharField(max_length=100, blank=True)
    iban = models.CharField("IBAN", max_length=40, blank=True,
                            help_text="Sert à reconnaître le bon compte dans un relevé PDF qui en contient plusieurs, et les "
                                      "virements entre vos propres comptes.")
    mode = models.CharField(
        "façon de suivre ce compte", max_length=10, choices=Mode.choices, default=Mode.SAISIE,
        help_text="Saisie : vous cochez « Reçu » sur la page Encaisser le mois, rien à importer. "
                  "Relevé de banque : vous importez le relevé téléchargé sur le site de la banque (OFX, CSV, CAMT ou PDF) ; "
                  "l'appli propose loyers, factures, prêts et frais, vous validez. On peut changer à tout moment : "
                  "un paiement déjà saisi est retrouvé dans le relevé, sans doublon.")
    associes = models.ManyToManyField(
        Associe, blank=True, related_name="comptes_bancaires", verbose_name="associés du compte",
        help_text="Les associés se créent sur la fiche du propriétaire. Un virement de ou vers ces noms est proposé comme "
                  "apport ou remboursement en compte courant d'associé (jamais une recette ni une charge). "
                  "Rien de coché : tous les associés du titulaire.")
    biens = models.ManyToManyField(
        Bien, blank=True, related_name="comptes_bancaires", verbose_name="biens gérés sur ce compte",
        help_text="Cochez les biens dont les loyers, factures et prêts passent par ce compte : le relevé ne propose que "
                  "ceux-là. Rien de coché : tous les biens du titulaire. Un même propriétaire peut avoir plusieurs comptes, "
                  "chacun pour un ou plusieurs biens.")
    validation_auto = models.BooleanField(
        "valider les lignes sûres toutes seules", default=False,
        help_text="Après chaque synchro avec la banque, les lignes que l'appli reconnaît à coup sûr (loyer exact, échéance de "
                  "prêt, règle apprise…) sont validées sans attendre. Elles restent listées dans « À traiter » (validées "
                  "toutes seules) et chacune s'annule en un clic.")
    placement = models.BooleanField(
        "compte de trésorerie (épargne, placement)", default=False,
        help_text="Compte où vous mettez la trésorerie en trop (livret, compte à terme, compte titres…) : aucun loyer, "
                  "aucune facture ni aucun prêt n'y passe. Ses mouvements viennent des virements depuis ou vers vos autres "
                  "comptes (la ligne en face est créée toute seule quand vous rapprochez le virement sur l'autre compte) et "
                  "de ce que vous ajoutez à la main (intérêts…). Il compte dans la trésorerie et le bilan (disponibilités).")
    solde_initial = models.DecimalField(
        "solde de départ", max_digits=12, decimal_places=2, null=True, blank=True,
        help_text="Solde du compte au soir de la date ci-dessous (lu sur le relevé ou le site de la banque) : l'appli "
                  "suit ensuite ses mouvements. Indispensable pour un compte qui ne se synchronise pas.")
    date_solde_initial = models.DateField("solde de départ au", null=True, blank=True,
                                          help_text="Les lignes de ce jour et d'avant sont dans le solde de départ.")
    suivi_depuis = models.PositiveSmallIntegerField(
        "suivi à partir de l'année", null=True, blank=True,
        help_text="Première année suivie dans l'appli, ex. 2025 : les années d'avant ne ressortent plus dans les rappels "
                  "(soldes au 31/12 à vérifier, sorties sans justificatif) et le solde au 1/1 de cette année ne reprend pas "
                  "le 31/12 de l'année d'avant : il se saisit sur la page de contrôle du solde. Vide : toutes les années.")
    actif = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        verbose_name = "compte bancaire"
        verbose_name_plural = "comptes bancaires"
        ordering = ["proprietaire__nom", "nom"]

    def __str__(self):
        return f"{self.nom} ({self.proprietaire})"

    def annee_suivie(self, annee):
        """Faux pour une année d'avant « suivi à partir de l'année »."""
        return not self.suivi_depuis or annee >= self.suivi_depuis

    @property
    def chiffres_iban(self):
        return re.sub(r"\D", "", self.iban or "")

    def clean(self):
        from django.core.exceptions import ValidationError

        if (self.solde_initial is None) != (self.date_solde_initial is None):
            raise ValidationError({"date_solde_initial" if self.date_solde_initial is None else "solde_initial":
                                   "Indiquez le solde de départ et sa date (ou aucun des deux)."})

    def biens_geres(self):
        """Biens dont le relevé de ce compte est rapproché : ceux cochés, sinon tous ceux du titulaire (aucun pour un
        compte de trésorerie)."""
        if self.placement:
            return Bien.objects.none()
        coches = self.biens.filter(proprietaire_id=self.proprietaire_id) if self.pk else Bien.objects.none()
        return coches if coches.exists() else self.proprietaire.biens.all()

    @property
    def tous_les_biens(self):
        if self.placement:
            return False
        return not (self.pk and self.biens.filter(proprietaire_id=self.proprietaire_id).exists())

    def associes_geres(self):
        """Associés suivis sur ce compte : ceux cochés, sinon tous ceux du titulaire."""
        coches = self.associes.filter(proprietaire_id=self.proprietaire_id) if self.pk else Associe.objects.none()
        return coches if coches.exists() else self.proprietaire.associes.all()

    @cached_property
    def noms_associes(self):
        return [a.nom for a in self.associes_geres()]

    @property
    def liste_associes(self):
        return [normaliser(n) for n in self.noms_associes if normaliser(n)]

    # --- règle fiscale -------------------------------------------------------------------------------------------
    TRESORERIE_2044, TRESORERIE_2072, ENGAGEMENT_IS, ENGAGEMENT_BIC = "tresorerie_2044", "tresorerie_2072", "engagement_is", "engagement_bic"
    LOGIQUES = {
        TRESORERIE_2044: ("Trésorerie (2044)", "Un loyer ou une facture compte l'année où l'argent arrive ou part : la date de la "
                                               "ligne du relevé est la date retenue pour la déclaration."),
        TRESORERIE_2072: ("Trésorerie (2072)", "SCI à l'IR : un loyer ou une facture compte l'année où l'argent arrive ou part ; "
                                               "la date de la ligne du relevé est la date retenue pour la 2072."),
        ENGAGEMENT_IS: ("Engagement (IS)", "Société à l'IS : un loyer compte pour le mois qu'il couvre, une facture à sa date, même "
                                           "pas encore payés. Le relevé les solde ; au 31/12 restent des loyers à recevoir et des "
                                           "factures à payer (créances et dettes du bilan)."),
        ENGAGEMENT_BIC: ("Engagement (BIC, 2031)", "SARL de famille à l'IR ou LMNP au réel : comme à l'IS, loyers au mois couvert et "
                                                   "factures à leur date ; le résultat est imposé chez les associés ou l'exploitant."),
    }

    @property
    def logique_fiscale(self):
        p = self.proprietaire
        if p.type == Proprietaire.Type.SCI_IS:
            return self.ENGAGEMENT_IS
        if p.type == Proprietaire.Type.SCI_IR:
            return self.TRESORERIE_2072
        regimes = set(p.biens.values_list("regime_fiscal", flat=True))
        if Bien.RegimeFiscal.SOCIETE_IS in regimes:
            return self.ENGAGEMENT_IS
        if p.type == Proprietaire.Type.SARL_FAMILLE or regimes & {Bien.RegimeFiscal.SOCIETE_IR, Bien.RegimeFiscal.LMNP, Bien.RegimeFiscal.LMP}:
            return self.ENGAGEMENT_BIC
        return self.TRESORERIE_2044

    @property
    def logique_libelle(self):
        return self.LOGIQUES[self.logique_fiscale][0]

    @property
    def logique_explication(self):
        return self.LOGIQUES[self.logique_fiscale][1]

    @property
    def engagement(self):
        return self.logique_fiscale in (self.ENGAGEMENT_IS, self.ENGAGEMENT_BIC)


class ImportReleve(models.Model):
    compte = models.ForeignKey(CompteBancaire, on_delete=models.CASCADE, related_name="imports")
    fichier = models.CharField("fichier", max_length=255)
    format = models.CharField(max_length=10)
    importe_le = models.DateTimeField(auto_now_add=True)
    date_debut = models.DateField(null=True, blank=True)
    date_fin = models.DateField(null=True, blank=True)
    solde_debut = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    solde_fin = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    nb_lignes = models.PositiveIntegerField(default=0)
    nb_nouvelles = models.PositiveIntegerField(default=0)
    controle = models.CharField("contrôle des soldes", max_length=255, blank=True)

    class Meta:
        verbose_name = "relevé importé"
        verbose_name_plural = "relevés importés"
        ordering = ["-importe_le"]

    def __str__(self):
        return f"{self.fichier} ({self.importe_le:%d/%m/%Y})"


class LigneReleve(models.Model):
    class Statut(models.TextChoices):
        A_TRAITER = "a_traiter", "À traiter"
        RAPPROCHEE = "rapprochee", "Rapprochée"
        IGNOREE = "ignoree", "Ignorée"

    class Nature(models.TextChoices):
        LOYER = "loyer", "Loyer"
        FACTURE = "facture", "Facture"
        PRET = "pret", "Échéance de prêt"
        DEBLOCAGE = "deblocage", "Déblocage de prêt"
        REJET = "rejet", "Rejet du paiement d'une facture"
        DEPENSE = "depense", "Dépense créée"
        AVOIR = "avoir", "Avoir fournisseur (remboursement)"
        TRESORERIE = "tresorerie", "Compte courant d'associé (apport ou remboursement)"
        AGENCE = "agence", "Acompte ou solde de l'agence"
        VENTE = "vente", "Vente d'un bien (notaire)"
        DEPOT = "depot", "Dépôt de garantie"
        LCD = "lcd", "Versement de plateforme (courte durée)"
        CONCIERGERIE = "conciergerie", "Reversement de la conciergerie"
        VIREMENT = "virement", "Mouvement interne de trésorerie"
        ACOMPTE_IMMO = "acompte_immo", "Acompte sur immobilisation"
        TVA = "tva", "Paiement ou remboursement de TVA"
        IGNORE = "ignore", "Ignorée"

    compte = models.ForeignKey(CompteBancaire, on_delete=models.CASCADE, related_name="lignes")
    releve = models.ForeignKey(ImportReleve, on_delete=models.SET_NULL, null=True, blank=True, related_name="lignes")
    date = models.DateField()
    libelle = models.CharField("libellé", max_length=255)
    detail = models.TextField("détail", blank=True)
    montant = models.DecimalField(max_digits=12, decimal_places=2, help_text="Positif : argent reçu ; négatif : argent sorti")
    empreinte = models.CharField(max_length=64, editable=False)
    statut = models.CharField(max_length=12, choices=Statut.choices, default=Statut.A_TRAITER)
    nature = models.CharField(max_length=12, choices=Nature.choices, blank=True)
    versement = models.ForeignKey(Versement, on_delete=models.SET_NULL, null=True, blank=True, related_name="lignes_releve",
                                  verbose_name="paiement reçu")
    piece = models.ForeignKey(PieceComptable, on_delete=models.SET_NULL, null=True, blank=True, related_name="lignes_releve",
                              verbose_name="facture")
    pret = models.ForeignKey(Pret, on_delete=models.SET_NULL, null=True, blank=True, related_name="lignes_releve", verbose_name="prêt")
    echeance_pret = models.DateField("échéance payée", null=True, blank=True,
                                     help_text="Échéance de prêt : date de l'échéance du tableau que la ligne paie (un prélèvement "
                                               "partiel et son complément ont la même)")
    bien = models.ForeignKey(Bien, on_delete=models.SET_NULL, null=True, blank=True, related_name="lignes_releve",
                             help_text="Virement du notaire : bien vendu")
    associe = models.CharField("associé", max_length=120, blank=True, help_text="Mouvement de trésorerie : qui a apporté ou repris l'argent")
    parts_associes = models.JSONField("répartition entre associés", default=list, blank=True,
                                      help_text="Apport ou remboursement réparti entre plusieurs associés : [{associe, montant}] "
                                                "(montants signés comme la ligne) ; vide = tout pour « associé »")
    agence = models.ForeignKey(AgenceGestion, on_delete=models.SET_NULL, null=True, blank=True, related_name="lignes_releve",
                               verbose_name="agence", help_text="Virement d'une agence de gestion : acompte mensuel ou solde du récap "
                                                                "annuel (trésorerie, pas un loyer)")
    mouvement_depot = models.ForeignKey(MouvementDepot, on_delete=models.SET_NULL, null=True, blank=True, related_name="lignes_releve",
                                        verbose_name="dépôt de garantie",
                                        help_text="Dépôt encaissé ou rendu au locataire : hors loyers et hors charges")
    compte_lie = models.ForeignKey(CompteBancaire, on_delete=models.SET_NULL, null=True, blank=True, related_name="virements_lies",
                                   verbose_name="autre compte de trésorerie",
                                   help_text="Virement entre deux comptes du même titulaire : ni recette, ni charge, ni associé")
    contrepartie = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                                     help_text="Virement entre comptes : la ligne en face, sur l'autre compte (créée toute seule "
                                               "si ce compte n'a pas de relevé)")
    miroir = models.BooleanField("ligne en face créée par l'appli", default=False, editable=False,
                                 help_text="Créée sur ce compte en rapprochant un virement sur l'autre compte : elle part si on "
                                           "dérapproche ce virement, et prend la place de la vraie ligne si un relevé l'apporte")
    manuelle = models.BooleanField("ajoutée à la main", default=False, editable=False)
    cree = models.BooleanField("créé par le rapprochement", default=False, editable=False,
                               help_text="Le paiement ou la dépense a été créé en validant cette ligne : dérapprocher le supprime")
    date_paiement_avant = models.DateField(null=True, blank=True, editable=False,
                                           help_text="Date de paiement de la facture avant le rapprochement, remise si on dérapproche")
    note = models.CharField(max_length=255, blank=True)
    validee_auto = models.DateTimeField("validée toute seule le", null=True, blank=True, editable=False,
                                        help_text="Ligne sûre validée par l'appli après la synchro (option du compte)")

    class Meta:
        verbose_name = "ligne de relevé"
        verbose_name_plural = "lignes de relevé"
        ordering = ["-date", "-pk"]
        constraints = [models.UniqueConstraint(fields=["compte", "empreinte"], name="ligne_releve_unique")]

    def __str__(self):
        return f"{self.date:%d/%m/%Y} {self.libelle} {self.montant}"

    @staticmethod
    def calculer_empreinte(compte_id, date, montant, libelle, rang=0):
        """Même date, montant et libellé (et rang parmi les lignes identiques du fichier) : même ligne, pas de doublon."""
        cle = f"{compte_id}|{date.isoformat()}|{montant:.2f}|{normaliser(libelle)}|{rang}"
        return hashlib.sha256(cle.encode()).hexdigest()

    @property
    def texte(self):
        return normaliser(f"{self.libelle} {self.detail}")

    @property
    def credit(self):
        return self.montant > 0

    @property
    def sens_tresorerie(self):
        return "Apport" if self.montant > 0 else "Remboursement"


class RegleRapprochement(models.Model):
    """Règle apprise quand on corrige ou choisit une proposition : « si le libellé contient … alors … »."""

    class Action(models.TextChoices):
        LOYER = "loyer", "Loyer de ce bail"
        TRESORERIE = "tresorerie", "Mouvement de trésorerie (associé)"
        DEPENSE = "depense", "Dépense de ce bien"
        PRET = "pret", "Échéance de ce prêt"
        DEPOT = "depot", "Dépôt de garantie de ce bail"
        VIREMENT = "virement", "Virement depuis ou vers cet autre compte de trésorerie"
        IGNORER = "ignorer", "Ignorer"

    compte = models.ForeignKey(CompteBancaire, on_delete=models.CASCADE, related_name="regles")
    motif = models.CharField("si le libellé contient", max_length=100)
    action = models.CharField("alors", max_length=12, choices=Action.choices)
    bail = models.ForeignKey(Bail, on_delete=models.CASCADE, null=True, blank=True)
    bien = models.ForeignKey(Bien, on_delete=models.CASCADE, null=True, blank=True)
    pret = models.ForeignKey(Pret, on_delete=models.CASCADE, null=True, blank=True, verbose_name="prêt")
    rubrique = models.CharField("rubrique ou ligne", max_length=15, blank=True)
    associe = models.CharField("associé", max_length=120, blank=True)
    compte_lie = models.ForeignKey(CompteBancaire, on_delete=models.CASCADE, null=True, blank=True, related_name="+",
                                   verbose_name="autre compte")
    fournisseur = models.CharField(max_length=150, blank=True)
    montant = models.DecimalField(
        "et le montant est", max_digits=12, decimal_places=2, null=True, blank=True,
        help_text="Facultatif, avec le signe : -18,40 pour un prélèvement, 650 pour un virement reçu. Sert quand un même "
                  "libellé concerne plusieurs biens (un montant par bien).")
    annee = models.PositiveSmallIntegerField(
        "seulement en", null=True, blank=True,
        help_text="Facultatif : la règle ne vaut que pour les lignes de cette année (ex. 2025).")

    class Meta:
        verbose_name = "règle de rapprochement"
        verbose_name_plural = "règles de rapprochement"
        ordering = ["compte", "motif"]

    def __str__(self):
        categorie = self.libelle_rubrique
        conditions = "".join([f" et {self.montant:.2f} €".replace(".", ",") if self.montant is not None else "",
                              f" en {self.annee}" if self.annee else ""])
        return f"« {self.motif} »{conditions} → {self.get_action_display()}" + (f" · {categorie}" if categorie else "")

    @property
    def precision(self):
        """Une règle avec montant ou année passe avant la règle générale du même libellé."""
        return (self.montant is not None) + bool(self.annee)

    @property
    def libelle_rubrique(self):
        """Catégorie de la dépense choisie sur la règle, telle qu'affichée dans la liste « Catégorie » du relevé."""
        if self.action != self.Action.DEPENSE or not self.rubrique:
            return ""
        from ..rapprochement import libelle_categorie

        return libelle_categorie(self.bien, self.rubrique)

    def correspond(self, ligne):
        motif = normaliser(self.motif)
        if not motif or motif not in ligne.texte:
            return False
        if self.montant is not None and ligne.montant != self.montant:
            return False
        return not self.annee or ligne.date.year == self.annee


class ExerciceBancaire(models.Model):
    """Une année d'un compte bancaire : soldes saisis à la main (quand aucun relevé importé ne les donne) et verrou de
    la saisie. Le solde au 1/1 de l'année N est le solde au 31/12 de N-1 ; il ne se saisit que pour la première année
    suivie. Verrouillé : plus d'import, de rapprochement ni de modification des mouvements de l'année sur ce compte,
    jusqu'au déverrouillage (gardé dans l'historique : verrouillé le / déverrouillé le)."""

    compte = models.ForeignKey(CompteBancaire, on_delete=models.CASCADE, related_name="exercices")
    annee = models.PositiveSmallIntegerField("année")
    solde_initial = models.DecimalField(
        "solde au 1er janvier (saisi)", max_digits=12, decimal_places=2, null=True, blank=True,
        help_text="Seulement pour la première année suivie dans l'appli : ensuite, c'est le solde au 31/12 de l'année d'avant.")
    solde_final = models.DecimalField(
        "solde au 31 décembre (relevé de la banque)", max_digits=12, decimal_places=2, null=True, blank=True,
        help_text="Recopié du relevé de décembre ; vide : celui du dernier relevé importé de l'année.")
    verrouille = models.BooleanField("saisie verrouillée", default=False)
    verrouille_le = models.DateTimeField("verrouillée le", null=True, blank=True)
    deverrouille_le = models.DateTimeField("déverrouillée le", null=True, blank=True)

    class Meta:
        verbose_name = "année d'un compte bancaire"
        verbose_name_plural = "années des comptes bancaires"
        ordering = ["compte", "-annee"]
        constraints = [models.UniqueConstraint(fields=["compte", "annee"], name="exercice_bancaire_unique")]

    def __str__(self):
        return f"{self.compte.nom} {self.annee}{' (verrouillée)' if self.verrouille else ''}"

    @property
    def motif(self):
        return f"Saisie {self.annee} du compte {self.compte.nom} verrouillée"

    comment_debloquer = "cliquez sur « Déverrouiller » sur la page Contrôle du solde de ce compte (Ma comptabilité › ⚙️ Paramètres)"

    @classmethod
    def annees_verrouillees(cls, compte_id):
        return set(cls.objects.filter(compte_id=compte_id, verrouille=True).values_list("annee", flat=True))

    @classmethod
    def est_verrouillee(cls, compte_id, annee):
        return cls.objects.filter(compte_id=compte_id, annee=annee, verrouille=True).exists()


class MouvementHorsGestion(models.Model):
    """Mouvement passé sur le compte sans être une saisie de gestion (ni loyer, ni facture, ni échéance, ni dépôt) :
    virement à un associé ou apport, virement vers un autre compte, frais bancaires ou impôt sans facture… Saisi à la main
    sur la page Contrôle du solde pour justifier le solde d'une année sans relevé importé. Il compte dans le solde calculé,
    jamais dans la 2072, la 2044 ni la comptabilité. Ignoré si des lignes du relevé sont importées pour l'année."""

    class Nature(models.TextChoices):
        ASSOCIE = "associe", "Virement à un associé (remboursement de compte courant, bénéfices)"
        APPORT = "apport", "Apport d'un associé"
        VIREMENT = "virement", "Virement depuis ou vers un autre compte"
        FRAIS = "frais", "Frais bancaires ou impôt sans facture"
        AUTRE = "autre", "Autre"

    compte = models.ForeignKey(CompteBancaire, on_delete=models.CASCADE, related_name="mouvements_hors_gestion")
    date = models.DateField()
    nature = models.CharField(max_length=10, choices=Nature.choices, default=Nature.AUTRE)
    motif = models.CharField(max_length=200)
    montant = models.DecimalField(max_digits=12, decimal_places=2, help_text="Positif : entrée ; négatif : sortie.")
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "mouvement hors gestion"
        verbose_name_plural = "mouvements hors gestion"
        ordering = ["compte", "date", "pk"]

    def __str__(self):
        return f"{self.compte.nom} {self.date:%d/%m/%Y} {self.motif} {self.montant}"


class AccesBanque(models.Model):
    """Application Enable Banking de l'utilisateur (un seul réglage) : sert à synchroniser les relevés de ses comptes."""

    application_id = models.CharField("identifiant de l'application", max_length=64,
                                      help_text="« Application ID » affiché sur enablebanking.com › API applications")
    cle_privee = models.TextField("clé privée", blank=True, editable=False,
                                  help_text="Contenu du fichier .pem téléchargé à la création de l'application")
    modifie_le = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "connexion à la banque (Enable Banking)"
        verbose_name_plural = "connexion à la banque (Enable Banking)"

    def __str__(self):
        return f"Enable Banking {self.application_id}"

    def save(self, *args, **kwargs):
        self.pk = 1  # un seul réglage
        self.application_id = self.application_id.strip()
        super().save(*args, **kwargs)

    @classmethod
    def actuel(cls):
        acces = cls.objects.filter(pk=1).first()
        return acces if acces and acces.application_id and acces.cle_privee else None


class SynchroBancaire(models.Model):
    """Lien d'un compte bancaire avec la banque par Enable Banking : session (accord de 180 jours au plus) et compte."""

    class TypeClient(models.TextChoices):
        PERSONNEL = "personal", "Compte de particulier"
        PRO = "business", "Compte professionnel (SCI, SARL…)"

    compte = models.OneToOneField(CompteBancaire, on_delete=models.CASCADE, related_name="synchro")
    banque = models.CharField(max_length=150, help_text="Nom de la banque dans la liste d'Enable Banking")
    pays = models.CharField(max_length=2, default="FR")
    type_client = models.CharField("type de compte", max_length=10, choices=TypeClient.choices, default=TypeClient.PERSONNEL)
    etat = models.CharField(max_length=64, blank=True, editable=False, help_text="Jeton du retour de la banque, pendant la connexion")
    session_id = models.CharField(max_length=64, blank=True, editable=False)
    compte_uid = models.CharField(max_length=64, blank=True, editable=False)
    comptes_proposes = models.JSONField(default=list, blank=True, editable=False)
    valide_jusqu = models.DateTimeField("accord valable jusqu'au", null=True, blank=True)
    derniere_synchro = models.DateTimeField("dernière synchronisation", null=True, blank=True)
    dernier_message = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = "synchronisation bancaire"
        verbose_name_plural = "synchronisations bancaires"

    def __str__(self):
        return f"{self.compte.nom} ↔ {self.banque}"

    @property
    def connecte(self):
        from django.utils import timezone

        return bool(self.session_id and self.compte_uid and self.valide_jusqu and self.valide_jusqu > timezone.now())

    @property
    def a_choisir(self):
        return bool(self.session_id and not self.compte_uid and self.comptes_proposes)

    @property
    def expire(self):
        from django.utils import timezone

        return bool(self.session_id and self.valide_jusqu and self.valide_jusqu <= timezone.now())

    @property
    def jours_restants(self):
        from django.utils import timezone

        return (self.valide_jusqu - timezone.now()).days if self.valide_jusqu else None

    @property
    def bientot_expire(self):
        return self.connecte and self.jours_restants is not None and self.jours_restants < 15


class OperationPrevue(models.Model):
    """Encaissement ou décaissement à venir que l'appli ne connaît pas d'elle-même (impôt sur le revenu, CFE, travaux,
    apport d'un associé…), ponctuel ou qui revient : il entre dans la prévision de trésorerie du compte. Les loyers
    attendus, les échéances de prêt, les dépenses récurrentes et les factures à payer y sont déjà sans rien saisir."""

    class Sens(models.TextChoices):
        SORTIE = "sortie", "Décaissement (argent qui sort)"
        ENTREE = "entree", "Encaissement (argent qui arrive)"

    class Repetition(models.TextChoices):
        UNE_FOIS = "une_fois", "Une seule fois"
        MENSUELLE = "mensuelle", "Chaque mois"
        TRIMESTRIELLE = "trimestrielle", "Chaque trimestre"
        ANNUELLE = "annuelle", "Chaque année"

    PAS = {"mensuelle": 1, "trimestrielle": 3, "annuelle": 12}

    compte = models.ForeignKey(CompteBancaire, on_delete=models.CASCADE, related_name="operations_prevues")
    libelle = models.CharField("objet", max_length=150, help_text="Ex. « Impôt sur le revenu », « CFE », « Apport de Paul »")
    sens = models.CharField(max_length=10, choices=Sens.choices, default=Sens.SORTIE)
    montant = models.DecimalField("montant (€)", max_digits=12, decimal_places=2, help_text="Toujours positif : le sens dit s'il entre ou sort")
    date = models.DateField("date prévue", help_text="Date du (premier) passage sur le compte")
    repetition = models.CharField("répétition", max_length=15, choices=Repetition.choices, default=Repetition.UNE_FOIS)
    fin = models.DateField("dernière fois", null=True, blank=True, help_text="Vide : sans fin")
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = "opération prévue"
        verbose_name_plural = "opérations prévues"
        ordering = ["compte", "date"]

    def __str__(self):
        return f"{self.libelle} ({self.date:%d/%m/%Y})"

    @property
    def montant_signe(self):
        return self.montant if self.sens == self.Sens.ENTREE else -self.montant

    def dates(self, du, au):
        """Dates de passage comprises entre du (exclu) et au (inclus)."""
        from .communs import _ajouter_mois

        if self.repetition == self.Repetition.UNE_FOIS:
            return [self.date] if du < self.date <= au else []
        limite = min(au, self.fin) if self.fin else au
        res, n, d = [], 0, self.date
        while d <= limite and n < 1200:
            if d > du:
                res.append(d)
            n += 1
            d = _ajouter_mois(self.date, n * self.PAS[self.repetition])
        return res
