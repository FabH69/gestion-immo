"""Biens confiés à une agence de gestion.

L'agence encaisse les loyers, paie certaines charges, vire un acompte chaque mois et régularise en fin d'année avec un
récapitulatif (loyers encaissés − charges − facture de gestion − acomptes = solde).

Dans l'appli :
- les loyers d'un bien géré par une agence sont réglés par un paiement « Encaissé par l'agence » daté de leur échéance :
  ils ne sont jamais en retard ni à relancer (la relance est le travail de l'agence) et comptent dans les déclarations
  comme loyers bruts, ce que veut le fisc ;
- les virements de l'agence sur le relevé sont des acomptes : de la trésorerie, jamais des loyers (sinon double compte) ;
- le récap annuel corrige les loyers (un loyer que l'agence n'a pas encaissé redevient impayé et est signalé), crée les
  dépenses (charges payées par l'agence, honoraires de gestion en ligne 6 de la 2072 = ligne 221 de la 2044, rubrique
  « Commission » en LMNP ou en société) et rapproche le solde du virement de régularisation."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from .models import (AnneeCloturee, Bail, Bien, ChargeRecapAgence, DeclarationFaite, Echeance, EncaissementHistorique,
                     LigneRecapAgence, LigneReleve, ModePaiement, PieceComptable, RecapAgence, Versement)

ZERO = Decimal(0)
NOTE = "Encaissé par l'agence"


def montant(texte, defaut=None):
    """« 1 234,50 » → Decimal ; vide ou illisible → défaut."""
    t = str(texte if texte is not None else "").replace(" ", "").replace(" ", "").replace("€", "").replace(",", ".")
    if not t:
        return defaut
    try:
        return Decimal(t).quantize(Decimal("0.01"))
    except InvalidOperation:
        return defaut


@dataclass
class Detail:
    """Une ligne du compte rendu de l'agence pour un loyer : loyer HC et rappel de loyer sont des recettes (loyers
    bruts) ; charges, taxe d'ordures ménagères refacturée et régularisation de charges sont des charges récupérées sur
    le locataire, pas des recettes (provisions : déclarées hors charges, comme pour tout loyer)."""
    loyer: Decimal = None
    charges: Decimal = None
    rappel: Decimal = None
    tom: Decimal = None
    regul: Decimal = None

    def __post_init__(self):
        for nom in ("loyer", "charges", "rappel", "tom", "regul"):
            if getattr(self, nom) is None:
                setattr(self, nom, ZERO)

    @property
    def recettes(self):
        return self.loyer + self.rappel

    @property
    def charges_locatives(self):
        return self.charges + self.tom + self.regul

    @property
    def total(self):
        return self.recettes + self.charges_locatives


def loyer_de_base(echeance):
    """Loyer HC dû du mois sans le rappel de loyer qu'un récap y a ajouté."""
    ligne = getattr(echeance, "ligne_recap_agence", None) if echeance.pk else None
    return echeance.loyer_hc - ((ligne.rappel or ZERO) if ligne is not None else ZERO)


def detail_initial(echeance):
    """Détail proposé dans la grille : celui du récap déjà saisi, sinon le loyer et les charges du mois (ce que l'agence a
    encaissé selon l'appli, partiel : les charges d'abord)."""
    ligne = getattr(echeance, "ligne_recap_agence", None) if echeance.pk else None
    if ligne is not None and ligne.loyer_hc is not None:
        return Detail(ligne.loyer_hc, ligne.charges, ligne.rappel, ligne.tom, ligne.regul)
    m = valeur_initiale(echeance) if echeance.pk else echeance.total - (echeance.remise or 0)
    du = echeance.total - (echeance.remise or 0)
    if m >= du:
        return Detail(m - echeance.charges, echeance.charges)
    c = min(echeance.charges, m)
    return Detail(m - c, c)


# --- loyers encaissés par l'agence ----------------------------------------------------------------------------------
def gere_par_agence(echeance):
    bien = echeance.bail.lot.bien
    return bool(bien.agence_id) and not (bien.agence_depuis and echeance.periode < bien.agence_depuis.replace(day=1))


