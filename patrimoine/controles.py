"""Page « Contrôles » : informations manquantes ou à vérifier (pas d'échéance datée : celles-ci restent dans « À faire »).

Chaque contrôle renvoie des lignes (clé, libellé, lien pour compléter). Une ligne peut être écartée avec « Ne pas
contrôler » (cas voulu, ex. un dépôt de garantie réellement à 0 €) : elle est mémorisée dans ControleIgnore."""
import calendar
import functools
from datetime import date

from django.urls import reverse

from . import memo_page
from .models import _ajouter_mois

BLOQUANT, A_COMPLETER = "bloquant", "completer"
HABITATION = ("appartement", "maison", "studio")
TYPES_BAIL_HABITATION = ("nu", "meuble", "etudiant", "mobilite")
MOIS_FR = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


_GABARIT_PK = 987654321


@functools.lru_cache(maxsize=None)
def _gabarit_url(nom):
    return reverse(f"admin:patrimoine_{nom}_change", args=[_GABARIT_PK])


def _a(nom, pk):
    # adresse calculée une fois par table puis complétée : reverse() est lent quand il y a des centaines de lignes
    return _gabarit_url(nom).replace(str(_GABARIT_PK), str(pk))


def _nom(lot):
    """« Pontch 1 » plutôt que « Pontch – Pontch 1 » quand la désignation reprend déjà le nom du bien."""
    return lot.designation if lot.bien.nom.strip().lower() in lot.designation.lower() else str(lot)


def _baux_actifs():
    from .models import Bail

    return Bail.objects.filter(actif=True, lot__vendu=False).select_related("lot__bien").prefetch_related("locataires")


def _lots_habitation():
    from .models import Lot

    return Lot.objects.filter(vendu=False, type__in=HABITATION).select_related("bien")


def baux_sans_irl():
    return [(f"bail:{b.pk}", _nom(b.lot), _a("bail", b.pk)) for b in _baux_actifs()
            if b.revision_annuelle and b.type in TYPES_BAIL_HABITATION and not (b.irl_trimestre and b.irl_valeur)]


def baux_sans_locataire():
    return [(f"bail:{b.pk}", _nom(b.lot), _a("bail", b.pk)) for b in _baux_actifs() if not b.locataires.all()]


def lots_sans_surface():
    return [(f"lot:{l.pk}", _nom(l), _a("lot", l.pk)) for l in _lots_habitation() if not l.surface_affichee]


def lots_sans_dpe():
    return [(f"lot:{l.pk}", _nom(l), _a("lot", l.pk)) for l in _lots_habitation() if not l.classe_dpe]


def lots_dpe_expire():
    from django.utils import timezone

    aujourdhui = timezone.localdate()
    return [(f"lot:{l.pk}", f"{_nom(l)} · expiré le {l.dpe_fin_validite:%d/%m/%Y}", _a("lot", l.pk)) for l in _lots_habitation()
            if l.classe_dpe and l.dpe_fin_validite and l.dpe_fin_validite < aujourdhui]


def lots_dpe_sans_date():
    return [(f"lot:{l.pk}", _nom(l), _a("lot", l.pk)) for l in _lots_habitation() if l.classe_dpe and not l.dpe_fin_validite]


def lots_location_interdite():
    """Logements loués ou à louer dont la classe est déjà interdite à la location (loi Climat)."""
    from django.utils import timezone

    from . import dpe

    aujourdhui = timezone.localdate()
    lignes = []
    for l in _lots_habitation():
        quand = dpe.interdiction(l.classe_dpe, l.bien.code_postal)
        if quand and quand <= aujourdhui and l.exploitation != "courte":
            lignes.append((f"lot:{l.pk}:{l.classe_dpe}", f"{_nom(l)} · classe {l.classe_dpe}", _a("lot", l.pk)))
    return lignes


def locataires_sans_email():
    vus, lignes = set(), []
    for b in _baux_actifs():
        for loc in b.locataires.all():
            if not loc.email and loc.pk not in vus:
                vus.add(loc.pk)
                lignes.append((f"locataire:{loc.pk}", str(loc), _a("locataire", loc.pk)))
    return lignes


def baux_depot_zero():
    # le bail mobilité interdit le dépôt de garantie
    return [(f"bail:{b.pk}", _nom(b.lot), _a("bail", b.pk)) for b in _baux_actifs()
            if not b.depot_garantie and b.type != "mobilite"]


