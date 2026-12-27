from django.contrib import admin

from .models import Espace, Membre


class MembreEnLigne(admin.TabularInline):
    model = Membre
    extra = 0
    fields = ["utilisateur", "role", "ajoute_le"]
    readonly_fields = ["utilisateur", "ajoute_le"]
    can_delete = False


@admin.register(Espace)
class EspaceAdmin(admin.ModelAdmin):
    """Liste des espaces séparés (administrateur du site seulement) : on peut en désactiver un."""

    list_display = ["pk", "nom", "cree_le", "actif"]
    fields = ["nom", "actif", "cree_le"]
    readonly_fields = ["cree_le"]
    inlines = [MembreEnLigne]

    def has_module_permission(self, request):
        return request.user.is_superuser and getattr(request, "espace", None) is None

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
