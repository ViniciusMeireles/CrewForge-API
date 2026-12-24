from collections.abc import Iterator
from dataclasses import dataclass, field

from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _

from apps.notifications.choices import (
    NotificationCategoryChoices as Category,
)
from apps.notifications.choices import (
    NotificationKindChoices as Kind,
)

BILLING_LINK = '/management/billing'


@dataclass(frozen=True)
class NotificationType:
    key: str
    category: str
    kind: str
    label: str | Promise
    title: str | Promise
    text: str | Promise = ''
    link: str | None = None
    mandatory: bool | None = False
    preference: str = ''
    email_class: str | None = None
    role_params: tuple[str, ...] = field(default_factory=tuple)
    date_params: tuple[str, ...] = field(default_factory=tuple)
    amount_params: tuple[str, ...] = field(default_factory=tuple)

    @property
    def preference_key(self) -> str:
        return self.preference or self.key

    @property
    def in_preferences(self) -> bool:
        return self.mandatory is not None

    @property
    def is_organization_kind(self) -> bool:
        return self.kind == Kind.ORGANIZATION


def _billing(key: str, label, title, text, mandatory: bool = False):
    return NotificationType(
        key=key,
        category=Category.BILLING,
        kind=Kind.ORGANIZATION,
        label=label,
        title=title,
        text=text,
        link=BILLING_LINK,
        mandatory=mandatory,
        date_params=('date',),
        amount_params=('amount',),
    )


_TYPES = (
    _billing(
        'billing.trial_ending',
        _('Trial ending'),
        _('The trial of {organization} ends on {date}'),
        _('Choose a plan to keep using it.'),
    ),
    _billing(
        'billing.payment_confirmed',
        _('Payment confirmed'),
        _('Payment confirmed for {organization}'),
        _('Invoice of {amount} paid.'),
    ),
    _billing(
        'billing.plan_changed',
        _('Plan changed'),
        _('The plan of {organization} changed'),
        _('Now on {plan}.'),
    ),
    _billing(
        'billing.cancellation_scheduled',
        _('Cancellation scheduled'),
        _('The subscription of {organization} will end'),
        _('It ends on {date}.'),
    ),
    _billing(
        'billing.subscription_ended',
        _('Subscription ended'),
        _('The subscription of {organization} ended'),
        _('It is now on the free plan.'),
    ),
    _billing(
        'billing.invoice_overdue',
        _('Payment overdue'),
        _('Payment overdue for {organization}'),
        _('Pay by {date} to avoid restrictions.'),
        mandatory=True,
    ),
    _billing(
        'billing.restricted',
        _('Organization read-only'),
        _('{organization} is now read-only'),
        _('Pay the overdue invoice to restore access.'),
        mandatory=True,
    ),
    _billing(
        'billing.suspended',
        _('Suspended for non-payment'),
        _('{organization} was suspended for non-payment'),
        _('Only the owner can enter, to pay.'),
        mandatory=True,
    ),
    _billing(
        'billing.closure_warning',
        _('Closure warning'),
        _('Your subscription will be closed on {date}'),
        _('{organization} moves to the free plan.'),
        mandatory=True,
    ),
    NotificationType(
        key='invitation.received',
        category=Category.INVITATIONS,
        kind=Kind.ACCOUNT,
        label=_('Invitation received'),
        title=_('{organization} invited you as {role}'),
        link='/invitations/received',
        mandatory=None,
        role_params=('role',),
    ),
    NotificationType(
        key='invitation.accepted',
        category=Category.INVITATIONS,
        kind=Kind.ORGANIZATION,
        label=_('Invitation answered'),
        title=_('{email} accepted the invitation as {role}'),
        link='/management/invitations',
        preference='invitation.answered',
        email_class='apps.accounts.emails.InvitationAnsweredEmail',
        role_params=('role',),
    ),
    NotificationType(
        key='invitation.declined',
        category=Category.INVITATIONS,
        kind=Kind.ORGANIZATION,
        label=_('Invitation answered'),
        title=_('{email} declined the invitation as {role}'),
        link='/management/invitations',
        preference='invitation.answered',
        email_class='apps.accounts.emails.InvitationAnsweredEmail',
        role_params=('role',),
    ),
    NotificationType(
        key='member.role_changed',
        category=Category.MEMBERSHIP,
        kind=Kind.ORGANIZATION,
        label=_('Role changed'),
        title=_('Your role in {organization} changed from {previous_role} to {role}'),
        link='/dashboard',
        email_class='apps.accounts.emails.RoleChangedEmail',
        role_params=('previous_role', 'role'),
    ),
    NotificationType(
        key='member.removed',
        category=Category.MEMBERSHIP,
        kind=Kind.ACCOUNT,
        label=_('Removed from an organization'),
        title=_('You were removed from {organization}'),
        email_class='apps.accounts.emails.MemberRemovedEmail',
    ),
    NotificationType(
        key='organization.suspended',
        category=Category.ORGANIZATION,
        kind=Kind.ACCOUNT,
        label=_('Organization suspended'),
        title=_('Your organization {organization} was suspended'),
        text=_("Its members can't access it until it is reactivated."),
        mandatory=True,
    ),
    NotificationType(
        key='organization.reactivated',
        category=Category.ORGANIZATION,
        kind=Kind.ACCOUNT,
        label=_('Organization reactivated'),
        title=_('Your organization {organization} is active again'),
        text=_('Its members can access it again.'),
        link='/select-organization',
        mandatory=True,
    ),
    NotificationType(
        key='organization.ownership_received',
        category=Category.ORGANIZATION,
        kind=Kind.ACCOUNT,
        label=_('Ownership transferred'),
        title=_('You are now the owner of {organization}'),
        link='/select-organization',
        mandatory=True,
        preference='organization.ownership_transferred',
    ),
    NotificationType(
        key='organization.ownership_transferred',
        category=Category.ORGANIZATION,
        kind=Kind.ACCOUNT,
        label=_('Ownership transferred'),
        title=_('Ownership of {organization} was transferred'),
        text=_('You remain a member as an admin.'),
        link='/select-organization',
        mandatory=True,
    ),
    NotificationType(
        key='legal.terms_updated',
        category=Category.ACCOUNT,
        kind=Kind.ACCOUNT,
        label=_('Document updated'),
        title=_('We updated the Terms of Use'),
        text=_("You don't need to do anything."),
        link='/legal/terms',
        mandatory=None,
    ),
    NotificationType(
        key='legal.privacy_updated',
        category=Category.ACCOUNT,
        kind=Kind.ACCOUNT,
        label=_('Document updated'),
        title=_('We updated the Privacy Policy'),
        text=_("You don't need to do anything."),
        link='/legal/privacy',
        mandatory=None,
    ),
    NotificationType(
        key='export.ready',
        category=Category.ACCOUNT,
        kind=Kind.ACCOUNT,
        label=_('Data export ready'),
        title=_('Your data export is ready'),
        text=_('Available until {date}.'),
        link='/profile/privacy',
        mandatory=None,
        date_params=('date',),
    ),
    NotificationType(
        key='export.failed',
        category=Category.ACCOUNT,
        kind=Kind.ACCOUNT,
        label=_('Data export failed'),
        title=_("We couldn't prepare your export"),
        text=_('Request it again.'),
        link='/profile/privacy',
        mandatory=None,
    ),
)

