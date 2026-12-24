from django.contrib import admin

from apps.notifications.models import Notification, NotificationPreference


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ('id', 'type', 'user', 'organization', 'read_at', 'created_at')
    list_filter = ('type',)
    raw_id_fields = ('user', 'organization')
    readonly_fields = (
        'user',
        'organization',
        'type',
        'params',
        'read_at',
        'created_at',
    )

    def has_add_permission(self, request):
        return False


@admin.register(NotificationPreference)
class NotificationPreferenceAdmin(admin.ModelAdmin):
    list_display = ('user', 'type', 'email', 'updated_at')
    list_filter = ('type', 'email')
    raw_id_fields = ('user',)
