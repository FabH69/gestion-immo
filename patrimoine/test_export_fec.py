"""Export du FEC d'un dossier LMNP ou société : écritures équilibrées, résultat et bilan identiques à la plaquette,
format de l'article A47 A-1 du LPF (18 colonnes, dates AAAAMMJJ, montants à virgule, numérotation continue)."""
from datetime import date
from decimal import Decimal

from django.urls import reverse

from . import export_fec as ef, plaquette as pq
from .models import (Bail, ClotureSaisie, EncaissementLCD, Echeance, Immobilisation, LigneBilanOuverture, LigneEcheancier,
                     MouvementDepot, PieceComptable, Pret, Versement)
from .test_plaquette import PlaquetteBase

D = Decimal
R = LigneBilanOuverture.Rubrique


class ExportBase(PlaquetteBase):
    def setUp(self):
        super().setUp()
        self.sarl.siret = "12345678900012"
        self.sarl.save()
        from . import dossiers

        self.dossier = dossiers.trouver(self.code)

    def donnees(self):
        self.facture("pno", "300")
        self.facture("taxe_fonciere", "700", date(2025, 10, 15))
        PieceComptable.objects.create(bien=self.bien, rubrique="entretien", montant=D("480"), date=date(2025, 12, 10),
                                      date_paiement=date(2026, 1, 12), fournisseur="Plombier Dupont", numero_facture="FA-12")
        PieceComptable.objects.create(bien=self.bien, rubrique="indemnite_assur", montant=D("150"), date=date(2025, 7, 1),
                                      date_paiement=date(2025, 7, 3))
        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.MEUBLE, date_debut=date(2025, 1, 1), loyer_hc=D(800))
        for m in range(1, 13):
            e = Echeance.objects.create(bail=bail, periode=date(2025, m, 1), loyer_hc=D(800), date_exigibilite=date(2025, m, 5))
            jour = date(2025, m, 6) if m < 12 else date(2026, 1, 8)
            Versement.objects.create(bail=bail, date=jour, montant=D(800)).repartir([(e, D(800))])
        MouvementDepot.objects.create(bail=bail, date=date(2025, 1, 2), montant=D(1600))
        pret = Pret.objects.create(proprietaire=self.sarl, bien=self.bien, banque="Banque", reference="P1", montant=D(100000),
                                   taux=D("3"), duree_mois=240, date_premiere_echeance=date(2024, 1, 5))
        for i, m in enumerate(range(1, 13), 1):
            LigneEcheancier.objects.create(pret=pret, rang=i, date=date(2025, m, 5), capital=D("300"), interets=D("240"),
                                           assurance=D("20"), restant=D(100000) - 300 * i, interets_reportes=D(0))

    def export(self, annee=2025):
        return ef.exporter(self.dossier, annee)


