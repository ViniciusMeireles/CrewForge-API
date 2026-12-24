from datetime import date

from django.conf import settings
from django.utils import formats
from django.utils.functional import Promise
from django.utils.html import escape
from django.utils.translation import gettext_lazy as _

from apps.accounts.utils.language import resolve_recipient_language
from apps.billing.choices import DelinquencyReasonChoices
from apps.generics.mails.bases import CTAEmail, EmailBase
from apps.generics.utils.db import queue_on_commit
from apps.notifications.catalog import is_optional_email


def billing_url() -> str:
    base = (settings.FRONTEND_URL or '').rstrip('/')
    return f'{base}/management/billing'


class BillingEmail(EmailBase):
    """Billing notice sent to the billing email and the Owner (BR-30)."""

    template_name = 'accounts/emails/base.html'
    subject_template: str | Promise = ''
    content_template: str | Promise = ''

    def __init__(
        self,
        *,
        organization_name: str,
        plan_name: str = '',
        amount: str = '',
        ends_on: str = '',
        days: int = 0,
        reason: str = '',
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.organization_name = organization_name
        self.plan_name = plan_name
        self.amount = amount
        self.ends_on = ends_on
        self.days = days
        self.reason = reason
        self.cta = CTAEmail(url=billing_url(), text=str(_('Open plan and billing')))
        self.preferences_footer = is_optional_email(type(self).__name__)

    def _format(self, text: str | Promise, escape_names: bool = False) -> str:
        ends_on = (
            formats.date_format(date.fromisoformat(self.ends_on), 'DATE_FORMAT')
            if self.ends_on
            else ''
        )
        names = {
            'organization': self.organization_name,
            'plan': self.plan_name,
            'amount': f'R$ {self.amount}' if self.amount else '',
            'date': ends_on,
            'days': self.days,
        }
        if escape_names:
            names = {
                key: escape(value) if isinstance(value, str) else value
                for key, value in names.items()
            }
        return str(text).format(**names)

    def get_subject(self) -> str:
        return self._format(self.subject_template)

    def get_title(self) -> str:
        return self._format(self.subject_template)

    def get_content(self) -> str:
        return self._format(self.content_template, escape_names=True)

    @classmethod
    def get_preview_kwargs(cls, view=None) -> dict:
        kwargs = super().get_preview_kwargs(view=view)
        kwargs.update(
            {
                'organization_name': 'Acme Inc',
                'plan_name': 'Pro',
                'amount': '99.00',
                'ends_on': '2026-12-24',
                'days': 3,
            }
        )
        return kwargs


class TrialEndingEmail(BillingEmail):
    subject_template = _('The trial of {organization} ends on {date}')
    content_template = _(
        'The {plan} trial of {organization} ends on {date}. Choose a paid plan to keep '
        'its limits and features; otherwise it moves to the Free plan. Your data is '
        'kept.'
    )


class PaymentConfirmedEmail(BillingEmail):
    subject_template = _('Payment confirmed for {organization}')
    content_template = _(
        'We received the payment of {amount} for {organization}. Its {plan} plan is '
        'active.'
    )


class PlanChangedEmail(BillingEmail):
    subject_template = _('The plan of {organization} changed')
    content_template = _('{organization} is now on the {plan} plan.')


class CancellationScheduledEmail(BillingEmail):
    subject_template = _('The subscription of {organization} will end')
    content_template = _(
        'The {plan} subscription of {organization} ends on {date}. Then it moves to '
        'the Free plan and its limits. Your data is kept. You can resume the '
        'subscription until then.'
    )


class SubscriptionCanceledEmail(BillingEmail):
    subject_template = _('The subscription of {organization} ended')
    content_template = _(
        '{organization} moved to the Free plan. Your data is kept. You can choose a '
        'paid plan again at any time.'
    )


class DelinquencyEmail(BillingEmail):
    dispute_template: str | Promise = ''

    def get_content(self) -> str:
        if self.reason == DelinquencyReasonChoices.DISPUTE and self.dispute_template:
            return self._format(self.dispute_template, escape_names=True)
        return super().get_content()


class InvoiceOverdueEmail(DelinquencyEmail):
    subject_template = _('Payment overdue for {organization}')
    content_template = _(
        'The payment of {amount} for {organization} is overdue. Pay by {date} to keep '
        'full access.'
    )


class OrganizationRestrictedEmail(DelinquencyEmail):
    subject_template = _('{organization} is now read-only')
    content_template = _(
        '{organization} is read-only because a payment of {amount} is overdue. Pay it '
        'to get full access back. Otherwise, access is suspended on {date}.'
    )
    dispute_template = _(
        '{organization} is read-only because a payment of {amount} was disputed. '
        'Cancel the subscription to keep using the organization on the Free plan. '
        'Otherwise, access is suspended on {date}.'
    )


class OrganizationBillingSuspendedEmail(DelinquencyEmail):
    subject_template = _('{organization} was suspended for non-payment')
    content_template = _(
        'Nobody can use {organization} until the payment of {amount} is made. Without '
        'it, the subscription is closed on {date} and the organization moves to the '
        'Free plan. Your data is kept.'
    )
    dispute_template = _(
        'Nobody can use {organization} because a payment of {amount} was disputed. '
        'Cancel the subscription to use it on the Free plan now. Otherwise, the '
        'subscription is closed on {date}. Your data is kept.'
    )


class ClosureWarningEmail(DelinquencyEmail):
    subject_template = _('Your subscription will be closed on {date}')
    content_template = _(
        'The payment of {amount} for {organization} is still open. Pay it before '
        '{date} to keep the {plan} plan. On that day the subscription is closed and '
        'the organization moves to the Free plan. Your data is kept.'
    )
    dispute_template = _(
        'A payment of {amount} for {organization} is still disputed. On {date} the '
        'subscription is closed and the organization moves to the Free plan. Your data '
        'is kept.'
    )


def recipients(organization, email_class_name: str = '') -> list[tuple[str, str]]:
    from apps.billing.models.billing_profile import BillingProfile
    from apps.notifications.catalog import BILLING_EMAIL_KEYS, get_type
    from apps.notifications.services import wants_email

    found: list[tuple[str, str]] = []
    owner = organization.owner
    owner_language = resolve_recipient_language(owner.user if owner else None)
    if owner is not None and owner.user.email:
        found.append((owner.user.email, owner_language))
    profile = BillingProfile.objects.filter(organization=organization).first()
    profile_email = profile.email if profile is not None else ''
    if profile_email:
        language = owner_language
        if profile_email.lower() not in {email.lower() for email, _ in found}:
            found.append((profile_email, language))
    key = BILLING_EMAIL_KEYS.get(email_class_name)
    if owner is not None and key and not wants_email(owner.user, get_type(key)):
        owner_email = owner.user.email.lower()
        if owner_email != profile_email.lower():
            found = [item for item in found if item[0].lower() != owner_email]
    return found


def queue_billing_email(email_class_name: str, organization, **kwargs) -> None:
    from apps.generics.tasks import send_email
    from apps.notifications.services import notify_billing

    notify_billing(email_class_name, organization, kwargs)
    for email, language in recipients(organization, email_class_name):
        queue_on_commit(
            lambda email=email, language=language: send_email.apply_async(
                kwargs={
                    'email_class_path': f'apps.billing.emails.{email_class_name}',
                    'recipient_list': [email],
                    'kwargs': {'organization_name': organization.name, **kwargs},
                    'language': language,
                },
                countdown=1,
            ),
            f'{email_class_name} for organization {organization.pk}',
        )
