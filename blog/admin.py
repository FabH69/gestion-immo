from django.contrib import admin
from django.utils.html import format_html

from .models import Article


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
