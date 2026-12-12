"""Dépôt de garantie reçu sur le relevé avant que le bail soit créé : la ligne attend, puis est proposée sur le bail."""
from datetime import date
from decimal import Decimal as D

from . import rapprochement
from .models import Bail, Locataire, Lot, MouvementDepot, Versement
from .test_banque import Base


class DepotAvantBailTests(Base):
    def setUp(self):
        super().setUp()
        # ancien bail du lot déjà encaissé : ne doit pas « prendre » le nouveau dépôt
        Bail.objects.filter(pk=self.bail.pk).update(depot_garantie=D("800"))
        MouvementDepot.objects.create(bail=self.bail, date=date(2026, 1, 1), montant=D("800"))

    def test_sans_bail_reste_a_choisir_avec_conseil(self):
        l = self.ligne("VIR CAUTION MARTIN APPT", "800.00", jour=date(2026, 12, 2))
        p = self.proposer(l)
        self.assertEqual((p.nature, p.bail, p.certitude), ("depot", None, rapprochement.VERIFIER))
        self.assertIn("Laissez la ligne à traiter", p.pourquoi)

    def test_bail_cree_ensuite_ligne_proposee_et_signalee(self):
        l = self.ligne("VIR CAUTION MARTIN APPT", "800.00", jour=date(2026, 12, 2))
        lot = Lot.objects.create(bien=self.bien, designation="Apt 2e")
        b = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2027, 1, 1), loyer_hc=D("800"), charges=D("0"),
                                jour_echeance=5, depot_garantie=D("800"))
        b.locataires.add(Locataire.objects.create(nom="Martin", prenom="Léa"))
        self.assertEqual(rapprochement.lignes_depot_en_attente(b), [l])
        p = self.proposer(l)
        self.assertEqual((p.nature, p.bail, p.certitude), ("depot", b, rapprochement.SURE))
        rapprochement.appliquer(l, p)
        m = MouvementDepot.objects.get(bail=b)
        self.assertEqual((m.type, m.montant), (MouvementDepot.Type.ENCAISSEMENT, D("800")))
        self.assertFalse(Versement.objects.filter(bail=b).exists())
        self.assertEqual(rapprochement.lignes_depot_en_attente(b), [])  # rattachée : plus signalée

    def test_message_a_la_creation_du_bail(self):
        l = self.ligne("VIR CAUTION MARTIN APPT", "800.00", jour=date(2026, 12, 2))
        lot = Lot.objects.create(bien=self.bien, designation="Apt 2e")
        loc = Locataire.objects.create(nom="Martin", prenom="Léa")
        r = self.client.get("/admin/patrimoine/bail/add/")
        form = r.context["adminform"].form
        data = {}
        for nom, champ in form.fields.items():
            v = form.initial.get(nom, champ.initial)
            if v is None:
                continue
            data[nom] = [x.pk if hasattr(x, "pk") else x for x in v] if isinstance(v, (list, tuple)) else (v() if callable(v) else v)
        for fs in r.context["inline_admin_formsets"]:
            mf = fs.formset.management_form
            for k, champ in mf.fields.items():
                data[f"{mf.prefix}-{k}"] = mf.initial.get(k, 0)
        data.update({"lot": lot.pk, "locataires": [loc.pk], "type": "nu", "date_debut": "2027-01-01", "loyer_hc": "800",
                     "charges": "0", "jour_echeance": "5", "depot_garantie": "800"})
        r = self.client.post("/admin/patrimoine/bail/add/", data, follow=True)
        msgs = [str(m) for m in r.context["messages"]]
        b = Bail.objects.filter(lot=lot).first()
        self.assertIsNotNone(b, msgs or r.context["adminform"].form.errors)
        self.assertTrue(any("ressemble au dépôt de garantie de ce bail" in m and "La rattacher au bail" in m for m in msgs), msgs)
        import re

        lien = re.search(r'href="([^"]+)">La rattacher', next(m for m in msgs if "La rattacher" in m)).group(1).replace("&amp;", "&")
        r = self.client.get(lien)
        self.assertContains(r, "VIR CAUTION MARTIN APPT")
        self.assertContains(r, "Dépôt de garantie encaissé")


