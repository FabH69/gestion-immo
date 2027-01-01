"""Parcours compta, lot 1 : un seul mot (« à classer »), une seule année (relevé compris), badge honnête des cartes de
Mes dossiers, « Retenir » (décoché par défaut) et page des règles apprises. Données fictives."""
from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from . import rapprochement
from .models import Bien, ClotureSaisie, Paiement, Pret, PieceComptable, RegleRapprochement
from .test_banque import Base

D = Decimal


class BadgeDossierTests(Base):
    """Mes dossiers : une tuile par dossier (avancement du parcours, prochaine étape) ; le détail est dans le dossier."""

    def setUp(self):
        super().setUp()
        self.bien.regime_fiscal = "sci_ir"
        self.bien.comptabilite = "foncier"
        self.bien.save()
        from . import dossiers

        self.code = next(d["code"] for d in dossiers.tous() if d["formulaire"] == "2072")

    def accueil(self, annee):
        return self.client.get(f"/comptabilite/?annee={annee}").content.decode()

    def dossier(self, annee):
        return self.client.get(f"/comptabilite/dossier/{self.code}/?annee={annee}").content.decode()

    def test_tuile_seule_sans_mois_ni_blocs(self):
        page = self.accueil(2026)
        self.assertIn(f'id="dossier-{self.code}"', page)
        self.assertIn(f'href="/comptabilite/dossier/{self.code}/?annee=2026"', page)
        self.assertIn("Prochaine étape : <b>Revue des recettes</b>", page)
        for absent in ('class="mois-d"', "Factures importées, à classer", "Calendrier ·", "⚙️ Paramètres", "Déclarations 2025"):
            self.assertNotIn(absent, page)

    def test_lignes_de_releve_et_factures_dans_le_parcours(self):
        self.ligne("PRLV INCONNU", "-12.00")
        PieceComptable.objects.create(bien=self.bien, date=date(2026, 4, 1), libelle="Importée", montant=D("10"))
        page = self.dossier(2026)
        self.assertIn("Parcours de clôture 2026", page)
        self.assertIn("ligne à classer", page)
        self.assertIn("pc-rond ko", page)  # banque pas complète : bloquant
        self.assertIn("pill-d ko\">À traiter", self.accueil(2026))

    def test_sortie_sans_justificatif_compte(self):
        l = self.ligne("CB BRICO", "-30.00")
        piece = PieceComptable.objects.create(bien=self.bien, date=date(2026, 11, 8), libelle="Brico", montant=D("30"), ligne="9")
        l.piece, l.statut, l.nature = piece, l.Statut.RAPPROCHEE, "depense"
        l.save()
        self.assertIn("1 sortie sans facture jointe", self.dossier(2026))

    def test_annee_terminee_attestation_manquante_bloquante(self):
        Pret.objects.create(proprietaire=self.proprio, bien=self.bien, banque="Banque", reference="P1", montant=D("100000"),
                            taux=D("1.5"), duree_mois=240, date_premiere_echeance=date(2020, 1, 5))
        page = self.dossier(2025)
        self.assertIn("attestation", page)
        self.assertIn('id="etape-depenses"', page)
        etape = page[page.index('id="etape-depenses"'):]
        self.assertIn("pc-rond ko", etape[:200])
        self.assertIn("Valider l'étape</button>", etape[:etape.index('id="etape-', 10)])
        self.assertIn("disabled", etape[:etape.index('id="etape-', 10)])

    def test_valider_puis_annuler_une_revue(self):
        url = f"/comptabilite/dossier/{self.code}/?annee=2026"
        r = self.client.post(url, {"etape": "recettes", "action": "valider"})
        self.assertRedirects(r, url + "#etape-recettes", fetch_redirect_response=False)
        from . import parcours_dossier, dossiers

        d = dossiers.trouver(self.code)
        e = next(x for x in parcours_dossier.etapes(d, 2026) if x["code"] == "recettes")
        self.assertEqual(e["etat"], "ok")
        self.assertIn("Prochaine étape : <b>Revue des dépenses</b>", self.accueil(2026))
        self.client.post(url, {"etape": "recettes", "action": "devalider"})
        e = next(x for x in parcours_dossier.etapes(d, 2026) if x["code"] == "recettes")
        self.assertEqual(e["etat"], "todo")
        self.assertEqual(self.client.post(url, {"etape": "cloture"}).status_code, 404)  # pas une revue

    def test_alerte_loyer_manquant_ou_impaye_avant_de_valider_les_recettes(self):
        from . import parcours_dossier, dossiers

        d = dossiers.trouver(self.code)
        alertes = [a["texte"] for a in parcours_dossier.alertes_recettes(d, 2026, aujourdhui=date(2026, 11, 20), limite=20)]
        # baux du 1er janvier, loyers créés seulement pour octobre et novembre
        self.assertTrue(any("pas de loyer en janvier, février" in a and "septembre" in a for a in alertes), alertes)
        self.assertTrue(any("octobre pas soldé, reste 840,00 €" in a for a in alertes), alertes)
        Paiement.recu(self.echeance(self.bail, 10), date(2026, 10, 5), D("840"))
        self.echeance(self.garage, 10).declarer_non_recouvrable("parti")
        alertes = [a["texte"] for a in parcours_dossier.alertes_recettes(d, 2026, aujourdhui=date(2026, 11, 20), limite=20)]
        self.assertFalse(any("octobre pas soldé" in a for a in alertes), alertes)  # payé, ou abandonné
        page = self.dossier(2026)
        etape = page[page.index('id="etape-recettes"'):page.index('id="etape-depenses"')]
        self.assertIn("pas de loyer en janvier", etape)
        self.assertIn('data-confirmation="Attention, avant de valider les recettes 2026', etape)
        self.assertIn("Valider quand même ?", etape)
        # on peut valider en connaissance de cause
        self.client.post(f"/comptabilite/dossier/{self.code}/?annee=2026", {"etape": "recettes", "action": "valider"})
        e = next(x for x in parcours_dossier.etapes(d, 2026) if x["code"] == "recettes")
        self.assertEqual(e["etat"], "ok")

    def test_etapes_selon_le_regime(self):
        from . import parcours_dossier, dossiers

        codes = [e["code"] for e in parcours_dossier.etapes(dossiers.trouver(self.code), 2025)]
        # SCI à l'IR : ni FNP, ni immobilisations, ni plaquette, ni comptes courants d'associés
        self.assertEqual(codes, ["recettes", "depenses", "tresorerie", "cloture", "juridique"])
        from .models import Proprietaire

        moi = Proprietaire.objects.create(nom="Martin Paul", type=Proprietaire.Type.NOM_PROPRE)
        Bien.objects.create(proprietaire=moi, nom="Les Tilleuls", adresse="3 rue", code_postal="69000", ville="Lyon",
                            regime_fiscal="lmnp")
        lmnp = next(d for d in dossiers.tous() if d["formulaire"] == "2031")
        codes = [e["code"] for e in parcours_dossier.etapes(lmnp, 2025)]
        self.assertEqual(codes, ["recettes", "depenses", "fnp", "immos", "tresorerie", "exploitant", "cloture",
                                 "plaquette"])

    def test_calendrier_du_dossier_en_haut(self):
        page = self.dossier(2025)
        self.assertIn("Calendrier · ", page)
        self.assertIn("Clôturer 2025", page)
        self.assertLess(page.index("Calendrier · "), page.index("Parcours de clôture 2025"))


