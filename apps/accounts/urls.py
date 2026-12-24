from django.conf import settings
from django.urls import include, path
from rest_framework import routers

from apps.accounts.views import auth
from apps.accounts.views.files import StoredFileViewSet
from apps.accounts.views.invitations import InvitationViewSet
from apps.accounts.views.members import MemberViewSet
from apps.accounts.views.organization_images import OrganizationImageViewSet
from apps.accounts.views.organization_profiles import OrganizationProfileViewSet
from apps.accounts.views.organizations import OrganizationViewSet
from apps.accounts.views.session import SessionView
from apps.accounts.views.session_config import session_config
from apps.accounts.views.signup import SignupViewSet
from apps.accounts.views.user_profile import UserProfileViewSet

app_name = 'accounts'


router = routers.DefaultRouter()
router.register(r'signup', SignupViewSet, basename='signup')
router.register(r'organizations', OrganizationViewSet, basename='organizations')
router.register(r'members', MemberViewSet, basename='members')
router.register(r'invitations', InvitationViewSet, basename='invitations')
router.register(r'stored-files', StoredFileViewSet, basename='stored_files')
router.register(
    r'organization-images', OrganizationImageViewSet, basename='organization_images'
)
router.register(
    r'organization-profiles',
    OrganizationProfileViewSet,
    basename='organization_profiles',
)


authentication_urlpatterns = [
    # Authentication (JWT)
    path(
        'api/auth/token/', auth.TokenObtainPairView.as_view(), name='token_obtain_pair'
    ),
    path(
        'api/auth/token/refresh/', auth.TokenRefreshView.as_view(), name='token_refresh'
    ),
    path('api/auth/token/verify/', auth.TokenVerifyView.as_view(), name='token_verify'),
    # Logout
    path('api/auth/logout/', auth.LogoutView.as_view(), name='logout'),
    # Password reset
    path(
        'api/auth/password/reset/',
        auth.PasswordResetRequestView.as_view(),
        name='password_reset',
    ),
    path(
        'api/auth/password/reset/confirm/',
        auth.PasswordResetConfirmView.as_view(),
        name='password_reset_confirm',
    ),
    path(
        'api/auth/email/verify/',
        auth.EmailVerificationConfirmView.as_view(),
        name='email_verify',
    ),
    path(
        'api/auth/email/verify/resend/',
        auth.EmailVerificationResendView.as_view(),
        name='email_verify_resend',
    ),
]

user_profile = UserProfileViewSet.as_view(
    {
        'get': 'retrieve',
        'patch': 'partial_update',
    }
)

accounts_urlpatterns = [
    path('api/accounts/', include(router.urls)),
    path('api/accounts/session/', SessionView.as_view(), name='session'),
    path(
        'api/accounts/session/config/',
        session_config,
        name='session-config',
    ),
    path('api/accounts/users/me/', user_profile, name='users-me'),
    path(
        'api/accounts/users/me/activity/',
        UserProfileViewSet.as_view({'get': 'activity'}),
        name='users-me-activity',
    ),
    path(
        'api/accounts/users/me/change-password/',
        UserProfileViewSet.as_view({'post': 'change_password'}),
        name='users-me-change-password',
    ),
]

urlpatterns = authentication_urlpatterns + accounts_urlpatterns

if settings.ENVIRONMENT in ['local_development', 'test']:
    from apps.accounts.emails import (
        EmailVerificationEmail,
        InvitationAnsweredEmail,
        InvitationEmail,
        MemberRemovedEmail,
        OrganizationReactivatedEmail,
        OrganizationSuspendedEmail,
        OwnershipTransferredByOwnerNewOwnerEmail,
        OwnershipTransferredByOwnerPreviousOwnerEmail,
        OwnershipTransferredNewOwnerEmail,
        OwnershipTransferredPreviousOwnerEmail,
        PasswordResetRequestEmail,
        RoleChangedEmail,
    )

    urlpatterns += [
        path(
            route='email-preview/auth/password/reset/',
            view=PasswordResetRequestEmail.as_view(),
            name='password_reset_email_preview',
        ),
        path(
            route='email-preview/accounts/invitation/',
            view=InvitationEmail.as_view(),
            name='invitation_email_preview',
        ),
        path(
            route='email-preview/auth/email/verify/',
            view=EmailVerificationEmail.as_view(),
            name='email_verification_email_preview',
        ),
        path(
            route='email-preview/accounts/organization/suspended/',
            view=OrganizationSuspendedEmail.as_view(),
            name='organization_suspended_email_preview',
        ),
        path(
            route='email-preview/accounts/organization/reactivated/',
            view=OrganizationReactivatedEmail.as_view(),
            name='organization_reactivated_email_preview',
        ),
        path(
            route='email-preview/accounts/organization/ownership/new-owner/',
            view=OwnershipTransferredNewOwnerEmail.as_view(),
            name='ownership_new_owner_email_preview',
        ),
        path(
            route='email-preview/accounts/organization/ownership/previous-owner/',
            view=OwnershipTransferredPreviousOwnerEmail.as_view(),
            name='ownership_previous_owner_email_preview',
        ),
        path(
            route='email-preview/accounts/organization/ownership/by-owner/new-owner/',
            view=OwnershipTransferredByOwnerNewOwnerEmail.as_view(),
            name='ownership_by_owner_new_owner_email_preview',
        ),
        path(
            route=(
                'email-preview/accounts/organization/ownership/by-owner/previous-owner/'
            ),
            view=OwnershipTransferredByOwnerPreviousOwnerEmail.as_view(),
            name='ownership_by_owner_previous_owner_email_preview',
        ),
        path(
            route='email-preview/accounts/invitation/answered/',
            view=InvitationAnsweredEmail.as_view(),
            name='invitation_answered_email_preview',
        ),
        path(
            route='email-preview/accounts/member/role-changed/',
            view=RoleChangedEmail.as_view(),
            name='role_changed_email_preview',
        ),
        path(
            route='email-preview/accounts/member/removed/',
            view=MemberRemovedEmail.as_view(),
            name='member_removed_email_preview',
        ),
    ]
