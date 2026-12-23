"""Locataire société : fiche (dénomination, SIREN, RCS, siège, représentant légal), lien de candidature en 2 étapes,
quittance au nom de la société avec la mention d'exonération de TVA, champs des modèles Word."""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase

from .champs import valeurs
from .models import Bail, Bien, Candidature, Echeance, Locataire, Lot, Paiement, Proprietaire


def societe(**autres):
    return Locataire.objects.create(
        type_personne="societe", denomination="DUPONT CONSEIL", forme_juridique="SARL", siren="123456789",
        rcs="RCS Lyon 123 456 789", siege_rue="5 place Bellecour", siege_code_postal="69002", siege_ville="Lyon",
        civilite="M.", prenom="Jean", nom="Dupont", representant_qualite="gérant", **autres)


class LocataireSocieteTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI ALFAB (SCI à l'IR)", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="Apt 1")
        self.client.force_login(User.objects.create_superuser("admin", "a@example.com", "x"))

    def test_nom_et_identite(self):
        s = societe()
        self.assertEqual(str(s), "DUPONT CONSEIL")
        self.assertEqual(s.representant, "Monsieur Jean DUPONT, gérant")
        self.assertEqual(s.identite_societe, "la société DUPONT CONSEIL, SARL, immatriculée sous le n° RCS Lyon 123 456 789, "
                                             "dont le siège social est 5 place Bellecour, 69002 Lyon, "
                                             "représentée par Monsieur Jean DUPONT, gérant")
        self.assertEqual(s.adresse_courrier, "5 place Bellecour, 69002 Lyon")
        s.rcs = ""
        self.assertEqual(s.rcs_texte, "SIREN 123 456 789")
        particulier = Locataire.objects.create(civilite="Mme", prenom="Léa", nom="Martin")
        self.assertEqual(str(particulier), "Mme Léa Martin")
        self.assertFalse(particulier.est_societe)

    def test_fiche_admin_controle_siren(self):
        base = {"nom": "Dupont", "prenom": "Jean", "documents-TOTAL_FORMS": "0", "documents-INITIAL_FORMS": "0",
                "garants-TOTAL_FORMS": "0", "garants-INITIAL_FORMS": "0"}
        page = self.client.get("/admin/patrimoine/locataire/add/").content.decode()
        self.assertIn('name="type_personne"', page)
        self.assertIn("type_locataire.js", page)
        r = self.client.post("/admin/patrimoine/locataire/add/", {**base, "type_personne": "societe", "siren": "1234"})
        self.assertContains(r, "Le SIREN compte 9 chiffres.")
        self.assertContains(r, "Ce champ est obligatoire pour une société.")
        r = self.client.post("/admin/patrimoine/locataire/add/", {**base, "type_personne": "societe", "siren": "123 456 789",
                                                                  "denomination": "DUPONT CONSEIL"})
        self.assertEqual(r.status_code, 302)
        loc = Locataire.objects.get()
        self.assertEqual((str(loc), loc.siren_formate), ("DUPONT CONSEIL", "123 456 789"))
        # particulier : rien de coché, aucun champ société demandé
        r = self.client.post("/admin/patrimoine/locataire/add/", {**base, "nom": "Martin"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Locataire.objects.get(nom="Martin").type_personne, "particulier")
        self.assertContains(self.client.get(f"/admin/patrimoine/locataire/{loc.pk}/change/"), "représentée par Jean DUPONT")

    def test_quittance_au_nom_de_la_societe(self):
        from .views.loyers import pdf_echeance

        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2026, 9, 1), loyer_hc=Decimal("600"),
                                   charges=Decimal("50"))
        bail.locataires.add(societe())
        Echeance.generer_pour_mois(date(2026, 10, 1))
        e = Echeance.objects.get()
        Paiement.recu(echeance=e, date=date(2026, 10, 5), montant=e.total)
        e.refresh_from_db()
        with mock.patch("patrimoine.views.loyers.HTML") as html:
            html.return_value.write_pdf.return_value = b"%PDF"
            pdf_echeance(e)
        texte = html.call_args.kwargs["string"]
        self.assertIn("QUITTANCE DE LOYER", texte)
        self.assertIn("<strong>DUPONT CONSEIL</strong>", texte)
        self.assertIn("SARL – RCS Lyon 123 456 789", texte)
        self.assertIn("Représentée par Monsieur Jean DUPONT, gérant", texte)
        self.assertIn("Siège : 5 place Bellecour, 69002 Lyon", texte)
        self.assertIn("exonérés de TVA (article 261 D", texte)
        self.assertIn("déclare avoir reçu\n    de DUPONT CONSEIL", texte)
        # particulier : ni bloc société ni mention de TVA
        bail.locataires.set([Locataire.objects.create(nom="Martin")])
        with mock.patch("patrimoine.views.loyers.HTML") as html:
            html.return_value.write_pdf.return_value = b"%PDF"
            pdf_echeance(e)
        self.assertNotIn("261 D", html.call_args.kwargs["string"])

    def test_champs_word(self):
        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2026, 9, 1), loyer_hc=600, charges=50)
        bail.locataires.add(societe())
        v = valeurs(bail)
        self.assertEqual(v["Locataires"], "la société DUPONT CONSEIL")
        self.assertTrue(v["Locataires_identite"].startswith("la société DUPONT CONSEIL, SARL"))
        self.assertEqual((v["Locataire_société"], v["Locataire_particulier"], v["SIREN_Loc"], v["Représentant_Loc"]),
                         ("Oui", "", "123 456 789", "Monsieur Jean DUPONT, gérant"))
        bail.locataires.set([Locataire.objects.create(civilite="Mme", prenom="Léa", nom="Martin")])
        v = valeurs(bail)
        self.assertEqual((v["Locataires"], v["Locataire_société"], v["Dénomination_Loc"]), ("Madame Léa MARTIN", "", ""))

    def test_candidature_societe_deux_etapes(self):
        c = Candidature.objects.create(lot=self.lot, type_garantie="garant")
        url = f"/candidature/{c.jeton}/"
        self.client.logout()
        page = self.client.get(url).content.decode()
        self.assertIn('value="societe"', page)
        self.assertIn('name="denomination"', page)
        self.assertIn('class="bloc-societe"', page)  # pièces Kbis / bilans montrées seulement pour une société
        base = {"type_personne": "societe", "prenom": "Jean", "nom": "Dupont", "email": "jean@dupont.fr", "telephone": "0600000000",
                "type_garantie": "garant", "garant_lien": "dirigeant", "garant_revenus": "5000", "garant_profession": "Gérant",
                "consentement": "on"}
        r = self.client.post(url, base)
        self.assertContains(r, "Ce champ est obligatoire pour une société.")
        r = self.client.post(url, {**base, "denomination": "DUPONT CONSEIL", "forme_juridique": "SARL", "siren": "123456789",
                                   "representant_qualite": "gérant"})
        self.assertContains(r, "Merci")  # pas de situation professionnelle ni de revenus personnels demandés
        c.refresh_from_db()
        self.assertEqual((c.type_personne, c.denomination, c.statut), ("societe", "DUPONT CONSEIL", "recue"))
        self.assertEqual(str(c), f"DUPONT CONSEIL – {self.lot}")
        # Visale refusée à une société
        v = Candidature.objects.create(lot=self.lot)
        r = self.client.post(f"/candidature/{v.jeton}/", {**base, "type_garantie": "visale", "denomination": "X", "siren": "123456789",
                                                          "representant_qualite": "gérant"})
        self.assertContains(r, "Visale n&#x27;est pas ouverte aux sociétés")
        # 2e étape : la société et son siège, pas de naissance ni d'adresse personnelle du représentant
        c.statut = Candidature.Statut.RETENUE
        c.save()
        page = self.client.get(f"{url}bail/").content.decode()
        self.assertIn("La société locataire", page)
        self.assertIn('name="siege_rue"', page)
        self.assertNotIn('name="date_naissance"', page)
        self.assertNotIn('id="deuxieme-titulaire"', page)
        donnees = {"denomination": "DUPONT CONSEIL", "forme_juridique": "SARL", "siren": "123456789", "rcs": "RCS Lyon 123 456 789",
                   "siege_rue": "5 place Bellecour", "siege_code_postal": "69002", "siege_ville": "Lyon", "representant_qualite": "gérant",
                   "prenom": "Jean", "nom": "Dupont", "email": "jean@dupont.fr", "telephone": "0600000000",
                   "cotitulaires-TOTAL_FORMS": "1", "cotitulaires-INITIAL_FORMS": "0",
                   "garants-TOTAL_FORMS": "2", "garants-INITIAL_FORMS": "0",
                   "garants-0-civilite": "M.", "garants-0-prenom": "Jean", "garants-0-nom": "Dupont", "garants-0-date_naissance": "1970-01-02",
                   "garants-0-lieu_naissance": "Lyon", "garants-0-adresse_rue": "8 rue", "garants-0-code_postal": "69003",
                   "garants-0-ville": "Lyon", "garants-0-email": "perso@dupont.fr", "garants-0-telephone": "0611111111",
                   "garants-0-lien": "dirigeant", "garants-0-profession": "Gérant", "garants-0-revenus_mensuels": "5000",
                   "garants-0-piece_identite_numero": "AB123"}
        from django.core.files.uploadedfile import SimpleUploadedFile
        import tempfile
        from django.test import override_settings

        with tempfile.TemporaryDirectory() as prive, override_settings(PRIVE_ROOT=prive, MEDIA_ROOT=prive):
            r = self.client.post(f"{url}bail/", {**donnees, "garants-0-piece_identite_fichier": SimpleUploadedFile("cni.pdf", b"%PDF")})
            import re
            self.assertEqual(re.findall(r'class="erreur">([^<]+)', r.content.decode()), [])
            self.assertContains(r, "dossier de bail")
            c.refresh_from_db()
            self.assertEqual((c.siege_ville, c.rcs), ("Lyon", "RCS Lyon 123 456 789"))
            loc = c.creer_locataire()
        self.assertEqual((str(loc), loc.est_societe, loc.siren, loc.siege_complet, loc.adresse_actuelle),
                         ("DUPONT CONSEIL", True, "123456789", "5 place Bellecour, 69002 Lyon", ""))
        self.assertEqual(loc.representant, "Jean DUPONT, gérant")
        self.assertEqual(loc.garants.count(), 1)


