from django.contrib import admin

from apps.privacy.models import (
    DataExport,
    DeletionRequest,
    LegalAcceptance,
    LegalAnnouncement,
)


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


@admin.register(DataExport)
class DataExportAdmin(ReadOnlyAdmin):
    list_display = ('uuid', 'kind', 'requester', 'status', 'requested_at', 'expires_at')
    list_filter = ('kind', 'status')
    raw_id_fields = ('requester', 'organization')


@admin.register(DeletionRequest)
class DeletionRequestAdmin(ReadOnlyAdmin):
    list_display = (
        'kind',
        'subject_id',
        'status',
        'requested_by',
        'requested_at',
        'scheduled_for',
        'completed_at',
        'attempts',
    )
    list_filter = ('kind', 'status', 'requested_by')
    raw_id_fields = ('user', 'organization', 'requester')
