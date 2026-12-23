"""Biens confiés à une agence : loyers encaissés par l'agence, acomptes sur le relevé, récap annuel.
Toutes les données ci-dessous sont fictives."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from . import agence as ag
from . import rapprochement
from .annexe2072 import loyers_detailles
from .models import (AgenceGestion, Bail, Bien, CompteBancaire, DeclarationFaite, Echeance, LigneRecapAgence, LigneReleve,
                     Locataire, Lot, PieceComptable, Proprietaire, RecapAgence, Versement)

D = Decimal


class Base(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.proprio = Proprietaire.objects.create(nom="Martin Paul", type=Proprietaire.Type.NOM_PROPRE)
        self.agence = AgenceGestion.objects.create(nom="Agence du Parc", mot_releve="AG DU PARC")
        self.bien = Bien.objects.create(proprietaire=self.proprio, nom="Rue des Tilleuls", adresse="3 rue", code_postal="69003",
                                        ville="Lyon", regime_fiscal=Bien.RegimeFiscal.NU, agence=self.agence)
        self.autre = Bien.objects.create(proprietaire=self.proprio, nom="Les Lilas", adresse="1 rue", code_postal="69000",
                                         ville="Lyon", regime_fiscal=Bien.RegimeFiscal.NU)
        self.bail = self._bail(self.bien, "Apt 2", "Durand", D("700"), D("50"))
        self.bail_direct = self._bail(self.autre, "Apt 1", "Bernard", D("600"), D("0"))
        for m in range(1, 13):
            Echeance.generer_pour_mois(date(2025, m, 1))
        self.compte = CompteBancaire.objects.create(proprietaire=self.proprio, nom="Compte perso", mode=CompteBancaire.Mode.RELEVE)

    def _bail(self, bien, lot, nom, loyer, charges):
        b = Bail.objects.create(lot=Lot.objects.create(bien=bien, designation=lot), type=Bail.Type.NU, date_debut=date(2025, 1, 1),
                                loyer_hc=loyer, charges=charges, jour_echeance=5)
        b.locataires.add(Locataire.objects.create(nom=nom, prenom="Jean"))
        return b

    def e(self, mois, bail=None):
        return Echeance.objects.get(bail=bail or self.bail, periode=date(2025, mois, 1))

    def ligne(self, libelle, montant, jour):
        return LigneReleve.objects.create(compte=self.compte, date=jour, libelle=libelle, montant=D(montant),
                                          empreinte=LigneReleve.calculer_empreinte(self.compte.pk, jour, D(montant), libelle,
                                                                                   LigneReleve.objects.count()))

    def proposer(self, ligne):
        return rapprochement.proposer(ligne, rapprochement.Contexte(self.compte))


class LoyersEncaissesParAgenceTests(Base):
    def test_loyers_echus_encaisses_par_agence_a_l_echeance(self):
        n = ag.encaisser_loyers_agence(date(2025, 12, 31))
        self.assertEqual(n, 12)
        mars = self.e(3)
        self.assertEqual(mars.statut, Echeance.Statut.PAYE)
        v = Versement.objects.get(paiements__echeance=mars)
        self.assertEqual((v.mode, v.date, v.montant), ("agence", date(2025, 3, 5), D("750")))
        self.assertIn("Agence du Parc", v.notes)
        # le bien géré en direct n'est pas touché : ses loyers restent à encaisser
        self.assertEqual(self.e(3, self.bail_direct).statut, Echeance.Statut.A_PAYER)

    def test_loyer_pas_encore_echu_attend(self):
        ag.encaisser_loyers_agence(date(2025, 6, 4))
        self.assertEqual(self.e(5).statut, Echeance.Statut.PAYE)
        self.assertEqual(self.e(6).statut, Echeance.Statut.A_PAYER)

    def test_agence_depuis_respecte(self):
        self.bien.agence_depuis = date(2025, 7, 1)
        self.bien.save()
        ag.encaisser_loyers_agence(date(2025, 12, 31))
        self.assertEqual(self.e(6).statut, Echeance.Statut.A_PAYER)
        self.assertEqual(self.e(7).statut, Echeance.Statut.PAYE)

    def test_jamais_dans_les_relances(self):
        ag.encaisser_loyers_agence(date(2025, 12, 31))
        r = self.client.get("/impayes/relancer/")
        self.assertNotContains(r, "Durand")

    def test_loyers_bruts_dans_la_declaration(self):
        ag.encaisser_loyers_agence(date(2025, 12, 31))
        lignes = loyers_detailles(self.bien, 2025)
        self.assertEqual(len(lignes), 12)
        self.assertEqual(sum(l["montant"] for l in lignes), D("8400"))  # 12 × 700 hors provisions de charges

    def test_encaisser_le_mois_affiche_encaisse_par_agence(self):
        ag.encaisser_loyers_agence(date(2025, 12, 31))
        r = self.client.get("/loyers/encaisser-le-mois/?mois=2025-03")
        self.assertContains(r, "Encaissé par l&#x27;agence")

    def test_choisir_l_agence_sur_le_bien_encaisse_les_loyers_echus(self):
        self.bien.agence = None
        self.bien.save()
        data = {"proprietaire": self.proprio.pk, "nom": self.bien.nom, "adresse": "3 rue", "code_postal": "69003", "ville": "Lyon",
                "regime_fiscal": "nu", "option_fiscale": "reel", "agence": self.agence.pk, "agence_depuis": "",
                "lots-TOTAL_FORMS": 1, "lots-INITIAL_FORMS": 1, "lots-0-id": self.bail.lot.pk, "lots-0-bien": self.bien.pk,
                "lots-0-designation": "Apt 2", "lots-0-type": self.bail.lot.type or "appartement"}
        r = self.client.post(f"/admin/patrimoine/bien/{self.bien.pk}/change/", data, follow=True)
        self.assertEqual(r.status_code, 200)
        self.bien.refresh_from_db()
        self.assertEqual(self.bien.agence, self.agence)
        self.assertEqual(self.e(1).statut, Echeance.Statut.PAYE)


class ReleveAgenceTests(Base):
    def setUp(self):
        super().setUp()
        ag.encaisser_loyers_agence(date(2025, 12, 31))

    def test_acompte_reconnu_jamais_un_loyer(self):
        p = self.proposer(self.ligne("VIR AG DU PARC ACOMPTE MARS", "680", date(2025, 3, 20)))
        self.assertEqual((p.nature, p.certitude, p.agence), ("agence", rapprochement.SURE, self.agence))
        self.assertIn("Acompte", p.titre)

    def test_nom_de_l_agence_suffit(self):
        self.agence.mot_releve = ""
        self.agence.save()
        p = self.proposer(self.ligne("VIR SEPA AGENCE DU PARC", "680", date(2025, 3, 20)))
        self.assertEqual(p.nature, "agence")

    def test_paiement_de_l_agence_jamais_relie_a_une_ligne(self):
        # même montant que le loyer, mais sans le nom de l'agence : pas de « déjà saisi » sur un paiement de l'agence
        p = self.proposer(self.ligne("VIR INCONNU", "750", date(2025, 3, 6)))
        self.assertIsNone(p.versement)

    def test_valider_puis_derapprocher(self):
        l = self.ligne("VIR AG DU PARC", "680", date(2025, 3, 20))
        rapprochement.appliquer(l, self.proposer(l))
        l.refresh_from_db()
        self.assertEqual((l.nature, l.agence, l.statut), ("agence", self.agence, LigneReleve.Statut.RAPPROCHEE))
        self.assertEqual(ag.acomptes_du_releve(self.agence, self.proprio, 2025), (D("680"), 1))
        rapprochement.derapprocher(l)
        l.refresh_from_db()
        self.assertIsNone(l.agence)

    def test_solde_du_recap_reconnu(self):
        RecapAgence.objects.create(agence=self.agence, proprietaire=self.proprio, annee=2025, solde_annonce=D("312.40"))
        l = self.ligne("VIR AG DU PARC REGUL 2025", "312.40", date(2026, 1, 15))
        p = self.proposer(l)
        self.assertEqual(p.nature, "agence")
        self.assertIn("Solde du récap 2025", p.titre)
        rapprochement.appliquer(l, p)
        self.assertEqual(RecapAgence.objects.get().ligne_solde, l)
        # le solde ne compte pas dans les acomptes
        self.assertEqual(ag.acomptes_du_releve(self.agence, self.proprio, 2026), (D("0"), 0))

    def test_choix_manuel_acompte(self):
        l = self.ligne("VIREMENT DIVERS", "500", date(2025, 4, 20))
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                             {"ligne": l.pk, "action": "choisir", "nature": "agence", "agence": self.agence.pk})
        self.assertEqual(r.status_code, 302)
        l.refresh_from_db()
        self.assertEqual((l.nature, l.agence), ("agence", self.agence))


class SoldeChoisiAlaMainTests(Base):
    """Virement de solde du récap 2025 reçu en janvier 2026, sans solde saisi dans le récap : choisi à la main."""

    def choisir(self, l, **champs):
        data = {"ligne": l.pk, "action": "choisir", "nature": "agence", "agence": self.agence.pk}
        data.update(champs)
        return self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}", data, follow=True)

    def test_fenetre_propose_le_solde_du_recap(self):
        l = self.ligne("VIR SARL AG DU PARC 153073", "1378.37", date(2026, 1, 16))
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}")
        self.assertContains(r, '<option value="2025">le solde du récap 2025</option>', html=False)
        self.assertContains(r, "Agence (acompte ou solde du récap)")
        self.assertIsNotNone(l)

    def test_solde_choisi_cree_et_relie_le_recap(self):
        l = self.ligne("VIR SARL AG DU PARC 153073", "1378.37", date(2026, 1, 16))
        self.choisir(l, agence_solde="2025")
        l.refresh_from_db()
        recap = RecapAgence.objects.get(annee=2025)
        self.assertEqual((l.nature, l.agence, recap.ligne_solde, recap.solde_annonce, recap.date_solde),
                         ("agence", self.agence, l, D("1378.37"), date(2026, 1, 16)))
        self.assertEqual(ag.acomptes_du_releve(self.agence, self.proprio, 2026), (D("0"), 0))
        r = self.client.get(f"/loyers/agence/{self.agence.pk}/{self.proprio.pk}/2025/")
        self.assertContains(r, "Virement reçu")

    def test_solde_garde_le_montant_deja_saisi(self):
        RecapAgence.objects.create(agence=self.agence, proprietaire=self.proprio, annee=2025, solde_annonce=D("1400"))
        l = self.ligne("VIR SARL AG DU PARC 153073", "1378.37", date(2026, 1, 16))
        self.choisir(l, agence_solde="2025")
        recap = RecapAgence.objects.get()
        self.assertEqual((recap.ligne_solde, recap.solde_annonce), (l, D("1400")))  # l'écart reste visible

    def test_detail_des_acomptes_et_solde_n_1_signale(self):
        # janvier 2025 : solde du récap 2024 (1 334,79) compté comme acompte 2025 ; puis 11 acomptes de 1 400
        def acompte(montant, jour):
            l = self.ligne("VIR SARL AG DU PARC", montant, jour)
            LigneReleve.objects.filter(pk=l.pk).update(nature="agence", agence=self.agence, statut=LigneReleve.Statut.RAPPROCHEE)
            return l
        janvier = acompte("1334.79", date(2025, 1, 16))
        for m in range(2, 13):
            acompte("1400", date(2025, m, 10))
        url = f"/loyers/agence/{self.agence.pk}/{self.proprio.pk}/2025/"
        r = self.client.get(url)
        self.assertContains(r, "Détail des 12 acompte(s) du relevé de banque en 2025")
        self.assertContains(r, "Solde du récap 2024 ?", count=1)
        self.assertContains(r, 'href="#detail-acomptes"')  # la tuile « Acomptes versés » ouvre le détail
        self.assertContains(r, 'id="detail-acomptes"')
        self.assertEqual(r.context["bilan"].acomptes, D("16734.79"))
        rapprochement.derapprocher(LigneReleve.objects.get(pk=janvier.pk))  # sur le relevé : « Dérapprocher » puis « Choisir… »
        self.choisir(janvier, agence_solde="2024")
        r = self.client.get(url)
        self.assertEqual(r.context["bilan"].acomptes, D("15400"))  # le solde 2024 sort des acomptes 2025
        self.assertEqual(RecapAgence.objects.get(annee=2024).ligne_solde, janvier)

    def test_sans_choix_reste_un_acompte(self):
        l = self.ligne("VIR SARL AG DU PARC 153073", "680", date(2026, 2, 16))
        self.choisir(l, agence_solde="")
        self.assertFalse(RecapAgence.objects.exists())
        self.assertEqual(ag.acomptes_du_releve(self.agence, self.proprio, 2026), (D("680"), 1))


class RecapAgenceTests(Base):
    def setUp(self):
        super().setUp()
        ag.encaisser_loyers_agence(date(2025, 12, 31))
        self.url = f"/loyers/agence/{self.agence.pk}/{self.proprio.pk}/2025/"

    def poster(self, loyers=None, charges=(), **champs):
        data = {f"loyer-{e.pk}": "750" for e in Echeance.objects.filter(bail=self.bail)}
        data.update(loyers or {})
        data["nb_charges"] = len(charges)
        for i, (nature, libelle, code, montant) in enumerate(charges):
            data.update({f"charge-{i}-bien": self.bien.pk, f"charge-{i}-nature": nature, f"charge-{i}-libelle": libelle,
                         f"charge-{i}-code": code, f"charge-{i}-montant": montant})
        data.update(champs)
        return self.client.post(self.url, data, follow=True)

    def test_page_prerempli(self):
        r = self.client.get(self.url)
        self.assertContains(r, "Récap 2025 de l&#x27;agence Agence du Parc")
        self.assertContains(r, 'value="700.00"', count=12)  # loyer HC
        self.assertContains(r, 'class="bq-table recap-detail"')  # lignes serrées (banque.css)
        self.assertContains(r, 'value="50.00"', count=12)  # charges
        self.assertContains(r, "Honoraires de gestion")

    def test_recap_complet(self):
        # 9 000 € encaissés − 600 € de taxe foncière − 720 € d'honoraires − 7 200 € d'acomptes = 480 € de solde
        r = self.poster(charges=[("charge", "Taxe foncière", "12", "600"), ("honoraires", "Facture de gestion 2025", "6", "720")],
                        acomptes="7200", solde_annonce="480", date_solde="2026-01-15")
        self.assertContains(r, "Récap 2025 appliqué")
        self.assertNotContains(r, "Écart de")
        self.assertContains(r, "Solde juste")
        tf, honoraires = PieceComptable.objects.filter(bien=self.bien).order_by("montant")
        self.assertEqual((tf.ligne, tf.montant, tf.date_paiement, tf.fournisseur), ("12", D("600"), date(2025, 12, 31), "Agence du Parc"))
        self.assertEqual((honoraires.ligne, honoraires.montant), ("6", D("720")))

    def test_reenregistrer_ne_double_pas_les_charges(self):
        charges = [("honoraires", "Gestion", "6", "720")]
        self.poster(charges=charges, acomptes="7200")
        self.poster(charges=charges, acomptes="7200")
        self.assertEqual(PieceComptable.objects.filter(bien=self.bien).count(), 1)

    def test_loyer_non_encaisse_repasse_en_impaye(self):
        r = self.poster(loyers={f"loyer-{self.e(4).pk}": "0", f"loyer-{self.e(5).pk}": "300"}, acomptes="6500")
        self.assertContains(r, "2 loyer(s) non encaissé(s) par l&#x27;agence, repassé(s) en impayé")
        avril, mai = self.e(4), self.e(5)
        self.assertEqual(avril.statut, Echeance.Statut.A_PAYER)
        self.assertEqual(Versement.objects.get(mode="agence", annule=True).motif_annulation,
                         "Non encaissé par l'agence selon le récap 2025")
        self.assertEqual((mai.statut, mai.montant_paye), (Echeance.Statut.PARTIEL, D("300")))
        # le lendemain, l'encaissement automatique ne le repaie pas : le récap fait foi
        ag.encaisser_loyers_agence(date(2026, 1, 2))
        self.assertEqual(self.e(4).statut, Echeance.Statut.A_PAYER)
        self.assertEqual(sum(l["montant"] for l in loyers_detailles(self.bien, 2025)), D("8400") - D("700") - D("700") + D("280"))
        r = self.client.get("/impayes/relancer/")
        self.assertContains(r, "Durand")

    def test_corriger_le_recap_remet_le_loyer(self):
        self.poster(loyers={f"loyer-{self.e(4).pk}": "0"})
        self.poster()
        self.assertEqual(self.e(4).statut, Echeance.Statut.PAYE)
        self.assertEqual(LigneRecapAgence.objects.count(), 12)

    def test_ecart_de_solde_signale(self):
        r = self.poster(charges=[("honoraires", "Gestion", "6", "720")], acomptes="7200", solde_annonce="1100")  # calculé : 9 000 − 720 − 7 200 = 1 080
        self.assertContains(r, "Écart de 20,00 €")

    def test_ecart_explique_par_l_acompte_de_janvier(self):
        # janvier 2025 : solde 2024 de 359,14 € compté comme acompte, puis 11 acomptes de 600 €
        def acompte(montant, jour):
            l = self.ligne("VIR AG DU PARC", montant, jour)
            LigneReleve.objects.filter(pk=l.pk).update(nature="agence", agence=self.agence, statut=LigneReleve.Statut.RAPPROCHEE)
        acompte("359.14", date(2025, 1, 12))
        for m in range(2, 13):
            acompte("600", date(2025, m, 20))
        # agence : 9 000 − 720 − 6 600 = 1 680 ; appli : 9 000 − 720 − 6 959,14 = 1 320,86
        r = self.poster(charges=[("honoraires", "Gestion", "6", "720")], solde_annonce="1680")
        self.assertContains(r, "Écart de 359,14 €")
        self.assertContains(r, "Origine trouvée")
        self.assertContains(r, "virement de l&#x27;agence du 12/01/2025 (359,14 €)")
        self.assertContains(r, "(repris du relevé de banque) =")

    def test_ecart_pistes_sans_correspondance_exacte(self):
        acompte = self.ligne("VIR AG DU PARC", "600", date(2026, 1, 8))
        LigneReleve.objects.filter(pk=acompte.pk).update(nature="agence", agence=self.agence, statut=LigneReleve.Statut.RAPPROCHEE)
        r = self.poster(solde_annonce="1000")
        self.assertContains(r, "Pistes à vérifier")
        self.assertContains(r, "08/01/2026 (600,00 €) n&#x27;est pas compté en 2025")
        self.assertContains(r, "aucune facture de gestion")

    def test_sous_totaux_si_plusieurs_locataires(self):
        r = self.client.get(self.url)
        self.assertNotContains(r, 'class="recap-sous-total"')  # un seul locataire : pas de sous-total
        self._bail(self.bien, "Apt 3", "Petit", D("500"), D("20"))
        for m in range(1, 13):
            Echeance.generer_pour_mois(date(2025, m, 1))
        r = self.client.get(self.url)
        self.assertContains(r, 'class="recap-sous-total"', count=2)
        self.assertContains(r, 'data-sous="tout"', count=2)

    def test_ecart_avec_les_acomptes_du_releve(self):
        for m in range(1, 13):
            l = self.ligne("VIR AG DU PARC", "600", date(2025, m, 20))
            rapprochement.appliquer(l, self.proposer(l))
        r = self.poster(acomptes="7000")
        self.assertContains(r, "Écart de -200,00 € entre les acomptes du récap")

    def test_acomptes_repris_du_releve_si_vides(self):
        for m in range(1, 13):
            l = self.ligne("VIR AG DU PARC", "600", date(2025, m, 20))
            rapprochement.appliquer(l, self.proposer(l))
        b = ag.bilan(RecapAgence(agence=self.agence, proprietaire=self.proprio, annee=2025), charges=[])
        self.assertEqual((b.acomptes, b.solde_calcule), (D("7200"), D("1800")))

    def test_bien_lmnp_honoraires_en_commission(self):
        self.bien.regime_fiscal = Bien.RegimeFiscal.LMNP
        self.bien.save()
        self.bien.refresh_from_db()
        self.poster(charges=[("honoraires", "Gestion", "", "720")])
        self.assertEqual(PieceComptable.objects.get(bien=self.bien).rubrique, "gestion_loc")

    def test_declaration_faite_refuse(self):
        DeclarationFaite.objects.create(annee=2025, formulaire=DeclarationFaite.Formulaire.F2044, date_declaration=date(2026, 5, 20))
        r = self.poster(charges=[("honoraires", "Gestion", "6", "720")])
        self.assertContains(r, "Loyers et charges non appliqués")
        self.assertFalse(PieceComptable.objects.exists())

    def test_annee_declaree_solde_enregistre_et_reconnu_en_janvier(self):
        # 2025 déclarée : les loyers ne bougent pas, mais le solde versé le 16/01/2026 se rattache au récap 2025
        DeclarationFaite.objects.create(annee=2025, formulaire=DeclarationFaite.Formulaire.F2044, date_declaration=date(2026, 5, 20))
        r = self.poster(loyers={f"loyer-{self.e(3).pk}": "0"}, acomptes="8000", solde_annonce="1000", date_solde="2026-01-16")
        self.assertContains(r, "Loyers et charges non appliqués")
        recap = RecapAgence.objects.get()
        self.assertEqual((recap.solde_annonce, recap.acomptes, recap.date_solde, recap.applique_le),
                         (D("1000"), D("8000"), date(2026, 1, 16), None))
        self.assertEqual(self.e(3).statut, Echeance.Statut.PAYE)  # loyer de l'année déclarée pas touché
        l = self.ligne("VIR AG DU PARC SOLDE", "1000", date(2026, 1, 16))
        p = self.proposer(l)
        self.assertIn("Solde du récap 2025", p.titre)
        rapprochement.appliquer(l, p)
        self.assertEqual(RecapAgence.objects.get().ligne_solde, l)
        self.assertEqual(ag.acomptes_du_releve(self.agence, self.proprio, 2026), (D("0"), 0))

    def test_encaisse_plus_que_le_du_corrige_le_loyer(self):
        # révision pas saisie : l'agence a encaissé 760 € au lieu de 750 € dus
        mars = self.e(3)
        self.poster(loyers={f"loyer-{mars.pk}": "760"})
        mars.refresh_from_db()
        self.assertEqual((mars.loyer_hc, mars.ajustee, mars.statut, mars.montant_paye), (D("710"), True, Echeance.Statut.PAYE, D("760")))
        self.assertEqual(mars.ligne_recap_agence.montant, D("760"))
        self.assertEqual(self.e(4).loyer_hc, D("700"))  # les autres mois ne bougent pas

    def test_liste_des_agences_avec_lien_recap(self):
        r = self.client.get("/admin/patrimoine/agencegestion/")
        self.assertContains(r, "Rue des Tilleuls")
        self.assertContains(r, f"/loyers/agence/{self.agence.pk}/{self.proprio.pk}/")


class RepriseAnneePasseeTests(Base):
    """Bien confié à l'agence depuis longtemps mais suivi après coup : loyers 2025 absents ou payés par les acomptes."""

    def setUp(self):
        super().setUp()
        self.url = f"/loyers/agence/{self.agence.pk}/{self.proprio.pk}/2025/"

    def test_loyers_absents_preremplis_comme_l_annee_en_cours(self):
        # 2025 repris après coup : le bail courait mais aucun loyer n'avait été créé dans l'appli
        Echeance.objects.filter(bail=self.bail).delete()
        self.assertEqual(len(ag.loyers_manquants(self.agence, self.proprio, 2025)), 12)
        r = self.client.get(self.url)
        self.assertContains(r, "12 mois sans loyer dans l'appli")
        self.assertContains(r, f'name="nouveau-{self.bail.pk}-2025-03-hc" value="700.00"')
        self.assertEqual(r.context["bilan"].loyers, D("9000"))  # prérempli avec le loyer dû, comme en 2026
        self.assertFalse(Echeance.objects.filter(bail=self.bail).exists())  # rien de créé à l'affichage
        data = {f"nouveau-{self.bail.pk}-2025-{m:02d}": "750" for m in range(1, 13)}
        data.update({"nb_charges": 0, f"nouveau-{self.bail.pk}-2025-04": "0"})
        self.client.post(self.url, data)
        self.assertEqual(Echeance.objects.filter(bail=self.bail, statut=Echeance.Statut.PAYE).count(), 11)
        avril = self.e(4)
        self.assertEqual((avril.statut, avril.ligne_recap_agence.montant), (Echeance.Statut.A_PAYER, D("0")))
        self.assertEqual(Versement.objects.get(paiements__echeance=self.e(3)).mode, "agence")
        self.assertEqual(ag.loyers_manquants(self.agence, self.proprio, 2025), [])
        self.assertEqual(ag.encaisser_loyers_agence(date(2026, 1, 1)), 0)  # le 0 du récap n'est pas ré-encaissé
        # le bien géré en direct n'est pas concerné
        self.assertEqual(Echeance.objects.filter(bail=self.bail_direct).count(), 12)

    def test_loyers_absents_seulement_sur_les_mois_echus(self):
        Echeance.objects.filter(bail=self.bail).delete()
        mois = [m for _, m in ag.loyers_manquants(self.agence, self.proprio, 2025, aujourdhui=date(2025, 6, 15))]
        self.assertEqual(mois, [date(2025, m, 1) for m in range(1, 7)])

    def test_loyer_absent_avec_historique_pas_compte_deux_fois(self):
        from .models import EncaissementHistorique
        Echeance.objects.filter(bail=self.bail, periode=date(2025, 2, 1)).delete()
        EncaissementHistorique.objects.create(lot=self.bail.lot, mois=date(2025, 2, 1), montant=D("750"))
        r = self.client.get(self.url)
        self.assertContains(r, "suivi repris : 750,00")
        data = {f"loyer-{e.pk}": "750" for e in Echeance.objects.filter(bail=self.bail)}
        data.update({"nb_charges": 0, f"nouveau-{self.bail.pk}-2025-02": "750"})
        self.client.post(self.url, data)
        fevrier = [l for l in loyers_detailles(self.bien, 2025) if l["date"].month == 2]
        self.assertEqual(len(fevrier), 1)  # le paiement de l'agence remplace la ligne du suivi repris

    def test_loyer_absent_annee_declaree_refuse(self):
        Echeance.objects.filter(bail=self.bail).delete()
        DeclarationFaite.objects.create(annee=2025, formulaire=DeclarationFaite.Formulaire.F2044, date_declaration=date(2026, 5, 20))
        data = {f"nouveau-{self.bail.pk}-2025-{m:02d}": "750" for m in range(1, 13)}
        data["nb_charges"] = 0
        r = self.client.post(self.url, data, follow=True)
        self.assertContains(r, "Loyers et charges non appliqués")
        self.assertFalse(Echeance.objects.filter(bail=self.bail).exists())

    def test_agence_depuis_limite_la_creation(self):
        Echeance.objects.filter(bail=self.bail).delete()
        self.bien.agence_depuis = date(2025, 9, 1)
        self.bien.save()
        self.assertEqual([m.month for _, m in ag.loyers_manquants(self.agence, self.proprio, 2025)], [9, 10, 11, 12])

    def test_meme_virement_pour_plusieurs_locataires_coche_l_acompte(self):
        # novembre : un virement sans libellé rapproché comme loyer de deux locataires de l'agence = l'acompte de l'agence
        autre = self._bail(self.bien, "Apt 3", "Petit", D("500"), D("20"))
        Echeance.generer_pour_mois(date(2025, 11, 1))
        a, b = self.e(11), Echeance.objects.get(bail=autre, periode=date(2025, 11, 1))
        for e in (a, b):
            Versement.objects.filter(paiements__echeance=e).delete()
        v = Versement.objects.create(bail=self.bail, date=date(2025, 11, 20), montant=D("1270"), mode="virement")
        v.repartir([(a, D("750")), (b, D("520"))])
        r = self.client.get(self.url)
        self.assertContains(r, "pour 2 locataires : sûrement l'acompte", count=2)
        self.assertContains(r, f'name="remplacer-{a.pk}" value="1" checked')
        self.assertContains(r, f'name="remplacer-{b.pk}" value="1" checked')

    def test_acompte_saisi_comme_loyer_redevient_acompte(self):
        # mars 2025 : le virement de l'agence (680 € nets) a été rapproché comme loyer avant le réglage de l'agence
        mars = self.e(3)
        l = self.ligne("VIR AG DU PARC", "680", date(2025, 3, 20))
        v = Versement.objects.create(bail=self.bail, date=l.date, montant=D("680"), mode="virement")
        v.repartir([(mars, D("680"))])
        l.versement, l.nature, l.statut, l.cree = v, "loyer", LigneReleve.Statut.RAPPROCHEE, True
        l.save()
        r = self.client.get(self.url)
        self.assertContains(r, "Déjà réglé : virement du 20/03/2025")
        self.assertContains(r, f'name="remplacer-{mars.pk}" value="1" checked')
        data = {f"loyer-{e.pk}": "750" for e in Echeance.objects.filter(bail=self.bail)}
        data.update({"nb_charges": 0, f"remplacer-{mars.pk}": "1"})
        self.client.post(self.url, data)
        l.refresh_from_db()
        self.assertEqual((l.nature, l.agence, l.versement), ("agence", self.agence, None))
        self.assertFalse(Versement.objects.filter(pk=v.pk).exists())
        mars.refresh_from_db()
        self.assertEqual((mars.statut, mars.montant_paye), (Echeance.Statut.PAYE, D("750")))
        self.assertEqual(Versement.objects.get(paiements__echeance=mars).mode, "agence")
        self.assertEqual(ag.acomptes_du_releve(self.agence, self.proprio, 2025), (D("680"), 1))

    def test_paiement_du_locataire_garde_si_decoche(self):
        mai = self.e(5)
        Versement.objects.create(bail=self.bail, date=date(2025, 5, 5), montant=D("750"), mode="cheque").repartir([(mai, D("750"))])
        r = self.client.get(self.url)
        self.assertContains(r, f'name="remplacer-{mai.pk}" value="1">')  # pas coché : aucun lien avec l'agence
        data = {f"loyer-{e.pk}": "750" for e in Echeance.objects.filter(bail=self.bail)}
        data["nb_charges"] = 0
        self.client.post(self.url, data)
        self.assertEqual(Versement.objects.get(paiements__echeance=mai).mode, "cheque")
        self.assertEqual(self.e(5).montant_paye, D("750"))  # pas de double encaissement


