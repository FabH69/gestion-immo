# Reprise ponctuelle, suite (2026-12-10, demandée par Fabien) : après maj_granger_2025.py, les loyers GRANGER de janvier,
# février et août 2025 du bail de régularisation (garage de Saint-Genis) restaient non payés.
#   - Un virement relié à un paiement saisi à la main (pas créé par le relevé), sur un autre bail du garage, est déplacé
#     sur le bail de régularisation et affecté au loyer de son mois.
#   - Les virements sont affectés dans l'ordre des dates, un mois chacun : un 2e virement dans le même mois (ex. 31/07)
#     règle le mois suivant (août).
#   - Les loyers 2025 d'un autre bail du garage (janvier à août), sans aucun paiement, sont supprimés : le bail de
#     régularisation couvre ces mois.
# Lancé une seule fois par deploiement/installer_pythonanywhere.sh ; relancé, il ne change rien. Saisie 2025 verrouillée :
# rien n'est fait, message, et il sera retenté à la prochaine mise à jour.
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Q

from patrimoine import rapprochement
from patrimoine.models import Bail, Echeance, LigneReleve, Paiement, Versement

DEBUT, FIN = date(2025, 1, 1), date(2025, 8, 1)


def _mois_suivant(d):
    return date(d.year + d.month // 12, d.month % 12 + 1, 1)


def _regler(v, e):
    """Le paiement reçu v ne règle plus que le loyer e (en entier)."""
    v.paiements.exclude(echeance=e).delete()
    if not v.paiements.exists():
        Paiement.objects.create(echeance=e, versement=v, date=v.date, montant=min(v.montant, e.total), mode=v.mode,
                                notes=v.notes[:255])


def _maj_granger_2025_suite():
    bail = Bail.objects.filter(date_debut=date(2025, 1, 1), date_fin=date(2025, 8, 31),
                               locataires__nom__iexact="GRANGER").distinct().first()
    if bail is None:
        print("    GRANGER 2025 (suite) : bail de régularisation introuvable, rien fait.")
        return
    motif = rapprochement._verrou([bail.lot.bien], 2025)
    if motif:
        print(f"    GRANGER 2025 (suite) : saisie 2025 bloquée ({motif}). Rien fait, retenté à la prochaine mise à jour.")
        raise SystemExit(1)
    loyers = {e.periode: e for e in bail.echeances.filter(nature=Echeance.Nature.LOYER)}
    lignes = (LigneReleve.objects.filter(date__range=(date(2025, 1, 1), date(2025, 8, 31)), montant=Decimal("83"))
              .filter(Q(libelle__icontains="granger") | Q(detail__icontains="granger")).order_by("date", "pk"))
    with transaction.atomic():
        mois = None
        for ligne in lignes:
            mois = max(ligne.date.replace(day=1), _mois_suivant(mois)) if mois else ligne.date.replace(day=1)
            nom = f"GRANGER {ligne.date:%d/%m/%Y}"
            e = loyers.get(mois)
            if e is None:
                print(f"    {nom} : pas de loyer {mois:%m/%Y} sur le bail de régularisation, rien fait.")
                continue
            v = ligne.versement
            if v is None or ligne.statut != LigneReleve.Statut.RAPPROCHEE or ligne.nature != "loyer":
                p, erreur = rapprochement.loyers_des_mois(ligne, bail, f"{mois:%Y-%m}", f"{mois:%Y-%m}")
                if p is None:
                    print(f"    {nom} : {erreur} Rien fait.")
                    continue
                if ligne.statut != LigneReleve.Statut.A_TRAITER:
                    ligne = rapprochement.derapprocher(ligne)
                rapprochement.appliquer(ligne, p)
                print(f"    {nom} : validée sur le loyer {mois:%m/%Y}.")
                continue
            if v.bail_id != bail.pk:
                if v.bail.lot_id != bail.lot_id:
                    print(f"    {nom} : reliée à un paiement sur {v.bail}, autre lot : rien fait (à vérifier).")
                    continue
                v.bail = bail
                v.save(update_fields=["bail"])
            if list(v.paiements.values_list("echeance_id", flat=True)) == [e.pk]:
                print(f"    {nom} : déjà sur le loyer {mois:%m/%Y}.")
                continue
            _regler(v, e)
            print(f"    {nom} : paiement remis sur le loyer {mois:%m/%Y}.")
        if mois is None or mois < FIN:
            print(f"    GRANGER 2025 (suite) : pas de virement pour {'tous les mois' if mois is None else 'les mois après ' + format(mois, '%m/%Y')}.")
        for e in Echeance.objects.filter(bail__lot=bail.lot, periode__range=(DEBUT, FIN)).exclude(bail=bail):
            if not e.paiements.exists():
                print(f"    Loyer {e.periode:%m/%Y} de l'autre bail du garage ({e.bail}) supprimé : sans paiement, en double.")
                e.delete()
            else:
                print(f"    Loyer {e.periode:%m/%Y} de l'autre bail du garage ({e.bail}) payé : gardé (à vérifier).")


_maj_granger_2025_suite()
