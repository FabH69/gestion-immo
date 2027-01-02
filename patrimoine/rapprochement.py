"""Rapprochement des lignes du relevé : une proposition par ligne, à valider d'un clic.

Ordre des règles :
1. règle apprise (« si le libellé contient … ») ;
2. virement entre deux comptes de l'appli (même montant de sens opposé, à 3 jours près), ou vers un compte de trésorerie
   du titulaire dont le numéro ou le nom est dans le libellé : « Depuis ou vers autre compte de trésorerie » (ni
   recette, ni charge, ni associé ; la ligne en face est créée sur l'autre compte s'il n'a pas de relevé) ;
3. nom d'un associé du compte : mouvement de trésorerie (apport ou remboursement en compte courant) ;
3 bis. nom d'une agence de gestion d'un bien du propriétaire : acompte mensuel ou solde du récap annuel (trésorerie,
   jamais un loyer : les loyers de ces biens sont déjà encaissés par l'agence) ;
4. argent reçu : loyer (nom du locataire dans le libellé + montant), part CAF, paiement déjà saisi à relier ;
   argent sorti : rejet d'un paiement de loyer, échéance de prêt (ou son complément après un prélèvement partiel),
   facture du même montant, frais bancaires ;
   argent reçu aussi : déblocage d'un prêt, rejet du paiement d'une facture (elle redevient à payer) ;
   « caution » ou « dépôt de garantie » dans le libellé : dépôt encaissé ou rendu (avant le loyer : jamais un loyer).
Certitude : « sûre » (validable en lot), « à vérifier » (un clic après lecture), « aucune » (choisir à la main).
Rien n'est enregistré sans validation ; une ligne validée peut être dérapprochée."""
import re
from dataclasses import dataclass, field, replace
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Max, Min, Prefetch, Q, Sum, prefetch_related_objects

from . import amortissements, echeances_pret
from .models import (AgenceGestion, Bail, CompteBancaire, Echeance, LigneReleve, Lot, ModePaiement, MouvementDepot, PieceComptable,
                     Paiement, Pret, RecapAgence, RegleRapprochement, ReservationLCD, Versement, normaliser)

SURE, VERIFIER, AUCUNE = "sure", "verifier", "aucune"
MOTS_VIDES = {"MME", "MR", "MLLE", "MONSIEUR", "MADAME", "M", "OU", "ET", "LES", "DES", "DE", "DU", "LA", "LE", "SCI", "SARL",
              "VIR", "VIREMENT", "SEPA", "PRLV", "INST", "RECU", "EMIS", "LOYER", "LOYERS", "REF", "CB"}
FRAIS = ("COMMISSION", "COMMISSIONS", "FRAIS", "COTIS", "COTISATION", "AGIOS", "CENET", "TENUE DE COMPTE", "ABONNEMENT")
DEUX = Decimal("0.01")
ARRONDI = Decimal("1.00")  # loyer au prorata (46,67 €) payé en euros ronds (47 €) : même loyer, pas d'avance


def _e(m):
    """1234.5 → « 1 234,50 € »."""
    return f"{m:,.2f} €".replace(",", " ").replace(".", ",")


@dataclass
class Proposition:
    nature: str = ""
    certitude: str = AUCUNE
    titre: str = "Rien trouvé"
    pourquoi: str = ""
    bail: object = None
    parts: list = field(default_factory=list)  # [(échéance, part)]
    mode: str = ModePaiement.VIREMENT
    versement: object = None  # paiement déjà saisi à relier, ou à annuler (rejet)
    rejet: bool = False
    piece: object = None
    pret: object = None
    associe: str = ""
    parts_associes: list = field(default_factory=list)  # compte courant réparti : [(associé, montant signé)]
    bien: object = None
    rubrique: str = ""
    fournisseur: str = ""
    regle: object = None
    agence: object = None
    recap: object = None  # récap annuel d'agence dont la ligne est le solde
    choix: list = field(default_factory=list)  # plusieurs baux possibles : à choisir
    ventilation: list = field(default_factory=list)  # virement du notaire : [(prix ou remboursement, montant)]
    reservations: list = field(default_factory=list)  # courte durée : réservations payées par ce virement de plateforme
    nouvelle_reservation: dict = field(default_factory=dict)  # courte durée sans réservation importée : brut et frais saisis
    part_depot: Decimal = Decimal(0)  # virement qui comprend le dépôt de garantie (avec le premier loyer)
    lot: object = None  # reversement de la conciergerie : logement
    mois: object = None  # reversement de la conciergerie : mois des séjours
    repartition: dict = field(default_factory=dict)  # reversement de la conciergerie : brut, commission, ménage, autres frais
    facture: object = None  # reversement de la conciergerie : sa facture du mois déjà enregistrée (pièce principale)
    compte_lie: object = None  # virement entre comptes de trésorerie : l'autre compte
    contrepartie: object = None  # virement entre comptes : la ligne déjà là sur l'autre compte
    chantier: str = ""  # acompte sur immobilisation : chantier qui regroupe les acomptes
    devis_total: object = None  # acompte sur immobilisation : montant total du devis
    retenue: Decimal = Decimal(0)  # dépôt de garantie rendu : part gardée (impayés, dégradations), pour solder le dépôt
    retenue_pour: str = ""
    retenue_motif: str = ""
    echeance: object = None  # échéance de prêt : date de l'échéance du tableau que la ligne paie
    frais: Decimal = Decimal(0)  # déblocage de prêt : frais de dossier ou de garantie gardés par la banque sur le versement
    remplace: object = None  # dépôt + premier loyer déjà encaissé dans l'appli (historique, saisie) : paiement en double remplacé

    @property
    def validable(self):
        return self.certitude != AUCUNE and not self.choix


def _mots(texte):
    return set(normaliser(texte).split())


class Contexte:
    """Tout ce qu'il faut pour proposer sans requête par ligne."""

    def __init__(self, compte):
        self.compte = compte
        p = compte.proprietaire
        biens = list(compte.biens_geres())  # plusieurs comptes pour un même titulaire : seulement les biens de ce compte
        self.tous_les_biens = compte.tous_les_biens
        non_payees = Echeance.objects.exclude(statut=Echeance.Statut.PAYE).order_by("periode", "nature").prefetch_related("paiements")
        self.baux = list(Bail.objects.filter(lot__bien__in=biens).select_related("lot__bien")
                         .prefetch_related("locataires", "garants", Prefetch("echeances", queryset=non_payees, to_attr="non_payees")))
        for b in self.baux:
            b.noms = set()
            for l in b.locataires.all():
                b.noms |= {m for m in _mots(l.nom) if len(m) >= 3 and m not in MOTS_VIDES}
            for g in b.garants.all():
                b.noms |= {m for m in _mots(getattr(g, "nom", "")) if len(m) >= 3 and m not in MOTS_VIDES}
        relies = LigneReleve.objects.exclude(versement=None).values("versement_id")
        self.versements = list(Versement.objects.filter(bail__in=self.baux, annule=False).exclude(pk__in=relies)
                               .exclude(mode__in=(ModePaiement.AGENCE, ModePaiement.DEPOT)))  # agence, retenue sur dépôt : jamais sur le relevé
        self.versements_relies = list(Versement.objects.filter(bail__in=self.baux, annule=False, pk__in=relies))
        # part de chaque paiement déjà pointée sur le relevé (un paiement de 747 € peut venir de deux virements)
        self.deja_pointe = dict(LigneReleve.objects.exclude(versement=None).values("versement_id").annotate(s=Sum("montant"))
                                .values_list("versement_id", "s"))
        par_pk = {b.pk: b for b in self.baux}
        for v in self.versements + self.versements_relies:
            v.bail = par_pk[v.bail_id]  # le même objet que dans self.baux : noms et loyers non soldés déjà chargés
        # facture dont le paiement a été rejeté (et pas encore repayée) : de nouveau à payer, donc à proposer
        rejetees = PieceComptable.objects.filter(date_paiement=None, lignes_releve__nature=LigneReleve.Nature.REJET).values("pk")
        pieces_reliees = LigneReleve.objects.exclude(piece=None).exclude(piece__in=rejetees).values("piece_id")
        self.pieces = list(PieceComptable.objects.filter(bien__in=biens, montant__isnull=False, piece_mere=None, payee_par_associe="")
                           .exclude(pk__in=pieces_reliees).select_related("bien"))  # note de frais : payée par l'associé, pas par la banque
        # facture répartie (Scinder, conciergerie) : payée en un seul virement, on la cherche à son total
        soeurs = {}
        for x in self.pieces:
            mere = _mere_par_note(x)
            if mere:
                soeurs.setdefault(mere, []).append(x)
        self.pieces = [x for x in self.pieces if not _mere_par_note(x) or _mere_par_note(x) not in {y.pk for y in self.pieces}]
        parts = dict(PieceComptable.objects.filter(piece_mere__in=[x.pk for x in self.pieces]).values("piece_mere")
                     .annotate(s=Sum("montant")).values_list("piece_mere", "s"))
        for x in self.pieces:
            x.total = x.montant + (parts.get(x.pk) or Decimal(0)) + sum((y.montant for y in soeurs.get(x.pk, [])), Decimal(0))
        prets = Pret.objects.filter(Q(proprietaire=p) | Q(bien__proprietaire=p))
        if not self.tous_les_biens:  # prêt d'un autre bien : sur un autre compte ; prêt sans bien : gardé
            prets = prets.filter(Q(bien__in=biens) | Q(bien=None))
        self.prets = list(prets.distinct().select_related("bien").prefetch_related("lots_finances__lot__bien"))
        self._echeances_pret = {}
        self._etats_pret = {}
        self._debloque = {}
        self._factures_payees = None
        self.regles = sorted(RegleRapprochement.objects.filter(compte=compte).select_related("bail__lot__bien", "bien", "pret"),
                             key=lambda r: -r.precision)  # règle avec montant ou année d'abord
        # lignes des autres comptes (virement interne : même montant de sens opposé à 3 jours près) : lues seulement
        # autour des dates des lignes à proposer, pas tout l'historique de tous les comptes (lignes_autour)
        self._autres_par_jour, self._jours_lus = {}, set()
        # comptes de trésorerie du même titulaire : cible d'un virement « depuis ou vers autre compte de trésorerie »
        self.comptes_tresorerie = list(CompteBancaire.objects.filter(proprietaire=p, actif=True).exclude(pk=compte.pk))
        if compte.placement:
            # compte de trésorerie : ni loyer, ni facture, ni prêt (biens vide ci-dessus), mais ses intérêts (produits
            # financiers) et ses frais se rattachent à un bien du titulaire pour entrer dans sa comptabilité
            self.biens = list(p.biens.all())
        else:
            self.biens = biens
        prefetch_related_objects(self.biens, "immobilisations")  # prix de vente connu (virement du notaire)
        # courte durée : réservations pas encore rapprochées d'un virement de plateforme, logements loués à la nuitée
        self.reservations = list(ReservationLCD.objects.filter(lot__bien__in=biens, annulee=False, ligne_releve=None)
                                 .select_related("lot__bien"))
        self.lots_lcd = list(Lot.objects.filter(bien__in=biens).filter(Q(exploitation="courte") | Q(reservations_lcd__isnull=False)
                                                                  | Q(changements_exploitation__exploitation="courte"))
                             .select_related("bien").distinct())
        self.agences = list(AgenceGestion.objects.filter(biens__in=biens).distinct())
        self.recaps = list(RecapAgence.objects.filter(proprietaire=p, ligne_solde=None).exclude(solde_annonce=None).select_related("agence"))

    def _lire_autres(self, debut, fin):
        jours = {debut + timedelta(days=i) for i in range((fin - debut).days + 1)} - self._jours_lus
        if not jours:
            return
        debut, fin = min(jours), max(jours)
        for autre in (LigneReleve.objects.filter(contrepartie=None, date__range=(debut, fin)).exclude(compte=self.compte)
                      .exclude(miroir=True).select_related("compte").order_by("-date", "-pk")):
            if autre.date in jours:
                self._autres_par_jour.setdefault(autre.date, []).append(autre)
        self._jours_lus |= jours

    def lignes_autour(self, jour, ecart=3):
        """Lignes des autres comptes (sans contrepartie, hors lignes en face créées par l'appli) à `ecart` jours près."""
        debut, fin = jour - timedelta(days=ecart), jour + timedelta(days=ecart)
        if not self._jours_lus:  # première fois : toute la période des lignes à traiter du compte, en une requête
            bornes = self.compte.lignes.filter(statut=LigneReleve.Statut.A_TRAITER).aggregate(d=Min("date"), f=Max("date"))
            if bornes["d"]:
                self._lire_autres(min(debut, bornes["d"] - timedelta(days=ecart)), max(fin, bornes["f"] + timedelta(days=ecart)))
        self._lire_autres(debut, fin)
        # du plus récent au plus ancien, comme l'ordre des lignes de relevé
        return [a for i in range((fin - debut).days, -1, -1) for a in self._autres_par_jour.get(debut + timedelta(days=i), [])]

    @property
    def autres_lignes(self):
        """Toutes les lignes des autres comptes sans contrepartie (lecture complète : à éviter dans une boucle)."""
        return list(LigneReleve.objects.filter(contrepartie=None).exclude(compte=self.compte).exclude(miroir=True)
                    .select_related("compte"))

    def bail(self, pk):
        return next((b for b in self.baux if b.pk == pk), None)

    def echeances_pret(self, pret):
        if pret.pk not in self._echeances_pret:
            self._echeances_pret[pret.pk] = [(e["date"], (e["mensualite"] + e["assurance"]).quantize(DEUX)) for e in pret.echeancier()]
        return self._echeances_pret[pret.pk]

    def etats_pret(self, pret):
        """Échéances du prêt avec les lignes du relevé qui les paient (prélèvement partiel, complément)."""
        if pret.pk not in self._etats_pret:
            self._etats_pret[pret.pk] = echeances_pret.etats(pret)
        return self._etats_pret[pret.pk]

    def reste_a_debloquer(self, pret):
        if pret.pk not in self._debloque:
            self._debloque[pret.pk] = echeances_pret.total_debloque(pret)
        return (pret.montant or Decimal(0)) - self._debloque[pret.pk]

    def factures_payees(self):
        """Sorties de ce compte qui ont payé une facture (pour en retrouver le rejet) : [(ligne, facture)], récentes d'abord."""
        if self._factures_payees is None:
            lignes = (LigneReleve.objects.filter(compte=self.compte, statut=LigneReleve.Statut.RAPPROCHEE, montant__lt=0,
                                                 piece__isnull=False, piece__date_paiement__isnull=False)
                      .exclude(nature=LigneReleve.Nature.REJET).select_related("piece__bien").order_by("-date", "-pk"))
            self._factures_payees = [(l, l.piece) for l in lignes if l.piece.date_paiement == l.date]
        return self._factures_payees


def proposer(ligne, ctx):
    for regle in ctx.regles:
        if regle.correspond(ligne):
            p = _depuis_regle(ligne, regle, ctx)
            if p:
                return p
    p = (_tva(ligne, ctx) or _virement_interne(ligne, ctx) or _associe(ligne, ctx) or _agence(ligne, ctx) or _depot(ligne, ctx) or _assurance(ligne, ctx)
         or _plateforme(ligne, ctx))
    if p:
        return p
    if ligne.montant > 0:
        return (_vente(ligne, ctx) or _rejet_facture(ligne, ctx) or _deblocage(ligne, ctx) or _conciergerie(ligne, ctx) or _loyer(ligne, ctx)
                or _interets(ligne, ctx) or Proposition())
    return (_rejet(ligne, ctx) or _pret(ligne, ctx) or _facture(ligne, ctx) or _interets_debit(ligne, ctx) or _frais(ligne, ctx)
            or _pret_introuvable(ligne, ctx) or Proposition())


def _tva(ligne, ctx):
    """Prélèvement ou remboursement de TVA de la DGFiP sur le compte d'une société assujettie : ni charge ni recette,
    il solde la TVA à payer (44551) ou le crédit de TVA (44567)."""
    from .tva import assujetti

    if "TVA" not in ligne.texte.split() or not assujetti(ctx.compte.proprietaire):
        return None
    quoi = "Paiement de TVA à l'État" if ligne.montant < 0 else "Remboursement de crédit de TVA"
    return Proposition("tva", VERIFIER, quoi, "libellé « TVA » sur le compte d'une société assujettie")


def _depuis_regle(ligne, regle, ctx):
    pourquoi = f"règle apprise : le libellé contient « {regle.motif} »"
    A = RegleRapprochement.Action
    if regle.action == A.LOYER and regle.bail and ligne.montant > 0:
        p = _loyer_du_bail(ligne, ctx.bail(regle.bail_id) or regle.bail, True, ctx)
        p.pourquoi = pourquoi
        return p
    if regle.action == A.VIREMENT and regle.compte_lie_id:
        return proposition_virement(ligne, regle.compte_lie, SURE, pourquoi)
    if regle.action == A.TRESORERIE:
        return Proposition("tresorerie", SURE, f"{ligne.sens_tresorerie} en compte courant : {regle.associe or 'associé'}",
                           pourquoi, associe=regle.associe, regle=regle)
    if regle.action == A.DEPENSE and regle.bien:
        deja = depense_deja_saisie(regle.bien, -ligne.montant, ligne.date, ctx.pieces) if ligne.montant < 0 else None
        if deja:  # taxe foncière mensualisée, assurance… déjà créée par la dépense récurrente ou importée : on la relie
            return Proposition("facture", SURE, f"Facture {deja.fournisseur or deja.libelle} {_e(getattr(deja, 'total', deja.montant))} "
                               f"du {deja.date:%d/%m/%Y} – {deja.bien} ({origine_piece(deja)})",
                               f"{pourquoi} ; même dépense déjà enregistrée : reliée, sans doublon", piece=deja, regle=regle)
        return Proposition("depense", SURE, f"Dépense « {regle.fournisseur or ligne.libelle} » – {regle.bien}", pourquoi,
                           bien=regle.bien, rubrique=regle.rubrique, fournisseur=regle.fournisseur, regle=regle)
    if regle.action == A.PRET and regle.pret and ligne.montant > 0:  # argent reçu de la banque du prêt : un déblocage
        return Proposition("deblocage", VERIFIER, f"Déblocage du prêt {regle.pret}", pourquoi, pret=regle.pret, regle=regle,
                           bien=bien_du_pret(regle.pret))
    if regle.action == A.PRET and regle.pret:
        return Proposition("pret", SURE, f"Échéance du prêt {regle.pret}", pourquoi, pret=regle.pret, regle=regle,
                           bien=bien_du_pret(regle.pret))
    if regle.action == A.DEPOT and regle.bail:
        return depot_du_bail(ligne, ctx.bail(regle.bail_id) or regle.bail, SURE, pourquoi)
    if regle.action == A.IGNORER:
        return Proposition("ignore", SURE, "Ignorer (hors gestion)", pourquoi, regle=regle)
    return None


