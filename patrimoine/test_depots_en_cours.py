"""Écran Dépôts de garantie : filtre « En cours » (dépôts encore détenus) choisi par défaut."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from .models import Bail, Bien, Locataire, Lot, MouvementDepot, Proprietaire

URL = "/admin/patrimoine/mouvementdepot/"


class DepotsEnCoursTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Chazay", adresse="1 rue", code_postal="69380", ville="Chazay")

        def bail(lot, nom, debut, actif=True):
            b = Bail.objects.create(lot=Lot.objects.create(bien=bien, designation=lot), type=Bail.Type.NU,
                                    date_debut=debut, loyer_hc=600, depot_garantie=650, actif=actif)
            b.locataires.add(Locataire.objects.create(nom=nom, prenom="X"))
            return b

        self.garde = bail("T2 haut", "BOUVET", date(2025, 1, 1))
        MouvementDepot.objects.create(bail=self.garde, date=date(2025, 1, 1), montant=Decimal("650"))
        self.rendu = bail("T2 bas", "PARTI", date(2023, 1, 1), actif=False)
        MouvementDepot.objects.create(bail=self.rendu, date=date(2023, 1, 1), montant=Decimal("650"))
        MouvementDepot.objects.create(bail=self.rendu, type="restitution", date=date(2025, 3, 1), montant=Decimal("650"))
        # parti mais dépôt pas encore rendu : toujours détenu, donc « en cours »
        self.a_rendre = bail("Studio", "SORTANT", date(2022, 1, 1), actif=False)
        MouvementDepot.objects.create(bail=self.a_rendre, date=date(2022, 1, 1), montant=Decimal("500"))

    def test_en_cours_par_defaut(self):
        page = self.client.get(URL).content.decode()
        self.assertIn("BOUVET", page)
        self.assertIn("SORTANT", page)
        self.assertNotIn("PARTI", page)
        self.assertRegex(page, r'class="chip actif">En cours<')
        self.assertNotIn("Effacer les filtres", page)  # le choix par défaut n'est pas un filtre à effacer

    def test_restitues_et_tous(self):
        page = self.client.get(URL + "?en_cours=non").content.decode()
        self.assertIn("PARTI", page)
        self.assertNotIn("BOUVET", page)
        self.assertRegex(page, r'class="chip actif">Restitués<')
        page = self.client.get(URL + "?en_cours=tous").content.decode()
        for nom in ("BOUVET", "PARTI", "SORTANT"):
            self.assertIn(nom, page)
        self.assertRegex(page, r'class="chip actif">Tous<')

    def test_cartes_inchangees(self):
        r = self.client.get(URL)
        self.assertEqual(r.context["total_detenu"], Decimal("1150"))
        self.assertEqual(r.context["nb_en_cours"], 2)