class EcrituresTests(ExportBase):
    def test_equilibre_resultat_et_bilan_comme_la_plaquette(self):
        self.donnees()
        x = self.export()
        self.assertEqual(x.total_debit, x.total_credit)
        calc = pq.calculer(self.dossier, 2025)
        self.assertEqual(x.resultat_fec, calc["t"]["resultat"])
        self.assertEqual(x.ecart_bilan, 0)
        self.assertTrue(x.ok, x.controles)
        for e in x.ecritures:
            self.assertEqual(e.debit, e.credit, e.libelle)
            self.assertTrue(date(2025, 1, 1) <= e.jour <= date(2025, 12, 31))
        self.assertEqual([e.numero for e in x.ecritures], list(range(1, len(x.ecritures) + 1)))
        self.assertEqual(x.ecritures[0].journal, "AN")
        self.assertTrue(x.ecritures[-1].piece_ref.startswith("REG"))
        jours = [e.jour for e in x.ecritures[1:-1]]
        self.assertEqual(jours, sorted(jours))

    def test_comptes_utilises(self):
        self.donnees()
        x = self.export()
        s = x.soldes
        self.assertEqual(s["616000"], D(300))
        self.assertEqual(s["635120"], D(700))
        self.assertEqual(s["615200"], D(480))
        self.assertEqual(s["758000"], D(-150))
        self.assertEqual(s["706000"], D(-9600))
        self.assertEqual(s["661100"], D(2880))
        self.assertEqual(s["616100"], D(240))
        self.assertEqual(s["681120"], D(5000))
        self.assertEqual(s["401000"], D(-480))  # facture de décembre payée en janvier
        self.assertEqual(s["411000"], D(800))  # loyer de décembre payé en janvier
        self.assertEqual(s["165000"], D(-1600))
        self.assertEqual(s["164000"], -(D(100000) - 300 * 12))
        self.assertEqual(s["101300"], D(-1000))

    def test_annee_suivante_a_nouveaux_et_affectation(self):
        self.donnees()
        x = self.export(2026)
        an = x.ecritures[0]
        self.assertEqual(an.journal, "AN")
        aff = x.ecritures[1]
        self.assertIn("Affectation du résultat 2025", aff.libelle)
        self.assertEqual(x.total_debit, x.total_credit)
        self.assertEqual(x.ecart_bilan, 0)
        self.assertEqual(x.resultat_fec, pq.calculer(self.dossier, 2026)["t"]["resultat"])

    def test_courte_duree_conciergerie(self):
        self.lot.exploitation = "courte"
        self.lot.save()
        for m in (3, 7, 12):
            EncaissementLCD.objects.create(lot=self.lot, mois=date(2025, m, 1), ca=D("1349"), menage=D("80"), commission=D("200"))
        x = self.export()
        self.assertTrue(x.ok, x.controles)
        self.assertEqual(x.soldes["706300"], D(-3 * 1349))
        self.assertEqual(x.soldes["411100"], D("1349") - D(280))  # décembre à recevoir
        self.assertEqual(x.ecart_bilan, 0)

    def test_immobilisation_achetee_dans_l_annee(self):
        Immobilisation.objects.create(bien=self.bien, designation="Cuisine", categorie="agencements", mise_en_service=date(2025, 4, 1),
                                      date_achat=date(2025, 3, 20), valeur=D(6000), duree=10, origine="saisie")
        x = self.export()
        self.assertEqual(x.soldes["213510"], D(6000))
        self.assertTrue(x.ok, x.controles)

    def test_bilan_arrete_du_comptable(self):
        self.facture("pno", "300")
        for rub, lib, m in ((R.CAPITAUX, "Capital social", 1000), (R.CAPITAUX, "Résultat de l'exercice", -5300),
                            (R.EMPRUNTS, "Emprunt", 100000), (R.ASSOCIES, "Comptes courants", 6300)):
            LigneBilanOuverture.objects.create(dossier=self.code, annee=2026, rubrique=rub, libelle=lib, montant=D(m))
        x = self.export()
        self.assertTrue(x.ok, x.controles)


class LmnpTests(ExportBase):
    def test_lmnp_compte_de_l_exploitant(self):
        from . import dossiers
        from .models import Bien, Lot, Proprietaire

        moi = Proprietaire.objects.create(nom="Paul Martin", type=Proprietaire.Type.NOM_PROPRE, siret="98765432100019")
        studio = Bien.objects.create(proprietaire=moi, nom="Studio", comptabilite="lmnp")
        lot = Lot.objects.create(bien=studio, designation="Studio")
        Immobilisation.objects.create(bien=studio, designation="Studio", categorie="gros_oeuvre", mise_en_service=date(2024, 1, 1),
                                      valeur=D(80000), duree=30)
        for rub, lib, m in ((R.CAPITAUX, "Compte de l'exploitant", 2000), (R.EMPRUNTS, "Emprunt", 60000)):
            LigneBilanOuverture.objects.create(dossier="2031", annee=2025, rubrique=rub, libelle=lib, montant=D(m))
        PieceComptable.objects.create(bien=studio, rubrique="copro", montant=D(900), date=date(2025, 4, 1), date_paiement=date(2025, 4, 2))
        bail = Bail.objects.create(lot=lot, type=Bail.Type.MEUBLE, date_debut=date(2025, 1, 1), loyer_hc=D(500))
        for m in range(1, 13):
            e = Echeance.objects.create(bail=bail, periode=date(2025, m, 1), loyer_hc=D(500), date_exigibilite=date(2025, m, 5))
            Versement.objects.create(bail=bail, date=date(2025, m, 6), montant=D(500)).repartir([(e, D(500))])
        d = dossiers.trouver("2031")
        x = ef.exporter(d, 2025)
        self.assertTrue(x.ok, x.controles)
        self.assertEqual(x.equilibre[0], "108000")
        self.assertNotIn("455000", x.soldes)
        self.assertEqual(ef.siren(d), "987654321")
        x26 = ef.exporter(d, 2026)
        self.assertEqual(x26.total_debit, x26.total_credit)
        self.assertEqual(x26.ecart_bilan, 0)


