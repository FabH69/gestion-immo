"""Fichiers rangés par espace.

Dans l'espace principal rien ne change : photos dans media/ (servies telles quelles), pièces dans prive/.
Dans un espace, photos ET pièces vont dans prive/espaces/<n>/media/ et prive/espaces/<n>/prive/ : elles ne sont
servies que par l'appli (/prive/…), à un membre de cet espace. Le nom gardé en base ne change pas de forme ;
c'est le dossier qui suit l'espace ouvert (pendant une page ou une tâche de nuit de cet espace)."""
import os

from django.conf import settings
from django.core.files.storage import FileSystemStorage


def dossier_espace(espace_id, sorte):
    from .aiguillage import MODELE, dossier

    if espace_id == MODELE:  # à côté du modèle vierge : les deux vont toujours ensemble
        return os.path.join(str(dossier()), "modele-vierge-fichiers", sorte)
    return os.path.join(str(settings.PRIVE_ROOT), "espaces", str(int(espace_id)), sorte)


class _StockageQuiSuitLEspace(FileSystemStorage):
    sorte = "media"

    def _principal_location(self):
        return str(settings.MEDIA_ROOT)

    def _principal_url(self):
        url = settings.MEDIA_URL
        return url if url.startswith("/") else "/" + url

    @property
    def base_location(self):
        from .aiguillage import actif

        e = actif()
        return dossier_espace(e, self.sorte) if e is not None else self._principal_location()

    @property
    def location(self):
        return os.path.abspath(self.base_location)

    @property
    def base_url(self):
        from .aiguillage import actif

        e = actif()
        url = f"/prive/espaces/{e}/{self.sorte}/" if e is not None else self._principal_url()
        return url if url.endswith("/") else url + "/"


class StockageMedia(_StockageQuiSuitLEspace):
    """Stockage par défaut (photos des biens, des lots…)."""


class StockagePrive(_StockageQuiSuitLEspace):
    """Pièces confidentielles (identité, factures, états des lieux…)."""

    sorte = "prive"

    def _principal_location(self):
        return str(settings.PRIVE_ROOT)

    def _principal_url(self):
        return "/prive/"
