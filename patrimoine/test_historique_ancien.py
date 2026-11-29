"""Lignes de l'ancien suivi d'avant le premier bail du logement (Saint Pierre 2 : décembre 2016 → juin 2021, premier
bail M. Lassus le 30/06/2021) : supprimées sans toucher aux loyers, paiements ni années déclarées."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase

from .controles import historique_non_repris
from .models import (Bail, Bien, DeclarationFaite, EncaissementHistorique, Locataire, Lot, Paiement, PieceComptable,
                     Proprietaire, Versement)
from .reprise_historique import convertir, supprimer_avant_premier_bail


class HistoriqueAvantPremierBailTests(TestCase):
    def setUp(self):
        self.proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(proprietaire=self.proprio, nom="Saint Pierre", adresse="1 rue", code_postal="69000",
                                        ville="Lyon")
        self.lot = Lot.objects.create(bien=self.bien, designation="Saint Pierre 2")
        self.lassus = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2021, 6, 30), date_fin=date(2024, 6, 30),
                                          actif=False, loyer_hc=D("569"), charges=D("0"), jour_echeance=1)
        self.lassus.locataires.add(Locataire.objects.create(nom="LASSUS"))
        self.sans_bail = Lot.objects.create(bien=self.bien, designation="Garage")  # aucun bail : on ne touche à rien
        mois = [date(2016, 12, 1)] + [date(a, m, 1) for a in range(2017, 2022) for m in range(1, 13) if date(a, m, 1) <= date(2021, 7, 1)]
        for m in mois:
            EncaissementHistorique.objects.create(lot=self.lot, mois=m, montant=D("569"))
        EncaissementHistorique.objects.create(lot=self.sans_bail, mois=date(2018, 1, 1), montant=D("60"))
        convertir(aujourdhui=date(2026, 1, 15))

    def test_supprime_les_lignes_d_avant_le_premier_bail(self):
        self.assertEqual(len(historique_non_repris()), 54 + 1)  # 12/2016 → 05/2021, plus le garage sans bail
        paiements = list(Paiement.objects.values_list("pk", "montant"))
        n, gardees = supprimer_avant_premier_bail()
        self.assertEqual((n, gardees), (54, []))
        self.assertEqual([l[1] for l in historique_non_repris()], ["Saint Pierre – Garage – janvier 2018 : aucun bail ne couvre ce mois"])
        self.assertEqual(list(Paiement.objects.values_list("pk", "montant")), paiements)  # juin et juillet 2021 intacts
        self.assertEqual(Versement.objects.filter(bail=self.lassus).count(), 2)

    def test_annees_declarees_ou_avec_factures_gardees(self):
        DeclarationFaite.objects.create(annee=2019, formulaire="2072", proprietaire=self.proprio, date_declaration=date(2020, 5, 1))
        PieceComptable.objects.create(bien=self.bien, date=date(2020, 3, 1), montant=D("100"), ligne="9")
        n, gardees = supprimer_avant_premier_bail()
        self.assertEqual(n, 54 - 24)
        self.assertEqual({h.mois.year for h, _ in gardees}, {2019, 2020})
        self.assertTrue(EncaissementHistorique.objects.filter(lot=self.lot, mois__year=2019).exists())

    def test_action_de_la_liste(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        ids = list(EncaissementHistorique.objects.filter(lot=self.lot, mois__year=2017).values_list("pk", flat=True))
        r = self.client.post("/admin/patrimoine/encaissementhistorique/", {"action": "supprimer_avant_premier_bail",
                                                                             "_selected_action": ids}, follow=True)
        self.assertContains(r, "12 ligne(s) d&#x27;avant le premier bail supprimée(s)")
        self.assertFalse(EncaissementHistorique.objects.filter(lot=self.lot, mois__year=2017).exists())
        self.assertTrue(EncaissementHistorique.objects.filter(lot=self.lot, mois__year=2018).exists())


class HistoriqueDejaPayeTests(TestCase):
    """Saint Pierre 2, janvier à juin 2026 : l'ancien suivi a aussi les mois déjà encaissés dans l'appli (« un paiement
    est déjà enregistré ce mois-là »). Doublon retiré, « Supposé réglé » remplacé, paiement plus petit à vérifier."""

    def setUp(self):
        from .models import Echeance

        proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Saint Pierre", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="Saint Pierre 2")
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2025, 4, 7), loyer_hc=D("700"),
                                        charges=D("0"), jour_echeance=1)
        self.bail.locataires.add(Locataire.objects.create(nom="VOLDOIRE"))
        self.loyers = {}
        for m in (1, 2, 3):
            self.loyers[m] = Echeance.objects.create(bail=self.bail, periode=date(2026, m, 1), nature=Echeance.Nature.LOYER,
                                                     loyer_hc=D("700"), charges=D("0"), date_exigibilite=date(2026, m, 1))
            EncaissementHistorique.objects.create(lot=self.lot, mois=date(2026, m, 1), montant=D("700"))
        # janvier : encaissé dans l'appli (700 €) ; février : « Supposé réglé » ; mars : seulement 300 € saisis
        Paiement.recu(self.loyers[1], date(2026, 1, 5), D("700"))
        Paiement.recu(self.loyers[2], date(2026, 2, 1), D("700"), notes=Bail.PAIEMENT_SUPPOSE)
        Paiement.recu(self.loyers[3], date(2026, 3, 4), D("300"))

    def test_reprise(self):
        lignes = [l[1] for l in historique_non_repris()]
        self.assertEqual(lignes[2], "Saint Pierre 2 – mars 2026 : 700,00 € dans l'historique, seulement "
                                    "300,00 € enregistrés dans l'appli ce mois-là : à vérifier")
        n, laissees = convertir(aujourdhui=date(2026, 11, 15))
        self.assertEqual(n, 2)
        self.assertEqual([h.mois for h, _ in laissees], [date(2026, 3, 1)])
        self.assertEqual(list(EncaissementHistorique.objects.values_list("mois", flat=True)), [date(2026, 3, 1)])
        # janvier : un seul paiement (pas de doublon) ; février : le supposé est remplacé par l'historique
        self.assertEqual(list(self.loyers[1].paiements.values_list("montant", flat=True)), [D("700")])
        fevrier = list(self.loyers[2].paiements.values_list("montant", "notes"))
        self.assertEqual(fevrier, [(D("700"), "Repris du suivi historique")])
        self.assertFalse(Versement.objects.filter(notes__startswith=Bail.PAIEMENT_SUPPOSE).exists())
        self.assertEqual(sum(Versement.objects.filter(annule=False).values_list("montant", flat=True)), D("1700"))

    def test_migration(self):
        import importlib

        from django.apps import apps

        importlib.import_module("patrimoine.migrations.0098_historique_deja_paye").reprendre(apps, None)
        self.assertEqual(list(EncaissementHistorique.objects.values_list("mois", flat=True)), [date(2026, 3, 1)])


class SolderImpayesTests(TestCase):
    """Relances : M. Lassus (parti le 30/06/2024, a toujours tout payé) affiché avec décembre 2022, 342 € dus. Le bouton
    « Solder » solde ses loyers restants par une remise, sans créer de paiement."""

    def test_bouton_solder(self):
        from .models import Echeance

        proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Saint Pierre", adresse="1 rue", code_postal="69000", ville="Lyon")
        lot = Lot.objects.create(bien=bien, designation="Saint Pierre 2")
        bail = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2021, 6, 30), date_fin=date(2024, 6, 30),
                                   actif=False, loyer_hc=D("569"), charges=D("0"), jour_echeance=1)
        bail.locataires.add(Locataire.objects.create(nom="LASSUS"))
        e = Echeance.objects.create(bail=bail, periode=date(2022, 12, 1), nature=Echeance.Nature.LOYER, loyer_hc=D("569"),
                                    charges=D("0"), date_exigibilite=date(2022, 12, 1))
        Paiement.recu(e, date(2023, 7, 1), D("227"))
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        page = self.client.get("/impayes/relancer/")
        self.assertContains(page, "LASSUS")
        self.assertContains(page, f"/impayes/{bail.pk}/solder/")
        r = self.client.post(f"/impayes/{bail.pk}/solder/", {"next": "/impayes/relancer/"})
        self.assertRedirects(r, "/impayes/relancer/", fetch_redirect_response=False)
        e.refresh_from_db()
        self.assertEqual((e.reste_du, e.remise, e.motif_remise), (0, D("342"), "Réglé hors de l'appli"))
        self.assertEqual(Paiement.objects.count(), 1)
        self.assertNotContains(self.client.get("/impayes/relancer/"), "LASSUS")
