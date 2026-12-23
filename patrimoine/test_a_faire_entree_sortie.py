"""Page « À faire » : les tâches d'un changement de locataire affichent « Entrée » ou « Sortie » au lieu de « Entrée et sortie »."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import Bail, Bien, ChangementLocataire, Locataire, Lot, Proprietaire, Tache
from .rappels import a_faire


class EtiquetteEntreeSortieTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="Apt")
        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2023, 5, 10), loyer_hc=Decimal("600"))
        bail.locataires.add(Locataire.objects.create(nom="DUPONT", prenom="Jean"))
        ChangementLocataire.objects.create(lot=self.lot, date_depart=date.today() + timedelta(days=5))

    def test_etiquette_selon_la_phase(self):
        items = [i for i in a_faire(date.today(), horizon_jours=400, avec_taches=True) if i["genre"] == "entrees"]
        phases = {t.libelle: t.phase for t in Tache.objects.filter(echeance__isnull=False)}
        self.assertTrue(items)
        for i in items:
            self.assertEqual(i["categorie"], "Entrée et sortie")  # regroupement inchangé sur l'accueil
            attendu = "Sortie" if phases[i["titre"]] == Tache.Phase.DEPART else "Entrée"
            self.assertEqual(i["etiquette"], attendu)
        self.assertIn("Sortie", {i["etiquette"] for i in items})

    def test_page_a_faire(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        r = self.client.get(reverse("a_faire"))
        self.assertNotContains(r, '<span class="categorie">Entrée et sortie</span>')
        self.assertContains(r, '<span class="categorie">Sortie</span>')
