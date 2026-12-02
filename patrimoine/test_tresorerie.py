"""Solde du compte à la date des dernières lignes remontées, prévision de trésorerie et alertes de l'accueil.
Toutes les données sont fictives."""
from datetime import date
from decimal import Decimal
from unittest import mock

from . import rappels, tresorerie
from .models import AgenceGestion, DepenseRecurrente, ExerciceBancaire, ImportReleve, OperationPrevue, PieceComptable, Pret
from .test_banque import Base

D = Decimal
JOUR = date(2026, 11, 20)


class TresorerieBase(Base):
    def releve(self, fin, solde, fmt="OFX"):
        return ImportReleve.objects.create(compte=self.compte, fichier="releve.ofx", format=fmt, date_debut=date(2026, 11, 1),
                                           date_fin=fin, solde_debut=D("0"), solde_fin=D(solde))


class SoldeActuelTests(TresorerieBase):
    def test_solde_de_la_banque_plus_les_lignes_arrivees_apres(self):
        self.releve(date(2026, 11, 10), "1500")
        self.ligne("VIR DURAND", "840", date(2026, 11, 8))  # déjà dans le solde du 10/11
        self.ligne("PRLV EDF", "-86.40", date(2026, 11, 14))
        s = tresorerie.solde_actuel(self.compte)
        self.assertEqual((s.date, s.solde), (date(2026, 11, 14), D("1413.60")))
        self.assertIn("10/11/2026", s.origine)

    def test_synchro_plus_recente_que_la_derniere_ligne(self):
        self.ligne("VIR DURAND", "840", date(2026, 11, 8))
        self.releve(date(2026, 11, 19), "-25", fmt="API")
        s = tresorerie.solde_actuel(self.compte)
        self.assertEqual((s.date, s.solde, s.negatif), (date(2026, 11, 19), D("-25"), True))
        self.assertIn("synchronisation", s.origine)

    def test_sans_solde_de_banque_solde_au_1er_janvier_plus_les_lignes(self):
        ExerciceBancaire.objects.create(compte=self.compte, annee=2026, solde_initial=D("200"))
        self.ligne("VIR DURAND", "840", date(2026, 3, 5))
        self.ligne("PRLV EDF", "-1100", date(2026, 11, 8))
        s = tresorerie.solde_actuel(self.compte)
        self.assertEqual((s.date, s.solde), (date(2026, 11, 8), D("-60")))

    def test_rien_de_connu(self):
        self.assertIsNone(tresorerie.solde_actuel(self.compte))
        self.ligne("VIR DURAND", "840")
        self.assertIsNone(tresorerie.solde_actuel(self.compte))  # des lignes mais aucun solde de départ


