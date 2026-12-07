"""Liste des prêts : pastille « Terminé » et filtre En cours / Terminés. Données fictives."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from .models import Pret, Proprietaire


class PretsTerminesTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        moi = Proprietaire.objects.create(nom="Martin Paul", type=Proprietaire.Type.NOM_PROPRE)
        self.ancien = Pret.objects.create(proprietaire=moi, banque="Banque Ancienne", reference="OLD-1", montant=Decimal("10000"),
                                          taux=Decimal("2"), duree_mois=60, date_premiere_echeance=date(2015, 1, 5))
        self.actuel = Pret.objects.create(proprietaire=moi, banque="Banque Actuelle", reference="NEW-1", montant=Decimal("10000"),
                                          taux=Decimal("2"), duree_mois=240, date_premiere_echeance=date(2024, 1, 5))

    def test_est_termine(self):
        self.assertTrue(self.ancien.est_termine())
        self.assertFalse(self.actuel.est_termine())

    def test_pastille_termine_dans_la_liste(self):
        r = self.client.get("/admin/patrimoine/pret/")
        self.assertContains(r, '<span class="pill gris">Terminé</span>', count=1, html=False)
        self.assertContains(r, "Banque Ancienne")
        self.assertContains(r, "Banque Actuelle")

    def test_filtre_en_cours(self):
        r = self.client.get("/admin/patrimoine/pret/?etat=en_cours")
        self.assertContains(r, "Banque Actuelle")
        self.assertNotContains(r, "Banque Ancienne")

    def test_filtre_termines(self):
        r = self.client.get("/admin/patrimoine/pret/?etat=termine")
        self.assertContains(r, "Banque Ancienne")
        self.assertNotContains(r, "Banque Actuelle")
