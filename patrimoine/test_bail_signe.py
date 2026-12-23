"""Suivi de la candidature : bouton « Bail signé » (signature électronique faite hors de l'appli) qui note la date et crée
tout de suite le premier loyer, au prorata des jours si l'entrée a lieu en cours de mois (26/12 : 6 jours sur 31)."""
import re
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from .models import Bail, Bien, Candidature, Echeance, Locataire, Lot, Proprietaire


def etats(page):
    return dict((cle, etat) for etat, cle in re.findall(r'class="suivi-etape (\S+)" data-etape="(\w+)"', page))


class BailSigneTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Vaugneray", adresse="1 rue", code_postal="69670", ville="Vaugneray")
        self.lot = Lot.objects.create(bien=bien, designation="Vaugneray")
        self.loc = Locataire.objects.create(nom="ILEKTI", prenom="Linda")
        self.c = Candidature.objects.create(lot=self.lot, statut="retenue", prenom="Linda", nom="Ilekti", locataire=self.loc,
                                          recue_le=timezone.now(), retenue_le=timezone.now(),
                                          confirmation_envoyee_le=timezone.now(), complete_le=timezone.now())
        self.client.force_login(User.objects.create_superuser("admin", "a@x.fr", "x"))

    def bail(self, debut=date(2026, 12, 26), loyer="600", charges="100"):
        b = Bail.objects.create(lot=self.lot, date_debut=debut, loyer_hc=Decimal(loyer), charges=Decimal(charges))
        b.locataires.add(self.loc)
        return b

    def fiche(self):
        return self.client.get(f"/admin/patrimoine/candidature/{self.c.pk}/change/").content.decode()

    def signer(self, quand="2026-12-11"):
        return self.client.post(f"/candidatures/{self.c.pk}/bail-signe/", {"date_signature": quand}, follow=True).content.decode()

    def test_premier_loyer_au_prorata(self):
        p = self.bail().premier_loyer()
        self.assertEqual((p["jours"], p["nb_jours"], p["prorata"]), (6, 31, True))
        self.assertEqual((p["loyer_hc"], p["charges"], p["total"]), (Decimal("116.13"), Decimal("19.35"), Decimal("135.48")))

    def test_etape_bail_signe_en_attente_affiche_le_montant(self):
        self.bail()
        page = self.fiche()
        self.assertEqual(etats(page)["signe"], "courante")
        self.assertIn("Premier loyer (du 26/12/2026 au 31/12/2026, 6 jours sur 31) : 135,48 €", page)
        self.assertIn('name="date_signature"', page)
        self.assertIn(">Bail signé</button>", page)

    def test_sans_bail_etape_a_venir(self):
        c = Candidature.objects.create(lot=self.lot, statut="retenue", prenom="Paul", nom="X")
        page = self.client.get(f"/admin/patrimoine/candidature/{c.pk}/change/").content.decode()
        self.assertEqual(etats(page)["signe"], "a-venir")
        self.assertNotIn(">Bail signé</button>", page)

    def test_bouton_note_la_signature_et_cree_le_premier_loyer(self):
        b = self.bail()
        self.assertFalse(Echeance.objects.filter(bail=b).exists())
        page = self.signer()
        b.refresh_from_db()
        self.assertEqual(b.signe_le, date(2026, 12, 11))
        e = Echeance.objects.get(bail=b)
        self.assertEqual((e.periode, e.loyer_hc, e.charges), (date(2026, 12, 1), Decimal("116.13"), Decimal("19.35")))
        self.assertIn("Bail signé le 11/12/2026", page)
        self.assertIn("135,48 €", page)
        self.assertEqual(etats(page)["signe"], "faite")
        self.assertIn("Voir le loyer", page)

    def test_premier_loyer_du_a_la_date_d_entree(self):
        # entrée le 26/12, jour d'échéance le 3 : le premier loyer est dû le 26/12, pas le 03/12 (sinon « en retard »
        # avant même l'entrée du locataire) ; les mois suivants restent au 3
        b = self.bail()
        b.jour_echeance = 3
        b.save()
        self.signer()
        self.assertEqual(Echeance.objects.get(bail=b).date_exigibilite, date(2026, 12, 26))
        self.assertEqual(b.date_exigibilite_du_mois(date(2027, 1, 1)), date(2027, 1, 3))

    def test_deux_clics_un_seul_loyer(self):
        b = self.bail()
        self.signer()
        self.signer()
        self.assertEqual(Echeance.objects.filter(bail=b).count(), 1)

    def test_entree_le_1er_mois_complet(self):
        b = self.bail(debut=date(2027, 1, 1))
        self.signer()
        e = Echeance.objects.get(bail=b)
        self.assertEqual((e.periode, e.loyer_hc + e.charges), (date(2027, 1, 1), Decimal("700")))
        self.assertIn("Premier loyer (mois complet de 01/2027) : 700 €", self.fiche())
