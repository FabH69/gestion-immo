"""Nouvelle facture depuis un dossier comptable : seulement les biens du dossier, et la liste « payée par un associé » suit
le propriétaire du bien choisi. Données fictives."""
import json

from django.contrib.auth.models import User
from django.test import TestCase

from .models import Associe, Bien, Proprietaire


class FactureDepuisDossierTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.sci = Proprietaire.objects.create(nom="SCI Lilas", type=Proprietaire.Type.SCI_IR)
        self.autre = Proprietaire.objects.create(nom="SCI Roses", type=Proprietaire.Type.SCI_IR)
        commun = {"adresse": "1 rue", "code_postal": "69000", "ville": "Lyon", "regime_fiscal": "sci_ir", "comptabilite": "foncier"}
        self.lilas = Bien.objects.create(proprietaire=self.sci, nom="Les Lilas", **commun)
        self.roses = Bien.objects.create(proprietaire=self.autre, nom="Les Roses", **commun)
        Associe.objects.create(proprietaire=self.sci, nom="Martin Paul")
        Associe.objects.create(proprietaire=self.autre, nom="Durand Anne")

    def test_saisir_sans_justificatif_depuis_le_dossier(self):
        r = self.client.get(f"/admin/patrimoine/piececomptable/?dossier=2072-{self.sci.pk}")
        self.assertContains(r, f"/admin/patrimoine/piececomptable/add/?dossier=2072-{self.sci.pk}")
        r = self.client.get(f"/admin/patrimoine/piececomptable/add/?dossier=2072-{self.sci.pk}")
        biens = list(r.context["adminform"].form.fields["bien"].queryset)
        self.assertEqual(biens, [self.lilas])
        self.assertEqual(str(r.context["adminform"].form.initial.get("bien")), str(self.lilas.pk))

    def test_sans_dossier_tous_les_biens(self):
        r = self.client.get("/admin/patrimoine/piececomptable/add/")
        biens = set(r.context["adminform"].form.fields["bien"].queryset)
        self.assertTrue({self.lilas, self.roses} <= biens)

    def test_associes_par_bien_pour_la_fiche(self):
        r = self.client.get("/admin/patrimoine/piececomptable/add/")
        self.assertContains(r, 'id="associes-des-biens"')
        d = r.context["associes_des_biens"]
        self.assertEqual(d["biens"][str(self.lilas.pk)], str(self.sci.pk))
        self.assertEqual(d["associes"][str(self.sci.pk)], ["Martin Paul"])
        self.assertEqual(d["associes"][str(self.autre.pk)], ["Durand Anne"])
        self.assertEqual(d["ordre"], [str(self.sci.pk), str(self.autre.pk)])
        json.dumps(d)
