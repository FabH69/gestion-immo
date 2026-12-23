"""Candidatures conclues (retenu, bail créé et signé, dépôt de garantie reçu) rangées dans les archives, avec les non
retenues du même logement ; « Ressortir des archives » les remet en cours pour de bon."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from .models import Bail, Bien, Candidature, Locataire, Lot, MouvementDepot, Proprietaire

LISTE = "/admin/patrimoine/candidature/"


class CandidatureArchivesTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Vaugneray", adresse="1 rue", code_postal="69670", ville="Vaugneray")
        self.lot = Lot.objects.create(bien=bien, designation="T2")
        self.loc = Locataire.objects.create(nom="ILEKTI", prenom="Linda")
        self.autre = Candidature.objects.create(lot=self.lot, statut="refusee", prenom="Paul", nom="Zorglub", recue_le=timezone.now())
        self.c = Candidature.objects.create(lot=self.lot, statut="retenue", prenom="Linda", nom="Ilekti", locataire=self.loc,
                                          recue_le=timezone.now(), retenue_le=timezone.now(), complete_le=timezone.now())
        self.ailleurs = Candidature.objects.create(lot=Lot.objects.create(bien=bien, designation="T3"), statut="refusee", nom="Farfadet")
        self.client.force_login(User.objects.create_superuser("admin", "a@x.fr", "x"))

    def bail(self, debut=None, depot="600", signe=True):
        b = Bail.objects.create(lot=self.lot, date_debut=debut or timezone.localdate() + timedelta(days=10), loyer_hc=Decimal("600"),
                                charges=Decimal("50"), depot_garantie=Decimal(depot), signe_le=timezone.localdate() if signe else None)
        b.locataires.add(self.loc)
        return b

    def encaisser(self, bail, montant):
        MouvementDepot.objects.create(bail=bail, date=timezone.localdate(), montant=Decimal(montant))

    def liste(self, etat=""):
        return self.client.get(LISTE + (f"?etat={etat}" if etat else "")).content.decode()

    def test_conclue_va_aux_archives_avec_les_non_retenues(self):
        self.encaisser(self.bail(), "600")
        page = self.liste()
        self.assertIn("rangé dans les archives", page)
        self.assertNotIn("Ilekti", page)
        self.assertNotIn("Zorglub", page)
        self.assertIn("Farfadet", page)  # autre logement : reste en cours
        archives = self.liste("archives")
        self.assertIn("Ilekti", archives)
        self.assertIn("Zorglub", archives)
        self.assertIn("Archives · 2", archives)

    def test_depot_partiel_reste_en_cours(self):
        b = self.bail()
        self.encaisser(b, "300")
        self.assertIn("Ilekti", self.liste())
        self.assertEqual(self.c.reste_avant_archives(), ["dépôt de garantie reçu (300,00 € sur 600,00 €)"])
        self.encaisser(b, "300")
        self.assertNotIn("Ilekti", self.liste())

    def test_bail_sans_depot(self):
        self.bail(depot="0")
        self.assertNotIn("Ilekti", self.liste())

    def test_bail_a_signer_ou_visale_a_faire_reste_en_cours(self):
        b = self.bail(depot="0", signe=False)
        self.assertEqual(self.c.reste_avant_archives(), ["bail signé"])
        self.c.type_garantie = "visale"
        self.c.save()
        b.signe_le = timezone.localdate()
        b.save()
        self.assertEqual(self.c.reste_avant_archives(), ["contrat Visale complété"])
        self.assertIn("Ilekti", self.liste())
        fiche = self.client.get(f"{LISTE}{self.c.pk}/change/").content.decode()
        self.assertIn("Ira dans les archives une fois : contrat Visale complété.", fiche)

    def test_bail_commence_sans_bouton_signe(self):
        """Ancien dossier : bail déjà commencé, jamais passé par « Bail signé »."""
        self.bail(debut=date(2025, 3, 1), depot="0", signe=False)
        self.assertEqual(self.c.reste_avant_archives(), [])

    def test_sans_bail_reste_en_cours(self):
        self.assertEqual(self.c.reste_avant_archives(), ["bail créé"])
        self.assertIn("Ilekti", self.liste())

    def test_ressortir_puis_ne_revient_pas_seule(self):
        self.encaisser(self.bail(), "600")
        self.liste()
        fiche = self.client.get(f"{LISTE}{self.c.pk}/change/").content.decode()
        self.assertIn("Archivée le", fiche)
        self.assertIn("Ressortir des archives", fiche)
        self.client.post(f"{LISTE}{self.c.pk}/archives/")
        self.assertIn("Ilekti", self.liste())
        self.c.refresh_from_db()
        self.assertTrue(self.c.hors_archives)
        # rangée de nouveau à la main depuis la fiche
        self.client.post(f"{LISTE}{self.c.pk}/archives/")
        self.assertNotIn("Ilekti", self.liste())

    def test_actions_de_la_liste(self):
        self.client.post(LISTE, {"action": "archiver", "_selected_action": [self.ailleurs.pk]})
        self.assertNotIn("Farfadet", self.liste())
        self.assertIn("Ressortir des archives", self.liste("archives"))
        self.client.post(LISTE + "?etat=archives", {"action": "ressortir", "_selected_action": [self.ailleurs.pk]})
        self.assertIn("Farfadet", self.liste())
