"""Deux façons d'encaisser : « Encaisser le mois » (saisie) et « Relevé de banque » (import, rapprochement).
Toutes les données ci-dessous sont fictives."""
from datetime import date
from decimal import Decimal
from unittest import mock
from urllib.parse import quote

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from . import rapprochement, releves
from .models import (Associe, Bail, Bien, CompteBancaire, Echeance, LigneReleve, Locataire, Lot, MouvementDepot, Paiement, PieceComptable, Pret,
                     Proprietaire, RegleRapprochement, Versement)

D = Decimal


class Base(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.proprio = Proprietaire.objects.create(nom="SCI Lilas", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(proprietaire=self.proprio, nom="Les Lilas", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.bail = self._bail("Apt 1er", "Durand", D("800"), D("40"), 5)
        self.garage = self._bail("Garage", "Johannel", D("65"), D("0"), 1)
        for m in (10, 11):
            Echeance.generer_pour_mois(date(2026, m, 1))
        self.compte = CompteBancaire.objects.create(proprietaire=self.proprio, nom="Compte SCI", banque="Banque fictive",
                                                    mode=CompteBancaire.Mode.RELEVE)
        Associe.objects.create(proprietaire=self.proprio, nom="Martin Paul")

    def _bail(self, lot, nom, loyer, charges, jour):
        b = Bail.objects.create(lot=Lot.objects.create(bien=self.bien, designation=lot), type=Bail.Type.NU, date_debut=date(2026, 1, 1),
                                loyer_hc=loyer, charges=charges, jour_echeance=jour)
        b.locataires.add(Locataire.objects.create(nom=nom, prenom="Jean"))
        return b

    def ligne(self, libelle, montant, jour=date(2026, 11, 8), compte=None):
        compte = compte or self.compte
        return LigneReleve.objects.create(compte=compte, date=jour, libelle=libelle, montant=D(montant),
                                          empreinte=LigneReleve.calculer_empreinte(compte.pk, jour, D(montant), libelle, LigneReleve.objects.count()))

    def proposer(self, ligne):
        return rapprochement.proposer(ligne, rapprochement.Contexte(self.compte))

    def echeance(self, bail, mois):
        return Echeance.objects.get(bail=bail, periode=date(2026, mois, 1))


class EncaisserLeMoisTests(Base):
    URL = "/loyers/encaisser-le-mois/"

    def test_recu_un_clic_date_du_jour_d_echeance(self):
        oct_ = self.echeance(self.bail, 10)
        r = self.client.get(self.URL + "?mois=2026-10")
        self.assertContains(r, "Encaisser octobre 2026")
        self.assertContains(r, "✓ Reçu")
        self.client.post(self.URL + "?mois=2026-10", {"un": oct_.pk})
        v = Versement.objects.get()
        self.assertEqual(v.date, date(2026, 10, 5))  # pas la date de la saisie
        self.assertEqual(v.montant, D("840"))
        oct_.refresh_from_db()
        self.assertEqual(oct_.statut, Echeance.Statut.PAYE)
        r = self.client.get(self.URL + "?mois=2026-10")
        self.assertContains(r, "Reçu le 05/10")

    def test_cocher_plusieurs_loyers(self):
        ids = [self.echeance(self.bail, 11).pk, self.echeance(self.garage, 11).pk]
        self.client.post(self.URL + "?mois=2026-11", {"tous": "1", "coches": ids})
        self.assertEqual(Versement.objects.count(), 2)
        self.assertEqual(set(Versement.objects.values_list("date", flat=True)), {date(2026, 11, 5), date(2026, 11, 1)})

    def test_autre_montant_formulaire_date_d_echeance(self):
        from .admin.loyers import url_encaisser

        self.assertIn("date=2026-10-05", url_encaisser(self.echeance(self.bail, 10)))

    def test_menu_avec_aides(self):
        r = self.client.get(self.URL)
        self.assertContains(r, 'class="menu-aide"', count=10)  # + Trésorerie, Règles de rapprochement, Indices IRL, Notifications, Indexation Google
        self.assertContains(r, "Mode saisie : un mois à l&#x27;écran")

    def test_releve_accessible_depuis_l_accueil_compta(self):
        self.ligne("CB BRICO DEPOT", "-37.50")
        r = self.client.get("/comptabilite/")
        self.assertContains(r, "/loyers/releve-de-banque/")
        self.assertContains(r, "Relevé de banque (1 à traiter)")

    def test_banque_rangee_avec_la_comptabilite(self):
        from .templatetags.tableau_bord import _menu

        groupes = {titre: [l[1] for l in liens] for titre, liens in _menu()}
        self.assertIn("Banque et trésorerie", groupes["Ma comptabilité"])
        loyers = next(l for titre, liens in _menu() for l in liens if l[1] == "Loyers")
        self.assertEqual([s[0] for s in loyers[4]][:2], ["Encaisser le mois", "Paiements reçus"])
        r = self.client.get("/loyers/releve-de-banque/")
        self.assertContains(r, "Prévision</a> › Relevé de banque")

    def test_releve_en_premier_dans_banque(self):
        """Menu Banque et trésorerie : « Relevé de banque » est le 1er sous-menu (demande du 2026-12-31)."""
        from .templatetags.tableau_bord import _menu_compta

        banque = next(e for e in _menu_compta() if e[0] == "banque")
        self.assertEqual([s[0] for s in banque[4]][:2], ["Relevé de banque", "Prévision"])
        self.assertEqual(banque[2], "/loyers/releve-de-banque/")


class LectureRelevesTests(TestCase):
    def test_ofx(self):
        ofx = b"""OFXHEADER:100\n<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><BANKTRANLIST>
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261103<TRNAMT>130.00<FITID>1<NAME>VIR SEPA JOHANNEL<MEMO>LOYER OCT NOV</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261112<TRNAMT>-86.40<FITID>2<NAME>PRLV EDF</STMTTRN>
</BANKTRANLIST><LEDGERBAL><BALAMT>1043.60<DTASOF>20261130</LEDGERBAL></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"""
        r = releves.lire("releve.ofx", ofx)
        self.assertEqual([(l.date, l.montant) for l in r.lignes], [(date(2026, 11, 3), D("130.00")), (date(2026, 11, 12), D("-86.40"))])
        self.assertEqual(r.lignes[0].detail, "LOYER OCT NOV")
        self.assertEqual(r.solde_fin, D("1043.60"))

    def test_csv_debit_credit_avec_titre(self):
        csv = "Compte courant;fictif\n\nDate;Libellé;Débit euros;Crédit euros\n03/11/2026;VIR JOHANNEL;;130,00\n12/11/2026;PRLV EDF;86,40;\n"
        r = releves.lire("export.csv", csv.encode("cp1252"))
        self.assertEqual([(l.libelle, l.montant) for l in r.lignes], [("VIR JOHANNEL", D("130.00")), ("PRLV EDF", D("-86.40"))])

    def test_csv_montant_signe(self):
        r = releves.lire("x.csv", b"date,label,amount\n2026-11-03,VIR DURAND,\"1 234,56\"\n2026-11-04,CB,-12.5\n")
        self.assertEqual([l.montant for l in r.lignes], [D("1234.56"), D("-12.5")])

    def test_camt053_et_controle_des_soldes(self):
        xml = b"""<?xml version="1.0"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt><Stmt>
<Acct><Id><IBAN>FR7600000000000</IBAN></Id></Acct>
<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">1000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd></Bal>
<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">1043.60</Amt><CdtDbtInd>CRDT</CdtDbtInd></Bal>
<Ntry><Amt Ccy="EUR">130.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><BookgDt><Dt>2026-11-03</Dt></BookgDt><AddtlNtryInf>VIR JOHANNEL</AddtlNtryInf></Ntry>
<Ntry><Amt Ccy="EUR">86.40</Amt><CdtDbtInd>DBIT</CdtDbtInd><BookgDt><Dt>2026-11-12</Dt></BookgDt><AddtlNtryInf>PRLV EDF</AddtlNtryInf></Ntry>
</Stmt></BkToCstmrStmt></Document>"""
        r = releves.lire("camt.xml", xml)
        self.assertEqual([l.montant for l in r.lignes], [D("130.00"), D("-86.40")])
        self.assertEqual(r.controle[0], True)

    def test_pdf_texte_deux_comptes_garde_celui_de_l_iban(self):
        from weasyprint import HTML

        html = """<pre style="font-size:9px">
COMPTE COURANT N° 11112222333 44
SOLDE CREDITEUR AU 31/12/2025  + 500,00
- 10,0002/01/2026 01/01/2026 COMMISSIONS
06/01/2026 06/01/2026 PRLV FOURNISSEUR ENERGIE - 50,00
Prelevement fournisseur energie
10/01/2026 10/01/2026 VIR DURAND LOYER + 840,00
SOLDE CREDITEUR AU 31/01/2026   + 1 280,00
COMPTE COURANT N° 55556666777 88
SOLDE CREDITEUR AU 31/12/2025  + 2 000,00
+ 1,0002/01/2026 01/01/2026 INTERETS CREDITEURS
SOLDE CREDITEUR AU 31/01/2026   + 2 001,00
</pre>"""
        pdf = HTML(string=html).write_pdf()
        with self.assertRaisesMessage(releves.ReleveIllisible, "2 comptes"):
            releves.lire("r.pdf", pdf)
        r = releves.lire("r.pdf", pdf, "99999000011112222333449")
        self.assertEqual([(l.date, l.montant) for l in r.lignes],
                         [(date(2026, 1, 2), D("-10.00")), (date(2026, 1, 6), D("-50.00")), (date(2026, 1, 10), D("840.00"))])
        self.assertIn("Prelevement fournisseur energie", r.lignes[1].detail)
        self.assertEqual(r.controle[0], True)

    def test_pdf_colonnes_debit_credit_credit_mutuel(self):
        """Montants sans signe : le sens vient de la colonne (Débit ou Crédit) sous laquelle ils sont écrits."""
        from weasyprint import HTML

        html = """<pre style="font-size:8px">
C/C EUROCOMPTE PRO SCI LES LILAS   N° 00012345601
Date        Date valeur   Opération                                    Débit EUROS     Crédit EUROS
                          SOLDE CREDITEUR AU 31/12/2025                                    1 500,00
02/01/2026  02/01/2026    PRLV SEPA FOURNISSEUR ENERGIE                       62,40
                          REF 123456 MANDAT ABC
05/01/2026  05/01/2026    VIR DURAND LOYER JANVIER                                           840,00
05/01/2026  05/01/2026    ECHEANCE PRET 00012345602                         1 234,56
Réf : 010                 SOLDE CREDITEUR AU 31/01/2026                                    1 043,04
</pre>"""
        r = releves.lire("r.pdf", HTML(string=html).write_pdf())
        self.assertEqual([(l.date, l.montant, l.libelle) for l in r.lignes], [
            (date(2026, 1, 2), D("-62.40"), "PRLV SEPA FOURNISSEUR ENERGIE"),
            (date(2026, 1, 5), D("840.00"), "VIR DURAND LOYER JANVIER"),
            (date(2026, 1, 5), D("-1234.56"), "ECHEANCE PRET 00012345602")])
        self.assertEqual(r.lignes[0].detail, "REF 123456 MANDAT ABC")
        self.assertEqual((r.solde_debut, r.solde_fin, r.controle[0]), (D("1500.00"), D("1043.04"), True))

    def test_pdf_texte_code_par_une_imprimante_pdf(self):
        """PDF repassé par PDF24 / Ghostscript : du texte, mais des lettres codées (« /0 /2 /3 … ») sans aucun mot connu."""
        page = mock.Mock()
        page.extract_text.return_value = "/0 /2 /3 /0 /4 /5 /6 /7 /8 /4 /9 /10 /3 /9 /6 /3 /11 /12\n" * 20
        with mock.patch("pypdf.PdfReader", return_value=mock.Mock(pages=[page])):
            with self.assertRaisesMessage(releves.ReleveIllisible, "tel qu'il a été téléchargé"):
                releves.lire("r.pdf", b"%PDF-1.4")

    def test_pdf_colonnes_dates_courtes_et_valeur_apres_le_libelle(self):
        """Dates « jj.mm » sans année (prise à la fin du relevé, décembre = année d'avant), date de valeur après le libellé."""
        from weasyprint import HTML

        html = """<pre style="font-size:8px">
Date     Nature des opérations                       Valeur      Débit        Crédit
         SOLDE CREDITEUR AU 15.12.2025                                          200,00
29.12    FRAIS TENUE DE COMPTE                        31.12       3,00
03.01    VIR SEPA RECU /DE MARTIN PAUL                03.01                     650,00
12.01    PRLV SEPA ASSURANCE PNO                      12.01      45,10
         TOTAL DES OPERATIONS                                    48,10         650,00
         SOLDE CREDITEUR AU 15.01.2026                                          801,90
</pre>"""
        r = releves.lire("r.pdf", HTML(string=html).write_pdf())
        self.assertEqual([(l.date, l.montant, l.libelle) for l in r.lignes], [
            (date(2025, 12, 29), D("-3.00"), "FRAIS TENUE DE COMPTE"),
            (date(2026, 1, 3), D("650.00"), "VIR SEPA RECU /DE MARTIN PAUL"),
            (date(2026, 1, 12), D("-45.10"), "PRLV SEPA ASSURANCE PNO")])
        self.assertEqual(r.controle[0], True)

    def test_pdf_deux_comptes_iban_qui_ne_correspond_pas(self):
        from weasyprint import HTML

        html = """<pre style="font-size:9px">
COMPTE COURANT N° 11112222333 44
SOLDE CREDITEUR AU 31/12/2025  + 500,00
10/01/2026 10/01/2026 VIR DURAND LOYER + 840,00
SOLDE CREDITEUR AU 31/01/2026   + 1 340,00
COMPTE COURANT N° 55556666777 88
SOLDE CREDITEUR AU 31/12/2025  + 2 000,00
+ 1,0002/01/2026 01/01/2026 INTERETS CREDITEURS
SOLDE CREDITEUR AU 31/01/2026   + 2 001,00
</pre>"""
        with self.assertRaisesMessage(releves.ReleveIllisible, "aucun ne correspond à l'IBAN"):
            releves.lire("r.pdf", HTML(string=html).write_pdf(), "76000012345678901234")

    def test_pdf_sans_texte(self):
        from weasyprint import HTML

        with self.assertRaisesMessage(releves.ReleveIllisible, "scanné"):
            releves.lire("scan.pdf", HTML(string="<p></p>").write_pdf())


class ImportTests(Base):
    CSV = b"Date;Libelle;Montant\n03/11/2026;VIR JOHANNEL;130,00\n03/11/2026;VIR JOHANNEL;130,00\n12/11/2026;PRLV EDF;-86,40\n"

    def test_reimport_sans_doublon_mais_lignes_identiques_gardees(self):
        imp, _ = rapprochement.importer(self.compte, "a.csv", self.CSV)
        self.assertEqual((imp.nb_lignes, imp.nb_nouvelles), (3, 3))  # deux virements identiques le même jour : deux lignes
        imp, _ = rapprochement.importer(self.compte, "a.csv", self.CSV)
        self.assertEqual(imp.nb_nouvelles, 0)
        self.assertEqual(LigneReleve.objects.count(), 3)

    def test_page_import(self):
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                             {"action": "importer", "fichier": SimpleUploadedFile("a.csv", self.CSV)}, follow=True)
        self.assertContains(r, "3 ligne(s) lue(s), 3 nouvelle(s)")
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                             {"action": "importer", "fichier": SimpleUploadedFile("a.pdf", b"%PDF-1.4 rien")}, follow=True)
        self.assertContains(r, "Relevé non importé")


class RapprochementLoyersTests(Base):
    def _octobre_regle(self):
        """Octobre de M. Durand déjà réglé : seul novembre (840 €) reste dû, le virement de novembre est sans ambiguïté
        (deux loyers de 840 € dus : le plus ancien est proposé, à vérifier)."""
        Paiement.recu(self.echeance(self.bail, 10), date(2026, 10, 5), D("840"))

    def test_nom_et_montant_exact_sur(self):
        self._octobre_regle()
        p = self.proposer(self.ligne("VIR SEPA M DURAND JEAN", "840"))
        self.assertEqual((p.nature, p.certitude), ("loyer", rapprochement.SURE))
        self.assertEqual(p.parts[0][0], self.echeance(self.bail, 11))

    def test_130_sur_deux_mois(self):
        l = self.ligne("VIR JOHANNEL K LOYER GARAGE", "130")
        p = self.proposer(l)
        self.assertEqual(p.certitude, rapprochement.VERIFIER)
        self.assertEqual([e.periode.month for e, _ in p.parts], [10, 11])
        rapprochement.appliquer(l, p)
        v = Versement.objects.get()
        self.assertEqual((v.date, v.montant), (date(2026, 11, 8), D("130")))  # date du relevé
        self.assertTrue(all(e.statut == Echeance.Statut.PAYE for e in Echeance.objects.filter(bail=self.garage)))

    def test_partiel_et_caf(self):
        p = self.proposer(self.ligne("VIR CAF DU RHONE APL DURAND", "300"))
        self.assertEqual(p.mode, "caf")
        self.assertIn("partiel", p.titre)
        self.assertEqual(p.certitude, rapprochement.VERIFIER)

    def test_montant_seul_sans_nom_a_verifier(self):
        p = self.proposer(self.ligne("VIR INST 4587", "65"))
        self.assertEqual((p.bail, p.certitude), (self.garage, rapprochement.VERIFIER))

    def test_paiement_deja_saisi_relie_sans_doublon(self):
        v = Versement.objects.create(bail=self.bail, date=date(2026, 11, 5), montant=D("840"))
        v.repartir([(self.echeance(self.bail, 11), D("840"))])
        l = self.ligne("VIR DURAND", "840")
        p = self.proposer(l)
        self.assertEqual(p.versement, v)
        rapprochement.appliquer(l, p)
        self.assertEqual(Versement.objects.count(), 1)
        rapprochement.derapprocher(LigneReleve.objects.get())
        self.assertTrue(Versement.objects.filter(pk=v.pk).exists())  # dérapprocher ne supprime pas un paiement saisi à la main

    def test_derapprocher_supprime_le_paiement_cree(self):
        l = self.ligne("VIR DURAND", "840")
        rapprochement.appliquer(l, self.proposer(l))
        rapprochement.derapprocher(LigneReleve.objects.get())
        self.assertFalse(Versement.objects.exists())
        self.assertEqual(self.echeance(self.bail, 11).statut, Echeance.Statut.A_PAYER)
        self.assertEqual(LigneReleve.objects.get().statut, LigneReleve.Statut.A_TRAITER)

    def test_rejet_annule_le_paiement(self):
        l = self.ligne("VIR DURAND", "840")
        rapprochement.appliquer(l, self.proposer(l))
        rejet = self.ligne("REJET PRLV DURAND", "-840", date(2026, 11, 12))
        p = self.proposer(rejet)
        self.assertTrue(p.rejet)
        rapprochement.appliquer(rejet, p)
        self.assertTrue(Versement.objects.get().annule)
        self.assertEqual(self.echeance(self.bail, 11).statut, Echeance.Statut.A_PAYER)

    def test_valider_les_lignes_sures_en_un_clic(self):
        self._octobre_regle()
        self.ligne("VIR DURAND", "840")
        self.ligne("VIR INCONNU", "12")
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}", {"action": "valider_sures"}, follow=True)
        self.assertContains(r, "1 ligne(s) sûre(s) validée(s)")
        self.assertEqual(LigneReleve.objects.filter(statut="rapprochee").count(), 1)

    def test_valider_seulement_les_lignes_sures_cochees(self):
        self._octobre_regle()
        a = self.ligne("VIR DURAND", "840")
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=sures")
        self.assertContains(r, f'name="sures" value="{a.pk}" form="form-sures" checked')
        self.assertContains(r, 'name="choix" value="1"')
        # case décochée : rien n'est validé
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=sures", {"action": "valider_sures", "choix": "1"}, follow=True)
        self.assertContains(r, "Aucune ligne cochée")
        self.assertFalse(LigneReleve.objects.filter(statut="rapprochee").exists())
        # case cochée : seule cette ligne est validée
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=sures",
                             {"action": "valider_sures", "choix": "1", "sures": [str(a.pk)]}, follow=True)
        self.assertContains(r, "1 ligne(s) sûre(s) validée(s)")
        self.assertEqual(LigneReleve.objects.get(pk=a.pk).statut, "rapprochee")

    def test_bouton_valider_sures_seulement_onglets_sures_et_toutes(self):
        """Le bouton « Valider les lignes sûres » n'apparaît plus dans Non reconnues, À vérifier ni Déjà rapprochées."""
        self._octobre_regle()
        self.ligne("VIR DURAND", "840")
        self.ligne("VIR INCONNU", "12")
        for onglet in ("aucune", "a_verifier", "faites"):
            r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet={onglet}")
            self.assertNotContains(r, 'value="valider_sures"', msg_prefix=onglet)
            self.assertNotContains(r, 'id="form-sures"', msg_prefix=onglet)
        for onglet in ("sures", "toutes"):
            r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet={onglet}")
            self.assertContains(r, 'value="valider_sures"', msg_prefix=onglet)

    def test_ligne_sure_non_cochee_reste_a_traiter(self):
        self._octobre_regle()
        a = self.ligne("VIR DURAND", "840")
        Pret.objects.create(proprietaire=self.proprio, bien=self.bien, banque="Banque", reference="P123XY", montant=D("10000"),
                            taux=D("2"), duree_mois=120, date_premiere_echeance=date(2026, 1, 5))
        b = self.ligne("ECH PRET P123XY DU 05/11/26", "-92.01")
        self.assertEqual((self.proposer(a).certitude, self.proposer(b).certitude), (rapprochement.SURE, rapprochement.SURE))
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=sures",
                             {"action": "valider_sures", "choix": "1", "sures": [str(b.pk)]}, follow=True)
        self.assertContains(r, "1 ligne(s) sûre(s) validée(s)")
        self.assertEqual(LigneReleve.objects.get(pk=a.pk).statut, "a_traiter")

    def test_page_affiche_les_propositions(self):
        self.ligne("VIR JOHANNEL", "130")
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=a_verifier")
        self.assertContains(r, "Loyers 10/2026 + 11/2026")
        self.assertNotContains(r, "Trésorerie (2072)")  # pastille de la règle fiscale retirée du relevé (demande du 2026-12-14)

    def _gafsaoui_termine(self):
        b = self._bail("T1 bis", "Gafsaoui", D("700"), D("70"), 1)
        b.date_debut, b.date_fin, b.actif = date(2025, 7, 10), date(2026, 3, 20), False
        b.save()
        return b

    def test_bail_termine_aujourd_hui_mais_en_cours_a_la_date_du_virement(self):
        """Bail terminé en 2026 : un virement d'août 2025 est un loyer, pas une « avance (bail terminé) » ; payé en 700 + 70."""
        b = self._gafsaoui_termine()
        a = self.ligne("VIR INST Wided Gafsaoui", "700", date(2025, 8, 1))
        c = self.ligne("VIR INST Wided Gafsaoui", "70", date(2025, 8, 1))
        pa, pc = self.proposer(a), self.proposer(c)
        self.assertTrue(pa.titre.startswith("Loyer 08/2025 (en partie)"), pa.titre)
        self.assertIn("le loyer est complet", pa.pourquoi)
        self.assertNotIn("Avance", pc.titre)
        # validées l'une après l'autre avec les propositions affichées : un seul loyer d'août, payé
        rapprochement.appliquer(a, pa)
        rapprochement.appliquer(c, pc)
        e = Echeance.objects.get(bail=b, periode=date(2025, 8, 1))
        self.assertEqual(e.statut, Echeance.Statut.PAYE)

    def test_deuxieme_virement_reconnu_apres_le_premier(self):
        b = self._gafsaoui_termine()
        a = self.ligne("VIR INST Wided Gafsaoui", "700", date(2025, 8, 1))
        c = self.ligne("VIR INST Wided Gafsaoui", "70", date(2025, 8, 1))
        rapprochement.appliquer(a, self.proposer(a))
        p = self.proposer(c)
        self.assertEqual((p.titre.split(" :")[0], p.bail), ("Loyer 08/2025", b))

    def test_bail_termine_virement_apres_la_fin(self):
        self._gafsaoui_termine()
        p = self.proposer(self.ligne("VIR INST Wided Gafsaoui", "770", date(2026, 6, 1)))
        self.assertNotIn("Loyer", p.titre)

    def test_virement_avant_le_bail_pas_une_avance(self):
        """Locataire entré en 2026 sur un lot : ses virements de 2025 (autre logement) ne sont pas des avances sur ce bail."""
        b = self._bail("T1 bis", "Malguid-Auriel", D("700"), D("70"), 5)
        b.date_debut = date(2026, 3, 20)
        b.save()
        p = self.proposer(self.ligne("VIR INST M TRISTAN MALGUID A", "680", date(2025, 10, 6)))
        self.assertNotIn("Avance", p.titre)
        self.assertIn("Hors bail", p.titre)
        self.assertIn("ne commence que le 20/03/2026", p.pourquoi)
        self.assertEqual(p.parts, [])
        self.assertFalse(p.validable)  # on fait choisir le bail, rien n'est validé tel quel

    def test_virement_hors_bail_va_au_bail_du_meme_montant(self):
        """Nom reconnu sur un bail qui commence plus tard ; un autre bail (au nom du conjoint) attend 680 € ce mois-là : proposé."""
        b = self._bail("T1 bis", "Malguid-Auriel", D("700"), D("70"), 5)
        b.date_debut = date(2026, 3, 20)
        b.save()
        studio = self._bail("Studio", "Dupont", D("640"), D("40"), 5)
        studio.date_debut = date(2025, 1, 1)
        studio.save()
        p = self.proposer(self.ligne("VIR INST M TRISTAN MALGUID A", "680", date(2025, 10, 6)))
        self.assertEqual(p.bail, studio)
        self.assertEqual([e.periode for e, _ in p.parts], [date(2025, 10, 1)])  # loyer d'octobre, créé en validant
        self.assertIn("ne commence que le 20/03/2026", p.pourquoi)
        self.assertEqual(p.certitude, rapprochement.VERIFIER)

    def test_loyer_du_mois_a_creer_sur_si_nom_et_montant(self):
        """Bail saisi après coup : le loyer du mois du virement n'existe pas encore ; nom + montant exact = ligne sûre."""
        b = self._bail("T1 bis", "Gafsaoui", D("700"), D("70"), 1)
        b.date_debut = date(2025, 7, 10)
        b.save()
        l = self.ligne("VIR INST Wided Gafsaoui", "770", date(2025, 10, 1))
        p = self.proposer(l)
        self.assertEqual((p.titre.split(" :")[0], p.certitude), ("Loyer 10/2025", rapprochement.SURE))
        rapprochement.appliquer(l, p)
        self.assertEqual(Echeance.objects.get(bail=b, periode=date(2025, 10, 1)).statut, Echeance.Statut.PAYE)

    def test_ancien_bail_du_meme_locataire_prefere_a_son_bail_actif(self):
        """Le locataire a changé de logement : un virement d'avant le déménagement va sur l'ancien bail (terminé), pas le nouveau."""
        ancien = self._bail("Studio", "Malguid", D("640"), D("40"), 5)
        ancien.date_debut, ancien.date_fin, ancien.actif = date(2025, 1, 1), date(2026, 3, 19), False
        ancien.save()
        nouveau = Bail.objects.create(lot=Lot.objects.create(bien=self.bien, designation="T1 bis"), type=Bail.Type.NU,
                                      date_debut=date(2026, 3, 20), loyer_hc=D("700"), charges=D("70"), jour_echeance=5)
        nouveau.locataires.add(ancien.locataires.get())
        Echeance.generer_pour_mois(date(2025, 10, 1))
        p = self.proposer(self.ligne("VIR INST M TRISTAN MALGUID A", "680", date(2025, 10, 6)))
        self.assertEqual(p.bail, ancien)
        self.assertTrue(p.titre.startswith("Loyer 10/2025 :") and p.titre.endswith("Studio"), p.titre)


