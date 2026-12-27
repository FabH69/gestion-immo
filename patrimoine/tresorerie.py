"""Solde du compte à la date des dernières lignes remontées, et prévision de trésorerie.

Solde actuel d'un compte : celui que la banque donne avec le dernier relevé importé ou synchronisé (solde de fin),
complété des lignes arrivées après ; à défaut, le solde au 1/1 du contrôle du solde plus les lignes de l'année.
Il est daté du jour de la dernière ligne (ou du solde de la banque, s'il est plus récent).

Prévision : à partir de ce solde, tout ce que l'appli sait qui va passer sur le compte, jour par jour :
- encaissements : loyers attendus (loyers du mois pas encore réglés, puis loyers des mois suivants des baux en cours ;
  pas ceux des biens gérés par une agence, ni les loyers déjà en retard, par prudence) ;
- décaissements : échéances de prêt (assurance comprise), dépenses récurrentes (taxe foncière, copropriété,
  assurance…), factures pas encore payées ;
- opérations prévues saisies à la main (impôt, CFE, travaux, apport d'un associé…), dans un sens ou dans l'autre.
Le solde prévu qui passe sous zéro est signalé sur l'accueil (À faire)."""
import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Max, Q, Sum

from .memo_page import par_page
from .models import _ajouter_mois

ZERO = Decimal("0.00")
HORIZON_JOURS = 90  # prévision affichée par défaut
HORIZONS = [30, 60, 90, 180, 365]
ALERTE_JOURS = 60  # accueil : prévenu si le solde prévu passe sous zéro dans les 60 jours


@dataclass
class SoldeActuel:
    compte: object
    date: date
    solde: Decimal
    origine: str
    derniere_ligne: date | None = None

    @property
    def negatif(self):
        return self.solde < 0


@dataclass
class Prevision:
    compte: object
    depart: SoldeActuel | None
    jusqua: date
    mouvements: list = field(default_factory=list)  # [{"date", "libelle", "detail", "nature", "montant", "solde"}]
    retards: int = 0  # loyers déjà en retard, pas comptés
    retards_montant: Decimal = ZERO
    biens: list = field(default_factory=list)  # biens dont les loyers et les charges passent par ce compte
    passees: list = field(default_factory=list)  # opérations prévues retrouvées sur le relevé : [{"operation", "date", "ligne"}]

    @property
    def solde_final(self):
        return self.mouvements[-1]["solde"] if self.mouvements else (self.depart.solde if self.depart else None)

    @property
    def entrees(self):
        return sum((m["montant"] for m in self.mouvements if m["montant"] > 0), ZERO)

    @property
    def sorties(self):
        return sum((m["montant"] for m in self.mouvements if m["montant"] < 0), ZERO)

    @property
    def plus_bas(self):
        """(date, solde) le plus bas de la période, départ compris."""
        if not self.depart:
            return None
        bas = (self.depart.date, self.depart.solde)
        for m in self.mouvements:
            if m["solde"] < bas[1]:
                bas = (m["date"], m["solde"])
        return bas

    @property
    def premier_negatif(self):
        """Premier mouvement prévu après lequel le solde passe sous zéro (le solde de départ n'est pas compté)."""
        return next((m for m in self.mouvements if m["solde"] < 0), None)


def _somme(qs):
    return qs.aggregate(s=Sum("montant"))["s"] or ZERO


