"""Rentabilité d'un investissement locatif (immeuble ou appartement, de 1 à 20 lots).

Reprend le fichier Excel « Simulateur invest » (feuilles Descriptif, Coûts et rendement, Notaire, Amortissement,
Fiscalité, SCI) en corrigeant ce qui y était cassé ou daté :
- frais de notaire : simulateur de l'appli (droits 2026 par département) ;
- impôt sur le revenu : barème 2026 avec plafonnement du quotient familial ;
- meublé au réel (LMNP) et SCI à l'IS : amortissements par composants (cassés dans l'Excel) ;
- micro-foncier refusé au-delà de 15 000 € de loyers, micro-BIC au-delà de 83 600 € (revenus 2026) ;
- IS : 15 % jusqu'à 42 500 € de bénéfice, 25 % au-delà ;
- projection année par année (prêt, indexation, reports de déficits et d'amortissements) : l'année 1 seule trompe
  (travaux déduits d'un coup en location nue, intérêts qui baissent, amortissements qui s'arrêtent).

Les calculs sont faits en nombres à virgule (float) : c'est une simulation (arrondie à l'euro à l'affichage),
avec de nombreuses itérations pour la recherche du prix cible.

À METTRE À JOUR chaque année : BAREME_IR, PLAFOND_QF (loi de finances), et si besoin les taux de prélèvements sociaux
(17,2 % sur les revenus fonciers, 18,6 % sur les BIC du meublé et les dividendes depuis la LFSS 2026) et le PFU.
"""
from dataclasses import asdict, dataclass, field, fields
from decimal import Decimal

from . import notaire

MISE_A_JOUR = "barème de l'impôt 2026 (revenus 2025)"

# Impôt sur le revenu : (plafond de la tranche, taux en %), par part
BAREME_IR = [(11600, 0), (29579, 11), (84577, 30), (181917, 41), (None, 45)]
PLAFOND_QF = 1807               # avantage maximal par demi-part au-delà des parts de base
PLAFOND_DEFICIT_FONCIER = 10700  # déficit (hors intérêts) imputable sur le revenu global
# plafond doublé pour une rénovation énergétique qui fait passer le logement de E, F ou G à A, B, C ou D,
# dépenses payées du 1er janvier 2026 au 31 décembre 2027 (décret n° 2026-1062 du 17 novembre 2026)
PLAFOND_DEFICIT_FONCIER_ENERGIE = 21400
DUREE_REPORT_DEFICIT = 10        # déficits fonciers et du meublé : reportables 10 ans
MICRO_FONCIER = 15000
ABATTEMENT_MICRO_FONCIER = 30
MICRO_BIC = 83600                # revenus 2026 (77 700 € jusqu'aux revenus 2025)
ABATTEMENT_MICRO_BIC = 50
IS_SEUIL_TAUX_REDUIT = 42500
IS_TAUX_REDUIT, IS_TAUX_NORMAL = 15, 25
TAUX_PS_FONCIER = 17.2           # revenus fonciers : hors hausse de CSG de la LFSS 2026
TAUX_PS_BIC = 18.6               # meublé (BIC non professionnels) : CSG à 10,6 % depuis la LFSS 2026
TAUX_PFU = 31.4                  # dividendes : 12,8 % d'impôt + 18,6 % de prélèvements sociaux
ANCIEN_PFU = 30                  # ancienne valeur par défaut, remplacée à la lecture des simulations enregistrées
HORIZON = 20                     # années projetées
ANNEES_MOYENNE = 10              # le cash-flow moyen (et « le meilleur » régime) se juge sur 10 ans

# Dispositif Jeanbrun (statut du bailleur privé, art. 31 CGI modifié par la loi de finances 2026, achats du 21/02/2026
# au 31/12/2028) : amortissement de 80 % du prix (+ travaux dans l'ancien), location nue à loyer plafonné pendant 9 ans.
JEANBRUN_NIVEAUX = [("intermediaire", "Intermédiaire"), ("social", "Social"), ("tres_social", "Très social")]
JEANBRUN_TAUX = {"intermediaire": (3.5, 3.0), "social": (4.5, 3.5), "tres_social": (5.5, 4.0)}  # (neuf, ancien) en %
JEANBRUN_PLAFOND = {"intermediaire": 8000, "social": 10000, "tres_social": 12000}  # par an et par foyer, tous logements
JEANBRUN_PART_AMORTISSABLE = 80   # % du prix hors frais : le reste est réputé être le terrain
JEANBRUN_TRAVAUX_MIN = 30         # ancien : travaux d'au moins 30 % du prix
JEANBRUN_ZONES = [("", "Non renseignée"), ("Abis", "A bis"), ("A", "A"), ("B1", "B1"), ("B2C", "B2 ou C")]
# loyer intermédiaire indicatif (€/m², Les clés de la banque, 2026) ; social ≈ −15 %, très social ≈ −30 %
JEANBRUN_LOYER_INDICATIF = {"A": 14.50, "B1": 11.70}
JEANBRUN_DECOTE_NIVEAU = {"intermediaire": 1.0, "social": 0.85, "tres_social": 0.70}
JEANBRUN_TYPES_LOGEMENT = {"studio", "t1", "t2", "t3", "t4", "t5"}

# Frais d'agence : qui les paie, et s'ils sont compris dans le prix. À la charge de l'acquéreur (mandat et acte le
# disent), ils sortent de la base des droits même compris dans le prix affiché ; à la charge du vendeur, ils restent
# dans la base (BOI-ENR-DMTOM-10-20-10, § 60 et 70).
CHARGES_AGENCE = [
    ("acquereur", "Vous, en plus du prix"),
    ("acquereur_inclus", "Vous, compris dans le prix (FAI)"),
    ("vendeur", "Le vendeur, compris dans le prix"),
]

TYPES_LOT = [
    ("studio", "Studio"), ("t1", "T1"), ("t2", "T2"), ("t3", "T3"), ("t4", "T4"), ("t5", "T5 et +"),
    ("maison", "Maison"), ("local", "Local commercial"), ("parking", "Parking / box"), ("cave", "Cave"),
]
NOMS_TYPES = dict(TYPES_LOT)
ETAGES = ["RDC", "1er", "2e", "3e", "4e et +", "Sous-sol"]
SITUATIONS = [("couple", "Marié ou pacsé"), ("seul", "Célibataire, divorcé, veuf")]
MAX_LOTS = 20
MAX_ASSOCIES = 4

# Composants du bâti (hors terrain) : (libellé, part en %, durée en années). Repris de l'Excel.
COMPOSANTS = [
    ("Gros œuvre", 40, 50),
    ("Façade et étanchéité", 20, 20),
    ("Installations techniques", 20, 20),
    ("Agencements", 20, 5),
]


# Chiffrage des travaux : (poste, mode, unité, coût selon le niveau [rafraîchissement, rénovation, lourde], quantité)
# Valeurs de départ indicatives (TTC), à ajuster ; mode : m2 (coût × surface du lot), unite, forfait, devis.
NIVEAUX_RENOVATION = ["Rafraîchissement", "Rénovation", "Rénovation lourde"]
MODES_TRAVAUX = [("m2", "au m²"), ("unite", "à l'unité"), ("forfait", "forfait"), ("devis", "devis")]
POSTES_LOT = [
    ("Électricité", "m2", "€/m²", (20, 90, 130), None),
    ("Plomberie", "m2", "€/m²", (0, 40, 70), None),
    ("Placo, cloisons, isolation", "m2", "€/m²", (0, 45, 90), None),
    ("Peinture", "m2", "€/m²", (25, 35, 40), None),
    ("Sols", "m2", "€/m²", (20, 50, 70), None),
    ("Menuiseries (fenêtres)", "unite", "€/fenêtre", (0, 900, 900), 2),
    ("Chauffage, eau chaude", "forfait", "€", (0, 2500, 4500), None),
    ("Cuisine", "forfait", "€", (1500, 5000, 8000), None),
    ("Salle de bain", "forfait", "€", (1500, 6000, 9000), None),
]
POSTES_COMMUNS = [
    ("Toiture", "m2", "€/m² de toit", (0, 150, 250), 80),
    ("Façade", "m2", "€/m² de façade", (0, 80, 120), 120),
    ("Cage d'escalier, parties communes", "forfait", "€", (1500, 6000, 12000), None),
    ("Réseaux (eau, électricité)", "forfait", "€", (0, 4000, 8000), None),
]
IMPREVUS_PAR_DEFAUT = 10
# postes cochés « rénovation énergétique » par défaut (repris dans la page DPE du dossier banque)
POSTES_ENERGIE = {"Placo, cloisons, isolation", "Menuiseries (fenêtres)", "Chauffage, eau chaude", "Toiture"}


