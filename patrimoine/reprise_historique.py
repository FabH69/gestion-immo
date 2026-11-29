"""Loyers encaissés repris d'un ancien suivi (historique) → paiements reçus.

Chaque ligne d'historique (un montant encaissé pour un lot, un mois) devient un paiement reçu du locataire en place
ce mois-là, daté du 1er du mois, et réglant ses loyers du plus ancien au plus récent à partir du premier mois repris :
130 € reçus en janvier pour un loyer de 65 € règlent janvier et février. Les loyers de ces mois sont créés s'ils
n'existent pas (jamais au-delà du mois en cours ni après la fin du bail) ; ce qui dépasse reste en avance.

Une ligne est laissée telle quelle quand aucun bail ne couvre le mois. Quand un paiement est déjà enregistré pour ce lot
ce mois-là (les états et déclarations ignorent alors la ligne : la convertir compterait deux fois) : s'il couvre le
montant de l'historique (à 1 € près), la ligne est un doublon et est retirée ; s'il n'est que « Supposé réglé » (ancien
rattrapage), il est retiré et la ligne est reprise ; s'il est plus petit, la ligne reste, à vérifier.
Pour un mois antérieur au premier bail saisi (bail enregistré avec une date d'entrée trop tardive), l'action
« Rattacher au locataire suivant » de l'historique force le rattachement au bail qui suit. Une ligne à 0 € est
simplement retirée : rien n'a été reçu ce mois-là. Le mois d'un changement de locataire, le montant unique du mois
règle d'abord le loyer du locataire sortant (au prorata), le reste va au nouveau ; sauf s'il est égal (à 1 € près) au
premier loyer du nouveau locataire au prorata : il est alors tout à lui.

Pendant la reprise seulement, un mois payé presque entièrement (écart d'au plus 5 % : ancien loyer avant une révision
non saisie, arrondi) est soldé par une remise « Écart de reprise de l'historique », visible sur le loyer : le loyer
n'est pas modifié. À l'inverse, quelques centimes de trop sur un mois (au plus 1 € : prorata d'entrée arrondi par
l'ancien suivi, 560 € reçus pour 559,67 €) restent sur ce mois : ils ne passent pas au mois suivant, sinon chaque mois
suivant serait réglé par deux paiements (699,67 € + 0,33 €) et le décalage courrait jusqu'au dernier mois. Les paiements saisis ensuite suivent la règle stricte : seul un règlement reçu rend un loyer payé."""
import calendar
from datetime import date, timedelta
from decimal import Decimal

NOTE = "Repris du suivi historique"
MOTIF_ECART = "Écart de reprise de l'historique"
MOTIF_AVANT = "Antérieur à l'historique repris : réglé hors de l'appli"
ECART_MAX = Decimal("0.05")  # au plus 5 % du loyer du mois
ECART_ENTREE = Decimal("1")  # mois d'entrée : montant égal au premier loyer du nouveau locataire, à 1 € près (arrondis)
ARRONDI_MAX = Decimal("1.00")  # trop-perçu d'arrondi gardé sur son mois au lieu de passer au mois suivant


def _mois_suivant(d):
    return (d.replace(day=28) + timedelta(days=4)).replace(day=1)


def _bail_du_mois(lot, mois):
    fin = mois.replace(day=calendar.monthrange(mois.year, mois.month)[1])
    return (lot.baux.filter(date_debut__lte=fin).exclude(date_fin__lt=mois).order_by("-date_debut").first())


def _echeance(bail, periode):
    from .models import Echeance

    e = bail.echeances.filter(periode=periode, nature=Echeance.Nature.LOYER).first()
    if e:
        return e
    fin = periode.replace(day=calendar.monthrange(periode.year, periode.month)[1])
    loyer, charges = bail.montants_du_mois(periode)
    return Echeance.objects.create(bail=bail, periode=periode, nature=Echeance.Nature.LOYER, loyer_hc=loyer, charges=charges,
                                   date_exigibilite=periode.replace(day=min(bail.jour_echeance, fin.day)))


def _bail_suivant(lot, mois):
    return lot.baux.filter(date_debut__gt=mois).order_by("date_debut").first()


