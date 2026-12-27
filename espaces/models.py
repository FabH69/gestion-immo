import secrets

from django.conf import settings
from django.db import models


class Espace(models.Model):
    """Un espace de données séparé : son fichier de base est donnees-espaces/espace-<id>.sqlite3."""

    nom = models.CharField("nom de l'espace", max_length=120)
    cree_le = models.DateTimeField("créé le", auto_now_add=True)
    actif = models.BooleanField("actif", default=True, help_text="Décoché : plus personne ne peut s'y connecter, les données restent.")

    class Meta:
        verbose_name = "espace"
        verbose_name_plural = "espaces"
        ordering = ["pk"]

    def __str__(self):
        return self.nom

    @property
    def alias(self):
        return f"espace_{self.pk}"


class Membre(models.Model):
    """Accès d'un compte à un espace. Un compte sans ligne ici reste dans l'espace principal."""

    TITULAIRE = "titulaire"
    ROLES = [(TITULAIRE, "Titulaire (tous les droits dans son espace)")]

    utilisateur = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="membre_espace")
    espace = models.ForeignKey(Espace, on_delete=models.CASCADE, related_name="membres")
    role = models.CharField("rôle", max_length=20, choices=ROLES, default=TITULAIRE)
    ajoute_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "membre"
        verbose_name_plural = "membres"

    def __str__(self):
        return f"{self.utilisateur} · {self.espace}"


class LienInscription(models.Model):
    """Lien à usage unique pour qu'une personne crée elle-même son compte et son espace vide."""

    jeton = models.CharField(max_length=48, unique=True, editable=False)
    cree_le = models.DateTimeField(auto_now_add=True)
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField("pour qui", max_length=120, blank=True)
    utilise_le = models.DateTimeField(null=True, blank=True)
    espace = models.ForeignKey(Espace, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    DUREE_JOURS = 14

    class Meta:
        verbose_name = "lien d'inscription"
        verbose_name_plural = "liens d'inscription"
        ordering = ["-cree_le"]

    def save(self, *args, **kwargs):
        if not self.jeton:
            self.jeton = secrets.token_urlsafe(24)
        super().save(*args, **kwargs)

    @property
    def valable(self):
        from datetime import timedelta

        from django.utils import timezone

        return self.utilise_le is None and self.cree_le and timezone.now() - self.cree_le < timedelta(days=self.DUREE_JOURS)
