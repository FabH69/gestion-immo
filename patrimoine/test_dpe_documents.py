"""Fiche du lot : dépôt du DPE et de l'attestation ADEME, joints aux annexes des baux (ligne « Diagnostics »).
Toutes les données ci-dessous sont fictives."""
import io
import shutil
import tempfile
import zipfile
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from .annexes_bail import pieces_dpe_du_lot
from .models import Bail, Bien, DocumentAnnexe, Locataire, Lot, Proprietaire
from .signature import _annexes

PDF = b"%PDF-1.4 DPE fictif"


class DocumentsDpeTests(TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        reglage = self.settings(PRIVE_ROOT=self.dossier)
        reglage.enable()
        self.addCleanup(reglage.disable)
        self.addCleanup(shutil.rmtree, self.dossier, True)
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        proprio = Proprietaire.objects.create(nom="SCI Test", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(proprietaire=proprio, nom="Rue des Tilleuls", adresse="2 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=self.bien, designation="Apt 2e")
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2027, 2, 1), loyer_hc=Decimal("600"))
        self.bail.locataires.add(Locataire.objects.create(nom="MARTIN", prenom="Léa"))
        self.diagnostics = DocumentAnnexe.objects.get(nom="Diagnostics")
        self.bail.annexes.set([self.diagnostics])

    def deposer(self, **fichiers):
        for champ, contenu in fichiers.items():
            getattr(self.lot, champ).save(f"{champ}.pdf", SimpleUploadedFile(f"{champ}.pdf", contenu), save=False)
        self.lot.save()

    def test_champs_sur_la_fiche_du_lot(self):
        r = self.client.get(reverse("admin:patrimoine_lot_change", args=[self.lot.pk]))
        self.assertContains(r, 'name="fichier_dpe"')
        self.assertContains(r, 'name="attestation_dpe"')
        self.assertContains(r, "Document du DPE")

    def test_depot_et_ouverture(self):
        self.deposer(fichier_dpe=PDF)
        self.assertTrue(self.lot.fichier_dpe.name.startswith("dpe/"))
        r = self.client.get(reverse("admin:patrimoine_lot_change", args=[self.lot.pk]))
        self.assertContains(r, reverse("lot_fichier_dpe", args=[self.lot.pk, "fichier_dpe"]))
        r = self.client.get(reverse("lot_fichier_dpe", args=[self.lot.pk, "fichier_dpe"]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertEqual(b"".join(r.streaming_content), PDF)
        self.assertIn("DPE%20-%20Rue%20des%20Tilleuls", r["Content-Disposition"])
        self.assertEqual(self.client.get(reverse("lot_fichier_dpe", args=[self.lot.pk, "attestation_dpe"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("lot_fichier_dpe", args=[self.lot.pk, "notes"])).status_code, 404)

    def test_joints_au_bail_avec_la_ligne_diagnostics(self):
        self.deposer(fichier_dpe=PDF, attestation_dpe=b"%PDF attestation")
        self.assertEqual([c for c, _ in pieces_dpe_du_lot(self.bail)], ["fichier_dpe", "attestation_dpe"])
        r = self.client.get(reverse("admin:patrimoine_bail_change", args=[self.bail.pk]))
        self.assertContains(r, "Annexes à joindre")
        self.assertContains(r, "Attestation ADEME du DPE")
        z = self.client.get(reverse("annexes_du_bail_zip", args=[self.bail.pk]))
        with zipfile.ZipFile(io.BytesIO(z.content)) as f:
            noms = f.namelist()
            self.assertEqual(len(noms), 2)
            self.assertTrue(noms[0].startswith("DPE - Rue des Tilleuls"))
            self.assertEqual(f.read(noms[0]), PDF)
        self.assertEqual(len(_annexes(self.bail)), 2)

    def test_futur_bail_du_meme_lot(self):
        self.deposer(fichier_dpe=PDF)
        nouveau = Bail.objects.create(lot=self.lot, type=Bail.Type.MEUBLE, date_debut=date(2028, 1, 1), loyer_hc=Decimal("650"))
        nouveau.annexes.set([self.diagnostics])
        self.assertEqual(len(pieces_dpe_du_lot(nouveau)), 1)

    def test_pas_joint_si_diagnostics_decoche_ou_garage(self):
        self.deposer(fichier_dpe=PDF)
        self.bail.annexes.clear()
        self.assertEqual(pieces_dpe_du_lot(self.bail), [])
        garage = Bail.objects.create(lot=self.lot, type=Bail.Type.PARKING, date_debut=date(2027, 1, 1), loyer_hc=Decimal("80"))
        self.assertEqual(pieces_dpe_du_lot(garage), [])

    def test_sans_document_rien_ne_change(self):
        self.assertEqual(pieces_dpe_du_lot(self.bail), [])
        self.assertEqual(self.client.get(reverse("annexes_du_bail_zip", args=[self.bail.pk])).status_code, 404)