def solde_actuel(compte):
    """Solde du compte à la date des dernières lignes remontées (relevé importé ou synchronisé), ou None s'il est inconnu."""
    from . import soldes
    from .models import LigneReleve

    lignes = LigneReleve.objects.filter(compte=compte)
    derniere = lignes.aggregate(d=Max("date"))["d"]
    imp = (compte.imports.exclude(solde_fin=None).exclude(date_fin=None).order_by("-date_fin", "-pk").first())
    if imp:
        jour = max(imp.date_fin, derniere) if derniere else imp.date_fin
        solde = imp.solde_fin + _somme(lignes.filter(date__gt=imp.date_fin, date__lte=jour))
        quoi = "synchronisation" if imp.format == "API" else f"relevé « {imp.fichier} »"
        origine = f"solde donné par la banque le {imp.date_fin:%d/%m/%Y} ({quoi})"
        if jour > imp.date_fin:
            origine += f", plus les lignes arrivées jusqu'au {jour:%d/%m/%Y}"
        return SoldeActuel(compte, jour, solde.quantize(Decimal("0.01")), origine, derniere)
    depart = compte.date_solde_initial
    if depart and compte.solde_initial is not None and (derniere is None or derniere <= depart):
        return SoldeActuel(compte, depart, compte.solde_initial, f"solde de départ indiqué sur le compte le {depart:%d/%m/%Y}", derniere)
    if depart and compte.solde_initial is not None:
        solde = compte.solde_initial + _somme(lignes.filter(date__gt=depart, date__lte=derniere))
        return SoldeActuel(compte, derniere, solde.quantize(Decimal("0.01")),
                           f"solde de départ du {depart:%d/%m/%Y} plus les mouvements suivis depuis", derniere)
    if derniere is None:
        return None
    c = soldes.controle(compte, derniere.year)
    if c.initial is None:
        return None
    solde = c.initial + _somme(lignes.filter(date__gte=date(derniere.year, 1, 1), date__lte=derniere))
    return SoldeActuel(compte, derniere, solde.quantize(Decimal("0.01")),
                       f"solde au 1/1/{derniere.year} ({c.origine_initial}) plus les lignes du relevé", derniere)


def _fin_du_mois(d):
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def _loyers(compte, biens, du, au, prevision):
    """Loyers attendus entre du (exclu) et au (inclus) sur les biens du compte, hors biens gérés par une agence."""
    from .models import Bail, Echeance, ModePaiement

    def par_agence(bien, periode):
        return bien.agence_id and (not bien.agence_depuis or bien.agence_depuis <= _fin_du_mois(periode))

    res = []
    for e in (Echeance.objects.filter(bail__lot__bien__in=biens)
              .filter(date_exigibilite__lte=au, date_exigibilite__gte=du - timedelta(days=400))
              .select_related("bail__lot__bien").prefetch_related("paiements__versement__lignes_releve", "bail__locataires")):
        if par_agence(e.bail.lot.bien, e.periode):
            continue
        quoi = "Régularisation des charges" if e.est_regularisation else f"Loyer {e.periode:%m/%Y}"
        libelle = f"{quoi} · {e.bail.lot}"
        # déjà payé : l'argent est dans le solde s'il est arrivé au plus tard le jour du solde (ou s'il est déjà sur le
        # relevé) ; un paiement saisi daté d'après, pas encore remonté par la banque, est encore à venir sur le compte
        for p in e.paiements.all():
            v = p.versement
            date_recu = v.date if v else p.date
            if v is not None and (v.annule or v.mode == ModePaiement.AGENCE):
                continue
            sur_releve = v is not None and bool(v.lignes_releve.all())
            if date_recu > du and not sur_releve:
                res.append((max(date_recu, du + timedelta(days=1)), libelle,
                            f"{_noms(e.bail)} · paiement saisi le {date_recu:%d/%m/%Y}, pas encore sur le relevé".lstrip(" ·"),
                            "loyer", p.montant))
            elif e.date_exigibilite > du:
                res.append((e.date_exigibilite, libelle,
                            f"{_noms(e.bail)} · {_fr(p.montant)} déjà reçus le {date_recu:%d/%m/%Y} : compris dans le solde"
                            .lstrip(" ·"), "deja", ZERO))
        reste = ZERO if e.statut == Echeance.Statut.PAYE else e.reste_du  # soldé (reprise d'historique, agence…) : rien à venir
        if reste <= 0:
            continue
        if e.date_exigibilite <= du:
            prevision.retards += 1
            prevision.retards_montant += reste
            continue
        res.append((e.date_exigibilite, libelle, _noms(e.bail), "loyer", reste))
    existants = set(Echeance.objects.filter(bail__lot__bien__in=biens, nature=Echeance.Nature.LOYER, periode__gte=du.replace(day=1))
               .values_list("bail_id", "periode"))
    baux = (Bail.objects.filter(actif=True, lot__bien__in=biens).exclude(date_fin__lte=du)
            .select_related("lot__bien").prefetch_related("locataires", "revisions"))
    for bail in baux:
        periode = du.replace(day=1)
        while periode <= au:
            fin = _fin_du_mois(periode)
            if (bail.pk, periode) not in existants and bail.date_debut <= fin and not (bail.date_fin and bail.date_fin < periode) \
                    and not par_agence(bail.lot.bien, periode):
                jour = periode.replace(day=min(bail.jour_echeance or 1, fin.day))
                if du < jour <= au:
                    loyer, charges = bail.montants_du_mois(periode)
                    if loyer + charges > 0:
                        res.append((jour, f"Loyer {periode:%m/%Y} · {bail.lot}", _noms(bail), "loyer", loyer + charges))
            periode = _ajouter_mois(periode, 1)
    return res


