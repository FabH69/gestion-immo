"""Synchroniser le relevé avec la banque (Enable Banking). L'API est simulée : aucune donnée réelle."""
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone

from . import enable_banking, rapprochement
from .models import AccesBanque, ExerciceBancaire, ImportReleve, LigneReleve, SynchroBancaire
from .releves import Ligne, Releve
from .test_banque import Base

D = Decimal


def cle_pem():
    cle = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return cle.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


PEM = cle_pem()


def operation(montant, jour, motif, sens="CRDT", nom="", statut="BOOK"):
    return {"transaction_amount": {"amount": str(montant), "currency": "EUR"}, "credit_debit_indicator": sens,
            "booking_date": jour, "remittance_information": [motif] if motif else [], "status": statut,
            ("debtor" if sens == "CRDT" else "creditor"): {"name": nom}}


def il_y_a(jours):
    """Date d'opération récente (AAAA-MM-JJ) : la synchro ne reprend que les derniers mois, une date écrite en dur
    (novembre 2026) sortait de la fenêtre au bout de quelques mois et les tests échouaient."""
    return (timezone.localdate() - timedelta(days=jours)).isoformat()


class FausseApi:
    """Répond comme Enable Banking ; garde les appels pour les vérifier."""

    def __init__(self, operations=(), comptes=None):
        self.operations, self.appels = list(operations), []
        self.comptes = comptes if comptes is not None else [{"uid": "uid-1", "account_id": {"iban": "FR7612345000010000000000123"}, "name": "Compte courant"}]

    def __call__(self, acces, methode, chemin, json=None, params=None, psu=None):
        self.appels.append((methode, chemin, json, params, psu))
        if chemin == "/aspsps":
            return {"aspsps": [{"name": "Caisse d'Epargne Rhone Alpes", "country": "FR", "maximum_consent_validity": 15552000}]}
        if chemin == "/auth":
            return {"url": "https://banque.example/accord", "authorization_id": "a1"}
        if chemin == "/sessions":
            return {"session_id": "s1", "accounts": self.comptes, "access": {"valid_until": (timezone.now() + timedelta(days=180)).isoformat()}}
        if chemin.endswith("/transactions"):
            return {"transactions": self.operations, "continuation_key": None}
        if chemin.endswith("/balances"):
            return {"balances": [{"balance_type": "CLBD", "balance_amount": {"amount": "1234.56", "currency": "EUR"}}]}
        return {}


class SynchroBase(Base):
    def setUp(self):
        super().setUp()
        cache.clear()  # liste des banques gardée une journée
        AccesBanque.objects.create(application_id="app-1", cle_privee=PEM)
        self.compte.iban = "FR76 1234 5000 0100 0000 0000 123"
        self.compte.save()

    def connecter(self):
        return SynchroBancaire.objects.create(compte=self.compte, banque="Caisse d'Epargne Rhone Alpes", session_id="s1", compte_uid="uid-1",
                                              valide_jusqu=timezone.now() + timedelta(days=100))


class ReglageTests(SynchroBase):
    URL = "/reglages/connexion-banque/"

    def test_page_donne_l_adresse_de_retour_et_garde_la_cle(self):
        AccesBanque.objects.all().delete()
        r = self.client.get(self.URL)
        self.assertContains(r, "http://testserver/loyers/releve-de-banque/retour-banque/")
        self.client.post(self.URL, {"action": "enregistrer", "application_id": " app-2 ", "cle": SimpleUploadedFile("cle.pem", PEM.encode())})
        acces = AccesBanque.actuel()
        self.assertEqual(acces.application_id, "app-2")
        self.assertNotContains(self.client.get(self.URL), "BEGIN PRIVATE KEY")  # jamais affichée

    def test_fichier_qui_n_est_pas_une_cle_refuse(self):
        r = self.client.post(self.URL, {"action": "enregistrer", "application_id": "app-1",
                                        "cle": SimpleUploadedFile("cle.pem", b"pas une cle")}, follow=True)
        self.assertContains(r, "n&#x27;est pas une clé privée")
        self.assertEqual(AccesBanque.actuel().cle_privee, PEM)

    def test_jeton_signe_avec_la_cle_et_l_identifiant(self):
        import jwt

        jet = enable_banking.jeton(AccesBanque.actuel())
        self.assertEqual(jwt.get_unverified_header(jet)["kid"], "app-1")
        self.assertEqual(jwt.decode(jet, options={"verify_signature": False}, audience="api.enablebanking.com")["iss"], "enablebanking.com")

    def test_hebergeur_bloque_message_clair(self):
        import requests

        with mock.patch("requests.request", side_effect=requests.exceptions.ProxyError("403")):
            r = self.client.post(self.URL, {"action": "tester"}, follow=True)
        self.assertContains(r, "liste de sites autorisés")


