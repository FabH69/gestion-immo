"""Documents remis au locataire : nom du bailleur sans mention du régime fiscal, champs vides laissés vides
(plus de « à compléter »). Toutes les données ci-dessous sont fictives."""
import io
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse

from . import champs
from .documents import duree_texte
from .models import Bail, Bien, Garant, Locataire, Lot, ModeleDocument, Proprietaire
from .models.biens import nom_sans_regime
from .views.communs import _contexte_bail
from .word import texte_docx

MODELES = Path(__file__).resolve().parent / "modeles"


class NomSansRegimeTests(TestCase):
    def test_mentions_retirees(self):
        for nom, attendu in [
            ("SCI ALFAB (SCI à l'IR)", "SCI ALFAB"),
            ("SCI ALFAB (SCI à l’IS)", "SCI ALFAB"),
            ("SCI ALFAB - IR", "SCI ALFAB"),
            ("SCI ALFAB – à l'IR", "SCI ALFAB"),
            ("SCI ALFAB IS", "SCI ALFAB"),
            ("Fabien Test LMNP", "Fabien Test"),
            ("Fabien Test (LMNP)", "Fabien Test"),
            ("Fabien Test (nom propre)", "Fabien Test"),
            ("SARL H-INVEST (SARL de famille)", "SARL H-INVEST"),
            ("SARL H-INVEST (SARL de famille, IR)", "SARL H-INVEST"),
            ("SCI ALFAB", "SCI ALFAB"),
            ("SCI IRIS", "SCI IRIS"),
            ("SCI LES ISLES", "SCI LES ISLES"),
            ("H-INVEST", "H-INVEST"),
        ]:
            with self.subTest(nom=nom):
                self.assertEqual(nom_sans_regime(nom), attendu)

    def test_nom_vide_ou_seulement_regime_garde_le_nom(self):
        self.assertEqual(nom_sans_regime(""), "")
        self.assertEqual(nom_sans_regime("LMNP"), "LMNP")


class DocumentsBailTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.proprio = Proprietaire.objects.create(nom="SCI ALFAB (SCI à l'IR)", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=self.proprio, nom="Rue des Tilleuls", adresse="2 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="Apt 2e")
        self.loc = loc = Locataire.objects.create(nom="MARTIN", prenom="Léa")
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2026, 1, 1), loyer_hc=Decimal("600"))
        self.bail.locataires.add(loc)

    def test_champ_word_proprietaire(self):
        self.assertEqual(champs.valeurs(self.bail)["Propriétaire"], "SCI ALFAB")

    def test_bail_pdf_sans_regime_ni_a_completer(self):
        contexte = _contexte_bail(self.bail)
        contexte.update(duree_texte=duree_texte(self.bail), nb_exemplaires=2, annexes=[])
        html = render_to_string("patrimoine/bail.html", contexte)
        self.assertIn("<strong>SCI ALFAB</strong>", html)
        self.assertNotIn("à l'IR", html)
        self.assertNotIn("à l&#x27;IR", html)
        self.assertNotIn("à compléter", html)
        self.assertNotIn("None", html)

    def test_acte_de_caution_sans_a_completer(self):
        g = Garant.objects.create(bail=self.bail, locataire=self.loc, nom="DURAND", prenom="Paul")
        contexte = _contexte_bail(self.bail)
        contexte.update(g=g, montant=g.montant_garanti(), duree_texte=duree_texte(self.bail))
        html = render_to_string("patrimoine/acte_cautionnement.html", contexte)
        self.assertNotIn("à compléter", html)
        self.assertNotIn("(SCI à", html)

    def test_bail_word_genere(self):
        with (MODELES / "bail_nu.docx").open("rb") as f:
            modele = ModeleDocument.objects.create(nom="Mon bail nu", type="bail_nu", fichier=SimpleUploadedFile("bail_nu.docx", f.read()))
        r = self.client.get(reverse("remplir_modele", args=[modele.pk, self.bail.pk]))
        texte = texte_docx(io.BytesIO(r.content))
        self.assertIn("SCI ALFAB", texte)
        self.assertNotIn("à l'IR", texte)


class IrlDansLeBailTests(DocumentsBailTests):
    def rendu(self):
        from .champs import _trimestre_texte
        contexte = _contexte_bail(self.bail)
        contexte.update(duree_texte=duree_texte(self.bail), nb_exemplaires=2, annexes=[], irl_periode=_trimestre_texte(self.bail))
        return render_to_string("patrimoine/bail.html", contexte)

    def test_trimestre_et_valeur_affiches(self):
        self.bail.indice_reference = "IRL"
        self.bail.irl_trimestre, self.bail.irl_valeur, self.bail.irl_date_parution = "T3", Decimal("146.12"), date(2026, 10, 16)
        self.bail.save()
        self.assertIn("Indice de référence : IRL du 3e trimestre 2026, valeur 146,12, publié le 16/10/2026.", self.rendu())
        self.assertEqual(champs.valeurs(self.bail)["IRL_Ref_Période"], "3e trimestre 2026")

    def test_t4_publie_en_janvier(self):
        self.bail.irl_trimestre, self.bail.irl_valeur, self.bail.irl_date_parution = "T4", Decimal("145.47"), date(2026, 1, 15)
        self.bail.save()
        self.assertEqual(champs.valeurs(self.bail)["IRL_Ref_Période"], "4e trimestre 2025")

    def test_ancien_texte_garde_sans_trimestre_ni_valeur(self):
        self.bail.indice_reference = "IRL T2 2025 : 145,17"
        self.bail.save()
        self.assertIn("Indice de référence : IRL du 2e trimestre 2025.", self.rendu())


