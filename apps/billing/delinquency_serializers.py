from rest_framework import serializers

from apps.billing.choices import DelinquencyReasonChoices, DelinquencyStepChoices


class DelinquencySerializer(serializers.Serializer):
    reason = serializers.ChoiceField(
        choices=DelinquencyReasonChoices.choices, read_only=True
    )
    overdue_amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, read_only=True
    )
    overdue_invoices = serializers.IntegerField(read_only=True)
    days_overdue = serializers.IntegerField(read_only=True)
    next_status = serializers.ChoiceField(
        choices=DelinquencyStepChoices.choices, read_only=True
    )
    next_status_on = serializers.DateField(read_only=True)
    pay_by = serializers.DateField(read_only=True)
    payment_url = serializers.URLField(allow_null=True, read_only=True)