class ConversionTests(SynchroBase):
    def test_debit_credit_et_attente(self):
        self.assertEqual(enable_banking.en_ligne(operation("800.00", "2026-11-05", "LOYER NOV DURAND")).montant, D("800.00"))
        l = enable_banking.en_ligne(operation("45.10", "2026-11-06", "", sens="DBIT", nom="EDF"))
        self.assertEqual((l.montant, l.libelle), (D("-45.10"), "EDF"))
        self.assertIsNone(enable_banking.en_ligne(operation("12", "2026-11-07", "CB", statut="PDNG")))


class ConnexionTests(SynchroBase):
    def test_connecter_puis_retour_de_la_banque_synchronise(self):
        api = FausseApi([operation("840.00", il_y_a(0), "VIR LOYER NOVEMBRE", nom="DURAND JEAN")])
        with mock.patch.object(enable_banking, "appel", api):
            r = self.client.post(f"/loyers/releve-de-banque/{self.compte.pk}/synchro/", {"action": "connecter", "banque": "Caisse d'Epargne Rhone Alpes",
                                                                                          "type_client": "business"})
            self.assertEqual(r["Location"], "https://banque.example/accord")
            auth = next(a for a in api.appels if a[1] == "/auth")[2]
            self.assertEqual((auth["psu_type"], auth["redirect_url"]), ("business", "http://testserver/loyers/releve-de-banque/retour-banque/"))
            etat = SynchroBancaire.objects.get().etat
            r = self.client.get(f"/loyers/releve-de-banque/retour-banque/?code=c1&state={etat}", follow=True)
        s = SynchroBancaire.objects.get()
        self.assertTrue(s.connecte)
        self.assertEqual(s.compte_uid, "uid-1")  # l'IBAN correspond
        self.assertContains(r, "1 nouvelle(s)")
        l = LigneReleve.objects.get()
        self.assertEqual((l.libelle, l.montant, l.releve.format), ("VIR LOYER NOVEMBRE", D("840.00"), "API"))

    def test_plusieurs_comptes_sans_iban_on_choisit(self):
        self.compte.iban = ""
        self.compte.save()
        SynchroBancaire.objects.create(compte=self.compte, banque="CE", etat="e1")
        api = FausseApi([], comptes=[{"uid": "u1", "name": "Perso"}, {"uid": "u2", "name": "SCI"}])
        with mock.patch.object(enable_banking, "appel", api):
            r = self.client.get("/loyers/releve-de-banque/retour-banque/?code=c1&state=e1", follow=True)
            self.assertContains(r, "Choisir et synchroniser")
            self.client.post(f"/loyers/releve-de-banque/{self.compte.pk}/synchro/", {"action": "choisir", "uid": "u2"})
        self.assertEqual(SynchroBancaire.objects.get().compte_uid, "u2")

    def test_retour_inconnu_ou_refus(self):
        r = self.client.get("/loyers/releve-de-banque/retour-banque/?code=c1&state=inconnu", follow=True)
        self.assertContains(r, "non reconnu")
        SynchroBancaire.objects.create(compte=self.compte, banque="CE", etat="e1")
        r = self.client.get("/loyers/releve-de-banque/retour-banque/?state=e1&error=access_denied", follow=True)
        self.assertContains(r, "Accord refusé")

    def test_accord_expire_propose_renouveler(self):
        s = self.connecter()
        s.valide_jusqu = timezone.now() - timedelta(days=1)
        s.save()
        with mock.patch.object(enable_banking, "appel", FausseApi()):
            r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}")
        self.assertContains(r, "a pris fin le")
        self.assertContains(r, "Renouveler l'accord")