def _suppose(notes):
    from .models import Bail

    return (notes or "").startswith(Bail.PAIEMENT_SUPPOSE)


def _euros(x):
    return f"{x:,.2f} €".replace(",", "\u202f").replace(".", ",")


def _raison_deja_paye(h, deja):
    """deja : [(montant, notes)] des paiements enregistrés pour le logement ce mois-là. Les cas que convertir() règle
    seul (paiement saisi qui couvre le montant de l'historique, ou seulement « Supposé réglé ») sont signalés comme
    pouvant être repris ; il reste le paiement saisi plus petit que l'historique, à vérifier."""
    recu = sum((m for m, n in deja if not _suppose(n)), Decimal(0))
    if not recu or recu >= h.montant - ECART_ENTREE:
        return None
    return (f"{_euros(h.montant)} dans l'historique, seulement {_euros(recu)} enregistrés dans l'appli ce mois-là : "
            "à vérifier")


def raison(h):
    """Pourquoi une ligne d'historique ne peut pas être reprise automatiquement (None si elle peut l'être)."""
    from .models import Paiement

    mois = h.mois.replace(day=1)
    fin = mois.replace(day=calendar.monthrange(mois.year, mois.month)[1])
    deja = list(Paiement.objects.filter(echeance__bail__lot_id=h.lot_id, date__gte=mois, date__lte=fin)
                .values_list("montant", "notes"))
    if deja:
        return _raison_deja_paye(h, deja)
    if _bail_du_mois(h.lot, mois) is None:
        suivant = _bail_suivant(h.lot, mois)
        if suivant:
            noms = ", ".join(str(l) for l in suivant.locataires.all()) or "le bail suivant"
            return f"aucun bail ce mois-là : le bail de {noms} commence le {suivant.date_debut:%d/%m/%Y}"
        return "aucun bail ne couvre ce mois"
    return None


def raisons(historiques):
    """Comme raison(h) pour une liste de lignes d'historique, en quelques requêtes au total (contrôles)."""
    from .models import Bail, Paiement

    lots = {h.lot_id for h in historiques}
    if not lots:
        return []
    payes = {}
    for lot, d, montant, notes in Paiement.objects.filter(echeance__bail__lot_id__in=lots).values_list(
            "echeance__bail__lot_id", "date", "montant", "notes"):
        payes.setdefault((lot, d.year, d.month), []).append((montant, notes))
    baux = {}
    for b in Bail.objects.filter(lot_id__in=lots).prefetch_related("locataires").order_by("date_debut", "pk"):
        baux.setdefault(b.lot_id, []).append(b)
    resultat = []
    for h in historiques:
        mois = h.mois.replace(day=1)
        fin = mois.replace(day=calendar.monthrange(mois.year, mois.month)[1])
        du_lot = baux.get(h.lot_id, [])
        if (h.lot_id, mois.year, mois.month) in payes:
            resultat.append(_raison_deja_paye(h, payes[(h.lot_id, mois.year, mois.month)]))
        elif not any(b.date_debut <= fin and not (b.date_fin and b.date_fin < mois) for b in du_lot):
            suivant = next((b for b in du_lot if b.date_debut > mois), None)
            if suivant:
                noms = ", ".join(str(l) for l in suivant.locataires.all()) or "le bail suivant"
                resultat.append(f"aucun bail ce mois-là : le bail de {noms} commence le {suivant.date_debut:%d/%m/%Y}")
            else:
                resultat.append("aucun bail ne couvre ce mois")
        else:
            resultat.append(None)
    return resultat