class BoutonBailWordTests(TestCase):
    """Fiche du bail : le bouton « Bail (Word) » sort le modèle Word ; le PDF de l'appli n'est qu'un résumé, rangé dans « ⋯ »."""

    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Rue des Tilleuls", adresse="2 rue", code_postal="69000", ville="Lyon")
        lot = Lot.objects.create(bien=bien, designation="Apt 2e")
        self.bail = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2026, 1, 1), loyer_hc=Decimal("600"))

    def page(self):
        return self.client.get(reverse("admin:patrimoine_bail_change", args=[self.bail.pk])).content.decode()

    def test_avec_modele_word(self):
        ModeleDocument.objects.filter(type__in=["bail_nu", "bail_meuble"]).delete()
        with (MODELES / "bail_nu.docx").open("rb") as f:
            m = ModeleDocument.objects.create(nom="Mon bail nu", type="bail_nu", fichier=SimpleUploadedFile("bail_nu.docx", f.read()))
        page = self.page()
        self.assertIn("Bail en Word", page)
        self.assertIn(reverse("remplir_modele", args=[m.pk, self.bail.pk]) + "?format=pdf", page)
        self.assertIn(reverse("remplir_modele", args=[m.pk, self.bail.pk]), page)
        self.assertIn("Résumé du bail (PDF de l&#x27;appli)", page.replace("'", "&#x27;"))

    def test_sans_modele_word(self):
        ModeleDocument.objects.filter(type__in=["bail_nu", "bail_meuble"]).delete()
        page = self.page()
        self.assertNotIn("Bail en Word", page)
        self.assertIn("Bail PDF", page)



class ExemplairesEtRepresentantTests(TestCase):
    """Bail : un original par partie (bailleur, locataires, garants) ; « Représenté par » jamais vide pour une société."""

    def setUp(self):
        self.proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=self.proprio, nom="Rue des Tilleuls", adresse="2 rue", code_postal="69000", ville="Lyon")
        lot = Lot.objects.create(bien=bien, designation="Apt 2e")
        self.loc = Locataire.objects.create(nom="MARTIN", prenom="Léa")
        self.bail = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2026, 1, 1), loyer_hc=Decimal("600"))
        self.bail.locataires.add(self.loc)

    def test_exemplaires_sans_garant(self):
        self.assertEqual(champs.valeurs(self.bail)["Nb_exemplaire_bail"], 2)

    def test_exemplaires_avec_garants(self):
        Garant.objects.create(bail=self.bail, locataire=self.loc, nom="DURAND", prenom="Paul")
        Garant.objects.create(bail=self.bail, locataire=self.loc, nom="DURAND", prenom="Anne")
        self.bail.locataires.add(Locataire.objects.create(nom="MARTIN", prenom="Hugo"))
        self.assertEqual(champs.valeurs(self.bail)["Nb_exemplaire_bail"], 5)
        contexte = _contexte_bail(self.bail)
        contexte.update(duree_texte=duree_texte(self.bail), nb_exemplaires=champs.nombre_exemplaires(contexte["locataires"], contexte["garants"]), annexes=[])
        self.assertIn("Fait en 5 exemplaires", render_to_string("patrimoine/bail.html", contexte))

    def test_exemplaires_pour_un_acte_de_caution_restent_ceux_du_bail(self):
        g1 = Garant.objects.create(bail=self.bail, locataire=self.loc, nom="DURAND", prenom="Paul")
        Garant.objects.create(bail=self.bail, locataire=self.loc, nom="DURAND", prenom="Anne")
        self.assertEqual(champs.valeurs(self.bail, garants=[g1])["Nb_exemplaire_bail"], 4)

    def test_representant_rempli(self):
        self.proprio.representant = "M. Fabien TEST, gérant"
        self.proprio.save()
        self.assertEqual(champs.valeurs(self.bail)["Représentant"], "M. Fabien TEST, gérant")

    def test_representant_vide_pris_des_reglages_mail(self):
        from .models import ParametresMail
        ParametresMail.objects.update_or_create(pk=1, defaults={"nom_expediteur": "Fabien TEST"})
        self.assertEqual(champs.valeurs(self.bail)["Représentant"], "Fabien TEST")
        self.proprio.representant = "gérant"
        self.proprio.save()
        self.assertEqual(champs.valeurs(self.bail)["Représentant"], "Fabien TEST, gérant")

    def test_nom_propre_pas_de_representant_ajoute(self):
        from .models import ParametresMail
        ParametresMail.objects.update_or_create(pk=1, defaults={"nom_expediteur": "Fabien TEST"})
        self.proprio.type = Proprietaire.Type.NOM_PROPRE
        self.proprio.save()
        self.assertEqual(champs.valeurs(self.bail)["Représentant"], "")