class GarantsCandidatSurLeBailTests(Base):
    """« Créer le bail » depuis une candidature : le garant saisi par le candidat (sur la fiche du locataire) arrive sur le bail."""

    def test_garant_du_locataire_rattache_au_bail(self):
        from .models import Garant

        lot = Lot.objects.create(bien=self.bien, designation="Apt 3e")
        loc = Locataire.objects.create(nom="ILEKTI", prenom="Sonia")
        g = Garant.objects.create(locataire=loc, nom="ILEKTI", prenom="Karim", lien="père")
        r = self.client.get(f"/admin/patrimoine/bail/add/?lot={lot.pk}&locataires={loc.pk}")
        self.assertContains(r, "Garant(s) repris du dossier du candidat")
        self.assertContains(r, "Karim ILEKTI (caution de")
        form = r.context["adminform"].form
        data = {}
        for nom, champ in form.fields.items():
            v = form.initial.get(nom, champ.initial)
            if v is None:
                continue
            data[nom] = [x.pk if hasattr(x, "pk") else x for x in v] if isinstance(v, (list, tuple)) else (v() if callable(v) else v)
        for fs in r.context["inline_admin_formsets"]:
            mf = fs.formset.management_form
            for k, champ in mf.fields.items():
                data[f"{mf.prefix}-{k}"] = mf.initial.get(k, 0)
        data.update({"lot": lot.pk, "locataires": [loc.pk], "type": "nu", "date_debut": "2027-01-01", "loyer_hc": "800",
                     "charges": "0", "jour_echeance": "5", "depot_garantie": "800", "actif": "on",
                     "garants-TOTAL_FORMS": "0"})  # bloc pré-rempli retiré : la fiche du dossier est quand même rattachée
        r = self.client.post("/admin/patrimoine/bail/add/", data, follow=True)
        b = Bail.objects.filter(lot=lot).first()
        self.assertIsNotNone(b, r.context["adminform"].form.errors if "adminform" in r.context else "")
        g.refresh_from_db()
        self.assertEqual(g.bail, b)
        self.assertTrue(any("rattaché(s) au bail : Karim ILEKTI" in str(m) for m in r.context["messages"]))
        page = self.client.get(f"/admin/patrimoine/bail/{b.pk}/change/").content.decode()
        self.assertIn('value="Karim"', page)  # visible dans « Garants (cautions) »


