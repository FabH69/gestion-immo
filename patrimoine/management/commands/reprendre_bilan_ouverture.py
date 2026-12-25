"""Saisit d'un coup le bilan d'ouverture d'un dossier (LMNP ou société) à partir d'un fichier JSON préparé d'après la
plaquette du comptable : fiches du registre des immobilisations et lignes du bilan d'ouverture.

    python manage.py reprendre_bilan_ouverture deploiement/reprise/h-invest-bilan-31-12-2024.json            # simulation
    python manage.py reprendre_bilan_ouverture deploiement/reprise/h-invest-bilan-31-12-2024.json --enregistrer

- « remplace » : valeurs des fiches globales à supprimer parce que le fichier donne leur détail.
- Immobilisations : une fiche existante du dossier de même désignation et valeur (ou seule de cette valeur) est mise à jour (dates, durée, 1re dotation) ;
  sinon elle est créée (origine « reprise »). Si elle avait une reprise postérieure à l'année d'ouverture (cumul du
  comptable au 31/12 d'une année que l'appli doit maintenant calculer), la reprise est retirée.
- Lignes : celles déjà saisies à la main pour cette année sont remplacées (pas celles reprises d'un FEC).
- Banque : rattachée au compte bancaire du dossier dont le nom contient le mot donné (« banque ») ; sinon laissée sans
  compte, à choisir sur l'écran « Bilan d'ouverture »."""
import json
import unicodedata
from datetime import date
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from patrimoine import bilan_ouverture, dossiers
from patrimoine.models import Immobilisation, LigneBilanOuverture


def _norm(t):
    return unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().upper()


def _date(t):
    return date.fromisoformat(t) if t else None


class Annule(Exception):
    pass


def trouver_dossier(cle):
    d = dossiers.trouver(cle)
    if d:
        return d
    trouves = [d for d in dossiers.tous() if d["proprietaire"] and d["formulaire"] in ("2031", "societe")
               and _norm(cle) in _norm(d["proprietaire"].nom)]
    if len(trouves) != 1:
        raise CommandError(f"Dossier « {cle} » : {len(trouves)} dossiers trouvés ({', '.join(d['code'] for d in trouves) or 'aucun'})")
    return trouves[0]