class RapprochementDepensesTests(Base):
    def test_echeance_de_pret(self):
        pret = Pret.objects.create(proprietaire=self.proprio, bien=self.bien, banque="Banque", reference="P123XY", montant=D("10000"),
                                   taux=D("2"), duree_mois=120, date_premiere_echeance=date(2026, 1, 5))
        p = self.proposer(self.ligne("ECH PRET P123XY DU 05/11/26", "-92.01"))
        self.assertEqual((p.nature, p.pret, p.certitude), ("pret", pret, rapprochement.SURE))
        e = pret.echeancier()[10]
        montant = -(e["mensualite"] + e["assurance"])
        p = self.proposer(self.ligne("PRLV ECHEANCE", str(montant), date(2026, 11, 6)))
        self.assertEqual(p.pret, pret)

    def test_facture_du_meme_montant_payee_a_la_date_du_releve(self):
        f = PieceComptable.objects.create(bien=self.bien, date=date(2026, 10, 28), fournisseur="EDF", montant=D("86.40"), ligne="6")
        l = self.ligne("PRLV SEPA EDF FACT 1045", "-86.40", date(2026, 11, 12))
        p = self.proposer(l)
        self.assertEqual((p.piece, p.certitude), (f, rapprochement.SURE))
        rapprochement.appliquer(l, p)
        f.refresh_from_db()
        self.assertEqual(f.date_paiement, date(2026, 11, 12))
        rapprochement.derapprocher(LigneReleve.objects.get())
        f.refresh_from_db()
        self.assertIsNone(f.date_paiement)

    def test_frais_bancaires_cree_une_depense(self):
        l = self.ligne("COMMISSIONS", "-12.30")
        p = self.proposer(l)
        self.assertEqual((p.nature, p.bien), ("depense", self.bien))
        rapprochement.appliquer(l, p)
        piece = PieceComptable.objects.get()
        self.assertEqual((piece.montant, piece.date_paiement, piece.ligne), (D("12.30"), date(2026, 11, 8), "6"))

    def test_rien_trouve(self):
        self.assertEqual(self.proposer(self.ligne("CB MAGASIN BRICOLAGE", "-54.90")).certitude, rapprochement.AUCUNE)



FACTURE_FICTIVE = ("PLOMBERIE DUPONT SARL\n12 rue des Artisans 69000 Lyon\nFacture n° 2026-118 du 02/11/2026\n"
                   "Remplacement chauffe-eau, travaux de réparation\nTotal TTC 154,00 €")


