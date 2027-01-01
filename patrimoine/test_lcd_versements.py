"""Courte durée › versements par mois de versement (pour le comptable) : rangement par date du virement, détail brut /
commission / frais / taxe de séjour / conciergerie, écart avec le relevé, CSV. Données fictives."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from . import lcd_versements as lv
from .models import Bien, CompteBancaire, LigneReleve, Lot, PieceComptable, Proprietaire, ReservationLCD

D = Decimal
P = ReservationLCD.Plateforme


class VersementsTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        moi = Proprietaire.objects.create(nom="Moi", type=Proprietaire.Type.NOM_PROPRE)
        self.bien = Bien.objects.create(proprietaire=moi, nom="Studio", regime_fiscal="lmnp", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=self.bien, designation="Studio", type=Lot.Type.APPARTEMENT, exploitation="courte")
        self.compte = CompteBancaire.objects.create(proprietaire=moi, nom="Compte perso", mode=CompteBancaire.Mode.RELEVE)

    def resa(self, ref, arrivee, depart, brut, commission="0", frais="0", taxe="0", plateforme=P.AIRBNB, **kw):
        return ReservationLCD.objects.create(lot=self.lot, plateforme=plateforme, reference=ref, voyageur=f"Voyageur {ref}",
                                             arrivee=arrivee, depart=depart, montant_brut=D(brut), commission=D(commission),
                                             frais_service=D(frais), taxe_sejour=D(taxe), **kw)

    def virement(self, jour, montant, nature="lcd", piece=None):
        return LigneReleve.objects.create(compte=self.compte, date=jour, libelle="VIR AIRBNB", montant=D(montant), nature=nature,
                                          statut=LigneReleve.Statut.RAPPROCHEE, piece=piece)

    def test_sejour_a_cheval_range_au_mois_du_virement(self):
        l = self.virement(date(2026, 2, 3), "455")
        self.resa("A1", date(2026, 1, 28), date(2026, 2, 4), "560", commission="84", frais="6", taxe="15", plateforme=P.BOOKING, ligne_releve=l)
        self.resa("A2", date(2026, 2, 10), date(2026, 2, 12), "200", date_versement=date(2026, 2, 13))  # export seulement
        self.resa("A3", date(2026, 3, 1), date(2026, 3, 3), "150")  # pas encore versé
        r = lv.versements(self.lot, 2026)
        self.assertEqual([m["numero"] for m in r["mois"]], [2])
        v1, v2 = r["mois"][0]["versements"]
        self.assertEqual((v1["brut"], v1["commission"], v1["frais"], v1["taxe"], v1["net"]), (D("560"), D("84"), D("6"), D("15"), D("455")))
        self.assertEqual((v1["recu"], v1["ecart"]), (D("455"), D("0")))
        self.assertIsNone(v2["recu"])
        self.assertEqual(r["mois"][0]["totaux"]["net"], D("655"))
        self.assertEqual([x.reference for x in r["non_versees"]], ["A3"])
        self.assertEqual(lv.versements(self.lot, 2026, mois=1)["mois"], [])

    def test_passage_d_annee(self):
        l = self.virement(date(2026, 1, 4), "300")
        self.resa("B1", date(2025, 12, 28), date(2026, 1, 3), "300", ligne_releve=l)
        self.assertEqual(lv.versements(self.lot, 2025)["mois"], [])
        self.assertEqual(lv.versements(self.lot, 2026)["mois"][0]["numero"], 1)

    def test_conciergerie_retenues_et_ecart(self):
        facture = PieceComptable.objects.create(bien=self.bien, date=date(2026, 3, 2), fournisseur="Conciergerie", libelle="Mars",
                                                rubrique="commission", montant=D("120"))
        PieceComptable.objects.create(bien=self.bien, date=date(2026, 3, 2), fournisseur="Conciergerie", libelle="Mars ménage",
                                      rubrique="menage", montant=D("80"), piece_mere=facture)
        l = self.virement(date(2026, 3, 5), "690", nature="conciergerie", piece=facture)
        self.resa("C1", date(2026, 2, 5), date(2026, 2, 9), "1000", commission="100", ligne_releve=l)
        v = lv.versements(self.lot, 2026)["mois"][0]["versements"][0]
        self.assertEqual(v["source"], "Conciergerie")
        self.assertEqual(v["conciergerie"], D("200"))
        self.assertEqual(v["net"], D("700"))
        self.assertEqual(v["ecart"], D("-10"))

    def test_page_et_csv(self):
        l = self.virement(date(2026, 2, 3), "455")
        self.resa("A1", date(2026, 1, 28), date(2026, 2, 4), "560", commission="84", frais="6", taxe="15", plateforme=P.BOOKING, ligne_releve=l)
        url = reverse("lcd_versements")
        page = self.client.get(f"{url}?lot={self.lot.pk}&annee=2026").content.decode()
        for texte in ("Versé en février 2026", "Commission plateforme", "Taxe de séjour", "Voyageur A1", "Imprimer / PDF"):
            self.assertIn(texte, page)
        r = self.client.get(f"{url}?lot={self.lot.pk}&annee=2026&mois=2&format=csv")
        self.assertEqual(r["Content-Type"], "text/csv; charset=utf-8")
        texte = r.content.decode("utf-8-sig")
        self.assertIn("Mois de versement;Date du versement", texte)
        self.assertIn("février 2026;03/02/2026;Booking;A1", texte)
        self.assertIn("560,00;84,00;6,00;15,00;;455,00", texte)
        self.assertIn("TOTAL DU MOIS", texte)
        # lien depuis le suivi mensuel
        self.assertIn(url, self.client.get(f"{reverse('suivi_lcd')}?lot={self.lot.pk}").content.decode())

    def test_taxe_airbnb_pas_retenue_sur_le_virement(self):
        """Airbnb encaisse la taxe de séjour en plus du brut et la reverse lui-même : net = brut − frais de service, toute la
        commission reste une charge, la taxe n'est ni retenue ni retirée des recettes (chiffres de Chasselay, 11/2026)."""
        from . import lcd
        l = self.virement(date(2026, 11, 10), "171.75")
        r = self.resa("HMFP8AYDMC", date(2026, 11, 8), date(2026, 11, 11), "211", commission="39.25", taxe="5.81", ligne_releve=l)
        self.assertEqual((r.taxe_retenue, r.net), (D("0"), D("171.75")))
        v = lv.versements(self.lot, 2026)["mois"][0]["versements"][0]
        self.assertEqual((v["brut"], v["commission"], v["taxe"], v["net"], v["ecart"]), (D("211"), D("39.25"), D("0"), D("171.75"), D("0")))
        novembre = lcd.suivi_annuel(self.lot, 2026)[10]
        self.assertEqual((novembre["brut"], novembre["commission"], novembre["taxe"], novembre["taxe_reversee"], novembre["net"]),
                         (D("211"), D("39.25"), D("0"), D("5.81"), D("171.75")))
        csv = self.client.get(f"{reverse('lcd_versements')}?lot={self.lot.pk}&annee=2026&format=csv").content.decode("utf-8-sig")
        self.assertIn("211,00;39,25;0,00;0,00;;171,75", csv)
