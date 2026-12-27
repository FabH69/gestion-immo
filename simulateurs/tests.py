from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils.html import escape

from .calculs import capacite, notaire, pret
from .forms import FraisNotaireForm, PretForm
from .registre import SIMULATEURS, disponibles


class FraisNotaireCalculTests(SimpleTestCase):
    def test_emoluments_bareme_par_tranches(self):
        # 6 500 × 3,870 % + 10 500 × 1,596 % + 43 000 × 1,064 % + 190 000 × 0,799 %
        self.assertEqual(notaire.emoluments_ht(D(250000)), D("2394.75"))
        self.assertEqual(notaire.emoluments_ht(D(5000)), D("193.50"))
        self.assertEqual(notaire.emoluments_ht(D(17000)), D("419.13"))

    def test_ancien_departement_a_5_pourcent(self):
        r = notaire.calculer(D(250000), notaire.ANCIEN, "69")
        self.assertEqual([l.montant for l in r.droits], [D(12500), D(3000), D(296)])
        self.assertEqual(r.total_droits, D(15796))
        self.assertEqual([l.montant for l in r.notaire], [D("2394.75"), D("478.95"), D("250.00"), D("1200.00")])
        self.assertEqual(r.total, D("20119.70"))
        self.assertEqual(r.pourcentage, D("8.05"))
        self.assertEqual(r.cout_total, D("270119.70"))

    def test_departement_reste_a_4_5_et_indre(self):
        self.assertEqual(notaire.taux_departemental("06"), D("4.50"))
        self.assertEqual(notaire.taux_departemental("36"), D("3.80"))
        self.assertEqual(notaire.taux_departemental("75"), D("5.00"))
        self.assertEqual(notaire.calculer(D(100000), notaire.ANCIEN, "36").droits[0].montant, D(3800))

    def test_primo_accedant_reste_a_4_5(self):
        r = notaire.calculer(D(250000), notaire.ANCIEN, "69", primo_accedant=True)
        self.assertEqual(r.droits[0].montant, D(11250))
        self.assertEqual(r.droits[2].montant, D(267))  # 2,37 % de 11 250 = 266,625
        self.assertIn("primo", r.droits[0].detail)
        # Indre : déjà sous 4,5 %, le primo-accédant garde 3,80 %
        self.assertEqual(notaire.taux_departemental("36", primo_accedant=True), D("3.80"))

    def test_mobilier_retire_de_la_base(self):
        r = notaire.calculer(D(200000), notaire.ANCIEN, "69", mobilier=D(10000))
        self.assertEqual(r.base, D(190000))
        self.assertEqual(r.droits[0].montant, D(9500))
        self.assertEqual(r.prix, D(200000))

    def test_neuf_taxe_reduite_sur_le_prix_hors_tva(self):
        r = notaire.calculer(D(300000), notaire.NEUF, "69")
        self.assertEqual([l.montant for l in r.droits], [D(1750), D(41)])
        self.assertEqual(r.notaire[0].montant, D("2394.75"))  # émoluments sur 250 000 € HT
        self.assertLess(r.pourcentage, D(3))

    def test_csi_minimum(self):
        r = notaire.calculer(D(10000), notaire.ANCIEN, "69", formalites=0)
        self.assertEqual(r.notaire[2].montant, D(15))

    def test_tous_les_departements_ont_un_nom(self):
        self.assertEqual(len(notaire.DEPARTEMENTS), 101)
        self.assertTrue(set(notaire.TAUX_DEPARTEMENTAUX) <= set(notaire.NOMS_DEPARTEMENTS))


class PretCalculTests(SimpleTestCase):
    def test_mensualite(self):
        self.assertEqual(pret.mensualite(D(200000), D("3.4"), 240), D("1149.67"))
        self.assertEqual(pret.mensualite(D(12000), D(0), 12), D("1000.00"))

    def test_tableau_rembourse_tout_le_capital(self):
        s = pret.simuler(D(200000), D("3.4"), 240)
        self.assertEqual(len(s.echeances), 240)
        self.assertEqual(sum(e.capital for e in s.echeances), D(200000))
        self.assertEqual(s.echeances[-1].restant, D(0))
        self.assertEqual(s.echeances[0].interets, D("566.67"))
        self.assertEqual(s.cout_interets, sum(e.mensualite for e in s.echeances) - D(200000))
        self.assertEqual(len(s.par_annee()), 20)
        self.assertEqual(s.par_annee()[-1]["restant"], D(0))

    def test_assurance_sur_capital_initial_fixe(self):
        s = pret.simuler(D(200000), D("3.4"), 240, D("0.30"))
        self.assertEqual(s.assurance_mensuelle, D("50.00"))
        self.assertEqual(s.cout_assurance, D(12000))
        self.assertEqual(s.mensualite_totale, D("1199.67"))

    def test_assurance_sur_capital_restant_degressive(self):
        s = pret.simuler(D(200000), D("3.4"), 240, D("0.30"), pret.ASSURANCE_RESTANT)
        self.assertEqual(s.echeances[0].assurance, D("50.00"))
        self.assertLess(s.echeances[-1].assurance, D(1))
        self.assertLess(s.cout_assurance, D(12000))

    def test_taeg(self):
        # Sans frais ni assurance : le taux actuariel du taux nominal (3,4 % → 3,45 %)
        self.assertEqual(pret.simuler(D(200000), D("3.4"), 240).taeg, D("3.45"))
        avec = pret.simuler(D(200000), D("3.4"), 240, D("0.30"), frais=D(3000))
        self.assertGreater(avec.taeg, D("3.8"))
        self.assertLess(avec.taeg, D("4.2"))
        self.assertEqual(avec.cout_total, avec.cout_interets + D(12000) + D(3000))

    def test_taux_zero(self):
        s = pret.simuler(D(12000), D(0), 12)
        self.assertEqual(s.cout_interets, D(0))
        self.assertEqual(s.taeg, D(0))

    def test_taux_endettement(self):
        s = pret.simuler(D(200000), D("3.4"), 240, D("0.30"))
        self.assertEqual(s.taux_endettement(D(4000)), D("29.99"))
        self.assertEqual(s.taux_endettement(D(4000), D(300)), D("37.49"))
        self.assertIsNone(s.taux_endettement(None))


class FormulairesTests(SimpleTestCase):
    def test_montants_a_la_francaise(self):
        f = FraisNotaireForm({"prix": "250 000 €", "type_bien": "ancien", "departement": "69", "mobilier": "1 500,50"})
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.cleaned_data["prix"], D(250000))
        self.assertEqual(f.cleaned_data["mobilier"], D("1500.50"))
        self.assertEqual(f.cleaned_data["formalites"], notaire.FORMALITES_PAR_DEFAUT)

    def test_erreurs(self):
        f = FraisNotaireForm({"prix": "abc", "type_bien": "ancien", "departement": "99"})
        self.assertFalse(f.is_valid())
        self.assertIn("prix", f.errors)
        self.assertIn("departement", f.errors)
        f = PretForm({"capital": "100000", "taux": "3,5", "duree_annees": "50", "mode_assurance": "initial", "frais": "200000"})
        self.assertFalse(f.is_valid())
        self.assertIn("duree_annees", f.errors)
        self.assertIn("frais", f.errors)


