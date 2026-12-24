from collections.abc import Callable
from typing import Any

from django.db.models import Q

from apps.accounts.models.files import StoredFile
from apps.accounts.models.invitation import Invitation
from apps.accounts.models.member import Member
from apps.audit.choices import AuditActorTypeChoices
from apps.audit.models.audit_event import AuditEvent
from apps.notifications.models.notification import Notification
from apps.notifications.rendering import render
from apps.notifications.services import email_preferences
from apps.privacy.models import LegalAcceptance
from apps.teams.models.team_member import TeamMember

PLATFORM_SUPPORT = 'Platform support'


def profile(user) -> dict:
    return {
        'username': user.username,
        'email': user.email,
        'email_verified_at': user.email_verified_at,
        'first_name': user.first_name,
        'last_name': user.last_name,
        'preferred_language': user.preferred_language,
        'date_joined': user.date_joined,
        'last_login': user.last_login,
    }


def memberships(user) -> list[dict]:
    members = Member.objects.filter(user=user).select_related('organization')
    return [
        {
            'organization': member.organization.name,
            'role': member.role,
            'nickname': member.nickname,
            'is_active': member.is_active,
            'joined_at': member.joined_at,
            'last_login_at': member.last_login_at,
        }
        for member in members.order_by('pk')
    ]


def teams(user) -> list[dict]:
    team_members = TeamMember.objects.filter(member__user=user).select_related(
        'team__organization'
    )
    return [
        {
            'team': team_member.team.name,
            'organization': team_member.team.organization.name,
            'role': team_member.role,
            'is_active': team_member.is_active,
            'created_at': team_member.created_at,
        }
        for team_member in team_members.order_by('pk')
    ]


def invitations(user) -> list[dict]:
    received = Q(user=user) | Q(member__user=user)
    if user.email and user.email_verified:
        received |= Q(email__iexact=user.email)
    return [
        {
            'organization': invitation.organization.name,
            'role': invitation.role,
            'status': invitation.effective_status,
            'created_at': invitation.created_at,
            'expires_at': invitation.expired_at,
            'accepted_at': invitation.accepted_at,
            'declined_at': invitation.declined_at,
        }
        for invitation in Invitation.objects.filter(received)
        .select_related('organization')
        .order_by('pk')
    ]


def _plain_changes(event: AuditEvent) -> list[dict]:
    return [
        change
        for change in event.changes
        if not isinstance(change.get('before'), dict | list)
        and not isinstance(change.get('after'), dict | list)
    ]


def activity(user) -> list[dict]:
    """Written without the ``reason``, name and address of the platform staff."""
    entries = []
    for event in AuditEvent.objects.account_activity(user).order_by('pk').iterator():
        by_staff = (
            event.impersonator_id is not None
            or event.actor_type == AuditActorTypeChoices.PLATFORM
        )
        entries.append(
            {
                'action': event.action,
                'description': event.get_action_display(),
                'date': event.created_at,
                'performed_by': PLATFORM_SUPPORT if by_staff else None,
                'changes': _plain_changes(event),
                'ip': None if by_staff else event.ip,
            }
        )
    return entries


def notifications(user) -> list[dict]:
    entries = []
    received = Notification.objects.filter(user=user).select_related('organization')
    for notification in received.order_by('pk').iterator():
        entry = notification.entry
        shown = render(entry, notification.params) if entry else {}
        entries.append(
            {
                'type': notification.type,
                'title': shown.get('title', ''),
                'text': shown.get('text', ''),
                'organization': (
                    notification.organization.name
                    if notification.organization
                    else None
                ),
                'created_at': notification.created_at,
                'read_at': notification.read_at,
            }
        )
    return entries


def notification_preferences(user) -> list[dict]:
    return [
        {'type': item['type'], 'label': item['label'], 'email': item['email']}
        for item in email_preferences(user)
    ]


def acceptances(user) -> list[dict]:
    return [
        {
            'document': acceptance.document,
            'version': acceptance.version,
            'accepted_at': acceptance.accepted_at,
            'language': acceptance.language,
            'ip': acceptance.ip,
        }
        for acceptance in LegalAcceptance.objects.filter(user=user)
    ]


def stored_files(user):
    return (
        StoredFile.objects.filter(owner=user, is_active=True)
        .select_related('organization')
        .order_by('pk')
    )


def file_entry(stored_file: StoredFile) -> dict:
    return {
        'name': stored_file.name or stored_file.original_name,
        'original_name': stored_file.original_name,
        'content_type': stored_file.content_type,
        'size': stored_file.size,
        'organization': (
            stored_file.organization.name if stored_file.organization else None
        ),
        'created_at': stored_file.created_at,
    }


DOCUMENTS: dict[str, Callable[[Any], dict | list[dict]]] = {
    'profile.json': profile,
    'memberships.json': memberships,
    'teams.json': teams,
    'invitations.json': invitations,
    'activity.json': activity,
    'notifications.json': notifications,
    'notification_preferences.json': notification_preferences,
    'acceptances.json': acceptances,
}
