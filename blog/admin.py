import csv

from django.contrib import admin
from django.http import HttpResponse
from django.utils.html import format_html

from .models import Article, DemandeGuide


@admin.register(Article)
class ArticleAdmin(admin.ModelAdmin):
    list_display = ("titre", "theme", "date_publication", "publie", "voir")
    list_filter = ("publie", "theme")
    list_editable = ("publie",)
    search_fields = ("titre", "chapeau", "contenu")
    prepopulated_fields = {"slug": ("titre",)}
    fieldsets = [
        (None, {"fields": ("titre", "theme", "chapeau", "contenu")}),
        ("Référencement Google et partage", {"fields": ("titre_seo", "meta_description", "mot_cle", "image_partage"),
                                             "description": "Facultatif : vides, le titre et le résumé sont repris. "
                                                            "Une rubrique « ## Questions fréquentes » avec des ### questions "
                                                            "est envoyée à Google comme FAQ."}),
        ("Publication", {"fields": ("publie", "date_publication", "slug")}),
    ]

    @admin.display(description="Sur le site")
    def voir(self, obj):
        if not obj.pk:
            return ""
        libelle = "Voir l'article ↗" if obj.publie else "Aperçu du brouillon ↗"
        return format_html('<a href="{}" target="_blank" rel="noopener">{}</a>', obj.get_absolute_url(), libelle)


@admin.register(DemandeGuide)
class DemandeGuideAdmin(admin.ModelAdmin):
    list_display = ("email", "prenom", "accepte_nouvelles", "cree_le", "nombre")
    list_filter = ("accepte_nouvelles",)
    search_fields = ("email", "prenom")
    readonly_fields = ("email", "accepte_nouvelles", "cree_le", "derniere_demande", "nombre")
    actions = ["exporter_csv"]

    def has_add_permission(self, request):
        return False  # les demandes viennent seulement du formulaire public

    @admin.action(description="Exporter en CSV (pour Brevo ou Excel)")
    def exporter_csv(self, request, queryset):
        reponse = HttpResponse(content_type="text/csv; charset=utf-8")
        reponse["Content-Disposition"] = 'attachment; filename="demandes-guide-debutant.csv"'
        reponse.write("\ufeff")  # pour qu'Excel lise bien les accents
        ecrivain = csv.writer(reponse, delimiter=";")
        ecrivain.writerow(["email", "prenom", "accepte_nouvelles", "premiere_demande"])
        for d in queryset:
            ecrivain.writerow([d.email, d.prenom, "oui" if d.accepte_nouvelles else "non", d.cree_le.strftime("%d/%m/%Y")])
        return reponse
