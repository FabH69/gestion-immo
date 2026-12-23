"""Bail de garage / parking loué seul (Code civil) : modèle Word, dépôt en nombre de mois, préavis du bailleur et du locataire."""
import io
import re
import zipfile
from datetime import date
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from .admin.location import BailForm
from .champs import valeurs
from .models import Bail, Bien, Locataire, Lot, ModeleDocument, Proprietaire
from .models.outils import DocumentAnnexe
from .word import MODELES, champs_du_modele, remplir_docx


def texte(v):
    xml = zipfile.ZipFile(io.BytesIO(remplir_docx("bail_garage.docx", v))).read("word/document.xml").decode()
    return "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml))


class BailGarageTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Saint Pierre", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="Box 3", type=Lot.Type.GARAGE)
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.PARKING, date_debut=date(2027, 1, 1), loyer_hc=Decimal("80"),
                                        depot_garantie=Decimal("160"), depot_mois=2, preavis_bailleur_mois=1,
                                        preavis_locataire_mois=2, revision_annuelle=False)
        self.bail.locataires.add(Locataire.objects.create(nom="MARTIN", prenom="Léa", civilite="Mme"))

    def test_champs(self):
        v = valeurs(self.bail)
        self.assertEqual(v["Préavis_bailleur"], "un mois")
        self.assertEqual(v["Préavis_locataire"], "deux mois")
        self.assertEqual(v["Dépôt_mois"], "deux mois")
        self.assertEqual(v["Dépôt_mois_texte"], ", soit deux mois de loyer hors charges")

    def test_tous_les_champs_du_modele_sont_connus(self):
        v = valeurs(self.bail)
        from .word import normaliser

        connus = {normaliser(k) for k in v}
        inconnus = [c for c in champs_du_modele(MODELES / "bail_garage.docx") if normaliser(c) not in connus]
        self.assertEqual(inconnus, [])

    def test_bail_rempli(self):
        t = texte(valeurs(self.bail))
        self.assertIn("à l'initiative du BAILLEUR : un mois de préavis", t)
        self.assertIn("à l'initiative du LOCATAIRE : deux mois de préavis", t)
        self.assertIn("dépôt de garantie de 160 € (cent-soixante euros), soit deux mois de loyer hors charges", t)
        self.assertIn("résilié de plein droit", t)
        self.assertIn("Garage « Box 3 »", t)
        self.assertNotIn("RÉVISION DU LOYER", t)  # pas de révision prévue
        self.assertNotIn("CAUTION :", t)  # pas de garant
        self.assertNotIn("{", t)

    def test_sans_depot(self):
        self.bail.depot_garantie, self.bail.depot_mois = 0, None
        t = texte(valeurs(self.bail))
        self.assertNotIn("DÉPÔT DE GARANTIE", t)

    def test_modele_propose_sur_le_bail_garage_seulement(self):
        with (MODELES / "bail_garage.docx").open("rb") as f:
            m = ModeleDocument.objects.create(nom="Bail de garage", type="bail_garage", fichier=SimpleUploadedFile("g.docx", f.read()))
        self.assertTrue(m.convient(self.bail))
        nu = Bail(lot=self.lot, type=Bail.Type.NU)
        self.assertFalse(m.convient(nu))
        # les annexes d'habitation (notice, décrets) ne concernent pas un garage
        self.assertFalse(DocumentAnnexe(nom="Notice", types_bail="tous").convient(self.bail))
        self.assertTrue(DocumentAnnexe(nom="Notice", types_bail="tous").convient(nu))

    def test_depot_calcule_par_le_formulaire(self):
        donnees = {"lot": self.lot.pk, "type": "parking", "locataires": [], "date_debut": "2027-01-01", "loyer_hc": "75",
                   "charges": "0", "depot_garantie": "0", "depot_mois": "2", "jour_echeance": "1", "mode_charges": "aucune",
                   "destination": "habitation", "preavis_bailleur_mois": "1", "preavis_locataire_mois": "3"}
        form = BailForm(data=donnees)
        form.is_valid()
        self.assertEqual(form.cleaned_data["depot_garantie"], Decimal("150.00"))
        self.assertNotIn("depot_garantie", form.errors)

    def test_plafond_legal_toujours_verifie_en_location_nue(self):
        donnees = {"lot": self.lot.pk, "type": "nu", "date_debut": "2027-01-01", "loyer_hc": "500", "charges": "0",
                   "depot_garantie": "0", "depot_mois": "2", "jour_echeance": "1", "mode_charges": "aucune", "destination": "habitation",
                   "preavis_bailleur_mois": "1", "preavis_locataire_mois": "2"}
        form = BailForm(data=donnees)
        self.assertFalse(form.is_valid())
        self.assertIn("depot_garantie", form.errors)
