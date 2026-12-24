import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from django.core.exceptions import FieldDoesNotExist
from django.db.models import Q, TextField
from django.db.models.functions import Cast

from apps.audit.choices import AuditActionChoices, AuditActorTypeChoices
from apps.audit.services import model_for_target_type, model_target_type
from apps.generics.utils.people import DELETED_USER_LABEL

SIGN_IN_ACTIONS = (
    AuditActionChoices.AUTH_LOGIN_SUCCEEDED,
    AuditActionChoices.AUTH_LOGIN_FAILED,
)
PERSONAL_FIELDS = frozenset(
    {'first_name', 'last_name', 'username', 'email', 'nickname', 'blocked_reason'}
)
REFERENCES_WITHOUT_FIELD = {('organization', 'owner'): 'member'}
FILE_NAME_FIELDS = frozenset({'name', 'original_name', 'file'})
PERSON_TARGETS = ('user', 'member', 'invitation', 'team_member')


@dataclass(frozen=True)
class PersonalData:
    """
    What identifies a User in the audit trail. ``emails`` belong to one person and
    are looked for anywhere; ``names`` (usernames included) may be common words, so
    they only count in the events that point to the User and to no other person.
    """

    user_id: int
    ids: dict[str, frozenset[int]]
    emails: frozenset[str] = frozenset()
    names: frozenset[str] = frozenset()
    keep_sign_ins_after: datetime | None = None
    lowered: frozenset[str] = field(init=False)

    def __post_init__(self):
        object.__setattr__(
            self, 'lowered', frozenset(value.lower() for value in self.emails)
        )

    def is_email(self, value: str) -> bool:
        return value.lower() in self.lowered


def _json_text(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)[1:-1]


def points_to(person: PersonalData) -> Q:
    condition = (
        Q(actor_user_id=person.user_id)
        | Q(subject_user_id=person.user_id)
        | Q(impersonator_id=person.user_id)
        | Q(actor_member_id__in=person.ids['member'])
    )
    for target_type in PERSON_TARGETS:
        condition |= Q(
            target_type=target_type,
            target_id__in=[str(pk) for pk in person.ids[target_type]],
        )
    return condition


def mentions(person: PersonalData) -> Q:
    """Events of other people with a reference or an email of the User."""
    condition = Q()
    for pk in frozenset().union(*person.ids.values()):
        condition |= Q(changes__contains=[{'before': {'id': pk}}])
        condition |= Q(changes__contains=[{'after': {'id': pk}}])
    for value in person.emails:
        text = _json_text(value)
        condition |= Q(changes_text__icontains=text)
        condition |= Q(metadata_text__icontains=text)
    return condition


def with_json_text(queryset):
    return queryset.annotate(
        changes_text=Cast('changes', TextField()),
        metadata_text=Cast('metadata', TextField()),
    )


def _model_field(target_type: str, field_name: str) -> Any:
    if (model := model_for_target_type(target_type)) is None:
        return None
    try:
        return model._meta.get_field(field_name)
    except FieldDoesNotExist:
        return None


def _reference_type(target_type: str, field_name: str) -> str | None:
    if found := REFERENCES_WITHOUT_FIELD.get((target_type, field_name)):
        return found
    related = getattr(_model_field(target_type, field_name), 'related_model', None)
    return model_target_type(related) if related else None


def _has_choices(target_type: str, field_name: str) -> bool:
    """Such as a role: its value is never personal, even if equal to a name."""
    return bool(getattr(_model_field(target_type, field_name), 'choices', None))


def _clean_value(value: Any, person: PersonalData, *, own: bool) -> Any:
    if isinstance(value, dict):
        return {k: _clean_value(v, person, own=own) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean_value(item, person, own=own) for item in value]
    if isinstance(value, str) and (
        person.is_email(value) or (own and value in person.names)
    ):
        return DELETED_USER_LABEL
    return value


def _clean_change(
    change: dict, target_type: str, person: PersonalData, *, own: bool, personal: bool
) -> dict:
    name = change.get('field', '')
    if _has_choices(target_type, name):
        return change
    reference = _reference_type(target_type, name)
    cleaned = dict(change)
    for side in ('before', 'after'):
        value = change.get(side)
        if isinstance(value, dict) and 'id' in value and 'label' in value:
            if reference and value['id'] in person.ids.get(reference, ()):
                value = {**value, 'label': DELETED_USER_LABEL}
        elif personal and name in PERSONAL_FIELDS and value:
            value = DELETED_USER_LABEL
        else:
            value = _clean_value(value, person, own=own)
        cleaned[side] = value
    return cleaned


def _is_own_ip(event, person: PersonalData) -> bool:
    signed_in = (
        event.actor_user_id is None
        and event.subject_user_id == person.user_id
        and event.actor_type == AuditActorTypeChoices.USER
    )
    return signed_in or person.user_id in (event.actor_user_id, event.impersonator_id)


def _keeps_ip(event, person: PersonalData) -> bool:
    return (
        person.keep_sign_ins_after is not None
        and event.action in SIGN_IN_ACTIONS
        and event.created_at >= person.keep_sign_ins_after
    )


def clean_event(event, person: PersonalData) -> bool:
    """Remove the personal data from ``event``; ``True`` when something changed."""
    before = (
        event.actor_label,
        event.subject_label,
        event.target_label,
        event.changes,
        event.metadata,
        event.ip,
    )
    is_target = event.target_type in PERSON_TARGETS and event.target_id in {
        str(pk) for pk in person.ids[event.target_type]
    }
    is_actor = (
        event.actor_user_id == person.user_id
        or event.actor_member_id in person.ids['member']
    )
    is_subject = event.subject_user_id == person.user_id
    own = is_target or (
        event.target_type not in PERSON_TARGETS
        and (is_actor or is_subject or event.impersonator_id == person.user_id)
    )
    if is_actor and event.actor_label:
        event.actor_label = DELETED_USER_LABEL
    if is_subject and event.subject_label:
        event.subject_label = DELETED_USER_LABEL
    if is_target:
        event.target_label = DELETED_USER_LABEL
    personal = is_target or (is_subject and not event.target_type)
    event.changes = [
        _clean_change(change, event.target_type, person, own=own, personal=personal)
        for change in event.changes
    ]
    metadata = event.metadata
    if is_subject and event.organization_id is None:
        metadata = {k: v for k, v in metadata.items() if k != 'reason'}
    event.metadata = _clean_value(metadata, person, own=own)
    if _is_own_ip(event, person) and not _keeps_ip(event, person):
        event.ip = None
    return before != (
        event.actor_label,
        event.subject_label,
        event.target_label,
        event.changes,
        event.metadata,
        event.ip,
    )
