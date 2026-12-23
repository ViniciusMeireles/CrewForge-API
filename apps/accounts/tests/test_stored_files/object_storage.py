from contextlib import contextmanager
from types import SimpleNamespace
from urllib.parse import urlencode

from django.core.files.base import ContentFile
from django.core.files.storage import InMemoryStorage
from django.test import override_settings
from django.utils.crypto import get_random_string

from apps.accounts.storages import stored_file_storage

TEST_ACCESS_SECRET = get_random_string(16)

OBJECT_SETTINGS = {
    'STORED_FILE_STORAGE': 'object',
    'STORED_FILE_S3_ENDPOINT_URL': 'https://s3.test',
    'STORED_FILE_S3_ACCESS_KEY_ID': 'key',
    'STORED_FILE_S3_SECRET_ACCESS_KEY': TEST_ACCESS_SECRET,
    'STORED_FILE_PUBLIC_BUCKET': 'public-bucket',
    'STORED_FILE_PRIVATE_BUCKET': 'private-bucket',
    'STORED_FILE_PUBLIC_BASE_URL': 'https://files.test',
    'STORED_FILE_SIGNED_URL_EXPIRY': 300,
}


class FakeBucket(InMemoryStorage):
    def __init__(self, bucket_name, buckets):
        super().__init__()
        self.bucket_name = bucket_name
        self.buckets = buckets
        self.fail_delete = False
        self.fail_copy = False
        self.connection = SimpleNamespace(
            meta=SimpleNamespace(
                client=SimpleNamespace(
                    copy_object=self.copy_object, head_object=self.head_object
                )
            )
        )

    def delete(self, name):
        if self.fail_delete:
            raise OSError('delete refused')
        super().delete(name)

    def head_object(self, *, Bucket, Key):
        return {'ContentType': 'image/png'}

    def copy_object(self, *, CopySource, Bucket, Key, MetadataDirective, **metadata):
        self.last_copy_metadata = {'MetadataDirective': MetadataDirective, **metadata}
        source = self.buckets[CopySource['Bucket']]
        if source.fail_copy:
            raise OSError('copy refused')
        with source.open(CopySource['Key'], 'rb') as content:
            data = content.read()
        target = self.buckets[Bucket]
        if target.exists(Key):
            target.delete(Key)
        target.save(Key, ContentFile(data))

    def url(self, name, parameters=None, expire=None, http_method=None):
        query = {'X-Amz-Expires': expire, **(parameters or {})}
        return f'https://s3.test/{self.bucket_name}/{name}?{urlencode(query)}'


@contextmanager
def object_storage():
    buckets = {}
    public = FakeBucket('public-bucket', buckets)
    private = FakeBucket('private-bucket', buckets)
    buckets.update({'public-bucket': public, 'private-bucket': private})
    storage = stored_file_storage()
    with override_settings(**OBJECT_SETTINGS):
        storage.__dict__['public_storage'] = public
        storage.__dict__['private_storage'] = private
        storage.__dict__['signing_storage'] = private
        storage.__dict__['public_signing_storage'] = public
        try:
            yield SimpleNamespace(public=public, private=private)
        finally:
            storage.__dict__.pop('public_storage', None)
            storage.__dict__.pop('private_storage', None)
            storage.__dict__.pop('signing_storage', None)
            storage.__dict__.pop('public_signing_storage', None)
