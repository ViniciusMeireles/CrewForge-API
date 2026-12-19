from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist

from apps.billing.choices import DELINQUENT_STATUSES, SubscriptionStatusChoices

ACTIVE = SubscriptionStatusChoices.ACTIVE
PAST_DUE = SubscriptionStatusChoices.PAST_DUE
RESTRICTED = SubscriptionStatusChoices.RESTRICTED
SUSPENDED = SubscriptionStatusChoices.SUSPENDED


def is_enabled() -> bool:
    return settings.BILLING_DELINQUENCY_ENABLED


def enforced_status(subscription) -> str:
    if subscription.is_delinquent and not is_enabled():
        return ACTIVE
    return subscription.status


def is_delinquent(subscription) -> bool:
    return enforced_status(subscription) in DELINQUENT_STATUSES


def organization_status(organization) -> str:
    """The enforced billing status, read without a query while the switch is off."""
    if not is_enabled():
        return ACTIVE
    try:
        return enforced_status(organization.subscription)
    except ObjectDoesNotExist:
        return ACTIVE
