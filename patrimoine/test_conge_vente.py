"""Écran des baux (date de sortie, pastilles du type) et rappel du congé pour vente des locations nues.
Toutes les données ci-dessous sont fictives."""
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import Bail, JournalFait, Locataire, Lot, Proprietaire, Bien
from .rappels import a_faire


class Base(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.proprio = Proprietaire.objects.create(nom="Fabien Test", type=Proprietaire.Type.NOM_PROPRE)
        bien = Bien.objects.create(proprietaire=self.proprio, nom="Rue des Tilleuls", adresse="2 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="Apt 2e")

    def bail(self, type=Bail.Type.NU, debut=date(2024, 7, 1), **champs):
        b = Bail.objects.create(lot=self.lot, type=type, date_debut=debut, loyer_hc=Decimal("600"), **champs)
        b.locataires.add(Locataire.objects.create(nom="MARTIN"))
        return b

    def conges(self, jour):
        return [i for i in a_faire(jour) if i["genre"] == "conges"]


class CongePourVenteTests(Base):
    def test_echeance_limite_et_rappel_personne_physique(self):
        conge = self.bail().conge_pour_vente(date(2026, 12, 2))
        self.assertEqual(conge, {"echeance": date(2027, 6, 30), "limite": date(2026, 12, 30), "rappel": date(2026, 11, 30)})

    def test_alerte_un_mois_avant_la_limite_seulement(self):
        self.bail()
        self.assertEqual(self.conges(date(2026, 11, 29)), [])
        items = self.conges(date(2026, 11, 30))
        self.assertEqual(len(items), 1)
        self.assertIn("avant le 30/12/2026", items[0]["titre"])
        self.assertIn("échéance le 30/06/2027", items[0]["detail"])
        self.assertTrue(items[0]["important"])

    def test_tacite_reconduction_apres_la_limite(self):
        b = self.bail()
        conge = b.conge_pour_vente(date(2026, 12, 31))  # limite du 30/12/2026 passée : bail reconduit jusqu'au 30/06/2030
        self.assertEqual(conge["echeance"], date(2030, 6, 30))
        self.assertEqual(self.conges(date(2026, 12, 31)), [])

    def test_societe_six_ans_et_duree_choisie(self):
        self.proprio.type = Proprietaire.Type.SARL_FAMILLE
        self.proprio.save()
        b = self.bail()
        self.assertEqual(b.conge_pour_vente(date(2026, 12, 2))["echeance"], date(2030, 6, 30))
        b.duree_annees = 3
        self.assertEqual(b.conge_pour_vente(date(2026, 12, 2))["echeance"], date(2027, 6, 30))

    def test_sci_trois_ans(self):
        self.proprio.type = Proprietaire.Type.SCI_IR
        self.proprio.save()
        self.assertEqual(self.bail().duree_location_nue, 3)

    def test_pas_pour_le_meuble_ni_si_sortie_prevue(self):
        self.bail(type=Bail.Type.MEUBLE)
        self.bail(debut=date(2024, 7, 2), date_fin=date(2027, 3, 31))
        self.assertEqual(self.conges(date(2026, 12, 1)), [])

    def test_fait_passe_a_l_echeance_suivante(self):
        b = self.bail()
        # jour fixé pendant la période d'alerte : le 1/1/2027, la limite du 30/12/2026 était passée et le test échouait
        with mock.patch("patrimoine.views.outils.timezone.localdate", return_value=date(2026, 12, 2)):
            self.client.post(reverse("rappel_fait", args=["conge", b.pk]), {"next": "/"})
        b.refresh_from_db()
        self.assertEqual(b.conge_vente_traite, date(2027, 6, 30))
        self.assertEqual(b.conge_pour_vente(date(2026, 12, 2))["echeance"], date(2030, 6, 30))
        self.assertTrue(JournalFait.objects.filter(categorie="Congé").exists())

    def test_ne_plus_rappeler(self):
        b = self.bail()
        self.client.post(reverse("ne_plus_rappeler", args=["conge", b.pk]))
        b.refresh_from_db()
        self.assertFalse(b.rappel_conge_vente)
        self.assertEqual(self.conges(date(2026, 12, 1)), [])

    def test_page_a_faire_et_fiche_du_bail(self):
        b = self.bail(debut=date.today() - timedelta(days=900))
        conge = b.conge_pour_vente()
        page = self.client.get(reverse("admin:patrimoine_bail_change", args=[b.pk])).content.decode()
        self.assertIn(f"{conge['limite']:%d/%m/%Y}", page)
        self.assertIn("rappel du congé pour vente", page.lower())
        self.client.get(reverse("a_faire"))  # la page s'affiche avec le nouveau type


class ListeDesBauxTests(Base):
    def test_date_de_sortie_et_pastilles(self):
        self.bail(date_fin=date(2026, 3, 31), actif=False)
        self.bail(type=Bail.Type.MEUBLE, debut=date(2026, 4, 1))
        page = self.client.get(reverse("admin:patrimoine_bail_changelist") + "?statut=tous", follow=True).content.decode()
        self.assertIn("date de sortie", page.lower())
        self.assertIn('<span class="pill bleu" title="Location meublée (1 an)">Meublé</span>', page)
        self.assertIn("31/03/2026", page)
