"""Modes d'emploi des écrans : pour chaque écran du menu, à quoi il sert, les étapes dans l'ordre et ce qu'il faut savoir.

Page « Modes d'emploi » (lien en bas du menu et dans la bulle « Une question ? ») ; la bulle propose aussi le mode
d'emploi de l'écran ouvert. Comme pour faq.py : les noms de menus et de boutons sont ceux de l'écran, un mode d'emploi
n'est montré qu'à qui peut ouvrir l'écran, et les écrans experts sont masqués en mode simplifié.
Quand un menu ou un bouton change de nom, corriger ici aussi : test_modes_emploi.py vérifie que chaque écran s'ouvre et
que chaque entrée du menu a son mode d'emploi.

Chaque guide : id (ancre), rubrique, titre, ecrans (noms d'URL ; le premier est le bouton « Ouvrir l'écran »), droit
(comme faq.py), expert, but (une phrase), etapes (liste), savoir (liste, facultatif). Les étapes peuvent être groupées :
un tuple (sous-titre, [étapes]) dans « etapes ».
"""

from django.urls import NoReverseMatch, reverse

from .faq import ADMIN, _autorise

_a = lambda nom: f"admin:patrimoine_{nom}_changelist"  # noqa: E731

RUBRIQUES = ["Bien démarrer", "Agenda et rappels", "Banque", "Factures", "Biens", "Locataires et baux", "Loyers",
             "Relouer un logement", "Courte durée", "Argent", "Comptabilité", "Investir", "Paramètres"]


def G(id, rubrique, titre, ecrans, but, etapes, savoir=(), droit=None, expert=False):
    return {"id": id, "rubrique": rubrique, "titre": titre, "ecrans": list(ecrans), "but": but, "etapes": list(etapes),
            "savoir": list(savoir), "droit": droit, "expert": expert}


