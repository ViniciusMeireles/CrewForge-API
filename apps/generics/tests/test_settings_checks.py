from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from config.settings.checks import (
    DEVELOPMENT_ENVIRONMENTS,
    MIN_SECRET_LENGTH,
    parse_nfse_taxes,
    require_nfse_settings,
    require_production_secrets,
    require_secret,
)


class RequireSecretTestCase(SimpleTestCase):
    def test_rejects_missing_short_or_development_keys(self):
        for value in [
            None,
            '',
            'x' * (MIN_SECRET_LENGTH - 1),
            'django-insecure-' + 'x' * 60,
        ]:
            with self.subTest(value=value):
                with self.assertRaises(ImproperlyConfigured):
                    require_secret('DJANGO_SECRET_KEY', value)

    def test_accepts_long_random_key(self):
        value = 'k' * MIN_SECRET_LENGTH
        self.assertEqual(require_secret('DJANGO_SECRET_KEY', value), value)


class DevelopmentEnvironmentsTestCase(SimpleTestCase):
    def test_production_is_not_a_development_environment(self):
        self.assertNotIn('production', DEVELOPMENT_ENVIRONMENTS)
        self.assertNotIn(None, DEVELOPMENT_ENVIRONMENTS)


class RequireProductionSecretsTestCase(SimpleTestCase):
    def test_validates_jwt_signing_key_when_set(self):
        with self.assertRaises(ImproperlyConfigured):
            require_production_secrets('k' * MIN_SECRET_LENGTH, {'SIGNING_KEY': 'weak'})

    def test_jwt_signing_key_is_optional(self):
        key = 'k' * MIN_SECRET_LENGTH
        self.assertEqual(require_production_secrets(key, {}), key)


class NfseSettingsTestCase(SimpleTestCase):
    valid = {
        'service_id': '',
        'service_code': '1.01',
        'service_name': 'Software',
        'service_description': 'Software license',
        'taxes': dict.fromkeys(
            ('retainIss', 'iss', 'pis', 'cofins', 'csll', 'inss', 'ir'), 0
        ),
    }

    def test_disabled_needs_nothing(self):
        self.assertFalse(
            require_nfse_settings(
                False, **{**dict.fromkeys(self.valid, ''), 'taxes': {}}
            )
        )

    def test_enabled(self):
        self.assertTrue(require_nfse_settings(True, **self.valid))
        by_id = {**self.valid, 'service_id': '7', 'service_code': ''}
        self.assertTrue(require_nfse_settings(True, **by_id))

    def test_each_missing_value_is_refused(self):
        for name, value in (
            ('service_code', ''),
            ('service_name', ''),
            ('service_description', ''),
            ('taxes', {'iss': 2}),
        ):
            with self.subTest(name=name), self.assertRaises(ImproperlyConfigured):
                require_nfse_settings(True, **{**self.valid, name: value})

    def test_taxes(self):
        self.assertEqual(parse_nfse_taxes(' '), {})
        self.assertEqual(parse_nfse_taxes('{"iss": 2}'), {'iss': 2})
        for value in ('{', '[1]', '2'):
            with self.subTest(value=value), self.assertRaises(ImproperlyConfigured):
                parse_nfse_taxes(value)