class VocabulaireTests(Base):
    def test_a_classer_partout(self):
        self.bien.regime_fiscal = "sci_ir"
        self.bien.save()
        PieceComptable.objects.create(bien=self.bien, date=date(2026, 4, 1), libelle="Importée", montant=D("10"))
        from . import dossiers

        code = next(d["code"] for d in dossiers.tous() if d["formulaire"] == "2072")
        page = self.client.get(f"/comptabilite/dossier/{code}/?annee=2026").content.decode()
        self.assertIn("à classer", page)
        self.assertNotIn("pas encore saisie", page)


class RetenirTests(Base):
    def test_motif_sans_chiffres(self):
        self.assertEqual(rapprochement.motif_propose("PRLV SEPA EDF 12/11 REF 4587"), "PRLV SEPA EDF")
        self.assertEqual(rapprochement.motif_propose("123 456"), "")
        self.assertLessEqual(len(rapprochement.motif_propose("VIREMENT EN VOTRE FAVEUR DE MONSIEUR DUPONTEL JEAN")), 30)

    def test_retenir_decoche_par_defaut_et_regle_creee(self):
        l = self.ligne("PRLV SEPA SYNDIC COPRO 0423", "-300.00")
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=aucune&an=toutes")
        html = r.content.decode()
        self.assertIn('name="retenir" value="1">', html)
        self.assertNotIn('name="retenir" value="1" checked', html)
        self.assertIn('value="PRLV SEPA SYNDIC COPRO"', html)
        self.assertIn("Règles apprises sur ce compte (0)", html)
        self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                         {"action": "choisir", "ligne": l.pk, "nature": "depense", "bien": self.bien.pk, "rubrique": "13",
                          "retenir": "1", "motif": "PRLV SEPA SYNDIC COPRO"})
        regle = RegleRapprochement.objects.get()
        self.assertEqual(regle.motif, "PRLV SEPA SYNDIC COPRO")
        suivante = self.ligne("PRLV SEPA SYNDIC COPRO 0524", "-300.00", jour=date(2026, 12, 2))
        self.assertEqual(self.proposer(suivante).certitude, rapprochement.SURE)

    def test_sans_cocher_retenir_aucune_regle(self):
        l = self.ligne("PRLV SEPA SYNDIC COPRO 0423", "-300.00")
        self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                         {"action": "choisir", "ligne": l.pk, "nature": "depense", "bien": self.bien.pk, "rubrique": "13",
                          "motif": "PRLV SEPA SYNDIC COPRO"})
        self.assertFalse(RegleRapprochement.objects.exists())

    def test_page_des_regles(self):
        RegleRapprochement.objects.create(compte=self.compte, motif="EDF", action=RegleRapprochement.Action.DEPENSE, bien=self.bien)
        self.ligne("PRLV EDF 12", "-40.00")
        r = self.client.get(f"/admin/patrimoine/reglerapprochement/?compte__id__exact={self.compte.pk}")
        self.assertContains(r, "Règles apprises sur le relevé")
        self.assertContains(r, "Les Lilas")