def baux_sans_pdl():
    return [(f"bail:{b.pk}", _nom(b.lot), _a("bail", b.pk)) for b in _baux_actifs()
            if b.type in TYPES_BAIL_HABITATION and not (b.pdl_electricite or b.lot.pdl)]


def chaudieres_sans_entretien():
    from .models import Lot

    return [(f"lot:{l.pk}", _nom(l), _a("lot", l.pk))
            for l in Lot.objects.filter(vendu=False, chaudiere_gaz=True, date_entretien_chaudiere__isnull=True).select_related("bien")]


def prets_sans_tableau():
    from django.db.models import Max

    from .models import Pret

    lignes = []
    for p in Pret.objects.select_related("bien").annotate(n=Max("lignes__rang")):
        if not p.n and p.date_derniere_echeance >= date.today():
            nom = f"{p.banque} {p.reference}".strip() + (f" ({p.bien.nom})" if p.bien else "")
            lignes.append((f"pret:{p.pk}", nom, reverse("admin:patrimoine_pret_tableau", args=[p.pk])))
    return lignes


def echeances_prelevees_en_partie():
    """Échéances de prêt que la banque n'a prélevées qu'en partie (provision insuffisante), complément pas encore reçu.
    Le lien ouvre le relevé sur la dernière ligne de l'échéance."""
    from . import echeances_pret
    from .models import LigneReleve, Pret

    lignes = []
    prets = Pret.objects.filter(pk__in=LigneReleve.objects.filter(nature=LigneReleve.Nature.PRET, echeance_pret__isnull=False)
                                .values("pret_id")).select_related("bien")
    for p in prets:
        for e in echeances_pret.partielles(p):
            derniere = max(e.lignes, key=lambda l: (l.date, l.pk))
            reste = f"{e.reste:,.2f}".replace(",", " ").replace(".", ",")
            nom = f"{p.banque} {p.reference}".strip() + (f" ({p.bien.nom})" if p.bien else "")
            lignes.append((f"echeance:{p.pk}:{e.date:%Y%m%d}", f"{nom} – échéance du {e.date:%d/%m/%Y} : reste {reste} € à prélever",
                           _url_ligne_releve(derniere)))
    return lignes


def _mois_passes(depuis, aujourdhui, delai_jours=0):
    """Mois complets depuis `depuis` (inclus) ; un mois n'est retenu que `delai_jours` après sa fin."""
    mois = depuis.replace(day=1)
    while True:
        fin = mois.replace(day=calendar.monthrange(mois.year, mois.month)[1])
        if (aujourdhui - fin).days <= delai_jours:
            break
        yield mois
        mois = _ajouter_mois(mois, 1)


def _mois_avec_sejours(lot, plateforme=None):
    qs = lot.reservations_lcd.filter(annulee=False)
    if plateforme:
        qs = qs.filter(plateforme=plateforme)
    return {d.replace(day=1) for d in qs.values_list("arrivee", flat=True)}


def conciergerie_manquante(aujourdhui=None):
    """Mois avec des séjours mais sans facture de conciergerie (la facture arrive vers le 5 du mois suivant)."""
    from .models import PieceComptable
    from .views.compta import lots_conciergerie

    aujourdhui = aujourdhui or date.today()
    lignes = []
    for lot in lots_conciergerie():
        parametres = getattr(lot, "parametres_lcd", None)
        if not parametres or not parametres.commission_gestion:
            continue
        factures = PieceComptable.objects.filter(bien=lot.bien, rubrique="commission", fournisseur__istartswith="concierg")
        premiers = [m for m in factures.values_list("mois_concerne", flat=True) if m]
        if not premiers:
            continue  # contrôle actif à partir de la première facture enregistrée
        couverts = {m.replace(day=1) for m in premiers}
        sejours = _mois_avec_sejours(lot)
        depuis = max(min(couverts), _ajouter_mois(aujourdhui.replace(day=1), -12))
        for mois in _mois_passes(depuis, aujourdhui, delai_jours=12):
            if mois in sejours and mois not in couverts:
                lignes.append((f"conciergerie:{lot.pk}:{mois:%Y-%m}", f"{_nom(lot)} – {MOIS_FR[mois.month - 1]} {mois.year}",
                               reverse("conciergerie_ajouter") + f"?compta={lot.bien.comptabilite}"))
    return lignes


