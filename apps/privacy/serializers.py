from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.fields import empty

from apps.accounts.choices import PreferredLanguageChoices
from apps.accounts.utils.language import current_language
from apps.privacy import registry
from apps.privacy.choices import (
    DataExportStatusChoices,
    DeletionRequesterChoices,
    LegalBlockTypeChoices,
    LegalDocumentChoices,
    LegalVersionKindChoices,
)
from apps.privacy.exceptions import DocumentOutdated
from apps.privacy.models import DataExport, DeletionRequest, LegalAcceptance
from apps.privacy.services import ACCEPTANCE_REQUIRED, is_outdated

PUBLIC_EXPORT_STATUSES = [
    choice
    for choice in DataExportStatusChoices.choices
    if choice[0] != DataExportStatusChoices.EXPIRED
]


def _language(serializer) -> str:
    return serializer.context.get('language') or current_language()


class LegalDocumentSummarySerializer(serializers.Serializer):
    document = serializers.ChoiceField(LegalDocumentChoices.choices, read_only=True)
    version = serializers.IntegerField(read_only=True)
    kind = serializers.ChoiceField(LegalVersionKindChoices.choices, read_only=True)
    published_on = serializers.DateField(read_only=True)
    summary = serializers.SerializerMethodField()

    def get_summary(self, obj) -> str:
        return obj.summary(_language(self))


class LegalBlockSerializer(serializers.Serializer):
    type = serializers.ChoiceField(LegalBlockTypeChoices.choices, read_only=True)
    items = serializers.ListField(child=serializers.CharField(), read_only=True)


class LegalSectionSerializer(serializers.Serializer):
    id = serializers.CharField(read_only=True)
    title = serializers.CharField(read_only=True)
    blocks = LegalBlockSerializer(many=True, read_only=True)


class LegalDocumentSerializer(LegalDocumentSummarySerializer):
    title = serializers.SerializerMethodField()
    language = serializers.SerializerMethodField()
    sections = serializers.SerializerMethodField()

    def get_title(self, obj) -> str:
        return obj.title(_language(self))

    @extend_schema_field(serializers.ChoiceField(PreferredLanguageChoices.choices))
    def get_language(self, obj) -> str:
        return _language(self)

    @extend_schema_field(LegalSectionSerializer(many=True))
    def get_sections(self, obj):
        sections = obj.sections[_language(self)]
        return LegalSectionSerializer(sections, many=True).data


class LanguageQuerySerializer(serializers.Serializer):
    language = serializers.ChoiceField(PreferredLanguageChoices.choices, required=False)


class LegalAcceptanceSerializer(serializers.ModelSerializer):
    class Meta:
        model = LegalAcceptance
        fields = ['document', 'version', 'accepted_at', 'language']
        read_only_fields = fields


class AcceptedDocumentSerializer(serializers.Serializer):
    document = serializers.ChoiceField(LegalDocumentChoices.choices)
    version = serializers.IntegerField(min_value=1)


def accepted_pairs(items) -> list[tuple[str, int]]:
    return [(item['document'], item['version']) for item in items]


class LegalAcceptanceCreateSerializer(serializers.Serializer):
    accepted_documents = AcceptedDocumentSerializer(many=True)


class SignupAcceptedDocuments(serializers.ListSerializer):
    """
    Acceptance sent by a sign-up: the current version of every published document,
    or nothing while no document is published.
    """

    child = AcceptedDocumentSerializer()

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('required', False)
        kwargs.setdefault('write_only', True)
        super().__init__(*args, **kwargs)

    def run_validation(self, data=empty):
        published = registry.current_documents()
        if data is empty or data is None:
            data = []
        accepted = accepted_pairs(super().run_validation(data))
        if is_outdated(accepted):
            raise serializers.ValidationError([DocumentOutdated.default_detail])
        if {document for document, _ in accepted} != {e.document for e in published}:
            raise serializers.ValidationError([ACCEPTANCE_REQUIRED])
        return accepted


class DataExportSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source='uuid', read_only=True)
    status = serializers.ChoiceField(PUBLIC_EXPORT_STATUSES, read_only=True)

    class Meta:
        model = DataExport
        fields = ['id', 'status', 'requested_at', 'finished_at', 'expires_at', 'size']
        read_only_fields = fields


class DataExportStateSerializer(serializers.Serializer):
    export = DataExportSerializer(read_only=True, allow_null=True)
    next_request_at = serializers.DateTimeField(read_only=True, allow_null=True)


class ScheduledDeletionSerializer(serializers.ModelSerializer):
    requested_by = serializers.ChoiceField(
        DeletionRequesterChoices.choices, read_only=True
    )

    class Meta:
        model = DeletionRequest
        fields = ['requested_at', 'scheduled_for', 'requested_by']
        read_only_fields = fields


class BlockingOrganizationSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    is_suspended = serializers.BooleanField(read_only=True)


class AccountDeletionStateSerializer(serializers.Serializer):
    scheduled = ScheduledDeletionSerializer(read_only=True, allow_null=True)
    effective_at = serializers.DateTimeField(read_only=True)
    organizations = BlockingOrganizationSerializer(many=True, read_only=True)
    has_platform_role = serializers.BooleanField(read_only=True)