class ATraiterTests(Base):
    URL = "/comptabilite/a-traiter/"
    def setUp(self):
        super().setUp()
        # octobre déjà réglé : le virement de 840 € de novembre ne peut régler que novembre (ligne sûre)
        Paiement.recu(self.echeance(self.bail, 10), date(2026, 10, 5), D("840"))


    def test_page_range_par_effort(self):
        f = PieceComptable.objects.create(bien=self.bien, date=date(2026, 10, 28), fournisseur="EDF", montant=D("86.40"), ligne="6")
        jumelee = self.ligne("PRLV SEPA EDF FACT 1045", "-86.40", date(2026, 11, 12))
        sure = self.ligne("VIR SEPA M DURAND JEAN", "840")
        inconnue = self.ligne("CB TRUC MACHIN", "-17.00")
        PieceComptable.objects.create(bien=self.bien, date=date(2026, 4, 1), libelle="Importée", montant=D("10"))
        r = self.client.get(self.URL)
        self.assertEqual([l.pk for l in r.context["jumelees"]], [jumelee.pk])
        self.assertEqual([l.pk for l in r.context["sures"]], [sure.pk])
        self.assertEqual([l.pk for l in r.context["aucune"]], [inconnue.pk])
        self.assertEqual(r.context["nb_factures"], 1)
        self.assertContains(r, "Facture et paiement trouvés ensemble")
        self.assertContains(r, f"#ligne-{inconnue.pk}")
        # Relier : la facture est payée à la date du relevé
        self.client.post(self.URL, {"action": "valider", "ligne": jumelee.pk})
        f.refresh_from_db()
        self.assertEqual(f.date_paiement, date(2026, 11, 12))
        # Valider les sûres
        self.client.post(self.URL, {"action": "valider_sures", "lignes": [sure.pk]})
        sure.refresh_from_db()
        self.assertEqual(sure.statut, sure.Statut.RAPPROCHEE)

    def test_plus_dans_le_menu_bandeau_et_pastille_sur_mes_dossiers(self):
        self.bien.regime_fiscal = "sci_ir"
        self.bien.save()
        self.ligne("CB TRUC", "-17.00")
        from . import dossiers

        code = dossiers.tous()[0]["code"]
        r = self.client.get("/comptabilite/")
        page = r.content.decode()
        self.assertNotIn(">À traiter</span>", page.split('id="content"')[0])  # plus d'entrée « À traiter » dans le menu
        self.assertIn("lignes de relevé et factures à classer", page)  # pastille sur « Mes dossiers »
        self.assertIn('class="bandeau-traiter" href="/comptabilite/a-traiter/"', page)
        self.assertContains(r, "Tout traiter · <b>1</b>")
        carte = next(c for c in r.context["cartes"] if c["code"] == code)
        self.assertEqual(carte["nb_a_traiter"], 1)
        self.assertContains(r, "À traiter · <b>1</b>")

    def test_onglet_a_traiter_du_dossier(self):
        self.bien.regime_fiscal = "sci_ir"
        self.bien.save()
        l = self.ligne("CB TRUC", "-17.00")
        from . import dossiers

        code = dossiers.tous()[0]["code"]
        url = f"/comptabilite/dossier/{code}/a-traiter/"
        self.assertContains(self.client.get(f"/comptabilite/dossier/{code}/"), f'href="{url}"')  # onglet du dossier
        r = self.client.get(url)
        self.assertEqual(len(r.context["aucune"]), 1)
        self.assertEqual(r.context["dossier"]["code"], code)
        self.assertTrue(next(o for o in r.context["onglets"] if o["code"] == "a_traiter")["actif"])
        self.assertNotContains(r, "Tous les dossiers")
        # ancien lien ?dossier= : renvoie sur l'onglet du dossier
        self.assertRedirects(self.client.get(f"{self.URL}?dossier={code}"), url, fetch_redirect_response=False)
        # un geste depuis l'onglet revient sur l'onglet
        self.assertRedirects(self.client.post(url, {"action": "pas_de_facture", "ligne": l.pk}), url, fetch_redirect_response=False)
        self.assertEqual(self.client.get("/comptabilite/dossier/inconnu/a-traiter/").status_code, 404)

    def test_facture_d_un_bien_hors_dossier_reste_sur_tout_traiter(self):
        PieceComptable.objects.create(bien=self.bien, date=date(2026, 4, 1), libelle="Importée", montant=D("10"))
        type(self.bien).objects.filter(pk=self.bien.pk).update(regime_fiscal="nu", option_fiscale="micro", comptabilite="")  # micro-foncier : aucun cerfa
        r = self.client.get(self.URL)
        self.assertEqual(r.context["nb_hors_dossier"], 1)
        self.assertContains(r, "dans aucun dossier")
        self.assertEqual(r.context["nb_factures"], 1)

    def test_pas_de_facture(self):
        l = self.ligne("CB BRICO", "-30.00")
        piece = PieceComptable.objects.create(bien=self.bien, date=date(2026, 11, 8), libelle="Brico", montant=D("30"), ligne="9")
        l.piece, l.statut, l.nature = piece, l.Statut.RAPPROCHEE, "depense"
        l.save()
        self.assertEqual(len(self.client.get(self.URL).context["justificatifs"]), 1)
        self.client.post(self.URL, {"action": "pas_de_facture", "ligne": l.pk})
        self.assertEqual(len(self.client.get(self.URL).context["justificatifs"]), 0)


