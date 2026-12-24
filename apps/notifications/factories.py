import factory

from apps.accounts.factories.users import UserFactory
from apps.notifications.models import Notification, NotificationPreference


class NotificationFactory(factory.django.DjangoModelFactory):
    user = factory.SubFactory(UserFactory)
    organization = None
    type = 'billing.payment_confirmed'
    params = factory.LazyAttribute(
        lambda o: {
            'organization': o.organization.name if o.organization else 'Acme',
            'amount': '99.00',
        }
    )

    class Meta:
        model = Notification


class NotificationPreferenceFactory(factory.django.DjangoModelFactory):
    user = factory.SubFactory(UserFactory)
    type = 'billing.payment_confirmed'
    email = False

    class Meta:
        model = NotificationPreference
