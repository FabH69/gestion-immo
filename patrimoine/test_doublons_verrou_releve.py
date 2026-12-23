"""Relevé de banque : (1) pas de dépense en double avec une facture déjà là (taxe foncière mensualisée créée par la
dépense récurrente, reprise FEC, saisie à la main) ; (2) la validation respecte le verrou de saisie du bien
(« Bloquer la saisie » sur la 2072, déclaration effectuée, année clôturée). Données fictives."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from . import controles, rapprochement, soldes
from .models import (AnneeCloturee, Bien, CompteBancaire, DepenseRecurrente, LigneReleve, PieceComptable, Proprietaire,
                     RegleRapprochement, SaisieBloquee)

D = Decimal
A = RegleRapprochement.Action


class Base(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.sci = Proprietaire.objects.create(nom="SCI Fictive", type=Proprietaire.Type.SCI_IR)
        commun = {"adresse": "1 rue", "code_postal": "69000", "ville": "Lyon", "comptabilite": "foncier", "regime_fiscal": "sci_ir"}
        self.a = Bien.objects.create(proprietaire=self.sci, nom="Immeuble A", **commun)
        self.b = Bien.objects.create(proprietaire=self.sci, nom="Immeuble B", **commun)
        self.compte = CompteBancaire.objects.create(proprietaire=self.sci, nom="Compte SCI", banque="Banque fictive",
                                                    mode=CompteBancaire.Mode.RELEVE)

    def ligne(self, libelle="PRLV SEPA DGFIP IMPOT FONCIER", montant="-85.00", jour=date(2025, 2, 15)):
        return LigneReleve.objects.create(compte=self.compte, date=jour, libelle=libelle, montant=D(montant),
                                          empreinte=LigneReleve.calculer_empreinte(self.compte.pk, jour, D(montant), libelle,
                                                                                   LigneReleve.objects.count()))

    def regle_tf(self, bien=None):
        return RegleRapprochement.objects.create(compte=self.compte, motif="DGFIP", action=A.DEPENSE, bien=bien or self.a,
                                                 rubrique="11")

    def recurrente(self, jusqua=date(2025, 3, 31)):
        r = DepenseRecurrente.objects.create(bien=self.a, fournisseur="DGFIP", libelle="Taxe foncière", montant=D("85"), ligne="11",
                                             frequence="mensuelle", premiere_echeance=date(2025, 1, 15))
        r.generer(jusqua)
        return r

    def valider(self, ligne):
        return self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}", {"action": "valider", "ligne": ligne.pk},
                                follow=True)


class DoublonsTests(Base):
    def test_regle_relie_la_taxe_fonciere_recurrente(self):
        self.recurrente()
        self.regle_tf()
        l = self.ligne()
        p = rapprochement.proposer(l, rapprochement.Contexte(self.compte))
        self.assertEqual((p.nature, p.certitude), ("facture", rapprochement.SURE))
        self.assertEqual(p.piece.date, date(2025, 2, 15))
        self.assertIn("dépense récurrente", p.titre)
        rapprochement.appliquer(l, p)
        self.assertEqual(PieceComptable.objects.count(), 3)  # janvier, février, mars : aucune en plus
        self.assertEqual(PieceComptable.objects.get(date=date(2025, 2, 15)).date_paiement, date(2025, 2, 15))

    def test_valider_sures_ne_double_pas(self):
        self.recurrente()
        self.regle_tf()
        for jour in (date(2025, 1, 15), date(2025, 2, 17), date(2025, 3, 14)):
            self.ligne(jour=jour)
        self.assertEqual(rapprochement.valider_sures(self.compte), 3)
        self.assertEqual(PieceComptable.objects.count(), 3)
        self.assertEqual(sorted(PieceComptable.objects.values_list("date_paiement", flat=True)),
                         [date(2025, 1, 15), date(2025, 2, 17), date(2025, 3, 14)])

    def test_choix_manuel_depense_relie_et_previent(self):
        self.recurrente()
        l = self.ligne()
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                             {"action": "choisir", "ligne": l.pk, "nature": "depense", "bien": self.a.pk, "rubrique": "11"}, follow=True)
        self.assertContains(r, "existe déjà pour ce bien")
        self.assertEqual(PieceComptable.objects.count(), 3)
        l.refresh_from_db()
        self.assertEqual(l.piece.recurrence_id, DepenseRecurrente.objects.get().pk)
        self.assertIn("pas de dépense en double", l.note)

    def test_autre_montant_ou_autre_bien_cree_la_depense(self):
        self.recurrente()
        self.regle_tf(self.b)  # la taxe de l'immeuble B n'est pas celle de A
        rapprochement.appliquer(self.ligne(), rapprochement.proposer(self.ligne(), rapprochement.Contexte(self.compte)))
        self.assertEqual(PieceComptable.objects.filter(bien=self.b).count(), 1)

    def test_recurrente_ne_recree_pas_une_echeance_deja_payee_au_releve(self):
        self.regle_tf()
        l = self.ligne(jour=date(2025, 1, 16))
        rapprochement.appliquer(l, rapprochement.proposer(l, rapprochement.Contexte(self.compte)))
        self.recurrente(jusqua=date(2025, 2, 28))
        self.assertEqual(PieceComptable.objects.filter(bien=self.a).count(), 2)  # relevé de janvier + récurrente de février
        self.assertEqual(PieceComptable.objects.filter(recurrence__isnull=False).get().date, date(2025, 2, 15))

    def test_controle_des_doublons_existants(self):
        self.regle_tf()
        l = self.ligne()
        rapprochement.appliquer(l, rapprochement.proposer(l, rapprochement.Contexte(self.compte)))
        # données d'avant le correctif : la récurrente a créé la même facture quand même
        en_trop = PieceComptable.objects.create(bien=self.a, date=date(2025, 2, 15), fournisseur="DGFIP", libelle="Taxe foncière",
                                                montant=D("85"), ligne="11")
        lignes = controles.depenses_en_double()
        self.assertEqual(len(lignes), 1)
        self.assertIn("Immeuble A", lignes[0][1])
        self.assertIn(f"/{en_trop.pk}/", lignes[0][2])
        en_trop.delete()
        self.assertEqual(controles.depenses_en_double(), [])


class VerrouTests(Base):
    def test_bien_bloque_refuse_la_validation(self):
        SaisieBloquee.objects.create(bien=self.a, annee=2025)
        self.regle_tf()
        l = self.ligne()
        r = self.valider(l)
        self.assertContains(r, "Saisie 2025 de Immeuble A bloquée")
        l.refresh_from_db()
        self.assertEqual(l.statut, LigneReleve.Statut.A_TRAITER)
        self.assertFalse(PieceComptable.objects.exists())

    def test_valider_sures_laisse_les_lignes_du_bien_bloque(self):
        SaisieBloquee.objects.create(bien=self.a, annee=2025)
        self.regle_tf()
        self.ligne()
        self.ligne(jour=date(2026, 1, 15))
        self.assertEqual(rapprochement.valider_sures(self.compte), 1)  # seule 2026 passe
        self.assertEqual(list(PieceComptable.objects.values_list("date__year", flat=True)), [2026])

    def test_autre_bien_reste_saisissable(self):
        SaisieBloquee.objects.create(bien=self.a, annee=2025)
        self.regle_tf(self.b)
        self.valider(self.ligne())
        self.assertEqual(PieceComptable.objects.filter(bien=self.b).count(), 1)

    def test_annee_cloturee_refuse_une_depense(self):
        AnneeCloturee.objects.create(annee=2025)
        self.regle_tf()
        l = self.ligne()
        with self.assertRaises(soldes.AnneeVerrouillee):
            rapprochement.appliquer(l, rapprochement.proposer(l, rapprochement.Contexte(self.compte)))
        self.assertFalse(PieceComptable.objects.exists())

    def test_defaire_une_ligne_d_un_bien_bloque_est_refuse(self):
        self.regle_tf()
        l = self.ligne()
        rapprochement.appliquer(l, rapprochement.proposer(l, rapprochement.Contexte(self.compte)))
        SaisieBloquee.objects.create(bien=self.a, annee=2025)
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=faites",
                             {"action": "derapprocher", "ligne": l.pk}, follow=True)
        self.assertContains(r, "bloquée")
        self.assertEqual(PieceComptable.objects.count(), 1)
        l.refresh_from_db()
        self.assertEqual(l.statut, LigneReleve.Statut.RAPPROCHEE)
