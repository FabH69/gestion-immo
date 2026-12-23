"""État des lieux : électricité HP / HC, photos des compteurs, notes « à faire avant la prochaine entrée » (hors document)
et envoi du PDF signé au locataire par mail."""
import io
import shutil
import tempfile
from datetime import date

from django.contrib.auth.models import User
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

from . import edl as logique
from .models import Bail, Bien, EtatDesLieux, Locataire, Lot, ParametresMail, PhotoEDL, Proprietaire, Rappel

SIGNATURE = "data:image/png;base64," + "A" * 300


def _photo(nom="c.jpg"):
    tampon = io.BytesIO()
    Image.new("RGB", (300, 200), (10, 120, 200)).save(tampon, "JPEG")
    return SimpleUploadedFile(nom, tampon.getvalue(), content_type="image/jpeg")


class CompteursNotesEnvoiTests(TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        reglage = self.settings(PRIVE_ROOT=self.dossier)
        reglage.enable()
        self.addCleanup(reglage.disable)
        self.addCleanup(shutil.rmtree, self.dossier, True)
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        proprio = Proprietaire.objects.create(nom="SCI Compteurs", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(nom="Imm", proprietaire=proprio, adresse="4 rue des Lilas", code_postal="69000", ville="Lyon")
        lot = Lot.objects.create(bien=self.bien, designation="T2", configuration={"sejour": 1})
        self.bail = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2026, 12, 1), loyer_hc=650)
        self.bail.locataires.add(Locataire.objects.create(nom="DURAND", prenom="Lea", email="lea@exemple.fr"))
        self.edl = EtatDesLieux.objects.create(bail=self.bail, type="entree", date=date(2026, 12, 1))
        logique.preparer(self.edl)
        self.url = f"/etats-des-lieux/{self.edl.pk}/saisie/"
        self.rang = len(logique.pieces(self.edl)) + 1  # étape « Compteurs et clés »

    def test_hp_hc_enregistres_au_format_du_bail(self):
        page = self.client.get(f"{self.url}?etape={self.rang}").content.decode()
        self.assertIn("Heures pleines (HP)", page)
        self.assertIn("Heures creuses (HC)", page)
        self.client.post(f"{self.url}?etape={self.rang}", {"elec_hp": "12345", "elec_hc": "6789", "elec_base": "", "compteur_eau_froide": "321"})
        self.edl.refresh_from_db()
        self.bail.refresh_from_db()
        self.assertEqual(self.edl.compteur_electricite, "HP 12345 / HC 6789")
        self.assertEqual(self.bail.index_elec_entree, "HP 12345 / HC 6789")
        page = self.client.get(f"{self.url}?etape={self.rang}").content.decode()
        self.assertIn('name="elec_hp" value="12345"', page)
        self.assertIn('name="elec_hc" value="6789"', page)
        # index unique (sans heures creuses)
        self.client.post(f"{self.url}?etape={self.rang}", {"elec_hp": "", "elec_hc": "", "elec_base": "4567"})
        self.edl.refresh_from_db()
        self.assertEqual(self.edl.compteur_electricite, "4567")

    def test_separer_hp_hc(self):
        self.assertEqual(logique.separer_hp_hc("HP 12345 / HC 6789"), ("12345", "6789", ""))
        self.assertEqual(logique.separer_hp_hc("hp: 1 ; hc: 2"), ("1", "2", ""))
        self.assertEqual(logique.separer_hp_hc("98765"), ("", "", "98765"))

    def test_photos_compteur_electricite_et_eau(self):
        self.client.post(f"{self.url}?etape={self.rang}", {"action": "photos", "ancre": "electricite",
                                                            "photos-compteur-electricite": [_photo()], "photos-compteur-eau_froide": [_photo()]})
        self.assertEqual(sorted(self.edl.photos.values_list("compteur", flat=True)), ["eau_froide", "electricite"])
        photo = self.edl.photos.get(compteur="electricite")
        self.assertIsNone(photo.element)
        page = self.client.get(f"{self.url}?etape={self.rang}").content.decode()
        self.assertIn("Photo du compteur", page)
        self.assertIn(f'value="photo_supprimer:{photo.pk}"', page)
        self.client.post(f"{self.url}?etape={self.rang}", {"action": f"photo_supprimer:{photo.pk}"})
        self.assertFalse(PhotoEDL.objects.filter(pk=photo.pk).exists())
        # la photo restante entre dans le PDF et dans l'empreinte signée
        self.assertEqual(self.client.get(f"/etats-des-lieux/{self.edl.pk}/document.pdf").status_code, 200)
        self.assertIn("photos_compteurs", logique.contenu_signe(self.edl))

    def test_empreinte_inchangee_sans_photo_de_compteur(self):
        """Les états des lieux signés avant cette évolution gardent la même empreinte (pas de nouvelle clé sans photo)."""
        self.assertNotIn("photos_compteurs", logique.contenu_signe(self.edl))

    def test_notes_hors_document_creent_une_tache(self):
        self.edl.notes_prochaine_entree = ""
        page = self.client.get(f"{self.url}?etape={self.rang + 1}").content.decode()
        self.assertIn("À faire avant la prochaine entrée", page)
        self.client.post(f"/etats-des-lieux/{self.edl.pk}/notes/", {"notes_prochaine_entree": "Repeindre la chambre", "etape": self.rang + 1})
        self.edl.refresh_from_db()
        rappel = self.edl.rappel_notes
        self.assertEqual((rappel.notes, rappel.bien, rappel.fait), ("Repeindre la chambre", self.bien, False))
        self.assertTrue(rappel.titre.startswith("À faire avant la prochaine entrée"))
        self.assertNotIn("Repeindre", logique.contenu_signe(self.edl))
        # modifiée : la même tâche est mise à jour ; vidée : retirée
        self.client.post(f"/etats-des-lieux/{self.edl.pk}/notes/", {"notes_prochaine_entree": "Repeindre + joint douche"})
        self.assertEqual(Rappel.objects.get().notes, "Repeindre + joint douche")
        self.client.post(f"/etats-des-lieux/{self.edl.pk}/notes/", {"notes_prochaine_entree": ""})
        self.assertFalse(Rappel.objects.exists())

    def _signer(self):
        self.client.post(f"{self.url}?etape={self.rang + 1}", {"qui": "bailleur", "signature": SIGNATURE})
        self.client.post(f"{self.url}?etape={self.rang + 1}", {"qui": "locataire", "signature": SIGNATURE})
        self.edl.refresh_from_db()
        self.assertTrue(self.edl.signe)

    def test_apres_signature_envoyer_par_mail_au_locataire(self):
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x", nom_expediteur="Fabien")
        self._signer()
        page = self.client.get(f"/etats-des-lieux/{self.edl.pk}/").content.decode()
        self.assertIn("Envoyer par mail au locataire", page)
        self.assertIn('value="lea@exemple.fr"', page)
        self.assertIn("À faire avant la prochaine entrée", page)  # notes encore modifiables après signature
        with override_settings(ENVOI_MAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            self.client.post(f"/etats-des-lieux/{self.edl.pk}/envoyer/", {"emails": "lea@exemple.fr"})
        envoye = mail.outbox[-1]
        self.assertEqual(envoye.to, ["lea@exemple.fr"])
        self.assertIn("État des lieux d'entrée", envoye.subject)
        self.assertEqual(envoye.attachments[0][2], "application/pdf")
        self.edl.refresh_from_db()
        self.assertEqual(self.edl.envoye_a, "lea@exemple.fr")
        self.assertIn("Déjà envoyé le", self.client.get(f"/etats-des-lieux/{self.edl.pk}/").content.decode())
        self.assertTrue(logique.integre(self.edl))

    def test_pas_d_envoi_avant_signature(self):
        self.client.post(f"/etats-des-lieux/{self.edl.pk}/envoyer/", {"emails": "lea@exemple.fr"})
        self.assertEqual(len(mail.outbox), 0)
