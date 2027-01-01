"""Paramètres › Indexation Google (blog/search_console.py) : Google est simulé, aucune vraie demande n'est faite."""
import json
import shutil
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from . import search_console

_PRIVEE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = _PRIVEE.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
EMAIL = "kozilou-search-console@kozilou-123.iam.gserviceaccount.com"


class Reponse:
    def __init__(self, code, corps):
        self.status_code, self._corps, self.text = code, corps, json.dumps(corps)

    def json(self):
        return self._corps


def google(indexees=(), inconnues=(), bloquees=(), code_inspection=200):
    """Faux Google : jeton, inspection page par page, plans du site."""
    def post(url, **kw):
        if url == search_console.URL_JETON:
            assertion = jwt.decode(kw["data"]["assertion"], _PRIVEE.public_key(), algorithms=["RS256"],
                                   audience=search_console.URL_JETON)
            assert assertion["scope"] == search_console.PORTEE and assertion["iss"] == EMAIL
            return Reponse(200, {"access_token": "jeton-de-test"})
        assert url == search_console.URL_INSPECTION and kw["headers"]["Authorization"] == "Bearer jeton-de-test"
        assert kw["json"]["siteUrl"] == "sc-domain:kozilou.fr"
        if code_inspection != 200:
            return Reponse(code_inspection, {"error": {"code": code_inspection, "message": "User does not have sufficient permission for site 'sc-domain:kozilou.fr'."}})
        adresse = kw["json"]["inspectionUrl"]
        lien = "https://search.google.com/search-console/inspect?resource_id=sc-domain:kozilou.fr&id=x"
        if any(adresse.endswith(f) for f in indexees):
            statut = {"verdict": "PASS", "coverageState": "Envoyée et indexée", "lastCrawlTime": "2026-12-27T08:15:00Z",
                      "pageFetchState": "SUCCESSFUL", "robotsTxtState": "ALLOWED", "indexingState": "INDEXING_ALLOWED"}
        elif any(adresse.endswith(f) for f in bloquees):
            statut = {"verdict": "FAIL", "coverageState": "Introuvable (404)", "pageFetchState": "NOT_FOUND",
                      "lastCrawlTime": "2026-12-26T10:00:00Z"}
        else:
            statut = {"verdict": "NEUTRAL", "coverageState": "Cette URL est inconnue de Google"}
        return Reponse(200, {"inspectionResult": {"indexStatusResult": statut, "inspectionResultLink": lien}})

    def get(url, **kw):
        return Reponse(200, {"sitemap": [{"path": "https://kozilou.fr/sitemap.xml", "lastDownloaded": "2026-12-28T05:00:00Z",
                                          "lastSubmitted": "2026-12-24T07:50:00Z", "isPending": False, "errors": "0"}]})

    return mock.patch.multiple("blog.search_console.requests", post=mock.Mock(side_effect=post), get=mock.Mock(side_effect=get))


