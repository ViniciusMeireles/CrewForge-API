from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from rest_framework import status as http_status
from rest_framework.test import APITestCase

from apps.accounts.choices import StoredFileAccess
from apps.accounts.factories.files import StoredFileFactory
from apps.accounts.factories.users import UserFactory
from apps.accounts.models.files import StoredFile
from apps.accounts.storages import stored_file_storage
from apps.accounts.tests.mixins import PNG_SIGNATURE, APITestCaseMixin
from apps.accounts.tests.permission_matrix import (
    ADMIN,
    ANONYMOUS,
    INACTIVE,
    MANAGER,
    MEMBER,
    OTHER_ORGANIZATION,
    OWNER,
    Action,
    PermissionMatrixMixin,
)
from apps.accounts.tests.test_stored_files.object_storage import object_storage


class StoredFileDownloadTestCase(APITestCaseMixin, APITestCase):
    def setUp(self):
        self.organization = self.new_account()
        self.owner_user = self.organization.owner.user

    def upload(self, name, content, permission=StoredFileAccess.OWNER):
        response = self.client.post(
            reverse(viewname='accounts:stored_files-list'),
            {
                'file': SimpleUploadedFile(name, content),
                'viewing_permission': permission,
                'updating_permission': permission,
                'owner': self.owner_user.id,
            },
            format='multipart',
        )
        self.assertEqual(response.status_code, http_status.HTTP_201_CREATED)
        return reverse(
            viewname='accounts:stored_files-file',
            kwargs={'uuid': response.data['uuid']},
        )

    def test_download_inline_for_raster_image(self):
        url = self.upload('logo.png', PNG_SIGNATURE + b'image')
        response = self.client.get(url)
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertIn('inline', response.get('Content-Disposition', ''))
        self.assertEqual(response['Content-Type'], 'image/png')

    def test_download_image_as_attachment_when_requested(self):
        url = self.upload('logo.png', PNG_SIGNATURE + b'image')
        response = self.client.get(url, {'download': 'true'})
        self.assertIn('attachment', response.get('Content-Disposition', ''))

    def test_non_image_is_always_attachment(self):
        url = self.upload('download_test.txt', b'<script>alert(1)</script>')
        response = self.client.get(url, {'download': 'false'})
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertIn('attachment', response.get('Content-Disposition', ''))

    def test_security_headers(self):
        for name, content in [
            ('logo.png', PNG_SIGNATURE + b'image'),
            ('notes.txt', b'plain text'),
        ]:
            with self.subTest(name=name):
                response = self.client.get(self.upload(name, content))
                self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
                self.assertEqual(
                    response['Content-Security-Policy'],
                    "sandbox; default-src 'none'",
                )

    def test_legacy_file_without_content_type_is_attachment(self):
        stored_file = StoredFileFactory(
            owner=self.owner_user,
            organization=self.organization,
        )
        StoredFile.objects.filter(pk=stored_file.pk).update(content_type='')
        url = reverse(
            viewname='accounts:stored_files-file', kwargs={'uuid': stored_file.uuid}
        )
        response = self.client.get(url)
        self.assertIn('attachment', response.get('Content-Disposition', ''))
        self.assertEqual(response['Content-Type'], 'application/octet-stream')

    def test_download_attachment(self):
        txt_file = SimpleUploadedFile(
            'attach_test.txt',
            b'Attachment content',
            content_type='text/plain',
        )
        payload = {
            'file': txt_file,
            'viewing_permission': StoredFileAccess.PUBLIC,
            'updating_permission': StoredFileAccess.PUBLIC,
        }
        create_resp = self.client.post(
            reverse(viewname='accounts:stored_files-list'),
            payload,
            format='multipart',
        )
        self.assertEqual(create_resp.status_code, http_status.HTTP_201_CREATED)
        file_uuid = create_resp.data['uuid']
        url = reverse(viewname='accounts:stored_files-file', kwargs={'uuid': file_uuid})
        response = self.client.get(url, {'download': 'true'})
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertIn('attachment', response.get('Content-Disposition', ''))

    def test_download_content_type(self):
        txt_file = SimpleUploadedFile(
            'ctype_test.txt',
            b'Content type test',
            content_type='text/plain',
        )
        payload = {
            'file': txt_file,
            'viewing_permission': StoredFileAccess.PUBLIC,
            'updating_permission': StoredFileAccess.PUBLIC,
        }
        create_resp = self.client.post(
            reverse(viewname='accounts:stored_files-list'),
            payload,
            format='multipart',
        )
        file_uuid = create_resp.data['uuid']
        url = reverse(viewname='accounts:stored_files-file', kwargs={'uuid': file_uuid})
        response = self.client.get(url)
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertEqual(response.get('Content-Type'), 'text/plain')

    def test_download_nonexistent_file(self):
        url = reverse(
            'accounts:stored_files-file',
            kwargs={'uuid': '00000000-0000-0000-0000-000000000000'},
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, http_status.HTTP_404_NOT_FOUND)

    def test_download_public_file_anonymous(self):
        txt_file = SimpleUploadedFile(
            'anon_test.txt',
            b'Anonymous download',
            content_type='text/plain',
        )
        payload = {
            'file': txt_file,
            'viewing_permission': StoredFileAccess.PUBLIC,
            'updating_permission': StoredFileAccess.PUBLIC,
        }
        create_resp = self.client.post(
            reverse(viewname='accounts:stored_files-list'),
            payload,
            format='multipart',
        )
        self.assertEqual(create_resp.status_code, http_status.HTTP_201_CREATED)
        file_uuid = create_resp.data['uuid']
        self.client.logout()
        url = reverse(viewname='accounts:stored_files-file', kwargs={'uuid': file_uuid})
        response = self.client.get(url)
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)