def _fr(montant):
    return f"{montant:,.2f} €".replace(",", "\u202f").replace(".", ",")


def _noms(bail):
    return ", ".join(str(l) for l in bail.locataires.all())


def _prets(compte, biens, du, au):
    from .soldes import prets_du_compte

    from . import echeances_pret

    res = []
    for pret in prets_du_compte(compte, biens):
        for e in echeances_pret.partielles(pret):  # prélèvement partiel : la banque reprendra le reste dès que possible
            if e.date <= du:
                res.append((du + timedelta(days=1), f"Reste de l'échéance du {e.date:%d/%m/%Y} · {pret}", "prélevée en partie", "pret", -e.reste))
        for e in pret.echeancier():
            if du < e["date"] <= au:
                montant = e["mensualite"] + e["assurance"]
                if montant:
                    res.append((e["date"], f"Échéance de prêt · {pret}", "assurance comprise" if e["assurance"] else "", "pret", -montant))
            elif e["date"] > au:
                break
    return res


def _depenses(biens, du, au):
    """Dépenses récurrentes à venir et factures pas encore payées des biens du compte."""
    from .models import DepenseRecurrente, PieceComptable

    res, vues = [], set()
    for d in DepenseRecurrente.objects.filter(bien__in=biens, active=True).select_related("bien"):
        payees = set(d.pieces.filter(Q(date_paiement__isnull=False) | Q(lignes_releve__isnull=False)).values_list("date", flat=True))
        for jour in d.echeances(au):
            if jour > du and jour not in payees:
                res.append((jour, f"{d.libelle or d.fournisseur} · {d.bien}", d.fournisseur, "depense", -d.montant))
                vues.add((d.pk, jour))
    factures = (PieceComptable.objects.filter(bien__in=biens, piece_mere=None, montant__gt=0, lignes_releve__isnull=True,
                                              payee_par_associe="")  # note de frais : déjà payée par l'associé
                .filter(Q(date_paiement__gt=du, date_paiement__lte=au) | Q(date_paiement__isnull=True, date__gt=du, date__lte=au))
                .select_related("bien").distinct())
    for p in factures:
        if p.recurrence_id and (p.recurrence_id, p.date) in vues:
            continue
        jour = p.date_paiement or p.date
        res.append((jour, f"Facture {p.fournisseur or p.libelle} · {p.bien}", p.libelle if p.fournisseur else "", "facture", -p.montant))
    return res


def _premier_negatif(compte, aujourdhui, jours, depart):
    """Premier jour où le solde prévu passe sous zéro (l'accueil le demande deux fois : alertes et bloc Trésorerie)."""
    return _premier_negatif_memo(compte, aujourdhui, jours, depart.date, depart.solde, depart.origine, depart.derniere_ligne,
                                 depart=depart)


