"""Accueil : alerte rouge, tout en haut, « compléter le contrat sur le site Visale avant la signature du bail »
tant que le candidat retenu avec la garantie Visale n'a pas été marqué « C'est fait ». Données fictives."""
from django.contrib.auth.models import Permission, User
from django.test import TestCase
from django.utils import timezone

from .models import Bien, Candidature, Lot, Proprietaire


class AlerteVisaleTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI Test", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="Apt 3")
        self.admin = User.objects.create_superuser("admin", "a@example.com", "x")
        self.client.force_login(self.admin)

    def candidature(self, **kw):
        return Candidature.objects.create(lot=self.lot, prenom="Léa", nom="Durand", **{"statut": "retenue", "type_garantie": "visale", **kw})

    def accueil(self):
        return self.client.get("/admin/").content.decode()

    def test_alerte_en_tete_puis_c_est_fait(self):
        c = self.candidature()
        page = self.accueil()
        self.assertIn("alerte-visale", page)
        self.assertIn("avant la signature du bail", page)
        self.assertIn("Léa Durand", page)
        self.assertIn("C'est fait", page)
        # tout en haut : avant le premier bloc de l'accueil
        debut = page.index('id="content-main"')
        self.assertLess(page.index("alerte-visale", debut), min(i for i in (page.find("section-accueil", debut), page.find("grille-accueil", debut)) if i > 0))
        r = self.client.post(f"/candidatures/{c.pk}/visale-faite/", {"next": "/admin/"})
        self.assertRedirects(r, "/admin/", fetch_redirect_response=False)
        c.refresh_from_db()
        self.assertEqual(c.visale_faite_le, timezone.localdate())
        self.assertNotIn("alerte-visale", self.accueil())

    def test_pas_d_alerte_hors_visale_ou_non_retenue(self):
        self.candidature(type_garantie="garant")
        self.candidature(statut="recue")
        self.candidature(statut="refusee")
        self.assertNotIn("alerte-visale", self.accueil())

    def test_date_modifiable_sur_la_candidature(self):
        c = self.candidature()
        page = self.client.get(f"/admin/patrimoine/candidature/{c.pk}/change/").content.decode()
        self.assertIn('name="visale_faite_le"', page)

    def test_consultation_sans_bouton(self):
        self.candidature()
        u = User.objects.create_user("lecteur", "l@example.com", "x", is_staff=True)
        u.user_permissions.add(Permission.objects.get(codename="view_candidature"))
        self.client.force_login(u)
        page = self.accueil()
        self.assertIn("alerte-visale", page)
        self.assertNotIn("C'est fait", page)
