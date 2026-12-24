from django.db import models
from django.utils.translation import gettext_lazy as _


class NotificationCategoryChoices(models.TextChoices):
    BILLING = 'billing', _('Billing')
    INVITATIONS = 'invitations', _('Invitations')
    MEMBERSHIP = 'membership', _('Membership')
    ORGANIZATION = 'organization', _('Organization')
    ACCOUNT = 'account', _('Account')


class NotificationKindChoices(models.TextChoices):
    ORGANIZATION = 'organization', _('Organization')
    ACCOUNT = 'account', _('Account')
