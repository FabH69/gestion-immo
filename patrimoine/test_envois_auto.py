"""Envois automatiques (Paramètres › Envois automatiques) : quittances, avis d'échéance, relances en 3 paliers, attestation
d'assurance, « Me demander » à valider, exceptions par bail."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from . import envois_auto
from .models import (AgenceGestion, Bail, Bien, EnvoiAutomatique, Echeance, Garant, Locataire, Lot, Paiement, ParametresMail,
                     Proprietaire, ReglagesEnvois, Relance)

S = EnvoiAutomatique.Statut
LOCMEM = "django.core.mail.backends.locmem.EmailBackend"


def _mois_suivant(d):
    return (d.replace(day=28) + timedelta(days=4)).replace(day=1)


@override_settings(ENVOI_MAIL_BACKEND=LOCMEM)
class EnvoisAutoTests(TestCase):
    def setUp(self):
        self.aujourdhui = timezone.localdate()
        ParametresMail.objects.create(adresse="moi@gmail.com", mot_de_passe="x" * 16, nom_expediteur="Fabien")
        proprio = Proprietaire.objects.create(nom="SCI Q", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        lot = Lot.objects.create(bien=self.bien, designation="Studio")
        self.bail = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2025, 1, 1), loyer_hc=Decimal("600"),
                                        charges=Decimal("50"))
        self.loc = Locataire.objects.create(civilite="Mme", nom="DUPONT", prenom="Léa", email="lea@exemple.fr")
        self.bail.locataires.add(self.loc)
        self.reglages = ReglagesEnvois.charger()

    def _activer(self, **reglages):
        """quittance_mode="seul" → réglé sur le bail (quittance_auto) ; le reste → Paramètres (délais, textes)."""
        for champ, valeur in reglages.items():
            if champ.endswith("_mode"):
                setattr(self.bail, champ.replace("_mode", "_auto"), valeur)
            else:
                setattr(self.reglages, champ, valeur)
        self.bail.save()
        self.reglages.save()

    def _loyer(self, periode, exigible, paye=False):
        e = Echeance.objects.create(bail=self.bail, periode=periode, loyer_hc=Decimal("600"), charges=Decimal("50"),
                                    date_exigibilite=exigible)
        if paye:
            Paiement.recu(echeance=e, date=exigible, montant=e.total)
            e.refresh_from_db()
        return e

    # --- quittances ---------------------------------------------------------------------------------------------

    def test_quittance_envoyee_seule_une_fois_avec_pdf_et_copie(self):
        self._activer(quittance_mode="seul")
        mois = self.aujourdhui.replace(day=1)
        self._loyer(mois, mois, paye=True)
        self._loyer(mois.replace(year=mois.year - 1), mois.replace(year=mois.year - 1), paye=True)  # avant l'activation
        envois_auto.executer(self.aujourdhui)
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertEqual(m.to, ["lea@exemple.fr"])
        self.assertEqual(m.bcc, ["moi@gmail.com"])
        self.assertTrue(m.subject.startswith("Quittance de loyer"))
        self.assertIn("Bonjour Mme Dupont,", m.body)
        self.assertIn("le logement de Lyon", m.body)
        self.assertEqual(m.attachments[0][2], "application/pdf")
        envois_auto.executer(self.aujourdhui)  # le lendemain : pas de doublon
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(EnvoiAutomatique.objects.get().statut, S.ENVOYE)

    def test_quittance_le_jour_choisi_du_mois_suivant(self):
        self._activer(quittance_mode="seul", quittance_quand="jour", quittance_jour=5)
        mois = self.aujourdhui.replace(day=1)
        self._loyer(mois, mois, paye=True)
        suivant = _mois_suivant(mois)
        envois_auto.quittances(self.reglages, suivant.replace(day=4))
        self.assertEqual(len(mail.outbox), 0)
        envois_auto.quittances(self.reglages, suivant.replace(day=5))
        self.assertEqual(len(mail.outbox), 1)

    def test_texte_modifie_et_variables(self):
        self._activer(quittance_mode="seul", texte_quittance="{bonjour}\nQuittance {du_mois}, {montant}. {inconnu} {signature}")
        mois = self.aujourdhui.replace(day=1)
        self._loyer(mois, mois, paye=True)
        envois_auto.executer(self.aujourdhui)
        corps = mail.outbox[0].body
        self.assertIn("650,00 €", corps)
        self.assertIn("{inconnu}", corps)
        self.assertIn("Fabien", corps)

    def test_me_demander_puis_valider(self):
        from .rappels import a_faire

        self._activer(quittance_mode="demander")
        mois = self.aujourdhui.replace(day=1)
        self._loyer(mois, mois, paye=True)
        envois_auto.executer(self.aujourdhui)
        self.assertEqual(len(mail.outbox), 0)
        envoi = EnvoiAutomatique.objects.get()
        self.assertEqual(envoi.statut, S.A_VALIDER)
        self.assertTrue(any(i["genre"] == "envois" for i in a_faire(self.aujourdhui)))
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.assertContains(self.client.get("/envois-a-valider/"), "Quittance de loyer")
        self.assertContains(self.client.get("/admin/"), "envoi automatique à valider")
        self.client.post("/envois-a-valider/", {"envoi": [envoi.pk], "action": "envoyer"})
        envoi.refresh_from_db()
        self.assertEqual(envoi.statut, S.ENVOYE)
        self.assertEqual(len(mail.outbox), 1)

    def test_tout_eteint_par_defaut_agence_et_sans_adresse(self):
        mois = self.aujourdhui.replace(day=1)
        self._loyer(mois, mois, paye=True)
        envois_auto.executer(self.aujourdhui)
        self.assertFalse(EnvoiAutomatique.objects.exists())  # rien n'est activé sur le bail
        autre = Bail.objects.create(lot=Lot.objects.create(bien=self.bien, designation="T3"), type=Bail.Type.NU,
                                    date_debut=date(2025, 1, 1), loyer_hc=Decimal("700"), quittance_auto="seul")
        self.assertEqual(autre.quittance_auto_depuis, date.today())
        self._activer(quittance_mode="seul")
        self.bien.agence = AgenceGestion.objects.create(nom="Agence")
        self.bien.save()
        envois_auto.executer(self.aujourdhui)
        self.assertFalse(EnvoiAutomatique.objects.exists())  # bien géré par une agence : elle s'en occupe
        self.bien.agence = None
        self.bien.save()
        self.loc.email = ""
        self.loc.save()
        envois_auto.executer(self.aujourdhui)
        self.assertEqual(EnvoiAutomatique.objects.get().statut, S.SANS_ADRESSE)
        self.assertEqual(len(mail.outbox), 0)

    # --- avis d'échéance ------------------------------------------------------------------------------------------

    def test_avis_echeance_avant_le_loyer_du_mois_suivant(self):
        self._activer(avis_mode="seul", avis_jours=5)
        suivant = _mois_suivant(self.aujourdhui)
        envois_auto.avis(self.reglages, suivant - timedelta(days=6))
        self.assertEqual(len(mail.outbox), 0)
        envois_auto.avis(self.reglages, suivant - timedelta(days=3))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("650,00 €", mail.outbox[0].body)
        self.assertIn(f"{suivant:%d/%m/%Y}", mail.outbox[0].body)
        envois_auto.avis(self.reglages, suivant - timedelta(days=2))
        self.assertEqual(len(mail.outbox), 1)

    # --- relances ---------------------------------------------------------------------------------------------------

    def test_relances_trois_paliers(self):
        Garant.objects.create(bail=self.bail, locataire=self.loc, nom="DUPONT", prenom="Paul", email="paul@exemple.fr")
        self._activer(relance_mode="seul", relance_j1=5, relance_j2=15, relance_j3=30)
        exigible = self.aujourdhui - timedelta(days=1)
        e = self._loyer(exigible.replace(day=1), exigible)
        j = lambda n: exigible + timedelta(days=n)  # noqa: E731
        envois_auto.relances_impayes(self.reglages, j(4))
        self.assertEqual(len(mail.outbox), 0)
        envois_auto.relances_impayes(self.reglages, j(6))
        self.assertEqual([m.subject for m in mail.outbox], ["Rappel – loyer non réglé"])
        self.assertTrue(Relance.objects.filter(bail=self.bail, niveau=Relance.Niveau.RAPPEL, mode="mail").exists())
        envois_auto.relances_impayes(self.reglages, j(10))
        self.assertEqual(len(mail.outbox), 1)
        envois_auto.relances_impayes(self.reglages, j(16))
        self.assertEqual(sorted(m.to[0] for m in mail.outbox[1:]), ["lea@exemple.fr", "paul@exemple.fr"])
        envois_auto.relances_impayes(self.reglages, j(31))
        med = EnvoiAutomatique.objects.get(type=EnvoiAutomatique.Type.MISE_EN_DEMEURE)
        self.assertEqual(med.statut, S.A_VALIDER)  # jamais envoyée seule
        self.assertEqual(len(mail.outbox), 3)
        Paiement.recu(echeance=e, date=j(32), montant=e.total)
        self.assertEqual(envois_auto.expedier(med), S.SANS_OBJET)  # payé entre-temps : elle ne part plus
        self.assertEqual(len(mail.outbox), 3)

    def test_vieil_impaye_reste_manuel(self):
        self._activer(relance_mode="seul")
        exigible = self.aujourdhui - timedelta(days=60)
        self._loyer(exigible.replace(day=1), exigible)
        envois_auto.relances_impayes(self.reglages, self.aujourdhui)
        self.assertFalse(EnvoiAutomatique.objects.exists())

    def test_relance_manuelle_compte_comme_faite(self):
        self._activer(relance_mode="seul", relance_j1=5, relance_j2=15)
        exigible = self.aujourdhui - timedelta(days=1)
        self._loyer(exigible.replace(day=1), exigible)
        Relance.objects.create(bail=self.bail, niveau=Relance.Niveau.RAPPEL, date=self.aujourdhui, montant=650, mode="mail")
        envois_auto.relances_impayes(self.reglages, exigible + timedelta(days=6))
        self.assertEqual(len(mail.outbox), 0)  # le rappel est déjà fait à la main
        envois_auto.relances_impayes(self.reglages, self.aujourdhui + timedelta(days=16))
        self.assertEqual([m.subject for m in mail.outbox], ["Relance – loyer impayé"])

    # --- assurance --------------------------------------------------------------------------------------------------

    def test_attestation_assurance_demandee_puis_relancee(self):
        self.bail.date_debut = self.aujourdhui.replace(year=self.aujourdhui.year - 1)
        self.bail.save()
        self._activer(assurance_mode="seul", assurance_intervalle=15, assurance_max=1)
        a = self.aujourdhui
        envois_auto.assurances(self.reglages, a)
        envois_auto.assurances(self.reglages, a + timedelta(days=10))
        self.assertEqual(len(mail.outbox), 1)
        envois_auto.assurances(self.reglages, a + timedelta(days=16))
        self.assertEqual(mail.outbox[1].subject, "Relance : Attestation d'assurance habitation")
        envois_auto.assurances(self.reglages, a + timedelta(days=40))
        self.assertEqual(len(mail.outbox), 2)  # 1 relance au plus

    def test_attestation_recue_arrete(self):
        self.bail.date_debut = self.aujourdhui.replace(year=self.aujourdhui.year - 1)
        self.bail.date_attestation_assurance = self.aujourdhui
        self.bail.save()
        self._activer(assurance_mode="seul")
        envois_auto.assurances(self.reglages, self.aujourdhui + timedelta(days=3))
        self.assertEqual(len(mail.outbox), 0)

    # --- page Paramètres --------------------------------------------------------------------------------------------

    def test_page_reglages(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.assertContains(self.client.get("/admin/"), "Envois automatiques")  # menu Paramètres
        r = self.client.get("/reglages/envois/")
        self.assertContains(r, "Quittance de loyer")
        self.assertContains(r, f'name="quittance_auto_{self.bail.pk}"')
        donnees = {"copie_a_moi": "on", "quittance_quand": "encaisse", "quittance_jour": 5,
                   "texte_quittance": envois_auto.TEXTES["quittance"], "avis_jours": 5,
                   "texte_avis": "Mon texte {montant}", "relance_j1": 5, "relance_j2": 15,
                   "relance_garant": "on", "relance_j3": 30, "texte_rappel": "",
                   "assurance_intervalle": 15, "assurance_max": 2, "texte_assurance": "", "irl_actif": "",
                   "accuse_au_candidat": "eteint", "alerte_rappels": "on", "alerte_nouveau_dossier": "off",
                   f"quittance_auto_{self.bail.pk}": "seul", f"relance_auto_{self.bail.pk}": "demander"}
        self.assertEqual(self.client.post("/reglages/envois/", donnees).status_code, 302)
        r = ReglagesEnvois.charger()
        self.bail.refresh_from_db()
        self.assertEqual((self.bail.quittance_auto, self.bail.relance_auto, self.bail.avis_auto), ("seul", "demander", "eteint"))
        self.assertEqual(self.bail.quittance_auto_depuis, date.today())
        self.assertEqual(r.texte_quittance, "")  # inchangé : le texte de l'appli
        self.assertEqual(r.texte_avis, "Mon texte {montant}")
        self.assertFalse(r.irl_actif)
        m = ParametresMail.objects.get()
        self.assertFalse(m.accuse_au_candidat)
        self.assertFalse(m.alerte_nouveau_dossier)
        self.assertTrue(m.alerte_rappels)
        fiche = self.client.get(f"/admin/patrimoine/bail/{self.bail.pk}/change/")
        self.assertContains(fiche, 'name="quittance_auto"')
        donnees.update(relance_j2=3)
        self.assertContains(self.client.post("/reglages/envois/", donnees), "Les paliers de relance doivent se suivre")

    def test_irl_eteint_retire_la_revision_de_a_faire(self):
        from .rappels import a_faire

        self.bail.irl_trimestre, self.bail.irl_valeur = "T2", Decimal("140")
        self.bail.date_debut = self.aujourdhui.replace(year=self.aujourdhui.year - 1)
        self.bail.save()
        avant = [i for i in a_faire(self.aujourdhui) if i["genre"] == "revisions"]
        self._activer(irl_actif=False)
        apres = [i for i in a_faire(self.aujourdhui) if i["genre"] == "revisions"]
        self.assertTrue(avant)
        self.assertFalse(apres)