def _partager_changement_de_locataire(v, bail, mois, touches):
    """Mois de changement de locataire : l'ancien suivi n'a qu'un montant pour le logement (136 € du locataire sortant
    + 560 € du nouveau = 696 €). Le loyer du mois de chaque bail sorti ce mois-là est réglé d'abord, par un paiement reçu
    à son nom ; seul le reste va au nouveau locataire (sinon le surplus part en avance et décale tous ses mois)."""
    from .models import Paiement, Versement

    fin = mois.replace(day=calendar.monthrange(mois.year, mois.month)[1])
    sortants = (bail.lot.baux.exclude(pk=bail.pk).filter(date_debut__lte=fin, date_fin__gte=mois, date_fin__lte=fin)
                .order_by("date_debut", "pk"))
    if sortants.exists() and bail.date_debut >= mois and abs(v.montant - _echeance(bail, mois).reste_du) <= ECART_ENTREE:
        # le montant du mois est celui du premier loyer du nouveau locataire, au prorata (Mme Picot, Chazay : 653,33 €
        # reçus pour son entrée le 03/11/2025) : il est tout à lui, rien ne part au locataire sortant
        return
    for autre in sortants:
        if v.montant <= 0:
            break
        e = _echeance(autre, mois)
        part = min(e.reste_du, v.montant)
        if part <= 0:
            continue
        sortant = Versement.objects.create(bail=autre, date=v.date, montant=part, mode=v.mode, notes=v.notes)
        Paiement.objects.create(echeance=e, versement=sortant, date=v.date, montant=part, mode=v.mode, notes=v.notes)
        touches[e.pk] = e
        v.montant -= part
        v.save(update_fields=["montant"])


def _repartir(v, bail, mois, limite, touches):
    """Le montant règle d'abord le loyer de son propre mois, puis les loyers plus anciens restés impayés (paiement en
    retard : rien en janvier, 130 € en février règlent février puis janvier), puis les mois suivants (130 € pour 65 €
    en janvier : janvier et février). Comme le bouton « Encaisser ». Le loyer n'est jamais modifié pour coller au paiement."""
    from .models import Echeance, Paiement

    _partager_changement_de_locataire(v, bail, mois, touches)
    if v.montant <= 0:  # tout était au locataire sortant
        v.delete()
        return
    reste = Decimal(v.montant)

    def payer(e):
        nonlocal reste
        du = e.reste_du
        if du > 0 and reste > 0:
            part = min(du, reste)
            Paiement.objects.create(echeance=e, versement=v, date=v.date, montant=part, mode=v.mode, notes=v.notes)
            touches[e.pk] = e
            reste -= part

    propre = None
    if mois <= limite and not (bail.date_fin and mois > bail.date_fin):
        propre = _echeance(bail, mois)
        payer(propre)
    premier = bail.echeances.filter(nature=Echeance.Nature.LOYER).order_by("periode").values_list("periode", flat=True).first()
    periode = max(premier, bail.date_debut.replace(day=1)) if premier else mois
    while reste > 0 and periode < mois:  # mois plus anciens, y compris un mois sans rien reçu entre deux paiements
        payer(_echeance(bail, periode))
        periode = _mois_suivant(periode)
    if 0 < reste <= ARRONDI_MAX and propre is not None:
        part = propre.paiements.filter(versement=v).first()
        if part:  # centimes d'arrondi : gardés sur le mois payé, pas reportés sur le suivant
            part.montant += reste
            part.save(update_fields=["montant"])
            reste = Decimal(0)
    periode = _mois_suivant(mois)
    while reste > 0 and periode <= limite and not (bail.date_fin and periode > bail.date_fin):
        payer(_echeance(bail, periode))
        periode = _mois_suivant(periode)


def _solder_ecarts(touches):
    """Une fois tout le suivi repris : un mois payé à au moins 95 % est soldé par une remise (écart de reprise)."""
    soldes = 0
    for e in touches.values():
        e.refresh_from_db()
        du = e.reste_du
        if 0 < du <= ECART_MAX * e.total and e.montant_paye > 0:
            e.remise = (e.remise or 0) + du
            e.motif_remise = MOTIF_ECART
            e.save(update_fields=["remise", "motif_remise"])
            e.mettre_a_jour_statut()
            soldes += 1
    return soldes


def _retirer_soldes(echeances):
    """Retire les remises d'écart de reprise (avant de refaire la répartition)."""
    for e in echeances.filter(motif_remise__in=[MOTIF_ECART, MOTIF_AVANT]):
        e.remise, e.motif_remise = 0, ""
        e.save(update_fields=["remise", "motif_remise"])


