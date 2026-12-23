"""Changement de locataire : la date de départ est reportée comme date de fin du bail sortant (plus de blocage
« mettez d'abord la date de fin de son bail » à la création du bail du suivant)."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from .models import Bail, Bien, ChangementLocataire, Locataire, Lot, Proprietaire, Tache


class ChangementFinDeBailTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="Apt")
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2023, 5, 10), loyer_hc=Decimal("600"))
        self.gael = Locataire.objects.create(nom="DAGNELIE", prenom="Gael")
        self.bail.locataires.add(self.gael)
        self.depart = date.today() + timedelta(days=40)

    def test_date_de_depart_reportee_sur_le_bail(self):
        c = ChangementLocataire.objects.create(lot=self.lot, date_depart=self.depart)
        self.bail.refresh_from_db()
        self.assertEqual(self.bail.date_fin, self.depart)
        self.assertTrue(self.bail.actif)  # départ à venir : le bail court jusque-là
        # départ reporté : le bail suit
        c.date_depart = self.depart + timedelta(days=10)
        c.save()
        self.bail.refresh_from_db()
        self.assertEqual(self.bail.date_fin, self.depart + timedelta(days=10))

    def test_date_calculee_depuis_le_conge(self):
        conge = date.today()
        c = ChangementLocataire.objects.create(lot=self.lot, date_conge=conge)
        self.bail.refresh_from_db()
        self.assertEqual(self.bail.date_fin, c.date_depart)

    def test_depart_passe_bail_cloture_par_la_tache(self):
        passe = date.today() - timedelta(days=5)
        c = ChangementLocataire.objects.create(lot=self.lot, date_depart=passe)
        self.bail.refresh_from_db()
        self.assertEqual((self.bail.date_fin, self.bail.actif), (passe, True))  # terminé en cochant « Clôturer le bail »
        t = c.taches.get(code="cloturer_bail")
        t.faite = True
        t.save()
        self.bail.refresh_from_db()
        self.assertEqual((self.bail.date_fin, self.bail.actif), (passe, False))

    def test_colocataire_seul_le_bail_continue(self):
        autre = Locataire.objects.create(nom="MARTIN", prenom="Léa")
        self.bail.locataires.add(autre)
        ChangementLocataire.objects.create(lot=self.lot, locataire_sortant=autre, date_depart=self.depart)
        self.bail.refresh_from_db()
        self.assertIsNone(self.bail.date_fin)

    def test_decocher_cloturer_garde_la_date_de_depart(self):
        c = ChangementLocataire.objects.create(lot=self.lot, date_depart=self.depart)
        t = c.taches.get(code="cloturer_bail")
        t.faite = True
        t.save()
        self.bail.refresh_from_db()
        self.assertFalse(self.bail.actif)
        t.faite = False
        t.save()
        self.bail.refresh_from_db()
        self.assertEqual((self.bail.date_fin, self.bail.actif), (self.depart, True))

    def test_nouveau_bail_apres_le_depart_accepte(self):
        User.objects.create_superuser("admin", "a@a.fr", "x")
        self.client.login(username="admin", password="x")
        ChangementLocataire.objects.create(lot=self.lot, date_depart=self.depart)
        nouveau = Locataire.objects.create(nom="NOUVEAU", prenom="Paul")
        entree = self.depart + timedelta(days=1)
        page = self.client.get("/admin/patrimoine/bail/add/").content.decode()
        self.assertIn(self.depart.isoformat(), page)  # l'alerte du navigateur connaît la date de départ
        from .admin.location import BailForm
        form = BailForm(data={"lot": self.lot.pk, "locataires": [nouveau.pk], "type": "nu", "date_debut": entree.isoformat(),
                              "loyer_hc": "650", "charges": "0", "depot_garantie": "0", "actif": "on"})
        form.is_valid()
        self.assertNotIn("lot", form.errors)

    def test_message_quand_le_depart_est_connu(self):
        from .admin.location import BailForm
        ChangementLocataire.objects.create(lot=self.lot, date_depart=self.depart)
        form = BailForm(data={"lot": self.lot.pk, "type": "nu", "date_debut": (self.depart - timedelta(days=5)).isoformat(),
                              "loyer_hc": "650", "charges": "0", "depot_garantie": "0", "actif": "on"})
        form.is_valid()
        texte = " ".join(form.errors.get("lot", []))
        self.assertIn(f"part le {self.depart:%d/%m/%Y}", texte)
        self.assertNotIn("mettez d'abord", texte)
