"""« Envoyer le reçu au locataire » : reçu du dépôt de garantie en PDF envoyé par mail depuis l'appli."""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings

from .models import Bail, Bien, Locataire, Lot, MouvementDepot, ParametresMail, Proprietaire

LOCMEM = "django.core.mail.backends.locmem.EmailBackend"


@override_settings(ENVOI_MAIL_BACKEND=LOCMEM)
@mock.patch("patrimoine.pdf_word.docx_en_pdf", return_value=b"%PDF-1.4 recu")
class EnvoyerRecuDepotTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="B", adresse="3 rue X", code_postal="69000", ville="Lyon")
        lot = Lot.objects.create(bien=bien, designation="Apt 1")
        self.bail = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2025, 1, 1), loyer_hc=600, depot_garantie=Decimal("1200"))
        self.bail.locataires.add(Locataire.objects.create(civilite="Mme", prenom="Léa", nom="DUPONT", email="lea@exemple.fr"))
        self.url = f"/baux/{self.bail.pk}/envoyer-recu-depot/"

    def test_page_pre_remplie(self, _pdf):
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x", nom_expediteur="Fabien")
        page = self.client.get(self.url).content.decode()
        self.assertIn('value="lea@exemple.fr"', page)
        self.assertIn("Bonjour Mme Dupont,", page)
        self.assertIn("dépôt de garantie de 1 200 €", page)
        self.assertIn("3 rue X, 69000 Lyon", page)
        self.assertIn("Envoyer le reçu", page)
        self.assertIn("M'envoyer une copie (proprio@gmail.com)", page)

    def test_envoi_avec_pdf_et_copie(self, _pdf):
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x", nom_expediteur="Fabien")
        r = self.client.post(self.url, {"emails": "lea@exemple.fr", "objet": "Votre reçu", "texte": "Bonjour", "copie": "1"})
        self.assertRedirects(r, f"/admin/patrimoine/bail/{self.bail.pk}/change/", fetch_redirect_response=False)
        envoye = mail.outbox[-1]
        self.assertEqual(envoye.to, ["lea@exemple.fr"])
        self.assertEqual(envoye.bcc, ["proprio@gmail.com"])
        self.assertEqual(envoye.subject, "Votre reçu")
        nom, contenu, type_mime = envoye.attachments[0]
        self.assertEqual((nom, contenu, type_mime), ("recu-depot-de-garantie-lyon.pdf", b"%PDF-1.4 recu", "application/pdf"))

    def test_sans_copie(self, _pdf):
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x")
        self.client.post(self.url, {"emails": "lea@exemple.fr", "objet": "o", "texte": "t"})
        self.assertEqual(mail.outbox[-1].bcc, [])

    def test_montant_d_un_encaissement(self, _pdf):
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x")
        m = MouvementDepot.objects.create(bail=self.bail, date=date(2025, 1, 1), montant=Decimal("1150.50"))
        page = self.client.get(f"{self.url}?mouvement={m.pk}").content.decode()
        self.assertIn("1 150,50 €", page)
        self.assertIn(f'name="mouvement" value="{m.pk}"', page)

    def test_sans_parametres_mails_rien_ne_part(self, _pdf):
        page = self.client.get(self.url).content.decode()
        self.assertIn("remplissez d'abord les Paramètres › Mails", page)
        self.client.post(self.url, {"emails": "lea@exemple.fr", "objet": "o", "texte": "t"})
        self.assertEqual(len(mail.outbox), 0)

    def test_bouton_sur_la_fiche_et_le_bloc_depot(self, _pdf):
        page = self.client.get(f"/admin/patrimoine/bail/{self.bail.pk}/change/").content.decode()
        self.assertIn(self.url, page)
        self.assertIn("Envoyer au locataire (PDF)", page)

    def test_recu_en_pdf(self, pdf):
        r = self.client.get(f"/baux/{self.bail.pk}/recu-depot-garantie.docx?format=pdf")
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(pdf.called)

    def test_depuis_la_liste_des_depots(self, _pdf):
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x")
        m = MouvementDepot.objects.create(bail=self.bail, date=date(2025, 1, 1), montant=Decimal("1200"))
        liste = "/admin/patrimoine/mouvementdepot/"
        page = self.client.get(liste + "?en_cours=tous").content.decode()
        lien = f"{self.url}?mouvement={m.pk}&amp;next={liste}"
        self.assertIn(lien, page)
        page = self.client.get(lien.replace("&amp;", "&")).content.decode()
        self.assertIn(f'name="next" value="{liste}"', page)
        r = self.client.post(self.url, {"emails": "lea@exemple.fr", "objet": "o", "texte": "t", "mouvement": m.pk, "next": liste})
        self.assertRedirects(r, liste, fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)

    def test_next_externe_ignore(self, _pdf):
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x")
        r = self.client.post(self.url, {"emails": "lea@exemple.fr", "objet": "o", "texte": "t", "next": "https://pirate.example/"})
        self.assertRedirects(r, f"/admin/patrimoine/bail/{self.bail.pk}/change/", fetch_redirect_response=False)
