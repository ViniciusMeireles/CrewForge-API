from django.test import TestCase

from apps.billing.emails import queue_billing_email
from apps.billing.factories.payments import BillingProfileFactory
from apps.notifications.catalog import BILLING_EMAIL_KEYS
from apps.notifications.factories import NotificationPreferenceFactory
from apps.notifications.models import Notification
from apps.notifications.tests.helpers import OrganizationSetupMixin, queued

KWARGS = {'plan_name': 'Pro', 'amount': '99.00', 'ends_on': '2026-12-24'}


class BillingTriggerTestCase(OrganizationSetupMixin, TestCase):
    def setUp(self):
        self.make_organization()
        self.profile = BillingProfileFactory(organization=self.organization)

    def send(self, email_class: str):
        with self.capture_emails() as apply_async:
            queue_billing_email(email_class, self.organization, **KWARGS)
        return apply_async

    def test_each_billing_email_notifies_owner_and_admins(self):
        for email_class, key in BILLING_EMAIL_KEYS.items():
            with self.subTest(email_class=email_class):
                Notification.objects.all().delete()
                self.send(email_class)
                rows = Notification.objects.filter(type=key)
                self.assertEqual(
                    set(rows.values_list('user_id', flat=True)),
                    {self.owner.user_id, self.admin.user_id},
                )
                self.assertTrue(
                    all(row.organization_id == self.organization.pk for row in rows)
                )
                self.assertEqual(
                    rows.first().params,
                    {
                        'organization': 'Acme Inc',
                        'plan': 'Pro',
                        'amount': '99.00',
                        'date': '2026-12-24',
                    },
                )

    def test_managers_and_members_are_not_notified(self):
        self.send('PaymentConfirmedEmail')
        users = set(Notification.objects.values_list('user_id', flat=True))
        self.assertNotIn(self.manager.user_id, users)
        self.assertNotIn(self.member.user_id, users)

    def test_emails_keep_their_recipients(self):
        apply_async = self.send('PaymentConfirmedEmail')
        self.assertEqual(
            sorted(recipients[0] for _, recipients, _ in queued(apply_async)),
            sorted([self.owner.user.email, self.profile.email]),
        )

    def test_owner_email_skipped_when_off(self):
        NotificationPreferenceFactory(
            user=self.owner.user, type='billing.payment_confirmed'
        )
        apply_async = self.send('PaymentConfirmedEmail')
        self.assertEqual(
            [recipients for _, recipients, _ in queued(apply_async)],
            [[self.profile.email]],
        )
        self.assertTrue(Notification.objects.filter(user=self.owner.user).exists())

    def test_billing_profile_email_always_sent_even_if_it_is_the_owner(self):
        self.profile.email = self.owner.user.email.upper()
        self.profile.save()
        NotificationPreferenceFactory(
            user=self.owner.user, type='billing.payment_confirmed'
        )
        apply_async = self.send('PaymentConfirmedEmail')
        self.assertEqual(len(queued(apply_async)), 1)

    def test_mandatory_email_is_not_skipped(self):
        NotificationPreferenceFactory(
            user=self.owner.user, type='billing.invoice_overdue'
        )
        apply_async = self.send('InvoiceOverdueEmail')
        self.assertEqual(len(queued(apply_async)), 2)

    def test_without_billing_profile(self):
        self.profile.delete()
        apply_async = self.send('PlanChangedEmail')
        self.assertEqual(
            [recipients for _, recipients, _ in queued(apply_async)],
            [[self.owner.user.email]],
        )
