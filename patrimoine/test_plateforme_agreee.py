"""Réception des factures électroniques par la plateforme agréée Super PDP : réglage, relève, rangement, doublons."""
import tempfile
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from . import plateforme_agreee as pa
from .models import Bien, ConnexionPlateforme, FactureRecue, PieceComptable, Proprietaire
from .test_factures_electroniques import cii, facturx, ubl


def ubl_pour(siren_adresse, numero="EDF-0930"):
    """UBL adressé à l'acheteur par son adresse électronique (EndpointID, schéma 0225)."""
    acheteur = (f'<cac:AccountingCustomerParty><cac:Party><cbc:EndpointID schemeID="0225">{siren_adresse}</cbc:EndpointID>'
                '<cac:PartyName><cbc:Name>Acheteur</cbc:Name></cac:PartyName></cac:Party></cac:AccountingCustomerParty>')
    return ubl(numero=numero).replace(b"<cac:TaxTotal>", acheteur.encode() + b"<cac:TaxTotal>", 1)


def cii_pour(siren_adresse, numero="F-2026-041"):
    return cii(numero=numero).replace(
        b"<ram:BuyerTradeParty><ram:Name>SCI X</ram:Name></ram:BuyerTradeParty>",
        f'<ram:BuyerTradeParty><ram:Name>X</ram:Name><ram:URIUniversalCommunication><ram:URIID schemeID="0225">{siren_adresse}'
        '</ram:URIID></ram:URIUniversalCommunication></ram:BuyerTradeParty>'.encode(), 1)


class Reponse:
    def __init__(self, status=200, json=None, content=None):
        self.status_code, self._json = status, json
        self.content = content if content is not None else (b"{}" if json is not None else b"")
        self.ok = status < 400

    def json(self):
        if self._json is None:
            raise ValueError
        return self._json


class FauxSuperPDP:
    """Faux serveur : factures reçues {id: octets}, jetons et statuts envoyés notés."""

    def __init__(self, factures, page=100, secret="s3cret"):
        self.factures, self.page, self.secret = factures, page, secret
        self.jetons, self.statuts, self.appels = 0, [], []
        self.evenements = []  # [{id, invoice_id, status_code, created_at}]

    def ajouter_evenement(self, invoice_id, code, le="2026-12-24T09:00:00+00:00"):
        ev = {"id": len(self.evenements) + 1, "invoice_id": invoice_id, "status_code": code, "created_at": le}
        self.evenements.append(ev)
        return ev

    def post(self, url, data=None, timeout=None):
        assert url == pa.URL_JETON
        if data["client_secret"] != self.secret:
            return Reponse(401, {"error": "invalid_client"})
        self.jetons += 1
        return Reponse(200, {"access_token": f"jeton-{self.jetons}", "expires_in": 1800})

    def request(self, methode, url, params=None, json=None, headers=None, timeout=None):
        assert headers["Authorization"].startswith("Bearer jeton-")
        chemin = url[len(pa.PREFIXE) + 1:]
        self.appels.append((methode, chemin, params))
        if chemin == "companies/me":
            return Reponse(200, {"formal_name": "SCI TEST", "number": "123456789"})
        if chemin == "invoices":
            ids = sorted(self.factures)
            if params.get("starting_after_id"):
                ids = [i for i in ids if i > int(params["starting_after_id"])]
            morceau = ids[:self.page]
            return Reponse(200, {"data": [{"id": i, "direction": "in"} for i in morceau], "has_more": len(ids) > self.page})
        if chemin.endswith("/download"):
            return Reponse(200, content=self.factures[int(chemin.split("/")[1])])
        if chemin == "invoice_events" and methode == "GET":
            evs = [e for e in self.evenements if e["id"] > int(params.get("starting_after_id") or 0)]
            return Reponse(200, {"data": evs[:params["limit"]], "has_more": len(evs) > params["limit"]})
        if chemin == "invoice_events":
            self.statuts.append((json["invoice_id"], json["status_code"]))
            self.dernier_post = json
            return Reponse(201, self.ajouter_evenement(json["invoice_id"], json["status_code"],
                                                       le="2026-12-24T08:00:00+00:00"))
        return Reponse(404, {"message": "inconnu"})


class PlateformeAgreeeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.prive = tempfile.TemporaryDirectory()
        self.reglage = override_settings(PRIVE_ROOT=self.prive.name)
        self.reglage.enable()
        self.sci = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR, siret="12345678900011")
        self.immeuble = Bien.objects.create(proprietaire=self.sci, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.connexion = ConnexionPlateforme.objects.create(proprietaire=self.sci, client_id="id", client_secret="s3cret")

    def tearDown(self):
        self.reglage.disable()
        self.prive.cleanup()

    def relever(self, faux, connexion=None):
        with mock.patch.object(pa, "_requests", return_value=faux):
            return pa.relever(connexion or self.connexion)

    def test_un_seul_bien_facture_rangee_a_classer_et_prise_en_charge(self):
        faux = FauxSuperPDP({1: facturx(cii()), 2: ubl()})
        bilan = self.relever(faux)
        self.assertEqual(bilan, {"nouvelles": 2, "rangees": 2, "a_ranger": 0, "illisibles": 0, "statuts": 0})
        pieces = {p.numero_facture: p for p in PieceComptable.objects.all()}
        self.assertEqual(set(pieces), {"F-2026-041", "EDF-0930"})
        self.assertTrue(all(p.bien == self.immeuble and p.preremplie for p in pieces.values()))
        self.assertEqual(pieces["F-2026-041"].format_electronique, "facturx")
        self.assertIn("Reçue par Super PDP", pieces["EDF-0930"].notes)
        self.assertEqual(sorted(faux.statuts), [(1, "fr:204"), (2, "fr:204")])
        self.assertTrue(all(r.etat == FactureRecue.Etat.RANGEE and r.prise_en_charge for r in FactureRecue.objects.all()))
        self.assertIsNotNone(ConnexionPlateforme.objects.get().derniere_releve)

    def test_deuxieme_releve_ne_recree_rien(self):
        faux = FauxSuperPDP({1: ubl()})
        self.relever(faux)
        faux.factures[2] = cii()
        bilan = self.relever(faux)
        self.assertEqual(bilan["nouvelles"], 1)
        self.assertEqual(PieceComptable.objects.count(), 2)
        self.assertEqual(FactureRecue.objects.count(), 2)
        self.assertEqual(faux.jetons, 1)  # jeton gardé en cache entre deux relèves

    def test_pagination_avec_curseur(self):
        faux = FauxSuperPDP({i: ubl(numero=f"F-{i}") for i in range(1, 6)}, page=2)
        self.assertEqual(self.relever(faux)["nouvelles"], 5)
        curseurs = [p.get("starting_after_id") for m, c, p in faux.appels if c == "invoices"]
        self.assertEqual(curseurs, [None, 2, 4])

    def test_facture_deja_importee_a_la_main_passe_en_doublon(self):
        PieceComptable.objects.create(bien=self.immeuble, libelle="EDF", fournisseur="EDF", numero_facture="EDF-0930",
                                      siren_fournisseur="552081317", montant=10)
        self.relever(FauxSuperPDP({1: ubl()}))
        recue = FactureRecue.objects.get()
        self.assertEqual(recue.etat, FactureRecue.Etat.DOUBLON)
        self.assertEqual(PieceComptable.objects.count(), 1)

    def test_plusieurs_biens_bien_du_fournisseur_sinon_a_ranger(self):
        studio = Bien.objects.create(proprietaire=self.sci, nom="Studio", adresse="2 rue", code_postal="69000", ville="Lyon")
        bilan = self.relever(FauxSuperPDP({1: ubl()}))
        self.assertEqual(bilan["a_ranger"], 1)
        self.assertEqual(PieceComptable.objects.count(), 0)
        recue = FactureRecue.objects.get()
        self.assertEqual((recue.etat, recue.numero, recue.fournisseur), (FactureRecue.Etat.A_RANGER, "EDF-0930", recue.fournisseur))
        # rangée à la main : la facture suivante du même fournisseur va toute seule dans le même bien
        self.assertIsNotNone(pa.ranger(recue, studio))
        bilan = self.relever(FauxSuperPDP({1: ubl(), 2: ubl(numero="EDF-1030")}))
        self.assertEqual(bilan["rangees"], 1)
        self.assertEqual(PieceComptable.objects.get(numero_facture="EDF-1030").bien, studio)

    def test_fichier_illisible_note_sans_bloquer(self):
        bilan = self.relever(FauxSuperPDP({1: b"%PDF-1.4 pas une facture", 2: ubl()}))
        self.assertEqual((bilan["illisibles"], bilan["rangees"]), (1, 1))
        self.assertEqual(FactureRecue.objects.get(id_plateforme="1").etat, FactureRecue.Etat.ILLISIBLE)

    def test_secret_refuse_message_clair(self):
        self.connexion.client_secret = "faux"
        self.connexion.save()
        with self.assertRaisesMessage(pa.ErreurPlateforme, "identifiant ou secret refusé"):
            self.relever(FauxSuperPDP({}))

    def test_lecture_siren_adresse_electronique(self):
        from . import factures_electroniques as fe

        self.assertEqual(fe.lire_xml(ubl_pour("987654321_FACTURES"))[1]["siren_acheteur"], "987654321")
        self.assertEqual(fe.lire_xml(cii_pour("987654321"))[1]["siren_acheteur"], "987654321")
        self.assertEqual(fe.lire_xml(ubl())[1]["siren_acheteur"], "")
        self.assertEqual(fe.siren_adresse("987 654 321"), "987654321")
        self.assertEqual(fe.siren_adresse("FR32987654321"), "987654321")
        self.assertEqual(fe.siren_adresse("bonjour@exemple.fr"), "")

    def test_affectation_par_le_siren_du_destinataire(self):
        sarl = Proprietaire.objects.create(nom="H-INVEST", type=Proprietaire.Type.SARL_FAMILLE, siret="98765432100019")
        local = Bien.objects.create(proprietaire=sarl, nom="Local", adresse="3 rue", code_postal="69000", ville="Lyon",
                                    comptabilite="societe")
        Bien.objects.create(proprietaire=self.sci, nom="Studio", adresse="2 rue", code_postal="69000", ville="Lyon")
        # la connexion est celle de la SCI (2 biens), mais la facture est adressée au SIREN de la SARL
        bilan = self.relever(FauxSuperPDP({1: ubl_pour("987654321_FACTURES"), 2: cii_pour("123456789")}))
        self.assertEqual(bilan["rangees"], 1)
        r1, r2 = FactureRecue.objects.get(id_plateforme="1"), FactureRecue.objects.get(id_plateforme="2")
        self.assertEqual((r1.proprietaire, r1.siren_destinataire, r1.piece.bien), (sarl, "987654321", local))
        self.assertEqual((r2.proprietaire, r2.etat), (self.sci, FactureRecue.Etat.A_RANGER))  # SCI : 2 biens, à choisir

    def test_siren_destinataire_inconnu_va_a_la_connexion(self):
        self.relever(FauxSuperPDP({1: ubl_pour("111222333")}))
        recue = FactureRecue.objects.get()
        self.assertEqual((recue.proprietaire, recue.piece.bien), (self.sci, self.immeuble))
        self.assertIn("SIREN destinataire 111222333", recue.message)

    def test_statuts_du_cycle_de_vie(self):
        faux = FauxSuperPDP({1: ubl()})
        faux.ajouter_evenement(1, "fr:202", le="2026-12-23T10:00:00+00:00")
        faux.ajouter_evenement(99, "fr:202")  # facture émise ou inconnue : ignorée
        self.relever(faux)
        recue = FactureRecue.objects.get()
        # 202 Reçue (plateforme) puis 204 Prise en charge (envoyé par Kozilou), sans doublon du 204 relu
        self.assertEqual([h["code"] for h in recue.statuts], ["fr:202", "fr:204"])
        self.assertEqual((recue.statut_code, recue.statut_libelle), ("fr:204", "Prise en charge"))
        faux.ajouter_evenement(1, "fr:212", le="2026-12-30T10:00:00+00:00")
        self.assertEqual(self.relever(faux)["statuts"], 1)
        recue.refresh_from_db()
        self.assertEqual((recue.statut_libelle, recue.statut_couleur), ("Encaissée", "ok"))
        self.assertEqual(ConnexionPlateforme.objects.get().dernier_evenement, "4")

    def test_envoyer_refus_exige_un_motif(self):
        faux = FauxSuperPDP({1: ubl()})
        self.relever(faux)
        recue = FactureRecue.objects.get()
        with mock.patch.object(pa, "_requests", return_value=faux):
            with self.assertRaisesMessage(pa.ErreurPlateforme, "motif"):
                pa.envoyer_statut(recue, 210)
            pa.envoyer_statut(recue, 210, "Montant erroné")
        self.assertEqual(faux.dernier_post, {"invoice_id": 1, "status_code": "fr:210", "reason": "Montant erroné"})
        recue.refresh_from_db()
        self.assertEqual((recue.statut_libelle, recue.statut_couleur), ("Refusée", "rouge"))
        self.assertEqual(recue.historique[0]["motif"], "Montant erroné")

    def test_releve_automatique_une_ligne_par_proprietaire(self):
        with mock.patch.object(pa, "_requests", return_value=FauxSuperPDP({1: ubl()})):
            lignes = pa.relever_tout()
        self.assertEqual(lignes, ["SCI ALFAB : 1 nouvelle facture, 1 rangée dans « À classer »."])


class PagesPlateformeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.prive = tempfile.TemporaryDirectory()
        self.reglage = override_settings(PRIVE_ROOT=self.prive.name)
        self.reglage.enable()
        self.admin = User.objects.create_superuser("admin", "a@example.com", "x")
        self.client.force_login(self.admin)
        self.sci = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR, siret="12345678900011")
        self.b1 = Bien.objects.create(proprietaire=self.sci, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.b2 = Bien.objects.create(proprietaire=self.sci, nom="Studio", adresse="2 rue", code_postal="69000", ville="Lyon")

    def tearDown(self):
        self.reglage.disable()
        self.prive.cleanup()

    def test_reglage_secret_jamais_affiche_et_garde_si_vide(self):
        url = reverse("facture_electronique")
        self.assertContains(self.client.get(url), "https://www.superpdp.tech/app/users/create")
        self.client.post(url, {"action": "enregistrer", "proprietaire": self.sci.pk, "client_id": "id-1",
                               "client_secret": "tres-secret", "environnement": "sandbox", "actif": "1"})
        c = ConnexionPlateforme.objects.get()
        self.assertEqual((c.client_id, c.client_secret, c.actif), ("id-1", "tres-secret", True))
        self.assertNotContains(self.client.get(url), "tres-secret")
        self.client.post(url, {"action": "enregistrer", "proprietaire": self.sci.pk, "client_id": "id-2",
                               "client_secret": "", "environnement": "production"})
        c.refresh_from_db()
        self.assertEqual((c.client_id, c.client_secret, c.environnement, c.actif), ("id-2", "tres-secret", "production", False))

    def test_seules_les_entites_concernees(self):
        Proprietaire.objects.create(nom="Fabien perso", type=Proprietaire.Type.NOM_PROPRE)
        ancien = Proprietaire.objects.create(nom="SCI Ancienne", type=Proprietaire.Type.SCI_IR)
        ConnexionPlateforme.objects.create(proprietaire=ancien, client_id="id", client_secret="s")
        page = self.client.get(reverse("facture_electronique")).content.decode()
        self.assertIn('<h3 style="margin:0 0 6px">SCI ALFAB', page)  # SIRET rempli
        self.assertIn('<h3 style="margin:0 0 6px">SCI Ancienne', page)  # connexion déjà enregistrée
        self.assertNotIn('<h3 style="margin:0 0 6px">Fabien perso', page)
        self.assertIn("sans SIRET sur leur fiche", page)

    def test_tester_affiche_la_societe(self):
        ConnexionPlateforme.objects.create(proprietaire=self.sci, client_id="id", client_secret="s3cret")
        with mock.patch.object(pa, "_requests", return_value=FauxSuperPDP({})):
            r = self.client.post(reverse("facture_electronique"), {"action": "tester", "proprietaire": self.sci.pk}, follow=True)
        self.assertContains(r, "connexion réussie, société « SCI TEST » (SIREN 123456789)")
        self.assertEqual(ConnexionPlateforme.objects.get().siren, "123456789")

    def test_reglage_reserve_aux_administrateurs(self):
        self.client.force_login(User.objects.create_user("compta", "c@example.com", "x"))
        self.assertEqual(self.client.get(reverse("facture_electronique")).status_code, 403)

    def test_ranger_depuis_la_page_et_a_traiter(self):
        c = ConnexionPlateforme.objects.create(proprietaire=self.sci, client_id="id", client_secret="s3cret")
        with mock.patch.object(pa, "_requests", return_value=FauxSuperPDP({7: ubl()})):
            pa.relever(c)
        recue = FactureRecue.objects.get()
        self.assertContains(self.client.get(reverse("a_traiter")), "Factures reçues de la plateforme, bien à choisir · 1")
        page = self.client.get(reverse("factures_recues"))
        self.assertContains(page, "EDF-0930")
        self.assertContains(page, "Studio")
        r = self.client.post(reverse("factures_recues"), {"action": "ranger", "facture": recue.pk, "bien": self.b2.pk}, follow=True)
        self.assertContains(r, "rangée dans Studio")
        self.assertEqual(PieceComptable.objects.get().bien, self.b2)
        self.assertNotContains(self.client.get(reverse("a_traiter")), "bien à choisir · ")

    def test_ignorer(self):
        c = ConnexionPlateforme.objects.create(proprietaire=self.sci, client_id="id", client_secret="s3cret")
        with mock.patch.object(pa, "_requests", return_value=FauxSuperPDP({7: ubl()})):
            pa.relever(c)
        recue = FactureRecue.objects.get()
        self.client.post(reverse("factures_recues"), {"action": "ignorer", "facture": recue.pk})
        recue.refresh_from_db()
        self.assertEqual(recue.etat, FactureRecue.Etat.IGNOREE)
        self.assertEqual(PieceComptable.objects.count(), 0)

    def test_ecran_de_suivi_filtre_et_envoi(self):
        c = ConnexionPlateforme.objects.create(proprietaire=self.sci, client_id="id", client_secret="s3cret")
        faux = FauxSuperPDP({7: ubl(), 8: ubl(numero="EDF-1030")})
        with mock.patch.object(pa, "_requests", return_value=faux):
            pa.relever(c)
            r = self.client.post(reverse("factures_recues"), {"action": "statut", "facture": FactureRecue.objects.get(id_plateforme="8").pk,
                                                              "code": "205", "filtres": "statut=204"}, follow=True)
        self.assertContains(r, "statut « Approuvée » envoyé")
        self.assertEqual(r.redirect_chain[-1][0], reverse("factures_recues") + "?statut=204")
        page = self.client.get(reverse("factures_recues") + "?statut=205").content.decode()
        suivi = page.split('id="suivi"')[1]  # au-dessus : « À ranger », qui garde les deux
        self.assertIn("EDF-1030", suivi)
        self.assertNotIn("EDF-0930", suivi)
        self.assertIn("Prise en charge (1)", suivi)
        self.assertIn("Approuvée (1)", suivi)

    def test_menu(self):
        page = self.client.get(reverse("facture_electronique")).content.decode()
        self.assertIn(reverse("factures_recues"), page)
        self.assertIn("Facture électronique", page)
