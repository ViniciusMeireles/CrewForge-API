from urllib.parse import parse_qs, urlsplit

from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.test import SimpleTestCase, override_settings

from apps.accounts.choices import StoredFileAccess
from apps.accounts.factories.files import StoredFileFactory
from apps.accounts.services.stored_files import (
    area_for,
    content_disposition,
    download_redirect_url,
    name_in_area,
    strip_area,
)
from apps.accounts.storages import (
    StoredFileStorage,
    build_s3_storage,
    stored_file_storage,
)
from apps.accounts.tests.test_stored_files.object_storage import (
    OBJECT_SETTINGS,
    object_storage,
)


class StoredFileStorageRoutingTestCase(SimpleTestCase):
    def test_disk_mode_uses_default_storage(self):
        storage = stored_file_storage()
        self.assertFalse(storage.is_object_storage)
        self.assertIs(storage.backend_for('public/a.txt'), storages['default'])
        self.assertIs(storage.backend_for('private/a.txt'), storages['default'])

    def test_object_mode_routes_by_prefix(self):
        with object_storage() as buckets:
            storage = stored_file_storage()
            self.assertTrue(storage.is_object_storage)
            self.assertIs(storage.backend_for('public/a.txt'), buckets.public)
            self.assertIs(storage.backend_for('private/a.txt'), buckets.private)
            self.assertIs(storage.backend_for('stored/legacy.txt'), buckets.private)

    def test_object_mode_save_open_delete(self):
        with object_storage() as buckets:
            storage = stored_file_storage()
            name = storage.save('public/a.txt', ContentFile(b'hello'))
            self.assertTrue(buckets.public.exists(name))
            self.assertFalse(buckets.private.exists(name))
            with storage.open(name) as content:
                self.assertEqual(content.read(), b'hello')
            self.assertEqual(storage.size(name), 5)
            storage.delete(name)
            self.assertFalse(storage.exists(name))

    def test_public_url_uses_files_domain(self):
        with object_storage():
            self.assertEqual(
                stored_file_storage().url('public/a.png'),
                'https://files.test/public/a.png',
            )

    def test_copy_between_buckets(self):
        with object_storage() as buckets:
            storage = stored_file_storage()
            storage.save('public/a.txt', ContentFile(b'hello'))
            storage.copy('public/a.txt', 'private/a.txt')
            with buckets.private.open('private/a.txt') as content:
                self.assertEqual(content.read(), b'hello')
            self.assertTrue(buckets.public.exists('public/a.txt'))

    def test_copy_on_disk(self):
        storage = stored_file_storage()
        storage.save('public/disk.txt', ContentFile(b'disk'))
        storage.copy('public/disk.txt', 'private/disk.txt')
        with storage.open('private/disk.txt') as content:
            self.assertEqual(content.read(), b'disk')

    def test_s3_storage_uses_configured_endpoint(self):
        with override_settings(**OBJECT_SETTINGS):
            private = build_s3_storage('private-bucket', signed=True)
            public = build_s3_storage('public-bucket', signed=False)
        self.assertEqual(private.endpoint_url, 'https://s3.test')
        self.assertEqual(private.bucket_name, 'private-bucket')
        self.assertTrue(private.querystring_auth)
        self.assertEqual(private.querystring_expire, 300)
        self.assertFalse(private.file_overwrite)
        self.assertFalse(public.querystring_auth)

    def test_signing_endpoint_defaults_to_api_endpoint(self):
        storage = StoredFileStorage()
        with override_settings(**OBJECT_SETTINGS):
            self.assertIs(storage.signing_storage, storage.private_storage)

    def test_signing_endpoint_override(self):
        storage = StoredFileStorage()
        with override_settings(
            **OBJECT_SETTINGS,
            STORED_FILE_S3_SIGNING_ENDPOINT_URL='http://localhost:9000',
        ):
            self.assertEqual(
                storage.signing_storage.endpoint_url, 'http://localhost:9000'
            )
            self.assertEqual(storage.signing_storage.bucket_name, 'private-bucket')


class StoredFileAreaTestCase(SimpleTestCase):
    def test_area_for_permission(self):
        self.assertEqual(area_for(StoredFileAccess.PUBLIC), 'public/')
        for permission in StoredFileAccess.values:
            if permission != StoredFileAccess.PUBLIC:
                with self.subTest(permission=permission):
                    self.assertEqual(area_for(permission), 'private/')

    def test_name_in_area_never_doubles_the_prefix(self):
        self.assertEqual(
            name_in_area('public/stored/a.txt', 'private/'), 'private/stored/a.txt'
        )
        self.assertEqual(name_in_area('stored/a.txt', 'public/'), 'public/stored/a.txt')
        self.assertEqual(strip_area('private/stored/a.txt'), 'stored/a.txt')