def reprendre(donnees, enregistrer=False, sortie=print):
    """Renvoie le bilan d'ouverture recalculé (dict de bilan_ouverture.bilan) ; n'écrit rien sans enregistrer."""
    d = trouver_dossier(donnees.get("dossier") or donnees["societe"])
    if not bilan_ouverture.concerne(d):
        raise CommandError(f"Le dossier {d['code']} n'a pas de bilan (2044 ou 2072).")
    annee = int(donnees["annee"])
    biens = list(dossiers.biens(d))
    sortie(f"Dossier {d['code']} ({d['titre']}) · bilan d'ouverture au 31/12/{annee - 1} · {len(biens)} bien(s)")
    bien_unique = biens[0] if len(biens) == 1 else None
    try:
        with transaction.atomic():
            fiches = list(bilan_ouverture.amortissements.immobilisations_dossier(d))
            # fiches globales remplacées par le détail (ex. « Mobilier 12 839,66 » → une fiche par facture)
            remplacees = {Decimal(v) for v in donnees.get("remplace", [])}
            detail = {Decimal(x["valeur"]) for x in donnees.get("immobilisations", [])}
            for i in [i for i in fiches if i.valeur in remplacees - detail]:
                sortie(f"  fiche globale {i.designation} {i.valeur} € : supprimée, remplacée par le détail")
                i.delete()
                fiches.remove(i)
            prises = set()
            nb_valeur = {}
            for x in donnees.get("immobilisations", []):
                nb_valeur[Decimal(x["valeur"])] = nb_valeur.get(Decimal(x["valeur"]), 0) + 1
            for x in donnees.get("immobilisations", []):
                valeur = Decimal(x["valeur"])
                libres = [i for i in fiches if i.pk not in prises]
                immo = next((i for i in libres if i.valeur == valeur and i.designation == x["designation"]), None)
                if immo is None and nb_valeur[valeur] == 1:
                    memes = [i for i in libres if i.valeur == valeur]
                    immo = memes[0] if len(memes) == 1 else None
                if immo:
                    prises.add(immo.pk)
                bien = immo.bien if immo else bien_unique
                if bien is None:
                    raise CommandError(f"{x['designation']} : le dossier a plusieurs biens, indiquez la fiche à la main.")
                achat = _date(x.get("date_achat")) or (immo.date_achat if immo else None) or bien.date_acquisition \
                    or date(annee - 1, 12, 31)
                champs = {"mise_en_service": _date(x["mise_en_service"]), "duree": int(x["duree"]), "date_achat": achat,
                          "premiere_dotation": Decimal(x["premiere_dotation"]) if x.get("premiere_dotation") else None}
                if immo is None:
                    immo = Immobilisation(bien=bien, designation=x["designation"], categorie=x["categorie"], valeur=valeur,
                                          origine=Immobilisation.Origine.REPRISE, notes=f"Compte {x.get('compte', '')}".strip(),
                                          **champs)
                    quoi = "créée"
                else:
                    for k, v in champs.items():
                        setattr(immo, k, v)
                    quoi = "mise à jour"
                    if immo.annee_reprise and immo.annee_reprise > annee:
                        immo.annee_reprise, immo.amortissements_anterieurs = None, Decimal(0)
                        quoi += " (reprise retirée : l'appli calcule depuis la mise en service)"
                immo.save()
                sortie(f"  immo {x.get('compte', '')} {immo.designation} {valeur} € : {quoi}")
            # « immobilisations_du_registre » : le registre de l'appli est déjà à jour (bilan d'une année suivante)
            for i in [] if donnees.get("immobilisations_du_registre") else fiches:
                if i.pk not in prises and i.mise_en_service.year <= annee:
                    sortie(f"  ⚠ fiche déjà dans le registre, absente du fichier : {i.designation} {i.valeur} € "
                           f"(en service le {i.mise_en_service:%d/%m/%Y}) : à supprimer si elle fait doublon")
            supprimees, _ = LigneBilanOuverture.objects.filter(dossier=d["code"], annee=annee, import_fec__isnull=True).delete()
            if supprimees:
                sortie(f"  {supprimees} ligne(s) déjà saisie(s) pour {annee} remplacée(s)")
            comptes = bilan_ouverture.comptes_du_dossier(d)
            pris = set()
            for x in donnees.get("lignes", []):
                compte = None
                if x["rubrique"] == "tresorerie":
                    mot = _norm(x.get("banque", ""))
                    trouves = [c for c in comptes if mot and mot in _norm(f"{c.nom} {getattr(c, 'banque', '')}")]
                    compte = trouves[0] if len(trouves) == 1 else (comptes[0] if len(comptes) == 1 and not mot else None)
                    if compte is None:  # « compte excédent » → le compte de trésorerie, « compte courant » → l'autre
                        compte = bilan_ouverture.compte_bancaire_du_libelle(x["libelle"], comptes)
                    if compte and compte.pk in pris:
                        compte = None
                    if compte:
                        pris.add(compte.pk)
                        bilan_ouverture._verifier_compte(compte.pk, annee)
                LigneBilanOuverture.objects.create(
                    dossier=d["code"], annee=annee, rubrique=x["rubrique"], libelle=x["libelle"][:200],
                    montant=Decimal(x["montant"]), compte_fec=x.get("compte", ""), compte_bancaire=compte,
                    bien=bien_unique if x.get("bien") else None)
                lien = f" → compte bancaire « {compte.nom} »" if compte else (" → compte bancaire à choisir à l'écran"
                                                                              if x["rubrique"] == "tresorerie" else "")
                sortie(f"  {x['libelle']} : {x['montant']} €{lien}")
            b = bilan_ouverture.bilan(d, annee)
            sortie(f"Immobilisations : brut {b['immo_brut']} €, amortissements {b['immo_amort']} €, net {b['immo_net']} €")
            sortie(f"Actif {b['actif']} € · passif {b['passif']} € · écart {b['ecart']} €")
            if donnees.get("total_bilan"):
                attendu = Decimal(donnees["total_bilan"])
                sortie(f"Total du bilan du comptable : {attendu} € → {'✓ identique' if b['actif'] == attendu else 'à vérifier'}")
            if b["ecart_emprunts"]:
                sortie(f"Emprunts : écart de {b['ecart_emprunts']} € avec le capital restant dû des prêts de l'appli au {b['fin']:%d/%m/%Y}")
            if not enregistrer:
                raise Annule
    except Annule:
        sortie("Simulation : rien n'est enregistré. Relancez avec --enregistrer.")
        return b
    sortie("Enregistré.")
    return b


class Command(BaseCommand):
    help = "Saisit le bilan d'ouverture d'un dossier (registre des immobilisations + lignes) depuis un fichier JSON."

    def add_arguments(self, parser):
        parser.add_argument("fichier")
        parser.add_argument("--enregistrer", action="store_true", help="Sans cette option : simulation, rien n'est écrit")

    def handle(self, fichier, enregistrer, **opts):
        with open(fichier, encoding="utf-8") as f:
            donnees = json.load(f)
        reprendre(donnees, enregistrer=enregistrer, sortie=self.stdout.write)
