"""« Ajouter un bail » : rubriques secondaires repliées (<details>), ouvertes si erreur ou champ prérempli ; fiche existante inchangée."""
import re
from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase

from .models import Bail, Bien, Lot, Proprietaire

REPLIEES = ["Garantie", "Réduction temporaire", "Relevés des compteurs", "Zone tendue", "Révision annuelle et rappels",
            "Clauses particulières", "Pièces annexées"]


def repliee(page, titre):
    return re.search(r"<details><summary>\s*<h2[^>]*>" + re.escape(titre) + "</h2>", page) is not None


class RubriquesRepliesTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@x.fr", "x"))

    def test_creation_rubriques_repliees(self):
        page = self.client.get("/admin/patrimoine/bail/add/").content.decode()
        for titre in REPLIEES:
            self.assertTrue(repliee(page, titre), titre)
        self.assertFalse(repliee(page, "Conditions financières"))
        self.assertIn('<details><summary>', page.split('id="garants-group"')[1][:400])  # inline « Garants (cautions) » replié
        self.assertNotIn("mouvements_depot-group", page)  # aucun mouvement de dépôt avant l'enregistrement
        self.assertNotIn("Enregistrez le bail pour importer un garant", page)  # bouton d'import : bail enregistré seulement

    def test_champ_prerempli_ouvre_la_rubrique(self):
        page = self.client.get("/admin/patrimoine/bail/add/?notes=Animaux+interdits").content.decode()
        self.assertFalse(repliee(page, "Clauses particulières"))
        self.assertTrue(repliee(page, "Réduction temporaire"))
        page = self.client.get("/admin/patrimoine/bail/add/?type_garantie=visale").content.decode()
        self.assertFalse(repliee(page, "Garantie"))

    def test_erreur_depliee_par_le_script(self):
        """Django ne déplie pas une rubrique dont le champ en erreur est sur une ligne multiple : etapes.js le fait."""
        from .test_etapes_bail import ETAPES_JS
        self.assertIn('d.querySelector(".errorlist, .errors")) d.open = true', ETAPES_JS.read_text())
        page = self.client.post("/admin/patrimoine/bail/add/", {"reduction_montant": "abc"}).content.decode()
        self.assertIn('class="errorlist"', page)

    def test_fiche_existante_non_repliee(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        bail = Bail.objects.create(lot=Lot.objects.create(bien=bien, designation="Apt"), type=Bail.Type.NU,
                                   date_debut=date(2025, 1, 1), loyer_hc=500)
        page = self.client.get(f"/admin/patrimoine/bail/{bail.pk}/change/").content.decode()
        self.assertFalse(repliee(page, "Réduction temporaire"))
        self.assertFalse(repliee(page, "Clauses particulières"))