def parts_agence(echeance):
    """Paiements « Encaissé par l'agence » de ce loyer."""
    return echeance.paiements.filter(versement__mode=ModePaiement.AGENCE, versement__annule=False)


def encaisser_par_agence(echeance, somme=None):
    """Règle le loyer par un paiement « Encaissé par l'agence » daté de son échéance (le reste dû, ou la somme donnée)."""
    reste = echeance.reste_du
    somme = reste if somme is None else min(somme, reste)
    if somme <= 0:
        return None
    agence = echeance.bail.lot.bien.agence
    v = Versement.objects.create(bail=echeance.bail, date=echeance.date_exigibilite, montant=somme, mode=ModePaiement.AGENCE,
                                 notes=f"{NOTE}{f' {agence.nom}' if agence else ''} – loyer {echeance.periode:%m/%Y}"[:255])
    v.repartir([(echeance, somme)])
    return v


def encaisser_loyers_agence(aujourdhui=None):
    """Loyers échus des biens gérés par une agence et pas encore réglés : encaissés par l'agence. Un loyer déjà repris dans
    un récap annuel n'est plus touché (le récap fait foi). Appelé chaque jour avec la création des loyers. Renvoie le nombre."""
    aujourdhui = aujourdhui or timezone.localdate()
    qs = (Echeance.objects.filter(bail__lot__bien__agence__isnull=False, date_exigibilite__lte=aujourdhui, ligne_recap_agence__isnull=True)
          .exclude(statut=Echeance.Statut.PAYE).select_related("bail__lot__bien__agence"))
    n = 0
    for e in qs:
        if gere_par_agence(e) and encaisser_par_agence(e):
            n += 1
    return n


def est_encaisse_par_agence(echeance):
    """Pour l'affichage : loyer réglé par l'agence (paiements déjà chargés si possible)."""
    return any(p.versement.mode == ModePaiement.AGENCE for p in echeance.paiements.all() if p.versement_id)


# --- relevé de banque -----------------------------------------------------------------------------------------------
def _lignes_acomptes(agence, proprietaire, annee):
    soldes = RecapAgence.objects.exclude(ligne_solde=None).values("ligne_solde_id")
    return LigneReleve.objects.filter(nature=LigneReleve.Nature.AGENCE, agence=agence, compte__proprietaire=proprietaire,
                                      date__year=annee).exclude(pk__in=soldes)


def acomptes_du_releve(agence, proprietaire, annee):
    """Virements de l'agence rapprochés sur les relevés de l'année (hors virements de solde d'un récap)."""
    qs = _lignes_acomptes(agence, proprietaire, annee)
    return qs.aggregate(s=Sum("montant"))["s"] or ZERO, qs.count()


def lignes_acomptes(agence, proprietaire, annee):
    """Détail des acomptes comptés : les lignes du relevé, par date. Une ligne de janvier d'un montant différent des
    autres est souvent le solde du récap de l'année d'avant : signalée (« solde_probable »)."""
    lignes = list(_lignes_acomptes(agence, proprietaire, annee).select_related("compte").order_by("date", "pk"))
    montants = [l.montant for l in lignes]
    for l in lignes:
        l.solde_probable = l.date.month == 1 and montants.count(l.montant) == 1 and len(lignes) > 2
    return lignes


def recap_pour_solde(agence, ligne, annee):
    """Récap de l'année dont cette ligne du relevé est le virement de solde (choisi à la main sur le relevé) : créé s'il
    n'existe pas encore ; sans solde annoncé, il prend le montant et la date de la ligne. Les loyers et les charges du
    récap ne bougent pas (le solde ne touche qu'à la trésorerie, jamais aux déclarations)."""
    recap, _ = RecapAgence.objects.get_or_create(agence=agence, proprietaire=ligne.compte.proprietaire, annee=annee)
    if recap.solde_annonce is None:
        recap.solde_annonce, recap.date_solde = ligne.montant, ligne.date
        recap.save(update_fields=["solde_annonce", "date_solde"])
    return recap