MOTS_PLATEFORMES = {"airbnb": ("AIRBNB",), "booking": ("BOOKING",)}


def plateforme_du_libelle(ligne):
    for code, mots in MOTS_PLATEFORMES.items():
        if any(m in ligne.texte for m in mots):
            return code
    return None


def _plateforme(ligne, ctx):
    """Virement d'Airbnb ou de Booking : le net de une ou plusieurs réservations importées (à 1 € près). Le brut est la
    recette et la commission et les frais sont des charges (déjà comptés depuis les réservations) ; la taxe de séjour reste
    hors résultat. Sans réservation qui corresponde : à ventiler à la main (brut, commission, frais, taxe)."""
    from itertools import combinations

    if ligne.montant <= 0:
        return None
    code = plateforme_du_libelle(ligne)
    if not code:
        return None
    nom = dict(ReservationLCD.Plateforme.choices)[code]
    m = ligne.montant
    candidates = [r for r in ctx.reservations if r.plateforme == code and r.net > 0 and (
        (r.date_versement and abs((r.date_versement - ligne.date).days) <= 7)
        or (not r.date_versement and -45 <= (ligne.date - r.arrivee).days <= 45))]
    candidates.sort(key=lambda r: (abs(((r.date_versement or r.arrivee) - ligne.date).days), r.pk))
    trouve = None
    meme_jour = [r for r in candidates if r.date_versement and abs((r.date_versement - ligne.date).days) <= 3]
    if meme_jour and abs(sum((r.net for r in meme_jour), Decimal(0)) - m) <= ARRONDI:
        trouve = meme_jour
    else:
        for n in range(1, min(4, len(candidates[:15])) + 1):
            trouve = next((list(c) for c in combinations(candidates[:15], n) if abs(sum((r.net for r in c), Decimal(0)) - m) <= ARRONDI), None)
            if trouve:
                break
    if trouve:
        total = lambda champ: sum((getattr(r, champ) for r in trouve), Decimal(0))
        detail = (f"brut {_e(total('montant_brut'))} (recette) − commission {_e(total('commission'))} − frais "
                  f"{_e(total('frais_service'))} (charges) − taxe de séjour {_e(total('taxe_retenue'))} (hors résultat)")
        qui = trouve[0].voyageur if len(trouve) == 1 else f"{len(trouve)} réservations"
        return Proposition("lcd", SURE if len(trouve) == 1 else VERIFIER, f"Versement {nom} : {qui} – {trouve[0].lot}",
                           f"net des réservations importées = montant du virement ; {detail}", reservations=trouve)
    return Proposition("lcd", VERIFIER, f"Versement {nom} : à ventiler",
                       f"aucune réservation importée ne correspond : importez le CSV de {nom} ou indiquez le brut et les frais")


# --- reversement de la conciergerie ----------------------------------------------------------------------------------
CLES_CONCIERGERIE = ("brut", "commission", "menage", "autres")


def ecart_conciergerie(ligne, repartition):
    """Brut − commission − ménage − autres frais, comparé au virement : écart (0 si la répartition tombe juste)."""
    r = {k: repartition.get(k) or Decimal(0) for k in CLES_CONCIERGERIE}
    return (r["brut"] - r["commission"] - r["menage"] - r["autres"] - ligne.montant).quantize(DEUX)


def repartition_conciergerie(ligne, lot, mois, ctx):
    """Répartition proposée d'un reversement de la conciergerie pour un logement et un mois de séjours :
    brut = net des réservations du mois encore à rapprocher (ce que la conciergerie a encaissé) ; commission, ménage et
    autres frais = la facture de la conciergerie du mois si elle est enregistrée, sinon les frais de gestion du logement."""
    from . import lcd

    reservations = [r for r in ctx.reservations if r.lot_id == lot.pk and r.arrivee.year == mois.year and r.arrivee.month == mois.month]
    brut = sum((r.net for r in reservations), Decimal(0)).quantize(DEUX)
    facture = (PieceComptable.objects.filter(bien=lot.bien, rubrique="commission", piece_mere=None, mois_concerne=mois)
               .exclude(pk__in=LigneReleve.objects.exclude(piece=None).values("piece_id")).order_by("-pk").first())
    if facture:
        par_rubrique = {}
        for x in lignes_de_la_facture(facture):
            par_rubrique[x.rubrique] = par_rubrique.get(x.rubrique, Decimal(0)) + (x.montant or Decimal(0))
        commission = par_rubrique.pop("commission", Decimal(0))
        menage = par_rubrique.pop("menage", Decimal(0))
        autres = sum(par_rubrique.values(), Decimal(0))
        source = f"facture {facture.libelle or facture.fournisseur}"
    else:
        m = lcd.suivi_annuel(lot, mois.year)[mois.month - 1]
        commission, menage, autres = m["conciergerie"], m["menage"], m["consommables"]
        source = "frais de gestion du logement (aucune facture du mois enregistrée)"
    repartition = {"brut": brut, "commission": Decimal(commission).quantize(DEUX), "menage": Decimal(menage).quantize(DEUX),
                   "autres": Decimal(autres).quantize(DEUX)}
    return repartition, reservations, facture, source


def _conciergerie(ligne, ctx):
    """Reversement de la conciergerie (entrée « CONCIERGERIE … ») : les loyers qu'elle a encaissés (brut, recette) moins
    sa commission, le ménage et les autres frais (charges). Mois des séjours : le mois précédant le virement."""
    from datetime import timedelta

    if ligne.montant <= 0 or "CONCIERG" not in ligne.texte:
        return None
    lots = ctx.lots_lcd
    if not lots:
        return None
    lot = lots[0] if len(lots) == 1 else None
    mois = (ligne.date.replace(day=1) - timedelta(days=1)).replace(day=1)
    if lot is None:  # plusieurs logements : celui dont les réservations du mois donnent le brut le plus proche
        lot = min(lots, key=lambda l: abs(ecart_conciergerie(ligne, repartition_conciergerie(ligne, l, mois, ctx)[0])))
    repartition, reservations, facture, source = repartition_conciergerie(ligne, lot, mois, ctx)
    ecart = ecart_conciergerie(ligne, repartition)
    detail = (f"brut {_e(repartition['brut'])} − commission {_e(repartition['commission'])} − ménage {_e(repartition['menage'])} "
              f"− autres frais {_e(repartition['autres'])} ({source})")
    titre = f"Reversement de la conciergerie – {lot} – séjours de {MOIS_FR[mois.month - 1]} {mois.year}"
    if abs(ecart) > ARRONDI:
        titre += f" ⚠️ écart {_e(ecart)}"
    return Proposition("conciergerie", VERIFIER, titre, detail, bien=lot.bien, lot=lot, mois=mois, repartition=repartition,
                       reservations=reservations, facture=facture)


def proposition_virement(ligne, compte_lie, certitude=VERIFIER, pourquoi="", contrepartie=None):
    """Virement depuis ou vers un autre compte de trésorerie du titulaire : ni recette, ni charge, ni associé."""
    titre = f"Virement {'depuis' if ligne.montant > 0 else 'vers'} {compte_lie.nom} (autre compte de trésorerie)"
    return Proposition("virement", certitude, titre, pourquoi, compte_lie=compte_lie, contrepartie=contrepartie)


def numero_de_compte(compte):
    """Numéro de compte (11 caractères) tiré de l'IBAN français, ou les 11 derniers chiffres d'un autre IBAN."""
    iban = re.sub(r"\s", "", compte.iban or "").upper()
    if iban.startswith("FR") and len(iban) >= 25:
        return iban[14:25]
    chiffres = compte.chiffres_iban
    return chiffres[-11:] if len(chiffres) >= 11 else ""


def _virement_interne(ligne, ctx):
    for autre in ctx.lignes_autour(ligne.date):
        if autre.montant == -ligne.montant:
            if autre.compte.proprietaire_id == ctx.compte.proprietaire_id:
                return proposition_virement(ligne, autre.compte, SURE, f"même montant de sens opposé le {autre.date:%d/%m/%Y} sur "
                                            f"{autre.compte.nom}", contrepartie=autre)
            # compte d'un autre titulaire : ce n'est pas un mouvement interne (comptes de la même entité seulement) ; si
            # l'entité n'a qu'un associé, c'est sans doute son apport ou son remboursement en compte courant, à vérifier
            noms = ctx.compte.noms_associes
            if len(noms) == 1:
                return Proposition("tresorerie", VERIFIER, f"{ligne.sens_tresorerie} en compte courant : {noms[0]}",
                                   f"même montant de sens opposé sur {autre.compte.nom} ({autre.compte.proprietaire}), "
                                   "compte d'une autre entité", associe=noms[0])
    colle = ligne.texte.replace(" ", "")
    for c in ctx.comptes_tresorerie:
        numero = numero_de_compte(c)
        if numero and numero in colle:
            return proposition_virement(ligne, c, SURE, f"numéro du compte {c.nom} dans le libellé ; ni recette, ni charge")
    for c in ctx.comptes_tresorerie:
        nom = normaliser(c.nom)
        if c.placement and len(nom) >= 4 and f" {nom} " in f" {ligne.texte} ":
            return proposition_virement(ligne, c, VERIFIER, f"nom du compte {c.nom} dans le libellé")
    return None


def _associe(ligne, ctx):
    mots = set(ligne.texte.split())
    for nom in ctx.compte.noms_associes:  # nom tel que saisi sur la fiche du propriétaire : il est repris dans la liste
        if normaliser(nom) and set(normaliser(nom).split()) <= mots:
            return Proposition("tresorerie", SURE, f"{ligne.sens_tresorerie} en compte courant : {nom}",
                               "nom d'un associé du compte dans le libellé ; ni recette ni charge", associe=nom)
    return None


def _agence(ligne, ctx):
    texte = f" {ligne.texte} "
    for agence in ctx.agences:
        if not any(f" {m} " in texte for m in agence.motifs_releve):
            continue
        for r in ctx.recaps:
            if r.agence_id == agence.pk and r.solde_annonce == ligne.montant and (
                    r.date_solde is None or abs((r.date_solde - ligne.date).days) <= 31):
                sens = "versé par l'agence" if ligne.montant > 0 else "rendu à l'agence"
                return Proposition("agence", SURE, f"Solde du récap {r.annee} {sens} : {agence}",
                                   "nom de l'agence + montant du solde de son récap annuel", agence=agence, recap=r)
        if ligne.montant > 0:
            return Proposition("agence", SURE, f"Acompte de l'agence {agence}",
                               "nom de l'agence dans le libellé ; les loyers de ses biens sont déjà encaissés par l'agence, "
                               "l'acompte n'est pas un loyer (trésorerie)", agence=agence)
        return Proposition("agence", VERIFIER, f"Versement à l'agence {agence}",
                           "nom de l'agence ; si c'est une facture à part, choisissez « une facture déjà saisie »", agence=agence)
    return None


MOTS_DEPOT = {"CAUTION", "CAUTIONNEMENT", "DG"}


def _parle_de_depot(ligne):
    t = ligne.texte
    return bool(MOTS_DEPOT & set(t.split())) or "DEPOT DE GARANTIE" in t or "DEPOT GARANTIE" in t


def depot_du_bail(ligne, bail, certitude=VERIFIER, pourquoi=""):
    """Dépôt de garantie encaissé (argent reçu) ou rendu au locataire (argent sorti) : suivi des dépôts, hors loyers."""
    qui = f"{', '.join(str(l) for l in bail.locataires.all())} – {bail.lot}"
    sens = "encaissé" if ligne.montant > 0 else "rendu"
    return Proposition("depot", certitude, f"Dépôt de garantie {sens} : {qui}", pourquoi, bail=bail)


def _depot(ligne, ctx):
    if not _parle_de_depot(ligne):
        return None
    m = abs(ligne.montant)
    nommes = _baux_nommes(ligne, ctx)
    if len(nommes) > 1:
        nommes = [b for b in nommes if b.depot_garantie == m] or nommes
    if len(nommes) == 1:
        b = nommes[0]
        exact = b.depot_garantie == m
        return depot_du_bail(ligne, b, SURE if exact else VERIFIER,
                             "« caution » dans le libellé + nom reconnu" + (" + montant du dépôt du bail" if exact else ""))
    memes = [b for b in (nommes or ctx.baux) if b.depot_garantie == m]
    if ligne.montant > 0 and not nommes:
        # dépôt reçu sans nom reconnu : seulement un bail dont ce dépôt n'est pas encore encaissé (pas l'ancien bail du lot)
        memes = [b for b in memes if _depot_a_recevoir(b) == m]
    if len(memes) == 1:
        return depot_du_bail(ligne, memes[0], VERIFIER, "« caution » dans le libellé + montant du dépôt du bail")
    pourquoi = "« caution » dans le libellé : choisissez le bail"
    if ligne.montant > 0 and not memes:
        pourquoi += (" ; bail pas encore créé (dépôt reçu à la signature) ? Laissez la ligne à traiter : "
                     "elle sera proposée toute seule dès que le bail sera enregistré")
    return Proposition("depot", VERIFIER, "Dépôt de garantie", pourquoi, choix=memes or nommes or ctx.baux)


def lignes_depot_en_attente(bail):
    """Lignes du relevé encore à traiter qui ressemblent au dépôt de garantie de ce bail (reçu avant que le bail soit
    créé) : même montant, « caution » ou nom du locataire dans le libellé, sur un compte qui gère ce bien."""
    m = bail.depot_garantie or Decimal(0)
    if m <= 0 or _depot_a_recevoir(bail) < m:
        return []
    noms = {x for l in bail.locataires.all() for x in _mots(l.nom) if len(x) >= 3 and x not in MOTS_VIDES}
    debut = bail.date_debut - timedelta(days=120) if bail.date_debut else None
    lignes = LigneReleve.objects.filter(statut=LigneReleve.Statut.A_TRAITER, montant=m).select_related("compte__proprietaire")
    if debut:
        lignes = lignes.filter(date__gte=debut)
    resultat = []
    for ligne in lignes.order_by("date"):
        if not ligne.compte.biens_geres().filter(pk=bail.lot.bien_id).exists():
            continue
        if _parle_de_depot(ligne) or noms & set(ligne.texte.split()):
            resultat.append(ligne)
    return resultat


MOIS_D_AVANCE = 2  # un virement règle au plus le loyer du mois qui suit le suivant (130 € pour deux mois d'avance)


def peut_regler(jour, echeance):
    """Un virement de ce jour peut-il régler ce loyer ? Jamais un loyer de plus de 2 mois après le virement : un virement de
    septembre 2025 ne paie pas octobre 2026 (relevé de 2025 importé après coup, mois déjà comptés par l'historique)."""
    return echeance.periode <= _ajouter_mois(jour.replace(day=1), MOIS_D_AVANCE)


def _ajouter_mois(d, n):
    for _ in range(n):
        d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return d


def _baux_nommes(ligne, ctx):
    mots = set(ligne.texte.split())
    return [b for b in ctx.baux if b.noms & mots]


def _mode(ligne):
    mots = set(ligne.texte.split())
    if mots & {"CAF", "APL", "ALLOCATION", "ALLOCATIONS", "CNAF"}:
        return ModePaiement.CAF
    if mots & {"PRLV", "PRELEVEMENT"}:
        return ModePaiement.PRELEVEMENT
    if mots & {"CHQ", "CHEQUE", "REMISE"}:
        return ModePaiement.CHEQUE
    return ModePaiement.VIREMENT


def _deja_encaisse(ligne, bail, qui, ctx):
    """Loyer déjà enregistré dans l'appli (historique repris, « Encaisser le mois », saisie) : la ligne du relevé est
    l'argent de ce paiement, ou une partie (paiement en deux virements). On relie, sans créer d'avance."""
    if ctx is None:
        return None
    m = ligne.montant
    possibles = []
    for v in ctx.versements + ctx.versements_relies:
        if v.bail_id != bail.pk or abs((v.date - ligne.date).days) > 45:
            continue
        reste = v.montant - (ctx.deja_pointe.get(v.pk) or Decimal(0))
        ecart = abs((v.date - ligne.date).days)
        partiel = reste - m > ARRONDI
        # une partie d'un paiement : seulement s'il est tout proche (pas le loyer d'un autre mois)
        if m <= reste + ARRONDI and (not partiel or ecart <= 20):
            possibles.append((partiel, ecart, v, reste))
    if not possibles:
        return None
    partiel, _, v, reste = min(possibles, key=lambda x: (x[0], x[1]))
    origine = "repris de l'historique" if (v.notes or "").startswith("Repris du suivi historique") else "déjà saisi"
    quoi = "ce virement le règle" if not partiel else f"ce virement en est une partie ({_e(reste)} restant à pointer)"
    return Proposition("loyer", VERIFIER, f"Déjà encaissé : paiement du {v.date:%d/%m/%Y} de {qui} ({_e(v.montant)})",
                       f"paiement {origine} dans l'appli ; {quoi} : on le relie, sans doublon ni avance", bail=bail, versement=v)


def _doublon_a_remplacer(ligne, bail, ctx, montant):
    """Paiement du même bail, pas encore relié au relevé, du montant de la part loyer (à 1 € près), à 45 jours près et
    affecté à des loyers : le virement (dépôt + premier loyer) est ce même argent."""
    if ctx is None:
        return None
    possibles = [v for v in ctx.versements
                 if v.bail_id == bail.pk and abs((v.date - ligne.date).days) <= 45 and abs(v.montant - montant) <= ARRONDI
                 and not v.part_depot and not v.rembourse and not ctx.deja_pointe.get(v.pk) and v.paiements.exists()]
    return min(possibles, key=lambda v: abs((v.date - ligne.date).days), default=None)


MOTIF_ARRONDI = "Arrondi du prorata (virement du relevé)"


