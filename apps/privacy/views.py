import logging
from typing import cast

from django.http import FileResponse, HttpResponseRedirect
from django.utils.translation import gettext_lazy as _
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.choices import PreferredLanguageChoices
from apps.accounts.serializers.mixins import CurrentPasswordMixin
from apps.accounts.storages import stored_file_storage
from apps.accounts.throttles import SelectiveAuthThrottleMixin
from apps.accounts.utils.auth_cookies import clear_auth_cookies
from apps.accounts.utils.language import current_language
from apps.audit.choices import AuditActionChoices
from apps.audit.services import record_audit_event
from apps.platform.exceptions import ReadOnlyImpersonation
from apps.privacy import registry
from apps.privacy.choices import (
    DataSubjectChoices,
    DeletionRequesterChoices,
    LegalDocumentChoices,
)
from apps.privacy.models import DataExport, LegalAcceptance
from apps.privacy.serializers import (
    AccountDeletionStateSerializer,
    DataExportStateSerializer,
    LanguageQuerySerializer,
    LegalAcceptanceCreateSerializer,
    LegalAcceptanceSerializer,
    LegalDocumentSerializer,
    LegalDocumentSummarySerializer,
    ScheduledDeletionSerializer,
    accepted_pairs,
)
from apps.privacy.services import (
    accept_documents,
    blocking_organizations,
    cancel_account_deletion,
    export_state,
    grace_period_end,
    open_deletion,
    request_user_export,
    schedule_account_deletion,
)

logger = logging.getLogger(__name__)

PRIVACY_TAGS = [cast(str, _('Privacy'))]


@extend_schema(
    tags=PRIVACY_TAGS,
    summary=_('List legal documents'),
    description=_('The current version of each published legal document.'),
    responses={200: LegalDocumentSummarySerializer(many=True)},
)
class LegalDocumentListView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, *args, **kwargs):
        serializer = LegalDocumentSummarySerializer(
            registry.current_documents(), many=True
        )
        return Response(serializer.data)


@extend_schema(
    tags=PRIVACY_TAGS,
    summary=_('Get legal document'),
    description=_(
        'The text of the current version, in the requested language or in the '
        'language of the request.'
    ),
    parameters=[
        OpenApiParameter(
            'document',
            str,
            OpenApiParameter.PATH,
            enum=LegalDocumentChoices.values,
        ),
        OpenApiParameter('language', str, enum=PreferredLanguageChoices.values),
    ],
    responses={200: LegalDocumentSerializer},
)
class LegalDocumentView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, document, *args, **kwargs):
        query = LanguageQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        if (version := registry.current(document)) is None:
            raise NotFound(_('This document is not available yet.'))
        language = query.validated_data.get('language') or current_language()
        serializer = LegalDocumentSerializer(version, context={'language': language})
        return Response(serializer.data)


class LegalAcceptanceView(APIView):
    permission_classes = [IsAuthenticated]

    def _history(self, request) -> Response:
        acceptances = LegalAcceptance.objects.filter(user=request.user)
        return Response(LegalAcceptanceSerializer(acceptances, many=True).data)

    @extend_schema(
        tags=PRIVACY_TAGS,
        summary=_('List accepted documents'),
        description=_('Every legal document version accepted by the user.'),
        responses={200: LegalAcceptanceSerializer(many=True)},
    )
    def get(self, request, *args, **kwargs):
        return self._history(request)

    @extend_schema(
        tags=PRIVACY_TAGS,
        summary=_('Accept legal documents'),
        description=_(
            'Accept the current version of every pending document. An outdated '
            'version is refused with 409.'
        ),
        request=LegalAcceptanceCreateSerializer,
        responses={200: LegalAcceptanceSerializer(many=True)},
    )
    def post(self, request, *args, **kwargs):
        serializer = LegalAcceptanceCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        accept_documents(
            user=request.user,
            accepted=accepted_pairs(serializer.validated_data['accepted_documents']),
            request=request,
        )
        return self._history(request)


class CurrentPasswordSerializer(CurrentPasswordMixin, serializers.Serializer):
    pass


def _confirm_password(request) -> None:
    serializer = CurrentPasswordSerializer(
        data=request.data, context={'request': request}
    )
    serializer.is_valid(raise_exception=True)


