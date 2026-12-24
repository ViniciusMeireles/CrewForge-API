from datetime import date
from decimal import Decimal, InvalidOperation

from django.utils import formats
from django.utils.translation import get_language


def format_amount(value: Decimal | str) -> str:
    """Return a BRL amount with the separators of the active language."""
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return f'R$ {value}'
    if not amount.is_finite():
        return f'R$ {value}'
    return f'R$ {formats.number_format(amount, 2, force_grouping=True)}'


def format_date(value: str) -> str:
    """Return an ISO date in the active language, or the value when invalid."""
    try:
        label = formats.date_format(date.fromisoformat(value), 'DATE_FORMAT')
    except ValueError:
        return value
    return label.lower() if (get_language() or '').startswith('pt') else label
