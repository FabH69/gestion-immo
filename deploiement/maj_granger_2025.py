# Reprise ponctuelle (2026-12-10, demandée par Fabien) : virements GRANGER de 83 € de 2025 (garage de Saint-Genis, vendu)
# validés avant la création du bail de régularisation du 01/01/2025 au 31/08/2025 (migration 0141) : ils ne réglaient
# pas ses loyers, qui restaient en retard. Chaque virement est remis sur le loyer du mois de sa date (03/01 → janvier…),
# y compris celui de juillet resté « Ignorée ». Une ligne déjà sur le bon loyer n'est pas touchée ; une ligne reliée à un
# paiement saisi à la main (pas créé par le relevé) est seulement signalée. Si une ligne est bloquée (saisie 2025
# verrouillée), le script s'arrête en erreur et sera retenté à la prochaine mise à jour.
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Q

from patrimoine import rapprochement, soldes
from patrimoine.models import Bail, LigneReleve, Paiement


def _maj_granger_2025():
    bail = Bail.objects.filter(date_debut=date(2025, 1, 1), date_fin=date(2025, 8, 31),
                               locataires__nom__iexact="GRANGER").distinct().first()
    if bail is None:
        print("    GRANGER 2025 : bail de régularisation introuvable, rien fait.")
        return
    lignes = (LigneReleve.objects.filter(date__range=(date(2025, 1, 1), date(2025, 8, 31)), montant=Decimal("83"))
              .filter(Q(libelle__icontains="granger") | Q(detail__icontains="granger")).order_by("date"))
    bloque, vus = False, set()
    for ligne in lignes:
        mois = ligne.date.replace(day=1)
        nom = f"GRANGER {ligne.date:%d/%m/%Y}"
        if mois in vus:
            print(f"    {nom} : deuxième virement du mois, laissé tel quel.")
            continue
        vus.add(mois)
        if ligne.versement_id and Paiement.objects.filter(versement_id=ligne.versement_id, echeance__bail=bail,
                                                          echeance__periode=mois).exists():
            print(f"    {nom} : déjà sur le loyer {mois:%m/%Y}.")
            continue
        if ligne.versement_id and not ligne.cree:
            print(f"    {nom} : relié à un paiement saisi à la main sur {ligne.versement.bail}, rien fait (à vérifier).")
            continue
        p, erreur = rapprochement.loyers_des_mois(ligne, bail, f"{mois:%Y-%m}", f"{mois:%Y-%m}")
        if p is None:
            print(f"    {nom} : {erreur} Rien fait.")
            continue
        try:
            with transaction.atomic():
                if ligne.statut != LigneReleve.Statut.A_TRAITER:
                    ligne = rapprochement.derapprocher(ligne)
                rapprochement.appliquer(ligne, p)
            print(f"    {nom} : {p.titre}.")
        except soldes.AnneeVerrouillee as e:
            bloque = True
            print(f"    {nom} : bloqué ({e}).")
    if not lignes:
        print("    GRANGER 2025 : aucune ligne de 83 € trouvée sur les relevés.")
    if bloque:
        raise SystemExit(1)


_maj_granger_2025()
