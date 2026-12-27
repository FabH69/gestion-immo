"""Met à jour (migrations) le fichier de chaque espace séparé, après « migrate » de la base principale.

    python manage.py migrer_espaces"""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Applique les mises à jour de la base à chaque espace séparé"

    def handle(self, *args, **options):
        from espaces import aiguillage
        from espaces.models import Espace

        n = 0
        for e in Espace.objects.using(aiguillage.PRINCIPAL).order_by("pk"):
            if not aiguillage.fichier(e.pk).exists():
                self.stderr.write(f"Espace {e.pk} ({e.nom}) : fichier introuvable")
                continue
            nom = aiguillage._declarer(e.pk)
            aiguillage._migrer(nom)
            n += 1
        try:  # la prochaine inscription sera une simple copie, déjà à jour
            aiguillage.preparer_modele()
        except Exception as exc:  # pas bloquant : la prochaine inscription le refera (~15 s de plus)
            self.stderr.write(f"Modèle vierge non préparé : {type(exc).__name__} : {exc}")
        self.stdout.write(f"{n} espace(s) à jour")
