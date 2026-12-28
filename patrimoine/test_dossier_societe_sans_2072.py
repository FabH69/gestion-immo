"""Dossier d'une société (ex. H-INVEST) : l'écran des factures ne montre que les rubriques, jamais les lignes de la 2072.
Données fictives."""
from django.contrib.auth.models import User
from django.test import TestCase

from .models import Bien, Proprietaire


class DossierSocieteSansLignes2072Tests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.societe = Proprietaire.objects.create(nom="SARL Test", type=Proprietaire.Type.SARL_FAMILLE)
        self.sci = Proprietaire.objects.create(nom="SCI Lilas", type=Proprietaire.Type.SCI_IR)
        adresse = {"adresse": "1 rue", "code_postal": "69000", "ville": "Lyon"}
        self.bien_societe = Bien.objects.create(proprietaire=self.societe, nom="Local", comptabilite="societe", **adresse)
        Bien.objects.create(proprietaire=self.sci, nom="Les Lilas", regime_fiscal="sci_ir", comptabilite="foncier", **adresse)

    def _filtres(self, r):
        return [s.title for s in r.context["cl"].filter_specs]

    def test_liste_du_dossier_societe_sans_ligne_2072(self):
        r = self.client.get(f"/admin/patrimoine/piececomptable/?dossier=societe-{self.societe.pk}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("rubrique_courte", r.context["cl"].list_display)
        self.assertNotIn("codification", r.context["cl"].list_display)
        self.assertNotIn("ligne", [getattr(s, "field_path", "") for s in r.context["cl"].filter_specs])

    def test_nouvelle_facture_du_dossier_societe_sans_ligne_2072(self):
        r = self.client.get(f"/admin/patrimoine/piececomptable/add/?dossier=societe-{self.societe.pk}")
        champs = [c for _, o in r.context["adminform"].fieldsets for c in o["fields"]]
        self.assertNotIn("ligne", champs)

    def test_dossier_sci_garde_les_lignes_2072(self):
        r = self.client.get(f"/admin/patrimoine/piececomptable/?dossier=2072-{self.sci.pk}")
        self.assertIn("ligne_courte", r.context["cl"].list_display)
        self.assertIn("ligne", [getattr(s, "field_path", "") for s in r.context["cl"].filter_specs])
        self.assertNotIn("rubrique_courte", r.context["cl"].list_display)
        self.assertNotIn("rubrique", [s.parameter_name for s in r.context["cl"].filter_specs if hasattr(s, "parameter_name")])

    def test_nouvelle_facture_du_dossier_sci_sans_rubrique(self):
        r = self.client.get(f"/admin/patrimoine/piececomptable/add/?dossier=2072-{self.sci.pk}")
        champs = [c for _, o in r.context["adminform"].fieldsets for c in o["fields"]]
        self.assertIn("ligne", champs)
        self.assertNotIn(("rubrique", "mois_concerne"), champs)
