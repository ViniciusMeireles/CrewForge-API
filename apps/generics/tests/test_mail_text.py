from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import translation

from apps.accounts.emails import (
    EmailVerificationEmail,
    InvitationEmail,
    OrganizationSuspendedEmail,
    PasswordResetRequestEmail,
)
from apps.accounts.factories.invitations import InvitationFactory
from apps.billing import emails as billing_emails
from apps.generics.mails.text import html_to_text

VERIFY_URL = 'https://app.example.com/auth/verify-email?token=abc'
RESET_URL = 'https://app.example.com/auth/reset-password?uid=u&token=t'


class HtmlToTextTestCase(SimpleTestCase):
    def test_head_style_and_script_are_dropped(self):
        html = (
            '<html><head><title>Mail</title><style>.p { color: red; }</style></head>'
            '<body><script>alert(1)</script><p>Hello</p></body></html>'
        )
        self.assertEqual(html_to_text(html), 'Hello')

    def test_paragraphs_are_separated_by_one_blank_line(self):
        html = (
            '<p>First   line</p>\n\n\n<div>Second</div>'
            '<table><tr><td>Third</td></tr></table>'
        )
        self.assertEqual(html_to_text(html), 'First line\n\nSecond\n\nThird')

    def test_link_is_written_as_text_and_url(self):
        html = '<p>Please <a href="https://x.test/v">Verify Email</a> now.</p>'
        self.assertEqual(
            html_to_text(html), 'Please Verify Email (https://x.test/v) now.'
        )

    def test_link_whose_text_is_its_url_is_written_once(self):
        html = '<p><a href="https://x.test/v">https://x.test/v</a></p>'
        self.assertEqual(html_to_text(html), 'https://x.test/v')

    def test_link_without_a_target_keeps_only_its_text(self):
        self.assertEqual(html_to_text('<p><a href="#">Top</a></p>'), 'Top')
        self.assertEqual(html_to_text('<p><a>Plain</a></p>'), 'Plain')

    def test_nested_inline_tags_inside_a_link(self):
        html = '<p><a href="https://x.test"><strong>Accept</strong> invite</a></p>'
        self.assertEqual(html_to_text(html), 'Accept invite (https://x.test)')

    def test_line_break_starts_a_new_line(self):
        self.assertEqual(html_to_text('<p>One<br>Two</p>'), 'One\nTwo')

    def test_entities_are_unescaped_and_no_markup_is_left(self):
        text = html_to_text('<p>Acme &amp; Co &lt;team&gt; <!-- hidden --></p>')
        self.assertEqual(text, 'Acme & Co <team>')

    def test_accented_text_is_kept(self):
        self.assertEqual(
            html_to_text('<p>Gerado a partir do nome da organização.</p>'),
            'Gerado a partir do nome da organização.',
        )

    def test_empty_document(self):
        self.assertEqual(html_to_text(''), '')
        self.assertEqual(
            html_to_text('<html><head><style>p{}</style></head></html>'), ''
        )


def assert_plain_text(test: TestCase, body: str) -> None:
    test.assertNotIn('<', body.replace('&lt;', ''))
    test.assertNotIn('{', body)
    test.assertNotIn('font-family', body)
    test.assertNotIn('\n\n\n', body)


@override_settings(FRONTEND_URL='https://app.example.com')
class EmailPlainTextTestCase(TestCase):
    def test_verification_email_has_the_link(self):
        message = EmailVerificationEmail(
            recipient_list=['user@example.com'], verify_url=VERIFY_URL
        ).get_message()
        assert_plain_text(self, message.body)
        self.assertIn(f'Verify Email ({VERIFY_URL})', message.body)

    def test_password_reset_email_has_the_link(self):
        message = PasswordResetRequestEmail(
            recipient_list=['user@example.com'], reset_url=RESET_URL
        ).get_message()
        assert_plain_text(self, message.body)
        self.assertIn(f'({RESET_URL})', message.body)

    def test_invitation_email_has_the_accept_link(self):
        invitation = InvitationFactory()
        message = InvitationEmail(
            recipient_list=[invitation.email], invitation=invitation
        ).get_message()
        assert_plain_text(self, message.body)
        self.assertIn(f'({invitation.get_invitation_link()})', message.body)
        self.assertIn(invitation.organization.name, message.body)

    def test_organization_notice_email(self):
        message = OrganizationSuspendedEmail(
            recipient_list=['owner@example.com'], organization_name='Acme & Co'
        ).get_message()
        assert_plain_text(self, message.body)
        self.assertIn('Acme & Co', message.body)

    def test_billing_email_in_both_languages(self):
        for language in ('en-us', 'pt-br'):
            with self.subTest(language=language), translation.override(language):
                message = billing_emails.InvoiceOverdueEmail(
                    recipient_list=['owner@acme.com'],
                    organization_name='Acme',
                    plan_name='Pro',
                    amount='99.00',
                    ends_on='2026-12-24',
                    days=3,
                ).get_message()
                assert_plain_text(self, message.body)
                self.assertIn(
                    '(https://app.example.com/management/billing', message.body
                )

    def test_html_alternative_is_unchanged(self):
        message = EmailVerificationEmail(
            recipient_list=['user@example.com'], verify_url=VERIFY_URL
        ).get_message()
        html = message.alternatives[0][0]
        self.assertIn('<style>', html)
        self.assertIn(f'href="{VERIFY_URL}"', html.replace('&amp;', '&'))
