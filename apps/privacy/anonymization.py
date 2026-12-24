"""
Steps that anonymize a User, in order. Each one can run again: the ``User`` row is
erased last, so a run that resumes still knows what to look for.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models import F, Model, Q
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from apps.accounts.choices import (
    InvitationStatusChoices,
    PreferredLanguageChoices,
    StoredFileAccess,
)
from apps.accounts.models.files import StoredFile
from apps.accounts.models.invitation import Invitation
from apps.accounts.models.member import Member
from apps.accounts.models.organization import OrganizationImage
from apps.accounts.models.user import User
from apps.accounts.services.stored_files import delete_object
from apps.audit.anonymization import PersonalData
from apps.audit.choices import AuditActionChoices
from apps.audit.models.audit_event import AuditEvent
from apps.generics.utils.people import DELETED_USER_LABEL
from apps.notifications.models.notification import Notification
from apps.notifications.models.notification_preference import NotificationPreference
from apps.platform.models import Impersonation
from apps.privacy.choices import DataSubjectChoices, DeletionStatusChoices
from apps.privacy.models import DataExport, DeletionRequest, LegalAcceptance
from apps.teams.models.team_member import TeamMember

LABEL_SEPARATOR = ' · '


@dataclass
class AccountPurge:
    user: User
    deletion: DeletionRequest
    counts: dict[str, int] = field(default_factory=dict)

    def count(self, name: str, amount: int) -> None:
        if amount:
            self.counts[name] = self.counts.get(name, 0) + amount


def neutral_email(user_id: int) -> str:
    return f'deleted-{user_id}@deleted.invalid'


def neutral_username(user_id: int) -> str:
    """``deleted-<id>``, unless another person already chose that username."""
    username = f'deleted-{user_id}'
    taken = get_user_model().objects.exclude(pk=user_id)
    while taken.filter(username=username).exists():
        username = f'{username}-'
    return username


@dataclass(frozen=True)
class FormerValues:
    """Values the User had, read from their own account events."""

    usernames: set[str] = field(default_factory=set)
    names: set[str] = field(default_factory=set)
    emails: set[str] = field(default_factory=set)
    verified_emails: set[str] = field(default_factory=set)


def _former_values(user) -> FormerValues:
    found = FormerValues()
    events = (
        AuditEvent.objects.filter(subject_user=user)
        .order_by('pk')
        .values_list('action', 'subject_label', 'changes')
    )
    for action, label, changes in events.iterator():
        email = label.split(LABEL_SEPARATOR)[0]
        if '@' in email:
            found.emails.add(email)
            if action == AuditActionChoices.AUTH_EMAIL_VERIFIED:
                found.verified_emails.add(email)
        for change in changes:
            values = {
                value
                for value in (change.get('before'), change.get('after'))
                if isinstance(value, str) and value
            }
            if change.get('field') == 'username':
                found.usernames.update(values)
            elif change.get('field') in ('first_name', 'last_name'):
                found.names.update(values)
    return found


def _without_new_holder(user, emails: set[str]) -> set[str]:
    """Emails that no other User has today: a former one may have a new holder."""
    others = get_user_model().objects.exclude(pk=user.pk)
    return {
        email
        for email in emails
        if email and not others.filter(email__iexact=email).exists()
    }


def proven_emails(user, former: FormerValues | None = None) -> set[str]:
    """
    Emails the User proved to own: verified, or of an Invitation they accepted. Any
    other one may belong to somebody else, whose records must stay.
    """
    former = former or _former_values(user)
    accepted = Invitation.objects.filter(
        Q(user=user) | Q(member__user=user),
        status=InvitationStatusChoices.ACCEPTED,
    ).exclude(email=neutral_email(user.pk))
    emails = former.verified_emails | set(accepted.values_list('email', flat=True))
    if user.email_verified:
        emails.add(user.email)
    return _without_new_holder(user, emails)


def received_invitations(user, emails: set[str]):
    condition = (
        Q(user=user) | Q(member__user=user) | Q(email__iexact=neutral_email(user.pk))
    )
    for email in emails:
        condition |= Q(email__iexact=email)
    return Invitation.objects.filter(condition)


def personal_data(user) -> PersonalData:
    former = _former_values(user)
    emails = proven_emails(user, former)
    names = former.names | former.usernames | former.emails
    names |= {user.first_name, user.last_name, user.full_name}
    names |= {user.username, user.email}
    members = Member.objects.filter(user=user)
    days = settings.ACCESS_RECORD_RETENTION_DAYS
    return PersonalData(
        user_id=user.pk,
        ids={
            'user': frozenset({user.pk}),
            'member': frozenset(members.values_list('pk', flat=True)),
            'invitation': frozenset(
                received_invitations(user, emails).values_list('pk', flat=True)
            ),
            'team_member': frozenset(
                TeamMember.objects.filter(member__user=user).values_list(
                    'pk', flat=True
                )
            ),
        },
        emails=frozenset(emails),
        names=frozenset(filter(None, names)),
        keep_sign_ins_after=timezone.now() - timedelta(days=days) if days else None,
    )


def delete_exports(purge: AccountPurge) -> None:
    exports = DataExport.objects.filter(
        requester=purge.user, kind=DataSubjectChoices.USER
    )
    for export in exports:
        delete_object(export.file_name)
        export.delete()
        purge.count('data_exports', 1)


def _personal_files(user) -> Iterator[StoredFile]:
    """Files only the User could see; an image in use by an Organization stays."""
    in_use = OrganizationImage.objects.filter(is_active=True, image__isnull=False)
    return (
        StoredFile.objects.filter(owner=user)
        .filter(Q(organization=None) | Q(viewing_permission=StoredFileAccess.OWNER))
        .exclude(pk__in=in_use.values('image_id'))
        .order_by('pk')
        .iterator()
    )


def delete_files(purge: AccountPurge) -> None:
    for stored_file in _personal_files(purge.user):
        AuditEvent.objects.anonymize_file(stored_file)
        delete_object(stored_file.file.name)
        stored_file.delete()
        purge.count('stored_files', 1)


@transaction.atomic
def delete_own_records(purge: AccountPurge) -> None:
    user = purge.user
    now = timezone.now()
    purge.count('notifications', Notification.objects.filter(user=user).delete()[0])
    NotificationPreference.objects.filter(user=user).delete()
    OutstandingToken.objects.filter(user=user).delete()
    purge.count(
        'team_members',
        TeamMember.objects.filter(member__user=user, is_active=True).update(
            is_active=False, updated_at=now
        ),
    )
    purge.count(
        'members',
        Member.objects.filter(user=user, is_active=True).update(
            is_active=False, updated_at=now
        ),
    )


def _clean_notifications(emails: set[str]) -> None:
    for email in emails:
        found = Notification.objects.filter(params__email__iexact=email)
        for notification in found.iterator():
            notification.params = {**notification.params, 'email': DELETED_USER_LABEL}
            notification.save(update_fields=['params'])


def _clean_admin_log(user, invitation_ids) -> None:
    targets: dict[type[Model], Any] = {
        get_user_model(): [user.pk],
        Member: Member.objects.filter(user=user).values_list('pk', flat=True),
        TeamMember: TeamMember.objects.filter(member__user=user).values_list(
            'pk', flat=True
        ),
        Invitation: invitation_ids,
        Impersonation: Impersonation.objects.filter(
            Q(staff=user) | Q(target=user)
        ).values_list('pk', flat=True),
    }
    condition = Q()
    for model, ids in targets.items():
        condition |= Q(
            content_type=ContentType.objects.get_for_model(model),
            object_id__in=[str(pk) for pk in ids],
        )
    LogEntry.objects.filter(condition).update(
        object_repr=DELETED_USER_LABEL, change_message=''
    )


@transaction.atomic
def clean_other_records(purge: AccountPurge) -> None:
    user = purge.user
    now = timezone.now()
    emails = proven_emails(user)
    Member.objects.filter(user=user).update(nickname=None, updated_at=now)
    invitations = received_invitations(user, emails)
    invitation_ids = list(invitations.values_list('pk', flat=True))
    received = Invitation.objects.filter(pk__in=invitation_ids)
    received.filter(status=InvitationStatusChoices.PENDING).update(
        status=InvitationStatusChoices.REVOKED, updated_at=now
    )
    purge.count(
        'invitations',
        received.exclude(email=neutral_email(user.pk)).update(
            email=neutral_email(user.pk), updated_at=now
        ),
    )
    _clean_notifications(emails)
    Impersonation.objects.filter(target=user).update(reason='')
    DeletionRequest.objects.filter(
        user=user, status=DeletionStatusChoices.CANCELED
    ).update(reason='')
    LegalAcceptance.objects.anonymize_user(user)
    _clean_admin_log(user, invitation_ids)


def clean_audit_events(purge: AccountPurge) -> None:
    purge.count(
        'audit_events', AuditEvent.objects.anonymize_user(personal_data(purge.user))
    )


STEPS: tuple[Callable[[AccountPurge], None], ...] = (
    delete_exports,
    delete_files,
    delete_own_records,
    clean_other_records,
    clean_audit_events,
)


def erase_user(user, now) -> None:
    user.groups.clear()
    user.user_permissions.clear()
    get_user_model().objects.filter(pk=user.pk).update(
        first_name=DELETED_USER_LABEL,
        last_name='',
        username=neutral_username(user.pk),
        email='',
        password=make_password(None),
        email_verified_at=None,
        email_verification_sent_at=None,
        preferred_language=PreferredLanguageChoices.EN,
        blocked_reason='',
        last_login=None,
        is_active=False,
        is_staff=False,
        is_superuser=False,
        token_version=F('token_version') + 1,
        deletion_scheduled_for=None,
        anonymized_at=now,
        updated_at=now,
    )
