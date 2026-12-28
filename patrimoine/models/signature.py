"""Signature électronique dans l'appli : le bail (et l'acte de cautionnement) part en PDF, chaque signataire reçoit un lien
personnel, confirme un code reçu par SMS ou par mail, puis signe au doigt. Tout est tracé pour le fichier de preuve."""
import secrets

from django.db import models

from .communs import stockage_prive


def _chemin_signature(instance, nom):
    return f"signatures/{secrets.token_hex(8)}-{nom}"


def _jeton():
    return secrets.token_urlsafe(24)


class DemandeSignature(models.Model):
    """Un document envoyé pour signature : le bail, ou l'acte de cautionnement signé à part par le ou les garants."""

    class Document(models.TextChoices):
        BAIL = "bail", "Bail"
        CAUTION = "caution", "Acte de cautionnement"

    class Statut(models.TextChoices):
        EN_COURS = "en_cours", "En attente des signatures"
        SIGNE = "signe", "Signé par tous"
        ANNULE = "annule", "Annulé"

    bail = models.ForeignKey("Bail", on_delete=models.CASCADE, related_name="demandes_signature")
    document = models.CharField(max_length=10, choices=Document.choices, default=Document.BAIL)
    groupe = models.CharField(max_length=32, db_index=True, default=_jeton)  # bail + acte(s) de caution envoyés ensemble
    titre = models.CharField(max_length=200)
    pdf = models.FileField("document à signer (PDF)", upload_to=_chemin_signature, storage=stockage_prive)
    empreinte = models.CharField("empreinte SHA-256 du document à signer", max_length=64)
    pdf_signe = models.FileField("document signé (PDF)", upload_to=_chemin_signature, storage=stockage_prive, blank=True)
    empreinte_signee = models.CharField("empreinte SHA-256 du document signé", max_length=64, blank=True)
    statut = models.CharField(max_length=10, choices=Statut.choices, default=Statut.EN_COURS)
    cree_le = models.DateTimeField(auto_now_add=True)
    termine_le = models.DateTimeField(null=True, blank=True)
    envoye_le = models.DateTimeField("exemplaires signés envoyés le", null=True, blank=True)
    relances_actives = models.BooleanField("relancer ceux qui n'ont pas signé", default=True)
    alerte_le = models.DateTimeField("bailleur prévenu que rien ne bouge le", null=True, blank=True)

    class Meta:
        verbose_name = "signature électronique"
        verbose_name_plural = "signatures électroniques"
        ordering = ["-cree_le"]

    def __str__(self):
        return f"{self.titre} ({self.get_statut_display().lower()})"

    @property
    def en_cours(self):
        return self.statut == self.Statut.EN_COURS


class Signataire(models.Model):
    """Une personne qui signe une demande : bailleur, locataire (ou colocataire), garant."""

    class Role(models.TextChoices):
        BAILLEUR = "bailleur", "Bailleur"
        LOCATAIRE = "locataire", "Locataire"
        GARANT = "garant", "Garant (caution)"

    demande = models.ForeignKey(DemandeSignature, on_delete=models.CASCADE, related_name="signataires")
    role = models.CharField(max_length=10, choices=Role.choices)
    nom = models.CharField(max_length=200)
    email = models.EmailField("e-mail", blank=True)
    telephone = models.CharField("téléphone", max_length=20, blank=True)
    locataire = models.ForeignKey("Locataire", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    garant = models.ForeignKey("Garant", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    ordre = models.PositiveSmallIntegerField(default=0)
    jeton = models.CharField(max_length=64, unique=True, default=_jeton)
    invite_le = models.DateTimeField("invitation envoyée le", null=True, blank=True)
    relances = models.PositiveSmallIntegerField("relances envoyées", default=0)
    relance_le = models.DateTimeField("dernière relance le", null=True, blank=True)
    code_empreinte = models.CharField(max_length=64, blank=True, editable=False)
    code_envoye_le = models.DateTimeField(null=True, blank=True)
    code_canal = models.CharField(max_length=10, blank=True)  # « sms » ou « mail »
    code_destination = models.CharField(max_length=200, blank=True)  # numéro ou adresse masqués, pour la preuve
    code_essais = models.PositiveSmallIntegerField(default=0)
    code_valide_le = models.DateTimeField(null=True, blank=True)
    mention = models.TextField("mention recopiée par le garant", blank=True)
    signature = models.TextField(blank=True, editable=False)  # image PNG en data URI
    signe_le = models.DateTimeField(null=True, blank=True)
    adresse_ip = models.GenericIPAddressField(null=True, blank=True)
    navigateur = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["ordre", "pk"]

    def __str__(self):
        return f"{self.nom} ({self.get_role_display().lower()})"

    @property
    def a_signe(self):
        return self.signe_le is not None


class EvenementSignature(models.Model):
    """Journal horodaté : il compose le fichier de preuve ajouté à la fin du PDF signé."""

    demande = models.ForeignKey(DemandeSignature, on_delete=models.CASCADE, related_name="evenements")
    signataire = models.ForeignKey(Signataire, on_delete=models.CASCADE, null=True, blank=True, related_name="evenements")
    quand = models.DateTimeField(auto_now_add=True)
    quoi = models.CharField(max_length=300)
    adresse_ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["quand", "pk"]


class ReglageSignature(models.Model):
    """Paramètres › Signature électronique : relances automatiques de ceux qui n'ont pas encore signé (une seule ligne)."""

    relances_actives = models.BooleanField("relancer automatiquement", default=True,
                                           help_text="Un mail de relance avec le même lien, seulement à ceux qui n'ont pas encore signé")
    premiere_relance_jours = models.PositiveSmallIntegerField("première relance après (jours)", default=2)
    intervalle_jours = models.PositiveSmallIntegerField("puis tous les (jours)", default=3)
    relances_max = models.PositiveSmallIntegerField("nombre maximum de relances", default=3)

    class Meta:
        verbose_name = verbose_name_plural = "réglage de la signature électronique"

    @classmethod
    def actuel(cls):
        return cls.objects.filter(pk=1).first() or cls(pk=1)
