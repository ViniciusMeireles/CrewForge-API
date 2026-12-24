import os
import secrets

from .base import *  # noqa
from .base import BASE_DIR

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY') or secrets.token_urlsafe(64)

ALLOWED_HOSTS = ['*']
SECURE_SSL_REDIRECT = False
MEDIA_ROOT = BASE_DIR / 'media'
STATIC_ROOT = BASE_DIR / 'staticfiles'

TESTING = True

CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}

CELERY_BROKER_URL = 'memory://'
CELERY_RESULT_BACKEND = 'cache+memory://'
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
CELERY_TASK_IGNORE_RESULT = True

# Uploaded files live in memory during tests: nothing is written to MEDIA_ROOT.
STORAGES = {
    **STORAGES,  # noqa: F405
    'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}

REST_FRAMEWORK = {
    **REST_FRAMEWORK,  # noqa: F405
    'DEFAULT_THROTTLE_RATES': {
        **REST_FRAMEWORK['DEFAULT_THROTTLE_RATES'],  # noqa: F405
        'auth': '10000/min',
        'auth_refresh': '10000/min',
    },
}

LOGGING = {
    **LOGGING,  # noqa: F405
    'handlers': {'console': {'class': 'logging.NullHandler'}},
}

LEGAL_DOCUMENTS_DIR = str(BASE_DIR / 'apps/privacy/tests/empty_documents')

PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
