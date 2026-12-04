"""Compte de trésorerie (épargne, placement) qui ne se synchronise pas : motif « Depuis ou vers autre compte de
trésorerie », ligne en face créée sur ce compte, solde de départ, contrôle du solde, prévision et recodage d'une ligne
saisie par erreur en mouvement d'associé. Toutes les données sont fictives."""
from datetime import date
from decimal import Decimal

from . import rapprochement, soldes, tresorerie
from .models import CompteBancaire, ExerciceBancaire, LigneReleve, Pret, RegleRapprochement
from .test_banque import Base

D = Decimal
URL = "/loyers/releve-de-banque/"


class CompteTresorerieTests(Base):
    def setUp(self):
        super().setUp()
        self.placement = CompteBancaire.objects.create(proprietaire=self.proprio, nom="Compte à terme", placement=True,
                                                       iban="FR76 3000 4000 0312 3456 7890 143", solde_initial=D("20000"),
                                                       date_solde_initial=date(2026, 6, 30))

    def choisir(self, ligne, action="choisir", **donnees):
        return self.client.post(f"{URL}?compte={ligne.compte_id}", {"action": action, "ligne": ligne.pk, **donnees})

    def test_motif_et_ligne_en_face_creee(self):
        l = self.ligne("VIR SEPA PLACEMENT TRESO", "-5000", date(2026, 11, 10))
        self.choisir(l, nature="virement", compte_lie=self.placement.pk)
        l.refresh_from_db()
        self.assertEqual((l.statut, l.nature, l.compte_lie), ("rapprochee", "virement", self.placement))
        en_face = self.placement.lignes.get()
        self.assertEqual((en_face.montant, en_face.date, en_face.miroir, en_face.contrepartie), (D("5000"), l.date, True, l))
        self.assertEqual(l.contrepartie, en_face)
        self.assertEqual(rapprochement.comptes_courants(self.proprio), [])  # pas un compte courant d'associé
        r = self.client.get(f"{URL}?compte={self.compte.pk}&onglet=faites")
        self.assertContains(r, "Depuis ou vers autre compte de trésorerie")
        self.assertContains(r, "Compte à terme")

    def test_choix_propose_dans_la_liste(self):
        self.ligne("VIR QUELCONQUE", "-100")
        r = self.client.get(f"{URL}?compte={self.compte.pk}&onglet=aucune")
        self.assertContains(r, 'value="virement"')
        self.assertContains(r, "depuis ou vers autre compte de trésorerie")

    def test_numero_du_compte_dans_le_libelle_sure(self):
        p = self.proposer(self.ligne("VIR VERS CPTE 12345678901 TRESO", "-3000"))
        self.assertEqual((p.nature, p.compte_lie, p.certitude), ("virement", self.placement, rapprochement.SURE))

    def test_solde_de_depart_et_suivi(self):
        self.assertEqual(tresorerie.solde_actuel(self.placement).solde, D("20000"))
        for jour, m in ((date(2026, 11, 10), "-5000"), (date(2026, 12, 1), "2000")):
            l = self.ligne(f"VIR {m}", m, jour)
            self.choisir(l, nature="virement", compte_lie=self.placement.pk)
        s = tresorerie.solde_actuel(self.placement)
        self.assertEqual((s.solde, s.date), (D("23000"), date(2026, 12, 1)))
        c = soldes.controle(self.placement, 2026)
        self.assertEqual((c.initial, c.mouvements, c.calcule), (D("20000"), D("3000"), D("23000")))
        self.assertIn("solde de départ", c.origine_initial)
        self.assertEqual(soldes.controle(self.placement, 2027).initial, D("23000"))  # repris l'année suivante

    def test_solde_de_depart_ramene_au_1er_janvier(self):
        self.ligne("INTERETS", "40", date(2026, 3, 31), compte=self.placement)  # avant la date : déjà dans le solde de départ
        c = soldes.controle(self.placement, 2026)
        self.assertEqual((c.initial, c.calcule), (D("19960"), D("20000")))

    def test_compte_de_tresorerie_sans_loyer_ni_pret(self):
        Pret.objects.create(proprietaire=self.proprio, bien=self.bien, banque="Banque", reference="P1", montant=D("10000"),
                            taux=D("1"), duree_mois=120, date_premiere_echeance=date(2026, 1, 5))
        self.assertTrue(soldes.prets_du_compte(self.compte).exists())
        self.assertFalse(self.placement.biens_geres().exists())
        self.assertFalse(soldes.prets_du_compte(self.placement).exists())
        p = tresorerie.prevision(self.placement, date(2026, 12, 2), 90)
        self.assertEqual([m for m in p.mouvements if m["nature"] in ("loyer", "pret")], [])
        self.assertEqual(self.proposer(self.ligne("VIR DURAND JEAN", "840")).nature, "loyer")  # le compte courant, lui, garde ses loyers

    def test_derapprocher_supprime_la_ligne_en_face(self):
        l = self.ligne("VIR TRESO", "-5000")
        self.choisir(l, nature="virement", compte_lie=self.placement.pk)
        self.client.post(f"{URL}?compte={self.compte.pk}", {"action": "derapprocher", "ligne": l.pk})
        l.refresh_from_db()
        self.assertEqual((l.statut, l.nature, l.compte_lie), ("a_traiter", "", None))
        self.assertFalse(self.placement.lignes.exists())

    def test_derapprocher_la_ligne_en_face_remet_l_origine_a_traiter(self):
        l = self.ligne("VIR TRESO", "-5000")
        self.choisir(l, nature="virement", compte_lie=self.placement.pk)
        en_face = self.placement.lignes.get()
        self.client.post(f"{URL}?compte={self.placement.pk}", {"action": "derapprocher", "ligne": en_face.pk})
        self.assertFalse(self.placement.lignes.exists())
        l.refresh_from_db()
        self.assertEqual(l.statut, "a_traiter")

    def test_recoder_un_mouvement_associe(self):
        l = self.ligne("VIR SEPA MARTIN PAUL TRESO", "-5000")
        rapprochement.appliquer(l, self.proposer(l))
        l.refresh_from_db()
        self.assertEqual(l.nature, "tresorerie")  # l'erreur : vu comme un remboursement à l'associé
        r = self.client.get(f"{URL}?compte={self.compte.pk}&onglet=faites")
        self.assertContains(r, 'name="action" value="rechoisir"')
        self.choisir(l, "rechoisir", nature="virement", compte_lie=self.placement.pk, retenir="1", motif="MARTIN PAUL TRESO")
        l.refresh_from_db()
        self.assertEqual((l.nature, l.associe, l.compte_lie), ("virement", "", self.placement))
        self.assertEqual(rapprochement.comptes_courants(self.proprio), [])
        self.assertEqual(self.placement.lignes.get().montant, D("5000"))
        regle = RegleRapprochement.objects.get()
        self.assertEqual((regle.action, regle.compte_lie), ("virement", self.placement))
        p = self.proposer(self.ligne("VIR SEPA MARTIN PAUL TRESO DEC", "-1000", date(2026, 12, 3)))
        self.assertEqual((p.nature, p.compte_lie, p.certitude), ("virement", self.placement, rapprochement.SURE))

    def test_recoder_choix_incomplet_ne_change_rien(self):
        l = self.ligne("VIR SEPA MARTIN PAUL", "-5000")
        rapprochement.appliquer(l, self.proposer(l))
        self.choisir(l, "rechoisir", nature="virement")  # sans compte
        l.refresh_from_db()
        self.assertEqual((l.statut, l.nature, l.associe), ("rapprochee", "tresorerie", "Martin Paul"))

    def test_annee_verrouillee_sur_le_compte_de_tresorerie(self):
        ExerciceBancaire.objects.create(compte=self.placement, annee=2026, verrouille=True)
        l = self.ligne("VIR TRESO", "-5000")
        self.choisir(l, nature="virement", compte_lie=self.placement.pk)
        l.refresh_from_db()
        self.assertEqual(l.statut, "a_traiter")
        self.assertFalse(self.placement.lignes.exists())

    def test_releve_importe_remplace_la_ligne_creee(self):
        from .releves import Ligne, Releve

        l = self.ligne("VIR TRESO", "-5000", date(2026, 11, 10))
        self.choisir(l, nature="virement", compte_lie=self.placement.pk)
        lu = Releve(format="CSV", lignes=[Ligne(date(2026, 11, 11), "VIR RECU SCI LILAS", D("5000"))])
        imp, _ = rapprochement.ajouter_lignes(self.placement, "releve.csv", lu)
        en_face = self.placement.lignes.get()
        self.assertEqual((en_face.libelle, en_face.miroir, en_face.releve, en_face.statut), ("VIR RECU SCI LILAS", False, imp, "rapprochee"))
        self.assertEqual(imp.retrouvees, 1)

    def test_deux_comptes_avec_releve_relies(self):
        livret = CompteBancaire.objects.create(proprietaire=self.proprio, nom="Livret")
        a = self.ligne("VIR RECU", "800", date(2026, 11, 3), compte=livret)
        b = self.ligne("VIR VERS LIVRET", "-800", date(2026, 11, 2))
        p = self.proposer(b)
        self.assertEqual((p.nature, p.contrepartie), ("virement", a))
        rapprochement.appliquer(b, p)
        a.refresh_from_db()
        self.assertEqual((a.statut, a.nature, a.compte_lie, a.contrepartie), ("rapprochee", "virement", self.compte, b))
        self.assertEqual(LigneReleve.objects.filter(miroir=True).count(), 0)

    def test_ajouter_un_mouvement_a_la_main(self):
        self.client.post(f"{URL}?compte={self.placement.pk}", {"action": "ajouter", "date": "2026-12-31", "libelle": "Intérêts",
                                                                "sens": "entree", "montant": "125,40"})
        l = self.placement.lignes.get()
        self.assertEqual((l.montant, l.manuelle, l.statut), (D("125.40"), True, "a_traiter"))

    def test_page_du_compte_de_tresorerie(self):
        r = self.client.get(f"{URL}?compte={self.placement.pk}")
        self.assertContains(r, "Compte de trésorerie")
        self.assertContains(r, "Ajouter un mouvement à la main")

    def test_solde_de_depart_et_date_ensemble(self):
        from django.core.exceptions import ValidationError

        c = CompteBancaire(proprietaire=self.proprio, nom="X", solde_initial=D("10"))
        with self.assertRaises(ValidationError):
            c.clean()


