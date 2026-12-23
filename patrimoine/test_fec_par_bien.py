"""Reprise d'un FEC à deux biens : comptes d'amortissement communs partagés bien par bien, dotations qui citent leur compte,
libellés coupés reconnus par l'adresse, et emprunts rattachés à leur bien dans le bilan d'ouverture.
Toutes les données sont fictives (montants calqués sur un LMNP réel à deux biens achetés en 2024)."""
import shutil
import tempfile
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from . import bilan_ouverture as bo
from . import fec
from .models import Bien, ImportFEC, LigneBilanOuverture, Lot, Proprietaire, SoldeFEC

D = Decimal
ENTETE = "\t".join(["JournalCode", "JournalLib", "EcritureNum", "EcritureDate", "CompteNum", "CompteLib", "CompAuxNum", "CompAuxLib",
                    "PieceRef", "PieceDate", "EcritureLib", "Debit", "Credit", "EcritureLet", "DateLet", "ValidDate", "Montantdevise",
                    "Idevise"])


def l(j, num, compte, lib, debit="0,00", credit="0,00", libelle=""):
    jour = "20250101" if j == "AN" else "20251231"
    return "\t".join([j, "A nouveaux" if j == "AN" else "Opérations diverses", num, jour, compte, lib, "", "", "1", jour,
                      libelle or f"A-Nouveau {lib}", debit, credit, "", "", jour, "", "EUR"])


AN = [  # bien A : 5 rue des Lilas (comptes sans nom) ; bien B : 24 place de la Halle (sous-comptes nommés, coupés à 30 caractères)
    ("2110000000", "Terrains", "18600,00", ""), ("2110010000", "Terrain 24 PLACE DE LA HALLE BE", "22366,00", ""),
    ("2131000000", "Constructions - Batiments", "74400,00", ""), ("2131010000", "BATIMENT 24 PLACE DE LA HALLE", "89464,00", ""),
    ("2131100000", "Frais d'acquisition", "8401,30", ""), ("2131120000", "FRAIS NOTAIRE BELMONT", "6860,96", ""),
    ("2181000000", "TRAVAUX 5 RUE DES LILAS ALIX", "23874,98", ""), ("2184000000", "Mobilier 5 RUE DES LILAS ALIX", "2469,97", ""),
    ("2184010000", "MOBILIER 24 PLACE DE LA HALLE", "1170,00", ""),
    ("2813100000", "Amortis. constructions", "", "5213,52"), ("2813110000", "Amortissement frais acquisitio", "", "919,94"),
    ("2818100000", "Amortis. instal. gales, agenct", "", "2257,80"), ("2818400000", "Amortis. mobilier", "", "423,17"),
    ("1641000000", "Emprunt 24 place de la Halle", "", "107428,06"), ("1641100000", "Emprunt 5 rue des Lilas", "", "88829,07"),
    ("1080000000", "Compte de l'exploitant", "", "51647,56"), ("1290000000", "Perte", "9111,91", ""),
]
DOTATIONS = [("2131000000", "2813100000", "2976,00"), ("2131010000", "2813100000", "3578,56"), ("2131100000", "2813110000", "840,13"),
             ("2131120000", "2813110000", "274,44"), ("2181000000", "2818100000", "2387,50"), ("2184000000", "2818400000", "350,97"),
             ("2184010000", "2818400000", "167,14")]


def fichier():
    lignes = [l("AN", "AN1", c, lib, d or "0,00", cr or "0,00") for c, lib, d, cr in AN]
    for n, (immo, c28, m) in enumerate(DOTATIONS, 1):
        lib = f"Amortissements Pour le compte {immo}"
        lignes.append(l("OD", f"OD{n}", "6811200000", "Dot. amort. s/immobil. corpore", m, "0,00", lib))
        lignes.append(l("OD", f"OD{n}", c28, "Amortissements", "0,00", m, lib))
    return ("﻿" + ENTETE + "\r\n" + "\r\n".join(lignes) + "\r\n").encode("utf-8")


NOM = "123456789FEC20251231.TXT"


