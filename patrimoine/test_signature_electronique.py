"""Signature électronique du bail dans l'appli : envoi, lien personnel, code (mail ou SMS), mention du garant, PDF signé + preuve,
exemplaires envoyés, bail noté signé avec son premier loyer."""
import io
import re
import shutil
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from pypdf import PdfReader

from . import signature as logique
from . import sms
from .models import (Bail, Bien, DemandeSignature, DocumentLocataire, Echeance, Garant, Locataire, Lot, ModeleDocument, ParametresMail,
                     Proprietaire, ReglageSignature, Signataire)
from .word import MODELES

LOCMEM = "django.core.mail.backends.locmem.EmailBackend"


def _signature_png():
    import base64

    from PIL import Image, ImageDraw

    image = Image.new("RGB", (300, 90), "white")
    ImageDraw.Draw(image).line([(10, 60), (80, 20), (150, 70), (290, 15)], fill="black", width=3)
    tampon = io.BytesIO()
    image.save(tampon, "PNG")
    return "data:image/png;base64," + base64.b64encode(tampon.getvalue()).decode()


SIGNATURE = _signature_png()


def _pdf_test(*_args, **_kwargs):
    from weasyprint import HTML

    return HTML(string="<p>Contrat de location – page 1</p>").write_pdf()


def _code(message):
    return re.search(r"\b(\d{6})\b", message.body).group(1)


class Base(TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        reglage = self.settings(PRIVE_ROOT=self.dossier, MEDIA_ROOT=self.dossier)
        reglage.enable()
        self.addCleanup(reglage.disable)
        self.addCleanup(shutil.rmtree, self.dossier, True)
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        ParametresMail.objects.create(adresse="proprio@gmail.com", mot_de_passe="x", nom_expediteur="Fabien")
        proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR, representant="M. Fabien H, gérant")
        bien = Bien.objects.create(proprietaire=proprio, nom="B", adresse="3 rue X", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="Apt 1")
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2027, 1, 15), loyer_hc=Decimal("600"),
                                        charges=Decimal("50"))
        self.loc = Locataire.objects.create(civilite="Mme", prenom="Léa", nom="DUPONT", email="lea@exemple.fr", telephone="06 12 34 56 78")
        self.bail.locataires.add(self.loc)
        with (MODELES / "bail_nu.docx").open("rb") as f:
            self.modele = ModeleDocument.objects.create(nom="Mon bail nu", type="bail_nu", fichier=SimpleUploadedFile("bail_nu.docx", f.read()))
        self.preparer = f"/baux/{self.bail.pk}/signature/"

    def _envoyer(self, **extra):
        return self.client.post(self.preparer, {"modele": self.modele.pk, "signature": SIGNATURE, "nom_bailleur": "SCI ALFAB", **extra})

    def _signer(self, s, mention=""):
        """Parcours public complet d'un signataire : code par mail, code tapé, signature."""
        client = self.client_class()
        url = f"/signer/{s.jeton}/"
        self.assertEqual(client.get(url).status_code, 200)
        client.post(url, {"action": "code"})
        code = _code(mail.outbox[-1])
        client.post(url, {"action": "verifier", "code": code})
        return client.post(url, {"action": "signer", "signature": SIGNATURE, "lu": "1", "mention": mention}, HTTP_USER_AGENT="Test/1.0",
                           REMOTE_ADDR="203.0.113.7")


