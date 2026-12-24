import logging

from django.contrib.auth import get_user_model
from django.db.models import Exists, OuterRef

from apps.notifications.models import Notification
from apps.notifications.services import notify
from apps.privacy import registry
from apps.privacy.choices import LegalDocumentChoices
from apps.privacy.models import LegalAnnouncement
from apps.privacy.registry import LegalVersion
from apps.privacy.services import ACCEPTED_VERSION_FIELDS

logger = logging.getLogger(__name__)

BATCH_SIZE = 1000

NOTIFICATION_KEYS: dict[str, str] = {
    LegalDocumentChoices.TERMS: 'legal.terms_updated',
    LegalDocumentChoices.PRIVACY: 'legal.privacy_updated',
}


def _users_to_notify(entry: LegalVersion):
    """Users up to date with the relevant version, not yet told about ``entry``."""
    field = ACCEPTED_VERSION_FIELDS[entry.document]
    already_told = Notification.objects.filter(
        user=OuterRef('pk'),
        type=NOTIFICATION_KEYS[entry.document],
        params__version=entry.version,
    )
    return (
        get_user_model()
        .objects.filter(
            ~Exists(already_told),
            **{
                'is_active': True,
                f'{field}__gte': registry.latest_relevant(entry.document),
                f'{field}__lt': entry.version,
            },
        )
        .order_by('pk')
    )


def _announce(entry: LegalVersion) -> int:
    told = 0
    while users := list(_users_to_notify(entry)[:BATCH_SIZE]):
        created = notify(
            NOTIFICATION_KEYS[entry.document],
            users,
            params={'version': entry.version},
        )
        told += len(created)
        if len(created) != len(users):
            logger.error(
                'privacy.announcement_incomplete',
                extra={'document': entry.document, 'version': entry.version},
            )
            return told
    LegalAnnouncement.objects.get_or_create(
        document=entry.document, version=entry.version
    )
    return told


def announce_minor_documents() -> int:
    """Notify each User once about every current minor version."""
    return sum(
        _announce(entry)
        for entry in registry.current_documents()
        if not entry.is_relevant
        and not LegalAnnouncement.objects.filter(
            document=entry.document, version=entry.version
        ).exists()
    )
