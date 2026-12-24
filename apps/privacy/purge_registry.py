"""
What the anonymization does with each relation to ``User`` (ADR-018). A test fails
when a model gets a relation that is not declared here.
"""

from enum import StrEnum

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import models


class PurgeAction(StrEnum):
    DELETE = 'delete'
    END = 'end'
    CLEAN = 'clean'
    KEEP = 'keep'


BOOKKEEPING_FIELDS = frozenset({'created_by', 'updated_by'})

USER_RELATIONS: dict[str, PurgeAction] = {
    'accounts.Invitation.user': PurgeAction.CLEAN,
    'accounts.Member.user': PurgeAction.END,
    'accounts.Organization.suspended_by': PurgeAction.KEEP,
    'accounts.StoredFile.owner': PurgeAction.CLEAN,
    'accounts.User.blocked_by': PurgeAction.KEEP,
    'accounts.User_groups.user': PurgeAction.DELETE,
    'accounts.User_user_permissions.user': PurgeAction.DELETE,
    'admin.LogEntry.user': PurgeAction.CLEAN,
    'audit.AuditEvent.actor_user': PurgeAction.CLEAN,
    'audit.AuditEvent.impersonator': PurgeAction.CLEAN,
    'audit.AuditEvent.subject_user': PurgeAction.CLEAN,
    'notifications.Notification.user': PurgeAction.DELETE,
    'notifications.NotificationPreference.user': PurgeAction.DELETE,
    'platform.Impersonation.staff': PurgeAction.KEEP,
    'platform.Impersonation.target': PurgeAction.CLEAN,
    'privacy.DataExport.requester': PurgeAction.DELETE,
    'privacy.DeletionRequest.requester': PurgeAction.KEEP,
    'privacy.DeletionRequest.user': PurgeAction.CLEAN,
    'privacy.LegalAcceptance.user': PurgeAction.CLEAN,
    'token_blacklist.OutstandingToken.user': PurgeAction.DELETE,
}


def relations_to(target: type[models.Model]) -> dict[str, models.Field]:
    """Every column that references ``target``, automatic models included."""
    return {
        f'{model._meta.label}.{field.name}': field
        for model in apps.get_models(include_auto_created=True)
        for field in model._meta.concrete_fields
        if field.is_relation and field.related_model is target
    }


def user_relation_action(label: str) -> PurgeAction | None:
    if label.rpartition('.')[2] in BOOKKEEPING_FIELDS:
        return PurgeAction.KEEP
    return USER_RELATIONS.get(label)


def unclassified_user_relations() -> list[str]:
    return sorted(
        label
        for label in relations_to(get_user_model())
        if user_relation_action(label) is None
    )