class JustificatifTests(Base):
    """📎 Joindre la pièce sur une sortie d'argent du relevé."""
    URL = "/loyers/releve-de-banque/"

    def setUp(self):
        super().setUp()
        import tempfile

        from django.test import override_settings

        self._dossier = tempfile.TemporaryDirectory()
        self._reglage = override_settings(PRIVE_ROOT=self._dossier.name)
        self._reglage.enable()

    def tearDown(self):
        self._reglage.disable()
        self._dossier.cleanup()
        super().tearDown()

    def pdf(self, contenu=b"%PDF-1.4 fictif"):
        return SimpleUploadedFile("facture-plombier.pdf", contenu, content_type="application/pdf")

    def joindre(self, ligne, fichier, **extra):
        return self.client.post(f"{self.URL}?compte={self.compte.pk}", {"action": "joindre", "ligne": ligne.pk, "piece": fichier, **extra},
                                follow=True)

    def test_ligne_non_reconnue_cree_la_depense_avec_la_piece_lue_dans_le_pdf(self):
        l = self.ligne("CB PLOMBERIE 0211", "-154.00", date(2026, 11, 9))
        with mock.patch("patrimoine.lecture_factures.texte_pdf", return_value=FACTURE_FICTIVE):
            r = self.joindre(l, self.pdf())
        self.assertContains(r, "Justificatif joint")
        piece = PieceComptable.objects.get()
        self.assertEqual((piece.montant, piece.fournisseur, piece.ligne), (D("154.00"), "PLOMBERIE DUPONT SARL", "9"))
        self.assertEqual((piece.date, piece.date_paiement), (date(2026, 11, 2), date(2026, 11, 9)))  # facture / paiement
        self.assertTrue(piece.fichier and piece.empreinte)
        l.refresh_from_db()
        self.assertEqual((l.statut, l.nature, l.piece, l.cree), ("rapprochee", "depense", piece, True))

    def test_photo_sans_lecture_garde_le_libelle_du_releve(self):
        l = self.ligne("CB BRICO DEPOT", "-37.50")
        self.joindre(l, SimpleUploadedFile("ticket.jpg", b"\xff\xd8 photo fictive", content_type="image/jpeg"))
        piece = PieceComptable.objects.get()
        self.assertEqual((piece.montant, piece.fournisseur, piece.date), (D("37.50"), "CB BRICO DEPOT", date(2026, 11, 8)))
        self.assertTrue(piece.fichier.name.endswith("ticket.jpg"))

    def test_ligne_deja_rapprochee_le_fichier_va_dans_sa_facture(self):
        f = PieceComptable.objects.create(bien=self.bien, date=date(2026, 10, 28), fournisseur="EDF", montant=D("86.40"), ligne="6")
        l = self.ligne("PRLV SEPA EDF FACT 1045", "-86.40", date(2026, 11, 12))
        rapprochement.appliquer(l, self.proposer(l))
        r = self.client.get(f"{self.URL}?compte={self.compte.pk}&onglet=faites")
        self.assertContains(r, "Sans justificatif")
        self.assertNotContains(r, "1 sortie sans justificatif")  # plus de phrase en haut du relevé : la pastille de la ligne suffit
        self.assertContains(r, "📎 Joindre la pièce")
        self.joindre(l, self.pdf())
        f.refresh_from_db()
        self.assertTrue(f.fichier)
        self.assertEqual(PieceComptable.objects.count(), 1)
        r = self.client.get(f"{self.URL}?compte={self.compte.pk}&onglet=faites")
        self.assertNotContains(r, "Sans justificatif")
        self.assertContains(r, "📄 pièce")

    def test_facture_proposee_rapprochee_avec_la_piece(self):
        f = PieceComptable.objects.create(bien=self.bien, date=date(2026, 10, 28), fournisseur="EDF", montant=D("86.40"), ligne="6")
        l = self.ligne("PRLV SEPA EDF FACT 1045", "-86.40", date(2026, 11, 12))
        self.joindre(l, self.pdf())
        f.refresh_from_db()
        l.refresh_from_db()
        self.assertEqual((l.piece, l.nature, f.date_paiement), (f, "facture", date(2026, 11, 12)))
        self.assertTrue(f.fichier)

    def test_meme_fichier_deja_importe_relie_sans_doublon(self):
        contenu = b"%PDF-1.4 facture deja importee"
        f = PieceComptable.objects.create(bien=self.bien, date=date(2026, 11, 2), fournisseur="Plombier", montant=D("154"), ligne="9",
                                          fichier=self.pdf(contenu))
        l = self.ligne("CB PLOMBERIE 0211", "-154.00")
        self.joindre(l, self.pdf(contenu))
        l.refresh_from_db()
        self.assertEqual((PieceComptable.objects.count(), l.piece, l.nature), (1, f, "facture"))

    def test_plusieurs_biens_il_faut_choisir_le_bien(self):
        autre = Bien.objects.create(proprietaire=self.proprio, nom="Les Roses", adresse="2 rue", code_postal="69000", ville="Lyon")
        l = self.ligne("CB BRICO DEPOT", "-37.50")
        r = self.joindre(l, self.pdf())
        self.assertContains(r, "choisissez le bien")
        self.assertFalse(PieceComptable.objects.exists())
        self.joindre(l, self.pdf(), bien=autre.pk)
        self.assertEqual(PieceComptable.objects.get().bien, autre)

    def test_pas_de_trombone_sur_les_entrees_ni_les_prets(self):
        entree = self.ligne("VIR DURAND JEAN", "840.00")
        self.assertFalse(rapprochement.peut_joindre(entree))
        r = self.joindre(entree, self.pdf())
        self.assertContains(r, "Pièce non jointe")
        pret = Pret.objects.create(proprietaire=self.proprio, bien=self.bien, banque="Banque", reference="P9", montant=D("10000"),
                                   taux=D("2"), duree_mois=120, date_premiere_echeance=date(2026, 1, 5))
        l = self.ligne("ECHEANCE PRET", "-505.90")
        rapprochement.appliquer(l, rapprochement.Proposition("pret", rapprochement.VERIFIER, "Prêt", pret=pret))
        self.assertFalse(rapprochement.peut_joindre(l))

    def test_derapprocher_une_depense_creee_avec_sa_piece(self):
        l = self.ligne("CB BRICO DEPOT", "-37.50")
        self.joindre(l, self.pdf())
        rapprochement.derapprocher(LigneReleve.objects.get())
        self.assertFalse(PieceComptable.objects.exists())


class ConciergerieJointeTests(TestCase):
    """📎 Une facture de conciergerie jointe à une sortie du relevé est éclatée d'après la facture."""
    URL = "/loyers/releve-de-banque/"

    def setUp(self):
        import tempfile

        from django.test import override_settings

        from .models import ParametresLCD, ReservationLCD

        self._dossier = tempfile.TemporaryDirectory()
        self._reglage = override_settings(PRIVE_ROOT=self._dossier.name)
        self._reglage.enable()
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.proprio = Proprietaire.objects.create(nom="Martin", type=Proprietaire.Type.NOM_PROPRE)
        self.bien = Bien.objects.create(proprietaire=self.proprio, nom="Studio du lac", adresse="1 rue", code_postal="69000", ville="Lyon",
                                        comptabilite="lmnp")
        self.lot = Lot.objects.create(bien=self.bien, designation="Studio", meuble=True, exploitation="courte")
        ParametresLCD.objects.create(lot=self.lot, menage_par_sejour=28, consommables_par_sejour=2, commission_gestion=20)
        ReservationLCD.objects.create(lot=self.lot, plateforme="airbnb", reference="HM1", arrivee=date(2026, 9, 4),
                                      depart=date(2026, 9, 6), montant_brut=D("113.14"))
        self.compte = CompteBancaire.objects.create(proprietaire=self.proprio, nom="Compte LMNP", banque="Banque fictive",
                                                    mode=CompteBancaire.Mode.RELEVE)

    def tearDown(self):
        self._reglage.disable()
        self._dossier.cleanup()

    def ligne(self, montant, jour=date(2026, 10, 8)):
        return LigneReleve.objects.create(compte=self.compte, date=jour, libelle="PRLV CONCIERGERIE EXEMPLE", montant=D(montant),
                                          empreinte=LigneReleve.calculer_empreinte(self.compte.pk, jour, D(montant), "x", 0))

    def joindre(self, ligne, texte):
        from .tests import FACTURE_CONCIERGERIE

        with mock.patch("patrimoine.lecture_factures.texte_pdf", return_value=texte or FACTURE_CONCIERGERIE):
            return self.client.post(f"{self.URL}?compte={self.compte.pk}",
                                    {"action": "joindre", "ligne": ligne.pk,
                                     "piece": SimpleUploadedFile("facture.pdf", b"%PDF-1.4 conciergerie fictive", content_type="application/pdf")})

    def test_facture_lue_eclatee_en_commission_menage_consommables(self):
        l = self.ligne("-180.43")
        r = self.joindre(l, None)
        piece = PieceComptable.objects.get(piece_mere__isnull=True)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.url.startswith(f"/comptabilite/conciergerie/{piece.pk}/"), r.url)  # rapport de contrôle
        self.assertEqual((piece.rubrique, piece.montant, piece.date, piece.mois_concerne), ("commission", D("90.43"), date(2026, 10, 5), date(2026, 9, 1)))
        self.assertEqual(piece.fournisseur, "Conciergerie Exemple")
        self.assertTrue(piece.fichier)
        parts = {p.rubrique: p.montant for p in piece.parts.all()}
        self.assertEqual(parts, {"menage": D("84.00"), "consommables": D("6.00")})
        self.assertEqual(sum(p.montant for p in piece.facture_complete), D("180.43"))  # = la sortie du relevé
        self.assertTrue(all(p.date_paiement == date(2026, 10, 8) for p in piece.facture_complete))
        l.refresh_from_db()
        self.assertEqual((l.statut, l.piece), ("rapprochee", piece))
        from .tests import FACTURE_CONCIERGERIE

        with mock.patch("patrimoine.lecture_factures.texte_pdf", return_value=FACTURE_CONCIERGERIE):
            controle = self.client.get(r.url)
        self.assertContains(controle, "Ménage : 84,00")
        rapprochement.derapprocher(l)  # remettre la ligne à traiter supprime la dépense et ses parts
        self.assertFalse(PieceComptable.objects.exists())

    def test_facture_deja_importee_reconnue_a_son_total(self):
        """La facture importée et répartie (commission + ménage + consommables) est proposée pour le virement de son total."""
        from . import conciergerie
        from .tests import FACTURE_CONCIERGERIE

        principale = conciergerie.enregistrer(self.lot, SimpleUploadedFile("f.pdf", b"%PDF-1.4 x"), FACTURE_CONCIERGERIE)
        self.assertEqual(principale.parts.count(), 2)
        l = self.ligne("-180.43")
        p = rapprochement.proposer(l, rapprochement.Contexte(self.compte))
        self.assertEqual((p.nature, p.piece, p.certitude), ("facture", principale, rapprochement.SURE))  # « CONCIERGERIE » dans le libellé
        self.assertIn("180,43", p.titre)
        self.assertEqual(rapprochement.controles(l, p, rapprochement.Contexte(self.compte)), [])
        rapprochement.appliquer(l, p)
        self.assertEqual({x.date_paiement for x in PieceComptable.objects.all()}, {date(2026, 10, 8)})
        rapprochement.derapprocher(LigneReleve.objects.get())
        self.assertEqual({x.date_paiement for x in PieceComptable.objects.all()}, {None})
        # facture enregistrée avant le lien piece_mere : ménage et consommables reliés par leur note seulement
        PieceComptable.objects.filter(piece_mere=principale).update(piece_mere=None)
        p = rapprochement.proposer(l, rapprochement.Contexte(self.compte))
        self.assertEqual((p.nature, p.piece), ("facture", principale))
        rapprochement.appliquer(l, p)
        self.assertEqual({x.date_paiement for x in PieceComptable.objects.all()}, {date(2026, 10, 8)})

    def test_total_different_de_la_sortie_laisse_a_repartir(self):
        l = self.ligne("-200.00")
        r = self.joindre(l, None)
        piece = PieceComptable.objects.get()
        self.assertEqual((piece.rubrique, piece.montant, piece.preremplie), ("commission", D("200.00"), True))
        self.assertTrue(r.url.startswith(f"/admin/patrimoine/piececomptable/{piece.pk}/scinder/"), r.url)
        page = self.client.get(r.url)
        self.assertContains(page, "Proposition pour septembre 2026")  # estimation d'après les paramètres du logement

    def test_autre_facture_reste_une_seule_depense(self):
        l = self.ligne("-154.00")
        r = self.joindre(l, FACTURE_FICTIVE)
        self.assertEqual(PieceComptable.objects.count(), 1)
        self.assertTrue(r.url.startswith(f"{self.URL}?compte={self.compte.pk}"), r.url)  # retour au relevé, pas de contrôle


class TresorerieTests(Base):
    def test_apport_et_remboursement_associe_aller_retour(self):
        a = self.ligne("VIR M MARTIN PAUL RENFLOUEMENT", "1000", date(2026, 11, 2))
        b = self.ligne("VIR VERS MARTIN PAUL", "-1000", date(2026, 11, 20))
        for l in (a, b):
            p = self.proposer(l)
            self.assertEqual((p.nature, p.certitude), ("tresorerie", rapprochement.SURE))
            rapprochement.appliquer(l, p)
        self.assertEqual(rapprochement.allers_retours([a, b])[a.pk], b)
        cc = rapprochement.comptes_courants(self.proprio)
        self.assertEqual((cc[0]["apports"], cc[0]["remboursements"], cc[0]["solde"]), (D("1000"), D("1000"), D("0")))
        self.assertFalse(Versement.objects.exists())
        self.assertFalse(PieceComptable.objects.exists())  # ni recette ni charge

    def test_virement_entre_mes_comptes(self):
        autre = CompteBancaire.objects.create(proprietaire=self.proprio, nom="Livret SCI")
        self.ligne("VIR VERS LIVRET", "500", compte=autre)
        p = self.proposer(self.ligne("VIR LIVRET", "-500"))
        self.assertEqual((p.nature, p.compte_lie), ("virement", autre))  # même titulaire : virement entre comptes, pas un associé
        self.assertIn("Livret SCI", p.titre)

    def test_regle_apprise(self):
        l = self.ligne("VIR SEPA K GARAGE", "65")
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                             {"action": "choisir", "ligne": l.pk, "nature": "loyer", "bail": self.garage.pk, "retenir": "1", "motif": "K GARAGE"})
        self.assertEqual(r.status_code, 302)
        regle = RegleRapprochement.objects.get()
        self.assertEqual((regle.motif, regle.bail), ("K GARAGE", self.garage))
        p = self.proposer(self.ligne("VIR SEPA K GARAGE DEC", "65", date(2026, 12, 2)))
        self.assertEqual((p.bail, p.certitude), (self.garage, rapprochement.SURE))
        self.assertIn("règle apprise", p.pourquoi)


class RegleFiscaleTests(Base):
    def test_trois_logiques(self):
        self.assertEqual(self.compte.logique_fiscale, CompteBancaire.TRESORERIE_2072)
        cas = [(Proprietaire.Type.NOM_PROPRE, "", CompteBancaire.TRESORERIE_2044),
               (Proprietaire.Type.NOM_PROPRE, Bien.RegimeFiscal.LMNP, CompteBancaire.ENGAGEMENT_BIC),
               (Proprietaire.Type.SARL_FAMILLE, "", CompteBancaire.ENGAGEMENT_BIC),
               (Proprietaire.Type.SCI_IS, "", CompteBancaire.ENGAGEMENT_IS)]
        for type_, regime, attendu in cas:
            p = Proprietaire.objects.create(nom=f"P {type_} {regime}", type=type_)
            if regime:
                Bien.objects.create(proprietaire=p, nom="B", adresse="x", code_postal="1", ville="y", regime_fiscal=regime)
            self.assertEqual(CompteBancaire.objects.create(proprietaire=p, nom="c").logique_fiscale, attendu, (type_, regime))

    def test_fin_d_exercice_engagement(self):
        self.proprio.type = Proprietaire.Type.SCI_IS
        self.proprio.save()
        l = self.ligne("VIR DURAND", "840", date(2027, 1, 3))  # loyer reçu en janvier
        rapprochement.appliquer(l, rapprochement._loyer_du_bail(l, self.bail, True))
        PieceComptable.objects.create(bien=self.bien, date=date(2026, 12, 20), date_paiement=date(2027, 1, 10), fournisseur="Plombier",
                                      montant=D("300"), rubrique="autre")
        fin = rapprochement.fin_exercice(self.proprio, 2026)
        self.assertEqual(fin["total_creances"], D("840") * 2 + D("65") * 2)  # rien reçu avant le 31/12
        self.assertEqual(fin["total_dettes"], D("300"))
        with mock.patch("django.utils.timezone.localdate", return_value=date(2027, 2, 1)):
            r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&annee=2026")
        self.assertNotContains(r, "Au 31/12/2026")  # bloc « à recevoir et à payer » retiré du relevé (demande du 2026-12-14)


