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


class DataSubjectChoices(models.TextChoices):
    USER = 'user', _('User')
    ORGANIZATION = 'organization', _('Organization')


class DataExportStatusChoices(models.TextChoices):
    IN_PROGRESS = 'in_progress', _('In progress')
    READY = 'ready', _('Ready')
    FAILED = 'failed', _('Failed')
    EXPIRED = 'expired', _('Expired')


class DataExportFailureChoices(models.TextChoices):
    ERROR = 'error', _('Error')
    TIMEOUT = 'timeout', _('Time limit exceeded')
    TOO_LARGE = 'too_large', _('Too large')


class DeletionStatusChoices(models.TextChoices):
    SCHEDULED = 'scheduled', _('Scheduled')
    PROCESSING = 'processing', _('Processing')
    COMPLETED = 'completed', _('Completed')
    CANCELED = 'canceled', _('Canceled')


class DeletionRequesterChoices(models.TextChoices):
    HOLDER = 'holder', _('Holder')
    PLATFORM = 'platform', _('Platform')
    SYSTEM = 'system', _('System')


LISTED_DELETION_CHOICES = [
    choice
    for choice in DeletionStatusChoices.choices
    if choice[0] != DeletionStatusChoices.CANCELED
]
