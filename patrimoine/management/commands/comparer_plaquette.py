"""Compare la plaquette de l'appli (compte de résultat, bilan au 31/12, plafond des amortissements) avec celle du
comptable, poste par poste, et liste les écarts. Ne modifie rien.

    python manage.py comparer_plaquette deploiement/reprise/h-invest-plaquette-2025-dougs.json

Le fichier donne, pour chaque poste, le libellé du comptable et son montant (voir le modèle H-INVEST 2025)."""
import json
from decimal import Decimal

from django.core.management.base import BaseCommand

from patrimoine import plaquette
from patrimoine.management.commands.reprendre_bilan_ouverture import trouver_dossier

SEUIL = Decimal("1.00")  # en dessous : arrondis


def _fr(v):
    return f"{v:,.2f}".replace(",", " ").replace(".", ",")


def _somme(postes, cle):
    return sum((x["montant"] for x in postes.get(cle, [])), Decimal(0))


def valeurs_appli(dossier, annee):
    c = plaquette.calculer(dossier, annee)
    t, b, f = c["t"], c["bilan"], c["fisc"]
    p = b["postes"]
    return {
        "resultat": {k: t.get(k, Decimal(0)) for k in ("ca", "achats", "externes", "impots", "dotations", "produits_financiers",
                                                        "financieres", "resultat")},
        "bilan": {"immo_brut": b["immo"]["brut"], "immo_amort": b["immo"]["amort"], "financieres": _somme(p, "financieres"),
                  "creances": _somme(p, "creances") + _somme(p, "autre_actif"), "tresorerie": _somme(p, "tresorerie"),
                  "total_actif": b["total_actif"], "capital_social": b["capital_social"], "report": b["report"],
                  "resultat": b["resultat"], "associes": _somme(p, "associes"), "emprunts": _somme(p, "emprunts"),
                  "depots": _somme(p, "depots"), "dettes": _somme(p, "dettes"), "total_passif": b["total_passif"]},
        "fiscal": {k: f.get(k, Decimal(0)) for k in ("deduit", "ard_fin", "fiscal")},
    }, c


def comparer(donnees, sortie=print):
    d = trouver_dossier(donnees.get("dossier") or donnees["societe"])
    annee = int(donnees["annee"])
    appli, c = valeurs_appli(d, annee)
    sortie(f"Dossier {d['code']} ({d['titre']}) · {annee} · bilan de l'appli : {c['bilan']['source']}")
    ecarts = []
    titres = {"resultat": "COMPTE DE RÉSULTAT", "bilan": f"BILAN AU 31/12/{annee}", "fiscal": "FISCALITÉ (2031)"}
    for partie, postes in donnees.items():
        if partie not in titres:
            continue
        sortie(f"\n{titres[partie]}")
        sortie(f"  {'poste':<62} {'comptable':>13} {'appli':>13} {'écart':>11}")
        for cle, (libelle, montant) in postes.items():
            ref, val = Decimal(montant), appli[partie].get(cle)
            if val is None:
                continue
            ecart = val - ref
            marque = "  ⚠" if abs(ecart) >= SEUIL else ""
            sortie(f"  {libelle[:62]:<62} {_fr(ref):>13} {_fr(val):>13} {_fr(ecart):>11}{marque}")
            if marque:
                ecarts.append((partie, cle, libelle, ref, val, ecart))
    sortie("\nDÉTAIL DE L'APPLI (charges par rubrique)")
    for x in c["t"].get("detail", []):
        sortie(f"  {x['libelle'][:62]:<62} {_fr(x['montant']):>13}  → {x['poste']}")
    sortie(f"\n{len(ecarts)} écart(s) d'au moins {SEUIL} €." if ecarts else "\nAucun écart : l'appli colle avec le comptable.")
    if donnees.get("ecarts_attendus"):
        sortie("\nÉCARTS ATTENDUS (connus et acceptés)")
        for e in donnees["ecarts_attendus"]:
            sortie(f"  - {e}")
    return ecarts


class Command(BaseCommand):
    help = "Compare la plaquette de l'appli avec celle du comptable (fichier JSON) et liste les écarts."

    def add_arguments(self, parser):
        parser.add_argument("fichier")

    def handle(self, fichier, **opts):
        with open(fichier, encoding="utf-8") as f:
            comparer(json.load(f), sortie=self.stdout.write)
