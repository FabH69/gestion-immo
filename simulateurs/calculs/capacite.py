"""Capacité d'emprunt : combien la banque peut prêter au vu des revenus, selon la règle du Haut Conseil de stabilité
financière (HCSF) en vigueur depuis le 1er janvier 2022 (décision D-HCSF-2021-7, toujours appliquée fin 2026) :
- taux d'endettement de 35 % au plus, assurance emprunteur comprise ;
- durée de 25 ans au plus (27 ans si l'entrée dans les lieux est différée : neuf, gros travaux) ;
- les banques peuvent déroger pour 20 % de leurs nouveaux prêts (surtout résidence principale).

Revenus locatifs : les banques ne retiennent en général que 70 % des loyers (vacance, charges, impayés).
Le prix d'achat accessible déduit les frais de notaire (calcul du simulateur de frais de notaire).
"""
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from . import EURO, arrondi
from . import notaire
from . import pret

TAUX_ENDETTEMENT_MAX = pret.TAUX_ENDETTEMENT_MAX  # 35 %
DUREE_MAX_ANNEES = 25
DUREE_MAX_DIFFEREE_ANNEES = 27
PONDERATION_LOYERS = Decimal("70")
PAS_CAPITAL = Decimal("100")  # le capital affiché est arrondi à la centaine inférieure


def mensualite_par_euro(taux_annuel, duree_mois, taux_assurance=Decimal(0)):
    """Mensualité (crédit + assurance sur le capital initial) pour 1 € emprunté."""
    t = Decimal(taux_annuel) / 1200
    credit = Decimal(1) / duree_mois if t == 0 else t / (1 - (1 + t) ** -duree_mois)
    return credit + Decimal(taux_assurance or 0) / 1200


def prix_accessible(budget, type_bien=notaire.ANCIEN, departement="69", primo_accedant=False,
                    formalites=notaire.FORMALITES_PAR_DEFAUT):
    """Prix d'achat le plus élevé tel que prix + frais de notaire ≤ budget (recherche par dichotomie, à l'euro)."""
    budget = Decimal(budget)
    if budget <= 0:
        return Decimal(0)
    bas, haut = Decimal(0), budget
    while haut - bas > 1:
        milieu = ((bas + haut) / 2).quantize(EURO, rounding=ROUND_DOWN)
        cout = milieu + notaire.calculer(milieu, type_bien, departement, primo_accedant, 0, formalites).total
        if cout <= budget:
            bas = milieu
        else:
            haut = milieu
    return bas


@dataclass
class Capacite:
    revenus: Decimal
    loyers_retenus: Decimal
    revenus_retenus: Decimal
    autres_credits: Decimal
    taux_endettement: Decimal
    mensualite_max: Decimal          # mensualité disponible pour le nouveau prêt (assurance comprise)
    capital: Decimal                 # montant empruntable
    simulation: pret.Simulation | None
    apport: Decimal
    budget: Decimal                  # capital + apport
    prix: Decimal                    # prix d'achat accessible, frais de notaire déduits
    frais_notaire: Decimal
    duree_mois: int
    endettement_actuel: Decimal | None

    @property
    def mensualite(self):
        """Mensualité réelle du prêt calculé (assurance comprise), au plus égale à la mensualité disponible."""
        return self.simulation.mensualite_totale if self.simulation else Decimal(0)

    @property
    def endettement(self):
        if not self.revenus_retenus:
            return None
        return arrondi((self.mensualite + self.autres_credits) * 100 / self.revenus_retenus)

    @property
    def reste_a_vivre(self):
        """Ce qui reste chaque mois une fois tous les crédits payés (revenus réels, loyers retenus compris)."""
        return self.revenus_retenus - self.mensualite - self.autres_credits

    @property
    def duree_hors_norme(self):
        return self.duree_mois > DUREE_MAX_ANNEES * 12


def calculer(revenus, taux, duree_annees, taux_assurance=Decimal(0), autres_credits=Decimal(0),
             loyers_actuels=Decimal(0), loyer_futur=Decimal(0), apport=Decimal(0),
             taux_endettement=TAUX_ENDETTEMENT_MAX, ponderation=PONDERATION_LOYERS,
             type_bien=notaire.ANCIEN, departement="69", primo_accedant=False):
    revenus = Decimal(revenus)
    autres_credits = Decimal(autres_credits or 0)
    taux_endettement = Decimal(taux_endettement or TAUX_ENDETTEMENT_MAX)
    ponderation = Decimal(PONDERATION_LOYERS if ponderation is None else ponderation)
    loyers_retenus = arrondi((Decimal(loyers_actuels or 0) + Decimal(loyer_futur or 0)) * ponderation / 100)
    revenus_retenus = revenus + loyers_retenus
    duree_mois = int(duree_annees) * 12

    disponible = arrondi(revenus_retenus * taux_endettement / 100 - autres_credits)
    capital = Decimal(0)
    simulation = None
    if disponible > 0:
        capital = (disponible / mensualite_par_euro(taux, duree_mois, taux_assurance))
        capital = (capital / PAS_CAPITAL).quantize(EURO, rounding=ROUND_DOWN) * PAS_CAPITAL
        if capital > 0:
            simulation = pret.simuler(capital, taux, duree_mois, taux_assurance or 0, pret.ASSURANCE_INITIAL)
            # arrondis au centime : on ne dépasse jamais la mensualité disponible
            while simulation.mensualite_totale > disponible and capital > PAS_CAPITAL:
                capital -= PAS_CAPITAL
                simulation = pret.simuler(capital, taux, duree_mois, taux_assurance or 0, pret.ASSURANCE_INITIAL)

    apport = Decimal(apport or 0)
    budget = capital + apport
    prix = prix_accessible(budget, type_bien, departement, primo_accedant) if budget > 0 else Decimal(0)
    frais = notaire.calculer(prix, type_bien, departement, primo_accedant).total if prix else Decimal(0)
    actuel = arrondi(autres_credits * 100 / revenus_retenus) if autres_credits and revenus_retenus else None
    return Capacite(revenus=revenus, loyers_retenus=loyers_retenus, revenus_retenus=revenus_retenus,
                    autres_credits=autres_credits, taux_endettement=taux_endettement,
                    mensualite_max=max(disponible, Decimal(0)), capital=capital, simulation=simulation,
                    apport=apport, budget=budget, prix=prix, frais_notaire=frais, duree_mois=duree_mois,
                    endettement_actuel=actuel)
