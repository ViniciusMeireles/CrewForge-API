from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.choices import OrganizationStatusChoices
from apps.accounts.models.member import Member
from apps.accounts.models.organization import Organization
from apps.accounts.services import ownership
from apps.accounts.services.ownership import queue_organization_notice
from apps.accounts.utils.email_verification import (
    send_verification_email,
    verification_cooldown_remaining,
)
from apps.accounts.utils.language import resolve_recipient_language
from apps.accounts.utils.password_reset import password_reset_link
from apps.accounts.utils.sessions import revoke_sessions
from apps.audit.choices import AuditActionChoices, AuditActorTypeChoices
from apps.audit.services import record_audit_event
from apps.billing.choices import SubscriptionCourtesyChoices, SubscriptionStatusChoices
from apps.billing.models.plan import Plan
from apps.billing.models.subscription import Subscription
from apps.generics.errors import CooldownThrottled, InvalidState
from apps.generics.utils.db import queue_on_commit
from apps.platform.choices import ImpersonationEndReasonChoices
from apps.platform.impersonation import end_impersonations_of
from apps.privacy.choices import DeletionRequesterChoices
from apps.privacy.services import cancel_account_deletion, schedule_account_deletion

User = get_user_model()


def _reason_metadata(reason: str) -> dict:
    return {'reason': reason} if reason else {}


def _record_organization_event(request, action, organization, reason, changes=()):
    record_audit_event(
        action,
        request=request,
        organization_id=organization.pk,
        target=organization,
        changes=changes,
        metadata=_reason_metadata(reason),
        actor_type=AuditActorTypeChoices.PLATFORM,
    )


def _record_account_event(request, action, user, reason, changes=()):
    record_audit_event(
        action,
        request=request,
        target=user,
        changes=changes,
        metadata=_reason_metadata(reason),
        actor_type=AuditActorTypeChoices.PLATFORM,
        subject_user_id=user.pk,
    )


def _locked_organization(organization_id: int) -> Organization:
    return Organization.objects.select_for_update(of=('self',)).get(pk=organization_id)


def _locked_user(user_id: int):
    """The target of an account action; deleted accounts are refused."""
    user = User.objects.select_for_update().get(pk=user_id)
    if not user.is_active:
        raise InvalidState(_('This user account is deleted.'))
    return user


@transaction.atomic
def suspend_organization(request, organization: Organization, reason: str):
    organization = _locked_organization(organization.pk)
    if organization.is_suspended:
        raise InvalidState(_('This organization is already suspended.'))
    organization.status = OrganizationStatusChoices.SUSPENDED
    organization.suspended_at = timezone.now()
    organization.suspended_by = request.user
    organization.suspension_reason = reason
    organization.save(
        update_fields=[
            'status',
            'suspended_at',
            'suspended_by',
            'suspension_reason',
            'updated_at',
        ]
    )
    _record_organization_event(
        request,
        AuditActionChoices.ORGANIZATION_SUSPENDED,
        organization,
        reason,
        changes=[{'field': 'status', 'before': 'active', 'after': 'suspended'}],
    )
    owner = organization.owner.user if organization.owner else None
    queue_organization_notice(
        'OrganizationSuspendedEmail', owner, organization_name=organization.name
    )
    return organization


@transaction.atomic
def reactivate_organization(request, organization: Organization, reason: str = ''):
    organization = _locked_organization(organization.pk)
    if not organization.is_suspended:
        raise InvalidState(_('This organization is already active.'))
    organization.status = OrganizationStatusChoices.ACTIVE
    organization.suspended_at = None
    organization.suspended_by = None
    organization.suspension_reason = ''
    organization.save(
        update_fields=[
            'status',
            'suspended_at',
            'suspended_by',
            'suspension_reason',
            'updated_at',
        ]
    )
    _record_organization_event(
        request,
        AuditActionChoices.ORGANIZATION_REACTIVATED,
        organization,
        reason,
        changes=[{'field': 'status', 'before': 'suspended', 'after': 'active'}],
    )
    owner = organization.owner.user if organization.owner else None
    queue_organization_notice(
        'OrganizationReactivatedEmail', owner, organization_name=organization.name
    )
    return organization


def transfer_ownership(
    request, organization: Organization, member: Member, reason: str
):
    return ownership.transfer_ownership(
        request, organization, member_id=member.pk, reason=reason
    )


@transaction.atomic
def block_user(request, user, reason: str):
    if user.pk == request.user.pk:
        raise InvalidState(_("You can't block your own account."))
    user = _locked_user(user.pk)
    if user.is_blocked:
        raise InvalidState(_('This user is already blocked.'))
    user.blocked_at = timezone.now()
    user.blocked_by = request.user
    user.blocked_reason = reason
    user.save(
        update_fields=['blocked_at', 'blocked_by', 'blocked_reason', 'updated_at']
    )
    revoke_sessions(user)
    end_impersonations_of(user, ImpersonationEndReasonChoices.USER_BLOCKED)
    _record_account_event(request, AuditActionChoices.USER_BLOCKED, user, reason)
    return user


