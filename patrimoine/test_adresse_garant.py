"""Adresse du garant en 3 champs (n° et rue, code postal, ville) : bail, candidature, Word, acte de caution, reprise des anciennes."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.test import TestCase

from . import champs
from .adresses import decouper_adresse
from .models import Bail, Bien, Candidature, Garant, Locataire, Lot, Proprietaire


class DecouperAdresseTests(TestCase):
    def test_cas(self):
        for texte, attendu in [
            ("12 rue des Lilas 69290 Craponne", ("12 rue des Lilas", "69290", "Craponne")),
            ("12 rue des Lilas\n69290 Craponne", ("12 rue des Lilas", "69290", "Craponne")),
            ("5 rue Neuve, 49000 ANGERS", ("5 rue Neuve", "49000", "ANGERS")),
            ("2 La Petite Marcillerie", ("2 La Petite Marcillerie", "", "")),
            ("", ("", "", "")),
        ]:
            self.assertEqual(decouper_adresse(texte), attendu, texte)


class AdresseGarantBailTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@x.fr", "x"))
        proprio = Proprietaire.objects.create(nom="SCI Test", adresse="1 rue", code_postal="69000", ville="Lyon")
        bien = Bien.objects.create(proprietaire=proprio, nom="Chazay", adresse="7 place du marché", code_postal="69380", ville="Chazay")
        self.lot = Lot.objects.create(bien=bien, designation="T2")
        self.bail = Bail.objects.create(lot=self.lot, date_debut=date(2026, 1, 1), loyer_hc=600, charges=50, depot_garantie=600)
        self.loc = Locataire.objects.create(civilite="Mme", nom="ILEKTI", prenom="Sonia")
        self.bail.locataires.add(self.loc)
        self.g = Garant.objects.create(bail=self.bail, locataire=self.loc, civilite="M.", nom="ILEKTI", prenom="Karim",
                                       adresse_rue="12 rue des Lilas", code_postal="69290", ville="Craponne")

    def test_ajouter_un_bail_3_champs(self):
        page = self.client.get("/admin/patrimoine/bail/add/").content.decode()
        for champ in ("garants-__prefix__-adresse_rue", "garants-__prefix__-code_postal", "garants-__prefix__-ville"):
            self.assertIn(f'name="{champ}"', page)
        self.assertNotIn('name="garants-__prefix__-adresse"', page)

    def test_fiche_bail_3_champs(self):
        page = self.client.get(f"/admin/patrimoine/bail/{self.bail.pk}/change/").content.decode()
        self.assertIn('name="garants-0-code_postal" value="69290"', page)
        self.assertIn('name="garants-0-ville" value="Craponne"', page)

    def test_champs_word(self):
        v = champs.valeurs(self.bail)
        self.assertEqual(v["Adresse_Garant"], "12 rue des Lilas 69290 Craponne")
        self.assertEqual((v["Rue_Garant"], v["CP_Garant"], v["Ville_Garant"]), ("12 rue des Lilas", "69290", "Craponne"))
        self.assertIn("demeurant 12 rue des Lilas 69290 Craponne", v["Garants_identite"])
        self.assertEqual(v["Ville_Garant2"], "")

    def test_acte_de_caution(self):
        html = render_to_string("patrimoine/acte_cautionnement.html", {"g": self.g, "lot": self.lot, "bien": self.lot.bien,
                                                                        "proprietaire": self.lot.bien.proprietaire})
        self.assertIn("12 rue des Lilas<br>69290 Craponne", html)

    def test_candidature_cree_le_garant_avec_3_champs(self):
        c = Candidature.objects.create(lot=self.lot, statut="retenue", prenom="Paul", nom="DURAND", email="p@x.fr",
                                       type_garantie="garant", garant_nom="Marc DURAND", garant_adresse_rue="3 rue Basse",
                                       garant_code_postal="69005", garant_ville="Lyon", garant_revenus=Decimal("3000"))
        loc = c.creer_locataire()
        g = loc.garants.get()
        self.assertEqual((g.adresse_rue, g.code_postal, g.ville), ("3 rue Basse", "69005", "Lyon"))


class MigrationAdresseGarantTests(TestCase):
    """La migration 0149 découpe les adresses déjà saisies comme le fait l'appli."""

    def test_decoupage_identique(self):
        import importlib

        migration = importlib.import_module("patrimoine.migrations.0149_adresse_garant_3_champs")
        for texte in ("5 rue Neuve\n49000 Angers", "2 La Petite Marcillerie", "12 rue des Lilas 69290 Craponne",
                      "12 rue des Lilas, 69290 CRAPONNE", "69290 Craponne", ""):
            self.assertEqual(migration.decouper(texte), decouper_adresse(texte), texte)
