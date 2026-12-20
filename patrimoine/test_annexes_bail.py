"""Bail Word : tableau des annexes selon les cases cochées, colonne « LA CAUTION » seulement avec un garant,
bibliothèque Paramètres › Documents annexes. Toutes les données ci-dessous sont fictives."""
import io
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from .models import Bail, Bien, DocumentAnnexe, Garant, Locataire, Lot, ModeleDocument, Proprietaire
from .word import texte_docx

MODELES = Path(__file__).resolve().parent / "modeles"


def texte(contenu):
    return texte_docx(io.BytesIO(contenu))


def xml(contenu):
    with zipfile.ZipFile(io.BytesIO(contenu)) as z:
        return z.read("word/document.xml").decode()


class Base(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        proprio = Proprietaire.objects.create(nom="Fabien Test", type=Proprietaire.Type.NOM_PROPRE)
        bien = Bien.objects.create(proprietaire=proprio, nom="Rue des Tilleuls", adresse="2 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="Apt 2e")
        self.loc = Locataire.objects.create(nom="MARTIN", prenom="Léa")
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2026, 1, 1), loyer_hc=Decimal("600"))
        self.bail.locataires.add(self.loc)
        with (MODELES / "bail_nu.docx").open("rb") as f:
            self.modele = ModeleDocument.objects.create(nom="Mon bail nu", type="bail_nu",
                                                        fichier=SimpleUploadedFile("bail_nu.docx", f.read()))
        self.annexe = {a.nom: a for a in DocumentAnnexe.objects.all()}

    def generer(self):
        r = self.client.get(reverse("remplir_modele", args=[self.modele.pk, self.bail.pk]))
        self.assertEqual(r.status_code, 200)
        return r.content

    def annexes_du_tableau(self, contenu):
        t = texte(contenu)
        bloc = t[t.index("ANNEXES"):t.index("Nombre de clés remises")]
        return [l for l in bloc.splitlines()[1:] if l]


class BibliothequeTests(Base):
    def test_annexes_creees_par_la_migration(self):
        self.assertEqual(list(self.annexe), ["État des lieux", "Inventaire du mobilier", "Diagnostics", "Notice d’information",
                                             "Réparations locatives", "Charges récupérables"])
        self.assertEqual(self.annexe["Réparations locatives"].fichier_fourni, "decret-87-712-reparations-locatives.pdf")
        r = self.client.get(reverse("annexe_bail", args=[self.annexe["Charges récupérables"].pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertEqual(self.client.get(reverse("annexe_bail", args=[self.annexe["Diagnostics"].pk])).status_code, 404)

    def test_notice_information_livree_avec_l_appli(self):
        notice = self.annexe["Notice d’information"]
        self.assertEqual(notice.fichier_fourni, "notice-information-bail.pdf")
        self.assertIn("18 octobre 2026", notice.description)
        r = self.client.get(reverse("annexe_bail", args=[notice.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(b"".join(r.streaming_content if r.streaming else [r.content]).startswith(b"%PDF"))

    def test_menu_parametres_et_liste(self):
        r = self.client.get(reverse("admin:patrimoine_documentannexe_changelist"))
        self.assertContains(r, "Charges récupérables")
        self.assertContains(self.client.get(reverse("parametres")), "Documents annexes")  # carte Mes documents

    def test_nouveau_bail_coche_les_annexes_par_defaut(self):
        r = self.client.get(reverse("admin:patrimoine_bail_add"))
        self.assertContains(r, "Pièces annexées")
        coches = r.context["adminform"].form.initial["annexes"]
        self.assertEqual(set(coches), {a.pk for a in self.annexe.values()})
        self.annexe["Notice d’information"].coche_par_defaut = False
        self.annexe["Notice d’information"].save()
        r = self.client.get(reverse("admin:patrimoine_bail_add"))
        self.assertNotIn(self.annexe["Notice d’information"].pk, r.context["adminform"].form.initial["annexes"])


class TableauAnnexesTests(Base):
    def test_seules_les_lignes_cochees_restent(self):
        self.bail.annexes.set([self.annexe["État des lieux"], self.annexe["Notice d’information"]])
        self.assertEqual(self.annexes_du_tableau(self.generer()), [
            "État des lieux", "Établi contradictoirement lors de la remise des clefs au LOCATAIRE",
            "Notice d’information", "Droits et obligations des locataires et des bailleurs"])

    def test_annexe_absente_du_modele_ajoutee(self):
        self.bail.annexes.set([self.annexe["Diagnostics"], self.annexe["Réparations locatives"], self.annexe["Charges récupérables"]])
        lignes = self.annexes_du_tableau(self.generer())
        self.assertEqual(lignes[0], "Diagnostics")
        self.assertIn("Réparations locatives", lignes)
        self.assertIn("Décret n° 87-712 du 26 août 1987 (liste des réparations locatives)", lignes)
        self.assertIn("Charges récupérables", lignes)
        self.assertNotIn("État des lieux", lignes)

    def test_inventaire_seulement_en_meuble(self):
        self.bail.annexes.set([self.annexe["Inventaire du mobilier"]])
        self.assertNotIn("Inventaire du mobilier", self.annexes_du_tableau(self.generer()))

    def test_lignes_zebrees_refaites(self):
        self.bail.annexes.set([self.annexe["État des lieux"], self.annexe["Notice d’information"]])
        x = xml(self.generer())
        bloc = x[x.index(">ANNEXES<"):x.index("Nombre de clés remises")]
        fonds = [f for f in __import__("re").findall(r'w:fill="(F7FAFA|FFFFFF)"', bloc)]
        self.assertEqual(fonds, ["F7FAFA", "F7FAFA", "FFFFFF", "FFFFFF", "F7FAFA"])  # 2 cellules par ligne, une ligne sur deux


class CautionTests(Base):
    def test_sans_garant_pas_de_ligne_ni_de_colonne_caution(self):
        t = texte(self.generer())
        self.assertNotIn("Acte de caution solidaire", t)
        self.assertNotIn("LA CAUTION", t)
        self.assertIn("LE BAILLEUR", t)
        self.assertIn("LE PRENEUR", t)
        x = xml(self.generer())
        signatures = x[x.rindex("<w:tbl>", 0, x.index(">LE PRENEUR<")):]
        self.assertIn('<w:gridCol w:w="4819"/><w:gridCol w:w="4819"/></w:tblGrid>', signatures)

    def test_avec_garant_ligne_et_colonne_gardees(self):
        Garant.objects.create(bail=self.bail, locataire=self.loc, civilite="M.", nom="DURAND", prenom="Paul")
        t = texte(self.generer())
        self.assertIn("Acte de caution solidaire", t)
        self.assertIn("Monsieur Paul DURAND", t)
        self.assertIn("LA CAUTION", t)

    def test_fiche_bail_liens_des_annexes(self):
        self.bail.annexes.set([self.annexe["Réparations locatives"], self.annexe["État des lieux"]])
        r = self.client.get(reverse("admin:patrimoine_bail_change", args=[self.bail.pk]))
        self.assertContains(r, "Annexes à joindre")
        self.assertContains(r, reverse("annexes_du_bail_zip", args=[self.bail.pk]))
        z = self.client.get(reverse("annexes_du_bail_zip", args=[self.bail.pk]))
        with zipfile.ZipFile(io.BytesIO(z.content)) as f:
            self.assertEqual(f.namelist(), ["decret-87-712-reparations-locatives.pdf"])
