"""Neutral label of an anonymized User, shown in the language of the request."""

from typing import Any

from django.utils.translation import gettext_lazy as _

DELETED_USER_LABEL = 'Deleted user'
DELETED_USER_TEXT = _('Deleted user')

PERSON_NAME_FIELDS = ('first_name', 'full_name')


def person_label(value: Any) -> Any:
    """Translate the stored neutral label of an anonymized User, and only it."""
    return str(DELETED_USER_TEXT) if value == DELETED_USER_LABEL else value


def person_labels(value: Any) -> Any:
    """``person_label`` on every text of a JSON value."""
    if isinstance(value, dict):
        return {key: person_labels(item) for key, item in value.items()}
    if isinstance(value, list):
        return [person_labels(item) for item in value]
    return person_label(value)


class PersonNameSerializerMixin:
    def to_representation(self, instance):
        data = super().to_representation(instance)
        for name in PERSON_NAME_FIELDS:
            if name in data:
                data[name] = person_label(data[name])
        return data