class ValidationAutoTests(Base):
    def setUp(self):
        super().setUp()
        # octobre déjà réglé : le virement de 840 € de novembre ne peut régler que novembre (ligne sûre)
        Paiement.recu(self.echeance(self.bail, 10), date(2026, 10, 5), D("840"))

    def test_sures_validees_toutes_seules_puis_annulees(self):
        sure = self.ligne("VIR SEPA M DURAND JEAN", "840")
        douteuse = self.ligne("CB TRUC MACHIN", "-17.00")
        self.assertEqual(rapprochement.valider_sures(self.compte, auto=True), 1)
        sure.refresh_from_db()
        douteuse.refresh_from_db()
        self.assertIsNotNone(sure.validee_auto)
        self.assertEqual(douteuse.statut, douteuse.Statut.A_TRAITER)
        r = self.client.get("/comptabilite/a-traiter/")
        self.assertContains(r, "validée toute seule")
        self.client.post("/comptabilite/a-traiter/", {"action": "annuler", "ligne": sure.pk})
        sure.refresh_from_db()
        self.assertEqual((sure.statut, sure.validee_auto), (sure.Statut.A_TRAITER, None))

    def test_synchro_valide_seulement_si_option(self):
        from unittest import mock

        from .releves import Ligne, Releve
        from .views import synchro_banque

        synchro = mock.MagicMock(connecte=True, compte=self.compte, banque="Banque fictive")
        lu = Releve("API", [Ligne(date(2026, 11, 8), "VIR SEPA M DURAND JEAN", D("840"))])
        with mock.patch.object(synchro_banque.enable_banking, "recuperer", return_value=lu):
            synchro_banque.synchroniser(None, synchro)
        self.assertEqual(self.compte.lignes.get().statut, "a_traiter")
        self.compte.lignes.all().delete()
        self.compte.validation_auto = True
        self.compte.save()
        with mock.patch.object(synchro_banque.enable_banking, "recuperer", return_value=lu):
            imp = synchro_banque.synchroniser(None, synchro)
        ligne = self.compte.lignes.get()
        self.assertEqual(ligne.statut, ligne.Statut.RAPPROCHEE)
        self.assertIsNotNone(ligne.validee_auto)
        self.assertEqual(imp.validees_auto, 1)
        self.assertIn("1 sûre(s) validée(s)", synchro.dernier_message)


