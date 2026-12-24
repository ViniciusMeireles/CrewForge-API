from django.test import TestCase, override_settings
from django.utils import translation

from apps.accounts.emails import (
    InvitationAnsweredEmail,
    MemberRemovedEmail,
    OrganizationSuspendedEmail,
    RoleChangedEmail,
)
from apps.billing.emails import InvoiceOverdueEmail, PaymentConfirmedEmail


@override_settings(FRONTEND_URL='https://app.example.com')
class NotificationEmailTestCase(TestCase):
    def render(self, email) -> str:
        return email.get_message().alternatives[0][0]

    def test_invitation_answered_subjects(self):
        accepted = InvitationAnsweredEmail(
            recipient_list=['owner@example.com'],
            organization_name='Acme',
            email='maria@example.com',
            role='member',
            accepted=True,
        )
        declined = InvitationAnsweredEmail(
            recipient_list=['owner@example.com'],
            organization_name='Acme',
            email='maria@example.com',
            role='member',
            accepted=False,
        )
        self.assertEqual(
            accepted.get_subject(), 'maria@example.com accepted the invitation to Acme'
        )
        self.assertEqual(
            declined.get_subject(), 'maria@example.com declined the invitation to Acme'
        )
        self.assertIn('as Member', accepted.get_content())

    def test_role_changed_and_removed(self):
        role = RoleChangedEmail(
            recipient_list=['m@example.com'],
            organization_name='Acme',
            previous_role='member',
            role='admin',
        )
        self.assertEqual(role.get_subject(), 'Your role in Acme changed')
        self.assertIn('from Member to Admin', role.get_content())
        removed = MemberRemovedEmail(
            recipient_list=['m@example.com'], organization_name='<b>Acme</b>'
        )
        self.assertEqual(removed.get_subject(), 'You were removed from <b>Acme</b>')
        self.assertIn('&lt;b&gt;Acme&lt;/b&gt;', removed.get_content())

    def test_footer_on_optional_emails_only(self):
        link = 'https://app.example.com/profile#notification-preferences'
        optional = [
            RoleChangedEmail(recipient_list=['m@example.com'], organization_name='A'),
            PaymentConfirmedEmail(
                recipient_list=['m@example.com'], organization_name='A'
            ),
        ]
        mandatory = [
            InvoiceOverdueEmail(
                recipient_list=['m@example.com'], organization_name='A'
            ),
            OrganizationSuspendedEmail(
                recipient_list=['m@example.com'], organization_name='A'
            ),
        ]
        for email in optional:
            with self.subTest(email=type(email).__name__):
                html = self.render(email)
                self.assertIn(link, html)
                self.assertIn('Manage notification emails', html)
        for email in mandatory:
            with self.subTest(email=type(email).__name__):
                self.assertNotIn('notification-preferences', self.render(email))

    def test_portuguese(self):
        with translation.override('pt-br'):
            email = RoleChangedEmail(
                recipient_list=['m@example.com'], organization_name='Acme'
            )
            self.assertEqual(email.get_subject(), 'Sua função em Acme mudou')
            self.assertIn('Gerenciar e-mails de notificação', self.render(email))
