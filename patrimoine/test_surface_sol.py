"""Surface au sol (facultative) : si elle est remplie, elle remplace la surface Carrez dans le bail et l'annonce."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.test import TestCase

from .champs import valeurs as valeurs_bail
from .models import Annonce, Bail, Bien, Locataire, Lot, Proprietaire
from .views.communs import _contexte_bail


class SurfaceSolTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Résidence", adresse="8 av. Gare", code_postal="69890", ville="Chasselay")
        self.lot = Lot.objects.create(bien=bien, designation="Chasselay", type=Lot.Type.APPARTEMENT, surface=Decimal("28.1"),
                                      nb_pieces=2, meuble=True, classe_dpe="D", classe_ges="B", energie_min=480, energie_max=690,
                                      energie_annee=2023)
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.MEUBLE, date_debut=date(2026, 9, 1), loyer_hc=Decimal("600"))
        self.bail.locataires.add(Locataire.objects.create(nom="Martin"))

    def _bail_html(self):
        return render_to_string("patrimoine/bail.html", {**_contexte_bail(self.bail), "duree_texte": "1 an", "nb_exemplaires": 2})

    def test_sans_surface_au_sol_la_surface_carrez_est_reprise(self):
        self.assertEqual(self.lot.surface_affichee, Decimal("28.1"))
        html = self._bail_html()
        self.assertIn("Surface habitable", html)
        self.assertIn("28,10 m²", html)
        a = Annonce.objects.create(lot=self.lot, loyer_cc=Decimal("650"), charges=Decimal("50"))
        self.assertIn("28 m²", a.titre)
        self.assertIn("surface habitable 28,10 m²", a.texte)

    def test_surface_au_sol_remplace_la_carrez_dans_le_bail_et_l_annonce(self):
        self.lot.surface_sol = Decimal("35.5")
        self.lot.save()
        html = self._bail_html()
        self.assertIn("Surface au sol", html)
        self.assertIn("35,50 m²", html)
        self.assertNotIn("28,10 m²", html)
        self.assertEqual(valeurs_bail(self.bail)["Superficie"], "35,50")
        a = Annonce.objects.create(lot=self.lot, loyer_cc=Decimal("650"), charges=Decimal("50"))
        self.assertIn("36 m²", a.titre)
        self.assertIn("surface au sol 35,50 m²", a.texte)
        self.assertNotIn("28,1", a.texte)
        pdf = render_to_string("patrimoine/annonce_pdf.html", {"a": a, "lot": self.lot, "bien": self.lot.bien, "photos": []})
        self.assertIn("surface au sol", pdf)
        self.assertEqual(a.mentions_manquantes(), [])

    def test_surface_au_sol_seule_suffit(self):
        self.lot.surface, self.lot.surface_sol = None, Decimal("30")
        self.lot.save()
        a = Annonce.objects.create(lot=self.lot, loyer_cc=Decimal("650"), charges=Decimal("50"))
        self.assertNotIn("surface habitable", a.mentions_manquantes())

    def test_libelles_du_formulaire_du_lot(self):
        self.client.force_login(User.objects.create_superuser("chef", "c@exemple.fr", "x"))
        page = self.client.get(f"/admin/patrimoine/lot/{self.lot.pk}/change/").content.decode()
        self.assertIn("Surface Carrez (m²)", page)
        self.assertIn("Surface au sol (m²)", page)
        page = self.client.get(f"/admin/patrimoine/bien/{self.lot.bien.pk}/change/").content.decode()
        self.assertIn('name="lots-0-surface_sol"', page)
