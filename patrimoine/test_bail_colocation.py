"""Bail de colocation : un seul bail avec 2 à 5 colocataires, chacun décrit dans le bail Word (nu et meublé), clause de solidarité
(aussi au meublé), fin de la solidarité du colocataire partant (art. 8-1 loi 1989) et part indicative de chacun."""
import io
import re
import zipfile
from datetime import date

from django.test import TestCase

from .champs import valeurs
from .models import Bail, Bien, Locataire, Lot, Proprietaire
from .word import champs_du_modele, remplir_docx, MODELES


def texte(modele, v):
    xml = zipfile.ZipFile(io.BytesIO(remplir_docx(modele, v))).read("word/document.xml").decode()
    return "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml))


class BailColocationTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Maison", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="T5")
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.MEUBLE, date_debut=date(2026, 9, 1), loyer_hc=1500, charges=150)
        self.locs = [Locataire.objects.create(nom=n, prenom=p, civilite="M.") for n, p in
                     (("ALPHA", "Ana"), ("BRAVO", "Bob"), ("CHARLIE", "Chloé"), ("DELTA", "Dan"))]

    def test_un_seul_locataire_pas_de_colocation(self):
        self.bail.locataires.add(self.locs[0])
        v = valeurs(self.bail)
        self.assertEqual((v["Colocation"], v["Colocation3"], v["Nb_colocataires"], v["Part_loyer_coloc"], v["Nom_Loc3"]), ("", "", "", "", ""))
        for modele in ("bail_nu.docx", "bail_meuble.docx"):
            t = texte(modele, v)
            self.assertNotIn("COLOCATAIRE", t)
            self.assertNotIn("À titre indicatif", t)
            self.assertNotIn("{", t)
        self.assertIn("Clause de solidarité", texte("bail_meuble.docx", v))

    def test_quatre_colocataires(self):
        self.bail.locataires.add(*self.locs)
        v = valeurs(self.bail)
        self.assertEqual((v["Nb_colocataires"], v["Part_loyer_coloc"], v["Colocation4"], v["Colocation5"]), (4, "412,50", "Oui", ""))
        for modele in ("bail_nu.docx", "bail_meuble.docx"):
            t = texte(modele, v)
            for loc in self.locs:
                self.assertIn(f"{loc.prenom} {loc.nom}", t)
            self.assertIn("3E COLOCATAIRE", t)
            self.assertIn("4E COLOCATAIRE", t)
            self.assertNotIn("5E COLOCATAIRE", t)
            self.assertIn("une part de 412,50 € par mois pour chacun des 4 colocataires", t)
            self.assertIn("au plus tard six mois après la date d’effet du congé", t)
            self.assertIn("solidarité et indivisibilité", t)
            self.assertNotIn("{", t)

    def test_champs_des_modeles_tous_connus(self):
        self.bail.locataires.add(*self.locs)
        connus = set(valeurs(self.bail))
        for modele in ("bail_nu.docx", "bail_meuble.docx"):
            noms = [n for n in champs_du_modele(MODELES / modele) if re.search(r"(?i)loc[345]|coloc", n)]
            self.assertTrue(noms)
            self.assertEqual([n for n in noms if n not in connus], [])