@override_settings(PRIVE_ROOT=tempfile.mkdtemp())
class FECDeuxBiensTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        from django.conf import settings

        shutil.rmtree(settings.PRIVE_ROOT, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.sci = Proprietaire.objects.create(nom="SCI Deux", type=Proprietaire.Type.SCI_IS)
        self.a = Bien.objects.create(proprietaire=self.sci, nom="Maison du bas", adresse="5 rue des Lilas", code_postal="69380", ville="Alix")
        self.b = Bien.objects.create(proprietaire=self.sci, nom="Studio", adresse="24 place de la Halle", code_postal="69380",
                                     ville="Belmont")
        for b in (self.a, self.b):
            Lot.objects.create(bien=b, designation="T2", type="appartement")
        self.code = f"societe-{self.sci.pk}"
        self.url = f"/comptabilite/dossier/{self.code}/reprise-fec/"
        self.client.post(self.url, {"fichier": SimpleUploadedFile(NOM, fichier(), content_type="text/plain")})
        self.imp = ImportFEC.objects.get()

    def _formulaire(self, **modifs):
        d = {"charges": "on", "recettes": "on", "annee_reprise": "2026", "action": "simuler"}
        for compte, r in fec.fiches(self.imp.reglages_immos).items():
            p = f"i_{compte}_"
            d.update({f"{p}designation": r["designation"], f"{p}categorie": r["categorie"], f"{p}bien": r["bien"],
                      f"{p}mise_en_service": r["mise_en_service"], f"{p}duree": str(r["duree"]), f"{p}cumul": r["cumul"],
                      f"{p}inclure": "on"})
        d.update(modifs)
        return d

    def _rattacher_comptes_sans_nom(self):
        modifs = {f"i_{c}_bien": f"b{self.a.pk}" for c in ("2110000000", "2131000000", "2131100000")}
        self.client.post(f"{self.url}{self.imp.pk}/", self._formulaire(**modifs))
        self.imp.refresh_from_db()
        return fec.fiches(self.imp.reglages_immos)

    def test_libelles_coupes_reconnus_par_l_adresse_ou_la_ville(self):
        i = fec.fiches(self.imp.reglages_immos)
        self.assertEqual(i["2131010000"]["bien"], f"b{self.b.pk}")  # « BATIMENT 24 PLACE DE LA HALLE »
        self.assertEqual(i["2131120000"]["bien"], f"b{self.b.pk}")  # « FRAIS NOTAIRE BELMONT » : la ville
        self.assertEqual(i["2181000000"]["bien"], f"b{self.a.pk}")
        self.assertEqual(i["2131000000"]["bien"], "auto")  # « Constructions - Batiments » : à choisir
        self.assertEqual(fec.bien_du_libelle("TRAVAUX 15 RUE DES LILAS", [self.a, self.b]), None)  # 15 ≠ 5

    def test_dotation_et_duree_lues_sur_le_compte_cite(self):
        i = fec.fiches(self.imp.reglages_immos)
        self.assertEqual((i["2131100000"]["dotation_fec"], i["2131100000"]["duree"]), ("840.13", 10))
        self.assertEqual((i["2131120000"]["dotation_fec"], i["2131120000"]["duree"]), ("274.44", 25))
        self.assertEqual((i["2184000000"]["duree"], i["2184010000"]["duree"]), (7, 7))
        self.assertEqual(i["2131100000"]["c28"], "2813110000")  # et non 2813100000
        self.assertEqual(i["2131010000"]["c28"], "2813100000")

    def test_cumuls_partages_bien_par_bien_au_centime(self):
        i = self._rattacher_comptes_sans_nom()
        cumuls = {c: D(r["cumul"]) for c, r in i.items()}
        self.assertEqual(cumuls["2131000000"], D("5505.60"))  # 2 529,60 au 1/1 + 2 976
        self.assertEqual(cumuls["2131010000"], D("6262.48"))
        self.assertEqual(cumuls["2131100000"], D("1554.24"))
        self.assertEqual(cumuls["2131120000"], D("480.27"))
        self.assertEqual(cumuls["2181000000"], D("4645.30"))
        self.assertEqual(cumuls["2184010000"], D("292.50"))
        self.assertEqual(cumuls["2184000000"], D("648.78"))
        self.assertEqual(i["2131000000"]["mise_en_service"], "2024-02-25")  # 85 % d'une année en 2024
        self.assertEqual(i["2131010000"]["mise_en_service"], "2024-04-01")  # 75 %
        self.assertEqual(i["2110000000"]["mise_en_service"], "2024-02-25")  # le terrain suit son bien
        s = self.client.get(f"{self.url}{self.imp.pk}/").context["s"]
        self.assertFalse([a for a in s["alertes"] if "cumuls des fiches" in a])
        self.assertEqual(s["cumul_immos"], D("19389.17"))

    def test_cumul_corrige_a_la_main_et_controle_du_compte_28(self):
        self._rattacher_comptes_sans_nom()
        r = self.client.post(f"{self.url}{self.imp.pk}/", self._formulaire(**{"i_2184000000_cumul": "640,00"}), follow=True)
        self.imp.refresh_from_db()
        i = fec.fiches(self.imp.reglages_immos)
        self.assertTrue(i["2184000000"]["cumul_saisi"])
        self.assertEqual(D(i["2184010000"]["cumul"]), D("301.28"))  # le reste du compte 2818400000 va à l'autre fiche
        self.assertNotContains(r, "font ")
        r = self.client.post(f"{self.url}{self.imp.pk}/", self._formulaire(**{"i_2184010000_cumul": "300"}), follow=True)
        self.assertContains(r, "Les cumuls des fiches rattachées au compte 2818400000 font 940.00 € au lieu de 941.28 €")

    def test_bilan_d_ouverture_emprunts_par_bien(self):
        self._rattacher_comptes_sans_nom()
        self.client.post(f"{self.url}{self.imp.pk}/", self._formulaire(action="enregistrer"))
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.etat, ImportFEC.Etat.IMPORTE)
        SoldeFEC.objects.create(import_fec=self.imp, compte="2751000000", libelle="Dépôt de garantie versé", debit=D("4152"))
        url = f"/comptabilite/dossier/{self.code}/bilan-d-ouverture/"
        self.client.post(url, {"annee": "2026", "action": "fec", "import_fec": self.imp.pk})
        emprunts = {l.compte_fec: l for l in LigneBilanOuverture.objects.filter(rubrique="emprunts")}
        self.assertEqual(emprunts["1641000000"].bien, self.b)
        self.assertEqual(emprunts["1641100000"].bien, self.a)
        self.assertEqual(LigneBilanOuverture.objects.get(compte_fec="2751000000").rubrique, "autre_actif")
        r = self.client.get(url + "?annee=2026")
        self.assertContains(r, "Ventilation par bien au 31/12/2025")
        v = {x["bien"].pk: x for x in r.context["b"]["par_bien"]["biens"]}
        self.assertEqual(v[self.a.pk]["net"], D("115392.33"))
        self.assertEqual(v[self.b.pk]["net"], D("112825.71"))
        self.assertEqual(v[self.a.pk]["emprunts"], D("88829.07"))
        # libellés croisés : on change le bien de l'emprunt à la main
        l1 = emprunts["1641000000"]
        self.client.post(url, {"annee": "2026", "action": "saisie", f"l_{l1.pk}_montant": str(l1.montant), f"l_{l1.pk}_libelle": l1.libelle,
                               f"l_{l1.pk}_bien": str(self.a.pk)})
        l1.refresh_from_db()
        self.assertEqual(l1.bien, self.a)
        self.assertEqual(bo.rubrique_du_compte("275100", D("4152")), "autre_actif")