class IndexationGoogleTests(TestCase):
    def setUp(self):
        self.dossier = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)
        self.cle = self.dossier / "google-search-console.json"
        reglages = override_settings(SEARCH_CONSOLE_CLE=str(self.cle), SEARCH_CONSOLE_ETAT=str(self.dossier / "etat.json"))
        reglages.enable()
        self.addCleanup(reglages.disable)
        self.admin = User.objects.create_superuser("fabien", "f@example.com", "x")
        self.client.force_login(self.admin)
        self.url = reverse("indexation_google")

    def deposer_cle(self):
        self.cle.write_text(json.dumps({"type": "service_account", "client_email": EMAIL, "private_key": PEM,
                                        "private_key_id": "abc", "token_uri": search_console.URL_JETON}))

    def test_sans_cle_la_page_montre_le_pas_a_pas(self):
        html = self.client.get(self.url).content.decode()
        self.assertIn("Pas encore relié à Google", html)
        self.assertIn("configurer_search_console.sh", html)
        self.assertIn("searchconsole.googleapis.com", html)
        self.assertIn("Complet", html)
        self.assertNotIn("Vérifier maintenant", html)

    def test_cle_qui_n_en_est_pas_une(self):
        self.cle.write_text('{"type": "authorized_user"}')
        html = self.client.get(self.url).content.decode()
        self.assertIn("La clé déposée ne marche pas", html)
        self.assertIn("service_account", html)

    def test_verifier_classe_les_pages_et_les_garde(self):
        self.deposer_cle()
        with google(indexees=["kozilou.fr/"], bloquees=["/confidentialite/"]):
            r = self.client.post(self.url, {"action": "verifier"}, follow=True)
        html = r.content.decode()
        self.assertIn("Vérification faite : 1 page indexée", html)
        self.assertIn("✓ Indexée", html)
        self.assertIn("À demander", html)
        self.assertIn("À corriger", html)
        self.assertIn("page introuvable (404)", html)
        self.assertIn("Ouvrir dans Search Console", html)
        self.assertIn("lu par Google le 28 décembre 2026 à 06h00", html)  # heure de Paris
        self.assertIn(EMAIL, html)
        self.assertNotIn(PEM.splitlines()[1], html)  # la clé ne s'affiche jamais
        etat = r.context["etat"]
        self.assertEqual(etat["lignes"][0]["etat"], search_console.A_CORRIGER)  # les pages à traiter d'abord
        self.assertEqual(etat["lignes"][-1]["etat"], search_console.INDEXEE)
        self.assertEqual(etat["compte"]["indexee"], 1)
        # sans rappeler Google, la page réaffiche le dernier résultat
        html = self.client.get(self.url).content.decode()
        self.assertIn("Dernière vérification le", html)

    def test_compte_de_service_sans_acces_a_la_propriete(self):
        self.deposer_cle()
        with google(code_inspection=403):
            html = self.client.post(self.url, {"action": "verifier"}, follow=True).content.decode()
        self.assertIn("Vérification impossible", html)
        self.assertIn("utilisateur « Complet »", html)
        self.assertIn(EMAIL, html)

    def test_api_pas_activee(self):
        self.deposer_cle()
        with google(), mock.patch("blog.search_console.requests.post", return_value=Reponse(403, {"error": {
                "message": "Google Search Console API has not been used in project 123 before or it is disabled."}})):
            html = self.client.post(self.url, {"action": "verifier"}, follow=True).content.decode()
        self.assertIn("pas activée dans le projet Google Cloud", html)

    def test_page_nouvelle_dans_le_plan_signalee(self):
        self.deposer_cle()
        with google():
            self.client.post(self.url, {"action": "verifier"})
        etat = json.loads((self.dossier / "etat.json").read_text())
        etat["pages"] = etat["pages"][1:]
        (self.dossier / "etat.json").write_text(json.dumps(etat))
        html = self.client.get(self.url).content.decode()
        self.assertIn("pas encore vérifiée", html)

    def test_commande_de_nuit(self):
        self.deposer_cle()
        sortie = StringIO()
        with google(indexees=["kozilou.fr/"]):
            call_command("verifier_indexation", stdout=sortie)
        self.assertIn("1 indexée(s)", sortie.getvalue())
        self.assertTrue((self.dossier / "etat.json").exists())

    def test_reserve_a_l_administrateur_du_site(self):
        autre = User.objects.create_user("compta", "c@example.com", "x", is_staff=True)
        self.client.force_login(autre)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_entree_dans_le_menu_parametres(self):
        html = self.client.get(reverse("admin:index")).content.decode()
        self.assertIn(self.url, html)


