"""Biens : propriétaire et régime fiscal regroupés sous un bouton « Filtre » ; Propriétaires : filtre Type à droite."""
from django.contrib.auth.models import User
from django.test import TestCase

from .models import Bien, Proprietaire


class FiltreBiensMenuTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        moi = Proprietaire.objects.create(nom="Martin Paul", type=Proprietaire.Type.NOM_PROPRE)
        sci = Proprietaire.objects.create(nom="SCI Test", type=Proprietaire.Type.SCI_IR)
        Bien.objects.create(proprietaire=moi, nom="Maison A", adresse="1 rue", code_postal="69000", ville="Lyon", regime_fiscal="nu")
        Bien.objects.create(proprietaire=sci, nom="Immeuble B", adresse="2 rue", code_postal="69000", ville="Lyon", regime_fiscal="sci_ir")

    def test_bouton_filtre_et_plus_de_barres_separees(self):
        r = self.client.get("/admin/patrimoine/bien/")
        html = r.content.decode()
        self.assertIn('class="menu-filtres"', html)
        self.assertIn("Par propriétaire", html)
        self.assertIn("Par régime fiscal", html)
        # plus de liste déroulante « Régime fiscal » ni de second bouton « Filtres » (téléphone)
        self.assertNotIn('class="filtre-select', html)
        self.assertNotIn('class="bouton-filtres', html)
        # libellé court dans le menu
        self.assertIn(">SCI à l&#x27;IR</a>", html)

    def test_filtre_actif_compte_et_rappele(self):
        r = self.client.get("/admin/patrimoine/bien/?regime_fiscal__exact=sci_ir")
        html = r.content.decode()
        self.assertIn("Filtre (1)", html)
        self.assertIn('class="filtres-choisis"', html)
        self.assertContains(r, "Immeuble B")
        self.assertNotContains(r, "Maison A")

    def test_proprietaires_filtre_type_a_droite(self):
        html = self.client.get("/admin/patrimoine/proprietaire/").content.decode()
        droite = html.split('class="filtres-haut filtres-droite"', 1)[1]
        self.assertIn('<span>Type</span>', droite.split("</div>", 1)[0] + droite)
        gauche = html.split('class="filtres-haut filtres-droite"', 1)[0].split('class="barre-liste', 1)[1]
        self.assertNotIn("<span>Type</span>", gauche)
