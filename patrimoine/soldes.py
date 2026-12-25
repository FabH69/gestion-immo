"""Contrôle du solde d'un compte bancaire, année par année, et reprise du solde au 31/12 dans le bilan.

Pour chaque compte et chaque année :
- solde au 1/1 : le solde au 31/12 de l'année d'avant ; pour la première année suivie, le solde de départ indiqué sur
  le compte (ramené au 1/1 avec les lignes connues jusqu'à sa date), celui que donne le premier relevé importé (solde
  de début, ramené au 1/1) ou celui saisi à la main ;
- mouvements de l'année : les lignes du relevé importées (rapprochées ou non) si le compte en a cette année-là, sinon
  ce qui est saisi dans l'appli sur les biens du compte (loyers reçus, factures payées, échéances de prêt, dépôts rendus)
  plus les mouvements hors gestion saisis à la main sur la page (virements aux associés, apports, virements internes,
  frais ou impôts sans facture), qui ne vont jamais dans la 2072 ni la comptabilité ;
- solde de la banque : celui du relevé importé le plus proche du 31/12 (ramené au 31/12 avec les lignes connues), ou
  celui recopié à la main du relevé de décembre ;
- écart = solde de la banque − (solde au 1/1 + mouvements). Zéro : rien ne manque.

Le solde au 31/12 retenu (celui de la banque, à défaut le calculé) devient le solde au 1/1 de l'année suivante et les
disponibilités du bilan (2033-A ligne 084 pour le LMNP et la SARL, actif du bilan pour une société à l'IS)."""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Q, Sum

from .models import CompteBancaire, ExerciceBancaire, LigneReleve, MouvementHorsGestion
from .memo_page import par_page

ZERO = Decimal("0.00")
PROFONDEUR = 40  # années remontées au plus pour retrouver le premier solde connu


@dataclass
class Controle:
    compte: CompteBancaire
    annee: int
    exercice: ExerciceBancaire | None
    initial: Decimal | None = None
    origine_initial: str = ""
    initial_reprise: bool = False  # vient du 31/12 de l'année d'avant : pas modifiable ici
    source: str = "saisie"  # « releve » : lignes du relevé ; « saisie » : saisies de l'appli
    mouvements: Decimal = ZERO
    detail: list = field(default_factory=list)  # [(libellé, montant)]
    hors_gestion: list = field(default_factory=list)  # MouvementHorsGestion de l'année
    a_traiter: int = 0
    banque: Decimal | None = None  # solde de la banque ramené au 31/12
    origine_banque: str = ""
    point: date | None = None  # date du solde lu sur le relevé
    solde_point: Decimal | None = None
    ecart: Decimal | None = None
    comptable: bool = False  # année tenue avant l'appli (par le comptable) : rien à vérifier sur le relevé

    @property
    def calcule(self):
        return None if self.initial is None else self.initial + self.mouvements

    @property
    def final(self):
        """Solde au 31/12 retenu : celui de la banque, à défaut le calculé."""
        return self.banque if self.banque is not None else self.calcule

    @property
    def verrouille(self):
        return bool(self.exercice and self.exercice.verrouille)

    @property
    def etat(self):
        """(classe de pastille, texte court)."""
        if self.comptable and (self.ecart is None or self.source == "saisie"):
            return "ok", "Année tenue par le comptable"
        if self.ecart is not None:
            if self.ecart == 0:
                return "ok", "Solde vérifié"
            return "ko", f"Écart {_fr(self.ecart)}"
        if self.initial is None and self.banque is None:
            return "todo", "Soldes à saisir"
        if self.initial is None:
            return "todo", "Solde au 1/1 à saisir"
        return "todo", "Solde du 31/12 à saisir"


def _fr(montant):
    signe = "−" if montant < 0 else "+" if montant > 0 else ""
    txt = f"{abs(montant):,.2f}".replace(",", " ").replace(".", ",")
    return f"{signe}{txt} €"


def _somme(qs):
    return qs.aggregate(s=Sum("montant"))["s"] or ZERO


def _lignes(compte, du=None, au=None):
    qs = LigneReleve.objects.filter(compte=compte)
    if du:
        qs = qs.filter(date__gte=du)
    if au:
        qs = qs.filter(date__lte=au)
    return qs


