from django.db import models
from django.utils.translation import gettext_lazy as _


class LegalDocumentChoices(models.TextChoices):
    TERMS = 'terms', _('Terms of Use')
    PRIVACY = 'privacy', _('Privacy Policy')


class LegalVersionKindChoices(models.TextChoices):
    RELEVANT = 'relevant', _('Relevant')
    MINOR = 'minor', _('Minor')


class LegalBlockTypeChoices(models.TextChoices):
    PARAGRAPH = 'paragraph', _('Paragraph')
    LIST = 'list', _('List')
