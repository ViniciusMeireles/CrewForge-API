from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('billing', '0007_backfill_subscription_prices'),
    ]

    operations = [
        migrations.AddConstraint(
            model_name='subscription',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('cycle__isnull', True), ('period_price__isnull', True), ('price__isnull', True)), models.Q(('cycle__isnull', False), ('period_price__isnull', False), ('price__isnull', False)), _connector='OR'), name='billing_subscription_cycle_has_price'),
        ),
        migrations.AddConstraint(
            model_name='subscription',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('scheduled_plan__isnull', True), ('scheduled_price__isnull', True)), models.Q(('scheduled_plan__isnull', False), ('scheduled_price__isnull', False)), _connector='OR'), name='billing_subscription_scheduled_price'),
        ),
        migrations.AddConstraint(
            model_name='subscription',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('pending_plan__isnull', True), ('pending_price__isnull', True)), models.Q(('pending_plan__isnull', False), ('pending_price__isnull', False)), _connector='OR'), name='billing_subscription_pending_price'),
        ),
        migrations.AddConstraint(
            model_name='subscription',
            constraint=models.CheckConstraint(condition=models.Q(('negotiated_price__isnull', True), ('cycle__isnull', False), _connector='OR'), name='billing_subscription_negotiated_is_paid'),
        ),
    ]
