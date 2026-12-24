from decimal import Decimal

from django.test import SimpleTestCase
from django.utils import translation

from apps.generics.utils.formats import format_amount, format_date


class FormatsTestCase(SimpleTestCase):
    def test_amount_follows_the_language(self):
        for language, value, expected in (
            ('pt-br', '99.00', 'R$ 99,00'),
            ('pt-br', '1234.50', 'R$ 1.234,50'),
            ('pt-br', Decimal('5'), 'R$ 5,00'),
            ('en-us', '99.00', 'R$ 99.00'),
            ('en-us', '1234.50', 'R$ 1,234.50'),
        ):
            with (
                self.subTest(language=language, value=value),
                translation.override(language),
            ):
                self.assertEqual(format_amount(value), expected)

    def test_date_follows_the_language(self):
        for language, expected in (
            ('pt-br', '1 de dezembro de 2026'),
            ('en-us', 'Dec. 1, 2026'),
        ):
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(format_date('2026-12-01'), expected)

    def test_invalid_values_are_kept(self):
        for language in ('pt-br', 'en-us'):
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(format_amount('free'), 'R$ free')
                self.assertEqual(format_amount('NaN'), 'R$ NaN')
                self.assertEqual(format_date('Soon'), 'Soon')
