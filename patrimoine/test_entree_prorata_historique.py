"""Chazay : Mme Picot entre le 03/11/2025 (700 € CC, novembre au prorata : 653,34 €). L'ancien suivi n'a qu'un montant
pour le logement en novembre : 653,33 €, tout payé par elle. L'ancien bail se termine la veille (02/11/2025) : la reprise
donnait d'abord 46,67 € au locataire sortant (2 jours) et seulement 606,66 € à Mme Picot, d'où 46,67 € d'impayé fictif."""
from datetime import date
from decimal import Decimal as D

from django.test import TestCase

from .models import Bail, Bien, EncaissementHistorique, Echeance, Locataire, Lot, Paiement, Proprietaire, Versement
from .reprise_historique import NOTE, convertir, reconstruire


class EntreeAuProrataHistoriqueTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI C", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Chazay", adresse="1 rue", code_postal="69380", ville="Chazay")
        self.lot = Lot.objects.create(bien=bien, designation="Chazay")
        self.ancien = Bail.objects.create(lot=self.lot, type=Bail.Type.MEUBLE, date_debut=date(2024, 11, 1),
                                          loyer_hc=D("650"), charges=D("50"), jour_echeance=5)
        self.ancien.locataires.add(Locataire.objects.create(nom="ANCIEN"))
        self.picot = Bail.objects.create(lot=self.lot, type=Bail.Type.MEUBLE, date_debut=date(2025, 11, 3),
                                         loyer_hc=D("650"), charges=D("50"), jour_echeance=5)
        self.picot.locataires.add(Locataire.objects.create(nom="PICOT", prenom="Cindy"))
        self.ancien.refresh_from_db()
        self.assertEqual(self.ancien.date_fin, date(2025, 11, 2))  # fermé la veille de l'entrée
        for m, montant in [(10, "700"), (11, "653.33"), (12, "700")]:
            EncaissementHistorique.objects.create(lot=self.lot, mois=date(2025, m, 1), montant=D(montant))

    def novembre_picot(self):
        return self.picot.echeances.get(periode=date(2025, 11, 1), nature=Echeance.Nature.LOYER)

    def verifier(self):
        nov = self.novembre_picot()
        self.assertEqual(nov.total, D("653.34"))  # 28 jours sur 30
        self.assertEqual(nov.montant_paye, D("653.33"))
        self.assertEqual(nov.statut, Echeance.Statut.PAYE)  # 0,01 € d'arrondi soldé
        self.assertEqual(nov.reste_du, 0)
        self.assertFalse(Paiement.objects.filter(echeance__bail=self.ancien, echeance__periode=date(2025, 11, 1)).exists())
        self.assertEqual(self.picot.echeances.get(periode=date(2025, 12, 1)).statut, Echeance.Statut.PAYE)

    def test_reprise_mois_entree_tout_au_nouveau(self):
        convertir(aujourdhui=date(2026, 1, 15))
        self.verifier()

    def ancienne_reprise(self):
        # ancienne reprise : 46,67 € au sortant, 606,66 € à Mme Picot
        convertir(aujourdhui=date(2026, 1, 15))
        nov = self.novembre_picot()
        v = nov.paiements.get().versement
        nov.paiements.all().delete()
        nov.remise, nov.motif_remise = 0, ""
        nov.save()
        v.montant = D("606.66")
        v.save()
        Paiement.objects.create(echeance=nov, versement=v, date=v.date, montant=D("606.66"))
        e = Echeance.objects.create(bail=self.ancien, periode=date(2025, 11, 1), loyer_hc=D("43.33"), charges=D("3.33"),
                                    date_exigibilite=date(2025, 11, 5))
        sortant = Versement.objects.create(bail=self.ancien, date=v.date, montant=D("46.67"), notes=NOTE)
        Paiement.objects.create(echeance=e, versement=sortant, date=v.date, montant=D("46.67"))
        self.assertEqual(self.novembre_picot().reste_du, D("46.68"))

    def test_reconstruire_corrige_ancienne_reprise(self):
        self.ancienne_reprise()
        reconstruire(aujourdhui=date(2026, 1, 15), lots=[self.lot])
        self.verifier()

    def test_mise_a_jour_corrige_la_base(self):
        import importlib

        self.ancienne_reprise()
        importlib.import_module("patrimoine.migrations.0095_mois_entree_historique").refaire(None, None)
        self.verifier()
        # le locataire précédent est parti le 30/10/2025 : plus de loyer de novembre (2 jours) à payer chez lui
        self.ancien.refresh_from_db()
        self.assertEqual(self.ancien.date_fin, date(2025, 10, 30))
        self.assertFalse(self.ancien.echeances.filter(periode=date(2025, 11, 1)).exists())
        self.assertEqual(self.ancien.echeances.get(periode=date(2025, 10, 1)).statut, Echeance.Statut.PAYE)


class FinsEtDebutsDeBailTests(TestCase):
    """Contrôle « Fins et débuts de bail à vérifier »."""

    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI C", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Chazay", adresse="1 rue", code_postal="69380", ville="Chazay")
        self.lot = Lot.objects.create(bien=bien, designation="Chazay")
        self.ancien = Bail.objects.create(lot=self.lot, type=Bail.Type.MEUBLE, date_debut=date(2024, 11, 1),
                                          loyer_hc=D("650"), charges=D("50"), jour_echeance=5)
        self.ancien.locataires.add(Locataire.objects.create(nom="ANCIEN"))

    def lignes(self):
        from .controles import fins_et_debuts_de_bail

        return [libelle for _, libelle, _ in fins_et_debuts_de_bail()]

    def nouveau(self, debut):
        b = Bail.objects.create(lot=self.lot, type=Bail.Type.MEUBLE, date_debut=debut, loyer_hc=D("650"), charges=D("50"), jour_echeance=5)
        b.locataires.add(Locataire.objects.create(nom="PICOT", prenom="Cindy"))
        return b

    def test_fin_la_veille_avec_loyer_de_quelques_jours(self):
        Echeance.generer_pour_mois(date(2025, 11, 1))
        self.nouveau(date(2025, 11, 3))  # ferme l'ancien bail au 02/11/2025
        lignes = self.lignes()
        self.assertEqual(len(lignes), 1)
        self.assertIn("ANCIEN : fin le 02/11/2025, veille de l'entrée de Cindy PICOT le 03/11/2025", lignes[0])
        self.assertIn("46,66 € de loyer pour 2 jour(s) encore à payer", lignes[0])
        self.ancien.refresh_from_db()
        self.ancien.date_fin = date(2025, 10, 30)
        self.ancien.save()  # vraie date de départ : le loyer de novembre est retiré
        self.assertFalse(self.ancien.echeances.filter(periode=date(2025, 11, 1)).exists())
        self.assertEqual(self.lignes(), [])

    def test_fin_de_mois_la_veille_rien_a_signaler(self):
        self.nouveau(date(2025, 11, 1))
        self.assertEqual(self.lignes(), [])

    def test_baux_qui_se_chevauchent_ou_ouvert(self):
        self.ancien.date_fin, self.ancien.actif = date(2025, 11, 10), False
        self.ancien.save()
        futur = self.nouveau(date(2025, 11, 3))
        self.assertIn("fin le 10/11/2025, après l'entrée de Cindy PICOT le 03/11/2025", self.lignes()[0])
        self.ancien.date_fin = None
        self.ancien.save()
        self.assertIn("pas de date de fin, malgré l'entrée", self.lignes()[0])
        futur.delete()
        self.assertEqual(self.lignes(), [])