def remplacer_doublon(nouveau, ancien):
    """Le paiement reçu `nouveau` (ligne du relevé) est le même argent que `ancien` (repris de l'historique, saisi à la
    main) : les loyers réglés par l'ancien le sont maintenant par le nouveau, dans la limite de ce qu'il lui reste ;
    l'ancien est annulé (gardé dans l'historique, motif qui nomme le nouveau). Un écart d'arrondi (653,33 reçus pour
    653,34 dus) devient une remise."""
    dispo = nouveau.avance
    for p in list(ancien.paiements.select_related("echeance").order_by("echeance__periode", "pk")):
        e, montant = p.echeance, p.montant
        p.delete()
        part = min(montant, dispo)
        if part > 0:
            Paiement.objects.create(echeance=e, versement=nouveau, date=nouveau.date, montant=part, mode=nouveau.mode,
                                    notes=f"{nouveau.get_mode_display()} du {nouveau.date:%d/%m/%Y}")
            dispo -= part
        e.refresh_from_db()
        reste = e.reste_du
        if 0 < reste <= ARRONDI and montant - part <= ARRONDI:
            e.remise = (e.remise or 0) + reste
            e.motif_remise = e.motif_remise or MOTIF_ARRONDI
            e.save(update_fields=["remise", "motif_remise"])
            e.mettre_a_jour_statut()
    ancien.annule = True
    ancien.motif_annulation = f"Doublon du virement du relevé du {nouveau.date:%d/%m/%Y} (paiement reçu {nouveau.pk})"[:255]
    ancien.save(update_fields=["annule", "motif_annulation"])


def _retablir_doublons(nouveau):
    """Défaire la ligne du relevé : le paiement qu'elle remplaçait compte de nouveau, sur les mêmes loyers."""
    anciens = list(Versement.objects.filter(bail=nouveau.bail_id, annule=True,
                                            motif_annulation__endswith=f"(paiement reçu {nouveau.pk})"))
    if not anciens:
        return
    loyers = [p.echeance for p in nouveau.paiements.select_related("echeance").order_by("echeance__periode")]
    nouveau.delete()
    for ancien in anciens:
        ancien.annule, ancien.motif_annulation = False, ""
        ancien.save(update_fields=["annule", "motif_annulation"])
        reste, parts = ancien.montant, []
        for e in loyers:
            e.refresh_from_db()
            if e.motif_remise == MOTIF_ARRONDI:
                e.remise, e.motif_remise = 0, ""
                e.save(update_fields=["remise", "motif_remise"])
            part = min(e.reste_du, reste)
            if part > 0:
                parts.append((e, part))
                reste -= part
        ancien.repartir(parts)


def corriger_doublons_entree():
    """Reprise des données d'avant le remplacement automatique : virement du relevé (dépôt + premier loyer) validé alors
    que le premier loyer était déjà réglé par un paiement repris de l'historique ou saisi à la main. Sa part loyer restait
    en avance et s'est imputée sur un loyer suivant (« Avance du virement du … »). Ces avances sont retirées, le paiement en
    double est remplacé par le virement, et ce qui reste vraiment en avance est réimputé. Renvoie les messages ; une année
    déclarée ou bloquée n'est pas touchée (message)."""
    messages = []
    nouveaux = (Versement.objects.filter(annule=False, lignes_releve__cree=True, lignes_releve__nature="loyer")
                .select_related("bail__lot__bien").distinct().order_by("date", "pk"))
    for v in nouveaux:
        avances = list(v.paiements.filter(notes__startswith="Avance du").select_related("echeance"))
        regle = sum((p.montant for p in v.paiements.all() if p not in avances), Decimal(0))
        disponible = v.montant - (v.part_depot or 0) - (v.rembourse or 0) - regle
        if disponible <= ARRONDI:
            continue
        possibles = [a for a in Versement.objects.filter(bail=v.bail_id, annule=False, lignes_releve=None, part_depot=0, rembourse=0)
                     .exclude(pk=v.pk).exclude(mode__in=(ModePaiement.AGENCE, ModePaiement.DEPOT))
                     if abs((a.date - v.date).days) <= 45 and abs(a.montant - disponible) <= ARRONDI and a.paiements.exists()]
        if not possibles:
            continue
        ancien = min(possibles, key=lambda a: abs((a.date - v.date).days))
        nom = f"{v.bail} : virement du {v.date:%d/%m/%Y} ({_e(v.montant)})"
        bien = v.bail.lot.bien
        motif = _verrou([bien], v.date.year) or _verrou([bien], ancien.date.year)
        if motif:
            messages.append(f"{nom} : saisie bloquée ({motif}), rien fait.")
            continue
        with transaction.atomic():
            loyers = [p.echeance for p in avances]
            for p in avances:
                p.delete()
            remplacer_doublon(v, ancien)
            for e in loyers:
                Versement.imputer_avances(Echeance.objects.get(pk=e.pk))
        mois = ", ".join(f"{e.periode:%m/%Y}" for e in loyers) or "aucun"
        messages.append(f"{nom} remplace le paiement en double du {ancien.date:%d/%m/%Y} ({_e(ancien.montant)}) ; "
                        f"avance retirée des loyers : {mois}.")
    return messages


def _mois_manquant(ligne, bail):
    """Loyer d'un mois du bail jamais créé autour de la date du virement : mois d'entrée d'un bail saisi après coup, mois de
    départ d'un bail terminé avant sa création (départ le 02/06 : juin jamais généré)… Échéance non enregistrée, au
    prorata des jours occupés : elle est créée en validant."""
    if not bail.pk or not bail.date_debut:
        return None

    mois = ligne.date.replace(day=1)
    suivant = (mois.replace(day=28) + timedelta(days=4)).replace(day=1)
    precedent = (mois - timedelta(days=1)).replace(day=1)
    debut = bail.date_debut.replace(day=1)
    fin = bail.date_fin.replace(day=1) if bail.date_fin else None
    for periode in (mois, suivant, precedent):
        if periode < debut or (fin and periode > fin) or (fin and ligne.date > bail.date_fin + timedelta(days=45)):
            continue
        if Echeance.objects.filter(bail=bail, periode=periode, nature=Echeance.Nature.LOYER).exists():
            continue
        loyer, charges = bail.montants_du_mois(periode)
        return Echeance(bail=bail, periode=periode, nature=Echeance.Nature.LOYER, loyer_hc=loyer, charges=charges,
                        date_exigibilite=bail.date_exigibilite_du_mois(periode))
    return None


def _depot_a_recevoir(bail):
    """Dépôt de garantie prévu au bail et pas encore encaissé (souvent payé avec le premier loyer)."""
    prevu = bail.depot_garantie or Decimal(0)
    if prevu <= 0 or not bail.pk:
        return Decimal(0)
    recu = sum((x.montant for x in bail.mouvements_depot.all() if x.type == MouvementDepot.Type.ENCAISSEMENT), Decimal(0))
    return max(prevu - recu, Decimal(0))


def _loyer_du_bail(ligne, bail, nomme, ctx=None, depot=None):
    """Proposition de loyer pour un bail donné : montant comparé aux loyers non soldés, du plus ancien au plus récent.
    Virement qui mêle loyer et dépôt de garantie (premier loyer + dépôt) : le dépôt prévu au bail et pas encore reçu est mis
    à part quand le reste correspond au loyer. `depot` : part de dépôt indiquée à la main (formulaire « Changer »)."""
    m = ligne.montant
    if depot:
        p, _ = _loyer_montant(ligne, bail, nomme, ctx, m - depot, avec_deja=False)
        return _avec_depot(p, depot, f"dont {_e(depot)} de dépôt de garantie (indiqué)")
    p, bon = _loyer_montant(ligne, bail, nomme, ctx, m)
    if bon:
        return p
    a_recevoir = _depot_a_recevoir(bail)
    if a_recevoir > 0 and m > a_recevoir + ARRONDI:
        p2, bon2 = _loyer_montant(ligne, bail, nomme, ctx, m - a_recevoir, avec_deja=False)
        if bon2:
            return _avec_depot(p2, a_recevoir, f"{_e(m - a_recevoir)} de loyer + {_e(a_recevoir)} de dépôt de garantie prévu au bail")
        doublon = _doublon_a_remplacer(ligne, bail, ctx, m - a_recevoir)
        if doublon is not None:
            # premier loyer déjà marqué payé par un paiement repris de l'historique (ou saisi à la main) sans ligne de relevé :
            # ce virement est ce même argent, plus le dépôt. Sans ça, la part loyer restait en avance et s'imputait sur un
            # loyer suivant (janvier 2027 « payé en partie » par le virement d'entrée de juin 2026)
            qui = f"{', '.join(str(l) for l in bail.locataires.all())} – {bail.lot}"
            mois = ", ".join(f"{x.echeance.periode:%m/%Y}" for x in doublon.paiements.all())
            return Proposition("loyer", VERIFIER, f"Dépôt de garantie + loyer {mois} déjà encaissé : {qui}",
                               f"{_e(m - a_recevoir)} de loyer + {_e(a_recevoir)} de dépôt de garantie prévu au bail ; le loyer "
                               f"est déjà réglé par le paiement du {doublon.date:%d/%m/%Y} ({_e(doublon.montant)}, sans ligne de "
                               "relevé) : ce virement le remplace, sans doublon ni avance",
                               bail=bail, mode=_mode(ligne), part_depot=a_recevoir, remplace=doublon)
    if a_recevoir > 0 and abs(m - a_recevoir) <= ARRONDI and not p.parts and not p.versement:
        return depot_du_bail(ligne, bail, VERIFIER, f"{'nom reconnu' if nomme else 'nom absent du libellé'} + montant du dépôt "
                                                    "de garantie prévu au bail, aucun loyer à payer")
    return p


def loyers_des_mois(ligne, bail, du, au, depot=None):
    """« Changer » › un loyer, mois réglés indiqués à la main (« du » / « au », AAAA-MM) : virement qui paie plusieurs mois
    d'un coup, dont certains jamais créés dans l'appli (330 € le 06/05/2025 = janvier à mai 2025). Les loyers manquants
    sont créés en validant ; ce qui dépasse reste en avance. (proposition, None) ou (None, erreur)."""
    from datetime import date

    def mois(texte):
        try:
            a, m = map(int, (texte or "").strip().split("-")[:2])
            return date(a, m, 1)
        except ValueError:
            return None

    debut, fin = mois(du), mois(au) or mois(du)
    if debut is None or fin is None or fin < debut:
        return None, "Mois réglés : indiquez le premier et le dernier mois (le dernier après le premier)."
    if bail.date_debut and debut < bail.date_debut.replace(day=1) or bail.date_fin and fin > bail.date_fin.replace(day=1):
        return None, f"Mois réglés : en dehors des dates du bail de {bail.lot}."
    reste = ligne.montant - (depot or 0)
    parts, periode = [], debut
    while periode <= fin and reste > 0:
        e = Echeance.objects.filter(bail=bail, periode=periode, nature=Echeance.Nature.LOYER).first()
        if e is None:
            loyer, charges = bail.montants_du_mois(periode)
            e = Echeance(bail=bail, periode=periode, nature=Echeance.Nature.LOYER, loyer_hc=loyer, charges=charges,
                         date_exigibilite=bail.date_exigibilite_du_mois(periode))
            du_mois = e.total
        else:
            du_mois = e.reste_du
        if du_mois > 0:
            part = min(du_mois, reste)
            parts.append((e, part))
            reste -= part
        periode = _ajouter_mois(periode, 1)
    if not parts:
        return None, "Ces mois sont déjà tous réglés."
    qui = f"{', '.join(str(l) for l in bail.locataires.all())} – {bail.lot}"
    mois_txt = f"{debut:%m/%Y}" if debut == fin else f"{debut:%m/%Y} à {fin:%m/%Y}"
    pourquoi = "mois choisis ; les loyers jamais créés le sont en validant"
    if reste > 0:
        pourquoi += f" ; {_e(reste)} en trop gardés en avance"
    p = Proposition("loyer", VERIFIER, f"Loyers {mois_txt} : {qui}", pourquoi, bail=bail, parts=parts, mode=_mode(ligne))
    if depot:
        p.part_depot = depot
    return p, None


def _avec_depot(p, depot, pourquoi):
    p.part_depot = depot
    p.certitude = VERIFIER
    p.titre = p.titre.replace(" : ", " + dépôt de garantie : ", 1) if p.parts else p.titre.replace("Avance", "Dépôt de garantie + avance", 1)
    p.pourquoi = f"{p.pourquoi} ; {pourquoi}"
    return p


def _loyer_montant(ligne, bail, nomme, ctx, m, avec_deja=True):
    """(proposition, trouvé) pour le montant m de loyer : trouvé = montant exact d'un loyer (à 1 € près), de plusieurs loyers
    à la suite, d'un loyer à créer, ou paiement déjà enregistré."""
    mode = _mode(ligne)
    caf = " (part CAF)" if mode == ModePaiement.CAF else ""
    qui = f"{', '.join(str(l) for l in bail.locataires.all())} – {bail.lot}"
    mois_ligne = ligne.date.replace(day=1)
    restes = [(e, e.total - e.remise - sum((p.montant for p in e.paiements.all()), Decimal(0))) for e in getattr(bail, "non_payees", [])
              if peut_regler(ligne.date, e)]
    restes = [(e, r) for e, r in restes if r > 0]
    base = "nom reconnu" if nomme else "nom absent du libellé"
    exacts = [(e, r) for e, r in restes if abs(r - m) <= ARRONDI]
    if exacts:
        # plusieurs loyers du même montant restent dus (novembre payé en retard début décembre, décembre déjà créé) :
        # le virement règle le plus ancien, comme « Encaisser », et la ligne est à vérifier, jamais validée toute seule
        # (sinon décembre passait « payé » et novembre restait dû)
        exactement = [x for x in exacts if x[1] == m] or exacts
        e = exactement[0][0]
        proche = abs((e.periode - mois_ligne).days) <= 62 or e == restes[0][0]
        seul = len(exacts) == 1
        pourquoi = f"{base} + montant exact" if seul else (
            f"{base} + montant exact ; {len(exacts)} loyers de ce montant restent dus "
            f"({', '.join(f'{x.periode:%m/%Y}' for x, _ in exacts)}) : le plus ancien est réglé en premier, vérifiez")
        return Proposition("loyer", SURE if nomme and proche and seul else VERIFIER, f"Loyer {e.periode:%m/%Y}{caf} : {qui}",
                           pourquoi, bail=bail, parts=[(e, m)], mode=mode), True
    cumul, parts = Decimal(0), []
    for e, r in restes:
        cumul += r
        parts.append((e, r))
        if abs(cumul - m) <= ARRONDI and len(parts) > 1:
            parts[-1] = (e, r + m - cumul)  # l'arrondi va sur le dernier mois, sans avance
            mois = " + ".join(f"{e.periode:%m/%Y}" for e, _ in parts)
            return Proposition("loyer", VERIFIER, f"Loyers {mois}{caf} : {qui}", f"{base} ; montant = {len(parts)} loyers non soldés",
                               bail=bail, parts=parts, mode=mode), True
        if cumul > m + ARRONDI:
            break
    if avec_deja and not restes:
        deja = _deja_encaisse(ligne, bail, qui, ctx)
        if deja:
            return deja, True
    manquant = _mois_manquant(ligne, bail)
    if manquant is not None and abs(manquant.total - m) <= ARRONDI:
        periode = manquant.periode
        if bail.date_fin and periode == bail.date_fin.replace(day=1):
            quand, mot = f" (départ le {bail.date_fin:%d/%m/%Y})", "du mois de départ au prorata"
        elif periode == bail.date_debut.replace(day=1) and bail.date_debut.day > 1:
            quand, mot = f" (entrée le {bail.date_debut:%d/%m/%Y})", "du mois d'entrée au prorata"
        else:
            quand, mot = "", "de ce mois"
        # nom reconnu + loyer plein du mois du virement (pas un prorata) : aussi sûr qu'un loyer déjà créé
        certitude = SURE if nomme and not quand and periode == ligne.date.replace(day=1) else VERIFIER
        return Proposition("loyer", certitude, f"Loyer {periode:%m/%Y}{quand}{caf} : {qui}",
                           f"{base} ; loyer {mot} ({_e(manquant.total)}), pas encore créé : il le sera en validant",
                           bail=bail, parts=[(manquant, m)], mode=mode), True
    # bail en cours à la date du virement, même s'il est terminé aujourd'hui (un bail « terminé » sans date de fin : on ne sait pas)
    en_cours = _bail_couvre(bail, ligne.date) and (bail.actif or bail.date_fin is not None)
    if not restes and manquant is not None and m < manquant.total - ARRONDI and en_cours:
        # loyer payé en plusieurs virements (700 € + 70 € le même jour) : cette ligne en règle une partie
        reste = manquant.total - m
        soeur = LigneReleve.objects.filter(compte=ligne.compte, date=ligne.date, montant=reste,
                                           statut=LigneReleve.Statut.A_TRAITER).exclude(pk=ligne.pk).exists()
        complement = (f"avec le virement de {_e(reste)} du même jour, le loyer est complet" if soeur
                      else f"il restera {_e(reste)} à payer")
        return Proposition("loyer", VERIFIER, f"Loyer {manquant.periode:%m/%Y} (en partie){caf} : {qui}",
                           f"{base} ; {_e(m)} sur le loyer de ce mois ({_e(manquant.total)}), pas encore créé : il le sera en "
                           f"validant ; {complement}", bail=bail, parts=[(manquant, m)], mode=mode), soeur
    if not restes:
        if not bail.actif and not en_cours:
            return Proposition("loyer", VERIFIER, f"Avance{caf} : {qui} (bail terminé)",
                               f"{base} ; ce bail est marqué terminé et n'a plus de loyer à payer : vérifiez sa date de fin "
                               "sur la fiche du bail, ou s'il s'agit du dépôt de garantie", bail=bail, parts=[], mode=mode), False
        return Proposition("loyer", VERIFIER, f"Avance{caf} : {qui}", f"{base} ; aucun loyer à payer, le montant reste en avance",
                           bail=bail, parts=[], mode=mode), False
    parts = [(e, p) for e, p in Versement.repartition_proposee(bail, m, jusqu_au=ligne.date) if p > 0] if bail.pk else []
    premier, reste_premier = restes[0]
    if m < reste_premier:
        return Proposition("loyer", VERIFIER, f"Loyer {premier.periode:%m/%Y} partiel{caf} : {qui}",
                           f"{base} ; {_e(m)} reçus sur {_e(reste_premier)} dus, le reste restera à payer", bail=bail, parts=parts,
                           mode=mode), False
    avance = m - sum((p for _, p in parts), Decimal(0))
    mois = " + ".join(f"{e.periode:%m/%Y}" for e, _ in parts)
    return Proposition("loyer", VERIFIER, f"Loyers {mois}{caf} : {qui}",
                       f"{base} ; {'avance gardée : ' + _e(avance) if avance > 0 else 'dernier loyer en partie'}",
                       bail=bail, parts=parts, mode=mode), False