class ExportCaisseEpargneTests(Base):
    """Export CSV de la Caisse d'Épargne : référence ET « Informations complémentaires » (numéro du compte de destination)."""
    CSV = ("Date comptable;Libelle simplifie;Reference;Informations complementaires;Type operation;Debit;Credit;"
           "Date operation;Date de valeur;Pointage\r\n"
           "03/05/2026;COMPTE A COMPTE;2612311IN0057294;Vers 18715 00200 08004448282 42;Remise virement;-1000,00;;"
           "04/05/2026;03/05/2026;Non\r\n"
           "01/04/2026;INTERETS CREDITEURS;;;Frais et extournes;;+2,14;01/04/2026;01/04/2026;Non\r\n").encode()

    def test_les_deux_colonnes_de_detail_sont_lues(self):
        from .releves import lire

        r = lire("operations.csv", self.CSV)
        self.assertEqual([(l.montant, l.detail) for l in r.lignes],
                         [(D("-1000.00"), "2612311IN0057294 Vers 18715 00200 08004448282 42"), (D("2.14"), "")])

    def test_virement_vers_le_compte_courant_reconnu_par_son_numero(self):
        self.compte.iban = "FR76 1871 5002 0008 0044 4828 242"
        self.compte.save()
        excedent = CompteBancaire.objects.create(proprietaire=self.proprio, nom="Compte excédent", placement=True,
                                                 solde_initial=D("4000"), date_solde_initial=date(2025, 1, 1))
        rapprochement.importer(excedent, "operations.csv", self.CSV)
        l = excedent.lignes.get(montant=D("-1000"))
        p = rapprochement.proposer(l, rapprochement.Contexte(excedent))
        self.assertEqual((p.nature, p.compte_lie, p.certitude), ("virement", self.compte, rapprochement.SURE))
