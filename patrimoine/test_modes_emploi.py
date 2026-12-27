"""Modes d'emploi des écrans (patrimoine/modes_emploi.py) : page, lien de la bulle d'aide, droits, un guide par écran."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from . import droits, mode_simple, modes_emploi
from .templatetags.tableau_bord import _menu

TOUT = {**{code: droits.MODIFICATION for code, *_ in droits.MODULES}, "admin": True}


class ModesEmploiTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("fabien", "f@example.com", "x")

    def test_page_et_trois_sujets_demandes(self):
        self.client.force_login(self.admin)
        html = self.client.get(reverse("modes_emploi")).content.decode()
        for attendu in ('id="guide-agenda"', 'id="guide-connexion-banque"', 'id="guide-factures-electroniques"',
                        'id="guide-comptes-bancaires"', "enablebanking.com", "Synchroniser avec la banque",
                        "offre API", "📅 dans mon agenda"):
            self.assertIn(attendu, html)

    def test_chaque_entree_du_menu_a_son_mode_d_emploi(self):
        sans = []
        for _, entrees in _menu():
            for e in entrees:
                for libelle, url in [(e[1], e[2])] + [(s[0], s[1]) for s in e[4]]:
                    if libelle == "Articles du blog":
                        continue
                    if not modes_emploi.guide_de_l_ecran(url.split("?")[0], TOUT):
                        sans.append(f"{libelle} ({url})")
        self.assertEqual(sans, [])

    def test_chaque_ecran_cite_s_ouvre(self):
        """Un écran renommé ou retiré casse le mode d'emploi : chaque adresse doit s'ouvrir."""
        self.client.force_login(self.admin)
        for g in modes_emploi.GUIDES:
            for nom in g["ecrans"]:
                url = reverse(nom)
                r = self.client.get(url, follow=True)
                self.assertEqual(r.status_code, 200, f"{g['id']} → {url}")

    def test_bulle_propose_le_mode_d_emploi_de_l_ecran(self):
        self.client.force_login(self.admin)
        html = self.client.get(reverse("agenda_abonnement")).content.decode()
        self.assertIn("Mode d'emploi de cet écran", html)
        self.assertIn("#guide-agenda", html)
        html = self.client.get(reverse("admin:patrimoine_comptebancaire_add")).content.decode()
        self.assertIn("#guide-comptes-bancaires", html)
        self.assertIn(reverse("modes_emploi"), html)  # menu et bulle

    def test_ecran_ouvert_depuis_la_bulle(self):
        self.client.force_login(self.admin)
        r = self.client.get(reverse("modes_emploi"), {"ecran": reverse("releve_banque")})
        self.assertEqual(r.context["ouvert"], "releve")
        self.assertIn('id="guide-releve" open', r.content.decode())

    def test_seulement_ce_que_l_utilisateur_peut_ouvrir(self):
        invite = User.objects.create_user("compta", "c@example.com", "x", is_staff=True)
        droits.appliquer(invite, {"compta": droits.CONSULTATION})
        self.client.force_login(User.objects.get(pk=invite.pk))
        html = self.client.get(reverse("modes_emploi")).content.decode()
        self.assertIn('id="guide-dossiers"', html)
        self.assertNotIn('id="guide-connexion-banque"', html)  # administrateur seulement
        self.assertNotIn('id="guide-encaisser"', html)  # pas de droit sur les loyers

    def test_mode_simplifie_masque_les_ecrans_experts(self):
        mode_simple.regler(self.admin, True)
        self.client.force_login(self.admin)
        html = self.client.get(reverse("modes_emploi")).content.decode()
        self.assertNotIn('id="guide-courte-duree"', html)
        self.assertIn('id="guide-agenda"', html)