class PlusieursComptesTests(Base):
    """Un même propriétaire, deux comptes : chacun ne rapproche que les biens qui lui sont rattachés."""

    def setUp(self):
        super().setUp()
        self.bien2 = Bien.objects.create(proprietaire=self.proprio, nom="Les Roses", adresse="2 rue", code_postal="69000", ville="Lyon")
        b = Bail.objects.create(lot=Lot.objects.create(bien=self.bien2, designation="Maison"), type=Bail.Type.NU, date_debut=date(2026, 1, 1),
                                loyer_hc=D("950"), charges=D("0"), jour_echeance=3)
        b.locataires.add(Locataire.objects.create(nom="Bernardin", prenom="Luc"))
        self.bail2 = b
        Echeance.generer_pour_mois(date(2026, 11, 1))
        self.compte2 = CompteBancaire.objects.create(proprietaire=self.proprio, nom="Compte Roses", mode=CompteBancaire.Mode.RELEVE)
        self.compte2.biens.add(self.bien2)
        self.compte.biens.add(self.bien)

    def test_sans_bien_coche_tous_les_biens(self):
        self.compte.biens.clear()
        self.assertTrue(self.compte.tous_les_biens)
        self.assertEqual(set(self.compte.biens_geres()), {self.bien, self.bien2})

    def test_loyer_limite_aux_biens_du_compte(self):
        ctx = rapprochement.Contexte(self.compte)
        self.assertNotIn(self.bail2, ctx.baux)
        self.assertEqual(ctx.biens, [self.bien])
        p = rapprochement.proposer(self.ligne("VIR BERNARDIN LUC LOYER", "950"), ctx)
        self.assertNotEqual(p.nature, "loyer")  # loyer des Roses : pas sur le compte des Lilas
        p = rapprochement.proposer(self.ligne("VIR BERNARDIN LUC LOYER", "950", compte=self.compte2), rapprochement.Contexte(self.compte2))
        self.assertEqual(p.nature, "loyer")
        self.assertEqual(p.bail, self.bail2)

    def test_facture_et_pret_limites(self):
        f1 = PieceComptable.objects.create(bien=self.bien, fournisseur="Plombier Lilas", montant=D("120"), date=date(2026, 11, 2))
        f2 = PieceComptable.objects.create(bien=self.bien2, fournisseur="Plombier Roses", montant=D("120"), date=date(2026, 11, 2))
        pret_roses = Pret.objects.create(proprietaire=self.proprio, bien=self.bien2, banque="Banque", reference="R1", montant=D("100000"),
                                         taux=D("2"), duree_mois=240, date_premiere_echeance=date(2025, 1, 5))
        pret_general = Pret.objects.create(proprietaire=self.proprio, banque="Banque", reference="T1", montant=D("10000"),
                                           taux=D("2"), duree_mois=60, date_premiere_echeance=date(2025, 1, 5))
        ctx = rapprochement.Contexte(self.compte)
        self.assertEqual(ctx.pieces, [f1])
        self.assertEqual(set(ctx.prets), {pret_general})
        ctx2 = rapprochement.Contexte(self.compte2)
        self.assertEqual(ctx2.pieces, [f2])
        self.assertEqual(set(ctx2.prets), {pret_roses, pret_general})

    def test_reglages_refusent_un_bien_d_un_autre_titulaire(self):
        autre = Proprietaire.objects.create(nom="M. Autre")
        bien_autre = Bien.objects.create(proprietaire=autre, nom="Ailleurs", adresse="3 rue", code_postal="69000", ville="Lyon")
        url = f"/admin/patrimoine/comptebancaire/{self.compte2.pk}/change/"
        r = self.client.get(url)
        self.assertContains(r, "biens gérés sur ce compte")
        self.assertContains(r, f'name="biens" value="{self.bien2.pk}"')
        self.assertNotContains(r, f'name="biens" value="{bien_autre.pk}"')
        donnees = {"proprietaire": self.proprio.pk, "nom": "Compte Roses", "mode": "releve", "biens": [self.bien2.pk, bien_autre.pk],
                   "actif": "on", "regles-TOTAL_FORMS": 0, "regles-INITIAL_FORMS": 0}
        r = self.client.post(url, donnees)
        self.assertEqual(r.status_code, 200)  # refusé : formulaire réaffiché
        donnees["biens"] = [self.bien.pk, self.bien2.pk]
        r = self.client.post(url, donnees)
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["adminform"].form.errors)
        self.assertEqual(set(self.compte2.biens.all()), {self.bien, self.bien2})

    def test_biens_du_compte_compacts_par_proprietaire(self):
        autre = Proprietaire.objects.create(nom="SCI Autre")
        Bien.objects.create(proprietaire=autre, nom="Chasselay", adresse="3 rue", code_postal="69380", ville="Chasselay")
        Bien.objects.create(proprietaire=autre, nom="Immeuble Pontcharra", adresse="4 rue", code_postal="69490", ville="Pontcharra sur turdine")
        r = self.client.get("/admin/patrimoine/comptebancaire/add/")
        self.assertContains(r, f'class="bc-groupe" data-proprietaire="{autre.pk}"')
        self.assertContains(r, f'class="bc-groupe" data-proprietaire="{self.proprio.pk}"')
        self.assertContains(r, "<span>Chasselay</span></label>", html=False)  # ville identique au nom : pas répétée
        self.assertContains(r, "<span>Immeuble Pontcharra</span> <small>Pontcharra sur turdine</small>")
        self.assertNotContains(r, "– SCI Autre</label>")  # le propriétaire est dans le titre du bloc, plus sur chaque ligne
        self.assertContains(r, "Tout cocher")
        self.assertContains(r, "biens_du_compte.js")

    def test_liste_et_releve_montrent_les_biens(self):
        r = self.client.get("/admin/patrimoine/comptebancaire/")
        self.assertContains(r, "Les Roses")
        self.compte.biens.clear()
        self.assertContains(self.client.get("/admin/patrimoine/comptebancaire/"), "Tous ses biens")
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte2.pk}")
        self.assertContains(r, "<span>Les Roses</span>")  # biens en puces dans le bandeau du compte
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}")
        self.assertContains(r, "Tous les biens de SCI Lilas")


class ModesSurAccueilCompta(Base):
    """« Ma comptabilité » : menu et fil d'Ariane renommés, plus de sous-lien par dossier dans le menu ; le choix saisie /
    relevé de banque se règle depuis le bouton « Paramètres » de chaque carte de dossier."""

    def setUp(self):
        super().setUp()
        self.autre = CompteBancaire.objects.create(proprietaire=self.proprio, nom="Compte Roses", mode=CompteBancaire.Mode.SAISIE)
        from . import dossiers

        self.code = next(d["code"] for d in dossiers.tous() if d["proprietaire"] == self.proprio)

    def test_menu_et_titre_ma_comptabilite(self):
        from .templatetags.tableau_bord import _menu

        groupes = dict(_menu())
        self.assertIn("Ma comptabilité", groupes)
        self.assertNotIn("Comptabilité", groupes)
        r = self.client.get("/comptabilite/")
        self.assertContains(r, "<h1>Ma comptabilité</h1>", html=True)
        self.assertContains(r, "› Ma comptabilité</div>")
        r = self.client.get("/comptabilite/declarations/")
        self.assertContains(r, ">Ma comptabilité</a> › Déclarations")

    def test_plus_de_sous_menu_par_dossier(self):
        from .templatetags.tableau_bord import _menu

        dossiers_menu = next(l for l in dict(_menu())["Ma comptabilité"] if l[0] == "dossiers")
        self.assertEqual([s[0] for s in dossiers_menu[4]], ["Toutes les déclarations", "Ma déclaration de revenus",
                                                          "Revue des comptes", "Juridique"])

    def page(self):
        return f"/comptabilite/dossier/{self.code}/"

    def test_parametres_dans_l_etape_tresorerie_du_dossier(self):
        self.assertNotIn("⚙️", self.client.get("/comptabilite/").content.decode())  # Mes dossiers : les tuiles seulement
        page = self.client.get(self.page()).content.decode()
        self.assertIn("⚙️ Suivi et soldes des comptes", page)
        etape = page[page.index('id="etape-tresorerie"'):]
        etape = etape[:etape.index('class="pc-actions"')]
        for texte in ("Compte SCI", "Compte Roses", f'name="mode_{self.compte.pk}" value="releve" checked',
                      f'name="mode_{self.autre.pk}" value="saisie" checked', f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                      "/loyers/encaisser-le-mois/"):
            self.assertIn(texte, etape)

    def test_changer_un_compte_revient_sur_le_dossier(self):
        r = self.client.post("/comptabilite/modes-des-comptes/", {f"mode_{self.compte.pk}": "releve", f"mode_{self.autre.pk}": "releve",
                                                                  "retour": self.code})
        self.assertRedirects(r, f"/comptabilite/dossier/{self.code}/?ouvert=comptes#etape-tresorerie", fetch_redirect_response=False)
        self.autre.refresh_from_db()
        self.assertEqual(self.autre.mode, "releve")
        r = self.client.get(r.url)
        self.assertContains(r, "Compte Roses : suivi par le relevé de banque")
        self.assertContains(r, '<details class="param-d" open>')

    def test_repasser_en_saisie_previent_des_lignes_a_traiter(self):
        self.ligne("VIR DURAND", "840")
        r = self.client.post("/comptabilite/modes-des-comptes/", {f"mode_{self.compte.pk}": "saisie"}, follow=True)
        self.assertContains(r, "Compte SCI : suivi en saisie")
        self.assertContains(r, "1 ligne(s) du relevé restent à traiter")
        self.assertEqual(LigneReleve.objects.count(), 1)  # rien n'est effacé

    def test_paiement_saisi_puis_mode_releve_sans_doublon(self):
        """Changement en cours d'année : un loyer encaissé à la main est retrouvé dans le relevé et relié, sans doublon."""
        self.compte.mode = CompteBancaire.Mode.SAISIE
        self.compte.save()
        v = Versement.objects.create(bail=self.bail, date=date(2026, 11, 5), montant=D("840"), mode="virement")
        self.client.post("/comptabilite/modes-des-comptes/", {f"mode_{self.compte.pk}": "releve"})
        ligne = self.ligne("VIR DURAND JEAN", "840", jour=date(2026, 11, 6))
        p = rapprochement.proposer(ligne, rapprochement.Contexte(self.compte))
        self.assertEqual(p.versement, v)
        rapprochement.appliquer(ligne, p)
        self.assertEqual(Versement.objects.filter(bail=self.bail, annule=False).count(), 1)

    def test_valeur_inconnue_ignoree_et_compte_inactif_intouche(self):
        inactif = CompteBancaire.objects.create(proprietaire=self.proprio, nom="Ancien", actif=False)
        self.client.post("/comptabilite/modes-des-comptes/", {"tous": "releve"})
        inactif.refresh_from_db()
        self.assertEqual(inactif.mode, "saisie")
        self.client.post("/comptabilite/modes-des-comptes/", {f"mode_{self.autre.pk}": "n'importe quoi"})
        self.autre.refresh_from_db()
        self.assertEqual(self.autre.mode, "releve")

    def test_sans_compte_tout_en_saisie(self):
        LigneReleve.objects.all().delete()
        CompteBancaire.objects.all().delete()
        r = self.client.get(self.page())
        self.assertContains(r, "Aucun compte bancaire suivi pour ce dossier")
        self.assertContains(r, "Ajouter un compte bancaire")

    def test_consultation_seule_ne_peut_pas_changer(self):
        from . import droits

        u = User.objects.create_user("lecteur", "l@l.fr", "x", is_staff=True)
        droits.appliquer(u, {"loyers": droits.CONSULTATION, "compta": droits.CONSULTATION})
        self.client.force_login(u)
        r = self.client.get(self.page())
        self.assertContains(r, "⚙️ Suivi et soldes des comptes")
        self.assertNotContains(r, f'name="mode_{self.compte.pk}"')
        self.assertNotContains(r, "Valider l'étape")  # consultation : pas de validation des étapes
        r = self.client.post("/comptabilite/modes-des-comptes/", {"tous": "saisie"})
        self.assertEqual(r.status_code, 403)

    def _compte_d_un_autre_dossier(self):
        sci = Proprietaire.objects.create(nom="SCI Tulipes", type=Proprietaire.Type.SCI_IR)
        Bien.objects.create(proprietaire=sci, nom="Les Tulipes", adresse="2 rue", code_postal="69000", ville="Lyon")
        return CompteBancaire.objects.create(proprietaire=sci, nom="Compte Tulipes", mode=CompteBancaire.Mode.RELEVE)

    def test_bouton_comptes_bancaires_ouvre_la_liste_filtree_sur_le_dossier(self):
        ailleurs = self._compte_d_un_autre_dossier()
        page = self.client.get(self.page()).content.decode()
        lien = f"/admin/patrimoine/comptebancaire/?dossier={self.code}"
        self.assertIn(f'href="{lien}">🏦 Comptes bancaires du dossier</a>', page)
        r = self.client.get(lien)
        noms = [c.nom for c in r.context["cl"].result_list]
        self.assertEqual(sorted(noms), ["Compte Roses", "Compte SCI"])
        self.assertNotIn(ailleurs.nom, noms)
        self.assertEqual(len(self.client.get("/admin/patrimoine/comptebancaire/").context["cl"].result_list), 3)

    def test_bouton_releve_ouvre_le_releve_filtre_sur_le_dossier(self):
        ailleurs = self._compte_d_un_autre_dossier()
        page = self.client.get(self.page()).content.decode()
        self.assertIn(f"/loyers/releve-de-banque/?dossier={self.code}&amp;an=", page)
        r = self.client.get(f"/loyers/releve-de-banque/?dossier={self.code}")
        self.assertEqual({c.pk for c in r.context["comptes"]}, {self.compte.pk, self.autre.pk})
        self.assertContains(r, "Comptes du dossier")
        # la navigation dans le relevé (?compte=) garde le filtre
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.autre.pk}&onglet=faites")
        self.assertEqual({c.pk for c in r.context["comptes"]}, {self.compte.pk, self.autre.pk})
        # le compte d'un autre dossier (virement) et le menu (sans paramètre) montrent tous les comptes
        r = self.client.get(f"/loyers/releve-de-banque/?compte={ailleurs.pk}")
        self.assertEqual(len(r.context["comptes"]), 3)
        self.client.get(f"/loyers/releve-de-banque/?dossier={self.code}")
        r = self.client.get("/loyers/releve-de-banque/")
        self.assertEqual(len(r.context["comptes"]), 3)
        self.assertNotContains(r, "Comptes du dossier")
        self.client.get(f"/loyers/releve-de-banque/?dossier={self.code}")
        self.assertEqual(len(self.client.get("/loyers/releve-de-banque/?dossier=tous").context["comptes"]), 3)
        self.compte.refresh_from_db()
        self.assertEqual(self.compte.mode, "releve")


class DepotGarantieTests(Base):
    """Dépôt de garantie encaissé ou rendu : relié au suivi des dépôts du bail, jamais compté comme loyer ni charge."""

    def setUp(self):
        super().setUp()
        self.bail.depot_garantie = D("800")
        self.bail.save()

    def test_remboursement_de_caution_propose_et_valide(self):
        l = self.ligne("VIR INST RBT CAUTION DURAND APT", "-800.00")
        p = self.proposer(l)
        self.assertEqual((p.nature, p.certitude, p.bail), ("depot", rapprochement.SURE, self.bail))
        self.assertIn("rendu", p.titre)
        rapprochement.appliquer(l, p)
        m = MouvementDepot.objects.get()
        self.assertEqual((m.bail, m.type, m.montant, m.date), (self.bail, MouvementDepot.Type.RESTITUTION, D("800.00"), l.date))
        self.assertFalse(Versement.objects.exists())
        self.assertFalse(PieceComptable.objects.exists())  # ni loyer, ni dépense : hors déclarations
        rapprochement.derapprocher(l)
        self.assertFalse(MouvementDepot.objects.exists())
        l.refresh_from_db()
        self.assertEqual((l.statut, l.nature, l.mouvement_depot), (LigneReleve.Statut.A_TRAITER, "", None))

    def test_encaissement_de_depot_pas_un_loyer(self):
        l = self.ligne("VIR DURAND DEPOT DE GARANTIE", "800.00")
        p = self.proposer(l)
        self.assertEqual((p.nature, p.bail), ("depot", self.bail))
        rapprochement.appliquer(l, p)
        self.assertEqual(MouvementDepot.objects.get().type, MouvementDepot.Type.ENCAISSEMENT)
        self.assertFalse(Versement.objects.exists())

    def test_depot_deja_saisi_relie_sans_doublon(self):
        deja = MouvementDepot.objects.create(bail=self.bail, date=date(2026, 11, 2), montant=D("800"))
        l = self.ligne("VIR CAUTION DURAND", "800.00")
        rapprochement.appliquer(l, self.proposer(l))
        self.assertEqual(MouvementDepot.objects.count(), 1)
        l.refresh_from_db()
        self.assertEqual((l.mouvement_depot, l.cree), (deja, False))
        rapprochement.derapprocher(l)
        self.assertTrue(MouvementDepot.objects.filter(pk=deja.pk).exists())  # saisi à la main : gardé

    def test_choix_manuel_et_regle_retenue(self):
        l = self.ligne("VIR INST RBT VH5", "-120.00")
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                             {"action": "choisir", "ligne": l.pk, "nature": "depot", "bail": self.garage.pk, "retenir": "1", "motif": "RBT VH5"},
                             follow=True)
        self.assertEqual(r.status_code, 200)
        m = MouvementDepot.objects.get()
        self.assertEqual((m.bail, m.type), (self.garage, MouvementDepot.Type.RESTITUTION))
        regle = RegleRapprochement.objects.get()
        self.assertEqual((regle.action, regle.bail), (RegleRapprochement.Action.DEPOT, self.garage))
        autre = self.ligne("VIR INST RBT VH5 SOLDE", "-30.00", jour=date(2026, 11, 20))
        p = self.proposer(autre)
        self.assertEqual((p.nature, p.bail, p.certitude), ("depot", self.garage, rapprochement.SURE))

    def test_option_dans_le_choix(self):
        self.ligne("VIR INST RBT XYZ", "-700.00")
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=aucune")
        self.assertContains(r, "un dépôt de garantie rendu au locataire")


class RubriquesFinancieresTests(Base):
    """Rubriques « Intérêts débiteurs » (charges financières) et « Produits financiers » (intérêts reçus)."""

    def setUp(self):
        super().setUp()
        Bien.objects.filter(pk=self.bien.pk).update(comptabilite="societe")
        self.bien.refresh_from_db()

    def test_agios_et_interets_recus_sur_le_releve(self):
        from . import compta

        agios = self.ligne("INTERETS DEBITEURS 3EME TRIM", "-18.40", date(2026, 10, 1))
        p = self.proposer(agios)
        self.assertEqual((p.nature, p.rubrique, p.bien), ("depense", "interets_debit", self.bien))
        rapprochement.appliquer(agios, p)
        self.assertEqual(PieceComptable.objects.get().get_rubrique_display(), "Intérêts débiteurs")
        recus = self.ligne("INTERETS CREDITEURS 2026", "12.30", date(2026, 10, 2))
        p = self.proposer(recus)
        self.assertEqual((p.nature, p.rubrique), ("avoir", "produits_fin"))
        rapprochement.appliquer(recus, p)
        produit = PieceComptable.objects.get(rubrique="produits_fin")
        self.assertEqual((produit.montant, produit.get_rubrique_display()), (D("12.30"), "Produits financiers"))
        d = compta.detail_bien(self.bien, 2026, 12)
        self.assertEqual(d["produits_fin"][10]["montant"], D("-12.30"))  # vient en déduction des charges
        self.assertEqual(d["interets_debit"][10]["montant"], D("18.40"))
        self.assertIn("Charges financières", [g for g, _ in PieceComptable.RUBRIQUES])
        self.assertIn("Produits financiers", [g for g, _ in PieceComptable.RUBRIQUES])

    def test_compte_en_revenus_fonciers_interets_ignores(self):
        Bien.objects.filter(pk=self.bien.pk).update(comptabilite="foncier")
        self.assertEqual(self.proposer(self.ligne("INTERETS CREDITEURS 2026", "12.30")).nature, "ignore")


