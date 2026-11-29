"""Formulaire du bail : alerte quand le logement choisi est déjà loué sur les mêmes dates (lot changé ou nouveau bail),
avec le locataire en place et ses dates. Pas d'alerte pour un bail qui commence après la fin de l'autre ; la colocation
se fait dans un seul bail (plusieurs locataires)."""
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import TestCase

from .admin import BailForm
from .models import Bail, Bien, Locataire, Lot, Proprietaire


class LotDejaOccupeTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot_a = Lot.objects.create(bien=bien, designation="Apt A")
        self.lot_b = Lot.objects.create(bien=bien, designation="Apt B")
        self.martin = Locataire.objects.create(civilite="Mme", nom="MARTIN", prenom="Julie")
        self.en_place = Bail.objects.create(lot=self.lot_b, type=Bail.Type.NU, date_debut=date(2025, 3, 1), loyer_hc=600)
        self.en_place.locataires.add(self.martin)
        self.durand = Locataire.objects.create(nom="DURAND")
        self.bail = Bail.objects.create(lot=self.lot_a, type=Bail.Type.NU, date_debut=date(2025, 6, 1), loyer_hc=500)
        self.bail.locataires.add(self.durand)

    def donnees(self, **kw):
        d = {"lot": self.lot_a.pk, "type": "nu", "destination": "habitation", "date_debut": "2025-06-01", "loyer_hc": "500",
             "loyer_initial": "500", "charges": "0", "depot_garantie": "0", "jour_echeance": "1", "mode_charges": "aucune",
             "irl_trimestre": "", "type_garantie": "", "locataires": [self.durand.pk], "actif": "on"}
        d.update(kw)
        return d

    def test_changer_pour_un_lot_occupe_alerte_avec_locataire_et_dates(self):
        form = BailForm(self.donnees(lot=self.lot_b.pk), instance=self.bail)
        self.assertFalse(form.is_valid())
        erreur = str(form.errors["lot"])
        self.assertIn("déjà loué", erreur)
        self.assertIn("Mme Julie MARTIN depuis le 01/03/2025", erreur)
        self.assertIn("Enregistrer quand même", erreur)

    def test_case_enregistrer_quand_meme(self):
        form = BailForm(self.donnees(lot=self.lot_b.pk, confirmer_occupation="on"), instance=self.bail)
        self.assertNotIn("lot", form.errors)

    def test_bail_qui_commence_apres_la_fin_de_l_autre(self):
        self.en_place.date_fin, self.en_place.actif = date(2025, 5, 31), False
        self.en_place.save()
        form = BailForm(self.donnees(lot=self.lot_b.pk), instance=self.bail)
        self.assertNotIn("lot", form.errors)

    def test_fin_le_jour_de_l_entree_chevauche(self):
        self.en_place.date_fin = date(2025, 6, 1)
        self.en_place.save()
        form = BailForm(self.donnees(lot=self.lot_b.pk), instance=self.bail)
        self.assertIn("du 01/03/2025 au 01/06/2025", str(form.errors["lot"]))

    def test_bail_qui_finit_avant_l_autre(self):
        form = BailForm(self.donnees(lot=self.lot_b.pk, date_debut="2024-01-01", date_fin="2025-02-28"), instance=self.bail)
        self.assertNotIn("lot", form.errors)

    def test_modifier_autre_chose_ne_redemande_pas(self):
        Bail.objects.filter(pk=self.bail.pk).update(lot=self.lot_b)  # chevauchement déjà enregistré
        self.bail.refresh_from_db()
        form = BailForm(self.donnees(lot=self.lot_b.pk, loyer_hc="510"), instance=self.bail)
        self.assertNotIn("lot", form.errors)

    def test_nouveau_bail_sur_logement_loue_previent_de_la_fermeture(self):
        entree = date.today() - timedelta(days=3)
        form = BailForm(self.donnees(lot=self.lot_b.pk, date_debut=entree.isoformat(), locataires=[]))
        erreur = str(form.errors["lot"])
        self.assertIn("MARTIN", erreur)
        self.assertIn(f"terminé le {entree - timedelta(days=1):%d/%m/%Y}", erreur)

    def test_page_du_bail_porte_l_occupation_des_lots(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@example.com", "x"))
        page = self.client.get(f"/admin/patrimoine/bail/{self.bail.pk}/change/").content.decode()
        self.assertIn("occupation_lot.js", page)
        self.assertIn("data-occupation", page)
        self.assertIn("Mme Julie MARTIN", page)
        self.assertIn("id_confirmer_occupation", page)
        page = self.client.get("/admin/patrimoine/bail/add/").content.decode()
        self.assertIn("data-occupation", page)
