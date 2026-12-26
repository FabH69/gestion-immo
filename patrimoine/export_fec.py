"""Export du FEC (fichier des écritures comptables, article A47 A-1 du livre des procédures fiscales) d'un dossier qui
tient une comptabilité d'engagement : LMNP (2031) et sociétés. Le nom propre (2044) et la SCI à l'IR (2072) n'en ont pas.

L'appli ne tient pas de journal « débit / crédit » : elle calcule le compte de résultat et le bilan à partir de ce qui
est saisi (factures, loyers, relevés, prêts, immobilisations, dépôts). L'export traduit ces données en écritures, sans
rien estimer de plus que la plaquette des comptes :
- AN  à-nouveaux : bilan au 31/12 de l'année d'avant (celui de la plaquette), puis affectation du résultat au 1er janvier ;
- AC  achats : une écriture par facture (charge / fournisseur 401), factures non parvenues (408) ;
- VT  ventes : loyers dus non encore payés, courte durée (conciergerie, plateformes), produits saisis en facture ;
- BQ  banque : loyers encaissés, règlements des factures, échéances des prêts, dépôts de garantie, achats d'immobilisations ;
- TVA (société assujettie) : factures hors taxe + TVA déductible (44566, 44562 pour les immobilisations), loyers soumis à
      la TVA hors taxe + TVA collectée (44571), liquidation de chaque déclaration en OD (TVA à décaisser 44551 ou crédit
      44567) et paiements à l'État en BQ ;
- OD  opérations diverses : dotations aux amortissements, ajustements selon le comptable, et en dernier la
      régularisation au bilan de clôture : ce que l'appli ne détaille pas (apports et retraits de l'exploitant ou des
      associés, lignes du relevé non rattachées…) passe au compte de l'exploitant (108) ou aux comptes courants (455).

Contrôles : chaque écriture est équilibrée, les charges et produits retombent sur le compte de résultat de la plaquette
et les soldes des comptes de bilan sur son bilan au 31/12. Le fichier est définitif une fois l'exercice clôturé (date de
validation = date de la clôture) ; avant, il est provisoire."""
import calendar
import re
import unicodedata
from collections import OrderedDict, defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from . import amortissements, dossiers, echeances_pret, plaquette, tva

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
ARRONDI = Decimal("1.00")  # écart sous 1 € entre le détail et le récapitulatif : arrondi au centime, sans alerte
TOLERANCE = Decimal("0.05")  # contrôles contre la plaquette, qui additionne les montants avant de les arrondir

COLONNES = ["JournalCode", "JournalLib", "EcritureNum", "EcritureDate", "CompteNum", "CompteLib", "CompAuxNum", "CompAuxLib",
            "PieceRef", "PieceDate", "EcritureLib", "Debit", "Credit", "EcritureLet", "DateLet", "ValidDate", "Montantdevise",
            "Idevise"]
JOURNAUX = OrderedDict([("AN", "À-nouveaux"), ("AC", "Achats"), ("VT", "Ventes"), ("BQ", "Banque"), ("OD", "Opérations diverses")])
ORDRE_JOURNAL = {"AN": 0, "OD0": 1, "AC": 2, "VT": 3, "BQ": 4, "OD": 5, "ODZ": 9}

# --- plan de comptes ---------------------------------------------------------------------------------------------------
# rubriques du récapitulatif → compte de charge ou de produit (plan comptable général)
COMPTES_RUBRIQUES = {
    "electricite": ("606110", "Électricité"), "eau": ("606120", "Eau"), "consommables": ("606800", "Autres fournitures et consommables"),
    "petit_materiel": ("606300", "Fournitures d'entretien et petit équipement"),
    "commission": ("622200", "Commissions (conciergerie, plateformes, gestion)"), "menage": ("611000", "Sous-traitance (ménage)"),
    "fibre": ("626000", "Télécommunications (internet)"), "pno": ("616000", "Primes d'assurance (PNO)"),
    "copro": ("614000", "Charges de copropriété"), "comptable": ("622600", "Honoraires comptables"),
    "gestion_loc": ("622610", "Honoraires de gestion locative"),
    "honoraires_jur": ("622700", "Honoraires juridiques et frais d'actes"), "diagnostics": ("622800", "Honoraires divers (DPE, diagnostics)"),
    "entretien": ("615200", "Entretien et réparations sur biens immobiliers"), "frais_bancaires": ("627000", "Services bancaires"),
    "autre": ("628000", "Charges externes diverses"), "assurance_pret": ("616100", "Assurance emprunteur"),
    "taxe_fonciere": ("635120", "Taxes foncières"), "impots_taxes": ("635110", "Cotisation foncière des entreprises (CFE)"),
    "interets_pret": ("661100", "Intérêts des emprunts"),
    "indemnite_assur": ("758000", "Indemnités d'assurance (AirCover)"), "retenue_depot": ("758100", "Retenues sur dépôts de garantie"),
    "produits_fin": ("768000", "Produits financiers"),
}
LOYERS = ("706000", "Loyers")
CHARGES_REFACTUREES = ("708000", "Charges refacturées aux locataires")
COURTE_DUREE = ("706300", "Locations courte durée")
DOTATIONS = ("681120", "Dotations aux amortissements des immobilisations")
EXTOURNE_FNP = ("628000", "Charges externes diverses")
POSTES_AJUSTEMENT = {"ca": LOYERS, "autres_produits": ("758000", "Autres produits de gestion courante"),
                     "achats": ("606800", "Autres fournitures et consommables"), "externes": ("628000", "Charges externes diverses"),
                     "impots": ("635800", "Autres impôts et taxes"), "financieres": ("661800", "Autres charges financières"),
                     "produits_financiers": ("768000", "Produits financiers")}
PRODUITS_AJUSTEMENT = {"ca", "autres_produits", "produits_financiers"}

FOURNISSEURS = ("401000", "Fournisseurs")
FNP = ("408100", "Fournisseurs – factures non parvenues")
FOURNISSEURS_IMMOS = ("404000", "Fournisseurs d'immobilisations")
CLIENTS = ("411000", "Locataires et clients")
CONCIERGERIE = ("411100", "Conciergerie et plateformes")
DEBITEURS_DIVERS = ("467000", "Autres comptes débiteurs ou créditeurs")
EXPLOITANT = ("108000", "Compte de l'exploitant")
COMPTES_COURANTS = ("455000", "Associés – comptes courants")
DIVIDENDES = ("457000", "Associés – dividendes à payer")
EMPRUNTS = ("164000", "Emprunts auprès des établissements de crédit")
ICNE = ("168800", "Intérêts courus sur emprunts")
A_PRELEVER = ("164800", "Emprunts – échéances restant à prélever")  # prélèvement partiel : dû à la banque jusqu'au complément
DEPOTS = ("165000", "Dépôts et cautionnements reçus")
DEPOTS_VERSES = ("275000", "Dépôts et cautionnements versés")
CCA = ("486000", "Charges constatées d'avance")
TVA_A_ENCAISSER = ("445740", "TVA collectée sur loyers à encaisser")
EN_COURS = ("238000", "Avances et acomptes sur immobilisations")
BANQUE = ("512000", "Banque")
ATTENTE = ("471000", "Compte d'attente")
RESULTAT_BENEFICE = ("120000", "Résultat de l'exercice (bénéfice)")
RESULTAT_PERTE = ("129000", "Résultat de l'exercice (perte)")
REPORT_CREDITEUR = ("110000", "Report à nouveau (solde créditeur)")
REPORT_DEBITEUR = ("119000", "Report à nouveau (solde débiteur)")
RESERVE_LEGALE = ("106100", "Réserve légale")
RESERVES = ("106800", "Autres réserves")