def chiffrage_par_defaut(communs=False, niveau=1):
    """Lignes de départ d'un chiffrage (un lot, ou les parties communes)."""
    postes = POSTES_COMMUNS if communs else POSTES_LOT
    return {"imprevus": IMPREVUS_PAR_DEFAUT, "lignes": [
        {"poste": nom, "mode": mode, "unite": unite, "prix": prix[niveau], "quantite": qte, "devis": 0, "entreprise": "",
         "agrandissement": False, "energie": nom in POSTES_ENERGIE, "piece": None} for nom, mode, unite, prix, qte in postes]}


@dataclass
class TotalTravaux:
    devis: float = 0
    estime: float = 0
    imprevus: float = 0
    agrandissement: float = 0     # part non déductible en location nue (agrandissement, construction)
    par_poste: dict = field(default_factory=dict)  # poste → (estimé, sur devis)

    @property
    def total(self):
        return self.devis + self.estime + self.imprevus

    @property
    def part_devis(self):
        return self.devis / self.total if self.total else 0


def _f(v):
    try:
        return max(0.0, float(v or 0))
    except (TypeError, ValueError):
        return 0.0


def montant_ligne(ligne, surface):
    mode = ligne.get("mode")
    if mode == "devis":
        return _f(ligne.get("devis"))
    if mode == "m2":
        qte = ligne.get("quantite")
        return _f(ligne.get("prix")) * (_f(qte) if qte not in (None, "") else _f(surface))
    if mode == "unite":
        return _f(ligne.get("prix")) * _f(ligne.get("quantite"))
    return _f(ligne.get("prix"))


def total_chiffrage(detail, surface=0):
    """Total d'un chiffrage : postes sur devis, postes estimés, imprévus (sur les postes estimés seulement)."""
    t = TotalTravaux()
    if not detail:
        return t
    for ligne in detail.get("lignes") or []:
        m = montant_ligne(ligne, surface)
        if not m:
            continue
        poste = (ligne.get("poste") or "Autre").strip()[:80] or "Autre"
        est, dev = t.par_poste.get(poste, (0.0, 0.0))
        if ligne.get("mode") == "devis":
            t.devis += m
            dev += m
        else:
            t.estime += m
            est += m
        t.par_poste[poste] = (est, dev)
        if ligne.get("agrandissement"):
            t.agrandissement += m
    t.imprevus = t.estime * _f(detail.get("imprevus")) / 100
    if t.imprevus:
        t.par_poste["Imprévus"] = (t.imprevus, 0.0)
    return t


# ---------------------------------------------------------------------------------------------------------------------
# Saisie
# ---------------------------------------------------------------------------------------------------------------------

@dataclass
class Lot:
    type: str = "t2"
    surface: float = 0
    etage: str = "RDC"
    meuble: bool = True
    loue: bool = False
    loyer_actuel: float = 0       # hors charges, par mois (si le lot est loué)
    loyer_cible: float = 0        # hors charges, par mois (loyer visé après achat / travaux)
    charges: float = 0            # charges récupérables, par mois
    travaux: float = 0            # montant saisi directement (sans chiffrage détaillé)
    meubles: float = 0
    fin_bail: str = ""
    note: str = ""
    travaux_detail: dict | None = None  # chiffrage par corps de métier (remplace `travaux`)

    @property
    def nom_type(self):
        return NOMS_TYPES.get(self.type, self.type)

    @property
    def chiffrage(self):
        return total_chiffrage(self.travaux_detail, self.surface) if self.travaux_detail else None

    @property
    def montant_travaux(self):
        return self.chiffrage.total if self.travaux_detail else (self.travaux or 0)


@dataclass
class Associe:
    parts: float = 0              # % du capital de la SCI
    revenu_imposable: float = 0
    situation: str = "couple"
    enfants: int = 0


@dataclass
class Parametres:
    nom: str = ""
    adresse: str = ""
    lien_annonce: str = ""
    departement: str = "69"
    lots: list = field(default_factory=list)
    scenario: str = "cible"       # "cible" (loyers visés) ou "actuel" (loyers en place)
    vacance: float = 0            # % de vacance locative
    travaux_communs: dict | None = None  # chiffrage des parties communes et de la toiture
    niveau_renovation: int = 1
    # achat
    prix_affiche: float = 0
    prix: float = 0
    frais_agence: float = 0
    agence_charge: str = "acquereur"   # voir CHARGES_AGENCE
    mobilier_prix: float = 0           # meubles cédés avec le bien, compris dans le prix
    frais_ingenierie: float = 0
    frais_bancaires_pct: float = 0.6   # dossier, courtier : % du prix
    garantie_pct: float = 0.9          # hypothèque ou caution : % du prix
    # financement
    apport_complement: float = 0
    # ce que l'apport paie (le reste est emprunté) ; par défaut : notaire, frais bancaires et garantie, meubles
    apport_notaire: bool = True
    apport_frais_bancaires: bool = True
    apport_meubles: bool = True
    apport_travaux: bool = False
    duree: int = 20
    taux: float = 4.2
    taux_assurance: float = 0.25
    # charges annuelles
    taxe_fonciere: float = 0
    pno: float = 0
    gli_pct: float = 0
    gestion_pct: float = 0
    comptable: float = 0
    charges_non_recup: float = 0
    frais_banque: float = 0
    entretien: float = 0
    mise_en_location: float = 0
    crl: float = 0
    autres_charges: float = 0
    # fiscalité du foyer
    revenu_imposable: float = 0
    situation: str = "couple"
    enfants: int = 0
    regime: str = ""              # régime retenu pour le résumé ("" : le meilleur)
    # SCI
    associes: list = field(default_factory=list)
    distribution_pct: float = 80
    # réglages avancés
    part_terrain: float = 20
    duree_travaux: int = 15
    duree_meubles: int = 5
    duree_frais: int = 10
    taux_ps: float = TAUX_PS_FONCIER
    taux_ps_bic: float = TAUX_PS_BIC
    taux_pfu: float = TAUX_PFU
    indexation_loyers: float = 1.5     # % par an (projection)
    indexation_charges: float = 2.0    # % par an (projection)
    deficit_energie: bool = False      # travaux de rénovation énergétique : déficit imputable jusqu'à 21 400 € l'année 1
    # dispositif Jeanbrun
    jeanbrun_etat: str = "ancien"          # "ancien" (rénové) ou "neuf"
    jeanbrun_niveau: str = "intermediaire"
    jeanbrun_zone: str = ""
    jeanbrun_plafond: float = 0            # plafond de loyer de la commune (€/m²) ; 0 : valeur indicative de la zone
    jeanbrun_autres: float = 0             # amortissement Jeanbrun déjà utilisé par d'autres logements du foyer (€/an)
    # DPE fournis par le vendeur : [{numero, lot (n° du lot à partir de 1, 0 = tout l'immeuble), classe_annoncee, verifie: {…}}]
    dpe: list = field(default_factory=list)

    # --- stockage (JSON) ---
    def en_dict(self):
        return asdict(self)

    @classmethod
    def depuis_dict(cls, donnees):
        donnees = dict(donnees or {})
        noms = {f.name for f in fields(cls)}
        if donnees.get("taux_pfu") == ANCIEN_PFU:
            donnees["taux_pfu"] = TAUX_PFU
        p = cls(**{k: v for k, v in donnees.items() if k in noms and k not in ("lots", "associes")})
        noms_lot = {f.name for f in fields(Lot)}
        p.lots = [Lot(**{k: v for k, v in l.items() if k in noms_lot}) for l in donnees.get("lots") or []]
        noms_assoc = {f.name for f in fields(Associe)}
        p.associes = [Associe(**{k: v for k, v in a.items() if k in noms_assoc}) for a in donnees.get("associes") or []]
        return p


