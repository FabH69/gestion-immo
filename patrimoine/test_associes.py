"""Associés créés sur la fiche du propriétaire, puis proposés en liste dans la partie Banque. Données fictives."""
from datetime import date
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase

from . import rapprochement
from .admin.loyers import CompteBancaireForm
from .models import Associe, CompteBancaire, LigneReleve, Proprietaire, RegleRapprochement
from .test_banque import Base

D = Decimal


class AssociesBanqueTests(Base):
    def setUp(self):
        super().setUp()
        self.jp = Associe.objects.create(proprietaire=self.proprio, nom="Jean-Pierre Dupont", parts=D("40"))
        self.autre = Proprietaire.objects.create(nom="SCI Voisine", type=Proprietaire.Type.SCI_IR)
        self.etranger = Associe.objects.create(proprietaire=self.autre, nom="Claire Autre")

    def releve(self):
        return self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=aucune").content.decode()

    def test_bloc_associes_sur_fiche_proprietaire(self):
        r = self.client.get(f"/admin/patrimoine/proprietaire/{self.proprio.pk}/change/")
        self.assertContains(r, "proposés ensuite en liste dans la partie Banque")
        self.assertContains(r, 'value="Jean-Pierre Dupont"')

    def test_sans_case_cochee_tous_les_associes_du_titulaire(self):
        self.assertEqual(self.compte.noms_associes, ["Jean-Pierre Dupont", "Martin Paul"])

    def test_associes_coches_seulement(self):
        self.compte.associes.set([self.jp])
        compte = CompteBancaire.objects.get(pk=self.compte.pk)
        self.assertEqual(compte.noms_associes, ["Jean-Pierre Dupont"])

    def test_fiche_compte_ne_propose_que_les_associes_du_titulaire(self):
        form = CompteBancaireForm(instance=self.compte)
        self.assertEqual(sorted(a.nom for a in form.fields["associes"].queryset), ["Jean-Pierre Dupont", "Martin Paul"])
        html = str(form["associes"])
        self.assertIn('type="checkbox"', html)
        self.assertNotIn("Claire Autre", html)

    def test_associe_d_un_autre_proprietaire_refuse(self):
        form = CompteBancaireForm(data={"proprietaire": self.proprio.pk, "nom": "Nouveau", "mode": CompteBancaire.Mode.RELEVE,
                                        "associes": [self.etranger.pk], "actif": "on"})
        self.assertFalse(form.is_valid())
        self.assertIn("ne sont pas associés de SCI Lilas", str(form.errors["associes"]))

    def test_releve_liste_deroulante(self):
        self.ligne("VIR APPORT", "1000.00")
        html = self.releve()
        self.assertIn('<select name="associe" data-requis>', html)
        self.assertIn('<option value="Jean-Pierre Dupont">Jean-Pierre Dupont</option>', html)
        self.assertNotIn('value="__autre"', html)  # un virement interne n'est plus un « autre associé »
        self.assertNotIn("Claire Autre", html)

    def test_releve_sans_associe_lien_vers_fiche(self):
        Associe.objects.filter(proprietaire=self.proprio).delete()
        self.ligne("VIR APPORT", "1000.00")
        html = self.releve()
        self.assertIn('<input type="text" name="associe"', html)
        self.assertIn(f"/admin/patrimoine/proprietaire/{self.proprio.pk}/change/", html)

    def test_proposition_reprend_le_nom_exact(self):
        l = self.ligne("VIR SEPA JEAN PIERRE DUPONT APPORT", "2000.00")
        p = rapprochement.proposer(l, rapprochement.Contexte(CompteBancaire.objects.get(pk=self.compte.pk)))
        self.assertEqual((p.nature, p.associe), ("tresorerie", "Jean-Pierre Dupont"))

    def test_choix_dans_la_liste_et_autre(self):
        l = self.ligne("VIR APPORT", "1000.00")
        url = f"/loyers/releve-de-banque/?compte={self.compte.pk}"
        self.client.post(url, {"action": "choisir", "ligne": l.pk, "nature": "tresorerie", "associe": "Jean-Pierre Dupont"})
        l.refresh_from_db()
        self.assertEqual(l.associe, "Jean-Pierre Dupont")
        l2 = self.ligne("VIR DIVERS", "300.00")
        self.client.post(url, {"action": "choisir", "ligne": l2.pk, "nature": "tresorerie", "associe": "__autre",
                               "associe_autre": "Virement interne – Livret"})
        l2.refresh_from_db()
        self.assertEqual(l2.associe, "Virement interne – Livret")

    def test_regle_associe_en_liste(self):
        RegleRapprochement.objects.create(compte=self.compte, motif="DUPONT", action=RegleRapprochement.Action.TRESORERIE,
                                          associe="Jean-Pierre Dupont")
        r = self.client.get(f"/admin/patrimoine/comptebancaire/{self.compte.pk}/change/")
        self.assertRegex(r.content.decode(), r'<select name="regles-0-associe"[^>]*>')


