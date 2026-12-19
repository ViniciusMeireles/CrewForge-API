from django.db import migrations

from apps.billing.backfill import backfill_subscription_prices


def forwards(apps, schema_editor):
    backfill_subscription_prices(apps.get_model('billing', 'Subscription'))


class Migration(migrations.Migration):
    dependencies = [('billing', '0006_subscription_prices')]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
