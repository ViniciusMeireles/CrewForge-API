from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView

from apps.generics.views.api_docs import ApiDocsView

django_urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path('_nested_admin/', include('nested_admin.urls')),
]

third_party_urlpatterns = [
    # Redirect root to API documentation
    path(
        '',
        RedirectView.as_view(url='/api/schema/swagger-ui/', permanent=False),
        name='home',
    ),
    # API Documentation (Spectacular)
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    # Swagger UI
    path(
        'api/schema/swagger-ui/',
        ApiDocsView.as_view(url_name='schema'),
        name='swagger-ui',
    ),
    path(
        'api/schema/redoc/',
        SpectacularRedocView.as_view(url_name='schema'),
        name='redoc',
    ),
]

local_urlpatterns = [
    path('', include('apps.accounts.urls')),
    path('', include('apps.teams.urls')),
    path('', include('apps.dashboard.urls')),
    path('', include('apps.audit.urls')),
    path('', include('apps.platform.urls')),
    path('', include('apps.billing.urls')),
    path('', include('apps.notifications.urls')),
    path('', include('apps.privacy.urls')),
]

urlpatterns = (
    django_urlpatterns
    + third_party_urlpatterns
    + local_urlpatterns
    + static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
)

if settings.ENVIRONMENT == 'local_development':
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