class PlanBDnsTests(IndexationGoogleTests.__base__):
    """Plan B : le compte de service se valide lui-même par une ligne TXT (Search Console refuse de l'ajouter)."""

    def setUp(self):
        IndexationGoogleTests.setUp(self)
        IndexationGoogleTests.deposer_cle(self)
        self.portees = []

    def faux_google(self, dns_vu):
        avant = google(indexees=["kozilou.fr/"])
        avant.start()
        self.addCleanup(avant.stop)
        inspection = search_console.requests.post.side_effect

        def post(url, **kw):
            if url == search_console.URL_JETON:
                self.portees.append(jwt.decode(kw["data"]["assertion"], options={"verify_signature": False})["scope"])
                return Reponse(200, {"access_token": "jeton-de-test"})
            if url == search_console.URL_JETON_DNS:
                assert kw["json"] == {"site": {"type": "INET_DOMAIN", "identifier": "kozilou.fr"}, "verificationMethod": "DNS_TXT"}
                return Reponse(200, {"method": "DNS_TXT", "token": "google-site-verification=abc123"})
            if url == search_console.URL_VALIDATION:
                assert kw["params"] == {"verificationMethod": "DNS_TXT"}
                if not dns_vu:
                    return Reponse(400, {"error": {"code": 400, "message": "The necessary verification token could not be found on your site."}})
                return Reponse(200, {"id": "dns%3A%2F%2Fkozilou.fr", "owners": [EMAIL, "f@example.com"]})
            return inspection(url, **kw)

        search_console.requests.post.side_effect = post
        put = mock.patch("blog.search_console.requests.put", return_value=Reponse(204, {}))
        self.put = put.start()
        self.addCleanup(put.stop)

    def test_premier_lancement_donne_la_ligne_txt(self):
        self.faux_google(dns_vu=False)
        sortie = StringIO()
        call_command("relier_search_console", stdout=sortie)
        texte = sortie.getvalue()
        self.assertIn("google-site-verification=abc123", texte)
        self.assertIn("SANS supprimer", texte)
        self.assertIn("relancez exactement la même commande", texte)
        self.put.assert_not_called()
        self.assertFalse((self.dossier / "etat.json").exists())

    def test_ligne_vue_le_compte_devient_proprietaire_et_verifie(self):
        self.faux_google(dns_vu=True)
        sortie = StringIO()
        call_command("relier_search_console", stdout=sortie)
        texte = sortie.getvalue()
        self.assertIn("propriétaire validé", texte)
        self.assertIn("1 indexée(s)", texte)
        self.assertIn("sc-domain%3Akozilou.fr", self.put.call_args.args[0])
        # écriture seulement pour la mise en place, l'inspection reste en lecture seule
        self.assertIn(search_console.PORTEE_VALIDATION, self.portees)
        self.assertIn(search_console.PORTEE_ECRITURE, self.portees)
        self.assertEqual(self.portees[-1], search_console.PORTEE)

    def test_api_de_validation_pas_activee(self):
        self.faux_google(dns_vu=False)
        search_console.requests.post.side_effect = lambda url, **kw: (
            Reponse(200, {"access_token": "t"}) if url == search_console.URL_JETON else
            Reponse(403, {"error": {"message": "Google Site Verification API has not been used in project 1 before or it is disabled. siteverification.googleapis.com"}}))
        from django.core.management.base import CommandError
        with self.assertRaisesMessage(CommandError, "Google Site Verification API"):
            call_command("relier_search_console", stdout=StringIO())

    def test_plan_b_dans_le_pas_a_pas(self):
        html = self.client.get(self.url).content.decode()
        self.assertIn("adresse e-mail introuvable", html)
        self.assertIn("relier_search_console", html)
        self.assertIn("propriétaire validé", html)