MARGE_BAIL = timedelta(days=45)  # premier loyer payé un peu avant l'entrée, dernier un peu après le départ


def _bail_couvre(bail, jour):
    """Le virement tombe pendant le bail (à 45 jours près)."""
    return ((not bail.date_debut or bail.date_debut - MARGE_BAIL <= jour)
            and (not bail.date_fin or jour <= bail.date_fin + MARGE_BAIL))


def _hors_periode(ligne, nommes, ctx):
    """Le locataire nommé n'avait pas encore (ou n'avait plus) ce bail à la date du virement : il payait un autre logement
    (ancien bail pas encore saisi, autre lot) ou la date du bail est fausse. Aucune avance proposée : on fait choisir."""
    b = min(nommes, key=lambda x: min(abs((x.date_debut - ligne.date).days) if x.date_debut else 10 ** 6,
                                      abs((x.date_fin - ligne.date).days) if x.date_fin else 10 ** 6))
    qui = f"{', '.join(str(l) for l in b.locataires.all())}"
    if b.date_debut and ligne.date < b.date_debut:
        quand = f"son bail sur {b.lot} ne commence que le {b.date_debut:%d/%m/%Y}"
    else:
        quand = f"son bail sur {b.lot} s'est terminé le {b.date_fin:%d/%m/%Y}"
    autres = [x for x in ctx.baux if _bail_couvre(x, ligne.date) and x not in nommes]
    # un autre bail en cours à cette date attend exactement ce montant (logement d'avant, bail au nom du conjoint…) : on le propose
    bons = [p for p, bon in (_loyer_montant(ligne, x, False, ctx, ligne.montant) for x in autres) if bon and p.bail]
    if len(bons) == 1:
        p = bons[0]
        p.certitude = VERIFIER
        p.pourquoi = (f"{qui} : {quand} ; ce bail-ci, en cours à cette date, attend exactement ce montant ({p.pourquoi}) : "
                      "vérifiez que c'est bien le logement qu'il payait")
        return p
    return Proposition("loyer", VERIFIER, f"Hors bail : {qui} au {ligne.date:%d/%m/%Y}",
                       f"nom reconnu, mais {quand} : ce n'est pas une avance. Il payait sans doute un autre logement "
                       "(saisissez son ancien bail) ou la date du bail est à corriger ; sinon choisissez le bail avec « Changer »",
                       choix=autres or nommes)


def _loyer(ligne, ctx):
    nommes = _baux_nommes(ligne, ctx)
    for v in ctx.versements:  # paiement déjà saisi à la main : on le relie au lieu d'en créer un second
        if abs(v.montant - ligne.montant) <= ARRONDI and abs((v.date - ligne.date).days) <= 20 and (not nommes or v.bail in nommes):
            qui = ", ".join(str(l) for l in v.bail.locataires.all()) or str(v.bail)
            return Proposition("loyer", SURE if nommes else VERIFIER, f"Déjà saisi : paiement du {v.date:%d/%m/%Y} de {qui}",
                               "même montant, date proche : on le relie, sans doublon", bail=v.bail, versement=v)
    if nommes:
        pendant = [b for b in nommes if _bail_couvre(b, ligne.date)]
        if not pendant:  # nom reconnu, mais son bail commence après (ou finit avant) la date du virement : pas une avance
            return _hors_periode(ligne, nommes, ctx)
        nommes = pendant
    actifs = [b for b in nommes if b.actif] or nommes
    if len(actifs) == 1:
        return _loyer_du_bail(ligne, actifs[0], True, ctx)
    if len(actifs) > 1:
        p = _loyer_du_bail(ligne, actifs[0], True, ctx)
        p.certitude, p.choix = VERIFIER, actifs
        p.pourquoi = "plusieurs baux à ce nom : choisissez le bon"
        return p
    candidats = [b for b in ctx.baux if any(e.reste_du == ligne.montant and peut_regler(ligne.date, e) for e in getattr(b, "non_payees", []))]
    if len(candidats) == 1:
        return _loyer_du_bail(ligne, candidats[0], False, ctx)
    if len(candidats) > 1:
        p = Proposition("loyer", VERIFIER, f"{len(candidats)} locataires doivent {_e(ligne.montant)}", "même montant, nom absent du libellé",
                        choix=candidats)
        return p
    return None


def _interets(ligne, ctx):
    """Intérêts reçus sur le compte : produit financier d'une société ou d'un LMNP (rubrique « Produits financiers ») ;
    pour un compte en revenus fonciers, à ignorer (hors annexe 2072 / 2044)."""
    if not {"INTERETS", "INTERET", "REMUNERATION"} & set(ligne.texte.split()):
        return None
    compta = [b for b in ctx.biens if b.comptabilite in ("lmnp", "societe")]
    bien = ctx.biens[0] if len(ctx.biens) == 1 else (compta[0] if ctx.compte.placement and len(compta) == 1 else None)
    if bien and bien.comptabilite in ("lmnp", "societe"):
        return Proposition("avoir", VERIFIER, f"Intérêts du compte : produit financier – {bien}", "intérêts reçus (compte 761)",
                           bien=bien, fournisseur=ctx.compte.banque or "Banque", rubrique="produits_fin")
    if ctx.compte.placement and len(compta) > 1:
        return Proposition("avoir", AUCUNE, "Intérêts du compte : produit financier (choisir le bien)", "intérêts reçus (compte 761)",
                           fournisseur=ctx.compte.banque or "Banque", rubrique="produits_fin")
    return Proposition("ignore", VERIFIER, "Intérêts du compte : ignorer", "produit financier, hors loyers")


def _assurance(ligne, ctx):
    """Indemnité AirCover (Airbnb) ou d'assurance reçue après des dégâts : produit « Remboursement assurance (AirCover) »
    (LMNP, société : compte 758) ou recette de la ligne 3 de la 2072 / 2044 (location nue)."""
    mots = set(ligne.texte.split())
    if ligne.montant <= 0 or not ("AIRCOVER" in ligne.texte or ({"INDEMNITE", "INDEMNISATION", "SINISTRE"} & mots and "ASSURANCE" in ligne.texte)):
        return None
    lcd = [b for b in ctx.biens if any(l.exploitation == "courte" or l.en_courte_duree_pendant(ligne.date - timedelta(days=60), ligne.date)
                                             for l in b.lots.all())] if "AIRCOVER" in ligne.texte else []
    choix = lcd if len(lcd) == 1 else ctx.biens
    bien = choix[0] if len(choix) == 1 else None
    rubrique = ("3" if famille_depense(bien) == "foncier" else "indemnite_assur") if bien else "indemnite_assur"
    return Proposition("avoir", VERIFIER, "Remboursement d'assurance (AirCover)" + (f" – {bien}" if bien else " : choisir le bien"),
                       "indemnité AirCover / assurance après dégâts : produit, pas une baisse de charge", bien=bien,
                       fournisseur="Airbnb (AirCover)" if "AIRCOVER" in ligne.texte else "", rubrique=rubrique)


def _interets_debit(ligne, ctx):
    """Agios, intérêts débiteurs du découvert : charge financière (rubrique « Intérêts débiteurs »)."""
    mots = set(ligne.texte.split())
    if not ("AGIOS" in mots or ({"INTERETS", "INTERET"} & mots and any(m.startswith("DEBIT") for m in mots))):
        return None
    bien = ctx.biens[0] if len(ctx.biens) == 1 else None
    return Proposition("depense", VERIFIER if bien else AUCUNE, "Intérêts débiteurs : créer une dépense" + (f" – {bien}" if bien else " (choisir le bien)"),
                       "agios, intérêts débiteurs", bien=bien, fournisseur=ctx.compte.banque or "Banque", rubrique="interets_debit")


def vente_du_bien(ligne, bien, certitude=VERIFIER, pourquoi=""):
    """Virement du notaire pour la vente de ce bien : réparti entre le prix et les remboursements de l'acquéreur
    saisis sur la fiche du bien (le prix est le reste du virement)."""
    from . import vente

    parts, ecart = vente.ventilation(bien, ligne.montant)
    notes = []
    if len(parts) == 1:
        notes.append("aucun remboursement de l'acquéreur saisi sur la fiche du bien")
    if ecart:
        notes.append(f"écart de {_e(ecart)} avec le prix saisi (prêt remboursé ou frais retenus par le notaire ?)")
    return Proposition("vente", certitude, f"Virement du notaire : vente de {bien}", " ; ".join([x for x in [pourquoi] + notes if x]),
                       bien=bien, ventilation=parts)


def _vente(ligne, ctx):
    """Argent reçu peu avant ou après la date de vente d'un bien : prix + remboursements, ou libellé du notaire."""
    from . import vente

    proches = vente.biens_vendus_proches(ctx.biens, ligne.date)
    if not proches:
        return None
    notaire = bool(vente.MOTS_NOTAIRE & set(ligne.texte.split()))
    exacts = [b for b in proches if vente.prix_connu(b) is not None and vente.prix_connu(b) + b.total_remboursements == ligne.montant]
    if len(exacts) == 1:
        return vente_du_bien(ligne, exacts[0], SURE if notaire else VERIFIER, "prix de vente + remboursements de l'acquéreur")
    if notaire and len(proches) == 1:
        return vente_du_bien(ligne, proches[0], VERIFIER, "virement d'un notaire près de la date de vente")
    return None


def _rejet(ligne, ctx):
    mots = set(ligne.texte.split())
    if not mots & {"REJET", "IMPAYE", "RETOUR", "ANNULATION"}:
        return None
    for v in ctx.versements_relies + ctx.versements:
        if v.montant == -ligne.montant and v.bail.noms & mots:
            return Proposition("loyer", VERIFIER, f"Rejet du paiement du {v.date:%d/%m/%Y} ({_e(v.montant)})",
                               "le paiement sera annulé, ses loyers redeviennent à payer", bail=v.bail, versement=v, rejet=True)
    return None


def bien_du_pret(pret):
    """Bien financé par le prêt : son bien, sinon celui de ses lots financés s'ils sont tous du même bien."""
    if pret.bien_id:
        return pret.bien
    biens = {pl.lot.bien for pl in pret.lots_finances.all()}
    return biens.pop() if len(biens) == 1 else None


def numeros_du_pret(reference):
    """Façons dont la banque peut écrire le n° du prêt dans le libellé, sans espaces : « 10278 07315 00020028111 » s'écrit
    « 07315 200281 11 » chez le Crédit Mutuel (guichet + n° de compte sans les zéros de tête, coupé par des espaces)."""
    ref = normaliser(reference).replace(" ", "")
    chiffres = re.sub(r"\D", "", ref)
    numeros = {ref}
    if len(chiffres) >= 6:
        numeros |= {chiffres, chiffres.lstrip("0")}
        if len(chiffres) > 11:  # banque (5) + guichet (5) + compte (11) : le n° de compte seul, sans ses zéros de tête
            numeros.add(chiffres[-11:].lstrip("0"))
    return {n for n in numeros if len(n) >= 6}


def numero_du_pret_dans(pret, texte):
    colle = texte.replace(" ", "")
    return any(n in colle for n in numeros_du_pret(pret.reference))


ECART_PRET = Decimal("0.03")  # 3 % : assurance qui change d'un mois à l'autre, tableau reconstitué ou estimé


def titre_echeance(pret, ligne, ctx):
    """(titre, date de l'échéance payée) : échéance entière, prélevée en partie (provision insuffisante) ou complément."""
    etats = ctx.etats_pret(pret)
    d = echeances_pret.echeance_payee(pret, ligne, etats)
    nom = f"du prêt {pret.banque} {pret.reference}".strip()
    if d is None:
        return f"Échéance {nom}", None
    e, m = etats[d], -ligne.montant
    if e.lignes:
        return f"Complément de l'échéance du {d:%d/%m/%Y} {nom} (déjà prélevé {_e(e.preleve)} sur {_e(e.du)})", d
    if m < e.du * (1 - echeances_pret.ECART):
        return f"Échéance du {d:%d/%m/%Y} {nom} prélevée en partie : {_e(m)} sur {_e(e.du)}", d
    return f"Échéance du {d:%d/%m/%Y} {nom}", d


def _pret(ligne, ctx):
    m = -ligne.montant
    texte = ligne.texte
    evoque = bool({"PRET", "ECH", "ECHEANCE", "CREDIT", "EMPRUNT"} & set(texte.split()))
    for pret in ctx.prets:
        if numero_du_pret_dans(pret, texte):
            titre, d = titre_echeance(pret, ligne, ctx)
            return Proposition("pret", SURE, titre if d else f"Échéance du prêt {pret.banque} n° {pret.reference}", "n° de prêt dans le libellé",
                               pret=pret, bien=bien_du_pret(pret), echeance=d)
    for pret in ctx.prets:
        for d, montant in ctx.echeances_pret(pret):
            if montant == m and abs((d - ligne.date).days) <= 10:
                return Proposition("pret", SURE if evoque else VERIFIER, f"Échéance du {d:%d/%m/%Y} du prêt {pret.banque} {pret.reference}".strip(),
                                   "montant de l'échéancier du prêt", pret=pret, bien=bien_du_pret(pret))
    # complément d'une échéance prélevée en partie (provision insuffisante) : le montant qui restait à prélever
    for pret in ctx.prets:
        for e in echeances_pret.partielles(pret, ctx.etats_pret(pret)):
            if e.date <= ligne.date <= e.date + timedelta(days=echeances_pret.APRES) and abs(e.reste - m) <= DEUX:
                titre, _ = titre_echeance(pret, ligne, ctx)
                return Proposition("pret", SURE if evoque else VERIFIER, titre, f"reste à prélever sur l'échéance ({_e(e.reste)})",
                                   pret=pret, bien=bien_du_pret(pret), echeance=e.date)
    if not parle_de_pret(texte):
        return None
    # libellé d'échéance de prêt, montant un peu différent de l'échéancier (assurance) : l'échéance la plus proche
    proches = [(abs(montant - m), abs((d - ligne.date).days), d, montant, pret) for pret in ctx.prets
               for d, montant in ctx.echeances_pret(pret) if abs((d - ligne.date).days) <= 10 and abs(montant - m) <= m * ECART_PRET]
    if proches:
        _, _, d, montant, pret = min(proches, key=lambda x: x[:2])
        return Proposition("pret", VERIFIER, f"Échéance du {d:%d/%m/%Y} du prêt {pret.banque} {pret.reference}".strip(),
                           f"montant proche de l'échéancier ({_e(montant)})", pret=pret, bien=bien_du_pret(pret))
    # libellé d'échéance, montant plus bas : prélèvement partiel (provision insuffisante), si un seul prêt a une échéance
    partiels = {pret for pret in ctx.prets for d, montant in ctx.echeances_pret(pret) if abs((d - ligne.date).days) <= 10 and m < montant}
    if len(partiels) == 1:
        pret = partiels.pop()
        titre, d = titre_echeance(pret, ligne, ctx)
        if d:
            return Proposition("pret", VERIFIER, titre, "libellé d'échéance de prêt, montant plus bas que l'échéance : prélèvement partiel ?",
                               pret=pret, bien=bien_du_pret(pret), echeance=d)
    return None


def _deblocage(ligne, ctx):
    """Argent reçu de la banque qui prête : capital débloqué (en une ou plusieurs fois). Ni recette ni charge."""
    texte, mots, m = ligne.texte, set(ligne.texte.split()), ligne.montant
    evoque = bool({"DEBLOCAGE", "DEBLOCAGES", "DEBLOC", "DECAISSEMENT", "DECAISS"} & mots) or "MISE A DISPO" in texte
    parle = evoque or parle_de_pret(texte)
    dans_la_periode = [p for p in ctx.prets if p.date_premiere_echeance - timedelta(days=550) <= ligne.date <= p.date_premiere_echeance + timedelta(days=45)]
    pret, pourquoi = None, ""
    for p in ctx.prets:
        if numero_du_pret_dans(p, texte) and (parle or p in dans_la_periode):
            pret, pourquoi = p, "n° de prêt dans le libellé"
            break
    if pret is None:
        pareils = [p for p in dans_la_periode if m in (p.montant, ctx.reste_a_debloquer(p))]
        if len(pareils) == 1:
            pret, pourquoi = pareils[0], "montant du capital emprunté (ou de ce qui reste à débloquer)"
        elif parle and len(dans_la_periode) == 1:
            pret, pourquoi = dans_la_periode[0], "libellé de déblocage, seul prêt qui démarre à cette date"
    if pret is None:
        return None
    reste = ctx.reste_a_debloquer(pret)
    frais = Decimal(0)
    ecart = reste - m
    if reste == pret.montant and Decimal(0) < ecart <= min(pret.montant * Decimal("0.02"), Decimal(3000)):
        frais = ecart  # versement unique un peu plus bas que le capital : frais de dossier ou de garantie gardés par la banque
        pourquoi += f" ; écart de {_e(ecart)} avec le capital : frais retenus par la banque (à corriger dans « Changer » sinon)"
    sure = evoque and pourquoi.startswith("n° de prêt") and m + frais <= reste
    return Proposition("deblocage", SURE if sure else VERIFIER, f"Déblocage du prêt {pret.banque} {pret.reference}".strip(), pourquoi,
                       pret=pret, bien=bien_du_pret(pret), frais=frais)


MOTS_REJET = {"REJET", "REJETE", "REJ", "IMPAYE", "RETOUR", "ANNULATION", "RETOURNE"}


