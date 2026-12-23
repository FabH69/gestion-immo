"""Revue des comptes : corrections faites depuis le détail d'une case, sans repasser par les listes.

- Supprimer une facture en double (même bien, même montant, à quelques jours près). Si la facture supprimée est reliée
  au relevé de banque et que son double ne l'est pas, la ligne du relevé passe sur le double : elle reste rapprochée.
- Changer le bien d'une facture (même famille de codification : 2072/2044, LMNP/société ou maison).
- Supprimer un paiement de loyer enregistré deux fois.

Les verrous sont toujours respectés : année clôturée, déclaration faite ou « Bloquer la saisie » du bien (celui de la
facture et le bien visé), exercice verrouillé du compte bancaire qui l'a payée (mode relevé ou mode saisie).
"""
import copy
from datetime import timedelta

from django.db import transaction

from . import soldes
from .models import Bien, LigneReleve, PieceComptable, Versement
from .rapprochement import _verrou, famille_depense, lignes_de_la_facture

DOUBLON_JOURS = 20  # comme le contrôle « Dépenses comptées deux fois »
DOUBLON_JOURS_LOYER = 10  # deux loyers du même montant à un mois d'écart ne sont pas un doublon


class Refus(Exception):
    pass


# --- verrous -----------------------------------------------------------------------------------------------------------
def _verrou_compte(compte_id, jour):
    try:
        soldes.verifier(compte_id, jour)
    except soldes.AnneeVerrouillee as e:
        return str(e)
    return None


def _verrou_saisie(bien_id, jour):
    ex = soldes.verrou_saisie_bien(bien_id, jour) if bien_id and jour else None
    return f"{ex.motif} : pour modifier, {ex.comment_debloquer}." if ex else None


def verrou_piece(piece, vers=None):
    """Pourquoi la facture ne peut pas être corrigée (ou passée sur le bien « vers »), None sinon."""
    jour = piece.date_paiement or piece.date
    for x in lignes_de_la_facture(piece):
        if x.est_verrouillee():
            return f"{x.motif_verrou()}. {x.comment_deverrouiller()}"
    for l in piece.lignes_releve.all():
        motif = _verrou_compte(l.compte_id, l.date)
        if motif:
            return motif
    motif = _verrou_saisie(piece.bien_id, jour)
    if motif or vers is None:
        return motif
    cible = copy.copy(piece)
    cible.bien = vers
    motif = cible.motif_verrou()
    if motif:
        return f"{motif} ({vers.nom}). {cible.comment_deverrouiller()}"
    return _verrou_saisie(vers.pk, jour)


def verrou_versement(v):
    """Pourquoi le paiement reçu ne peut pas être supprimé : saisie de l'année verrouillée pour le bien (déclaration
    faite, saisie bloquée) ou exercice du compte bancaire verrouillé."""
    bien = v.bail.lot.bien
    motif = _verrou([bien], v.date.year)
    if motif:
        return motif
    for l in v.lignes_releve.all():
        motif = _verrou_compte(l.compte_id, l.date)
        if motif:
            return motif
    return _verrou_saisie(bien.pk, v.date)


# --- doublons ----------------------------------------------------------------------------------------------------------
def _jour(p):
    return p.date_paiement or p.date


def doublons_pieces(pieces):
    """{pk: pièce jumelle} : factures du même bien et du même montant, à 20 jours près (hors parts d'une même facture)."""
    res = {}
    par_cle = {}
    for p in pieces:
        if p.montant and _jour(p):
            par_cle.setdefault((p.bien_id, p.montant), []).append(p)
    for groupe in par_cle.values():
        for p in groupe:
            for x in groupe:
                if x.pk == p.pk or (x.piece_mere_id or x.pk) == (p.piece_mere_id or p.pk):
                    continue
                if abs((_jour(x) - _jour(p)).days) <= DOUBLON_JOURS:
                    res[p.pk] = x
                    break
    return res


def jumelle(piece):
    """Double de la facture dans toute la base (pas seulement la case affichée), pas encore relié au relevé."""
    jour = _jour(piece)
    if not jour or not piece.montant:
        return None
    reliees = LigneReleve.objects.exclude(piece=None).values("piece_id")
    candidats = PieceComptable.objects.filter(bien_id=piece.bien_id, montant=piece.montant, piece_mere=None) \
        .exclude(pk=piece.pk).exclude(pk__in=reliees).exclude(date=None)
    candidats = [x for x in candidats if abs((_jour(x) - jour).days) <= DOUBLON_JOURS]
    return min(candidats, key=lambda x: (abs((_jour(x) - jour).days), x.pk)) if candidats else None


