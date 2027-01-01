# Reprise ponctuelle (2027-01-01, demandée par Fabien) : loyers de janvier 2027 « payés en partie » chez BOUVET (Chazay,
# 653,33 €) et RANDRIANIONY (Villeurbanne Studio, 498 €). Le virement d'entrée du relevé (dépôt + premier loyer au
# prorata) avait été validé alors que le premier loyer était déjà payé par un paiement repris de l'historique : sa part
# loyer était restée en avance, puis s'était imputée sur janvier (et comptait en recette 2026 une 2e fois).
# Le virement du relevé remplace maintenant le paiement en double (annulé, gardé dans l'historique), l'avance est retirée
# de janvier, qui redevient à payer. Voir rapprochement.corriger_doublons_entree. Relancé, il ne change rien.
from patrimoine import rapprochement

_messages = rapprochement.corriger_doublons_entree()
for _m in _messages:
    print(f"    {_m}")
if not _messages:
    print("    Doublons du virement d'entrée : rien à corriger.")