COMPTES_IMMOS = {  # catégorie → compte d'immobilisation (le compte d'amortissement en découle : 2131 → 28131)
    "terrain": ("211100", "Terrains"), "gros_oeuvre": ("213100", "Constructions – gros œuvre"),
    "facade": ("213110", "Constructions – façade, toiture, étanchéité"),
    "installations": ("213500", "Installations générales (électricité, plomberie, chauffage)"),
    "agencements": ("213510", "Agencements intérieurs, cuisine"), "travaux": ("213520", "Travaux d'amélioration"),
    "frais": ("213800", "Frais d'acquisition incorporés"), "mobilier": ("218400", "Mobilier"),
    "electromenager": ("218410", "Électroménager"), "informatique": ("218300", "Matériel informatique et multimédia"),
    "autre": ("218800", "Autres immobilisations corporelles"),
}


def compte_immo(categorie):
    return COMPTES_IMMOS.get(categorie, COMPTES_IMMOS["autre"])


def compte_amort(categorie):
    num, lib = compte_immo(categorie)
    return "28" + num[1:5], f"Amortissements – {lib[0].lower()}{lib[1:]}"


def classe(compte):
    return compte[:1]


def fin_de_mois(annee, mois):
    return date(annee, mois, calendar.monthrange(annee, mois)[1])


def arrondi(v):
    return Decimal(v or 0).quantize(CENT)


# --- écritures ---------------------------------------------------------------------------------------------------------
class Ecriture:
    def __init__(self, journal, jour, libelle, piece_ref, piece_date=None, ordre="", rang=0):
        self.journal, self.jour, self.libelle = journal, jour, libelle
        self.piece_ref, self.piece_date = piece_ref, piece_date or jour
        self.ordre, self.rang = ordre or journal, rang
        self.lignes = []  # (compte, libellé du compte, montant au débit si positif, aux_num, aux_lib, libellé de la ligne)
        self.numero = None

    @property
    def debit(self):
        return sum((m for _, _, m, *_ in self.lignes if m > 0), ZERO)

    @property
    def credit(self):
        return -sum((m for _, _, m, *_ in self.lignes if m < 0), ZERO)


