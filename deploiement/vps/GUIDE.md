# Bascule de PythonAnywhere vers le VPS OVH (kozilou.fr)

PythonAnywhere reste en place et en secours tant que vous n'avez pas validé le VPS.
Toutes les commandes se copient-collent. Dans la console, **clic droit = coller**.

## 0. DNS (déjà fait)
Zone DNS de kozilou.fr chez OVH : lignes **A** de `kozilou.fr.` et de `www` vers l'IPv4 du VPS, lignes **AAAA** supprimées.

## 1. Se connecter au VPS depuis Windows
Ouvrez **PowerShell** (touche Windows, tapez « PowerShell », Entrée), puis (remplacez l'IP) :

    ssh ubuntu@51.xx.xx.xx

- Au premier essai, il demande « Are you sure you want to continue connecting ? » : tapez `yes` puis Entrée.
- Mot de passe : celui du mail OVH (il ne s'affiche pas pendant la frappe, c'est normal), puis Entrée.
- Si on vous demande de changer le mot de passe, retapez l'ancien puis deux fois le nouveau.

Vous êtes connecté quand la ligne commence par `ubuntu@vps-…:~$`.

## 2. Installer l'appli (10 à 15 minutes)
Collez ces trois lignes d'un coup (si vous êtes connecté en `root`, comme chez OuiHeberg, la commande `sudo` est installée au passage) :

    apt-get update && apt-get install -y sudo git  # en root ; sinon : sudo apt-get update && sudo apt-get install -y git
    sudo git clone -b etape-6-candidatures https://github.com/fabh69/gestion-immo /srv/kozilou/gestion-immo
    sudo bash /srv/kozilou/gestion-immo/deploiement/vps/installer.sh kozilou.fr

À la fin, le script dit si le DNS pointe bien vers le serveur. Le certificat HTTPS est pris tout seul dès que c'est le cas.

## 3. Transférer vos données depuis PythonAnywhere
1. Sur PythonAnywhere, mettez d'abord l'appli à jour (console Bash) :
   `cd ~/gestion-immo && git pull && bash deploiement/installer_pythonanywhere.sh`
2. Dans l'appli PythonAnywhere : **Paramètres › Sauvegardes › Créer et télécharger une sauvegarde**
   (elle arrive dans votre dossier Téléchargements). À partir de là, ne saisissez plus rien sur PythonAnywhere.
3. Ouvrez un **deuxième** PowerShell (sur votre PC, pas connecté au VPS) et envoyez le fichier (remplacez le nom et l'IP) :

       scp "$HOME\Downloads\sauvegarde-gestion-immo-2026-12-17-20h00-00.zip" ubuntu@51.xx.xx.xx:~/

4. Dans le PowerShell connecté au VPS :

       sudo bash /srv/kozilou/gestion-immo/deploiement/vps/restaurer.sh ~/sauvegarde-gestion-immo-2026-12-17-20h00-00.zip

   Il affiche le nombre de biens, baux et loyers repris. Ouvrez **https://kozilou.fr** et connectez-vous comme d'habitude.

## 4. Banque (Enable Banking)
Dans l'appli sur kozilou.fr : **Réglages › Connexion à la banque**, copiez l'« Adresse de retour ».
Dans le Control Panel d'Enable Banking, ouvrez votre application et ajoutez-la dans **Allowed redirect URLs**
(gardez l'ancienne tant que PythonAnywhere sert de secours). Les comptes déjà connectés continuent sans rien refaire.

## 5. Mails depuis kozilou.fr (Brevo, gratuit jusqu'à 300 mails par jour)
1. Créez un compte sur brevo.com.
2. **Expéditeurs, domaines et IP dédiées › Domaines › Ajouter un domaine** : `kozilou.fr`. Brevo donne des lignes DNS
   (TXT « brevo-code », DKIM, DMARC) : ajoutez-les dans la zone DNS OVH de kozilou.fr, puis cliquez « Authentifier » dans Brevo.
3. **SMTP et API › SMTP** : notez l'identifiant (…@smtp-brevo.com) et générez une **clé SMTP**.
4. Sur le VPS :

       sudo bash /srv/kozilou/gestion-immo/deploiement/vps/configurer_mails.sh

5. Dans l'appli : **Paramètres › Mails › M'envoyer un mail de test**. Les mails partent de contact@kozilou.fr avec votre nom,
   les réponses arrivent sur votre adresse habituelle.

## 5 bis. Code de signature par SMS (facultatif)
Sans ce réglage, la signature électronique du bail marche déjà : le code de confirmation part par mail.
Pour l'envoyer par SMS (preuve plus solide, quelques centimes par code), au choix :
- **Brevo** (le compte des mails) : **SMTP et API › Clés API** → générer une clé API, puis acheter un pack de SMS ;
- **OVH** : commander un compte SMS (Télécom › SMS, environ 6 € HT les 100), puis créer des clés sur
  https://eu.api.ovh.com/createToken/ avec les droits `GET /sms/*` et `POST /sms/*`.

Puis sur le VPS :

       sudo bash /srv/kozilou/gestion-immo/deploiement/vps/configurer_sms.sh

Si un SMS ne part pas (plus de crédit, numéro fixe), le code part par mail tout seul.

## 6. Sauvegarde hors du serveur (Object Storage OVH, quelques centimes par mois)
Chaque nuit à 3 h, l'appli fait une sauvegarde complète (sur le serveur : une par jour sur 7 jours et une par semaine sur 4 semaines, plus les 2 dernières d'avant mise à jour). Pour en envoyer une copie ailleurs :
1. Espace client OVH › **Public Cloud** (créez un projet si besoin) › **Object Storage** › onglet **Utilisateurs S3** :
   créez un utilisateur, notez la **clé d'accès** et la **clé secrète**.
2. **Mes conteneurs › Créer un conteneur** : Standard, région **GRA**, nom `kozilou-sauvegardes`, rattaché à cet utilisateur, accès privé.
3. Sur le VPS :

       sudo bash /srv/kozilou/gestion-immo/deploiement/vps/configurer_sauvegarde_externe.sh

   Le script crée une **phrase secrète** et l'affiche une seule fois : rangez-la tout de suite dans Bitwarden.
   La copie est chiffrée avant de partir (OVH ne voit que des fichiers `….zip.bin` illisibles) : sans cette phrase,
   personne ne peut la relire, vous non plus.
4. Vérifier qu'elle se relit (à refaire tous les 6 mois ; l'appli en ligne n'est pas touchée) :

       sudo bash /srv/kozilou/gestion-immo/deploiement/vps/recuperer_sauvegarde_externe.sh

   Il télécharge la plus récente, la déchiffre, contrôle la base et affiche le nombre de biens, baux et loyers.
   Sur un nouveau serveur, il demande les clés OVH et la phrase secrète, puis `restaurer.sh` remet la sauvegarde en service.

## Ensuite, au quotidien
- **Mise à jour après une PR fusionnée** (remplace la commande PythonAnywhere) : `sudo kozilou-maj`
- Lancer les tâches de nuit à la main : `sudo systemctl start kozilou-nuit` — compte rendu : `sudo journalctl -u kozilou-nuit -n 30`
- Si l'appli ne répond pas : `sudo systemctl restart kozilou` — détail : `sudo journalctl -u kozilou -n 50`
- Mesurer la vitesse : `sudo kozilou-manage mesurer_pages`
- Revenir à une sauvegarde : `sudo bash /srv/kozilou/gestion-immo/deploiement/vps/restaurer.sh <fichier.zip>`

## À savoir
- Les liens déjà envoyés à des candidats (…pythonanywhere.com/candidature/…) pointent toujours vers PythonAnywhere :
  renvoyez le lien depuis kozilou.fr aux candidats en cours.
- L'abonnement agenda du téléphone change d'adresse : réabonnez-vous depuis kozilou.fr (page Agenda).
- Les calendriers Airbnb/Booking (liens .ics) se mettent à jour chaque nuit : ce n'était pas possible sur PythonAnywhere gratuit.
- La base reste SQLite (un simple fichier, copié tel quel depuis PythonAnywhere).
- **Espaces séparés** (Paramètres › Inscriptions) : chaque personne inscrite par un lien a son propre fichier,
  `donnees-espaces/espace-<n>.sqlite3`, et ses photos et pièces dans `prive/espaces/<n>/`. `db.sqlite3` garde les comptes
  et vos données. `sudo kozilou-maj` met à jour tous les fichiers ; la sauvegarde de nuit et `restaurer.sh` les
  prennent avec le reste. Désactiver un espace : Administration › Espaces (décocher « actif »).
