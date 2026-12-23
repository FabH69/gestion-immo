from django.urls import path

from . import views
from .registre import disponibles

app_name = "simulateurs"

_r = views.reserve_admin  # module investisseur en test : administrateurs seulement (voir registre.en_test et SIMULATEUR_INVEST_RESERVE_ADMIN)

urlpatterns = [path("", views.accueil, name="accueil")] + [
    path(f"{s.slug}/", _r(getattr(views, s.vue)) if s.en_test else getattr(views, s.vue), name=s.slug)
    for s in disponibles()
] + [
    # module investisseur (en test, administrateurs seulement) : calcul, enregistrement, dossier banque
    path("rentabilite/calcul/", _r(views.rentabilite_calcul), name="rentabilite_calcul"),
    path("rentabilite/prix-du-marche/", _r(views.rentabilite_dvf), name="rentabilite_dvf"),
    path("rentabilite/verifier-dpe/", _r(views.rentabilite_dpe), name="rentabilite_dpe"),
    path("rentabilite/mes-simulations/", _r(views.mes_simulations), name="mes_simulations"),
    path("rentabilite/enregistrer/", _r(views.simulation_enregistrer), name="simulation_enregistrer"),
    path("rentabilite/<int:pk>/", _r(views.simulation), name="simulation"),
    path("rentabilite/<int:pk>/dupliquer/", _r(views.simulation_dupliquer), name="simulation_dupliquer"),
    path("rentabilite/<int:pk>/devis/", _r(views.simulation_devis), name="simulation_devis"),
    path("rentabilite/<int:pk>/dossier-banque/", _r(views.simulation_dossier), name="simulation_dossier"),
    path("rentabilite/<int:pk>/dossier-banque/imprimer/", _r(views.simulation_dossier_imprimer), name="simulation_dossier_imprimer"),
    path("rentabilite/<int:pk>/dossier-banque/photos/", _r(views.simulation_dossier_photo), name="simulation_dossier_photo"),
    path("rentabilite/<int:pk>/supprimer/", _r(views.simulation_supprimer), name="simulation_supprimer"),
    path("rentabilite/<int:pk>/creer-le-bien/", _r(views.simulation_creer_bien), name="simulation_creer_bien"),
]
