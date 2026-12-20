import os

from .base import *  # noqa
from .base import (
    ASAAS_API_KEY,
    ASAAS_NFSE_SERVICE_CODE,
    ASAAS_NFSE_SERVICE_DESCRIPTION,
    ASAAS_NFSE_SERVICE_ID,
    ASAAS_NFSE_SERVICE_NAME,
    ASAAS_NFSE_TAXES,
    ASAAS_WEBHOOK_TOKEN,
    BILLING_GATEWAY,
    BILLING_NFSE_ENABLED,
    MEDIA_ROOT,
    REST_FRAMEWORK,
    SECRET_KEY,
    SIMPLE_JWT,
)
from .checks import (
    require_billing_gateway,
    require_media_root,
    require_nfse_settings,
    require_num_proxies,
    require_production_secrets,
)
from .observability import init_sentry

DEBUG = False

SILENCED_SYSTEM_CHECKS = ['security.W021']

require_production_secrets(SECRET_KEY, SIMPLE_JWT)
require_num_proxies(REST_FRAMEWORK)
require_media_root(MEDIA_ROOT)
require_billing_gateway(BILLING_GATEWAY, ASAAS_API_KEY, ASAAS_WEBHOOK_TOKEN)
require_nfse_settings(
    BILLING_NFSE_ENABLED,
    service_id=ASAAS_NFSE_SERVICE_ID,
    service_code=ASAAS_NFSE_SERVICE_CODE,
    service_name=ASAAS_NFSE_SERVICE_NAME,
    service_description=ASAAS_NFSE_SERVICE_DESCRIPTION,
    taxes=ASAAS_NFSE_TAXES,
)
init_sentry(os.environ)
