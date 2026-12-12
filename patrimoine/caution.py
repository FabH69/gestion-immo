"""Acte de cautionnement rempli depuis le modèle Word : texte au singulier quand il n'y a qu'un garant."""
from .word import adaptateur_remplacements


def remplacements_un_garant(garant):
    """Formules du modèle (écrites pour plusieurs garants) mises au singulier, accordées à la civilité du garant."""
    soussigne = "Je soussignée" if getattr(garant, "civilite", "") == "Mme" else "Je soussigné"
    return [
        ("LA OU LES CAUTION(S)", "LA CAUTION"),
        ("Nous soussignés", soussigne),
        ("déclarons nous porter", "déclare me porter"),
        ("nous renonçons", "je renonce"),
        ("Nous avons pris connaissance", "J’ai pris connaissance"),
        ("Nous nous engageons à rembourser sur nos revenus et sur nos biens personnels",
         "Je m’engage à rembourser sur mes revenus et sur mes biens personnels"),
        ("Nous confirmons avoir", "Je confirme avoir"),
        ("de notre engagement", "de mon engagement"),
        ("Nous reconnaissons avoir", "Je reconnais avoir"),
    ]


def adaptateur_caution(garants):
    """Adaptateur du modèle d'acte de cautionnement : singulier avec un seul garant, rien à changer sinon."""
    if len(garants) == 1:
        return adaptateur_remplacements(remplacements_un_garant(garants[0]))
    return None