class Export:
    def __init__(self, dossier, annee):
        self.dossier, self.annee = dossier, annee
        self.debut, self.fin = date(annee, 1, 1), date(annee, 12, 31)
        self.lmnp = plaquette.est_lmnp(dossier)
        self.ecritures, self.alertes = [], []
        self.soldes = defaultdict(lambda: ZERO)
        self.libelles = {}
        self.poste_de = {}  # compte de charge ou de produit → poste du compte de résultat
        self.biens = list(dossiers.biens(dossier, annee))
        self.ids_biens = {b.pk for b in self.biens}
        self._cache_bilan = {}
        self.equilibre = EXPLOITANT if self.lmnp else COMPTES_COURANTS
        self._comptes_bancaires()

    # outils ------------------------------------------------------------------------------------------------------------
    def ecrire(self, journal, jour, libelle, piece_ref, lignes, piece_date=None, ordre="", rang=0):
        """lignes : [(compte (num, lib), montant au débit (négatif = crédit), aux_num, aux_lib)]. Les lignes nulles sont
        ignorées ; une écriture déséquilibrée est refusée (erreur de programmation)."""
        e = Ecriture(journal, jour, libelle[:200], str(piece_ref)[:60], piece_date, ordre, rang)
        for l in lignes:
            (num, lib), montant = l[0], arrondi(l[1])
            aux_num, aux_lib = (l[2], l[3]) if len(l) > 2 else ("", "")
            if not montant:
                continue
            e.lignes.append((num, lib, montant, aux_num, aux_lib))
        if not e.lignes:
            return None
        if e.debit != e.credit:
            raise ValueError(f"Écriture déséquilibrée : {libelle} ({e.debit} / {e.credit})")
        for num, lib, montant, *_ in e.lignes:
            self.soldes[num] += montant
            self.libelles.setdefault(num, lib)
        self.ecritures.append(e)
        return e

    def charge(self, rubrique):
        c = COMPTES_RUBRIQUES[rubrique]
        self.poste_de[c[0]] = plaquette.RUBRIQUE_POSTE.get(rubrique) or plaquette.RUBRIQUE_PRODUIT.get(rubrique)
        return c

    def produit_ca(self, compte):
        self.poste_de[compte[0]] = "ca"
        return compte

    def _comptes_bancaires(self):
        from . import soldes

        try:
            comptes = list(soldes.comptes_du_dossier(self.dossier))
        except Exception:  # pas de compte bancaire rattaché : un seul compte 512
            comptes = []
        self.banques = OrderedDict()
        for i, c in enumerate(comptes[:9]):
            self.banques[c.pk] = (f"512{i + 1}00", f"Banque – {c.nom}"[:100])
        self.banque_defaut = next(iter(self.banques.values()), BANQUE)
        self.nom_banques = {c.nom: self.banques[c.pk] for c in comptes[:9]}

    def banque(self, compte_bancaire_id):
        return self.banques.get(compte_bancaire_id, self.banque_defaut)

    def banque_de(self, lignes_releve):
        for l in lignes_releve:
            return self.banque(l.compte_id)
        return self.banque_defaut

    # 1. à-nouveaux et affectation -------------------------------------------------------------------------------------
    def bilan(self, annee):
        return plaquette.bilan(self.dossier, annee, self._cache_bilan)

    def comptes_du_bilan(self, b, avec_resultat):
        """{compte: (libellé, solde au débit)} d'un bilan de la plaquette."""
        out = OrderedDict()

        def ajouter(c, montant):
            lib, avant = out.get(c[0], (c[1], ZERO))
            out[c[0]] = (lib, avant + arrondi(montant))

        for l in b["immo"]["registre"]:
            i = l["immo"]
            ajouter(compte_immo(i.categorie), l["valeur"])
            if l["valeur"] - l["vnc"]:
                ajouter(compte_amort(i.categorie), -(l["valeur"] - l["vnc"]))
        ajouter(EN_COURS, b["immo"].get("en_cours") or ZERO)
        p = b["postes"]
        for x in p["financieres"]:
            ajouter(DEPOTS_VERSES, x["montant"])
        for x in p["creances"]:
            t = x["libelle"].lower()
            ajouter(CONCIERGERIE if "concierg" in t else CLIENTS if "loyer" in t else DEBITEURS_DIVERS, x["montant"])
        for x in p["autre_actif"]:
            t = x["libelle"].lower()
            ajouter(CCA if "constat" in t else tva.CREDIT if tva.est_ligne_tva(t) else DEBITEURS_DIVERS, x["montant"])
        for i, x in enumerate(p["tresorerie"]):
            ajouter(self.nom_banques.get(x["libelle"]) or (self.banque_defaut if i == 0 else (f"5129{i:02d}", f"Banque – {x['libelle']}"[:100])),
                    x["montant"])
        for x in p["capitaux"]:
            m, g, t = x["montant"], x["genre"], x["libelle"].lower()
            if g == "resultat":
                if avec_resultat:
                    ajouter(RESULTAT_BENEFICE if m >= 0 else RESULTAT_PERTE, -m)
            elif g == "report":
                ajouter(REPORT_CREDITEUR if m >= 0 else REPORT_DEBITEUR, -m)
            elif g == "reserve_legale":
                ajouter(RESERVE_LEGALE, -m)
            elif g == "reserves":
                ajouter(RESERVES, -m)
            elif self.lmnp and "exploitant" in t:
                ajouter(EXPLOITANT, -m)
            else:
                ajouter(("101000", "Capital individuel") if self.lmnp else ("101300", "Capital souscrit appelé versé"), -m)
        for x in p["associes"]:
            ajouter(DIVIDENDES if "dividende" in x["libelle"].lower() else self.equilibre, -x["montant"])
        for x in p["emprunts"]:
            t = x["libelle"].lower()
            ajouter(ICNE if "courus" in t else A_PRELEVER if "à prélever" in t else EMPRUNTS, -x["montant"])
        for x in p["depots"]:
            ajouter(DEPOTS, -x["montant"])
        for x in p["dettes"]:
            t = x["libelle"].lower()
            ajouter(CONCIERGERIE if "concierg" in t else FNP if ("408" in t or "non parvenu" in t)
                    else tva.A_PAYER if tva.est_ligne_tva(t) else FOURNISSEURS, -x["montant"])
        return OrderedDict((k, v) for k, v in out.items() if v[1])

    def a_nouveaux(self):
        prec = self.bilan(self.annee - 1)
        if prec["source"] == "vide":
            return None
        comptes = self.comptes_du_bilan(prec, avec_resultat=True)
        lignes = [((num, lib), m) for num, (lib, m) in comptes.items()]
        ecart = sum((m for _, m in lignes), ZERO)
        if ecart:
            lignes.append((ATTENTE, -ecart))
            self.alertes.append(f"Le bilan au 31/12/{self.annee - 1} n'est pas équilibré ({_fr(ecart)} €) : l'écart est porté "
                                f"au compte d'attente 471 dans les à-nouveaux.")
        self.ecrire("AN", self.debut, f"À-nouveaux au 01/01/{self.annee}", f"AN{self.annee}", lignes, ordre="AN")
        # affectation du résultat de l'année d'avant
        res = prec["resultat"] or ZERO
        if res:
            a = plaquette.affectation(self.dossier, self.annee - 1, res, prec)
            sortie = RESULTAT_BENEFICE if res >= 0 else RESULTAT_PERTE
            lignes = [(sortie, res)]
            if self.lmnp:
                lignes.append((EXPLOITANT, -res))
            else:
                lignes += [(RESERVE_LEGALE, -a["reserve_legale"]), (RESERVES, -a["reserves"]), (DIVIDENDES, -a["distribution"]),
                           (REPORT_CREDITEUR if a["report_a_nouveau"] >= 0 else REPORT_DEBITEUR, -a["report_a_nouveau"])]
                reste = res - a["reserve_legale"] - a["reserves"] - a["distribution"] - a["report_a_nouveau"]
                if reste:
                    lignes.append((REPORT_CREDITEUR if reste >= 0 else REPORT_DEBITEUR, -reste))
            self.ecrire("OD", self.debut, f"Affectation du résultat {self.annee - 1}", f"AFF{self.annee - 1}", lignes, ordre="OD0")
        return prec

    # 2. charges ---------------------------------------------------------------------------------------------------------
    def charges(self):
        from .compta import detail_bien, rubrique_de_charge_lmnp
        from .fnp import ecritures_bien
        from .models import ChargeLMNP, PieceComptable

        codes = set(plaquette.RUBRIQUE_POSTE) | set(plaquette.RUBRIQUE_PRODUIT)
        for bien in self.biens:
            depuis = len(self.ecritures)
            faites = defaultdict(lambda: ZERO)  # rubrique → montant au sens du récapitulatif (charges +, produits −)
            engagement = bien.comptabilite in ("lmnp", "societe")
            factures_menage = set()
            pieces = (PieceComptable.objects.filter(bien=bien, preremplie=False).exclude(rubrique="").exclude(montant=None)
                      .prefetch_related("lignes_releve"))
            for p in pieces:
                jour = p.mois_concerne or ((p.date or p.date_paiement) if engagement else (p.date_paiement or p.date))
                if not jour or p.rubrique not in codes:
                    continue
                if jour.year == self.annee:
                    if p.rubrique == "menage":
                        factures_menage.add(jour.month)
                    self._facture(p, jour, bien)
                    faites[p.rubrique] += -p.montant if p.rubrique in PieceComptable.PRODUITS else p.montant
                elif jour.year < self.annee and p.date_paiement and p.date_paiement.year == self.annee:
                    self._reglement(p, bien)  # facture d'une année d'avant payée cette année : solde du fournisseur
            if engagement:
                for rubrique, mois, montant in ecritures_bien(bien, self.annee):
                    if rubrique not in codes:
                        continue
                    jour = fin_de_mois(self.annee, mois) if montant > 0 else self.debut
                    libelle = (f"Facture non parvenue – {bien.nom}" if montant > 0
                               else f"Extourne facture non parvenue {self.annee - 1} – {bien.nom}")
                    self.ecrire("AC", jour, libelle, f"FNP{self.annee}-{bien.pk}-{rubrique}",
                                [(self.charge(rubrique), montant), (FNP, -montant)], rang=1)
                    faites[rubrique] += montant
            for c in ChargeLMNP.objects.filter(lot__bien=bien, annee=self.annee).exclude(categorie=ChargeLMNP.Categorie.AMORTISSEMENT):
                rubrique = rubrique_de_charge_lmnp(c)
                if rubrique not in codes:
                    continue
                self.ecrire("OD", self.fin, f"{c.get_categorie_display()} {self.annee} – {bien.nom} (charge saisie à l'année)",
                            f"CHG{c.pk}", [(self.charge(rubrique), c.montant), (self.equilibre, -c.montant)])
                faites[rubrique] += c.montant
            faites_lcd = self._courte_duree_charges(bien, factures_menage)
            for r, m in faites_lcd.items():
                faites[r] += m
            for r, m in self._prets_charges(bien).items():
                faites[r] += m
            # contrôle : même total par rubrique que le récapitulatif (donc que la plaquette)
            # (montants écrits, donc arrondis au centime : le récapitulatif garde parfois plus de décimales)
            d = detail_bien(bien, self.annee, 12)
            ecrits = self._ecrit_depuis(depuis)
            for code in codes:
                attendu = sum((c["montant"] for c in d[code].values()), ZERO) if code in d else ZERO
                ecart = arrondi(attendu) - ecrits.get(COMPTES_RUBRIQUES[code][0], ZERO)
                if not ecart:
                    continue
                if abs(ecart) < ARRONDI:
                    self.ecrire("OD", self.fin, f"Arrondi {PieceComptable.LIBELLES_RUBRIQUES.get(code, code)} – {bien.nom}",
                                f"ARR{self.annee}-{bien.pk}-{code}", [(self.charge(code), ecart), (self.equilibre, -ecart)])
                else:
                    self.alertes.append(f"{bien.nom} – {PieceComptable.LIBELLES_RUBRIQUES.get(code, code)} : écart de {_fr(ecart)} € "
                                        f"entre le détail et le récapitulatif, passé en une écriture d'ajustement.")
                    self.ecrire("OD", self.fin, f"Ajustement {PieceComptable.LIBELLES_RUBRIQUES.get(code, code)} – {bien.nom}",
                                f"AJR{self.annee}-{bien.pk}-{code}", [(self.charge(code), ecart), (self.equilibre, -ecart)])

    def _ecrit_depuis(self, depuis):
        """{compte: montant au débit} des écritures passées depuis la position donnée (montants arrondis au centime)."""
        out = defaultdict(lambda: ZERO)
        for e in self.ecritures[depuis:]:
            for num, _, m, *_ in e.lignes:
                out[num] += m
        return out

    def _fournisseur(self, p):
        nom = (p.fournisseur or "").strip() or "Divers"
        cle = re.sub(r"[^A-Z0-9]", "", unicodedata.normalize("NFKD", nom).encode("ascii", "ignore").decode().upper())[:12] or "DIVERS"
        return f"F{cle}", nom[:100]

    def _ref(self, p):
        return p.numero_facture or f"F{p.pk}"

    def _facture(self, p, jour, bien):
        from .models import PieceComptable

        objet = p.libelle or p.get_rubrique_display()
        aux = self._fournisseur(p)
        if p.rubrique in PieceComptable.PRODUITS:  # produit saisi en facture (AirCover, intérêts reçus, retenue)
            self.ecrire("VT", jour, f"{objet} – {bien.nom}", self._ref(p), [(CLIENTS, p.montant, *aux), (self.charge(p.rubrique), -p.montant)],
                        piece_date=p.date)
            if p.date_paiement and p.date_paiement.year == self.annee and p.rubrique != "retenue_depot":
                self.ecrire("BQ", p.date_paiement, f"Encaissement {objet} – {bien.nom}", self._ref(p),
                            [(self.banque_de(p.lignes_releve.all()), p.montant), (CLIENTS, -p.montant, *aux)], piece_date=p.date)
            return
        t = tva.tva_de_la_piece(p, jour)  # société assujettie : charge hors taxe, TVA déductible
        self.ecrire("AC", jour, f"{aux[1]} – {objet} – {bien.nom}", self._ref(p),
                    [(self.charge(p.rubrique), p.montant - t), (tva.DEDUCTIBLE_ABS, t), (FOURNISSEURS, -p.montant, *aux)],
                    piece_date=p.date)
        if p.date_paiement and p.date_paiement.year == self.annee:
            self._reglement(p, bien)

    def _reglement(self, p, bien):
        aux = self._fournisseur(p)
        if p.payee_par_associe:
            contre, journal, lib = self.equilibre, "OD", f"Payée par {p.payee_par_associe} – {aux[1]}"
        else:
            contre, journal, lib = self.banque_de(p.lignes_releve.all()), "BQ", f"Règlement {aux[1]}"
        self.ecrire(journal, p.date_paiement, f"{lib} – {bien.nom}", self._ref(p), [(FOURNISSEURS, p.montant, *aux), (contre, -p.montant)],
                    piece_date=p.date)

    # 3. courte durée et loyers ------------------------------------------------------------------------------------------
    def _courte_duree_charges(self, bien, factures_menage):
        """Commissions, frais et ménage retenus par la conciergerie ou les plateformes (comme le récapitulatif)."""
        from .lcd import suivi_annuel
        from .models import EncaissementLCD

        faites = defaultdict(lambda: ZERO)
        for lot in bien.lots.all():
            saisies = {e.mois.month: e for e in EncaissementLCD.objects.filter(lot=lot, mois__year=self.annee)}
            if saisies:
                for m, e in sorted(saisies.items()):
                    menage = ZERO if m in factures_menage else e.menage
                    jour = fin_de_mois(self.annee, m)
                    self.ecrire("VT", jour, f"Conciergerie {jour:%m/%Y} – charges retenues – {lot}", f"LCD{lot.pk}-{jour:%Y%m}",
                                [(self.charge("commission"), e.commission + e.frais), (self.charge("menage"), menage),
                                 (CONCIERGERIE, -(e.commission + e.frais + menage))], rang=1)
                    faites["commission"] += e.commission + e.frais
                    faites["menage"] += menage
            elif lot.exploitation == "courte" or lot.reservations_lcd.exists():
                for m in suivi_annuel(lot, self.annee):
                    montant = m["commission"] + m["frais"]
                    jour = fin_de_mois(self.annee, m["mois"])
                    self.ecrire("VT", jour, f"Commissions des plateformes {jour:%m/%Y} – {lot}", f"RES{lot.pk}-{jour:%Y%m}",
                                [(self.charge("commission"), montant), (CONCIERGERIE, -montant)], rang=1)
                    faites["commission"] += montant
        return faites

    def recettes(self):
        from . import lmnp

        comptes_ca = (LOYERS[0], COURTE_DUREE[0], CHARGES_REFACTUREES[0])
        for bien in self.biens:
            depuis = len(self.ecritures)
            for lot in bien.lots.all():
                if lmnp.courte_duree_dans_l_annee(lot, self.annee):
                    self._courte_duree_recettes(lot)
                    if lmnp._a_un_bail_dans_l_annee(lot, self.annee):
                        self._recettes_baux(lot)
                else:
                    self._recettes_baux(lot)
            ecrits = self._ecrit_depuis(depuis)
            fait = -sum((ecrits.get(c, ZERO) for c in comptes_ca), ZERO)
            attendu = plaquette._recettes_bien(bien, self.annee)
            ecart = arrondi(attendu) - fait
            if ecart and abs(ecart) < ARRONDI:
                self.ecrire("OD", self.fin, f"Arrondi des loyers – {bien.nom}", f"ARR{self.annee}-{bien.pk}-loyers",
                            [(self.equilibre, ecart), (self.produit_ca(LOYERS), -ecart)])
            elif ecart:
                self.alertes.append(f"{bien.nom} – loyers : écart de {_fr(ecart)} € entre le détail et la plaquette, passé en "
                                    f"une écriture d'ajustement.")
                self.ecrire("OD", self.fin, f"Ajustement des loyers – {bien.nom}", f"AJL{self.annee}-{bien.pk}",
                            [(self.equilibre, ecart), (self.produit_ca(LOYERS), -ecart)])
        self._reglements_loyers_d_avant()
        self._regler_conciergerie()

    def _recettes_baux(self, lot):
        from . import lmnp
        from .encaissements import loyers_dus_lot
        from .models import EncaissementHistorique, Paiement

        q = Q(echeance__periode__year=self.annee)
        if lmnp._ouverture_du_comptable(lot, self.annee):
            q |= Q(date__year=self.annee, echeance__periode__lt=self.debut)
        paiements = list(Paiement.objects.filter(q, echeance__bail__lot=lot)
                         .select_related("echeance", "versement").prefetch_related("versement__lignes_releve")
                         .order_by("date", "pk"))
        historiques = list(EncaissementHistorique.objects.filter(lot=lot, mois__year=self.annee).order_by("mois"))
        total = ZERO
        loyers = self.produit_ca(LOYERS)
        taux = tva.taux_du_lot(lot, self.fin)

        def ca(montant, compte=loyers, collectee=tva.COLLECTEE):
            """Crédit du chiffre d'affaires : hors taxe + TVA collectée pour un lot soumis à la TVA."""
            t = tva.tva_dans(montant, taux)
            return [(compte, -(montant - t)), (collectee, -t)]

        if paiements:
            payes = set()
            for p in paiements:
                periode = p.echeance.periode
                if periode.year == self.annee:
                    payes.add(periode.month)
                aux = (f"L{lot.pk}", f"{lot}"[:100])
                lib = f"Loyer {periode:%m/%Y} – {lot}"
                if self.debut <= p.date <= self.fin:
                    banque = self.banque_de(p.versement.lignes_releve.all()) if p.versement_id else self.banque_defaut
                    self.ecrire("BQ", p.date, lib, f"LOY{p.pk}", [(banque, p.montant)] + ca(p.montant))
                else:  # loyer de l'année payé après le 31/12 : créance (TVA exigible à l'encaissement : en attente)
                    self.ecrire("VT", fin_de_mois(periode.year, periode.month), f"{lib} (payé le {p.date:%d/%m/%Y})", f"LOY{p.pk}",
                                [(CLIENTS, p.montant, *aux)] + ca(p.montant, collectee=TVA_A_ENCAISSER))
                total += p.montant
            historiques = [h for h in historiques if h.mois.month not in payes]
        for h in historiques:
            jour = fin_de_mois(self.annee, h.mois.month)
            self.ecrire("BQ", jour, f"Loyers encaissés {jour:%m/%Y} (suivi repris) – {lot}", f"HIS{h.pk}",
                        [(self.banque_defaut, h.montant)] + ca(h.montant))
            total += h.montant
        if not paiements:
            dus, provisions = loyers_dus_lot(lot, self.annee, exclure_mois={h.mois.month for h in historiques})
            aux = (f"L{lot.pk}", f"{lot}"[:100])
            self.ecrire("VT", self.fin, f"Loyers {self.annee} selon les baux (aucun paiement enregistré) – {lot}", f"BAU{self.annee}-{lot.pk}",
                        [(CLIENTS, dus + provisions, *aux)] + ca(dus, collectee=TVA_A_ENCAISSER)
                        + ca(provisions, self.produit_ca(CHARGES_REFACTUREES), TVA_A_ENCAISSER))
            total += dus + provisions
            if dus or provisions:
                self.alertes.append(f"{lot} : aucun paiement enregistré, les loyers {self.annee} sont comptés selon les baux "
                                    f"({_fr(dus + provisions)} €).")
        return total

    def _courte_duree_recettes(self, lot):
        from .lcd import suivi_annuel
        from .models import EncaissementLCD

        saisies = {e.mois.month: e for e in EncaissementLCD.objects.filter(lot=lot, mois__year=self.annee)}
        total = ZERO
        ca = self.produit_ca(COURTE_DUREE)
        taux = tva.taux_du_lot(lot, self.fin)
        hors_taxe = lambda montant: [(ca, -(montant - tva.tva_dans(montant, taux))), (tva.COLLECTEE, -tva.tva_dans(montant, taux))]
        for m, e in sorted(saisies.items()):
            jour = fin_de_mois(self.annee, m)
            montant = e.ca + e.aircover + e.regul
            self.ecrire("VT", jour, f"Conciergerie {jour:%m/%Y} – chiffre d'affaires – {lot}", f"LCD{lot.pk}-{jour:%Y%m}",
                        [(CONCIERGERIE, montant)] + hors_taxe(montant))
            total += montant
        for m in suivi_annuel(lot, self.annee):
            if m["mois"] in saisies:
                continue
            montant = m["brut"] - m["taxe"]
            jour = fin_de_mois(self.annee, m["mois"])
            self.ecrire("VT", jour, f"Réservations Airbnb / Booking {jour:%m/%Y} (hors taxe de séjour) – {lot}", f"RES{lot.pk}-{jour:%Y%m}",
                        [(CONCIERGERIE, montant)] + hors_taxe(montant))
            total += montant
        return total

    def _regler_conciergerie(self):
        """Reversements de la conciergerie et des plateformes : le net de chaque mois arrive en banque à la fin du mois,
        sauf décembre (reversé en janvier : à recevoir au bilan, comme la plaquette)."""
        net = defaultdict(lambda: ZERO)
        for e in self.ecritures:
            if e.journal == "VT" and e.jour.month < 12 and e.jour.year == self.annee:
                for num, _, m, *_ in e.lignes:
                    if num == CONCIERGERIE[0]:
                        net[e.jour] += m
        for jour, m in sorted(net.items()):
            self.ecrire("BQ", jour, f"Reversement conciergerie / plateformes {jour:%m/%Y}", f"REV{jour:%Y%m}",
                        [(self.banque_defaut, m), (CONCIERGERIE, -m)])

    def _reglements_loyers_d_avant(self):
        """Loyers d'une année d'avant reçus cette année (créances du bilan d'ouverture calculé)."""
        from . import lmnp
        from .models import Paiement

        for p in (Paiement.objects.filter(echeance__bail__lot__bien__in=self.biens, date__year=self.annee, echeance__periode__lt=self.debut)
                  .select_related("echeance__bail__lot", "versement").prefetch_related("versement__lignes_releve")):
            lot = p.echeance.bail.lot
            if lmnp._ouverture_du_comptable(lot, self.annee):
                continue  # déjà compté en produit de l'année (bilan d'ouverture du comptable sans créance)
            banque = self.banque_de(p.versement.lignes_releve.all()) if p.versement_id else self.banque_defaut
            self.ecrire("BQ", p.date, f"Loyer {p.echeance.periode:%m/%Y} reçu – {lot}", f"LOY{p.pk}",
                        [(banque, p.montant), (CLIENTS, -p.montant, f"L{lot.pk}", f"{lot}"[:100])])

    # 4. prêts ----------------------------------------------------------------------------------------------------------
    def _prets_charges(self, bien):
        """Échéances des prêts du bien : capital, intérêts (courus en engagement) et assurance, payés par la banque."""
        faites = defaultdict(lambda: ZERO)
        engagement = bien.comptabilite in ("lmnp", "societe")
        for pret in bien.prets.all().prefetch_related("lignes_releve"):
            self._prets_vus.add(pret.pk)
            courus = dict(pret.interets_courus()) if engagement else {}
            etats = echeances_pret.etats(pret, [l for l in pret.lignes_releve.all() if l.nature == "pret" and l.echeance_pret])
            fin = date(self.annee, 12, 31)
            for e in pret.echeancier():
                etat = etats.get(e["date"])
                if e["date"].year != self.annee:
                    if etat is not None and e["date"].year < self.annee:
                        self._complement(pret, etat)
                    continue
                interets = courus.get(e["date"], e["interets"])
                assurance = e["assurance"] or ZERO
                paye = e["capital"] + e["interets"] + assurance
                # prélèvement partiel pas complété au 31/12 : la banque ne sort que ce qui a été prélevé, le reste est dû
                reste = etat.reste_au(fin) if etat is not None else ZERO
                self.ecrire("BQ", e["date"], f"Échéance {pret}" + (" (prélevée en partie)" if reste else ""), f"PRT{pret.pk}-{e['date']:%Y%m%d}",
                            [(EMPRUNTS, e["capital"]), (self.charge("interets_pret"), interets), (self.charge("assurance_pret"), assurance),
                             (ICNE, e["interets"] - interets), (self._banque_pret(pret, e["date"]), -(paye - reste)), (A_PRELEVER, -reste)])
                if reste:
                    self.alertes.append(f"{pret} : l'échéance du {e['date']:%d/%m/%Y} n'a été prélevée qu'en partie, {_fr(reste)} € "
                                        f"restent dus à la banque au 31/12/{self.annee} (compte 164800).")
                faites["interets_pret"] += interets
                faites["assurance_pret"] += assurance
            self._deblocage(pret)
        return faites

    def _complement(self, pret, etat):
        """Complément prélevé cette année d'une échéance d'une année d'avant prélevée en partie : il solde la dette 164800."""
        avant = date(self.annee - 1, 12, 31)
        reste = etat.reste_au(avant)
        if not reste:
            return
        for l in sorted(etat.lignes, key=lambda l: l.date):
            if l.date.year == self.annee and reste > 0:
                m = min(-l.montant, reste)
                reste -= m
                self.ecrire("BQ", l.date, f"Complément de l'échéance du {etat.date:%d/%m/%Y} – {pret}", f"PRT{pret.pk}-{etat.date:%Y%m%d}-C{l.pk}",
                            [(A_PRELEVER, m), (self.banque(l.compte_id), -m)])

    def _banque_pret(self, pret, jour):
        lignes = [l for l in pret.lignes_releve.all() if abs((l.date - jour).days) <= 10] or list(pret.lignes_releve.all())
        return self.banque_de(lignes)

    def _deblocage(self, pret):
        """Versement du capital emprunté : à la date de chaque ligne « déblocage » du relevé (en une ou plusieurs fois ; les
        frais gardés par la banque sur le versement comptent dans le capital débloqué, ils sont payés par la dépense créée
        avec la ligne), sinon tout le capital un mois avant la 1re échéance (date signalée comme estimée)."""
        credits = sorted((l for l in pret.lignes_releve.all() if l.montant > 0), key=lambda l: (l.date, l.pk))
        if not pret.montant:
            return
        if not credits:
            jour = pret.date_premiere_echeance - timedelta(days=30)
            if jour.year != self.annee:
                return
            self.alertes.append(f"{pret} : le versement du prêt n'est pas rattaché à une ligne du relevé, il est daté du "
                                f"{max(jour, self.debut):%d/%m/%Y} (un mois avant la 1re échéance).")
            self.ecrire("BQ", max(jour, self.debut), f"Déblocage {pret} (date estimée : un mois avant la 1re échéance)", f"PRT{pret.pk}-DEB",
                        [(self._banque_pret(pret, jour), pret.montant), (EMPRUNTS, -pret.montant)])
            return
        for i, l in enumerate(credits):
            if l.date.year != self.annee:
                continue
            montant = l.montant + echeances_pret.frais_retenus(l)
            self.ecrire("BQ", max(l.date, self.debut), f"Déblocage {pret}" + (f" ({i + 1}/{len(credits)})" if len(credits) > 1 else ""),
                        f"PRT{pret.pk}-DEB" + (f"{i + 1}" if i else ""), [(self.banque(l.compte_id), montant), (EMPRUNTS, -montant)])
        total = sum((l.montant + echeances_pret.frais_retenus(l) for l in credits), ZERO)
        if credits[-1].date.year == self.annee and total != pret.montant:
            self.alertes.append(f"{pret} : {_fr(total)} € débloqués d'après le relevé pour un capital emprunté de {_fr(pret.montant)} € "
                                "(déblocage pas encore terminé, ou frais retenus par la banque à indiquer sur la ligne).")

    def prets_sans_bien(self):
        """Prêts du dossier sans bien du dossier (emprunt de la société) : seul le capital remboursé touche le bilan."""
        from .fec import _prets

        for pret in _prets(self.dossier, dossiers.biens(self.dossier)).prefetch_related("lignes_releve"):
            if pret.pk in self._prets_vus:
                continue
            for e in pret.echeancier():
                if e["date"].year == self.annee:
                    self.ecrire("BQ", e["date"], f"Échéance {pret} (capital)", f"PRT{pret.pk}-{e['date']:%Y%m%d}",
                                [(EMPRUNTS, e["capital"]), (self._banque_pret(pret, e["date"]), -e["capital"])])
            self._deblocage(pret)

    # 5. immobilisations, dotations, dépôts ------------------------------------------------------------------------------
    def immobilisations(self):
        from . import immos_en_cours

        biens_tous = list(dossiers.biens(self.dossier))
        for a in immos_en_cours.acomptes(biens_tous, en_cours=False):
            jour = immos_en_cours.date_versement(a)
            if jour and jour.year == self.annee and a.montant:
                self.ecrire("BQ", jour, f"Acompte {immos_en_cours.nom_chantier(a)} – {a.bien.nom}", self._ref(a),
                            [(EN_COURS, a.montant), (self.banque_de(a.lignes_releve.all()), -a.montant)], piece_date=a.date)
        for i in amortissements.immobilisations_dossier(self.dossier).prefetch_related("acomptes", "piece__lignes_releve"):
            if i.origine not in ("facture", "saisie", "decomposition"):
                continue  # reprises : déjà dans le bilan d'ouverture
            jour = i.date_achat or i.mise_en_service
            if jour.year != self.annee:
                continue
            acomptes = sum((a.montant or ZERO for a in i.acomptes.all()), ZERO)
            t = tva.tva_de_la_piece(i.piece) if i.piece_id else ZERO  # société assujettie : TVA sur immobilisation
            reste = i.valeur + t - acomptes
            if i.piece_id and i.piece.date_paiement and i.piece.date_paiement.year == self.annee:
                contre = self.banque_de(i.piece.lignes_releve.all())
            else:
                contre = FOURNISSEURS_IMMOS
            self.ecrire("BQ" if contre != FOURNISSEURS_IMMOS else "OD", jour, f"Acquisition {i.designation} – {i.bien.nom}",
                        i.numero or f"IMM{i.pk}", [(compte_immo(i.categorie), i.valeur), (tva.DEDUCTIBLE_IMMOS, t), (EN_COURS, -acomptes),
                                                   (contre, -reste)])
        for i in amortissements.immobilisations_dossier(self.dossier):
            if i.date_sortie and i.date_sortie.year == self.annee:
                self.alertes.append(f"{i.designation} sortie le {i.date_sortie:%d/%m/%Y} : la cession n'est pas passée en résultat "
                                    f"par l'appli ; elle est soldée par la régularisation de clôture.")

    def dotations(self):
        reg, _ = amortissements.registre(self.dossier, self.annee)
        par_bien = defaultdict(list)
        for l in reg:
            if l["dotation"]:
                par_bien[l["immo"].bien_id].append(l)
        self.poste_de[DOTATIONS[0]] = "dotations"
        for bien in self.biens:
            total = plaquette._dotations_bien(bien, self.annee, self.lmnp)
            if not total:
                continue
            credits = defaultdict(lambda: ZERO)
            for l in par_bien.get(bien.pk, []):
                credits[compte_amort(l["immo"].categorie)] -= l["dotation"]
            reste = total + sum(credits.values(), ZERO)
            if reste:  # amortissements recopiés du comptable à l'année (ancien mode LMNP)
                credits[compte_amort("autre")] -= reste
            self.ecrire("OD", self.fin, f"Dotations aux amortissements {self.annee} – {bien.nom}", f"DOT{self.annee}-{bien.pk}",
                        [(DOTATIONS, total)] + [(c, m) for c, m in credits.items()])

    def depots(self):
        from .models import MouvementDepot

        T = MouvementDepot.Type
        for m in (MouvementDepot.objects.filter(bail__lot__bien__in=dossiers.biens(self.dossier), date__year=self.annee)
                  .select_related("bail__lot", "versement").prefetch_related("versement__lignes_releve").order_by("date", "pk")):
            lot = m.bail.lot
            banque = self.banque_de(m.versement.lignes_releve.all()) if m.versement_id else self.banque_defaut
            if m.type == T.ENCAISSEMENT:
                self.ecrire("BQ", m.date, f"Dépôt de garantie reçu – {lot}", f"DG{m.pk}", [(banque, m.montant), (DEPOTS, -m.montant)])
            elif m.type == T.RESTITUTION:
                self.ecrire("BQ", m.date, f"Dépôt de garantie restitué – {lot}", f"DG{m.pk}", [(DEPOTS, m.montant), (banque, -m.montant)])
            else:  # retenue : gardée sur le dépôt, en face du loyer impayé ou de l'indemnité (facture « retenue »)
                self.ecrire("OD", m.date, f"Retenue sur dépôt de garantie – {lot}", f"DG{m.pk}",
                            [(DEPOTS, m.montant), (CLIENTS, -m.montant, f"L{lot.pk}", f"{lot}"[:100])])

    def tva(self):
        """Société assujettie : liquidation de chaque déclaration de l'année (OD à la fin de la période) et paiements ou
        remboursements de TVA du relevé (BQ)."""
        p = self.dossier.get("proprietaire")
        if self.dossier["formulaire"] != "societe" or not tva.assujetti(p):
            return
        for d in tva.declarations_de(p, self.annee):
            lignes = [(tva.COLLECTEE, d["brute"]), (tva.DEDUCTIBLE_ABS, -d["abs"]), (tva.DEDUCTIBLE_IMMOS, -d["immos"]),
                      (tva.CREDIT, -d["credit_reporte"]), (tva.A_PAYER, -d["due"]), (tva.CREDIT, d["credit"])]
            self.ecrire("OD", d["fin"], f"Déclaration de TVA – {d['libelle']}", f"TVA{d['fin']:%Y%m}", lignes)
        for l in tva.paiements(p, self.debut, self.fin):
            compte = tva.A_PAYER if l.montant < 0 else tva.CREDIT
            self.ecrire("BQ", l.date, f"{'Paiement' if l.montant < 0 else 'Remboursement'} de TVA – {l.libelle}", f"BQ{l.pk}",
                        [(self.banque(l.compte_id), l.montant), (compte, -l.montant)])

    # 6. produits et charges d'ajustement de la plaquette ----------------------------------------------------------------
    def ajustements(self):
        from .models import AjustementComptable

        extourne = plaquette._extourne_fnp(self.dossier, self.annee)
        if extourne and self.biens:
            self.poste_de[EXTOURNE_FNP[0]] = "externes"
            self.ecrire("OD", self.debut, f"Extourne des factures non parvenues du bilan d'ouverture {self.annee}",
                        f"EXT{self.annee}", [(FNP, extourne), (EXTOURNE_FNP, -extourne)], ordre="OD0")
        if not self.biens:
            return
        for a in AjustementComptable.objects.filter(dossier=self.dossier["code"], annee=self.annee):
            c = POSTES_AJUSTEMENT.get(a.poste)
            if c is None:
                continue
            self.poste_de[c[0]] = a.poste
            m = -a.montant if a.poste in PRODUITS_AJUSTEMENT else a.montant
            self.ecrire("OD", self.fin, f"Ajustement selon le comptable – {a.libelle}", f"AJC{a.pk}", [(c, m), (self.equilibre, -m)])

    # 7. régularisation au bilan de clôture -------------------------------------------------------------------------------
    def cloture(self):
        b = self.bilan(self.annee)
        self.bilan_n = b
        if b["source"] == "vide":
            self.cibles = None
            return
        cibles = self.comptes_du_bilan(b, avec_resultat=False)
        self.cibles = cibles
        lignes = []
        comptes = sorted(set(cibles) | {c for c in self.soldes if classe(c) not in "67"})
        for num in comptes:
            if num == self.equilibre[0]:
                continue
            ecart = (cibles[num][1] if num in cibles else ZERO) - self.soldes[num]
            if ecart:
                lib = cibles[num][0] if num in cibles else self.libelles.get(num, num)
                lignes.append(((num, lib), ecart))
        if lignes:
            reste = -sum((m for _, m in lignes), ZERO)
            lignes.append((self.equilibre, reste))
            self.ecrire("OD", self.fin, f"Régularisation au bilan du 31/12/{self.annee} (apports et retraits "
                        f"{'de l exploitant' if self.lmnp else 'des associés'}, mouvements non détaillés)", f"REG{self.annee}", lignes,
                        ordre="ODZ")

    # --------------------------------------------------------------------------------------------------------------------
    def construire(self):
        self._prets_vus = set()
        self.a_nouveaux()
        self.ajustements()
        self.charges()
        self.recettes()
        self.prets_sans_bien()
        self.immobilisations()
        self.dotations()
        self.depots()
        self.tva()
        self.cloture()
        self.ecritures.sort(key=lambda e: (ORDRE_JOURNAL.get(e.ordre, 5) if e.ordre in ("AN", "OD0", "ODZ") else 5,
                                           e.jour, ORDRE_JOURNAL.get(e.ordre, 5), e.rang, e.piece_ref))
        # AN puis affectation au 1er janvier, puis l'ordre chronologique, la régularisation de clôture en dernier
        for n, e in enumerate(self.ecritures, 1):
            e.numero = n
        self.controler()
        return self

    def controler(self):
        res = plaquette.resultat(self.dossier, self.annee)["total"]
        self.resultat_plaquette = res["resultat"]
        produits_charges = sum((m for c, m in self.soldes.items() if classe(c) in "67"), ZERO)
        self.resultat_fec = -produits_charges
        self.postes = OrderedDict()
        for c, m in self.soldes.items():
            if classe(c) in "67":
                p = self.poste_de.get(c, "?")
                self.postes[p] = self.postes.get(p, ZERO) + (m if classe(c) == "6" else -m)
        self.controles = []
        total_d = sum((e.debit for e in self.ecritures), ZERO)
        total_c = sum((e.credit for e in self.ecritures), ZERO)
        self.total_debit, self.total_credit = total_d, total_c
        self.controles.append(("Chaque écriture est équilibrée (total des débits = total des crédits)", total_d == total_c,
                               f"{_fr(total_d)} € au débit, {_fr(total_c)} € au crédit"))
        ok = proches(self.resultat_fec, self.resultat_plaquette)
        self.controles.append(("Le résultat du FEC est celui de la plaquette", ok,
                               f"{_fr(self.resultat_fec)} € (plaquette : {_fr(self.resultat_plaquette)} €)"))
        for poste, (lib, _) in list(plaquette.POSTES.items()) + [("dotations", ("Dotations aux amortissements", None))]:
            fec_m = self.postes.get(poste, ZERO)
            if fec_m or res.get(poste):
                self.controles.append((lib, proches(fec_m, res.get(poste)),
                                       f"{_fr(fec_m)} € (plaquette : {_fr(res.get(poste) or ZERO)} €)"))
        ca = self.postes.get("ca", ZERO)
        self.controles.insert(2, ("Chiffre d'affaires", proches(ca, res["ca"]), f"{_fr(ca)} € (plaquette : {_fr(res['ca'])} €)"))
        for poste, (lib, _) in plaquette.PRODUITS.items():
            if self.postes.get(poste) or res.get(poste):
                self.controles.append((lib, proches(self.postes.get(poste, ZERO), res.get(poste)),
                                       f"{_fr(self.postes.get(poste, ZERO))} € (plaquette : {_fr(res.get(poste) or ZERO)} €)"))
        if self.cibles is None:
            self.ecart_bilan = None
            self.alertes.append(f"Pas de bilan au 31/12/{self.annee} dans la plaquette (aucun bilan d'ouverture saisi) : les soldes "
                                f"de bilan ne sont pas contrôlés.")
        else:
            cible = self.cibles.get(self.equilibre[0], ("", ZERO))[1]
            self.ecart_bilan = arrondi(self.soldes[self.equilibre[0]] - cible)
            self.controles.append((f"Les soldes de bilan retombent sur le bilan du 31/12/{self.annee}", abs(self.ecart_bilan) <= TOLERANCE,
                                   "identiques" if not self.ecart_bilan else
                                   f"écart de {_fr(self.ecart_bilan)} € sur le compte {self.equilibre[0]}"
                                   + (" (arrondis)" if abs(self.ecart_bilan) <= TOLERANCE else "")))

    @property
    def ok(self):
        return all(c[1] for c in self.controles)

    def balance(self):
        """Balance générale : [(compte, libellé, total débit, total crédit, solde)]."""
        d, c = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
        for e in self.ecritures:
            for num, _, m, *_ in e.lignes:
                if m > 0:
                    d[num] += m
                else:
                    c[num] -= m
        return [(num, self.libelles[num], d[num], c[num], d[num] - c[num]) for num in sorted(set(d) | set(c))]

    def par_journal(self):
        out = OrderedDict((j, {"code": j, "libelle": lib, "nb": 0, "debit": ZERO}) for j, lib in JOURNAUX.items())
        for e in self.ecritures:
            out[e.journal]["nb"] += 1
            out[e.journal]["debit"] += e.debit
        return [x for x in out.values() if x["nb"]]