def _rejet_facture(ligne, ctx):
    """Argent revenu sur le compte après un paiement de facture rejeté (prélèvement impayé, virement retourné) : le paiement
    est annulé, la facture redevient à payer."""
    mots = set(ligne.texte.split())
    if not mots & MOTS_REJET:
        return None
    candidates = [(l, p) for l, p in ctx.factures_payees() if -l.montant == ligne.montant and ligne.date - timedelta(days=120) <= l.date <= ligne.date]
    if not candidates:
        return None
    nommees = [(l, p) for l, p in candidates if {w for w in _mots(p.fournisseur) if len(w) >= 3 and w not in MOTS_VIDES} & mots]
    l, p = (nommees or candidates)[0]
    return proposition_rejet(l, p, "libellé de rejet, même montant qu'un paiement de facture" + (" et fournisseur" if nommees else ""))


def proposition_rejet(paiement, piece, pourquoi=""):
    return Proposition("rejet", VERIFIER, f"Rejet du paiement du {paiement.date:%d/%m/%Y} : facture {piece.fournisseur or piece.libelle} "
                       f"{_e(-paiement.montant)} – {piece.bien}", pourquoi or "le paiement est annulé, la facture redevient à payer", piece=piece)


def parle_de_pret(texte):
    """« ECH PRET », « ECHEANCE EMPRUNT » : pas « CREDIT » seul (CREDIT AGRICOLE, CREDIT MUTUEL)."""
    return bool({"PRET", "PRETS", "EMPRUNT"} & set(texte.split()))


def _pret_introuvable(ligne, ctx):
    """Libellé d'échéance de prêt sans prêt reconnu : dire pourquoi, plutôt que « Rien trouvé »."""
    if ligne.montant >= 0 or not parle_de_pret(ligne.texte):
        return None
    if not hasattr(ctx, "_prets_du_titulaire"):
        p = ctx.compte.proprietaire
        ctx._prets_du_titulaire = list(Pret.objects.filter(Q(proprietaire=p) | Q(bien__proprietaire=p)).distinct().select_related("bien"))
    vus = {x.pk for x in ctx.prets}
    for pret in ctx._prets_du_titulaire:
        if pret.pk not in vus and numero_du_pret_dans(pret, ligne.texte):
            return Proposition(titre=f"Prêt {pret.banque} n° {pret.reference} : bien hors de ce compte",
                               pourquoi=f"le prêt finance « {pret.bien} », qui n'est pas dans les biens gérés sur ce compte : "
                                        "ajoutez-le au compte, ou choisissez le prêt à la main")
    if not ctx.prets:
        return Proposition(titre="Échéance de prêt : aucun prêt enregistré",
                           pourquoi="créez le prêt (menu Prêts) avec son n° tel qu'il figure dans le libellé, il sera reconnu")
    return Proposition(titre="Échéance de prêt non reconnue",
                       pourquoi="ni le n° du libellé ni le montant ne correspondent à un prêt : indiquez le n° de prêt sur sa fiche "
                                "(ex. « " + " ".join(re.findall(r"\d{2,}", ligne.texte)[-3:]) + " »), ou vérifiez son échéancier")


_NOTE_SOEUR = re.compile(r"Même facture que la pièce n° (\d+) \(PDF")


def _mere_par_note(piece):
    """Pièce Ménage ou Consommables d'une facture de conciergerie enregistrée avant le lien piece_mere : n° de sa pièce
    principale (celle qui porte le PDF), lu dans sa note."""
    m = _NOTE_SOEUR.search(piece.notes or "")
    return int(m[1]) if m else None


def lignes_de_la_facture(piece):
    """Toutes les pièces d'une même facture : la pièce, ses parts (Scinder) et, pour une facture de conciergerie
    enregistrée avant le lien piece_mere, les pièces qui la citent dans leur note."""
    mere = piece.piece_mere or piece
    return [mere] + list(mere.parts.all()) + list(PieceComptable.objects.filter(
        bien_id=mere.bien_id, piece_mere=None, notes__contains=f"Même facture que la pièce n° {mere.pk} (PDF"))


def total_de_la_facture(piece):
    return sum((p.montant or Decimal(0) for p in lignes_de_la_facture(piece)), Decimal(0))


def _facture(ligne, ctx):
    m = -ligne.montant
    mots = set(ligne.texte.split())
    candidates = [p for p in ctx.pieces if getattr(p, "total", p.montant) == m and (p.date is None or ligne.date - timedelta(days=150) <= p.date <= ligne.date + timedelta(days=15))
                  and (p.date_paiement is None or p.date_paiement == ligne.date or p.date_paiement == p.date)]
    if not candidates:
        return None
    nommees = [p for p in candidates if {w for w in _mots(p.fournisseur) if len(w) >= 3 and w not in MOTS_VIDES} & mots]
    p = (nommees or candidates)[0]
    return Proposition("facture", SURE if len(nommees) == 1 else VERIFIER,
                       f"Facture {p.fournisseur or p.libelle} {_e(getattr(p, 'total', p.montant))}" + (f" du {p.date:%d/%m/%Y}" if p.date else "") + f" – {p.bien}",
                       "fournisseur + montant" if nommees else "même montant, fournisseur absent du libellé", piece=p)


def _frais(ligne, ctx):
    if not any(f in ligne.texte for f in FRAIS):
        return None
    bien = ctx.biens[0] if len(ctx.biens) == 1 else None
    return Proposition("depense", VERIFIER if bien else AUCUNE, "Frais bancaires : créer une dépense" + (f" – {bien}" if bien else " (choisir le bien)"),
                       "mot-clé de frais bancaires", bien=bien, fournisseur=ctx.compte.banque or "Banque",
                       rubrique="6" if bien and famille_depense(bien) == "foncier" else "frais_bancaires")


# --- application -----------------------------------------------------------------------------------------------------
def _courantes_d_abord(choix, courantes):
    """Les dépenses les plus fréquentes en tête, avec un libellé parlant ; les autres ensuite, dans l'ordre habituel."""
    return [(c, courantes[c]) for c in courantes] + [(c, l) for c, l in choix if c not in courantes]


LIBELLE_ASSURANCE_FONCIER = "3 · Remboursement assurance, AirCover (recette)"
# catégories qui sont des entrées d'argent (produits, recettes) : seulement pour « le remboursement d'un avoir »
CATEGORIES_RECETTES = PieceComptable.PRODUITS | PieceComptable.RECETTES


def est_recette(bien, rubrique):
    """Vrai si la catégorie choisie pour ce bien est un produit (LMNP, société) ou une recette (ligne 3 de la 2072 / 2044)."""
    f = famille_depense(bien)
    return (f == "rubrique" and rubrique in PieceComptable.PRODUITS) or (f == "foncier" and rubrique in PieceComptable.RECETTES)


# libellés parlants des lignes les plus courantes en location nue (le n° de ligne est mis devant par _lignes_foncier)
LIBELLES_FONCIER = {
    "6": "Expertise comptable, syndic, honoraires juridiques, DPE / diagnostics, frais bancaires, frais de gestion",
    "8": "Assurance PNO", "9": "Travaux, réparations, entretien", "12": "Taxe foncière", "13": "Charges de copropriété",
}


def _lignes_foncier():
    """Lignes de la 2044 / 2072 toutes présentées « n° · libellé », dans l'ordre des numéros de ligne (non déductible à la fin)."""
    choix = []
    for code, libelle in PieceComptable.Ligne.choices:
        if code == "3":
            choix.append((code, LIBELLE_ASSURANCE_FONCIER))
        elif code in PieceComptable.RECETTES:
            continue
        elif code in LIBELLES_FONCIER:
            choix.append((code, f"{libelle.split(' · ')[0]} · {LIBELLES_FONCIER[code]}"))
        else:
            choix.append((code, libelle))
    return choix


FAMILLES_DEPENSE = {
    "foncier": ("Location nue : ligne de la 2044 / 2072", _lignes_foncier(), "6"),
    "rubrique": ("LMNP, société : rubrique comptable", _courantes_d_abord(
        list(PieceComptable.LIBELLES_RUBRIQUES.items()),
        {"copro": "Charges de copropriété", "pno": "Assurance PNO", "comptable": "Expertise comptable",
         "gestion_loc": "Honoraires de gestion locative (agence, administrateur de biens)",
         "honoraires_jur": "Honoraires juridiques (avocat, commissaire de justice, conseil)",
         "diagnostics": "DPE / diagnostics (performance énergétique, électricité, gaz, amiante…)",
         "taxe_fonciere": "Taxe foncière", "commission": "Conciergerie, commissions (Airbnb, Booking)",
         "menage": "Ménage, blanchisserie", "consommables": "Consommables (linge, produits d'accueil)",
         "petit_materiel": "Petit matériel (outillage, petit équipement < 500 € HT)",
         "electricite": "Électricité", "eau": "Eau", "fibre": "Abonnement internet (fibre)",
         "impots_taxes": "CFE (cotisation foncière des entreprises)", "frais_bancaires": "Frais bancaires",
         "entretien": "Réparation, entretien (plombier, électricien…)", "interets_debit": "Intérêts débiteurs, agios",
         "produits_fin": "Produits financiers (intérêts reçus)",
         "indemnite_assur": "Remboursement assurance (AirCover, indemnité après dégâts)"}), "autre"),
    "maison": ("Ma maison", list(PieceComptable.LIBELLES_MAISON.items()), "autre"),
}


def famille_depense(bien):
    """Liste de catégories qui vaut pour ce bien (mêmes listes que la saisie des factures)."""
    if bien.comptabilite in ("lmnp", "societe"):
        return "rubrique"
    return "maison" if bien.est_maison else "foncier"


def categories_depense(biens):
    """[(famille, titre, [(code, libellé)])] pour les familles présentes parmi ces biens."""
    presentes = {famille_depense(b) for b in biens}
    return [(f, t, choix) for f, (t, choix, _) in FAMILLES_DEPENSE.items() if f in presentes]


def categories_regle(biens):
    """Choix groupés de la catégorie d'une règle « Dépense de ce bien » : les mêmes listes que le relevé, pour les familles
    de comptabilité de ces biens (toutes si aucun bien)."""
    familles = categories_depense(biens) if biens else [(f, t, c) for f, (t, c, _) in FAMILLES_DEPENSE.items()]
    return [("", "– d'après la facture jointe (sinon « Autre ») –")] + [(titre, list(choix)) for _, titre, choix in familles]


def libelle_categorie(bien, code):
    """Libellé d'une catégorie (rubrique ou ligne 2044 / 2072) tel qu'affiché dans le relevé ; « » si inconnue."""
    familles = [famille_depense(bien)] if bien else list(FAMILLES_DEPENSE)
    for f in familles:
        libelle = dict(FAMILLES_DEPENSE[f][1]).get(code)
        if libelle:
            return libelle
    return code


def erreur_categorie_regle(bien, code):
    """Message si la catégorie ne vaut pas pour ce bien (ligne 2072 sur un bien en LMNP, rubrique sur une location nue…)."""
    if not bien or not code:
        return ""
    f = famille_depense(bien)
    if code in dict(FAMILLES_DEPENSE[f][1]) or (f == "foncier" and code == "frais_bancaires"):
        return ""
    return f"{bien} : choisissez dans « {FAMILLES_DEPENSE[f][0]} »."


RUBRIQUES_ASSURANCE_PRET = {"assurance_pret", "17"}


def recoder_depenses_regle(regle):
    """La catégorie d'une règle « Dépense de ce bien » a changé : les dépenses déjà créées depuis le relevé par cette règle
    (lignes du compte dont le libellé contient le motif, même bien) prennent la nouvelle catégorie. Les factures d'une année
    déclarée ou clôturée et les factures scindées ne bougent pas. Renvoie (nb recodées, nb laissées)."""
    if regle.action != RegleRapprochement.Action.DEPENSE or not regle.bien_id or not regle.rubrique:
        return 0, 0
    code = rubrique_depense(regle.bien, regle.rubrique)
    faites = laissees = 0
    lignes = (LigneReleve.objects.filter(compte=regle.compte, nature=LigneReleve.Nature.DEPENSE, piece__bien=regle.bien)
              .select_related("piece__bien"))
    for ligne in lignes:
        piece = ligne.piece
        if not regle.correspond(ligne) or all(getattr(piece, k) == v for k, v in code.items()):
            continue
        if piece.parts.exists() or piece.est_verrouillee():
            laissees += 1
            continue
        for k, v in code.items():
            setattr(piece, k, v)
        piece.save(update_fields=list(code))
        faites += 1
    return faites, laissees


def rubrique_depense(bien, rubrique=""):
    """Codification d'une dépense créée depuis le relevé : rubrique (LMNP, société) ou ligne 2072/2044."""
    if bien.comptabilite in ("lmnp", "societe"):
        return {"rubrique": rubrique if rubrique in PieceComptable.LIBELLES_RUBRIQUES else "autre"}
    if bien.est_maison:
        return {"rubrique": rubrique if rubrique in PieceComptable.LIBELLES_MAISON else "autre"}
    lignes = dict(PieceComptable.Ligne.choices)
    if rubrique == "frais_bancaires":  # revenus fonciers : frais de gestion (ligne 6 de la 2072, 221 de la 2044)
        rubrique = "6"
    return {"ligne": rubrique if rubrique in lignes else "6"}


NATURES_CHOIX = [("loyer", "un loyer"), ("vente", "le virement du notaire"), ("facture", "une facture déjà saisie"),
                 ("pret", "une échéance de prêt"), ("deblocage", "le déblocage d'un prêt"),
                 ("rejet", "le rejet du paiement d'une facture"), ("depense", "une dépense à créer"), ("avoir", "le remboursement d'un avoir"), ("depot", "un dépôt de garantie"),
                 ("tresorerie", "un mouvement de trésorerie"), ("virement", "un virement depuis ou vers un autre compte de trésorerie"),
                 ("agence", "un acompte de l'agence"),
                 ("lcd", "un versement Airbnb / Booking"), ("conciergerie", "un reversement de la conciergerie"),
                 ("acompte_immo", "un acompte sur immobilisation"), ("tva", "un paiement ou un remboursement de TVA"),
                 ("ignore", "à ignorer")]


def assurance_deja_dans_pret(bien, annee):
    """Premier prêt de ce bien dont l'échéancier (assurance mensuelle, % du capital ou tableau de la banque) compte déjà
    une assurance cette année-là : une dépense « assurance de prêt » en plus ferait doublon. None sinon."""
    for pret in bien.prets.all():
        if any(e["assurance"] for e in pret.echeancier() if e["date"].year == annee):
            return pret
    return None


def alerte_assurance_pret(pret, jour):
    """Avertissement de doublon qui dit d'où vient l'assurance déjà comptée par le prêt et quoi faire."""
    echeances = [e for e in pret.echeancier() if e["date"].year == jour.year and e["assurance"]]
    proche = min(echeances, key=lambda e: abs((e["date"] - jour).days))
    montant = f"{_e(proche['assurance'])} le {proche['date']:%d/%m/%Y}"
    debut = f"le prêt {pret} compte déjà une assurance dans son échéancier ({montant}) : cette dépense la compterait deux fois. "
    if pret.lignes.exists():
        return debut + ("Elle vient du tableau de la banque importé (colonne assurance), pas du champ « assurance mensuelle ». "
                        "Si c'est la même assurance que cette ligne, passez la règle en « Ignorer » ; sinon, retirez le "
                        "tableau de la banque sur la fiche du prêt.")
    if pret.taux_assurance:
        taux = f"{pret.taux_assurance:.3f}".rstrip("0").rstrip(".").replace(".", ",")
        return debut + (f"Elle vient du champ « assurance en % du capital restant dû » ({taux} %), "
                        "pas de « assurance mensuelle ». Si l'assurance est prélevée à part, videz ce % sur la fiche du prêt.")
    return debut + "Si l'assurance est prélevée à part, mettez « assurance mensuelle » à 0 sur le prêt ; sinon, ignorez cette ligne."