def _solde_au_debut(compte, jour):
    """Solde le matin du jour (avant ses lignes) lu sur le relevé importé dont le début en est le plus proche."""
    imports = [i for i in compte.imports.exclude(solde_debut=None).exclude(date_debut=None)
               if abs((i.date_debut - jour).days) <= 45]
    if not imports:
        return None, ""
    i = min(imports, key=lambda x: (abs((x.date_debut - jour).days), -x.pk))
    if i.date_debut >= jour:
        solde = i.solde_debut - _somme(_lignes(compte, jour, i.date_debut - timedelta(days=1)))
    else:
        solde = i.solde_debut + _somme(_lignes(compte, i.date_debut, jour - timedelta(days=1)))
    return solde, f"relevé importé « {i.fichier} » (solde du {i.date_debut:%d/%m/%Y})"


def _solde_banque(compte, annee):
    """(date du relevé, solde lu, origine) : le relevé importé qui finit le plus près du 31/12 (jusqu'à fin janvier)."""
    fin = date(annee, 12, 31)
    imports = [i for i in compte.imports.exclude(solde_fin=None).exclude(date_fin=None)
               if date(annee, 1, 1) <= i.date_fin <= date(annee + 1, 1, 31)]
    if not imports:
        return None, None, ""
    i = min(imports, key=lambda x: (abs((x.date_fin - fin).days), x.date_fin > fin, -x.pk))
    return i.date_fin, i.solde_fin, f"relevé importé « {i.fichier} » (solde du {i.date_fin:%d/%m/%Y})"


def _solde_banque_plus_tard(compte, annee):
    """(date, solde lu, origine) d'un relevé (ou d'une synchronisation) qui finit après janvier N+1, quand les relevés
    importés couvrent sans trou (7 jours au plus) du 1/1/N+1 jusqu'à lui : le solde de la banque se ramène alors au
    31/12 avec les lignes connues entre les deux. Le premier possible."""
    debut = date(annee + 1, 1, 1)
    imports = sorted((i for i in compte.imports.exclude(date_debut=None).exclude(date_fin=None) if i.date_fin >= debut),
                     key=lambda x: (x.date_debut, x.date_fin))
    couvert, trou = debut - timedelta(days=1), timedelta(days=7)
    candidats = []
    for i in imports:
        if i.date_debut > couvert + trou:
            break
        couvert = max(couvert, i.date_fin)
        if i.solde_fin is not None and i.date_fin > date(annee + 1, 1, 31):
            candidats.append(i)
    if not candidats:
        return None, None, ""
    i = min(candidats, key=lambda x: (x.date_fin, -x.pk))
    return i.date_fin, i.solde_fin, (f"relevé importé « {i.fichier} » (solde du {i.date_fin:%d/%m/%Y}), ramené au 31/12/{annee} "
                                     f"avec les lignes du relevé entre les deux")


def prets_du_compte(compte, biens=None):
    """Prêts dont les échéances passent par ce compte : ceux du titulaire, limités aux biens du compte s'ils sont cochés."""
    from .models import Pret

    if compte.placement:  # compte de trésorerie : aucun prêt n'y passe
        return Pret.objects.none()
    p = compte.proprietaire
    prets = Pret.objects.filter(Q(proprietaire=p) | Q(bien__proprietaire=p))
    if not compte.tous_les_biens:
        prets = prets.filter(Q(bien__in=list(compte.biens_geres()) if biens is None else biens) | Q(bien=None))
    return prets.distinct()


def mouvements_saisis(compte, annee):
    """Ce qui est saisi dans l'appli sur les biens du compte pendant l'année : [(libellé, montant signé)]."""
    from .models import MouvementDepot, PieceComptable, Versement
    from .models.loyers import ModePaiement

    biens = list(compte.biens_geres())
    loyers = _somme(Versement.objects.filter(bail__lot__bien__in=biens, annule=False, date__year=annee)
                    .exclude(mode__in=(ModePaiement.AGENCE, ModePaiement.DEPOT)))
    factures = _somme(PieceComptable.objects.filter(bien__in=biens, piece_mere=None, montant__isnull=False, retenues_depot=None).filter(
        Q(date_paiement__year=annee) | Q(date_paiement__isnull=True, date__year=annee)))
    echeances = ZERO
    for pret in prets_du_compte(compte, biens):
        for e in pret.echeancier():
            if e["date"].year == annee:
                echeances += e["mensualite"] + e["assurance"]
    rendus = _somme(MouvementDepot.objects.filter(bail__lot__bien__in=biens, date__year=annee,
                                                  type=MouvementDepot.Type.RESTITUTION))
    return [(libelle, montant.quantize(Decimal("0.01"))) for libelle, montant in (
        ("Loyers reçus (hors agence)", loyers), ("Factures payées", -factures),
        ("Échéances de prêt (assurance comprise)", -echeances), ("Dépôts de garantie rendus", -rendus)) if montant]


