"""Comptes courants d'associés : changer l'associé des lignes cochées, et note de frais (dépense payée par un associé avec
sa carte personnelle, portée à son compte courant). Données fictives."""
from datetime import date
from decimal import Decimal as D

from . import rapprochement, tresorerie
from .models import Associe, ExerciceBancaire, LigneReleve, PieceComptable
from .test_banque import Base


class ChangerAssocieTests(Base):
    def setUp(self):
        super().setUp()
        type(self.proprio).objects.filter(pk=self.proprio.pk).update(type="sci_is")  # comptes courants : sociétés à l'IS
        self.proprio.refresh_from_db()
        Associe.objects.create(proprietaire=self.proprio, nom="Durand Anne")
        self.l1 = self.ligne("VIR MARTIN", "1000", jour=date(2026, 3, 1))
        self.l2 = self.ligne("VIR MARTIN BIS", "200", jour=date(2026, 4, 1))
        LigneReleve.objects.filter(pk__in=[self.l1.pk, self.l2.pk]).update(statut=LigneReleve.Statut.RAPPROCHEE, nature="tresorerie",
                                                                            associe="Martin Paul")
        self.url = f"/loyers/comptes-courants/{self.proprio.pk}/"

    def test_coches_et_fenetre_affichees(self):
        r = self.client.get(self.url)
        self.assertContains(r, f'value="ligne:{self.l1.pk}"')
        self.assertContains(r, "Changer l'associé")

    def test_changer_l_associe_des_lignes_cochees(self):
        r = self.client.post(self.url, {"action": "changer_associe", "nouvel_associe": "Durand Anne", "mouvement": [f"ligne:{self.l1.pk}"]})
        self.assertEqual(r.status_code, 302)
        self.l1.refresh_from_db(), self.l2.refresh_from_db()
        self.assertEqual((self.l1.associe, self.l2.associe), ("Durand Anne", "Martin Paul"))
        cc = {c["associe"]: c["solde"] for c in rapprochement.comptes_courants(self.proprio)}
        self.assertEqual(cc, {"Durand Anne": D("1000"), "Martin Paul": D("200")})

    def test_associe_inconnu_refuse(self):
        self.client.post(self.url, {"action": "changer_associe", "nouvel_associe": "Inconnu", "mouvement": [f"ligne:{self.l1.pk}"]})
        self.l1.refresh_from_db()
        self.assertEqual(self.l1.associe, "Martin Paul")

    def test_annee_verrouillee_refusee(self):
        ExerciceBancaire.objects.create(compte=self.compte, annee=2026, verrouille=True)
        self.client.post(self.url, {"action": "changer_associe", "nouvel_associe": "Durand Anne", "mouvement": [f"ligne:{self.l1.pk}"]})
        self.l1.refresh_from_db()
        self.assertEqual(self.l1.associe, "Martin Paul")


class NoteDeFraisTests(Base):
    def setUp(self):
        super().setUp()
        type(self.proprio).objects.filter(pk=self.proprio.pk).update(type="sci_is")  # comptes courants : sociétés à l'IS
        self.proprio.refresh_from_db()
        self.url = f"/loyers/comptes-courants/{self.proprio.pk}/"

    def note(self, **kw):
        return PieceComptable.objects.create(**{"bien": self.bien, "date": date(2026, 5, 10), "fournisseur": "Leroy Bricolage",
                                                "libelle": "Joint", "montant": D("42.50"), "ligne": "9", "payee_par_associe": "Martin Paul",
                                                "date_paiement": date(2026, 5, 10), **kw})

    def test_saisie_par_la_fiche_facture(self):
        r = self.client.get("/admin/patrimoine/piececomptable/add/")
        self.assertContains(r, "ayée par l&#x27;associé (note de frais)")
        r = self.client.post("/admin/patrimoine/piececomptable/add/", {
            "bien": self.bien.pk, "date": "2026-05-10", "fournisseur": "Leroy Bricolage", "montant": "42.50", "libelle": "Joint",
            "ligne": "9", "payee_par_associe": "Martin Paul", "immo_categorie": "mobilier"})
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["adminform"].form.errors)
        p = PieceComptable.objects.get()
        self.assertEqual((p.payee_par_associe, p.date_paiement), ("Martin Paul", date(2026, 5, 10)))  # payée le jour de la facture

    def test_associe_d_un_autre_proprietaire_refuse(self):
        r = self.client.post("/admin/patrimoine/piececomptable/add/", {
            "bien": self.bien.pk, "date": "2026-05-10", "fournisseur": "X", "montant": "10", "ligne": "9", "payee_par_associe": "Quelqu'un"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(PieceComptable.objects.exists())

    def test_apport_au_compte_courant(self):
        p = self.note()
        (c,) = rapprochement.detail_comptes_courants(self.proprio)
        self.assertEqual((c["associe"], c["apports"], c["solde"]), ("Martin Paul", D("42.50"), D("42.50")))
        self.assertEqual(c["mouvements"][0]["type"], "note")
        # remboursement par virement de la société : solde à zéro
        l = self.ligne("VIR VERS MARTIN PAUL", "-42.50", jour=date(2026, 6, 1))
        LigneReleve.objects.filter(pk=l.pk).update(statut=LigneReleve.Statut.RAPPROCHEE, nature="tresorerie", associe="Martin Paul")
        self.assertEqual(rapprochement.comptes_courants(self.proprio)[0]["solde"], D("0"))
        r = self.client.get(self.url)
        self.assertContains(r, "Note de frais : Leroy Bricolage – Joint")
        self.assertContains(r, f'value="note:{p.pk}"')
        r = self.client.post(self.url, {"action": "changer_associe", "nouvel_associe": "Martin Paul", "mouvement": [f"note:{p.pk}"]})
        self.assertEqual(r.status_code, 302)

    def test_pas_proposee_au_releve_ni_a_payer(self):
        self.note(date=date(2026, 11, 5), date_paiement=date(2026, 11, 5))
        p = self.proposer(self.ligne("CB LEROY BRICOLAGE", "-42.50", jour=date(2026, 11, 8)))
        self.assertNotEqual(p.nature, "facture")  # la banque de la société ne l'a pas payée
        self.assertIsNone(rapprochement.depense_deja_saisie(self.bien, D("42.50"), date(2026, 11, 8)))
        self.assertEqual(tresorerie._depenses([self.bien], date(2026, 11, 1), date(2026, 12, 31)), [])