@override_settings(SIMULATEUR_INVEST_RESERVE_ADMIN=False)  # le module tel qu'il sera une fois rouvert
class PagesPubliquesTests(TestCase):
    """Les simulateurs s'ouvrent sans compte : ils servent de vitrine."""

    def test_accueil_liste_les_simulateurs(self):
        rep = self.client.get(reverse("simulateurs:accueil"))
        self.assertEqual(rep.status_code, 200)
        for s in SIMULATEURS:
            self.assertContains(rep, escape(s.titre))
        for s in SIMULATEURS:
            if not s.disponible:
                self.assertContains(rep, "Bientôt")
        self.assertContains(rep, "Se connecter")
        self.assertContains(rep, "<b>Kozi</b>lou")

    def test_chaque_simulateur_disponible_a_sa_page(self):
        for s in disponibles():
            rep = self.client.get(reverse(s.nom_url))
            self.assertEqual(rep.status_code, 200, s.slug)
            self.assertContains(rep, escape(s.titre))

    def test_frais_de_notaire(self):
        rep = self.client.get(reverse("simulateurs:frais-de-notaire"),
                              {"prix": "250000", "type_bien": "ancien", "departement": "69", "formalites": "1200"})
        self.assertEqual(rep.status_code, 200)
        self.assertEqual(rep.context["r"].total, D("20119.70"))
        self.assertContains(rep, "Rhône")
        self.assertContains(rep, "?capital=270120")  # lien vers le simulateur de prêt

    def test_frais_de_notaire_erreur(self):
        rep = self.client.get(reverse("simulateurs:frais-de-notaire"), {"prix": "", "type_bien": "ancien", "departement": "69"})
        self.assertIsNone(rep.context["r"])
        self.assertContains(rep, "class=\"erreur\"")

    def test_pret(self):
        rep = self.client.get(reverse("simulateurs:pret-immobilier"),
                              {"capital": "200 000", "taux": "3,4", "duree_annees": "20", "taux_assurance": "0,3",
                               "mode_assurance": "initial", "revenus": "4000"})
        self.assertEqual(rep.status_code, 200)
        self.assertEqual(rep.context["r"].mensualite_totale, D("1199.67"))
        self.assertEqual(rep.context["endettement"], D("29.99"))
        self.assertContains(rep, "Tableau d'amortissement")

    def test_pret_pre_rempli_depuis_le_notaire(self):
        rep = self.client.get(reverse("simulateurs:pret-immobilier"), {"capital": "270120"})
        self.assertIsNone(rep.context["r"])
        self.assertContains(rep, 'value="270120"')

    def test_utilisateur_connecte_retrouve_son_espace_et_le_menu(self):
        user = User.objects.create_superuser("fabien", "f@example.com", "x")
        self.client.force_login(user)
        rep = self.client.get(reverse("simulateurs:accueil"))
        self.assertContains(rep, "Mon espace")
        self.assertNotContains(rep, "Découvrir l'application")
        rep = self.client.get(reverse("admin:index"))
        self.assertContains(rep, reverse("simulateurs:frais-de-notaire"))

    def test_mon_espace_avant_les_simulateurs(self):
        self.client.force_login(User.objects.create_superuser("fabien", "f@example.com", "x"))
        page = self.client.get(reverse("simulateurs:accueil")).content.decode()
        haut, nav = page.split("<nav>")[0], page.split("<nav>")[1].split("</nav>")[0]
        self.assertIn("Mon espace", haut.split("<header>")[1])  # en tête du bandeau, avant les simulateurs
        self.assertLess(nav.index("Investissement locatif"), nav.index("Mes simulations"))


class CapaciteEmpruntTests(SimpleTestCase):
    def test_regle_des_35_pourcent(self):
        r = capacite.calculer(D(4000), D("3.3"), 25, D("0.3"))
        self.assertEqual(r.mensualite_max, D("1400.00"))
        self.assertEqual(r.capital, D(271800))  # arrondi à la centaine inférieure
        self.assertEqual(r.mensualite, D("1399.67"))
        self.assertLessEqual(r.mensualite, r.mensualite_max)
        self.assertEqual(r.endettement, D("34.99"))
        self.assertEqual(r.reste_a_vivre, D("2600.33"))

    def test_prix_accessible_frais_de_notaire_deduits(self):
        r = capacite.calculer(D(4000), D("3.3"), 25, D("0.3"))
        self.assertEqual(r.prix, D(251564))
        self.assertEqual(r.frais_notaire, notaire.calculer(r.prix, notaire.ANCIEN, "69").total)
        self.assertLessEqual(r.prix + r.frais_notaire, r.budget)
        self.assertGreater(r.prix + 1 + notaire.calculer(r.prix + 1, notaire.ANCIEN, "69").total, r.budget)

    def test_loyers_a_70_pourcent_credits_et_apport(self):
        r = capacite.calculer(D(4000), D("3.3"), 25, D("0.3"), autres_credits=D(300), loyer_futur=D(800), apport=D(30000))
        self.assertEqual(r.loyers_retenus, D("560.00"))
        self.assertEqual(r.mensualite_max, D("1296.00"))  # 4 560 × 35 % − 300
        self.assertEqual(r.capital, D(251600))
        self.assertEqual(r.budget, D(281600))

    def test_deja_trop_endette(self):
        r = capacite.calculer(D(2000), D("3.3"), 25, autres_credits=D(800))
        self.assertEqual(r.capital, 0)
        self.assertEqual(r.prix, 0)
        self.assertEqual(r.endettement_actuel, D("40.00"))

    def test_taux_zero_et_duree_hors_norme(self):
        r = capacite.calculer(D(3000), D(0), 30)
        self.assertEqual(r.capital, D(378000))  # 1 050 € × 360 mois
        self.assertTrue(r.duree_hors_norme)


class PagesCapacitePlusValueTests(TestCase):
    def test_capacite_page(self):
        rep = self.client.get(reverse("simulateurs:capacite-emprunt"),
                              {"revenus": "4 000", "taux": "3,3", "duree_annees": "25", "taux_assurance": "0,30",
                               "type_bien": "ancien", "departement": "69"})
        self.assertEqual(rep.status_code, 200)
        self.assertEqual(rep.context["r"].capital, D(271800))
        self.assertContains(rep, "?capital=271800")  # lien vers le tableau d'amortissement
        self.assertContains(rep, "?prix=251564")  # lien vers le détail des frais de notaire

    def test_capacite_trop_endette_et_erreur(self):
        rep = self.client.get(reverse("simulateurs:capacite-emprunt"),
                              {"revenus": "2000", "autres_credits": "800", "taux": "3,3", "duree_annees": "25",
                               "type_bien": "ancien", "departement": "69"})
        self.assertContains(rep, "Pas de capacité d'emprunt")
        rep = self.client.get(reverse("simulateurs:capacite-emprunt"), {"revenus": "", "taux": "3"})
        self.assertIsNone(rep.context["r"])
        self.assertContains(rep, 'class="erreur"')

    def test_plus_value(self):
        rep = self.client.get(reverse("simulateurs:plus-value"),
                              {"date_acquisition": "2015-03-01", "prix_acquisition": "180 000",
                               "date_cession": "2026-06-01", "prix_cession": "250 000"})
        self.assertEqual(rep.status_code, 200)
        r = rep.context["r"]
        self.assertEqual(r["annees"], 11)
        self.assertEqual(r["pv_brute_part"], D(29500))  # 250 000 − 180 000 − 7,5 % − 15 %
        self.assertEqual(r["impot_ir"], D(3587))
        self.assertEqual(r["impot_ps"], D(4572))
        self.assertEqual(r["total"], D(8159))
        self.assertContains(rep, "8\xa0159 €")

    def test_plus_value_lmnp_part_et_moins_value(self):
        base = {"date_acquisition": "2020-01-15", "prix_acquisition": "200000", "date_cession": "2026-06-01"}
        r = self.client.get(reverse("simulateurs:plus-value"),
                            {**base, "prix_cession": "230000", "amortissements": "20000", "quote_part": "50"}).context["r"]
        self.assertEqual(r["amortissements"], D(20000))
        self.assertEqual(r["quote_part"], D(50))
        rep = self.client.get(reverse("simulateurs:plus-value"), {**base, "prix_cession": "190000"})
        self.assertTrue(rep.context["r"]["moins_value"])
        self.assertContains(rep, "Aucun impôt")

    def test_plus_value_dates_inversees(self):
        rep = self.client.get(reverse("simulateurs:plus-value"),
                              {"date_acquisition": "2026-01-01", "prix_acquisition": "1000",
                               "date_cession": "2020-01-01", "prix_cession": "2000"})
        self.assertIsNone(rep.context["r"])
        self.assertContains(rep, "doit suivre")

    def test_simulateur_en_test_cache_au_public(self):
        for url in (reverse("simulateurs:accueil"), reverse("simulateurs:capacite-emprunt"), reverse("simulateurs:plus-value")):
            rep = self.client.get(url)
            self.assertNotContains(rep, reverse("simulateurs:rentabilite"))
        self.assertNotContains(self.client.get("/sitemap.xml"), reverse("simulateurs:rentabilite"))

    def test_sitemap_liste_les_simulateurs(self):
        r = self.client.get("/sitemap.xml")
        self.assertContains(r, reverse("simulateurs:capacite-emprunt") + "</loc>")
        self.assertContains(r, reverse("simulateurs:plus-value") + "</loc>")


# =====================================================================================================================
# Module investisseur
# =====================================================================================================================
from datetime import date  # noqa: E402
from unittest import mock  # noqa: E402

from . import dvf  # noqa: E402
from .calculs import investissement as inv  # noqa: E402
from .forms import departement_de, lire_parametres, nombre  # noqa: E402
from .models import SimulationInvestissement  # noqa: E402


def sans_travaux(p):
    for l in p.lots:
        l.travaux = 0
    return p