# --- récap annuel ---------------------------------------------------------------------------------------------------
def biens_du_recap(agence, proprietaire):
    return list(Bien.objects.filter(agence=agence, proprietaire=proprietaire).order_by("nom"))


def echeances_du_recap(agence, proprietaire, annee):
    qs = (Echeance.objects.filter(bail__lot__bien__agence=agence, bail__lot__bien__proprietaire=proprietaire, periode__year=annee)
          .select_related("bail__lot__bien", "ligne_recap_agence").prefetch_related("bail__locataires", "paiements__versement__lignes_releve")
          .order_by("bail__lot__bien__nom", "bail__lot__designation", "bail__date_debut", "periode", "nature"))
    return [e for e in qs if gere_par_agence(e)]


def code_par_defaut(bien, nature):
    if bien.comptabilite in ("lmnp", "societe"):
        return "gestion_loc" if nature == ChargeRecapAgence.Nature.HONORAIRES else "autre"
    return "6"


def codes_possibles(bien):
    """[(code, libellé)] : lignes de la 2072 / 2044 ou rubriques LMNP / société."""
    if bien.comptabilite in ("lmnp", "societe"):
        return [(c, l) for c, l in PieceComptable.LIBELLES_RUBRIQUES.items() if c not in ("pret", "immobilisation", "acompte_immo")]
    return [(c, l) for c, l in PieceComptable.Ligne.choices if c not in PieceComptable.RECETTES]


@dataclass
class Bilan:
    loyers: Decimal = ZERO
    dus: Decimal = ZERO
    charges: Decimal = ZERO
    honoraires: Decimal = ZERO
    acomptes: Decimal = ZERO
    acomptes_releve: Decimal = ZERO
    nb_acomptes_releve: int = 0
    solde_annonce: Decimal = None
    recettes: Decimal = ZERO  # loyers HC + rappels de loyer : ce qui est déclaré (provisions de charges)
    rappels: Decimal = ZERO
    charges_locatives: Decimal = ZERO  # charges, TOM et régularisations encaissées sur les locataires
    tom: Decimal = ZERO
    regul: Decimal = ZERO
    non_encaisses: list = field(default_factory=list)  # [(échéance, manque)]

    @property
    def frais(self):
        return self.charges + self.honoraires

    @property
    def net(self):
        return self.loyers - self.frais

    @property
    def solde_calcule(self):
        return self.net - self.acomptes

    @property
    def ecart_solde(self):
        return None if self.solde_annonce is None else self.solde_annonce - self.solde_calcule

    @property
    def ecart_acomptes(self):
        return self.acomptes - self.acomptes_releve if self.nb_acomptes_releve else None


def bilan(recap, encaisses=None, charges=None, nouveaux=None):
    """Totaux du récap. encaisses : {pk du loyer: montant} (saisie en cours) ; charges : [ChargeRecapAgence] non enregistrées ;
    nouveaux : {cle_manquant: montant} des loyers pas encore créés (préremplis avec le loyer dû d'après le bail)."""
    b = Bilan()
    lignes = [(e, (encaisses or {}).get(e.pk)) for e in echeances_du_recap(recap.agence, recap.proprietaire, recap.annee)]
    lignes += [(loyer_virtuel(bail, mois), (nouveaux or {}).get(cle_manquant(bail, mois)))
               for bail, mois in loyers_manquants(recap.agence, recap.proprietaire, recap.annee)]
    for e, m in lignes:
        du = e.total - (e.remise or 0)
        d = m if isinstance(m, Detail) else detail_initial(e) if m is None else None
        if d is None:  # total seul (ancienne saisie) : les charges du mois d'abord
            c = min(e.charges, max(m, ZERO))
            d = Detail(m - c, c)
        b.dus += du
        b.loyers += d.total
        b.recettes += d.recettes
        b.rappels += d.rappel
        b.charges_locatives += d.charges_locatives
        b.tom += d.tom
        b.regul += d.regul
        manque = du - d.total if not isinstance(m, Detail) else (du if d.total <= 0 else loyer_de_base(e) - d.loyer)
        if manque > 0:
            b.non_encaisses.append((e, manque))
    for c in (charges if charges is not None else recap.charges.all()):
        if c.nature == ChargeRecapAgence.Nature.HONORAIRES:
            b.honoraires += c.montant
        else:
            b.charges += c.montant
    b.acomptes = recap.acomptes if recap.acomptes is not None else ZERO
    b.acomptes_releve, b.nb_acomptes_releve = acomptes_du_releve(recap.agence, recap.proprietaire, recap.annee)
    if recap.acomptes is None and b.nb_acomptes_releve:
        b.acomptes = b.acomptes_releve
    b.solde_annonce = recap.solde_annonce
    return b


