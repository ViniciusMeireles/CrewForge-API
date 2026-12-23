from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from rest_framework import status as http_status
from rest_framework.test import APITestCase

from apps.accounts.choices import StoredFileAccess
from apps.accounts.factories.files import StoredFileFactory
from apps.accounts.models.files import StoredFile
from apps.accounts.tests.mixins import PNG_SIGNATURE, APITestCaseMixin
from apps.accounts.tests.test_stored_files.object_storage import object_storage


class StoredFileLifecycleTestCase(APITestCaseMixin, APITestCase):
    def setUp(self):
        self.organization = self.new_account()
        self.owner_user = self.organization.owner.user
        self.buckets = self.enterContext(object_storage())

    def png(self):
        return ContentFile(PNG_SIGNATURE + b'data', name='image.png')

    def create_file(self, **kwargs):
        return StoredFileFactory.create(
            organization=self.organization, owner=self.owner_user, **kwargs
        )

    def test_create_writes_private_prefixed_object(self):
        response = self.client.post(
            reverse('accounts:stored_files-list'),
            {
                'file': SimpleUploadedFile('notes.txt', b'notes'),
                'viewing_permission': StoredFileAccess.MEMBERS_ORGANIZATION,
                'updating_permission': StoredFileAccess.MEMBERS_ORGANIZATION,
            },
            format='multipart',
        )
        self.assertEqual(
            response.status_code, http_status.HTTP_201_CREATED, response.data
        )
        name = StoredFile.objects.get(uuid=response.data['uuid']).file.name
        self.assertTrue(name.startswith('private/stored/files/'))
        self.assertTrue(self.buckets.private.exists(name))
        self.assertFalse(self.buckets.public.exists(name))

    def test_public_file_goes_to_public_bucket(self):
        stored_file = self.create_file(public=True)
        self.assertTrue(stored_file.file.name.startswith('public/'))
        self.assertTrue(self.buckets.public.exists(stored_file.file.name))

    def test_replace_removes_previous_after_commit(self):
        stored_file = StoredFile.objects.get(pk=self.create_file().pk)
        old_name = stored_file.file.name
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            stored_file.file = ContentFile(b'new', name='new.txt')
            stored_file.save()
            self.assertTrue(self.buckets.private.exists(old_name))
        for callback in callbacks:
            callback()
        self.assertFalse(self.buckets.private.exists(old_name))
        self.assertTrue(self.buckets.private.exists(stored_file.file.name))

    def test_inactivate_removes_object_on_commit(self):
        stored_file = self.create_file()
        name = stored_file.file.name
        with self.captureOnCommitCallbacks(execute=True):
            stored_file.inactivate()
        self.assertFalse(self.buckets.private.exists(name))

    def test_destroy_endpoint_removes_object(self):
        stored_file = self.create_file()
        name = stored_file.file.name
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.delete(
                reverse(
                    'accounts:stored_files-detail', kwargs={'uuid': stored_file.uuid}
                )
            )
        self.assertEqual(response.status_code, http_status.HTTP_204_NO_CONTENT)
        self.assertFalse(self.buckets.private.exists(name))

    def test_hard_delete_removes_object(self):
        stored_file = self.create_file()
        name = stored_file.file.name
        with self.captureOnCommitCallbacks(execute=True):
            stored_file.delete()
        self.assertFalse(self.buckets.private.exists(name))

    def test_organization_cascade_removes_object(self):
        stored_file = self.create_file()
        name = stored_file.file.name
        with self.captureOnCommitCallbacks(execute=True):
            StoredFile.objects.filter(organization=self.organization).delete()
        self.assertFalse(self.buckets.private.exists(name))

    def test_remove_failure_logged_request_succeeds(self):
        stored_file = self.create_file()
        self.buckets.private.fail_delete = True
        with (
            self.assertLogs('apps.accounts.services.stored_files', 'ERROR') as logs,
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self.client.delete(
                reverse(
                    'accounts:stored_files-detail', kwargs={'uuid': stored_file.uuid}
                )
            )
        self.assertEqual(response.status_code, http_status.HTTP_204_NO_CONTENT)
        self.assertIn('stored_file.object_remove_failed', logs.output[0])

    def test_permission_change_moves_object(self):
        stored_file = StoredFile.objects.get(pk=self.create_file(file=self.png()).pk)
        private_name = stored_file.file.name
        with self.captureOnCommitCallbacks(execute=True):
            stored_file.viewing_permission = StoredFileAccess.PUBLIC
            stored_file.save()
        public_name = stored_file.file.name
        self.assertTrue(public_name.startswith('public/'))
        self.assertTrue(self.buckets.public.exists(public_name))
        self.assertFalse(self.buckets.private.exists(private_name))
        self.assertEqual(stored_file.file_url, f'https://files.test/{public_name}')

        stored_file = StoredFile.objects.get(pk=stored_file.pk)
        with self.captureOnCommitCallbacks(execute=True):
            stored_file.viewing_permission = StoredFileAccess.OWNER
            stored_file.save()
        self.assertTrue(stored_file.file.name.startswith('private/'))
        self.assertTrue(self.buckets.private.exists(stored_file.file.name))
        self.assertFalse(self.buckets.public.exists(public_name))
        self.assertNotIn('files.test', stored_file.file_url or '')

    def test_move_copy_failure_fails_update(self):
        stored_file = StoredFile.objects.get(pk=self.create_file().pk)
        name = stored_file.file.name
        self.buckets.private.fail_copy = True
        stored_file.viewing_permission = StoredFileAccess.PUBLIC
        with (
            self.assertLogs('apps.accounts.services.stored_files', 'ERROR'),
            self.assertRaises(OSError),
        ):
            stored_file.save()
        stored_file.refresh_from_db()
        self.assertEqual(stored_file.file.name, name)
        self.assertEqual(stored_file.viewing_permission, StoredFileAccess.OWNER)
        self.assertTrue(self.buckets.private.exists(name))

    def test_permission_change_through_api_moves_object(self):
        stored_file = self.create_file(file=self.png())
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.patch(
                reverse(
                    'accounts:stored_files-detail', kwargs={'uuid': stored_file.uuid}
                ),
                {
                    'viewing_permission': StoredFileAccess.PUBLIC,
                    'updating_permission': StoredFileAccess.PUBLIC,
                },
                format='multipart',
            )
        self.assertEqual(response.status_code, http_status.HTTP_200_OK, response.data)
        self.assertTrue(
            response.data['file_url'].startswith('https://files.test/public/')
        )

    def test_logo_embedded_from_routing_storage(self):
        logo = self.create_file(
            public=True, file=ContentFile(b'logo-bytes', name='logo.txt')
        )
        self.assertEqual(
            logo.to_base64(), f'data:{logo.content_type};base64,bG9nby1ieXRlcw=='
        )

    def test_upload_to_prefix_by_permission(self):
        for permission in StoredFileAccess.values:
            with self.subTest(permission=permission):
                stored_file = self.create_file(
                    viewing_permission=permission, updating_permission=permission
                )
                area = (
                    'public/' if permission == StoredFileAccess.PUBLIC else 'private/'
                )
                self.assertTrue(
                    stored_file.file.name.startswith(f'{area}stored/files/')
                )

    @override_settings(SELF_URL='http://api.test')
    def test_file_url_by_mode_and_area(self):
        public = self.create_file(public=True, file=self.png())
        private = self.create_file()
        self.assertEqual(public.file_url, f'https://files.test/{public.file.name}')
        self.assertEqual(public.public_url, public.file_url)
        self.assertIsNone(private.public_url)
        self.assertTrue(
            private.file_url.endswith(f'/stored-files/{private.uuid}/file/')
        )


class StoredFileDiskModeUrlTestCase(APITestCaseMixin, APITestCase):
    @override_settings(SELF_URL='http://api.test')
    def test_public_file_keeps_api_url_on_disk(self):
        organization = self.new_account()
        stored_file = StoredFileFactory.create(
            organization=organization, owner=organization.owner.user, public=True
        )
        self.assertTrue(stored_file.file.name.startswith('public/'))
        self.assertIsNone(stored_file.public_url)
        self.assertTrue(
            stored_file.file_url.endswith(f'/stored-files/{stored_file.uuid}/file/')
        )


class StoredFilePublicUrlTypeTestCase(APITestCaseMixin, APITestCase):
    @override_settings(SELF_URL='http://api.test')
    def test_public_non_image_keeps_api_download_url(self):
        organization = self.new_account()
        with object_storage():
            pdf = StoredFileFactory.create(
                organization=organization,
                owner=organization.owner.user,
                public=True,
                file=ContentFile(b'%PDF-1.4 data', name='doc.pdf'),
            )
            self.assertTrue(pdf.file.name.startswith('public/'))
            self.assertEqual(pdf.content_type, 'application/pdf')
            self.assertIsNone(pdf.public_url)
            self.assertTrue(pdf.file_url.endswith(f'/stored-files/{pdf.uuid}/file/'))
