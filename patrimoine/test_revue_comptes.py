"""Revue des comptes (ex « Évolution des dépenses ») : recettes réelles par année et par mois, et corrections faites
depuis le détail d'une case (supprimer un doublon, changer le bien d'une facture) dans le respect des verrous.
Données fictives."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from . import revue_comptes as rc, soldes, synthese_depenses as sd
from .models import (AnneeCloturee, Bail, Bien, CompteBancaire, Echeance, LigneReleve, Lot, Paiement, PieceComptable,
                     Proprietaire, SaisieBloquee, Versement)

D = Decimal


class Base(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.sci = Proprietaire.objects.create(nom="SCI Fictive", type=Proprietaire.Type.SCI_IR)
        moi = Proprietaire.objects.create(nom="Moi", type=Proprietaire.Type.NOM_PROPRE)
        commun = {"adresse": "1 rue", "code_postal": "69000", "ville": "Lyon"}
        self.a = Bien.objects.create(proprietaire=self.sci, nom="Immeuble A", regime_fiscal="sci_ir", **commun)
        self.b = Bien.objects.create(proprietaire=self.sci, nom="Immeuble B", regime_fiscal="sci_ir", **commun)
        self.s = Bien.objects.create(proprietaire=moi, nom="Studio LMNP", regime_fiscal="lmnp", **commun)
        self.lot_a = Lot.objects.create(bien=self.a, designation="Apt 1", type=Lot.Type.APPARTEMENT)
        self.lot_s = Lot.objects.create(bien=self.s, designation="Studio", type=Lot.Type.APPARTEMENT)
        self.bail_a = Bail.objects.create(lot=self.lot_a, date_debut=date(2024, 1, 1), loyer_hc=D("600"))
        self.bail_s = Bail.objects.create(lot=self.lot_s, date_debut=date(2024, 1, 1), loyer_hc=D("400"))
        self.compte = CompteBancaire.objects.create(proprietaire=self.sci, nom="Compte SCI", mode=CompteBancaire.Mode.RELEVE)

    def loyer(self, bail, mois, recu_le, montant):
        e = Echeance.objects.create(bail=bail, periode=date(2025, mois, 1), loyer_hc=montant, date_exigibilite=date(2025, mois, 1))
        return Paiement.recu(e, recu_le, montant)

    def facture(self, bien=None, montant="120", jour=date(2025, 3, 10), **kw):
        bien = bien or self.a
        code = {"rubrique": "pno"} if bien.comptabilite == "lmnp" else {"ligne": "8"}
        return PieceComptable.objects.create(bien=bien, date=jour, fournisseur="Assureur", libelle="PNO", montant=D(montant),
                                             **{**code, **kw})

    def ligne_releve(self, piece=None, versement=None, jour=date(2025, 3, 12), montant="-120"):
        return LigneReleve.objects.create(compte=self.compte, date=jour, libelle="PRLV", montant=D(montant), piece=piece,
                                          versement=versement, statut=LigneReleve.Statut.RAPPROCHEE, cree=True,
                                          nature="depense" if piece else "loyer")


class RecettesTests(Base):
    def test_loyers_reels_par_annee_et_par_mois(self):
        self.loyer(self.bail_a, 1, date(2025, 2, 3), D("600"))  # 2072 : compté au mois du paiement
        self.loyer(self.bail_s, 3, date(2025, 4, 2), D("400"))  # LMNP : compté au mois du loyer
        PieceComptable.objects.create(bien=self.a, date=date(2025, 5, 2), libelle="Indemnité assurance", montant=D("250"), ligne="3")
        self.facture()
        r = sd.synthese([2024, 2025], sd.biens_du_perimetre())
        recettes = {l["code"]: l for l in r["recettes"]}
        self.assertEqual(recettes["loyers"]["valeurs"][1], D("1000"))
        self.assertEqual(recettes["autres_recettes"]["valeurs"][1], D("250"))
        self.assertEqual(r["totaux_recettes"][1], D("1250"))
        # dépenses : PNO 120 + forfait 20 € du lot de l'immeuble A
        self.assertEqual(r["resultat"][1], D("1250") - r["totaux"][1])
        m = sd.par_mois([2025], [self.a, self.s])
        loyers = next(l for l in m["recettes"] if l["code"] == "loyers")["annees"][0]["mois"]
        self.assertEqual((loyers[1], loyers[2], loyers[0]), (D("600"), D("400"), D("0")))

    def test_aucune_estimation_selon_le_bail(self):
        # bail en cours mais aucun paiement : rien n'est compté (pas de loyer « selon le bail »)
        r = sd.synthese([2025], [self.s, self.a])
        self.assertEqual(r["recettes"], [])
        self.assertEqual(r["totaux_recettes"], [D("0")])

    def test_page_par_annee_et_detail_des_recettes(self):
        p = self.loyer(self.bail_a, 1, date(2025, 2, 3), D("600"))
        url = reverse("evolution_depenses")
        page = self.client.get(f"{url}?debut=2024&fin=2025").content.decode()
        for texte in ("Revue des comptes", "Recettes", "Loyers des baux", "Total des recettes", "Total des dépenses",
                      "Recettes − dépenses"):
            self.assertIn(texte, page)
        self.assertIn("nature=loyers&amp;annee=2025", page)
        page = self.client.get(f"{url}?vue=mois&annee=2025").content.decode()
        self.assertIn("nature=loyers&amp;annee=2025&amp;mois=2", page)
        detail = self.client.get(f"{reverse('evolution_depenses_detail')}?annee=2025&nature=loyers&vue=annees").content.decode()
        self.assertIn("Loyers des baux · toute l&#x27;année 2025", detail)
        self.assertIn(reverse("admin:patrimoine_versement_change", args=[p.versement_id]), detail)
        self.assertIn("saisi à la main", detail)
        self.assertIn("Retour à la revue par année", detail)

    def test_ancienne_adresse_redirige(self):
        r = self.client.get("/comptabilite/evolution-des-depenses/?vue=mois")
        self.assertRedirects(r, "/comptabilite/revue-des-comptes/?vue=mois", fetch_redirect_response=False)


class CorrectionsTests(Base):
    def corriger(self, **data):
        return self.client.post(reverse("revue_comptes_corriger"), {"next": "/comptabilite/revue-des-comptes/", **data}, follow=True)

    def test_doublon_signale_et_supprime(self):
        f1 = self.facture()
        f2 = self.facture(jour=date(2025, 3, 20))
        d = sd.detail_case([self.a], 2025, 3, "assurance")
        self.assertEqual(rc.doublons_pieces([l["piece"] for l in d["lignes"]]), {f1.pk: f2, f2.pk: f1})
        page = self.client.get(f"{reverse('evolution_depenses_detail')}?annee=2025&mois=3&nature=assurance").content.decode()
        self.assertIn("doublon possible", page)
        self.assertIn("Supprimer (doublon)", page)
        r = self.corriger(action="supprimer_piece", pk=f2.pk)
        self.assertContains(r, "supprimée")
        self.assertEqual(list(PieceComptable.objects.values_list("pk", flat=True)), [f1.pk])

    def test_doublon_relie_au_releve_la_ligne_passe_sur_l_autre(self):
        f1 = self.facture()
        f2 = self.facture(jour=date(2025, 3, 15))
        l = self.ligne_releve(piece=f1)
        self.assertIn("maintenant reliée", rc.supprimer_piece(f1))
        l.refresh_from_db()
        self.assertEqual(l.piece_id, f2.pk)
        self.assertFalse(l.cree)  # défaire la ligne plus tard ne supprimera pas la facture gardée
        f2.refresh_from_db()
        self.assertEqual(f2.date_paiement, date(2025, 3, 12))

    def test_releve_sans_double_refuse(self):
        f1 = self.facture()
        self.ligne_releve(piece=f1)
        with self.assertRaisesMessage(rc.Refus, "reliée au relevé"):
            rc.supprimer_piece(f1)
        self.assertTrue(PieceComptable.objects.filter(pk=f1.pk).exists())

    def test_changer_de_bien(self):
        f = self.facture()
        r = self.corriger(action="changer_bien", pk=f.pk, bien=self.b.pk)
        self.assertContains(r, "passée de Immeuble A à Immeuble B")
        f.refresh_from_db()
        self.assertEqual(f.bien_id, self.b.pk)
        # LMNP : pas la même codification, refusé
        with self.assertRaisesMessage(rc.Refus, "ne se déclare pas de la même façon"):
            rc.changer_bien(f, self.s)
        self.assertNotIn(self.s, rc.biens_possibles(f, 2025))

    def test_verrous_respectes(self):
        f = self.facture()
        # « Bloquer la saisie » sur le bien visé
        SaisieBloquee.objects.create(bien=self.b, annee=2025)
        with self.assertRaisesMessage(rc.Refus, "Immeuble B"):
            rc.changer_bien(f, self.b)
        # saisie du bien de la facture bloquée : ni changement ni suppression, la page affiche le cadenas
        SaisieBloquee.objects.create(bien=self.a, annee=2025)
        self.assertIsNotNone(rc.verrou_piece(f))
        r = self.corriger(action="supprimer_piece", pk=f.pk)
        self.assertTrue(PieceComptable.objects.filter(pk=f.pk).exists())
        page = self.client.get(f"{reverse('evolution_depenses_detail')}?annee=2025&mois=3&nature=assurance").content.decode()
        self.assertIn("🔒 verrouillée", page)
        self.assertNotIn("Supprimer (doublon)", page)

    def test_annee_cloturee_et_compte_verrouille(self):
        f = self.facture()
        AnneeCloturee.objects.create(annee=2025)
        with self.assertRaises(rc.Refus):
            rc.supprimer_piece(f)
        AnneeCloturee.objects.all().delete()
        self.ligne_releve(piece=f)
        self.facture(jour=date(2025, 3, 15))
        soldes.verrouiller(self.compte, 2025)
        with self.assertRaises(rc.Refus):
            rc.supprimer_piece(f)
        self.assertEqual(PieceComptable.objects.count(), 2)

    def test_paiement_en_double(self):
        p1 = self.loyer(self.bail_a, 2, date(2025, 2, 3), D("600"))
        v2 = Versement.objects.create(bail=self.bail_a, date=date(2025, 2, 5), montant=D("600"))
        Paiement.objects.create(echeance=p1.echeance, versement=v2, date=v2.date, montant=D("600"))
        d = sd.detail_case([self.a], 2025, 2, "loyers")
        self.assertEqual(rc.doublons_versements(d["recettes"]), {p1.versement_id: v2.pk, v2.pk: p1.versement_id})
        self.assertEqual(d["total"], D("1200"))
        page = self.client.get(f"{reverse('evolution_depenses_detail')}?annee=2025&mois=2&nature=loyers").content.decode()
        self.assertIn("Supprimer ce paiement (doublon)", page)
        r = self.corriger(action="supprimer_versement", pk=v2.pk)
        self.assertContains(r, "supprimé")
        self.assertEqual(sd.detail_case([self.a], 2025, 2, "loyers")["total"], D("600"))

    def test_paiement_du_releve_ou_verrouille_garde(self):
        p = self.loyer(self.bail_a, 2, date(2025, 2, 3), D("600"))
        v = p.versement
        l = self.ligne_releve(versement=v, montant="600")
        with self.assertRaisesMessage(rc.Refus, "relevé de banque"):
            rc.supprimer_versement(v)
        l.delete()
        SaisieBloquee.objects.create(bien=self.a, annee=2025)
        with self.assertRaises(rc.Refus):
            rc.supprimer_versement(v)
        self.assertTrue(Versement.objects.filter(pk=v.pk).exists())

    def test_retour_seulement_dans_l_appli(self):
        f = self.facture()
        r = self.client.post(reverse("revue_comptes_corriger"), {"next": "https://ailleurs.example/", "action": "changer_bien",
                                                                  "pk": f.pk, "bien": self.b.pk})
        self.assertEqual(r["Location"], reverse("evolution_depenses"))
