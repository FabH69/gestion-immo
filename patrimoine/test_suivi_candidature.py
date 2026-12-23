"""Fiche candidature : colonne « Suivi du dossier » (étapes, dates, étape en cours en orange avec ses boutons)."""
import re
from datetime import date

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import Bien, Candidature, Lot, ParametresMail, Proprietaire


def etats(page):
    """{clé de l'étape: état} lus dans la colonne de suivi."""
    return dict((cle, etat) for etat, cle in re.findall(r'class="suivi-etape (\S+)" data-etape="(\w+)"', page))


class SuiviCandidatureTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Vaugneray", adresse="1 rue", code_postal="69670", ville="Vaugneray")
        self.lot = Lot.objects.create(bien=bien, designation="Vaugneray")
        self.client.force_login(User.objects.create_superuser("admin", "a@x.fr", "x"))

    def fiche(self, c):
        return self.client.get(f"/admin/patrimoine/candidature/{c.pk}/change/").content.decode()

    def test_dossier_recu_propose_retenir(self):
        c = Candidature.objects.create(lot=self.lot, statut="recue", prenom="Linda", nom="Ilekti", recue_le=timezone.now())
        page = self.fiche(c)
        self.assertIn("Suivi du dossier", page)
        self.assertIn("suivi_candidature.css", page)
        self.assertEqual(etats(page), {"lien": "faite", "recue": "faite", "retenue": "courante", "confirmation": "a-venir",
                                       "complet": "a-venir", "bail": "a-venir", "signe": "a-venir"})  # pas de Visale : pas d'étape Visale
        self.assertIn("Retenir ce candidat", page)
        self.assertIn("2 étapes faites sur 7", page)

    def test_retenir_note_la_date_et_attend_le_dossier_de_bail(self):
        c = Candidature.objects.create(lot=self.lot, statut="recue", prenom="Linda", nom="Ilekti", email="l@x.fr",
                                       type_garantie="visale", recue_le=timezone.now())
        self.client.post(f"/admin/patrimoine/candidature/{c.pk}/retenir/")
        c.refresh_from_db()
        self.assertTrue(c.retenue_le)
        c.confirmation_envoyee_le = timezone.now()
        c.save()
        page = self.fiche(c)
        self.assertEqual(etats(page), {"lien": "faite", "recue": "faite", "retenue": "faite", "confirmation": "faite",
                                       "complet": "courante", "visale": "a-venir", "bail": "a-venir", "signe": "a-venir"})
        self.assertIn(timezone.localtime(c.retenue_le).strftime("%d/%m/%Y · %H:%M"), page)
        self.assertIn("Revoir le message", page)
        self.assertIn("En attente du candidat aujourd&#x27;hui", page)
        self.assertIn("Relancer le candidat", page)
        self.assertIn(f'data-lien="http://testserver/candidature/{c.jeton}/bail/"', page)  # Copier le lien
        self.assertIn("C&#x27;est fait", page)
        self.assertIn("Créer le bail sans attendre", page)
        self.assertIn("4 étapes faites sur 8", page)

    def test_relancer_envoie_le_lien_et_note_la_relance(self):
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x", nom_expediteur="Fabien")
        c = Candidature.objects.create(lot=self.lot, statut="retenue", prenom="Linda", email="l@x.fr",
                                       retenue_le=timezone.now(), confirmation_envoyee_le=timezone.now())
        self.assertIn(f'href="/admin/patrimoine/candidature/{c.pk}/relance/">Relancer le candidat</a>', self.fiche(c))
        with override_settings(ENVOI_MAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            self.client.post(f"/admin/patrimoine/candidature/{c.pk}/relance/")
        self.assertIn(f"/candidature/{c.jeton}/bail/", mail.outbox[-1].body)
        self.assertEqual(mail.outbox[-1].subject, "Rappel – votre dossier de bail pour Vaugneray")
        self.assertIn("Je reviens vers vous", mail.outbox[-1].body)
        c.refresh_from_db()
        self.assertTrue(c.relance_le)
        self.assertIn("Relancé aujourd&#x27;hui", self.fiche(c))

    def test_sans_parametres_mail_relance_par_la_messagerie(self):
        c = Candidature.objects.create(lot=self.lot, statut="retenue", prenom="Linda", email="l@x.fr", retenue_le=timezone.now())
        page = self.fiche(c)
        self.assertRegex(page, r'<a class="button default" href="mailto:l@x.fr\?[^"]*">Relancer le candidat</a>')

    def test_visale_c_est_fait_revient_sur_la_fiche(self):
        c = Candidature.objects.create(lot=self.lot, statut="retenue", type_garantie="visale", retenue_le=timezone.now())
        r = self.client.post(f"/candidatures/{c.pk}/visale-faite/?next=/admin/patrimoine/candidature/{c.pk}/change/")
        self.assertEqual(r["Location"], f"/admin/patrimoine/candidature/{c.pk}/change/")
        c.refresh_from_db()
        self.assertEqual(c.visale_faite_le, date.today())
        page = self.fiche(c)
        self.assertEqual(etats(page)["visale"], "faite")
        self.assertIn(date.today().strftime("%d/%m/%Y"), page)

    def test_non_retenu(self):
        c = Candidature.objects.create(lot=self.lot, statut="refusee", recue_le=timezone.now())
        page = self.fiche(c)
        self.assertEqual(etats(page), {"lien": "faite", "recue": "faite", "refusee": "faite"})
        self.assertIn("Non retenue", page)
        self.assertNotIn("Créer le bail", page)

    def test_ajout_sans_suivi(self):
        self.assertNotIn("Suivi du dossier", self.client.get("/admin/patrimoine/candidature/add/").content.decode())

    def test_suivi_a_gauche(self):
        """Demande du 09/12/2026 : la colonne de suivi est à gauche des champs sur PC (et au-dessus sur téléphone)."""
        from pathlib import Path

        css = (Path(__file__).parent / "static" / "patrimoine" / "suivi_candidature.css").read_text()
        self.assertIn("grid-template-columns: 380px minmax(0, 1fr)", css)
        self.assertRegex(css, r"\.suivi-dossier \{ order: -1;")
        self.assertIn("flex-direction: column;", css)


class RelanceCandidatTests(TestCase):
    """« Relancer le candidat » après la confirmation : petit rappel de ce qui est demandé (et non plus l'invitation)."""

    def setUp(self):
        proprio = Proprietaire.objects.create(nom="ALFAB", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Vaugneray", adresse="12 chemin des Vignes",
                                   code_postal="69670", ville="Vaugneray")
        self.lot = Lot.objects.create(bien=bien, designation="Vaugneray T3")
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x", nom_expediteur="Fabien Hunault")
        self.client.force_login(User.objects.create_superuser("admin", "a@x.fr", "x"))

    def candidat(self, **champs):
        return Candidature.objects.create(lot=self.lot, statut="retenue", civilite="Mme", prenom="Linda", nom="Ilekti",
                                          email="l@x.fr", retenue_le=timezone.now(), **champs)

    def test_texte_rappelle_ce_qui_est_demande(self):
        from . import mails

        c = self.candidat(confirmation_envoyee_le=timezone.now())
        texte = mails.texte_relance(c, "https://exemple/lien")
        self.assertTrue(texte.startswith("Madame ILEKTI,"))
        self.assertIn("logement situé 12 chemin des Vignes, 69670 Vaugneray, pour lequel votre candidature a été retenue", texte)
        self.assertIn("- votre état civil complet (date et lieu de naissance) et votre adresse actuelle ;", texte)
        self.assertIn("- votre attestation d'assurance habitation", texte)
        self.assertIn("(elle peut être transmise plus tard, au moment de l'état des lieux d'entrée).", texte)
        self.assertNotIn("RIB", texte)  # le RIB est fourni par le bailleur
        self.assertNotIn("garant", texte)
        self.assertNotIn("IBAN", texte)
        self.assertIn("https://exemple/lien", texte)
        self.assertTrue(texte.endswith("Bien cordialement.\n\nFabien Hunault\nreprésentant de la SCI ALFAB"))

    def test_avec_garant_demande_ses_elements(self):
        from . import mails

        c = self.candidat(confirmation_envoyee_le=timezone.now(), type_garantie="garant")
        self.assertIn("- les éléments de votre garant (identité, adresse, pièce d'identité) ;", mails.texte_relance(c, "u"))

    def test_avant_la_confirmation_le_bouton_renvoie_l_invitation(self):
        c = self.candidat()
        with override_settings(ENVOI_MAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            self.client.post(f"/candidatures/{c.pk}/envoyer-lien/")
        self.assertNotIn("Rappel", mail.outbox[-1].subject)
        c.refresh_from_db()
        self.assertIsNone(c.relance_le)

    def test_relance_mise_en_forme_et_message(self):
        c = self.candidat(confirmation_envoyee_le=timezone.now())
        with override_settings(ENVOI_MAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            r = self.client.post(f"/admin/patrimoine/candidature/{c.pk}/relance/", follow=True)
        self.assertContains(r, "Relance envoyée à l@x.fr.")
        html = mail.outbox[-1].alternatives[0][0]
        self.assertIn(f'<a href="http://testserver/candidature/{c.jeton}/bail/">', html)

    def test_sans_parametres_mail_la_messagerie_reprend_le_rappel(self):
        ParametresMail.objects.all().delete()
        c = self.candidat(confirmation_envoyee_le=timezone.now())
        page = self.client.get(f"/admin/patrimoine/candidature/{c.pk}/relance/").content.decode()
        self.assertIn("Ouvrir dans ma messagerie", page)
        self.assertNotIn("Envoyer la relance", page)
        self.assertIn("Rappel – votre dossier de bail pour Vaugneray T3", page)

    def test_relance_affichee_avant_envoi_et_modifiable(self):
        c = self.candidat(confirmation_envoyee_le=timezone.now())
        page = self.client.get(f"/admin/patrimoine/candidature/{c.pk}/relance/").content.decode()
        self.assertEqual(len(mail.outbox), 0)  # rien ne part à l'ouverture
        self.assertIn('value="Rappel – votre dossier de bail pour Vaugneray T3"', page)
        self.assertIn("Je reviens vers vous au sujet du logement", page)
        self.assertIn("Envoyer la relance", page)
        self.assertIn("› Relance</div>", page)
        with override_settings(ENVOI_MAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            self.client.post(f"/admin/patrimoine/candidature/{c.pk}/relance/",
                             {"email": "autre@x.fr", "objet": "Petit rappel", "texte": "Bonjour Linda, texte modifié."})
        envoye = mail.outbox[-1]
        self.assertEqual((envoye.to, envoye.subject, envoye.body), (["autre@x.fr"], "Petit rappel", "Bonjour Linda, texte modifié."))
        c.refresh_from_db()
        self.assertTrue(c.relance_le)
        self.assertEqual(c.email, "autre@x.fr")

    def test_relance_impossible_si_non_retenu(self):
        c = Candidature.objects.create(lot=self.lot, statut="recue", prenom="Linda", email="l@x.fr")
        r = self.client.get(f"/admin/patrimoine/candidature/{c.pk}/relance/")
        self.assertRedirects(r, f"/admin/patrimoine/candidature/{c.pk}/change/", fetch_redirect_response=False)