class SansDoublonTests(SynchroBase):
    def test_ligne_deja_importee_par_fichier_pas_reprise(self):
        ofx = ("OFXHEADER:100\n<OFX><BANKTRANLIST><STMTTRN><DTPOSTED>20261105<TRNAMT>840.00<NAME>VIR SEPA DURAND JEAN</STMTTRN>"
               "</BANKTRANLIST></OFX>")
        rapprochement.importer(self.compte, "nov.ofx", ofx.encode())
        s = self.connecter()
        api = FausseApi([operation("840.00", "2026-11-05", "LOYER NOVEMBRE", nom="DURAND JEAN"),
                         operation("30.00", "2026-11-09", "FRAIS", sens="DBIT")])
        with mock.patch.object(enable_banking, "appel", api):
            self.client.post(f"/loyers/releve-de-banque/{self.compte.pk}/synchro/", {"action": "synchroniser", "depuis": "2026-11-01"})
            self.client.post(f"/loyers/releve-de-banque/{self.compte.pk}/synchro/", {"action": "synchroniser"})  # 2e fois : rien de neuf
        self.assertEqual(LigneReleve.objects.count(), 2)
        self.assertEqual(ImportReleve.objects.filter(format="API").order_by("pk").last().nb_nouvelles, 0)
        self.assertEqual(api.appels[0][3]["date_from"], "2026-11-01")
        self.assertEqual(api.appels[-2][3]["date_from"], "2026-11-02")  # une semaine avant la dernière ligne reçue
        s.refresh_from_db()
        self.assertIsNotNone(s.derniere_synchro)

    def test_fichier_importe_apres_la_synchro_pas_de_doublon(self):
        rapprochement.ajouter_lignes(self.compte, "Synchro", Releve("API", [Ligne(date(2026, 11, 5), "LOYER NOVEMBRE", D("840.00"))]))
        csv = "Date;Libellé;Montant\n05/11/2026;VIR SEPA DURAND;840,00\n05/11/2026;VIR SEPA MARTIN;840,00\n"
        imp, _ = rapprochement.importer(self.compte, "nov.csv", csv.encode())
        self.assertEqual(imp.nb_nouvelles, 1)  # deux virements de 840 € le même jour : un seul était déjà là
        self.assertEqual(LigneReleve.objects.count(), 2)

    def test_annee_verrouillee_non_ajoutee(self):
        ExerciceBancaire.objects.create(compte=self.compte, annee=2025, verrouille=True)
        imp, _ = rapprochement.ajouter_lignes(self.compte, "Synchro", Releve("API", [Ligne(date(2025, 12, 30), "X", D("-5")),
                                                                                      Ligne(date(2026, 1, 2), "Y", D("-6"))]))
        self.assertEqual((imp.nb_nouvelles, dict(imp.ecartees)), (1, {2025: 1}))

    def test_tache_quotidienne(self):
        self.connecter()
        with mock.patch.object(enable_banking, "appel", FausseApi([operation("12.00", il_y_a(0), "PRLV ASSURANCE", sens="DBIT")])):
            call_command("synchroniser_banques", stdout=mock.MagicMock())
        self.assertEqual(LigneReleve.objects.get().montant, D("-12.00"))


class AlerteAccordTests(SynchroBase):
    def titres(self, jour):
        from .rappels import a_faire

        return [(i["titre"], i["url"], i["important"]) for i in a_faire(jour) if i["categorie"] == "Banque"]

    def test_alerte_14_jours_avant_la_fin_de_l_accord(self):
        s = self.connecter()
        fin = timezone.localtime(s.valide_jusqu).date()
        self.assertEqual(self.titres(fin - timedelta(days=15)), [])  # trop tôt
        titre, url, important = self.titres(fin - timedelta(days=14))[0]
        self.assertEqual(titre, f"Renouveler l'accord avec la banque avant le {fin:%d/%m/%Y}")
        self.assertEqual(url, f"/loyers/releve-de-banque/?compte={self.compte.pk}#synchro")
        self.assertTrue(important)  # toujours affichée sur l'accueil, quels que soient les types choisis
        self.assertIn("terminé", self.titres(fin + timedelta(days=3))[0][0])

    def test_pas_d_alerte_si_arrete_ou_renouvele(self):
        s = self.connecter()
        fin = timezone.localtime(s.valide_jusqu).date()
        s.valide_jusqu = s.valide_jusqu + timedelta(days=180)
        s.save()
        self.assertEqual(self.titres(fin), [])
        s.session_id = ""
        s.save()
        self.assertEqual(self.titres(fin + timedelta(days=200)), [])

    def test_sur_le_tableau_de_bord(self):
        s = self.connecter()
        s.valide_jusqu = timezone.now() + timedelta(days=5)
        s.save()
        self.assertContains(self.client.get("/admin/"), "Renouveler l&#x27;accord avec la banque")


