"""Aligne le registre des immobilisations d'un dossier (LMNP ou société) sur l'écran du cabinet comptable : une fiche
par immobilisation, cumul des exercices précédents repris tel quel et dotations de l'année recopiées au centime, pour
qu'il n'y ait aucun écart au 31/12 avec les comptes du cabinet.

    python manage.py aligner_immobilisations deploiement/reprise/lmnp-immos-cabinet-2026.json              # simulation
    python manage.py aligner_immobilisations deploiement/reprise/lmnp-immos-cabinet-2026.json --enregistrer

- « remplace » : valeurs des fiches regroupées (ex. tous les travaux en une fiche) à supprimer parce que le fichier
  donne leur détail.
- Chaque immobilisation du fichier met à jour la fiche du dossier de même valeur (ou la crée sur le bien indiqué) :
  désignation, catégorie, durée, dates, reprise à « annee_reprise » avec le cumul du cabinet, dotations imposées.
- Ne touche ni aux lignes du bilan d'ouverture ni aux factures."""
import json
import unicodedata
from datetime import date
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from patrimoine import amortissements, dossiers
from patrimoine.models import Immobilisation

ZERO = Decimal("0.00")


class Annule(Exception):
    pass


def _norm(t):
    return unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().upper()


def _bien(biens, texte):
    trouves = [b for b in biens if _norm(texte) in _norm(f"{b.nom} {b.adresse} {b.ville}")]
    if len(trouves) != 1:
        raise CommandError(f"Bien « {texte} » : {len(trouves)} biens du dossier correspondent.")
    return trouves[0]


def _eur(m):
    return f"{m:,.2f}".replace(",", " ").replace(".", ",")


def aligner(donnees, enregistrer=False, sortie=print):
    """Renvoie {annee: (cumul appli au 31/12, cumul attendu)} ; n'écrit rien sans enregistrer."""
    d = dossiers.trouver(donnees["dossier"])
    if not d or not dossiers.amortissable(d):
        raise CommandError(f"Dossier « {donnees['dossier']} » introuvable ou sans amortissements.")
    reprise = int(donnees["annee_reprise"])
    biens = list(dossiers.biens(d))
    sortie(f"Dossier {d['code']} ({d['titre']}) · {len(biens)} bien(s) · reprise du cumul au 31/12/{reprise - 1}")
    try:
        with transaction.atomic():
            fiches = list(amortissements.immobilisations_dossier(d))
            remplacees = {Decimal(v) for v in donnees.get("remplace", [])}
            for i in [i for i in fiches if i.valeur in remplacees]:
                sortie(f"  fiche regroupée « {i.designation} » {_eur(i.valeur)} € : supprimée, remplacée par le détail")
                i.delete()
                fiches.remove(i)
            prises, alignees = set(), []
            for x in donnees["immobilisations"]:
                valeur, bien = Decimal(x["valeur"]), _bien(biens, x["bien"])
                libres = [i for i in fiches if i.pk not in prises and i.valeur == valeur]
                immo = next((i for i in libres if i.bien_id == bien.pk), libres[0] if len(libres) == 1 else None)
                champs = {"bien": bien, "designation": x["designation"], "categorie": x["categorie"], "duree": int(x["duree"]),
                          "date_achat": date.fromisoformat(x["date_achat"]) if x.get("date_achat") else None,
                          "mise_en_service": date.fromisoformat(x["mise_en_service"]),
                          "annee_reprise": reprise, "amortissements_anterieurs": Decimal(x.get("anterieurs") or 0),
                          "premiere_dotation": None, "dotations_comptable": x.get("dotations") or {}}
                if immo is None:
                    immo = Immobilisation(valeur=valeur, origine=Immobilisation.Origine.REPRISE, **champs)
                    quoi = "créée"
                else:
                    avant = amortissements.situation(immo, reprise)
                    for k, v in champs.items():
                        setattr(immo, k, v)
                    quoi = f"mise à jour (avant : dotation {reprise} {_eur(avant['dotation'])} €)"
                    prises.add(immo.pk)
                immo.save()
                alignees.append(immo)
                sortie(f"  {x['bien']} · {immo.designation} {_eur(valeur)} € : {quoi}")
            for i in fiches:
                if i.pk not in prises and i.mise_en_service.year <= reprise:
                    sortie(f"  ⚠ fiche du registre absente de l'écran du cabinet : « {i.designation} » {_eur(i.valeur)} € "
                           f"({i.bien.nom}) : à supprimer si elle fait doublon")
            resultat = {}
            anterieurs = sum((i.amortissements_anterieurs for i in alignees), ZERO)
            if donnees.get("total_anterieurs"):
                ok = anterieurs == Decimal(donnees["total_anterieurs"])
                sortie(f"Cumul au 31/12/{reprise - 1} : {_eur(anterieurs)} € → {'✓ identique au cabinet' if ok else 'à vérifier'}")
            cumul = anterieurs
            for annee, attendu in sorted(donnees.get("total_dotations", {}).items()):
                dot = sum((amortissements.dotation(i, int(annee)) for i in alignees), ZERO)
                cumul += dot
                ok = dot == Decimal(attendu)
                sortie(f"Dotation {annee} : {_eur(dot)} € (cabinet {_eur(Decimal(attendu))} €) → "
                       f"{'✓ identique' if ok else 'écart ' + _eur(dot - Decimal(attendu)) + ' €'} · cumul au 31/12/{annee} : {_eur(cumul)} €")
                resultat[int(annee)] = (dot, Decimal(attendu))
            if not enregistrer:
                raise Annule
    except Annule:
        sortie("Simulation : rien n'est enregistré. Relancez avec --enregistrer.")
        return resultat
    sortie("Enregistré.")
    return resultat


class Command(BaseCommand):
    help = "Aligne le registre des immobilisations d'un dossier sur l'écran du cabinet comptable (fichier JSON)."

    def add_arguments(self, parser):
        parser.add_argument("fichier")
        parser.add_argument("--enregistrer", action="store_true", help="Sans cette option : simulation, rien n'est écrit")

    def handle(self, fichier, enregistrer, **opts):
        with open(fichier, encoding="utf-8") as f:
            donnees = json.load(f)
        aligner(donnees, enregistrer=enregistrer, sortie=self.stdout.write)