class FichierTests(ExportBase):
    def test_format_a47_a1(self):
        self.donnees()
        x = self.export()
        contenu = ef.fichier(x, date(2026, 3, 1)).decode("iso8859_15")
        lignes = contenu.split("\r\n")[:-1]
        self.assertEqual(lignes[0].split("\t"), ef.COLONNES)
        for l in lignes[1:]:
            cols = l.split("\t")
            self.assertEqual(len(cols), 18)
            self.assertRegex(cols[3], r"^2025\d{4}$")
            self.assertRegex(cols[11], r"^\d+,\d{2}$")
            self.assertRegex(cols[12], r"^\d+,\d{2}$")
            self.assertEqual(cols[15], "20260301")
            self.assertTrue(cols[0] and cols[2] and cols[4] and cols[5] and cols[8] and cols[10])
        debit = sum(D(l.split("\t")[11].replace(",", ".")) for l in lignes[1:])
        credit = sum(D(l.split("\t")[12].replace(",", ".")) for l in lignes[1:])
        self.assertEqual(debit, credit)
        self.assertEqual(ef.siren(self.dossier), "123456789")
        self.assertEqual(ef.nom_fichier("123456789", 2025, False), "123456789FEC20251231.txt")

    def test_page_et_telechargement(self):
        self.donnees()
        url = reverse("export_fec", args=[self.code])
        r = self.client.get(url + "?annee=2025")
        self.assertContains(r, "Export FEC")
        self.assertContains(r, "provisoire")
        r = self.client.get(url + "?annee=2025&telecharger=1")
        self.assertEqual(r["Content-Disposition"], 'attachment; filename="123456789FEC20251231_PROVISOIRE.txt"')
        ClotureSaisie.objects.create(dossier=self.code, annee=2025)
        r = self.client.get(url + "?annee=2025&telecharger=1")
        self.assertEqual(r["Content-Disposition"], 'attachment; filename="123456789FEC20251231.txt"')

    def test_onglet_seulement_lmnp_et_societes(self):
        r = self.client.get(reverse("plaquette", args=[self.code]) + "?annee=2025")
        self.assertContains(r, "Export FEC")
        self.assertEqual(self.client.get(reverse("export_fec", args=["2044"])).status_code, 404)


class RepriseImmosTests(ExportBase):
    """Immobilisations reprises au 1/1/2026 avec le cumul du comptable au 31/12/2025 : le bilan 2025 (colonne N-1, à-nouveaux
    du FEC 2026) garde ces amortissements."""

    def test_cumul_repris_dans_le_bilan_d_avant_et_les_a_nouveaux(self):
        Immobilisation.objects.all().delete()
        Immobilisation.objects.create(bien=self.bien, designation="Bâtiment", categorie="gros_oeuvre", mise_en_service=date(2023, 1, 1),
                                      valeur=D(90000), duree=30, origine="fec", annee_reprise=2026, amortissements_anterieurs=D(9000))
        LigneBilanOuverture.objects.filter(dossier=self.code).delete()
        for rub, lib, m in ((R.CAPITAUX, "Capital social", 1000), (R.ASSOCIES, "Comptes courants", 80000)):
            LigneBilanOuverture.objects.create(dossier=self.code, annee=2026, rubrique=rub, libelle=lib, montant=D(m))
        b = pq.bilan(self.dossier, 2025)
        self.assertEqual(b["immo"]["net"], D(81000))
        self.assertEqual(b["ecart"], 0)
        x = ef.exporter(self.dossier, 2026)
        an = {l[0]: l[2] for l in x.ecritures[0].lignes}
        self.assertEqual((an["213100"], an["281310"]), (D(90000), D(-9000)))
        self.assertNotIn("471000", an)
        self.assertEqual(x.soldes["281310"], D(-12000))  # + dotation 2026 de 3 000
        self.assertTrue(x.ok, x.controles)


class ArrondisTests(ExportBase):
    def test_montants_a_plus_de_deux_decimales(self):
        """Le récapitulatif garde parfois des millièmes (réservations au prorata des nuits) : le FEC arrondit au centime et
        passe l'écart en « Arrondi », sans croix rouge dans les contrôles."""
        from unittest import mock

        self.donnees()
        vrai = pq._recettes_bien
        with mock.patch.object(pq, "_recettes_bien", lambda bien, annee: vrai(bien, annee) + D("0.023")):
            x = self.export()
            self.assertTrue(x.ok, x.controles)
        self.assertTrue(any(e.piece_ref.startswith("ARR") for e in x.ecritures))
        self.assertFalse(any("loyers : écart" in a for a in x.alertes))