def exemple():
    """Le projet d'Oullins de l'Excel : 3 T1 meublés, 190 000 €. Sert de démonstration sur la page publique."""
    lots = [Lot("t1", 24, "1er", True, False, 0, 730, 0, 27000, 6800),
            Lot("t1", 22, "1er", True, False, 0, 730, 0, 27000, 6800),
            Lot("t1", 22, "1er", True, False, 0, 730, 0, 29000, 7000)]
    return Parametres(nom="Exemple : immeuble de 3 lots", adresse="Grande Rue, 69600 Oullins", departement="69", lots=lots,
                      prix_affiche=199000, prix=190000, frais_ingenierie=11741, taxe_fonciere=900, pno=200, gestion_pct=7,
                      comptable=300, charges_non_recup=600, frais_banque=100, revenu_imposable=72000, situation="couple",
                      enfants=2)


def parametres_par_defaut(lots):
    """Valeurs de départ d'une nouvelle simulation (charges courantes de l'Excel)."""
    return Parametres(lots=lots, taxe_fonciere=0, pno=150 * max(1, len(lots)) if lots else 150, comptable=0,
                      revenu_imposable=0, situation="couple")


# ---------------------------------------------------------------------------------------------------------------------
# Impôt
# ---------------------------------------------------------------------------------------------------------------------

def parts_fiscales(situation, enfants):
    base = 2 if situation == "couple" else 1
    enfants = max(0, int(enfants or 0))
    return base, base + (enfants / 2 if enfants <= 2 else enfants - 1)


def _impot_brut(revenu, parts):
    q = max(0.0, revenu) / parts
    impot, bas = 0.0, 0.0
    for haut, taux in BAREME_IR:
        if q > bas:
            impot += ((q if haut is None else min(q, haut)) - bas) * taux / 100
        if haut is None or q <= haut:
            break
        bas = haut
    return impot * parts


def impot_revenu(revenu, situation="couple", enfants=0):
    """Impôt sur le revenu (barème progressif) avec plafonnement des effets du quotient familial. Sans décote."""
    base, parts = parts_fiscales(situation, enfants)
    plafond = PLAFOND_QF * (parts - base) * 2
    return max(_impot_brut(revenu, parts), _impot_brut(revenu, base) - plafond)


def impot_en_plus(revenu, situation, enfants, base_imposable, base_ps, taux_ps):
    """Impôt dû en plus à cause de l'investissement : IR sur (revenu + base) – IR sur revenu, + prélèvements sociaux."""
    ir = impot_revenu(revenu + base_imposable, situation, enfants) - impot_revenu(revenu, situation, enfants)
    return ir + max(0.0, base_ps) * taux_ps / 100


# ---------------------------------------------------------------------------------------------------------------------
# Résultats
# ---------------------------------------------------------------------------------------------------------------------

def mensualite(capital, taux_mensuel, n):
    if n <= 0:
        return 0.0
    if taux_mensuel == 0:
        return capital / n
    return capital * taux_mensuel / (1 - (1 + taux_mensuel) ** -n)


@dataclass
class AnneePret:
    annee: int
    mensualites: float
    interets: float
    capital: float
    assurance: float
    restant: float


@dataclass
class Regime:
    id: str
    nom: str
    eligible: bool = True
    motif: str = ""
    base: float | None = None     # revenu ajouté au revenu imposable (négatif : déficit imputé)
    amortissements: float = 0      # amortissements déduits cette année
    report: float = 0              # déficit ou amortissement reporté sur les années suivantes
    detail: str = ""
    impot: float = 0               # impôt dû en plus, par an
    cash_flow: float = 0           # par mois, après impôt
    renta_nette_nette: float = 0
    manque_loyer: float = 0        # loyers perdus par an (loyers ramenés à un plafond)
    conditions: list = field(default_factory=list)  # [(état, texte)] : "ok", "ko" ou "verifier"
    annees: list = field(default_factory=list)      # [AnneeRegime] sur l'horizon de projection
    cash_flow_moyen: float = 0     # par mois, après impôt, en moyenne sur les 10 premières années
    impot_moyen: float = 0         # par an, en moyenne sur les 10 premières années
    interets_deduits: float = 0    # intérêts + frais d'emprunt déduits l'année 1 (0 au micro)

    @property
    def cash_flow_cumule(self):
        return sum(a.cash_flow for a in self.annees)

    @property
    def conditions_ko(self):
        return [t for e, t in self.conditions if e == "ko"]


@dataclass
class LigneLot:
    numero: int
    lot: Lot
    loyer: float
    part_prix: float
    prix_revient: float
    travaux: float = 0            # travaux du lot + sa part des parties communes

    @property
    def loyer_m2(self):
        return self.loyer / self.lot.surface if self.lot.surface else None

    @property
    def prix_revient_m2(self):
        return self.prix_revient / self.lot.surface if self.lot.surface else None

    @property
    def renta_brute(self):
        return self.loyer * 12 / self.prix_revient if self.prix_revient else None


