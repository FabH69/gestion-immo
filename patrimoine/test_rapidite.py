"""Rapidité : le nombre de requêtes d'une page ne doit pas grossir avec le nombre de loyers et de paiements reçus
(sinon l'appli devient très lente sur PythonAnywhere quand l'historique s'allonge)."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from . import controles
from .models import Bail, Bien, Echeance, Locataire, Lot, Paiement, Proprietaire, Versement

PAGES = ["/admin/", "/controles/", "/impayes/relancer/", "/finances/encaissements/", "/admin/patrimoine/lot/",
         "/admin/patrimoine/echeance/"]


@override_settings(SAUVEGARDE_AUTO=False, LOYERS_AUTO=False)
class RapiditeTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.proprio = Proprietaire.objects.create(nom="SCI R", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(proprietaire=self.proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.n = 0

    def creer_baux(self, nombre):
        for _ in range(nombre):
            self.n += 1
            bail = Bail.objects.create(lot=Lot.objects.create(bien=self.bien, designation=f"Apt {self.n}", surface=30), type=Bail.Type.NU,
                                       date_debut=date(2024, 1, 1), loyer_hc=Decimal("600"), charges=Decimal("50"))
            bail.locataires.add(Locataire.objects.create(nom=f"Locataire {self.n}"))

    def ajouter_mois(self, debut, fin):
        """Loyers des mois [debut, fin[ depuis janvier 2024 pour chaque bail, payés sauf un sur trois (impayés pour les relances),
        avec 50 € d'avance gardée sur chaque paiement."""
        for bail in Bail.objects.all():
            for m in range(debut, fin):
                periode = date(2024 + m // 12, m % 12 + 1, 1)
                e = Echeance.objects.create(bail=bail, periode=periode, loyer_hc=Decimal("600"), charges=Decimal("50"), date_exigibilite=periode)
                if m % 3:
                    v = Versement.objects.create(bail=bail, date=periode, montant=Decimal("700"))
                    v.repartir([(e, e.total)])

    def requetes(self, page):
        controles.oublier()
        with CaptureQueriesContext(connection) as q:
            r = self.client.get(page)
        self.assertEqual(r.status_code, 200, page)
        return len(q)

    def test_requetes_stables_quand_l_historique_grossit(self):
        self.creer_baux(3)
        self.ajouter_mois(0, 6)
        avant = {p: self.requetes(p) for p in PAGES}
        self.ajouter_mois(6, 30)  # 5 fois plus de loyers et de paiements reçus, mêmes baux
        for p in PAGES:
            apres = self.requetes(p)
            # jamais une requête par loyer ou par paiement reçu (quelques-unes d'écart tolérées : pagination, années en plus)
            self.assertLessEqual(apres - avant[p], 4, f"{p} : {avant[p]} requêtes avec 6 mois d'historique, {apres} avec 30 mois")

    def test_prefetch_reste_juste_apres_un_paiement(self):
        """Liste des paiements chargée d'avance puis nouveau paiement : le statut et le reste dû sont bien à jour."""
        self.creer_baux(1)
        self.ajouter_mois(0, 1)  # janvier 2024, impayé
        e = Echeance.objects.prefetch_related("paiements").get()
        self.assertEqual(e.reste_du, Decimal("650"))
        v = Versement.objects.create(bail=e.bail, date=date(2024, 1, 5), montant=Decimal("650"))
        v.repartir([(e, Decimal("650"))])
        e2 = Echeance.objects.prefetch_related("paiements").get()
        self.assertEqual((e2.statut, e2.reste_du), (Echeance.Statut.PAYE, Decimal("0")))
        # même objet que celui chargé avant le paiement : Paiement(echeance=e) l'a remis à jour
        p = Paiement(echeance=e, versement=Versement.objects.create(bail=e.bail, date=date(2024, 1, 6), montant=Decimal("10")),
                     date=date(2024, 1, 6), montant=Decimal("10"))
        p.save()
        self.assertEqual(e.montant_paye, Decimal("660"))
        self.assertEqual(e.statut, Echeance.Statut.PAYE)


@override_settings(SAUVEGARDE_AUTO=False, LOYERS_AUTO=False)
class ControlesRapidesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser("admin", "a@a.fr", "x")
        self.client.force_login(self.user)
        proprio = Proprietaire.objects.create(nom="SCI R", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="T2")
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2024, 3, 1), loyer_hc=Decimal("600"), charges=Decimal("50"))
        self.bail.locataires.add(Locataire.objects.create(nom="Durand"))
        mars = Echeance.objects.create(bail=self.bail, periode=date(2024, 3, 1), loyer_hc=Decimal("600"), charges=Decimal("50"),
                                       date_exigibilite=date(2024, 3, 1))
        Versement.objects.create(bail=self.bail, date=date(2024, 3, 5), montant=Decimal("700")).repartir([(mars, Decimal("650"))])

    def test_historique_meme_raison_qu_une_par_une(self):
        from .models import EncaissementHistorique
        from .reprise_historique import raison, raisons

        for mois in (date(2024, 1, 1), date(2024, 3, 1), date(2024, 4, 1)):  # avant le bail, mois déjà payé, mois à reprendre
            EncaissementHistorique.objects.create(lot=self.lot, mois=mois, montant=Decimal("650"))
        lignes = list(EncaissementHistorique.objects.order_by("mois"))
        self.assertEqual(raisons(lignes), [raison(h) for h in lignes])
        self.assertEqual(raisons(lignes)[2], None)
        self.assertIn("commence le 01/03/2024", raisons(lignes)[0])
        with CaptureQueriesContext(connection) as q:
            controles.historique_non_repris()
        self.assertLessEqual(len(q), 5)

    def test_avance_trouvee_par_la_base(self):
        lignes = controles.avances_non_utilisees()
        self.assertEqual(len(lignes), 1)
        self.assertIn("50,00 € reçus le 05/03/2024", lignes[0][1])

    def test_pastille_recalculee_apres_un_enregistrement(self):
        controles.memoriser(self.user, [{"nombre": 1}] * 9)
        self.assertEqual(controles.nombre_a_traiter(self.user), 9)  # gardée en mémoire
        self.client.post("/notes/enregistrer/", {"texte": "note"})
        self.assertNotEqual(controles.nombre_a_traiter(self.user), 9)  # recalculée après l'envoi d'un formulaire


class MemoPageTests(TestCase):
    """Calculs gardés le temps d'une page : réutilisés dans la page, jamais périmés après un enregistrement."""

    def setUp(self):
        from . import memo_page

        self.memo_page = memo_page
        self.appels = 0
        proprio = Proprietaire.objects.create(nom="SCI M", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")

        @memo_page.par_page
        def calcul(bien, annee):
            self.appels += 1
            return {"lignes": [annee]}

        self.calcul = calcul

    def test_hors_page_recalcule_a_chaque_appel(self):
        self.calcul(self.bien, 2025)
        self.calcul(self.bien, 2025)
        self.assertEqual(self.appels, 2)

    def test_dans_une_page_un_seul_calcul_et_copie_modifiable(self):
        jeton = self.memo_page._memo.set({})
        try:
            a = self.calcul(self.bien, 2025)
            a["lignes"].append("modifié par l'appelant")
            b = self.calcul(self.bien, 2025)
            self.calcul(self.bien, 2026)
        finally:
            self.memo_page._memo.reset(jeton)
        self.assertEqual(self.appels, 2)  # 2025 une fois, 2026 une fois
        self.assertEqual(b, {"lignes": [2025]})

    def test_oublie_apres_un_enregistrement(self):
        jeton = self.memo_page._memo.set({})
        try:
            self.calcul(self.bien, 2025)
            self.bien.nom = "Immeuble renommé"
            self.bien.save()
            self.calcul(self.bien, 2025)
        finally:
            self.memo_page._memo.reset(jeton)
        self.assertEqual(self.appels, 2)


class PretRapideTests(TestCase):
    def setUp(self):
        from .models import Pret

        proprio = Proprietaire.objects.create(nom="SCI P", type=Proprietaire.Type.SCI_IR)
        self.pret = Pret.objects.create(proprietaire=proprio, banque="Banque", montant=Decimal("100000"), taux=Decimal("2"),
                                        duree_mois=120, date_premiere_echeance=date(2024, 1, 5), assurance_mensuelle=Decimal("10"))

    def test_tableau_de_la_banque_lu_une_fois(self):
        from . import tableaux_amortissement as ta

        ta.enregistrer(self.pret, [{"rang": 1, "date": date(2024, 1, 5), "capital": Decimal("800"), "interets": Decimal("160"),
                                    "assurance": Decimal("10"), "restant": Decimal("99200")}])
        with CaptureQueriesContext(connection) as q:
            self.pret.mensualite_totale, self.pret.echeancier(), self.pret.assurance_appliquee
        self.assertEqual(len(q), 1)
        self.assertEqual(self.pret.echeancier()[0]["capital"], Decimal("800"))
        self.pret.lignes.all().delete()
        self.pret.oublier_lignes_banque()
        self.assertEqual(len(self.pret.echeancier()), 120)  # retour au calcul

    def test_echeancier_recalcule_si_une_condition_change(self):
        avant = self.pret.echeancier()
        avant[0]["capital"] = Decimal("0")  # la copie rendue peut être modifiée sans toucher la mémoire
        self.assertNotEqual(self.pret.echeancier()[0]["capital"], Decimal("0"))
        self.pret.duree_mois = 60
        self.assertEqual(len(self.pret.echeancier()), 60)


class SourcesLoyersPartageesTests(TestCase):
    """Dans une page, les loyers de la 2072 de tous les biens sont lus d'un coup : même résultat que bien par bien."""

    def test_meme_resultat_qu_bien_par_bien(self):
        from . import annexe2072, memo_page

        proprio = Proprietaire.objects.create(nom="SCI S", type=Proprietaire.Type.SCI_IR)
        biens = []
        for i in range(2):
            bien = Bien.objects.create(proprietaire=proprio, nom=f"Immeuble {i}", adresse="1 rue", code_postal="69000", ville="Lyon")
            bail = Bail.objects.create(lot=Lot.objects.create(bien=bien, designation="Apt", surface=30), type=Bail.Type.NU,
                                       date_debut=date(2025, 1, 1), loyer_hc=Decimal("600"), charges=Decimal("50"))
            bail.locataires.add(Locataire.objects.create(nom=f"Locataire {i}"))
            for m in (1, 2):
                e = Echeance.objects.create(bail=bail, periode=date(2025, m, 1), loyer_hc=Decimal("600"), charges=Decimal("50"),
                                            date_exigibilite=date(2025, m, 1))
                v = Versement.objects.create(bail=bail, date=date(2025, m, 5), montant=Decimal("700"))
                v.repartir([(e, Decimal("650"))])
            biens.append(bien)
        seul = [annexe2072.loyers_detailles(b, 2025) for b in biens]
        with memo_page.calcul():
            with CaptureQueriesContext(connection) as q:
                ensemble = [annexe2072.loyers_detailles(b, 2025) for b in biens]
        self.assertEqual([[(l["libelle"], l["montant"]) for l in x] for x in seul],
                         [[(l["libelle"], l["montant"]) for l in x] for x in ensemble])
        self.assertTrue(seul[0])
        self.assertLess(len(q), 12)