def _e(m):
    return f"{m:,.2f} €".replace(",", " ").replace(".", ",")


def pistes_ecart(recap, b):
    """Explications possibles de l'écart entre le solde annoncé par l'agence et le solde calculé : [(texte, exact)].
    exact : le montant de la piste (ou de deux pistes ensemble) est exactement l'écart. Écart positif : l'agence annonce
    plus que l'appli ne calcule (l'appli compte trop d'acomptes ou de frais, ou pas assez de loyers) ; négatif : l'inverse."""
    ecart = b.ecart_solde
    if not ecart:
        return []
    candidats = []  # (texte, montant qui, retiré ou ajouté, expliquerait l'écart)
    if recap.acomptes is None:
        for l in lignes_acomptes(recap.agence, recap.proprietaire, recap.annee):
            if l.solde_probable or l.date.month == 1:
                candidats.append((f"le virement de l'agence du {l.date:%d/%m/%Y} ({_e(l.montant)}) est compté comme acompte "
                                  f"{recap.annee} : si c'est le solde du récap {recap.annee - 1} ou l'acompte de décembre "
                                  f"{recap.annee - 1}, il ne fait pas partie des acomptes de l'agence pour {recap.annee}", l.montant))
        suivants = _lignes_acomptes(recap.agence, recap.proprietaire, recap.annee + 1).filter(date__month=1).order_by("date", "pk")
        for l in suivants:
            candidats.append((f"le virement de l'agence du {l.date:%d/%m/%Y} ({_e(l.montant)}) n'est pas compté en {recap.annee} : "
                              f"si c'est l'acompte de décembre {recap.annee}, l'agence le compte dans {recap.annee}", l.montant))
    elif b.ecart_acomptes:
        candidats.append((f"les acomptes saisis ({_e(b.acomptes)}) ne sont pas ceux reçus sur le relevé ({_e(b.acomptes_releve)})",
                          b.ecart_acomptes))
    for e, manque in b.non_encaisses:
        candidats.append((f"{e.bail.lot} {e.periode:%m/%Y} : {_e(manque)} non encaissé(s) d'après votre saisie", manque))
    if not b.honoraires:
        candidats.append(("aucune facture de gestion (honoraires) n'est saisie dans la partie 2", None))
    exacts = [(t, m) for t, m in candidats if m is not None and abs(m) == abs(ecart)]
    if not exacts:
        avec = [(t, m) for t, m in candidats if m is not None]
        for i, (t1, m1) in enumerate(avec):
            for t2, m2 in avec[i + 1:]:
                if abs(m1 + m2) == abs(ecart) or abs(m1 - m2) == abs(ecart):
                    exacts.append((f"{t1} ; et {t2}", None))
    if exacts:
        return [(t, True) for t, _ in exacts[:3]]
    return [(t, False) for t, _ in candidats[:8]]


def valeur_initiale(echeance):
    """Montant proposé dans la grille : celui du récap déjà saisi, sinon ce que l'agence a encaissé selon l'appli."""
    ligne = getattr(echeance, "ligne_recap_agence", None)
    if ligne is not None:
        return ligne.montant
    return sum((p.montant for p in echeance.paiements.all() if p.versement_id and p.versement.mode == ModePaiement.AGENCE
                and not p.versement.annule), ZERO) or (echeance.total - (echeance.remise or 0))


