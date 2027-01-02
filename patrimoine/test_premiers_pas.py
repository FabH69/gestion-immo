"""Guide de première connexion : fenêtre de bienvenue (espace vide), carte « Vos premiers pas », visite en bulles."""
from django.contrib.auth.models import User
from django.test import TestCase

from . import accueil, mode_simple, premiers_pas
from .models import Bien, PreferencesAccueil, Proprietaire


class PremiersPasTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser("julie", "j@example.com", "x", first_name="Julie")
        self.client.force_login(self.user)

    def accueil(self, suite=""):
        return self.client.get("/admin/" + suite).content.decode()

    def test_bienvenue_a_la_premiere_connexion(self):
        html = self.accueil()
        self.assertIn('id="pp-bienvenue"', html)
        self.assertIn("Bienvenue sur Kozilou, Julie", html)
        self.assertIn("Parlez-nous de vous", html)
        self.assertNotIn("pp-carte", html)

    def test_pas_de_fenetre_si_l_espace_a_deja_des_donnees(self):
        Bien.objects.create(nom="Chazay", proprietaire=Proprietaire.objects.create(nom="Julie"))
        html = self.accueil()
        self.assertNotIn('id="pp-bienvenue"', html)
        self.assertNotIn('class="pp-carte"', html)
        self.assertIn("Aide · revoir le guide", html)

    def test_commencer_regle_le_mode_et_affiche_la_carte(self):
        r = self.client.post("/accueil/premiers-pas/", {"action": "commencer", "profil": "direct", "logements": "2-5", "suite": "accueil"})
        self.assertRedirects(r, "/admin/", fetch_redirect_response=False)
        self.assertTrue(mode_simple.actif(User.objects.get(pk=self.user.pk)))
        etat = premiers_pas.etat(self.user)
        self.assertEqual((etat["etat"], etat["profil"], etat["logements"]), ("en_cours", "direct", "2-5"))
        html = self.accueil()
        self.assertNotIn('id="pp-bienvenue"', html)
        self.assertIn("Vos premiers pas", html)
        self.assertIn("1/5", html)
        self.assertIn("Ajouter un bien", html)

    def test_meuble_garde_le_mode_complet(self):
        mode_simple.regler(self.user, True)
        self.client.post("/accueil/premiers-pas/", {"action": "commencer", "profil": "meuble", "suite": "accueil"})
        self.assertFalse(mode_simple.actif(User.objects.get(pk=self.user.pk)))

    def test_suite_bien_et_visite(self):
        r = self.client.post("/accueil/premiers-pas/", {"action": "commencer", "profil": "sci", "suite": "bien"})
        self.assertRedirects(r, "/admin/patrimoine/bien/add/", fetch_redirect_response=False)
        r = self.client.post("/accueil/premiers-pas/", {"action": "commencer", "suite": "visite"})
        self.assertRedirects(r, "/admin/?visite=1", fetch_redirect_response=False)
        html = self.accueil("?visite=1")
        self.assertIn('id="pp-visite"', html)
        self.assertIn("Vos biens et leurs lots", html)

    def test_etapes_cochees_par_les_donnees(self):
        premiers_pas.enregistrer(self.user, etat=premiers_pas.EN_COURS)
        Bien.objects.create(nom="Chazay", proprietaire=Proprietaire.objects.create(nom="Julie"))
        carte = premiers_pas.carte(self.user, {"biens": "modification", "baux": "modification", "loyers": "modification", "admin": True})
        faits = {e["code"]: e["fait"] for e in carte["etapes"]}
        self.assertEqual(faits, {"compte": True, "bien": True, "bail": False, "banque": False, "envois": False})
        self.assertEqual(next(e["code"] for e in carte["etapes"] if e["en_cours"]), "bail")
        self.assertEqual((carte["faits"], carte["total"]), (2, 5))
        # sans droit de modification ni administrateur : les étapes qu'on ne peut pas faire sont retirées
        self.assertEqual([e["code"] for e in premiers_pas.etapes(self.user, {"biens": "consultation"})], ["compte"])

    def test_passer_puis_revoir(self):
        self.client.post("/accueil/premiers-pas/", {"action": ["commencer", "passer"]})
        self.assertEqual(premiers_pas.etat(self.user)["etat"], "masque")
        html = self.accueil()
        self.assertNotIn('id="pp-bienvenue"', html)
        self.assertNotIn('class="pp-carte"', html)
        r = self.client.post("/accueil/premiers-pas/", {"action": "revoir"})
        self.assertRedirects(r, "/admin/?bienvenue=1", fetch_redirect_response=False)
        html = self.accueil("?bienvenue=1")
        self.assertIn('id="pp-bienvenue"', html)
        self.assertIn('class="pp-carte"', html)

    def test_guide_termine_s_efface_seul(self):
        droits = {"biens": "modification"}
        premiers_pas.enregistrer(self.user, etat=premiers_pas.EN_COURS, revu=False)
        Bien.objects.create(nom="Chazay", proprietaire=Proprietaire.objects.create(nom="Julie"))
        self.assertIsNone(premiers_pas.carte(self.user, droits))
        # rouvert par « Aide · revoir le guide » : la carte « Bravo » reste visible
        self.client.post("/accueil/premiers-pas/", {"action": "revoir"})
        carte = premiers_pas.carte(self.user, droits)
        self.assertTrue(carte["fini"])

    def test_personnaliser_l_accueil_garde_le_guide(self):
        premiers_pas.enregistrer(self.user, etat=premiers_pas.EN_COURS, profil="sci")
        accueil.enregistrer(self.user, accueil.reglages_d_origine())
        self.assertEqual(premiers_pas.etat(self.user)["profil"], "sci")
        self.assertIn("blocs", PreferencesAccueil.objects.get(utilisateur=self.user).reglages)