def doublons_versements(lignes):
    """{versement_id: id du double} : même bail, même montant, à 10 jours près."""
    res = {}
    vus = [l for l in lignes if l.get("versement_id")]
    for a in vus:
        for b in vus:
            if a["versement_id"] != b["versement_id"] and a["bail_id"] == b["bail_id"] and a["montant"] == b["montant"] \
                    and abs((a["date"] - b["date"]).days) <= DOUBLON_JOURS_LOYER:
                res[a["versement_id"]] = b["versement_id"]
                break
    return res


# --- choix du bien -----------------------------------------------------------------------------------------------------
def biens_possibles(piece, annee):
    """Biens sur lesquels la facture peut passer : même famille de codification, pas vendus avant l'année."""
    if not piece.bien_id:
        return []
    famille = famille_depense(piece.bien)
    return [b for b in Bien.objects.exclude(pk=piece.bien_id).select_related("proprietaire").order_by("nom")
            if famille_depense(b) == famille and (not b.vendu or not b.date_vente or b.date_vente.year >= annee)]


# --- actions -----------------------------------------------------------------------------------------------------------
@transaction.atomic
def changer_bien(piece, bien):
    """Passe la facture (cette ligne seulement, si elle est une part d'une facture scindée) sur un autre bien."""
    if piece.bien_id == bien.pk:
        raise Refus("La facture est déjà sur ce bien.")
    if famille_depense(piece.bien) != famille_depense(bien):
        raise Refus(f"{bien.nom} ne se déclare pas de la même façon (2072/2044, LMNP/société ou maison) : "
                    "ouvrez la facture pour la recoder.")
    motif = verrou_piece(piece, bien)
    if motif:
        raise Refus(motif)
    ancien = piece.bien.nom
    piece.bien = bien
    piece.save(update_fields=["bien"])
    return f"Facture « {piece.fournisseur or piece.libelle} » passée de {ancien} à {bien.nom}."


@transaction.atomic
def supprimer_piece(piece):
    """Supprime la facture en double (toute la facture si elle est scindée). Reliée au relevé : la ligne du relevé
    passe sur son double, s'il existe et n'est pas lui-même relié ; sinon la suppression est refusée."""
    motif = verrou_piece(piece)
    if motif:
        raise Refus(motif)
    mere = piece.piece_mere or piece
    toutes = lignes_de_la_facture(mere)
    lignes = list(LigneReleve.objects.filter(piece__in=toutes))
    message = f"Facture « {mere.fournisseur or mere.libelle} » du {_jour(mere):%d/%m/%Y} supprimée"
    if lignes:
        double = jumelle(mere)
        if double is None:
            raise Refus("Cette facture est reliée au relevé de banque et aucun double non relié n'a été trouvé : "
                        "c'est sans doute l'autre facture qu'il faut supprimer, ou défaites la ligne dans le relevé.")
        motif = verrou_piece(double)
        if motif:
            raise Refus(motif)
        for l in lignes:
            l.date_paiement_avant, l.piece, l.cree = double.date_paiement, double, False
            l.save(update_fields=["piece", "cree", "date_paiement_avant"])
        double.date_paiement = lignes[0].date
        double.save(update_fields=["date_paiement"])
        message += f" ; la ligne du relevé du {lignes[0].date:%d/%m/%Y} est maintenant reliée à la facture du {double.date:%d/%m/%Y}"
    mere.delete()  # ses parts partent avec elle (piece_mere CASCADE)
    return message + "."


@transaction.atomic
def supprimer_versement(v):
    """Supprime un paiement de loyer enregistré deux fois : ses parts partent avec lui, les loyers sont recalculés.
    Un paiement venu du relevé de banque n'est pas supprimé ici (il faut supprimer l'autre, ou défaire la ligne)."""
    motif = verrou_versement(v)
    if motif:
        raise Refus(motif)
    if v.lignes_releve.exists():
        raise Refus("Ce paiement vient du relevé de banque : supprimez plutôt l'autre paiement, ou défaites la ligne dans le relevé.")
    if v.mouvements_depot.exists():
        raise Refus("Ce paiement comprend un dépôt de garantie : ouvrez-le pour le corriger.")
    texte = f"Paiement de {v.montant} € du {v.date:%d/%m/%Y} supprimé ({v.bail.lot})."
    v.delete()
    return texte


def trouver_versement(pk):
    return Versement.objects.select_related("bail__lot__bien").filter(pk=pk).first()
