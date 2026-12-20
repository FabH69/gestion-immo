"""Mode simplifié : un réglage par utilisateur masque les écrans experts du menu et de l'accueil, sans rien interdire."""
from django.contrib.auth.models import User
from django.test import TestCase

from . import accueil, droits, mode_simple
from .models import PreferencesAffichage


class ModeSimpleTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("fabien", "f@example.com", "x")
        self.client.force_login(self.admin)

    def menu(self):
        return self.client.get("/admin/").content.decode()

    def test_mode_complet_par_defaut(self):
        self.assertFalse(mode_simple.actif(self.admin))
        html = self.menu()
        for texte in (">Courte durée<", ">Ma maison<", ">Plus-value<", "Juridique", "Revue des comptes", "Passer au mode simplifié"):
            self.assertIn(texte, html)

    def test_menu_simplifie(self):
        mode_simple.regler(self.admin, True)
        html = self.menu()
        for texte in (">Courte durée<", ">Ma maison<", ">Plus-value<", ">Juridique", ">Revue des comptes", ">Syndics",
                      ">Règles de rapprochement", ">Connexion à la banque", ">Suivi des encaissements<", "Sites utiles"):
            self.assertNotIn(texte, html, texte)
        for texte in ("Biens et lots", "Encaisser le mois", "Candidatures", "Mes dossiers", "Ma déclaration de revenus",
                      "Relevé de banque", "Agences de gestion", "Simulations", "État des loyers encaissés",
                      "<span>Paramètres</span>", "Passer au mode complet"):
            self.assertIn(texte, html, texte)
        # Paramètres : les liens experts sont masqués, ceux des administrateurs restent
        page = self.client.get("/reglages/").content.decode().split('id="content-main"')[1]
        for texte in ("Liste des champs", "Modèles location", "Sites utiles", "Balles"):
            self.assertNotIn(texte, page, texte)
        for texte in ("Utilisateurs et droits", "Sauvegardes", "Import Excel", "Passer au mode complet"):
            self.assertIn(texte, page, texte)

    def test_pages_expertes_toujours_accessibles(self):
        mode_simple.regler(self.admin, True)
        self.assertEqual(self.client.get("/admin/patrimoine/syndic/").status_code, 200)

    def test_bascule_depuis_le_menu(self):
        r = self.client.post("/affichage/mode-simplifie/", {"next": "/admin/patrimoine/bien/"})
        self.assertRedirects(r, "/admin/patrimoine/bien/", fetch_redirect_response=False)
        self.assertTrue(PreferencesAffichage.objects.get(utilisateur=self.admin).mode_simplifie)
        r = self.client.post("/affichage/mode-simplifie/", {"next": "https://ailleurs.example/"})
        self.assertRedirects(r, "/admin/", fetch_redirect_response=False)
        self.assertFalse(PreferencesAffichage.objects.get(utilisateur=self.admin).mode_simplifie)

    def test_accueil_simplifie(self):
        d = {**droits.niveaux(self.admin), "mode_simple": True}
        self.assertFalse(accueil._visible_pour("tresorerie", d))
        dispo = accueil.disposition(self.admin, d)
        codes = [c for s in dispo["sections"] for c in ([s["largeur"]] if "largeur" in s else s["gauche"] + s["droite"])]
        self.assertNotIn("tresorerie", codes)
        self.assertNotIn("justificatifs", dispo["donnees"]["compta"])
        self.assertIn("factures", dispo["donnees"]["compta"])
        actions = [c["code"] for b in accueil.pour_l_ecran(self.admin, d) if b["code"] == "actions" for c in b["choix"]]
        self.assertNotIn("reservation", actions)
        self.assertIn("quittance", actions)

    def test_reglage_dans_la_fiche_utilisateur(self):
        autre = User.objects.create_user("lea", password="x", is_staff=True)
        page = f"/admin/auth/user/{autre.pk}/change/"
        self.assertIn('name="mode_simplifie"', self.client.get(page).content.decode())
        donnees = {"username": "lea", "is_active": "on", "mode_simplifie": "on"}
        donnees.update({f"droit_{c}": droits.CONSULTATION for c, *_ in droits.MODULES})
        r = self.client.post(page, donnees)
        self.assertEqual(r.status_code, 302, r.content.decode()[:2000] if r.status_code != 302 else "")
        self.assertTrue(mode_simple.actif(User.objects.get(pk=autre.pk)))
