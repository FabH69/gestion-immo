"""Retenue sur le dépôt de garantie : rendu + retenue = dépôt détenu, le compte de dépôt (165) est soldé.

Où va l'argent retenu :
- loyers ou charges impayés : la retenue paie les loyers dus (paiement « Retenue sur le dépôt de garantie »), c'est donc
  une recette de loyer (706 en LMNP / société, loyers encaissés ligne 1 de la 2072 / 211 de la 2044) ;
- dégradations, remise en état : indemnité du locataire, produit « Retenue sur dépôt de garantie » (compte 758, autres
  produits de gestion courante) en LMNP / société, recette diverse (ligne 3 de la 2072 / 213 de la 2044) en location nue.
  Les travaux de remise en état, eux, restent des charges.
"""
from decimal import Decimal

from .models import Echeance, MouvementDepot, PieceComptable, Versement
from .models.loyers import ModePaiement

ZERO = Decimal(0)
IMPAYES, DEGRADATIONS, LES_DEUX = "impayes", "degradations", "les_deux"
CHOIX = [(DEGRADATIONS, "Dégradations, remise en état"), (IMPAYES, "Loyers ou charges impayés"),
         (LES_DEUX, "Les deux : les impayés d'abord, le reste en dégradations")]


def impayes(bail):
    """Total encore dû sur les loyers et régularisations du bail."""
    return sum((max(e.reste_du, ZERO) for e in bail.echeances.exclude(statut=Echeance.Statut.PAYE)), ZERO)


def repartition(bail, montant, pour):
    """(part impayés, part dégradations) de la retenue."""
    montant = montant or ZERO
    if pour == IMPAYES:
        return montant, ZERO
    if pour == LES_DEUX:
        part = min(montant, impayes(bail))
        return part, montant - part
    return ZERO, montant


def erreur(bail, montant, pour, motif):
    """Message d'erreur, ou None si la retenue peut s'enregistrer."""
    if not montant:
        return None
    if not pour:
        return "Indiquez pour quoi le dépôt est retenu (impayés ou dégradations)."
    du = impayes(bail)
    if pour == IMPAYES and montant > du:
        return (f"La retenue ({montant} €) dépasse les loyers et charges impayés ({du} €) : choisissez « Les deux » pour "
                "mettre le reste en dégradations.")
    if repartition(bail, montant, pour)[1] and not (motif or "").strip():
        return "Indiquez le motif de la retenue pour dégradations (obligatoire pour la justifier : devis ou facture)."
    return None


def _codification(bien):
    if bien.comptabilite in ("lmnp", "societe"):
        return {"rubrique": "retenue_depot"}
    if bien.est_maison:
        return None
    return {"ligne": PieceComptable.Ligne.L3}


def enregistrer(bail, date, montant, pour, motif="", mode=ModePaiement.VIREMENT, restitution=None):
    """Crée la ou les retenues (impayés, dégradations) et leur effet en compta ; renvoie la liste des mouvements."""
    part_impayes, part_degats = repartition(bail, montant, pour)
    locataires = ", ".join(str(x) for x in bail.locataires.all()) or str(bail.lot)
    mouvements = []
    if part_impayes:
        v = Versement.objects.create(bail=bail, date=date, montant=part_impayes, mode=ModePaiement.DEPOT,
                                     notes="Retenue sur le dépôt de garantie")
        v.repartir(Versement.repartition_proposee(bail, part_impayes))
        mouvements.append(MouvementDepot.objects.create(
            bail=bail, type=MouvementDepot.Type.RETENUE, date=date, montant=part_impayes, mode=mode, versement=v,
            motif_retenue=IMPAYES, restitution=restitution, justification="Loyers ou charges impayés"))
    if part_degats:
        piece = None
        codif = _codification(bail.lot.bien)
        if codif:
            piece = PieceComptable.objects.create(
                bien=bail.lot.bien, date=date, date_paiement=date, fournisseur=locataires[:150],
                libelle=f"Retenue sur dépôt de garantie : {motif}"[:200], montant=part_degats,
                notes=f"Retenue sur le dépôt de garantie de {bail.lot} (dégradations, remise en état)", **codif)
        mouvements.append(MouvementDepot.objects.create(
            bail=bail, type=MouvementDepot.Type.RETENUE, date=date, montant=part_degats, mode=mode, piece=piece,
            motif_retenue=DEGRADATIONS, restitution=restitution, justification=(motif or "Dégradations")[:255]))
    return mouvements


def texte(mouvements):
    """« 300,00 € retenus pour impayés (loyers payés), 150,00 € pour dégradations (produit en compta) »."""
    from .fiches import eur

    morceaux = []
    for m in mouvements:
        if m.motif_retenue == IMPAYES:
            morceaux.append(f"{eur(m.montant)} retenu pour impayés (loyers dus payés)")
        else:
            ou = " (produit en compta)" if m.piece_id else ""
            morceaux.append(f"{eur(m.montant)} retenu pour dégradations : {m.justification}{ou}")
    return ", ".join(morceaux)
