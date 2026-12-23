"""Bail : « Date de parution » de l'IRL à côté de l'indice de référence, écrite dans le bail (« …, publié le 15/10/2025 »)."""
import io
import re
import zipfile
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from .champs import valeurs
from .models import Bail, Bien, Locataire, Lot, Proprietaire, RevisionLoyer
from .word import remplir_docx


def texte(modele, v):
    xml = zipfile.ZipFile(io.BytesIO(remplir_docx(modele, v))).read("word/document.xml").decode()
    return "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml))


class IrlDateParutionTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="Apt A")
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2026, 1, 1), loyer_hc=600,
                                        irl_trimestre="T3", irl_valeur=Decimal("145.77"), indice_reference="IRL T3 2025 : 145,77",
                                        irl_date_parution=date(2025, 10, 15))
        self.bail.locataires.add(Locataire.objects.create(nom="VU", prenom="Alain", civilite="M."))

    def test_champs_word(self):
        v = valeurs(self.bail)
        self.assertEqual(v["IRL_Date_parution"], "15/10/2025")
        self.assertEqual(v["IRL_Publication"], ", publié le 15/10/2025")

    def test_bail_nu_meuble_caution(self):
        v = valeurs(self.bail)
        self.assertIn("valeur 145,77, publié le 15/10/2025.", texte("bail_nu.docx", v))
        self.assertIn("(3e trimestre 2025, publié le 15/10/2025)", texte("bail_meuble.docx", v))
        self.assertIn("3e trimestre 2025, publié le 15/10/2025)", texte("acte_cautionnement.docx", v))

    def test_sans_date_rien_d_ecrit(self):
        self.bail.irl_date_parution = None
        self.bail.save()
        self.bail.refresh_from_db()
        t = texte("bail_nu.docx", valeurs(self.bail))
        self.assertIn("valeur 145,77.", t)
        self.assertNotIn("publié le", t.split("valeur 145,77")[1][:20])

    def test_reprise_depuis_un_autre_bail(self):
        autre = Bail.objects.create(lot=Lot.objects.create(bien=self.lot.bien, designation="B"), type=Bail.Type.NU,
                                    date_debut=date(2026, 2, 1), loyer_hc=500, irl_trimestre="T3", irl_valeur=Decimal("145.77"))
        self.assertEqual(autre.irl_date_parution, date(2025, 10, 15))

    def test_revision_efface_la_date(self):
        r = RevisionLoyer.objects.create(bail=self.bail, date_effet=date(2027, 1, 1), ancien_loyer=600, ancien_irl=Decimal("145.77"),
                                         nouvel_irl=Decimal("147.00"), trimestre="T3 2026", nouveau_loyer=Decimal("605.06"))
        r.appliquer()
        self.bail.refresh_from_db()
        self.assertIsNone(self.bail.irl_date_parution)

    def test_formulaire_et_bail_html(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        page = self.client.get(f"/admin/patrimoine/bail/{self.bail.pk}/change/").content.decode()
        self.assertIn('name="irl_date_parution"', page)
        self.assertIn("Date de parution de l&#x27;IRL", page)
