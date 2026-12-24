from django.db import models
from django.utils.translation import gettext_lazy as _


class AuditActionChoices(models.TextChoices):
    ORGANIZATION_CREATED = 'organization.created', _('Organization created')
    ORGANIZATION_UPDATED = 'organization.updated', _('Organization updated')
    ORGANIZATION_DELETED = 'organization.deleted', _('Organization deleted')
    ORGANIZATION_LOGIN = 'organization.login', _('Organization accessed')
    ORGANIZATION_SUSPENDED = 'organization.suspended', _('Organization suspended')
    ORGANIZATION_REACTIVATED = (
        'organization.reactivated',
        _('Organization reactivated'),
    )
    ORGANIZATION_OWNERSHIP_TRANSFERRED = (
        'organization.ownership_transferred',
        _('Ownership transferred'),
    )
    ORGANIZATION_PROFILE_UPDATED = (
        'organization.profile.updated',
        _('Organization profile updated'),
    )
    ORGANIZATION_IMAGE_CREATED = (
        'organization.image.created',
        _('Organization image added'),
    )
    ORGANIZATION_IMAGE_UPDATED = (
        'organization.image.updated',
        _('Organization image updated'),
    )
    ORGANIZATION_IMAGE_DELETED = (
        'organization.image.deleted',
        _('Organization image removed'),
    )
    MEMBER_JOINED = 'member.joined', _('Member joined')
    MEMBER_READMITTED = 'member.readmitted', _('Member readmitted')
    MEMBER_UPDATED = 'member.updated', _('Member updated')
    MEMBER_ROLE_CHANGED = 'member.role_changed', _('Member role changed')
    MEMBER_REMOVED = 'member.removed', _('Member removed')
    INVITATION_CREATED = 'invitation.created', _('Invitation created')
    INVITATION_UPDATED = 'invitation.updated', _('Invitation updated')
    INVITATION_EMAIL_SENT = 'invitation.email_sent', _('Invitation email sent')
    INVITATION_DELETED = 'invitation.deleted', _('Invitation deleted')
    INVITATION_ACCEPTED = 'invitation.accepted', _('Invitation accepted')
    INVITATION_DECLINED = 'invitation.declined', _('Invitation declined')
    TEAM_CREATED = 'team.created', _('Team created')
    TEAM_UPDATED = 'team.updated', _('Team updated')
    TEAM_DELETED = 'team.deleted', _('Team deleted')
    TEAM_MEMBER_ADDED = 'team_member.added', _('Team member added')
    TEAM_MEMBER_UPDATED = 'team_member.updated', _('Team member updated')
    TEAM_MEMBER_REMOVED = 'team_member.removed', _('Team member removed')
    STORED_FILE_UPLOADED = 'stored_file.uploaded', _('File uploaded')
    STORED_FILE_UPDATED = 'stored_file.updated', _('File updated')
    STORED_FILE_DELETED = 'stored_file.deleted', _('File deleted')
    AUTH_SIGNUP = 'auth.signup', _('Account created')
    AUTH_LOGIN_SUCCEEDED = 'auth.login.succeeded', _('Signed in')
    AUTH_LOGIN_FAILED = 'auth.login.failed', _('Failed sign-in attempt')
    AUTH_LOGOUT = 'auth.logout', _('Signed out')
    AUTH_PASSWORD_CHANGED = (
        'auth.password.changed',
        _('Password changed'),
    )
    AUTH_PASSWORD_CHANGE_FAILED = (
        'auth.password_change.failed',
        _('Failed password change attempt'),
    )
    AUTH_PASSWORD_RESET_REQUESTED = (
        'auth.password_reset.requested',
        _('Password reset requested'),
    )
    AUTH_PASSWORD_RESET_COMPLETED = (
        'auth.password_reset.completed',
        _('Password reset completed'),
    )
    AUTH_PASSWORD_RESET_FAILED = (
        'auth.password_reset.failed',
        _('Failed password reset attempt'),
    )
    AUTH_EMAIL_VERIFIED = 'auth.email.verified', _('Email verified')
    AUTH_EMAIL_VERIFICATION_FAILED = (
        'auth.email_verification.failed',
        _('Failed email verification attempt'),
    )
    USER_PROFILE_UPDATED = 'user.profile.updated', _('Profile updated')
    USER_LEGAL_ACCEPTED = 'user.legal.accepted', _('Terms accepted')
    USER_EXPORT_REQUESTED = 'user.export.requested', _('Data export requested')
    USER_EXPORT_DOWNLOADED = 'user.export.downloaded', _('Data export downloaded')
    USER_DELETION_REQUESTED = (
        'user.deletion.requested',
        _('Account deletion requested'),
    )
    USER_DELETION_CANCELED = 'user.deletion.canceled', _('Account deletion canceled')
    USER_NOTIFICATION_PREFERENCES_UPDATED = (
        'user.notification_preferences_updated',
        _('Notification preferences updated'),
    )
    USER_PLATFORM_ROLE_CHANGED = (
        'user.platform_role_changed',
        _('Platform role changed'),
    )
    USER_BLOCKED = 'user.blocked', _('Account blocked')
    USER_UNBLOCKED = 'user.unblocked', _('Account unblocked')
    USER_SESSIONS_ENDED = (
        'user.sessions_ended',
        _('Sessions ended by platform support'),
    )
    USER_VERIFICATION_RESENT = (
        'user.verification_resent',
        _('Verification email resent'),
    )
    USER_PASSWORD_RESET_FORCED = (
        'user.password_reset_forced',
        _('Password reset forced'),
    )
    USER_IMPERSONATION_STARTED = (
        'user.impersonation_started',
        _('Viewed by platform support'),
    )
    USER_IMPERSONATION_ENDED = (
        'user.impersonation_ended',
        _('Viewing session ended'),
    )
    USER_IMPERSONATION_EXPIRED = (
        'user.impersonation_expired',
        _('Viewing session expired'),
    )
    BILLING_SUBSCRIPTION_TRIAL_STARTED = (
        'billing.subscription.trial_started',
        _('Trial started'),
    )
    BILLING_SUBSCRIPTION_ACTIVATED = (
        'billing.subscription.activated',
        _('Subscription activated'),
    )
    BILLING_SUBSCRIPTION_PLAN_CHANGED = (
        'billing.subscription.plan_changed',
        _('Plan changed'),
    )
    BILLING_SUBSCRIPTION_CHANGE_SCHEDULED = (
        'billing.subscription.change_scheduled',
        _('Change scheduled'),
    )
    BILLING_SUBSCRIPTION_CHANGE_CANCELED = (
        'billing.subscription.change_canceled',
        _('Scheduled change canceled'),
    )
    BILLING_SUBSCRIPTION_CANCEL_SCHEDULED = (
        'billing.subscription.cancel_scheduled',
        _('Cancellation scheduled'),
    )
    BILLING_SUBSCRIPTION_RESUMED = (
        'billing.subscription.resumed',
        _('Subscription resumed'),
    )
    BILLING_SUBSCRIPTION_CANCELED = (
        'billing.subscription.canceled',
        _('Subscription canceled'),
    )
    BILLING_SUBSCRIPTION_PAST_DUE = (
        'billing.subscription.past_due',
        _('Payment overdue'),
    )
    BILLING_SUBSCRIPTION_RESTRICTED = (
        'billing.subscription.restricted',
        _('Organization restricted'),
    )
    BILLING_SUBSCRIPTION_SUSPENDED = (
        'billing.subscription.suspended',
        _('Organization suspended for non-payment'),
    )
    BILLING_SUBSCRIPTION_REACTIVATED = (
        'billing.subscription.reactivated',
        _('Subscription reactivated'),
    )
    BILLING_INVOICE_PAID = ('billing.invoice.paid', _('Invoice paid'))
    BILLING_INVOICE_REFUNDED = ('billing.invoice.refunded', _('Invoice refunded'))
    BILLING_PROFILE_UPDATED = ('billing.profile.updated', _('Billing details updated'))
    PLATFORM_SUBSCRIPTION_PLAN_CHANGED = (
        'platform.subscription.plan_changed',
        _('Plan changed by the platform'),
    )
    PLATFORM_SUBSCRIPTION_PRICE_NEGOTIATED = (
        'platform.subscription.price_negotiated',
        _('Negotiated price set'),
    )
    PLATFORM_SUBSCRIPTION_PRICE_REMOVED = (
        'platform.subscription.price_removed',
        _('Negotiated price removed'),
    )
    PLATFORM_PLAN_CREATED = 'platform.plan.created', _('Plan created')
    PLATFORM_PLAN_UPDATED = 'platform.plan.updated', _('Plan updated')
    PLATFORM_PLAN_DEACTIVATED = 'platform.plan.deactivated', _('Plan deactivated')
    PLATFORM_PLAN_REACTIVATED = 'platform.plan.reactivated', _('Plan reactivated')


class AuditActorTypeChoices(models.TextChoices):
    USER = 'user', _('User')
    PLATFORM = 'platform', _('Platform')
    SYSTEM = 'system', _('System')


ACCOUNT_ACTION_PREFIXES = ('auth.', 'user.')
PLAN_ACTION_PREFIX = 'platform.plan.'

CHANGE_FIELD_LABELS = {
    'owner': _('Owner'),
    'previous_owner_role': _('Previous owner role'),
    'new_owner_role': _('New owner role'),
    'plan': _('Plan'),
    'subscription_status': _('Subscription status'),
    'courtesy': _('Courtesy'),
    'cycle': _('Cycle'),
    'negotiated_price': _('Negotiated price'),
    'max_members': _('Maximum members'),
    'max_teams': _('Maximum teams'),
    'storage_mb': _('Storage (MB)'),
    'audit': _('Audit trail'),
    'audit_retention_days': _('Audit retention (days)'),
}
