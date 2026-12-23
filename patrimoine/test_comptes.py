"""Mot de passe oublié et invitation par mail (patrimoine/comptes.py)."""
import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings

from .comptes import jeton_invitation
from .models import ParametresMail

LOCMEM = "django.core.mail.backends.locmem.EmailBackend"


def _lien(message, debut):
    return re.search(rf"https?://[^\s]+{debut}[^\s]+/", message.body).group(0)


@override_settings(ENVOI_MAIL_BACKEND=LOCMEM)
class MotDePasseOublieTests(TestCase):
    def setUp(self):
        cache.clear()
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x", nom_expediteur="Fabien")
        self.julie = User.objects.create_user("julie", "julie@example.com", "ancien-mdp-123", first_name="Julie", is_staff=True)

    def test_lien_sur_la_page_de_connexion(self):
        self.assertContains(self.client.get("/admin/login/"), "/admin/password_reset/")

    def test_mail_puis_nouveau_mot_de_passe(self):
        r = self.client.post("/admin/password_reset/", {"email": "JULIE@example.com"})
        self.assertRedirects(r, "/admin/password_reset/envoye/")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Bonjour Julie", mail.outbox[0].body)
        self.assertIn("24 heures", mail.outbox[0].body)
        lien = _lien(mail.outbox[0], "/mot-de-passe/")
        r = self.client.get(lien, follow=True)
        self.assertTrue(r.context["validlink"])
        r = self.client.post(r.redirect_chain[-1][0], {"new_password1": "Nouveau-mdp-2027", "new_password2": "Nouveau-mdp-2027"})
        self.assertRedirects(r, "/mot-de-passe/enregistre/")
        self.julie.refresh_from_db()
        self.assertTrue(self.julie.check_password("Nouveau-mdp-2027"))
        # le lien ne sert qu'une fois
        self.assertFalse(self.client.get(lien, follow=True).context["validlink"])

    def test_adresse_inconnue_meme_reponse_sans_mail(self):
        r = self.client.post("/admin/password_reset/", {"email": "personne@example.com"})
        self.assertRedirects(r, "/admin/password_reset/envoye/")
        self.assertEqual(mail.outbox, [])

    def test_compte_bloque_pas_de_mail(self):
        self.julie.is_active = False
        self.julie.save()
        self.client.post("/admin/password_reset/", {"email": "julie@example.com"})
        self.assertEqual(mail.outbox, [])

    def test_limite_de_demandes(self):
        for _ in range(5):
            self.client.post("/admin/password_reset/", {"email": "julie@example.com"})
        self.assertEqual(len(mail.outbox), 3)  # 3 par heure pour une même adresse mail


@override_settings(ENVOI_MAIL_BACKEND=LOCMEM)
class InvitationTests(TestCase):
    def setUp(self):
        cache.clear()
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x", nom_expediteur="Fabien")
        self.admin = User.objects.create_superuser("fabien", "fabien@example.com", "x", first_name="Fabien", last_name="H")
        self.client.force_login(self.admin)

    def _creer(self, **donnees):
        base = {"username": "paul", "first_name": "Paul", "email": "paul@example.com", "invitation": "on"}
        return self.client.post("/admin/auth/user/add/", {**base, **donnees}, follow=True)

    def test_creation_par_invitation(self):
        r = self._creer()
        self.assertContains(r, "Invitation envoyée à paul@example.com")
        paul = User.objects.get(username="paul")
        self.assertFalse(paul.has_usable_password())
        self.assertTrue(paul.is_staff)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Fabien H vous invite", mail.outbox[0].body)
        lien = _lien(mail.outbox[0], "/bienvenue/")

        self.client.logout()
        r = self.client.get(lien, follow=True)
        self.assertContains(r, "Bienvenue sur Kozilou")
        r = self.client.post(r.redirect_chain[-1][0], {"new_password1": "Mon-mdp-2027", "new_password2": "Mon-mdp-2027"})
        self.assertRedirects(r, "/admin/", fetch_redirect_response=False)
        paul.refresh_from_db()
        self.assertTrue(paul.check_password("Mon-mdp-2027"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), paul.pk)  # connecté directement
        self.assertContains(self.client.get(lien, follow=True), "ne marche plus")

    def test_invitation_sans_mail_refusee(self):
        r = self._creer(email="")
        self.assertContains(r, "Indiquez l&#x27;adresse mail")
        self.assertFalse(User.objects.filter(username="paul").exists())

    def test_sans_invitation_mot_de_passe_tape(self):
        self._creer(invitation="", password1="Tape-par-admin-1", password2="Tape-par-admin-1")
        self.assertTrue(User.objects.get(username="paul").check_password("Tape-par-admin-1"))
        self.assertEqual(mail.outbox, [])

    def test_sans_invitation_mot_de_passe_obligatoire(self):
        self._creer(invitation="")
        self.assertFalse(User.objects.filter(username="paul").exists())

    def test_mail_impossible_lien_affiche(self):
        ParametresMail.objects.all().delete()
        r = self._creer()
        self.assertContains(r, "n&#x27;a pas pu partir")
        self.assertContains(r, "/bienvenue/")

    def test_action_renvoyer_lien(self):
        paul = User.objects.create_user("paul", "paul@example.com", "x", is_staff=True)
        r = self.client.post("/admin/auth/user/", {"action": "envoyer_lien_mot_de_passe", "_selected_action": [paul.pk]}, follow=True)
        self.assertContains(r, "Invitation envoyée")
        self.assertEqual(len(mail.outbox), 1)

    def test_invitation_valable_7_jours(self):
        paul = User.objects.create_user("paul", "paul@example.com")
        jeton = jeton_invitation.make_token(paul)
        self.assertTrue(jeton_invitation.check_token(paul, jeton))
        maintenant = jeton_invitation._now()
        with mock.patch.object(type(jeton_invitation), "_now", return_value=maintenant + timedelta(days=6)):
            self.assertTrue(jeton_invitation.check_token(paul, jeton))
        with mock.patch.object(type(jeton_invitation), "_now", return_value=maintenant + timedelta(days=8)):
            self.assertFalse(jeton_invitation.check_token(paul, jeton))

    def test_reservee_aux_administrateurs(self):
        simple = User.objects.create_user("simple", "s@example.com", "x", is_staff=True)
        self.client.force_login(simple)
        self.assertEqual(self.client.get("/admin/auth/user/add/").status_code, 403)