@par_page(hors_cle=("depart",))
def _premier_negatif_memo(compte, aujourdhui, jours, *cle_depart, depart):
    return prevision(compte, aujourdhui, jours, depart).premier_negatif


def prevision(compte, aujourdhui, horizon_jours=HORIZON_JOURS, depart=None):
    """Prévision du compte, du jour du solde actuel jusqu'à aujourd'hui + horizon."""
    depart = depart if depart is not None else solde_actuel(compte)
    jusqua = aujourdhui + timedelta(days=horizon_jours)
    p = Prevision(compte=compte, depart=depart, jusqua=jusqua)
    if depart is None:
        return p
    du = depart.date
    biens = list(compte.biens_geres())
    p.biens = biens
    elements = _loyers(compte, biens, du, jusqua, p) + _prets(compte, biens, du, jusqua) + _depenses(biens, du, jusqua)
    elements += _operations_prevues(compte, du, jusqua, p)
    # même jour : les entrées d'abord (un loyer et une échéance le 5 : le solde du soir est le même)
    elements.sort(key=lambda x: (x[0], x[4] < 0, x[1]))
    solde = depart.solde
    for jour, libelle, detail, nature, montant in elements:
        montant = Decimal(montant).quantize(Decimal("0.01"))
        solde += montant
        p.mouvements.append({"date": jour, "libelle": libelle, "detail": detail, "nature": nature, "montant": montant,
                             "solde": solde, "en_retard": jour < aujourdhui})
    return p


TOLERANCE_JOURS = 10  # une opération prévue est retrouvée sur le relevé jusqu'à 10 jours avant ou après sa date


def _meme_montant(ligne, attendu):
    return (ligne > 0) == (attendu > 0) and abs(ligne - attendu) <= max(Decimal("1"), abs(attendu) * Decimal("0.02"))


def _operations_prevues(compte, du, jusqua, p):
    """Passages des opérations prévues. Une ligne du relevé de même sens et de même montant (à 2 % près), à 10 jours
    près, coche le passage tout seul : il sort de la prévision (même arrivé en avance) et va dans p.passees. Un passage
    des 10 derniers jours pas encore vu reste attendu ; plus ancien et jamais vu, il est oublié comme avant."""
    ops = list(compte.operations_prevues.all())
    if not ops:
        return []
    debut = du - timedelta(days=TOLERANCE_JOURS)
    lignes = list(compte.lignes.filter(date__gte=debut - timedelta(days=TOLERANCE_JOURS), date__lte=jusqua + timedelta(days=TOLERANCE_JOURS))
                  .order_by("date", "pk"))
    utilisees, res = set(), []
    for op in ops:
        for jour in op.dates(debut, jusqua):
            ligne = min((l for l in lignes if l.pk not in utilisees and abs((l.date - jour).days) <= TOLERANCE_JOURS
                         and _meme_montant(l.montant, op.montant_signe)), key=lambda l: abs((l.date - jour).days), default=None)
            if ligne:
                utilisees.add(ligne.pk)
                p.passees.append({"operation": op, "date": jour, "ligne": ligne})
            elif jour > debut:
                res.append((jour, op.libelle, op.notes, "prevue", op.montant_signe))
    p.passees.sort(key=lambda x: x["ligne"].date, reverse=True)
    return res


def comptes_suivis():
    from .models import CompteBancaire

    return CompteBancaire.objects.filter(actif=True).select_related("proprietaire")


def alertes(aujourdhui, jours=ALERTE_JOURS):
    """Pour l'accueil : comptes à découvert (solde actuel négatif) et comptes dont le solde prévu passe sous zéro.
    [{"compte", "genre": "negatif"|"prevu", "date", "solde"}]"""
    res = []
    for compte in comptes_suivis():
        depart = solde_actuel(compte)
        if depart is None:
            continue
        if depart.negatif:
            res.append({"compte": compte, "genre": "negatif", "date": depart.date, "solde": depart.solde})
            continue
        neg = _premier_negatif(compte, aujourdhui, jours, depart)
        if neg:
            res.append({"compte": compte, "genre": "prevu", "date": neg["date"], "solde": neg["solde"]})
    return res