def controles(ligne, p, ctx):
    """Contrôles de cohérence avant d'enregistrer un choix : ce qui mérite un second regard (n'empêche pas l'enregistrement)."""
    alertes, m = [], abs(ligne.montant)
    if p.nature == "facture" and p.piece and p.piece.montant is not None:
        total = total_de_la_facture(p.piece)
        if total != m:
            alertes.append(f"la facture fait {_e(total)} mais la ligne {_e(m)} (paiement partiel, ou une autre facture ?).")
        if p.piece.date and abs((ligne.date - p.piece.date).days) > 120:
            alertes.append(f"la facture date du {p.piece.date:%d/%m/%Y}, plus de 4 mois avant ou après le paiement.")
        if p.piece.date_paiement and p.piece.date_paiement != ligne.date:
            alertes.append(f"la facture était notée payée le {p.piece.date_paiement:%d/%m/%Y} : la date du relevé la remplace.")
    if p.nature == "conciergerie" and p.repartition:
        ecart = ecart_conciergerie(ligne, p.repartition)
        if abs(ecart) > ARRONDI:
            r = p.repartition
            alertes.append(f"brut {_e(r.get('brut'))} − commission {_e(r.get('commission'))} − ménage {_e(r.get('menage'))} − autres "
                           f"{_e(r.get('autres'))} = {_e(ligne.montant + ecart)}, le virement fait {_e(ligne.montant)} (écart {_e(ecart)}).")
    if p.nature == "depense" and p.bien and ligne.montant < 0:
        deja = depense_deja_saisie(p.bien, m, ligne.date)
        if deja:
            alertes.append(f"une facture de {_e(m)} du {deja.date:%d/%m/%Y} ({origine_piece(deja)}, {deja.fournisseur or deja.libelle}) "
                           "existe déjà pour ce bien : la ligne lui est reliée au lieu de créer une dépense en double.")
    if p.nature == "depense" and p.bien and list(rubrique_depense(p.bien, p.rubrique).values())[0] in RUBRIQUES_ASSURANCE_PRET:
        doublon = assurance_deja_dans_pret(p.bien, ligne.date.year)
        if doublon:
            alertes.append(alerte_assurance_pret(doublon, ligne.date))
    if p.nature == "avoir" and p.piece and p.piece.montant is not None and m > p.piece.montant:
        alertes.append(f"l'avoir ({_e(m)}) dépasse la facture d'origine ({_e(p.piece.montant)}).")
    if p.nature == "pret" and p.pret:
        etats = ctx.etats_pret(p.pret)
        d = p.echeance or echeances_pret.echeance_payee(p.pret, ligne, etats)
        e = etats.get(d) if d else None
        if e is None:
            alertes.append(f"aucune échéance du prêt {p.pret} à moins de 20 jours du {ligne.date:%d/%m/%Y}.")
        else:
            reste = e.du - e.preleve  # avant cette ligne
            if reste - m > e.du * echeances_pret.ECART:
                alertes.append(f"prélèvement partiel de l'échéance du {d:%d/%m/%Y} ({_e(e.du)}) : il restera {_e(reste - m)} à prélever. "
                               "Le complément se rattachera à la même échéance ; d'ici là elle reste signalée dans Contrôles.")
            elif e.lignes:
                if m - reste > e.du * echeances_pret.ECART:
                    alertes.append(f"l'échéance du {d:%d/%m/%Y} n'avait plus que {_e(reste)} à prélever, la ligne fait {_e(m)}.")
            elif m != e.du:
                alertes.append(f"l'échéance du {d:%d/%m/%Y} est de {_e(e.du)} (assurance comprise), la ligne de {_e(m)}.")
    if p.nature == "deblocage" and p.pret:
        reste = ctx.reste_a_debloquer(p.pret)
        verse = ligne.montant + p.frais
        if verse > reste + DEUX:
            alertes.append(f"le prêt {p.pret} n'avait plus que {_e(reste)} à débloquer (capital {_e(p.pret.montant)}), "
                           f"ce versement fait {_e(verse)}{' frais retenus compris' if p.frais else ''}.")
        elif reste - verse > DEUX:
            alertes.append(f"il restera {_e(reste - verse)} du prêt à débloquer : déblocage en plusieurs fois (travaux, VEFA) ? "
                           "Si la banque a gardé des frais sur ce versement, indiquez-les dans « Frais retenus » (Changer).")
        if p.frais and not p.bien:
            alertes.append("frais retenus : le prêt n'a pas de bien, la dépense ne peut pas être créée (choisissez le bien du prêt).")
    if p.nature == "rejet" and p.piece:
        total = total_de_la_facture(p.piece)
        if total != m:
            alertes.append(f"la facture fait {_e(total)}, le rejet {_e(m)} : seul un rejet du paiement entier remet la facture à payer.")
    if p.nature in ("depot", "loyer") and p.bail and ligne.montant > 0:
        hors_bail = p.bail.erreur_paiement_hors_bail(ligne.date)
        if hors_bail:
            alertes.append(hors_bail[0].lower() + hors_bail[1:])
    if p.nature == "depot" and p.bail:
        dg = p.bail.depot_garantie or Decimal(0)
        if ligne.montant > 0 and dg and m != dg:
            alertes.append(f"le dépôt prévu au bail est de {_e(dg)}, la ligne de {_e(m)}.")
        if ligne.montant < 0:
            solde = sum((x.montant_signe for x in p.bail.mouvements_depot.all()), Decimal(0))
            if m + p.retenue > solde:
                alertes.append(f"vous rendez {_e(m)}{f' et retenez {_e(p.retenue)}' if p.retenue else ''} alors que le suivi "
                               f"du bail ne montre que {_e(solde)} de dépôt encaissé (enregistrez l'encaissement s'il manque).")
            elif m + p.retenue < solde:
                alertes.append(f"il restera {_e(solde - m - p.retenue)} de dépôt détenu : si vous le gardez, indiquez-le dans "
                               "« Retenue sur caution » (Changer) pour solder le dépôt.")
    if p.nature == "loyer" and p.bail and not p.bail.actif and not p.parts:
        alertes.append(f"le bail {p.bail.lot} est terminé et n'a plus de loyer à payer : le montant restera en avance.")
    if p.nature == "tresorerie" and p.associe and ctx.compte.liste_associes:
        if normaliser(p.associe) not in ctx.compte.liste_associes:
            alertes.append(f"« {p.associe} » n'est pas dans la liste des associés du compte ({', '.join(ctx.compte.noms_associes)}).")
    if p.nature == "virement" and p.compte_lie and p.compte_lie.proprietaire_id != ligne.compte.proprietaire_id:
        alertes.append(f"{p.compte_lie.nom} n'est pas au nom de {ligne.compte.proprietaire} : un virement entre deux titulaires "
                       "est plutôt un mouvement d'associé.")
    if (p.nature == "depense" and p.bien and m > amortissements.SEUIL and famille_depense(p.bien) == "rubrique"
            and p.rubrique in amortissements.RUBRIQUES_A_VERIFIER):  # meuble, équipement, travaux : pas comptable, copro…
        alertes.append(f"dépense de {_e(m)} : si c'est un équipement ou de gros travaux, elle est peut-être à amortir.")
    return alertes


# --- Doublons et saisie verrouillée -------------------------------------------------------------------------------------
DOUBLON_AVANT, DOUBLON_APRES = 25, 20  # jours autour de la ligne où une facture déjà saisie du même montant est la même dépense


def depense_deja_saisie(bien, montant, jour, pieces=None):
    """Facture du même bien et du même montant, datée autour du jour de la ligne, pas encore reliée au relevé : dépense
    récurrente (taxe foncière mensualisée, assurance…), facture importée (FEC, PDF) ou saisie à la main. Créer une
    nouvelle dépense depuis le relevé la compterait deux fois : on relie la ligne à celle-ci. La plus proche en date."""
    if bien is None or not montant:
        return None
    if pieces is None:
        reliees = LigneReleve.objects.exclude(piece=None).values("piece_id")
        pieces = list(PieceComptable.objects.filter(bien=bien, piece_mere=None, montant__isnull=False, payee_par_associe="",
                                                    date__range=(jour - timedelta(days=DOUBLON_AVANT), jour + timedelta(days=DOUBLON_APRES)))
                      .exclude(pk__in=reliees).select_related("bien"))
        for x in pieces:
            x.total = total_de_la_facture(x)
    candidates = [x for x in pieces if x.bien_id == bien.pk and getattr(x, "total", x.montant) == montant and x.date
                  and jour - timedelta(days=DOUBLON_AVANT) <= x.date <= jour + timedelta(days=DOUBLON_APRES)
                  and (x.date_paiement is None or x.date_paiement in (jour, x.date))]
    return min(candidates, key=lambda x: (abs((x.date - jour).days), x.pk)) if candidates else None


def origine_piece(piece):
    if piece.recurrence_id:
        return "dépense récurrente"
    if piece.import_fec_id:
        return "reprise FEC"
    return "déjà saisie"


def _bien(x):
    return getattr(x, "bien", None) if x is not None else None


def _biens_touches(p):
    """Biens dont la comptabilité change si la proposition est enregistrée."""
    n, biens = p.nature, []
    if n == "loyer" and p.bail and (p.rejet or not p.versement):  # relier un paiement déjà saisi ne change rien
        biens.append(p.bail.lot.bien)
    elif n in ("depense", "acompte_immo", "avoir", "vente"):
        biens.append(p.bien)
    elif n in ("facture", "rejet") and p.piece:  # sa date de paiement devient celle du relevé (ou s'efface : rejet)
        biens += [x.bien for x in lignes_de_la_facture(p.piece)]
    elif n == "deblocage" and p.frais:  # frais retenus par la banque : une dépense
        biens.append(p.bien)
    elif n == "depot" and p.bail and p.retenue:
        biens.append(p.bail.lot.bien)
    elif n == "lcd":
        biens += [r.lot.bien for r in p.reservations]
        if p.nouvelle_reservation.get("lot"):
            biens.append(p.nouvelle_reservation["lot"].bien)
    elif n == "conciergerie" and p.lot:
        biens.append(p.lot.bien)
    return [b for b in biens if b is not None and not getattr(b, "est_maison", False)]


PIECES = ("depense", "acompte_immo", "avoir", "facture", "conciergerie")


def _verrou(biens, annee, pieces=False):
    from .models import AnneeCloturee, DeclarationFaite

    if not biens:
        return None
    declares = DeclarationFaite.verrous().get(annee, {})
    for b in sorted(set(biens), key=lambda b: b.nom):
        d = declares.get(b.pk)
        if d:
            return f"{d.motif}{'' if b.nom in d.motif else f' ({b.nom})'}. Pour la saisir, {d.comment_debloquer}"
    if pieces and annee in AnneeCloturee.annees():
        return f"L'année {annee} est clôturée. Pour la saisir, déverrouillez d'abord l'année {annee} dans la liste des factures"
    return None


def verrou_saisie(ligne, p):
    """Pourquoi la proposition ne peut pas être enregistrée : la saisie de son année est verrouillée pour un bien concerné
    (déclaration effectuée, « Bloquer la saisie » sur la 2072, exercice clôturé) ou l'année est clôturée. None sinon."""
    if p.nature == "facture" and p.piece and all(x.date_paiement == ligne.date for x in lignes_de_la_facture(p.piece)):
        return None  # facture déjà notée payée ce jour-là : la relier ne change pas sa comptabilité
    motif = _verrou(_biens_touches(p), ligne.date.year, p.nature in PIECES or (p.nature == "deblocage" and bool(p.frais)))
    if motif is None and p.nature in ("facture", "rejet") and p.piece:
        x = next((x for x in lignes_de_la_facture(p.piece) if x.est_verrouillee()), None)
        if x:
            motif = f"{x.motif_verrou()} (facture {x}). {x.comment_deverrouiller()}"
    return motif


def verrou_ligne(ligne):
    """Pourquoi une ligne déjà rapprochée ne peut pas être défaite : ce qu'elle a enregistré est dans une saisie verrouillée."""
    if ligne.piece_id and ligne.statut == LigneReleve.Statut.RAPPROCHEE:
        x = next((x for x in lignes_de_la_facture(ligne.piece) if x.est_verrouillee()), None)
        if x:
            return f"{x.motif_verrou()} (facture {x}). {x.comment_deverrouiller()}"
    biens = []
    if ligne.versement_id and (ligne.cree or ligne.versement.annule):
        biens.append(ligne.versement.bail.lot.bien)
    if ligne.bien_id and ligne.nature == "vente":
        biens.append(ligne.bien)
    if ligne.nature in ("lcd", "conciergerie"):
        biens += [r.lot.bien for r in ReservationLCD.objects.filter(ligne_releve=ligne).select_related("lot__bien")]
    if ligne.mouvement_depot_id and ligne.mouvement_depot.retenues.exists():
        biens.append(ligne.mouvement_depot.bail.lot.bien)
    return _verrou([b for b in biens if not b.est_maison], ligne.date.year)


@transaction.atomic
def appliquer(ligne, p):
    """Enregistre la proposition validée. Les dates viennent du relevé : c'est la date du paiement, donc la date fiscale
    en trésorerie (2044, 2072) ; en engagement (IS, BIC), elle solde le loyer ou la facture déjà comptés."""
    if p.nature == "virement":
        return _appliquer_virement(ligne, p)
    from . import soldes

    doublon = None
    if p.nature == "depense" and ligne.montant < 0:
        # même dépense déjà saisie (récurrente, importée) : la ligne la paie, sans en créer une deuxième
        doublon = depense_deja_saisie(p.bien, -ligne.montant, ligne.date)
        if doublon:
            p = replace(p, nature="facture", piece=doublon)
    motif = verrou_saisie(ligne, p)
    if motif:
        raise soldes.SaisieVerrouillee(motif)
    ligne.nature = p.nature
    ligne.statut = LigneReleve.Statut.RAPPROCHEE
    if p.nature == "loyer":
        if p.rejet and p.versement:
            p.versement.annuler(f"Rejet bancaire du {ligne.date:%d/%m/%Y}")
            ligne.versement, ligne.cree = p.versement, False
        elif p.versement:
            ligne.versement, ligne.cree = p.versement, False
        else:
            v = Versement.objects.create(bail=p.bail, date=ligne.date, montant=ligne.montant, mode=p.mode, part_depot=p.part_depot,
                                         notes=f"Relevé : {ligne.libelle}"[:255])
            v.enregistrer_depot()
            parts = []
            for e, x in p.parts:
                if e.pk is None:  # loyer d'un mois jamais créé : créé à la validation (ou déjà créé par l'autre virement du loyer)
                    deja = Echeance.objects.filter(bail=e.bail, periode=e.periode, nature=e.nature).first()
                    if deja:
                        e = deja
                    else:
                        e.save()
                parts.append((e, x))
            v.repartir(parts)
            if p.remplace is not None:
                remplacer_doublon(v, p.remplace)
            ligne.versement, ligne.cree = v, True
    elif p.nature == "facture":
        if p.piece.fichier and not p.piece.piece_mere_id and not p.piece.parts.exists():
            # facture de conciergerie importée avant que son modèle soit reconnu (ex. fournisseur « MMA » lu dans le pied
            # de page, tout en Ménage) : relue et répartie avant d'être rapprochée
            from . import conciergerie
            p.piece = conciergerie.relire(p.piece) or p.piece
        ligne.piece, ligne.cree = p.piece, False
        ligne.date_paiement_avant = p.piece.date_paiement
        for x in lignes_de_la_facture(p.piece):  # facture répartie : toutes ses lignes sont payées par ce virement
            x.date_paiement = ligne.date
            x.save(update_fields=["date_paiement"])
    elif p.nature == "depense":
        piece = PieceComptable.objects.create(bien=p.bien, date=ligne.date, date_paiement=ligne.date,
                                              fournisseur=(p.fournisseur or ligne.libelle)[:150], libelle=ligne.libelle[:200],
                                              montant=-ligne.montant, notes="Créée depuis le relevé de banque",
                                              **rubrique_depense(p.bien, p.rubrique))
        ligne.piece, ligne.cree = piece, True
    elif p.nature == "acompte_immo":
        # acompte sur travaux ou achat à immobiliser (compte 238) : ni charge ni amorti, il attend la facture définitive
        chantier = (p.chantier or p.fournisseur or ligne.libelle)[:120]
        piece = PieceComptable.objects.create(bien=p.bien, date=ligne.date, date_paiement=ligne.date, rubrique="acompte_immo",
                                              fournisseur=(p.fournisseur or ligne.libelle)[:150],
                                              libelle=f"Acompte : {chantier}"[:200], montant=-ligne.montant, chantier=chantier,
                                              devis_total=p.devis_total, notes="Acompte sur immobilisation créé depuis le relevé de banque")
        ligne.piece, ligne.cree = piece, True
        ligne.note = f"Immo en cours : {chantier}"[:255]
    elif p.nature == "avoir":
        # remboursement d'un fournisseur : dépense négative dans la catégorie, déduite des charges (jamais un revenu)
        origine = f" (avoir sur la facture {p.piece})" if p.piece else ""
        produit = bool(p.bien) and est_recette(p.bien, p.rubrique)
        titre = ("Intérêts reçus" if p.rubrique == "produits_fin" else "Remboursement d'assurance" if produit else "Avoir")
        piece = PieceComptable.objects.create(bien=p.bien, date=ligne.date, date_paiement=ligne.date,
                                              fournisseur=(p.fournisseur or ligne.libelle)[:150],
                                              libelle=f"{titre} : {ligne.libelle}"[:200],
                                              montant=ligne.montant if produit else -ligne.montant,
                                              notes=f"Remboursement reçu sur le relevé de banque{origine}",
                                              **rubrique_depense(p.bien, p.rubrique))
        ligne.piece, ligne.cree = piece, True
        ligne.note = f"Avoir sur la facture {p.piece}"[:255] if p.piece else ""
    elif p.nature == "pret":
        ligne.pret = p.pret
        if ligne.montant < 0:  # échéance du tableau payée (un prélèvement partiel et son complément ont la même)
            ligne.echeance_pret = p.echeance or echeances_pret.echeance_payee(p.pret, ligne)
            e = echeances_pret.etats(p.pret).get(ligne.echeance_pret) if ligne.echeance_pret else None
            if e is not None:
                reste = e.du - e.preleve + ligne.montant
                if reste > e.du * echeances_pret.ECART:
                    ligne.note = f"Échéance du {ligne.echeance_pret:%d/%m/%Y} prélevée en partie : reste {_e(reste)} à prélever"[:255]
                elif e.lignes:
                    ligne.note = f"Complément de l'échéance du {ligne.echeance_pret:%d/%m/%Y} : échéance soldée"[:255]
    elif p.nature == "deblocage":
        # capital emprunté versé par la banque : ni recette ni charge (banque / emprunt 164) ; les frais qu'elle garde sur
        # le versement (dossier, garantie) deviennent une dépense payée ce jour-là, défaite avec la ligne
        ligne.pret = p.pret
        if p.frais and p.bien:
            code = "17" if famille_depense(p.bien) == "foncier" else "assurance_pret"
            piece = PieceComptable.objects.create(bien=p.bien, date=ligne.date, date_paiement=ligne.date, fournisseur=(p.pret.banque or "Banque")[:150],
                                                  libelle=f"Frais retenus au déblocage du prêt {p.pret}"[:200], montant=p.frais,
                                                  notes="Frais de dossier ou de garantie gardés par la banque sur le déblocage (relevé de banque)",
                                                  **rubrique_depense(p.bien, code))
            ligne.piece, ligne.cree = piece, True
            ligne.note = f"Versé {_e(ligne.montant)} + frais retenus {_e(p.frais)} = {_e(ligne.montant + p.frais)} débloqués"[:255]
    elif p.nature == "rejet":
        # paiement de la facture revenu sur le compte : la facture redevient à payer (le prochain paiement la soldera)
        ligne.piece, ligne.cree = p.piece, False
        ligne.date_paiement_avant = p.piece.date_paiement
        for x in lignes_de_la_facture(p.piece):
            x.date_paiement = None
            x.save(update_fields=["date_paiement"])
        ligne.note = f"Paiement rejeté : facture {p.piece.fournisseur or p.piece.libelle} de nouveau à payer"[:255]
    elif p.nature == "tresorerie":
        ligne.associe = (p.associe or ", ".join(n for n, _ in p.parts_associes))[:120]
        ligne.parts_associes = [{"associe": n, "montant": str(m)} for n, m in p.parts_associes]
    elif p.nature == "agence":
        ligne.agence = p.agence
        if p.recap:
            ligne.save()
            RecapAgence.objects.filter(pk=p.recap.pk).update(ligne_solde=ligne)
    elif p.nature == "vente":
        from . import vente

        # trésorerie (2044, 2072) : les remboursements comptent l'année où le notaire les verse
        for piece in vente.pieces(p.bien):
            if not piece.est_verrouillee():
                piece.date_paiement = ligne.date
                piece.save(update_fields=["date_paiement"])
        ligne.bien = p.bien
        ligne.note = vente.texte_ventilation(p.ventilation)[:255]
    elif p.nature == "depot":
        T = MouvementDepot.Type
        type_ = T.ENCAISSEMENT if ligne.montant > 0 else T.RESTITUTION
        deja = (MouvementDepot.objects.filter(bail=p.bail, type=type_, montant=abs(ligne.montant), lignes_releve=None,
                                              date__range=(ligne.date - timedelta(days=31), ligne.date + timedelta(days=31)))
                .order_by("date").first())
        if deja:  # déjà saisi dans le suivi des dépôts : on le relie, sans doublon
            ligne.mouvement_depot, ligne.cree = deja, False
        else:
            ligne.mouvement_depot = MouvementDepot.objects.create(bail=p.bail, type=type_, date=ligne.date, montant=abs(ligne.montant),
                                                                  mode=p.mode, justification=f"Relevé : {ligne.libelle}"[:255])
            ligne.cree = True
        if type_ == T.RESTITUTION and p.retenue and not (deja and deja.retenues.exists()):
            from . import retenue_depot

            # retenue liée à la restitution : défaire la ligne du relevé la supprime aussi (avec son effet en compta)
            retenues = retenue_depot.enregistrer(p.bail, ligne.date, p.retenue, p.retenue_pour, p.retenue_motif, p.mode,
                                                 restitution=ligne.mouvement_depot)
            ligne.note = retenue_depot.texte(retenues)[:255]
    elif p.nature == "lcd":
        ligne.save()
        if p.nouvelle_reservation:  # sans CSV : la réservation est créée avec le brut et les frais saisis
            r = ReservationLCD.objects.create(ligne_releve=ligne, date_versement=ligne.date, **p.nouvelle_reservation)
            p.reservations = [r]
            ligne.cree = True
        for r in p.reservations:
            ReservationLCD.objects.filter(pk=r.pk).update(ligne_releve=ligne, date_versement=r.date_versement or ligne.date)
        ligne.note = ", ".join(str(r) for r in p.reservations)[:255]
    elif p.nature == "conciergerie":
        _appliquer_conciergerie(ligne, p)
    elif p.nature == "ignore":
        ligne.statut = LigneReleve.Statut.IGNOREE
    if doublon:
        ligne.note = f"Reliée à la facture du {doublon.date:%d/%m/%Y} ({origine_piece(doublon)}) : pas de dépense en double"[:255]
    ligne.save()
    return ligne


