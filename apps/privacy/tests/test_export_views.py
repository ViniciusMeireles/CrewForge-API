import uuid
from datetime import timedelta
from unittest import mock

from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status as http_status
from rest_framework.test import APITestCase

from apps.accounts.factories.users import DEFAULT_PASSWORD, UserFactory
from apps.accounts.storages import stored_file_storage
from apps.audit.models.audit_event import AuditEvent
from apps.platform.tests.test_impersonation import REASON, signed_in
from apps.privacy.factories import DataExportFactory, DeletionRequestFactory
from apps.privacy.models import DataExport

STATE_URL = reverse('privacy:user-export')
DELAY = 'apps.privacy.tasks.generate_export.delay'


def file_url(export) -> str:
    return reverse('privacy:export-file', args=[export.uuid])


def stored_export(user, **kwargs) -> DataExport:
    export = DataExportFactory(requester=user, ready=True, **kwargs)
    export.file_name = stored_file_storage().save(
        f'private/exports/{export.uuid}.zip', ContentFile(b'zip')
    )
    export.save()
    return export


class ExportViewTestCase(APITestCase):
    def setUp(self):
        self.user = UserFactory()
        self.api = signed_in(self.user)

    def request_export(self, password=DEFAULT_PASSWORD, api=None):
        with mock.patch(DELAY) as delay:
            with self.captureOnCommitCallbacks(execute=True):
                response = (api or self.api).post(
                    STATE_URL, {'current_password': password}, format='json'
                )
        return response, delay

    def assert_conflict(self, response, reason):
        self.assertEqual(response.status_code, http_status.HTTP_409_CONFLICT)
        details = response.data['error']['details']
        self.assertEqual(details['reason'], reason)
        return details

    def test_no_export_yet(self):
        response = self.api.get(STATE_URL)
        self.assertEqual(response.data, {'export': None, 'next_request_at': None})

    def test_requests_in_the_background(self):
        response, delay = self.request_export()
        self.assertEqual(response.status_code, http_status.HTTP_202_ACCEPTED)
        export = DataExport.objects.get()
        self.assertEqual(response.data['export']['id'], str(export.uuid))
        self.assertEqual(response.data['export']['status'], 'in_progress')
        delay.assert_called_once_with(str(export.uuid))
        event = AuditEvent.objects.get(action='user.export.requested')
        self.assertEqual(event.subject_user, self.user)

    def test_wrong_password(self):
        response, delay = self.request_export('wrong')
        self.assertEqual(response.status_code, http_status.HTTP_400_BAD_REQUEST)
        delay.assert_not_called()
        self.assertFalse(DataExport.objects.exists())

    def test_anonymous(self):
        self.assertEqual(
            self.client.get(STATE_URL).status_code, http_status.HTTP_401_UNAUTHORIZED
        )

    def test_in_progress(self):
        DataExportFactory(requester=self.user)
        response, _delay = self.request_export()
        self.assert_conflict(response, 'export_in_progress')

    def test_one_in_progress_per_user_in_the_database(self):
        DataExportFactory(requester=self.user)
        with self.assertRaises(IntegrityError), transaction.atomic():
            DataExportFactory(requester=self.user)

    def test_cooldown_and_available_at(self):
        finished_at = timezone.now() - timedelta(hours=23)
        for status in ('ready', 'expired'):
            with self.subTest(status=status):
                DataExport.objects.all().delete()
                DataExportFactory(
                    requester=self.user,
                    ready=True,
                    status=status,
                    finished_at=finished_at,
                )
                response, _delay = self.request_export()
                details = self.assert_conflict(response, 'export_cooldown')
                expected = finished_at + timedelta(hours=24)
                self.assertEqual(details['available_at'], expected.isoformat())
                state = self.api.get(STATE_URL).data
                self.assertIsNotNone(state['next_request_at'])
        DataExport.objects.update(finished_at=timezone.now() - timedelta(hours=25))
        self.assertIsNone(self.api.get(STATE_URL).data['next_request_at'])
        self.assertEqual(
            self.request_export()[0].status_code, http_status.HTTP_202_ACCEPTED
        )

    def test_failed_does_not_count(self):
        DataExportFactory(requester=self.user, failed=True)
        state = self.api.get(STATE_URL).data
        self.assertEqual(state['export']['status'], 'failed')
        self.assertIsNone(state['next_request_at'])
        self.assertEqual(
            self.request_export()[0].status_code, http_status.HTTP_202_ACCEPTED
        )

    def test_expired_export_is_not_shown(self):
        DataExportFactory(
            requester=self.user,
            ready=True,
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        self.assertIsNone(self.api.get(STATE_URL).data['export'])

    def test_refused_when_the_deletion_started(self):
        DeletionRequestFactory(user=self.user, status='processing')
        self.assert_conflict(self.request_export()[0], 'deletion_started')

    def test_available_during_the_grace_period(self):
        DeletionRequestFactory(user=self.user)
        self.assertEqual(
            self.request_export()[0].status_code, http_status.HTTP_202_ACCEPTED
        )

    def test_download(self):
        export = stored_export(self.user)
        response = self.api.get(file_url(export))
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertEqual(response.getvalue(), b'zip')
        self.assertIn('attachment', response['Content-Disposition'])
        self.assertEqual(response['Cache-Control'], 'no-store')
        event = AuditEvent.objects.get(action='user.export.downloaded')
        self.assertEqual(event.subject_user, self.user)

    @override_settings(STORED_FILE_STORAGE='object')
    def test_download_from_object_storage(self):
        export = DataExportFactory(requester=self.user, ready=True)
        with mock.patch(
            'apps.accounts.storages.StoredFileStorage.signed_url',
            return_value='https://files.example.com/signed',
        ) as signed_url:
            response = self.api.get(file_url(export))
        self.assertEqual(response.status_code, http_status.HTTP_302_FOUND)
        self.assertEqual(response['Location'], 'https://files.example.com/signed')
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertIn('attachment', signed_url.call_args.kwargs['disposition'])

    def test_file_refused_to_others(self):
        export = stored_export(self.user)
        others = {
            'another user': signed_in(UserFactory()),
            'platform staff': signed_in(UserFactory(platform_role='admin')),
        }
        for name, api in others.items():
            with self.subTest(name):
                response = api.get(file_url(export))
                self.assertEqual(response.status_code, http_status.HTTP_404_NOT_FOUND)
        response = self.client.get(file_url(export))
        self.assertEqual(response.status_code, http_status.HTTP_401_UNAUTHORIZED)
        self.assertFalse(
            AuditEvent.objects.filter(action='user.export.downloaded').exists()
        )

    def test_file_not_available(self):
        exports = {
            'preparing': DataExportFactory(requester=self.user),
            'expired': stored_export(self.user, expires_at=timezone.now()),
            'missing object': DataExportFactory(requester=self.user, ready=True),
        }
        for name, export in exports.items():
            with self.subTest(name):
                response = self.api.get(file_url(export))
                self.assertEqual(response.status_code, http_status.HTTP_404_NOT_FOUND)
        response = self.api.get(reverse('privacy:export-file', args=[uuid.uuid4()]))
        self.assertEqual(response.status_code, http_status.HTTP_404_NOT_FOUND)

    def test_file_refused_while_impersonating(self):
        export = stored_export(self.user)
        staff = signed_in(UserFactory(platform_role='admin'))
        started = staff.post(
            reverse('platform:users-impersonate', args=[self.user.pk]),
            {'reason': REASON},
            format='json',
        )
        self.assertEqual(started.status_code, http_status.HTTP_200_OK)
        requested, _delay = self.request_export(api=staff)
        for response in (staff.get(file_url(export)), requested):
            self.assertEqual(response.status_code, http_status.HTTP_403_FORBIDDEN)
            self.assertEqual(response.data['error']['code'], 'READ_ONLY_IMPERSONATION')

    def test_only_requests_are_throttled(self):
        with mock.patch.multiple(
            'rest_framework.throttling.ScopedRateThrottle',
            allow_request=mock.Mock(return_value=False),
            wait=mock.Mock(return_value=60),
        ):
            self.assertEqual(
                self.request_export()[0].status_code,
                http_status.HTTP_429_TOO_MANY_REQUESTS,
            )
            self.assertEqual(
                self.api.get(STATE_URL).status_code, http_status.HTTP_200_OK
            )