class StoredFileObjectDownloadTestCase(APITestCaseMixin, APITestCase):
    def setUp(self):
        self.organization = self.new_account()
        self.owner_user = self.organization.owner.user
        self.buckets = self.enterContext(object_storage())

    def file_url(self, stored_file, **query):
        url = reverse('accounts:stored_files-file', kwargs={'uuid': stored_file.uuid})
        return f'{url}?{urlencode(query)}' if query else url

    def test_object_mode_private_redirects_to_signed_url(self):
        stored_file = StoredFileFactory.create(
            organization=self.organization, owner=self.owner_user
        )
        response = self.client.get(self.file_url(stored_file))
        self.assertEqual(response.status_code, http_status.HTTP_302_FOUND)
        self.assertEqual(response['Cache-Control'], 'no-store')
        location = urlsplit(response['Location'])
        query = parse_qs(location.query)
        self.assertEqual(location.path, f'/private-bucket/{stored_file.file.name}')
        self.assertEqual(query['X-Amz-Expires'], ['300'])
        self.assertEqual(query['ResponseContentType'], ['text/plain'])
        self.assertTrue(query['ResponseContentDisposition'][0].startswith('attachment'))

    def test_object_mode_download_flag_forces_attachment(self):
        stored_file = StoredFileFactory.create(
            organization=self.organization,
            owner=self.owner_user,
            file=SimpleUploadedFile('pic.png', PNG_SIGNATURE + b'data'),
        )
        inline = parse_qs(
            urlsplit(self.client.get(self.file_url(stored_file))['Location']).query
        )
        attachment = parse_qs(
            urlsplit(
                self.client.get(self.file_url(stored_file, download='true'))['Location']
            ).query
        )
        self.assertTrue(inline['ResponseContentDisposition'][0].startswith('inline'))
        self.assertTrue(
            attachment['ResponseContentDisposition'][0].startswith('attachment')
        )

    def test_object_mode_public_redirects_to_public_url_anonymously(self):
        stored_file = StoredFileFactory.create(
            organization=self.organization,
            owner=self.owner_user,
            public=True,
            file=SimpleUploadedFile('logo.png', PNG_SIGNATURE + b'data'),
        )
        self.client.logout()
        self.client.force_authenticate(user=None)
        response = self.client.get(self.file_url(stored_file))
        self.assertEqual(response.status_code, http_status.HTTP_302_FOUND)
        self.assertEqual(
            response['Location'], f'https://files.test/{stored_file.file.name}'
        )

    def test_object_mode_denied_returns_404_without_signing(self):
        other = StoredFileFactory.create()
        with patch.object(
            type(stored_file_storage()), 'signed_url', autospec=True
        ) as signed_url:
            response = self.client.get(self.file_url(other))
        self.assertEqual(response.status_code, http_status.HTTP_404_NOT_FOUND)
        signed_url.assert_not_called()

    def test_object_mode_inactive_file_returns_404(self):
        stored_file = StoredFileFactory.create(
            organization=self.organization, owner=self.owner_user, is_active=False
        )
        response = self.client.get(self.file_url(stored_file))
        self.assertEqual(response.status_code, http_status.HTTP_404_NOT_FOUND)


def _download(**access):
    def url(case):
        stored_file = StoredFileFactory.create(
            organization=case.organization,
            owner=case.organization.owner.user,
            **access,
        )
        return reverse('accounts:stored_files-file', kwargs={'uuid': stored_file.uuid})

    return url


def _own_download(case):
    owner = case.actor_member.user if case.actor_member else UserFactory()
    stored_file = StoredFileFactory.create(organization=None, owner=owner)
    return reverse('accounts:stored_files-file', kwargs={'uuid': stored_file.uuid})


DOWNLOAD_ACTIONS = {
    'owners_file': Action('get', _download(org_owners=True)),
    'admins_file': Action('get', _download(org_admins=True)),
    'managers_file': Action('get', _download(org_managers=True)),
    'members_file': Action('get', _download(org_members=True)),
    'own_file': Action('get', _own_download),
    'public_file': Action('get', _download(public=True)),
}
DOWNLOAD_GRANTS = {
    OWNER: {'owners_file', 'admins_file', 'managers_file', 'members_file', 'own_file'},
    ADMIN: {'admins_file', 'managers_file', 'members_file', 'own_file'},
    MANAGER: {'managers_file', 'members_file', 'own_file'},
    MEMBER: {'members_file', 'own_file'},
    OTHER_ORGANIZATION: {'own_file'},
    INACTIVE: {'own_file'},
    ANONYMOUS: set(),
}


def _row(granted: set[str]) -> dict[str, int]:
    allowed = granted | {'public_file'}
    return {name: 302 if name in allowed else 404 for name in DOWNLOAD_ACTIONS}


class StoredFileObjectDownloadMatrixTestCase(
    PermissionMatrixMixin, APITestCaseMixin, APITestCase
):
    actions = DOWNLOAD_ACTIONS
    matrix = {actor: _row(granted) for actor, granted in DOWNLOAD_GRANTS.items()}

    def setUp(self):
        super().setUp()
        self.enterContext(object_storage())