class PrevisionTests(TresorerieBase):
    def setUp(self):
        super().setUp()
        self.releve(JOUR, "100")
        self.pret = Pret.objects.create(proprietaire=self.proprio, bien=self.bien, banque="Banque fictive", montant=D("12000"),
                                        taux=D("1.2"), duree_mois=120, date_premiere_echeance=date(2026, 1, 10))
        DepenseRecurrente.objects.create(bien=self.bien, fournisseur="Impôts", libelle="Taxe foncière", montant=D("1200"),
                                         frequence=DepenseRecurrente.Frequence.ANNUELLE, premiere_echeance=date(2026, 12, 15), ligne="227")

    def test_loyers_attendus_pret_depense_recurrente_et_operation_prevue(self):
        OperationPrevue.objects.create(compte=self.compte, libelle="Apport de Paul", sens=OperationPrevue.Sens.ENTREE,
                                       montant=D("2000"), date=date(2026, 12, 18))
        p = tresorerie.prevision(self.compte, JOUR, 30)
        echeance = next(e for e in self.pret.echeancier() if e["date"] == date(2026, 12, 10))
        lignes = [(m["date"], m["nature"], m["montant"]) for m in p.mouvements]
        self.assertEqual(lignes, [
            (date(2026, 12, 1), "loyer", D("65")), (date(2026, 12, 5), "loyer", D("840")),
            (date(2026, 12, 10), "pret", -(echeance["mensualite"] + echeance["assurance"])),
            (date(2026, 12, 15), "depense", D("-1200")), (date(2026, 12, 18), "prevue", D("2000"))])
        # les loyers de novembre (échus avant le solde du 20/11, pas payés) ne sont pas comptés : en retard
        self.assertEqual((p.retards, p.retards_montant), (4, D("1810")))  # octobre et novembre
        self.assertEqual(p.premier_negatif["date"], date(2026, 12, 15))
        self.assertEqual(p.solde_final, sum((m[2] for m in lignes), D("100")))

    def test_loyer_genere_pas_compte_deux_fois_et_paye_exclu(self):
        from .models import Echeance

        Echeance.generer_pour_mois(date(2026, 12, 1))
        Echeance.objects.filter(bail=self.garage, periode=date(2026, 12, 1)).update(statut=Echeance.Statut.PAYE)
        p = tresorerie.prevision(self.compte, JOUR, 30)
        self.assertEqual([m["montant"] for m in p.mouvements if m["nature"] == "loyer"], [D("840")])

    def _payer(self, bail, periode, jour, montant):
        from .models import Echeance, Paiement, Versement

        Echeance.generer_pour_mois(periode)
        e = Echeance.objects.get(bail=bail, periode=periode)
        v = Versement.objects.create(bail=bail, date=jour, montant=D(montant))
        Paiement.objects.create(echeance=e, versement=v, date=jour, montant=D(montant))
        return e, v

    def test_loyer_paye_d_avance_montre_deja_dans_le_solde(self):
        # le locataire a payé décembre le 18/11, avant le solde du 20/11 : l'argent y est déjà
        self._payer(self.bail, date(2026, 12, 1), date(2026, 11, 18), "840")
        p = tresorerie.prevision(self.compte, JOUR, 30)
        apt = [m for m in p.mouvements if "Apt 1er" in m["libelle"]]
        self.assertEqual([(m["date"], m["nature"], m["montant"]) for m in apt], [(date(2026, 12, 5), "deja", D("0"))])
        self.assertIn("déjà reçus le 18/11/2026", apt[0]["detail"])
        self.assertEqual(p.entrees, D("65"))  # seulement le garage

    def test_paiement_saisi_apres_le_solde_pas_encore_sur_le_releve_compte(self):
        # loyer de décembre encaissé à la main le 22/11, la banque n'a remonté les lignes que jusqu'au 20/11
        self._payer(self.bail, date(2026, 12, 1), date(2026, 11, 22), "840")
        p = tresorerie.prevision(self.compte, JOUR, 30)
        apt = [(m["date"], m["nature"], m["montant"]) for m in p.mouvements if "Apt 1er" in m["libelle"]]
        self.assertEqual(apt, [(date(2026, 11, 22), "loyer", D("840"))])

    def test_paiement_deja_rapproche_du_releve_pas_compte_deux_fois(self):
        e, v = self._payer(self.bail, date(2026, 12, 1), date(2026, 11, 22), "840")
        ligne = self.ligne("VIR DURAND", "840", date(2026, 11, 19))
        ligne.versement = v
        ligne.save()
        p = tresorerie.prevision(self.compte, JOUR, 30)
        self.assertEqual([m["nature"] for m in p.mouvements if "Apt 1er" in m["libelle"]], ["deja"])

    def test_page_montre_loyer_deja_paye_et_biens_du_compte(self):
        self._payer(self.bail, date(2026, 12, 1), date(2026, 11, 18), "840")
        with mock.patch("django.utils.timezone.localdate", return_value=JOUR):
            r = self.client.get(f"/loyers/tresorerie/?compte={self.compte.pk}&jours=30")
        self.assertContains(r, "Loyer déjà payé")
        self.assertContains(r, "déjà dans le solde")
        self.assertContains(r, "Biens de ce compte : tous ceux de SCI Lilas")

    def test_bien_gere_par_une_agence_sans_loyers(self):
        self.bien.agence = AgenceGestion.objects.create(nom="Agence fictive")
        self.bien.save()
        p = tresorerie.prevision(self.compte, JOUR, 30)
        self.assertFalse([m for m in p.mouvements if m["nature"] == "loyer"])

    def test_facture_a_payer_comptee_facture_rapprochee_non(self):
        PieceComptable.objects.create(bien=self.bien, date=date(2026, 11, 25), fournisseur="Plombier", montant=D("300"), ligne="224")
        payee = PieceComptable.objects.create(bien=self.bien, date=date(2026, 11, 26), fournisseur="Peintre", montant=D("500"), ligne="224")
        ligne = self.ligne("PEINTRE", "-500", date(2026, 11, 19))
        ligne.piece = payee
        ligne.save()
        p = tresorerie.prevision(self.compte, JOUR, 30)
        self.assertEqual([(m["date"], m["montant"]) for m in p.mouvements if m["nature"] == "facture"], [(date(2026, 11, 25), D("-300"))])

    def test_operation_mensuelle_repetee_jusqu_a_la_fin(self):
        op = OperationPrevue.objects.create(compte=self.compte, libelle="Impôt sur le revenu", montant=D("150"), date=date(2026, 9, 15),
                                            repetition=OperationPrevue.Repetition.MENSUELLE, fin=date(2027, 1, 15))
        self.assertEqual(op.dates(JOUR, date(2027, 6, 1)), [date(2026, 11, 15).replace(month=12), date(2027, 1, 15)])
        self.assertEqual(op.montant_signe, D("-150"))


