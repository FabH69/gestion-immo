"""Règles du relevé « Dépense de ce bien » : choix de la catégorie (ex. ADIS, assurance de prêt). Données fictives."""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from . import rapprochement
from .admin.loyers import RegleRapprochementForm
from .models import Bien, CompteBancaire, LigneReleve, PieceComptable, Pret, Proprietaire, RegleRapprochement

D = Decimal
A = RegleRapprochement.Action


class _Base(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.proprio = Proprietaire.objects.create(nom="M. Fictif")
        self.lmnp = Bien.objects.create(proprietaire=self.proprio, nom="Studio meublé", adresse="1 rue", code_postal="69000",
                                        ville="Lyon", regime_fiscal="lmnp")
        self.nu = Bien.objects.create(proprietaire=self.proprio, nom="Maison nue", adresse="2 rue", code_postal="69000",
                                      ville="Lyon", regime_fiscal="nu")
        self.compte = CompteBancaire.objects.create(proprietaire=self.proprio, nom="Compte perso", banque="Banque fictive",
                                                    mode=CompteBancaire.Mode.RELEVE)

    def ligne(self, libelle="PRLV SEPA ADIS ASSURANCE", montant="-18.40", jour=date(2026, 11, 8)):
        return LigneReleve.objects.create(compte=self.compte, date=jour, libelle=libelle, montant=D(montant),
                                          empreinte=LigneReleve.calculer_empreinte(self.compte.pk, jour, D(montant), libelle,
                                                                                   LigneReleve.objects.count()))

    def regle(self, bien, rubrique=""):
        return RegleRapprochement.objects.create(compte=self.compte, motif="ADIS", action=A.DEPENSE, bien=bien, rubrique=rubrique)


class RegleCategorieTests(_Base):
    def _alerte(self):
        l = self.ligne()
        ctx = rapprochement.Contexte(self.compte)
        return " ".join(a for a in rapprochement.controles(l, rapprochement.proposer(l, ctx), ctx) if "compte déjà une assurance" in a)

    def test_page_du_compte_propose_la_categorie_groupee(self):
        self.regle(self.lmnp, "assurance_pret")
        r = self.client.get(f"/admin/patrimoine/comptebancaire/{self.compte.pk}/change/")
        self.assertContains(r, 'name="regles-0-rubrique"')
        self.assertContains(r, 'optgroup label="LMNP, société : rubrique comptable"')
        self.assertContains(r, 'optgroup label="Location nue : ligne de la 2044 / 2072"')
        self.assertContains(r, '<option value="assurance_pret" selected>')
        self.assertContains(r, "« ADIS » → Dépense de ce bien · Assurance et frais de prêt")

    def test_categorie_de_la_regle_l_emporte(self):
        self.regle(self.lmnp, "assurance_pret")
        l = self.ligne()
        p = rapprochement.proposer(l, rapprochement.Contexte(self.compte))
        self.assertEqual((p.nature, p.rubrique, p.certitude), ("depense", "assurance_pret", rapprochement.SURE))
        rapprochement.appliquer(l, p)
        self.assertEqual(PieceComptable.objects.get().rubrique, "assurance_pret")

    @override_settings(PRIVE_ROOT="/tmp/test-regle-categorie")
    def test_categorie_de_la_regle_l_emporte_sur_la_facture_jointe(self):
        self.regle(self.lmnp, "assurance_pret")
        l = self.ligne()
        with mock.patch("patrimoine.lecture_factures.texte_pdf", return_value="ADIS\nCotisation d'assurance\nTotal 18,40 €"):
            self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                             {"action": "joindre", "ligne": l.pk, "piece": SimpleUploadedFile("a.pdf", b"%PDF fictif")}, follow=True)
        self.assertEqual(PieceComptable.objects.get().rubrique, "assurance_pret")

    def test_lecture_assurance_emprunteur_avant_pno(self):
        from .lecture_factures import analyser

        texte = "ADIS\nAssurance des emprunteurs\nCotisation d'assurance du mois\nTotal 18,40 €"
        self.assertEqual(analyser(texte, par_rubrique=True)["rubrique"], "assurance_pret")
        self.assertEqual(analyser(texte)["ligne"], "17")

    def test_categorie_controlee_selon_le_bien(self):
        f = RegleRapprochementForm({"compte": self.compte.pk, "motif": "ADIS", "action": A.DEPENSE, "bien": self.lmnp.pk,
                                    "rubrique": "17"})
        self.assertFalse(f.is_valid())
        self.assertIn("LMNP, société", str(f.errors["rubrique"]))
        f = RegleRapprochementForm({"compte": self.compte.pk, "motif": "ADIS", "action": A.DEPENSE, "bien": self.nu.pk,
                                    "rubrique": "17"})
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(str(f.save()), "« ADIS » → Dépense de ce bien · 17 · Intérêts et frais d'emprunt, assurance emprunteur (hors échéancier du prêt)")

    def test_changer_la_categorie_recode_les_depenses_deja_creees(self):
        regle = self.regle(self.lmnp, "pno")
        l = self.ligne()
        rapprochement.appliquer(l, rapprochement.proposer(l, rapprochement.Contexte(self.compte)))
        self.assertEqual(PieceComptable.objects.get().rubrique, "pno")
        r = self.client.post(f"/admin/patrimoine/reglerapprochement/{regle.pk}/change/",
                             {"compte": self.compte.pk, "motif": "ADIS", "action": A.DEPENSE, "bien": self.lmnp.pk,
                              "rubrique": "assurance_pret"}, follow=True)
        self.assertContains(r, "1 dépense(s) déjà créée(s) passée(s) en « Assurance et frais de prêt »")
        self.assertEqual(PieceComptable.objects.get().rubrique, "assurance_pret")

    def test_alerte_doublon_si_le_pret_compte_deja_l_assurance(self):
        self.regle(self.lmnp, "assurance_pret")
        pret = Pret.objects.create(proprietaire=self.proprio, bien=self.lmnp, banque="Banque", reference="P1", montant=D("100000"),
                                   taux=D("2"), duree_mois=240, date_premiere_echeance=date(2026, 1, 5), assurance_mensuelle=D("18.40"))
        l = self.ligne()
        ctx = rapprochement.Contexte(self.compte)
        alertes = rapprochement.controles(l, rapprochement.proposer(l, ctx), ctx)
        self.assertTrue(any("compte déjà une assurance" in a for a in alertes), alertes)
        pret.assurance_mensuelle = D(0)
        pret.save()
        alertes = rapprochement.controles(l, rapprochement.proposer(l, ctx), ctx)
        self.assertFalse(any("compte déjà une assurance" in a for a in alertes), alertes)

    def _alerte(self):
        l = self.ligne()
        ctx = rapprochement.Contexte(self.compte)
        return " ".join(a for a in rapprochement.controles(l, rapprochement.proposer(l, ctx), ctx) if "compte déjà une assurance" in a)

    def test_alerte_dit_si_l_assurance_vient_du_pourcentage(self):
        self.regle(self.lmnp, "assurance_pret")
        Pret.objects.create(proprietaire=self.proprio, bien=self.lmnp, banque="Caisse", reference="P2", montant=D("92234"),
                            taux=D("1.5"), duree_mois=240, date_premiere_echeance=date(2026, 1, 10), taux_assurance=D("0.36"))
        alerte = self._alerte()
        self.assertIn("assurance en % du capital restant dû » (0,36 %)", alerte)
        self.assertIn("videz ce %", alerte)

    def test_alerte_dit_si_l_assurance_vient_du_tableau_de_la_banque(self):
        from .models import LigneEcheancier

        self.regle(self.lmnp, "assurance_pret")
        pret = Pret.objects.create(proprietaire=self.proprio, bien=self.lmnp, banque="Caisse", reference="P3", montant=D("92234"),
                                   taux=D("1.5"), duree_mois=240, date_premiere_echeance=date(2026, 1, 10))
        LigneEcheancier.objects.create(pret=pret, rang=3, date=date(2026, 3, 10), capital=D("300"), interets=D("110"),
                                       assurance=D("18.40"), restant=D("91000"))
        alerte = self._alerte()
        self.assertIn("(18,40 € le 10/03/2026)", alerte)
        self.assertIn("tableau de la banque importé (colonne assurance)", alerte)
        LigneEcheancier.objects.filter(pret=pret).update(assurance=0)
        self.assertEqual(self._alerte(), "")

    def _pret_caisse_epargne(self):
        from .models import LigneEcheancier

        pret = Pret.objects.create(proprietaire=self.proprio, bien=self.lmnp, banque="Caisse", reference="026", montant=D("92233.74"),
                                   taux=D("3.13"), duree_mois=241, date_premiere_echeance=date(2025, 7, 10))
        for rang, jour, capital, interets, assurance in ((2, date(2025, 8, 13), "0", "0", "2708.64"),
                                                         (3, date(2025, 9, 10), "0", "221.46", "58.22"),
                                                         (4, date(2025, 10, 10), "258.03", "240.58", "49.19"),
                                                         (9, date(2026, 3, 10), "262.11", "237.19", "48.50")):
            LigneEcheancier.objects.create(pret=pret, rang=rang, date=jour, capital=D(capital), interets=D(interets),
                                           assurance=D(assurance), restant=D("90000"))
        return pret

    def test_assurance_deleguee_ignore_la_colonne_assurance_mais_garde_les_frais_de_dossier(self):
        from . import compta

        pret = self._pret_caisse_epargne()
        pret.assurance_deleguee = True
        pret.save()
        assurances = {e["date"]: e["assurance"] for e in pret.echeancier()}
        self.assertEqual(assurances[date(2025, 8, 13)], D("2708.64"))  # frais de dossier gardés
        self.assertEqual(assurances[date(2025, 9, 10)], 0)
        self.assertEqual(assurances[date(2026, 3, 10)], 0)
        d = compta.detail_bien(self.lmnp, 2025)
        self.assertEqual(sum(c["montant"] for c in d["assurance_pret"].values()), D("2708.64"))
        self.assertIn("assurance déléguée", pret.assurance_appliquee)
        self.regle(self.lmnp, "assurance_pret")
        self.assertEqual(self._alerte(), "")  # plus de doublon avec ADIS

    def test_sans_delegation_la_colonne_assurance_compte(self):
        pret = self._pret_caisse_epargne()
        self.assertEqual({e["date"]: e["assurance"] for e in pret.echeancier()}[date(2026, 3, 10)], D("48.50"))

    def test_assurance_deleguee_echeancier_calcule_sans_assurance(self):
        pret = Pret.objects.create(proprietaire=self.proprio, bien=self.lmnp, banque="B", reference="X", montant=D("100000"),
                                   taux=D("2"), duree_mois=240, date_premiere_echeance=date(2026, 1, 5), taux_assurance=D("0.3"),
                                   assurance_deleguee=True)
        e = pret.echeancier()
        self.assertTrue(all(x["assurance"] == 0 for x in e))
        self.assertEqual(e[0]["mensualite"], pret._mensualite(D("100000"), D("2") / 1200, 240))
        self.assertEqual(e[-1]["restant"], 0)

    def test_case_assurance_deleguee_sur_la_fiche_du_pret(self):
        pret = self._pret_caisse_epargne()
        r = self.client.get(f"/admin/patrimoine/pret/{pret.pk}/change/")
        self.assertContains(r, 'name="assurance_deleguee"')