class ReversementConciergerieTests(Base):
    """Entrée « CONCIERGERIE … » : découpage brut / commission / ménages / autres frais, alerte si l'écart dépasse 1 €."""
    URL = "/loyers/releve-de-banque/"

    def setUp(self):
        super().setUp()
        from .models import ParametresLCD, ReservationLCD

        Bien.objects.filter(pk=self.bien.pk).update(comptabilite="societe")
        self.lot = Lot.objects.create(bien=self.bien, designation="Studio", meuble=True, exploitation="courte")
        ParametresLCD.objects.create(lot=self.lot, menage_par_sejour=28, consommables_par_sejour=2, commission_gestion=20)
        for ref, arrivee, brut in (("HM1", date(2026, 10, 3), "300"), ("HM2", date(2026, 10, 17), "200")):
            ReservationLCD.objects.create(lot=self.lot, plateforme="airbnb", reference=ref, arrivee=arrivee,
                                          depart=arrivee.replace(day=arrivee.day + 2), montant_brut=D(brut))

    def test_sans_facture_proposition_et_creation(self):
        from .models import ReservationLCD

        essai = self.ligne("VIR CONCIERGERIE EXEMPLE", "1.00", date(2026, 11, 6))
        r = self.proposer(essai).repartition
        self.assertEqual((r["brut"], r["menage"], r["autres"]), (D("500.00"), D("56.00"), D("4.00")))
        net = r["brut"] - r["commission"] - r["menage"] - r["autres"]
        essai.delete()
        l = self.ligne("VIR CONCIERGERIE EXEMPLE", str(net), date(2026, 11, 6))
        p = self.proposer(l)
        self.assertEqual((p.nature, p.lot, p.mois), ("conciergerie", self.lot, date(2026, 10, 1)))
        self.assertNotIn("écart", p.titre)
        self.assertEqual(rapprochement.controles(l, p, rapprochement.Contexte(self.compte)), [])
        rapprochement.appliquer(l, p)
        self.assertEqual(ReservationLCD.objects.filter(ligne_releve=l).count(), 2)  # le brut : les réservations du mois
        commission = PieceComptable.objects.get(piece_mere=None)
        self.assertEqual((commission.rubrique, commission.montant, commission.mois_concerne), ("commission", r["commission"], date(2026, 10, 1)))
        self.assertEqual({x.rubrique: x.montant for x in commission.parts.all()}, {"menage": D("56.00"), "autre": D("4.00")})
        rapprochement.derapprocher(LigneReleve.objects.get(pk=l.pk))
        self.assertFalse(PieceComptable.objects.exists())
        self.assertEqual(ReservationLCD.objects.filter(ligne_releve__isnull=False).count(), 0)

    def test_facture_du_mois_et_alerte_ecart(self):
        facture = PieceComptable.objects.create(bien=self.bien, rubrique="commission", montant=D("90.00"), fournisseur="Conciergerie",
                                                mois_concerne=date(2026, 10, 1), date=date(2026, 11, 2))
        PieceComptable.objects.create(bien=self.bien, piece_mere=facture, rubrique="menage", montant=D("56.00"), mois_concerne=date(2026, 10, 1))
        PieceComptable.objects.create(bien=self.bien, piece_mere=facture, rubrique="consommables", montant=D("4.00"), mois_concerne=date(2026, 10, 1))
        l = self.ligne("VIR CONCIERGERIE EXEMPLE", "330.00", date(2026, 11, 6))  # 500 − 90 − 56 − 4 = 350 : 20 € d'écart
        p = self.proposer(l)
        self.assertEqual((p.facture, p.repartition["commission"], p.repartition["autres"]), (facture, D("90.00"), D("4.00")))
        self.assertIn("écart", p.titre)
        alertes = rapprochement.controles(l, p, rapprochement.Contexte(self.compte))
        self.assertTrue(alertes and "écart 20,00" in alertes[0].replace("\u202f", " "), alertes)
        r = self.client.post(f"{self.URL}?compte={self.compte.pk}", {"action": "valider", "ligne": l.pk}, follow=True)
        self.assertContains(r, "écart")
        self.assertEqual({x.date_paiement for x in PieceComptable.objects.all()}, {date(2026, 11, 6)})  # facture payée, rien de créé
        self.assertEqual(PieceComptable.objects.count(), 3)

    def test_reversement_dans_l_etat_des_loyers_encaisses(self):
        """État des loyers encaissés : le logement en courte durée affiche le montant versé par la conciergerie."""
        from .etats import loyers_encaisses
        from .models import ReservationLCD

        l = self.ligne("VIR CONCIERGERIE EXEMPLE", "330.00", date(2026, 11, 6))
        rapprochement.appliquer(l, self.proposer(l))

        def ligne_lot(etat):
            return next(x for bp in etat["proprietaires"] for bb in bp["biens"] for x in bb["lots"] if x["lot"] == self.lot)

        encaisse = ligne_lot(loyers_encaisses(2026))
        self.assertTrue(encaisse["lcd"])
        self.assertEqual((encaisse["mois"][10], encaisse["total"], encaisse["loyers_hc"], encaisse["charges"]),
                         (D("330.00"), D("330.00"), D("330.00"), 0))  # au mois du virement (novembre), montant reçu
        regle = ligne_lot(loyers_encaisses(2026, vue="regles"))
        self.assertEqual((regle["mois"][9], regle["mois"][10]), (D("330.00"), 0))  # vue « loyers réglés » : mois des séjours
        self.assertEqual(loyers_encaisses(2026, proprietaire=Proprietaire.objects.create(nom="Autre"))["total"]["total"], 0)
        page = self.client.get("/etats/loyers-encaisses/", {"annee": 2026}).content.decode()
        self.assertIn("courte durée</span>", page)
        self.assertIn("330,00", page.replace("\u202f", " ").replace("\xa0", " "))
        r = self.client.get("/etats/loyers-encaisses/detail/", {"lot": self.lot.pk, "annee": 2026, "mois": 11})
        self.assertTrue(r.url.startswith("/admin/patrimoine/reservationlcd/?id__in="), r.url)  # clic : les séjours versés
        self.assertEqual(self.client.get(r.url).status_code, 200)
        # remise à traiter : l'argent est bien arrivé sur le compte, le montant reste (une seule fois)
        rapprochement.derapprocher(LigneReleve.objects.get(pk=l.pk))
        self.assertEqual(loyers_encaisses(2026)["total"]["total"], D("330.00"))
        self.assertFalse(ReservationLCD.objects.filter(ligne_releve__isnull=False).exists())

    def test_entree_conciergerie_pas_encore_validee_comptee(self):
        """Chasselay : ce qui arrive de la conciergerie sur le compte compte dans l'état, même pas encore validé."""
        from .etats import loyers_encaisses

        a_traiter = self.ligne("VIR SEPA CONCIERGERIE SAONE VALLEE", "812.40", date(2026, 7, 6))
        ignoree = self.ligne("VIR CONCIERGERIE EXEMPLE", "50.00", date(2026, 7, 9))
        LigneReleve.objects.filter(pk=ignoree.pk).update(statut="ignoree", nature="ignore")
        self.ligne("PRLV CONCIERGERIE FACTURE", "-90.00", date(2026, 7, 10))  # sortie : la facture, pas un encaissement
        etat = loyers_encaisses(2026)
        lcd = next(x for bp in etat["proprietaires"] for bb in bp["biens"] for x in bb["lots"] if x["lot"] == self.lot)
        self.assertEqual((lcd["mois"][6], lcd["total"], lcd["lcd"]), (D("812.40"), D("812.40"), True))
        regle = loyers_encaisses(2026, vue="regles")["total"]["mois"]
        self.assertEqual((regle[5], regle[6]), (D("812.40"), 0))  # vue « loyers réglés » : séjours de juin
        r = self.client.get("/etats/loyers-encaisses/detail/", {"lot": self.lot.pk, "annee": 2026, "mois": 7})
        self.assertIn("/loyers/releve-de-banque/?compte=", r.url)  # clic : la ligne sur le relevé
        self.assertIn("q=812%2C40", r.url)
        self.assertContains(self.client.get(r.url), "CONCIERGERIE SAONE VALLEE")
        # une fois validée comme reversement, la ligne n'est pas comptée deux fois
        rapprochement.appliquer(a_traiter, self.proposer(a_traiter))
        self.assertEqual(loyers_encaisses(2026)["total"]["total"], D("812.40"))

    def test_logement_en_conciergerie_sans_net_des_plateformes(self):
        """Logement confié à la conciergerie : l'état montre ce qu'elle verse, pas le net versé par Airbnb / Booking."""
        from .etats import loyers_encaisses
        from .models import ReservationLCD

        airbnb = LigneReleve.objects.create(compte=self.compte, date=date(2026, 10, 5), libelle="AIRBNB PAYMENTS", montant=D("280.00"),
                                            empreinte="airbnb-net", statut="rapprochee", nature="lcd")
        ReservationLCD.objects.filter(reference="HM1").update(ligne_releve=airbnb)
        self.assertEqual(loyers_encaisses(2026)["total"]["total"], D("280.00"))  # sans conciergerie : le net de la plateforme
        self.ligne("VIR CONCIERGERIE SAONE VALLEE", "350.00", date(2026, 11, 6))
        etat = loyers_encaisses(2026)
        self.assertEqual(etat["total"]["total"], D("350.00"))
        self.assertEqual(etat["total"]["mois"][9:11], [0, D("350.00")])

    def test_versement_airbnb_reparti_entre_deux_logements(self):
        from .etats import versements_courte_duree
        from .models import ReservationLCD

        autre = Lot.objects.create(bien=self.bien, designation="T2", meuble=True, exploitation="courte")
        r3 = ReservationLCD.objects.create(lot=autre, plateforme="airbnb", reference="HM3", arrivee=date(2026, 10, 20),
                                           depart=date(2026, 10, 22), montant_brut=D("100"))
        l = LigneReleve.objects.create(compte=self.compte, date=date(2026, 10, 25), libelle="AIRBNB PAYMENTS", montant=D("550.00"),
                                       empreinte="airbnb", statut="rapprochee", nature="lcd")
        ReservationLCD.objects.filter(reference__in=("HM1", "HM2")).update(ligne_releve=l)
        ReservationLCD.objects.filter(pk=r3.pk).update(ligne_releve=l)
        parts = {(lot.designation, mois): m for lot, mois, m in versements_courte_duree(2026)}
        self.assertEqual(parts, {("Studio", 10): D("458.33"), ("T2", 10): D("91.67")})  # au prorata des séjours, total 550
        self.assertEqual(versements_courte_duree(2025), [])

    def test_repartition_corrigee_a_la_main(self):
        from .models import ReservationLCD

        l = self.ligne("VIR CONCIERGERIE EXEMPLE", "400.00", date(2026, 11, 6))
        page = self.client.get(f"{self.URL}?compte={self.compte.pk}&onglet=a_verifier")
        self.assertContains(page, "un reversement de la conciergerie")
        self.assertContains(page, 'name="brut_conciergerie" size="8" value="500.00"')
        self.client.post(f"{self.URL}?compte={self.compte.pk}", {
            "action": "choisir", "ligne": l.pk, "nature": "conciergerie", "lot_conciergerie": self.lot.pk, "mois_conciergerie": "2026-10",
            "brut_conciergerie": "520", "commission_conciergerie": "60", "menage_conciergerie": "56", "autres_conciergerie": "4"})
        l.refresh_from_db()
        self.assertEqual((l.statut, l.nature), ("rapprochee", "conciergerie"))
        cree = ReservationLCD.objects.get(ligne_releve=l)  # brut corrigé : une réservation du mois à ce montant
        self.assertEqual((cree.montant_brut, cree.reference), (D("520.00"), f"RELEVE-{l.pk}"))
        self.assertEqual(PieceComptable.objects.get(piece_mere=None).montant, D("60.00"))

    def test_choix_sans_mois_ni_montants_et_erreur_sous_la_ligne(self):
        """Choix « reversement de la conciergerie » sans mois saisi : mois précédant le virement, montants proposés ;
        un montant illisible n'enregistre rien et l'erreur s'affiche sous la ligne, formulaire ouvert."""
        l = self.ligne("VIR SEPA SAONE VALLEE", "500.00", date(2026, 11, 6))  # libellé sans « conciergerie »
        r = self.client.post(f"{self.URL}?compte={self.compte.pk}&onglet=aucune", {
            "action": "choisir", "ligne": l.pk, "nature": "conciergerie", "lot_conciergerie": self.lot.pk,
            "mois_conciergerie": "", "brut_conciergerie": "", "commission_conciergerie": "12,3,4"}, follow=True)
        l.refresh_from_db()
        self.assertEqual(l.statut, "a_traiter")
        self.assertContains(r, "⚠️ Pas enregistrée : Reversement de la conciergerie : montant « 12,3,4 » illisible pour commission.")
        self.assertContains(r, 'class="bq-fenetre bq-changer" id="choix-%s-choisir" aria-labelledby="titre-%s-choisir" data-ouvrir>' % (l.pk, l.pk))
        self.assertContains(r, 'name="mois_conciergerie" value="2026-10"')
        r = self.client.post(f"{self.URL}?compte={self.compte.pk}&onglet=aucune", {
            "action": "choisir", "ligne": l.pk, "nature": "conciergerie", "lot_conciergerie": self.lot.pk, "mois_conciergerie": ""}, follow=True)
        l.refresh_from_db()
        self.assertEqual((l.statut, l.nature), ("rapprochee", "conciergerie"))
        self.assertNotContains(r, "Pas enregistrée")

    def test_recoder_en_reversement_erreur_sous_la_ligne(self):
        """« Recoder » une ligne déjà rapprochée en reversement de la conciergerie : un montant illisible laisse la ligne
        telle quelle et l'erreur s'affiche sous elle ; sans mois, le mois précédant le virement est pris."""
        l = self.ligne("VIR SEPA SAONE VALLEE", "500.00", date(2026, 11, 6))
        self.client.post(f"{self.URL}?compte={self.compte.pk}&onglet=aucune", {
            "action": "choisir", "ligne": l.pk, "nature": "conciergerie", "lot_conciergerie": self.lot.pk, "mois_conciergerie": "2026-09"})
        l.refresh_from_db()
        avant = (l.statut, l.nature)
        r = self.client.post(f"{self.URL}?compte={self.compte.pk}&onglet=faites", {
            "action": "rechoisir", "ligne": l.pk, "nature": "conciergerie", "lot_conciergerie": self.lot.pk,
            "mois_conciergerie": "", "commission_conciergerie": "12,3,4"}, follow=True)
        l.refresh_from_db()
        self.assertEqual((l.statut, l.nature), avant)
        self.assertContains(r, "⚠️ Pas enregistrée : Reversement de la conciergerie : montant « 12,3,4 » illisible pour commission.")
        r = self.client.post(f"{self.URL}?compte={self.compte.pk}&onglet=faites", {
            "action": "rechoisir", "ligne": l.pk, "nature": "conciergerie", "lot_conciergerie": self.lot.pk,
            "mois_conciergerie": ""}, follow=True)
        l.refresh_from_db()
        self.assertEqual((l.statut, l.nature), ("rapprochee", "conciergerie"))
        self.assertNotContains(r, "Pas enregistrée")


