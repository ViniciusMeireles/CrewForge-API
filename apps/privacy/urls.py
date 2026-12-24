from django.urls import path

from apps.privacy.views import (
    LegalAcceptanceView,
    LegalDocumentListView,
    LegalDocumentView,
)

app_name = 'privacy'

urlpatterns = [
    path(
        'api/legal/documents/',
        LegalDocumentListView.as_view(),
        name='legal-documents',
    ),
    path(
        'api/legal/documents/<str:document>/',
        LegalDocumentView.as_view(),
        name='legal-document',
    ),
    path(
        'api/accounts/users/me/legal-acceptances/',
        LegalAcceptanceView.as_view(),
        name='legal-acceptances',
    ),
]
