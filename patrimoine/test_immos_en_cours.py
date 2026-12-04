"""Immobilisations en cours : acomptes sur immobilisation (compte 238) depuis le relevé, regroupement par chantier,
« Créer l'immo » avec plusieurs acomptes et la facture du solde, bilan / plaquette et décision avant de valider le bilan.
Données fictives : une SARL de famille qui refait la cuisine de son local meublé."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from . import amortissements, dossiers, immos_en_cours as ec, lmnp, plaquette as pq, rapprochement
from .models import (Bien, ClotureExercice, CompteBancaire, Immobilisation, LigneBilanOuverture, LigneReleve, Lot, PieceComptable,
                     Proprietaire)

D = Decimal
R = LigneBilanOuverture.Rubrique


class Base(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.sarl = Proprietaire.objects.create(nom="SARL Fictive", type=Proprietaire.Type.SARL_FAMILLE)
        self.bien = Bien.objects.create(proprietaire=self.sarl, nom="Le local", comptabilite="societe")
        self.lot = Lot.objects.create(bien=self.bien, designation="Local")
        self.autre = Bien.objects.create(proprietaire=self.sarl, nom="Le studio", comptabilite="societe")
        self.code = f"societe-{self.sarl.pk}"
        self.dossier = dossiers.trouver(self.code)
        self.compte = CompteBancaire.objects.create(proprietaire=self.sarl, nom="Compte SARL", banque="Banque fictive",
                                                    mode=CompteBancaire.Mode.RELEVE)
        LigneBilanOuverture.objects.create(dossier=self.code, annee=2025, rubrique=R.CAPITAUX, libelle="Capital social", montant=D(1000))
        LigneBilanOuverture.objects.create(dossier=self.code, annee=2025, rubrique=R.ASSOCIES, libelle="Comptes courants", montant=D(-1000))

    def ligne(self, libelle, montant, jour):
        return LigneReleve.objects.create(compte=self.compte, date=jour, libelle=libelle, montant=D(montant),
                                          empreinte=LigneReleve.calculer_empreinte(self.compte.pk, jour, D(montant), libelle,
                                                                                    LigneReleve.objects.count()))

    def acompte(self, montant, jour, chantier="Cuisine", bien=None, devis=None):
        return PieceComptable.objects.create(bien=bien or self.bien, rubrique=ec.RUBRIQUE, montant=D(montant), date=jour,
                                             date_paiement=jour, fournisseur="Cuisines Martin", chantier=chantier, devis_total=devis)

    def choisir(self, ligne, **donnees):
        return self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                                {"action": "choisir", "ligne": ligne.pk, "nature": "acompte_immo", **donnees})


class ReleveTests(Base):
    def test_acompte_depuis_le_releve_va_en_immo_en_cours(self):
        l = self.ligne("VIR CUISINES MARTIN ACOMPTE", "-3000", date(2025, 10, 5))
        r = self.choisir(l, bien_immo=self.bien.pk, chantier="Cuisine du local", fournisseur_immo="Cuisines Martin", devis_total="10 000,00")
        self.assertEqual(r.status_code, 302)
        l.refresh_from_db()
        self.assertEqual((l.statut, l.nature), ("rapprochee", "acompte_immo"))
        a = l.piece
        self.assertEqual((a.rubrique, a.montant, a.chantier, a.devis_total, a.date_paiement),
                         ("acompte_immo", D(3000), "Cuisine du local", D(10000), date(2025, 10, 5)))
        g = ec.chantiers(ec.acomptes([self.bien]))[0]
        self.assertEqual((g["nom"], g["total"], g["reste"]), ("Cuisine du local", D(3000), D(7000)))

    def test_acompte_refuse_sur_un_bien_en_revenus_fonciers(self):
        nu = Bien.objects.create(proprietaire=self.sarl, nom="Appartement nu", comptabilite="foncier")
        l = self.ligne("VIR PLOMBIER", "-800", date(2025, 3, 1))
        self.choisir(l, bien_immo=nu.pk, chantier="Salle de bain")
        l.refresh_from_db()
        self.assertEqual(l.statut, "a_traiter")
        self.assertFalse(PieceComptable.objects.exists())

    def test_derapprocher_supprime_l_acompte(self):
        l = self.ligne("VIR ACOMPTE", "-1000", date(2025, 4, 1))
        self.choisir(l, bien_immo=self.bien.pk, chantier="Cuisine")
        l.refresh_from_db()
        rapprochement.derapprocher(l)
        self.assertFalse(PieceComptable.objects.filter(rubrique=ec.RUBRIQUE).exists())

    def test_choix_present_dans_changer(self):
        self.ligne("VIR ACOMPTE", "-1000", date(2025, 4, 1))
        page = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=aucune").content.decode()
        self.assertIn('value="acompte_immo"', page)
        self.assertIn("un acompte sur immobilisation", page)


class ChargesTests(Base):
    def test_l_acompte_n_est_ni_une_charge_ni_amorti(self):
        self.acompte("3000", date(2025, 10, 5))
        t = pq.calculer(self.dossier, 2025)["t"]
        self.assertEqual((t["charges"], t["dotations"]), (D(0), D(0)))
        self.assertEqual(amortissements.dotations_biens([self.bien], 2025), D(0))

    def test_lmnp_l_acompte_n_entre_pas_dans_les_charges(self):
        moi = Proprietaire.objects.create(nom="Moi", type=Proprietaire.Type.NOM_PROPRE)
        meuble = Bien.objects.create(proprietaire=moi, nom="Studio meublé", comptabilite="lmnp")
        PieceComptable.objects.create(bien=meuble, rubrique=ec.RUBRIQUE, montant=D(2000), date=date(2025, 5, 1))
        self.assertEqual(lmnp._charges_du_recapitulatif(meuble, 2025), [])


class CreerImmoTests(Base):
    def test_plusieurs_acomptes_de_deux_chantiers_et_facture_du_solde(self):
        a1 = self.acompte("3000", date(2025, 10, 5), "Cuisine")
        a2 = self.acompte("2000", date(2025, 12, 1), "Cuisine")
        a3 = self.acompte("1500", date(2026, 1, 10), "Électroménager cuisine")
        solde = PieceComptable.objects.create(bien=self.bien, rubrique="immobilisation", montant=D(4000), date=date(2026, 2, 15),
                                              date_paiement=date(2026, 2, 15), fournisseur="Cuisines Martin", libelle="Facture finale cuisine")
        r = self.client.post(f"/comptabilite/dossier/{self.code}/immobilisations/en-cours/?annee=2026",
                             {"action": "creer", "acomptes": [a1.pk, a2.pk, a3.pk], "facture": solde.pk, "designation": "Cuisine équipée",
                              "categorie": "agencements", "duree": "10", "mise_en_service": "2026-03-01", "lot": self.lot.pk})
        self.assertEqual(r.status_code, 302)
        immo = Immobilisation.objects.get()
        self.assertEqual((immo.designation, immo.valeur, immo.duree, immo.mise_en_service, immo.piece, immo.lot),
                         ("Cuisine équipée", D(10500), 10, date(2026, 3, 1), solde, self.lot))
        self.assertEqual(set(immo.acomptes.all()), {a1, a2, a3})
        self.assertEqual(ec.acomptes([self.bien]), [])  # plus rien en cours
        self.assertEqual(amortissements.dotation(immo, 2026), D("875.00"))  # 10 500 / 10 × 300 / 360
        # la facture du solde ré-enregistrée (admin) ne fait pas perdre les acomptes
        amortissements.depuis_facture(solde)
        immo.refresh_from_db()
        self.assertEqual(immo.valeur, D(10500))

    def test_sans_facture_les_acomptes_couvrent_tout(self):
        a = self.acompte("6000", date(2025, 6, 1), devis=D(6000))
        immo = ec.creer_immo([a], "Toiture", "facade", 25, date(2025, 9, 1))
        self.assertEqual((immo.valeur, immo.origine, immo.fournisseur), (D(6000), "saisie", "Cuisines Martin"))

    def test_refus_deux_biens(self):
        a = self.acompte("1000", date(2025, 6, 1))
        b = self.acompte("1000", date(2025, 6, 1), bien=self.autre)
        with self.assertRaises(ec.Refus):
            ec.creer_immo([a, b], "X", "travaux", 15, date(2025, 9, 1))
        self.assertFalse(Immobilisation.objects.exists())

    def test_retirer_un_acompte_recalcule_la_valeur(self):
        a = self.acompte("1000", date(2025, 6, 1))
        b = self.acompte("500", date(2025, 7, 1))
        immo = ec.creer_immo([a, b], "Cuisine", "agencements", 10, date(2025, 9, 1))
        self.assertEqual(immo.valeur, D(1500))
        b.refresh_from_db()
        ec.retirer(b)
        immo.refresh_from_db()
        self.assertEqual(immo.valeur, D(1000))
        self.assertEqual(ec.acomptes([self.bien]), [b])

    def test_supprimer_l_immo_remet_les_acomptes_en_cours(self):
        a = self.acompte("1000", date(2025, 6, 1))
        ec.creer_immo([a], "Cuisine", "agencements", 10, date(2025, 9, 1)).delete()
        self.assertEqual(ec.acomptes([self.bien]), [a])

    def test_page_en_cours_et_lien_depuis_le_registre(self):
        self.acompte("3000", date(2024, 10, 5), devis=D(10000))
        page = self.client.get(f"/comptabilite/dossier/{self.code}/immobilisations/en-cours/?annee=2025").content.decode()
        self.assertIn("Cuisine", page)
        self.assertIn("plus de 12 mois", page)
        self.assertIn("Reste à payer", page)
        registre = self.client.get(f"/comptabilite/dossier/{self.code}/immobilisations/?annee=2025").content.decode()
        self.assertIn("Immos en cours (1)", registre)

    def test_regrouper_sous_un_chantier(self):
        a = self.acompte("1000", date(2025, 6, 1), "Cuisine")
        b = self.acompte("500", date(2025, 7, 1), "Four")
        self.client.post(f"/comptabilite/dossier/{self.code}/immobilisations/en-cours/",
                         {"action": "regrouper", "acomptes": [a.pk, b.pk], "nouveau_chantier": "Cuisine équipée"})
        self.assertEqual(len(ec.chantiers(ec.acomptes([self.bien]))), 1)


class BilanTests(Base):
    def test_acompte_a_l_actif_au_31_12_et_bilan_equilibre(self):
        self.acompte("3000", date(2025, 10, 5))
        b = pq.calculer(self.dossier, 2025)["bilan"]
        self.assertEqual((b["immo"]["en_cours"], b["immo"]["net"]), (D(3000), D(3000)))
        self.assertEqual(b["ecart"], 0)
        liasse = {l["case"]: l for bloc in pq.calculer(self.dossier, 2025)["liasse"] for l in bloc["lignes"]}
        self.assertEqual(liasse["028"]["montant"], D(3000))
        self.assertIn("en cours", liasse["028"]["libelle"])

    def test_immo_creee_apres_le_31_12_reste_en_cours_au_bilan(self):
        a = self.acompte("3000", date(2025, 10, 5))
        ec.creer_immo([a], "Cuisine", "agencements", 10, date(2026, 3, 1))
        self.assertEqual(ec.total_au_31_12(self.dossier, 2025), D(3000))
        self.assertEqual(ec.total_au_31_12(self.dossier, 2026), D(0))

    def test_validation_du_bilan_demande_de_solder_ou_garder(self):
        a = self.acompte("3000", date(2025, 10, 5))
        url = f"/comptabilite/dossier/{self.code}/plaquette/?annee=2025"
        page = self.client.get(url).content.decode()
        self.assertIn("à solder ou à garder", page)
        self.client.post(url, {"action": "affectation", "annee": 2025})
        self.assertFalse(ClotureExercice.objects.filter(dossier=self.code, annee=2025, validee_le__isnull=False).exists())
        self.client.post(url, {"action": "garder_en_cours", "annee": 2025, "acomptes": [str(a.pk)]})
        a.refresh_from_db()
        self.assertEqual(a.en_cours_garde, 2025)
        self.assertEqual(ec.a_decider(self.dossier, 2025), [])
        self.client.post(url, {"action": "affectation", "annee": 2025})
        self.assertTrue(ClotureExercice.objects.filter(dossier=self.code, annee=2025, validee_le__isnull=False).exists())
        self.assertEqual(ec.total_au_31_12(self.dossier, 2025), D(3000))  # toujours à l'actif

    def test_controle_plaquette_et_alerte_douze_mois(self):
        self.acompte("3000", date(2024, 6, 1))
        libelles = [c["libelle"] for c in pq.calculer(self.dossier, 2025)["controles"]]
        self.assertTrue(any("Immobilisations en cours" in x for x in libelles))
        self.assertTrue(any("plus de 12 mois" in x for x in libelles))


class RecalculEnDirectTests(Base):
    """Fiche immobilisation : le plan se recalcule dans la page (script) ; « Créer l'immo » prend la date de la facture du solde."""

    def test_fiche_porte_le_script_et_les_zones_du_plan(self):
        a = self.acompte("360.36", date(2026, 3, 10))
        immo = ec.creer_immo([a], "Raccordement", "travaux", 15, date(2026, 12, 4))
        r = self.client.get(f"/admin/patrimoine/immobilisation/{immo.pk}/change/")
        for morceau in ('id="plan-lignes"', 'id="plan-annuel"', 'id="plan-courante"', 'id="plan-fin"', 'id="plan-apercu"',
                        "function recalculer", '"premiere_dotation"'):
            self.assertContains(r, morceau)

    def test_facture_du_solde_porte_sa_date(self):
        from django.urls import reverse

        self.acompte("500", date(2026, 7, 1))
        PieceComptable.objects.create(bien=self.bien, rubrique="immobilisation", montant=D("900"), date=date(2026, 9, 16),
                                      fournisseur="ENEDIS")
        r = self.client.get(reverse("immos_en_cours", args=[self.code]) + "?annee=2026")
        self.assertContains(r, 'data-date="2026-09-16"')
