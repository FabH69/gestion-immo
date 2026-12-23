"""Accueil, action rapide « Accéder aux relevés » : mène à la page Relevé de banque, proposée d'origine, ajoutée aussi
pour ceux qui ont déjà choisi leurs actions, réservée à qui voit les loyers."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from . import accueil, droits


class ActionReleveTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser("fabien", "f@example.com", "x")
        self.client.force_login(self.user)

    def bloc(self):
        page = self.client.get("/admin/").content.decode()
        return page[page.index("Actions rapides"):page.index("Notes rapides")]

    def test_proposee_d_origine(self):
        bloc = self.bloc()
        self.assertIn("Accéder aux relevés", bloc)
        self.assertIn(f'href="{reverse("releve_banque")}"', bloc)

    def test_ajoutee_pour_qui_a_deja_choisi(self):
        # actions choisies avant l'arrivée de « relevés » (liste vue enregistrée sans elle)
        vues = [c for c, *_ in accueil.ACTIONS if c != "releve"]
        accueil.enregistrer(self.user, {"blocs": [{"code": "actions", "donnees": ["quittance"], "vues": vues}]})
        bloc = self.bloc()
        self.assertIn("Créer une quittance", bloc)
        self.assertIn("Accéder aux relevés", bloc)
        self.assertLess(bloc.index("Créer une quittance"), bloc.index("Accéder aux relevés"))

    def test_decochee_reste_cachee(self):
        accueil.enregistrer(self.user, {"blocs": [{"code": "actions", "donnees": ["quittance"],
                                                   "vues": [c for c, *_ in accueil.ACTIONS]}]})
        self.assertNotIn("Accéder aux relevés", self.bloc())

    def test_libelle_personnalisable_et_choix(self):
        ecran = self.client.get(reverse("personnaliser_accueil")).content.decode()
        self.assertIn('value="releve"', ecran)
        self.assertIn("Accéder aux relevés", ecran)

    def test_lien_ouvre_le_releve(self):
        self.assertEqual(self.client.get(reverse("releve_banque")).status_code, 200)

    def test_sans_droit_loyers(self):
        user = User.objects.create_user("aide", password="x", is_staff=True)
        droits.appliquer(user, {"compta": droits.MODIFICATION, "outils": droits.MODIFICATION})
        self.client.force_login(user)
        page = self.client.get("/admin/").content.decode()
        self.assertNotIn("Accéder aux relevés", page)