class ImporterGarantCandidatureTests(Base):
    """Bail › Garants et documents › « Importer un garant d'une candidature »."""

    def test_importer_garant(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from .models import Candidature, Garant, GarantCandidature

        lot = Lot.objects.create(bien=self.bien, designation="Apt 4e")
        loc = Locataire.objects.create(nom="ILEKTI", prenom="Sonia")
        b = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2027, 1, 1), loyer_hc=D("800"), charges=D("0"), jour_echeance=5)
        b.locataires.add(loc)
        c = Candidature.objects.create(lot=lot, statut="retenue", prenom="Sonia", nom="ILEKTI", locataire=loc, type_garantie="garant")
        GarantCandidature.objects.create(candidature=c, civilite="M.", prenom="Karim", nom="ILEKTI", date_naissance=date(1960, 1, 1),
                                         lieu_naissance="Alger", adresse_rue="12 rue des Lilas", code_postal="69290", ville="Craponne",
                                         email="k@example.com", telephone="0699999999", lien="père", profession="Artisan",
                                         revenus_mensuels=D("3200"), piece_identite_numero="AB123")
        fiche = self.client.get(f"/admin/patrimoine/bail/{b.pk}/change/").content.decode()
        self.assertIn("Importer un garant d'une candidature</a>", fiche)
        url = f"/admin/patrimoine/bail/{b.pk}/importer-garant/"
        page = self.client.get(url).content.decode()
        self.assertIn("Sonia ILEKTI", page)
        self.assertIn("M. Karim ILEKTI (père)", page)
        self.assertIn(">ce bail</span>", page)
        r = self.client.post(url, {"candidature": c.pk}, follow=True)
        g = b.garants.get()
        self.assertEqual((g.prenom, g.lien, g.locataire, g.adresse_complete, g.piece_identite_numero),
                         ("Karim", "père", loc, "12 rue des Lilas\n69290 Craponne", "AB123"))
        self.assertTrue(any("Garant(s) importé(s)" in str(m) for m in r.context["messages"]))
        # une seconde fois : pas de doublon
        r = self.client.post(url, {"candidature": c.pk}, follow=True)
        self.assertEqual(b.garants.count(), 1)
        self.assertTrue(any("déjà sur ce bail" in str(m) for m in r.context["messages"]))
        # garant déjà créé sur la fiche du locataire (sans bail) : rattaché, pas recopié
        b.garants.all().delete()
        orphelin = Garant.objects.create(locataire=loc, nom="ILEKTI", prenom="Karim")
        self.client.post(url, {"candidature": c.pk})
        orphelin.refresh_from_db()
        self.assertEqual((orphelin.bail, Garant.objects.count()), (b, 1))

    def test_seulement_les_garants_de_ce_logement(self):
        from .models import Candidature, Garant, GarantCandidature

        lot, autre_lot = Lot.objects.create(bien=self.bien, designation="Apt 5e"), Lot.objects.create(bien=self.bien, designation="Apt 6e")
        loc = Locataire.objects.create(nom="ILEKTI", prenom="Sonia")
        b = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2027, 1, 1), loyer_hc=D("800"), charges=D("0"), jour_echeance=5)
        b.locataires.add(loc)

        def candidature(lot, nom, locataire=None):
            c = Candidature.objects.create(lot=lot, statut="retenue", prenom="X", nom=nom, locataire=locataire, type_garantie="garant")
            GarantCandidature.objects.create(candidature=c, prenom="G", nom=f"Garant {nom}", date_naissance=date(1960, 1, 1),
                                             lieu_naissance="Lyon", adresse_rue="1 rue", code_postal="69000", ville="Lyon",
                                             piece_identite_numero="1")
            return c

        candidature(lot, "ICI")
        candidature(autre_lot, "AILLEURS")  # candidature d'un autre logement : pas proposée
        loc2 = Locataire.objects.create(nom="VOISIN")
        b2 = Bail.objects.create(lot=autre_lot, type=Bail.Type.NU, date_debut=date(2027, 1, 1), loyer_hc=D("700"), charges=D("0"), jour_echeance=5)
        b2.locataires.add(loc2)
        candidature(lot, "DEJAPRIS", locataire=loc2)  # même logement, mais son garant est déjà sur le bail d'un autre logement
        Garant.objects.create(locataire=loc2, bail=b2, nom="Garant DEJAPRIS", prenom="G")
        page = self.client.get(f"/admin/patrimoine/bail/{b.pk}/importer-garant/").content.decode()
        self.assertIn("Garant ICI", page)
        self.assertNotIn("Garant AILLEURS", page)
        self.assertNotIn("Garant DEJAPRIS", page)


class LocataireGarantiTests(Base):
    """Bloc « Garants (cautions) » du bail : la liste « Locataire garanti » ne montre que les locataires du bail."""

    def test_liste_limitee_aux_locataires_du_bail(self):
        lot = Lot.objects.create(bien=self.bien, designation="Apt 7e")
        loc = Locataire.objects.create(nom="ILEKTI", prenom="Sonia")
        Locataire.objects.create(nom="BELLIVIER", prenom="Yan")
        b = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2027, 1, 1), loyer_hc=D("800"), charges=D("0"), jour_echeance=5)
        b.locataires.add(loc)
        r = self.client.get(f"/admin/patrimoine/bail/{b.pk}/change/")
        champ = r.context["inline_admin_formsets"][0].formset.form.base_fields["locataire"]
        self.assertEqual(list(champ.queryset), [loc])
        self.assertEqual(champ.initial, loc.pk)
        # bail en création ouvert depuis une candidature (?locataires=) : même chose
        r = self.client.get(f"/admin/patrimoine/bail/add/?lot={lot.pk}&locataires={loc.pk}")
        fs = next(f for f in r.context["inline_admin_formsets"] if f.formset.prefix == "garants")
        self.assertEqual(list(fs.formset.form.base_fields["locataire"].queryset), [loc])
        self.assertNotIn("BELLIVIER", r.content.decode())

    def test_bail_en_creation_sans_locataire(self):
        lot = Lot.objects.create(bien=self.bien, designation="Apt 8e")
        libre = Locataire.objects.create(nom="LIBRE", prenom="Ana")
        r = self.client.get("/admin/patrimoine/bail/add/")
        fs = next(f for f in r.context["inline_admin_formsets"] if f.formset.prefix == "garants")
        qs = fs.formset.form.base_fields["locataire"].queryset
        self.assertIn(libre, qs)
        self.assertFalse(qs.filter(baux__actif=True).exists())  # déjà dans un autre logement : exclus


