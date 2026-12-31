"""Tâches de nuit (VPS, minuteur systemd kozilou-nuit vers 3 h) : sauvegarde complète, puis pour l'espace principal et
chaque espace séparé : loyers du jour et la tâche
quotidienne (mails des rappels, calendriers .ics, synchro des banques). Remplace, sur le VPS, ce que l'appli lance
sur PythonAnywhere à la première page ouverte. Une étape en erreur n'empêche pas les suivantes ; le code de sortie
est 1 si l'une a échoué (visible dans « systemctl status kozilou-nuit »)."""
from django.core.management.base import BaseCommand
from django.utils import timezone


class Command(BaseCommand):
    help = "Sauvegarde, loyers du jour, mails des rappels, calendriers et banques (à lancer chaque nuit)"

    def add_arguments(self, parser):
        parser.add_argument("--sans-sauvegarde", action="store_true", help="Ne pas faire la sauvegarde complète")

    def handle(self, *args, **options):
        from patrimoine import loyers_auto, sauvegarde, tache_quotidienne

        erreurs = 0

        def etape(libelle, fonction):
            nonlocal erreurs
            try:
                resultat = fonction()
            except Exception as e:  # noqa: BLE001 — une étape ratée n'empêche pas les suivantes
                erreurs += 1
                self.stderr.write(f"{libelle} : ERREUR {e.__class__.__name__} : {e}")
            else:
                self.stdout.write(f"{libelle} : {resultat}")

        self.stdout.write(f"Tâches de nuit du {timezone.localtime():%d/%m/%Y %H:%M}")
        if not options["sans_sauvegarde"]:
            etape("Sauvegarde", lambda: sauvegarde.creer().name)
        loyers_auto._dernier_jour.clear()

        def quotidienne():
            if not tache_quotidienne.prendre():
                return "déjà faite aujourd'hui"
            return " | ".join(tache_quotidienne.lancer())

        # espace principal, puis chaque espace séparé dans son propre fichier (une erreur n'arrête pas les autres)
        from espaces import aiguillage

        bases = [(aiguillage.PRINCIPAL, None, "")]
        try:
            bases += [(nom, aiguillage.titulaire_de(aiguillage.id_de(nom)), f" [espace {aiguillage.id_de(nom)}]")
                      for nom in aiguillage.tous_les_alias()]
        except Exception as e:  # noqa: BLE001
            erreurs += 1
            self.stderr.write(f"Liste des espaces : ERREUR {e.__class__.__name__} : {e}")
        for nom, titulaire, suffixe in bases:
            with aiguillage.ouvrir(nom, titulaire):
                etape("Loyers du jour" + suffixe, lambda: f"{loyers_auto.generer_si_besoin()} loyer(s) créé(s)")
                etape("Rappels, calendriers, banques" + suffixe, quotidienne)

        # Paramètres › Indexation Google : seulement si la clé Google est déposée sur le serveur
        from blog import search_console

        if search_console.chemin_cle().exists():
            from blog.management.commands.verifier_indexation import resume
            from blog.views import adresses_du_plan
            from django.conf import settings

            etape("Indexation Google", lambda: resume(search_console.verifier(
                [a for a, _ in adresses_du_plan(settings.SEARCH_CONSOLE_SITE)])))
        if erreurs:
            raise SystemExit(1)