class InvestissementCalculTests(SimpleTestCase):
    def test_exemple_retrouve_les_chiffres_de_l_excel(self):
        # Excel « Simulateur invest-Oullins » : emprunt 284 741 €, mensualité 1 755,63 €, intérêts an 1 11 781,72 €,
        # cash-flow mensuel avant impôt 46,75 €, rentabilité brute ≈ 8,1 %
        r = inv.simuler(inv.exemple())
        self.assertAlmostEqual(r.emprunt, 284741, delta=1)
        self.assertAlmostEqual(r.mensualite, 1755.63, delta=0.01)
        self.assertAlmostEqual(r.interets_an1, 11781.72, delta=0.01)
        self.assertAlmostEqual(r.cash_flow_avant_impot, 46.75, delta=0.01)
        self.assertAlmostEqual(r.loyers_an, 26280)
        self.assertAlmostEqual(r.renta_brute, 0.0811, delta=0.0005)

    def test_micro_foncier_refuse_au_dela_de_15000(self):
        r = inv.simuler(inv.exemple())
        nu_micro = next(g for g in r.regimes if g.id == "nu-micro")
        self.assertFalse(nu_micro.eligible)
        self.assertNotEqual(r.meilleur.id, "nu-micro")

    def test_lmnp_reel_les_amortissements_effacent_le_benefice(self):
        r = inv.simuler(sans_travaux(inv.exemple()))
        lmnp = next(g for g in r.regimes if g.id == "lmnp-reel")
        self.assertEqual(lmnp.base, 0)
        self.assertEqual(lmnp.impot, 0)
        self.assertGreater(lmnp.report, 0)
        nu = next(g for g in r.regimes if g.id == "nu-reel")
        self.assertGreater(lmnp.cash_flow_moyen, nu.cash_flow_moyen)

    def test_nu_reel_impot_marginal_a_30_pourcent(self):
        r = inv.simuler(sans_travaux(inv.exemple()))
        nu = next(g for g in r.regimes if g.id == "nu-reel")
        # base ≈ 9 847 € à la TMI de 30 % + 17,2 % de prélèvements sociaux
        self.assertAlmostEqual(nu.impot, nu.base * 0.472, delta=5)

    def test_travaux_deduits_en_location_nue(self):
        # Oullins : 83 000 € de travaux déduits l'année 1 → déficit foncier imputé (10 700 €) et le reste reporté
        r = inv.simuler(inv.exemple())
        nu = next(g for g in r.regimes if g.id == "nu-reel")
        self.assertEqual(nu.base, -10700)
        self.assertLess(nu.impot, 0)  # économie d'impôt
        self.assertGreater(nu.report, 60000)
        self.assertIn("Travaux déduits", nu.detail)

    def test_deficit_foncier_plafonne_a_10700(self):
        base, report = inv._foncier_reel(L=5000, C=30000, I=4000)
        self.assertEqual(base, -10700)
        self.assertAlmostEqual(report, 29000 - 10700)

    def test_impot_revenu_quotient_familial(self):
        self.assertEqual(inv.parts_fiscales("couple", 2), (2, 3))
        self.assertEqual(inv.parts_fiscales("seul", 3), (1, 3))
        self.assertEqual(inv.impot_revenu(10000, "seul", 0), 0)
        # 30 000 € seul : (29 579 – 11 600) × 11 % + (30 000 – 29 579) × 30 %
        self.assertAlmostEqual(inv.impot_revenu(30000, "seul", 0), 17979 * 0.11 + 421 * 0.30, places=2)
        # plafonnement : l'avantage des enfants ne dépasse pas 1 807 € par demi-part
        sans, avec = inv.impot_revenu(300000, "couple", 0), inv.impot_revenu(300000, "couple", 2)
        self.assertAlmostEqual(sans - avec, 1807 * 2, places=2)

    def test_prix_cible_cash_flow_nul(self):
        p = inv.exemple()
        prix = inv.prix_cible(p, 0, "avant")
        self.assertEqual(prix % 100, 0)
        self.assertGreaterEqual(inv.simuler(p, prix).cash_flow_avant_impot, 0)
        self.assertLess(inv.simuler(p, prix + 200).cash_flow_avant_impot, 0)
        self.assertIsNone(inv.prix_cible(p, 5000, "avant"))  # hors d'atteinte

    def test_courbe_decroissante(self):
        c = inv.courbe(inv.exemple())
        self.assertEqual(len(c["prix"]), 31)
        self.assertTrue(all(a > b for a, b in zip(c["series"]["avant"], c["series"]["avant"][1:])))
        self.assertTrue(all(v is None for v in c["series"]["nu-micro"]))

    def test_lots_mixtes_ajoutent_votre_repartition(self):
        p = inv.exemple()
        p.lots[2].meuble = False
        r = inv.simuler(p)
        self.assertEqual(r.regimes[0].id, "mixte")
        self.assertTrue(r.lots_mixtes)

    def test_sci_is_et_associes(self):
        p = sans_travaux(inv.exemple())
        p.associes = [inv.Associe(50, 72000, "couple", 2), inv.Associe(50, 15000, "seul", 0)]
        r = inv.simuler(p)
        sci_ir = next(g for g in r.regimes if g.id == "sci-ir")
        nu = next(g for g in r.regimes if g.id == "nu-reel")
        self.assertLess(sci_ir.impot, nu.impot)  # le second associé est imposé à 11 %
        sci_is = next(g for g in r.regimes if g.id == "sci-is")
        self.assertEqual(sci_is.impot, 0)  # amortissements : pas de bénéfice

    def regime(self, r, id_):
        return next(g for g in r.regimes if g.id == id_)

    def test_frais_emprunt_deduits_avec_les_interets(self):
        # frais bancaires 0,6 % + garantie 0,9 % de 190 000 € = 2 850 €, déduits l'année 1 au réel, pas au micro
        r = inv.simuler(inv.exemple())
        self.assertAlmostEqual(r.frais_emprunt, 2850)
        nu = self.regime(r, "nu-reel")
        self.assertAlmostEqual(nu.interets_deduits, r.interets_an1 + 2850)
        self.assertIn("Intérêts et frais d'emprunt", nu.detail)
        self.assertNotIn("Frais d'achat", " ".join(k for k in r.amortissements if "2 850" in k))
        self.assertEqual(self.regime(r, "lmnp-micro").interets_deduits, 0)

    def test_interets_baissent_chaque_annee_dans_la_projection(self):
        r = inv.simuler(inv.exemple())
        interets = [a.interets for a in r.projection[:20]]
        self.assertAlmostEqual(interets[0], r.interets_an1)
        self.assertTrue(all(x > y for x, y in zip(interets, interets[1:])))
        self.assertEqual(len(self.regime(r, "lmnp-reel").annees), len(r.projection))

    def test_deficit_foncier_reporte_sur_les_annees_suivantes(self):
        # 83 000 € de travaux l'année 1 : 10 700 € imputés, le reste efface les loyers des années suivantes
        nu = self.regime(inv.simuler(inv.exemple()), "nu-reel")
        a1, a2 = nu.annees[0], nu.annees[1]
        self.assertEqual(a1.base, -10700)
        self.assertEqual(a2.base, 0)
        self.assertLess(a2.report, a1.report)
        self.assertTrue(any(a.base > 0 for a in nu.annees))  # stock épuisé, l'impôt revient
        self.assertNotEqual(round(nu.cash_flow_moyen), round(nu.cash_flow))

    def test_deficit_majore_renovation_energetique(self):
        p = inv.exemple()
        p.deficit_energie = True
        self.assertEqual(self.regime(inv.simuler(p), "nu-reel").base, -21400)
        self.assertEqual(self.regime(inv.simuler(p), "nu-reel").annees[1].base, 0)

    def test_sci_ir_plafond_par_associe(self):
        p = inv.exemple()
        p.associes = [inv.Associe(50, 72000, "couple", 2), inv.Associe(50, 60000, "couple", 0)]
        self.assertAlmostEqual(self.regime(inv.simuler(p), "sci-ir").base, -21400)

    def test_amortissements_courts_s_arretent(self):
        # agencements et meubles sur 5 ans : l'année 6 amortit moins
        r = inv.simuler(inv.exemple())
        self.assertLess(r.projection[5].amortissements, r.projection[0].amortissements)

    def test_charges_recuperables_payees_et_remboursees(self):
        p = inv.exemple()
        p.gestion_pct = 0  # l'agence prend sa part sur les charges aussi
        sans = inv.simuler(p).cash_flow_avant_impot
        for l in p.lots:
            l.charges = 50
        r = inv.simuler(p)
        self.assertAlmostEqual(r.cash_flow_avant_impot, sans, places=2)  # sans vacance : neutre
        self.assertAlmostEqual(r.renta_brute, inv.simuler(inv.exemple()).renta_brute)  # hors charges
        p.vacance = 10
        avec_vacance = inv.simuler(p)
        p2 = inv.exemple()
        p2.vacance, p2.gestion_pct = 10, 0
        self.assertAlmostEqual(avec_vacance.cash_flow_avant_impot, inv.simuler(p2).cash_flow_avant_impot - 150 * 12 * 0.1 / 12, places=2)

    def test_lot_vide_ne_rembourse_pas_de_charges(self):
        p = inv.exemple()
        p.scenario = "actuel"
        p.lots[0].charges = 40
        r = inv.simuler(p)
        self.assertEqual(r.loyers_mois, 0)
        self.assertEqual(r.loyers_an, 0)

    def test_micro_bic_83600(self):
        self.assertEqual(inv.MICRO_BIC, 83600)
        p = inv.exemple()
        for l in p.lots:
            l.loyer_cible = 2250  # 81 000 € par an
        self.assertTrue(self.regime(inv.simuler(p), "lmnp-micro").eligible)

    def test_prelevements_sociaux_2026(self):
        p = inv.Parametres()
        self.assertEqual((p.taux_ps, p.taux_ps_bic, p.taux_pfu), (17.2, 18.6, 31.4))
        ancien = inv.Parametres.depuis_dict({"taux_pfu": 30, "lots": []})
        self.assertEqual(ancien.taux_pfu, 31.4)
        self.assertEqual(ancien.taux_ps_bic, 18.6)
        # micro-BIC : 18,6 % de prélèvements sociaux
        p = inv.exemple()
        p.revenu_imposable = 0
        p.situation, p.enfants = "couple", 5
        g = self.regime(inv.simuler(p), "lmnp-micro")
        self.assertAlmostEqual(g.impot, g.base * 0.186, delta=1)

    def test_formulaire_case_renovation_energetique(self):
        self.assertTrue(lire_parametres({"nb_lots": "1", "deficit_energie": "1"}).deficit_energie)
        self.assertFalse(lire_parametres({"nb_lots": "1"}).deficit_energie)

    def test_prix_propose_vide_prend_le_prix_affiche(self):
        p = inv.exemple()
        p.prix_affiche, p.prix = 199000, 0
        r = inv.simuler(p)
        self.assertEqual(r.prix, 199000)
        self.assertGreater(r.frais_notaire, 0)
        self.assertGreater(r.emprunt, 0)
        self.assertEqual(r.negociation, 0)
        self.assertTrue(any("prix affiché" in a for a in r.alertes))
        self.assertGreater(inv.simuler(p, 150000).p.prix, 0)

    def test_sans_aucun_prix_message_clair(self):
        p = inv.exemple()
        p.prix_affiche = p.prix = 0
        r = inv.simuler(p)
        self.assertEqual(r.cout_total, p.frais_ingenierie + sum(l.montant_travaux + l.meubles for l in p.lots))
        self.assertTrue(any("Saisissez le prix" in a for a in r.alertes))

    def test_loyer_douteux_signale(self):
        p = inv.exemple()
        p.lots[0].loyer_cible = 40
        alertes = inv.simuler(p).alertes
        self.assertTrue(any("Lot 001" in a and "40" in a for a in alertes))
        self.assertFalse(inv.simuler(inv.exemple()).alertes)
        p = inv.exemple()
        for l in p.lots:
            l.loyer_cible = 0
        self.assertTrue(any("Aucun loyer" in a for a in inv.simuler(p).alertes))

    def test_loyer_cible_vide_reprend_le_loyer_actuel(self):
        p = inv.exemple()
        p.lots[0].loue, p.lots[0].loyer_actuel, p.lots[0].loyer_cible = True, 650, 0
        p.lots[1].loue, p.lots[1].loyer_actuel, p.lots[1].loyer_cible = False, 650, 0  # vacant : pas de loyer
        r = inv.simuler(p)
        self.assertEqual(r.lignes_lots[0].loyer, 650)
        self.assertEqual(r.lignes_lots[1].loyer, 0)
        self.assertEqual(r.lignes_lots[2].loyer, 730)

    def test_frais_agence_selon_qui_les_paie(self):
        base = inv.exemple()
        base.frais_agence = 10000
        en_plus = inv.simuler(base)
        self.assertAlmostEqual(en_plus.frais_notaire, inv.frais_notaire(190000, "69"))
        self.assertAlmostEqual(en_plus.cout_total - en_plus.frais_notaire, inv.simuler(inv.exemple()).cout_total
                               - inv.simuler(inv.exemple()).frais_notaire + 10000)
        # à votre charge, compris dans le prix : hors base du notaire, pas comptés deux fois
        base.agence_charge = "acquereur_inclus"
        inclus = inv.simuler(base)
        self.assertAlmostEqual(inclus.frais_notaire, inv.frais_notaire(180000, "69"))
        self.assertEqual(inclus.base_notaire, 180000)
        self.assertAlmostEqual(inclus.cout_total, en_plus.cout_total - 10000 - (en_plus.frais_notaire - inclus.frais_notaire))
        self.assertIn("Frais d'achat", " ".join(inclus.amortissements))
        # à la charge du vendeur : restent dans la base
        base.agence_charge = "vendeur"
        vendeur = inv.simuler(base)
        self.assertAlmostEqual(vendeur.frais_notaire, inv.frais_notaire(190000, "69"))
        self.assertAlmostEqual(vendeur.cout_total, en_plus.cout_total - 10000)

    def test_mobilier_compris_dans_le_prix_hors_base(self):
        p = inv.exemple()
        p.mobilier_prix = 8000
        r = inv.simuler(p)
        self.assertEqual(r.base_notaire, 182000)
        self.assertLess(r.frais_notaire, inv.simuler(inv.exemple()).frais_notaire)
        self.assertGreater(r.amortissements_total, inv.simuler(inv.exemple()).amortissements_total)  # 5 ans au lieu de 50
        self.assertEqual(r.meubles, inv.simuler(inv.exemple()).meubles)  # pas ajouté au coût

    def test_formulaire_charge_agence(self):
        p = lire_parametres({"nb_lots": "1", "agence_charge": "vendeur", "mobilier_prix": "5 000"})
        self.assertEqual((p.agence_charge, p.mobilier_prix), ("vendeur", 5000))
        self.assertEqual(lire_parametres({"nb_lots": "1", "agence_charge": "x"}).agence_charge, "acquereur")

    def test_apport_selon_les_cases(self):
        p = inv.exemple()
        r = inv.simuler(p)
        self.assertEqual(set(r.detail_apport), {"Frais de notaire", "Frais bancaires et garantie", "Meubles"})
        self.assertAlmostEqual(r.apport, sum(r.detail_apport.values()))
        p.apport_travaux, p.apport_notaire, p.apport_complement = True, False, 5000
        r2 = inv.simuler(p)
        self.assertAlmostEqual(r2.apport, r.apport - r.frais_notaire + r.travaux + 5000)
        self.assertAlmostEqual(r2.emprunt, r2.cout_total - r2.apport)
        self.assertEqual(r2.detail_apport["Travaux"], r.travaux)

    def test_formulaire_cases_apport(self):
        p = lire_parametres({"nb_lots": "1", "apport_notaire": "1", "apport_travaux": "1"})
        self.assertEqual((p.apport_notaire, p.apport_frais_bancaires, p.apport_meubles, p.apport_travaux),
                         (True, False, False, True))
        self.assertTrue(inv.Parametres.depuis_dict({"lots": []}).apport_notaire)  # simulations déjà enregistrées

    def test_detail_par_lot_au_prorata_de_la_surface(self):
        r = inv.simuler(inv.exemple())
        self.assertAlmostEqual(sum(l.part_prix for l in r.lignes_lots), 190000)
        self.assertAlmostEqual(r.lignes_lots[0].part_prix, 190000 * 24 / 68)

    def test_scenario_loyers_actuels(self):
        p = inv.exemple()
        p.scenario = "actuel"
        self.assertEqual(inv.simuler(p).loyers_mois, 0)  # lots vacants
        p.lots[0].loue, p.lots[0].loyer_actuel = True, 500
        self.assertEqual(inv.simuler(p).loyers_mois, 500)

    def test_chiffrage_quatre_modes_et_imprevus(self):
        detail = {"imprevus": 10, "lignes": [
            {"poste": "Électricité", "mode": "m2", "prix": 90},                       # 90 × 24 m² = 2 160
            {"poste": "Fenêtres", "mode": "unite", "prix": 900, "quantite": 2},       # 1 800
            {"poste": "Cuisine", "mode": "forfait", "prix": 5000},                    # 5 000
            {"poste": "Salle de bain", "mode": "devis", "devis": 7400, "prix": 6000},  # 7 400 sur devis
            {"poste": "Véranda", "mode": "forfait", "prix": 1000, "agrandissement": True},
        ]}
        t = inv.total_chiffrage(detail, 24)
        self.assertEqual(t.estime, 2160 + 1800 + 5000 + 1000)
        self.assertEqual(t.devis, 7400)
        self.assertAlmostEqual(t.imprevus, 996)  # 10 % des postes estimés seulement
        self.assertAlmostEqual(t.total, 9960 + 7400 + 996)
        self.assertEqual(t.agrandissement, 1000)
        self.assertEqual(t.par_poste["Salle de bain"], (0, 7400))

    def test_chiffrage_remplace_le_montant_du_lot_et_parties_communes(self):
        p = inv.exemple()
        p.lots[0].travaux_detail = {"imprevus": 0, "lignes": [{"poste": "Peinture", "mode": "m2", "prix": 30}]}
        p.travaux_communs = {"imprevus": 0, "lignes": [{"poste": "Toiture", "mode": "m2", "prix": 150, "quantite": 80},
                                                       {"poste": "Extension", "mode": "devis", "devis": 6800,
                                                        "agrandissement": True}]}
        r = inv.simuler(p)
        communs = 12000 + 6800
        self.assertEqual(r.travaux_communs, communs)
        self.assertEqual(r.travaux, 30 * 24 + 27000 + 29000 + communs)
        self.assertEqual(r.travaux_deductibles, r.travaux - 6800)
        # parties communes réparties au prorata de la surface
        self.assertAlmostEqual(r.lignes_lots[0].travaux, 720 + communs * 24 / 68)
        self.assertAlmostEqual(sum(l.travaux for l in r.lignes_lots), r.travaux)
        self.assertEqual(r.recap_travaux["Toiture"], (12000, 0))
        self.assertEqual(r.recap_travaux["Saisi sans détail"], (56000, 0))
        self.assertAlmostEqual(r.travaux_sur_devis, 6800)

    def test_chiffrage_par_defaut_selon_le_niveau(self):
        leger, lourd = inv.chiffrage_par_defaut(niveau=0), inv.chiffrage_par_defaut(niveau=2)
        self.assertLess(inv.total_chiffrage(leger, 30).total, inv.total_chiffrage(lourd, 30).total)
        self.assertEqual(inv.chiffrage_par_defaut(communs=True)["lignes"][0]["poste"], "Toiture")

    def test_aller_retour_json(self):
        p = inv.exemple()
        self.assertEqual(inv.Parametres.depuis_dict(p.en_dict()), p)