class GarantPreRempliTests(Base):
    """« Créer le bail » depuis une candidature : le bloc « Garants (cautions) » est déjà rempli ; à l'enregistrement,
    un seul garant sur le bail (la fiche créée depuis le dossier est fusionnée, sa pièce d'identité reprise)."""

    def test_bloc_garant_pre_rempli_puis_cree(self):
        from .models import Garant

        lot = Lot.objects.create(bien=self.bien, designation="Apt 9e")
        loc = Locataire.objects.create(nom="ILEKTI", prenom="Sonia")
        Garant.objects.create(locataire=loc, nom="ILEKTI", prenom="Karim", lien="père", email="k@example.com",
                              telephone="0699999999", piece_identite_numero="AB123", piece_identite_fichier="pieces-identite/cni.pdf")
        r = self.client.get(f"/admin/patrimoine/bail/add/?lot={lot.pk}&locataires={loc.pk}")
        page = r.content.decode()
        self.assertIn('name="garants-0-prenom" value="Karim"', page)
        self.assertIn('name="garants-0-email" value="k@example.com"', page)
        self.assertIn("déjà rempli(s) dans « Garants (cautions) »", page)
        form = r.context["adminform"].form
        data = {}
        for nom, champ in form.fields.items():
            v = form.initial.get(nom, champ.initial)
            if v is None:
                continue
            data[nom] = [x.pk if hasattr(x, "pk") else x for x in v] if isinstance(v, (list, tuple)) else (v() if callable(v) else v)
        for fs in r.context["inline_admin_formsets"]:
            mf = fs.formset.management_form
            for k in mf.fields:
                data[f"{mf.prefix}-{k}"] = mf.initial.get(k, 0)
            for f in fs.formset.forms:
                for nom, champ in f.fields.items():
                    v = f.initial.get(nom)
                    if v not in (None, ""):
                        data[f"{f.prefix}-{nom}"] = v
        data.update({"lot": lot.pk, "locataires": [loc.pk], "type": "nu", "date_debut": "2027-01-01", "loyer_hc": "800",
                     "charges": "0", "jour_echeance": "5", "depot_garantie": "800", "actif": "on",
                     "garants-0-type_caution": "solidaire", "garants-0-telephone": "0611111111"})  # modifié dans le bloc
        r = self.client.post("/admin/patrimoine/bail/add/", data, follow=True)
        b = Bail.objects.filter(lot=lot).first()
        self.assertIsNotNone(b, r.context["adminform"].form.errors if "adminform" in r.context else "")
        self.assertEqual(Garant.objects.filter(locataire=loc).count(), 1)  # pas de doublon
        g = b.garants.get()
        self.assertEqual((g.prenom, g.telephone, g.piece_identite_fichier.name), ("Karim", "0611111111", "pieces-identite/cni.pdf"))


