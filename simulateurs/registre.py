"""Liste des simulateurs, dans l'ordre d'affichage.

Ajouter un simulateur :
1. le calcul dans `calculs/<nom>.py` (fonctions pures, testées) ;
2. le formulaire dans `forms.py` et la vue dans `views.py` ;
3. le gabarit `templates/simulateurs/<nom>.html` (qui étend `simulateurs/base.html`) ;
4. une ligne ci-dessous. L'adresse (/simulateurs/<slug>/), la page d'accueil et le menu de l'appli suivent d'eux-mêmes.
Un simulateur sans vue (`vue=None`) s'affiche « bientôt » sur la page d'accueil, sans lien.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Simulateur:
    slug: str
    titre: str
    accroche: str
    emoji: str
    vue: str | None = None  # nom de la fonction dans simulateurs/views.py
    vedette: bool = False   # mis en avant (grande carte en tête de la page d'accueil)
    en_test: bool = False   # en test : réservé aux administrateurs tant que SIMULATEUR_INVEST_RESERVE_ADMIN est actif

    @property
    def reserve_admin(self):
        from django.conf import settings

        return self.en_test and settings.SIMULATEUR_INVEST_RESERVE_ADMIN

    def visible_pour(self, user):
        return not self.reserve_admin or bool(user and user.is_authenticated and user.is_superuser)

    @property
    def disponible(self):
        return self.vue is not None

    @property
    def nom_url(self):
        return f"simulateurs:{self.slug}"


SIMULATEURS = [
    Simulateur("rentabilite", "Investissement locatif",
               "Immeuble ou appartement : rentabilité, cash-flow, 6 régimes fiscaux et prix à négocier.", "📈", "rentabilite",
               vedette=True, en_test=True),  # Fabien le teste avant d'en faire une option payante (2026-12-23)
    Simulateur("frais-de-notaire", "Frais de notaire",
               "Ancien ou neuf, avec les droits de mutation 2026 de votre département.", "🏛️", "frais_notaire"),
    Simulateur("pret-immobilier", "Mensualités d'un prêt",
               "Mensualité, assurance, coût total, TAEG et tableau d'amortissement.", "🏦", "pret"),
    Simulateur("capacite-emprunt", "Capacité d'emprunt",
               "Combien la banque peut vous prêter, et pour quel prix d'achat, selon la règle des 35 %.", "💶",
               "capacite_emprunt"),
    Simulateur("plus-value", "Plus-value à la revente",
               "Impôt et prélèvements sociaux selon la durée de détention, LMNP et SCI à l'IR compris.", "🏷️", "plus_value"),
]


def disponibles():
    return [s for s in SIMULATEURS if s.disponible]


def visibles(user):
    """Simulateurs à montrer à cette personne (les simulateurs en test sont cachés aux autres qu'aux administrateurs)."""
    return [s for s in SIMULATEURS if s.visible_pour(user)]
