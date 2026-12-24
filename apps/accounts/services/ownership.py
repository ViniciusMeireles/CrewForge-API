from typing import Any

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import PermissionDenied
from rest_framework.request import Request

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.models.member import Member
from apps.accounts.models.organization import Organization
from apps.accounts.models.user import User
from apps.accounts.utils.language import resolve_recipient_language
from apps.audit.choices import AuditActionChoices, AuditActorTypeChoices
from apps.audit.services import label_for, record_audit_event
from apps.generics.errors import InvalidState
from apps.generics.utils.db import queue_on_commit

MEMBER_UNAVAILABLE = 'member_unavailable'


def queue_organization_notice(
    email_class_name: str, user: User | None, **kwargs: Any
) -> None:
    """Email ``user`` after the commit; the action never waits for or fails on it."""
    from apps.accounts.tasks import send_organization_notice_email
    from apps.notifications.services import notify_organization_notice

    if user is not None:
        notify_organization_notice(email_class_name, user, kwargs)
    if user is None or not user.email:
        return
    email = user.email
    language = resolve_recipient_language(user)
    queue_on_commit(
        lambda: send_organization_notice_email(
            email_class_name, [email], kwargs, language=language
        ),
        f'{email_class_name} for user {user.pk}',
    )


def _ref(member: Member | None) -> dict[str, Any] | None:
    return {'id': member.pk, 'label': label_for(member)} if member else None


def _can_receive(member: Member | None) -> bool:
    if member is None or member.role == MemberRoleChoices.OWNER:
        return False
    user = get_user_model().objects.select_for_update().get(pk=member.user_id)
    return (
        user.is_active and not user.is_blocked and user.deletion_scheduled_for is None
    )


@transaction.atomic
def transfer_ownership(
    request: Request,
    organization: Organization,
    member_id: int,
    reason: str = '',
    by_owner: bool = False,
) -> Organization:
    """New owner becomes Owner, the previous one Admin, all or nothing (BR-18)."""
    organization = Organization.objects.select_for_update(of=('self',)).get(
        pk=organization.pk
    )
    members = {
        m.pk: m
        for m in Member.objects.select_for_update(of=('self',))
        .select_related('user')
        .filter_actives()
        .filter(organization=organization)
        .filter(Q(pk=member_id) | Q(role=MemberRoleChoices.OWNER))
        .order_by('pk')
    }
    previous_owner = next(
        (m for m in members.values() if m.role == MemberRoleChoices.OWNER), None
    )
    if by_owner and (
        previous_owner is None or previous_owner.user_id != request.user.pk
    ):
        raise PermissionDenied()
    new_owner = members.get(member_id)
    if new_owner is None or not _can_receive(new_owner):
        raise InvalidState(
            _('This member can no longer become the owner.'),
            details={'reason': MEMBER_UNAVAILABLE},
        )
    changes = [
        {'field': 'owner', 'before': _ref(previous_owner), 'after': _ref(new_owner)},
    ]
    if previous_owner is not None:
        changes.append(
            {
                'field': 'previous_owner_role',
                'before': previous_owner.role,
                'after': MemberRoleChoices.ADMIN,
            }
        )
        previous_owner.role = MemberRoleChoices.ADMIN
        previous_owner.save(update_fields=['role', 'updated_at'])
    changes.append(
        {
            'field': 'new_owner_role',
            'before': new_owner.role,
            'after': MemberRoleChoices.OWNER,
        }
    )
    new_owner.role = MemberRoleChoices.OWNER
    new_owner.save(update_fields=['role', 'updated_at'])
    record_audit_event(
        AuditActionChoices.ORGANIZATION_OWNERSHIP_TRANSFERRED,
        request=request,
        organization_id=organization.pk,
        target=organization,
        changes=changes,
        metadata={'reason': reason} if reason else {},
        actor_type=None if by_owner else AuditActorTypeChoices.PLATFORM,
        actor_member=previous_owner if by_owner else None,
    )
    _tell_owners(organization, previous_owner, new_owner, by_owner)
    return organization


def _tell_owners(
    organization: Organization,
    previous_owner: Member | None,
    new_owner: Member,
    by_owner: bool,
) -> None:
    prefix = 'OwnershipTransferredByOwner' if by_owner else 'OwnershipTransferred'
    names = (
        {'previous_owner_name': label_for(previous_owner.user)}
        if by_owner and previous_owner is not None
        else {}
    )
    queue_organization_notice(
        f'{prefix}NewOwnerEmail',
        new_owner.user,
        organization_name=organization.name,
        **names,
    )
    if previous_owner is not None:
        queue_organization_notice(
            f'{prefix}PreviousOwnerEmail',
            previous_owner.user,
            organization_name=organization.name,
            new_owner_name=label_for(new_owner.user),
        )