class SignedUrlTestCase(SimpleTestCase):
    def stored_file(self, content_type, name='Report.pdf'):
        stored_file = StoredFileFactory.build(
            content_type=content_type, name=name, organization=None, owner=None
        )
        stored_file.file.name = 'private/stored/files/x/2026/12/23/file'
        return stored_file

    def query(self, url):
        return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}

    def test_signed_url_expiry_300(self):
        with object_storage():
            url = download_redirect_url(
                self.stored_file('application/pdf'), download=False
            )
        self.assertTrue(url.startswith('https://s3.test/private-bucket/private/'))
        self.assertEqual(self.query(url)['X-Amz-Expires'], '300')

    def test_signed_url_disposition(self):
        cases = [
            ('image/png', False, 'inline'),
            ('image/png', True, 'attachment'),
            ('application/pdf', False, 'attachment'),
            ('text/plain', False, 'attachment'),
        ]
        with object_storage():
            for content_type, download, kind in cases:
                with self.subTest(content_type=content_type, download=download):
                    query = self.query(
                        download_redirect_url(
                            self.stored_file(content_type), download=download
                        )
                    )
                    self.assertEqual(query['ResponseContentType'], content_type)
                    self.assertTrue(
                        query['ResponseContentDisposition'].startswith(kind)
                    )

    def test_disposition_encodes_non_ascii_names(self):
        stored_file = self.stored_file('application/pdf', name='Relatório final.pdf')
        self.assertEqual(
            content_disposition(stored_file, download=False),
            "attachment; filename*=UTF-8''Relat%C3%B3rio%20final.pdf",
        )

    def test_public_name_redirects_to_public_url(self):
        stored_file = self.stored_file('image/png')
        stored_file.file.name = 'public/stored/a.png'
        with object_storage():
            self.assertEqual(
                download_redirect_url(stored_file, download=False),
                'https://files.test/public/stored/a.png',
            )


class PublicObjectTestCase(SimpleTestCase):
    def test_public_bucket_objects_get_short_cache_control(self):
        storage = StoredFileStorage()
        with override_settings(**OBJECT_SETTINGS):
            self.assertEqual(
                storage.public_storage.object_parameters,
                {'CacheControl': 'public, max-age=60'},
            )
            self.assertEqual(storage.private_storage.object_parameters, {})

    def test_copy_into_public_replaces_cache_control(self):
        with object_storage() as buckets:
            storage = stored_file_storage()
            storage.save('private/a.png', ContentFile(b'png'))
            storage.copy('private/a.png', 'public/a.png')
            storage.save('public/b.png', ContentFile(b'png'))
            storage.copy('public/b.png', 'private/b.png')
        self.assertEqual(
            buckets.public.last_copy_metadata,
            {
                'MetadataDirective': 'REPLACE',
                'ContentType': 'image/png',
                'CacheControl': 'public, max-age=60',
            },
        )
        self.assertEqual(
            buckets.private.last_copy_metadata, {'MetadataDirective': 'COPY'}
        )

    def stored_file(self, content_type):
        stored_file = StoredFileFactory.build(
            content_type=content_type, name='Logo.png', organization=None, owner=None
        )
        stored_file.file.name = 'public/stored/files/x/logo'
        return stored_file

    def test_public_download_flag_gets_signed_attachment(self):
        with object_storage():
            url = download_redirect_url(self.stored_file('image/png'), download=True)
        query = parse_qs(urlsplit(url).query)
        self.assertTrue(url.startswith('https://s3.test/public-bucket/public/'))
        self.assertTrue(query['ResponseContentDisposition'][0].startswith('attachment'))

    def test_public_non_inline_type_gets_signed_attachment(self):
        with object_storage():
            url = download_redirect_url(
                self.stored_file('application/pdf'), download=False
            )
        query = parse_qs(urlsplit(url).query)
        self.assertTrue(url.startswith('https://s3.test/public-bucket/'))
        self.assertTrue(query['ResponseContentDisposition'][0].startswith('attachment'))

    def test_public_inline_image_uses_public_url(self):
        with object_storage():
            url = download_redirect_url(self.stored_file('image/png'), download=False)
        self.assertEqual(url, 'https://files.test/public/stored/files/x/logo')
