from django.test import SimpleTestCase

from apps.accounts.choices import MemberRoleChoices
from apps.notifications import catalog
from apps.notifications.choices import (
    NotificationCategoryChoices,
    NotificationKindChoices,
)


class CatalogTestCase(SimpleTestCase):
    def test_v1_keys(self):
        self.assertEqual(len(catalog.CATALOG), 22)
        for entry in catalog.CATALOG.values():
            with self.subTest(key=entry.key):
                self.assertIn(entry.category, NotificationCategoryChoices.values)
                self.assertIn(entry.kind, NotificationKindChoices.values)
                self.assertTrue(str(entry.label))
                self.assertTrue(str(entry.title))
                if entry.link is not None:
                    self.assertTrue(entry.link.startswith('/'))

    def test_preference_rows(self):
        entries = list(catalog.preference_entries())
        keys = [entry.preference_key for entry in entries]
        self.assertEqual(len(entries), 15)
        self.assertEqual(len(keys), len(set(keys)))
        self.assertNotIn('invitation.received', keys)
        self.assertIn('invitation.answered', keys)
        self.assertIn('organization.ownership_transferred', keys)
        self.assertNotIn('organization.ownership_received', keys)
        categories = [entry.category for entry in entries]
        self.assertEqual(
            list(dict.fromkeys(categories)),
            [
                NotificationCategoryChoices.BILLING,
                NotificationCategoryChoices.INVITATIONS,
                NotificationCategoryChoices.MEMBERSHIP,
                NotificationCategoryChoices.ORGANIZATION,
            ],
        )

    def test_mandatory_types(self):
        mandatory = {e.key for e in catalog.CATALOG.values() if e.mandatory}
        self.assertEqual(
            mandatory,
            {
                'billing.invoice_overdue',
                'billing.restricted',
                'billing.suspended',
                'billing.closure_warning',
                'organization.suspended',
                'organization.reactivated',
                'organization.ownership_received',
                'organization.ownership_transferred',
            },
        )

    def test_email_class_maps(self):
        for name, key in catalog.BILLING_EMAIL_KEYS.items():
            self.assertIn(key, catalog.CATALOG, name)
        for name, key in catalog.ORGANIZATION_NOTICE_KEYS.items():
            self.assertIn(key, catalog.CATALOG, name)
        self.assertTrue(catalog.is_optional_email('PaymentConfirmedEmail'))
        self.assertFalse(catalog.is_optional_email('InvoiceOverdueEmail'))
        self.assertFalse(catalog.is_optional_email('UnknownEmail'))

    def test_role_params_use_known_roles(self):
        entry = catalog.get_type('member.role_changed')
        self.assertEqual(entry.role_params, ('previous_role', 'role'))
        self.assertIn('owner', MemberRoleChoices.values)
