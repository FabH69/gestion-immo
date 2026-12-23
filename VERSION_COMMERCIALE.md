# À retirer ou couper dans la version commercialisable

Options utiles pour la gestion de Fabien, mais à ne pas laisser aux autres bailleurs.

| Option | Où | Comment la couper | Pourquoi |
|---|---|---|---|
| Bouton « Conserver » du chevauchement de baux (PR 259) | Fiche du bail (bandeau), Restituer le dépôt | `OPTION_CONSERVER_LOYER_PREAVIS = False` dans `config/settings.py` (ou variable d'environnement `OPTION_CONSERVER_LOYER_PREAVIS=0`) ; puis retirer le bouton, la vue `conserver_loyer_bail` et le champ `Bail.loyer_conserve_preavis` | Garde le loyer de l'ancien locataire jusqu'à la fin de son préavis alors que le logement est reloué : contraire à la loi du 6 juillet 1989, art. 15. Réglage coupé : les baux déjà « conservés » se voient de nouveau proposer l'arrêt du loyer. |
