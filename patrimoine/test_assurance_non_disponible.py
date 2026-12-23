"""Attestation d'assurance « Non disponible » : on ne la demande pas pour l'échéance en cours. La ligne quitte « À faire »
(accueil et page), l'envoi automatique ne la réclame pas, la fiche du bail l'affiche, et elle revient à l'échéance suivante."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import envois_auto
from .models import (Bail, Bien, EnvoiAutomatique, JournalFait, Locataire, Lot, ParametresMail, Proprietaire,
                     ReglagesEnvois, _ajouter_mois)
from .rappels import a_faire, echeance_assurance
from .templatetags.tableau_bord import a_faire_groupes


@override_settings(ENVOI_MAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class AssuranceNonDisponibleTests(TestCase):
    def setUp(self):
        self.aujourdhui = timezone.localdate()
        self.client.force_login(User.objects.create_superuser("admin", "a@example.com", "x"))
        ParametresMail.objects.create(adresse="moi@gmail.com", mot_de_passe="x" * 16, nom_expediteur="Fabien")
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Saint Pierre", adresse="1 rue", code_postal="69000", ville="Lyon")
        lot = Lot.objects.create(bien=bien, designation="Apt 1", type=Lot.Type.APPARTEMENT)
        self.loc = Locataire.objects.create(civilite="M.", prenom="Paul", nom="MARTIN", email="pm@example.com")
        # échéance annuelle passée depuis 10 jours, attestation jamais reçue
        self.bail = Bail.objects.create(lot=lot, type=Bail.Type.NU, loyer_hc=Decimal("600"),
                                        date_debut=_ajouter_mois(self.aujourdhui - timedelta(days=10), -12))
        self.bail.locataires.add(self.loc)
        self.url = reverse("assurance_non_disponible", args=[self.bail.pk])

    def assurances(self, jour=None):
        return [i for i in a_faire(jour or self.aujourdhui) if i["genre"] == "assurances"]

    def test_bouton_sur_l_accueil_et_la_page_a_faire(self):
        self.assertEqual(self.assurances()[0]["non_disponible"], self.url)
        g = next(g for g in a_faire_groupes(a_faire(self.aujourdhui), self.aujourdhui) if g["categorie"] == "Assurance")
        self.assertEqual(g["non_disponible"], self.url)
        self.assertContains(self.client.get("/admin/"), f'action="{self.url}"')
        self.assertContains(self.client.get("/a-faire/?type=assurances"), "Non disponible")

    def test_non_disponible_retire_la_ligne_jusqu_a_l_echeance_suivante(self):
        echeance = echeance_assurance(self.bail, self.aujourdhui)
        r = self.client.post(self.url, {"next": "/a-faire/"})
        self.assertRedirects(r, "/a-faire/", fetch_redirect_response=False)
        self.bail.refresh_from_db()
        self.assertEqual(self.bail.assurance_non_disponible, echeance)
        self.assertIsNone(self.bail.date_attestation_assurance)  # pas notée « reçue »
        self.assertTrue(self.bail.rappel_assurance)  # le rappel annuel reste actif
        self.assertEqual(self.assurances(), [])
        self.assertEqual(self.assurances(self.aujourdhui + timedelta(days=200)), [])
        suivante = _ajouter_mois(echeance, 12)
        self.assertEqual(len(self.assurances(suivante)), 1)  # redemandée l'année suivante
        trace = JournalFait.objects.get(categorie="Assurance")
        self.assertIn("non disponible", trace.titre)
        self.assertIn(f"redemandée le {suivante:%d/%m/%Y}", trace.detail)

    def test_fiche_du_bail(self):
        page = self.client.get(reverse("admin:patrimoine_bail_change", args=[self.bail.pk])).content.decode()
        self.assertIn(self.url, page)
        self.client.post(self.url)
        page = self.client.get(reverse("admin:patrimoine_bail_change", args=[self.bail.pk])).content.decode()
        self.assertIn("Non disponible cette année", page)

    def test_attestation_recue_ensuite_reprend_le_cours_normal(self):
        self.client.post(self.url)
        self.client.post(reverse("rappel_fait", args=["assurance", self.bail.pk]))
        self.bail.refresh_from_db()
        self.assertEqual(self.bail.date_attestation_assurance, self.aujourdhui)
        self.assertEqual(len(self.assurances(_ajouter_mois(self.aujourdhui, 12))), 1)

    def test_envoi_automatique_ne_la_reclame_pas(self):
        self.bail.assurance_auto = "seul"
        self.bail.save()
        self.bail.refresh_from_db()
        self.assertIsNotNone(self.bail.assurance_auto_depuis)
        self.client.post(self.url)
        reglages = ReglagesEnvois.charger()
        envois_auto.assurances(reglages, self.aujourdhui)
        self.assertEqual(len(mail.outbox), 0)

    def test_envoi_a_valider_devient_sans_objet(self):
        self.bail.assurance_auto = "demander"
        self.bail.save()
        reglages = ReglagesEnvois.charger()
        envois_auto.assurances(reglages, self.aujourdhui)
        envoi = EnvoiAutomatique.objects.get(type=EnvoiAutomatique.Type.ASSURANCE)
        self.assertTrue(envois_auto.encore_utile(envoi))
        self.client.post(self.url)
        envoi.bail.refresh_from_db()
        self.assertFalse(envois_auto.encore_utile(envoi))
