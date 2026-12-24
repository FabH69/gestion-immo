"""Réception des factures électroniques par une plateforme agréée (Super PDP) : une connexion par propriétaire
(SCI, SARL, nom propre…) et la liste des factures reçues, rangées ensuite en pièces comptables « à codifier »."""
from django.db import models

from .biens import Bien, Proprietaire
from .communs import stockage_prive


def _chemin_recue(instance, nom):
    import secrets

    from django.utils import timezone

    return f"factures/recues/{timezone.localdate():%Y}/{secrets.token_hex(6)}-{nom}"


class ConnexionPlateforme(models.Model):
    """Application Super PDP d'un propriétaire : identifiant et secret créés sur superpdp.tech/app › Développeurs ›
    Applications. Une application = une société (son SIREN), d'où une connexion par propriétaire."""

    class Environnement(models.TextChoices):
        TEST = "sandbox", "Test (bac à sable)"
        PRODUCTION = "production", "Production (vraies factures)"

    proprietaire = models.OneToOneField(Proprietaire, on_delete=models.CASCADE, related_name="connexion_plateforme",
                                        verbose_name="propriétaire")
    client_id = models.CharField("identifiant (Client ID)", max_length=100)
    client_secret = models.CharField("secret (Client Secret)", max_length=255, editable=False,
                                     help_text="Ne s'affiche jamais après l'enregistrement")
    environnement = models.CharField(max_length=12, choices=Environnement.choices, default=Environnement.TEST)
    actif = models.BooleanField("relève automatique", default=True)
    societe = models.CharField("société vue par la plateforme", max_length=200, blank=True, editable=False)
    siren = models.CharField("SIREN vu par la plateforme", max_length=20, blank=True, editable=False)
    derniere_releve = models.DateTimeField("dernière relève", null=True, blank=True, editable=False)
    dernier_message = models.CharField(max_length=255, blank=True, editable=False)
    dernier_evenement = models.CharField("dernier statut relevé (curseur)", max_length=64, blank=True, editable=False)
    modifie_le = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "connexion à la plateforme agréée"
        verbose_name_plural = "connexions à la plateforme agréée"
        ordering = ["proprietaire__nom"]

    def __str__(self):
        return f"Super PDP – {self.proprietaire.nom}"

    @property
    def complete(self):
        return bool(self.client_id and self.client_secret)


class FactureRecue(models.Model):
    """Facture reçue de la plateforme, affectée au propriétaire dont le SIREN est l'adresse électronique de l'acheteur
    (repli : le propriétaire de la connexion). Rangée dès que le bien est connu (un seul bien au propriétaire, ou bien des
    factures précédentes du même fournisseur) ; sinon elle attend qu'on choisisse le bien."""

    class Etat(models.TextChoices):
        A_RANGER = "a_ranger", "À ranger (bien à choisir)"
        RANGEE = "rangee", "Rangée dans les factures"
        DOUBLON = "doublon", "Déjà présente dans les factures"
        IGNOREE = "ignoree", "Ignorée"
        ILLISIBLE = "illisible", "Fichier illisible"

    connexion = models.ForeignKey(ConnexionPlateforme, on_delete=models.CASCADE, related_name="factures")
    proprietaire = models.ForeignKey(Proprietaire, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                                     verbose_name="propriétaire destinataire",
                                     help_text="Trouvé par le SIREN de l'adresse électronique de l'acheteur, sinon celui de la connexion")
    siren_destinataire = models.CharField("SIREN du destinataire", max_length=9, blank=True)
    id_plateforme = models.CharField("n° sur la plateforme", max_length=64)
    recue_le = models.DateTimeField("reçue le", auto_now_add=True)
    fichier = models.FileField(upload_to=_chemin_recue, storage=stockage_prive, blank=True)
    format_electronique = models.CharField(max_length=8, blank=True)
    numero = models.CharField("n° de facture", max_length=50, blank=True)
    fournisseur = models.CharField(max_length=150, blank=True)
    siren_fournisseur = models.CharField(max_length=9, blank=True)
    date_facture = models.DateField("date", null=True, blank=True)
    montant_ttc = models.DecimalField("montant TTC", max_digits=12, decimal_places=2, null=True, blank=True)
    etat = models.CharField(max_length=10, choices=Etat.choices, default=Etat.A_RANGER)
    piece = models.ForeignKey("PieceComptable", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                              verbose_name="facture créée")
    bien_propose = models.ForeignKey(Bien, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    message = models.CharField(max_length=255, blank=True)
    prise_en_charge = models.BooleanField("statut « Prise en charge » envoyé", default=False)
    statut_code = models.CharField("statut sur la plateforme", max_length=20, blank=True,
                                   help_text="Dernier statut du cycle de vie (fr:200 à fr:213)")
    statut_le = models.DateTimeField("statut du", null=True, blank=True)
    statuts = models.JSONField("historique des statuts", default=list, blank=True,
                               help_text="[{code, le, par, motif}] : par = « plateforme » ou « Kozilou »")

    class Meta:
        verbose_name = "facture reçue de la plateforme"
        verbose_name_plural = "factures reçues de la plateforme"
        ordering = ["-recue_le", "-pk"]
        constraints = [models.UniqueConstraint(fields=["connexion", "id_plateforme"], name="facture_recue_unique")]

    def __str__(self):
        return f"{self.fournisseur or 'Facture'} n° {self.numero or self.id_plateforme}"

    @property
    def statut_libelle(self):
        from ..plateforme_agreee import libelle_statut

        return libelle_statut(self.statut_code)

    @property
    def statut_couleur(self):
        from ..plateforme_agreee import couleur_statut

        return couleur_statut(self.statut_code)

    @property
    def historique(self):
        from ..plateforme_agreee import libelle_statut

        return [{**s, "libelle": libelle_statut(s.get("code"))} for s in reversed(self.statuts or [])]

    @property
    def destinataire(self):
        return self.proprietaire or self.connexion.proprietaire
