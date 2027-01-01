"""Bulle « Une question ? » : questions-réponses courtes sur l'utilisation de l'appli, avec un lien vers le bon écran.

Tout se passe dans le navigateur : la liste est envoyée avec la page, la recherche se fait sur place, rien ne sort du
serveur. Chaque réponse dit où cliquer, avec les noms du menu et des boutons tels qu'ils sont à l'écran ; elle ne donne
aucun conseil fiscal ou juridique.

Une question n'est montrée qu'à un utilisateur qui a le droit d'ouvrir l'écran (droit d'un module, ou administrateur),
et une question « expert » est masquée en mode simplifié. Quand un menu ou un bouton change de nom, corriger ici aussi :
test_faq.py vérifie que chaque lien s'ouvre.
"""

from django.urls import reverse

ADMIN = "admin"
SITE = "site"  # écrans communs à tout le site (comptes, sauvegardes) : administrateur de l'espace principal

# (question, autres mots qui la retrouvent, réponse, (bouton, nom d'URL ou fonction), droit, expert, fréquente)
# droit : « module » (consultation suffit), « module:modification », ADMIN ou None.
_a = lambda nom: f"admin:patrimoine_{nom}_changelist"  # noqa: E731

QUESTIONS = [
    # --- Loyers et dépôts
    ("Où trouver le récap des dépôts de garantie ?", "caution depot liste suivi restitue encaisse montant",
     "Menu Loyers › Dépôts de garantie. La liste montre les dépôts « En cours » ; les filtres « Restitués » et « Tous » "
     "donnent le reste. Sur la fiche d'un bail, l'encart « Dépôt de garantie » donne le montant détenu.",
     ("Dépôts de garantie", _a("mouvementdepot")), "loyers", False, True),
    ("Comment envoyer le reçu du dépôt de garantie au locataire ?", "recu caution depot envoyer mail pdf",
     "Menu Loyers › Dépôts de garantie, bouton « Envoyer » sur la ligne du dépôt. Ou, sur la fiche du bail, menu "
     "« Reçu de dépôt » › « Envoyer au locataire (PDF) ». Vous relisez l'objet et le message avant l'envoi ; "
     "une copie vous est envoyée si la case est cochée.",
     ("Dépôts de garantie", _a("mouvementdepot")), "loyers", False, True),
    ("Comment restituer un dépôt de garantie ?", "rendre caution retenue degradation depart sortie",
     "Ouvrez la fiche du bail : dans l'encart « Dépôt de garantie », bouton « Restituer ». Vous pouvez y noter une "
     "retenue (loyers impayés, dégradations) ; le reste est la somme rendue.",
     ("Baux", _a("bail")), "loyers:modification", False, False),
    ("Comment noter un loyer payé ?", "encaisser paiement recu virement locataire a paye",
     "Menu Loyers › Encaisser le mois : un clic sur « ✓ Reçu » par locataire. « Autre montant » sert pour un paiement "
     "partiel ou deux mois d'un coup. Si vous importez vos relevés, les loyers y sont proposés tout seuls.",
     ("Encaisser le mois", "encaisser_mois"), "loyers:modification", False, True),
    ("Comment faire une quittance de loyer ?", "quittance pdf envoyer mois paye attestation loyer",
     "Accueil › « Créer une quittance » (ou bouton « Quittance » sur la fiche du bail) : choisissez le bail et le mois, "
     "puis le PDF ou le mail préparé. Pour qu'elle parte seule chaque mois, voyez les envois automatiques.",
     ("Créer une quittance", "envoyer_quittance"), "loyers", False, True),
    ("Comment relancer un locataire en retard ?", "impaye retard relance lettre rappel paiement",
     "Menu Loyers › Relances d'impayés : choisissez le loyer en retard, puis le mail préparé ou la lettre en PDF. "
     "La pastille rouge du menu Loyers compte les loyers en retard.",
     ("Relances d'impayés", "relances_impayes"), "loyers", False, False),
    ("Comment réviser un loyer avec l'IRL ?", "revision irl indice augmentation annuelle insee",
     "Sur la fiche du bail, bouton « Réviser le loyer » : l'appli calcule le nouveau loyer avec l'IRL et prépare la "
     "lettre au locataire. Les révisions à faire s'affichent aussi dans « À faire » sur l'accueil, avec « Ne pas réviser » "
     "pour garder le loyer actuel cette année.",
     ("Révisions de loyer", _a("revisionloyer")), "loyers", False, False),
    ("Un loyer ne sera jamais payé, comment l'annuler ?", "non recouvrable perte impaye annuler loyer",
     "Ouvrez le loyer (menu Loyers) et utilisez le bouton « Non recouvrable » : le loyer est annulé avec la date et "
     "le motif, et vous pouvez revenir en arrière.",
     ("Loyers", _a("echeance")), "loyers:modification", False, False),
    ("Où voir les loyers encaissés sur l'année ?", "etat loyers encaisses annee recapitulatif total",
     "Menu Encaissements › État des loyers encaissés : les loyers reçus mois par mois, par bien, pour l'année choisie.",
     ("État des loyers encaissés", "etat_loyers_encaisses"), "etats", False, False),

    # --- Locataires et baux
    ("Comment écrire à un locataire ?", "communiquer contacter mail message locataire ecrire",
     "Menu Locataires, bouton « Contacter » sur la ligne du locataire. Choisissez un motif (loyer impayé, assurance, "
     "révision, visite, régularisation des charges, départ, dépôt…) : le message est pré-rempli et vous le modifiez "
     "avant l'envoi. Le mail part de l'adresse réglée dans Paramètres › Mails.",
     ("Locataires", _a("locataire")), "locataires", False, True),
    ("Où noter une attestation d'assurance reçue ?", "assurance habitation attestation recue locataire",
     "Sur l'accueil, dans « À faire », bouton « Fait » sur la ligne de l'attestation : elle est notée reçue aujourd'hui. "
     "Sinon, fiche du bail › Modifier › rubrique « Révision annuelle et rappels », champ « dernière attestation "
     "d'assurance reçue ». « Non disponible » arrête de la demander pour cette année.",
     ("Baux", _a("bail")), "baux", False, True),
    ("Comment demander l'attestation d'assurance au locataire ?", "assurance attestation demander mail rappel",
     "Sur la fiche du bail, ligne « Assurance habitation », bouton « Demander » : un mail pré-rempli s'ouvre. "
     "Le même bouton est sur la ligne de l'accueil. Les envois automatiques peuvent aussi la redemander chaque année.",
     ("Baux", _a("bail")), "locataires", False, False),
    ("Comment ajouter un nouveau bail ?", "bail nouveau locataire contrat location signer",
     "Menu Baux › « Ajouter un bail ». Le locataire se crée avec le bail ; les loyers de chaque mois se créent tout "
     "seuls. Le bail en Word se fait ensuite depuis la fiche du bail, menu « Bail ».",
     ("Ajouter un bail", "admin:patrimoine_bail_add"), "baux:modification", False, True),
    ("Comment faire un état des lieux ?", "etat des lieux edl entree sortie photos telephone",
     "Sur la fiche du bail, menu « État des lieux » : entrée ou sortie, à remplir sur le téléphone pièce par pièce, avec "
     "les photos. L'entrée peut reprendre la dernière sortie du logement.",
     ("États des lieux", _a("etatdeslieux")), "baux", False, False),
    ("Un locataire part, que faire ?", "depart preavis sortie changement locataire conge fin de bail",
     "Sur la fiche du bail, bouton « Déclarer un départ » : la date de départ devient la fin du bail et la liste des "
     "tâches (état des lieux de sortie, dépôt, relocation) se prépare. Suivi dans Location › Changements de locataire.",
     ("Changements de locataire", _a("changementlocataire")), "relocation", False, False),
    ("Où ranger les documents d'un locataire ?", "documents piece identite justificatif fichier locataire",
     "Fiche du locataire, rubrique « Documents » : vous y ajoutez et retrouvez ses pièces.",
     ("Locataires", _a("locataire")), "locataires", False, False),
    ("Où trouver l'acte de caution d'un garant ?", "garant caution acte cautionnement",
     "Sur la fiche du bail, menu « Acte de caution » (Word ou PDF), dès qu'un garant est sur le bail. "
     "La liste des garants est dans Baux › Garants.",
     ("Garants", _a("garant")), "baux", False, False),

    # --- Relocation
    ("Comment publier une annonce ?", "annonce louer logement vacant publier pdf",
     "Menu Location › Annonces › Ajouter : le texte se pré-remplit depuis le lot, et vous obtenez l'annonce en PDF.",
     ("Annonces", _a("annonce")), "relocation", False, False),
    ("Comment recevoir les dossiers des candidats ?", "candidature candidat dossier lien formulaire visite",
     "Menu Location › Candidatures › Ajouter une candidature, puis « Copier le lien » ou « Envoyer le lien par mail depuis l'appli » : le "
     "candidat remplit son dossier en ligne. Sur sa fiche, « Retenir ce candidat » lance la suite (dossier de bail).",
     ("Candidatures", _a("candidature")), "relocation", False, False),

    # --- Envois et mails
    ("Comment envoyer les quittances et relances automatiquement ?", "envois automatiques quittance auto relance avis echeance",
     "Paramètres › Envois automatiques, tableau « Bail par bail » : pour chaque envoi (quittance, avis d'échéance, "
     "relance, assurance), choisissez « Éteint », « Me demander » ou « Envoyer seul ». Tout est éteint au départ. "
     "Les envois « Me demander » attendent dans « Envois à valider ».",
     ("Envois automatiques", "envois_automatiques"), ADMIN, False, False),
    ("Comment changer l'adresse de réponse des mails ?", "adresse reponse mail expediteur gmail repondre envoi",
     "Paramètres › Mails (Gmail) : les réponses des locataires arrivent à l'adresse saisie là. Vous y changez aussi le "
     "nom affiché, et « Envoyer un mail de test » vérifie le réglage.",
     ("Mails (Gmail)", _a("parametresmail")), ADMIN, False, True),

    # --- Rappels et accueil
    ("Comment ajouter un rappel ?", "rappel echeance tache memo a faire",
     "Accueil › « Ajouter un rappel » (actions rapides), ou dans « À faire », lien « Tous mes rappels ». Un rappel peut "
     "revenir régulièrement (choix de la périodicité) et vous prévenir par mail quelques jours avant.",
     ("Mes rappels", _a("rappel")), "outils", False, False),
    ("Comment avoir mes rappels dans l'agenda du téléphone ?", "agenda calendrier telephone google ics abonnement",
     "Page « À faire », bouton « 📅 Mon agenda » : abonnez votre téléphone une fois, les rappels cochés "
     "« dans mon agenda » s'y ajoutent tout seuls.",
     ("Mon agenda", "agenda_abonnement"), "outils", False, False),
    ("Comment recevoir des notifications sur mon téléphone ?", "notification telephone push alerte portable iphone android activer",
     "Depuis le téléphone (pas l'ordinateur). Android : ouvrez kozilou.fr dans Chrome, Paramètres › Notifications, touchez "
     "« Activer sur cet appareil » puis « Autoriser ». iPhone : dans Safari, Partager › Sur l'écran d'accueil, ouvrez Kozilou "
     "depuis la nouvelle icône, puis Paramètres › Notifications › « Activer sur cet appareil » et « Autoriser ». Choisissez "
     "ensuite ce que vous recevez et l'heure du résumé. Mode d'emploi complet sur la page.",
     ("Notifications", "notifications_reglages"), None, False, False),
    ("Je ne reçois pas les notifications, que faire ?", "notification ne marche pas bloquee rien recu telephone",
     "Paramètres › Notifications sur le téléphone : un encadré rouge dit ce qui bloque. Vérifiez que les notifications de "
     "Chrome (ou de Kozilou sur iPhone) sont autorisées dans les réglages du téléphone, ouvrez kozilou.fr directement "
     "(pas depuis un lien dans Gmail), puis touchez « Envoyer une notification d'essai ».",
     ("Notifications", "notifications_reglages"), None, False, False),
    ("Comment changer ce qui s'affiche sur l'accueil ?", "personnaliser accueil tableau de bord blocs ordre",
     "Sur l'accueil, bouton « Personnaliser l'accueil » : choisissez les blocs, leur ordre, leur place et leurs données.",
     ("Personnaliser l'accueil", "personnaliser_accueil"), None, False, False),
    ("Comment retrouver vite un locataire, un bail ou un bien ?", "rechercher trouver chercher nom",
     "Barre de recherche en haut de chaque écran (touche « / » pour y aller) : tapez un nom, une ville ou un lot.",
     None, None, False, False),

    # --- Biens et prêts
    ("Comment ajouter un bien et ses lots ?", "bien immeuble appartement lot garage ajouter",
     "Menu Biens et lots › Ajouter : un immeuble ou une maison est un bien, chaque appartement ou garage loué est un lot.",
     ("Ajouter un bien", "admin:patrimoine_bien_add"), "biens:modification", False, False),
    ("Où saisir mon prêt et son tableau d'amortissement ?", "pret emprunt credit tableau amortissement banque attestation interets",
     "Menu Prêts et endettement › Ajouter. Sur la fiche du prêt, « Importer le tableau de la banque (PDF) » ; "
     "l'attestation annuelle de la banque se note en bas de la fiche (ou « Non disponible »).",
     ("Prêts et endettement", _a("pret")), "finances", False, False),

    # --- Comptabilité
    ("Comment ajouter une facture ?", "facture depense justificatif travaux charge pdf photo",
     "Menu Ma comptabilité › Factures › Ajouter des factures : déposez les PDF. Pour une facture PDF "
     "« électronique », l'appli propose la date, le fournisseur et le montant ; vous vérifiez et complétez le bien.",
     ("Ajouter des factures", "admin:patrimoine_piececomptable_import"), "compta:modification", False, False),
    ("Comment importer mon relevé de banque ?", "releve banque import ofx csv pdf rapprochement",
     "Menu Ma comptabilité › Banque et trésorerie › Relevé de banque, bouton « 📥 Importer » (OFX, CSV, CAMT ou PDF "
     "téléchargé sur le site de la banque). L'appli propose loyers, factures et prêts ; vous validez les lignes sûres.",
     ("Relevé de banque", "releve_banque"), "loyers", False, False),
    ("Où préparer ma déclaration de revenus fonciers ?", "declaration impots 2044 2072 2042 revenus fonciers sci",
     "Menu Ma comptabilité › Mes dossiers : un dossier par propriétaire et par année, avec sa déclaration (2044 en "
     "direct, 2072 pour une SCI). « Ma déclaration de revenus » reprend les cases à recopier. L'appli calcule à partir "
     "de vos saisies : pour un choix fiscal, voyez votre comptable.",
     ("Mes dossiers", "compta_accueil"), "compta", False, False),
    ("Comment relier ma banque pour recevoir les relevés ?", "connexion bancaire synchronisation banque automatique",
     "Il faut votre propre compte gratuit sur enablebanking.com (20 minutes, une fois) : la page Ma comptabilité › "
     "Banque et trésorerie › Connexion à la banque donne les étapes. Puis, dans le Relevé de banque, « Réglages du "
     "compte » › « Synchroniser avec la banque » › « Connecter ma banque ». Plus simple pour commencer : importer un "
     "fichier du site de la banque (bouton « 📥 Importer »). Pas à pas complet dans « 📖 Modes d'emploi ».",
     ("Connexion à la banque", "connexion_bancaire"), "loyers", True, False),

    # --- Courte durée
    ("Comment importer mes réservations Airbnb ou Booking ?", "airbnb booking courte duree reservations import csv",
     "Courte durée › Gérer mon bien › Suivi mensuel, rubrique « Importer les réservations » : déposez l'export CSV "
     "d'Airbnb ou de Booking. Réimporter le même fichier ne crée pas de doublon.",
     ("Suivi mensuel", "suivi_lcd"), "lcd", True, False),

    # --- Réglages
    ("Comment modifier mes modèles de bail en Word ?", "modele word bail document champs personnaliser",
     "Paramètres › Modèles location : déposez votre fichier Word avec des champs entre accolades, ex. {Nom_Loc}. "
     "La liste des champs est dans Paramètres › Liste des champs.",
     ("Modèles location", _a("modeledocument")), "outils", True, False),
    ("Comment donner accès à une autre personne ?", "utilisateur acces compte inviter droits associe comptable",
     "Paramètres › Utilisateurs › Ajouter : vous choisissez pour chaque module « Aucun accès », « Consultation » ou "
     "« Modification ».",
     ("Utilisateurs", "admin:auth_user_changelist"), SITE, False, False),
    ("Comment changer mon mot de passe ?", "mot de passe changer connexion securite",
     "Lien « Mot de passe » en bas du menu, sous votre nom (Paramètres › Mot de passe pour un administrateur).",
     ("Mot de passe", "admin:password_change"), None, False, False),
    ("Comment sauvegarder mes données ?", "sauvegarde export donnees telecharger copie",
     "Paramètres › Sauvegardes : les dernières sauvegardes, à télécharger.",
     ("Sauvegardes", "sauvegardes"), SITE, False, False),
    ("Il y a trop de menus, comment simplifier ?", "mode simplifie menus experts simple complet",
     "Bouton « Passer au mode simplifié » en bas du menu : les écrans experts (LMNP, société, courte durée, clôture) "
     "sont masqués. « Passer au mode complet » les remet.",
     None, None, False, False),
    ("Comment revoir le guide de démarrage ?", "guide aide premiers pas bienvenue visite",
     "Lien « ? Aide · revoir le guide » en bas du menu : la fenêtre de bienvenue et la carte « Vos premiers pas » "
     "reviennent sur l'accueil.",
     None, None, False, False),
]


def _autorise(droit, droits):
    if droit is None:
        return True
    if droit == ADMIN:
        return bool(droits.get("admin"))
    if droit == SITE:
        return bool(droits.get("site"))
    module, _, niveau = droit.partition(":")
    valeur = droits.get(module)
    return valeur == "modification" if niveau else bool(valeur)


def pour(droits):
    """Questions visibles pour ces droits (contexte `droits` : niveaux par module, admin, mode_simple)."""
    d = droits or {}
    lignes = []
    for question, mots, reponse, lien, droit, expert, frequente in QUESTIONS:
        if not _autorise(droit, d) or (expert and d.get("mode_simple")):
            continue
        ligne = {"q": question, "m": mots, "r": reponse, "f": frequente}
        if lien:
            libelle, cible = lien
            ligne["b"], ligne["u"] = libelle, reverse(cible)
        lignes.append(ligne)
    return lignes
