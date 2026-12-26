"""Rappels, sites utiles, modèles de documents, paramètres des mails, journal et notes rapides."""
from django.core.validators import FileExtensionValidator
from django.db import models

from .communs import _ajouter_mois, stockage_prive
from .biens import Bien


def heure_courte(heure):
    """09:00 → « 9h », 14:30 → « 14h30 », None → « »."""
    if heure is None:
        return ""
    return f"{heure.hour}h{heure.minute:02d}" if heure.minute else f"{heure.hour}h"


class SiteUtile(models.Model):
    """Lien affiché dans le menu « Sites utiles »."""

    nom = models.CharField(max_length=60, help_text="Texte affiché dans le menu")
    url = models.URLField("adresse du site", max_length=500)
    ordre = models.PositiveSmallIntegerField(default=0, help_text="Les plus petits en premier")

    class Meta:
        verbose_name = "site utile"
        verbose_name_plural = "sites utiles"
        ordering = ["ordre", "nom"]

    def __str__(self):
        return self.nom


class Rappel(models.Model):
    """Rappel saisi à la main (AG de copropriété, taxe foncière, contrôle…), ponctuel ou périodique."""

    class Periodicite(models.TextChoices):
        PONCTUEL = "ponctuel", "Une seule fois"
        MENSUEL = "mensuel", "Tous les mois"
        TRIMESTRIEL = "trimestriel", "Tous les trimestres"
        SEMESTRIEL = "semestriel", "Tous les 6 mois"
        ANNUEL = "annuel", "Tous les ans"
        BIENNAL = "biennal", "Tous les 2 ans"
        QUADRIENNAL = "quadriennal", "Tous les 4 ans"
        DECENNAL = "decennal", "Tous les 10 ans"

    MOIS_PAR_PERIODE = {"mensuel": 1, "trimestriel": 3, "semestriel": 6, "annuel": 12, "biennal": 24, "quadriennal": 48,
                        "decennal": 120}

    class Categorie(models.TextChoices):
        AG = "ag", "Assemblée générale"
        FISCAL = "fiscal", "Impôts et déclarations"
        TRAVAUX = "travaux", "Travaux / entretien"
        ADMINISTRATIF = "administratif", "Administratif"
        AUTRE = "autre", "Autre"

    titre = models.CharField(max_length=200)
    date = models.DateField()
    heure = models.TimeField(
        null=True, blank=True,
        help_text="Facultatif : heure d'un rendez-vous (AG, visite, artisan…). Vide : rappel pour la journée.")
    categorie = models.CharField("catégorie", max_length=20, choices=Categorie.choices, default=Categorie.AUTRE)
    bien = models.ForeignKey(Bien, on_delete=models.CASCADE, null=True, blank=True, related_name="rappels")
    periodicite = models.CharField("périodicité", max_length=12, choices=Periodicite.choices, default=Periodicite.PONCTUEL)
    important = models.BooleanField(
        "★ important", default=False,
        help_text="Paiement ou date limite à ne pas manquer : le rappel passe en tête de l'accueil et vous recevez un mail "
                  "7 jours avant (ou au délai choisi), puis le jour même s'il n'est pas fait.")
    prevenir_jours = models.PositiveSmallIntegerField(
        "me prévenir par mail … jours avant", null=True, blank=True,
        help_text="Un mail de rappel part ce jour-là, une seule fois (0 : le jour même). Vide : pas de mail, sauf pour un "
                  "rappel ★ (7 jours avant). Le rappel, lui, est affiché dans « À faire » dès 30 jours avant.")
    actif = models.BooleanField(default=True, help_text="Décocher pour arrêter un rappel périodique sans le supprimer")
    dans_agenda = models.BooleanField(
        "📅 dans mon agenda", default=False,
        help_text="Cochée : le rappel arrive tout seul dans l'agenda du téléphone (ou Google Agenda) abonné depuis "
                  "« À faire › 📅 Mon agenda ». Décochée : il reste seulement dans l'appli.")
    fait = models.BooleanField(default=False)
    fait_le = models.DateField("dernière fois faite le", null=True, blank=True,
                               help_text="Rempli par « Fait » : date du dernier entretien (affichée dans « Ma maison »)")
    notes = models.TextField(blank=True)
    dernier_mail = models.DateField("dernier mail envoyé le", null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "rappel"
        ordering = ["fait", "-important", "date", "heure"]

    MAIL_JOURS_PAR_DEFAUT = 7

    @property
    def heure_texte(self):
        """« 14h30 » (« 9h » pour une heure pile), vide sans heure."""
        return heure_courte(self.heure)

    @property
    def date_mail(self):
        """Jour où part le mail « … jours avant » (7 jours avant par défaut pour un rappel ★), None sans mail."""
        from datetime import timedelta

        if self.prevenir_jours is None and not self.important:
            return None
        return self.date - timedelta(days=self.MAIL_JOURS_PAR_DEFAUT if self.prevenir_jours is None else self.prevenir_jours)

    def mail_a_envoyer(self, aujourdhui):
        """Un mail le jour choisi (« me prévenir par mail … jours avant »), une seule fois ; pour un rappel ★, un second
        le jour même s'il n'est toujours pas fait. Retourne « avant », « jour » ou None."""
        if not self.actif or self.fait or self.date_mail is None:
            return None
        deja = lambda depuis: self.dernier_mail is not None and self.dernier_mail >= depuis
        if self.important and aujourdhui >= self.date and not deja(self.date):
            return "jour"
        if self.date_mail <= aujourdhui <= self.date and not deja(self.date_mail):
            return "jour" if aujourdhui == self.date else "avant"
        return None

    def __str__(self):
        return self.titre

    def marquer_fait(self):
        """Un rappel périodique passe à l'échéance suivante ; un rappel ponctuel est clos."""
        from django.utils import timezone

        self.fait_le = timezone.localdate()
        if self.periodicite in self.MOIS_PAR_PERIODE:
            self.date = _ajouter_mois(self.date, self.MOIS_PAR_PERIODE[self.periodicite])
        else:
            self.fait = True
        self.save()


class ControleIgnore(models.Model):
    """Ligne écartée de la page Contrôles (« Ne pas contrôler ») : cas voulu, ex. un dépôt de garantie réellement à 0 €."""

    code = models.CharField("contrôle", max_length=30)
    cle = models.CharField("élément", max_length=60)
    libelle = models.CharField("libellé", max_length=200, blank=True)
    cree_le = models.DateField("écarté le", auto_now_add=True)

    class Meta:
        verbose_name = "contrôle écarté"
        verbose_name_plural = "contrôles écartés"
        constraints = [models.UniqueConstraint(fields=["code", "cle"], name="controle_ignore_unique")]

    def __str__(self):
        return f"{self.code} – {self.libelle or self.cle}"


class JournalFait(models.Model):
    """Trace des rappels cochés « Fait » depuis l'accueil, pour le filtre « Déjà fait »."""

    date = models.DateField(auto_now_add=True)
    titre = models.CharField(max_length=200)
    detail = models.CharField("détail", max_length=255, blank=True)
    categorie = models.CharField("catégorie", max_length=50)
    url = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = "rappel fait"
        verbose_name_plural = "rappels faits"
        ordering = ["-date", "-pk"]

    def __str__(self):
        return f"{self.titre} ({self.date:%d/%m/%Y})"


class ParametresMail(models.Model):
    """Envoi des mails depuis l'application, par votre compte Gmail (un seul réglage)."""

    adresse = models.EmailField("adresse Gmail d'envoi", help_text="Les mails partiront de cette adresse")
    mot_de_passe = models.CharField(
        "mot de passe d'application", max_length=40,
        help_text="Code de 16 lettres créé sur myaccount.google.com/apppasswords (validation en 2 étapes obligatoire). "
                  "Ce n'est pas le mot de passe de votre compte Google.")
    nom_expediteur = models.CharField("nom affiché", max_length=100, blank=True, help_text="ex. « Fabien Hunault »")
    alerte_nouveau_dossier = models.BooleanField("me prévenir à chaque dossier de candidature reçu", default=True)
    alerte_rappels = models.BooleanField(
        "m'envoyer les rappels par mail", default=True,
        help_text="Le jour choisi sur chaque rappel (« me prévenir par mail … jours avant ») ; pour un rappel ★, aussi le jour "
                  "même s'il n'est pas fait. Envoyés une fois par jour, à la première page ouverte dans l'appli.")
    accuse_au_candidat = models.BooleanField("envoyer un accusé de réception au candidat", default=True)

    class Meta:
        verbose_name = "paramètres des mails"
        verbose_name_plural = "paramètres des mails"

    def __str__(self):
        return f"Envoi par {self.adresse}"

    def save(self, *args, **kwargs):
        self.pk = 1  # un seul réglage
        self.mot_de_passe = self.mot_de_passe.replace(" ", "")
        super().save(*args, **kwargs)


class ModeleDocument(models.Model):
    """Modèle Word de l'utilisateur : les champs {Nom_Loc}, {Loyer}… sont remplis à partir du bail (Modèles › Liste des champs)."""

    class Type(models.TextChoices):
        BAIL_NU = "bail_nu", "Bail de location nue"
        BAIL_MEUBLE = "bail_meuble", "Bail de location meublée"
        BAIL_GARAGE = "bail_garage", "Bail de garage / parking"
        BAIL_SOCIETE = "bail_societe", "Bail d'habitation à une société (Code civil)"
        CAUTION = "caution", "Acte de cautionnement"
        EDL = "edl", "État des lieux (entrée / sortie)"
        INVENTAIRE = "inventaire", "Inventaire du mobilier"
        RECU_DEPOT = "recu_depot", "Reçu du dépôt de garantie"
        AUTRE = "autre", "Autre document lié au bail"

    nom = models.CharField(max_length=150)
    type = models.CharField("type de document", max_length=15, choices=Type.choices,
                            help_text="Détermine quand le modèle est proposé : un bail meublé n'apparaît que sur les baux meublés, etc.")
    fichier = models.FileField("fichier Word (.docx)", upload_to="modeles-word/", storage=stockage_prive,
                               validators=[FileExtensionValidator(["docx"], "Enregistrez le modèle au format Word .docx.")],
                               help_text="Écrivez les champs entre accolades, ex. {Nom_Loc}. Liste complète : Modèles › Liste des champs.")
    actif = models.BooleanField(default=True, help_text="Décochez pour ne plus le proposer sans le supprimer")
    notes = models.TextField(blank=True)
    modifie_le = models.DateTimeField("modifié le", auto_now=True)

    TYPES_BAIL = {"bail_nu": ["nu"], "bail_meuble": ["meuble", "etudiant", "mobilite"], "bail_garage": ["parking"], "inventaire": ["meuble", "etudiant", "mobilite"]}

    class Meta:
        verbose_name = "modèle de location"
        verbose_name_plural = "modèles de location (documents contractuels)"
        ordering = ["type", "nom"]

    def __str__(self):
        return self.nom

    HABITATION = ["nu", "meuble", "etudiant", "mobilite"]

    def convient(self, bail):
        # locataire société : son bail relève du Code civil, pas de la loi de 1989 (bail société au lieu des baux nu / meublé)
        if self.type in ("bail_nu", "bail_meuble", "bail_societe"):
            societe = bool(bail.pk) and any(l.est_societe for l in bail.locataires.all())
            if self.type == "bail_societe":
                return societe and bail.type in self.HABITATION
            if societe:
                return False
        types = self.TYPES_BAIL.get(self.type)
        return types is None or bail.type in types


class DocumentAnnexe(models.Model):
    """Paramètres › Documents annexes : pièces jointes au bail (notice d'information, décrets 87-712 et 87-713…).
    Chaque bail coche les siennes ; le tableau « Annexes » des modèles Word de bail ne garde que les lignes cochées."""

    class Types(models.TextChoices):
        TOUS = "tous", "Tous les baux d'habitation"
        NU = "nu", "Location nue seulement"
        MEUBLE = "meuble", "Location meublée seulement"

    nom = models.CharField("nom (1re colonne du tableau des annexes)", max_length=120,
                           help_text="Écrit comme dans votre modèle Word (ex. « Notice d'information ») : la ligne du tableau est reconnue par ce nom.")
    description = models.CharField("description (2e colonne)", max_length=255, blank=True,
                                   help_text="Texte écrit en face du nom quand la ligne est ajoutée au tableau des annexes")
    fichier = models.FileField("fichier (PDF)", upload_to="annexes-bail/", storage=stockage_prive, blank=True,
                               validators=[FileExtensionValidator(["pdf", "docx", "doc"], "Fichier PDF ou Word attendu.")],
                               help_text="Document à remettre au locataire avec le bail (facultatif : l'état des lieux et les diagnostics sont propres à chaque bail)")
    fichier_fourni = models.CharField(max_length=100, blank=True, editable=False,
                                      help_text="Fichier livré avec l'appli (patrimoine/modeles/annexes), utilisé tant qu'aucun fichier n'est choisi")
    types_bail = models.CharField("baux concernés", max_length=10, choices=Types.choices, default=Types.TOUS)
    coche_par_defaut = models.BooleanField("cochée sur les nouveaux baux", default=True)
    ordre = models.PositiveSmallIntegerField(default=0, help_text="Ordre dans le tableau des annexes")
    actif = models.BooleanField(default=True, help_text="Décochez pour ne plus la proposer sur les baux")

    TYPES_MEUBLES = ("meuble", "etudiant", "mobilite")

    class Meta:
        verbose_name = "document annexe au bail"
        verbose_name_plural = "documents annexes au bail"
        ordering = ["ordre", "nom"]

    def __str__(self):
        return self.nom

    def convient(self, bail):
        if bail.type in ("parking", "commercial", "professionnel"):  # pas un bail d'habitation
            return False
        if self.types_bail == self.Types.NU:
            return bail.type == "nu"
        if self.types_bail == self.Types.MEUBLE:
            return bail.type in self.TYPES_MEUBLES
        return True

    @property
    def a_un_fichier(self):
        return bool(self.fichier or self.fichier_fourni)

    def ouvrir(self):
        """(fichier ouvert en lecture binaire, nom de fichier) ou None."""
        from pathlib import Path

        if self.fichier:
            return self.fichier.open("rb"), Path(self.fichier.name).name
        if self.fichier_fourni:
            chemin = Path(__file__).resolve().parent.parent / "modeles" / "annexes" / self.fichier_fourni
            if chemin.exists():
                return chemin.open("rb"), chemin.name
        return None


class NoteRapide(models.Model):
    """Bloc-notes du tableau de bord : une note par utilisateur, enregistrée au fil de la frappe."""

    utilisateur = models.OneToOneField("auth.User", on_delete=models.CASCADE, related_name="note_rapide")
    texte = models.TextField(blank=True)
    modifie_le = models.DateTimeField("modifié le", auto_now=True)

    class Meta:
        verbose_name = "note rapide"
        verbose_name_plural = "notes rapides"

    def __str__(self):
        return f"Notes de {self.utilisateur}"


class PreferencesAccueil(models.Model):
    """Page d'accueil personnalisée : ordre, place et affichage des blocs, données choisies dans chaque bloc (un réglage par
    utilisateur, lu et complété par patrimoine/accueil.py)."""

    utilisateur = models.OneToOneField("auth.User", on_delete=models.CASCADE, related_name="preferences_accueil")
    reglages = models.JSONField(default=dict, blank=True)
    modifie_le = models.DateTimeField("modifié le", auto_now=True)

    class Meta:
        verbose_name = "préférences de l'accueil"
        verbose_name_plural = "préférences de l'accueil"

    def __str__(self):
        return f"Accueil de {self.utilisateur}"


class PreferencesAffichage(models.Model):
    """Mode simplifié : masque les menus et blocs « expert » (LMNP, société, courte durée, clôture, outils d'analyse) pour un
    bailleur débutant en location nue. Rien n'est supprimé : on rebascule en mode complet à tout moment (patrimoine/mode_simple.py)."""

    utilisateur = models.OneToOneField("auth.User", on_delete=models.CASCADE, related_name="preferences_affichage")
    mode_simplifie = models.BooleanField("mode simplifié", default=False)
    modifie_le = models.DateTimeField("modifié le", auto_now=True)

    class Meta:
        verbose_name = "préférences d'affichage"
        verbose_name_plural = "préférences d'affichage"

    def __str__(self):
        return f"Affichage de {self.utilisateur}"


class AbonnementAgenda(models.Model):
    """Lien secret d'abonnement à l'agenda d'un utilisateur : le téléphone ou Google Agenda le relit tout seul.

    Toujours rangé dans la vraie base (comme les comptes), même en mode test : le téléphone n'a pas le cookie du mode test."""

    utilisateur = models.OneToOneField("auth.User", on_delete=models.CASCADE, related_name="abonnement_agenda")
    jeton = models.CharField(max_length=64, unique=True)
    cree_le = models.DateTimeField("créé le", auto_now_add=True)
    dernier_acces = models.DateTimeField("dernière lecture par l'agenda", null=True, blank=True)
    types = models.CharField(
        "échéances calculées à ajouter", max_length=200, blank=True,
        help_text="Codes séparés par des virgules (revisions, assurances, chaudieres, dpe, loyers, entrees). "
                  "Les rappels saisis, eux, vont dans l'agenda quand leur case « 📅 dans mon agenda » est cochée.")

    class Meta:
        verbose_name = "abonnement agenda"
        verbose_name_plural = "abonnements agenda"

    def __str__(self):
        return f"Agenda de {self.utilisateur}"

    @property
    def liste_types(self):
        return [t for t in self.types.split(",") if t]

    @staticmethod
    def nouveau_jeton():
        import secrets

        return secrets.token_urlsafe(32)


class ExecutionTache(models.Model):
    """Dernier passage d'une tâche automatique lancée par l'appli elle-même (PythonAnywhere gratuit n'a pas de tâches
    planifiées) : sert de verrou pour qu'elle ne tourne qu'une fois par jour, même si plusieurs pages s'ouvrent ensemble."""

    code = models.CharField(max_length=40, unique=True)
    jour = models.DateField("dernier jour lancé", null=True, blank=True)
    debut = models.DateTimeField("lancée le", null=True, blank=True)
    fin = models.DateTimeField("finie le", null=True, blank=True)
    resultat = models.TextField("compte rendu", blank=True)

    class Meta:
        verbose_name = "tâche automatique"
        verbose_name_plural = "tâches automatiques"

    def __str__(self):
        return f"{self.code} ({self.jour or 'jamais'})"


class ReglagesEnvois(models.Model):
    """Paramètres › Envois automatiques (un seul réglage) : délais, textes et copie, communs à tous les baux. Ce qui part
    pour chaque bail (« Envoyer seul », « Me demander », « Éteint ») se règle sur le bail lui-même, tout éteint par défaut."""

    copie_a_moi = models.BooleanField("m'envoyer une copie de chaque mail", default=True)
    quittance_quand = models.CharField("quand", max_length=10, default="encaisse", choices=[
        ("encaisse", "dès que le loyer est entièrement encaissé"), ("jour", "le jour choisi du mois suivant")])
    quittance_jour = models.PositiveSmallIntegerField("jour du mois suivant", default=5)
    texte_quittance = models.TextField("texte du mail de quittance", blank=True)
    avis_jours = models.PositiveSmallIntegerField("jours avant la date de paiement", default=5)
    texte_avis = models.TextField("texte du mail d'avis d'échéance", blank=True)
    relance_j1 = models.PositiveSmallIntegerField("rappel courtois à (jours de retard)", default=5)
    relance_j2 = models.PositiveSmallIntegerField("relance ferme à (jours de retard)", default=15)
    relance_garant = models.BooleanField("garant informé avec la relance ferme", default=True)
    relance_j3 = models.PositiveSmallIntegerField("mise en demeure à (jours de retard)", default=30)
    texte_rappel = models.TextField("texte du rappel courtois", blank=True)
    assurance_intervalle = models.PositiveSmallIntegerField("relancer tous les (jours)", default=15)
    assurance_max = models.PositiveSmallIntegerField("relances au plus", default=2)
    texte_assurance = models.TextField("texte de la demande d'attestation", blank=True)
    irl_actif = models.BooleanField("révision annuelle : me prévenir dans À faire", default=True)

    class Meta:
        verbose_name = "réglage des envois automatiques"
        verbose_name_plural = "réglages des envois automatiques"

    def __str__(self):
        return "Envois automatiques"

    @classmethod
    def charger(cls):
        return cls.objects.get_or_create(pk=1)[0]

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)