def booking_manquant(aujourdhui=None):
    """Logement loué sur Booking : mois passé sans aucun séjour Booking (relevé des versements pas encore importé ?)."""
    from .models import Lot

    aujourdhui = aujourdhui or date.today()
    lignes = []
    for lot in Lot.objects.filter(vendu=False, exploitation="courte").select_related("bien"):
        booking = _mois_avec_sejours(lot, "booking")
        if not booking:
            continue
        depuis = max(min(booking), _ajouter_mois(aujourdhui.replace(day=1), -12))
        for mois in _mois_passes(depuis, aujourdhui, delai_jours=5):
            if mois not in booking:
                lignes.append((f"booking:{lot.pk}:{mois:%Y-%m}", f"{_nom(lot)} – {MOIS_FR[mois.month - 1]} {mois.year}",
                               reverse("suivi_lcd") + f"?lot={lot.pk}&annee={mois.year}"))
    return lignes


def historique_non_repris():
    """Loyers du suivi historique pas encore devenus des paiements reçus (pas de bail ce mois-là, paiement déjà saisi)."""
    from .models import EncaissementHistorique
    from .reprise_historique import raisons

    lignes = list(EncaissementHistorique.objects.select_related("lot__bien").order_by("lot_id", "mois"))
    return [(f"historique:{h.pk}", f"{_nom(h.lot)} – {MOIS_FR[h.mois.month - 1]} {h.mois.year} : {r or 'à reprendre'}",
             _a("encaissementhistorique", h.pk))
            for h, r in zip(lignes, raisons(lignes))]


def loyers_payes_sans_reglement():
    """Règle de base : un loyer n'est payé que par un règlement reçu (ou une remise). Ne doit jamais rien trouver."""
    from django.db.models import DecimalField, F, Sum, Value
    from django.db.models.functions import Coalesce

    from .models import Echeance

    zero = Value(0, output_field=DecimalField())
    qs = (Echeance.objects.filter(statut=Echeance.Statut.PAYE)
          .annotate(paye=Coalesce(Sum("paiements__montant"), zero))
          .filter(paye__lt=F("loyer_hc") + F("charges") - F("remise")).select_related("bail__lot__bien"))
    return [(f"echeance:{e.pk}", f"{_nom(e.bail.lot)} – {MOIS_FR[e.periode.month - 1]} {e.periode.year}", _a("echeance", e.pk)) for e in qs]


def avances_non_utilisees():
    """Paiements reçus dont une partie n'est affectée à aucun loyer : à garder pour le mois suivant ou à rembourser.
    Calcul fait par la base (une requête), même avec des années de paiements reçus."""
    from django.db.models import DecimalField, F, Sum, Value
    from django.db.models.functions import Coalesce

    from .models import Versement

    zero = Value(0, output_field=DecimalField())
    qs = (Versement.objects.filter(annule=False)
          .annotate(reparti=Coalesce(Sum("paiements__montant"), zero))
          .annotate(reste=F("montant") - F("reparti") - Coalesce(F("part_depot"), zero) - Coalesce(F("rembourse"), zero))
          .filter(reste__gt=0).select_related("bail__lot__bien").order_by("-date", "-pk"))
    return [(f"avance:{v.pk}", f"{_nom(v.bail.lot)} – {v.reste:.2f} € reçus le {v.date:%d/%m/%Y}".replace(".", ","), _a("versement", v.pk))
            for v in qs]