class InvestissementSaisieTests(SimpleTestCase):
    def test_nombres_a_la_francaise(self):
        self.assertEqual(nombre("190 000"), 190000)
        self.assertEqual(nombre("4,2 %"), 4.2)
        self.assertEqual(nombre("1 200 €"), 1200)
        self.assertEqual(nombre("abc", 7), 7)

    def test_departement_du_code_postal(self):
        self.assertEqual(departement_de("12 rue X, 69600 Oullins"), "69")
        self.assertEqual(departement_de("97400 Saint-Denis"), "974")
        self.assertEqual(departement_de("20000 Ajaccio"), "2A")
        self.assertEqual(departement_de("sans code"), "")

    def test_lire_parametres(self):
        p = lire_parametres({"nom": "Test", "adresse": "1 rue X, 06000 Nice", "nb_lots": "2", "lot-0-type": "t1",
                             "lot-0-surface": "25,5", "lot-0-meuble": "1", "lot-1-type": "inconnu", "prix": "150 000",
                             "taux": "3,5", "assoc-0-parts": "60", "assoc-1-parts": "40", "assoc-1-revenu": "20000"})
        self.assertEqual(len(p.lots), 2)
        self.assertEqual(p.lots[0].surface, 25.5)
        self.assertTrue(p.lots[0].meuble)
        self.assertFalse(p.lots[1].meuble)
        self.assertEqual(p.lots[1].type, "t2")
        self.assertEqual(p.departement, "06")
        self.assertEqual((p.prix, p.taux, p.duree), (150000, 3.5, 20))
        self.assertEqual([a.parts for a in p.associes], [60, 40])
        self.assertEqual(p.associes[1].revenu_imposable, 20000)

    def test_nombre_de_lots_limite(self):
        self.assertEqual(len(lire_parametres({"nb_lots": "99"}).lots), inv.MAX_LOTS)
        self.assertEqual(len(lire_parametres({"nb_lots": "0"}).lots), 1)


