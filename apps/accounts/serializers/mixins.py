import logging
from typing import Any, ClassVar

from django.contrib.auth import get_user_model
from django.contrib.auth.models import update_last_login
from django.utils.module_loading import import_string
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from rest_framework import serializers
from rest_framework.serializers import SerializerMetaclass

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.mixins.fields import OrganizationScopedFieldMixin
from apps.accounts.settings import jwt_settings
from apps.accounts.utils.security_log import log_security_event

User = get_user_model()


class ValidateRoleSerializerMixin(OrganizationScopedFieldMixin):
    """
    Mixin to validate the role of a user.
    """

    def validate_role(self, value):
        """Validate that the role is one of the allowed roles."""
        if self.instance == self.auth_member:
            raise serializers.ValidationError(_('Not allowed to change your own role.'))
        if value not in MemberRoleChoices.assignable_by(self.auth_member):
            raise serializers.ValidationError(
                _('Not allowed to set the %(role)s role.') % {'role': value}
            )
        return value


class CurrentPasswordMixin(metaclass=SerializerMetaclass):
    """Ask for the password of the request User again."""

    current_password = serializers.CharField(
        write_only=True,
        required=True,
        style={'input_type': 'password'},
    )

    confirmation_failure_event = 'auth.password_confirmation.failed'

    default_error_messages: ClassVar[dict[str, Any]] = {
        'incorrect_password': gettext_lazy('Current password is incorrect.'),
    }

    def validate_current_password(self, value):
        request = self.context['request']
        if not request.user.check_password(value):
            if self.confirmation_failure_event:
                log_security_event(
                    self.confirmation_failure_event, request, level=logging.WARNING
                )
            self.fail('incorrect_password')
        return value


class UserTokenSerializerMixin(metaclass=SerializerMetaclass):
    """
    Mixin to add access and refresh token fields to a serializer.
    """

    AUTO_SET_TOKEN = False
    cookie_transport_fields = ('access', 'refresh')

    refresh = serializers.SerializerMethodField()
    access = serializers.SerializerMethodField()

    class Meta:
        fields = ['refresh', 'access']

    def __init__(self, *args, auto_set_token: bool | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._refresh_token = {}
        self._access_token = {}
        self._auto_set_token = self.AUTO_SET_TOKEN
        if auto_set_token is not None:
            self._auto_set_token = auto_set_token

    def get_refresh(self, obj: User) -> str | None:
        """Return the refresh token."""
        if not obj or not obj.pk:
            return None
        if refresh := self._refresh_token.get(obj.pk):
            return refresh
        if not self._auto_set_token:
            return None
        self.set_tokens_for_user(obj)
        return self._refresh_token.get(obj.pk)

    def get_access(self, obj: User) -> str | None:
        """Return the access token."""
        if not obj or not obj.pk:
            return None
        if access := self._access_token.get(obj.pk):
            return access
        if not self._auto_set_token:
            return None
        self.set_tokens_for_user(user=obj)
        return self._access_token.get(obj.pk)

    def set_tokens_for_user(self, user: User):
        """Generate tokens directly from the user (no password required)."""
        refresh = import_string(jwt_settings.TOKEN_OBTAIN_SERIALIZER).get_token(
            user=user
        )
        self._refresh_token[user.pk] = str(refresh)
        self._access_token[user.pk] = str(refresh.access_token)
        if jwt_settings.UPDATE_LAST_LOGIN:
            update_last_login(None, user)
