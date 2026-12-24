from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class NotificationsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.notifications'
    verbose_name = _('Notifications')

    def ready(self):
        from apps.audit.choices import CHANGE_FIELD_LABELS
        from apps.notifications.catalog import preference_entries

        for entry in preference_entries():
            CHANGE_FIELD_LABELS.setdefault(entry.preference_key, entry.label)
