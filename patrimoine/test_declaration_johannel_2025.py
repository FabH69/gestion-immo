"""Garage Saint Pierre, M. JOHANNEL, 2025 : la 2072 donnait 975 € au lieu de 785 €.

- Le suivi repris de janvier à avril (65 € par mois) comptait en plus du virement du 06/05/2025 qui règle ces mêmes mois :
  un mois dont le loyer est réglé dans l'appli ne reprend plus l'ancien suivi.
- L'argent reçu mais gardé en avance (5 € de trop le 06/05, 65 € du 16/09 affecté à aucun loyer) est encaissé en 2025 :
  il compte aussi."""
from datetime import date
from decimal import Decimal as D

from django.test import TestCase

from .annexe2072 import colonne, loyers_detailles
from .etats import loyers_encaisses
from .models import Bail, Bien, EncaissementHistorique, Echeance, Locataire, Lot, Proprietaire, Versement


class DeclarationJohannel2025Tests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(proprietaire=proprio, nom="Garage Saint Pierre", adresse="1 rue", code_postal="69000",
                                        ville="Lyon")
        self.lot = Lot.objects.create(bien=self.bien, designation="Garage Saint Pierre")
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2021, 7, 1), loyer_hc=D("65"),
                                        charges=D("0"), jour_echeance=1)
        self.bail.locataires.add(Locataire.objects.create(nom="JOHANNEL", prenom="Fabrice"))
        # ancien suivi : janvier à avril 65 €, août/octobre/décembre 0 €, novembre 130 €
        for m, montant in [(1, 65), (2, 65), (3, 65), (4, 65), (8, 0), (10, 0), (11, 130), (12, 0)]:
            EncaissementHistorique.objects.create(lot=self.lot, mois=date(2025, m, 1), montant=D(montant))
        self.loyers = {m: Echeance.objects.create(bail=self.bail, periode=date(2025, m, 1), loyer_hc=D("65"), charges=D("0"),
                                                  date_exigibilite=date(2025, m, 1)) for m in range(1, 13)}

        def recu(jour, montant, mois):
            v = Versement.objects.create(bail=self.bail, date=jour, montant=D(montant))
            v.repartir([(self.loyers[m], D("65")) for m in mois])

        recu(date(2025, 5, 6), "330", [1, 2, 3, 4, 5])  # 5 € de trop
        recu(date(2025, 6, 10), "65", [6])
        recu(date(2025, 7, 10), "130", [7, 8])
        recu(date(2025, 9, 16), "65", [12])
        recu(date(2025, 9, 16), "65", [])  # resté en avance

    def test_total_2072(self):
        self.assertEqual(colonne(self.bien, 2025)["valeurs"]["1"], D("785"))

    def test_detail(self):
        libelles = {l["libelle"]: l["montant"] for l in loyers_detailles(self.bien, 2025)}
        self.assertFalse(any(l.startswith(("Janvier", "Février", "Mars", "Avril", "Août", "Décembre")) for l in libelles))
        mai = next(l for l in libelles if l.startswith("06/05/2025"))
        self.assertIn("+ 5,00 € gardés en avance", mai)
        self.assertEqual(libelles[mai], D("330"))
        self.assertIn("16/09/2025 · paiement reçu gardé en avance (trop-perçu, aucun loyer réglé) · Fabrice JOHANNEL "
                      "(Garage Saint Pierre)", libelles)
        self.assertEqual(libelles["Novembre 2025 · Fabrice JOHANNEL (Garage Saint Pierre, suivi repris)"], D("130"))

    def test_etat_des_loyers_sans_doublon(self):
        etat = loyers_encaisses(2025)
        lot = etat["proprietaires"][0]["biens"][0]["lots"][0]
        self.assertEqual(lot["mois"][:4], [0, 0, 0, 0])  # janvier à avril : payés en mai, plus de suivi repris
        self.assertEqual(lot["total"], D("715"))
