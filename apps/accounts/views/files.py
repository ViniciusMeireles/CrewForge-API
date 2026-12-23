import logging
import operator
from functools import reduce

from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponseRedirect
from django.utils.translation import gettext_lazy as _
from django_filters.rest_framework import backends
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status as http_status
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser

from apps.accounts.choices import StoredFileAccess
from apps.accounts.filters.files import StoredFileFilter
from apps.accounts.mixins.views import ModelViewSetMixin, UploadSizeLimitMixin
from apps.accounts.models.files import StoredFile
from apps.accounts.models.organization import Organization
from apps.accounts.permissions.files import StoredFilePermission
from apps.accounts.serializers.files import (
    StoredFileCreateUpdateModelSerializer,
    StoredFileDetailModelSerializer,
    StoredFileListModelSerializer,
)
from apps.accounts.services.stored_files import download_redirect_url
from apps.accounts.storages import stored_file_storage
from apps.accounts.utils.files import is_inline_content_type, uploaded_size_delta
from apps.audit.choices import AuditActionChoices
from apps.billing.exceptions import STORAGE_BYTES
from apps.generics.utils.filters import orderable_filter_factory
from apps.generics.utils.schema import (
    extend_schema_create,
    extend_schema_model_view_set,
    extend_schema_partial_update,
    extend_schema_update,
)
from apps.generics.utils.strings import str_to_bool

logger = logging.getLogger(__name__)


@extend_schema_model_view_set(
    model=StoredFile,
    file=extend_schema(
        tags=StoredFile.schema_tags(),
        summary=_('Download file'),
        description=_(
            'Return the content of the stored file. With object storage, redirect to '
            'a signed URL valid for a few minutes (private file) or to the public URL '
            '(public file).'
        ),
        responses={
            http_status.HTTP_200_OK: OpenApiResponse(
                response=OpenApiTypes.BYTE,
                description=_('The file content (local disk storage).'),
            ),
            http_status.HTTP_302_FOUND: OpenApiResponse(
                description=_(
                    'Object storage: the Location header holds the signed or '
                    'public URL.'
                ),
            ),
            http_status.HTTP_404_NOT_FOUND: OpenApiResponse(
                description=_('File not found.'),
            ),
        },
        parameters=[
            OpenApiParameter(
                name='download',
                type=OpenApiTypes.BOOL,
                description=_(
                    'Download as an attachment. Only raster images are ever served '
                    'inline; every other type is always an attachment.'
                ),
            ),
        ],
    ),
    create=extend_schema_create(
        model=StoredFile,
        responses={http_status.HTTP_201_CREATED: StoredFileDetailModelSerializer},
    ),
    update=extend_schema_update(
        model=StoredFile,
        responses={http_status.HTTP_200_OK: StoredFileDetailModelSerializer},
    ),
    partial_update=extend_schema_partial_update(
        model=StoredFile,
        responses={http_status.HTTP_200_OK: StoredFileDetailModelSerializer},
    ),
)
class StoredFileViewSet(UploadSizeLimitMixin, ModelViewSetMixin, viewsets.ModelViewSet):
    serializer_class = StoredFileListModelSerializer
    permission_classes = [StoredFilePermission]
    filterset_class = orderable_filter_factory(
        StoredFileListModelSerializer, StoredFileFilter
    )
    filter_backends = [backends.DjangoFilterBackend]
    parser_classes = [MultiPartParser, FormParser]
    lookup_field = 'uuid'
    audit_actions = {
        'create': AuditActionChoices.STORED_FILE_UPLOADED,
        'update': AuditActionChoices.STORED_FILE_UPDATED,
        'partial_update': AuditActionChoices.STORED_FILE_UPDATED,
        'destroy': AuditActionChoices.STORED_FILE_DELETED,
    }
    plan_limits = {
        'create': STORAGE_BYTES,
        'update': STORAGE_BYTES,
        'partial_update': STORAGE_BYTES,
    }
    queryset = StoredFile.objects.all()

    def get_plan_limit_organization(self, serializer):
        organization = serializer.validated_data.get('organization')
        if organization is None and serializer.instance is not None:
            organization = serializer.instance.organization
        if isinstance(organization, int):
            return Organization.objects.get_or_none(pk=organization)
        return organization

    def get_plan_limit_adding(self, serializer) -> int:
        return uploaded_size_delta(
            serializer.validated_data.get('file'), serializer.instance
        )

    def get_queryset(self):
        queryset = super().get_queryset()

        auth_member = self.auth_member
        has_organization = bool(
            auth_member and auth_member.is_active and auth_member.organization_id
        )
        conditions = []
        if self.action != 'list':
            conditions.append(Q(viewing_permission=StoredFileAccess.PUBLIC))
        elif has_organization:
            conditions.append(
                Q(
                    viewing_permission=StoredFileAccess.PUBLIC,
                    organization_id=auth_member.organization_id,
                )
            )
        if auth_user := self.auth_user:
            conditions.append(
                Q(viewing_permission=StoredFileAccess.OWNER, owner_id=auth_user.id)
            )

        if has_organization:
            allowed_permissions = []
            if max_org_level := StoredFileAccess.max_org_level(member=auth_member):
                allowed_permissions = StoredFileAccess.permissions_levels_viewing.get(
                    max_org_level, []
                )
            allowed_permissions = set(allowed_permissions) & set(
                StoredFileAccess.organization_accesses
            )
            conditions.append(
                Q(
                    viewing_permission__in=allowed_permissions,
                    organization_id=auth_member.organization_id,
                )
            )

        if not conditions:
            return queryset.none()
        queryset = queryset.filter(reduce(operator.or_, conditions), is_active=True)
        if len(conditions) > 1:
            queryset = queryset.distinct()
        return queryset

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return StoredFileCreateUpdateModelSerializer
        elif self.action == 'retrieve':
            return StoredFileDetailModelSerializer
        return super().get_serializer_class()

    @action(detail=True, methods=['get'], url_path='file')
    def file(self, request, uuid=None, *args, **kwargs):
        obj = self.get_object()
        download = str_to_bool(request.GET.get('download', 'false'))
        if stored_file_storage().is_object_storage:
            response = HttpResponseRedirect(
                download_redirect_url(obj, download=download)
            )
            response['Cache-Control'] = 'no-store'
            return response
        try:
            obj.file.open('rb')
        except Exception as err:
            if obj.file and not getattr(obj.file, 'closed', True):
                obj.file.close()
            logger.error(
                msg=_('Error when trying to open file'),
                exc_info=True,
                extra={'uuid': uuid},
            )
            raise Http404(_('File object not found.')) from err

        inline = is_inline_content_type(obj.content_type) and not download
        response = FileResponse(
            obj.file,
            as_attachment=not inline,
            filename=obj.download_name,
            content_type=obj.content_type or 'application/octet-stream',
        )
        response['X-Content-Type-Options'] = 'nosniff'
        response['Content-Security-Policy'] = "sandbox; default-src 'none'"
        return response
