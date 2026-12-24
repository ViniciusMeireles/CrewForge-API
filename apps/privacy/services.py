from collections.abc import Iterable

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers

from apps.accounts.utils.language import current_language
from apps.audit.choices import AuditActionChoices
from apps.audit.services import record_audit_event
from apps.generics.utils.requests import client_ip
from apps.privacy import registry
from apps.privacy.choices import LegalDocumentChoices
from apps.privacy.exceptions import DocumentOutdated
from apps.privacy.models import LegalAcceptance
from apps.privacy.registry import LegalVersion

ACCEPTANCE_REQUIRED = _('Accept the Terms of Use and the Privacy Policy to continue.')

ACCEPTED_VERSION_FIELDS: dict[str, str] = {
    LegalDocumentChoices.TERMS: 'accepted_terms_version',
    LegalDocumentChoices.PRIVACY: 'accepted_privacy_version',
}


def pending_documents(user) -> list[LegalVersion]:
    """Current version of each document whose latest relevant one is not accepted."""
    return [
        entry
        for entry in registry.current_documents()
        if getattr(user, ACCEPTED_VERSION_FIELDS[entry.document])
        < registry.latest_relevant(entry.document)
    ]


def is_outdated(accepted: Iterable[tuple[str, int]]) -> bool:
    current = {
        (entry.document, entry.version) for entry in registry.current_documents()
    }
    return not set(accepted) <= current


@transaction.atomic
def accept_documents(*, user, accepted: Iterable[tuple[str, int]], request) -> None:
    """Record the acceptance of ``accepted``, which must cover what is pending."""
    accepted = sorted(set(accepted))
    if is_outdated(accepted):
        raise DocumentOutdated()
    users = get_user_model().objects
    locked = users.select_for_update().get(pk=user.pk)
    pending = {entry.document for entry in pending_documents(locked)}
    if pending - {document for document, _version in accepted}:
        raise serializers.ValidationError({'accepted_documents': [ACCEPTANCE_REQUIRED]})
    versions = {}
    for document, version in accepted:
        _acceptance, created = LegalAcceptance.objects.get_or_create(
            user=locked,
            document=document,
            version=version,
            defaults={'language': current_language(), 'ip': client_ip(request)},
        )
        if created:
            record_audit_event(
                AuditActionChoices.USER_LEGAL_ACCEPTED,
                request=request,
                actor_user=locked,
                subject_user_id=locked.pk,
                metadata={'document': document, 'version': version},
            )
        field = ACCEPTED_VERSION_FIELDS[document]
        versions[field] = max(getattr(locked, field), version)
    if versions:
        users.filter(pk=locked.pk).update(**versions)
    for field, version in versions.items():
        setattr(user, field, version)