@transaction.atomic
def unblock_user(request, user, reason: str = ''):
    """Allow signing in again; sessions ended by the block stay ended (BR-23)."""
    user = _locked_user(user.pk)
    if not user.is_blocked:
        raise InvalidState(_('This user is not blocked.'))
    user.blocked_at = None
    user.blocked_by = None
    user.blocked_reason = ''
    user.save(
        update_fields=['blocked_at', 'blocked_by', 'blocked_reason', 'updated_at']
    )
    _record_account_event(request, AuditActionChoices.USER_UNBLOCKED, user, reason)
    return user


@transaction.atomic
def end_sessions(request, user, reason: str = ''):
    user = _locked_user(user.pk)
    revoke_sessions(user)
    _record_account_event(request, AuditActionChoices.USER_SESSIONS_ENDED, user, reason)
    return user


@transaction.atomic
def resend_verification(request, user, reason: str = ''):
    user = _locked_user(user.pk)
    if user.email_verified:
        raise InvalidState(_("This user's email is already verified."))
    if not send_verification_email(user):
        seconds = verification_cooldown_remaining(user)
        raise CooldownThrottled(
            _('Wait {seconds} seconds before sending again.').format(seconds=seconds),
            retry_after_seconds=seconds,
        )
    _record_account_event(
        request, AuditActionChoices.USER_VERIFICATION_RESENT, user, reason
    )
    return user


@transaction.atomic
def force_password_reset(request, user, reason: str = ''):
    """The current password stops working, sessions end, a reset link is emailed."""
    from apps.accounts.tasks import send_password_reset_email

    user = _locked_user(user.pk)
    user.set_unusable_password()
    user.save(update_fields=['password', 'updated_at'])
    revoke_sessions(user)
    reset_link = password_reset_link(user)
    email = user.email
    language = resolve_recipient_language(user)
    queue_on_commit(
        lambda: send_password_reset_email(reset_link, [email], language=language),
        f'the password reset for user {user.pk}',
    )
    _record_account_event(
        request, AuditActionChoices.USER_PASSWORD_RESET_FORCED, user, reason
    )
    return user


def schedule_user_deletion(request, user, reason: str):
    schedule_account_deletion(
        user, request, requested_by=DeletionRequesterChoices.PLATFORM, reason=reason
    )
    user.refresh_from_db()
    return user


def cancel_user_deletion(request, user, reason: str):
    cancel_account_deletion(
        user, request, requested_by=DeletionRequesterChoices.PLATFORM, reason=reason
    )
    user.refresh_from_db()
    return user


def _subscription_changes(subscription, plan, courtesy) -> list[dict]:
    changes = []
    if subscription.plan_id != plan.pk:
        before = subscription.plan.code if subscription.plan_id else None
        changes.append({'field': 'plan', 'before': before, 'after': plan.code})
    if subscription.status != SubscriptionStatusChoices.ACTIVE:
        changes.append(
            {
                'field': 'subscription_status',
                'before': subscription.status,
                'after': SubscriptionStatusChoices.ACTIVE,
            }
        )
    if subscription.courtesy != courtesy:
        changes.append(
            {'field': 'courtesy', 'before': subscription.courtesy, 'after': courtesy}
        )
    return changes


@transaction.atomic
def change_plan(request, organization: Organization, plan: Plan, reason: str):
    organization = _locked_organization(organization.pk)
    if not organization.is_active:
        raise InvalidState(_('This organization is deleted.'))
    subscription = (
        Subscription.objects.select_for_update(of=('self',))
        .select_related('plan')
        .filter(organization=organization)
        .first()
    )
    if subscription is None:
        subscription = Subscription(
            organization=organization, status=SubscriptionStatusChoices.ACTIVE
        )
    elif subscription.cycle is not None:
        raise InvalidState(_('This organization has a paid subscription.'))
    courtesy = '' if plan.is_free else SubscriptionCourtesyChoices.PLATFORM
    changes = _subscription_changes(subscription, plan, courtesy)
    created = subscription.pk is None
    subscription.plan = plan
    subscription.status = SubscriptionStatusChoices.ACTIVE
    subscription.cycle = None
    subscription.trial_ends_at = None
    subscription.courtesy = courtesy
    subscription.save(
        update_fields=None
        if created
        else ['plan', 'status', 'cycle', 'trial_ends_at', 'courtesy', 'updated_at']
    )
    _record_organization_event(
        request,
        AuditActionChoices.PLATFORM_SUBSCRIPTION_PLAN_CHANGED,
        organization,
        reason,
        changes=changes,
    )
    return organization