def reconstruire(aujourdhui=None, lots=None):
    """Refait la répartition des paiements déjà repris de l'historique (première version : répartition en chaîne depuis
    le premier mois, qui décalait un petit reste dû de mois en mois). Les paiements à 0 € sont retirés.
    lots : seulement ces logements (bouton « Refaire la répartition de l'historique »), après une correction des baux.
    Chaque mois repris revient d'abord en un seul paiement, rattaché au bail en place ce mois-là (un locataire ajouté
    ou une date d'entrée corrigée sont pris en compte), puis il est réparti à nouveau."""
    from .models import Versement

    limite = (aujourdhui or date.today()).replace(day=1)
    qs = Versement.objects.filter(notes__startswith=NOTE, annule=False, part_depot=0, rembourse=0)
    if lots is not None:
        qs = qs.filter(bail__lot__in=lots)
    from .models import Echeance

    ids = list(Echeance.objects.filter(paiements__versement__in=qs).distinct().values_list("pk", flat=True))
    repris = _regrouper_par_mois(list(qs.select_related("bail__lot").order_by("date", "pk")))  # par date : du plus ancien au plus récent
    for v in repris:
        v.paiements.all().delete()  # le statut des loyers est recalculé à chaque suppression
    echeances = Echeance.objects.filter(pk__in=ids)
    _retirer_soldes(echeances)
    for e in echeances.filter(ajustee=True, paiements__isnull=True):  # ancien ajustement automatique du loyer : annulé
        e.ajustee = False
        e.save(update_fields=["ajustee"])
    for e in echeances:
        e.actualiser_loyer()  # loyer en vigueur ce mois-là (révision ou loyer initial saisis sur le bail)
        e.mettre_a_jour_statut()
    touches = {}
    for v in repris:
        if not v.montant:
            v.delete()
            continue
        _repartir(v, v.bail, v.date.replace(day=1), limite, touches)
    _solder_ecarts(touches)
    if lots is not None:
        nettoyer_hors_bail(lots)
    solder_avant_historique(lots)
    return len(repris)


def solder_avant_historique(lots=None):
    """Loyers d'avant le premier mois de l'ancien suivi repris pour le logement : l'appli ne sait pas ce qui a été reçu,
    ce ne sont donc pas des impayés. Sans aucun paiement : retirés. Payés en partie (par le surplus d'un mois suivant,
    ex. décembre 2022 de M. Lassus, 227,03 € sur 569 €) : le reste est soldé par une remise « Antérieur à l'historique
    repris », visible sur le loyer. Renvoie le nombre de loyers retirés ou soldés."""
    from django.db.models import Min

    from .models import Echeance, Versement

    qs = Versement.objects.filter(notes__startswith=NOTE, annule=False)
    if lots is not None:
        qs = qs.filter(bail__lot__in=lots)
    n = 0
    for lot_id, premier in qs.order_by().values_list("bail__lot_id").annotate(premier=Min("date")):
        avant = Echeance.objects.filter(bail__lot_id=lot_id, nature=Echeance.Nature.LOYER,
                                        periode__lt=premier.replace(day=1)).exclude(statut=Echeance.Statut.PAYE)
        for e in avant:
            du = e.reste_du
            if du <= 0:
                continue
            if not e.paiements.exists() and not e.remise:
                e.delete()
            else:
                e.remise = (e.remise or 0) + du
                e.motif_remise = MOTIF_AVANT
                e.save(update_fields=["remise", "motif_remise"])
                e.mettre_a_jour_statut()
            n += 1
    return n


MOTIF_DOUBLON = "Doublon de l'historique repris : loyer en dehors des dates du bail"