def ligne_en_face(ligne, compte):
    """Ligne pas encore traitée de l'autre compte : même montant de sens opposé, à 5 jours près (la plus proche)."""
    lignes = LigneReleve.objects.filter(compte=compte, statut=LigneReleve.Statut.A_TRAITER, montant=-ligne.montant, contrepartie=None,
                                        date__range=(ligne.date - timedelta(days=5), ligne.date + timedelta(days=5)))
    return min(lignes, key=lambda x: (abs((x.date - ligne.date).days), x.pk), default=None)


def _appliquer_virement(ligne, p):
    """Virement entre deux comptes de trésorerie du titulaire : les deux lignes sont reliées. Si l'autre compte n'a pas
    la ligne (compte qui ne se synchronise pas), elle y est créée : le solde de l'autre compte suit tout seul."""
    from . import soldes

    autre = p.contrepartie
    if autre is not None:
        autre = LigneReleve.objects.filter(pk=autre.pk, contrepartie=None).first()
        if autre and autre.statut != LigneReleve.Statut.A_TRAITER and autre.nature not in ("tresorerie", "virement", "ignore"):
            autre = None  # déjà rapprochée d'autre chose (loyer, facture…) : on n'y touche pas
    autre = autre or ligne_en_face(ligne, p.compte_lie)
    soldes.verifier(p.compte_lie.pk, autre.date if autre else ligne.date)
    ligne.nature, ligne.statut, ligne.compte_lie = LigneReleve.Nature.VIREMENT, LigneReleve.Statut.RAPPROCHEE, p.compte_lie
    ligne.associe, ligne.parts_associes = "", []
    releve_couvre = p.compte_lie.imports.filter(date_debut__lte=ligne.date, date_fin__gte=ligne.date).exists()
    if autre:
        if autre.statut != LigneReleve.Statut.A_TRAITER:
            derapprocher_simple(autre)  # codée « mouvement d'associé » ou ignorée par erreur de l'autre côté
        LigneReleve.objects.filter(pk=autre.pk).update(nature=LigneReleve.Nature.VIREMENT, statut=LigneReleve.Statut.RAPPROCHEE,
                                                       compte_lie=ligne.compte, contrepartie=ligne)
        ligne.contrepartie = autre
    elif releve_couvre:
        ligne.contrepartie = None  # l'autre compte a un relevé pour ce jour : sa ligne se rapprochera de son côté
    else:
        sens = "depuis" if ligne.montant < 0 else "vers"
        libelle = f"Virement {sens} {ligne.compte.nom}"
        ligne.contrepartie = LigneReleve.objects.create(
            compte=p.compte_lie, date=ligne.date, libelle=libelle[:255], montant=-ligne.montant,
            detail=f"Ligne créée en rapprochant le virement du {ligne.date:%d/%m/%Y} du compte {ligne.compte.nom} : {ligne.libelle}",
            empreinte=LigneReleve.calculer_empreinte(p.compte_lie.pk, ligne.date, -ligne.montant, f"{libelle} MIROIR {ligne.pk}"),
            statut=LigneReleve.Statut.RAPPROCHEE, nature=LigneReleve.Nature.VIREMENT, compte_lie=ligne.compte, contrepartie=ligne,
            miroir=True)
    ligne.save()
    return ligne


def _appliquer_conciergerie(ligne, p):
    """Brut : les réservations du mois sont marquées versées par ce virement (sans réservation importée, une réservation
    « directe » du mois est créée au brut). Frais : la facture du mois est marquée payée ; sans facture, une dépense
    Commission est créée, avec le ménage et les autres frais en parts."""
    import calendar

    ligne.save()
    r = p.repartition
    reservations = list(p.reservations)
    if not reservations and r.get("brut"):
        fin = p.mois.replace(day=calendar.monthrange(p.mois.year, p.mois.month)[1])
        reservations = [ReservationLCD.objects.create(lot=p.lot, plateforme=ReservationLCD.Plateforme.DIRECT, reference=f"RELEVE-{ligne.pk}",
                                                      voyageur="Reversement de la conciergerie", arrivee=p.mois, depart=fin,
                                                      montant_brut=r["brut"], date_versement=ligne.date, ligne_releve=ligne)]
    for x in reservations:
        ReservationLCD.objects.filter(pk=x.pk).update(ligne_releve=ligne, date_versement=x.date_versement or ligne.date)
    frais = (r.get("commission") or 0) + (r.get("menage") or 0) + (r.get("autres") or 0)
    if p.facture:
        ligne.piece, ligne.cree = p.facture, False
        ligne.date_paiement_avant = p.facture.date_paiement
        for x in lignes_de_la_facture(p.facture):
            x.date_paiement = ligne.date
            x.save(update_fields=["date_paiement"])
    elif frais:
        commun = {"bien": p.lot.bien, "date": ligne.date, "date_paiement": ligne.date, "mois_concerne": p.mois,
                  "fournisseur": (p.fournisseur or "Conciergerie")[:150]}
        titre = f"Conciergerie – {MOIS_FR[p.mois.month - 1]} {p.mois.year}"
        piece = PieceComptable.objects.create(**commun, rubrique="commission", montant=r.get("commission") or Decimal(0),
                                              libelle=f"{titre} (commission)", notes="Retenue sur le reversement de la conciergerie (relevé de banque)")
        for rubrique, cle, quoi in (("menage", "menage", "ménage"), ("autre", "autres", "autres frais")):
            if r.get(cle):
                PieceComptable.objects.create(**commun, piece_mere=piece, rubrique=rubrique, montant=r[cle], libelle=f"{titre} ({quoi})")
        ligne.piece, ligne.cree = piece, True
    ligne.note = (f"Brut {_e(r.get('brut'))} − commission {_e(r.get('commission'))} − ménage {_e(r.get('menage'))} "
                  f"− autres {_e(r.get('autres'))}")[:255]


@transaction.atomic
def derapprocher(ligne):
    """Remet la ligne « à traiter » et défait ce que sa validation avait créé. Virement entre comptes : la ligne en face
    est remise à traiter aussi, ou supprimée si l'appli l'avait créée. Dérapprocher la ligne créée par l'appli revient
    à dérapprocher le virement d'origine (elle n'existe pas sur un relevé). Renvoie la ligne remise à traiter.
    Lève SaisieVerrouillee si ce que la ligne a enregistré est dans une saisie verrouillée (bien déclaré ou bloqué)."""
    motif = verrou_ligne(ligne)
    if motif:
        from . import soldes

        raise soldes.SaisieVerrouillee(motif)
    if ligne.nature == LigneReleve.Nature.VIREMENT:
        from . import soldes

        autre = LigneReleve.objects.filter(pk=ligne.contrepartie_id).first()
        if autre:
            soldes.verifier(autre.compte_id, autre.date)
        if ligne.miroir and autre:
            ligne.delete()
            return derapprocher_simple(autre)
        if autre and autre.miroir:
            autre.delete()
        elif autre:
            derapprocher_simple(autre)
        return derapprocher_simple(ligne)
    return derapprocher_simple(ligne)


def derapprocher_simple(ligne):
    if ligne.versement_id:
        v = ligne.versement
        if ligne.cree:
            _retablir_doublons(v)  # il remplaçait un paiement en double : celui-ci compte de nouveau
            if v.pk:
                v.delete()  # ses parts partent avec lui : les loyers redeviennent à payer
        elif v.annule and v.motif_annulation.startswith("Rejet bancaire"):
            v.annule, v.motif_annulation = False, ""
            v.save(update_fields=["annule", "motif_annulation"])
    if ligne.nature == "vente" and ligne.bien_id:
        from . import vente

        for piece in vente.pieces(ligne.bien):
            if piece.date_paiement == ligne.date and not piece.est_verrouillee():
                piece.date_paiement = None
                piece.save(update_fields=["date_paiement"])
    if ligne.nature == "lcd":
        if ligne.cree:
            ReservationLCD.objects.filter(ligne_releve=ligne).delete()
        else:
            ReservationLCD.objects.filter(ligne_releve=ligne).update(ligne_releve=None)
    if ligne.nature == "conciergerie":  # réservation créée au brut supprimée, réservations importées remises à rapprocher
        ReservationLCD.objects.filter(ligne_releve=ligne, reference=f"RELEVE-{ligne.pk}").delete()
        ReservationLCD.objects.filter(ligne_releve=ligne).update(ligne_releve=None)
    if ligne.mouvement_depot_id and ligne.cree:
        ligne.mouvement_depot.delete()
    if ligne.piece_id:
        if ligne.cree:
            immo = ligne.piece.immo_finale  # acompte déjà repris dans une immobilisation : sa valeur est recalculée
            ligne.piece.delete()
            if immo is not None:
                from .immos_en_cours import recalculer

                recalculer(immo)
        elif ligne.nature == "rejet":  # le paiement d'origine compte de nouveau, sauf si la facture a été repayée depuis
            for x in lignes_de_la_facture(ligne.piece):
                if x.date_paiement is None:
                    x.date_paiement = ligne.date_paiement_avant
                    x.save(update_fields=["date_paiement"])
        else:
            for x in lignes_de_la_facture(ligne.piece):
                x.date_paiement = ligne.date_paiement_avant
                x.save(update_fields=["date_paiement"])
    RecapAgence.objects.filter(ligne_solde=ligne).update(ligne_solde=None)
    LigneReleve.objects.filter(pk=ligne.pk).update(statut=LigneReleve.Statut.A_TRAITER, nature="", versement=None, piece=None, pret=None,
                                                   bien=None, note="", associe="", parts_associes=[], agence=None, cree=False, date_paiement_avant=None,
                                                   mouvement_depot=None, compte_lie=None, contrepartie=None, validee_auto=None,
                                                   echeance_pret=None)
    ligne.refresh_from_db()
    return ligne


class PieceRefusee(Exception):
    pass


# frais et intérêts prélevés par la banque : le relevé est la pièce, pas de facture à demander
RUBRIQUES_SANS_FACTURE = {"frais_bancaires", "interets_debit"}


def justificatif_inutile(ligne):
    """Dépense prélevée par la banque du compte (frais, agios) : le relevé suffit comme justificatif."""
    p, banque = ligne.piece, (ligne.compte.banque or "").strip().lower()
    return p.rubrique in RUBRIQUES_SANS_FACTURE or bool(banque and (p.fournisseur or "").strip().lower() == banque)


def a_justifier(ligne):
    """Sortie d'argent (ou avoir remboursé) rapprochée d'une facture ou d'une dépense qui n'a pas encore son justificatif
    (hors frais de la banque du compte, justifiés par le relevé)."""
    return ((ligne.montant < 0 or ligne.nature == LigneReleve.Nature.AVOIR) and ligne.statut == LigneReleve.Statut.RAPPROCHEE
            and bool(ligne.piece_id) and not ligne.piece.fichier and not justificatif_inutile(ligne))


def peut_joindre(ligne):
    """📎 possible : sortie déjà reliée à une facture, sortie encore à traiter (la dépense est alors créée), ou
    remboursement d'un avoir déjà enregistré (la pièce va dans l'avoir créé)."""
    if ligne.montant >= 0:
        return ligne.nature == LigneReleve.Nature.AVOIR and ligne.statut == LigneReleve.Statut.RAPPROCHEE and bool(ligne.piece_id)
    return bool(ligne.piece_id) if ligne.statut == LigneReleve.Statut.RAPPROCHEE else ligne.statut == LigneReleve.Statut.A_TRAITER


def _texte_justificatif(fichier):
    """Texte du PDF joint ; "" pour une photo ou un PDF scanné."""
    from . import lecture_factures

    if not fichier.name.lower().endswith(".pdf"):
        return ""
    return lecture_factures.texte_pdf(fichier) or ""


def _lire_justificatif(texte, bien):
    """Fournisseur et codification lus dans le PDF (comme l'import des factures) ; {} pour une photo ou un PDF scanné."""
    from . import compta
    from .lecture_factures import analyser

    if not texte:
        return {}
    par_rubrique = bien.comptabilite in compta.PAR_RUBRIQUE
    lu = analyser(texte, par_rubrique=par_rubrique)
    lu.update(compta.code_du_fournisseur(lu.get("fournisseur"), par_rubrique))
    return lu


def _eclater_conciergerie(piece, texte, ligne):
    """Facture de conciergerie jointe à une sortie du relevé (logement en courte durée, comptabilité par rubrique) :
    - lue en entier et son total égal à la sortie : la dépense est éclatée en Commission (pièce qui porte le PDF), Ménage
      et Consommables, aux montants de la facture, dans le mois des séjours → "eclatee" ;
    - reconnue mais lue partiellement ou d'un autre montant : une seule dépense en Commission, que « Scinder » propose de
      répartir d'après les paramètres du logement → "a_repartir" ;
    - pas une facture de conciergerie (ou dépense déjà répartie) : None, rien ne change."""
    from . import compta, conciergerie

    if not texte or not piece.bien_id or piece.piece_mere_id or piece.parts.exists():
        return None
    bien = piece.bien
    if bien.comptabilite not in compta.PAR_RUBRIQUE:
        return None
    lot = conciergerie.lot_de_la_facture(bien)
    if not lot or not conciergerie.est_une_facture(texte):
        return None
    facture = conciergerie.lire(texte)
    resultat = conciergerie.controler(lot, facture)
    t, mois = resultat["totaux"], resultat["mois"]
    titre = f"Facture {facture['numero'] or ''}".strip() + (f" – séjours de {MOIS_FR[mois.month - 1]} {mois.year}" if mois else "")
    piece.mois_concerne = mois or piece.mois_concerne
    if facture["fournisseur"]:
        piece.fournisseur = facture["fournisseur"][:150]
    d = facture["date"]
    if d and ligne.date - timedelta(days=366) <= d <= ligne.date:
        piece.date = d
    lue = facture["total_ttc"] is None or abs(facture["total_ttc"] - t["ttc"]) <= Decimal("0.02")
    ecart = (piece.montant or Decimal(0)) - t["ttc"]
    if not lue or abs(ecart) > Decimal("0.02") or not t["honoraire"]:
        piece.rubrique = "commission"
        piece.libelle = titre[:200]
        piece.preremplie = True
        piece.notes = (f"Facture de conciergerie de {conciergerie._e(facture['total_ttc'] if facture['total_ttc'] is not None else t['ttc'])} "
                       f"pour une sortie de {conciergerie._e(piece.montant)} : répartissez-la (bouton « répartir »).")
        piece.save()
        return "a_repartir"
    # quelques centimes d'arrondi entre la facture et le relevé : pris sur la commission (la somme reste celle du relevé)
    piece.rubrique, piece.preremplie = "commission", False
    piece.montant = t["honoraire"] + ecart
    piece.libelle = f"{titre} (honoraires)"[:200]
    piece.notes = (f"Total de la facture : {conciergerie._e(t['ttc'])} TTC, réparti en honoraires, ménage et consommables "
                   f"(joint depuis le relevé de banque).")
    piece.save()
    for rubrique, montant, quoi in (("menage", t["menage"], "ménage"), ("consommables", t["consommables"], "consommables"),
                                    ("entretien", t.get("entretien"), "réparation / entretien"), ("autre", t.get("autre"), "autres frais")):
        if montant:
            PieceComptable.objects.create(piece_mere=piece, bien=bien, date=piece.date, date_paiement=piece.date_paiement,
                                          fournisseur=piece.fournisseur, mois_concerne=piece.mois_concerne, montant=montant,
                                          rubrique=rubrique, libelle=f"{titre} ({quoi})"[:200])
    return "eclatee"


MOIS_FR = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


