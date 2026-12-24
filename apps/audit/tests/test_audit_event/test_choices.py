from django.test import TestCase
from django.utils import translation

from apps.audit.choices import (
    ACCOUNT_ACTION_PREFIXES,
    AuditActionChoices,
    AuditActorTypeChoices,
)

CATALOG = {
    'user.export.requested',
    'user.export.downloaded',
    'user.deletion.requested',
    'user.deletion.canceled',
    'organization.created',
    'organization.updated',
    'organization.deleted',
    'organization.login',
    'organization.suspended',
    'organization.reactivated',
    'organization.ownership_transferred',
    'organization.profile.updated',
    'organization.image.created',
    'organization.image.updated',
    'organization.image.deleted',
    'member.joined',
    'member.readmitted',
    'member.updated',
    'member.role_changed',
    'member.removed',
    'invitation.created',
    'invitation.updated',
    'invitation.email_sent',
    'invitation.deleted',
    'invitation.accepted',
    'invitation.declined',
    'team.created',
    'team.updated',
    'team.deleted',
    'team_member.added',
    'team_member.updated',
    'team_member.removed',
    'stored_file.uploaded',
    'stored_file.updated',
    'stored_file.deleted',
    'auth.signup',
    'auth.login.succeeded',
    'auth.login.failed',
    'auth.logout',
    'auth.password.changed',
    'auth.password_change.failed',
    'auth.password_reset.requested',
    'auth.password_reset.completed',
    'auth.password_reset.failed',
    'auth.email.verified',
    'auth.email_verification.failed',
    'user.profile.updated',
    'user.notification_preferences_updated',
    'user.platform_role_changed',
    'user.blocked',
    'user.unblocked',
    'user.sessions_ended',
    'user.verification_resent',
    'user.password_reset_forced',
    'user.legal.accepted',
    'user.impersonation_started',
    'user.impersonation_ended',
    'user.impersonation_expired',
    'billing.subscription.trial_started',
    'billing.subscription.activated',
    'billing.subscription.plan_changed',
    'billing.subscription.change_scheduled',
    'billing.subscription.change_canceled',
    'billing.subscription.cancel_scheduled',
    'billing.subscription.resumed',
    'billing.subscription.canceled',
    'billing.subscription.past_due',
    'billing.subscription.restricted',
    'billing.subscription.suspended',
    'billing.subscription.reactivated',
    'billing.invoice.paid',
    'billing.invoice.refunded',
    'billing.profile.updated',
    'platform.subscription.plan_changed',
    'platform.subscription.price_negotiated',
    'platform.subscription.price_removed',
    'platform.plan.created',
    'platform.plan.updated',
    'platform.plan.deactivated',
    'platform.plan.reactivated',
}


class AuditActionChoicesTestCase(TestCase):
    def test_enum_values(self):
        self.assertEqual(set(AuditActionChoices.values), CATALOG)

    def test_stdout_only_events_are_not_audited(self):
        self.assertNotIn('auth.refresh.rejected', AuditActionChoices.values)
        self.assertNotIn('auth.throttled', AuditActionChoices.values)

    def test_values_fit_the_field(self):
        self.assertTrue(all(len(value) <= 64 for value in AuditActionChoices.values))

    def test_labels_follow_the_language(self):
        with translation.override('pt-br'):
            self.assertEqual(
                str(AuditActionChoices.MEMBER_ROLE_CHANGED.label),
                'Cargo do membro alterado',
            )

    def test_account_prefixes(self):
        self.assertEqual(ACCOUNT_ACTION_PREFIXES, ('auth.', 'user.'))


class AuditActorTypeChoicesTestCase(TestCase):
    def test_enum_values(self):
        self.assertEqual(AuditActorTypeChoices.values, ['user', 'platform', 'system'])
