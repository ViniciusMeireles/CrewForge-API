import json

from django.core.exceptions import ImproperlyConfigured

MIN_SECRET_LENGTH = 50
DEVELOPMENT_ENVIRONMENTS = frozenset({'local_development', 'devcontainer', 'test'})
INSECURE_PREFIX = 'django-insecure'


def require_secret(name: str, value: str | None) -> str:
    if not value:
        raise ImproperlyConfigured(f'{name} must be set.')
    if len(value) < MIN_SECRET_LENGTH:
        raise ImproperlyConfigured(
            f'{name} must have at least {MIN_SECRET_LENGTH} characters.'
        )
    if value.startswith(INSECURE_PREFIX):
        raise ImproperlyConfigured(f'{name} must not be a development key.')
    return value


def require_production_secrets(secret_key: str | None, simple_jwt: dict) -> str:
    require_secret('DJANGO_SECRET_KEY', secret_key)
    if 'SIGNING_KEY' in simple_jwt:
        require_secret('JWT_SIGNING_KEY', simple_jwt['SIGNING_KEY'])
    return secret_key


def require_num_proxies(rest_framework: dict) -> int:
    num_proxies = rest_framework.get('NUM_PROXIES')
    if num_proxies is None:
        raise ImproperlyConfigured(
            'NUM_PROXIES must be set (0 without a reverse proxy, 1 behind nginx).'
        )
    return num_proxies


def require_media_root(media_root: str | None) -> str:
    if not media_root:
        raise ImproperlyConfigured('MEDIA_ROOT must be set.')
    return media_root


STORED_FILE_STORAGE_MODES = frozenset({'disk', 'object'})
OBJECT_STORAGE_SETTINGS = (
    'STORED_FILE_S3_ENDPOINT_URL',
    'STORED_FILE_S3_ACCESS_KEY_ID',
    'STORED_FILE_S3_SECRET_ACCESS_KEY',
    'STORED_FILE_PUBLIC_BUCKET',
    'STORED_FILE_PRIVATE_BUCKET',
    'STORED_FILE_PUBLIC_BASE_URL',
)


def require_stored_file_storage(mode: str, values: dict, media_root: str | None) -> str:
    if mode not in STORED_FILE_STORAGE_MODES:
        raise ImproperlyConfigured("STORED_FILE_STORAGE must be 'disk' or 'object'.")
    if mode == 'disk':
        require_media_root(media_root)
        return mode
    for name in OBJECT_STORAGE_SETTINGS:
        if not values.get(name):
            raise ImproperlyConfigured(
                f"{name} must be set when STORED_FILE_STORAGE is 'object'."
            )
    return mode


def normalize_admin_url(value: str) -> str:
    path = value.strip().strip('/')
    if not path:
        raise ImproperlyConfigured('ADMIN_URL must not be empty.')
    return f'{path}/'


def require_billing_gateway(gateway: str, api_key: str, webhook_token: str) -> str:
    if gateway != 'asaas':
        raise ImproperlyConfigured('BILLING_GATEWAY must be "asaas" in production.')
    if not api_key:
        raise ImproperlyConfigured('ASAAS_API_KEY must be set.')
    if not webhook_token:
        raise ImproperlyConfigured('ASAAS_WEBHOOK_TOKEN must be set.')
    return gateway


NFSE_TAXES = frozenset({'retainIss', 'iss', 'pis', 'cofins', 'csll', 'inss', 'ir'})


def parse_nfse_taxes(value: str) -> dict:
    if not value.strip():
        return {}
    try:
        taxes = json.loads(value)
    except ValueError:
        taxes = None
    if not isinstance(taxes, dict):
        raise ImproperlyConfigured('ASAAS_NFSE_TAXES must be a JSON object.')
    return taxes


def require_nfse_settings(
    enabled: bool,
    *,
    service_id: str,
    service_code: str,
    service_name: str,
    service_description: str,
    taxes: dict,
) -> bool:
    if not enabled:
        return False
    if not service_id and not service_code:
        raise ImproperlyConfigured(
            'ASAAS_NFSE_SERVICE_ID or ASAAS_NFSE_SERVICE_CODE must be set.'
        )
    if not service_name:
        raise ImproperlyConfigured('ASAAS_NFSE_SERVICE_NAME must be set.')
    if not service_description:
        raise ImproperlyConfigured('ASAAS_NFSE_SERVICE_DESCRIPTION must be set.')
    if missing := sorted(NFSE_TAXES - taxes.keys()):
        raise ImproperlyConfigured(f'ASAAS_NFSE_TAXES needs {", ".join(missing)}.')
    return True