def fins_et_debuts_de_bail():
    """Cohérence des dates entre deux baux qui se suivent sur un même logement : bail précédent resté ouvert,
    baux qui se chevauchent, ou bail précédent fermé la veille de l'entrée du suivant (fermeture automatique) avec un
    loyer de quelques jours resté à payer : la vraie date de départ est peut-être plus tôt (Chazay : 30/10/2025 et non
    02/11/2025, veille de l'entrée de Mme Picot). Une ligne par bail précédent à vérifier."""
    import calendar
    from datetime import timedelta

    from .models import Bail, Echeance

    baux = {}
    for b in (Bail.objects.filter(lot__vendu=False).select_related("lot__bien").prefetch_related("locataires")
              .order_by("lot_id", "date_debut", "pk")):
        baux.setdefault(b.lot_id, []).append(b)
    noms = lambda b: ", ".join(str(l) for l in b.locataires.all()) or "bail sans locataire"
    lignes = []
    for liste in baux.values():
        for avant, apres in zip(liste, liste[1:]):
            entree = f"entrée de {noms(apres)} le {apres.date_debut:%d/%m/%Y}"
            if avant.date_fin is None:
                motif = f"pas de date de fin, malgré l'{entree}"
            elif avant.date_fin >= apres.date_debut:
                motif = f"fin le {avant.date_fin:%d/%m/%Y}, après l'{entree}"
            elif avant.date_fin == apres.date_debut - timedelta(days=1):
                fin_mois = calendar.monthrange(avant.date_fin.year, avant.date_fin.month)[1]
                if avant.date_fin.day == fin_mois:
                    continue
                e = avant.echeances.filter(nature=Echeance.Nature.LOYER, periode=avant.date_fin.replace(day=1)).first()
                if e is None or e.reste_du <= 0:
                    continue
                motif = (f"fin le {avant.date_fin:%d/%m/%Y}, veille de l'{entree}, et {e.reste_du:.2f} € de loyer "
                         f"pour {avant.date_fin.day} jour(s) encore à payer : vraie date de départ ?").replace(".", ",", 1)
            else:
                continue
            lignes.append((f"bail:{avant.pk}:{apres.pk}", f"{_nom(avant.lot)} – {noms(avant)} : {motif}", _a("bail", avant.pk)))
    return lignes


def _sorties_sans_justificatif():
    """Lignes du relevé (comptes actifs) rapprochées d'une facture ou d'une dépense sans fichier joint, les plus récentes
    d'abord ; les frais de la banque du compte n'en demandent pas (le relevé suffit)."""
    from django.db.models import Q

    from . import rapprochement
    from .models import LigneReleve

    qs = (LigneReleve.objects.filter(compte__actif=True, statut=LigneReleve.Statut.RAPPROCHEE, piece__isnull=False)
          .filter(Q(piece__fichier="") | Q(piece__fichier__isnull=True))
          .filter(Q(montant__lt=0) | Q(nature=LigneReleve.Nature.AVOIR))
          .select_related("compte", "piece").order_by("-date", "-pk"))
    return [l for l in qs if l.compte.annee_suivie(l.date.year) and not rapprochement.justificatif_inutile(l)]


def _url_ligne_releve(l):
    """Relevé du compte, onglet « Déjà rapprochées », filtré sur l'année et le montant de la ligne (📎 Joindre la pièce)."""
    from urllib.parse import quote

    montant = f"{l.montant}".replace(".", ",")
    return f"{reverse('releve_banque')}?compte={l.compte_id}&onglet=faites&an={l.date.year}&q={quote(montant)}"


def releve_sans_justificatif():
    lignes = []
    for l in _sorties_sans_justificatif():
        montant = f"{abs(l.montant):.2f}".replace(".", ",")
        lignes.append((f"ligne:{l.pk}", f"{l.compte.nom} – {l.date:%d/%m/%Y} {l.libelle[:60]} : {montant} € ({l.piece.fournisseur or l.piece})"[:200],
                       _url_ligne_releve(l)))
    return lignes


def depenses_en_double():
    """Dépense créée depuis le relevé de banque alors que la même dépense existait déjà, pas reliée au relevé : facture
    d'une dépense récurrente (taxe foncière mensualisée, assurance…), d'une reprise FEC ou saisie à la main. Même bien,
    même montant, à 20 jours près. Le lien ouvre la facture en trop (celle qui n'est pas sur le relevé) pour la supprimer."""
    from datetime import timedelta

    from .models import LigneReleve, PieceComptable

    ecart = timedelta(days=20)
    depuis_releve = list(PieceComptable.objects.filter(lignes_releve__cree=True, lignes_releve__nature="depense", piece_mere=None)
                         .select_related("bien").distinct())
    if not depuis_releve:
        return []
    reliees = LigneReleve.objects.exclude(piece=None).values("piece_id")
    autres = {}
    for x in (PieceComptable.objects.filter(bien__in={p.bien_id for p in depuis_releve}, piece_mere=None, montant__isnull=False)
              .exclude(pk__in=reliees).exclude(date=None).select_related("bien", "recurrence", "import_fec")):
        autres.setdefault((x.bien_id, x.montant), []).append(x)
    lignes, vues = [], set()
    for p in depuis_releve:
        jour = p.date_paiement or p.date
        for x in autres.get((p.bien_id, p.montant), []):
            if x.pk in vues or not jour - ecart <= (x.date_paiement or x.date) <= jour + ecart:
                continue
            vues.add(x.pk)
            origine = "dépense récurrente" if x.recurrence_id else "reprise FEC" if x.import_fec_id else "saisie à la main"
            montant = f"{p.montant:.2f}".replace(".", ",")
            lignes.append((f"doublon:{p.pk}:{x.pk}",
                           f"{p.bien.nom} – {x.fournisseur or x.libelle} {montant} € : payée le {jour:%d/%m/%Y} (relevé) et "
                           f"facture du {x.date:%d/%m/%Y} ({origine})"[:200], _a("piececomptable", x.pk)))
            break
    return lignes