class EnvoiAutomatique(models.Model):
    """Journal des envois automatiques (et file des envois « Me demander » à valider). La clé évite d'envoyer deux fois la
    même chose (une quittance par loyer, un palier de relance par impayé…)."""

    class Type(models.TextChoices):
        QUITTANCE = "quittance", "Quittance"
        AVIS = "avis", "Avis d'échéance"
        RAPPEL = "rappel", "Rappel courtois (impayé)"
        RELANCE = "relance", "Relance ferme (impayé)"
        GARANT = "garant", "Information du garant"
        MISE_EN_DEMEURE = "mise_en_demeure", "Mise en demeure"
        ASSURANCE = "assurance", "Attestation d'assurance"

    class Statut(models.TextChoices):
        A_VALIDER = "a_valider", "À valider"
        ENVOYE = "envoye", "Envoyé"
        IGNORE = "ignore", "Pas envoyé (ignoré)"
        SANS_OBJET = "sans_objet", "Plus utile (réglé entre-temps)"
        SANS_ADRESSE = "sans_adresse", "Pas d'adresse mail"
        ERREUR = "erreur", "Erreur d'envoi"

    cle = models.CharField(max_length=120, unique=True)
    type = models.CharField(max_length=20, choices=Type.choices)
    bail = models.ForeignKey("Bail", on_delete=models.CASCADE, related_name="envois_automatiques")
    echeance = models.ForeignKey("Echeance", on_delete=models.CASCADE, null=True, blank=True, related_name="envois_automatiques")
    statut = models.CharField(max_length=15, choices=Statut.choices)
    destinataires = models.CharField(max_length=500, blank=True)
    objet = models.CharField(max_length=255)
    texte = models.TextField(blank=True)
    cree_le = models.DateTimeField("préparé le", auto_now_add=True)
    envoye_le = models.DateTimeField("envoyé le", null=True, blank=True)

    class Meta:
        verbose_name = "envoi automatique"
        verbose_name_plural = "envois automatiques"
        ordering = ["-cree_le", "-pk"]

    def __str__(self):
        return f"{self.get_type_display()} – {self.bail.lot}"


