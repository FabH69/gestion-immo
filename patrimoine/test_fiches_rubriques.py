"""Fiches bien, lot, bail et locataire : menu en ligne, rubriques pliables avec résumé, cartes d'accès (janvier 2027)."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from . import fiches
from .models import Bail, Bien, Locataire, Lot, Proprietaire


class FichesRubriquesTests(TestCase):
    def setUp(self):
        self.proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(proprietaire=self.proprio, nom="Chasselay", adresse="2 rue", code_postal="69380", ville="Chasselay",
                                        regime_fiscal="sci_ir")
        self.lot = Lot.objects.create(bien=self.bien, designation="T2", surface=Decimal("28.1"), exploitation="courte", pdl="19933863908315")
        self.client.force_login(User.objects.create_superuser("admin", "", "x"))

    def test_fiche_du_lot_en_courte_duree(self):
        page = self.client.get(f"/admin/patrimoine/lot/{self.lot.pk}/change/").content.decode()
        for texte in ('class="menu-rubriques"', 'id="rubrique-dpe"', 'id="rubrique-chauffage"', "Tout replier", "Suivi des séjours",
                      "PDL 19933863908315", "DPE à compléter", "À compléter"):
            self.assertIn(texte, page)
        self.assertNotIn("En bref", page)
        self.assertNotIn("Bail en cours", page)  # pas de bail : carte « Suivi des séjours » à la place
        # boutons d'action sur la même ligne que les cartes d'accès (demandé 2027-01-02)
        ligne = page[page.index('class="ligne-acces"'):page.index('class="menu-rubriques"')]
        self.assertLess(ligne.index('class="acces-fiche"'), ligne.index('class="barre-actions"'))
        self.assertIn("Nouveau bail", ligne)

    def test_fiche_du_lot_loue(self):
        self.lot.exploitation = "longue"
        self.lot.save()
        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.MEUBLE, date_debut=date(2025, 1, 1), loyer_hc=Decimal("700"), charges=Decimal("50"))
        bail.locataires.add(Locataire.objects.create(nom="DURAND", prenom="Paul"))
        f = fiches.fiche_lot(self.lot)
        self.assertEqual([(l["sur"], l["libelle"]) for l in f.liens], [("Bien", "Chasselay"), ("Bail en cours · 750\u00a0€ CC", "Paul DURAND")])
        self.assertNotIn("Ouvrir le bail", [a["libelle"] for a in f.actions])
        self.assertEqual(f.bref, [])
        self.assertIn("1 bail dont 1 en cours", f.resumes["baux"]["texte"])

    def test_fiche_du_bien(self):
        page = self.client.get(f"/admin/patrimoine/bien/{self.bien.pk}/change/").content.decode()
        for texte in ("Ajouter un lot", f"/admin/patrimoine/lot/add/?bien={self.bien.pk}", "Dépenses du bien", "Déclaration fiscale",
                      "Propriétaire", "SCI ALFAB", 'id="rubrique-lots"', 'id="rubrique-zone"', "Hors zone tendue", "date d&#x27;acquisition à saisir"):
            self.assertIn(texte, page)
        self.assertIn(f"&amp;bien={self.bien.pk}", page)  # la 2072 avec ce seul bien coché
