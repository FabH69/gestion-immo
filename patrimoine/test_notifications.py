"""Paramètres › Notifications : réglages, abonnement d'un appareil, résumé du jour, candidatures, script du téléphone."""
import json
from datetime import date, datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Permission, User
from django.test import TestCase
from django.utils import timezone

from . import notifications
from .models import AppareilNotification, Candidature, Lot, Bien, Proprietaire, Rappel, ReglagesNotifications

ABO = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "keys": {"p256dh": "BPcle", "auth": "secret"}}
ANDROID = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"


class NotificationsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("admin", "a@example.com", "x")
        self.client.force_login(self.admin)
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=self.bien, designation="Apt")

    def _abonner(self, agent=ANDROID):
        with mock.patch("pywebpush.webpush") as push:
            r = self.client.post("/reglages/notifications/abonner/", json.dumps(ABO), content_type="application/json",
                                 HTTP_USER_AGENT=agent)
        return r, push

    def test_page_et_reglages(self):
        page = self.client.get("/reglages/notifications/").content.decode()
        self.assertIn("Activer sur cet appareil", page)
        self.assertLess(page.index("Activer sur ce téléphone"), page.index("Ce que je veux recevoir"))
        self.assertIn("Relevé de banque à saisir", page)
        r = ReglagesNotifications.objects.get(utilisateur=self.admin)
        self.assertTrue(r.actif)
        self.assertEqual(r.liste_types, notifications.PAR_DEFAUT)
        self.client.post("/reglages/notifications/", {"action": "reglages", "types": ["taches", "inconnu"], "heure": "19"})
        r.refresh_from_db()
        self.assertFalse(r.actif)  # case décochée
        self.assertEqual(r.liste_types, ["taches"])
        self.assertEqual(r.heure, 19)
        self.client.post("/reglages/notifications/", {"action": "reglages", "actif": "1", "types": ["releve"], "heure": "3"})
        r.refresh_from_db()
        self.assertTrue(r.actif)
        self.assertEqual(r.heure, 19)  # 3 h refusé (la nuit)

    def test_menu_parametres(self):
        page = self.client.get("/admin/").content.decode()
        self.assertIn('href="/reglages/notifications/"', page)

    def test_abonnement_appareil_et_cles(self):
        r, push = self._abonner()
        self.assertEqual(r.json()["nom"], "Android · Chrome")
        appareil = AppareilNotification.objects.get()
        self.assertEqual((appareil.utilisateur, appareil.p256dh, appareil.auth), (self.admin, "BPcle", "secret"))
        self.assertEqual(push.call_count, 1)  # confirmation envoyée tout de suite
        self.assertEqual(json.loads(push.call_args.args[1])["title"], "Kozilou : notifications activées")
        self._abonner()  # même téléphone : pas de doublon
        self.assertEqual(AppareilNotification.objects.count(), 1)
        publique, privee = notifications.cles()
        self.assertEqual(notifications.cles(), (publique, privee))  # créées une seule fois
        self.assertIn(publique, self.client.get("/reglages/notifications/").content.decode())

    def test_abonnement_refuse_si_incomplet(self):
        r = self.client.post("/reglages/notifications/abonner/", json.dumps({"endpoint": "http://x"}), content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertFalse(AppareilNotification.objects.exists())

    def test_appareil_disparu_retire(self):
        from pywebpush import WebPushException

        self._abonner()
        reponse = mock.Mock(status_code=410)
        with mock.patch("pywebpush.webpush", side_effect=WebPushException("parti", response=reponse)):
            self.assertEqual(notifications.envoyer(self.admin, "t", "x"), 0)
        self.assertFalse(AppareilNotification.objects.exists())

    def test_resume_du_jour(self):
        aujourdhui = timezone.localdate()
        Rappel.objects.create(titre="Appeler le syndic", date=aujourdhui)
        Rappel.objects.create(titre="Plus tard", date=date(aujourdhui.year + 1, 1, 1))
        self._abonner()
        lignes = notifications.resume(self.admin)
        self.assertEqual([t for t, _ in lignes], ["✅ Appeler le syndic"])
        r = ReglagesNotifications.objects.get(utilisateur=self.admin)
        r.types = "releve"
        r.save()
        self.assertEqual(notifications.resume(self.admin), [])  # rien de coché à signaler
        r.types, r.actif = "taches", False
        r.save()
        self.assertEqual(notifications.resume(self.admin), [])  # coupées

    def test_resume_a_l_heure_choisie_une_fois_par_jour(self):
        Rappel.objects.create(titre="Appeler le syndic", date=timezone.localdate())
        self._abonner()
        ReglagesNotifications.objects.filter(utilisateur=self.admin).update(heure=8)
        jour = timezone.localdate()
        tz = timezone.get_current_timezone()
        with mock.patch("pywebpush.webpush") as push:
            self.assertEqual(notifications.envoyer_resumes(timezone.make_aware(datetime.combine(jour, datetime.min.time()).replace(hour=7), tz)), 0)
            self.assertEqual(notifications.envoyer_resumes(timezone.make_aware(datetime.combine(jour, datetime.min.time()).replace(hour=8), tz)), 1)
            self.assertEqual(notifications.envoyer_resumes(timezone.make_aware(datetime.combine(jour, datetime.min.time()).replace(hour=9), tz)), 0)
        self.assertEqual(push.call_count, 1)
        message = json.loads(push.call_args.args[1])
        self.assertEqual(message["title"], "Kozilou : 1 chose à voir")
        self.assertEqual(message["url"], "/a-faire/")

    def test_candidature_recue_tout_de_suite(self):
        self._abonner()
        c = Candidature.objects.create(lot=self.lot, prenom="Linda", nom="Ilekti", loyer_cc=Decimal("700"))
        with mock.patch("pywebpush.webpush") as push:
            notifications.candidature_recue(c)
        message = json.loads(push.call_args.args[1])
        self.assertEqual(message["title"], "Nouvelle candidature")
        self.assertIn("Linda Ilekti", message["body"])
        ReglagesNotifications.objects.filter(utilisateur=self.admin).update(types="releve")
        with mock.patch("pywebpush.webpush") as push:
            notifications.candidature_recue(c)
        push.assert_not_called()

    def test_droits_limitent_les_sujets(self):
        user = User.objects.create_user("aide", password="x", is_staff=True)
        user.user_permissions.add(Permission.objects.get(codename="view_rappel"))
        self.client.force_login(user)
        page = self.client.get("/reglages/notifications/").content.decode()
        self.assertIn("Rappels et tâches", page)
        self.assertNotIn("Relevé de banque à saisir", page)

    def test_script_du_telephone(self):
        self.client.logout()
        r = self.client.get("/sw.js")
        self.assertEqual(r.status_code, 200)
        self.assertIn("application/javascript", r["Content-Type"])
        self.assertIn("showNotification", r.content.decode())
        self.assertEqual(r["Service-Worker-Allowed"], "/")