GUIDES = [
    # ------------------------------------------------------------------ Bien démarrer
    G("premiers-pas", "Bien démarrer", "Mes premiers pas dans l'appli", ["admin:index"],
      "Mettre en place votre patrimoine dans le bon ordre, en une heure environ.",
      ["Paramètres › Mot de passe : choisissez votre mot de passe si ce n'est pas fait.",
       "Biens et lots › Propriétaires › « Ajouter un propriétaire » : vous-même (en nom propre) et chaque SCI ou société, "
       "avec le SIRET pour une société.",
       "Biens et lots › « Ajouter un bien » : l'immeuble ou la maison, puis en bas de la fiche, ses lots (chaque "
       "appartement, garage ou local loué est un lot).",
       "Baux › « Ajouter un bail » : le locataire se crée avec le bail, et les loyers de chaque mois se créent tout seuls.",
       "Ma comptabilité › Banque et trésorerie › Comptes bancaires › « Ajouter un compte » : un compte par compte en banque (facultatif, "
       "voir le mode d'emploi « Comptes bancaires et relevés »).",
       "Revenez sur le Tableau de bord : la carte « Vos premiers pas » coche ce qui est fait."],
      ["Beaucoup de biens à saisir ? Paramètres › Import Excel remplit biens, lots, locataires et baux en une fois.",
       "Le lien « ? Aide · revoir le guide » en bas du menu fait revenir la fenêtre de bienvenue.",
       "« Passer au mode simplifié » en bas du menu masque les écrans pour LMNP, sociétés, courte durée et clôture."]),
    G("tableau-de-bord", "Bien démarrer", "Tableau de bord (accueil)", ["admin:index", "a_faire", "personnaliser_accueil"],
      "Voir d'un coup d'œil ce qui demande votre attention et lancer les actions courantes.",
      ["La carte « À faire » liste les tâches du moment (loyers en retard, assurance à demander, révision de loyer…). "
       "Le « i » ou le survol d'une ligne donne le détail.",
       "Chaque ligne a son bouton : « Encaisser », « Relancer », « Demander », « Fait »… Un clic suffit.",
       "« Tout voir » ouvre la page À faire complète, avec « Déjà fait » pour retrouver ce qui est réglé.",
       "Les actions rapides en haut (Encaisser un loyer, Créer une quittance, Relancer un impayé…) ouvrent le bon écran.",
       "Bouton « Personnaliser l'accueil » : choisissez les blocs, leur ordre, leur place et leurs données."],
      ["La barre de recherche en haut de chaque écran trouve un locataire, un bail ou un bien (touche « / » pour y aller)."]),

    # ------------------------------------------------------------------ Agenda et rappels
    G("agenda", "Agenda et rappels", "Synchroniser mon agenda (téléphone, Google, Outlook)", ["agenda_abonnement"],
      "Recevoir dans l'agenda de votre téléphone vos rappels et les tâches de l'appli, mis à jour tout seuls.",
      [("1. Créer le lien (une seule fois)", [
          "Tableau de bord › « Tout voir » dans la carte À faire, puis bouton « 📅 Mon agenda ».",
          "Cliquez « Créer mon lien d'agenda ». Ce lien est personnel et secret : ne le partagez pas."]),
       ("2. Abonner le téléphone ou l'ordinateur", [
          "iPhone : ouvrez la page « 📅 Mon agenda » sur l'iPhone, touchez « S'abonner sur iPhone / Mac », puis "
          "« S'abonner » et « Ajouter ». Pour recevoir les alertes, désactivez « Supprimer les alarmes ».",
          "Android : faites-le depuis un ordinateur, connecté au même compte Google que le téléphone. Cliquez « Ajouter à "
          "Google Agenda ↗ » puis « Ajouter ». L'agenda « Gestion immo » apparaît ensuite sur le téléphone ; sinon : "
          "Google Agenda › Menu › Paramètres › Gestion immo › activer « Synchroniser ».",
          "Outlook : Agenda › Ajouter un calendrier › « S'abonner à partir du web », collez le lien (bouton « Copier le lien »)."]),
       ("3. Choisir ce qui va dans l'agenda", [
          "Vos rappels : seulement ceux dont la case « 📅 dans mon agenda » est cochée (sur la fiche du rappel, ou dans "
          "la liste des rappels avec l'action « 📅 Mettre dans mon agenda »).",
          "Les tâches de l'appli : sur la même page, au point 2, cochez Révisions de loyer, Attestations d'assurance, "
          "Entretiens de chaudière, DPE, Loyers impayés, « Tâches d'entrée et de sortie de locataire », puis « Enregistrer ».",
          "Pour partir de zéro : au point 3, « Créer les rappels cochés » ajoute les grandes dates de l'année "
          "(déclarations, taxe foncière…), déjà cochées pour l'agenda."])],
      ["Google Agenda relit un agenda abonné toutes les quelques heures (parfois une journée) : un changement n'apparaît "
       "pas tout de suite. Sur iPhone : Réglages › Calendrier › Comptes › Récupérer les données (toutes les heures).",
       "Google n'utilise pas les alertes du lien : réglez-les dans Google Agenda › Paramètres › Gestion immo › Notifications.",
       "« Dernière lecture par votre agenda » sur la page dit si le téléphone a bien lu le lien.",
       "Lien partagé par erreur ? « Nouveau lien (l'ancien ne marche plus) », puis abonnez à nouveau le téléphone.",
       "Pour un seul rappel, sans abonnement : bouton 📅 sur la ligne du rappel (fichier .ics ou Google Agenda)."],
      droit="outils"),
    G("rappels", "Agenda et rappels", "Mes rappels et tâches", [_a("rappel"), "admin:patrimoine_rappel_add"],
      "Noter ce qu'il ne faut pas oublier (entretien, échéance, rendez-vous), une fois ou régulièrement.",
      ["Page À faire › « + Rappel » (ou Mes rappels › « Ajouter un rappel »).",
       "Donnez un titre et une date ; une heure si c'est un rendez-vous ; une périodicité s'il revient (tous les ans…).",
       "« me prévenir par mail … jours avant » : un mail part ce jour-là. Cochez ★ pour un rappel important.",
       "Cochez « 📅 dans mon agenda » pour qu'il arrive dans l'agenda abonné.",
       "« Enregistrer ». Le rappel s'affiche dans À faire dès 30 jours avant ; « Fait » le règle (un rappel périodique "
       "passe à la date suivante)."],
      ["Les tâches d'entrée et de sortie de locataire se créent toutes seules quand un départ est déclaré "
       "(liste modifiable dans Paramètres › Tâches entrée / sortie)."],
      droit="outils"),
    G("notifications", "Agenda et rappels", "Notifications sur le téléphone", ["notifications_reglages"],
      "Recevoir un résumé chaque jour et les candidatures dès qu'elles arrivent, sur le téléphone.",
      ["Le mode d'emploi détaillé (Android et iPhone) est sur la page Paramètres › Notifications, bouton « 📖 Mode d'emploi ».",
       "Ouvrez la page sur le téléphone lui-même, touchez « 🔔 Activer sur cet appareil » puis « Autoriser ».",
       "Choisissez ce que vous voulez recevoir et l'heure du résumé, puis « Enregistrer »."],
      ["Sur iPhone, ajoutez d'abord l'appli à l'écran d'accueil (Safari › Partager › Sur l'écran d'accueil) et ouvrez-la "
       "depuis l'icône."]),

    # ------------------------------------------------------------------ Banque
    G("comptes-bancaires", "Banque", "Comptes bancaires et relevés (import d'un fichier)",
      [_a("comptebancaire"), "admin:patrimoine_comptebancaire_add"],
      "Créer vos comptes et faire entrer vos opérations bancaires avec un fichier téléchargé sur le site de la banque. "
      "C'est la façon la plus simple, conseillée pour commencer.",
      [("1. Créer le compte (une fois par compte en banque)", [
          "Ma comptabilité › Banque et trésorerie › Comptes bancaires › « Ajouter un compte ».",
          "Titulaire : vous-même ou la société. Nom du compte : comme vous l'appelez. Banque et IBAN : facultatifs.",
          "« biens gérés sur ce compte » : cochez les biens dont les loyers et factures passent par ce compte (rien de "
          "coché = tous les biens du titulaire).",
          "« Façon de suivre ce compte » : choisissez « Relevé de banque » pour importer vos relevés.",
          "Solde de départ et sa date : le solde du compte à la date de début, pour suivre le solde. « Enregistrer »."]),
       ("2. Importer un relevé (chaque mois, ou quand vous voulez)", [
          "Sur le site de votre banque, téléchargez les opérations au format OFX (le plus fiable), CSV ou CAMT, ou le "
          "relevé en PDF (pas un scan).",
          "Ma comptabilité › Banque et trésorerie › Relevé de banque, choisissez le compte en haut, bouton « 📥 Importer », "
          "choisissez le fichier, « Importer ».",
          "L'appli range chaque ligne : « Sûres, à valider », « À vérifier », « Non reconnues ». Une ligne déjà importée "
          "n'est jamais reprise deux fois."]),
       ("3. Valider", [
          "Onglet « Sûres » : vérifiez puis « Valider les … lignes cochées ».",
          "Ligne « À vérifier » : « Valider » si la proposition est bonne, sinon « Changer ».",
          "Ligne « Non reconnue » : « Changer » et dites ce que c'est (loyer, facture, échéance de prêt, frais…). Cochez "
          "« Faire pareil la prochaine fois » : la même ligne arrivera ensuite en « Sûres »."])],
      ["Le loyer validé sur le relevé est noté payé : pas besoin de l'encaisser aussi à la main.",
       "Un compte suivi en « Saisie » ne passe pas par le relevé : les loyers s'encaissent dans Loyers › Encaisser le mois.",
       "Pour que les opérations arrivent toutes seules, sans fichier, voir « Relier ma banque (synchronisation automatique) »."],
      droit="loyers"),
    G("connexion-banque", "Banque", "Relier ma banque (synchronisation automatique)", ["connexion_bancaire"],
      "Faire arriver les opérations de vos comptes toutes seules dans le Relevé de banque, chaque nuit, sans télécharger "
      "de fichier. Il faut créer votre propre compte gratuit chez Enable Banking : comptez 20 minutes, une seule fois.",
      [("1. Créer votre compte et votre application Enable Banking (sur leur site, en anglais)", [
          "Allez sur enablebanking.com › Sign in, entrez votre adresse mail et cliquez sur le lien reçu.",
          "Dans le Control Panel : « API applications » › « Register new application ».",
          "Environnement : « Production ». Laissez « Generate in the browser » : un fichier .pem (votre clé privée) se "
          "télécharge. Gardez-le précieusement, il ne se télécharge qu'une fois.",
          "« Allowed redirect URLs » : collez l'adresse de retour affichée sur la page Connexion à la banque de l'appli "
          "(copiez-la exactement).",
          "Nom, description, mail : ce que vous voulez. Validez.",
          "Sur l'application créée, cliquez « Link accounts » et donnez votre accord pour chaque compte à suivre : seuls "
          "ces comptes seront visibles."]),
       ("2. Brancher l'appli", [
          "Ma comptabilité › Banque et trésorerie › Connexion à la banque.",
          "Collez l'« Application ID » et choisissez le fichier .pem, puis « Enregistrer ».",
          "« Tester la connexion » : un message vert confirme que tout marche."]),
       ("3. Connecter chaque compte", [
          "Relevé de banque, choisissez le compte en haut, menu « Réglages du compte » › « 🔄 Synchroniser avec la banque ».",
          "Tapez le nom de votre banque, choisissez particulier ou professionnel, « Connecter ma banque ».",
          "Vous passez sur la page de votre banque pour donner votre accord (lecture seule), puis vous revenez dans l'appli.",
          "Si la banque rend plusieurs comptes, choisissez le bon, puis « Choisir et synchroniser »."])],
      ["L'accord dure 180 jours au plus. Un rappel apparaît sur l'accueil 14 jours avant ; il suffit de cliquer "
       "« Renouveler l'accord ».",
       "Au premier branchement, la banque donne environ 90 jours d'historique. Pour les mois d'avant, importez un fichier.",
       "Seules les opérations comptabilisées arrivent (pas celles « en cours »). Ensuite, vous validez les lignes comme "
       "pour un import.",
       "La clé ne permet que de lire les comptes liés, jamais de faire un virement. Elle ne s'affiche plus après l'envoi.",
       "Le compte gratuit d'Enable Banking est prévu pour un usage personnel, avec vos propres comptes.",
       "Écran réservé à l'administrateur de l'espace."],
      droit=ADMIN),
    G("releve", "Banque", "Relevé de banque", ["releve_banque"],
      "Ranger les opérations du compte : loyers, factures, échéances de prêt, frais, apports d'associés.",
      ["Choisissez le compte en haut. « 📥 Importer » ajoute un fichier ; les lignes synchronisées arrivent seules.",
       "Les quatre cases (Sûres, À vérifier, Non reconnues, Déjà rapprochées) filtrent la liste.",
       "« Valider » accepte la proposition ; « Changer » ouvre la fenêtre pour choisir ce qu'est la ligne.",
       "Plusieurs lignes pareilles : cochez-les et faites un seul choix pour toutes.",
       "Menu « ⋯ Plus » : « ❓ Aide » et « ✍️ Ajouter un mouvement » à la main (intérêts, frais oubliés…)."],
      ["Une année verrouillée (🔒) ne se modifie plus : c'est voulu après la déclaration.",
       "Menu « Réglages du compte » › « Modifier le compte » pour les biens du compte, le solde de départ ou les règles apprises."],
      droit="loyers"),
    G("tresorerie", "Banque", "Prévision de trésorerie", ["tresorerie_prevision", _a("operationprevue")],
      "Voir le solde de chaque compte, ceux qui vont passer sous zéro, et la prévision jour par jour.",
      ["Ma comptabilité › Banque et trésorerie › Prévision.",
       "En haut, un compte par ligne : son solde, et la date où il passe sous zéro s'il y en a un. Les comptes à risque "
       "viennent en premier. Touchez un compte pour voir sa prévision détaillée.",
       "Le solde est celui des dernières lignes du relevé. La prévision ajoute loyers attendus, échéances de prêt, "
       "dépenses récurrentes et factures à payer.",
       "« + Opération prévue » pour une dépense ou une rentrée connue à l'avance (travaux, impôt…)."],
      ["Un solde qui passe sous zéro est signalé sur l'accueil."], droit="loyers", expert=False),
    G("agences", "Banque", "Agences de gestion", [_a("agencegestion")],
      "Suivre les biens confiés à une agence qui vous vire un acompte chaque mois.",
      ["Banque et trésorerie › Agences de gestion › « Ajouter un agence de gestion ».",
       "Sur la fiche du bien, rubrique « Gestion confiée à une agence », choisissez l'agence.",
       "Les loyers de ces biens sont notés « encaissés par l'agence ». En fin d'année, saisissez le récap de l'agence "
       "(loyers bruts, charges, solde)."],
      droit="loyers"),

    # ------------------------------------------------------------------ Factures
    G("factures-electroniques", "Factures", "Recevoir les factures électroniques (Super PDP)", ["facture_electronique"],
      "Faire arriver toutes seules dans l'appli les factures électroniques de vos fournisseurs, pour chaque société.",
      [("1. Créer le compte Super PDP (une fois par société ou par propriétaire avec SIRET)", [
          "Inscrivez-vous sur superpdp.tech/app/users/create avec le SIREN de la société. Super PDP vérifie l'identité "
          "(2 € HT une fois).",
          "Menu « Annuaire » › « Inscrire » : vos fournisseurs sauront ainsi où envoyer vos factures.",
          "Souscrivez l'offre API (0,01 € HT par facture, 10 € HT minimum par an) : sans elle, on ne peut pas créer "
          "d'application.",
          "Menu « Développeurs » › « Applications » › « Créer une application » : type « confidentielle », droits "
          "invoice:read, invoice:write et company:read. Laissez vides les adresses de retour et le format AFNOR.",
          "Copiez le Client ID et le Client Secret (le secret ne s'affiche qu'une fois). Ne les envoyez à personne."]),
       ("2. Brancher l'appli", [
          "Ma comptabilité › Réglages compta › Facture électronique.",
          "Sur la ligne du bon propriétaire : collez le Client ID et le Client Secret, Environnement « Production » "
          "(« Test » pour le bac à sable), « Enregistrer ».",
          "« Tester » : le nom de la société s'affiche en vert si c'est bon.",
          "« Relever maintenant » va chercher tout de suite les factures reçues."]),
       ("3. Chaque jour, ensuite", [
          "L'appli relève les factures chaque nuit. Elles arrivent dans Factures › À classer, avec numéro, fournisseur, "
          "date et montants déjà remplis.",
          "Si l'appli ne sait pas sur quel bien la mettre : Factures › Suivi factures électroniques, partie « À ranger », "
          "choisissez le bien puis « Ranger » (ou « Ignorer »).",
          "Le fournisseur reçoit tout seul le statut « Prise en charge »."])],
      ["Seuls les propriétaires avec un SIRET sur leur fiche apparaissent : renseignez-le dans Biens et lots › Propriétaires.",
       "La facture va au propriétaire dont le SIREN est l'adresse électronique du destinataire.",
       "Jamais de doublon : une facture déjà présente n'est pas recréée.",
       "Une facture électronique reçue par mail (PDF Factur-X) s'ajoute aussi avec Factures › « Ajouter des factures » : "
       "l'appli lit la date, le fournisseur et le montant.",
       "Écran réservé à l'administrateur de l'espace."],
      droit=ADMIN),
    G("suivi-factures-electroniques", "Factures", "Suivi des factures électroniques reçues", ["factures_recues"],
      "Ranger les factures reçues qui attendent un bien et suivre leur statut sur la plateforme.",
      ["Ma comptabilité › Factures › Suivi factures électroniques.",
       "Partie « À ranger » : choisissez le bien de chaque facture puis « Ranger », ou « Ignorer ».",
       "Partie « Suivi des statuts » : le parcours de chaque facture sur la plateforme ; « Filtrer » pour en retrouver une.",
       "Pour répondre au fournisseur : sur la ligne, choisissez « Approuver », « Mettre en litige », « Refuser » ou "
       "« Paiement transmis », puis « Envoyer ».",
       "« Relever maintenant » va chercher les nouvelles factures sans attendre la nuit."],
      droit="compta"),
    G("factures", "Factures", "Ajouter et classer mes factures",
      [_a("piececomptable"), "admin:patrimoine_piececomptable_import"],
      "Garder chaque dépense (travaux, assurance, taxe foncière…) pour la déclaration.",
      ["Ma comptabilité › Factures › « Ajouter des factures ».",
       "Choisissez le bien concerné (facultatif), puis déposez les PDF ou les photos, plusieurs d'un coup. « Importer ».",
       "Chaque facture arrive dans « À classer » : complétez date, fournisseur, montant et rubrique dans le tableau, puis "
       "un seul « Enregistrer ».",
       "Pour une dépense qui revient (assurance, abonnement), utilisez « Dépenses récurrentes »."],
      ["Une facture payée depuis le compte arrive aussi dans le Relevé de banque : choisissez-y « une facture déjà "
       "saisie » pour ne pas la compter deux fois."],
      droit="compta"),
    G("depenses-recurrentes", "Factures", "Dépenses récurrentes", [_a("depenserecurrente")],
      "Ne saisir qu'une fois une dépense qui revient (assurance, abonnement, charges de copropriété).",
      ["Factures › Dépenses récurrentes › « Ajouter un dépense récurrente ».",
       "Bien, fournisseur, montant, rubrique et fréquence (chaque mois, chaque trimestre, chaque année), puis « Enregistrer ».",
       "La facture de chaque échéance passée se crée toute seule, déjà classée ; les prochaines sont prévues dans la "
       "Trésorerie. Rien n'est créé dans une année déjà déclarée."],
      droit="compta"),

    # ------------------------------------------------------------------ Biens
    G("biens", "Biens", "Biens et lots", [_a("bien"), "admin:patrimoine_bien_add", _a("lot")],
      "Décrire vos immeubles et maisons, et chaque logement loué.",
      ["Biens et lots › « Ajouter un bien ».",
       "Remplissez l'adresse, le propriétaire et le régime fiscal. Les rubriques suivantes (immeuble, zone tendue, "
       "agence, vente) sont facultatives.",
       "En bas de la fiche, ajoutez les lots : chaque appartement, garage ou local loué (surface, étage, DPE…).",
       "« Enregistrer ». Boutons « Liste » et « Galerie » pour changer d'affichage ; « Filtre » par propriétaire."],
      ["Un bien vendu : rubrique « Vente » de la fiche (date et prix). Il passe en bas de la fiche du propriétaire."],
      droit="biens"),
    G("proprietaires", "Biens", "Propriétaires (vous, vos SCI et sociétés)", [_a("proprietaire"), "admin:patrimoine_proprietaire_add"],
      "Dire à qui appartient chaque bien : en nom propre, SCI ou société.",
      ["Biens et lots › Propriétaires › « Ajouter un propriétaire ».",
       "Type (personne, SCI à l'IR, société…), nom, adresse ; SIRET pour une société.",
       "Pour une SCI ou une société : ajoutez les associés et leurs parts.",
       "« Enregistrer »."],
      droit="biens"),
    G("syndics", "Biens", "Syndics", [_a("syndic")],
      "Garder les coordonnées du syndic de chaque copropriété.",
      ["Biens et lots › Syndics › « Ajouter un syndic », puis choisissez-le sur la fiche du bien."], droit="biens"),
    G("prets", "Biens", "Prêts et endettement", [_a("pret"), "admin:patrimoine_pret_add", "etat_endettement"],
      "Saisir vos emprunts pour compter les intérêts dans la déclaration et suivre ce qui reste dû.",
      ["Argent › Prêts et endettement › « Ajouter un prêt ».",
       "Bien, banque, montant, taux, durée, date de début et assurance, puis « Enregistrer ».",
       "Sur la fiche du prêt : « Importer le tableau de la banque (PDF) » pour reprendre l'échéancier exact.",
       "Chaque année, notez en bas l'attestation de la banque (intérêts, assurance), ou cochez « Non disponible ».",
       "« État de l'endettement à une date » donne le capital restant dû de tous les prêts."],
      droit="finances"),

    # ------------------------------------------------------------------ Locataires et baux
    G("locataires", "Locataires et baux", "Locataires", [_a("locataire"), "admin:patrimoine_locataire_add"],
      "Retrouver vos locataires, leurs documents, et leur écrire.",
      ["Menu Locataires : un clic sur un nom ouvre sa fiche.",
       "Bouton « Contacter » : choisissez un motif (impayé, assurance, visite…) ; le message est pré-rempli et modifiable.",
       "Onglet « Documents » de la fiche : rangez pièce d'identité, bail signé, attestation d'assurance."],
      ["Un locataire se crée en général avec son bail (Baux › « Ajouter un bail »)."], droit="locataires"),
    G("baux", "Locataires et baux", "Baux : créer un bail et ses documents", [_a("bail"), "admin:patrimoine_bail_add"],
      "Créer le bail, éditer le contrat et suivre la vie du bail.",
      ["Baux › « Ajouter un bail ». Remplissez les étapes dans l'ordre : Logement et locataires, Loyer et charges, "
       "Dépôt et garants, Révision du loyer… Les rubriques repliées sont facultatives.",
       "« Enregistrer le bail » : les loyers de chaque mois se créent tout seuls.",
       "Sur la fiche du bail, menu « Bail » : le contrat en Word ou en PDF, rempli avec vos informations.",
       "Autres boutons de la fiche : « Acte de caution », « État des lieux », « Quittance », « Réviser le loyer », "
       "« Reçu de dépôt », « Déclarer un départ ».",
       "Pour faire signer à distance : fiche du bail › Documents › « Envoyer le bail pour signature ». Choisissez le modèle, "
       "signez au doigt : locataire et garant reçoivent un lien, un code (par SMS si réglé, sinon par mail) puis signent. "
       "À la dernière signature, chacun reçoit son exemplaire avec la page de preuve et le bail est noté signé."],
      ["Le garant signe l'acte de cautionnement à part et y recopie la mention d'engagement ; il reçoit aussi le bail signé.",
       "Le dépôt de garantie se suit dans l'encart « Dépôt de garantie » de la fiche (bouton « Restituer » au départ)."],
      droit="baux"),
    G("signature", "Locataires et baux", "Signature électronique du bail", ["signature_reglages"],
      "Faire signer le bail et l'acte de cautionnement à distance, et relancer ceux qui n'ont pas signé.",
      ["Fiche du bail › Documents › « Envoyer le bail pour signature » : choisissez le modèle, signez au doigt, envoyez.",
       "Chacun reçoit un lien, puis un code (SMS si réglé sur le serveur, sinon mail) avant de signer.",
       "Le suivi montre qui a signé ; « Renvoyer l'invitation » renvoie le lien à la main.",
       "Paramètres › Signature électronique : relances automatiques (par défaut après 2 jours, puis tous les 3 jours, 3 au plus)."],
      ["Seuls ceux qui n'ont pas signé sont relancés. Après la dernière relance sans signature, vous recevez un mail.",
       "« Couper les relances » sur le suivi les arrête pour ce bail seulement."], droit="baux"),
    G("etats-des-lieux", "Locataires et baux", "États des lieux", [_a("etatdeslieux")],
      "Faire l'état des lieux d'entrée ou de sortie sur le téléphone, pièce par pièce, avec photos.",
      ["Sur la fiche du bail, menu « État des lieux » › entrée ou sortie.",
       "Sur le téléphone : passez pièce par pièce, notez l'état et prenez les photos ; relevez les compteurs.",
       "Faites signer à l'écran, puis envoyez le PDF au locataire."],
      ["L'entrée peut reprendre la dernière sortie du logement : il ne reste qu'à corriger."], droit="baux"),
    G("garants", "Locataires et baux", "Garants", [_a("garant")],
      "Retrouver les cautions et éditer l'acte de caution.",
      ["Le garant se saisit sur le bail (rubrique « Garants (cautions) ») ou se reprend d'une candidature.",
       "Fiche du bail › « Acte de caution » : l'acte en Word ou en PDF."], droit="baux"),

    # ------------------------------------------------------------------ Loyers
    G("encaisser", "Loyers", "Encaisser les loyers du mois", ["encaisser_mois"],
      "Noter en un clic les loyers reçus, sans relevé de banque.",
      ["Loyers › Encaisser le mois.",
       "Sur chaque ligne, « ✓ Reçu » quand le loyer est arrivé : le paiement est daté du jour d'échéance.",
       "Paiement partiel, deux mois d'un coup ou CAF : « Autre montant ».",
       "Plusieurs d'un coup : cochez les lignes puis « ✓ Reçu pour les loyers cochés »."],
      ["Si vous importez vos relevés, les loyers y sont proposés tout seuls : pas besoin de passer ici."], droit="loyers"),
    G("loyers", "Loyers", "Loyers et paiements reçus", [_a("echeance"), _a("versement")],
      "Voir tous les loyers attendus, payés ou en retard.",
      ["Menu Loyers : la liste des loyers, filtrable par période et par statut.",
       "« Encaisser un paiement » pour un paiement reçu ; « Paiements reçus » pour la liste des paiements.",
       "Un loyer qui ne sera jamais payé : ouvrez-le et « Non recouvrable » (réversible).",
       "« Régularisation des charges » pour la régularisation annuelle."],
      droit="loyers"),
    G("relances", "Loyers", "Relancer un impayé", ["relances_impayes"],
      "Relancer un locataire en retard, du rappel aimable à la mise en demeure.",
      ["Loyers › Relances d'impayés.",
       "Choisissez le loyer en retard : « Rappel amiable » prépare le mail ou la lettre PDF.",
       "Paiement reçu entre-temps : « Encaisser » ; somme réglée autrement : « Solder »."],
      ["La pastille rouge du menu Loyers compte les loyers en retard."], droit="loyers"),
    G("quittances", "Loyers", "Quittances", ["envoyer_quittance"],
      "Faire et envoyer la quittance d'un mois payé.",
      ["Tableau de bord › « Créer une quittance » (ou bouton « Quittance » sur la fiche du bail).",
       "Choisissez le bail et le mois, puis le PDF ou le mail préparé."],
      ["Pour qu'elle parte seule chaque mois : Paramètres › Envois automatiques."], droit="loyers"),
    G("revisions", "Loyers", "Révision du loyer (IRL)", [_a("revisionloyer"), _a("indiceirl")],
      "Augmenter le loyer chaque année avec l'indice IRL.",
      ["La révision à faire apparaît dans « À faire » sur l'accueil, à la date anniversaire.",
       "Fiche du bail › « Réviser le loyer » : l'appli calcule le nouveau loyer et prépare la lettre.",
       "« Ne pas réviser cette année » garde le loyer actuel (trace conservée).",
       "Loyers › Indices IRL : les indices arrivent chaque nuit de l'Insee ; « Mettre à jour depuis l'Insee » pour forcer."],
      droit="loyers"),
    G("depots", "Loyers", "Dépôts de garantie", [_a("mouvementdepot")],
      "Suivre les dépôts reçus et restitués.",
      ["Loyers › Dépôts de garantie : les dépôts « En cours » ; filtres « Restitués » et « Tous ».",
       "Bouton « Envoyer » sur une ligne : le reçu de dépôt en PDF au locataire.",
       "Au départ : fiche du bail › encart « Dépôt de garantie » › « Restituer », avec une retenue éventuelle."],
      droit="loyers"),

    # ------------------------------------------------------------------ Relouer
    G("annonces", "Relouer un logement", "Annonces", [_a("annonce"), "admin:patrimoine_annonce_add"],
      "Préparer l'annonce d'un logement libre.",
      ["Location › Annonces › « Ajouter une annonce » : choisissez le lot, le texte se remplit depuis sa fiche.",
       "Relisez, « Enregistrer », puis « Générer le PDF » pour la publier ou l'afficher."],
      droit="relocation"),
    G("candidatures", "Relouer un logement", "Candidatures", [_a("candidature"), "admin:patrimoine_candidature_add"],
      "Recevoir les dossiers des candidats en ligne et choisir le locataire.",
      ["Location › Candidatures › « Ajouter une candidature » (prénom et nom), « Enregistrer ».",
       "« Copier le lien » ou « Envoyer le lien par mail depuis l'appli » : le candidat remplit son dossier en ligne.",
       "Sur la fiche du candidat choisi : « Retenir ce candidat » envoie la confirmation et le dossier de bail.",
       "Suivez les étapes de la fiche jusqu'à « Bail signé » : le bail et le premier loyer se créent."],
      droit="relocation"),
    G("changements", "Relouer un logement", "Départ d'un locataire", [_a("changementlocataire")],
      "Gérer un départ : préavis, état des lieux, dépôt, relocation.",
      ["Fiche du bail › « Déclarer un départ » : la date de départ devient la fin du bail.",
       "La liste des tâches se crée (état des lieux de sortie, restitution du dépôt, annonce…) et s'affiche dans À faire.",
       "Location › Changements de locataire pour suivre où vous en êtes."],
      droit="relocation"),

    # ------------------------------------------------------------------ Courte durée
    G("courte-duree", "Courte durée", "Location courte durée (Airbnb, Booking)",
      ["lcd_accueil", "lcd_calendrier", "suivi_lcd", "lcd_versements", _a("reservationlcd"), _a("facturesejour"),
       _a("chargelcd"), _a("parametreslcd"), "comparatif_lcd"],
      "Suivre les réservations, les revenus et les charges d'un logement loué à la nuitée.",
      ["Courte durée › Gérer mon bien : la vue d'ensemble du mois.",
       "Suivi mensuel › « Importer les réservations » : déposez l'export CSV d'Airbnb ou de Booking (sans doublon si "
       "vous réimportez).",
       "Frais de gestion : la commission de la conciergerie ; Charges mensuelles : électricité, internet…",
       "Factures de séjour : la facture d'un voyageur qui la demande.",
       "Comparatif location nue : ce que rapporterait le même logement loué vide."],
      droit="lcd", expert=True),

    # ------------------------------------------------------------------ Argent
    G("encaissements", "Argent", "Encaissements et état des loyers", ["suivi_encaissements", "etat_loyers_encaisses"],
      "Voir les loyers reçus mois par mois et sortir l'état annuel.",
      ["Argent › Encaissements : les rentrées par mois.",
       "État des loyers encaissés : par bien, pour l'année choisie ; « Télécharger en PDF » ou « Télécharger pour Excel »."],
      droit="finances"),
    G("ma-maison", "Argent", "Ma maison (résidence principale)", ["ma_maison", "maison_fiches"],
      "Suivre les dépenses et entretiens de la maison où vous habitez.",
      ["Biens et lots : ouvrez la fiche de votre résidence principale, cochez « résidence principale » et le régime "
       "« Non loué ».",
       "Argent › Ma maison : « ＋ Ajouter une facture », « ↻ Dépense récurrente », « 🔧 Entretien à rappeler ».",
       "« 📖 Fiches pratiques » : entretien de la chaudière, de la toiture… avec un rappel en un clic."],
      droit="finances", expert=True),

    # ------------------------------------------------------------------ Comptabilité
    G("dossiers", "Comptabilité", "Mes dossiers et déclarations", ["compta_accueil", "declarations"],
      "Préparer chaque année la déclaration de chaque propriétaire (2044 en direct, 2072 pour une SCI).",
      ["Ma comptabilité › Mes dossiers : une carte par propriétaire et par année.",
       "Ouvrez le dossier : l'onglet « À traiter » liste ce qui manque (factures à classer, lignes du relevé…).",
       "Suivez le parcours du dossier et « Valider l'étape » à chaque étape vérifiée.",
       "« Voir la 2044 » ou « Voir la 2072 » : la déclaration remplie, avec le détail de chaque ligne.",
       "Déclaration envoyée aux impôts : « Cocher » dans Toutes les déclarations. Les saisies de l'année sont alors verrouillées."],
      ["L'appli calcule à partir de vos saisies ; pour un choix fiscal, voyez votre comptable."], droit="compta"),
    G("declaration-revenus", "Comptabilité", "Ma déclaration de revenus (2042)", ["declaration_revenus"],
      "Recopier les bonnes cases sur impots.gouv.fr.",
      ["Mes dossiers › Ma déclaration de revenus : les cases 2042 et 2042-C-PRO, avec le montant de chacune.",
       "« Copier » à côté de chaque montant ; « Détail des montants » pour voir d'où il vient.",
       "« Corriger avec ma dernière déclaration » pour reprendre les déficits restant au 31/12."],
      droit="compta"),
    G("revue", "Comptabilité", "Revue des comptes", ["evolution_depenses"],
      "Comparer recettes et dépenses d'une année sur l'autre et corriger une erreur.",
      ["Mes dossiers › Revue des comptes : « Par année » ou « Par mois ».",
       "Dépliez une ligne (▸) pour voir les factures ; corrigez un doublon ou un mauvais bien depuis le détail."],
      droit="compta", expert=True),
    G("juridique", "Comptabilité", "Juridique (assemblée annuelle)", ["juridique"],
      "Préparer les documents de l'assemblée annuelle d'une SCI ou d'une société.",
      ["Mes dossiers › Juridique : remplissez la date et les informations de l'assemblée, « Enregistrer ».",
       "Bouton « Word » sur chaque document (convocation, procès-verbal, rapport de gestion)."],
      droit="compta", expert=True),
    G("reglages-fiscaux", "Comptabilité", "Réglages fiscaux", ["regimes_fiscaux"],
      "Vérifier le régime fiscal de chaque bien et les seuils surveillés.",
      ["Ma comptabilité › Réglages compta › Réglages fiscaux : le régime de chaque bien pour l'année.",
       "La partie « Alertes » signale un seuil dépassé (micro-foncier, micro-BIC…)."], droit="compta"),
    G("regles-rapprochement", "Comptabilité", "Règles de rapprochement", [_a("reglerapprochement")],
      "Voir et corriger ce que l'appli a appris sur le relevé.",
      ["Réglages compta › Règles de rapprochement : un libellé de banque et ce qu'il faut en faire.",
       "Une règle naît quand vous cochez « Faire pareil la prochaine fois » sur le relevé. Supprimer une règle ne touche "
       "pas aux lignes déjà rangées."],
      droit="loyers", expert=True),

    # ------------------------------------------------------------------ Investir
    G("simulations", "Investir", "Simulations d'investissement",
      ["simulateurs:accueil", "simulateurs:mes_simulations", "simulateurs:rentabilite"],
      "Savoir si un achat sera rentable avant de signer.",
      ["Investir › Simulations › Nouvelle simulation : décrivez le projet et le nombre de lots, puis « Continuer ».",
       "Remplissez loyers, prix et financement : rentabilité et cash-flow s'affichent.",
       "Enregistrez la simulation pour la retrouver dans « Mes simulations ».",
       "Frais de notaire, mensualités d'un prêt, capacité d'emprunt : petits calculs rapides, bouton « Calculer »."],
      droit="investissement"),
    G("plus-value", "Investir", "Plus-value à la revente", ["plus_value"],
      "Estimer l'impôt sur la plus-value si vous vendez un bien.",
      ["Investir › Plus-value : choisissez le bien (prix et date d'achat se remplissent) ou saisissez-les.",
       "Ajoutez le prix de vente et les majorations (frais, travaux), puis « Calculer »."], droit="etats"),

    # ------------------------------------------------------------------ Paramètres
    G("mails", "Paramètres", "Mails (Gmail)", [_a("parametresmail")],
      "Envoyer les mails de l'appli (quittances, relances, candidats) depuis votre adresse Gmail.",
      ["Sur votre compte Google : activez la validation en 2 étapes, puis créez un mot de passe d'application sur "
       "myaccount.google.com/apppasswords (code de 16 lettres).",
       "Paramètres › Mails (Gmail) : votre adresse Gmail, ce code, le nom affiché, puis « Enregistrer ».",
       "« Envoyer un mail de test » pour vérifier."],
      droit=ADMIN),
    G("envois-automatiques", "Paramètres", "Envois automatiques", ["envois_automatiques", "envois_a_valider"],
      "Faire partir seuls quittances, avis d'échéance, relances et demandes d'assurance.",
      ["Paramètres › Envois automatiques, tableau « Bail par bail ».",
       "Pour chaque envoi : « Éteint », « Me demander » ou « Envoyer seul ». Tout est éteint au départ.",
       "Plus bas : délais et textes, communs à tous les baux (« Modifier le texte du mail »).",
       "Les envois « Me demander » attendent dans « Envois à valider »."],
      droit=ADMIN),
    G("modeles", "Paramètres", "Modèles Word et annonces",
      [_a("modeledocument"), _a("documentannexe"), _a("modeleannonce"), "liste_champs"],
      "Utiliser vos propres modèles de bail, d'acte de caution ou d'annonce.",
      ["Paramètres › Modèles location › « Ajouter un modèle de location » : déposez votre fichier Word.",
       "Dans le Word, mettez les champs entre accolades, ex. {Nom_Loc} : la liste est dans Paramètres › Liste des champs.",
       "Documents annexes : les notices jointes au bail. Modèles d'annonces : le texte de départ des annonces."],
      droit="outils", expert=True),
    G("import-excel", "Paramètres", "Import Excel", ["import_excel"],
      "Saisir beaucoup de biens, lots, locataires et baux en une fois.",
      ["Paramètres › Import Excel › « Télécharger le modèle (.xlsx) ».",
       "Remplissez une ligne par bien, lot, locataire ou bail, dans les onglets du modèle.",
       "« Vérifier et importer » : tout est vérifié avant d'enregistrer. S'il y a une seule erreur, rien n'est enregistré et "
       "la liste des lignes à corriger s'affiche."],
      droit="biens"),
    G("controles", "Paramètres", "Contrôles", ["controles"],
      "Trouver ce qui manque ou bloque (DPE absent, justificatif manquant, solde à vérifier).",
      ["Paramètres › Contrôles : « Bloquent un document », « À compléter », « Tout est bon ».",
       "Ouvrez une carte pour voir ce qu'il faut corriger ; « Ne pas contrôler » pour l'écarter."], droit="outils"),
    G("sites-utiles", "Paramètres", "Sites utiles", [_a("siteutile")],
      "Garder vos liens fréquents (banque, impots.gouv, syndic) en bas du menu.",
      ["Paramètres › Sites utiles › « Ajouter un site utile » : nom et adresse."], droit="outils"),
    G("taches-defaut", "Paramètres", "Tâches entrée / sortie", [_a("tachepardefaut")],
      "Choisir la liste des tâches créée à chaque départ ou arrivée de locataire.",
      ["Paramètres › Tâches entrée / sortie : ajoutez, modifiez ou retirez une tâche ; elle servira aux prochains départs."],
      droit=ADMIN),
    G("utilisateurs", "Paramètres", "Utilisateurs et mot de passe",
      ["admin:auth_user_changelist", "admin:password_change"],
      "Donner accès à une autre personne (associé, comptable) et changer votre mot de passe.",
      ["Paramètres › Utilisateurs › « Ajouter un utilisateur » : pour chaque module, « Aucun accès », « Consultation » ou "
       "« Modification ».",
       "« Envoyer un lien pour choisir son mot de passe » : la personne choisit elle-même son mot de passe.",
       "Votre mot de passe : Paramètres › Mot de passe (ou lien « Mot de passe » sous votre nom)."],
      droit=None),
    G("sauvegardes", "Paramètres", "Sauvegardes", ["sauvegardes"],
      "Garder une copie de vos données.",
      ["Paramètres › Sauvegardes › « Créer et télécharger une sauvegarde » : un fichier sur votre ordinateur.",
       "Les sauvegardes faites chaque nuit sur le serveur sont listées dessous, à télécharger."], droit=ADMIN),
    G("inscriptions", "Paramètres", "Inscriptions", ["lien_inscription"],
      "Inviter quelqu'un à créer son propre compte, avec son espace à lui, séparé du vôtre.",
      ["Paramètres › Inscriptions › « Créer un lien d'inscription », puis « Copier » et envoyez le lien à la personne.",
       "Le lien sert une seule fois et reste valable 14 jours. La personne choisit son mot de passe et arrive dans un "
       "espace vide : elle ne voit pas vos données, et vous ne voyez pas les siennes.",
       "Un lien pas encore utilisé peut être supprimé."], droit=ADMIN),
    G("indexation-google", "Paramètres", "Indexation Google", ["indexation_google"],
      "Voir quelles pages publiques du site Google a indexées, et celles qui restent à demander.",
      ["Une fois pour toutes : suivez le pas à pas de la page (accès Google en lecture, clé déposée sur le serveur).",
       "Ensuite, la vérification se refait chaque nuit ; « Vérifier maintenant » la relance tout de suite.",
       "Pour une page « À demander » : « Ouvrir dans Search Console », puis « Demander une indexation » (Google ne "
       "permet pas de le faire automatiquement)."], droit=ADMIN),
    G("toutes-les-tables", "Paramètres", "Toutes les tables", ["toutes_les_tables"],
      "Accéder directement à toutes les listes de l'appli (pour un besoin précis).",
      ["Paramètres › Toutes les tables : chaque liste, rangée par thème. À utiliser avec prudence."], droit=None,
      expert=True),
]