CATALOG: dict[str, NotificationType] = {entry.key: entry for entry in _TYPES}

BILLING_EMAIL_KEYS: dict[str, str] = {
    'TrialEndingEmail': 'billing.trial_ending',
    'PaymentConfirmedEmail': 'billing.payment_confirmed',
    'PlanChangedEmail': 'billing.plan_changed',
    'CancellationScheduledEmail': 'billing.cancellation_scheduled',
    'SubscriptionCanceledEmail': 'billing.subscription_ended',
    'InvoiceOverdueEmail': 'billing.invoice_overdue',
    'OrganizationRestrictedEmail': 'billing.restricted',
    'OrganizationBillingSuspendedEmail': 'billing.suspended',
    'ClosureWarningEmail': 'billing.closure_warning',
}

ORGANIZATION_NOTICE_KEYS: dict[str, str] = {
    'OrganizationSuspendedEmail': 'organization.suspended',
    'OrganizationReactivatedEmail': 'organization.reactivated',
    'OwnershipTransferredNewOwnerEmail': 'organization.ownership_received',
    'OwnershipTransferredPreviousOwnerEmail': 'organization.ownership_transferred',
    'OwnershipTransferredByOwnerNewOwnerEmail': 'organization.ownership_received',
    'OwnershipTransferredByOwnerPreviousOwnerEmail': (
        'organization.ownership_transferred'
    ),
}


def get_type(key: str) -> NotificationType:
    return CATALOG[key]


def find_type(key: str) -> NotificationType | None:
    return CATALOG.get(key)


def preference_entries() -> Iterator[NotificationType]:
    seen: set[str] = set()
    for entry in CATALOG.values():
        if not entry.in_preferences or entry.preference_key in seen:
            continue
        seen.add(entry.preference_key)
        yield entry


def preference_entry(preference_key: str) -> NotificationType | None:
    return next(
        (e for e in preference_entries() if e.preference_key == preference_key),
        None,
    )


def is_optional_email(email_class_name: str) -> bool:
    key = BILLING_EMAIL_KEYS.get(email_class_name)
    return key is not None and CATALOG[key].mandatory is False