class ClotureTests(Base):
    """Lot 3 : onglet Clôture du dossier, Trouver l'écart, Clôturer l'exercice (un seul verrou), revue N / N-1, frise."""

    def setUp(self):
        super().setUp()
        from . import dossiers

        Bien.objects.filter(pk=self.bien.pk).update(regime_fiscal="sci_ir", comptabilite="foncier")
        self.dossier = next(d for d in dossiers.tous() if d["formulaire"] == "2072")
        self.url = f"/comptabilite/dossier/{self.dossier['code']}/cloture/?annee=2025"

    def releve_2025(self, solde_fin="1000.00"):
        from .models import ImportReleve

        ImportReleve.objects.create(compte=self.compte, fichier="dec.ofx", format="OFX", date_debut=date(2025, 12, 1),
                                    date_fin=date(2025, 12, 31), solde_debut=D("1000.00"), solde_fin=D(solde_fin))
        self.compte.solde_initial, self.compte.date_solde_initial = D("1000.00"), date(2025, 1, 1)
        self.compte.save()

    def test_lignes_a_classer_bloquent(self):
        self.releve_2025()
        self.ligne("CB TRUC", "-17.00", jour=date(2025, 6, 3))
        r = self.client.get(self.url)
        banque = next(e for e in r.context["etapes"] if e["code"] == "banque")
        self.assertTrue(banque["bloquant"])
        self.assertFalse(r.context["peut_cloturer"])
        self.client.post(self.url, {"action": "cloturer"})
        self.assertFalse(ClotureSaisie.objects.exists())

    def test_trouver_l_ecart(self):
        from . import cloture

        self.releve_2025(solde_fin="990.00")
        self.assertEqual(cloture.premier_ecart(self.compte, 2025)[1], D("-10.00"))
        soldes_ = next(e for e in self.client.get(self.url).context["etapes"] if e["code"] == "soldes")
        self.assertTrue(soldes_["bloquant"])
        self.assertIn("31/12/2025", soldes_["texte"])

    def test_cloturer_un_seul_geste_puis_rouvrir(self):
        from django.core.exceptions import ValidationError

        from .models import ExerciceBancaire, SaisieBloquee

        self.releve_2025()
        r = self.client.get(self.url)
        self.assertTrue(r.context["peut_cloturer"], [e for e in r.context["etapes"] if e["bloquant"]])
        self.client.post(self.url, {"action": "cloturer"})
        cl = ClotureSaisie.objects.get(active=True)
        self.assertTrue(SaisieBloquee.objects.filter(bien=self.bien, annee=2025, cloture=cl, active=True).exists())
        self.assertTrue(ExerciceBancaire.est_verrouillee(self.compte.pk, 2025))
        piece = PieceComptable(bien=self.bien, date=date(2025, 5, 1), fournisseur="X", montant=D("50"), ligne="9")
        with self.assertRaisesMessage(ValidationError, "Exercice 2025 clôturé"):
            piece.full_clean()
        self.assertContains(self.client.get("/comptabilite/?annee=2025"), "🔒 Clôturé")  # tuile du dossier
        self.client.post(self.url, {"action": "rouvrir"})
        self.assertFalse(SaisieBloquee.objects.filter(bien=self.bien, annee=2025, active=True).exists())
        self.assertFalse(ExerciceBancaire.est_verrouillee(self.compte.pk, 2025))
        self.assertTrue(ClotureSaisie.objects.filter(active=False).exists())

    def test_annee_en_cours_pas_de_cloture(self):
        annee = timezone.localdate().year  # l'année en cours, quelle qu'elle soit (le test écrivait 2026 en dur)
        r = self.client.get(f"/comptabilite/dossier/{self.dossier['code']}/cloture/?annee={annee}")
        self.assertFalse(r.context["peut_cloturer"])
        self.assertContains(r, "L'année n'est pas terminée")

    def test_revue_et_c_est_normal(self):
        PieceComptable.objects.create(bien=self.bien, date=date(2024, 3, 1), date_paiement=date(2024, 3, 1), fournisseur="Assureur",
                                      montant=D("300"), ligne="8")
        r = self.client.get(self.url)
        self.assertEqual(len(r.context["revue"]), 1)
        self.assertIn("rien en 2025", r.context["revue"][0]["texte"])
        self.client.post(self.url, {"action": "normal", "cle": r.context["revue"][0]["cle"]})
        self.assertEqual(self.client.get(self.url).context["revue"], [])

    def test_frise_des_mois(self):
        from . import cloture

        self.ligne("CB TRUC", "-17.00", jour=date(2026, 3, 3))
        self.ligne("VIR X", "10.00", jour=date(2026, 2, 3)).__class__.objects.filter(libelle="VIR X").update(statut="rapprochee")
        mois = cloture.mois_du_dossier([self.compte], 2026, aujourdhui=date(2026, 6, 30))
        self.assertEqual([m["etat"] for m in mois[:7]], ["vide", "ok", "todo", "vide", "vide", "vide", "vide"])
        self.assertEqual(mois[11]["etat"], "vide")