class RegleMontantAnneeTests(_Base):
    """Même libellé pour deux biens : le montant (avec son signe) et l'année départagent les règles."""

    def setUp(self):
        super().setUp()
        self.lmnp2 = Bien.objects.create(proprietaire=self.proprio, nom="T2 meublé", adresse="3 rue", code_postal="69000",
                                         ville="Lyon", regime_fiscal="lmnp")

    def proposer(self, l):
        return rapprochement.proposer(l, rapprochement.Contexte(self.compte))

    def test_montant_et_signe_choisissent_le_bien(self):
        RegleRapprochement.objects.create(compte=self.compte, motif="ACM", action=A.DEPENSE, bien=self.lmnp, rubrique="pno")
        RegleRapprochement.objects.create(compte=self.compte, motif="ACM", montant=D("-32.10"), action=A.DEPENSE,
                                          bien=self.lmnp2, rubrique="pno")
        self.assertEqual(self.proposer(self.ligne("PRLV ACM", "-32.10")).bien, self.lmnp2)  # règle précise d'abord
        self.assertEqual(self.proposer(self.ligne("PRLV ACM", "-28.00")).bien, self.lmnp)   # sinon la générale
        self.assertEqual(self.proposer(self.ligne("VIR ACM", "32.10")).bien, self.lmnp)     # signe respecté

    def test_annee(self):
        RegleRapprochement.objects.create(compte=self.compte, motif="ACM", annee=2025, action=A.DEPENSE, bien=self.lmnp2,
                                          rubrique="pno")
        self.assertEqual(self.proposer(self.ligne("PRLV ACM", "-32.10", date(2025, 6, 3))).bien, self.lmnp2)
        self.assertNotEqual(self.proposer(self.ligne("PRLV ACM", "-32.10", date(2026, 6, 3))).nature, "depense")
        self.assertEqual(str(RegleRapprochement.objects.get()), "« ACM » en 2025 → Dépense de ce bien · Assurance PNO")

    def test_retenir_met_a_jour_la_regle_precise_ou_cree_la_generale(self):
        precise = RegleRapprochement.objects.create(compte=self.compte, motif="ACM", montant=D("-32.10"), action=A.DEPENSE,
                                                    bien=self.lmnp2, rubrique="pno")
        url = f"/loyers/releve-de-banque/?compte={self.compte.pk}"
        l = self.ligne("PRLV ACM", "-32.10")
        self.client.post(url, {"action": "choisir", "ligne": l.pk, "nature": "depense", "bien": self.lmnp2.pk, "rubrique": "entretien",
                               "fournisseur": "ACM", "retenir": "1", "motif": "ACM"})
        precise.refresh_from_db()
        self.assertEqual(precise.rubrique, "entretien")
        l2 = self.ligne("PRLV ACM", "-28.00")
        self.client.post(url, {"action": "choisir", "ligne": l2.pk, "nature": "depense", "bien": self.lmnp.pk, "rubrique": "pno",
                               "fournisseur": "ACM", "retenir": "1", "motif": "ACM"})
        self.assertEqual(RegleRapprochement.objects.count(), 2)
        generale = RegleRapprochement.objects.get(montant=None)
        self.assertEqual((generale.bien, generale.annee), (self.lmnp, None))

    def test_page_du_compte_fiches_et_suppression(self):
        regle = RegleRapprochement.objects.create(compte=self.compte, motif="ACM", montant=D("-32.10"), annee=2026,
                                                  action=A.DEPENSE, bien=self.lmnp, rubrique="pno")
        url = f"/admin/patrimoine/comptebancaire/{self.compte.pk}/change/"
        r = self.client.get(url)
        for attendu in ('name="regles-0-montant"', 'name="regles-0-annee"', 'name="regles-0-DELETE"', "regles.css", "regles.js",
                        "« ACM » et -32,10 € en 2026 → Dépense de ce bien · Assurance PNO"):
            self.assertContains(r, attendu)
        donnees = {"proprietaire": self.proprio.pk, "nom": "Compte perso", "banque": "Banque fictive", "mode": "releve", "actif": "on",
                   "regles-TOTAL_FORMS": 1, "regles-INITIAL_FORMS": 1, "regles-0-id": regle.pk, "regles-0-compte": self.compte.pk,
                   "regles-0-motif": "ACM", "regles-0-action": "depense", "regles-0-bien": self.lmnp.pk, "regles-0-rubrique": "pno",
                   "regles-0-DELETE": "on"}
        r = self.client.post(url, donnees)
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and [f.errors for f in r.context["inline_admin_formsets"][0].formset])
        self.assertFalse(RegleRapprochement.objects.exists())