def proches(a, b):
    """Égaux au centime près, ou à quelques centimes : la plaquette additionne les montants avant de les arrondir."""
    return abs(arrondi(a) - arrondi(b or ZERO)) <= TOLERANCE


def _fr(v):
    v = arrondi(v)
    signe = "−" if v < 0 else ""
    ent, dec = f"{abs(v):.2f}".split(".")
    return f"{signe}{int(ent):,}".replace(",", " ") + f",{dec}"


# --- fichier ---------------------------------------------------------------------------------------------------------------
REMPLACEMENTS = {"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "−": "-", "…": "...", "\u00a0": " ", "\u202f": " ",
                 "›": ">", "‹": "<", "→": "->", "•": "-"}


def _texte(v):
    t = str(v or "")
    for a, b in REMPLACEMENTS.items():
        t = t.replace(a, b)
    return re.sub(r"[\t\r\n|]+", " ", t).strip()


def _montant(m):
    return f"{arrondi(m):.2f}".replace(".", ",")


def siren(dossier):
    """SIREN du déclarant : celui de la société, sinon celui du nom propre (LMNP), sinon celui du dernier FEC importé."""
    from .models import ImportFEC, Proprietaire

    p = dossier.get("proprietaire")
    candidats = [p.siret] if p is not None else [x.siret for x in Proprietaire.objects.filter(type=Proprietaire.Type.NOM_PROPRE)]
    candidats += list(ImportFEC.objects.filter(dossier=dossier["code"]).exclude(siren="").order_by("-pk").values_list("siren", flat=True))
    for c in candidats:
        chiffres = re.sub(r"\D", "", c or "")
        if len(chiffres) >= 9:
            return chiffres[:9]
    return ""