class TacheDuSoirTests(SynchroBase):
    def test_accord_expire_saute_et_erreur_n_arrete_pas_les_autres(self):
        from .models import CompteBancaire

        expire = self.connecter()
        expire.valide_jusqu = timezone.now() - timedelta(days=1)
        expire.save()
        autres = []
        for nom in ("Compte A", "Compte B"):
            c = CompteBancaire.objects.create(proprietaire=self.proprio, nom=nom, mode=CompteBancaire.Mode.RELEVE)
            autres.append(SynchroBancaire.objects.create(compte=c, banque="CE", session_id="s", compte_uid=nom,
                                                         valide_jusqu=timezone.now() + timedelta(days=50)))
        api = FausseApi([operation("12.00", il_y_a(0), "PRLV", sens="DBIT")])

        def appel(acces, methode, chemin, **kw):
            if "Compte A" in chemin:
                raise ValueError("réponse illisible")
            return api(acces, methode, chemin, **kw)

        sortie = mock.MagicMock()
        with mock.patch.object(enable_banking, "appel", appel):
            call_command("synchroniser_banques", stdout=sortie)
        texte = " ".join(str(c.args[0]) for c in sortie.write.call_args_list)
        self.assertIn("terminé, à renouveler", texte)
        self.assertIn("Compte A : erreur inattendue", texte)
        self.assertEqual(LigneReleve.objects.filter(compte=autres[1].compte).count(), 1)  # B synchronisé malgré A
        self.assertFalse(LigneReleve.objects.filter(compte=expire.compte).exists())


class HistoriqueDepuisJanvierTests(SynchroBase):
    """Lignes manquantes depuis le 1er janvier (SCI ALFAB, Crédit Mutuel) : la 1re synchro ne prenait que 90 jours, et
    passé l'heure qui suit l'accord beaucoup de banques ne rendent plus que 90 jours."""

    def transactions(self, api):
        return [a[3] for a in api.appels if a[1].endswith("/transactions")]

    def test_retour_de_la_banque_remonte_au_1er_janvier(self):
        from .views.synchro_banque import debut_annee

        SynchroBancaire.objects.create(compte=self.compte, banque="Credit Mutuel", etat="e1")
        jan = debut_annee()
        api = FausseApi([operation("-1693.91", (jan - timedelta(days=3)).isoformat(), "ECH PRET", sens="DBIT"),
                         operation("650.00", (jan + timedelta(days=4)).isoformat(), "VIR LOYER JANVIER")])
        with mock.patch.object(enable_banking, "appel", api):
            self.client.get("/loyers/releve-de-banque/retour-banque/?code=c1&state=e1", follow=True)
        params = self.transactions(api)[0]
        self.assertEqual((params["date_from"], params.get("strategy")), (jan.isoformat(), "longest"))
        self.assertEqual(list(LigneReleve.objects.values_list("libelle", flat=True)), ["VIR LOYER JANVIER"])  # rien avant le 1/1

    def test_redonner_l_accord_reprend_depuis_janvier_sans_doublon(self):
        from .views.synchro_banque import debut_annee

        s = self.connecter()
        jan = debut_annee()
        recente = timezone.localdate() - timedelta(days=10)
        rapprochement.ajouter_lignes(self.compte, "Synchro", Releve("API", [Ligne(recente, "LOYER", D("650.00"))]))
        s.etat = "e2"
        s.save()
        api = FausseApi([operation("650.00", (jan + timedelta(days=4)).isoformat(), "VIR LOYER JANVIER"),
                         operation("650.00", recente.isoformat(), "VIR LOYER RECENT")])
        with mock.patch.object(enable_banking, "appel", api):
            self.client.get("/loyers/releve-de-banque/retour-banque/?code=c1&state=e2", follow=True)
        self.assertEqual(self.transactions(api)[0]["date_from"], jan.isoformat())
        self.assertEqual(LigneReleve.objects.count(), 2)  # janvier ajouté, la ligne récente pas en double

    def test_banque_limitee_a_90_jours_message_clair(self):
        self.connecter()
        jour = timezone.localdate() - timedelta(days=60)
        api = FausseApi([operation("650.00", jour.isoformat(), "VIR LOYER")])
        depuis = timezone.localdate() - timedelta(days=200)
        with mock.patch.object(enable_banking, "appel", api):
            r = self.client.post(f"/loyers/releve-de-banque/{self.compte.pk}/synchro/",
                                 {"action": "synchroniser", "depuis": depuis.isoformat()}, follow=True)
        self.assertEqual(self.transactions(api)[0].get("strategy"), "longest")  # pas d'erreur WRONG_TRANSACTIONS_PERIOD
        self.assertContains(r, f"la banque a rendu à partir du {jour:%d/%m/%Y} seulement")
        self.assertContains(r, "Redonner l")
        self.assertIn("seulement", SynchroBancaire.objects.get().dernier_message)

    def test_synchro_courante_sans_strategie_ni_message(self):
        self.connecter()
        hier = timezone.localdate() - timedelta(days=1)
        rapprochement.ajouter_lignes(self.compte, "Synchro", Releve("API", [Ligne(hier, "X", D("-5"))]))
        api = FausseApi([operation("12.00", hier.isoformat(), "PRLV", sens="DBIT")])
        with mock.patch.object(enable_banking, "appel", api):
            r = self.client.post(f"/loyers/releve-de-banque/{self.compte.pk}/synchro/", {"action": "synchroniser"}, follow=True)
        self.assertNotIn("strategy", self.transactions(api)[0])
        self.assertNotContains(r, "la banque a rendu")

    def test_page_vide_avec_cle_de_suite_on_continue(self):
        s = self.connecter()
        jour = (timezone.localdate() - timedelta(days=5)).isoformat()
        pages = [{"transactions": [], "continuation_key": "k1"},
                 {"transactions": [operation("10.00", jour, "A")], "continuation_key": "k2"},
                 {"transactions": [operation("20.00", jour, "B")], "continuation_key": None}]

        def appel(acces, methode, chemin, **kw):
            if chemin.endswith("/transactions"):
                return pages.pop(0)
            return {}

        with mock.patch.object(enable_banking, "appel", appel):
            lu = enable_banking.recuperer(AccesBanque.actuel(), s, timezone.localdate() - timedelta(days=30))
        self.assertEqual([l.libelle for l in lu.lignes], ["A", "B"])

    def test_bouton_redonner_l_accord_toujours_visible(self):
        self.connecter()
        with mock.patch.object(enable_banking, "appel", FausseApi()):
            r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}")
        self.assertContains(r, "Redonner l'accord")
        self.assertContains(r, "repris depuis le 1er janvier")