CSV_DVF = """id_mutation,date_mutation,numero_disposition,nature_mutation,valeur_fonciere,adresse_numero,adresse_suffixe,adresse_nom_voie,adresse_code_voie,code_postal,code_commune,nom_commune,code_departement,ancien_code_commune,ancien_nom_commune,id_parcelle,ancien_id_parcelle,numero_volume,lot1_numero,lot1_surface_carrez,lot2_numero,lot2_surface_carrez,lot3_numero,lot3_surface_carrez,lot4_numero,lot4_surface_carrez,lot5_numero,lot5_surface_carrez,nombre_lots,code_type_local,type_local,surface_reelle_bati,nombre_pieces_principales,code_nature_culture,nature_culture,code_nature_culture_speciale,nature_culture_speciale,surface_terrain,longitude,latitude
2025-1,2025-03-01,1,Vente,140000,12,,GRANDE RUE,,69600,69149,Oullins,69,,,p1,,,1,,,,,,,,,,1,2,Appartement,40,2,,,,,,4.807,45.714
2025-1,2025-03-01,1,Vente,140000,12,,GRANDE RUE,,69600,69149,Oullins,69,,,p1,,,,,,,,,,,,,1,3,Dépendance,,0,,,,,,4.807,45.714
2025-2,2025-04-01,1,Vente,300000,3,,RUE A,,69600,69149,Oullins,69,,,p2,,,1,,2,,,,,,,,2,2,Appartement,40,2,,,,,,4.807,45.714
2025-2,2025-04-01,1,Vente,300000,3,,RUE A,,69600,69149,Oullins,69,,,p2,,,2,,,,,,,,,,2,2,Appartement,50,2,,,,,,4.807,45.714
2025-3,2025-05-01,1,Echange,90000,4,,RUE B,,69600,69149,Oullins,69,,,p3,,,1,,,,,,,,,,1,2,Appartement,30,1,,,,,,4.807,45.714
2025-4,2025-06-01,1,Vente,250000,5,,RUE C,,69600,69149,Oullins,69,,,p4,,,,,,,,,,,,,0,1,Maison,80,4,,,,,,4.808,45.715
"""


class DvfTests(SimpleTestCase):
    def test_analyse_garde_les_ventes_d_un_seul_logement(self):
        ventes = dvf.analyser_csv(CSV_DVF)
        # 2025-2 : deux appartements dans la même vente (prix global) ; 2025-3 : échange
        self.assertEqual(sorted((v["type"], v["prix"]) for v in ventes), [("Appartement", 140000), ("Maison", 250000)])

    def test_synthese_mediane_et_rayon(self):
        ventes = [{"date": "2025-0%d-01" % (k % 9 + 1), "type": "Appartement", "surface": 50, "prix": 50 * (3000 + 100 * k),
                   "pieces": "2", "lat": 45.714, "lon": 4.807 + k * 0.0001, "adresse": "Rue"} for k in range(12)]
        ventes.append({**ventes[0], "lat": 46.5})  # très loin
        s = dvf.synthese(ventes, 45.714, 4.807, "Appartement", aujourdhui=date(2026, 11, 18))
        self.assertEqual(s["nombre"], 12)
        self.assertEqual(s["rayon"], 500)
        self.assertEqual(s["mediane"], 3550)
        self.assertLessEqual(s["q1"], s["mediane"])
        self.assertEqual(sum(s["histogramme"]["effectifs"]), 12)

    def test_synthese_elargit_le_rayon(self):
        ventes = [{"date": "2025-06-01", "type": "Appartement", "surface": 40, "prix": 120000, "pieces": "", "lat": 45.714,
                   "lon": 4.807 + 0.01, "adresse": ""}]  # ≈ 780 m
        s = dvf.synthese(ventes, 45.714, 4.807, "Appartement", aujourdhui=date(2026, 11, 18))
        self.assertEqual(s["rayon"], 2000)
        self.assertEqual(s["nombre"], 1)

    def test_parcours_complet_sans_reseau(self):
        reponse_geo = b'{"features":[{"geometry":{"coordinates":[4.807,45.714]},"properties":{"label":"Grande Rue 69600 Oullins","citycode":"69149","city":"Oullins"}}]}'

        def lire(url):
            if "geocodage" in url:
                return reponse_geo
            if "/2025/" in url:
                return CSV_DVF.encode()
            raise dvf.urllib.error.HTTPError(url, 404, "absent", None, None)

        from django.core.cache import cache

        cache.clear()
        with mock.patch.object(dvf, "_lire", side_effect=lire):
            res = dvf.prix_du_marche("Grande Rue, 69600 Oullins", "Appartement", aujourdhui=date(2026, 11, 18))
        self.assertEqual(res["nombre"], 1)
        self.assertEqual(res["mediane"], 3500)
        self.assertEqual(res["lieu"]["insee"], "69149")

    def test_alsace_moselle_non_couverte(self):
        from django.core.cache import cache

        cache.clear()
        geo = b'{"features":[{"geometry":{"coordinates":[7.75,48.58]},"properties":{"label":"Strasbourg","citycode":"67482"}}]}'
        with mock.patch.object(dvf, "_lire", return_value=geo):
            with self.assertRaisesMessage(dvf.DvfIndisponible, "Alsace-Moselle"):
                dvf.prix_du_marche("Strasbourg")

    def test_service_injoignable(self):
        from django.core.cache import cache

        cache.clear()
        with mock.patch.object(dvf, "_lire", side_effect=OSError("réseau")):
            with self.assertRaises(dvf.DvfIndisponible):
                dvf.prix_du_marche("12 rue X, 69600 Oullins")


