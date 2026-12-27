"""Bulle « Une question ? » : questions-réponses de l'appli (patrimoine/faq.py)."""
import json
import re

from django.contrib.auth.models import User
from django.test import TestCase

from . import droits, faq, mode_simple


def questions_de_la_page(html):
    m = re.search(r'<script id="qa-questions" type="application/json">(.*?)</script>', html, re.S)
    return json.loads(m[1]) if m else None


class BulleAideTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("fabien", "f@example.com", "x")

    def test_bulle_sur_chaque_ecran_de_l_appli(self):
        self.client.force_login(self.admin)
        for adresse in ("/admin/", "/admin/patrimoine/bail/", "/loyers/encaisser-le-mois/"):
            html = self.client.get(adresse).content.decode()
            self.assertIn('id="qa-bouton"', html, adresse)
            self.assertIn("Une question ?", html)
        self.assertGreaterEqual(len(questions_de_la_page(html)), 30)

    def test_pas_de_bulle_sans_connexion(self):
        html = self.client.get("/admin/login/").content.decode()
        self.assertNotIn('id="qa-bouton"', html)

    def test_chaque_lien_ouvre_un_ecran(self):
        """Un menu renommé ou une page retirée casse la réponse : chaque lien doit s'ouvrir."""
        self.client.force_login(self.admin)
        tout = faq.pour({**droits.niveaux(self.admin), "admin": True, "site": True})
        self.assertEqual(len(tout), len(faq.QUESTIONS))
        for q in tout:
            if "u" in q:
                r = self.client.get(q["u"], follow=True)  # Mails : la liste mène tout droit au réglage
                self.assertEqual(r.status_code, 200, f"{q['q']} → {q['u']}")

    def test_questions_des_demandes_de_fabien(self):
        textes = " ".join(q[0] for q in faq.QUESTIONS)
        for attendu in ("récap des dépôts de garantie", "attestation d'assurance reçue", "reçu du dépôt de garantie",
                        "écrire à un locataire", "adresse de réponse des mails"):
            self.assertIn(attendu, textes)

    def test_seulement_ce_que_l_utilisateur_peut_ouvrir(self):
        invite = User.objects.create_user("compta", "c@example.com", "x", is_staff=True)
        droits.appliquer(invite, {"compta": droits.CONSULTATION})
        invite = User.objects.get(pk=invite.pk)
        self.client.force_login(invite)
        qs = questions_de_la_page(self.client.get("/admin/").content.decode())
        textes = [q["q"] for q in qs]
        self.assertIn("Où préparer ma déclaration de revenus fonciers ?", textes)
        self.assertNotIn("Comment changer l'adresse de réponse des mails ?", textes)  # administrateur seulement
        self.assertNotIn("Comment noter un loyer payé ?", textes)  # pas de droit sur les loyers
        self.assertNotIn("Comment ajouter une facture ?", textes)  # consultation seulement

    def test_mode_simplifie_masque_les_questions_expertes(self):
        mode_simple.regler(self.admin, True)
        self.client.force_login(self.admin)
        textes = [q["q"] for q in questions_de_la_page(self.client.get("/admin/").content.decode())]
        self.assertNotIn("Comment importer mes réservations Airbnb ou Booking ?", textes)
        self.assertIn("Comment envoyer le reçu du dépôt de garantie au locataire ?", textes)

    def test_aucun_conseil_fiscal_ou_juridique(self):
        for question, _, reponse, *_ in faq.QUESTIONS:
            for mot in ("nous vous conseillons", "il est préférable", "optez", "vous devez déclarer", "avantageux"):
                self.assertNotIn(mot, reponse.lower(), question)