class DupliquerRegleTests(_Base):
    """Case « Dupliquer » sur la fiche du compte : copie complète de la règle, juste sous l'originale."""

    def setUp(self):
        super().setUp()
        self.url = f"/admin/patrimoine/comptebancaire/{self.compte.pk}/change/"
        self.regle = RegleRapprochement.objects.create(compte=self.compte, motif="ACM", montant=D("-32.10"), annee=2026,
                                                       action=A.DEPENSE, bien=self.lmnp, rubrique="pno", fournisseur="ACM")
        RegleRapprochement.objects.create(compte=self.compte, motif="ZZZ", action=A.IGNORER)
        RegleRapprochement.objects.create(compte=self.compte, motif="AAA", action=A.IGNORER)

    def donnees(self, **coches):
        d = {"proprietaire": self.proprio.pk, "nom": "Compte perso", "banque": "Banque fictive", "mode": "releve", "actif": "on",
             "regles-TOTAL_FORMS": 3, "regles-INITIAL_FORMS": 3}
        for i, r in enumerate(RegleRapprochement.objects.order_by("motif", "pk")):
            d.update({f"regles-{i}-id": r.pk, f"regles-{i}-compte": self.compte.pk, f"regles-{i}-motif": r.motif,
                      f"regles-{i}-action": r.action, f"regles-{i}-bien": r.bien_id or "", f"regles-{i}-rubrique": r.rubrique,
                      f"regles-{i}-montant": r.montant or "", f"regles-{i}-annee": r.annee or "",
                      f"regles-{i}-fournisseur": r.fournisseur})
        d.update(coches)
        return d

    def test_case_dupliquer_affichee(self):
        r = self.client.get(self.url)
        self.assertContains(r, 'name="regles-0-dupliquer"')

    def test_copie_complete_juste_sous_l_originale(self):
        r = self.client.post(self.url, self.donnees(**{"regles-1-dupliquer": "on"}), follow=True)
        self.assertContains(r, "Règle « ACM » dupliquée")
        copies = RegleRapprochement.objects.filter(motif="ACM").order_by("pk")
        self.assertEqual(copies.count(), 2)
        champs = ["compte_id", "motif", "montant", "annee", "action", "bien_id", "rubrique", "fournisseur", "bail_id", "pret_id",
                  "associe", "compte_lie_id"]
        self.assertEqual([getattr(copies[1], c) for c in champs], [getattr(copies[0], c) for c in champs])
        r = self.client.get(self.url)
        self.assertEqual([f.instance.motif for f in r.context["inline_admin_formsets"][0].formset.forms], ["AAA", "ACM", "ACM", "ZZZ"])
        self.assertEqual(r.context["inline_admin_formsets"][0].formset.forms[1].instance, self.regle)

    def test_supprimer_l_emporte_et_sans_case_rien(self):
        self.client.post(self.url, self.donnees(**{"regles-1-dupliquer": "on", "regles-1-DELETE": "on"}))
        self.assertFalse(RegleRapprochement.objects.filter(motif="ACM").exists())
        self.client.post(self.url, self.donnees())
        self.assertEqual(RegleRapprochement.objects.count(), 2)

    def test_copie_modifiable_ensuite(self):
        self.client.post(self.url, self.donnees(**{"regles-1-dupliquer": "on"}))
        d = self.donnees()
        d.update({"regles-TOTAL_FORMS": 4, "regles-INITIAL_FORMS": 4, "regles-2-bien": self.nu.pk, "regles-2-rubrique": "",
                  "regles-2-montant": "-28.00"})
        d["regles-2-action"] = "ignorer"
        r = self.client.post(self.url, d)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(RegleRapprochement.objects.get(pk=self.regle.pk).montant, D("-32.10"))
        self.assertTrue(RegleRapprochement.objects.filter(motif="ACM", montant=D("-28.00"), action=A.IGNORER).exists())

    def test_dupliquer_reste_sur_la_fiche_et_vise_la_copie(self):
        d = self.donnees(**{"regles-1-dupliquer": "on"})
        d["_continue"] = "1"
        r = self.client.post(self.url, d)
        copie = RegleRapprochement.objects.filter(motif="ACM").order_by("-pk").first()
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].endswith(f"#regle-{copie.pk}"))

    def test_bloc_notes_retire_de_la_fiche(self):
        r = self.client.get(self.url)
        self.assertNotContains(r, 'name="notes"')
