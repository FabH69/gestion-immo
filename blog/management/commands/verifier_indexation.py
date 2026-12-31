"""Demande à Google Search Console l'état d'indexation de chaque page du plan du site et le garde pour
Paramètres › Indexation Google. Lancée chaque nuit par taches_de_nuit (si la clé Google est déposée)."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from blog import search_console
from blog.views import adresses_du_plan


def resume(etat):
    pages = etat["pages"]
    n = {k: sum(1 for p in pages if p["etat"] == k) for k in search_console.ORDRE}
    texte = f"{n['indexee']} indexée(s), {n['a_demander']} à demander"
    if n["a_corriger"] or n["erreur"]:
        texte += f", {n['a_corriger'] + n['erreur']} à corriger ou en erreur"
    return texte + f" sur {len(pages)} page(s)"


class Command(BaseCommand):
    help = "Vérifie auprès de Google Search Console quelles pages du plan du site sont indexées"

    def handle(self, *args, **options):
        adresses = [a for a, _ in adresses_du_plan(settings.SEARCH_CONSOLE_SITE)]
        try:
            etat = search_console.verifier(adresses)
        except search_console.ErreurGoogle as e:
            raise CommandError(str(e))
        self.stdout.write(resume(etat))
        for p in etat["pages"]:
            if p["etat"] != search_console.INDEXEE:
                self.stdout.write(f"  {p['etat']:<11} {p['url']}  {p.get('couverture', '')}")
