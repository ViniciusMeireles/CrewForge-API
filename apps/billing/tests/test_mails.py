from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import translation

from apps.accounts.factories.organizations import OrganizationFactory
from apps.billing import emails
from apps.billing.factories.payments import BillingProfileFactory

EMAILS = (
    'TrialEndingEmail',
    'PaymentConfirmedEmail',
    'PlanChangedEmail',
    'CancellationScheduledEmail',
    'SubscriptionCanceledEmail',
    'InvoiceOverdueEmail',
    'OrganizationRestrictedEmail',
    'OrganizationBillingSuspendedEmail',
)
KWARGS = {
    'organization_name': 'Acme <b>Inc</b>',
    'plan_name': 'Pro',
    'amount': '99.00',
    'ends_on': '2026-12-24',
    'days': 3,
}


@override_settings(FRONTEND_URL='https://app.example.com')
class BillingEmailTestCase(TestCase):
    def test_each_email_renders_in_both_languages(self):
        for name in EMAILS:
            for language in ('en-us', 'pt-br'):
                with (
                    self.subTest(email=name, language=language),
                    translation.override(language),
                ):
                    email = getattr(emails, name)(
                        recipient_list=['owner@acme.com'], **KWARGS
                    )
                    message = email.get_message()
                    self.assertIn('Acme', message.subject)
                    html = message.alternatives[0][0]
                    self.assertIn('https://app.example.com/management/billing', html)
                    self.assertNotIn('<b>Inc</b>', html)

    def test_amount_and_date_follow_the_language(self):
        kwargs = {**KWARGS, 'amount': '1234.50', 'ends_on': '2026-12-01'}
        for language, amount, day in (
            ('pt-br', 'R$ 1.234,50', '1 de dezembro de 2026'),
            ('en-us', 'R$ 1,234.50', 'Dec. 1, 2026'),
        ):
            with self.subTest(language=language), translation.override(language):
                email = emails.InvoiceOverdueEmail(
                    recipient_list=['owner@acme.com'], **kwargs
                )
                self.assertIn(amount, email.get_content())
                self.assertIn(day, email.get_content())

    def test_the_closure_warning_names_the_day_and_the_organization(self):
        for reason, word in (('overdue', 'Pay it before'), ('dispute', 'disputed')):
            with self.subTest(reason=reason), translation.override('en-us'):
                email = emails.ClosureWarningEmail(
                    recipient_list=['owner@acme.com'], reason=reason, **KWARGS
                )
                self.assertIn('Dec. 24, 2026', email.get_subject())
                self.assertIn(word, email.get_content())
                self.assertIn('Acme &lt;b&gt;', email.get_content())

    def test_a_dispute_does_not_ask_for_a_payment(self):
        with translation.override('en-us'):
            email = emails.OrganizationRestrictedEmail(
                recipient_list=['owner@acme.com'], reason='dispute', **KWARGS
            )
            self.assertIn('was disputed', email.get_content())
            self.assertNotIn('Pay it', email.get_content())

    def test_recipients_are_deduplicated(self):
        organization = OrganizationFactory()
        owner_email = organization.owner.user.email
        BillingProfileFactory(organization=organization, email=owner_email.upper())
        self.assertEqual(
            [email for email, _ in emails.recipients(organization)], [owner_email]
        )

    def test_billing_email_and_owner_both_receive(self):
        organization = OrganizationFactory()
        BillingProfileFactory(organization=organization, email='finance@acme.com')
        with self.captureOnCommitCallbacks(execute=True):
            emails.queue_billing_email(
                'PlanChangedEmail', organization, plan_name='Pro'
            )
        self.assertEqual(
            sorted(message.to[0] for message in mail.outbox),
            sorted([organization.owner.user.email, 'finance@acme.com']),
        )

    def test_unknown_email_module_is_refused(self):
        from apps.generics.tasks import send_email

        with (
            mock.patch('apps.billing.emails.PlanChangedEmail.send') as send,
            self.assertLogs('apps.generics.tasks', 'ERROR'),
        ):
            send_email.apply(
                kwargs={
                    'email_class_path': 'apps.other.Email',
                    'recipient_list': ['x@y.z'],
                    'kwargs': {},
                }
            )
        send.assert_not_called()
