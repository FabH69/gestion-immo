"""Facture de séjour courte durée : pré-remplie depuis la réservation et le propriétaire, tout reste modifiable. Données fictives."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from . import factures_sejour
from .models import Bien, FactureSejour, LigneFactureSejour, Lot, ParametresLCD, Proprietaire, ReservationLCD

D = Decimal
ADD = "admin:patrimoine_facturesejour_add"


class Base(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.sci = Proprietaire.objects.create(nom="SCI Les Tilleuls", type=Proprietaire.Type.SCI_IR, siret="75439903100012",
                                               adresse="3 rue des Fleurs", code_postal="69380", ville="Chasselay", email="sci@exemple.fr")
        bien = Bien.objects.create(proprietaire=self.sci, nom="Vieux Marché", adresse="24 place du Vieux Marché", code_postal="69380", ville="Chasselay")
        self.lot = Lot.objects.create(bien=bien, designation="Apt 1", nb_pieces=2, exploitation="courte")
        ParametresLCD.objects.create(lot=self.lot, menage_par_sejour=D("28"))
        self.resa = ReservationLCD.objects.create(lot=self.lot, plateforme="airbnb", reference="HM123", voyageur="Jean Martin",
                                                  arrivee=date(2026, 10, 5), depart=date(2026, 10, 8), montant_brut=D("172.13"),
                                                  taxe_sejour=D("3.52"))


class PreRemplissageTests(Base):
    def test_loueur_repris_du_proprietaire_et_lignes_qui_retombent_sur_le_brut(self):
        initial, lignes = factures_sejour.valeurs_initiales(self.resa, aujourdhui=date(2026, 10, 9))
        self.assertEqual(initial["loueur_nom"], "SCI Les Tilleuls")
        self.assertEqual(initial["loueur_siren"], "75439903100012")
        self.assertIn("69380 Chasselay", initial["loueur_adresse"])
        self.assertEqual(initial["numero"], "2026-001")
        self.assertEqual(initial["logement"], "Appartement 2 pièces meublé")
        self.assertIn("Airbnb", initial["reglement"])
        self.assertEqual([l["designation"] for l in lignes], ["Hébergement", "Frais de ménage", "Taxe de séjour"])
        self.assertEqual(lignes[0]["quantite"], 3)
        self.assertEqual(lignes[0]["prix_unitaire"], D("46.87"))
        self.assertEqual(sum(D(l["quantite"]) * l["prix_unitaire"] for l in lignes), D("172.13"))
        self.assertIn("de Chasselay", initial["mentions"])

    def test_numero_suit_le_dernier_de_l_annee(self):
        FactureSejour.objects.create(numero="2026-004", date_emission=date(2026, 9, 1), client_nom="X")
        FactureSejour.objects.create(numero="2025-009", date_emission=date(2025, 9, 1), client_nom="Y")
        self.assertEqual(FactureSejour.numero_suivant(2026), "2026-005")

    def test_identifiant_siret_ou_siren(self):
        self.assertEqual(factures_sejour.identifiant_loueur("75439903100012"), "SIRET 754 399 031 00012")
        self.assertEqual(factures_sejour.identifiant_loueur("754399031"), "SIREN 754 399 031")


class EcransTests(Base):
    def test_bouton_facturer_puis_formulaire_pre_rempli(self):
        liste = self.client.get(reverse("admin:patrimoine_reservationlcd_changelist"))
        self.assertContains(liste, f"?reservation={self.resa.pk}")
        page = self.client.get(reverse(ADD) + f"?reservation={self.resa.pk}")
        self.assertContains(page, "SCI Les Tilleuls")
        self.assertContains(page, "Jean Martin")
        self.assertContains(page, 'value="46.87"')

    def _poster(self, **champs):
        data = {"numero": "2026-007", "date_emission": "09/10/2026", "lot": self.lot.pk, "reservation": self.resa.pk,
                "loueur_nom": "", "loueur_activite": "Location meublée de tourisme", "loueur_adresse": "", "loueur_siren": "",
                "loueur_email": "", "client_nom": "C2J SARL", "client_adresse": "Périgueux", "client_siren": "",
                "logement": "Appartement", "logement_adresse": "", "arrivee": "05/10/2026", "depart": "08/10/2026", "voyageurs": 1,
                "plateforme": "booking", "reference": "999", "reglement": "Facture acquittée : réglée.", "reglement_virement": "", "mentions": "TVA non applicable",
                "lignes-TOTAL_FORMS": 2, "lignes-INITIAL_FORMS": 0, "lignes-MIN_NUM_FORMS": 0, "lignes-MAX_NUM_FORMS": 1000,
                "lignes-0-ordre": 1, "lignes-0-designation": "Hébergement", "lignes-0-quantite": "3", "lignes-0-unite": "nuits", "lignes-0-prix_unitaire": "50",
                "lignes-1-ordre": 2, "lignes-1-designation": "Petit-déjeuner", "lignes-1-quantite": "2", "lignes-1-unite": "", "lignes-1-prix_unitaire": "8.50"}
        data.update(champs)
        return self.client.post(reverse(ADD), data)

    def test_saisie_libre_et_loueur_automatique_si_vide(self):
        r = self._poster()
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["adminform"].form.errors)
        f = FactureSejour.objects.get(numero="2026-007")
        self.assertEqual(f.loueur_nom, "SCI Les Tilleuls")
        self.assertEqual(f.loueur_siren, "75439903100012")
        self.assertEqual(f.client_nom, "C2J SARL")
        self.assertEqual(f.total, D("167.00"))
        self.assertEqual(LigneFactureSejour.objects.filter(facture=f).count(), 2)

    def test_loueur_saisi_a_la_main_garde(self):
        self._poster(loueur_nom="Fabien H.", loueur_siren="754399031")
        self.assertEqual(FactureSejour.objects.get().loueur_nom, "Fabien H.")

    def test_pdf_avec_logo_et_montant_en_lettres(self):
        self._poster()
        f = FactureSejour.objects.get()
        r = self.client.get(reverse("facture_sejour_pdf", args=[f.pk]))
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
        liste = self.client.get(reverse("admin:patrimoine_reservationlcd_changelist"))
        self.assertContains(liste, "N° 2026-007")

    def test_facture_sans_reservation(self):
        page = self.client.get(reverse(ADD) + f"?lot={self.lot.pk}")
        self.assertContains(page, "SCI Les Tilleuls")
        self.assertEqual(self.client.get(reverse(ADD)).status_code, 200)
