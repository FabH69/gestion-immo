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
        self.assertContains(r, "Karim ILEKTI")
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
                     "charges": "0", "jour_echeance": "5", "depot_garantie": "800", "actif": "on"})
        r = self.client.post("/admin/patrimoine/bail/add/", data, follow=True)
        b = Bail.objects.filter(lot=lot).first()
        self.assertIsNotNone(b, r.context["adminform"].form.errors if "adminform" in r.context else "")
        g.refresh_from_db()
        self.assertEqual(g.bail, b)
        self.assertTrue(any("rattaché(s) au bail : Karim ILEKTI" in str(m) for m in r.context["messages"]))
        page = self.client.get(f"/admin/patrimoine/bail/{b.pk}/change/").content.decode()
        self.assertIn('value="Karim"', page)  # visible dans « Garants (cautions) »