class AlertesIndexationTests(IndexationGoogleTests.__base__):
    """Alerte des pages non indexées ou à corriger : bandeau de l'accueil + résumé du jour, une seule fois par page."""

    def setUp(self):
        IndexationGoogleTests.setUp(self)
        IndexationGoogleTests.deposer_cle(self)

    def verifier(self, **kw):
        with google(**kw):
            call_command("verifier_indexation", stdout=StringIO())

    def vieillir(self, jours=8):
        """Comme si les pages étaient connues depuis plus longtemps que le délai laissé aux pages nouvelles."""
        from datetime import timedelta

        from django.utils import timezone

        chemin = self.dossier / "etat.json"
        etat = json.loads(chemin.read_text())
        for p in etat["pages"]:
            p["premiere_vue"] = (timezone.localdate() - timedelta(days=jours)).isoformat()
        chemin.write_text(json.dumps(etat))

    def test_page_nouvelle_pas_d_alerte_mais_page_a_corriger_tout_de_suite(self):
        self.verifier(indexees=["kozilou.fr/"], bloquees=["/confidentialite/"])
        a = search_console.alerte_accueil()
        self.assertEqual((a["a_demander"], a["a_corriger"]), (0, 1))
        self.vieillir()
        a = search_console.alerte_accueil()
        self.assertGreater(a["a_demander"], 0)
        self.assertEqual(a["a_corriger"], 1)

    def test_bandeau_accueil_et_bouton_vu(self):
        self.verifier(indexees=["kozilou.fr/"], bloquees=["/confidentialite/"])
        html = self.client.get(reverse("admin:index")).content.decode()
        self.assertIn('class="alerte-indexation"', html)
        self.assertIn("Google : 1 page à corriger", html)
        r = self.client.post(self.url, {"action": "vu", "next": reverse("admin:index")})
        self.assertRedirects(r, reverse("admin:index"), fetch_redirect_response=False)
        self.assertNotIn('class="alerte-indexation"', self.client.get(reverse("admin:index")).content.decode())
        # une autre page qui pose problème fait revenir le bandeau
        self.vieillir()
        self.assertIn("pas encore indexée", self.client.get(reverse("admin:index")).content.decode())

    def test_page_revenue_a_la_normale_puis_retombee_est_resignalee(self):
        self.verifier(indexees=["kozilou.fr/"], bloquees=["/confidentialite/"])
        self.client.post(self.url, {"action": "vu"})
        self.assertIsNone(search_console.alerte_accueil())
        self.verifier(indexees=["kozilou.fr/", "/confidentialite/"])
        self.verifier(indexees=["kozilou.fr/"], bloquees=["/confidentialite/"])
        self.assertEqual(search_console.alerte_accueil()["a_corriger"], 1)

    def test_pas_de_bandeau_pour_un_autre_compte(self):
        self.verifier(bloquees=["/confidentialite/"])
        autre = User.objects.create_user("compta", "c@example.com", "x", is_staff=True)
        self.client.force_login(autre)
        self.assertNotIn('class="alerte-indexation"', self.client.get(reverse("admin:index")).content.decode())

    def test_resume_du_jour_une_seule_fois_par_page(self):
        from patrimoine import notifications
        from patrimoine.models import AppareilNotification

        notifications.reglages(self.admin, creer=True)
        AppareilNotification.objects.create(utilisateur_id=self.admin.pk, endpoint="https://push.example/1", p256dh="x", auth="y")
        self.verifier(bloquees=["/confidentialite/"])
        textes = [t for t, _ in notifications.resume(self.admin)]
        self.assertIn("🔎 Google : 1 page à corriger", textes)
        with mock.patch.object(notifications, "_envoyer_a", return_value=True) as envoi:
            self.assertEqual(notifications.envoyer_resume(self.admin), 1)
        self.assertIn("Google : 1 page à corriger", envoi.call_args.args[1]["body"])
        # la nuit suivante, même page toujours cassée : plus signalée sur le téléphone
        self.verifier(bloquees=["/confidentialite/"])
        self.assertNotIn("🔎 Google : 1 page à corriger", [t for t, _ in notifications.resume(self.admin)])
        # le bandeau de l'accueil, lui, reste tant que « Vu » n'est pas cliqué
        self.assertIsNotNone(search_console.alerte_accueil())

    def test_pas_de_ligne_pour_un_compte_non_administrateur(self):
        from patrimoine import notifications

        autre = User.objects.create_user("compta", "c@example.com", "x", is_staff=True)
        self.verifier(bloquees=["/confidentialite/"])
        self.assertEqual(notifications._ligne_indexation(autre), [])