class CategorieDepenseTests(Base):
    """« Une dépense à créer » : catégorie comptable choisie (lignes 2044/2072 ou rubriques LMNP), retenue par la règle."""

    def test_lignes_foncier_numero_en_tete_et_dans_l_ordre(self):
        foncier = rapprochement.FAMILLES_DEPENSE["foncier"][1]
        self.assertEqual([c for c, _ in foncier], ["3", "6", "8", "9", "9b", "10", "11", "12", "13", "14", "15", "17", "non"])
        for code, libelle in foncier:  # chaque ligne commence par son numéro, plus aucun « (ligne N) » en fin
            if code != "non":
                self.assertTrue(libelle.startswith(("9 bis · " if code == "9b" else f"{code} · ")), libelle)
            self.assertNotIn("(ligne", libelle)
        self.assertEqual(dict(foncier)["3"], "3 · Remboursement assurance, AirCover (recette)")
        self.assertEqual(dict(foncier)["6"], "6 · Expertise comptable, syndic, honoraires juridiques, DPE / diagnostics, "
                                             "frais bancaires, frais de gestion")
        self.assertEqual(foncier[-1][0], "non")

    def test_liste_des_categories_dans_le_choix(self):
        self.ligne("PRLV SEPA ASSURANCE PNO XYZ", "-45.10")
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=aucune")
        self.assertContains(r, "Catégorie <b class=\"oblig\">*</b>", html=False)
        self.assertContains(r, "8 · Assurance PNO")
        self.assertContains(r, "13 · Charges de copropriété")

    def test_depense_creee_dans_la_categorie_choisie_et_regle(self):
        l = self.ligne("PRLV SEPA ASSURANCE PNO XYZ", "-45.10")
        self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                         {"action": "choisir", "ligne": l.pk, "nature": "depense", "bien": self.bien.pk, "rubrique": "8",
                          "fournisseur": "Assureur", "retenir": "1", "motif": "ASSURANCE PNO"})
        piece = PieceComptable.objects.get()
        self.assertEqual((piece.ligne, piece.montant, piece.bien), ("8", D("45.10"), self.bien))
        self.assertEqual(RegleRapprochement.objects.get().rubrique, "8")
        suivante = self.ligne("PRLV SEPA ASSURANCE PNO XYZ DEC", "-45.10", jour=date(2026, 12, 8))
        p = self.proposer(suivante)
        self.assertEqual((p.nature, p.rubrique, p.certitude), ("depense", "8", rapprochement.SURE))

    def test_lmnp_rubrique(self):
        Bien.objects.filter(pk=self.bien.pk).update(comptabilite="lmnp")  # bien LMNP (sans passer par le régime de la SCI)
        l = self.ligne("PRLV EDF CLIENT", "-62.40")
        self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                         {"action": "choisir", "ligne": l.pk, "nature": "depense", "bien": self.bien.pk, "rubrique": "electricite"})
        self.assertEqual(PieceComptable.objects.get().rubrique, "electricite")

    def test_categories_courantes_en_tete(self):
        foncier = rapprochement.FAMILLES_DEPENSE["foncier"][1]
        self.assertEqual(dict(foncier)["13"], "13 · Charges de copropriété")
        self.assertEqual([c for c, _ in rapprochement.FAMILLES_DEPENSE["rubrique"][1][:3]], ["copro", "pno", "comptable"])
        lmnp = dict(rapprochement.FAMILLES_DEPENSE["rubrique"][1])  # dépenses suivies d'un meublé de courte durée
        for code in ("commission", "menage", "consommables", "electricite", "eau", "fibre", "taxe_fonciere"):
            self.assertIn(code, lmnp)
        self.assertEqual(lmnp["commission"], "Conciergerie, commissions (Airbnb, Booking)")
        self.assertEqual(len(lmnp), len(PieceComptable.LIBELLES_RUBRIQUES))  # aucune rubrique perdue

    def test_depense_a_repartir_ouvre_la_page_scinder(self):
        l = self.ligne("PRLV SYNDIC COPRO IMMEUBLE", "-300.00")
        # année de la ligne donnée : sans elle, l'année fiscale par défaut (l'année en cours à partir de juin) n'a pas de
        # ligne, le retour se fait sur « toutes » et le test échouait dès juin 2027
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}&an={l.date.year}",
                             {"action": "choisir", "ligne": l.pk, "nature": "depense", "bien": self.bien.pk, "rubrique": "13",
                              "repartir": "1"})
        piece = PieceComptable.objects.get()
        retour = f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=a_verifier&an={l.date.year}#ligne-{l.pk}"
        self.assertEqual(r.url, f"/admin/patrimoine/piececomptable/{piece.pk}/scinder/?next=" + quote(retour, safe="/"))
        r = self.client.post(r.url, {"nb": 2, "bien_0": self.bien.pk, "code_0": "13", "montant_0": "200",
                                     "bien_1": self.bien.pk, "code_1": "6", "montant_1": "100"})
        self.assertEqual(r.url, retour)  # enregistrer la répartition ramène à la ligne du relevé
        self.assertEqual(sorted(PieceComptable.objects.values_list("ligne", flat=True)), ["13", "6"])


class ChoixGuideTests(Base):
    """Formulaire « Choisir » : champs utiles selon « C'est… », obligatoires vérifiés, présélections, contrôles de cohérence."""

    def choisir(self, l, **champs):
        return self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                                {"action": "choisir", "ligne": l.pk, **champs}, follow=True)

    def messages(self, r):
        return [str(m) for m in r.context["messages"]]

    def test_depense_sans_bien_ni_categorie_message_precis(self):
        Bien.objects.create(proprietaire=self.proprio, nom="Autre", adresse="2 rue", code_postal="69000", ville="Lyon")
        l = self.ligne("ASSURANCE DU PROPRIETAIRE NON O", "-11.53")
        r = self.choisir(l, nature="depense", rubrique="8")
        self.assertIn("Dépense à créer : indiquez le bien.", self.messages(r)[0])
        r = self.choisir(l, nature="depense", bien=self.bien.pk)
        self.assertIn("indiquez la catégorie", self.messages(r)[0])
        self.assertFalse(PieceComptable.objects.exists())
        r = self.choisir(l, nature="depense", bien=self.bien.pk, rubrique="8")
        self.assertEqual(PieceComptable.objects.get().ligne, "8")

    def test_categorie_d_une_autre_liste_refusee(self):
        l = self.ligne("PRLV EDF", "-62.40")
        r = self.choisir(l, nature="depense", bien=self.bien.pk, rubrique="electricite")  # rubrique LMNP sur un bien 2072
        self.assertIn("ne s'applique pas", self.messages(r)[0])

    def test_seul_bien_et_seul_pret_preselectionnes(self):
        Pret.objects.create(proprietaire=self.proprio, bien=self.bien, banque="Banque", reference="P1", montant=D("10000"),
                            taux=D("1"), duree_mois=120, date_premiere_echeance=date(2020, 1, 5))
        self.ligne("PRLV XYZ", "-11.53")
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=aucune")
        html = r.content.decode()
        self.assertRegex(html, r'<option value="%d" data-famille="foncier" selected>' % self.bien.pk)
        self.assertRegex(html, r'name="pret" data-requis><option value="">–</option><option value="\d+" selected>')
        self.assertIn('data-pour="depense"', html)
        self.assertIn("marque <b>payée à la date du relevé</b>", html)  # explication de « facture déjà saisie »

    def test_facture_deja_saisie_filtree_par_bien(self):
        """Ligne non reconnue, « une facture déjà saisie » : le champ Bien (facultatif) s'affiche et filtre les factures."""
        autre = Bien.objects.create(proprietaire=self.proprio, nom="Autre", adresse="2 rue", code_postal="69000", ville="Lyon")
        f1 = PieceComptable.objects.create(bien=self.bien, date=date(2026, 10, 28), fournisseur="EDF", montant=D("86.40"), ligne="6")
        f2 = PieceComptable.objects.create(bien=autre, date=date(2026, 10, 20), fournisseur="Plombier", montant=D("300.00"), ligne="4")
        l = self.ligne("PRLV XYZ", "-11.53")
        html = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=aucune").content.decode()
        self.assertIn('<div data-pour="depense avoir facture">', html)  # le bien se montre aussi pour une facture déjà saisie
        self.assertIn('class="bq-bien-depense" data-requis="depense avoir"', html)  # mais n'y est pas obligatoire
        self.assertIn(f'<option value="{f1.pk}" data-bien="{self.bien.pk}"', html)
        self.assertIn(f'<option value="{f2.pk}" data-bien="{autre.pk}"', html)
        self.assertIn("seules les factures de ce bien sont proposées", html)  # filtre fait côté navigateur
        # le bien envoyé avec la facture ne gêne pas : c'est la facture choisie qui compte
        self.choisir(l, nature="facture", bien=self.bien.pk, piece=f2.pk)
        l.refresh_from_db()
        self.assertEqual(l.piece, f2)

    def test_tresorerie_sans_associe_refusee(self):
        l = self.ligne("VIR APPORT", "1000.00")
        r = self.choisir(l, nature="tresorerie")
        self.assertIn("choisissez l'associé", self.messages(r)[0])
        r = self.choisir(l, nature="tresorerie", associe="Dupont Marc")
        l.refresh_from_db()
        self.assertEqual(l.associe, "Dupont Marc")
        self.assertTrue(any("n'est pas dans la liste des associés" in m for m in self.messages(r)))

    def test_depot_sans_bail_refuse(self):
        l = self.ligne("VIR INST RBT VH5", "-700.00")
        r = self.choisir(l, nature="depot")
        self.assertIn("Dépôt de garantie : choisissez le bail.", self.messages(r)[0])

    def test_sens_du_montant_controle(self):
        l = self.ligne("VIR RECU XYZ", "50.00")
        r = self.choisir(l, nature="depense", bien=self.bien.pk, rubrique="8")
        self.assertIn("ne va qu'avec de l'argent sorti", self.messages(r)[0])
        self.assertFalse(PieceComptable.objects.exists())

    def test_facture_montant_different_alerte_mais_rapproche(self):
        f = PieceComptable.objects.create(bien=self.bien, date=date(2026, 11, 1), fournisseur="Plombier", montant=D("120"), ligne="9")
        l = self.ligne("PRLV PLOMBIER", "-100.00")
        r = self.choisir(l, nature="facture", piece=f.pk)
        msgs = self.messages(r)
        self.assertTrue(any("rapprochée" in m for m in msgs))
        self.assertTrue(any("la facture fait 120,00 € mais la ligne 100,00 €" in m for m in msgs))
        autre = self.ligne("PRLV PLOMBIER BIS", "-120.00", jour=date(2026, 11, 9))
        r = self.choisir(autre, nature="facture", piece=f.pk)
        self.assertIn("déjà rapprochée d'une autre ligne", self.messages(r)[0])

    def test_restitution_plus_grande_que_le_depot_encaisse(self):
        MouvementDepot.objects.create(bail=self.bail, date=date(2026, 1, 1), montant=D("500"))
        l = self.ligne("VIR RBT", "-800.00")
        r = self.choisir(l, nature="depot", bail=self.bail.pk)
        self.assertTrue(any("ne montre que 500,00 €" in m for m in self.messages(r)))

    def test_scinder_lignes_vides_reprennent_la_categorie(self):
        piece = PieceComptable.objects.create(bien=self.bien, date=date(2026, 1, 23), fournisseur="Inelys", montant=D("1020"), ligne="6")
        r = self.client.get(f"/admin/patrimoine/piececomptable/{piece.pk}/scinder/")
        html = r.content.decode()
        for i in range(4):  # la ligne de la facture et les lignes à remplir : ligne 6 déjà choisie
            self.assertRegex(html, r'name="code_%d">.*?<option value="6" selected>' % i)

    def test_alerte_amortir_seulement_meubles_equipements(self):
        Bien.objects.filter(pk=self.bien.pk).update(comptabilite="lmnp")
        l = self.ligne("PRLV SEPA INELYS EXPERTISE", "-1020.00")
        r = self.choisir(l, nature="depense", bien=self.bien.pk, rubrique="comptable")
        self.assertFalse(any("amortir" in m for m in self.messages(r)))  # honoraires comptables : jamais une immobilisation
        l2 = self.ligne("CB IKEA", "-900.00", jour=date(2026, 11, 10))
        r = self.choisir(l2, nature="depense", bien=self.bien.pk, rubrique="autre")
        self.assertTrue(any("peut-être à amortir" in m for m in self.messages(r)))

    def test_fiche_facture_alerte_limitee_aux_rubriques_a_verifier(self):
        Bien.objects.filter(pk=self.bien.pk).update(comptabilite="lmnp")
        piece = PieceComptable.objects.create(bien=self.bien, date=date(2026, 1, 23), fournisseur="Inelys", montant=D("1020"),
                                              rubrique="comptable")
        r = self.client.get(f"/admin/patrimoine/piececomptable/{piece.pk}/change/")
        self.assertContains(r, '<script id="rubriques-a-verifier" type="application/json">["autre", "consommables", "petit_materiel"]</script>', html=False)
        self.assertContains(r, "aVerifier.indexOf(rubrique.value) >= 0")

    def test_liens_vers_la_facture_reviennent_au_releve(self):
        l = self.ligne("PRLV SYNDIC", "-300.00")
        self.choisir(l, nature="depense", bien=self.bien.pk, rubrique="13")
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=faites")
        piece = PieceComptable.objects.get()
        self.assertContains(r, f"/admin/patrimoine/piececomptable/{piece.pk}/change/?next=/loyers/releve-de-banque/%3Fcompte%3D{self.compte.pk}%26onglet%3Dfaites%23ligne-{l.pk}")
        fiche = self.client.get(f"/admin/patrimoine/piececomptable/{piece.pk}/change/?next=" + quote(f"/loyers/releve-de-banque/?compte={self.compte.pk}#ligne-{l.pk}", safe="/"))
        self.assertContains(fiche, f"/admin/patrimoine/piececomptable/{piece.pk}/scinder/?next=")


class DejaEncaisseTests(Base):
    """Loyer déjà enregistré (historique repris, « Encaisser le mois ») : le virement du relevé s'y relie, pas d'avance."""

    def test_paiement_en_deux_virements_relie_au_paiement_de_l_historique(self):
        e = self.echeance(self.bail, 11)
        v = Versement.objects.create(bail=self.bail, date=date(2026, 11, 1), montant=D("840"), notes="Repris du suivi historique")
        v.repartir([(e, D("840"))])
        e10 = self.echeance(self.bail, 10)
        Versement.objects.create(bail=self.bail, date=date(2026, 10, 1), montant=D("840")).repartir([(e10, D("840"))])
        l1 = self.ligne("VIR INST DURAND VIREMENT", "800.00", jour=date(2026, 10, 31))
        p = self.proposer(l1)
        self.assertEqual((p.nature, p.versement), ("loyer", v))
        self.assertIn("Déjà encaissé", p.titre)
        self.assertIn("une partie (840,00 € restant à pointer)", p.pourquoi)
        rapprochement.appliquer(l1, p)
        l2 = self.ligne("VIR DURAND VIREMENT DE", "40.00", jour=date(2026, 11, 2))
        p = self.proposer(l2)
        self.assertEqual(p.versement, v)
        self.assertIn("ce virement le règle", p.pourquoi)
        rapprochement.appliquer(l2, p)
        self.assertEqual(Versement.objects.filter(bail=self.bail).count(), 2)  # aucun paiement ni avance en plus

    def test_bail_termine_le_dit(self):
        for e in self.bail.echeances.all():
            Versement.objects.create(bail=self.bail, date=e.periode, montant=e.total, notes="x").repartir([(e, e.total)])
        Bail.objects.filter(pk=self.bail.pk).update(actif=False)
        l = self.ligne("VIR DURAND", "123.00", jour=date(2027, 3, 2))
        p = self.proposer(l)
        self.assertIn("(bail terminé)", p.titre)
        self.assertIn("vérifiez sa date de fin", p.pourquoi)


class MoisDeDepartTests(Base):
    """Locataire parti le 02/12 : le virement de 55 € est le loyer de décembre au prorata (54,19 €), pas une part de
    novembre ni une avance, même si décembre n'a jamais été créé."""

    def setUp(self):
        super().setUp()
        for m in (10, 11):
            e = self.echeance(self.bail, m)
            Versement.objects.create(bail=self.bail, date=date(2026, m, 1), montant=e.total,
                                     notes="Repris du suivi historique").repartir([(e, e.total)])
        Bail.objects.filter(pk=self.bail.pk).update(actif=False, date_fin=date(2026, 12, 2))
        self.bail.refresh_from_db()

    def test_loyer_du_mois_de_depart_cree_en_validant(self):
        l = self.ligne("VIR DURAND VIREMENT DE", "55.00", jour=date(2026, 12, 2))
        p = self.proposer(l)
        self.assertEqual(p.titre, "Loyer 12/2026 (départ le 02/12/2026) : Jean Durand – Les Lilas – Apt 1er")
        self.assertIn("au prorata (54,19 €)", p.pourquoi)
        rapprochement.appliquer(l, p)
        e = self.echeance(self.bail, 12)
        self.assertEqual((e.total, e.statut, e.montant_paye), (D("54.19"), Echeance.Statut.PAYE, D("55.00")))
        self.assertEqual(l.versement.avance, 0)

    def test_arrondi_sur_le_loyer_au_prorata_existant(self):
        loyer, charges = self.bail.montants_du_mois(date(2026, 12, 1))
        Echeance.objects.create(bail=self.bail, periode=date(2026, 12, 1), nature="loyer", loyer_hc=loyer, charges=charges,
                                date_exigibilite=date(2026, 12, 5))
        p = self.proposer(self.ligne("VIR DURAND", "54.00", jour=date(2026, 12, 3)))
        self.assertTrue(p.titre.startswith("Loyer 12/2026 : "))
        self.assertEqual(p.parts[0][1], D("54.00"))

    def test_deja_encaisse_a_l_arrondi_pres(self):
        loyer, charges = self.bail.montants_du_mois(date(2026, 12, 1))
        e = Echeance.objects.create(bail=self.bail, periode=date(2026, 12, 1), nature="loyer", loyer_hc=loyer, charges=charges,
                                    date_exigibilite=date(2026, 12, 5))
        v = Versement.objects.create(bail=self.bail, date=date(2026, 12, 1), montant=e.total, notes="Repris du suivi historique")
        v.repartir([(e, e.total)])
        p = self.proposer(self.ligne("VIR DURAND", "54.00", jour=date(2026, 12, 2)))
        self.assertEqual(p.versement, v)
        self.assertIn("sans doublon", p.pourquoi)

