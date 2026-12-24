from apps.accounts.choices import MemberRoleChoices
from apps.generics.utils.formats import format_amount, format_date
from apps.generics.utils.people import person_label
from apps.notifications.catalog import NotificationType


class SafeParams(dict):
    def __missing__(self, key: str) -> str:
        return ''


def _role_label(value) -> str:
    try:
        return str(MemberRoleChoices(value).label)
    except ValueError:
        return str(value or '')


def display_params(entry: NotificationType, params: dict) -> SafeParams:
    values = SafeParams(
        {k: person_label(v) for k, v in (params or {}).items() if v is not None}
    )
    for name in entry.role_params:
        if name in values:
            values[name] = _role_label(values[name])
    for name in entry.date_params:
        if values.get(name):
            values[name] = format_date(str(values[name]))
    for name in entry.amount_params:
        if values.get(name):
            values[name] = format_amount(str(values[name]))
    return values


def render_text(text, values: SafeParams) -> str:
    return str(text).format_map(values) if text else ''


def render(entry: NotificationType, params: dict) -> dict:
    values = display_params(entry, params)
    return {
        'title': render_text(entry.title, values),
        'text': render_text(entry.text, values),
        'link': entry.link,
    }