@dataclass
class Resultat:
    p: Parametres
    surface: float
    loyers_mois: float
    loyers_an: float              # encaissés, après vacance
    travaux: float
    meubles: float
    frais_notaire: float
    frais_bancaires: float
    garantie: float
    cout_total: float
    apport: float
    emprunt: float
    mensualite: float             # hors assurance
    assurance_mois: float
    annees: list
    interets_an1: float
    charges: dict                 # charges annuelles hors intérêts (assurance du prêt comprise)
    charges_total: float
    amortissements: dict
    amortissements_total: float
    cash_flow_avant_impot: float  # par mois
    regimes: list
    lignes_lots: list
    loyers_hc_an: float = 0       # hors charges, après vacance
    alertes: list = field(default_factory=list)   # saisies manquantes ou douteuses
    detail_apport: dict = field(default_factory=dict)   # poste → montant payé par l'apport
    agence_en_plus: float = 0     # frais d'agence payés en plus du prix
    agence_incluse: float = 0     # frais d'agence à votre charge, compris dans le prix (hors base du notaire)
    mobilier_prix: float = 0      # mobilier compris dans le prix (hors base du notaire)
    base_notaire: float = 0       # prix retenu pour les droits et les émoluments
    frais_emprunt: float = 0      # frais bancaires + garantie, déduits l'année 1
    projection: list = field(default_factory=list)  # [Annee] : données communes à tous les régimes
    travaux_communs: float = 0
    travaux_deductibles: float = 0   # en location nue, l'année des travaux
    recap_travaux: dict = field(default_factory=dict)  # corps de métier → (estimé, sur devis)
    travaux_sur_devis: float = 0
    lignes_devis: list = field(default_factory=list)  # postes chiffrés sur devis, avec le lien de la pièce jointe

    @property
    def recap_lignes(self):
        """[(poste, estimé, sur devis, total, part du total)] pour l'affichage."""
        return [(poste, e, d, e + d, (e + d) / self.travaux if self.travaux else 0)
                for poste, (e, d) in self.recap_travaux.items()]

    @property
    def travaux_estimes(self):
        return self.travaux - self.travaux_sur_devis

    @property
    def part_travaux_devis(self):
        return self.travaux_sur_devis / self.travaux if self.travaux else 0

    @property
    def prix(self):
        return self.p.prix

    @property
    def negociation(self):
        return self.p.prix / self.p.prix_affiche - 1 if self.p.prix_affiche else None

    @property
    def renta_brute(self):
        """Loyers hors charges sur le coût total."""
        return self.loyers_hc_an / self.cout_total if self.cout_total else 0

    @property
    def mensualite_totale(self):
        return self.mensualite + self.assurance_mois

    @property
    def charges_et_interets(self):
        return self.charges_total + self.interets_an1

    @property
    def annees_moyenne(self):
        return min(ANNEES_MOYENNE, len(self.projection)) or ANNEES_MOYENNE

    @property
    def renta_nette(self):
        return (self.loyers_an - self.charges_total - self.interets_an1) / self.cout_total if self.cout_total else 0

    @property
    def cout_m2(self):
        return self.cout_total / self.surface if self.surface else None

    @property
    def prix_m2(self):
        return self.p.prix / self.surface if self.surface else None

    @property
    def cout_credit(self):
        return sum(a.interets + a.assurance for a in self.annees)

    @property
    def cash_flow_avant_impot_an(self):
        return self.cash_flow_avant_impot * 12

    @property
    def eligibles(self):
        return [r for r in self.regimes if r.eligible]

    @property
    def meilleur(self):
        """Le régime au meilleur cash-flow moyen sur 10 ans (l'année 1 seule favorise trop la location nue au réel,
        qui déduit tous les travaux d'un coup)."""
        return max(self.eligibles, key=lambda r: r.cash_flow_moyen) if self.eligibles else None

    @property
    def retenu(self):
        return next((r for r in self.eligibles if r.id == self.p.regime), None) or self.meilleur

    @property
    def jeanbrun(self):
        return next((g for g in self.regimes if g.id == "jeanbrun"), None)

    @property
    def lots_mixtes(self):
        return len({l.meuble for l in self.p.lots}) > 1


def loyer_hc_lot(lot, scenario):
    """Loyer hors charges par mois. Loyer cible non saisi : le loyer actuel du lot loué."""
    actuel = (lot.loyer_actuel if lot.loue else 0) or 0
    if scenario == "cible":
        return (lot.loyer_cible or 0) if (lot.loyer_cible or 0) > 0 else actuel
    return actuel


def charges_lot(lot, scenario):
    """Charges récupérables encaissées : seulement si le lot a un loyer (un lot vide ne rembourse rien)."""
    return (lot.charges or 0) if loyer_hc_lot(lot, scenario) else 0


def loyer_lot(lot, scenario):
    """Loyer charges comprises, par mois."""
    return loyer_hc_lot(lot, scenario) + charges_lot(lot, scenario)


def frais_notaire(prix, departement, mobilier=0):
    """Frais de notaire sur un prix net vendeur (hors frais d'agence de l'acquéreur), mobilier déduit de la base."""
    if prix <= 0:
        return 0.0
    dep = departement if departement in notaire.NOMS_DEPARTEMENTS else "69"
    return float(notaire.calculer(Decimal(str(round(prix, 2))), notaire.ANCIEN, dep,
                                  mobilier=Decimal(str(round(max(0.0, mobilier or 0), 2)))).total)


def decomposer_prix(p):
    """(frais d'agence compris dans le prix et payés par vous, mobilier compris dans le prix, prix du seul immeuble).
    Le prix du seul immeuble est la base des frais de notaire et des amortissements du bâti."""
    prix = p.prix or 0
    agence = min(p.frais_agence or 0, prix) if p.agence_charge == "acquereur_inclus" else 0.0
    mobilier = min(p.mobilier_prix or 0, prix - agence)
    return agence, mobilier, prix - agence - mobilier


def prix_effectif(p):
    """Prix proposé, ou le prix affiché quand le prix proposé n'est pas saisi."""
    return p.prix if (p.prix or 0) > 0 else (p.prix_affiche or 0)


LOYER_M2_MINI = 4    # €/m²/mois : en dessous, le loyer saisi est sans doute annuel, au m², ou une faute de frappe
LOYER_MINI = 100     # €/mois pour un logement


def alertes_saisie(p):
    """Saisies qui faussent les résultats, à signaler au-dessus des chiffres."""
    euros = lambda v: f"{v:,.0f} €".replace(",", "\u202f")
    alertes = []
    if prix_effectif(p) <= 0:
        alertes.append("Saisissez le prix d'achat (bloc « L'achat ») : sans prix, le coût, les frais de notaire et le prêt "
                       "restent à 0 €.")
    elif (p.prix or 0) <= 0:
        alertes.append(f"Prix proposé non saisi : le calcul prend le prix affiché ({euros(p.prix_affiche)}).")
    if not any(loyer_hc_lot(l, p.scenario) for l in p.lots):
        alertes.append("Aucun loyer : saisissez le loyer " + ("cible" if p.scenario == "cible" else "actuel")
                       + " de chaque lot, par mois et hors charges.")
    for i, l in enumerate(p.lots, 1):
        loyer = loyer_hc_lot(l, p.scenario)
        if not loyer or l.type in ("parking", "cave"):
            continue
        par_m2 = loyer / l.surface if l.surface else None
        if loyer < LOYER_MINI or (par_m2 is not None and par_m2 < LOYER_M2_MINI):
            detail = f" ({par_m2:.1f} €/m²)".replace(".", ",") if par_m2 is not None else ""
            alertes.append(f"Lot {i:03d} : loyer de {euros(loyer)} par mois{detail}, est-ce bien le loyer mensuel "
                           "hors charges ?")
    return alertes