class FraisBancairesTests(Base):
    def test_lmnp_rubrique_frais_bancaires(self):
        Bien.objects.filter(pk=self.bien.pk).update(comptabilite="lmnp")
        l = self.ligne("F INT/FRAIS", "-3.27")
        p = self.proposer(l)
        self.assertEqual((p.nature, p.rubrique), ("depense", "frais_bancaires"))
        rapprochement.appliquer(l, p)
        self.assertEqual(PieceComptable.objects.get().rubrique, "frais_bancaires")
        self.assertEqual(PieceComptable.LIBELLES_RUBRIQUES["frais_bancaires"], "Frais bancaires")

    def test_foncier_ligne_6(self):
        l = self.ligne("COMMISSIONS INTERVENTION", "-8.00")
        p = self.proposer(l)
        self.assertEqual(p.rubrique, "6")
        rapprochement.appliquer(l, p)
        self.assertEqual(PieceComptable.objects.get().ligne, "6")


class AvoirTests(Base):
    """Encaissement « remboursement d'un avoir » : dépense négative dans la catégorie, jamais un revenu."""

    def choisir(self, l, **champs):
        return self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                                {"action": "choisir", "ligne": l.pk, **champs}, follow=True)

    def test_avoir_diminue_les_charges(self):
        l = self.ligne("VIR ASSUREUR REMBOURSEMENT TROP PERCU", "35.00")
        r = self.choisir(l, nature="avoir", bien=self.bien.pk, rubrique="8", fournisseur="Assureur")
        piece = PieceComptable.objects.get()
        self.assertEqual((piece.montant, piece.ligne, piece.bien), (D("-35.00"), "8", self.bien))
        self.assertFalse(Versement.objects.exists())  # pas un loyer, pas un revenu
        l.refresh_from_db()
        self.assertEqual((l.nature, l.piece), ("avoir", piece))
        rapprochement.derapprocher(l)
        self.assertFalse(PieceComptable.objects.exists())

    def test_avoir_reprend_bien_et_categorie_de_la_facture(self):
        f = PieceComptable.objects.create(bien=self.bien, date=date(2026, 10, 1), fournisseur="Plombier", montant=D("300"), ligne="9")
        l = self.ligne("VIR PLOMBIER AVOIR", "50.00")
        self.choisir(l, nature="avoir", piece=f.pk)
        avoir = PieceComptable.objects.exclude(pk=f.pk).get()
        self.assertEqual((avoir.montant, avoir.ligne, avoir.fournisseur), (D("-50.00"), "9", "Plombier"))
        self.assertIn("avoir sur la facture", avoir.notes)

    def test_avoir_obligatoires_et_sens(self):
        l = self.ligne("VIR REMB", "20.00")
        r = self.choisir(l, nature="avoir")
        self.assertIn("Remboursement d'un avoir : indiquez le bien et la catégorie", str(list(r.context["messages"])[0]))
        d = self.ligne("PRLV X", "-20.00")
        r = self.choisir(d, nature="avoir", bien=self.bien.pk, rubrique="8")
        self.assertIn("ne va qu'avec de l'argent reçu", str(list(r.context["messages"])[0]))
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=aucune")
        self.assertContains(r, "le remboursement d'un avoir (fournisseur)")

    def test_joindre_la_piece_a_un_avoir(self):
        l = self.ligne("VIR ASSUREUR AVOIR", "35.00")
        self.assertFalse(rapprochement.peut_joindre(l))  # encore à traiter : on ne sait pas que c'est un avoir
        self.choisir(l, nature="avoir", bien=self.bien.pk, rubrique="8", fournisseur="Assureur")
        l.refresh_from_db()
        self.assertTrue(rapprochement.peut_joindre(l) and rapprochement.a_justifier(l))
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=faites")
        self.assertContains(r, "📎 Joindre la pièce")
        fichier = SimpleUploadedFile("avoir.pdf", b"%PDF-1.4 avoir", content_type="application/pdf")
        self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}", {"action": "joindre", "ligne": l.pk, "piece": fichier},
                         follow=True)
        l.piece.refresh_from_db()
        self.assertTrue(l.piece.fichier)
        self.assertEqual(l.piece.montant, D("-35.00"))


class FiltreAnneeTests(Base):
    """Menu Relevé : filtre sur l'année des mouvements (onglets, compteurs, liens, « Valider les sûres »)."""

    def test_filtre_par_annee(self):
        a = self.ligne("PRLV ANCIEN", "-10.00", jour=date(2025, 3, 2))
        b = self.ligne("PRLV RECENT", "-12.00", jour=date(2026, 3, 2))
        url = f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=toutes"
        r = self.client.get(url + "&an=toutes")
        self.assertEqual([l.pk for l in r.context["lignes"]], [b.pk, a.pk])
        # sans « an » : l'année fiscale des autres pages de comptabilité, et les lignes à classer ailleurs signalées
        self.client.get("/comptabilite/?annee=2025")
        r = self.client.get(url)
        self.assertEqual([l.pk for l in r.context["lignes"]], [a.pk])
        self.assertEqual(r.context["a_classer_ailleurs"], [(2026, 1)])
        self.assertContains(r, "voir toutes les années")
        self.client.get(url + "&an=2026")  # choisie sur le relevé : gardée pour toute la comptabilité
        self.assertEqual(self.client.session["annee_fiscale"], 2026)
        self.assertEqual(r.context["annees"], [2026, 2025])
        self.assertContains(r, "Année des mouvements")
        r = self.client.get(url + "&an=2025")
        self.assertEqual([l.pk for l in r.context["lignes"]], [a.pk])
        self.assertContains(r, "onglet=faites&an=2025")
        r = self.client.get(url + "&an=1990")  # année sans mouvement : pas de filtre
        self.assertEqual(len(r.context["lignes"]), 2)
        r = self.client.post(url + "&an=2025", {"action": "derapprocher", "ligne": a.pk})
        self.assertIn("&an=2025", r["Location"])


class RechercheTests(Base):
    """Menu Relevé : barre de recherche (libellé, détail ou montant), combinée avec l'année et les onglets."""

    def test_recherche_libelle_montant_et_annee(self):
        a = self.ligne("VIR MME PICOT VIREMENT", "47.00", jour=date(2026, 6, 2))
        b = self.ligne("PRLV EDF", "-47.00", jour=date(2025, 6, 2))
        c = self.ligne("F INT/FRAIS", "-3.27", jour=date(2026, 4, 2))
        url = f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=toutes&an=toutes"
        pks = lambda r: {l.pk for l in r.context["lignes"]}
        self.assertEqual(pks(self.client.get(url + "&q=picot")), {a.pk})
        self.assertEqual(pks(self.client.get(url + "&q=47")), {a.pk, b.pk})
        self.assertEqual(pks(self.client.get(url + "&q=-3,27")), {c.pk})
        self.assertEqual(pks(self.client.get(url + "&q=47,00&an=2025")), {b.pk})
        r = self.client.get(url + "&q=picot")
        self.assertContains(r, "onglet=faites&an=toutes&q=picot")
        r = self.client.post(url + "&q=picot", {"action": "derapprocher", "ligne": a.pk})
        self.assertIn("&q=picot", r["Location"])

    def test_recherche_globale_trouve_les_lignes_du_releve(self):
        a = self.ligne("VIR INST HONORAIRES AGENCE RELOC", "-371.03", jour=date(2026, 6, 4))
        r = self.client.get("/recherche/?q=reloc")
        self.assertContains(r, "Relevés de banque")
        self.assertContains(r, f"#ligne-{a.pk}")
        r = self.client.get("/recherche/?q=371,03")
        self.assertContains(r, "HONORAIRES AGENCE RELOC")


class LoyerEtDepotTests(Base):
    """Premier virement = loyer du mois d'entrée (au prorata) + dépôt de garantie : réparti entre les deux."""

    def setUp(self):
        super().setUp()
        lot = Lot.objects.create(bien=self.bien, designation="Studio")
        self.neuf = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2026, 6, 3), loyer_hc=D("700"), charges=D("0"),
                                        jour_echeance=1, depot_garantie=D("650"))
        self.neuf.locataires.add(Locataire.objects.create(nom="Bouvet", prenom="Lucie"))

    def test_loyer_du_mois_d_entree_et_depot(self):
        # juin pas encore créé : 700 × 28/30 = 653,33 + 650 de dépôt
        l = self.ligne("VIR INST MLLE BOUVET LUCIE VIREM", "1303.33", jour=date(2026, 6, 2))
        p = self.proposer(l)
        self.assertEqual(p.titre, "Loyer 06/2026 (entrée le 03/06/2026) + dépôt de garantie : Lucie Bouvet – Les Lilas – Studio")
        self.assertEqual(p.part_depot, D("650"))
        rapprochement.appliquer(l, p)
        e = Echeance.objects.get(bail=self.neuf, periode=date(2026, 6, 1))
        self.assertEqual((e.total, e.statut), (D("653.33"), Echeance.Statut.PAYE))
        self.assertEqual(self.neuf.mouvements_depot.get().montant, D("650"))
        self.assertEqual(l.versement.avance, 0)
        rapprochement.derapprocher(l)
        self.assertFalse(self.neuf.mouvements_depot.exists())

    def test_part_de_depot_indiquee_a_la_main(self):
        Echeance.objects.create(bail=self.neuf, periode=date(2026, 6, 1), nature="loyer", loyer_hc=D("653.33"), charges=0,
                                date_exigibilite=date(2026, 6, 3))
        l = self.ligne("VIR LUCIE", "1000.00", jour=date(2026, 6, 2))
        self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                         {"action": "choisir", "ligne": l.pk, "nature": "loyer", "bail": self.neuf.pk, "part_depot": "346,67"})
        l.refresh_from_db()
        self.assertEqual((l.versement.part_depot, l.versement.avance), (D("346.67"), 0))
        self.assertEqual(self.neuf.mouvements_depot.get().montant, D("346.67"))


class DetailComptesCourantsTests(Base):
    """Détail des comptes courants : mouvements, solde cumulé, par associé et par année, export CSV."""

    def setUp(self):
        super().setUp()
        type(self.proprio).objects.filter(pk=self.proprio.pk).update(type="sci_is")  # comptes courants : sociétés à l'IS
        self.proprio.refresh_from_db()
        for jour, montant, qui in ((date(2025, 3, 1), "1000.00", "Martin Paul"), (date(2026, 2, 1), "500.00", "Martin Paul"),
                                   (date(2026, 5, 1), "-300.00", "Martin Paul"), (date(2026, 6, 1), "200.00", "Durand Anne")):
            l = self.ligne(f"VIR {qui.upper()}", montant, jour=jour)
            LigneReleve.objects.filter(pk=l.pk).update(statut=LigneReleve.Statut.RAPPROCHEE, nature="tresorerie", associe=qui)
        self.url = f"/loyers/comptes-courants/{self.proprio.pk}/"

    def test_detail_par_annee_avec_report(self):
        r = self.client.get(self.url + "?an=2026&associe=Martin Paul")
        (c,) = r.context["comptes"]
        self.assertEqual((c["report"], c["apports"], c["remboursements"], c["solde"]), (D("1000"), D("500"), D("300"), D("1200")))
        self.assertEqual([m["solde"] for m in c["mouvements"]], [D("1500"), D("1200")])
        self.assertContains(r, "Solde au 1er janvier")

    def test_tous_les_associes_et_csv(self):
        r = self.client.get(self.url)
        self.assertEqual([c["associe"] for c in r.context["comptes"]], ["Durand Anne", "Martin Paul"])
        r = self.client.get(self.url + "?an=2026&format=csv")
        texte = r.content.decode("utf-8-sig")
        self.assertIn("Martin Paul;01/01/2026;Solde au 1er janvier;;;;1000,00", texte)
        self.assertIn("Martin Paul;01/05/2026;VIR MARTIN PAUL;Compte SCI;;300,00;1200,00", texte)

    def test_lien_depuis_le_releve(self):
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=faites")
        self.assertContains(r, f"/loyers/comptes-courants/{self.proprio.pk}/?associe=Martin%20Paul")


class OrigineFacturesTests(Base):
    """Liste des factures : filtre « Origine » (relevé, saisie manuelle rapprochée ou non) et pastille."""

    def test_filtre_et_pastille(self):
        cree = self.ligne("F INT/FRAIS", "-3.27", jour=date(2026, 4, 2))
        rapprochement.appliquer(cree, self.proposer(cree))
        manuelle = PieceComptable.objects.create(bien=self.bien, date=date(2026, 5, 1), fournisseur="Plombier", montant=D("80"), ligne="9")
        l = self.ligne("PRLV PLOMBIER", "-80.00", jour=date(2026, 5, 3))
        rapprochement.appliquer(l, rapprochement.Proposition("facture", rapprochement.VERIFIER, "x", piece=manuelle))
        libre = PieceComptable.objects.create(bien=self.bien, date=date(2026, 6, 1), fournisseur="Peintre", montant=D("50"), ligne="9")
        url = "/admin/patrimoine/piececomptable/?origine="
        pks = lambda r: {o.pk for o in r.context["cl"].result_list}
        self.assertEqual(pks(self.client.get(url + "releve")), {cree.piece_id})
        self.assertEqual(pks(self.client.get(url + "manuelle")), {manuelle.pk, libre.pk})
        self.assertEqual(pks(self.client.get(url + "rapprochee")), {manuelle.pk})
        self.assertEqual(pks(self.client.get(url + "non_rapprochee")), {libre.pk})
        r = self.client.get("/admin/patrimoine/piececomptable/")
        self.assertContains(r, ">relevé</span>")
        self.assertContains(r, ">rapprochée</span>")

    def test_ajouter_propose_le_bien_du_filtre(self):
        autre = Proprietaire.objects.create(nom="H Invest", type=Proprietaire.Type.SCI_IR)
        Bien.objects.create(proprietaire=autre, nom="Villeurbanne", adresse="2 rue", code_postal="69100", ville="Villeurbanne")
        self.client.get(f"/admin/patrimoine/piececomptable/?bien__proprietaire__id__exact={autre.pk}")
        self.client.get(f"/admin/patrimoine/piececomptable/?bien={self.bien.pk}")  # propriétaire : Tout, bien : Les Lilas
        r = self.client.get("/admin/patrimoine/piececomptable/import/")
        champ = r.context["form"].fields["bien"]
        self.assertEqual(set(champ.queryset.values_list("nom", flat=True)), {"Les Lilas", "Villeurbanne"})
        self.assertEqual(champ.initial, self.bien.pk)