class ClotureCompteParatgeTests(TestCase):
    def test_compte_partage_verrouille_quand_les_deux_sont_clotures(self):
        from . import cloture, dossiers
        from .models import Bien, CompteBancaire, ExerciceBancaire, Proprietaire

        p = Proprietaire.objects.create(nom="Moi", type=Proprietaire.Type.NOM_PROPRE)
        commun = {"proprietaire": p, "adresse": "1 rue", "code_postal": "69000", "ville": "Lyon"}
        Bien.objects.create(nom="Nu", regime_fiscal="nu", comptabilite="foncier", **commun)
        Bien.objects.create(nom="Meublé", comptabilite="lmnp", **commun)
        compte = CompteBancaire.objects.create(proprietaire=p, nom="Compte perso", solde_initial=D("0"), date_solde_initial=date(2025, 1, 1))
        d2044, d2031 = dossiers.trouver("2044"), dossiers.trouver("2031")
        cloture.cloturer(d2044, 2025)
        self.assertFalse(ExerciceBancaire.est_verrouillee(compte.pk, 2025))
        cloture.cloturer(d2031, 2025)
        self.assertTrue(ExerciceBancaire.est_verrouillee(compte.pk, 2025))
        cloture.rouvrir(d2044, 2025)
        self.assertFalse(ExerciceBancaire.est_verrouillee(compte.pk, 2025))


class DeclarationParcoursTests(Base):
    """Lot 4 : calendrier fiscal, onglet « Déclaration » du dossier, statut des dossiers sur la 2042, archive zip."""

    def setUp(self):
        super().setUp()
        from . import dossiers

        Bien.objects.filter(pk=self.bien.pk).update(regime_fiscal="sci_ir", comptabilite="foncier")
        self.dossier = next(d for d in dossiers.tous() if d["formulaire"] == "2072")
        self.url = f"/comptabilite/dossier/{self.dossier['code']}/declaration/?annee=2025"

    def cloturer(self):
        return ClotureSaisie.objects.create(dossier=self.dossier["code"], annee=2025)

    def declarer(self, le=date(2026, 5, 15)):
        from .models import DeclarationFaite

        return DeclarationFaite.objects.create(annee=2025, formulaire="2072", proprietaire=self.proprio, date_declaration=le)

    def test_date_des_declarations_professionnelles(self):
        from .parcours_declaration import date_pro

        self.assertEqual(date_pro(2026), date(2026, 5, 20))  # 2e jour ouvré après le 1er mai (mardi 5) + 15 jours

    def test_calendrier_suit_les_clotures_et_declarations(self):
        from .parcours_declaration import calendrier

        def etats(jour):
            return {e["libelle"]: e["etat"] for e in calendrier(2025, aujourdhui=jour)}

        e = etats(date(2026, 3, 1))
        self.assertEqual(e["Clôturer 2025"], "ko")  # fin janvier passée, rien de clôturé
        self.assertEqual(e["2072"], "futur")
        self.assertIn("Déclaration de revenus 2042", e)
        self.assertEqual(etats(date(2026, 5, 1))["2072"], "todo")  # moins de 45 jours avant l'échéance
        self.cloturer()
        self.assertEqual(etats(date(2026, 3, 1))["Clôturer 2025"], "ok")
        self.declarer()
        self.assertEqual(etats(date(2026, 6, 1))["2072"], "ok")
        self.assertEqual(etats(date(2025, 6, 1))["Clôturer 2025"], "futur")  # année pas finie

    def test_calendrier_en_haut_du_dossier(self):
        page = self.client.get(f"/comptabilite/dossier/{self.dossier['code']}/?annee=2025").content.decode()
        self.assertIn("revenus 2025", page)
        self.assertIn("Clôturer 2025", page)
        self.assertIn(f"/comptabilite/dossier/{self.dossier['code']}/cloture/?annee=2025", page)

    def test_onglet_declaration_et_case_cochee(self):
        r = self.client.get(self.url)
        codes = [e["code"] for e in r.context["etapes"]]
        self.assertEqual(codes, ["cloture", "cerfa", "declaree", "2042", "archive"])
        self.assertContains(r, "Déclaration</a>")  # onglet
        self.assertEqual(r.context["etapes"][2]["etat"], "vide")  # pas clôturé : pas encore
        self.cloturer()
        r = self.client.get(self.url)
        self.assertEqual(r.context["etapes"][0]["etat"], "ok")
        self.assertEqual(r.context["etapes"][2]["etat"], "todo")
        r = self.client.post("/comptabilite/declarations/", {"action": "cocher", "annee": "2025", "formulaire": "2072",
                                                            "proprietaire": self.proprio.pk, "date": "2026-05-15", "retour": self.url})
        self.assertRedirects(r, self.url, fetch_redirect_response=False)
        r = self.client.get(self.url)
        self.assertEqual(r.context["etapes"][2]["etat"], "ok")
        self.assertContains(r, "Cochée le 15/05/2026")

    def test_chaine_d_une_societe(self):
        from . import dossiers
        from .parcours_declaration import chaine

        Bien.objects.filter(pk=self.bien.pk).update(regime_fiscal="is", comptabilite="societe")
        d = next(x for x in dossiers.tous() if x["formulaire"] == "societe")
        codes = [e["code"] for e in chaine(d, 2025, dossiers.resume(d, 2025))]
        self.assertEqual(codes[:3], ["cloture", "cerfa", "declaree"])
        self.assertIn("plaquette", codes)
        self.assertIn("ag", codes)
        self.assertNotIn("2042", codes)

    def test_ma_declaration_dit_d_ou_viennent_les_cases(self):
        page = self.client.get("/comptabilite/ma-declaration-de-revenus/?annee=2025").content.decode()
        self.assertIn("Vient de :", page)
        self.assertIn("Montants provisoires", page)
        self.assertIn("pas encore clôturé", page)
        self.declarer()
        page = self.client.get("/comptabilite/ma-declaration-de-revenus/?annee=2025").content.decode()
        self.assertIn("Déclaré le 15/05/2026", page)
        self.assertNotIn("Montants provisoires", page)

    def test_archive_zip_de_l_annee(self):
        import io
        import tempfile
        import zipfile

        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings

        with tempfile.TemporaryDirectory() as prive, override_settings(PRIVE_ROOT=prive):
            PieceComptable.objects.create(bien=self.bien, date=date(2025, 3, 2), date_paiement=date(2025, 3, 5), fournisseur="Plombier Dupont",
                                          libelle="Fuite", montant=D("120.50"), ligne="9", fichier=SimpleUploadedFile("f.pdf", b"%PDF-1.4 facture"))
            self.ligne("CB PLOMBIER", "-120.50", jour=date(2025, 3, 5))
            r = self.client.get(f"/comptabilite/dossier/{self.dossier['code']}/archive/?annee=2025")
        self.assertEqual(r["Content-Type"], "application/zip")
        self.assertIn("SCI_Lilas_2072_2025.zip", r["Content-Disposition"])
        z = zipfile.ZipFile(io.BytesIO(r.content))
        noms = z.namelist()
        self.assertIn("factures/2025-03-05_Plombier_Dupont_1.pdf".replace("_1.pdf", f"_{PieceComptable.objects.get().pk}.pdf"), noms)
        self.assertIn("120,50", z.read("factures.csv").decode("utf-8-sig"))
        self.assertIn("CB PLOMBIER", z.read("releve_bancaire.csv").decode("utf-8-sig"))
        self.assertIn("attestations_emprunt.csv", noms)
        self.assertIn("Provisoire", z.read("LISEZMOI.txt").decode())


