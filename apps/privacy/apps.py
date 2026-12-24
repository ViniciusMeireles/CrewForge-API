from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class PrivacyConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.privacy'
    verbose_name = _('Privacy')

    def ready(self):
        from apps.privacy import checks  # noqa: F401
        from apps.privacy.registry import registry

        registry()