class BailSocieteTests(TestCase):
    """Bail d'habitation à une société : modèle Word du Code civil proposé à la place des baux nu / meublé."""

    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="T2")
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.MEUBLE, date_debut=date(2027, 1, 1), loyer_hc=800, charges=50,
                                        depot_garantie=1600, occupant="Paul MARTIN", preavis_bailleur_mois=3, preavis_locataire_mois=1)

    def test_modele_propose_selon_le_locataire(self):
        from .models import ModeleDocument

        societe_ = ModeleDocument(type="bail_societe")
        meuble = ModeleDocument(type="bail_meuble")
        self.bail.locataires.add(Locataire.objects.create(nom="Martin"))
        self.assertEqual((societe_.convient(self.bail), meuble.convient(self.bail)), (False, True))
        self.bail.locataires.set([societe()])
        self.assertEqual((societe_.convient(self.bail), meuble.convient(self.bail)), (True, False))
        self.bail.type = Bail.Type.PARKING
        self.assertFalse(societe_.convient(self.bail))

    def test_word_rempli(self):
        import io
        import re
        import zipfile

        from .word import remplir_docx

        self.bail.locataires.add(societe())
        xml = zipfile.ZipFile(io.BytesIO(remplir_docx("bail_societe.docx", valeurs(self.bail)))).read("word/document.xml").decode()
        t = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml))
        self.assertNotIn("{", t)
        self.assertIn("CONTRAT DE LOCATION D'UN LOGEMENT À UNE SOCIÉTÉ", t)
        self.assertIn("la société DUPONT CONSEIL, SARL", t)
        self.assertIn("Occupant désigné à la signature du présent contrat : Paul MARTIN.", t)
        self.assertIn("à tout moment, moyennant un mois de préavis", t)
        self.assertIn("moyennant trois mois de préavis avant ce terme", t)
        self.assertIn("inventaire annexé", t)  # meublé
        self.assertIn("5 place Bellecour, 69002 Lyon", t)

    def test_fiche_bail_bloc_locataire_societe(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@example.com", "x"))
        self.bail.locataires.add(Locataire.objects.create(nom="Martin"))
        page = self.client.get(f"/admin/patrimoine/bail/{self.bail.pk}/change/").content.decode()
        self.assertNotIn('name="occupant"', page)
        self.bail.locataires.set([societe()])
        page = self.client.get(f"/admin/patrimoine/bail/{self.bail.pk}/change/").content.decode()
        self.assertIn('name="occupant"', page)
        self.assertIn("Locataire société", page)