ANNEES_SOLDES = 2  # années terminées contrôlées : les deux dernières


def _soldes_a_verifier(aujourdhui=None):
    """[(compte, contrôle, texte)] : comptes actifs dont le solde au 31/12 d'une année terminée (les deux dernières, à partir
    de « suivi à partir de l'année » du compte) n'est pas vérifié (solde de la banque inconnu, ou écart avec le calcul) et dont l'année n'est pas verrouillée. Une année
    vérifiée sans écart, ou verrouillée (contrôlée et close), ne ressort plus."""
    aujourdhui = aujourdhui or date.today()
    with memo_page.calcul():  # le contrôle de 2025 reprend celui de 2024 : calculé une seule fois
        return _soldes_a_verifier_calcul(aujourdhui)


def _soldes_a_verifier_calcul(aujourdhui):
    from . import soldes
    from .models import CompteBancaire

    resultat = []
    for compte in CompteBancaire.objects.filter(actif=True).select_related("proprietaire").order_by("proprietaire__nom", "nom"):
        for annee in range(aujourdhui.year - ANNEES_SOLDES, aujourdhui.year):
            if not compte.annee_suivie(annee):  # « suivi à partir de l'année » : les années d'avant ne sont pas reprises
                continue
            if not (soldes._a_des_donnees(compte, annee) or soldes.mouvements_saisis(compte, annee)):
                continue
            c = soldes.controle(compte, annee)
            if c.verrouille or c.comptable:  # année tenue par le comptable avant l'appli : rien à vérifier ici
                continue
            classe, texte = c.etat
            if classe == "ok" and c.point and c.point < date(annee, 12, 1):
                # solde juste à la date du dernier relevé importé, trop tôt pour valoir contrôle de fin d'année
                classe, texte = "todo", f"dernier solde de la banque au {c.point:%d/%m/%Y} : importez le relevé de décembre"
            if classe != "ok":
                resultat.append((compte, c, texte))
    return resultat


def soldes_fin_annee(aujourdhui=None):
    return [(f"solde:{compte.pk}:{c.annee}", f"{compte.nom} – 31/12/{c.annee} : {texte}",
             reverse("controle_solde", args=[compte.pk, c.annee])) for compte, c, texte in _soldes_a_verifier(aujourdhui)]


