"""Factures non parvenues (408100) : charge de l'exercice, dette au bilan, extourne au 1er janvier suivant."""
from datetime import date
from decimal import Decimal

from django.urls import reverse

from . import compta, fnp, lmnp, plaquette as pq
from .models import ClotureSaisie, FactureNonParvenue, LigneBilanOuverture
from .test_plaquette import PlaquetteBase

D = Decimal
R = LigneBilanOuverture.Rubrique


class FnpTests(PlaquetteBase):
    def fnp(self, montant="600", rubrique="comptable", annee=2025, bien=True, **kw):
        return FactureNonParvenue.objects.create(dossier=self.code, annee=annee, date=date(annee, 12, 31), rubrique=rubrique,
                                                 fournisseur="Dougs", montant=D(montant), bien=self.bien if bien else None, **kw)

    def test_charge_de_l_annee_et_dette_au_bilan(self):
        self.fnp()
        calc = pq.calculer(self.dossier, 2025)
        self.assertEqual(calc["t"]["externes"], D(600))
        dettes = calc["bilan"]["postes"]["dettes"]
        self.assertIn({"libelle": "Fournisseurs – factures non parvenues (408)", "montant": D(600)}, dettes)
        self.assertEqual(calc["bilan"]["ecart"], 0)
        d = compta.detail_bien(self.bien, 2025, 12)
        self.assertEqual(d["comptable"][12]["sources"], {"N"})

    def test_extourne_l_annee_suivante_avec_la_vraie_facture(self):
        f = self.fnp()
        vraie = self.facture("comptable", "650", jour=date(2026, 2, 10))
        f.facture = vraie
        f.save()
        self.assertEqual(pq.calculer(self.dossier, 2025)["t"]["externes"], D(600))
        self.assertEqual(pq.calculer(self.dossier, 2026)["t"]["externes"], D(50))  # 650 − 600 extournés
        self.assertEqual(compta.detail_bien(self.bien, 2026, 12)["comptable"][1]["montant"], D(-600))
        self.assertEqual(pq.calculer(self.dossier, 2026)["bilan"]["postes"]["dettes"], [])

    def test_vraie_facture_datee_de_l_exercice_remplace_la_fnp(self):
        f = self.fnp()
        f.facture = self.facture("comptable", "620", jour=date(2025, 12, 30))
        f.save()
        self.assertTrue(f.neutralisee)
        self.assertEqual(pq.calculer(self.dossier, 2025)["t"]["externes"], D(620))
        self.assertEqual(pq.calculer(self.dossier, 2026)["t"]["externes"], D(0))

    def test_sans_bien_rattachee_au_premier_bien(self):
        self.fnp(bien=False)
        self.assertEqual(compta.detail_bien(self.bien, 2025, 12)["comptable"][12]["montant"], D(600))

    def test_pas_d_extourne_en_double_avec_la_ligne_408_reprise(self):
        self.fnp()
        LigneBilanOuverture.objects.create(dossier=self.code, annee=2026, rubrique=R.DETTES,
                                           libelle="408100 Fournisseurs – factures non parvenues", montant=D(600))
        self.assertNotIn("comptable", compta.detail_bien(self.bien, 2026, 12))
        self.assertEqual(pq.calculer(self.dossier, 2026)["t"]["externes"], D(-600))  # une seule extourne (celle du bilan repris)

    def test_lmnp_2031_compte_la_fnp(self):
        self.bien.comptabilite = "lmnp"
        self.bien.save()
        FactureNonParvenue.objects.create(dossier="2031", annee=2025, date=date(2025, 12, 31), rubrique="eau", fournisseur="Veolia",
                                          montant=D("80"), bien=self.bien)
        charges = lmnp._charges_du_recapitulatif(self.bien, 2025)
        self.assertIn(D(80), [c["montant"] for c in charges])

    def test_page_ajout_rattachement_suppression(self):
        url = reverse("factures_non_parvenues", args=[self.code]) + "?annee=2025"
        r = self.client.post(url, {"action": "ajouter", "rubrique": "comptable", "fournisseur": "Dougs", "montant": "1 234,50",
                                   "date": "2025-12-31", "bien": self.bien.pk, "libelle": "Bilan 2025"})
        self.assertEqual(r.status_code, 302)
        f = FactureNonParvenue.objects.get()
        self.assertEqual((f.montant, f.annee, f.rubrique), (D("1234.50"), 2025, "comptable"))
        self.client.post(url, {"action": "ajouter", "rubrique": "pret", "fournisseur": "X", "montant": "10"})
        self.assertEqual(FactureNonParvenue.objects.count(), 1)  # catégorie refusée
        vraie = self.facture("comptable", "1234.50", jour=date(2026, 1, 15))
        vraie.fournisseur = "DOUGS SAS"
        vraie.save()
        r = self.client.get(url)
        self.assertContains(r, "Factures non parvenues de 2025")
        self.assertEqual(r.context["liste"][0].candidates[0], vraie)
        self.client.post(url, {"action": "rattacher", "pk": f.pk, "facture": vraie.pk})
        self.assertEqual(FactureNonParvenue.objects.get().facture, vraie)
        ClotureSaisie.objects.create(dossier=self.code, annee=2025)
        self.client.post(url, {"action": "supprimer", "pk": f.pk})
        self.assertEqual(FactureNonParvenue.objects.count(), 1)  # exercice clôturé
        ClotureSaisie.objects.all().update(active=False)
        self.client.post(url, {"action": "supprimer", "pk": f.pk})
        self.assertEqual(FactureNonParvenue.objects.count(), 0)

    def test_onglet_et_etape_de_cloture(self):
        from . import cloture

        self.fnp()
        r = self.client.get(reverse("dossier_cloture", args=[self.code]) + "?annee=2025")
        self.assertContains(r, "Factures non parvenues")
        e = next(x for x in cloture.etapes(self.dossier, 2025) if x["code"] == "fnp")
        self.assertIn("1 saisie", e["texte"])
        self.assertFalse(e["bloquant"])

    def test_deja_comptees_montre_les_factures_a_payer(self):
        p = self.facture("eau", "90", jour=date(2025, 12, 15))
        p.date_paiement = date(2026, 1, 10)
        p.save()
        self.assertEqual([x["montant"] for x in fnp.deja_comptees(self.dossier, 2025)], [D(90)])

    def test_revenus_fonciers_sans_page(self):
        self.assertEqual(self.client.get(reverse("factures_non_parvenues", args=["2044"])).status_code, 404)