# --- reprise d'une année passée ------------------------------------------------------------------------------------
def _premier_mois(bien, annee):
    debut = date(annee, 1, 1)
    if bien.agence_depuis and bien.agence_depuis.replace(day=1) > debut:
        return bien.agence_depuis.replace(day=1)
    return debut


def loyers_manquants(agence, proprietaire, annee, aujourdhui=None):
    """[(bail, mois)] : mois échus de l'année où un bail des biens de l'agence courait sans loyer créé dans l'appli
    (année reprise après coup, loyers suivis ailleurs ou dans un tableur). Respecte « gestion par l'agence depuis le »."""
    limite = (aujourdhui or timezone.localdate()).replace(day=1)
    manquants = []
    fin_annee = date(annee, 12, 31)
    for bien in biens_du_recap(agence, proprietaire):
        premier = _premier_mois(bien, annee)
        baux = (Bail.objects.filter(lot__bien=bien, date_debut__lte=fin_annee).exclude(date_fin__lt=premier)
                .select_related("lot__bien").prefetch_related("locataires").order_by("lot__designation", "date_debut", "pk"))
        for bail in baux:
            existants = set(bail.echeances.filter(nature=Echeance.Nature.LOYER, periode__year=annee).values_list("periode", flat=True))
            mois = max(premier, bail.date_debut.replace(day=1))
            while mois.year == annee and mois <= limite and not (bail.date_fin and mois > bail.date_fin):
                if mois not in existants:
                    manquants.append((bail, mois))
                mois = date(mois.year + mois.month // 12, mois.month % 12 + 1, 1)
    return manquants


def cle_manquant(bail, mois):
    """Nom du champ du récap pour un loyer pas encore créé dans l'appli."""
    return f"nouveau-{bail.pk}-{mois:%Y-%m}"


def loyer_virtuel(bail, mois):
    """Loyer du mois d'après le bail, pas enregistré : pour préremplir le récap avant sa création."""
    loyer, charges = bail.montants_du_mois(mois)
    return Echeance(bail=bail, periode=mois, nature=Echeance.Nature.LOYER, loyer_hc=loyer, charges=charges,
                    date_exigibilite=bail.date_exigibilite_du_mois(mois))


def historiques_du_recap(manquants):
    """{(lot, mois): montant} des loyers repris de l'ancien suivi pour les mois sans loyer dans l'appli."""
    lots = {b.lot_id for b, _ in manquants}
    mois = {m for _, m in manquants}
    if not lots:
        return {}
    return {(h.lot_id, h.mois.replace(day=1)): h.montant
            for h in EncaissementHistorique.objects.filter(lot_id__in=lots, mois__in=mois)}


def autres_paiements(echeance):
    """Paiements du loyer qui ne viennent pas de l'agence (saisis à la main ou rapprochés du relevé) : [(paiement reçu, part)]."""
    return [(p.versement, p.montant) for p in echeance.paiements.all()
            if p.versement_id and p.versement.mode != ModePaiement.AGENCE and not p.versement.annule]


def est_acompte_probable(versement, agence):
    """Paiement saisi comme loyer mais qui vient très probablement de l'agence : rapproché d'une ligne du relevé
    portant le nom de l'agence."""
    for ligne in versement.lignes_releve.all():
        texte = f" {ligne.texte} "
        if any(f" {m} " in texte for m in agence.motifs_releve):
            return True
    # un même virement qui règle les loyers de plusieurs locataires des biens de l'agence : c'est l'acompte de l'agence
    # (un locataire ne paie pas le loyer des autres ; ex. Pontcharra, virement sans libellé du 20/11/2026)
    return len(baux_regles(versement, agence)) > 1


def baux_regles(versement, agence):
    """Baux des biens de l'agence dont ce paiement règle des loyers."""
    return {p.echeance.bail_id for p in versement.paiements.select_related("echeance__bail__lot__bien")
            if p.echeance.bail.lot.bien.agence_id == agence.pk}


def remplacer_par_acompte(versement, agence):
    """Ce « loyer » était un acompte de l'agence : la ligne du relevé devient un acompte (trésorerie) et le paiement est
    retiré des loyers, qui seront encaissés par l'agence. Refusé si le paiement règle aussi un loyer d'un bien que
    l'agence ne gère pas. Renvoie True si fait."""
    if versement.paiements.exclude(echeance__bail__lot__bien__agence=agence).exists():
        return False
    for ligne in versement.lignes_releve.all():
        LigneReleve.objects.filter(pk=ligne.pk).update(nature=LigneReleve.Nature.AGENCE, agence=agence, versement=None, cree=False,
                                                        statut=LigneReleve.Statut.RAPPROCHEE)
    versement.delete()
    return True


class RecapRefuse(Exception):
    pass


def _verifier_verrous(biens, annee):
    if annee in AnneeCloturee.annees():
        raise RecapRefuse(f"l'année {annee} est clôturée : déverrouillez-la d'abord dans la liste des factures")
    declares = DeclarationFaite.verrous().get(annee, {})
    for b in biens:
        if b.pk in declares:
            d = declares[b.pk]
            raise RecapRefuse(f"{d.motif} pour {b} : {d.comment_debloquer} pour appliquer le récap")


@transaction.atomic
def appliquer(recap, encaisses, charges, remplacer=(), nouveaux=None):
    """Enregistre le récap et l'applique :
    - chaque loyer prend le montant encaissé par l'agence (0 : le paiement de l'agence est annulé, le loyer redevient impayé) ;
    - les charges et les honoraires deviennent des dépenses du bien, payées le 31/12 (refaites à chaque enregistrement) ;
    - remplacer : loyers dont les paiements saisis (acomptes de l'agence enregistrés comme loyers) redeviennent des acomptes.
    - nouveaux : mois où le bail courait sans loyer dans l'appli (année reprise après coup) : le loyer est créé d'après le
      bail et encaissé par l'agence au montant du récap (0 : il reste impayé).
    Renvoie le bilan. encaisses : {pk du loyer: montant} ; charges : [ChargeRecapAgence] non enregistrées ;
    nouveaux : {cle_manquant: montant}."""
    echeances = {e.pk: e for e in echeances_du_recap(recap.agence, recap.proprietaire, recap.annee)}
    manquants = [(b, m) for b, m in loyers_manquants(recap.agence, recap.proprietaire, recap.annee)
                 if (nouveaux or {}).get(cle_manquant(b, m)) is not None]
    _verifier_verrous({e.bail.lot.bien for e in echeances.values()} | {b.lot.bien for b, _ in manquants} | {c.bien for c in charges},
                      recap.annee)
    recap.applique_le = timezone.now()
    recap.save()
    for bail, mois in manquants:
        virtuel = loyer_virtuel(bail, mois)
        e, _ = Echeance.objects.get_or_create(bail=bail, periode=mois, nature=Echeance.Nature.LOYER, defaults={
            "loyer_hc": virtuel.loyer_hc, "charges": virtuel.charges, "date_exigibilite": virtuel.date_exigibilite})
        _enregistrer_ligne(recap, e, nouveaux[cle_manquant(bail, mois)])
    for pk in remplacer:  # loyers 2025 déjà payés par les acomptes saisis comme loyers : on les rend à l'agence
        e = echeances.get(pk)
        if e is not None:
            for v, _ in autres_paiements(e):
                remplacer_par_acompte(v, recap.agence)
            getattr(e, "_prefetched_objects_cache", {}).pop("paiements", None)
            e.refresh_from_db()
    for pk, m in encaisses.items():
        e = echeances.get(pk)
        if e is None:
            continue
        _enregistrer_ligne(recap, e, m)
    # dépenses : on repart de zéro pour ne jamais compter deux fois
    for ancienne in recap.charges.all():
        if ancienne.piece_id:
            PieceComptable.objects.filter(pk=ancienne.piece_id).delete()
    recap.charges.all().delete()
    fin = date(recap.annee, 12, 31)
    for c in charges:
        c.recap = recap
        code = c.code or code_par_defaut(c.bien, c.nature)
        champ = {"rubrique": code} if c.bien.comptabilite in ("lmnp", "societe") else {"ligne": code}
        libelle = c.libelle or c.get_nature_display()
        c.piece = PieceComptable.objects.create(
            bien=c.bien, date=fin, date_paiement=fin, fournisseur=recap.agence.nom[:150], libelle=libelle[:200], montant=c.montant,
            charge_confirmee=True, notes=f"Récap {recap.annee} de l'agence {recap.agence} : payé par l'agence, retenu sur les loyers", **champ)
        c.code = code
        c.save()
    return bilan(recap)


def _enregistrer_ligne(recap, e, m):
    """Ligne du récap pour ce loyer (total seul ou détail) et paiement de l'agence au même montant."""
    if isinstance(m, Detail):
        total = _ajuster_au_detail(e, m)
        champs = {"montant": total, "loyer_hc": m.loyer, "charges": m.charges, "rappel": m.rappel, "tom": m.tom, "regul": m.regul}
    else:
        total = _ajuster_au_recap(e, m)
        champs = {"montant": total, "loyer_hc": None, "charges": None, "rappel": None, "tom": None, "regul": None}
    LigneRecapAgence.objects.update_or_create(echeance=e, defaults={"recap": recap, **champs})
    _regler(e, total, recap)


def _ajuster_au_detail(e, d):
    """Le compte rendu de l'agence fait foi : le loyer du mois prend ses charges (elles évoluent d'un mois à l'autre), sa
    TOM et sa régularisation de charges ; son loyer HC s'il est plus haut que le dû (révision pas saisie) plus le rappel
    de loyer. Un loyer HC plus bas que le dû reste dû pour la différence (loyer non encaissé par l'agence). Tout à 0 :
    rien n'a été encaissé, le loyer n'est pas touché et redevient impayé. Renvoie le total encaissé."""
    if d.total <= 0:
        return ZERO
    base = loyer_de_base(e)
    loyer = max(base, d.loyer) + d.rappel
    charges = d.charges_locatives
    if (loyer, charges) != (e.loyer_hc, e.charges):
        e.loyer_hc, e.charges = loyer, charges
        e.ajustee = True
        e.save(update_fields=["loyer_hc", "charges", "ajustee"])
    return d.total


def _ajuster_au_recap(e, m):
    """Montant du récap pour ce loyer. Plus que le loyer dû (révision de loyer pas saisie dans l'appli, ex. Pontcharra
    2025) : le récap de l'agence fait foi, le loyer dû est relevé d'autant (loyer HC, noté « modifié à la main »)."""
    m = max(ZERO, m)
    du = e.total - (e.remise or 0)
    if m > du:
        e.loyer_hc += m - du
        e.ajustee = True
        e.save(update_fields=["loyer_hc", "ajustee"])
    return m


def _regler(echeance, m, recap):
    """Met le paiement de l'agence de ce loyer au montant du récap."""
    getattr(echeance, "_prefetched_objects_cache", {}).pop("paiements", None)
    parts = list(parts_agence(echeance).select_related("versement"))
    deja = sum((p.montant for p in parts), ZERO)
    if deja == m:
        # même paiement, mais le loyer dû a pu changer (charges du compte rendu) : le statut est recalculé, sinon un loyer
        # payé en entier restait « partiel » et ressortait en retard (Pontcharra, M. FILAIRE, mai et juin 2025)
        echeance.mettre_a_jour_statut()
        return
    motif = f"Non encaissé par l'agence selon le récap {recap.annee}"
    for p in parts:
        v = p.versement
        if v.paiements.exclude(echeance=echeance).exists():
            p.delete()
        elif m == 0:
            v.annuler(motif)
        else:
            v.delete()
    echeance.refresh_from_db()
    if m > 0:
        v = encaisser_par_agence(echeance, m)
        if v and m < echeance.total:
            v.notes = f"{v.notes} – récap {recap.annee} : partiel"[:255]
            v.save(update_fields=["notes"])
