from django.contrib import admin

from apps.privacy.models import LegalAcceptance, LegalAnnouncement


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LegalAcceptance)
class LegalAcceptanceAdmin(ReadOnlyAdmin):
    list_display = ('user', 'document', 'version', 'language', 'accepted_at')
    list_filter = ('document', 'version', 'language')
    raw_id_fields = ('user',)


@admin.register(LegalAnnouncement)
class LegalAnnouncementAdmin(ReadOnlyAdmin):
    list_display = ('document', 'version', 'completed_at')
