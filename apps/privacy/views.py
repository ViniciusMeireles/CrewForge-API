from typing import cast

from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.choices import PreferredLanguageChoices
from apps.accounts.utils.language import current_language
from apps.privacy import registry
from apps.privacy.choices import LegalDocumentChoices
from apps.privacy.models import LegalAcceptance
from apps.privacy.serializers import (
    LanguageQuerySerializer,
    LegalAcceptanceCreateSerializer,
    LegalAcceptanceSerializer,
    LegalDocumentSerializer,
    LegalDocumentSummarySerializer,
    accepted_pairs,
)
from apps.privacy.services import accept_documents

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
