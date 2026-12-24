import logging
from collections.abc import Iterable

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework.generics import get_object_or_404

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.models.member import Member
from apps.accounts.utils.language import resolve_recipient_language
from apps.audit.choices import AuditActionChoices
from apps.audit.services import record_audit_event
from apps.generics.utils.db import queue_on_commit
from apps.notifications import catalog
from apps.notifications.catalog import NotificationType
from apps.notifications.models.notification import Notification
from apps.notifications.models.notification_preference import NotificationPreference

logger = logging.getLogger(__name__)

User = get_user_model()

PURGE_BATCH_SIZE = 5000


def _unique_active_users(users: Iterable) -> list:
    found: dict[int, object] = {}
    for user in users:
        if user is not None and user.is_active and user.pk not in found:
            found[user.pk] = user
    return list(found.values())


def notify(key: str, users: Iterable, *, organization=None, params=None) -> list:
    entry = catalog.get_type(key)
    recipients = _unique_active_users(users)
    organization_id = getattr(organization, 'pk', None)
    if not recipients:
        return []
    if entry.is_organization_kind and organization_id is None:
        logger.warning('notifications.missing_organization', extra={'type': key})
        return []
    if not entry.is_organization_kind:
        organization_id = None
    try:
        with transaction.atomic():
            created = Notification.objects.bulk_create(
                Notification(
                    user=user,
                    organization_id=organization_id,
                    type=key,
                    params=dict(params or {}),
                )
                for user in recipients
            )
    except Exception:
        logger.exception(
            'notifications.create_failed',
            extra={
                'type': key,
                'organization_id': organization_id,
                'recipients': len(recipients),
            },
        )
        return []
    logger.debug('notifications.created', extra={'type': key, 'count': len(created)})
    return created


def wants_email(user, entry: NotificationType) -> bool:
    if entry.mandatory is not False:
        return True
    return not NotificationPreference.objects.filter(
        user=user, type=entry.preference_key, email=False
    ).exists()


def queue_user_email(user, email_class_path: str, kwargs: dict) -> None:
    from apps.generics.tasks import send_email

    if user is None or not user.email:
        return
    email = user.email
    language = resolve_recipient_language(user)
    queue_on_commit(
        lambda: send_email.apply_async(
            kwargs={
                'email_class_path': email_class_path,
                'recipient_list': [email],
                'kwargs': kwargs,
                'language': language,
            },
            countdown=1,
        ),
        f'{email_class_path} for user {user.pk}',
    )


def _email_if_wanted(users: Iterable, entry: NotificationType, kwargs: dict) -> None:
    if not entry.email_class:
        return
    for user in users:
        if wants_email(user, entry):
            queue_user_email(user, entry.email_class, kwargs)
        else:
            logger.debug(
                'notifications.email_skipped_by_preference', extra={'type': entry.key}
            )


def _active_members(organization):
    return Member.objects.filter_actives().filter(organization=organization)


def billing_recipients(organization) -> list:
    members = _active_members(organization).filter(
        role__in=[MemberRoleChoices.OWNER, MemberRoleChoices.ADMIN]
    )
    return _unique_active_users(
        member.user for member in members.select_related('user')
    )


def billing_params(organization, kwargs: dict) -> dict:
    return {
        'organization': organization.name,
        'plan': kwargs.get('plan_name', ''),
        'amount': kwargs.get('amount', ''),
        'date': kwargs.get('ends_on', ''),
    }


def notify_billing(email_class_name: str, organization, kwargs: dict) -> list:
    key = catalog.BILLING_EMAIL_KEYS.get(email_class_name)
    if key is None:
        return []
    return notify(
        key,
        billing_recipients(organization),
        organization=organization,
        params=billing_params(organization, kwargs),
    )


def notify_account(key: str, user, params: dict) -> list:
    return notify(key, [user], params=params)


def notify_organization_notice(email_class_name: str, user, kwargs: dict) -> list:
    key = catalog.ORGANIZATION_NOTICE_KEYS.get(email_class_name)
    if key is None:
        return []
    return notify_account(
        key, user, {'organization': kwargs.get('organization_name', '')}
    )