@override_settings(SIMULATEUR_INVEST_RESERVE_ADMIN=False)  # le module tel qu'il sera une fois rouvert
class InvestissementPagesTests(TestCase):
    DONNEES = {"nom": "Projet test", "adresse": "12 Grande Rue, 69600 Oullins", "nb_lots": "2",
               "lot-0-type": "t1", "lot-0-surface": "25", "lot-0-meuble": "1", "lot-0-loyer_cible": "600",
               "lot-1-type": "t3", "lot-1-surface": "60", "lot-1-loyer_cible": "850", "lot-1-etage": "1er",
               "prix_affiche": "160000", "prix": "150000", "taux": "3,5", "duree": "20"}

    def setUp(self):
        self.admin = User.objects.create_superuser("admin", "a@x.fr", "pw")

    def test_page_publique_et_vedette(self):
        r = self.client.get(reverse("simulateurs:accueil"))
        self.assertContains(r, "Investissement locatif")
        self.assertContains(r, "vedette")
        self.assertNotContains(r, "Bientôt</span></div>\n    {% ")
        r = self.client.get(reverse("simulateurs:rentabilite"))
        self.assertContains(r, "Nombre de lots")
        r = self.client.get(reverse("simulateurs:rentabilite") + "?exemple=1")
        self.assertContains(r, "Comparatif des régimes fiscaux")
        self.assertContains(r, "Se connecter pour enregistrer")
        self.assertContains(r, 'id="apport-voulu" min="0" max="285000"')  # curseur jusqu'à l'emprunt (284 741 €)

    def test_curseur_apport_dans_le_fragment(self):
        r = self.client.post(reverse("simulateurs:rentabilite_calcul"), self.DONNEES, HTTP_X_FRAGMENT="1")
        self.assertContains(r, "data-effet-apport=")
        self.assertContains(r, "data-apport-max=")

    def test_demarrage_cree_les_lots(self):
        r = self.client.post(reverse("simulateurs:rentabilite"), {"nom": "Immeuble", "adresse": "1 rue X, 06000 Nice",
                                                                  "nb_lots": "4", "lot-0-type": "t3", "lot-0-meuble": "0"})
        self.assertEqual(len(r.context["p"].lots), 4)
        self.assertEqual(r.context["p"].lots[0].type, "t3")
        self.assertEqual(r.context["p"].departement, "06")

    def test_recalcul_en_fragment(self):
        r = self.client.post(reverse("simulateurs:rentabilite_calcul"), self.DONNEES, HTTP_X_FRAGMENT="1")
        self.assertContains(r, 'id="bloc-resume"')
        self.assertContains(r, 'id="courbe-donnees"')
        self.assertNotContains(r, "<html")

    def test_anonyme_ne_peut_pas_enregistrer(self):
        r = self.client.post(reverse("simulateurs:simulation_enregistrer"), self.DONNEES)
        self.assertRedirects(r, f"{reverse('admin:login')}?next={reverse('simulateurs:simulation_enregistrer')}",
                             fetch_redirect_response=False)
        self.assertFalse(SimulationInvestissement.objects.exists())
        r = self.client.get(reverse("simulateurs:mes_simulations"))
        self.assertEqual(r.status_code, 302)

    def test_enregistrer_lister_dupliquer_supprimer(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("simulateurs:simulation_enregistrer"), self.DONNEES)
        s = SimulationInvestissement.objects.get()
        self.assertRedirects(r, s.get_absolute_url())
        self.assertEqual(s.parametres.prix, 150000)
        self.assertEqual(len(s.parametres.lots), 2)
        r = self.client.get(s.get_absolute_url())
        self.assertContains(r, "Enregistrer les modifications")
        self.client.post(reverse("simulateurs:simulation_enregistrer"), {**self.DONNEES, "simulation": s.pk, "prix": "140000"})
        s.refresh_from_db()
        self.assertEqual(s.parametres.prix, 140000)
        self.assertContains(self.client.get(reverse("simulateurs:mes_simulations")), "Projet test")
        self.client.post(reverse("simulateurs:simulation_dupliquer", args=[s.pk]))
        self.assertEqual(SimulationInvestissement.objects.count(), 2)
        self.client.post(reverse("simulateurs:simulation_supprimer", args=[s.pk]))
        self.assertEqual(SimulationInvestissement.objects.count(), 1)

    def test_creer_le_bien_et_ses_lots(self):
        from patrimoine.models import Bien, Proprietaire

        self.client.force_login(self.admin)
        pr = Proprietaire.objects.create(nom="SCI Test", type=Proprietaire.Type.SCI_IR)
        s = SimulationInvestissement.objects.create(nom="Projet", donnees=lire_parametres(self.DONNEES).en_dict())
        r = self.client.get(reverse("simulateurs:simulation_creer_bien", args=[s.pk]))
        self.assertContains(r, "69600")
        r = self.client.post(reverse("simulateurs:simulation_creer_bien", args=[s.pk]),
                             {"proprietaire": pr.pk, "nom": "Immeuble Oullins", "adresse": "12 Grande Rue",
                              "code_postal": "69600", "ville": "Oullins"})
        bien = Bien.objects.get()
        self.assertRedirects(r, reverse("admin:patrimoine_bien_change", args=[bien.pk]), fetch_redirect_response=False)
        self.assertEqual(bien.prix_acquisition, 150000)
        lots = list(bien.lots.order_by("designation"))
        self.assertEqual([(l.type, l.nb_pieces, l.meuble) for l in lots], [("appartement", 1, True), ("appartement", 3, False)])
        s.refresh_from_db()
        self.assertEqual(s.bien, bien)

    def test_droits_consultation_sans_enregistrement(self):
        from patrimoine import droits

        u = User.objects.create_user("lecteur", password="pw", is_staff=True)
        droits.appliquer(u, {"investissement": droits.CONSULTATION})
        s = SimulationInvestissement.objects.create(nom="Projet", donnees=lire_parametres(self.DONNEES).en_dict())
        self.client.force_login(u)
        self.assertEqual(self.client.get(reverse("simulateurs:mes_simulations")).status_code, 200)
        r = self.client.get(s.get_absolute_url())
        self.assertNotContains(r, "Enregistrer les modifications")
        self.assertEqual(self.client.post(reverse("simulateurs:simulation_supprimer", args=[s.pk])).status_code, 403)
        u2 = User.objects.create_user("aucun", password="pw", is_staff=True)
        self.client.force_login(u2)
        self.assertEqual(self.client.get(reverse("simulateurs:mes_simulations")).status_code, 403)

    def test_prix_du_marche_json(self):
        with mock.patch.object(dvf, "prix_du_marche", side_effect=dvf.DvfIndisponible("Adresse introuvable")):
            r = self.client.get(reverse("simulateurs:rentabilite_dvf"), {"adresse": "nulle part"})
        self.assertEqual(r.json(), {"erreur": "Adresse introuvable"})


