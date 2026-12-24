from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.notifications import catalog
from apps.notifications.choices import NotificationCategoryChoices
from apps.notifications.models.notification import Notification
from apps.notifications.rendering import render


class NotificationOrganizationSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)


class NotificationSerializer(serializers.ModelSerializer):
    category = serializers.SerializerMethodField()
    title = serializers.SerializerMethodField()
    text = serializers.SerializerMethodField()
    link = serializers.SerializerMethodField()
    organization = NotificationOrganizationSerializer(read_only=True, allow_null=True)
    is_read = serializers.BooleanField(read_only=True)

    class Meta:
        model = Notification
        fields = [
            'id',
            'type',
            'category',
            'title',
            'text',
            'link',
            'organization',
            'is_read',
            'read_at',
            'created_at',
        ]
        read_only_fields = fields

    def _rendered(self, obj: Notification) -> dict:
        cache: dict[int, dict] = self.__dict__.setdefault('_rendered_cache', {})
        if obj.pk not in cache:
            entry = obj.entry
            cache[obj.pk] = (
                render(entry, obj.params)
                if entry
                else {'title': '', 'text': '', 'link': None}
            )
        return cache[obj.pk]

    @extend_schema_field(serializers.ChoiceField(NotificationCategoryChoices.choices))
    def get_category(self, obj: Notification) -> str:
        entry = obj.entry
        return entry.category if entry else ''

    def get_title(self, obj: Notification) -> str:
        return self._rendered(obj)['title']

    def get_text(self, obj: Notification) -> str:
        return self._rendered(obj)['text']

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_link(self, obj: Notification) -> str | None:
        return self._rendered(obj)['link']


class NotificationUnreadCountSerializer(serializers.Serializer):
    count = serializers.IntegerField()


class NotificationReadAllSerializer(serializers.Serializer):
    updated = serializers.IntegerField()


class NotificationPreferenceSerializer(serializers.Serializer):
    type = serializers.CharField()  # type: ignore[assignment]
    category = serializers.ChoiceField(NotificationCategoryChoices.choices)
    label = serializers.CharField()  # type: ignore[assignment]
    mandatory = serializers.BooleanField()
    email = serializers.BooleanField()


class NotificationPreferencesSerializer(serializers.Serializer):
    preferences = NotificationPreferenceSerializer(many=True)


def _preference_key_choices() -> list[tuple[str, str]]:
    return [
        (entry.preference_key, str(entry.label))
        for entry in catalog.preference_entries()
    ]


class NotificationPreferenceUpdateItemSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=[])  # type: ignore[assignment]
    email = serializers.BooleanField()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['type'].choices = _preference_key_choices()


class NotificationPreferencesUpdateSerializer(serializers.Serializer):
    preferences = NotificationPreferenceUpdateItemSerializer(
        many=True, allow_empty=True
    )

    def validate_preferences(self, items: list[dict]) -> list[dict]:
        keys = [item['type'] for item in items]
        if len(keys) != len(set(keys)):
            raise serializers.ValidationError(
                _('Each notification type can appear only once.')
            )
        for key in keys:
            entry = catalog.preference_entry(key)
            if entry is None or entry.mandatory:
                raise serializers.ValidationError(
                    _('This notification email cannot be turned off.')
                )
        return items