@override_settings(PRIVE_ROOT=tempfile.mkdtemp())
class FECPremierExerciceLMNPTests(TestCase):
    """LMNP, premier exercice (2024) : pas d'à-nouveaux, la perte de l'année n'est dans aucun compte de bilan."""

    def test_bilan_d_ouverture_equilibre_avec_la_perte(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        moi = Proprietaire.objects.create(nom="Moi", type=Proprietaire.Type.NOM_PROPRE)
        b = Bien.objects.create(proprietaire=moi, nom="Studio", adresse="5 rue des Lilas", code_postal="69380", ville="Alix",
                                regime_fiscal=Bien.RegimeFiscal.LMNP)
        Lot.objects.create(bien=b, designation="T2", type="appartement")

        def od(num, jour, compte, lib, debit="0,00", credit="0,00"):
            return "\t".join(["OD", "Opérations diverses", num, jour, compte, lib, "", "", "1", jour, lib, debit, credit,
                              "", "", jour, "", "EUR"])
        lignes = [od("1", "20240301", "2131000000", "Constructions", "100000,00"),
                  od("1", "20240301", "1641000000", "Emprunt", credit="90000,00"),
                  od("1", "20240301", "1080000000", "Compte de l'exploitant", credit="10000,00"),
                  od("2", "20241231", "6611600000", "Intérêts", "3000,00"),
                  od("2", "20241231", "1080000000", "Compte de l'exploitant", credit="3000,00"),
                  od("3", "20241231", "1080000000", "Compte de l'exploitant", "4000,00"),
                  od("3", "20241231", "7060000000", "Loyers", credit="4000,00"),
                  od("4", "20241231", "6811200000", "Dotations", "2500,00"),
                  od("4", "20241231", "2813100000", "Amortissements", credit="2500,00")]
        contenu = ("﻿" + ENTETE + "\r\n" + "\r\n".join(lignes) + "\r\n").encode("utf-8")
        url = "/comptabilite/dossier/2031/reprise-fec/"
        self.client.post(url, {"fichier": SimpleUploadedFile("123456789FEC20241231.TXT", contenu)})
        imp = ImportFEC.objects.get()
        d = {"charges": "on", "recettes": "on", "annee_reprise": "2025", "action": "enregistrer"}
        for compte, c in imp.correspondances.items():
            d[f"c_{compte}"], d[f"b_{compte}"] = c["cible"], c["bien"]
        for compte, r in fec.fiches(imp.reglages_immos).items():
            p = f"i_{compte}_"
            d.update({f"{p}designation": r["designation"], f"{p}categorie": r["categorie"], f"{p}bien": r["bien"],
                      f"{p}mise_en_service": r["mise_en_service"], f"{p}duree": str(r["duree"]), f"{p}inclure": "on"})
        self.client.post(f"{url}{imp.pk}/", d)
        imp.refresh_from_db()
        self.assertEqual(imp.etat, ImportFEC.Etat.IMPORTE)
        self.assertEqual(bo.depuis_fec(fec_dossier(), imp, 2025), 3)
        resultat = LigneBilanOuverture.objects.get(rubrique="capitaux")
        self.assertEqual(resultat.montant, D("-1500.00"))  # 4 000 de loyers − 3 000 d'intérêts − 2 500 de dotations
        b_ = bo.bilan(fec_dossier(), 2025)
        self.assertEqual(sum((r["total"] for r in b_["rubriques"] if not r["actif"]), D(0)), D("97500.00"))  # = actif net


def fec_dossier():
    from . import dossiers

    return dossiers.trouver("2031")
