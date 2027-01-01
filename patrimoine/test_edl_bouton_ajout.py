"""État des lieux : bouton « + Ajouter un meuble » (inventaire du mobilier) ou « + Ajouter un élément » (autres pièces),
en haut et en bas de la pièce, qui ouvre le champ d'ajout du bas."""
from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase

from . import edl as logique
from .models import Bail, Bien, EtatDesLieux, Locataire, Lot, Proprietaire


class BoutonAjoutTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        proprio = Proprietaire.objects.create(nom="LMNP Test", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(nom="Imm", proprietaire=proprio, adresse="1 rue", code_postal="69000", ville="Lyon")
        lot = Lot.objects.create(bien=bien, designation="T1", configuration={"sejour": 1}, meuble=True)
        bail = Bail.objects.create(lot=lot, type=Bail.Type.MEUBLE, date_debut=date(2027, 1, 1), loyer_hc=600)
        bail.locataires.add(Locataire.objects.create(nom="MARTIN", prenom="Paul"))
        self.edl = EtatDesLieux.objects.create(bail=bail, type="entree", date=date(2027, 1, 1))
        logique.preparer(self.edl)
        self.url = f"/etats-des-lieux/{self.edl.pk}/saisie/"
        noms = [p for p, _ in logique.pieces(self.edl)]
        self.etape_inventaire = noms.index(logique.PIECE_INVENTAIRE) + 1

    def test_inventaire_bouton_ajouter_un_meuble_en_haut_et_en_bas(self):
        page = self.client.get(f"{self.url}?etape={self.etape_inventaire}").content.decode()
        self.assertEqual(page.count("Ajouter un meuble"), 2)
        self.assertIn('id="ajout-element"', page)
        self.assertIn("Nom du meuble (ex. Canapé, Lave-linge)", page)

    def test_autre_piece_bouton_ajouter_un_element(self):
        page = self.client.get(f"{self.url}?etape=1").content.decode()
        self.assertEqual(page.count("Ajouter un élément</button>"), 2)
        self.assertNotIn("Ajouter un meuble", page)

    def test_meuble_ajoute_a_la_fin_de_l_inventaire_avec_quantite(self):
        self.client.post(f"{self.url}?etape={self.etape_inventaire}", {"action": "ajouter", "nouvel_element": "Canapé"})
        dernier = self.edl.elements.filter(piece=logique.PIECE_INVENTAIRE).order_by("-ordre").first()
        self.assertEqual(dernier.nom, "Canapé")
        page = self.client.get(f"{self.url}?etape={self.etape_inventaire}").content.decode()
        self.assertIn(f'name="quantite-{dernier.pk}"', page)