class UserExportView(SelectiveAuthThrottleMixin, APIView):
    permission_classes = [IsAuthenticated]

    def _state(self, request, status_code=status.HTTP_200_OK) -> Response:
        serializer = DataExportStateSerializer(export_state(request.user))
        return Response(serializer.data, status=status_code)

    @extend_schema(
        tags=PRIVACY_TAGS,
        summary=_('Get my data export'),
        description=_(
            'The latest export of the user, null when there is none or it expired, '
            'and when the next one can be requested.'
        ),
        responses={200: DataExportStateSerializer},
    )
    def get(self, request, *args, **kwargs):
        return self._state(request)

    @extend_schema(
        tags=PRIVACY_TAGS,
        summary=_('Request my data export'),
        description=_(
            'Prepare a ZIP with the data and files of the user in the background. '
            'It asks for the current password; one export every 24 hours.'
        ),
        request=CurrentPasswordSerializer,
        responses={202: DataExportStateSerializer},
    )
    def post(self, request, *args, **kwargs):
        _confirm_password(request)
        request_user_export(request.user, request)
        return self._state(request, status.HTTP_202_ACCEPTED)


@extend_schema(
    tags=PRIVACY_TAGS,
    summary=_('Download data export'),
    description=_(
        'The ZIP of a ready export, only for the user who requested it: the file, '
        'or a redirect to a short-lived signed URL on object storage.'
    ),
    responses={
        (200, 'application/zip'): OpenApiTypes.BINARY,
        302: OpenApiResponse(response=None, description=_('Signed URL of the file.')),
    },
)
class DataExportFileView(APIView):
    permission_classes = [IsAuthenticated]
    http_method_names = ['get', 'options']

    def get(self, request, uuid, *args, **kwargs):
        if getattr(request, 'impersonator', None) is not None:
            raise ReadOnlyImpersonation()
        export = DataExport.objects.filter(
            uuid=uuid, requester=request.user, kind=DataSubjectChoices.USER
        ).first()
        if export is None or not export.is_available:
            raise NotFound()
        response = self._file_response(export)
        response['Cache-Control'] = 'no-store'
        record_audit_event(
            AuditActionChoices.USER_EXPORT_DOWNLOADED,
            request=request,
            subject_user_id=request.user.pk,
        )
        return response

    def _file_response(self, export: DataExport):
        storage = stored_file_storage()
        if storage.is_object_storage:
            return HttpResponseRedirect(
                storage.signed_url(
                    export.file_name,
                    content_type='application/zip',
                    disposition=f'attachment; filename="{export.download_name}"',
                )
            )
        try:
            content = storage.open(export.file_name, 'rb')
        except FileNotFoundError as exc:
            logger.error('privacy.export.missing', extra={'export': str(export.uuid)})
            raise NotFound() from exc
        response = FileResponse(
            content,
            as_attachment=True,
            filename=export.download_name,
            content_type='application/zip',
        )
        response['X-Content-Type-Options'] = 'nosniff'
        return response


class AccountDeletionView(SelectiveAuthThrottleMixin, APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=PRIVACY_TAGS,
        summary=_('Get my account deletion'),
        description=_(
            'Whether the deletion is scheduled, when a request made now would take '
            'effect and what has to be resolved first.'
        ),
        responses={200: AccountDeletionStateSerializer},
    )
    def get(self, request, *args, **kwargs):
        user = request.user
        serializer = AccountDeletionStateSerializer(
            {
                'scheduled': open_deletion(user),
                'effective_at': grace_period_end(),
                'organizations': blocking_organizations(user),
                'has_platform_role': user.is_platform_staff,
            }
        )
        return Response(serializer.data)

    @extend_schema(
        tags=PRIVACY_TAGS,
        summary=_('Delete my account'),
        description=_(
            'Schedule the deletion of the account and end every session. It asks '
            'for the current password. Until the date the user can sign in to '
            'cancel it. Owners of active organizations are refused with 409.'
        ),
        request=CurrentPasswordSerializer,
        responses={201: ScheduledDeletionSerializer},
    )
    def post(self, request, *args, **kwargs):
        _confirm_password(request)
        deletion = schedule_account_deletion(
            request.user, request, requested_by=DeletionRequesterChoices.HOLDER
        )
        request.session.flush()
        response = Response(
            ScheduledDeletionSerializer(deletion).data, status=status.HTTP_201_CREATED
        )
        return clear_auth_cookies(response)


@extend_schema(
    tags=PRIVACY_TAGS,
    summary=_('Keep my account'),
    description=_(
        'Cancel the scheduled deletion: the account works as before. Refused with '
        '409 when nothing is scheduled or the deletion already started.'
    ),
    request=None,
    responses={204: OpenApiResponse(description=_('Deletion canceled.'))},
)
class AccountDeletionCancelView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        cancel_account_deletion(
            request.user, request, requested_by=DeletionRequesterChoices.HOLDER
        )
        return Response(status=status.HTTP_204_NO_CONTENT)
