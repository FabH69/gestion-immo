"""Formulaire « Ajouter / modifier un état des lieux » : électricité HP / HC et photos des compteurs,
avec le même stockage que la saisie pièce par pièce (« HP … / HC … » et PhotoEDL.compteur)."""
import io
import shutil
import tempfile
from datetime import date

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from PIL import Image

from .models import Bail, Bien, EtatDesLieux, Lot, PhotoEDL, Proprietaire


def _photo(nom="c.jpg"):
    tampon = io.BytesIO()
    Image.new("RGB", (300, 200), (10, 120, 200)).save(tampon, "JPEG")
    return SimpleUploadedFile(nom, tampon.getvalue(), content_type="image/jpeg")


class FormulaireEdlCompteursTests(TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        reglage = self.settings(PRIVE_ROOT=self.dossier)
        reglage.enable()
        self.addCleanup(reglage.disable)
        self.addCleanup(shutil.rmtree, self.dossier, True)
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        proprio = Proprietaire.objects.create(nom="SCI Formulaire", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(nom="Imm", proprietaire=proprio, adresse="1 rue A", code_postal="69000", ville="Lyon")
        lot = Lot.objects.create(bien=bien, designation="T2")
        self.bail = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2026, 12, 1), loyer_hc=650)

    def _donnees(self, **extra):
        donnees = {"bail": self.bail.pk, "type": "entree", "date": "2026-12-01", "elec_hp": "", "elec_hc": "",
                   "compteur_electricite": "", "compteur_gaz": "", "compteur_eau_froide": "", "compteur_eau_chaude": "",
                   "nb_cles": "", "nouvelle_adresse": "", "observations": ""}
        donnees.update(extra)
        return donnees

    def test_ajout_affiche_hp_hc_et_photos(self):
        page = self.client.get("/admin/patrimoine/etatdeslieux/add/").content.decode()
        self.assertIn('name="elec_hp"', page)
        self.assertIn('name="elec_hc"', page)
        self.assertIn('name="photos_electricite"', page)
        self.assertIn('name="photos_eau_froide"', page)
        self.assertIn('enctype="multipart/form-data"', page)

    def test_ajout_hp_hc_et_photos(self):
        reponse = self.client.post("/admin/patrimoine/etatdeslieux/add/", self._donnees(
            elec_hp="12345", elec_hc="6789", photos_electricite=[_photo(), _photo("d.jpg")], photos_gaz=[_photo()]))
        self.assertEqual(reponse.status_code, 302)
        edl = EtatDesLieux.objects.get()
        self.assertEqual(edl.compteur_electricite, "HP 12345 / HC 6789")
        self.assertEqual(sorted(edl.photos.values_list("compteur", flat=True)), ["electricite", "electricite", "gaz"])
        self.assertTrue(all(p.empreinte and p.element_id is None for p in edl.photos.all()))
        # en modification : HP / HC séparés, photos affichées avec « supprimer »
        page = self.client.get(f"/admin/patrimoine/etatdeslieux/{edl.pk}/change/").content.decode()
        self.assertIn('name="elec_hp" value="12345"', page)
        self.assertIn('name="elec_hc" value="6789"', page)
        self.assertEqual(page.count('name="supprimer_photo_compteur"'), 3)

    def test_index_unique_et_suppression_photo(self):
        edl = EtatDesLieux.objects.create(bail=self.bail, type="entree", date=date(2026, 12, 1), compteur_electricite="HP 1 / HC 2")
        self.client.post(f"/admin/patrimoine/etatdeslieux/{edl.pk}/change/", self._donnees(photos_eau_froide=[_photo()]))
        photo = edl.photos.get()
        self.client.post(f"/admin/patrimoine/etatdeslieux/{edl.pk}/change/",
                         self._donnees(compteur_electricite="4567", supprimer_photo_compteur=[str(photo.pk)]))
        edl.refresh_from_db()
        self.assertEqual(edl.compteur_electricite, "4567")
        self.assertFalse(PhotoEDL.objects.filter(pk=photo.pk).exists())

    def test_signe_reste_en_lecture(self):
        edl = EtatDesLieux.objects.create(bail=self.bail, type="entree", date=date(2026, 12, 1),
                                          compteur_electricite="HP 1 / HC 2", signe_le=timezone.now())
        self.assertEqual(self.client.post(f"/admin/patrimoine/etatdeslieux/{edl.pk}/change/",
                                          self._donnees(compteur_electricite="9", photos_gaz=[_photo()])).status_code, 403)
        page = self.client.get(f"/admin/patrimoine/etatdeslieux/{edl.pk}/change/")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn('name="photos_gaz"', page.content.decode())
        self.assertIn("photos des compteurs", page.content.decode().lower())
        self.assertFalse(edl.photos.exists())
