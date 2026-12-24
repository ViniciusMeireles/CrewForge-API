from django.conf import settings
from django.urls import path

from apps.privacy.views import (
    AccountDeletionCancelView,
    AccountDeletionView,
    DataExportFileView,
    LegalAcceptanceView,
    LegalDocumentListView,
    LegalDocumentView,
    UserExportView,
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
    path('api/accounts/users/me/export/', UserExportView.as_view(), name='user-export'),
    path(
        'api/accounts/exports/<uuid:uuid>/file/',
        DataExportFileView.as_view(),
        name='export-file',
    ),
    path(
        'api/accounts/users/me/deletion/',
        AccountDeletionView.as_view(),
        name='account-deletion',
    ),
    path(
        'api/accounts/users/me/deletion/cancel/',
        AccountDeletionCancelView.as_view(),
        name='account-deletion-cancel',
    ),
]

if settings.ENVIRONMENT in ['local_development', 'test']:
    from apps.privacy import emails

    urlpatterns += [
        path(
            route='email-preview/privacy/export/ready/',
            view=emails.DataExportReadyEmail.as_view(),
            name='export_ready_email_preview',
        ),
        path(
            route='email-preview/privacy/export/failed/',
            view=emails.DataExportFailedEmail.as_view(),
            name='export_failed_email_preview',
        ),
        path(
            route='email-preview/privacy/account/deletion-scheduled/',
            view=emails.AccountDeletionScheduledEmail.as_view(),
            name='account_deletion_scheduled_email_preview',
        ),
        path(
            route='email-preview/privacy/account/kept/',
            view=emails.AccountKeptEmail.as_view(),
            name='account_kept_email_preview',
        ),
        path(
            route='email-preview/privacy/account/deleted/',
            view=emails.AccountDeletedEmail.as_view(),
            name='account_deleted_email_preview',
        ),
    ]
