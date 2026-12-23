"""État des lieux : photos envoyées réduites par le téléphone (date de prise de vue transmise à part),
vignettes légères et gardées en cache pour l'écran de saisie, photo gardée (et son empreinte) inchangée."""
import hashlib
import io
import shutil
import tempfile
from datetime import date

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from PIL import Image

from . import edl as logique
from .models import Bail, Bien, EtatDesLieux, Locataire, Lot, Proprietaire


def _photo(taille=(300, 200), nom="p.jpg"):
    tampon = io.BytesIO()
    Image.new("RGB", taille, (10, 120, 200)).save(tampon, "JPEG")
    return SimpleUploadedFile(nom, tampon.getvalue(), content_type="image/jpeg")


class PhotosRapidesTests(TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        reglage = self.settings(PRIVE_ROOT=self.dossier)
        reglage.enable()
        self.addCleanup(reglage.disable)
        self.addCleanup(shutil.rmtree, self.dossier, True)
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        proprio = Proprietaire.objects.create(nom="SCI Photos", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(nom="Imm", proprietaire=proprio, adresse="1 rue", code_postal="69000", ville="Lyon")
        lot = Lot.objects.create(bien=bien, designation="T1", configuration={"sejour": 1})
        bail = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2026, 12, 1), loyer_hc=500)
        bail.locataires.add(Locataire.objects.create(nom="MARTIN", prenom="Paul"))
        self.edl = EtatDesLieux.objects.create(bail=bail, type="entree", date=date(2026, 12, 1))
        logique.preparer(self.edl)
        self.url = f"/etats-des-lieux/{self.edl.pk}/saisie/"
        self.element = logique.pieces(self.edl)[0][1][0]
        self.rang = len(logique.pieces(self.edl)) + 1

    def test_date_de_prise_de_vue_envoyee_par_le_telephone(self):
        self.client.post(f"{self.url}?etape=1", {"action": "photos", "ancre": self.element.pk,
                                                  f"photos-{self.element.pk}": [_photo(), _photo()],
                                                  f"prise_le-photos-{self.element.pk}": ["2026:12:22 19:54:10", ""]})
        photos = list(self.element.photos.order_by("pk"))
        self.assertEqual(len(photos), 2)
        self.assertEqual(timezone.localtime(photos[0].prise_le).strftime("%d/%m/%Y %H:%M:%S"), "22/12/2026 19:54:10")
        self.assertIsNone(photos[1].prise_le)

    def test_date_compteur_et_date_invalide_ignoree(self):
        self.client.post(f"{self.url}?etape={self.rang}", {"action": "photos", "photos-compteur-gaz": [_photo()],
                                                            "prise_le-photos-compteur-gaz": ["n'importe quoi"]})
        self.assertIsNone(self.edl.photos.get(compteur="gaz").prise_le)
        self.client.post(f"{self.url}?etape={self.rang}", {"action": "photos", "photos-compteur-eau_froide": [_photo()],
                                                            "prise_le-photos-compteur-eau_froide": ["2026:01:02 03:04:05"]})
        self.assertEqual(self.edl.photos.get(compteur="eau_froide").prise_le.year, 2026)

    def test_vignette_legere_en_cache_et_photo_intacte(self):
        photo = logique.enregistrer_photo(self.element, _photo((3000, 2000)))
        chemin = f"/prive/{photo.image.name}"
        page = self.client.get(f"{self.url}?etape=1").content.decode()
        self.assertIn(f'src="{chemin}?vignette=1"', page)
        self.assertIn(f'href="{chemin}"', page)
        reponse = self.client.get(f"{chemin}?vignette=1")
        self.assertEqual(reponse["Content-Type"], "image/jpeg")
        self.assertIn("max-age", reponse["Cache-Control"])
        image = Image.open(io.BytesIO(reponse.content))
        self.assertLessEqual(max(image.size), logique.TAILLE_VIGNETTE)
        # la photo complète reste celle qui porte l'empreinte
        complete = self.client.get(chemin)
        self.assertIn("max-age", complete["Cache-Control"])
        self.assertEqual(hashlib.sha256(b"".join(complete.streaming_content)).hexdigest(), photo.empreinte)

    def test_autres_fichiers_prives_sans_cache(self):
        from .models import stockage_prive

        stockage_prive().save("pieces/x.txt", io.BytesIO(b"x"))
        reponse = self.client.get("/prive/pieces/x.txt")
        self.assertEqual(reponse.status_code, 200)
        self.assertNotIn("max-age", reponse.get("Cache-Control", ""))