def notify_invitation_received(invitation) -> list:
    user = (
        User.objects.filter(
            is_active=True,
            email__iexact=invitation.email,
            email_verified_at__isnull=False,
        )
        .order_by('pk')
        .first()
    )
    if user is None:
        return []
    return notify_account(
        'invitation.received',
        user,
        {'organization': invitation.organization.name, 'role': invitation.role},
    )


def invitation_answered_recipients(invitation, answered_by) -> list:
    members = _active_members(invitation.organization).select_related('user')
    roles = [MemberRoleChoices.OWNER]
    if invitation.role in (MemberRoleChoices.MANAGER, MemberRoleChoices.MEMBER):
        roles.append(MemberRoleChoices.ADMIN)
    users = [member.user for member in members.filter(role__in=roles)]
    if invitation.created_by_id:
        sender = members.filter(user_id=invitation.created_by_id).first()
        if sender is not None:
            users.insert(0, sender.user)
    answered_by_id = getattr(answered_by, 'pk', None)
    return [u for u in _unique_active_users(users) if u.pk != answered_by_id]


def notify_invitation_answered(invitation, answered_by, *, accepted: bool) -> list:
    key = 'invitation.accepted' if accepted else 'invitation.declined'
    recipients = invitation_answered_recipients(invitation, answered_by)
    created = notify(
        key,
        recipients,
        organization=invitation.organization,
        params={'email': invitation.email, 'role': invitation.role},
    )
    _email_if_wanted(
        recipients,
        catalog.get_type(key),
        {
            'email': invitation.email,
            'organization_name': invitation.organization.name,
            'role': invitation.role,
            'accepted': accepted,
        },
    )
    return created


def notify_role_changed(member, previous_role: str) -> list:
    if previous_role == member.role:
        return []
    params = {
        'organization': member.organization.name,
        'previous_role': previous_role,
        'role': member.role,
    }
    created = notify(
        'member.role_changed',
        [member.user],
        organization=member.organization,
        params=params,
    )
    _email_if_wanted(
        [member.user],
        catalog.get_type('member.role_changed'),
        {
            'organization_name': member.organization.name,
            'previous_role': previous_role,
            'role': member.role,
        },
    )
    return created


def notify_member_removed(member) -> list:
    name = member.organization.name
    created = notify_account('member.removed', member.user, {'organization': name})
    _email_if_wanted(
        [member.user],
        catalog.get_type('member.removed'),
        {'organization_name': name},
    )
    return created


def _stored_preferences(user) -> dict[str, bool]:
    return dict(
        NotificationPreference.objects.filter(user=user).values_list('type', 'email')
    )


def email_preferences(user) -> list[dict]:
    stored = _stored_preferences(user)
    return [
        {
            'type': entry.preference_key,
            'category': entry.category,
            'label': str(entry.label),
            'mandatory': bool(entry.mandatory),
            'email': True
            if entry.mandatory
            else stored.get(entry.preference_key, True),
        }
        for entry in catalog.preference_entries()
    ]


@transaction.atomic
def update_email_preferences(user, items: list[dict], *, request=None) -> list[dict]:
    stored = _stored_preferences(user)
    changes = []
    for item in items:
        key, email = item['type'], item['email']
        before = stored.get(key, True)
        if before == email:
            continue
        NotificationPreference.objects.update_or_create(
            user=user, type=key, defaults={'email': email}
        )
        changes.append({'field': key, 'before': before, 'after': email})
    if changes:
        record_audit_event(
            AuditActionChoices.USER_NOTIFICATION_PREFERENCES_UPDATED,
            request=request,
            target=user,
            changes=changes,
            subject_user_id=user.pk,
        )
    return email_preferences(user)


def mark_read(queryset, pk) -> Notification:
    notification = get_object_or_404(queryset, pk=pk)
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=['read_at'])
    return notification


def mark_all_read(queryset) -> int:
    return queryset.unread().update(read_at=timezone.now())


def purge_expired(now=None) -> int:
    now = now or timezone.now()
    deleted = 0
    while True:
        ids = list(
            Notification.objects.expired(now).values_list('pk', flat=True)[
                :PURGE_BATCH_SIZE
            ]
        )
        if not ids:
            break
        deleted += Notification.objects.filter(pk__in=ids).delete()[0]
    logger.info('notifications.purged', extra={'deleted': deleted})
    return deleted
