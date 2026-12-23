"""Bascule sur le VPS (kozilou.fr) : mails par le SMTP du domaine (Brevo), tâches de nuit, pages adaptées."""
import tempfile
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from . import mails, sauvegarde
from .models import ExecutionTache, ParametresMail

LOCMEM = "django.core.mail.backends.locmem.EmailBackend"
BREVO = dict(MAIL_SMTP_HOTE="smtp-relay.brevo.com", MAIL_SMTP_IDENTIFIANT="x@smtp-brevo.com",
             MAIL_SMTP_MOT_DE_PASSE="cle", MAIL_ADRESSE_ENVOI="contact@kozilou.fr")


@override_settings(ENVOI_MAIL_BACKEND=LOCMEM)
class MailsDomaineTests(TestCase):
    def setUp(self):
        ParametresMail.objects.create(adresse="fabien@gmail.com", mot_de_passe="abcd", nom_expediteur="Fabien H")

    def test_gmail_par_defaut(self):
        self.assertFalse(mails.par_smtp_du_domaine())
        self.assertTrue(mails.envoyer(["a@b.fr"], "Objet", "Texte"))
        self.assertEqual(mail.outbox[0].from_email, "Fabien H <fabien@gmail.com>")

    @override_settings(**BREVO)
    def test_brevo_part_du_domaine_reponse_vers_gmail(self):
        self.assertTrue(mails.par_smtp_du_domaine())
        with mock.patch("patrimoine.mails.get_connection", wraps=mails.get_connection) as connexion:
            self.assertTrue(mails.envoyer(["a@b.fr"], "Objet", "Texte"))
        self.assertEqual(connexion.call_args.kwargs["host"], "smtp-relay.brevo.com")
        self.assertEqual(connexion.call_args.kwargs["username"], "x@smtp-brevo.com")
        m = mail.outbox[0]
        self.assertEqual(m.from_email, "Fabien H <contact@kozilou.fr>")
        self.assertEqual(m.reply_to, ["fabien@gmail.com"])

    @override_settings(**BREVO)
    def test_mot_de_passe_gmail_facultatif_avec_brevo(self):
        self.client.force_login(User.objects.create_superuser("fabien", "f@example.com", "x"))
        page = self.client.get(reverse("admin:patrimoine_parametresmail_change", args=[1])).content.decode()
        self.assertIn("contact@kozilou.fr", page)
        r = self.client.post(reverse("admin:patrimoine_parametresmail_change", args=[1]), {
            "adresse": "fabien@gmail.com", "mot_de_passe": "", "nom_expediteur": "Fabien H"})
        self.assertEqual(r.status_code, 302)


class TachesDeNuitTests(TestCase):
    def test_sauvegarde_loyers_et_quotidienne(self):
        with tempfile.TemporaryDirectory() as d, override_settings(SAUVEGARDES_ROOT=d, MEDIA_ROOT=d + "/m", PRIVE_ROOT=d + "/p"), \
                mock.patch("patrimoine.tache_quotidienne.lancer", return_value=["Mails des rappels : rien à faire"]) as lancer:
            sortie = StringIO()
            call_command("taches_de_nuit", stdout=sortie)
            self.assertEqual(len(sauvegarde.liste()), 1)
        texte = sortie.getvalue()
        self.assertIn("Sauvegarde : sauvegarde-gestion-immo-", texte)
        self.assertIn("Loyers du jour : 0 loyer(s) créé(s)", texte)
        self.assertIn("Mails des rappels : rien à faire", texte)
        lancer.assert_called_once()
        self.assertIsNotNone(ExecutionTache.objects.get(code="quotidienne").jour)

    def test_une_seule_fois_par_jour(self):
        with mock.patch("patrimoine.tache_quotidienne.lancer", return_value=[]) as lancer:
            call_command("taches_de_nuit", "--sans-sauvegarde", stdout=StringIO())
            sortie = StringIO()
            call_command("taches_de_nuit", "--sans-sauvegarde", stdout=sortie)
        lancer.assert_called_once()
        self.assertIn("déjà faite aujourd'hui", sortie.getvalue())

    def test_sauvegardes_gardees_selon_reglage(self):
        with tempfile.TemporaryDirectory() as d, override_settings(SAUVEGARDES_ROOT=d, MEDIA_ROOT=d + "/m", PRIVE_ROOT=d + "/p",
                                                                    SAUVEGARDES_A_GARDER=5):
            import os
            import time
            from pathlib import Path

            for i in range(7):  # anciennes sauvegardes déjà présentes
                f = Path(d) / f"{sauvegarde.PREFIXE}2026-01-0{i + 1}.zip"
                f.write_bytes(b"x")
                os.utime(f, (time.time() - 86400 * (10 - i),) * 2)
            with mock.patch("django.db.connection"):  # copie de la base simulée : seul le tri des anciennes compte ici
                nouvelle = sauvegarde.creer()
            self.assertEqual(len(sauvegarde.liste()), 5)
            self.assertEqual(sauvegarde.liste()[0], nouvelle)


class PagesVpsTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("fabien", "f@example.com", "x"))

    def test_connexion_bancaire_sans_liste_blanche_sur_vps(self):
        url = reverse("connexion_bancaire")
        self.assertIn("Hébergement PythonAnywhere", self.client.get(url).content.decode())
        with override_settings(HEBERGEMENT="vps"):
            page = self.client.get(url).content.decode()
        self.assertNotIn("Hébergement PythonAnywhere", page)
        self.assertIn("chaque nuit vers 3 h", page)


class ConnexionProtegeeTests(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        User.objects.create_superuser("fabien", "f@example.com", "bon-mot-de-passe")

    def essai(self, mdp):
        return self.client.post("/admin/login/", {"username": "fabien", "password": mdp, "next": "/admin/"})

    def test_bloque_apres_5_echecs(self):
        for _ in range(5):
            self.assertEqual(self.essai("faux").status_code, 200)
        r = self.essai("bon-mot-de-passe")
        self.assertEqual(r.status_code, 429)
        self.assertIn("15 minutes", r.content.decode())

    def test_succes_remet_le_compteur_a_zero(self):
        for _ in range(4):
            self.essai("faux")
        self.assertEqual(self.essai("bon-mot-de-passe").status_code, 302)
        self.client.logout()
        for _ in range(4):
            self.assertEqual(self.essai("faux").status_code, 200)
