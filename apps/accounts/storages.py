from typing import cast

from django.conf import settings
from django.core.files.storage import Storage, storages
from django.utils.deconstruct import deconstructible
from django.utils.functional import cached_property

from apps.accounts.consts import STORED_FILE_PUBLIC_PREFIX

OBJECT_STORAGE = 'object'
PUBLIC_CACHE_CONTROL = 'public, max-age=60'


def is_public_name(name: str | None) -> bool:
    return bool(name and name.startswith(STORED_FILE_PUBLIC_PREFIX))


def build_s3_storage(
    bucket_name: str,
    *,
    signed: bool,
    endpoint_url: str | None = None,
    object_parameters: dict | None = None,
):
    from storages.backends.s3 import S3Storage

    return S3Storage(
        bucket_name=bucket_name,
        endpoint_url=endpoint_url or settings.STORED_FILE_S3_ENDPOINT_URL,
        region_name=settings.STORED_FILE_S3_REGION,
        access_key=settings.STORED_FILE_S3_ACCESS_KEY_ID,
        secret_key=settings.STORED_FILE_S3_SECRET_ACCESS_KEY,
        signature_version='s3v4',
        addressing_style='path',
        default_acl=None,
        file_overwrite=False,
        querystring_auth=signed,
        querystring_expire=settings.STORED_FILE_SIGNED_URL_EXPIRY,
        object_parameters=object_parameters or {},
    )


@deconstructible(path='apps.accounts.storages.StoredFileStorage')
class StoredFileStorage(Storage):
    @property
    def is_object_storage(self) -> bool:
        return settings.STORED_FILE_STORAGE == OBJECT_STORAGE

    @cached_property
    def public_storage(self):
        return build_s3_storage(
            settings.STORED_FILE_PUBLIC_BUCKET,
            signed=False,
            object_parameters={'CacheControl': PUBLIC_CACHE_CONTROL},
        )

    @cached_property
    def private_storage(self):
        return build_s3_storage(settings.STORED_FILE_PRIVATE_BUCKET, signed=True)

    @cached_property
    def signing_storage(self):
        return self.build_signing_storage(settings.STORED_FILE_PRIVATE_BUCKET)

    @cached_property
    def public_signing_storage(self):
        return self.build_signing_storage(settings.STORED_FILE_PUBLIC_BUCKET)

    def build_signing_storage(self, bucket_name: str):
        endpoint = settings.STORED_FILE_S3_SIGNING_ENDPOINT_URL
        if not endpoint and bucket_name == settings.STORED_FILE_PRIVATE_BUCKET:
            return self.private_storage
        return build_s3_storage(bucket_name, signed=True, endpoint_url=endpoint or None)

    @property
    def disk_storage(self):
        return storages['default']

    def backend_for(self, name: str | None):
        if not self.is_object_storage:
            return self.disk_storage
        return self.public_storage if is_public_name(name) else self.private_storage

    def _open(self, name, mode='rb'):
        return self.backend_for(name).open(name, mode)

    def _save(self, name, content):
        return self.backend_for(name).save(name, content)

    def get_available_name(self, name, max_length=None):
        return self.backend_for(name).get_available_name(name, max_length=max_length)

    def delete(self, name):
        self.backend_for(name).delete(name)

    def exists(self, name):
        return self.backend_for(name).exists(name)

    def size(self, name):
        return self.backend_for(name).size(name)

    def listdir(self, path):
        return self.backend_for(path).listdir(path)

    def path(self, name):
        return self.backend_for(name).path(name)

    def url(self, name):
        if self.is_object_storage and is_public_name(name):
            return self.public_url(name)
        return self.backend_for(name).url(name)

    def public_url(self, name: str) -> str:
        return f'{settings.STORED_FILE_PUBLIC_BASE_URL.rstrip("/")}/{name}'

    def signed_url(self, name: str, *, content_type: str, disposition: str) -> str:
        signer = (
            self.public_signing_storage
            if is_public_name(name)
            else self.signing_storage
        )
        return signer.url(
            name,
            parameters={
                'ResponseContentType': content_type,
                'ResponseContentDisposition': disposition,
            },
            expire=settings.STORED_FILE_SIGNED_URL_EXPIRY,
        )

    def copy(self, name: str, new_name: str) -> str:
        if self.is_object_storage:
            source = self.backend_for(name)
            target = self.backend_for(new_name)
            client = target.connection.meta.client
            metadata: dict = {'MetadataDirective': 'COPY'}
            if is_public_name(new_name):
                head = client.head_object(Bucket=source.bucket_name, Key=name)
                metadata = {
                    'MetadataDirective': 'REPLACE',
                    'ContentType': head.get('ContentType', 'application/octet-stream'),
                    'CacheControl': PUBLIC_CACHE_CONTROL,
                }
            client.copy_object(
                CopySource={'Bucket': source.bucket_name, 'Key': name},
                Bucket=target.bucket_name,
                Key=new_name,
                **metadata,
            )
            return new_name
        with self.disk_storage.open(name, 'rb') as content:
            return self.disk_storage.save(new_name, content)


def stored_file_storage() -> StoredFileStorage:
    return cast(StoredFileStorage, storages['stored_files'])