def pour_accueil(aujourdhui, jours=ALERTE_JOURS):
    """Accueil, bloc « Trésorerie » : par titulaire, chaque compte suivi avec son solde à date, d'où il vient (synchro,
    relevé, saisie), ses nouvelles lignes de relevé à saisir et l'alerte si le solde prévu passe sous zéro.
    {"titulaires": [{"nom", "comptes": [...], "total"}], "a_saisir": int, "premier_a_saisir": compte|None, "total"}"""
    from django.db.models import Count, Q

    comptes = (comptes_suivis().select_related("synchro")
               .annotate(a_saisir=Count("lignes", filter=Q(lignes__statut="a_traiter")))
               .order_by("proprietaire__nom", "placement", "nom"))
    titulaires, a_saisir, premier, total = {}, 0, None, ZERO
    for c in comptes:
        depart = solde_actuel(c)
        synchro = getattr(c, "synchro", None)  # pas de synchro : l'accès lève une AttributeError, getattr rend None
        ligne = {"compte": c, "solde": depart.solde if depart else None, "date": depart.date if depart else None,
                 "negatif": bool(depart and depart.negatif), "a_saisir": c.a_saisir, "prevu": None,
                 "synchro": synchro.derniere_synchro if synchro else None, "retard": False,
                 # accord avec la banque échu : reste visible sur l'accueil (le reste de l'info est dans la bulle)
                 "synchro_expiree": bool(synchro and synchro.expire),
                 "synchro_fin": synchro.valide_jusqu if synchro else None}
        if depart and not depart.negatif:
            neg = _premier_negatif(c, aujourdhui, jours, depart)
            if neg:
                ligne["prevu"] = neg
        if depart and depart.date and (aujourdhui - depart.date).days > 7 and not c.placement:
            ligne["retard"] = True  # rien de nouveau depuis plus d'une semaine : relevé à importer ou synchro à refaire
        t = titulaires.setdefault(c.proprietaire_id, {"nom": str(c.proprietaire), "comptes": [], "total": ZERO, "complet": True})
        t["comptes"].append(ligne)
        if depart:
            t["total"] += depart.solde
            total += depart.solde
        else:
            t["complet"] = False
        a_saisir += c.a_saisir
        if c.a_saisir and premier is None:
            premier = c
    return {"titulaires": list(titulaires.values()), "a_saisir": a_saisir, "premier_a_saisir": premier, "total": total,
            "aujourdhui": aujourdhui}


def resume_accueil(aujourdhui, jours=ALERTE_JOURS):
    """Accueil, boutons « Relevés » et « Trésorerie » : lignes à saisir par compte, comptes déjà ou bientôt négatifs,
    synchros à refaire. Fait à partir de pour_accueil, pour que l'accueil et la page Trésorerie disent la même chose."""
    r = pour_accueil(aujourdhui, jours)
    comptes = [l for t in r["titulaires"] for l in t["comptes"]]
    negatifs = [{"compte": l["compte"], "solde": l["solde"], "date": None} for l in comptes if l["negatif"]]
    negatifs += [{"compte": l["compte"], "solde": l["prevu"]["solde"], "date": l["prevu"]["date"]} for l in comptes if l["prevu"]]
    negatifs.sort(key=lambda n: (n["date"] is not None, n["date"] or aujourdhui))
    return {"a_saisir": r["a_saisir"], "premier_a_saisir": r["premier_a_saisir"],
            "comptes_a_saisir": sorted((l for l in comptes if l["a_saisir"]), key=lambda l: -l["a_saisir"]),
            "negatifs": negatifs, "nb_comptes": len(comptes),
            "synchros": sum(1 for l in comptes if l["synchro_expiree"]), "jours": jours}
