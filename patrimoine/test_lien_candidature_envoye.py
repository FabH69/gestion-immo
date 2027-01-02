"""Statut d'une nouvelle candidature : « Lien à envoyer » tant que rien n'est parti, « Lien envoyé » après un envoi par
l'appli ou « Marquer comme envoyé » (envoi par Outlook, SMS, Leboncoin…)."""
import re

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings

from .models import Bien, Candidature, Lot, ParametresMail, Proprietaire


def etats(page):
    return dict((cle, etat) for etat, cle in re.findall(r'class="suivi-etape (\S+)" data-etape="(\w+)"', page))


@override_settings(ENVOI_MAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class LienCandidatureEnvoyeTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Vaugneray", adresse="1 rue", code_postal="69670", ville="Vaugneray")
        self.lot = Lot.objects.create(bien=bien, designation="Vaugneray")
        self.client.force_login(User.objects.create_superuser("admin", "a@x.fr", "x"))

    def fiche(self, c):
        return self.client.get(f"/admin/patrimoine/candidature/{c.pk}/change/").content.decode()

    def test_enregistrer_n_envoie_rien_et_affiche_lien_a_envoyer(self):
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x")
        self.client.post("/admin/patrimoine/candidature/add/", {
            "lot": self.lot.pk, "prenom": "Linda", "nom": "Ilekti", "email": "l@x.fr", "loyer_cc": "", "type_garantie": "",
            **{f"{p}-{k}": v for p in ("garants", "cotitulaires", "pieces") for k, v in
               (("TOTAL_FORMS", "0"), ("INITIAL_FORMS", "0"), ("MIN_NUM_FORMS", "0"), ("MAX_NUM_FORMS", "1000"))}})
        c = Candidature.objects.get()
        self.assertEqual(len(mail.outbox), 0)
        self.assertIsNone(c.lien_envoye_le)
        self.assertEqual(c.statut_affiche, "Lien à envoyer")
        page = self.fiche(c)
        self.assertEqual(etats(page)["lien"], "courante")
        self.assertIn("Lien à envoyer", page)
        self.assertIn("Marquer comme envoyé", page)
        self.assertIn("Envoyer le lien par mail", page)
        self.assertNotIn(">Lien envoyé<", page)
        liste = self.client.get("/admin/patrimoine/candidature/").content.decode()
        self.assertIn("Lien à envoyer", liste)

    def test_envoi_par_l_appli_note_la_date(self):
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x")
        c = Candidature.objects.create(lot=self.lot, prenom="Linda", email="l@x.fr")
        self.client.post(f"/candidatures/{c.pk}/envoyer-lien/")
        c.refresh_from_db()
        self.assertEqual(len(mail.outbox), 1)
        self.assertIsNotNone(c.lien_envoye_le)
        self.assertEqual(c.statut_affiche, "Lien envoyé")
        page = self.fiche(c)
        self.assertEqual(etats(page)["lien"], "faite")
        self.assertNotIn("Marquer comme envoyé", page)

    def test_envoi_rate_reste_a_envoyer(self):
        c = Candidature.objects.create(lot=self.lot, prenom="Linda")  # pas d'e-mail
        self.client.post(f"/candidatures/{c.pk}/envoyer-lien/")
        c.refresh_from_db()
        self.assertIsNone(c.lien_envoye_le)

    def test_marquer_comme_envoye(self):
        c = Candidature.objects.create(lot=self.lot, prenom="Linda")
        r = self.client.post(f"/candidatures/{c.pk}/lien-envoye/")
        self.assertRedirects(r, f"/admin/patrimoine/candidature/{c.pk}/change/", fetch_redirect_response=False)
        c.refresh_from_db()
        self.assertIsNotNone(c.lien_envoye_le)
        self.assertEqual(etats(self.fiche(c))["lien"], "faite")

    def test_dossier_recu_jamais_a_envoyer(self):
        c = Candidature.objects.create(lot=self.lot, statut="recue", prenom="Linda")
        self.assertFalse(c.lien_pas_envoye)
        self.assertEqual(c.statut_affiche, "Dossier reçu")
        self.assertEqual(etats(self.fiche(c))["lien"], "faite")
