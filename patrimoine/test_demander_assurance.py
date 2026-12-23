"""Accueil « À faire » : « Demander » l'attestation d'assurance ouvre le mail au locataire, motif choisi et texte rempli,
puis revient à l'accueil (avant : il ouvrait seulement la fiche du bail). Précision courte « lot – NOM » ; garage : assurance
responsabilité civile et véhicule, pas habitation ; locataire sans mail ; même chose pour l'entretien de chaudière."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings

from .models import Bail, Bien, JournalFait, Locataire, Lot, ParametresMail, Proprietaire
from .rappels import a_faire
from .templatetags.tableau_bord import a_faire_groupes

AUJOURDHUI = date(2026, 12, 23)


@override_settings(ENVOI_MAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class DemanderAssuranceTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@example.com", "x"))
        ParametresMail.objects.create(adresse="moi@gmail.com", mot_de_passe="x" * 16, nom_expediteur="Fabien")
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(proprietaire=proprio, nom="Saint Pierre", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.garage = Lot.objects.create(bien=self.bien, designation="Garage Saint Pierre", type=Lot.Type.GARAGE)
        self.loc = Locataire.objects.create(civilite="M.", prenom="Fabrice", nom="JOHANNEL", email="fj@example.com")
        self.bail = Bail.objects.create(lot=self.garage, type=Bail.Type.PARKING, date_debut=date(2024, 11, 1), loyer_hc=Decimal("80"))
        self.bail.locataires.add(self.loc)

    def ligne(self, categorie="Assurance"):
        return next(g for g in a_faire_groupes(a_faire(AUJOURDHUI), AUJOURDHUI) if g["categorie"] == categorie)

    def test_demander_ouvre_le_mail_pre_rempli(self):
        g = self.ligne()
        self.assertEqual(g["bouton"], "Demander")
        self.assertEqual(g["url"], f"/admin/patrimoine/locataire/{self.loc.pk}/contacter/?motif=assurance&bail={self.bail.pk}")
        self.assertEqual(g["titre"], "1 attestation d'assurance")
        self.assertEqual(g["detail"], "Garage Saint Pierre – JOHANNEL")  # ni bien répété, ni civilité, ni prénom
        page = self.client.get(g["url"], HTTP_REFERER="http://testserver/admin/").content.decode()
        self.assertIn('value="assurance" selected', page)
        self.assertIn('name="retour" value="/admin/"', page)  # retour à l'accueil après l'envoi
        self.assertIn(f'name="bail" value="{self.bail.pk}"', page)

    def test_texte_garage_et_habitation(self):
        from . import contact

        m = next(x for x in contact.motifs(self.loc, self.bail) if x["code"] == "assurance")
        self.assertEqual(m["sujet"], "Attestation d'assurance du garage")
        self.assertIn("responsabilité civile et véhicule", m["message"])
        self.assertNotIn("habitation", m["message"])
        appart = Lot.objects.create(bien=self.bien, designation="Apt 1", type=Lot.Type.APPARTEMENT)
        bail2 = Bail.objects.create(lot=appart, type=Bail.Type.NU, date_debut=date(2024, 1, 1), loyer_hc=Decimal("600"))
        bail2.locataires.add(self.loc)
        m = next(x for x in contact.motifs(self.loc, bail2) if x["code"] == "assurance")
        self.assertIn("attestation d'assurance habitation", m["message"])
        self.assertIn("Apt 1", m["message"])  # le bail demandé, pas un autre bail du même locataire

    def test_envoi_revient_a_l_accueil_et_note_la_demande(self):
        url = f"/admin/patrimoine/locataire/{self.loc.pk}/contacter/"
        r = self.client.post(url, {"motif": "assurance", "bail": self.bail.pk, "retour": "/admin/",
                                   "sujet": "Attestation", "message": "Merci"})
        self.assertRedirects(r, "/admin/", fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(JournalFait.objects.filter(titre="Attestation d'assurance demandée").exists())
        # le rappel reste jusqu'à réception (bouton « Fait »), avec la date de la demande
        self.assertIn("demandée le", self.ligne()["detail"])

    def test_locataire_sans_mail(self):
        self.loc.email = ""
        self.loc.save()
        g = self.ligne()
        page = self.client.get(g["url"]).content.decode()
        self.assertIn("n'a pas d'adresse mail", page)
        self.assertIn(f"/admin/patrimoine/locataire/{self.loc.pk}/change/?next=", page)
        self.assertIn("disabled", page)
        self.client.post(f"/admin/patrimoine/locataire/{self.loc.pk}/contacter/", {"motif": "assurance", "sujet": "a", "message": "b"})
        self.assertEqual(len(mail.outbox), 0)

    def test_plusieurs_attestations_ouvrent_la_liste(self):
        lot = Lot.objects.create(bien=self.bien, designation="Apt 2", type=Lot.Type.APPARTEMENT)
        bail = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2024, 3, 1), loyer_hc=Decimal("600"))
        bail.locataires.add(Locataire.objects.create(nom="MARTIN", email="m@example.com"))
        g = self.ligne()
        self.assertEqual(g["titre"], "2 attestations d'assurance")
        self.assertEqual(g["url"], "/a-faire/?type=assurances")
        page = self.client.get(g["url"]).content.decode()
        self.assertIn("?motif=assurance&amp;bail=", page)
        self.assertIn(">Demander</a>", page)

    def test_bail_sans_locataire_ouvre_le_bail(self):
        self.bail.locataires.clear()
        self.assertEqual(self.ligne()["url"], f"/admin/patrimoine/bail/{self.bail.pk}/change/")

    def test_chaudiere_demander(self):
        appart = Lot.objects.create(bien=self.bien, designation="Apt 1", type=Lot.Type.APPARTEMENT, chaudiere_gaz=True)
        bail = Bail.objects.create(lot=appart, type=Bail.Type.NU, date_debut=date(2024, 1, 1), loyer_hc=Decimal("600"),
                                   rappel_assurance=False)
        bail.locataires.add(self.loc)
        g = self.ligne("Chaudière")
        self.assertEqual(g["url"], f"/admin/patrimoine/locataire/{self.loc.pk}/contacter/?motif=chaudiere&bail={bail.pk}")
        self.assertIn("Apt 1", self.client.get(g["url"]).content.decode())