class Lot5Tests(Base):
    """Lot 5 : menu en 5 entrées, photo de facture depuis À traiter, loyers pas vus sur le relevé, page Banque et
    trésorerie, opérations prévues cochées toutes seules quand la ligne arrive."""

    def test_menu_en_quatre_entrees(self):
        page = self.client.get("/comptabilite/").content.decode()
        for libelle in ("Mes dossiers", "Factures", "Banque et trésorerie", "Réglages compta"):
            self.assertIn(libelle, page)
        self.assertIn("/loyers/tresorerie/", page)  # l'entrée Banque et trésorerie ouvre la Prévision (27/12/2026)
        self.assertNotIn("/comptabilite/banque/", page)
        self.assertIn("Revue des comptes", page)  # rangée sous Mes dossiers
        self.assertContains(self.client.get("/comptabilite/revue-des-comptes/"), "Mes dossiers")

    def test_loyers_pas_vus_seulement_si_le_releve_va_au_dela(self):
        from .banque_tresorerie import loyers_pas_vus

        jour = date(2026, 11, 20)
        self.assertEqual(loyers_pas_vus([self.compte], jour), [])  # aucun relevé : on ne sait pas
        self.ligne("PRLV EDF", "-10.00", date(2026, 11, 8))
        lots = {(x["bail"].lot.designation, x["echeance"].periode.month) for x in loyers_pas_vus([self.compte], jour)}
        self.assertIn(("Garage", 11), lots)  # dû le 1er, relevé jusqu'au 8 : 7 jours
        self.assertNotIn(("Apt 1er", 11), lots)  # dû le 5, relevé pas encore au 10
        self.ligne("PRLV EAU", "-12.00", date(2026, 11, 12))
        self.assertIn(("Apt 1er", 11), {(x["bail"].lot.designation, x["echeance"].periode.month) for x in loyers_pas_vus([self.compte], jour)})
        self.compte.mode = self.compte.Mode.SAISIE
        self.compte.save()
        self.assertEqual(loyers_pas_vus([self.compte], jour), [])

    def test_loyers_pas_vus_dans_a_traiter(self):
        from datetime import timedelta

        from .models import Echeance

        # loyers des deux derniers mois, comme l'appli les crée chaque mois (la base du test n'a qu'octobre et
        # novembre 2026 : à partir de février 2027, ils sortaient de la fenêtre regardée et le test échouait)
        debut = timezone.localdate().replace(day=1)
        for _ in range(2):
            debut = (debut - timedelta(days=1)).replace(day=1)
            Echeance.generer_pour_mois(debut)
        self.ligne("PRLV EDF", "-10.00", date.today())
        page = self.client.get("/comptabilite/a-traiter/").content.decode()
        self.assertIn("Loyers pas vus sur le relevé", page)
        self.assertIn(f"/impayes/relancer/?bail=", page)

    def test_photo_depuis_a_traiter(self):
        import tempfile

        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings

        l = self.ligne("CB BRICOLAGE", "-42.00", date(2026, 11, 8))
        with tempfile.TemporaryDirectory() as prive, override_settings(PRIVE_ROOT=prive):
            self.assertContains(self.client.get("/comptabilite/a-traiter/"), "📷 Photo")
            self.client.post("/comptabilite/a-traiter/", {"ligne": l.pk, "action": "photo",
                                                          "piece": SimpleUploadedFile("ticket.jpg", b"\xff\xd8\xff photo", content_type="image/jpeg")})
            l.refresh_from_db()
            self.assertEqual(l.statut, l.Statut.RAPPROCHEE)
            self.assertTrue(l.piece.fichier)
            self.assertEqual(l.piece.montant, D("42.00"))

    def test_operation_prevue_cochee_quand_la_ligne_arrive(self):
        from . import tresorerie
        from .models import ImportReleve, OperationPrevue

        jour = date(2026, 11, 20)
        ImportReleve.objects.create(compte=self.compte, fichier="r.ofx", format="OFX", date_debut=date(2026, 11, 1), date_fin=jour,
                                    solde_debut=D("0"), solde_fin=D("5000"))
        OperationPrevue.objects.create(compte=self.compte, libelle="CFE", montant=D("1500"), date=date(2026, 11, 25))
        OperationPrevue.objects.create(compte=self.compte, libelle="Travaux", montant=D("300"), date=date(2026, 11, 15))
        OperationPrevue.objects.create(compte=self.compte, libelle="Vieux", montant=D("80"), date=date(2026, 10, 1))
        self.ligne("PRLV DGFIP CFE", "-1500.00", date(2026, 11, 18))  # arrivée 7 jours en avance
        p = tresorerie.prevision(self.compte, jour, 60)
        prevues = [m["libelle"] for m in p.mouvements if m["nature"] == "prevue"]
        self.assertNotIn("CFE", prevues)
        self.assertEqual([x["operation"].libelle for x in p.passees], ["CFE"])
        self.assertIn("Travaux", prevues)  # 5 jours de retard, pas encore vue : toujours attendue
        self.assertNotIn("Vieux", prevues)

    def test_ancienne_page_banque_redirige_vers_la_prevision(self):
        """Demande du 27/12/2026 : l'écran « Banque et trésorerie » est retiré, il ne reste que la Prévision, qui reprend
        les lignes à classer, les loyers pas vus sur le relevé, la fiche du compte et l'ajout d'un compte."""
        from .models import ImportReleve

        ImportReleve.objects.create(compte=self.compte, fichier="r.ofx", format="OFX", date_debut=date(2026, 11, 1),
                                    date_fin=date.today(), solde_debut=D("0"), solde_fin=D("2500"))
        self.ligne("PRLV EDF", "-10.00", date.today())
        self.assertRedirects(self.client.get("/comptabilite/banque/"), "/loyers/tresorerie/", fetch_redirect_response=False)
        self.assertRedirects(self.client.get(f"/comptabilite/banque/?compte={self.compte.pk}"),
                             f"/loyers/tresorerie/?compte={self.compte.pk}", fetch_redirect_response=False)
        r = self.client.get("/loyers/tresorerie/")
        self.assertContains(r, "<h1>Prévision</h1>", html=True)
        self.assertContains(r, "Compte SCI")
        self.assertContains(r, "de relevé à classer")
        self.assertContains(r, "Ajouter un compte")
        self.assertNotContains(r, "Banque et trésorerie</a> ›")
        r = self.client.get(f"/loyers/tresorerie/?compte={self.compte.pk}")
        self.assertContains(r, "Fiche du compte")
        self.assertContains(r, f"/loyers/releve-de-banque/?compte={self.compte.pk}")