def _a_des_donnees(compte, annee):
    from . import soldes_reprise

    r = soldes_reprise.du_compte(compte)
    if annee in r.fin or annee in r.debut:
        return True
    if compte.date_solde_initial and compte.date_solde_initial.year <= annee:
        return True
    ex = ExerciceBancaire.objects.filter(compte=compte, annee=annee).first()
    if ex and (ex.solde_initial is not None or ex.solde_final is not None):
        return True
    return LigneReleve.objects.filter(compte=compte, date__year=annee).exists() or compte.imports.filter(
        Q(date_debut__year=annee) | Q(date_fin__year=annee)).exclude(solde_debut=None, solde_fin=None).exists()


@par_page(hors_cle=("_profondeur",))
def controle(compte, annee, _profondeur=0):
    from . import soldes_reprise

    ex = ExerciceBancaire.objects.filter(compte=compte, annee=annee).first()
    reprise = soldes_reprise.du_compte(compte)
    c = Controle(compte=compte, annee=annee, exercice=ex, comptable=reprise.tenue_par_le_comptable(annee))
    debut, fin = date(annee, 1, 1), date(annee, 12, 31)
    # Solde de départ indiqué sur le compte, l'année de sa date : ramené au 1/1 avec les lignes jusqu'à cette date
    depart = compte.date_solde_initial
    if depart and depart.year == annee and compte.solde_initial is not None:
        c.initial, c.initial_reprise = compte.solde_initial - _somme(_lignes(compte, debut, depart)), True
        c.origine_initial = f"solde de départ du compte ({_fr(compte.solde_initial).lstrip('+')} le {depart:%d/%m/%Y})"
        if _lignes(compte, debut, depart).exists():
            c.origine_initial += ", moins les lignes jusqu'à cette date"
    # Solde au 1/1 : le 31/12 de l'année d'avant, s'il est connu
    if (c.initial is None and _profondeur < PROFONDEUR and compte.annee_suivie(annee - 1)
            and _a_des_donnees(compte, annee - 1)):
        avant = controle(compte, annee - 1, _profondeur=_profondeur + 1)
        if avant.final is not None:
            c.initial, c.initial_reprise = avant.final, True
            c.origine_initial = f"solde au 31/12/{annee - 1} ({'banque' if avant.banque is not None else 'calculé'})"
            if avant.banque is not None and avant.origine_banque and (annee - 1) in reprise.fin:
                c.origine_initial = f"solde au 31/12/{annee - 1} ({avant.origine_banque})"
    if c.initial is None:  # reprise de l'historique : banque du bilan d'ouverture (saisie ou FEC)
        from .bilan_ouverture import tresorerie_d_ouverture

        ouverture = tresorerie_d_ouverture(compte.pk, annee)
        if ouverture:
            c.initial, c.initial_reprise = ouverture.montant, True
            c.origine_initial = f"bilan d'ouverture au 31/12/{annee - 1}{' (repris du FEC)' if ouverture.import_fec_id else ''}"
    if c.initial is None and ex and ex.solde_initial is not None:
        c.initial, c.origine_initial = ex.solde_initial, "saisi à la main"
    if c.initial is None:
        c.initial, c.origine_initial = _solde_au_debut(compte, debut)
    if c.initial is None and annee in reprise.debut:  # ligne du bilan d'ouverture rattachée d'après son libellé, création
        c.initial, c.origine_initial = reprise.debut[annee].montant, reprise.debut[annee].origine
    # Mouvements de l'année
    lignes = _lignes(compte, debut, fin)
    if lignes.exists():
        c.source = "releve"
        c.mouvements = _somme(lignes)
        credits, debits = _somme(lignes.filter(montant__gt=0)), _somme(lignes.filter(montant__lt=0))
        c.detail = [("Entrées (lignes du relevé)", credits), ("Sorties (lignes du relevé)", debits)]
        c.a_traiter = lignes.filter(statut=LigneReleve.Statut.A_TRAITER).count()
    else:
        c.detail = mouvements_saisis(compte, annee)
        c.hors_gestion = list(MouvementHorsGestion.objects.filter(compte=compte, date__year=annee))
        if c.hors_gestion:
            c.detail.append(("Mouvements hors gestion (saisis ci-dessous, hors 2072)",
                             sum((m.montant for m in c.hors_gestion), ZERO)))
        c.mouvements = sum((m for _, m in c.detail), ZERO)
    if c.source == "releve":  # le relevé contient déjà ces mouvements : affichés pour mémoire, jamais comptés deux fois
        c.hors_gestion = list(MouvementHorsGestion.objects.filter(compte=compte, date__year=annee))
    # Solde de la banque au 31/12
    if ex and ex.solde_final is not None:
        c.point, c.solde_point, c.banque, c.origine_banque = fin, ex.solde_final, ex.solde_final, "recopié du relevé de décembre"
    else:
        point, solde, origine = _solde_banque(compte, annee)
        if not point and annee in reprise.fin:  # bilan d'ouverture de l'année suivante ou FEC du comptable
            point, solde, origine = fin, reprise.fin[annee].montant, reprise.fin[annee].origine
        if not point:
            point, solde, origine = _solde_banque_plus_tard(compte, annee)
        if point:
            c.point, c.solde_point, c.origine_banque = point, solde, origine
            if point <= fin:
                c.banque = solde + _somme(_lignes(compte, point + timedelta(days=1), fin))
            else:
                c.banque = solde - _somme(_lignes(compte, fin + timedelta(days=1), point))
    # Écart, au jour du solde lu (les lignes après ce jour ne sont pas encore dans le relevé de la banque)
    if c.initial is not None and c.point is not None:
        if c.source == "releve":
            calcule_au_point = c.initial + _somme(_lignes(compte, debut, c.point))
        else:
            calcule_au_point = c.calcule
        c.ecart = c.solde_point - calcule_au_point
    return c