class ReleveAllegeTests(SynchroBase):
    """Relevé de banque allégé (2026-12-14) : synchro dans une fenêtre du menu « Réglages du compte », date de
    dernière synchronisation près du solde, aide des formats en « ? », bouton Aide, textes et blocs retirés."""

    def page(self):
        return self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}")

    def test_synchro_dans_une_fenetre_du_menu_reglages(self):
        self.connecter()
        r = self.page()
        self.assertContains(r, '<dialog class="bq-fenetre bq-synchro" id="synchro"')
        self.assertContains(r, 'data-fenetre="synchro"')
        self.assertContains(r, "Réglages du compte ▾")
        self.assertContains(r, 'value="synchroniser"')  # le bouton est toujours là, dans la fenêtre

    def test_date_de_derniere_synchro_pres_du_solde(self):
        s = self.connecter()
        s.derniere_synchro = timezone.make_aware(timezone.datetime(2026, 12, 14, 9, 30))
        s.save()
        self.assertContains(self.page(), "🔄 Synchronisé le 14/12/2026 à 09:30")

    def test_sans_synchro_date_du_dernier_import(self):
        self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}", {"action": "importer", "fichier": SimpleUploadedFile(
            "releve.csv", "Date;Libellé;Montant\n02/11/2026;VIR TEST;10,00\n".encode())})
        r = self.page()
        self.assertContains(r, f"Dernier import le {timezone.localdate():%d/%m/%Y}")
        self.assertNotContains(r, "Derniers imports")

    def test_textes_retires_et_aide(self):
        r = self.page()
        self.assertContains(r, 'id="aide-releve"')  # les consignes sont dans la fenêtre Aide
        self.assertContains(r, '<p class="bq-regle">OFX (le plus fiable)')  # formats rappelés dans la fenêtre Importer
        self.assertNotContains(r, '<p class="bq-intro">Importez')
        self.assertNotContains(r, "à recevoir et à payer")

    def test_importer_dans_une_fenetre(self):
        r = self.page()
        self.assertContains(r, 'data-fenetre="importer-releve" title="OFX, CSV, CAMT.053 ou PDF de la banque (les formats sont rappelés dans la fenêtre)">📥 Importer</button>')
        self.assertContains(r, '<dialog class="bq-fenetre" id="importer-releve"')
        self.assertNotContains(r, '<form method="post" enctype="multipart/form-data" class="bq-carte">')  # plus de bloc sur la page

    def test_fenetres_choisir_toujours_preparees(self):
        # les tuiles « C'est… » des fenêtres Choisir sont construites pour toutes les fenêtres du relevé (régression PR 278)
        self.assertContains(self.page(), 'document.querySelectorAll("dialog.bq-fenetre").forEach(function (d) {')
