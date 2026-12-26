"""Bascule sur le VPS (kozilou.fr) : mails par le SMTP du domaine (Brevo), tâches de nuit, pages adaptées."""
import tempfile
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, TransactionTestCase, override_settings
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


class SauvegardesParSorteTests(TransactionTestCase):  # hors transaction, comme en production
    def test_regle_par_sorte(self):
        """Chaque nuit : une par jour sur 7 jours + une par semaine sur 4 semaines ; avant mise à jour et manuelles :
        les 2 dernières. Les anciennes (nom sans sorte) ne sont jamais effacées toutes seules."""
        import os
        from datetime import datetime, timedelta
        from pathlib import Path

        with tempfile.TemporaryDirectory() as d, override_settings(
                SAUVEGARDES_ROOT=d, MEDIA_ROOT=d + "/m", PRIVE_ROOT=d + "/p", SAUVEGARDES_JOURS=7, SAUVEGARDES_SEMAINES=4,
                SAUVEGARDES_MAJ=2, SAUVEGARDES_MANUELLES=2):
            maintenant = datetime.now()

            def poser(nom, il_y_a):
                f = Path(d) / f"{sauvegarde.PREFIXE}{nom}.zip"
                f.write_bytes(b"x")
                t = (maintenant - il_y_a).timestamp()
                os.utime(f, (t, t))
                return f

            for j in range(1, 60):  # 59 nuits passées
                poser(f"jour-n{j:02d}", timedelta(days=j))
            for k in range(6):  # 6 mises à jour récentes
                poser(f"maj-m{k}", timedelta(hours=k + 1))
            for k in range(20):  # 20 anciennes, plusieurs par jour
                poser(f"2026-12-{k:02d}", timedelta(hours=6 * k + 1))
            with mock.patch("django.db.connection"):  # copie de la base simulée : seul le nettoyage compte ici
                nouvelle = sauvegarde.creer()
                sauvegarde.creer("maj")
            sortes = [sauvegarde.sorte(f) for f in sauvegarde.liste()]
            self.assertEqual(sauvegarde.sorte(nouvelle), "jour")
            self.assertEqual(sortes.count("maj"), 2)
            self.assertEqual(sortes.count("ancienne"), 20)  # rien d'effacé sans le bouton
            jours = [f for f in sauvegarde.liste() if sauvegarde.sorte(f) == "jour"]
            self.assertLessEqual(len(jours), 7 + 4)
            self.assertGreaterEqual(len(jours), 7 + 2)
            self.assertIn(nouvelle, jours)
            # nuit relancée le même jour : la précédente du jour est remplacée
            with mock.patch("django.db.connection"):
                encore = sauvegarde.creer()
            self.assertNotIn(nouvelle, sauvegarde.liste())
            self.assertIn(encore, sauvegarde.liste())
            # bouton « Effacer ces anciennes » : une par jour sur 7 jours, une par semaine sur 4
            a_effacer = sauvegarde.anciennes_a_effacer()
            self.assertTrue(a_effacer)
            self.client.force_login(User.objects.create_superuser("fabien", "f@example.com", "x"))
            page = self.client.get(reverse("sauvegardes")).content.decode()
            self.assertIn("Avant mise à jour", page)
            self.assertIn(f"Effacer ces {len(a_effacer)} anciennes", page)
            self.client.post(reverse("sauvegardes"), {"action": "nettoyer_anciennes"})
            restantes = [f for f in sauvegarde.liste() if sauvegarde.sorte(f) == "ancienne"]
            self.assertEqual(len(restantes), 20 - len(a_effacer))
            self.assertEqual(len({f.stat().st_mtime // 86400 for f in restantes}), len(restantes))  # une par jour
            self.assertEqual(sauvegarde.anciennes_a_effacer(), [])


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