class ActeCautionWordTests(TestCase):
    """Acte de cautionnement depuis le modèle Word : montant maximum, singulier avec un garant, Word ou PDF."""

    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Rue des Tilleuls", adresse="2 rue", code_postal="69000", ville="Lyon")
        lot = Lot.objects.create(bien=bien, designation="Apt 2e")
        self.loc = Locataire.objects.create(nom="MARTIN", prenom="Léa")
        self.bail = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2026, 1, 1), loyer_hc=Decimal("600"),
                                        charges=Decimal("50"))
        self.bail.locataires.add(self.loc)
        self.g1 = Garant.objects.create(bail=self.bail, locataire=self.loc, civilite="M.", nom="DURAND", prenom="Paul")
        ModeleDocument.objects.filter(type="caution").delete()
        with (MODELES / "acte_cautionnement.docx").open("rb") as f:
            ModeleDocument.objects.create(nom="Acte de caution", type="caution", fichier=SimpleUploadedFile("acte.docx", f.read()))

    def acte(self, suffixe=""):
        r = self.client.get(reverse("acte_cautionnement", args=[self.g1.pk]) + suffixe)
        self.assertEqual(r.status_code, 200)
        return r

    def test_montant_par_defaut_loyer_cc_sur_duree_du_bail(self):
        self.assertEqual(self.g1.montant_garanti(), Decimal("23400"))  # 650 € × 36 mois (bail nu)
        texte = texte_docx(io.BytesIO(self.acte().content))
        self.assertIn("dans la limite de 23 400 euros (vingt-trois-mille-quatre-cents euros)", texte.replace(" ", " ").replace("\xa0", " "))

    def test_montant_saisi(self):
        self.g1.montant_max = Decimal("15000")
        self.g1.save()
        self.assertIn("15 000", texte_docx(io.BytesIO(self.acte().content)).replace(" ", " ").replace("\xa0", " "))

    def test_un_garant_au_singulier(self):
        texte = texte_docx(io.BytesIO(self.acte().content))
        for attendu in ("LA CAUTION", "Je soussigné, ", "déclare me porter", "je renonce", "J’ai pris connaissance",
                        "Je m’engage à rembourser sur mes revenus", "Je confirme avoir", "de mon engagement", "Je reconnais avoir"):
            self.assertIn(attendu, texte)
        for absent in ("Nous ", "nous renonçons", "LA OU LES"):
            self.assertNotIn(absent, texte)

    def test_garante_au_feminin(self):
        self.g1.civilite = "Mme"
        self.g1.save()
        self.assertIn("Je soussignée", texte_docx(io.BytesIO(self.acte().content)))

    def test_deux_garants_au_pluriel(self):
        Garant.objects.create(bail=self.bail, locataire=self.loc, nom="DURAND", prenom="Anne")
        texte = texte_docx(io.BytesIO(self.acte().content))
        self.assertIn("Nous soussignés", texte)
        self.assertIn("LA OU LES CAUTION(S)", texte)

    def test_pdf_du_modele_word(self):
        from unittest import mock

        r = self.acte("?format=pdf")
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
        # serveur sans LibreOffice : repli par HTML
        with mock.patch("patrimoine.pdf_word._soffice", return_value=None):
            r = self.acte("?format=pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
        from pypdf import PdfReader
        texte = "".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
        self.assertIn("ACTE DE CAUTIONNEMENT", texte)
        self.assertIn("Je soussigné", texte)

    def test_sans_modele_word_resume_pdf(self):
        ModeleDocument.objects.filter(type="caution").delete()
        r = self.acte()
        self.assertEqual(r["Content-Type"], "application/pdf")


class RepresentantPremierAssocieTests(TestCase):
    """« Représenté par » vide sur la fiche d'une société : 1er associé de la fiche."""

    def setUp(self):
        from .models import Associe, ParametresMail
        self.proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        ParametresMail.objects.update_or_create(pk=1, defaults={"nom_expediteur": "Nom des mails"})
        Associe.objects.create(proprietaire=self.proprio, nom="TEST Fabien", parts=Decimal("50"))
        Associe.objects.create(proprietaire=self.proprio, nom="ZOLA Anne", parts=Decimal("50"))

    def test_premier_associe(self):
        self.assertEqual(self.proprio.representant_bailleur, "TEST Fabien")

    def test_fonction_seule(self):
        self.proprio.representant = "gérant"
        self.assertEqual(self.proprio.representant_bailleur, "TEST Fabien, gérant")

    def test_nom_saisi_garde(self):
        self.proprio.representant = "M. Paul X, gérant"
        self.assertEqual(self.proprio.representant_bailleur, "M. Paul X, gérant")

    def test_sans_associe_nom_des_mails(self):
        self.proprio.associes.all().delete()
        self.assertEqual(self.proprio.representant_bailleur, "Nom des mails")
