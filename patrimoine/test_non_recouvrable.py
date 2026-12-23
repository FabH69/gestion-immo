"""Bouton « Non recouvrable » d'un loyer impayé : le loyer est annulé (plus un impayé, pas une recette), la date et le
motif restent sur le loyer, et on peut revenir en arrière."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import relances
from .models import Bail, Bien, Echeance, Locataire, Lot, Paiement, Proprietaire, Versement


class LoyerNonRecouvrableTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Pontcharra", adresse="1 rue", code_postal="38530", ville="Pontcharra")
        lot = Lot.objects.create(bien=bien, designation="T2")
        self.bail = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2025, 1, 1), loyer_hc=D("600"), charges=D("50"),
                                        jour_echeance=1)
        self.bail.locataires.add(Locataire.objects.create(nom="DURAND"))
        mois = (timezone.localdate().replace(day=1) - timedelta(days=40)).replace(day=1)
        self.e = Echeance.objects.create(bail=self.bail, periode=mois, loyer_hc=D("600"), charges=D("50"), date_exigibilite=mois)
        Paiement.recu(self.e, mois, D("200"))  # payé en partie : 450 € restent dus
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.url = reverse("loyer_non_recouvrable", args=[self.e.pk])

    def test_declarer_annule_le_reste_du(self):
        self.assertEqual(len(relances.impayes(self.bail)), 1)
        page = self.client.get(self.url)
        self.assertContains(page, "Déclarer non recouvrable (450")
        r = self.client.post(self.url, {"motif": "parti sans laisser d'adresse", "next": "/impayes/relancer/"})
        self.assertRedirects(r, "/impayes/relancer/", fetch_redirect_response=False)
        self.e.refresh_from_db()
        self.assertEqual((self.e.statut, self.e.reste_du, self.e.montant_non_recouvrable), (Echeance.Statut.PAYE, 0, D("450")))
        self.assertEqual(self.e.non_recouvrable_le, timezone.localdate())
        self.assertEqual(self.e.motif_remise, "Non recouvrable : parti sans laisser d'adresse")
        self.assertEqual(relances.impayes(self.bail), [])  # plus un impayé
        self.assertEqual(Paiement.objects.count(), 1)  # pas de recette créée, le paiement de 200 € reste
        self.assertEqual(Versement.objects.count(), 1)
        self.assertEqual(Versement.repartition_proposee(self.bail, D("450")), [])  # un encaissement ne le règle plus

    def test_liste_et_fiche(self):
        liste = self.client.get(reverse("admin:patrimoine_echeance_changelist") + "?reglement=tous")
        self.assertContains(liste, self.url)  # lien « Non recouvrable » sur le loyer en retard
        fiche = reverse("admin:patrimoine_echeance_change", args=[self.e.pk])
        self.assertContains(self.client.get(fiche), "Non recouvrable</a>")
        self.client.post(self.url, {"motif": ""})
        self.e.refresh_from_db()
        self.assertEqual(self.e.motif_remise, "Non recouvrable")
        self.assertContains(self.client.get(liste.request["PATH_INFO"] + "?reglement=tous"), "✗ Non recouvrable")
        self.assertContains(self.client.get(fiche), "Annuler « non recouvrable »")

    def test_reprendre(self):
        self.e.declarer_non_recouvrable("insolvable")
        r = self.client.post(self.url, {"action": "reprendre"})
        self.assertRedirects(r, reverse("admin:patrimoine_echeance_change", args=[self.e.pk]), fetch_redirect_response=False)
        self.e.refresh_from_db()
        self.assertEqual((self.e.statut, self.e.reste_du, self.e.remise, self.e.motif_remise, self.e.non_recouvrable_le),
                         (Echeance.Statut.PARTIEL, D("450"), 0, "", None))
        self.assertEqual(len(relances.impayes(self.bail)), 1)

    def test_rien_a_annuler_sur_un_loyer_solde(self):
        Paiement.recu(self.e, self.e.periode, D("450"))
        self.e.refresh_from_db()
        self.assertFalse(self.e.declarer_non_recouvrable())
        self.assertContains(self.client.get(self.url), "rien à annuler")

    def test_relances_proposent_le_bouton(self):
        page = self.client.get(f"/impayes/relancer/?bail={self.bail.pk}")
        self.assertContains(page, self.url)
