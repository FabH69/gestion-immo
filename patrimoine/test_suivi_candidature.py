"""Fiche candidature : colonne « Suivi du dossier » (étapes, dates, étape en cours en orange avec ses boutons)."""
import re
from datetime import date

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import Bien, Candidature, Lot, ParametresMail, Proprietaire


def etats(page):
    """{clé de l'étape: état} lus dans la colonne de suivi."""
    return dict((cle, etat) for etat, cle in re.findall(r'class="suivi-etape (\S+)" data-etape="(\w+)"', page))


class SuiviCandidatureTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Vaugneray", adresse="1 rue", code_postal="69670", ville="Vaugneray")
        self.lot = Lot.objects.create(bien=bien, designation="Vaugneray")
        self.client.force_login(User.objects.create_superuser("admin", "a@x.fr", "x"))

    def fiche(self, c):
        return self.client.get(f"/admin/patrimoine/candidature/{c.pk}/change/").content.decode()

    def test_dossier_recu_propose_retenir(self):
        c = Candidature.objects.create(lot=self.lot, statut="recue", prenom="Linda", nom="Ilekti", recue_le=timezone.now())
        page = self.fiche(c)
        self.assertIn("Suivi du dossier", page)
        self.assertIn("suivi_candidature.css", page)
        self.assertEqual(etats(page), {"lien": "faite", "recue": "faite", "retenue": "courante", "confirmation": "a-venir",
                                       "complet": "a-venir", "bail": "a-venir"})  # pas de Visale : pas d'étape Visale
        self.assertIn("Retenir ce candidat", page)
        self.assertIn("2 étapes faites sur 6", page)

    def test_retenir_note_la_date_et_attend_le_dossier_de_bail(self):
        c = Candidature.objects.create(lot=self.lot, statut="recue", prenom="Linda", nom="Ilekti", email="l@x.fr",
                                       type_garantie="visale", recue_le=timezone.now())
        self.client.post(f"/admin/patrimoine/candidature/{c.pk}/retenir/")
        c.refresh_from_db()
        self.assertTrue(c.retenue_le)
        c.confirmation_envoyee_le = timezone.now()
        c.save()
        page = self.fiche(c)
        self.assertEqual(etats(page), {"lien": "faite", "recue": "faite", "retenue": "faite", "confirmation": "faite",
                                       "complet": "courante", "visale": "a-venir", "bail": "a-venir"})
        self.assertIn(timezone.localtime(c.retenue_le).strftime("%d/%m/%Y · %H:%M"), page)
        self.assertIn("Revoir le message", page)
        self.assertIn("En attente du candidat aujourd&#x27;hui", page)
        self.assertIn("Relancer le candidat", page)
        self.assertIn(f'data-lien="http://testserver/candidature/{c.jeton}/bail/"', page)  # Copier le lien
        self.assertIn("C&#x27;est fait", page)
        self.assertIn("Créer le bail sans attendre", page)
        self.assertIn("4 étapes faites sur 7", page)

    def test_relancer_envoie_le_lien_et_note_la_relance(self):
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x", nom_expediteur="Fabien")
        c = Candidature.objects.create(lot=self.lot, statut="retenue", prenom="Linda", email="l@x.fr",
                                       retenue_le=timezone.now(), confirmation_envoyee_le=timezone.now())
        self.assertIn(f'formaction="/candidatures/{c.pk}/envoyer-lien/"', self.fiche(c))
        with override_settings(ENVOI_MAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            self.client.post(f"/candidatures/{c.pk}/envoyer-lien/")
        self.assertIn(f"/candidature/{c.jeton}/bail/", mail.outbox[-1].body)
        c.refresh_from_db()
        self.assertTrue(c.relance_le)
        self.assertIn("Relancé aujourd&#x27;hui", self.fiche(c))

    def test_sans_parametres_mail_relance_par_la_messagerie(self):
        c = Candidature.objects.create(lot=self.lot, statut="retenue", prenom="Linda", email="l@x.fr", retenue_le=timezone.now())
        page = self.fiche(c)
        self.assertRegex(page, r'<a class="button default" href="mailto:l@x.fr\?[^"]*">Relancer le candidat</a>')

    def test_visale_c_est_fait_revient_sur_la_fiche(self):
        c = Candidature.objects.create(lot=self.lot, statut="retenue", type_garantie="visale", retenue_le=timezone.now())
        r = self.client.post(f"/candidatures/{c.pk}/visale-faite/?next=/admin/patrimoine/candidature/{c.pk}/change/")
        self.assertEqual(r["Location"], f"/admin/patrimoine/candidature/{c.pk}/change/")
        c.refresh_from_db()
        self.assertEqual(c.visale_faite_le, date.today())
        page = self.fiche(c)
        self.assertEqual(etats(page)["visale"], "faite")
        self.assertIn(date.today().strftime("%d/%m/%Y"), page)

    def test_non_retenu(self):
        c = Candidature.objects.create(lot=self.lot, statut="refusee", recue_le=timezone.now())
        page = self.fiche(c)
        self.assertEqual(etats(page), {"lien": "faite", "recue": "faite", "refusee": "faite"})
        self.assertIn("Non retenue", page)
        self.assertNotIn("Créer le bail", page)

    def test_ajout_sans_suivi(self):
        self.assertNotIn("Suivi du dossier", self.client.get("/admin/patrimoine/candidature/add/").content.decode())

    def test_suivi_a_gauche(self):
        """Demande du 09/12/2026 : la colonne de suivi est à gauche des champs sur PC (et au-dessus sur téléphone)."""
        from pathlib import Path

        css = (Path(__file__).parent / "static" / "patrimoine" / "suivi_candidature.css").read_text()
        self.assertIn("grid-template-columns: 380px minmax(0, 1fr)", css)
        self.assertRegex(css, r"\.suivi-dossier \{ order: -1;")
        self.assertIn("flex-direction: column;", css)
