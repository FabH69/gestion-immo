"""Écrans de la location courte durée et des charges LMNP."""
from django.contrib import admin, messages
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from .. import factures_sejour
from ..models import ChargeLMNP, ChargeLCD, FactureSejour, LigneFactureSejour, ParametresLCD, ReservationLCD, Lot
from .communs import LotsALouerMixin


@admin.register(ChargeLMNP)
class ChargeLMNPAdmin(admin.ModelAdmin):
    list_display = ["annee", "lot", "categorie", "libelle", "montant"]
    list_filter = ["annee", "lot__bien__proprietaire"]
    fields = ["lot", "annee", "categorie", "libelle", "montant"]

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "lot":
            kwargs["queryset"] = Lot.objects.filter(lmnp=True).select_related("bien")
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        initial.setdefault("annee", timezone.localdate().year - 1)
        return initial

    def changelist_view(self, request, extra_context=None):
        from ..views.compta import onglets

        extra_context = {**(extra_context or {}), "onglets": onglets("lmnp", "amortissements"), "libelle_regime": "LMNP",
                         "lien_regime": reverse("compta_lmnp"), "title": "Charges et amortissements LMNP"}
        return super().changelist_view(request, extra_context)

    def response_add(self, request, obj, post_url_continue=None):
        if "_continue" not in request.POST and "_addanother" not in request.POST:
            return redirect(f"{reverse('biens_lmnp')}?annee={obj.annee}")
        return super().response_add(request, obj, post_url_continue)


@admin.register(ReservationLCD)
class ReservationLCDAdmin(LotsALouerMixin, admin.ModelAdmin):
    list_display = ["arrivee", "depart", "nuits", "voyageur", "plateforme", "lot", "montant_brut", "commission", "frais_service", "taxe_sejour", "net", "annulee", "facture"]
    list_filter = ["plateforme", "lot", "annulee"]
    search_fields = ["voyageur", "reference"]
    date_hierarchy = "arrivee"
    navigation_par = "mois"

    @admin.display(description="nuits")
    def nuits(self, obj):
        return obj.nuits

    @admin.display(description="net (€)")
    def net(self, obj):
        return obj.net

    @admin.display(description="facture")
    def facture(self, obj):
        faite = obj.factures.order_by("-pk").first()
        if faite:
            return format_html('<a href="{}" target="_blank">N° {}</a>', reverse("facture_sejour_pdf", args=[faite.pk]), faite.numero)
        if obj.annulee:
            return "–"
        return format_html('<a class="button" href="{}?reservation={}">Facturer</a>',
                           reverse("admin:patrimoine_facturesejour_add"), obj.pk)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("factures")


@admin.register(ChargeLCD)
class ChargeLCDAdmin(admin.ModelAdmin):
    date_hierarchy = "debut"
    navigation_par = "mois"
    list_display = ["libelle", "lot", "montant_mensuel", "debut", "fin"]
    list_filter = ["lot"]


@admin.register(ParametresLCD)
class ParametresLCDAdmin(LotsALouerMixin, admin.ModelAdmin):
    list_display = ["lot", "menage_par_sejour", "consommables_par_sejour", "commission_gestion"]


class LigneFactureSejourInline(admin.TabularInline):
    model = LigneFactureSejour
    fields = ["ordre", "designation", "detail", "quantite", "unite", "prix_unitaire"]
    extra = 0

    def get_extra(self, request, obj=None, **kwargs):
        if obj is None:
            return len(getattr(request, "_lignes_facture", [])) or 3
        return 0


@admin.register(FactureSejour)
class FactureSejourAdmin(admin.ModelAdmin):
    """Facture remise au voyageur : pré-remplie depuis la réservation et le propriétaire du logement, tout reste modifiable."""
    inlines = [LigneFactureSejourInline]
    list_display = ["numero", "date_emission", "client_nom", "loueur_nom", "lot", "arrivee", "depart", "montant", "pdf"]
    list_filter = ["lot", "plateforme"]
    search_fields = ["numero", "client_nom", "reference"]
    date_hierarchy = "date_emission"
    autocomplete_fields = []
    raw_id_fields = ["reservation"]
    readonly_fields = ["apercu"]
    fieldsets = [
        (None, {"fields": ["apercu", "numero", "date_emission", "lot", "reservation"]}),
        ("Loueur (entité qui facture)", {"fields": ["loueur_nom", "loueur_activite", "loueur_adresse", "loueur_siren", "loueur_email"],
                                         "description": "Repris automatiquement du propriétaire du logement (SCI, nom propre…). "
                                                        "Laissez le nom vide pour le reprendre à l'enregistrement."}),
        ("Facturé à", {"fields": ["client_nom", "client_adresse", "client_siren"]}),
        ("Séjour", {"fields": ["logement", "logement_adresse", "arrivee", "depart", "voyageurs", "plateforme", "reference"]}),
        ("Règlement et mentions", {"fields": ["reglement", "reglement_virement", "mentions"]}),
    ]

    @admin.display(description="total TTC")
    def montant(self, obj):
        from .communs import euros_liste
        return euros_liste(obj.total)

    @admin.display(description="PDF")
    def pdf(self, obj):
        return format_html('<a href="{}" target="_blank">Ouvrir</a>', reverse("facture_sejour_pdf", args=[obj.pk]))

    @admin.display(description="facture")
    def apercu(self, obj):
        if obj and obj.pk:
            return format_html('<a class="button" href="{}" target="_blank">Voir la facture (PDF)</a>', reverse("facture_sejour_pdf", args=[obj.pk]))
        return "Le PDF sera disponible après l'enregistrement."

    def _source(self, request):
        reservation = ReservationLCD.objects.filter(pk=request.GET.get("reservation") or 0).select_related("lot__bien__proprietaire").first()
        lot = None if reservation else Lot.objects.filter(pk=request.GET.get("lot") or 0).select_related("bien__proprietaire").first()
        return reservation, lot

    def get_changeform_initial_data(self, request):
        reservation, lot = self._source(request)
        initial, lignes = factures_sejour.valeurs_initiales(reservation, lot)
        request._lignes_facture = lignes
        return {**initial, **super().get_changeform_initial_data(request)}

    def get_formset_kwargs(self, request, obj, inline, prefix):
        kwargs = super().get_formset_kwargs(request, obj, inline, prefix)
        if obj.pk is None and request.method == "GET" and isinstance(inline, LigneFactureSejourInline):
            if not hasattr(request, "_lignes_facture"):
                self.get_changeform_initial_data(request)
            kwargs["initial"] = request._lignes_facture
        return kwargs

    def add_view(self, request, form_url="", extra_context=None):
        if request.method == "GET":
            self.get_changeform_initial_data(request)
        return super().add_view(request, form_url, extra_context)

    def save_model(self, request, obj, form, change):
        if obj.reservation_id and not obj.lot_id:
            obj.lot_id = obj.reservation.lot_id
        factures_sejour.completer_loueur(obj)
        super().save_model(request, obj, form, change)

    def response_add(self, request, obj, post_url_continue=None):
        messages.success(request, format_html('Facture {} enregistrée. <a href="{}" target="_blank">Ouvrir le PDF</a>',
                                              obj.numero, reverse("facture_sejour_pdf", args=[obj.pk])))
        return redirect(reverse("admin:patrimoine_facturesejour_change", args=[obj.pk]))
