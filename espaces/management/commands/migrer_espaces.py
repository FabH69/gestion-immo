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
        aiguillage.preparer_modele()  # la prochaine inscription sera une simple copie, déjà à jour
        self.stdout.write(f"{n} espace(s) à jour")
