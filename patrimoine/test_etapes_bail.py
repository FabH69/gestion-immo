"""Fil d'étapes de « Ajouter un bail » (patrimoine/static/patrimoine/etapes.js) : chargé à la création seulement
(la fiche d'un bail existant garde ses onglets), et chaque bloc cité par les étapes existe bien dans le formulaire."""
import re
from datetime import date
from pathlib import Path

from django.contrib import admin
from django.contrib.auth.models import User
from django.test import TestCase

from .models import Bail, Bien, Lot, Proprietaire

ETAPES_JS = Path(__file__).parent / "static" / "patrimoine" / "etapes.js"


class EtapesBailTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@x.fr", "x"))

    def test_charge_sur_ajout(self):
        page = self.client.get("/admin/patrimoine/bail/add/").content.decode()
        self.assertIn("patrimoine/etapes.js", page)
        self.assertIn("patrimoine/etapes.css", page)

    def test_absent_sur_fiche_existante(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        bail = Bail.objects.create(lot=Lot.objects.create(bien=bien, designation="Apt"), type=Bail.Type.NU,
                                   date_debut=date(2025, 1, 1), loyer_hc=500)
        page = self.client.get(f"/admin/patrimoine/bail/{bail.pk}/change/").content.decode()
        self.assertNotIn("patrimoine/etapes.js", page)

    def test_blocs_des_etapes_existent(self):
        """Un bloc renommé dans BailAdmin doit l'être aussi dans etapes.js, sinon il retombe dans l'étape 1."""
        source = ETAPES_JS.read_text()
        cites = {b for liste in re.findall(r"blocs: \[([^\]]*)\]", source) for b in re.findall(r'"([^"]*)"', liste)}
        modele_admin = admin.site._registry[Bail]
        titres = {t or "" for t, _ in modele_admin.fieldsets}
        manquants = {c for c in cites if not c.startswith("#") and c not in titres}
        self.assertFalse(manquants, f"Blocs cités dans etapes.js mais absents du formulaire : {manquants}")
        page = self.client.get("/admin/patrimoine/bail/add/").content.decode()
        for c in cites:
            if c.startswith("#"):
                self.assertIn(f'id="{c[1:]}"', page)