class ReglagesNotifications(models.Model):
    """Paramètres › Notifications : notifications sur le téléphone (ou l'ordinateur) de l'utilisateur, avec le choix de ce
    qu'il veut recevoir. Toujours rangé dans la vraie base, comme l'abonnement à l'agenda (le téléphone n'a pas le mode test)."""

    utilisateur = models.OneToOneField("auth.User", on_delete=models.CASCADE, related_name="reglages_notifications")
    actif = models.BooleanField("notifications actives", default=True)
    types = models.CharField("notifications à recevoir", max_length=300, blank=True,
                             help_text="Codes séparés par des virgules (voir patrimoine/notifications.py, TYPES).")
    heure = models.PositiveSmallIntegerField("heure du résumé du jour", default=8)
    dernier_resume = models.DateField("dernier résumé envoyé le", null=True, blank=True)

    class Meta:
        verbose_name = "réglages des notifications"
        verbose_name_plural = "réglages des notifications"

    def __str__(self):
        return f"Notifications de {self.utilisateur}"

    @property
    def liste_types(self):
        return [t for t in self.types.split(",") if t]


class AppareilNotification(models.Model):
    """Un téléphone ou un navigateur abonné aux notifications (Web Push) : adresse donnée par le navigateur et ses clés."""

    utilisateur = models.ForeignKey("auth.User", on_delete=models.CASCADE, related_name="appareils_notification")
    endpoint = models.TextField("adresse d'envoi", unique=True)
    p256dh = models.CharField(max_length=200)
    auth = models.CharField(max_length=100)
    nom = models.CharField("appareil", max_length=120, blank=True)
    cree_le = models.DateTimeField("ajouté le", auto_now_add=True)
    dernier_envoi = models.DateTimeField("dernière notification le", null=True, blank=True)
    derniere_erreur = models.CharField("dernière erreur", max_length=300, blank=True)

    class Meta:
        verbose_name = "appareil abonné aux notifications"
        verbose_name_plural = "appareils abonnés aux notifications"
        ordering = ["cree_le"]

    def __str__(self):
        return self.nom or f"Appareil n° {self.pk}"


class ClesNotifications(models.Model):
    """Clés VAPID du serveur (une seule ligne), créées toutes seules au premier besoin : elles signent les notifications.
    Les changer obligerait chaque téléphone à se réabonner."""

    publique = models.CharField(max_length=200)
    privee = models.TextField()
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "clés des notifications"
        verbose_name_plural = "clés des notifications"