class ReprendreCandidatureDuLotTests(Base):
    """« Ajouter un bail » : le choix d'un logement qui a une candidature retenue sans bail propose de reprendre ses
    informations (bouton qui fait comme « Créer le bail » de la candidature)."""

    def test_candidatures_du_lot_proposees(self):
        import json

        from .models import Candidature

        lot = Lot.objects.create(bien=self.bien, designation="Apt 9f")
        autre = Lot.objects.create(bien=self.bien, designation="Apt 9g")
        c = Candidature.objects.create(lot=lot, civilite="Mme", prenom="Sonia", nom="ILEKTI", statut=Candidature.Statut.RETENUE)
        Candidature.objects.create(lot=autre, prenom="Paul", nom="REFUSÉ", statut=Candidature.Statut.REFUSEE)
        r = self.client.get("/admin/patrimoine/bail/add/")
        donnees = json.loads(r.context["adminform"].form.fields["lot"].widget.widget.attrs["data-candidatures"])
        self.assertEqual(donnees, {str(lot.pk): [["Mme Sonia ILEKTI", reverse_creer(c)]]})
        self.assertContains(r, "candidature_lot.js")
        # le bouton crée le locataire et rouvre le bail pré-rempli
        r = self.client.post(reverse_creer(c))
        c.refresh_from_db()
        self.assertIsNotNone(c.locataire_id)
        self.assertIn(f"locataires={c.locataire_id}", r["Location"])
        # bail créé : plus proposé ; formulaire ouvert depuis la candidature : pas de bandeau
        r = self.client.get(r["Location"])
        self.assertNotIn("data-candidatures", r.content.decode())
        b = Bail.objects.create(lot=lot, type="nu", date_debut=date(2027, 1, 1), loyer_hc=800, actif=True)
        b.locataires.add(c.locataire)
        r = self.client.get("/admin/patrimoine/bail/add/")
        self.assertEqual(json.loads(r.context["adminform"].form.fields["lot"].widget.widget.attrs["data-candidatures"]), {})


def reverse_creer(c):
    from django.urls import reverse

    return reverse("creer_bail_candidature", args=[c.pk])


def donnees_formulaire(r):
    """Données POST reprises du formulaire affiché (champs principaux + blocs)."""
    form = r.context["adminform"].form
    data = {}
    for nom, champ in form.fields.items():
        v = form.initial.get(nom, champ.initial)
        if v is None:
            continue
        data[nom] = [x.pk if hasattr(x, "pk") else x for x in v] if isinstance(v, (list, tuple)) else (v() if callable(v) else v)
    for fs in r.context["inline_admin_formsets"]:
        mf = fs.formset.management_form
        for k in mf.fields:
            data[f"{mf.prefix}-{k}"] = mf.initial.get(k, 0)
        for f in fs.formset.forms:
            for nom in f.fields:
                v = f.initial.get(nom)
                if v not in (None, ""):
                    data[f"{f.prefix}-{nom}"] = v
    return data


class LocataireGarantiMasqueTests(Base):
    """« Locataire garanti » masqué avec un seul locataire : laissé vide, le garant est celui de ce locataire.
    En colocation, il faut le choisir."""

    def test_vide_avec_un_seul_locataire_puis_colocation(self):
        from .models import Garant

        lot = Lot.objects.create(bien=self.bien, designation="Apt 9h")
        loc = Locataire.objects.create(nom="ILEKTI", prenom="Linda")
        coloc = Locataire.objects.create(nom="ILEKTI", prenom="Nora")
        Garant.objects.create(locataire=loc, nom="ILEKTI", prenom="Karim", lien="père", email="k@example.com", telephone="0699999999")
        r = self.client.get(f"/admin/patrimoine/bail/add/?lot={lot.pk}&locataires={loc.pk}")
        self.assertContains(r, "garant_locataire.js")
        self.assertContains(r, 'data-locataire-garanti="1"')
        data = donnees_formulaire(r)
        data.pop("garants-0-locataire", None)
        data.update({"lot": lot.pk, "type": "nu", "date_debut": "2027-01-01", "loyer_hc": "800", "charges": "0",
                     "jour_echeance": "5", "depot_garantie": "800", "actif": "on", "garants-0-type_caution": "solidaire"})
        # colocation sans choisir le locataire garanti : refusé
        r2 = self.client.post("/admin/patrimoine/bail/add/", {**data, "locataires": [loc.pk, coloc.pk]})
        self.assertFalse(Bail.objects.filter(lot=lot).exists())
        self.assertContains(r2, "Choisissez le locataire dont ce garant se porte caution.")
        # un seul locataire : le garant est le sien
        self.client.post("/admin/patrimoine/bail/add/", {**data, "locataires": [loc.pk]})
        b = Bail.objects.get(lot=lot)
        self.assertEqual([(g.prenom, g.locataire_id) for g in b.garants.all()], [("Karim", loc.pk)])
