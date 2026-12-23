"""Remplit la colonne « intérêts reportés » d'un tableau de banque déjà importé (prêt en différé), à partir d'un fichier JSON :
{"pret": "<n° de prêt>", "reportes": {"AAAA-MM-JJ": "montant", ...}}. Simulation par défaut, --enregistrer pour écrire."""
import json
from datetime import date
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from patrimoine.models import Pret


def appliquer(donnees, enregistrer=False, sortie=print):
    prets = list(Pret.objects.filter(reference__iexact=donnees["pret"].strip()))
    if len(prets) != 1:
        raise CommandError(f"Prêt n° {donnees['pret']} : {len(prets)} prêt(s) trouvé(s), il en faut un.")
    pret = prets[0]
    lignes = {l.date: l for l in pret.lignes.all()}
    if not lignes:
        raise CommandError(f"{pret} : aucun tableau de la banque importé.")
    a_ecrire, manquantes = [], []
    for jour, montant in donnees["reportes"].items():
        l = lignes.get(date.fromisoformat(jour))
        if l is None:
            manquantes.append(jour)
            continue
        l.interets_reportes = Decimal(montant)
        a_ecrire.append(l)
    for j in manquantes:
        sortie(f"⚠ pas d'échéance au {j} dans le tableau de {pret}")
    if enregistrer:
        with transaction.atomic():
            for l in a_ecrire:
                l.save(update_fields=["interets_reportes"])
    courus = {}
    for jour, m in _courus(pret, a_ecrire):
        courus[jour.year] = courus.get(jour.year, Decimal(0)) + m
    sortie(f"{pret} : {len(a_ecrire)} échéances " + ("mises à jour." if enregistrer else "à mettre à jour (simulation, ajoutez --enregistrer)."))
    for annee in sorted(courus):
        sortie(f"  intérêts de l'année {annee} (engagement) : {courus[annee]} €")
    return courus


def _courus(pret, modifiees):
    """Intérêts courus par échéance avec les valeurs du fichier (sans les avoir enregistrées)."""
    par_date = {l.date: l.interets_reportes for l in modifiees}
    lignes = pret.lignes_banque()
    for l in lignes:
        if l["date"] in par_date:
            l["reportes"] = par_date[l["date"]]
    pret.lignes_banque = lambda: lignes
    return pret.interets_courus()


class Command(BaseCommand):
    help = "Remplit les intérêts reportés d'un tableau de prêt importé (différé), depuis un fichier JSON."

    def add_arguments(self, parser):
        parser.add_argument("fichier")
        parser.add_argument("--enregistrer", action="store_true")

    def handle(self, fichier, enregistrer=False, **options):
        with open(fichier, encoding="utf-8") as f:
            appliquer(json.load(f), enregistrer, self.stdout.write)
