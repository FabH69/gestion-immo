"""Bail : lien raccourci vers l'indice IRL (insee.fr) dans la rubrique « Révision annuelle et rappels »."""
from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase

from .admin.location import IRL_INSEE_URL
from .models import Bail, Bien, Lot, Proprietaire


class LienIrlRevisionTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="Apt A")
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))

    def _rubrique_revision(self, page):
        debut = page.index("Révision annuelle et rappels")
        return page[debut:page.index('name="irl_trimestre"', debut)]

    def test_lien_sur_un_bail_existant(self):
        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2026, 1, 1), loyer_hc=600)
        page = self.client.get(f"/admin/patrimoine/bail/{bail.pk}/change/").content.decode()
        rubrique = self._rubrique_revision(page)
        self.assertIn(f'href="{IRL_INSEE_URL}"', rubrique)
        self.assertIn('target="_blank"', rubrique)
        self.assertIn("Voir l'indice IRL sur insee.fr", rubrique)

    def test_lien_sur_ajouter_un_bail(self):
        page = self.client.get("/admin/patrimoine/bail/add/").content.decode()
        self.assertIn(f'href="{IRL_INSEE_URL}"', self._rubrique_revision(page))
