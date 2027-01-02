"""Lot passé de la courte durée à une location classique (bail à une société au 1er janvier suivant) : les recettes
courte durée de l'année restent comptées, même une fois la fiche du lot repassée en « Location classique ».
Toutes les données ci-dessous sont fictives."""
from datetime import date
from decimal import Decimal

from django.test import TestCase

from . import lmnp, plaquette
from .models import Bail, Bien, Lot, Proprietaire, ReservationLCD

D = Decimal


class FinCourteDureeTests(TestCase):
    def setUp(self):
        moi = Proprietaire.objects.create(nom="Martin Paul", type=Proprietaire.Type.NOM_PROPRE)
        self.bien = Bien.objects.create(proprietaire=moi, nom="Les Tilleuls", adresse="3 rue", code_postal="69000",
                                        ville="Lyon", regime_fiscal="lmnp")
        self.lot = Lot.objects.create(bien=self.bien, designation="T2", surface=D("40"), meuble=True, exploitation="courte")
        ReservationLCD.objects.create(lot=self.lot, plateforme="airbnb", reference="HM1", arrivee=date(2026, 6, 10),
                                      depart=date(2026, 6, 15), montant_brut=D("1000"), commission=D("30"))
        self.bail = Bail.objects.create(lot=self.lot, type="meuble", date_debut=date(2027, 1, 1), loyer_initial=D("700"),
                                        loyer_hc=D("700"), charges=D("55"))

    def passer_en_location_classique(self, depuis=date(2027, 1, 1)):
        self.lot.exploitation = "longue"
        self.lot._exploitation_depuis = depuis
        self.lot.save()
        self.lot = Lot.objects.get(pk=self.lot.pk)

    def test_recettes_2026_identiques_apres_passage(self):
        avant = lmnp.bilan_lot(self.lot, 2026)["total_recettes"]
        self.assertEqual(avant, D("1000"))
        self.passer_en_location_classique()
        self.assertTrue(lmnp.courte_duree_dans_l_annee(self.lot, 2026))
        self.assertEqual(lmnp.bilan_lot(self.lot, 2026)["total_recettes"], avant)
        self.assertEqual(plaquette._recettes_bien(self.bien, 2026), avant)

    def test_annee_du_bail_sans_courte_duree(self):
        self.passer_en_location_classique()
        self.assertFalse(lmnp.courte_duree_dans_l_annee(self.lot, 2027))
        recettes = lmnp.bilan_lot(self.lot, 2027)["recettes"]
        self.assertFalse(any("Airbnb" in r["libelle"] for r in recettes))
        self.assertGreater(sum((r["montant"] for r in recettes), D(0)), 0)  # loyers du bail 2027

    def test_reservation_annulee_ne_compte_pas(self):
        # logement toujours loué avec un bail : une réservation annulée ne le met pas en courte durée
        lot = Lot.objects.create(bien=self.bien, designation="T3", surface=D("60"), meuble=True, exploitation="longue")
        ReservationLCD.objects.create(lot=lot, plateforme="airbnb", reference="HM2", arrivee=date(2026, 7, 1),
                                      depart=date(2026, 7, 5), montant_brut=D("500"), annulee=True)
        self.assertFalse(lmnp.courte_duree_dans_l_annee(lot, 2026))