class ApportRepartiTests(Base):
    """Apport en compte courant réparti entre plusieurs associés ; mouvement interne limité aux comptes de l'entité."""
    def setUp(self):
        super().setUp()
        type(self.proprio).objects.filter(pk=self.proprio.pk).update(type="sci_is")  # comptes courants : sociétés à l'IS
        self.proprio.refresh_from_db()
        Associe.objects.create(proprietaire=self.proprio, nom="Jean-Pierre Dupont")
        self.url = f"/loyers/releve-de-banque/?compte={self.compte.pk}"

    def choisir(self, ligne, **donnees):
        post = {"action": "choisir", "ligne": ligne.pk, "nature": "tresorerie", "repartir_associes": "1",
                "part_associe": ["Jean-Pierre Dupont", "Martin Paul"]}
        post.update(donnees)
        return self.client.post(self.url, post, follow=True)

    def test_fenetre_libelles_distincts(self):
        self.ligne("VIR INST SCI ALFAB", "1208.00")
        html = self.client.get(self.url + "&onglet=aucune").content.decode()
        self.assertIn("un apport en compte courant d'associé", html)
        self.assertIn("un mouvement interne de trésorerie", html)
        self.assertIn("Répartir la somme entre plusieurs associés", html)
        self.assertNotIn("Autre (virement interne", html)

    def test_repartition_entre_deux_associes(self):
        l = self.ligne("VIR INST SCI ALFAB", "1208.00")
        self.choisir(l, part_montant=["604,00", "604"])
        l.refresh_from_db()
        self.assertEqual((l.nature, l.statut), ("tresorerie", LigneReleve.Statut.RAPPROCHEE))
        self.assertEqual(l.parts_associes, [{"associe": "Jean-Pierre Dupont", "montant": "604.00"},
                                            {"associe": "Martin Paul", "montant": "604.00"}])
        cc = {c["associe"]: c["solde"] for c in rapprochement.comptes_courants(self.proprio)}
        self.assertEqual(cc, {"Jean-Pierre Dupont": D("604.00"), "Martin Paul": D("604.00")})
        html = self.client.get(self.url + "&onglet=faites").content.decode()  # « Changer » : la répartition reprise
        self.assertIn('name="repartir_associes" value="1" checked', html)
        self.assertIn('name="part_montant" size="9" placeholder="0,00" value="604.00"', html)

    def test_remboursement_reparti_negatif(self):
        l = self.ligne("VIR REMB CCA", "-300.00")
        self.choisir(l, part_montant=["100", "200"])
        cc = {c["associe"]: c["solde"] for c in rapprochement.comptes_courants(self.proprio)}
        self.assertEqual(cc, {"Jean-Pierre Dupont": D("-100.00"), "Martin Paul": D("-200.00")})

    def test_total_different_refuse(self):
        l = self.ligne("VIR INST SCI ALFAB", "1208.00")
        r = self.choisir(l, part_montant=["600", "600"])
        l.refresh_from_db()
        self.assertEqual(l.statut, LigneReleve.Statut.A_TRAITER)
        self.assertContains(r, "la répartition fait 1200.00 € au lieu de 1208.00 €")

    def test_derapprocher_efface_la_repartition(self):
        l = self.ligne("VIR INST SCI ALFAB", "1208.00")
        self.choisir(l, part_montant=["604", "604"])
        l.refresh_from_db()
        rapprochement.derapprocher(l)
        l.refresh_from_db()
        self.assertEqual((l.parts_associes, l.associe), ([], ""))

    def test_changer_associe_d_une_part(self):
        l = self.ligne("VIR INST SCI ALFAB", "1208.00")
        self.choisir(l, part_montant=["604", "604"])
        self.client.post(f"/loyers/comptes-courants/{self.proprio.pk}/", {"action": "changer_associe", "mouvement": f"part:{l.pk}:1",
                                                                          "nouvel_associe": "Jean-Pierre Dupont"})
        cc = {c["associe"]: c["solde"] for c in rapprochement.comptes_courants(self.proprio)}
        self.assertEqual(cc, {"Jean-Pierre Dupont": D("1208.00")})

    def test_virement_d_une_autre_entite_n_est_pas_un_virement_interne(self):
        autre = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        cm = CompteBancaire.objects.create(proprietaire=autre, nom="CM ALFAB", banque="Banque fictive")
        self.ligne("VIR INST VERS SCI LILAS", "-1208.00", compte=cm)
        l = self.ligne("VIR INST SCI ALFAB", "1208.00")
        p = rapprochement.proposer(l, rapprochement.Contexte(CompteBancaire.objects.get(pk=self.compte.pk)))
        self.assertNotIn("Virement interne", p.associe)
        ctx = rapprochement.Contexte(CompteBancaire.objects.get(pk=self.compte.pk))
        self.assertNotIn(cm, ctx.comptes_tresorerie)  # mouvement interne : comptes de la même entité seulement


class MigrationAssociesTests(TransactionTestCase):
    """Les noms saisis sur un compte (« Martin Paul, Durand Anne ») deviennent des associés du titulaire, cochés sur le compte."""
    avant, apres = [("patrimoine", "0106_rubrique_reparation_entretien")], [("patrimoine", "0107_associes_proprietaire")]

    def test_reprise_des_noms(self):
        ex = MigrationExecutor(connection)
        ex.migrate(self.avant)
        apps = ex.loader.project_state(self.avant).apps
        P, C = apps.get_model("patrimoine", "Proprietaire"), apps.get_model("patrimoine", "CompteBancaire")
        p = P.objects.create(nom="SCI Test", type="sci_ir")
        C.objects.create(proprietaire=p, nom="C1", associes="Martin Paul, Durand  Anne")
        C.objects.create(proprietaire=p, nom="C2", associes="martin paul")
        ex = MigrationExecutor(connection)
        ex.loader.build_graph()
        ex.migrate(self.apres)
        apps = ex.loader.project_state(self.apres).apps
        A, C = apps.get_model("patrimoine", "Associe"), apps.get_model("patrimoine", "CompteBancaire")
        self.assertEqual(sorted(A.objects.values_list("nom", flat=True)), ["Durand Anne", "Martin Paul"])
        self.assertEqual(sorted(a.nom for a in C.objects.get(nom="C1").associes.all()), ["Durand Anne", "Martin Paul"])
        self.assertEqual([a.nom for a in C.objects.get(nom="C2").associes.all()], ["Martin Paul"])