def nettoyer_hors_bail(lots):
    """Loyers d'un bail tombant hors de ses dates (date de fin avancée, locataire ajouté entre-temps) : retirés avec ce
    qui les règle quand ce n'est pas de l'argent reçu en plus de l'ancien suivi :
    - rien, un « Supposé réglé » d'un ancien rattrapage, ou une avance imputée : retirés ;
    - un paiement saisi à part (« Tout encaisser », « ✓ Reçu »…) pour un mois que l'historique repris couvre déjà pour
      ce logement : c'est un doublon (l'historique dit ce qui a été reçu ce mois-là), il est annulé (gardé dans
      l'historique des paiements, avec le motif) ;
    - un paiement d'un mois que l'historique ne couvre pas : gardé, à vérifier.
    Le mois de départ ou d'entrée resté à payer repasse au prorata. Renvoie les loyers gardés (à vérifier)."""
    from .models import Bail, Echeance, Versement

    suppose = Bail.PAIEMENT_SUPPOSE
    automatique = lambda p: (p.notes or "").startswith((suppose, "Avance du")) or (p.versement.notes or "").startswith(suppose)
    mois_repris = {(lot_id, d.year, d.month) for lot_id, d in Versement.objects.filter(
        notes__startswith=NOTE, annule=False, bail__lot__in=lots).values_list("bail__lot_id", "date")}
    gardes = []
    for bail in Bail.objects.filter(lot__in=lots):
        debut = bail.date_debut.replace(day=1)
        hors = bail.echeances.filter(nature=Echeance.Nature.LOYER, periode__lt=debut)
        if bail.date_fin:
            hors = hors | bail.echeances.filter(nature=Echeance.Nature.LOYER, periode__gt=bail.date_fin)
        for e in hors.prefetch_related("paiements__versement"):
            paiements = list(e.paiements.all())
            reels = [p for p in paiements if not automatique(p)]
            doublons = [p for p in reels if (bail.lot_id, p.date.year, p.date.month) in mois_repris]
            if len(doublons) < len(reels):
                gardes.append(e)
                continue
            versements = {p.versement for p in paiements}
            for v in {p.versement for p in doublons}:
                if all(x.echeance_id == e.pk for x in v.paiements.all()):
                    v.annuler(MOTIF_DOUBLON)
                else:
                    v.paiements.filter(echeance=e).delete()
            e.delete()
            for v in versements:
                v.refresh_from_db()
                if not v.annule and not v.paiements.exists() and (v.notes or "").startswith(suppose):
                    v.delete()
        # « Supposé réglé » dont le loyer a déjà été retiré (départ saisi plus tôt) : ce n'est pas de l'argent reçu
        bail.versements.filter(notes__startswith=suppose, paiements__isnull=True).delete()
        for e in bail.echeances.filter(nature=Echeance.Nature.LOYER, paiements__isnull=True):
            e.actualiser_loyer()  # mois d'entrée ou de départ : prorata avec les dates corrigées
    return gardes


def _regrouper_par_mois(repris):
    """Un mois repris de l'historique = un montant pour le logement : les parts déjà séparées (locataire sortant /
    entrant) sont remises ensemble, sur le bail en place ce mois-là (le plus récent), avant d'être réparties à nouveau."""
    groupes = {}
    for v in repris:
        groupes.setdefault((v.bail.lot_id, v.date), []).append(v)
    gardes = []
    for (_, jour), vs in groupes.items():
        mois = jour.replace(day=1)
        bail = _bail_du_mois(vs[0].bail.lot, mois) or vs[0].bail  # mois sans bail (rattaché au suivant) : inchangé
        v = next((x for x in vs if x.bail_id == bail.pk), vs[0])
        total = sum((x.montant for x in vs), Decimal(0))
        for autre in vs:
            if autre is not v:
                autre.paiements.all().delete()
                autre.delete()
        if (v.bail_id, v.montant) != (bail.pk, total):
            v.bail, v.montant = bail, total
            v.save(update_fields=["bail", "montant"])
        gardes.append(v)
    return gardes


def _retirer_supposes(paiements):
    """Retire des paiements « Supposé réglé » (ancien rattrapage, pas d'argent reçu) pour laisser la place à l'historique ;
    le paiement reçu qui ne règle plus rien est supprimé."""
    for p in paiements:
        v = p.versement
        p.delete()
        if not v.paiements.exists():
            v.delete()