class PlateformeLCDTests(Base):
    """Virement net d'Airbnb ou de Booking : rapproché des réservations importées, ou ventilé à la main."""

    def setUp(self):
        super().setUp()
        from .models import ReservationLCD
        Bien.objects.filter(pk=self.bien.pk).update(comptabilite="lmnp")
        self.studio = Lot.objects.create(bien=self.bien, designation="Studio LCD", exploitation="courte")
        R = ReservationLCD
        self.r1 = R.objects.create(lot=self.studio, plateforme="airbnb", reference="HM1", voyageur="Ana", arrivee=date(2026, 7, 1),
                                   depart=date(2026, 7, 4), montant_brut=D("300"), commission=D("51"), taxe_sejour=D("6"))
        self.r2 = R.objects.create(lot=self.studio, plateforme="airbnb", reference="HM2", voyageur="Ben", arrivee=date(2026, 7, 5),
                                   depart=date(2026, 7, 7), montant_brut=D("200"), commission=D("34"), taxe_sejour=D("4"))

    def test_une_reservation(self):
        l = self.ligne("VIR AIRBNB PAYMENTS", "249.00", jour=date(2026, 7, 2))
        p = self.proposer(l)
        self.assertEqual((p.nature, p.reservations), ("lcd", [self.r1]))
        self.assertIn("brut 300,00 € (recette)", p.pourquoi)
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=toutes")
        self.assertContains(r, "un versement Airbnb / Booking")
        self.assertContains(r, "Sans export : ventiler à la main")
        rapprochement.appliquer(l, p)
        self.r1.refresh_from_db()
        self.assertEqual((self.r1.ligne_releve, self.r1.date_versement), (l, date(2026, 7, 2)))
        rapprochement.derapprocher(l)
        self.r1.refresh_from_db()
        self.assertIsNone(self.r1.ligne_releve)

    def test_plusieurs_reservations_dans_un_virement(self):
        p = self.proposer(self.ligne("AIRBNB PAYMENTS LUXEMBOURG", "415.00", jour=date(2026, 7, 8)))
        self.assertEqual({r.pk for r in p.reservations}, {self.r1.pk, self.r2.pk})

    def test_sans_export_ventilation_a_la_main(self):
        from .models import ReservationLCD
        l = self.ligne("VIR BOOKING.COM", "180.00", jour=date(2026, 8, 3))
        p = self.proposer(l)
        self.assertEqual((p.nature, p.titre), ("lcd", "Versement Booking : à ventiler"))
        url = f"/loyers/releve-de-banque/?compte={self.compte.pk}"
        champs = {"action": "choisir", "ligne": l.pk, "nature": "lcd", "lot_lcd": self.studio.pk, "plateforme_lcd": "booking",
                  "arrivee": "2026-08-01", "depart": "2026-08-03", "brut": "220", "commission": "33", "frais": "3", "taxe": "4"}
        r = self.client.post(url, {**champs, "commission": "30"}, follow=True)  # 220 − 30 − 3 − 4 = 183 ≠ 180
        self.assertIn("corrigez les montants", str(list(r.context["messages"])[0]))
        self.client.post(url, champs)
        l.refresh_from_db()
        res = ReservationLCD.objects.get(ligne_releve=l)
        self.assertEqual((res.montant_brut, res.commission, res.plateforme), (D("220"), D("33"), "booking"))
        rapprochement.derapprocher(l)
        self.assertFalse(ReservationLCD.objects.filter(reference=f"RELEVE-{l.pk}").exists())

    def test_conciergerie_repartie(self):
        from .models import ParametresLCD
        ParametresLCD.objects.create(lot=self.studio, commission_gestion=D("20"), menage_par_sejour=D("40"),
                                     consommables_par_sejour=D("5"))
        f = PieceComptable.objects.create(bien=self.bien, date=date(2026, 8, 5), fournisseur="Conciergerie", montant=D("200"),
                                          rubrique="commission")
        r = self.client.get(f"/admin/patrimoine/piececomptable/{f.pk}/scinder/")
        lignes = {l["code"]: l["montant"] for l in r.context["lignes"] if l["montant"] is not None}
        # juillet : net 415 € (2 séjours), commission 20 % hors ménage = 20 % × 335 = 67, ménage 2 × 40, consommables 2 × 5,
        # autre = le reste
        self.assertEqual(lignes, {"commission": D("67.00"), "menage": D("80.00"), "consommables": D("10.00"), "autre": D("43.00")})
        self.assertContains(r, "commission 20 % du revenu net")


class RemboursementAssuranceTests(Base):
    """Rubrique « Remboursement assurance (AirCover) » : indemnité reçue après des dégâts, un produit (758) en LMNP / société,
    une recette de la ligne 3 de la 2072 / 2044 en location nue ; jamais sur une dépense."""

    def choisir(self, l, **champs):
        return self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                                {"action": "choisir", "ligne": l.pk, **champs}, follow=True)

    def test_aircover_en_societe_produit_758(self):
        from . import compta, lmnp

        Bien.objects.filter(pk=self.bien.pk).update(comptabilite="societe")
        self.bien.refresh_from_db()
        l = self.ligne("VIR AIRBNB AIRCOVER DEGATS CANAPE", "420.00", date(2026, 10, 3))
        p = self.proposer(l)
        self.assertEqual((p.nature, p.rubrique, p.bien), ("avoir", "indemnite_assur", self.bien))
        rapprochement.appliquer(l, p)
        piece = PieceComptable.objects.get()
        self.assertEqual((piece.montant, piece.get_rubrique_display()), (D("420.00"), "Remboursement assurance (AirCover)"))
        self.assertTrue(piece.libelle.startswith("Remboursement d'assurance"))
        d = compta.detail_bien(self.bien, 2026, 12)
        self.assertEqual(d["indemnite_assur"][10]["montant"], D("-420.00"))  # vient en déduction des charges du récapitulatif
        self.assertIn(("Remboursement assurance (AirCover)", D("420.00")),
                      [(x["libelle"], x["montant"]) for x in lmnp._produits_du_recapitulatif(self.bien, 2026)])

    def test_location_nue_recette_ligne_3(self):
        from . import annexe2072

        l = self.ligne("VIR ASSURANCE INDEMNITE SINISTRE DEGAT DES EAUX", "900.00")
        p = self.proposer(l)
        self.assertEqual((p.nature, p.rubrique), ("avoir", "3"))
        r = self.choisir(l, nature="avoir", bien=self.bien.pk, rubrique="3", fournisseur="Assureur")
        piece = PieceComptable.objects.get()
        self.assertEqual((piece.montant, piece.ligne), (D("900.00"), "3"))  # recette, pas une dépense négative
        self.assertEqual(annexe2072.colonne(self.bien, 2026)["valeurs"]["3"], D("900.00"))

    def test_pas_sur_une_depense_et_dans_la_liste(self):
        d = self.ligne("PRLV X", "-50.00")
        r = self.choisir(d, nature="depense", bien=self.bien.pk, rubrique="3")
        self.assertIn("entrée d'argent", str(list(r.context["messages"])[0]))
        self.assertFalse(PieceComptable.objects.exists())
        self.assertIn(("3", rapprochement.LIBELLE_ASSURANCE_FONCIER), rapprochement.FAMILLES_DEPENSE["foncier"][1])
        self.assertIn("indemnite_assur", dict(rapprochement.FAMILLES_DEPENSE["rubrique"][1]))


class PetitMaterielTests(Base):
    """Rubrique « Petit matériel » (compte 6063) : charge d'achats ; au-delà de 500 €, alerte « peut-être à amortir »."""

    def test_petit_materiel_depuis_le_releve(self):
        from . import compta, fec, plaquette

        Bien.objects.filter(pk=self.bien.pk).update(comptabilite="lmnp")
        self.bien.refresh_from_db()
        self.assertIn("petit_materiel", dict(rapprochement.FAMILLES_DEPENSE["rubrique"][1]))
        self.assertEqual(PieceComptable.LIBELLES_RUBRIQUES["petit_materiel"], "Petit matériel")
        self.assertEqual(plaquette.RUBRIQUE_POSTE["petit_materiel"], "achats")
        l = self.ligne("CB BRICO OUTILLAGE", "-89.90", date(2026, 10, 5))
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                             {"action": "choisir", "ligne": l.pk, "nature": "depense", "bien": self.bien.pk, "rubrique": "petit_materiel"}, follow=True)
        piece = PieceComptable.objects.get()
        self.assertEqual((piece.montant, piece.rubrique), (D("89.90"), "petit_materiel"))
        self.assertEqual(compta.detail_bien(self.bien, 2026, 12)["petit_materiel"][10]["montant"], D("89.90"))
        gros = self.ligne("CB OUTILLAGE PRO", "-650.00")
        p = rapprochement.Proposition("depense", rapprochement.VERIFIER, "x", bien=self.bien, rubrique="petit_materiel")
        self.assertTrue(any("amortir" in a for a in rapprochement.controles(gros, p, rapprochement.Contexte(self.compte))))
        from . import dossiers
        self.assertEqual(fec.proposer("6063000", "Petit equipement", {"formulaire": "2031"}), "rubrique:petit_materiel")


class HonorairesJuridiquesTests(Base):
    """Rubrique « Honoraires juridiques » (compte 6226 / 6227) ; en location nue : ligne 6 de la 2072 / 2044."""

    def test_honoraires_juridiques(self):
        from . import compta, dossiers, fec, lecture_factures, plaquette

        self.assertEqual(PieceComptable.LIBELLES_RUBRIQUES["honoraires_jur"], "Honoraires juridiques")
        self.assertEqual(plaquette.RUBRIQUE_POSTE["honoraires_jur"], "externes")
        self.assertIn("honoraires_jur", dict(rapprochement.FAMILLES_DEPENSE["rubrique"][1]))
        self.assertIn("honoraires juridiques", dict(rapprochement.FAMILLES_DEPENSE["foncier"][1])["6"])
        lmnp = {"formulaire": "2031"}
        self.assertEqual(fec.proposer("6227000", "Frais d'actes et de contentieux", lmnp), "rubrique:honoraires_jur")
        self.assertEqual(fec.proposer("6226000", "Honoraires avocat", lmnp), "rubrique:honoraires_jur")
        self.assertEqual(fec.proposer("6226000", "Honoraires expert-comptable", lmnp), "rubrique:comptable")
        self.assertEqual(fec.proposer("6226000", "Diagnostics DPE", lmnp), "rubrique:diagnostics")
        self.assertEqual(PieceComptable.LIBELLES_RUBRIQUES["diagnostics"], "DPE / diagnostics")
        self.assertEqual(plaquette.RUBRIQUE_POSTE["diagnostics"], "externes")
        self.assertIn("DPE / diagnostics", dict(rapprochement.FAMILLES_DEPENSE["foncier"][1])["6"])
        self.assertEqual(lecture_factures.analyser("Facture diagnostiqueur : DPE du logement, montant 150,00 euros TTC", True).get("rubrique"), "diagnostics")
        Bien.objects.filter(pk=self.bien.pk).update(comptabilite="societe")
        self.bien.refresh_from_db()
        l = self.ligne("VIR CABINET AVOCAT HONORAIRES", "-600.00", date(2026, 10, 5))
        self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                         {"action": "choisir", "ligne": l.pk, "nature": "depense", "bien": self.bien.pk, "rubrique": "honoraires_jur"}, follow=True)
        piece = PieceComptable.objects.get()
        self.assertEqual((piece.montant, piece.get_rubrique_display()), (D("600.00"), "Honoraires juridiques"))
        self.assertEqual(compta.detail_bien(self.bien, 2026, 12)["honoraires_jur"][10]["montant"], D("600.00"))


    def test_honoraires_gestion_locative(self):
        from . import compta, export_fec, fec, lecture_factures, plaquette

        self.assertEqual(PieceComptable.LIBELLES_RUBRIQUES["gestion_loc"], "Honoraires de gestion locative")
        self.assertEqual(plaquette.RUBRIQUE_POSTE["gestion_loc"], "externes")
        self.assertEqual(export_fec.COMPTES_RUBRIQUES["gestion_loc"][0], "622610")
        self.assertIn("gestion_loc", dict(rapprochement.FAMILLES_DEPENSE["rubrique"][1]))
        lmnp = {"formulaire": "2031"}
        self.assertEqual(fec.proposer("6226000", "Honoraires gestion locative", lmnp), "rubrique:gestion_loc")
        self.assertEqual(fec.proposer("6226000", "Honoraires expert-comptable", lmnp), "rubrique:comptable")
        self.assertEqual(lecture_factures.analyser("Facture honoraires de gestion locative, montant 84,00 euros TTC", True).get("rubrique"),
                         "gestion_loc")
        Bien.objects.filter(pk=self.bien.pk).update(comptabilite="lmnp")
        self.bien.refresh_from_db()
        l = self.ligne("PRLV AGENCE GESTION LOCATIVE", "-84.00", date(2026, 10, 5))
        self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                         {"action": "choisir", "ligne": l.pk, "nature": "depense", "bien": self.bien.pk, "rubrique": "gestion_loc"}, follow=True)
        piece = PieceComptable.objects.get()
        self.assertEqual((piece.montant, piece.get_rubrique_display()), (D("84.00"), "Honoraires de gestion locative"))
        self.assertEqual(compta.detail_bien(self.bien, 2026, 12)["gestion_loc"][10]["montant"], D("84.00"))

class BienDuPretTests(Base):
    """Échéance de prêt reconnue au montant : le bien financé est pré-rempli (plusieurs prêts le même jour)."""

    def setUp(self):
        super().setUp()
        self.bien2 = Bien.objects.create(proprietaire=self.proprio, nom="Les Roses", adresse="2 rue", code_postal="69000", ville="Lyon")

    def _pret(self, bien, ref, montant, **kw):
        return Pret.objects.create(proprietaire=self.proprio, bien=bien, banque="Crédit Mutuel", reference=ref, montant=D(montant),
                                   taux=D("2"), duree_mois=120, date_premiere_echeance=date(2026, 1, 5), **kw)

    def _montant(self, pret):
        e = pret.echeancier()[10]
        return str(-(e["mensualite"] + e["assurance"]))

    def test_chaque_echeance_prend_le_bien_de_son_pret(self):
        lilas, roses = self._pret(self.bien, "A1", "10000"), self._pret(self.bien2, "B2", "50000")
        for pret, bien in ((lilas, self.bien), (roses, self.bien2)):
            p = self.proposer(self.ligne("PRLV CREDIT MUTUEL", self._montant(pret), date(2026, 11, 5)))
            self.assertEqual((p.nature, p.pret, p.bien), ("pret", pret, bien))

    def test_pret_sans_bien_pris_de_ses_lots_finances(self):
        from .models import PretLot

        pret = self._pret(None, "C3", "20000")
        PretLot.objects.create(pret=pret, lot=self.bail.lot)
        p = self.proposer(self.ligne("PRLV CREDIT MUTUEL", self._montant(pret), date(2026, 11, 5)))
        self.assertEqual((p.pret, p.bien), (pret, self.bien))

    def test_bien_preselectionne_dans_le_releve(self):
        roses = self._pret(self.bien2, "B2", "50000")
        self.ligne("PRLV CREDIT MUTUEL", self._montant(roses), date(2026, 11, 5))
        html = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=toutes").content.decode()
        self.assertIn(f'<option value="{self.bien2.pk}" selected>Les Roses (Lyon)</option>', html)


class NumeroPretCreditMutuelTests(Base):
    """« ECH PRET CAP+IN 07315 200281 11 » : n° du prêt 10278 07315 00020028111 écrit sans zéros et coupé (SCI ALFAB)."""

    def _pret(self, ref, montant="100000", bien=None, **kw):
        return Pret.objects.create(proprietaire=self.proprio, bien=bien or self.bien, banque="Crédit Mutuel", reference=ref,
                                   montant=D(montant), taux=D("2"), duree_mois=240, date_premiere_echeance=date(2024, 2, 5), **kw)

    def test_numero_complet_reconnu_dans_le_libelle_coupe(self):
        p11, p08 = self._pret("10278 07315 00020028111"), self._pret("10278 07315 00020028108", "50000")
        for fin, pret in (("11", p11), ("08", p08)):
            p = self.proposer(self.ligne(f"ECH PRET CAP+IN 07315 200281 {fin}", "-1693.91", date(2025, 12, 6)))
            self.assertEqual((p.nature, p.certitude, p.pret, p.bien), ("pret", rapprochement.SURE, pret, self.bien))

    def test_numero_saisi_sans_espaces_ni_banque(self):
        pret = self._pret("00020028111")
        p = self.proposer(self.ligne("ECH PRET CAP+IN 07315 200281 11", "-1693.91", date(2025, 12, 6)))
        self.assertEqual(p.pret, pret)

    def test_montant_proche_avec_libelle_de_pret(self):
        pret = self._pret("")
        e = next(x for x in pret.echeancier() if x["date"].year == 2025 and x["date"].month == 12)
        m = -(e["mensualite"] + e["assurance"] - D("1.20"))
        p = self.proposer(self.ligne("ECH PRET CAP+IN 99999", str(m), date(2025, 12, 6)))
        self.assertEqual((p.nature, p.certitude, p.pret), ("pret", rapprochement.VERIFIER, pret))
        self.assertIn("montant proche", p.pourquoi)
        # sans libellé de prêt, pas de rapprochement approximatif
        self.assertNotEqual(self.proposer(self.ligne("PRLV EDF", str(m), date(2025, 12, 6))).nature, "pret")

    def test_aucun_pret_dit_quoi_faire(self):
        p = self.proposer(self.ligne("ECH PRET CAP+IN 07315 200281 11", "-1693.91", date(2025, 12, 6)))
        self.assertEqual(p.certitude, rapprochement.AUCUNE)
        self.assertIn("aucun prêt enregistré", p.titre)

    def test_pret_d_un_bien_hors_du_compte(self):
        autre = Bien.objects.create(proprietaire=self.proprio, nom="Pontcharra", adresse="2 rue", code_postal="38530", ville="Pontcharra")
        self.compte.biens.add(self.bien)
        self._pret("10278 07315 00020028111", bien=autre)
        p = self.proposer(self.ligne("ECH PRET CAP+IN 07315 200281 11", "-1693.91", date(2025, 12, 6)))
        self.assertEqual(p.certitude, rapprochement.AUCUNE)
        self.assertIn("hors de ce compte", p.titre)

    def test_credit_mutuel_seul_n_est_pas_un_pret(self):
        p = self.proposer(self.ligne("PRLV CREDIT MUTUEL ASSURANCES", "-42.00", date(2025, 12, 6)))
        self.assertNotIn("prêt", p.titre.lower())
