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
        self.assertIn('<select name="associe" class="bq-associe" data-requis>', html)
        self.assertIn('<option value="Jean-Pierre Dupont">Jean-Pierre Dupont</option>', html)
        self.assertIn('value="__autre"', html)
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