@override_settings(SIMULATEUR_INVEST_RESERVE_ADMIN=False)  # le module tel qu'il sera une fois rouvert
class ChiffrageTravauxPagesTests(TestCase):
    """Devis joints au chiffrage des travaux : envoi, droits, purge, copie."""

    def setUp(self):
        import tempfile

        self.dossier = tempfile.mkdtemp()
        self.reglage = self.settings(PRIVE_ROOT=self.dossier)
        self.reglage.enable()
        self.admin = User.objects.create_superuser("admin", "a@x.fr", "pw")
        self.s = SimulationInvestissement.objects.create(
            nom="Projet", donnees=lire_parametres(InvestissementPagesTests.DONNEES).en_dict())

    def tearDown(self):
        import shutil

        self.reglage.disable()
        shutil.rmtree(self.dossier, ignore_errors=True)

    def envoyer(self, nom="devis.pdf", contenu=b"%PDF-1.4 test"):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return self.client.post(reverse("simulateurs:simulation_devis", args=[self.s.pk]),
                                {"fichier": SimpleUploadedFile(nom, contenu)})

    def donnees_avec_piece(self, piece):
        import json

        ligne = {"poste": "Électricité", "mode": "devis", "devis": 7200, "entreprise": "Elec Pro",
                 "piece": piece.pk, "piece_nom": piece.nom, "piece_url": piece.url}
        return {**InvestissementPagesTests.DONNEES, "simulation": self.s.pk,
                "lot-0-travaux_detail": json.dumps({"imprevus": 10, "lignes": [ligne]})}

    def test_envoi_du_devis_et_validation(self):
        from simulateurs.models import DevisTravaux

        self.assertEqual(self.envoyer().status_code, 302)  # anonyme : connexion demandée
        self.client.force_login(self.admin)
        r = self.envoyer()
        self.assertEqual(r.status_code, 200)
        d = DevisTravaux.objects.get(pk=r.json()["id"])
        self.assertTrue(r.json()["url"].startswith("/prive/devis-travaux/"))
        self.assertTrue(d.fichier.storage.exists(d.fichier.name))
        self.assertEqual(self.envoyer("virus.exe").status_code, 400)
        self.assertEqual(self.client.post(reverse("simulateurs:simulation_devis", args=[self.s.pk])).status_code, 400)
        self.assertEqual(DevisTravaux.objects.count(), 1)

    def test_droit_consultation_ne_peut_pas_joindre(self):
        from patrimoine import droits

        u = User.objects.create_user("lecteur", password="pw", is_staff=True)
        droits.appliquer(u, {"investissement": droits.CONSULTATION})
        self.client.force_login(u)
        self.assertEqual(self.envoyer().status_code, 403)

    def test_resultats_et_purge_a_l_enregistrement(self):
        from simulateurs.models import DevisTravaux

        self.client.force_login(self.admin)
        gardee = DevisTravaux.objects.get(pk=self.envoyer().json()["id"])
        orpheline = DevisTravaux.objects.get(pk=self.envoyer("autre.pdf").json()["id"])
        self.client.post(reverse("simulateurs:simulation_enregistrer"), self.donnees_avec_piece(gardee))
        self.assertEqual(list(self.s.devis.values_list("pk", flat=True)), [gardee.pk])
        self.assertFalse(orpheline.fichier.storage.exists(orpheline.fichier.name))
        r = self.client.get(self.s.get_absolute_url())
        self.assertContains(r, "Travaux par corps de métier")
        self.assertContains(r, "Elec Pro")
        self.assertContains(r, gardee.url)
        # le fichier est servi aux personnes autorisées
        self.assertEqual(self.client.get(gardee.url).status_code, 200)

    def test_copie_garde_ses_devis(self):
        from simulateurs.models import DevisTravaux

        self.client.force_login(self.admin)
        d = DevisTravaux.objects.get(pk=self.envoyer().json()["id"])
        self.client.post(reverse("simulateurs:simulation_enregistrer"), self.donnees_avec_piece(d))
        self.client.post(reverse("simulateurs:simulation_dupliquer", args=[self.s.pk]))
        copie = SimulationInvestissement.objects.exclude(pk=self.s.pk).get()
        d2 = copie.devis.get()
        self.assertEqual(copie.donnees["lots"][0]["travaux_detail"]["lignes"][0]["piece"], d2.pk)
        # supprimer l'original ne retire pas le fichier partagé avec la copie
        self.client.post(reverse("simulateurs:simulation_supprimer", args=[self.s.pk]))
        self.assertTrue(d2.fichier.storage.exists(d2.fichier.name))
        self.client.post(reverse("simulateurs:simulation_supprimer", args=[copie.pk]))
        self.assertFalse(d2.fichier.storage.exists(d2.fichier.name))


class LectureChiffrageTests(SimpleTestCase):
    def test_json_nettoye(self):
        import json

        from simulateurs.forms import lire_chiffrage

        self.assertIsNone(lire_chiffrage(""))
        self.assertIsNone(lire_chiffrage("pas du json"))
        self.assertIsNone(lire_chiffrage(json.dumps({"lignes": "x"})))
        c = lire_chiffrage(json.dumps({"imprevus": 250, "lignes": [
            {"poste": "Sols", "mode": "pirate", "prix": -5, "piece": "3", "piece_url": "https://ailleurs.fr/x.pdf"},
        ] + [{"poste": "P", "mode": "forfait", "prix": 1}] * 50}))
        self.assertEqual(c["imprevus"], 100)
        self.assertEqual(len(c["lignes"]), 40)
        l = c["lignes"][0]
        self.assertEqual((l["mode"], l["prix"], l["piece"], l["piece_url"]), ("forfait", 0, None, ""))


@override_settings(SIMULATEUR_INVEST_RESERVE_ADMIN=False)  # le module tel qu'il sera une fois rouvert
class JeanbrunTests(SimpleTestCase):
    """Dispositif Jeanbrun : amortissement plafonné, conditions et alertes."""

    def projet_nu(self, **kw):
        from simulateurs.calculs import investissement as inv

        p = inv.exemple()
        for l in p.lots:
            l.meuble = False
        for k, v in kw.items():
            setattr(p, k, v)
        return p

    def regime(self, p):
        from simulateurs.calculs import investissement as inv

        return inv.simuler(p).jeanbrun

    def test_amortissement_ancien_et_plafond(self):
        # ancien intermédiaire : 3 % de (80 % de 190 000 + 83 000 de travaux) = 7 050 €, sous le plafond de 8 000 €
        j = self.regime(self.projet_nu())
        self.assertTrue(j.eligible)
        self.assertAlmostEqual(j.amortissements, 7050)
        # très social : 4 % de 235 000 = 9 400 €, plafond 12 000 € moins 5 000 € déjà pris ailleurs → 7 000 €
        j = self.regime(self.projet_nu(jeanbrun_niveau="tres_social", jeanbrun_autres=5000))
        self.assertAlmostEqual(j.amortissements, 7000)
        # neuf intermédiaire : 3,5 % de 80 % du prix, travaux exclus
        j = self.regime(self.projet_nu(jeanbrun_etat="neuf"))
        self.assertAlmostEqual(j.amortissements, 190000 * 0.8 * 0.035)

    def test_conditions_bloquantes(self):
        from simulateurs.calculs import investissement as inv

        j = inv.simuler(inv.exemple()).jeanbrun  # lots meublés
        self.assertFalse(j.eligible)
        self.assertIn("meublés", j.motif)
        p = self.projet_nu()
        for l in p.lots:
            l.travaux = 10000
        j = self.regime(p)
        self.assertFalse(j.eligible)
        self.assertIn("30 %", j.motif)
        p = self.projet_nu()
        p.lots[0].type = "maison"
        self.assertFalse(self.regime(p).eligible)

    def test_loyer_au_dessus_du_plafond(self):
        # zone A : 14,50 €/m² ; lot 001 de 24 m² → 348 € au plus pour 730 € visés
        j = self.regime(self.projet_nu(jeanbrun_zone="A"))
        self.assertTrue(j.eligible)
        self.assertEqual(len(j.conditions_ko), 1)
        self.assertIn("lot 001", j.conditions_ko[0])
        self.assertAlmostEqual(j.manque_loyer, (730 - 348) * 12 + (730 - 319) * 12 * 2)
        sans = self.regime(self.projet_nu())
        self.assertLess(j.cash_flow, sans.cash_flow)
        # plafond saisi pour la commune, assez haut : plus d'alerte
        j = self.regime(self.projet_nu(jeanbrun_zone="A", jeanbrun_plafond=34))
        self.assertEqual(j.conditions_ko, [])
        self.assertEqual(j.manque_loyer, 0)

    def test_page_affiche_conditions_et_alerte(self):
        from django.test import Client

        donnees = {**InvestissementPagesTests.DONNEES, "lot-0-meuble": "0", "jeanbrun_zone": "B1", "regime": "jeanbrun"}
        r = Client().post(reverse("simulateurs:rentabilite_calcul"), donnees, HTTP_X_FRAGMENT="1")
        self.assertContains(r, "Dispositif Jeanbrun : les conditions à remplir")
        self.assertContains(r, "Le projet ne semble pas remplir les conditions")
        self.assertContains(r, "Travaux d&#x27;au moins 30 %")


