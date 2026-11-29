"""Réduction temporaire saisie alors que le locataire a déjà versé le loyer réduit : le mois ne doit plus rester impayé."""
import importlib
from datetime import date
from decimal import Decimal

from django.test import TestCase

from .models import Bail, Bien, Echeance, Locataire, Lot, Paiement, Proprietaire
from .relances import baux_en_impaye


class ReductionApresPaiementTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI C", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Chazay", adresse="1 rue", code_postal="69380", ville="Chazay")
        self.bail = Bail.objects.create(lot=Lot.objects.create(bien=bien, designation="Chazay"), type=Bail.Type.NU,
                                        date_debut=date(2025, 1, 1), loyer_hc=Decimal("650"), charges=Decimal("50"), jour_echeance=1)
        self.bail.locataires.add(Locataire.objects.create(nom="BOUVET"))
        for m in (8, 9, 10):
            Echeance.generer_pour_mois(date(2026, m, 1))
        self.sept = self.bail.echeances.get(periode=date(2026, 9, 1))

    def reduire(self):
        self.bail.reduction_montant, self.bail.reduction_debut, self.bail.reduction_fin = Decimal("50"), date(2026, 9, 1), date(2026, 9, 30)
        self.bail.save()
        self.sept.refresh_from_db()

    def test_loyer_paye_du_montant_reduit_devient_solde(self):
        Paiement.recu(echeance=self.sept, date=date(2026, 9, 3), montant=Decimal("650"))
        self.sept.refresh_from_db()
        self.assertEqual(self.sept.statut, Echeance.Statut.PARTIEL)
        self.reduire()
        self.assertEqual(self.sept.loyer_hc, Decimal("600.00"))
        self.assertEqual(self.sept.statut, Echeance.Statut.PAYE)
        self.assertEqual(self.sept.reste_du, 0)
        mois_impayes = [e.periode for x in baux_en_impaye() for e, _ in x["lignes"]]
        self.assertNotIn(date(2026, 9, 1), mois_impayes)  # plus de « Sep 2026 – 50 € » dans les relances
        self.assertIn(date(2026, 8, 1), mois_impayes)

    def test_loyer_non_paye_et_autres_mois(self):
        self.reduire()
        self.assertEqual(self.sept.reste_du, Decimal("650.00"))
        self.assertEqual(self.bail.echeances.get(periode=date(2026, 10, 1)).loyer_hc, Decimal("650"))

    def test_loyer_deja_solde_ou_corrige_a_la_main_inchange(self):
        Paiement.recu(echeance=self.sept, date=date(2026, 9, 3), montant=Decimal("700"))
        aout = self.bail.echeances.get(periode=date(2026, 8, 1))
        self.bail.reduction_montant, self.bail.reduction_debut, self.bail.reduction_fin = Decimal("50"), date(2026, 8, 1), date(2026, 9, 30)
        Echeance.objects.filter(pk=aout.pk).update(ajustee=True, loyer_hc=Decimal("640"))
        self.bail.save()
        self.sept.refresh_from_db()
        aout.refresh_from_db()
        self.assertEqual(self.sept.loyer_hc, Decimal("650"))  # déjà soldé : pas de trop-perçu inventé
        self.assertEqual(aout.loyer_hc, Decimal("640"))  # corrigé à la main : on n'y touche pas

    def test_reduction_retiree_remet_le_loyer(self):
        Paiement.recu(echeance=self.sept, date=date(2026, 9, 3), montant=Decimal("600"))
        self.reduire()
        self.bail.reduction_montant = self.bail.reduction_debut = self.bail.reduction_fin = None
        self.bail.save()
        self.sept.refresh_from_db()
        self.assertEqual(self.sept.loyer_hc, Decimal("650"))
        self.assertEqual(self.sept.statut, Echeance.Statut.PARTIEL)

    def test_mise_a_jour_recalcule_les_donnees_existantes(self):
        Paiement.recu(echeance=self.sept, date=date(2026, 9, 3), montant=Decimal("650"))
        # réduction enregistrée sans recalcul (comme avant la correction)
        Bail.objects.filter(pk=self.bail.pk).update(reduction_montant=Decimal("50"), reduction_debut=date(2026, 9, 1),
                                                    reduction_fin=date(2026, 9, 30))
        migration = importlib.import_module("patrimoine.migrations.0093_reduction_loyers_payes_en_partie")
        migration.recalculer(None, None)
        self.sept.refresh_from_db()
        self.assertEqual(self.sept.statut, Echeance.Statut.PAYE)
        self.assertEqual(self.bail.echeances.get(periode=date(2026, 10, 1)).loyer_hc, Decimal("650"))