@transaction.atomic
def joindre_piece(ligne, fichier, bien=None):
    """📎 Joint le justificatif à une sortie d'argent du relevé et renvoie la facture.
    - ligne déjà rapprochée d'une facture ou d'une dépense : le fichier va dans cette facture ;
    - ligne à traiter : si la proposition est une facture déjà saisie, elle est rapprochée ; sinon la dépense est créée
      (montant et date du relevé, fournisseur et codification lus dans le PDF), avec le fichier joint ;
    - facture de conciergerie d'un logement en courte durée : la dépense est éclatée en commission, ménage et consommables
      d'après la facture (piece.conciergerie = "eclatee"), ou laissée à répartir si elle est mal lue ("a_repartir").
    Le même fichier déjà enregistré comme facture non reliée : la ligne est rapprochée de cette facture."""
    if not peut_joindre(ligne):
        raise PieceRefusee("on ne joint une pièce qu'à une sortie d'argent reliée à une facture ou encore à traiter, "
                           "ou à un avoir déjà enregistré")
    empreinte = PieceComptable.calculer_empreinte(fichier)
    texte = _texte_justificatif(fichier)
    proprietaire = ligne.compte.proprietaire
    if ligne.statut == LigneReleve.Statut.RAPPROCHEE:
        piece = ligne.piece
    else:
        deja = PieceComptable.objects.filter(empreinte=empreinte, bien__proprietaire=proprietaire, lignes_releve__isnull=True).first()
        if deja:
            appliquer(ligne, Proposition("facture", VERIFIER, f"Facture {deja}", piece=deja))
            return deja
        ctx = Contexte(ligne.compte)
        p = proposer(ligne, ctx)
        if p.nature == "facture" and p.piece and p.piece.fichier:
            raise PieceRefusee(f"cette sortie correspond à la facture {p.piece}, qui a déjà son justificatif : validez-la")
        if p.nature == "facture" and p.piece:
            appliquer(ligne, p)
            piece = p.piece
        else:
            bien = bien or p.bien or (ctx.biens[0] if len(ctx.biens) == 1 else None)
            if bien is None:
                raise PieceRefusee("choisissez le bien de cette dépense")
            lu = _lire_justificatif(texte, bien)
            regle = p.regle if p.nature == "depense" else None
            appliquer(ligne, Proposition("depense", VERIFIER, "Dépense", bien=bien,
                                         fournisseur=(regle and p.fournisseur) or lu.get("fournisseur") or p.fournisseur,
                                         rubrique=(regle and p.rubrique) or lu.get("rubrique") or lu.get("ligne") or p.rubrique))
            piece = ligne.piece
            d = lu.get("date")
            if d and ligne.date - timedelta(days=366) <= d <= ligne.date:
                piece.date = d  # date de la facture (engagement) ; la date de paiement reste celle du relevé
    if piece.fichier:
        raise PieceRefusee(f"la facture {piece} a déjà son justificatif")
    piece.fichier, piece.empreinte = fichier, empreinte
    piece.save(update_fields=["fichier", "empreinte", "date"])
    piece.conciergerie = _eclater_conciergerie(piece, texte, ligne)
    return piece


def importer(compte, nom, contenu):
    """Lit le fichier et ajoute les lignes nouvelles ; renvoie (ImportReleve, contrôle des soldes ok ou non)."""
    from . import releves

    lu = releves.lire(nom, contenu, compte.chiffres_iban)
    return ajouter_lignes(compte, nom, lu)


def ajouter_lignes(compte, nom, lu):
    """Ajoute au compte les lignes d'un relevé lu (fichier importé ou synchronisation avec la banque) sans doublon.

    Une ligne déjà là a la même empreinte (date, montant, libellé, rang parmi les lignes identiques). Le libellé d'une
    ligne reçue de la banque par synchronisation (format « API ») n'est pas écrit comme celui du fichier OFX, CSV ou
    PDF de la même banque : entre une ligne synchronisée et une ligne de fichier, on compare donc la date et le montant
    (deux lignes de même date et même montant dans la synchro = il en faut deux déjà là pour les écarter)."""
    from collections import Counter

    from .models import ExerciceBancaire, ImportReleve

    ok, controle = lu.controle
    if lu.format == "API":
        ok = None
        controle = (f"Synchronisé avec la banque, solde du jour {releves_fr(lu.solde_fin)}." if lu.solde_fin is not None
                    else "Synchronisé avec la banque.")
    imp = ImportReleve.objects.create(compte=compte, fichier=nom[:255], format=lu.format, nb_lignes=len(lu.lignes),
                                      date_debut=min((l.date for l in lu.lignes), default=None),
                                      date_fin=max((l.date for l in lu.lignes), default=None),
                                      solde_debut=lu.solde_debut, solde_fin=lu.solde_fin, controle=controle[:255])
    vus, nouvelles = Counter(), 0
    verrouillees = ExerciceBancaire.annees_verrouillees(compte.pk)
    imp.ecartees = Counter()  # lignes d'une année verrouillée sur ce compte : non importées
    existantes = set(LigneReleve.objects.filter(compte=compte).values_list("empreinte", flat=True))
    # lignes créées par l'appli en rapprochant un virement sur un autre compte : la vraie ligne du relevé les remplace
    miroirs = list(LigneReleve.objects.filter(compte=compte, miroir=True))
    imp.retrouvees = 0
    dispo = Counter()  # (date, montant) des lignes de l'autre source, pas encore retrouvées
    if lu.lignes:
        autres = LigneReleve.objects.filter(compte=compte, date__gte=imp.date_debut, date__lte=imp.date_fin, miroir=False)
        autres = autres if lu.format == "API" else autres.filter(releve__format="API")
        dispo.update(autres.values_list("date", "montant"))
    for l in lu.lignes:
        cle = (l.date, l.montant, normaliser(l.libelle))
        empreinte = LigneReleve.calculer_empreinte(compte.pk, l.date, l.montant, l.libelle, vus[cle])
        vus[cle] += 1
        if lu.format == "API":
            if dispo[(l.date, l.montant)] > 0:
                dispo[(l.date, l.montant)] -= 1
                continue
            rang = vus[cle]
            while empreinte in existantes:  # même libellé qu'une ligne d'un autre jour déjà comptée : rang suivant
                empreinte = LigneReleve.calculer_empreinte(compte.pk, l.date, l.montant, l.libelle, rang)
                rang += 1
        elif empreinte in existantes:
            continue
        elif dispo[(l.date, l.montant)] > 0:
            dispo[(l.date, l.montant)] -= 1
            continue
        miroir = min((m for m in miroirs if m.montant == l.montant and abs((m.date - l.date).days) <= 5),
                     key=lambda m: abs((m.date - l.date).days), default=None)
        if miroir:
            miroirs.remove(miroir)
            LigneReleve.objects.filter(pk=miroir.pk).update(releve=imp, date=l.date, libelle=l.libelle[:255], detail=l.detail,
                                                            empreinte=empreinte, miroir=False)
            existantes.add(empreinte)
            imp.retrouvees += 1
            continue
        if l.date.year in verrouillees:
            imp.ecartees[l.date.year] += 1
            continue
        LigneReleve.objects.create(compte=compte, releve=imp, date=l.date, libelle=l.libelle[:255], detail=l.detail,
                                   montant=l.montant, empreinte=empreinte)
        existantes.add(empreinte)
        nouvelles += 1
    imp.nb_nouvelles = nouvelles
    imp.save(update_fields=["nb_nouvelles"])
    return imp, ok


def releves_fr(m):
    return f"{m:,.2f} €".replace(",", " ").replace(".", ",")


def allers_retours(lignes):
    """{ligne.pk: ligne opposée} : même montant de sens opposé sur le même compte à 60 jours près (renflouement puis retour)."""
    paires, pris = {}, set()
    tri = sorted(lignes, key=lambda l: (l.date, l.pk))
    for i, a in enumerate(tri):
        if a.pk in pris:
            continue
        for b in tri[i + 1:]:
            if b.pk not in pris and b.compte_id == a.compte_id and b.montant == -a.montant and (b.date - a.date).days <= 60:
                paires[a.pk], paires[b.pk] = b, a
                pris |= {a.pk, b.pk}
                break
    return paires


def comptes_courants(proprietaire):
    """Apports, remboursements et solde par associé (mouvements de trésorerie validés, virements internes exclus, et notes
    de frais : dépenses payées par l'associé)."""
    return [{"associe": c["associe"], "apports": c["apports"], "remboursements": c["remboursements"], "solde": c["solde"]}
            for c in detail_comptes_courants(proprietaire)]


def mouvements_comptes_courants(proprietaire):
    """Tous les mouvements en compte courant d'associé d'un titulaire, par date : lignes du relevé « mouvement de
    trésorerie » (apport +, remboursement −) et notes de frais (facture payée par l'associé : apport)."""
    from django.urls import reverse

    res = []
    for l in (LigneReleve.objects.filter(compte__proprietaire=proprietaire, nature="tresorerie")
              .exclude(associe__startswith="Virement interne").select_related("compte")):
        url = f"{reverse('releve_banque')}?compte={l.compte_id}&onglet=faites&an={l.date.year}#ligne-{l.pk}"
        if l.parts_associes:  # réparti entre plusieurs associés : une part chacun
            for i, part in enumerate(l.parts_associes):
                res.append({"type": "part", "pk": f"{l.pk}:{i}", "date": l.date, "libelle": f"{l.libelle} (part de {len(l.parts_associes)})",
                            "compte": l.compte.nom, "montant": Decimal(part["montant"]), "associe": part["associe"] or "Associé",
                            "ligne": l, "url": url})
            continue
        res.append({"type": "ligne", "pk": l.pk, "date": l.date, "libelle": l.libelle, "compte": l.compte.nom, "montant": l.montant,
                    "associe": l.associe or "Associé", "ligne": l,
                    "url": f"{reverse('releve_banque')}?compte={l.compte_id}&onglet=faites&an={l.date.year}#ligne-{l.pk}"})
    for p in (PieceComptable.objects.filter(bien__proprietaire=proprietaire, piece_mere=None, montant__isnull=False)
              .exclude(payee_par_associe="").select_related("bien")):
        jour = p.date_paiement or p.date
        if jour is None:
            continue
        total = total_de_la_facture(p)
        quoi = " – ".join(x for x in (p.fournisseur, p.libelle) if x) or "dépense"
        res.append({"type": "note", "pk": p.pk, "date": jour, "libelle": f"Note de frais : {quoi} ({p.bien.nom})",
                    "compte": "Payée par l'associé", "montant": total, "associe": p.payee_par_associe, "piece": p,
                    "url": reverse("admin:patrimoine_piececomptable_change", args=[p.pk])})
    res.sort(key=lambda m: (m["date"], m["type"] == "note", str(m["pk"])))
    return res


def _norm_nom(t):
    import unicodedata

    return " ".join(unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().upper().replace("-", " ").split())


def associe_de_la_ligne(libelle, noms):
    """Associé d'une ligne « comptes courants » du bilan d'ouverture : le nom entre parenthèses (« 455002 Compte courant
    d'associé (Clément) ») ou le nom de l'associé écrit dans le libellé, rapproché des associés du titulaire (nom complet,
    ou prénom seul s'il n'y a qu'un associé de ce prénom). Sans correspondance : le nom entre parenthèses tel quel,
    sinon le libellé."""
    lib = _norm_nom(libelle)
    entre = re.search(r"\(([^)]+)\)", libelle or "")
    cible = _norm_nom(entre.group(1)) if entre else ""
    for nom in noms:
        if cible and _norm_nom(nom) == cible:
            return nom
    if cible:
        memes = [n for n in noms if cible in _norm_nom(n).split() or _norm_nom(n) in cible.split()]
        if len(memes) == 1:
            return memes[0]
    dans = [n for n in noms if _norm_nom(n) and re.search(rf"\b{re.escape(_norm_nom(n))}\b", lib)]
    if len(dans) == 1:
        return dans[0]
    return entre.group(1).strip() if entre else (libelle or "Associé")


def ouvertures_comptes_courants(proprietaire):
    """Soldes des comptes courants par associé repris du comptable : {année d'ouverture: {associé: montant}}, d'après
    les lignes « Comptes courants d'associés » du bilan d'ouverture de la société (bilan au 31/12 de l'année d'avant).
    Vide pour un titulaire sans bilan d'ouverture (SCI à l'IR, société pas encore reprise)."""
    from .models import LigneBilanOuverture

    noms = list(proprietaire.associes.values_list("nom", flat=True))
    res = {}
    for l in LigneBilanOuverture.objects.filter(dossier=f"societe-{proprietaire.pk}", rubrique=LigneBilanOuverture.Rubrique.ASSOCIES):
        nom = associe_de_la_ligne(l.libelle, noms)
        par_nom = res.setdefault(l.annee, {})
        par_nom[nom] = par_nom.get(nom, Decimal(0)) + l.montant
    return res


def detail_comptes_courants(proprietaire, associe=None, annee=None):
    """Détail par associé : chaque apport ou remboursement (ligne du relevé validée, ou note de frais) avec le solde
    cumulé. Une année choisie : solde au 1er janvier (report), mouvements de l'année, solde au 31/12.

    Société reprise d'un comptable : le point de départ est le solde de chaque associé dans le bilan d'ouverture le plus
    récent jusqu'à l'année choisie (au 31/12 de l'année d'avant) ; les mouvements antérieurs sont déjà dans ce solde et
    ne sont plus ajoutés.

    Année close par le comptable (bilan d'ouverture de l'année suivante repris) : le solde au 31/12 est le sien, celui qui
    est repris au 1er janvier suivant. Si les mouvements de l'appli n'y mènent pas, une ligne « Ajustement sur le bilan
    du comptable » au 31/12 porte la différence, comptée en apport ou en remboursement : ouverture + apports −
    remboursements = solde, toujours."""
    from datetime import date

    ouvertures = ouvertures_comptes_courants(proprietaire)
    depart = max((a for a in ouvertures if annee is None or a <= annee), default=None)
    base = ouvertures.get(depart, {})
    cloture = ouvertures.get(annee + 1) if annee else None  # solde du comptable au 31/12 de l'année choisie
    par_associe = {nom: [] for nom in {**base, **(cloture or {})}}
    for m in mouvements_comptes_courants(proprietaire):
        if depart and m["date"].year < depart:
            continue
        par_associe.setdefault(m["associe"], []).append(m)
    resultat = []
    for nom, mouvements in sorted(par_associe.items()):
        if associe and nom != associe:
            continue
        report = base.get(nom, Decimal(0)) + sum((m["montant"] for m in mouvements if annee and m["date"].year < annee), Decimal(0))
        solde, detail = report, []
        for m in mouvements:
            if annee and m["date"].year != annee:
                continue
            solde += m["montant"]
            detail.append({**m, "apport": m["montant"] if m["montant"] > 0 else None,
                           "remboursement": -m["montant"] if m["montant"] < 0 else None, "solde": solde})
        if cloture is not None and cloture.get(nom, Decimal(0)) != solde:
            ajustement = cloture.get(nom, Decimal(0)) - solde
            solde += ajustement
            detail.append({"type": "ajustement", "pk": "", "date": date(annee, 12, 31), "compte": "Comptable", "url": "",
                           "libelle": f"Ajustement sur le bilan du comptable au 31/12/{annee} (repris au 01/01/{annee + 1})",
                           "montant": ajustement, "associe": nom, "apport": ajustement if ajustement > 0 else None,
                           "remboursement": -ajustement if ajustement < 0 else None, "solde": solde})
        if detail or report or nom in base:
            resultat.append({"associe": nom, "report": report, "mouvements": detail, "solde": solde,
                             "ouverture": depart, "date_report": (annee or depart),
                             "apports": sum((d["apport"] or 0 for d in detail), Decimal(0)),
                             "remboursements": sum((d["remboursement"] or 0 for d in detail), Decimal(0))})
    return resultat


def fin_exercice(proprietaire, annee):
    """Engagement (IS, BIC) : au 31/12, loyers de l'année pas encore reçus (créances) et factures de l'année payées après
    (dettes)."""
    from datetime import date

    fin = date(annee, 12, 31)
    creances = []
    for e in (Echeance.objects.filter(bail__lot__bien__proprietaire=proprietaire, periode__year=annee)
              .select_related("bail__lot").prefetch_related("paiements", "bail__locataires")):
        recu = sum((p.montant for p in e.paiements.all() if p.date <= fin), Decimal(0))
        reste = e.total - e.remise - recu
        if reste > 0:
            creances.append((e, reste))
    dettes = list(PieceComptable.objects.filter(bien__proprietaire=proprietaire, date__lte=fin, date__year=annee, date_paiement__gt=fin,
                                                montant__isnull=False).select_related("bien").order_by("date"))
    return {"annee": annee, "creances": creances, "total_creances": sum((r for _, r in creances), Decimal(0)),
            "dettes": dettes, "total_dettes": sum((p.montant for p in dettes), Decimal(0))}



def motif_propose(libelle):
    """Motif proposé pour « Retenir » : la plus longue suite de mots sans chiffres du libellé (dates, références, numéros
    de mandat changent d'un mois à l'autre ; la règle cherche le motif d'un seul tenant), 30 caractères au plus.
    Vide si le libellé n'a pas de mot stable."""
    from .models import normaliser

    suites, suite = [], []
    for m in normaliser(libelle).split():
        if any(ch.isdigit() for ch in m):
            suites.append(suite)
            suite = []
        else:
            suite.append(m)
    suites.append(suite)
    meilleur = ""
    for mots in suites:
        motif = ""
        for m in mots:
            if len(motif) + len(m) + 1 > 30:
                break
            motif = f"{motif} {m}".strip()
        if len(motif) > len(meilleur):
            meilleur = motif
    return meilleur if len(meilleur) >= 3 else ""


def valider_sures(compte, lignes=None, auto=False):
    """Valide les lignes à traiter que l'appli reconnaît à coup sûr (et complètes). lignes : queryset à parcourir
    (par défaut toutes les lignes à traiter du compte). Les années verrouillées et les virements vers un compte
    verrouillé sont laissés. auto=True : validation après la synchro, datée dans validee_auto. Renvoie le nombre validé."""
    from django.utils import timezone

    from . import soldes
    from .models import ExerciceBancaire

    if lignes is None:
        lignes = compte.lignes.filter(statut=LigneReleve.Statut.A_TRAITER)
    verrouillees = ExerciceBancaire.annees_verrouillees(compte.pk)
    ctx, n = Contexte(compte), 0
    for ligne in lignes.order_by("date", "pk"):
        if ligne.date.year in verrouillees:
            continue
        p = proposer(ligne, ctx)
        if p.certitude == SURE and p.validable:
            try:
                appliquer(ligne, p)
            except soldes.AnneeVerrouillee:
                continue
            if auto:
                LigneReleve.objects.filter(pk=ligne.pk).update(validee_auto=timezone.now())
            ctx = Contexte(compte)  # un loyer payé ou une facture reliée ne se propose plus
            n += 1
    return n
