from datetime import datetime, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.models.organization import Organization
from apps.accounts.utils.sessions import revoke_sessions
from apps.audit.choices import AuditActionChoices, AuditActorTypeChoices
from apps.audit.services import record_audit_event
from apps.generics.errors import InvalidState
from apps.platform.choices import ImpersonationEndReasonChoices
from apps.platform.impersonation import end_impersonations_of
from apps.privacy.choices import (
    DataSubjectChoices,
    DeletionRequesterChoices,
    DeletionStatusChoices,
)
from apps.privacy.exceptions import DeletionStarted
from apps.privacy.models import DeletionRequest


def grace_period_end() -> datetime:
    return timezone.now() + timedelta(days=settings.ACCOUNT_DELETION_GRACE_DAYS)


def open_deletion(user) -> DeletionRequest | None:
    return (
        DeletionRequest.objects.filter(
            kind=DataSubjectChoices.USER,
            subject_id=user.pk,
            status__in=DeletionRequest.OPEN_STATUSES,
        )
        .select_related('requester')
        .first()
    )


def blocking_organizations(user) -> QuerySet[Organization]:
    """Organizations to transfer or delete before the account (BR-15)."""
    return Organization.objects.filter(
        is_active=True,
        members__user=user,
        members__role=MemberRoleChoices.OWNER,
        members__is_active=True,
    ).order_by('name', 'pk')


def _locked(user):
    return get_user_model().objects.select_for_update().get(pk=user.pk)


def _set_scheduled_for(user, scheduled_for: datetime | None) -> None:
    get_user_model().objects.filter(pk=user.pk).update(
        deletion_scheduled_for=scheduled_for, updated_at=timezone.now()
    )
    user.deletion_scheduled_for = scheduled_for


def _refuse_unavailable(user) -> None:
    if user.is_anonymized:
        raise InvalidState(_('This user account is deleted.'))
    if open_deletion(user) is not None:
        raise InvalidState(
            _('The deletion of this account is already scheduled.'),
            details={'reason': 'already_scheduled'},
        )
    if user.is_platform_staff:
        raise InvalidState(
            _('This account has a platform role. Remove it first.'),
            details={'reason': 'platform_role'},
        )
    if organizations := list(blocking_organizations(user).values('id', 'name')):
        raise InvalidState(
            _('This account owns active organizations. Transfer or delete them first.'),
            details={'reason': 'owns_organizations', 'organizations': organizations},
        )


def _record(request, action, user, requested_by: str, reason: str) -> None:
    by_platform = requested_by == DeletionRequesterChoices.PLATFORM
    record_audit_event(
        action,
        request=request,
        target=user if by_platform else None,
        metadata={'reason': reason} if reason else {},
        actor_type=AuditActorTypeChoices.PLATFORM if by_platform else None,
        subject_user_id=user.pk,
    )


def _email(user, email_class_name: str, **kwargs) -> None:
    from apps.notifications.services import queue_user_email

    queue_user_email(user, f'apps.privacy.emails.{email_class_name}', kwargs)


@transaction.atomic
def schedule_account_deletion(
    user, request, requested_by: str, reason: str = ''
) -> DeletionRequest:
    """
    End the sessions of ``user`` and start the grace period. With
    ``cancel_account_deletion``, the only writer of ``deletion_scheduled_for``
    besides the anonymization.
    """
    user = _locked(user)
    _refuse_unavailable(user)
    deletion = DeletionRequest.objects.create(
        kind=DataSubjectChoices.USER,
        user=user,
        subject_id=user.pk,
        requested_by=requested_by,
        requester=request.user,
        reason=reason,
        scheduled_for=grace_period_end(),
    )
    _set_scheduled_for(user, deletion.scheduled_for)
    revoke_sessions(user)
    end_impersonations_of(user, ImpersonationEndReasonChoices.ACCOUNT_DELETION)
    _record(
        request,
        AuditActionChoices.USER_DELETION_REQUESTED,
        user,
        requested_by,
        reason,
    )
    _email(
        user,
        'AccountDeletionScheduledEmail',
        date=deletion.scheduled_for.date().isoformat(),
    )
    return deletion


@transaction.atomic
def cancel_account_deletion(
    user, request, requested_by: str, reason: str = ''
) -> DeletionRequest:
    """Memberships end only at the anonymization, so nothing else is restored."""
    user = _locked(user)
    deletion = open_deletion(user)
    if deletion is None:
        raise InvalidState(
            _('This account is not scheduled for deletion.'),
            details={'reason': 'not_scheduled'},
        )
    if deletion.status == DeletionStatusChoices.PROCESSING:
        raise DeletionStarted()
    deletion.status = DeletionStatusChoices.CANCELED
    deletion.canceled_at = timezone.now()
    deletion.save(update_fields=['status', 'canceled_at'])
    _set_scheduled_for(user, None)
    _record(
        request, AuditActionChoices.USER_DELETION_CANCELED, user, requested_by, reason
    )
    _email(user, 'AccountKeptEmail')
    return deletion
