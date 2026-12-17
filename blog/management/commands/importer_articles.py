from django.core.management.base import BaseCommand

from blog.importation import importer
from blog.models import Article


class Command(BaseCommand):
    help = "Importe les articles de blog/articles/*.md dans le blog (crée ceux qui manquent)."

    def add_arguments(self, parser):
        parser.add_argument("--forcer", action="store_true",
                            help="Remplace aussi le texte des articles déjà présents (modifs faites dans l'administration perdues).")
        parser.add_argument("--brouillon", action="store_true", help="Crée les nouveaux articles en brouillon (non publiés).")

    def handle(self, *args, **options):
        crees, maj, inchanges = importer(Article, forcer=options["forcer"], publier=not options["brouillon"])
        for titre, liste in (("Créés", crees), ("Mis à jour", maj), ("Déjà présents, non modifiés", inchanges)):
            if liste:
                self.stdout.write(f"{titre} ({len(liste)}) : " + ", ".join(liste))
        if inchanges and not options["forcer"]:
            self.stdout.write("Ajoutez --forcer pour remplacer leur texte par celui des fichiers.")