# (code, niveau, titre, explication, icône, fonction, module de droits nécessaire pour la voir)
CONTROLES = [
    ("bail_irl", BLOQUANT, "Baux sans IRL de référence", "La révision du loyer ne peut pas être calculée.", "irl", baux_sans_irl, "baux"),
    ("bail_locataire", BLOQUANT, "Baux sans locataire", "Le bail, les quittances et les relances ne peuvent pas être édités.", "personne",
     baux_sans_locataire, "baux"),
    ("lot_surface", BLOQUANT, "Logements sans surface", "Mention obligatoire dans le bail et l'annonce.", "surface", lots_sans_surface, "biens"),
    ("lot_dpe", BLOQUANT, "Logements sans DPE", "Classe énergie obligatoire dans le bail et l'annonce.", "dpe", lots_sans_dpe, "biens"),
    ("lot_dpe_expire", BLOQUANT, "Logements au DPE expiré", "Un DPE valable est obligatoire pour l'annonce et le bail : à refaire.",
     "dpe", lots_dpe_expire, "biens"),
    ("lot_interdit", BLOQUANT, "Logements interdits à la location (classe DPE)",
     "Selon la loi en vigueur, ni nouveau bail ni renouvellement : travaux ou nouveau DPE nécessaires.", "dpe", lots_location_interdite, "biens"),
    ("locataire_email", A_COMPLETER, "Locataires sans adresse e-mail", "Quittances et relances par mail impossibles.", "mail",
     locataires_sans_email, "locataires"),
    ("bail_depot", A_COMPLETER, "Baux avec un dépôt de garantie à 0 €", "À vérifier : dépôt non versé, ou montant non saisi ?", "depot",
     baux_depot_zero, "baux"),
    ("bail_pdl", A_COMPLETER, "Baux sans n° de compteur électrique (PDL)", "Repris dans l'état des lieux et utile au changement de locataire.",
     "eclair", baux_sans_pdl, "baux"),
    ("chaudiere", A_COMPLETER, "Chaudières sans date d'entretien", "Le rappel annuel de l'attestation part de cette date.", "chaudiere",
     chaudieres_sans_entretien, "biens"),
    ("conciergerie", A_COMPLETER, "Mois avec séjours sans facture de conciergerie",
     "La facture arrive vers le 5 du mois suivant : déposez-la pour la contrôler.", "facture", conciergerie_manquante, "compta"),
    ("booking", A_COMPLETER, "Mois sans séjour Booking", "Relevé des versements Booking pas encore importé ?", "booking",
     booking_manquant, "lcd"),
    ("lot_dpe_date", A_COMPLETER, "DPE sans date", "Saisissez la date ou le n° du DPE pour être prévenu avant la fin de validité.",
     "dpe", lots_dpe_sans_date, "biens"),
    ("pret_tableau", A_COMPLETER, "Prêts sans tableau de la banque", "L'échéancier est calculé : importez le tableau pour avoir les "
     "montants exacts.", "banque", prets_sans_tableau, "finances"),
    ("pret_partiel", A_COMPLETER, "Échéances de prêt prélevées en partie",
     "Provision insuffisante : la banque n'a prélevé qu'une partie de l'échéance. Le complément, quand il passe sur le "
     "relevé, se rattache à la même échéance (« une échéance de prêt ») et l'alerte disparaît. D'ici là, le reste est noté "
     "dû à la banque au bilan. Les frais d'impayé se saisissent en dépense.", "banque", echeances_prelevees_en_partie, "finances"),
    ("loyer_sans_reglement", BLOQUANT, "Loyers payés sans règlement reçu",
     "Un loyer n'est payé que par un paiement reçu (ou une remise) : à corriger.", "facture", loyers_payes_sans_reglement, "loyers"),
    ("historique", A_COMPLETER, "Loyers de l'historique pas encore repris",
     "Ces encaissements ne sont pas encore des paiements reçus : rattachez-les au bon bail.", "facture", historique_non_repris, "loyers"),
    ("avance", A_COMPLETER, "Avances non utilisées", "Trop-perçus gardés pour les loyers suivants : à imputer ou à rembourser.",
     "banque", avances_non_utilisees, "loyers"),
    ("bail_dates", A_COMPLETER, "Fins et débuts de bail à vérifier",
     "Deux baux qui se suivent sur un logement : bail précédent resté ouvert, dates qui se chevauchent, ou fin mise "
     "automatiquement la veille de l'entrée avec un loyer de quelques jours à payer. Corrigez la date de fin du bail "
     "précédent : les loyers d'après le départ sont retirés.", "personne", fins_et_debuts_de_bail, "baux"),
    ("releve_justif", A_COMPLETER, "Sorties du relevé sans justificatif",
     "Dépense ou facture rapprochée d'une ligne du relevé sans facture jointe : ouvrez la ligne et cliquez sur « 📎 Joindre "
     "la pièce ». Pas de facture (cas voulu) : « Ne pas contrôler », la date et la ligne restent notées.", "facture",
     releve_sans_justificatif, "compta"),
    ("depense_double", BLOQUANT, "Dépenses comptées deux fois (relevé + facture déjà là)",
     "Une ligne du relevé a créé une dépense alors que la même existait déjà (dépense récurrente comme la taxe foncière "
     "mensualisée, reprise FEC, saisie à la main) : même bien, même montant, à quelques jours près. Ouvrez la facture en "
     "trop et supprimez-la, ou « Ne pas contrôler » si ce sont bien deux dépenses.", "facture", depenses_en_double, "compta"),
    ("solde_fin_annee", BLOQUANT, "Soldes bancaires au 31/12 à vérifier",
     "Le solde de fin d'année d'un compte n'est pas encore comparé à celui de la banque, ou ne correspond pas : importez "
     "le relevé de décembre ou recopiez son solde, trouvez l'écart, puis verrouillez l'année.", "banque",
     soldes_fin_annee, "compta"),
]
NIVEAUX = [(BLOQUANT, "Bloquent un document"), (A_COMPLETER, "À compléter")]


