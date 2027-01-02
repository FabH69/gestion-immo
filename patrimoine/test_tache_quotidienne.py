"""Tâche quotidienne lancée par l'appli à la 1re page du jour (PythonAnywhere gratuit : pas de tâche planifiée)."""
from datetime import date
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings

from . import tache_quotidienne
from .models import ExecutionTache


class TacheQuotidienneTests(TestCase):
    def setUp(self):
        tache_quotidienne._vu_le.clear()
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))

    @override_settings(TACHE_QUOTIDIENNE_AUTO=True)
    def test_premiere_page_du_jour_lance_une_seule_fois(self):
        with mock.patch.object(tache_quotidienne, "call_command") as cmd:
            r = self.client.get("/admin/")
            self.assertEqual(r.status_code, 200)
            r.close()  # le serveur ferme la réponse une fois la page envoyée : c'est là que la tâche tourne
            self.assertEqual([c.args[0] for c in cmd.call_args_list], ["envois_automatiques", "rappels_par_mail", "synchroniser_calendriers", "synchroniser_banques", "relever_factures_recues", "recuperer_irl", "envoyer_notifications", "relancer_signatures", "appliquer_changements_exploitation"])
            self.client.get("/admin/").close()
            self.assertEqual(cmd.call_count, 9)  # pas une 2e fois le même jour
        t = ExecutionTache.objects.get(code="quotidienne")
        self.assertIsNotNone(t.fin)
        self.assertIn("Synchro des comptes bancaires", t.resultat)

    @override_settings(TACHE_QUOTIDIENNE_AUTO=True)
    def test_rien_avant_la_fermeture_et_rien_sans_connexion(self):
        from django.contrib.auth.models import AnonymousUser
        from django.http import HttpResponse
        from django.test import RequestFactory

        requete = RequestFactory().get("/admin/")
        requete.user = User.objects.get()
        with mock.patch.object(tache_quotidienne, "call_command") as cmd:
            reponse = tache_quotidienne.TacheQuotidienneMiddleware(lambda r: HttpResponse("page"))(requete)
            self.assertEqual(cmd.call_count, 0)  # la page part d'abord, sans attendre
            reponse.close()
            self.assertEqual(cmd.call_count, 9)
            ExecutionTache.objects.all().delete()
            requete.user = AnonymousUser()
            tache_quotidienne.TacheQuotidienneMiddleware(lambda r: HttpResponse("page"))(requete).close()
            requete.user, requete.base_essai = User.objects.get(), True  # base d'essai : jamais
            tache_quotidienne.TacheQuotidienneMiddleware(lambda r: HttpResponse("page"))(requete).close()
            self.assertEqual(cmd.call_count, 9)

    def test_une_etape_en_erreur_n_empeche_pas_les_autres(self):
        def commande(nom, **kw):
            if nom == "rappels_par_mail":
                raise RuntimeError("Gmail refuse")
            kw["stdout"].write("ok")

        with mock.patch.object(tache_quotidienne, "call_command", side_effect=commande):
            self.assertTrue(tache_quotidienne.prendre())
            lignes = tache_quotidienne.lancer()
        self.assertIn("ERREUR RuntimeError : Gmail refuse", lignes[1])
        self.assertEqual(lignes[3], "Synchro des comptes bancaires : ok")

    @override_settings(TACHE_QUOTIDIENNE_AUTO=True)
    def test_erreur_ne_casse_pas_la_page(self):
        with mock.patch.object(tache_quotidienne, "prendre", side_effect=RuntimeError("base verrouillée")):
            r = self.client.get("/admin/")
            r.close()
        self.assertEqual(r.status_code, 200)

    def test_un_seul_passage_par_jour(self):
        self.assertTrue(tache_quotidienne.prendre(date(2026, 12, 2)))
        self.assertFalse(tache_quotidienne.prendre(date(2026, 12, 2)))
        self.assertTrue(tache_quotidienne.prendre(date(2026, 12, 3)))

    def test_une_seule_verification_par_jour_et_par_processus(self):
        """Après le premier passage du jour, les pages suivantes n'écrivent plus rien dans la base pour la tâche."""
        with mock.patch.object(tache_quotidienne, "call_command"):
            tache_quotidienne.si_necessaire()
        with mock.patch.object(tache_quotidienne, "prendre") as prendre:
            tache_quotidienne.si_necessaire()
            tache_quotidienne.si_necessaire()
        prendre.assert_not_called()

    def test_commande_planifiee_ne_double_pas(self):
        tache_quotidienne.prendre()
        sortie = StringIO()
        with mock.patch.object(tache_quotidienne, "call_command") as cmd:
            call_command("tache_quotidienne", stdout=sortie)
        self.assertEqual(cmd.call_count, 0)
        self.assertIn("Déjà faite", sortie.getvalue())