def simuler(p, prix=None):
    """Calcule toute la simulation. `prix` remplace le prix proposé (courbe et prix cible) ; sans prix proposé,
    le prix affiché sert de prix d'achat."""
    alertes = alertes_saisie(p) if prix is None else []
    if prix is None and (p.prix or 0) <= 0 and (p.prix_affiche or 0) > 0:
        prix = p.prix_affiche
    if prix is not None:
        p = Parametres.depuis_dict({**p.en_dict(), "prix": prix})
    lots = p.lots
    surface = sum(l.surface or 0 for l in lots)
    loyers_mois = sum(loyer_lot(l, p.scenario) for l in lots)
    occupation = 1 - (p.vacance or 0) / 100
    L = loyers_mois * 12 * occupation
    L_hc = sum(loyer_hc_lot(l, p.scenario) for l in lots) * 12 * occupation
    # charges récupérables : le propriétaire les paie toute l'année, les locataires les remboursent (sauf vacance)
    recup = sum(charges_lot(l, p.scenario) for l in lots) * 12
    communs = total_chiffrage(p.travaux_communs) if p.travaux_communs else None
    travaux_communs = communs.total if communs else 0.0
    travaux = sum(l.montant_travaux for l in lots) + travaux_communs
    # travaux déductibles en location nue (année des travaux) : tout sauf l'agrandissement
    agrandissement = sum(l.chiffrage.agrandissement for l in lots if l.travaux_detail) + (communs.agrandissement if communs else 0)
    travaux_deductibles = max(0.0, travaux - agrandissement)
    meubles = sum(l.meubles or 0 for l in lots)
    agence_incluse, mobilier, prix_immeuble = decomposer_prix(p)
    # frais d'agence payés par vous : en plus du prix, ou compris dedans ; ceux du vendeur sont dans le prix
    agence_en_plus = (p.frais_agence or 0) if p.agence_charge not in ("acquereur_inclus", "vendeur") else 0.0
    agence_acquereur = agence_en_plus + agence_incluse
    f_not = frais_notaire(p.prix - agence_incluse, p.departement, mobilier)
    f_banc = p.prix * (p.frais_bancaires_pct or 0) / 100
    garantie = p.prix * (p.garantie_pct or 0) / 100
    total = p.prix + agence_en_plus + p.frais_ingenierie + f_not + travaux + meubles + f_banc + garantie
    detail_apport = {
        "Frais de notaire": f_not if p.apport_notaire else 0.0,
        "Frais bancaires et garantie": f_banc + garantie if p.apport_frais_bancaires else 0.0,
        "Meubles": meubles if p.apport_meubles else 0.0,
        "Travaux": travaux if p.apport_travaux else 0.0,
        "Apport complémentaire": p.apport_complement or 0.0,
    }
    detail_apport = {k: float(v) for k, v in detail_apport.items() if v}
    apport = min(total, sum(detail_apport.values()))
    emprunt = max(0.0, total - apport)

    n = max(1, int(p.duree or 0) * 12)
    tm = (p.taux or 0) / 100 / 12
    mens = mensualite(emprunt, tm, n)
    ass_mois = emprunt * (p.taux_assurance or 0) / 100 / 12
    annees, crd = [], emprunt
    for a in range(1, n // 12 + 1):
        interets = capital = 0.0
        for _ in range(12):
            i = crd * tm
            interets += i
            capital += mens - i
            crd -= mens - i
        annees.append(AnneePret(a, mens * 12, interets, capital, ass_mois * 12, max(0.0, crd)))
    I = annees[0].interets if annees else 0.0

    charges = {
        "Assurance du prêt": ass_mois * 12,
        "Charges récupérables (payées puis remboursées par les locataires)": recup,
        "Taxe foncière": p.taxe_fonciere,
        "Assurance propriétaire (PNO)": p.pno,
        "Assurance loyers impayés": L * (p.gli_pct or 0) / 100,
        "Gestion par une agence": L * (p.gestion_pct or 0) / 100,
        "Comptable": p.comptable,
        "Charges non récupérables": p.charges_non_recup,
        "Frais de banque": p.frais_banque,
        "Entretien chaudière": p.entretien,
        "Mise en location": p.mise_en_location,
        "Contribution sur les revenus locatifs (CRL)": p.crl,
        "Autres charges": p.autres_charges,
    }
    charges = {k: float(v or 0) for k, v in charges.items()}
    C = sum(charges.values())
    cf_avant = (L - C) / 12 - mens
    # frais de dossier, courtier et garantie : frais d'emprunt, déduits l'année 1 avec les intérêts dans tous les
    # régimes au réel (ligne 250 de la 2044, charges financières en meublé et en société)
    frais_emprunt = f_banc + garantie

    # amortissements (meublé au réel, SCI à l'IS) : (libellé, montant par an, durée)
    bati = prix_immeuble * (1 - (p.part_terrain or 0) / 100)
    postes = [(f"Bâti · {lib.lower()} ({part} % sur {duree} ans)", bati * part / 100 / duree, duree)
              for lib, part, duree in COMPOSANTS]
    frais_achat = agence_acquereur + p.frais_ingenierie + f_not
    meubles_amort = meubles + mobilier   # le mobilier compris dans le prix s'amortit comme les meubles achetés
    d_frais, d_trav, d_meub = max(1, p.duree_frais or 1), max(1, p.duree_travaux or 1), max(1, p.duree_meubles or 1)
    if frais_achat:
        postes.append((f"Frais d'achat (sur {d_frais} ans)", frais_achat / d_frais, d_frais))
    if travaux:
        postes.append((f"Travaux (sur {d_trav} ans)", travaux / d_trav, d_trav))
    if meubles_amort:
        postes.append((f"Meubles (sur {d_meub} ans)", meubles_amort / d_meub, d_meub))
    amort = {lib: v for lib, v, _ in postes}
    A = sum(amort.values())

    base_annees = _annees_projection(p, L_hc, recup, charges, annees, mens, frais_emprunt, postes,
                                     travaux_deductibles)
    regimes = _regimes(p, base_annees, total, lots, travaux_deductibles, travaux)

    lignes = []
    for i, l in enumerate(lots, 1):
        prorata = (l.surface or 0) / surface if surface else 0
        part = p.prix * prorata
        lignes.append(LigneLot(i, l, loyer_lot(l, p.scenario), part,
                               part + l.montant_travaux + travaux_communs * prorata + (l.meubles or 0),
                               l.montant_travaux + travaux_communs * prorata))

    # récapitulatif des travaux par corps de métier
    recap = {}
    for chiffrage in [l.chiffrage for l in lots if l.travaux_detail] + ([communs] if communs else []):
        for poste, (est, dev) in chiffrage.par_poste.items():
            e, d = recap.get(poste, (0.0, 0.0))
            recap[poste] = (e + est, d + dev)
    sans_detail = sum(l.travaux or 0 for l in lots if not l.travaux_detail)
    if sans_detail and recap:
        e, d = recap.get("Saisi sans détail", (0.0, 0.0))
        recap["Saisi sans détail"] = (e + sans_detail, d)
    devis_total = sum(d for _, d in recap.values())
    lignes_devis = []
    sources = [(f"Lot {i + 1:03d}", l.travaux_detail) for i, l in enumerate(lots)] + [("Parties communes", p.travaux_communs)]
    for lieu, detail in sources:
        for ligne in (detail or {}).get("lignes") or []:
            if ligne.get("mode") == "devis" and _f(ligne.get("devis")):
                lignes_devis.append({"lieu": lieu, "poste": ligne.get("poste") or "Autre",
                                     "entreprise": ligne.get("entreprise") or "", "montant": _f(ligne.get("devis")),
                                     "piece_url": ligne.get("piece_url") or "", "piece_nom": ligne.get("piece_nom") or ""})

    return Resultat(p=p, alertes=alertes, surface=surface, loyers_mois=loyers_mois, loyers_an=L, loyers_hc_an=L_hc,
                    frais_emprunt=frais_emprunt, projection=base_annees, travaux=travaux, meubles=meubles,
                    detail_apport=detail_apport, agence_en_plus=agence_en_plus, agence_incluse=agence_incluse, mobilier_prix=mobilier,
                    base_notaire=max(0.0, p.prix - agence_incluse - mobilier),
                    frais_notaire=f_not, frais_bancaires=f_banc, garantie=garantie, cout_total=total, apport=apport,
                    emprunt=emprunt, mensualite=mens, assurance_mois=ass_mois, annees=annees, interets_an1=I,
                    charges=charges, charges_total=C, amortissements=amort, amortissements_total=A,
                    cash_flow_avant_impot=cf_avant, regimes=regimes, lignes_lots=lignes, travaux_communs=travaux_communs,
                    travaux_deductibles=travaux_deductibles, recap_travaux=recap, travaux_sur_devis=devis_total,
                    lignes_devis=lignes_devis)


def _foncier_reel(L, C, I):
    """Résultat foncier au réel : (base imposable, déficit reporté). Le déficit hors intérêts s'impute sur le revenu
    global dans la limite de 10 700 € ; les intérêts ne s'imputent que sur les revenus fonciers."""
    resultat = L - C - I
    if resultat >= 0:
        return resultat, 0.0
    hors_interets = max(0.0, C - max(0.0, L - I))
    impute = min(hors_interets, PLAFOND_DEFICIT_FONCIER)
    return -impute, -resultat - impute


def _bic_reel(L, C, I, A):
    """Meublé au réel : les amortissements ne peuvent pas créer de déficit ; l'excédent est reporté.
    Un déficit (hors amortissements) ne s'impute que sur les revenus de location meublée : base 0 cette année."""
    avant = L - C - I
    if avant <= 0:
        return 0.0, 0.0, -avant + A
    deduits = min(A, avant)
    return avant - deduits, deduits, A - deduits


def plafond_loyer_jeanbrun(p):
    """Plafond de loyer hors charges (€/m²) retenu pour le dispositif Jeanbrun, ou None s'il est inconnu."""
    if p.jeanbrun_plafond:
        return p.jeanbrun_plafond
    base = JEANBRUN_LOYER_INDICATIF.get(p.jeanbrun_zone)
    return round(base * JEANBRUN_DECOTE_NIVEAU.get(p.jeanbrun_niveau, 1), 2) if base else None


def _jeanbrun(p, lots, travaux):
    """Régime Jeanbrun : conditions vérifiables sur la simulation, puis calcul avec les loyers ramenés au plafond."""
    niveau = p.jeanbrun_niveau if p.jeanbrun_niveau in JEANBRUN_TAUX else "intermediaire"
    neuf = p.jeanbrun_etat == "neuf"
    conditions, bloquant = [], ""
    euros = lambda v: f"{v:,.0f} €".replace(",", "\u202f")

    meubles = [i for i, l in enumerate(lots) if l.meuble]
    if meubles:
        bloquant = bloquant or "Lots meublés : location nue seulement"
        conditions.append(("ko", f"Location nue : {len(meubles)} lot(s) en meublé. Le dispositif ne vise que la location nue, "
                                 "sans cumul avec le LMNP."))
    else:
        conditions.append(("ok", "Location nue de tous les lots."))
    maisons = [l for l in lots if l.type == "maison"]
    autres = [l for l in lots if l.type not in JEANBRUN_TYPES_LOGEMENT | {"maison", "parking", "cave"}]
    if maisons:
        bloquant = bloquant or "Maison : appartements seulement"
        conditions.append(("ko", "Appartement en immeuble collectif : les maisons individuelles sont exclues."))
    elif autres:
        bloquant = bloquant or "Local commercial : logements seulement"
        conditions.append(("ko", "Logements seulement : un local commercial n'ouvre pas droit au dispositif."))
    else:
        conditions.append(("ok", "Appartements en immeuble collectif."))
    if neuf:
        conditions.append(("verifier", "Logement acquis neuf ou en VEFA."))
    else:
        mini = p.prix * JEANBRUN_TRAVAUX_MIN / 100
        if travaux < mini:
            bloquant = bloquant or f"Travaux sous {JEANBRUN_TRAVAUX_MIN} % du prix"
            conditions.append(("ko", f"Travaux d'au moins {JEANBRUN_TRAVAUX_MIN} % du prix ({euros(mini)}) : "
                                     f"{euros(travaux)} prévus. Il manque {euros(mini - travaux)}."))
        else:
            conditions.append(("ok", f"Travaux d'au moins {JEANBRUN_TRAVAUX_MIN} % du prix : {euros(travaux)} prévus "
                                     f"pour {euros(mini)} demandés (réhabilitation lourde, à faire attester)."))

    # loyers : chaque logement sous le plafond (loyer hors charges, € par m² de surface)
    plafond = plafond_loyer_jeanbrun(p)
    manque_mois = 0.0
    if plafond:
        trop = []
        for i, l in enumerate(lots):
            if l.type not in JEANBRUN_TYPES_LOGEMENT:
                continue
            loyer = loyer_hc_lot(l, p.scenario)
            maxi = plafond * (l.surface or 0)
            if loyer > maxi + 0.5:
                trop.append(f"lot {i + 1:03d} : {euros(loyer)} pour {euros(maxi)} au plus")
                manque_mois += loyer - maxi
        pl = f"{plafond:.2f}".rstrip("0").rstrip(".").replace(".", ",")
        source = "saisi" if p.jeanbrun_plafond else "indicatif de la zone, à vérifier pour la commune"
        if trop:
            conditions.append(("ko", f"Loyer sous le plafond de {pl} €/m² ({source}) : " + " ; ".join(trop)
                               + ". Le calcul retient les loyers ramenés au plafond."))
        else:
            conditions.append(("ok", f"Loyers sous le plafond de {pl} €/m² ({source})."))
    else:
        conditions.append(("verifier", "Loyer sous le plafond de la commune : choisissez la zone ou saisissez le plafond."))
    manque = manque_mois * 12 * (1 - (p.vacance or 0) / 100)

    conditions += [
        ("verifier", "Achat entre le 21 février 2026 et le 31 décembre 2028."),
        ("verifier", "Bail signé dans les 12 mois suivant l'achat ou la fin des travaux, en résidence principale du locataire."),
        ("verifier", "Location pendant 9 ans au moins : une sortie anticipée réintègre tous les amortissements déduits."),
        ("verifier", "Locataire sous les plafonds de ressources, ni membre du foyer ni parent ou allié jusqu'au 2e degré."),
        ("verifier", "Détention en direct ou en SCI à l'IR (pas de SCI à l'IS), sans cumul avec Denormandie, Malraux ou "
                     "Loc'Avantages."),
    ]

    taux = JEANBRUN_TAUX[niveau][0 if neuf else 1]
    base_amort = decomposer_prix(p)[2] * JEANBRUN_PART_AMORTISSABLE / 100 + (0 if neuf else travaux)
    plafond_an = max(0.0, JEANBRUN_PLAFOND[niveau] - (p.jeanbrun_autres or 0))
    amort = min(base_amort * taux / 100, plafond_an)
    detail = [f"{taux:g} % de {euros(base_amort)}".replace(".", ","), f"plafond {euros(JEANBRUN_PLAFOND[niveau])} par foyer"]
    if p.jeanbrun_autres:
        detail.append(f"dont {euros(p.jeanbrun_autres)} déjà pris par vos autres logements")
    if manque:
        detail.append(f"loyers ramenés au plafond : {euros(manque)} de moins par an")
    return Regime("jeanbrun", "Location nue · dispositif Jeanbrun", eligible=not bloquant, motif=bloquant,
                  amortissements=amort, detail=" · ".join(detail), manque_loyer=manque, conditions=conditions)


# ---------------------------------------------------------------------------------------------------------------------
# Projection année par année
# ---------------------------------------------------------------------------------------------------------------------

@dataclass
class Annee:
    """Données d'une année, communes à tous les régimes."""
    annee: int
    loyers: float          # encaissés charges comprises (après vacance)
    loyers_hc: float       # encaissés hors charges (micro-foncier)
    charges: float         # charges annuelles hors intérêts, assurance du prêt comprise
    interets: float
    frais_emprunt: float   # année 1 seulement
    travaux: float         # travaux déductibles en location nue : année 1 seulement
    amortissements: float  # meublé au réel et SCI à l'IS : les composants s'arrêtent à la fin de leur durée
    pret: float            # mensualités de l'année hors assurance (capital + intérêts)
    restant: float         # capital restant dû en fin d'année
    indice_loyers: float = 1.0

    @property
    def cash_flow_avant_impot(self):
        return self.loyers - self.charges - self.pret

    @property
    def financier(self):
        """Intérêts et frais d'emprunt : déductibles, mais ne s'imputent que sur les loyers en location nue."""
        return self.interets + self.frais_emprunt


@dataclass
class AnneeRegime:
    annee: int
    loyers: float
    charges: float
    interets: float
    amortissements: float  # déduits cette année (meublé, IS, Jeanbrun)
    base: float | None     # revenu imposé (négatif : déficit imputé sur le revenu global) ; None pour l'IS
    impot: float
    cash_flow: float       # par an, après impôt
    report: float          # déficits et amortissements en stock à la fin de l'année

    @property
    def cash_flow_mois(self):
        return self.cash_flow / 12


def _annees_projection(p, L_hc, recup_paye, charges, annees_pret, mens, frais_emprunt, postes_amort, travaux_deductibles):
    """Loyers indexés, charges indexées, intérêts du tableau du prêt, amortissements par composant."""
    il, ic = (p.indexation_loyers or 0) / 100, (p.indexation_charges or 0) / 100
    occupation = 1 - (p.vacance or 0) / 100
    assurance = charges.get("Assurance du prêt", 0)
    pct = ((p.gli_pct or 0) + (p.gestion_pct or 0)) / 100   # GLI et agence : en % des loyers encaissés
    fixes = sum(charges.values()) - assurance - (L_hc + recup_paye * occupation) * pct   # récupérables comprises
    duree_pret = len(annees_pret)
    horizon = max(HORIZON, min(duree_pret, 30))
    res = []
    for k in range(1, horizon + 1):
        fl, fc = (1 + il) ** (k - 1), (1 + ic) ** (k - 1)
        a = annees_pret[k - 1] if k <= duree_pret else None
        lhc, rec = L_hc * fl, recup_paye * occupation * fc
        res.append(Annee(
            annee=k, loyers=lhc + rec, loyers_hc=lhc, charges=fixes * fc + (lhc + rec) * pct + (assurance if a else 0.0),
            interets=a.interets if a else 0.0, frais_emprunt=frais_emprunt if k == 1 else 0.0,
            travaux=travaux_deductibles if k == 1 else 0.0,
            amortissements=sum(v for _, v, d in postes_amort if d >= k),
            pret=a.mensualites if a else 0.0, restant=a.restant if a else 0.0, indice_loyers=fl))
    return res


class _Foncier:
    """Résultat foncier au réel d'un contribuable, avec ses déficits reportés (10 ans, imputés sur les plus anciens)."""

    def __init__(self, energie=False):
        self.reports, self.energie = [], energie

    @property
    def stock(self):
        return sum(m for _, m in self.reports)

    def annee(self, k, recettes, charges, financier):
        """Base imposée de l'année : positive, ou négative pour le déficit imputé sur le revenu global.
        Le déficit hors intérêts s'impute sur le revenu global jusqu'à 10 700 € (21 400 € l'année de travaux de
        rénovation énergétique) ; les intérêts et le reste ne s'imputent que sur les revenus fonciers des 10 ans suivants."""
        self.reports = [(a, m) for a, m in self.reports if k - a <= DUREE_REPORT_DEFICIT]
        resultat = recettes - charges - financier
        if resultat >= 0:
            base = resultat
            for i, (a, m) in enumerate(self.reports):
                pris = min(m, base)
                base -= pris
                self.reports[i] = (a, m - pris)
            self.reports = [(a, m) for a, m in self.reports if m > 0.005]
            return base
        plafond = PLAFOND_DEFICIT_FONCIER_ENERGIE if (self.energie and k == 1) else PLAFOND_DEFICIT_FONCIER
        hors_interets = max(0.0, charges - max(0.0, recettes - financier))
        impute = min(hors_interets, plafond)
        self.reports.append((k, -resultat - impute))
        return -impute


class _Bic:
    """Meublé au réel : les amortissements ne créent pas de déficit (excédent reporté sans limite de durée) ;
    un déficit hors amortissements ne s'impute que sur les revenus du meublé des 10 années suivantes."""

    def __init__(self):
        self.deficits, self.ard = [], 0.0

    @property
    def stock(self):
        return sum(m for _, m in self.deficits) + self.ard

    def annee(self, k, recettes, charges, amortissements):
        """(base imposée, amortissements déduits)."""
        self.deficits = [(a, m) for a, m in self.deficits if k - a <= DUREE_REPORT_DEFICIT]
        avant = recettes - charges
        if avant <= 0:
            if avant < 0:
                self.deficits.append((k, -avant))
            self.ard += amortissements
            return 0.0, 0.0
        deduits = min(amortissements, avant)
        base = avant - deduits
        self.ard += amortissements - deduits
        for i, (a, m) in enumerate(self.deficits):
            pris = min(m, base)
            base -= pris
            self.deficits[i] = (a, m - pris)
        self.deficits = [(a, m) for a, m in self.deficits if m > 0.005]
        anciens = min(self.ard, base)
        self.ard -= anciens
        return base - anciens, deduits + anciens


def _foncier_reel(L, C, I):
    """Une année isolée de résultat foncier au réel : (base imposable, déficit reporté)."""
    f = _Foncier()
    base = f.annee(1, L, C, I)
    return base, f.stock


def _bic_reel(L, C, I, A):
    """Une année isolée de meublé au réel : (base, amortissements déduits, reporté)."""
    b = _Bic()
    base, deduits = b.annee(1, L, C + I, A)
    return base, deduits, b.stock


def _impot_is(resultat):
    if resultat <= 0:
        return 0.0
    return (min(resultat, IS_SEUIL_TAUX_REDUIT) * IS_TAUX_REDUIT + max(0.0, resultat - IS_SEUIL_TAUX_REDUIT) * IS_TAUX_NORMAL) / 100


def _regimes(p, ans, total, lots, T=0.0, travaux=0.0):
    """Chaque régime, année par année. T : travaux déductibles en location nue (année 1)."""
    R, sit, enf = p.revenu_imposable or 0, p.situation, p.enfants or 0
    ps_f = p.taux_ps if p.taux_ps is not None else TAUX_PS_FONCIER
    ps_b = p.taux_ps_bic if p.taux_ps_bic is not None else TAUX_PS_BIC
    ir = lambda base, revenu=R, s=sit, e=enf: impot_revenu(revenu + base, s, e) - impot_revenu(revenu, s, e)
    euros = lambda v: f"{v:,.0f} €".replace(",", "\u202f")
    a1 = ans[0]
    L1 = a1.loyers
    liste = []

    def projeter(regime, calcul, manque=0.0):
        """calcul(annee) → (base, impot, amortissements déduits, stock reporté). Remplit le régime."""
        for a in ans:
            m = manque * a.indice_loyers
            base, impot, amort, stock = calcul(a, m)
            cf = a.cash_flow_avant_impot - m - impot
            regime.annees.append(AnneeRegime(a.annee, a.loyers - m, a.charges, a.interets, amort, base, impot, cf, stock))
        premiere = regime.annees[0]
        regime.base, regime.impot, regime.report = premiere.base, premiere.impot, premiere.report
        regime.amortissements = premiere.amortissements
        n = min(ANNEES_MOYENNE, len(regime.annees))
        regime.cash_flow_moyen = sum(x.cash_flow for x in regime.annees[:n]) / n / 12
        regime.impot_moyen = sum(x.impot for x in regime.annees[:n]) / n
        regime.cash_flow = premiere.cash_flow / 12
        regime.renta_nette_nette = (premiere.loyers - premiere.charges - premiere.interets - premiere.impot) / total if total else 0
        return regime

    # location nue · micro-foncier : 30 % d'abattement sur les loyers hors charges, rien d'autre ne se déduit
    r = Regime("nu-micro", "Location nue · micro-foncier", eligible=a1.loyers_hc <= MICRO_FONCIER,
               motif="Loyers au-delà de 15 000 € par an")
    def micro_foncier(a, m):
        base = a.loyers_hc * (1 - ABATTEMENT_MICRO_FONCIER / 100)
        return base, ir(base) + base * ps_f / 100, 0.0, 0.0
    liste.append(projeter(r, micro_foncier))

    # location nue · réel : charges, intérêts et frais d'emprunt, travaux l'année 1 ; déficit imputé puis reporté
    def foncier(part=1.0, revenu=R, s=sit, e=enf, energie=p.deficit_energie):
        f = _Foncier(energie)
        def calcul(a, m):
            base = f.annee(a.annee, (a.loyers - m) * part, (a.charges + a.travaux) * part, a.financier * part)
            return base, ir(base, revenu, s, e) + max(0.0, base) * ps_f / 100, 0.0, f.stock
        return calcul
    notes = [f"Intérêts et frais d'emprunt déduits l'année 1 : {euros(a1.financier)}"] if a1.financier else []
    if T:
        notes.append(f"Travaux déduits l'année 1 : {euros(T)}")
    if p.deficit_energie and T:
        notes.append("déficit imputable jusqu'à 21 400 € (rénovation énergétique)")
    r = Regime("nu-reel", "Location nue · réel", detail=" · ".join(notes), interets_deduits=a1.financier)
    liste.append(projeter(r, foncier()))

    # meublé · micro-BIC : 50 % d'abattement sur les loyers charges comprises
    r = Regime("lmnp-micro", "Meublé (LMNP) · micro-BIC", eligible=L1 <= MICRO_BIC,
               motif=f"Loyers au-delà de {euros(MICRO_BIC)} par an")
    def micro_bic(a, m):
        base = a.loyers * (1 - ABATTEMENT_MICRO_BIC / 100)
        return base, ir(base) + base * ps_b / 100, 0.0, 0.0
    liste.append(projeter(r, micro_bic))

    # meublé · réel
    def bic(part=1.0):
        b = _Bic()
        def calcul(a, m):
            base, deduits = b.annee(a.annee, a.loyers * part, (a.charges + a.financier) * part, a.amortissements * part)
            return base, ir(base) + base * ps_b / 100, deduits, b.stock
        return calcul
    r = Regime("lmnp-reel", "Meublé (LMNP) · réel", interets_deduits=a1.financier,
               detail=f"Intérêts et frais d'emprunt déduits l'année 1 : {euros(a1.financier)}" if a1.financier else "")
    liste.append(projeter(r, bic()))

    # SCI à l'IR : résultat foncier réparti entre associés selon leurs parts ; chacun a son plafond de 10 700 €
    associes = [a for a in p.associes if (a.parts or 0) > 0] or [Associe(100, R, sit, enf)]
    pistes = [(foncier((a.parts or 0) / 100, a.revenu_imposable or 0, a.situation, a.enfants or 0), (a.parts or 0) / 100)
              for a in associes]
    def sci_ir(a, m):
        base = impot = stock = 0.0
        for calcul, _ in pistes:
            b, i, _, st = calcul(a, m)
            base, impot, stock = base + b, impot + i, stock + st
        return base, impot, 0.0, stock
    details = list(notes)
    if len(associes) > 1:
        details.append(f"{len(associes)} associés, impôt de chacun selon sa part")
    r = Regime("sci-ir", "SCI à l'IR (location nue)", detail=" · ".join(details), interets_deduits=a1.financier)
    liste.append(projeter(r, sci_ir))

    # SCI à l'IS : la société paie l'IS (déficits reportés sans limite) ; les dividendes supportent la flat tax
    stock_is = [0.0]
    detail_is = {}
    def sci_is(a, m):
        res = a.loyers - a.charges - a.financier - a.amortissements
        if res < 0:
            stock_is[0] += -res
            imposable = 0.0
        else:
            pris = min(stock_is[0], res)
            stock_is[0] -= pris
            imposable = res - pris
        impot_is = _impot_is(imposable)
        dividendes = max(0.0, imposable - impot_is) * (p.distribution_pct or 0) / 100
        if a.annee == 1:
            detail_is.update(is_=impot_is, div=dividendes)
        return None, impot_is + dividendes * (p.taux_pfu or 0) / 100, a.amortissements, stock_is[0]
    r = Regime("sci-is", "SCI à l'IS", interets_deduits=a1.financier)
    projeter(r, sci_is)
    r.detail = f"IS {euros(detail_is['is_'])} + flat tax sur {euros(detail_is['div'])} de dividendes"
    liste.append(r)

    # lots nus et meublés mélangés : chaque lot dans sa catégorie, au réel (charges réparties au prorata des loyers)
    if len({l.meuble for l in lots}) > 1 and L1 > 0:
        loy = sum(loyer_lot(l, p.scenario) for l in lots) or 1
        s_m = sum(loyer_lot(l, p.scenario) for l in lots if l.meuble) / loy
        s_n = 1 - s_m
        surf = sum(l.surface or 0 for l in lots) or 1
        t_nu = T * sum(l.surface or 0 for l in lots if not l.meuble) / surf
        f, b = _Foncier(p.deficit_energie), _Bic()
        def mixte(a, m):
            bn = f.annee(a.annee, a.loyers * s_n, a.charges * s_n + (t_nu if a.annee == 1 else 0), a.financier * s_n)
            bm, ded = b.annee(a.annee, a.loyers * s_m, (a.charges + a.financier) * s_m, a.amortissements * s_m)
            impot = ir(bn + bm) + max(0.0, bn) * ps_f / 100 + bm * ps_b / 100
            return bn + bm, impot, ded, f.stock + b.stock
        r = Regime("mixte", "Votre répartition : nus au réel + meublés en LMNP réel", interets_deduits=a1.financier,
                   detail=f"{s_n:.0%} des loyers en location nue, {s_m:.0%} en meublé".replace("%", " %"))
        liste.insert(0, projeter(r, mixte))

    # Jeanbrun : location nue au réel, loyers ramenés au plafond, amortissement annuel à la place des travaux
    r = _jeanbrun(p, lots, travaux)
    f_j = _Foncier()
    amort_j = r.amortissements
    def jeanbrun(a, m):
        base = f_j.annee(a.annee, a.loyers - m, a.charges + amort_j, a.financier)
        return base, ir(base) + max(0.0, base) * ps_f / 100, amort_j, f_j.stock
    projeter(r, jeanbrun, manque=r.manque_loyer)
    r.interets_deduits = a1.financier
    liste.insert(liste.index(next(g for g in liste if g.id == "nu-reel")) + 1, r)
    return liste


# ---------------------------------------------------------------------------------------------------------------------
# Prix cible (la macro de l'Excel) et courbe
# ---------------------------------------------------------------------------------------------------------------------

def _cash_flow(p, prix, mode):
    r = simuler(p, prix)
    if mode == "avant":
        return r.cash_flow_avant_impot
    g = next((x for x in r.eligibles if x.id == mode), None) or r.meilleur
    return g.cash_flow if g else r.cash_flow_avant_impot


def bornes_prix(p):
    reference = p.prix_affiche or prix_effectif(p)
    return reference * 0.5, reference * 1.1


def prix_cible(p, cash_flow=0.0, mode="avant"):
    """Prix d'achat qui donne le cash-flow mensuel voulu (avant impôt, ou après impôt dans le régime `mode`).
    Arrondi à la centaine inférieure. None si aucun prix entre 50 % et 110 % du prix affiché ne le donne."""
    bas, haut = bornes_prix(p)
    if haut <= 0 or _cash_flow(p, bas, mode) < cash_flow or _cash_flow(p, haut, mode) > cash_flow:
        return None
    for _ in range(40):
        milieu = (bas + haut) / 2
        if _cash_flow(p, milieu, mode) >= cash_flow:
            bas = milieu
        else:
            haut = milieu
    return int(bas // 100 * 100)


def courbe(p, points=30):
    """Cash-flow mensuel selon le prix d'achat, avant impôt et après impôt pour chaque régime possible."""
    bas, haut = bornes_prix(p)
    if haut <= 0:
        return None
    prix, series = [], {"avant": []}
    for k in range(points + 1):
        x = bas + (haut - bas) * k / points
        r = simuler(p, x)
        prix.append(round(x))
        series["avant"].append(round(r.cash_flow_avant_impot, 1))
        for g in r.regimes:
            series.setdefault(g.id, []).append(round(g.cash_flow, 1) if g.eligible else None)
    noms = {g.id: g.nom for g in simuler(p).regimes}
    return {"prix": prix, "series": series, "noms": noms, "prix_actuel": round(p.prix), "affiche": round(p.prix_affiche or p.prix)}
