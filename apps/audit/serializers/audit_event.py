from django.core.exceptions import FieldDoesNotExist
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.audit.choices import CHANGE_FIELD_LABELS
from apps.audit.models.audit_event import AuditEvent
from apps.audit.services import model_for_target_type
from apps.generics.utils.people import (
    DELETED_USER_LABEL,
    person_label,
    person_labels,
)


class AuditActorSerializer(serializers.Serializer):
    user_id = serializers.IntegerField(allow_null=True)
    member_id = serializers.IntegerField(allow_null=True)
    label = serializers.CharField()


class AuditImpersonatorSerializer(serializers.Serializer):
    user_id = serializers.IntegerField()
    label = serializers.CharField()


class AuditEventChangeSerializer(serializers.Serializer):
    field = serializers.CharField()
    field_display = serializers.CharField()
    before = serializers.JSONField(allow_null=True)
    after = serializers.JSONField(allow_null=True)


class AuditEventSerializer(serializers.ModelSerializer):
    action_display = serializers.CharField(source='get_action_display')
    actor = serializers.SerializerMethodField()
    impersonator = serializers.SerializerMethodField()
    changes = serializers.SerializerMethodField()
    metadata = serializers.DictField(read_only=True)

    class Meta:
        model = AuditEvent
        fields = [
            'id',
            'created_at',
            'action',
            'action_display',
            'actor_type',
            'actor',
            'impersonator',
            'organization_id',
            'organization_name',
            'subject_label',
            'target_type',
            'target_id',
            'target_label',
            'changes',
            'metadata',
            'ip',
        ]
        read_only_fields = fields

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for name in ('subject_label', 'target_label'):
            data[name] = person_label(data[name])
        data['metadata'] = person_labels(data['metadata'])
        return data

    @extend_schema_field(AuditActorSerializer(allow_null=True))
    def get_actor(self, obj: AuditEvent) -> dict | None:
        if not (obj.actor_user_id or obj.actor_member_id):
            return None
        return {
            'user_id': obj.actor_user_id,
            'member_id': obj.actor_member_id,
            'label': person_label(obj.actor_label),
        }

    @extend_schema_field(AuditImpersonatorSerializer(allow_null=True))
    def get_impersonator(self, obj: AuditEvent) -> dict | None:
        if not obj.impersonator_id:
            return None
        label = (
            DELETED_USER_LABEL
            if obj.impersonator.is_anonymized
            else str(obj.impersonator)
        )
        return {'user_id': obj.impersonator_id, 'label': person_label(label)}

    @extend_schema_field(AuditEventChangeSerializer(many=True))
    def get_changes(self, obj: AuditEvent) -> list[dict]:
        model = model_for_target_type(obj.target_type)
        return [
            {
                **change,
                'before': person_labels(change.get('before')),
                'after': person_labels(change.get('after')),
                'field_display': self.field_display(model, change['field']),
            }
            for change in obj.changes
        ]

    @staticmethod
    def field_display(model, field_name: str) -> str:
        if label := CHANGE_FIELD_LABELS.get(field_name):
            return str(label)
        if model is None:
            return field_name
        try:
            return str(model._meta.get_field(field_name).verbose_name)
        except FieldDoesNotExist:
            return field_name