@override_settings(SIMULATEUR_INVEST_RESERVE_ADMIN=False)  # le module tel qu'il sera une fois rouvert
class DossierBanqueTests(TestCase):
    """Dossier de financement : calculs, réglages, photos, page imprimable, droits."""

    def setUp(self):
        import tempfile

        from simulateurs.calculs import investissement as inv

        self.dossier_tmp = tempfile.mkdtemp()
        self.reglage = self.settings(PRIVE_ROOT=self.dossier_tmp)
        self.reglage.enable()
        self.admin = User.objects.create_superuser("admin", "a@x.fr", "pw")
        p = inv.exemple()
        p.lots[0].travaux_detail = inv.chiffrage_par_defaut(False, 1)
        self.s = SimulationInvestissement.objects.create(nom="Oullins", adresse=p.adresse, donnees=p.en_dict())
        self.sans_reseau = mock.patch.object(dvf, "_lire", side_effect=OSError("réseau"))
        self.sans_reseau.start()
        from django.core.cache import cache

        cache.clear()

    def tearDown(self):
        import shutil

        self.sans_reseau.stop()
        self.reglage.disable()
        shutil.rmtree(self.dossier_tmp, ignore_errors=True)

    def test_endettement_et_previsionnel(self):
        from simulateurs import dossier
        from simulateurs.calculs import investissement as inv

        d = dossier.endettement(4800, 1400, 0, 1815, 2190)
        self.assertAlmostEqual(d["taux"], 3215 / (4800 + 0.7 * 2190) * 100)
        self.assertFalse(d["ok"])
        self.assertTrue(dossier.endettement(9000, 0, 0, 1815, 2190)["ok"])
        r = inv.simuler(inv.exemple())
        prev = dossier.previsionnel(r, 0, 0)
        self.assertEqual(len(prev), 10)
        self.assertAlmostEqual(prev[0]["cash_flow"], r.cash_flow_avant_impot * 12, places=0)
        self.assertGreater(dossier.previsionnel(r, 1.5, 2)[9]["loyers"], prev[9]["loyers"])
        self.assertIsNotNone(dossier.graphique(prev))

    def test_travaux_energetiques_et_page_dpe(self):
        from simulateurs import dossier

        lignes = dossier.lignes_energie(self.s.parametres)
        self.assertEqual({l["poste"] for l in lignes}, {"Placo, cloisons, isolation", "Menuiseries (fenêtres)", "Chauffage, eau chaude"})
        ctx = dossier.contexte(self.s)
        self.assertTrue(ctx["montre_dpe"])
        self.assertEqual(ctx["nb_pages"], 8)
        # sans poste énergie ni classe : pas de page DPE, les pages se renumérotent
        p = self.s.parametres
        p.lots[0].travaux_detail = None
        self.s.donnees = p.en_dict()
        self.s.dossier = {"sections": {"marche": False}}
        ctx = dossier.contexte(self.s)
        self.assertFalse(ctx["montre_dpe"])
        self.assertEqual(ctx["nb_pages"], 6)
        self.assertEqual(ctx["num"]["montage"], 3)

    def test_patrimoine_de_l_appli(self):
        from datetime import date as d

        from patrimoine.models import Bail, Bien, Lot, Pret, Proprietaire
        from simulateurs import dossier

        pr = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=pr, nom="Lyon 7", adresse="1 rue X", code_postal="69007", ville="Lyon")
        lot = Lot.objects.create(bien=bien, designation="Apt 1")
        Bail.objects.create(lot=lot, type="nu", date_debut=d(2024, 1, 1), loyer_hc=700)
        Pret.objects.create(proprietaire=pr, bien=bien, banque="CE", montant=100000, taux=2, duree_mois=240,
                            date_premiere_echeance=d(2024, 2, 1))
        patri = dossier.patrimoine(aujourdhui=d(2026, 11, 19))
        self.assertEqual(patri["loyers"], 700)
        self.assertEqual(patri["lignes"][0]["lots"], 1)
        self.assertTrue(80000 < patri["crd"] < 100000)
        self.assertTrue(500 < patri["mensualites"] < 520)

    def test_preparer_enregistrer_et_imprimer(self):
        url = reverse("simulateurs:simulation_dossier", args=[self.s.pk])
        self.assertEqual(self.client.get(url).status_code, 302)  # anonyme
        self.client.force_login(self.admin)
        r = self.client.get(url)
        self.assertContains(r, "Dossier banque")
        self.assertContains(r, "Prix du marché indisponible")
        self.client.post(url, {"section-porteur": "on", "section-montage": "on", "section-dpe": "on", "presente_par": "Fabien",
                               "revenus_mois": "4 800", "dpe_actuel": "F", "dpe_vise": "c", "dpe_actuel_kwh": "390",
                               "dpe_vise_kwh": "165", "piece-compromis": "on", "inclure_patrimoine": "on"})
        self.s.refresh_from_db()
        self.assertEqual(self.s.dossier["revenus_mois"], 4800)
        self.assertEqual((self.s.dossier["dpe"]["actuel"], self.s.dossier["dpe"]["vise"]), ("F", "C"))
        self.assertFalse(self.s.dossier["sections"]["bien"])
        r = self.client.get(reverse("simulateurs:simulation_dossier_imprimer", args=[self.s.pk]))
        self.assertContains(r, "Taux d'endettement après le projet")
        self.assertContains(r, "De F à C après travaux")
        self.assertContains(r, "ne pourront plus être loués à partir du 1er janvier 2028")
        self.assertNotContains(r, 'id="page-bien"')
        self.assertContains(r, "Imprimer ou enregistrer en PDF")

    def test_photos(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from simulateurs.models import PhotoDossier

        self.client.force_login(self.admin)
        url = reverse("simulateurs:simulation_dossier_photo", args=[self.s.pk])
        self.client.post(url, {"action": "ajouter", "photos": [SimpleUploadedFile("facade.jpg", b"\xff\xd8jpeg"),
                                                               SimpleUploadedFile("virus.exe", b"x")]})
        ph = PhotoDossier.objects.get()
        self.assertEqual(ph.legende, "facade")
        self.assertTrue(ph.url.startswith("/prive/photos-dossier/"))
        self.assertEqual(self.client.get(ph.url).status_code, 200)
        self.client.post(url, {"action": "legende", "photo": ph.pk, "legende": "Façade sur rue"})
        ph.refresh_from_db()
        self.assertEqual(ph.legende, "Façade sur rue")
        r = self.client.get(reverse("simulateurs:simulation_dossier_imprimer", args=[self.s.pk]))
        self.assertContains(r, ph.url)
        nom = ph.fichier.name
        self.client.post(url, {"action": "supprimer", "photo": ph.pk})
        self.assertFalse(PhotoDossier.objects.exists())
        self.assertFalse(ph.fichier.storage.exists(nom))

    def test_droit_consultation(self):
        from patrimoine import droits

        u = User.objects.create_user("lecteur", password="pw", is_staff=True)
        droits.appliquer(u, {"investissement": droits.CONSULTATION})
        self.client.force_login(u)
        url = reverse("simulateurs:simulation_dossier", args=[self.s.pk])
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, ">Enregistrer</button>")
        self.assertEqual(self.client.post(url, {"presente_par": "X"}).status_code, 403)
        self.assertEqual(self.client.post(reverse("simulateurs:simulation_dossier_photo", args=[self.s.pk]),
                                          {"action": "ajouter"}).status_code, 403)


class SimulateurInvestEnTestTests(TestCase):
    """Simulateur d'investissement + Dossier banque en test (2026-12-23) : administrateurs seulement, cachés aux autres."""

    def setUp(self):
        from patrimoine import droits

        self.admin = User.objects.create_superuser("admin", "a@x.fr", "pw")
        self.lecteur = User.objects.create_user("lecteur", password="pw", is_staff=True)
        droits.appliquer(self.lecteur, {"investissement": droits.MODIFICATION, "biens": droits.CONSULTATION})
        self.s = SimulationInvestissement.objects.create(
            nom="Projet", donnees=lire_parametres(InvestissementPagesTests.DONNEES).en_dict())

    def urls(self):
        pk = [self.s.pk]
        return [reverse("simulateurs:rentabilite"), reverse("simulateurs:mes_simulations"), self.s.get_absolute_url(),
                reverse("simulateurs:simulation_dossier", args=pk), reverse("simulateurs:simulation_dossier_imprimer", args=pk),
                reverse("simulateurs:simulation_creer_bien", args=pk), reverse("simulateurs:rentabilite_dvf") + "?adresse=x",
                reverse("simulateurs:rentabilite_dpe") + "?numero=x"]

    def test_public_voit_en_preparation(self):
        r = self.client.get(reverse("simulateurs:accueil"))
        self.assertNotContains(r, "Investissement locatif")
        self.assertNotContains(r, "/simulateurs/rentabilite/")
        self.assertContains(r, "Frais de notaire")
        for url in self.urls():
            self.assertEqual(self.client.get(url).status_code, 403, url)
        r = self.client.get(reverse("simulateurs:rentabilite"))
        self.assertContains(r, "en préparation", status_code=403)
        self.assertEqual(r["X-Robots-Tag"], "noindex")
        self.assertEqual(self.client.post(reverse("simulateurs:rentabilite_calcul"), InvestissementPagesTests.DONNEES).status_code, 403)
        self.assertEqual(self.client.post(reverse("simulateurs:simulation_enregistrer"), InvestissementPagesTests.DONNEES).status_code, 403)
        self.assertEqual(SimulationInvestissement.objects.count(), 1)

    def test_autre_compte_refuse_meme_avec_le_droit(self):
        from patrimoine import droits

        self.assertEqual(droits.niveau(self.lecteur, "investissement"), droits.AUCUN)
        self.client.force_login(self.lecteur)
        for url in self.urls():
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.post(reverse("simulateurs:simulation_supprimer", args=[self.s.pk])).status_code, 403)
        self.assertTrue(SimulationInvestissement.objects.exists())
        r = self.client.get(reverse("admin:index"))
        self.assertNotContains(r, reverse("simulateurs:mes_simulations"))
        self.assertNotContains(r, reverse("simulateurs:rentabilite"))

    def test_administrateur_garde_tout(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("simulateurs:accueil")), "Investissement locatif")
        self.assertContains(self.client.get(reverse("simulateurs:rentabilite")), "Nombre de lots")
        self.assertContains(self.client.get(reverse("simulateurs:mes_simulations")), "Projet")
        self.assertContains(self.client.get(reverse("simulateurs:simulation_dossier", args=[self.s.pk])), "Dossier banque")
        self.assertContains(self.client.get(reverse("admin:index")), reverse("simulateurs:mes_simulations"))
