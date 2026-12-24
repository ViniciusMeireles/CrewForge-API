from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.validators import UniqueValidator

from apps.accounts.access import can_enter
from apps.accounts.choices import OrganizationErrorMessages
from apps.accounts.mixins.serializers import ModelSerializerMixin
from apps.accounts.models.organization import Organization, OrganizationProfile
from apps.accounts.serializers.mixins import CurrentPasswordMixin
from apps.accounts.services.organizations import create_owner_membership
from apps.billing.enforcement import SUSPENDED, organization_status
from apps.billing.services import start_subscription
from apps.generics.utils.shortcuts import get_object_or_none
from apps.generics.utils.strings import str_to_bool

SUSPENSION_INTERNAL_FIELDS = ['suspended_at', 'suspended_by', 'suspension_reason']


class OrganizationReadySerializer(ModelSerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = [
            'id',
            'name',
            'slug',
        ]
        read_only_fields = fields


class OrganizationProfileListRelatedSerializer(
    ModelSerializerMixin,
    serializers.ModelSerializer,
):
    logo_url = serializers.SerializerMethodField()

    class Meta:
        model = OrganizationProfile
        fields = ['id', 'logo_url']

    def get_logo_url(self, obj: OrganizationProfile) -> str | None:
        request = self.context.get('request')
        dark_logo_param = request.GET.get('dark_logo', 'false') if request else 'false'
        logo = obj.get_logo_obj(dark_priority=str_to_bool(value=dark_logo_param))
        if logo and logo.image:
            return logo.image.file_url
        return None


class OrganizationListSerializer(ModelSerializerMixin, serializers.ModelSerializer):
    """Serializer for the Organization model."""

    profile = OrganizationProfileListRelatedSerializer()
    billing_suspended = serializers.SerializerMethodField()
    can_enter = serializers.SerializerMethodField()

    class Meta:
        model = Organization
        fields = [
            'id',
            'name',
            'slug',
            'status',
            'profile',
            'billing_suspended',
            'can_enter',
        ]
        read_only_fields = fields

    def get_billing_suspended(self, obj: Organization) -> bool:
        return organization_status(obj) == SUSPENDED

    def get_can_enter(self, obj: Organization) -> bool:
        return can_enter(obj, self._viewer_role(obj))

    def _viewer_role(self, obj: Organization) -> str | None:
        if hasattr(obj, 'viewer_role'):
            return obj.viewer_role
        member = self.auth_member
        if member is None or member.organization_id != obj.pk:
            return None
        return member.role


class OrganizationProfileDetailRelatedSerializer(
    OrganizationProfileListRelatedSerializer
):
    class Meta:
        model = OrganizationProfile
        fields = ['id', 'website', 'description', 'logo_url']


@extend_schema_field({'type': 'integer', 'nullable': True, 'readOnly': True})
class OwnerIdField(serializers.Field):
    def __init__(self, **kwargs):
        kwargs.update(read_only=True, source='*')
        super().__init__(**kwargs)

    def to_representation(self, organization: Organization) -> int | None:
        owner = organization.owner
        return owner.pk if owner else None


class OrganizationDetailSerializer(ModelSerializerMixin, serializers.ModelSerializer):
    profile = OrganizationProfileDetailRelatedSerializer(read_only=True)
    owner = OwnerIdField()

    class Meta:
        model = Organization
        fields = [
            'id',
            'profile',
            'is_active',
            'created_at',
            'updated_at',
            'name',
            'slug',
            'status',
            'created_by',
            'updated_by',
            'owner',
        ]


class OrganizationProfileRelatedSerializer(
    ModelSerializerMixin,
    serializers.ModelSerializer,
):
    class Meta:
        model = OrganizationProfile
        fields = ['id', 'website', 'description']


class OrganizationSerializer(ModelSerializerMixin, serializers.ModelSerializer):
    """Serializer for the Organization model."""

    profile = OrganizationProfileRelatedSerializer(required=False)
    owner = OwnerIdField()

    class Meta:
        model = Organization
        exclude = SUSPENSION_INTERNAL_FIELDS
        read_only_fields = [*ModelSerializerMixin._default_read_only_fields, 'status']
        extra_kwargs = {
            'slug': {
                'validators': [
                    UniqueValidator(
                        queryset=Organization.objects.all(),
                        message=OrganizationErrorMessages.SLUG_TAKEN.label,
                    )
                ]
            }
        }

    def _get_profile_serializer(self, data) -> OrganizationProfileRelatedSerializer:
        profile_instance = None
        if self.instance:
            profile_instance = get_object_or_none(
                model_class=OrganizationProfile, organization=self.instance
            )
        return OrganizationProfileRelatedSerializer(
            data=data,
            context=self.context,
            partial=self.partial,
            instance=profile_instance,
        )

    def save(self, **kwargs):
        profile_data = self._validated_data.pop('profile', {}) or {}
        creating = not bool(self.instance)
        instance: Organization = super().save(**kwargs)
        if creating:
            create_owner_membership(organization=instance, user=self.auth_user)
            start_subscription(
                organization=instance,
                owner=self.auth_user,
                request=self.context.get('request'),
            )
        OrganizationProfile.objects.get_or_create(organization=instance)
        if profile_data:
            profile_serializer = self._get_profile_serializer(profile_data)
            if not profile_serializer.is_valid():
                raise serializers.ValidationError(
                    detail={
                        'profile': profile_serializer.errors,
                    },
                    code='invalid_profile',
                )
            profile_serializer.save(**{'organization': instance} if creating else {})
        return instance


class TransferOwnershipSerializer(CurrentPasswordMixin, serializers.Serializer):
    member = serializers.IntegerField(min_value=1)