class DetailCompteRenduTests(Base):
    """Colonnes du compte rendu de l'agence : loyer HC, charges (variables), rappel de loyer, TOM, régularisation."""

    def setUp(self):
        super().setUp()
        ag.encaisser_loyers_agence(date(2025, 12, 31))
        self.url = f"/loyers/agence/{self.agence.pk}/{self.proprio.pk}/2025/"

    def poster(self, lignes):
        data = {"nb_charges": 0}
        for e in Echeance.objects.filter(bail=self.bail):
            hc, ch, rappel, tom, regul = lignes.get(e.periode.month, ("700", "50", "", "", ""))
            data.update({f"loyer-{e.pk}-hc": hc, f"loyer-{e.pk}-ch": ch, f"loyer-{e.pk}-rappel": rappel,
                         f"loyer-{e.pk}-tom": tom, f"loyer-{e.pk}-regul": regul})
        return self.client.post(self.url, data, follow=True)

    def test_colonnes_et_effet_fiscal(self):
        # charges 55 € de janvier à mars puis 50 € ; rappel de loyer 12 € en juin ; TOM 98 € et régul −27,03 € en décembre
        lignes = {m: ("700", "55", "", "", "") for m in (1, 2, 3)}
        lignes[6] = ("700", "50", "12", "", "")
        lignes[12] = ("700", "50", "", "98", "-27.03")
        r = self.poster(lignes)
        self.assertEqual(self.e(1).charges, D("55"))
        self.assertEqual(self.e(6).loyer_hc, D("712"))  # rappel ajouté au loyer du mois : recette
        self.assertEqual(self.e(12).charges, D("120.97"))  # 50 + 98 − 27,03 : récupéré sur le locataire
        self.assertEqual(Echeance.objects.filter(bail=self.bail, statut=Echeance.Statut.PAYE).count(), 12)
        l = self.e(12).ligne_recap_agence
        self.assertEqual((l.loyer_hc, l.charges, l.tom, l.regul, l.montant), (D("700"), D("50"), D("98"), D("-27.03"), D("820.97")))
        b = r.context["bilan"]
        self.assertEqual(b.recettes, D("8412"))  # 12 × 700 + 12 de rappel
        self.assertEqual(b.charges_locatives, D("600") + D("15") + D("98") - D("27.03"))
        # déclaration (provisions pour charges) : seuls loyers HC et rappel sont des loyers bruts
        self.assertEqual(sum(l["montant"] for l in loyers_detailles(self.bien, 2025)), D("8412"))

    def test_reenregistrer_ne_cumule_pas_le_rappel(self):
        self.poster({6: ("700", "50", "12", "", "")})
        r = self.client.get(self.url)
        self.assertContains(r, f'name="loyer-{self.e(6).pk}-rappel" value="12.00"')
        self.poster({6: ("700", "50", "12", "", "")})
        self.assertEqual(self.e(6).loyer_hc, D("712"))
        self.poster({6: ("700", "50", "", "", "")})
        self.assertEqual(self.e(6).loyer_hc, D("700"))

    def test_loyer_plus_bas_reste_du_et_tout_a_zero_impaye(self):
        r = self.poster({4: ("650", "50", "", "", ""), 5: ("0", "0", "", "", "")})
        self.assertEqual((self.e(4).statut, self.e(4).reste_du), (Echeance.Statut.PARTIEL, D("50")))
        self.assertEqual(self.e(5).statut, Echeance.Statut.A_PAYER)
        self.assertEqual(dict((e.periode.month, m) for e, m in r.context["bilan"].non_encaisses), {4: D("50"), 5: D("750")})

    def test_charges_corrigees_au_meme_paiement_loyer_paye(self):
        # 1er enregistrement : 650 + 50 encaissés sur 750 dus (partiel) ; 2e : 700 + 0, le paiement reste à 700 € mais le
        # dû passe à 700 € : le loyer est payé (avant, il restait « partiel » et ressortait en retard avec un reste dû nul)
        self.poster({4: ("650", "50", "", "", "")})
        self.assertEqual(self.e(4).statut, Echeance.Statut.PARTIEL)
        self.poster({4: ("700", "0", "", "", "")})
        self.assertEqual((self.e(4).reste_du, self.e(4).statut), (D("0"), Echeance.Statut.PAYE))

    def test_loyer_plus_haut_corrige_le_du(self):
        self.poster({m: ("720", "50", "", "", "") for m in range(1, 13)})
        self.assertEqual(self.e(2).loyer_hc, D("720"))
        self.assertEqual(self.e(2).statut, Echeance.Statut.PAYE)

    def test_mois_cree_a_l_enregistrement_avec_detail(self):
        Echeance.objects.filter(bail=self.bail).delete()
        data = {"nb_charges": 0}
        for m in range(1, 13):
            cle = f"nouveau-{self.bail.pk}-2025-{m:02d}"
            data.update({f"{cle}-hc": "700", f"{cle}-ch": "55" if m <= 3 else "50"})
        self.client.post(self.url, data)
        self.assertEqual((self.e(2).charges, self.e(2).statut), (D("55"), Echeance.Statut.PAYE))
        self.assertEqual(self.e(7).ligne_recap_agence.charges, D("50"))