def _url(nom):
    try:
        return reverse(nom)
    except NoReverseMatch:
        return None


def pour(droits):
    """Guides visibles pour ces droits, avec l'adresse de l'écran (« Ouvrir l'écran »)."""
    d = droits or {}
    lignes = []
    for g in GUIDES:
        if not _autorise(g["droit"], d) or (g["expert"] and d.get("mode_simple")):
            continue
        etapes = [e if isinstance(e, tuple) else (None, [e]) for e in g["etapes"]]
        groupes = []  # étapes simples à la suite = un seul groupe sans sous-titre
        for titre, liste in etapes:
            if titre is None and groupes and groupes[-1][0] is None:
                groupes[-1][1].extend(liste)
            else:
                groupes.append((titre, list(liste)))
        lignes.append({**g, "groupes": groupes, "url": _url(g["ecrans"][0])})
    return lignes


def par_rubrique(droits):
    guides = pour(droits)
    return [(r, [g for g in guides if g["rubrique"] == r]) for r in RUBRIQUES if any(g["rubrique"] == r for g in guides)]


def _prefixes(g):
    for nom in g["ecrans"]:
        url = _url(nom)
        if url:
            yield url


def guide_de_l_ecran(chemin, droits):
    """Le guide de l'écran ouvert : celui dont une adresse est le début le plus long du chemin (l'accueil seulement
    s'il est ouvert lui-même)."""
    meilleur, longueur = None, 0
    for g in pour(droits):
        for p in _prefixes(g):
            if (chemin == p or (p != "/admin/" and chemin.startswith(p))) and len(p) > longueur:
                meilleur, longueur = g, len(p)
    return meilleur