def convertir(historiques=None, aujourdhui=None, bail_suivant=False):
    """Convertit les lignes d'historique (toutes par défaut). Renvoie (nombre converti, lignes laissées).
    bail_suivant : un mois sans bail est rattaché au premier bail du lot qui commence après lui."""
    from .models import EncaissementHistorique, Paiement, Versement

    aujourdhui = aujourdhui or date.today()
    limite = aujourdhui.replace(day=1)
    lignes = list((historiques if historiques is not None else EncaissementHistorique.objects.all())
                  .select_related("lot").order_by("lot_id", "mois"))
    converties, laissees, touches = 0, [], {}
    for h in lignes:
        mois = h.mois.replace(day=1)
        fin = mois.replace(day=calendar.monthrange(mois.year, mois.month)[1])
        deja = list(Paiement.objects.filter(echeance__bail__lot=h.lot, date__gte=mois, date__lte=fin)
                    .select_related("versement", "echeance"))
        if deja:
            recu = sum((p.montant for p in deja if not _suppose(p.notes)), Decimal(0))
            if recu and recu >= h.montant - ECART_ENTREE:
                h.delete()  # le paiement saisi dans l'appli couvre déjà ce mois : la ligne de l'historique fait doublon
                converties += 1
                continue
            if recu:
                laissees.append((h, _raison_deja_paye(h, [(p.montant, p.notes) for p in deja])))
                continue
            if not h.montant or _bail_du_mois(h.lot, mois) is None:
                h.delete()  # rien à reprendre à la place du « Supposé réglé » : rien ne change (déjà ignorée)
                converties += 1
                continue
            _retirer_supposes(deja)  # seulement « Supposé réglé » : l'historique dit ce qui a vraiment été reçu
        if not h.montant:
            h.delete()  # rien reçu ce mois-là : pas de paiement à créer
            converties += 1
            continue
        bail = _bail_du_mois(h.lot, mois) or (_bail_suivant(h.lot, mois) if bail_suivant else None)
        if bail is None:
            laissees.append((h, raison(h)))
            continue
        v = Versement.objects.create(bail=bail, date=mois, montant=h.montant, notes=(f"{NOTE} – {h.note}" if h.note else NOTE)[:255])
        _repartir(v, bail, mois, limite, touches)
        h.delete()
        converties += 1
    _solder_ecarts(touches)
    if converties:
        solder_avant_historique({h.lot for h in lignes})
    return converties, laissees


def lignes_avant_premier_bail(historiques=None):
    """Lignes de l'ancien suivi d'un mois antérieur au premier bail saisi pour le logement (ex. Saint Pierre 2 de 2016
    à juin 2021, alors que le premier bail saisi, M. Lassus, commence le 30/06/2021) : aucun locataire de l'appli ne
    peut les recevoir. Renvoie (à supprimer, gardées avec leur raison). Gardées : année déjà déclarée ou bloquée pour
    ce bien (la déclaration faite ne doit pas bouger), ou année où le bien a des factures saisies (le résultat de
    l'année, et donc les déficits reportés, changeraient)."""
    from .models import Bail, DeclarationFaite, EncaissementHistorique, PieceComptable

    lignes = list((historiques if historiques is not None else EncaissementHistorique.objects.all()).select_related("lot"))
    premiers = {}
    for lot_id, debut in Bail.objects.order_by("date_debut").values_list("lot_id", "date_debut"):
        premiers.setdefault(lot_id, debut)
    verrous = DeclarationFaite.verrous()
    factures = set(PieceComptable.objects.exclude(date=None).values_list("bien_id", "date__year"))
    a_supprimer, gardees = [], []
    for h in lignes:
        premier = premiers.get(h.lot_id)
        if premier is None or h.mois >= premier.replace(day=1):
            continue
        bien = h.lot.bien_id
        if bien in verrous.get(h.mois.year, {}):
            gardees.append((h, f"déclaration {h.mois.year} déjà faite ou bloquée pour ce bien"))
        elif (bien, h.mois.year) in factures:
            gardees.append((h, f"factures saisies en {h.mois.year} pour ce bien"))
        else:
            a_supprimer.append(h)
    return a_supprimer, gardees


def supprimer_avant_premier_bail(historiques=None):
    """Supprime les lignes de l'ancien suivi antérieures au premier bail du logement (voir lignes_avant_premier_bail).
    Ne touche ni aux loyers, ni aux paiements reçus, ni aux lignes des années déclarées. Renvoie (supprimées, gardées)."""
    from .models import EncaissementHistorique

    a_supprimer, gardees = lignes_avant_premier_bail(historiques)
    EncaissementHistorique.objects.filter(pk__in=[h.pk for h in a_supprimer]).delete()
    return len(a_supprimer), gardees