@override_settings(ENVOI_MAIL_BACKEND=LOCMEM, SMS_FOURNISSEUR="")
@mock.patch("patrimoine.pdf_word.docx_en_pdf", side_effect=_pdf_test)
class SignatureBailTests(Base):
    def test_lien_sur_la_fiche_du_bail(self, _pdf):
        page = self.client.get(f"/admin/patrimoine/bail/{self.bail.pk}/change/").content.decode()
        self.assertIn("Envoyer le bail pour signature", page)
        self.assertIn(self.preparer, page)

    def test_page_preparer(self, _pdf):
        page = self.client.get(self.preparer).content.decode()
        self.assertIn("Mon bail nu", page)
        self.assertIn("lea@exemple.fr", page)
        self.assertIn("aucun compte SMS n'est réglé", page)
        self.assertIn("Signer et envoyer", page)

    def test_adresse_manquante_bloque_l_envoi(self, _pdf):
        self.loc.email = ""
        self.loc.save()
        page = self.client.get(self.preparer).content.decode()
        self.assertIn("Adresse e-mail manquante", page)
        self.assertNotIn("Signer et envoyer", page)
        self._envoyer()
        self.assertFalse(DemandeSignature.objects.exists())

    def test_sans_signature_du_bailleur_rien_ne_part(self, _pdf):
        self.client.post(self.preparer, {"modele": self.modele.pk, "signature": ""})
        self.assertFalse(DemandeSignature.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_parcours_complet_locataire(self, _pdf):
        r = self._envoyer()
        self.assertRedirects(r, f"/baux/{self.bail.pk}/signature/suivi/", fetch_redirect_response=False)
        d = DemandeSignature.objects.get()
        self.assertEqual(d.document, "bail")
        bailleur, lea = d.signataires.all()
        self.assertTrue(bailleur.a_signe)
        self.assertFalse(lea.a_signe)
        invitation = mail.outbox[-1]
        self.assertEqual(invitation.to, ["lea@exemple.fr"])
        self.assertIn(f"/signer/{lea.jeton}/", invitation.body)
        # sans code, pas de signature possible
        self.client_class().post(f"/signer/{lea.jeton}/", {"action": "signer", "signature": SIGNATURE, "lu": "1"})
        lea.refresh_from_db()
        self.assertFalse(lea.a_signe)
        self._signer(lea)
        lea.refresh_from_db()
        d.refresh_from_db()
        self.assertTrue(lea.a_signe)
        self.assertEqual(lea.code_canal, "mail")
        self.assertEqual(lea.adresse_ip, "203.0.113.7")
        self.assertEqual(d.statut, "signe")
        self.assertTrue(logique.integre(d))
        # PDF signé = document d'origine + page de signatures et de preuve
        with d.pdf_signe.open("rb") as f:
            lecteur = PdfReader(io.BytesIO(f.read()))
        texte = " ".join(p.extract_text() for p in lecteur.pages)
        self.assertGreater(len(lecteur.pages), 1)
        self.assertIn("Contrat de location", texte)
        self.assertIn("SIGNATURES ÉLECTRONIQUES", texte)
        self.assertIn(d.empreinte[:20], texte.replace("\n", ""))
        self.assertIn("Fichier de preuve", texte)
        # bail noté signé, premier loyer créé au prorata
        self.bail.refresh_from_db()
        self.assertEqual(self.bail.signe_le, timezone.localdate())
        self.assertTrue(Echeance.objects.filter(bail=self.bail, nature=Echeance.Nature.LOYER).exists())
        # exemplaires envoyés, rangés sur la fiche du locataire
        exemplaire = next(m for m in mail.outbox if m.to == ["lea@exemple.fr"] and m.subject.startswith("Documents signés"))
        self.assertTrue(exemplaire.attachments[0][0].endswith("-signe.pdf"))
        self.assertTrue(any(m.to == ["proprio@gmail.com"] for m in mail.outbox))
        self.assertTrue(DocumentLocataire.objects.filter(locataire=self.loc, type="bail").exists())
        d.refresh_from_db()
        self.assertIsNotNone(d.envoye_le)
        # page publique : c'est signé, document téléchargeable
        page = self.client_class().get(f"/signer/{lea.jeton}/").content.decode()
        self.assertIn("c'est signé", page)
        self.assertEqual(self.client_class().get(f"/signer/{lea.jeton}/document.pdf").status_code, 200)

    def test_code_faux_puis_trop_d_essais(self, _pdf):
        self._envoyer()
        lea = Signataire.objects.get(role="locataire")
        client = self.client_class()
        url = f"/signer/{lea.jeton}/"
        client.post(url, {"action": "code"})
        bon = _code(mail.outbox[-1])
        faux = "000000" if bon != "000000" else "111111"
        for _ in range(logique.ESSAIS_CODE):
            client.post(url, {"action": "verifier", "code": faux})
        client.post(url, {"action": "verifier", "code": bon})
        lea.refresh_from_db()
        self.assertIsNone(lea.code_valide_le)

    def test_code_expire(self, _pdf):
        self._envoyer()
        lea = Signataire.objects.get(role="locataire")
        client = self.client_class()
        url = f"/signer/{lea.jeton}/"
        client.post(url, {"action": "code"})
        code = _code(mail.outbox[-1])
        Signataire.objects.filter(pk=lea.pk).update(code_envoye_le=timezone.now() - timedelta(minutes=20))
        client.post(url, {"action": "verifier", "code": code})
        lea.refresh_from_db()
        self.assertIsNone(lea.code_valide_le)

    def test_code_pas_renvoye_avant_une_minute(self, _pdf):
        self._envoyer()
        lea = Signataire.objects.get(role="locataire")
        client = self.client_class()
        client.post(f"/signer/{lea.jeton}/", {"action": "code"})
        n = len(mail.outbox)
        client.post(f"/signer/{lea.jeton}/", {"action": "code"})
        self.assertEqual(len(mail.outbox), n)

    def test_code_stocke_sans_le_code_en_clair(self, _pdf):
        self._envoyer()
        lea = Signataire.objects.get(role="locataire")
        self.client_class().post(f"/signer/{lea.jeton}/", {"action": "code"})
        lea.refresh_from_db()
        self.assertNotIn(_code(mail.outbox[-1]), lea.code_empreinte)
        self.assertEqual(len(lea.code_empreinte), 64)

    def test_lien_inconnu_ou_du_bailleur(self, _pdf):
        self._envoyer()
        bailleur = Signataire.objects.get(role="bailleur")
        self.assertEqual(self.client_class().get("/signer/inconnu/").status_code, 404)
        self.assertEqual(self.client_class().get(f"/signer/{bailleur.jeton}/").status_code, 404)

    def test_annuler(self, _pdf):
        self._envoyer()
        d = DemandeSignature.objects.get()
        lea = Signataire.objects.get(role="locataire")
        self.client.post(f"/baux/{self.bail.pk}/signature/action/", {"action": "annuler", "groupe": d.groupe})
        d.refresh_from_db()
        self.assertEqual(d.statut, "annule")
        page = self.client_class().get(f"/signer/{lea.jeton}/").content.decode()
        self.assertIn("Signature annulée", page)
        self.assertEqual(self.client_class().get(f"/signer/{lea.jeton}/document.pdf").status_code, 404)
        # une nouvelle signature peut repartir
        self.assertEqual(self.client.get(self.preparer).status_code, 200)

    def test_deux_envois_en_meme_temps_refuse(self, _pdf):
        self._envoyer()
        self.assertRedirects(self.client.get(self.preparer), f"/baux/{self.bail.pk}/signature/suivi/", fetch_redirect_response=False)

    def test_suivi_et_renvoyer_invitation(self, _pdf):
        self._envoyer()
        lea = Signataire.objects.get(role="locataire")
        page = self.client.get(f"/baux/{self.bail.pk}/signature/suivi/").content.decode()
        self.assertIn("en attente", page)
        self.assertIn("Renvoyer l'invitation", page)
        n = len(mail.outbox)
        self.client.post(f"/baux/{self.bail.pk}/signature/action/", {"action": "renvoyer", "signataire": lea.pk})
        self.assertEqual(len(mail.outbox), n + 1)
        fiche = self.client.get(f"/admin/patrimoine/bail/{self.bail.pk}/change/").content.decode()
        self.assertIn("en cours, 1 signature sur 2", fiche)

    def test_document_modifie_apres_envoi_bloque(self, _pdf):
        self._envoyer()
        d = DemandeSignature.objects.get()
        DemandeSignature.objects.filter(pk=d.pk).update(empreinte="0" * 64)
        lea = Signataire.objects.get(role="locataire")
        self._signer(lea)
        d.refresh_from_db()
        self.assertFalse(d.pdf_signe)


@override_settings(ENVOI_MAIL_BACKEND=LOCMEM, SMS_FOURNISSEUR="")
@mock.patch("patrimoine.pdf_word.docx_en_pdf", side_effect=_pdf_test)
class SignatureGarantTests(Base):
    def setUp(self):
        super().setUp()
        self.garant = Garant.objects.create(bail=self.bail, locataire=self.loc, civilite="M.", prenom="Paul", nom="DUPONT",
                                            email="paul@exemple.fr", montant_max=Decimal("7800"), duree_mois=36)

    def test_acte_de_caution_signe_a_part_avec_mention(self, _pdf):
        self._envoyer(caution="1")
        bail_d = DemandeSignature.objects.get(document="bail")
        caution_d = DemandeSignature.objects.get(document="caution")
        self.assertEqual(bail_d.groupe, caution_d.groupe)
        paul = caution_d.signataires.get(role="garant")
        self.assertFalse(bail_d.signataires.filter(role="garant").exists())
        page = self.client_class().get(f"/signer/{paul.jeton}/").content.decode()
        self.assertIn("Lire le bail que vous garantissez", page)
        mention = logique.mention_caution(self.garant)
        self.assertIn("sept-mille-huit-cents euros (7 800 €)", mention)
        self.assertIn("pour une durée de 36 mois", mention)
        # mauvaise mention : refusée
        self._signer(paul, mention="Bon pour caution")
        paul.refresh_from_db()
        self.assertFalse(paul.a_signe)
        # le garant ne reçoit son code qu'une fois par minute : on remet l'horloge du code en arrière
        Signataire.objects.filter(pk=paul.pk).update(code_envoye_le=timezone.now() - timedelta(minutes=2))
        self._signer(paul, mention=mention.replace("Je m'engage", "je m engage"))
        paul.refresh_from_db()
        self.assertTrue(paul.a_signe)
        caution_d.refresh_from_db()
        self.assertEqual(caution_d.statut, "signe")
        # les exemplaires attendent la signature du bail
        self.assertFalse(any(m.subject.startswith("Documents signés") for m in mail.outbox))
        self._signer(bail_d.signataires.get(role="locataire"))
        envoi_paul = next(m for m in mail.outbox if m.to == ["paul@exemple.fr"] and m.subject.startswith("Documents signés"))
        noms = [a[0] for a in envoi_paul.attachments]
        self.assertEqual(len(noms), 2)  # acte de caution + bail signé (art. 22-1 de la loi de 1989)
        with caution_d.pdf_signe.open("rb") as f:
            texte = " ".join(p.extract_text() for p in PdfReader(io.BytesIO(f.read())).pages)
        self.assertIn("Mention recopiée par la caution", texte)

    def test_sans_cocher_la_caution(self, _pdf):
        self._envoyer()
        self.assertEqual(list(DemandeSignature.objects.values_list("document", flat=True)), ["bail"])

    def test_garant_meme_adresse_que_le_locataire(self, _pdf):
        self.garant.email = "lea@exemple.fr"
        self.garant.save()
        self._envoyer(caution="1")
        self.assertFalse(DemandeSignature.objects.exists())


@override_settings(ENVOI_MAIL_BACKEND=LOCMEM, SMS_FOURNISSEUR="brevo", SMS_BREVO_CLE="cle", SMS_EXPEDITEUR="Kozilou")
@mock.patch("patrimoine.pdf_word.docx_en_pdf", side_effect=_pdf_test)
class SignatureSmsTests(Base):
    def test_code_par_sms_puis_par_mail_si_demande(self, _pdf):
        self._envoyer()
        lea = Signataire.objects.get(role="locataire")
        url = f"/signer/{lea.jeton}/"
        client = self.client_class()
        self.assertIn("par SMS au +33612 •• •• 78", client.get(url).content.decode())
        with mock.patch("requests.post") as poste:
            poste.return_value.status_code = 201
            n = len(mail.outbox)
            client.post(url, {"action": "code"})
        self.assertEqual(len(mail.outbox), n)  # pas de mail : le code est parti par SMS
        appel = poste.call_args
        self.assertEqual(appel.args[0], "https://api.brevo.com/v3/transactionalSMS/send")
        self.assertEqual(appel.kwargs["json"]["recipient"], "33612345678")
        self.assertEqual(appel.kwargs["headers"]["api-key"], "cle")
        code = re.search(r"\d{6}", appel.kwargs["json"]["content"]).group(0)
        client.post(url, {"action": "verifier", "code": code})
        lea.refresh_from_db()
        self.assertEqual(lea.code_canal, "sms")
        self.assertIsNotNone(lea.code_valide_le)

    def test_sms_refuse_le_mail_prend_le_relais(self, _pdf):
        self._envoyer()
        lea = Signataire.objects.get(role="locataire")
        with mock.patch("requests.post") as poste:
            poste.return_value.status_code = 402
            self.client_class().post(f"/signer/{lea.jeton}/", {"action": "code"})
        lea.refresh_from_db()
        self.assertEqual(lea.code_canal, "mail")
        self.assertTrue(re.search(r"\d{6}", mail.outbox[-1].subject))


class NumerosSmsTests(TestCase):
    def test_numeros(self):
        self.assertEqual(sms.numero_international("06 12 34 56 78"), "+33612345678")
        self.assertEqual(sms.numero_international("0033 7 12 34 56 78"), "+33712345678")
        self.assertEqual(sms.numero_international("04 78 00 00 00"), "")  # fixe
        self.assertEqual(sms.numero_international(""), "")
        self.assertEqual(sms.numero_international("+32 470 12 34 56"), "+32470123456")

    @override_settings(SMS_FOURNISSEUR="ovh", SMS_OVH_CLE_APPLI="a", SMS_OVH_SECRET_APPLI="s", SMS_OVH_CLE_CLIENT="c", SMS_OVH_COMPTE="sms-x-1",
                       SMS_EXPEDITEUR="")
    def test_ovh_requete_signee(self):
        with mock.patch("requests.get") as heure, mock.patch("requests.post") as poste:
            heure.return_value.text = "1798400000"
            poste.return_value.status_code = 200
            self.assertTrue(sms.envoyer("0612345678", "code 123456"))
        entetes = poste.call_args.kwargs["headers"]
        self.assertEqual(entetes["X-Ovh-Timestamp"], "1798400000")
        self.assertTrue(entetes["X-Ovh-Signature"].startswith("$1$"))
        self.assertIn('"senderForResponse": true', poste.call_args.kwargs["data"])

    @override_settings(SMS_FOURNISSEUR="")
    def test_sans_reglage_pas_de_sms(self):
        self.assertFalse(sms.actif())
        self.assertFalse(sms.envoyer("0612345678", "x"))


@override_settings(ENVOI_MAIL_BACKEND=LOCMEM, SMS_FOURNISSEUR="", ALLOWED_HOSTS=["kozilou.fr", "testserver"])
@mock.patch("patrimoine.pdf_word.docx_en_pdf", side_effect=_pdf_test)
class RelancesSignatureTests(Base):
    def setUp(self):
        super().setUp()
        self._envoyer()
        self.lea = Signataire.objects.get(role="locataire")
        self.d = DemandeSignature.objects.get()
        self.jour = timezone.localdate(self.lea.invite_le)

    def _relances_du_jour(self, jours):
        return logique.relancer(self.jour + timedelta(days=jours))

    def _rappels(self):
        return [m for m in mail.outbox if m.subject.startswith("Rappel – ")]

    def test_calendrier_2_jours_puis_tous_les_3_jours_3_au_plus(self, _pdf):
        self.assertEqual(self._relances_du_jour(1), (0, 0))
        self.assertEqual(self._relances_du_jour(2), (1, 0))
        rappel = self._rappels()[-1]
        self.assertEqual(rappel.to, ["lea@exemple.fr"])
        self.assertIn("Petit rappel", rappel.body)
        self.assertIn(f"https://kozilou.fr/signer/{self.lea.jeton}/", rappel.body)
        # le jour de la relance compte comme point de départ du délai suivant
        self.lea.refresh_from_db()
        depart = timezone.localdate(self.lea.relance_le)
        self.assertEqual(logique.relancer(depart + timedelta(days=2)), (0, 0))
        self.assertEqual(logique.relancer(depart + timedelta(days=3)), (1, 0))
        self.lea.refresh_from_db()
        depart = timezone.localdate(self.lea.relance_le)
        self.assertEqual(logique.relancer(depart + timedelta(days=3)), (1, 0))
        self.lea.refresh_from_db()
        self.assertEqual(self.lea.relances, 3)
        # plus de relance après la 3e ; le bailleur est prévenu une fois, un intervalle plus tard
        depart = timezone.localdate(self.lea.relance_le)
        self.assertEqual(logique.relancer(depart + timedelta(days=2)), (0, 0))
        self.assertEqual(logique.relancer(depart + timedelta(days=3)), (0, 1))
        alerte = mail.outbox[-1]
        self.assertEqual(alerte.to, ["proprio@gmail.com"])
        self.assertIn("malgré 3 relances", alerte.body)
        self.assertIn(f"/baux/{self.bail.pk}/signature/suivi/", alerte.body)
        self.assertEqual(logique.relancer(depart + timedelta(days=30)), (0, 0))
        self.assertEqual(len(self._rappels()), 3)

    def test_qui_a_signe_n_est_pas_relance(self, _pdf):
        self._signer(self.lea)
        self.assertEqual(self._relances_du_jour(5), (0, 0))

    def test_relances_coupees_pour_ce_bail(self, _pdf):
        page = self.client.get(f"/baux/{self.bail.pk}/signature/suivi/").content.decode()
        self.assertIn("Relance automatique après 2 jours, puis tous les 3 jours, 3 au plus", page)
        self.client.post(f"/baux/{self.bail.pk}/signature/action/", {"action": "relances_couper", "groupe": self.d.groupe})
        self.assertEqual(self._relances_du_jour(5), (0, 0))
        self.assertIn("Reprendre les relances", self.client.get(f"/baux/{self.bail.pk}/signature/suivi/").content.decode())
        self.client.post(f"/baux/{self.bail.pk}/signature/action/", {"action": "relances_reprendre", "groupe": self.d.groupe})
        self.assertEqual(self._relances_du_jour(5), (1, 0))

    def test_reglage_dans_parametres(self, _pdf):
        page = self.client.get("/reglages/signature/").content.decode()
        self.assertIn("Relances automatiques", page)
        self.client.post("/reglages/signature/", {"premiere_relance_jours": 1, "intervalle_jours": 2, "relances_max": 1})
        reglage = ReglageSignature.actuel()
        self.assertFalse(reglage.relances_actives)
        self.assertEqual(self._relances_du_jour(5), (0, 0))
        self.client.post("/reglages/signature/", {"relances_actives": "on", "premiere_relance_jours": 1, "intervalle_jours": 2, "relances_max": 1})
        self.assertEqual(self._relances_du_jour(1), (1, 0))
        self.assertIn("Signature électronique", self.client.get("/admin/").content.decode())

    def test_annulee_pas_de_relance(self, _pdf):
        self.client.post(f"/baux/{self.bail.pk}/signature/action/", {"action": "annuler", "groupe": self.d.groupe})
        self.assertEqual(self._relances_du_jour(5), (0, 0))

    def test_commande_de_la_tache_du_jour(self, _pdf):
        from io import StringIO

        from django.core.management import call_command

        from .tache_quotidienne import ETAPES

        self.assertIn("relancer_signatures", [c for c, _ in ETAPES])
        sortie = StringIO()
        call_command("relancer_signatures", stdout=sortie)
        self.assertIn("Aucune relance", sortie.getvalue())
