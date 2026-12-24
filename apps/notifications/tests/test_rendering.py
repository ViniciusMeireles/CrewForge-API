from django.test import SimpleTestCase
from django.utils import translation

from apps.notifications.catalog import get_type
from apps.notifications.rendering import render


class RenderingTestCase(SimpleTestCase):
    def test_billing_in_english(self):
        with translation.override('en-us'):
            rendered = render(
                get_type('billing.invoice_overdue'),
                {'organization': 'Acme', 'date': '2026-12-24', 'amount': '99.00'},
            )
        self.assertEqual(rendered['title'], 'Payment overdue for Acme')
        self.assertIn('Pay by', rendered['text'])
        self.assertIn('2026', rendered['text'])
        self.assertEqual(rendered['link'], '/management/billing')

    def test_role_labels_in_portuguese(self):
        with translation.override('pt-br'):
            rendered = render(
                get_type('member.role_changed'),
                {'organization': 'Acme', 'previous_role': 'member', 'role': 'admin'},
            )
        self.assertEqual(
            rendered['title'], 'Sua função em Acme mudou de Membro para Administrador'
        )
        self.assertEqual(rendered['text'], '')

    def test_amount(self):
        rendered = render(
            get_type('billing.payment_confirmed'),
            {'organization': 'Acme', 'amount': '99.00'},
        )
        self.assertEqual(rendered['text'], 'Invoice of R$ 99.00 paid.')

    def test_amount_and_date_follow_the_language(self):
        for language, amount, day in (
            ('pt-br', 'R$ 1.234,50', '1 de dezembro de 2026'),
            ('en-us', 'R$ 1,234.50', 'Dec. 1, 2026'),
        ):
            with self.subTest(language=language), translation.override(language):
                paid = render(
                    get_type('billing.payment_confirmed'),
                    {'organization': 'Acme', 'amount': '1234.50'},
                )
                overdue = render(
                    get_type('billing.invoice_overdue'),
                    {'organization': 'Acme', 'date': '2026-12-01'},
                )
                self.assertIn(amount, paid['text'])
                self.assertIn(day, overdue['text'])

    def test_missing_params_render_empty(self):
        rendered = render(get_type('invitation.received'), {})
        self.assertEqual(rendered['title'], ' invited you as ')
        self.assertIsNone(render(get_type('member.removed'), {})['link'])

    def test_unknown_role_and_bad_date_keep_the_raw_value(self):
        rendered = render(
            get_type('billing.trial_ending'), {'organization': 'A', 'date': 'soon'}
        )
        self.assertIn('soon', rendered['title'])
        rendered = render(
            get_type('invitation.received'), {'organization': 'A', 'role': 'chief'}
        )
        self.assertIn('chief', rendered['title'])
