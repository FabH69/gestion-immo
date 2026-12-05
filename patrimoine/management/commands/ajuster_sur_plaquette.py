"""Cale le compte de résultat d'une année sur celui du comptable : pour chaque poste où l'appli s'écarte de la plaquette
du comptable (fichier JSON de comparer_plaquette), crée une écriture d'ajustement « selon le comptable » égale à l'écart.
Les ajustements déjà faits pour cette année sont remplacés (on peut relancer après avoir saisi des pièces).
Simulation par défaut, --enregistrer pour écrire."""
import json
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from patrimoine import plaquette
from patrimoine.management.commands.comparer_plaquette import _fr
from patrimoine.management.commands.reprendre_bilan_ouverture import trouver_dossier
from patrimoine.models import AjustementComptable

POSTES = [p.value for p in AjustementComptable.Poste]


def ajuster(donnees, enregistrer=False, sortie=print):
    d = trouver_dossier(donnees.get("dossier") or donnees["societe"])
    annee = int(donnees["annee"])
    exclus = set(donnees.get("ajustements_exclus", []))
    t = plaquette.resultat(d, annee, ajustements=False)["total"]
    source = donnees.get("comptable") or "le comptable"
    a_creer = []
    sortie(f"Dossier {d['code']} ({d['titre']}) · {annee} · ajustements sur {source}")
    for cle, (libelle, montant) in donnees["resultat"].items():
        if cle not in POSTES or cle in exclus:
            continue
        ecart = (Decimal(montant) - t.get(cle, Decimal(0))).quantize(Decimal("0.01"))
        if abs(ecart) < Decimal("0.01"):
            continue
        a_creer.append(AjustementComptable(dossier=d["code"], annee=annee, poste=cle, montant=ecart,
                                           libelle=f"écart avec la plaquette {source}"))
        sortie(f"  {libelle[:62]:<62} appli {_fr(t.get(cle, Decimal(0))):>12} → {_fr(Decimal(montant)):>12}  ajustement {_fr(ecart):>11}")
    if enregistrer:
        with transaction.atomic():
            n, _ = AjustementComptable.objects.filter(dossier=d["code"], annee=annee).delete()
            AjustementComptable.objects.bulk_create(a_creer)
        sortie(f"{len(a_creer)} ajustement(s) enregistré(s)" + (f", {n} ancien(s) remplacé(s)." if n else "."))
    else:
        sortie(f"{len(a_creer)} ajustement(s) à créer (simulation, ajoutez --enregistrer).")
    return a_creer


class Command(BaseCommand):
    help = "Crée les écritures d'ajustement qui calent le compte de résultat de l'année sur la plaquette du comptable."

    def add_arguments(self, parser):
        parser.add_argument("fichier")
        parser.add_argument("--enregistrer", action="store_true")

    def handle(self, fichier, enregistrer=False, **options):
        with open(fichier, encoding="utf-8") as f:
            ajuster(json.load(f), enregistrer, self.stdout.write)