def _ignores(code):
    from .models import ControleIgnore

    return set(ControleIgnore.objects.filter(code=code).values_list("cle", flat=True))


def pour_accueil():
    """Bloc « Comptabilité à faire » de l'accueil : (sorties sans justificatif, [(compte, contrôle, texte)] des soldes au
    31/12 à vérifier), lignes écartées (« Ne pas contrôler », « Ignorer ») retirées. Rangées par dossier dans dossiers."""
    ignores = _ignores("releve_justif")
    sorties = [l for l in _sorties_sans_justificatif() if f"ligne:{l.pk}" not in ignores]
    ignores = _ignores("solde_fin_annee")
    soldes = [(compte, c, texte) for compte, c, texte in _soldes_a_verifier() if f"solde:{compte.pk}:{c.annee}" not in ignores]
    return sorties, soldes


# ce qui est vérifié, dit court pour « Tout est bon »
SUJETS = {"bail_irl": "IRL des baux", "bail_locataire": "locataires des baux", "lot_surface": "surfaces", "lot_dpe": "DPE", "lot_dpe_expire": "validité des DPE",
          "lot_interdit": "classes DPE louables", "lot_dpe_date": "dates des DPE",
          "locataire_email": "e-mails des locataires", "bail_depot": "dépôts de garantie", "bail_pdl": "compteurs électriques",
          "chaudiere": "entretien des chaudières", "conciergerie": "factures de conciergerie", "booking": "imports Booking",
          "pret_tableau": "tableaux des prêts", "pret_partiel": "échéances de prêt prélevées", "loyer_sans_reglement": "règlements des loyers",
          "historique": "reprise de l'historique", "avance": "avances des locataires",
          "bail_dates": "fins et débuts de bail", "releve_justif": "justificatifs du relevé",
          "solde_fin_annee": "soldes bancaires au 31/12",
          "depense_double": "dépenses en double"}


def executer(user=None):
    """Résultat de tous les contrôles visibles par l'utilisateur, lignes écartées retirées."""
    from . import droits
    from .models import ControleIgnore

    acces = droits.niveaux(user) if user is not None else None
    ignores = {}
    for code, cle in ControleIgnore.objects.values_list("code", "cle"):
        ignores.setdefault(code, set()).add(cle)
    resultats = []
    for code, niveau, titre, explication, icone, fonction, module in CONTROLES:
        if acces is not None and not acces.get(module):
            continue
        lignes = [{"cle": c, "libelle": l, "url": u} for c, l, u in fonction() if c not in ignores.get(code, set())]
        resultats.append({"code": code, "niveau": niveau, "titre": titre, "sujet": SUJETS.get(code, titre), "explication": explication, "icone": icone,
                          "lignes": lignes, "nombre": len(lignes), "ignores": len(ignores.get(code, ()))})
    return resultats


DUREE_PASTILLE = 15 * 60  # recalcul au plus tous les quarts d'heure, et tout de suite après une modification


def _cle_cache(user):
    from django.core.cache import cache

    return f"controles:{cache.get('controles:generation', 0)}:{getattr(user, 'pk', None) or 'tous'}"


def memoriser(user, resultats):
    """Garde le nombre de contrôles à traiter : la pastille du menu ne refait pas tous les contrôles à chaque page."""
    from django.core.cache import cache

    n = sum(1 for r in resultats if r["nombre"])
    cache.set(_cle_cache(user), n, DUREE_PASTILLE)
    return n


def oublier(user=None):
    """Sans utilisateur : la pastille de tout le monde sera recalculée à la prochaine page."""
    from django.core.cache import cache

    if user is None:
        try:
            cache.incr("controles:generation")
        except ValueError:
            cache.set("controles:generation", 1, None)
    else:
        cache.delete(_cle_cache(user))


class OublierApresModificationMiddleware:
    """Après un enregistrement (formulaire envoyé), la pastille des contrôles est recalculée à la page suivante."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.method == "POST" and response.status_code < 400:
            oublier()
        return response


def nombre_a_traiter(user=None):
    """Pastille du menu : nombre de contrôles qui ont au moins une ligne (recalculé au plus toutes les 2 minutes)."""
    from django.core.cache import cache

    n = cache.get(_cle_cache(user))
    return memoriser(user, executer(user)) if n is None else n
