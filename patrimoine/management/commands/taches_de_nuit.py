"""Tâches de nuit (VPS, minuteur systemd kozilou-nuit vers 3 h) : sauvegarde complète, loyers du jour, puis la tâche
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
        etape("Loyers du jour", lambda: f"{loyers_auto.generer_si_besoin()} loyer(s) créé(s)")

        def quotidienne():
            if not tache_quotidienne.prendre():
                return "déjà faite aujourd'hui"
            return " | ".join(tache_quotidienne.lancer())

        etape("Rappels, calendriers, banques", quotidienne)
        if erreurs:
            raise SystemExit(1)