def comptes_du_dossier(dossier):
    """Comptes bancaires actifs qui portent les biens d'un dossier de Ma comptabilité."""
    from . import dossiers
    from .views.banque import comptes_par_dossier

    qs = dossiers.biens(dossier)
    d = {**dossier, "proprietaires_biens": set(qs.values_list("proprietaire_id", flat=True))}
    return comptes_par_dossier([d], {d["code"]: set(qs.values_list("pk", flat=True))})[d["code"]]


def disponibilites(dossier, annee):
    """Bilan au 31/12 d'un dossier qui en a un (LMNP 2031/2033, société) : solde retenu de chaque compte, et le total.
    None pour la 2044 et la 2072 (pas de bilan)."""
    if dossier["formulaire"] not in ("2031", "societe"):
        return None
    controles = [controle(c, annee) for c in comptes_du_dossier(dossier)]
    total = sum((c.final for c in controles if c.final is not None), ZERO)
    return {"controles": controles, "total": total, "ligne": "2033-A, ligne 084",
            "incomplet": any(c.final is None for c in controles), "ecarts": [c for c in controles if c.ecart]}


# --- Verrou ------------------------------------------------------------------------------------------------------------
class AnneeVerrouillee(Exception):
    def __init__(self, exercice):
        self.exercice = exercice
        super().__init__(f"{exercice.motif} : pour modifier, {exercice.comment_debloquer}.")


class SaisieVerrouillee(AnneeVerrouillee):
    """Ligne du relevé qui toucherait la saisie d'un bien verrouillée pour son année (déclaration effectuée, « Bloquer la
    saisie » sur la 2072, exercice clôturé, année clôturée) : refusée comme une année verrouillée du compte."""

    def __init__(self, message):
        self.exercice = None
        Exception.__init__(self, message)


def verifier(compte_id, jour):
    """Lève AnneeVerrouillee si l'année de ce jour est verrouillée sur ce compte."""
    ex = ExerciceBancaire.objects.filter(compte_id=compte_id, annee=jour.year, verrouille=True).select_related("compte").first()
    if ex:
        raise AnneeVerrouillee(ex)


def verrou_saisie_bien(bien_id, jour):
    """Mode saisie : l'exercice verrouillé d'un compte suivi en saisie qui porte ce bien, pour l'année de ce jour."""
    for ex in ExerciceBancaire.objects.filter(annee=jour.year, verrouille=True, compte__actif=True,
                                              compte__mode=CompteBancaire.Mode.SAISIE).select_related("compte"):
        if ex.compte.biens_geres().filter(pk=bien_id).exists():
            return ex
    return None


def verrouiller(compte, annee):
    from django.utils import timezone

    ex, _ = ExerciceBancaire.objects.get_or_create(compte=compte, annee=annee)
    ex.verrouille, ex.verrouille_le, ex.deverrouille_le = True, timezone.now(), None
    ex.save(update_fields=["verrouille", "verrouille_le", "deverrouille_le"])
    return ex


def deverrouiller(compte, annee):
    from django.utils import timezone

    return ExerciceBancaire.objects.filter(compte=compte, annee=annee, verrouille=True).update(
        verrouille=False, deverrouille_le=timezone.now())
