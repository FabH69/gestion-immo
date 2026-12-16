from datetime import date
from decimal import Decimal as D
from django.test import TestCase
from patrimoine.models import Proprietaire, Bail, Bien, Echeance, Locataire, Lot, Paiement
from patrimoine.annexe2072 import loyers_detailles

class LoyersSansChargesBellivier(TestCase):
    """Loyers 2026 de Bellivier découpés 570 € + charges : la 2072 affichait 570 € ; la reprise remet tout en loyer."""
    def test_reprise(self):
        proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Vaugneray", adresse="1 rue", code_postal="69670", ville="Vaugneray")
        lot = Lot.objects.create(bien=bien, designation="Appartement")
        bail = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2022, 7, 23), loyer_hc=D("590"), charges=D("0"), jour_echeance=1)
        bail.locataires.add(Locataire.objects.create(nom="BELLIVIER", prenom="Yan"))
        Echeance.objects.filter(bail=bail).delete()
        for m, c in ((1, 14), (8, 20)):
            e = Echeance.objects.create(bail=bail, periode=date(2026, m, 1), loyer_hc=570, charges=c, date_exigibilite=date(2026, m, 1))
            Paiement.recu(e, date(2026, m, 1), 570 + c)
        self.assertEqual([l["montant"] for l in loyers_detailles(bien, 2026)], [570, 570])
        exec(open("deploiement/maj_bellivier_charges_2026.py", encoding="utf-8").read(), {})
        self.assertEqual([l["montant"] for l in loyers_detailles(bien, 2026)], [584, 590])
        self.assertEqual(set(Echeance.objects.filter(bail=bail).values_list("statut", flat=True)), {"paye"})