class AlertesTests(TresorerieBase):
    def test_solde_negatif_en_tete_de_l_accueil(self):
        self.releve(JOUR, "-42.50")
        items = [i for i in rappels.a_faire(JOUR) if i["genre"] == "tresorerie"]
        self.assertEqual(len(items), 1)
        self.assertIn("Solde négatif : −42,50 € au 20/11/2026", items[0]["titre"])
        self.assertTrue(items[0]["important"])
        self.assertIn(f"/loyers/tresorerie/?compte={self.compte.pk}", items[0]["url"])

    def test_solde_prevu_negatif(self):
        self.releve(JOUR, "100")
        OperationPrevue.objects.create(compte=self.compte, libelle="CFE", montant=D("1500"), date=date(2026, 12, 15))
        items = [i for i in rappels.a_faire(JOUR) if i["genre"] == "tresorerie"]
        self.assertEqual(len(items), 1)
        self.assertIn("Solde prévu négatif le 15/12/2026", items[0]["titre"])

    def test_pas_d_alerte_au_dela_de_60_jours_ni_si_positif(self):
        self.releve(JOUR, "100")
        OperationPrevue.objects.create(compte=self.compte, libelle="CFE", montant=D("5000"), date=date(2027, 3, 15))
        self.assertFalse([i for i in rappels.a_faire(JOUR) if i["genre"] == "tresorerie"])

    def test_accueil_affiche_l_alerte(self):
        self.releve(JOUR, "-42.50")
        with mock.patch("django.utils.timezone.localdate", return_value=JOUR):
            r = self.client.get("/admin/")
        self.assertContains(r, "Solde négatif")


class PageTresorerieTests(TresorerieBase):
    def test_page_prevision_et_menu(self):
        self.releve(JOUR, "100")
        OperationPrevue.objects.create(compte=self.compte, libelle="CFE", montant=D("1500"), date=date(2026, 12, 15))
        with mock.patch("django.utils.timezone.localdate", return_value=JOUR):
            r = self.client.get(f"/loyers/tresorerie/?compte={self.compte.pk}&jours=30")
        self.assertContains(r, "Le solde passe sous zéro le 15/12/2026")
        self.assertContains(r, "Loyer attendu")
        self.assertContains(r, "Opération prévue")
        self.assertContains(r, 'href="/loyers/tresorerie/"')  # entrée « Trésorerie » du menu Banque

    def test_compte_sans_solde(self):
        r = self.client.get("/loyers/tresorerie/")
        self.assertContains(r, "Solde inconnu")

    def test_ajout_operation_prevue_revient_sur_la_prevision(self):
        r = self.client.post("/admin/patrimoine/operationprevue/add/", {
            "compte": self.compte.pk, "libelle": "Impôt", "sens": "sortie", "montant": "300", "date": "15/12/2026",
            "repetition": "une_fois", "fin": "", "notes": ""})
        self.assertRedirects(r, f"/loyers/tresorerie/?compte={self.compte.pk}", fetch_redirect_response=False)
        self.assertEqual(OperationPrevue.objects.get().montant_signe, D("-300"))

    def test_releve_affiche_le_solde_actuel(self):
        self.releve(JOUR, "1234.56")
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}")
        self.assertContains(r, "Solde au 20/11/2026")
        self.assertContains(r, "234,56\u00a0€")