def cloture_de(dossier, annee):
    from .models import ClotureSaisie

    return ClotureSaisie.active_de(dossier["code"], annee)


def date_validation(dossier, annee):
    cl = cloture_de(dossier, annee)
    return timezone.localtime(cl.cloturee_le).date() if cl else timezone.localdate()


def nom_fichier(numero_siren, annee, provisoire):
    return f"{numero_siren or '000000000'}FEC{annee}1231{'_PROVISOIRE' if provisoire else ''}.txt"


def fichier(export, valide_le):
    """Contenu du FEC (octets ISO 8859-15, colonnes séparées par une tabulation, 1re ligne = noms des colonnes)."""
    lignes = ["\t".join(COLONNES)]
    valid = f"{valide_le:%Y%m%d}"
    for e in export.ecritures:
        for num, lib, m, aux_num, aux_lib in e.lignes:
            lignes.append("\t".join([
                e.journal, _texte(JOURNAUX[e.journal]), str(e.numero), f"{e.jour:%Y%m%d}", num, _texte(lib)[:100],
                _texte(aux_num), _texte(aux_lib)[:100], _texte(e.piece_ref) or str(e.numero), f"{e.piece_date:%Y%m%d}",
                _texte(e.libelle) or _texte(lib), _montant(m if m > 0 else ZERO), _montant(-m if m < 0 else ZERO), "", "", valid, "", ""]))
    return ("\r\n".join(lignes) + "\r\n").encode("iso8859_15", errors="replace")


def exporter(dossier, annee):
    return Export(dossier, annee).construire()


def possible(dossier):
    return dossier["formulaire"] in ("2031", "societe")
