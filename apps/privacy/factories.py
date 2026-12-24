import factory

from apps.accounts.factories.users import UserFactory
from apps.privacy.models import LegalAcceptance


class LegalAcceptanceFactory(factory.django.DjangoModelFactory):
    user = factory.SubFactory(UserFactory)
    document = 'terms'
    version = 1
    language = 'en'
    ip = '127.0.0.1'

    class Meta:
        model = LegalAcceptance
