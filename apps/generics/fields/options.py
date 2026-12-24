"""
Fields used by form-options serializers.

Two shapes are produced:

- ``ChoicesOptionsSerializer``: fields with fixed ``choices`` render as a plain
  ``[{value, label}]`` array.
- ``PaginatedOptionsSerializer``: relation fields render as a paginated envelope
  ``{count, num_pages, page_number, results: [{value, label}]}`` built from the
  field queryset.

Both act as *fields* inside an options serializer: they ignore the instance being
serialized and render the available options instead.
"""

import logging
import unicodedata
from types import SimpleNamespace
from typing import Any

import regex
from django.core.paginator import EmptyPage, InvalidPage
from django.db import models
from django.db.models import enums, query
from django.db.models.expressions import Combinable, F
from django.utils.translation import gettext_lazy as _
from django_filters.conf import settings as filters_settings
from drf_spectacular.utils import extend_schema_field, extend_schema_serializer
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.settings import api_settings

from apps.generics.fields.fields import get_python_type
from apps.generics.types import OptionType, PageDataType
from apps.generics.utils.people import person_label

log = logging.getLogger(__name__)

# Time (seconds) the regex engine may spend on one label/value of a choice field.
# User-supplied expressions can backtrack exponentially; the first search that
# exceeds it stops the field, which then returns no options. Legitimate patterns
# run in microseconds, and only the engine call is timed (not the Python loop).
CHOICES_SEARCH_TIMEOUT = 0.02


def strip_accents(value: str) -> str:
    """Remove diacritics (``Gestão`` -> ``Gestao``)."""
    normalized = unicodedata.normalize('NFKD', value)
    return ''.join(char for char in normalized if not unicodedata.combining(char))


def cast_option_value(value, output_type):
    """
    Cast an option value to ``output_type``. Union types such as ``dict | list``
    (JSONField) are not callable, so the value is kept as is.
    """
    if not isinstance(output_type, type) or type(value) is output_type:
        return value
    return output_type(value)


class OptionBaseSerializer[T](serializers.Serializer):
    """
    Serialize a single ``{value, label}`` option.

    Accepts dicts (e.g. rows from ``QuerySet.values()``) or model instances. The
    keys/attributes read are ``DEFAULT_OPTION_VALUE_FIELD`` and
    ``DEFAULT_OPTION_LABEL_FIELD``; for model instances without those annotations,
    ``pk`` and ``str(obj)`` are used. ``output_type`` casts the value so the OpenAPI
    schema and the JSON type match (e.g. ``int`` for PKs).
    """

    DEFAULT_OPTION_VALUE_FIELD = '_option_value'
    DEFAULT_OPTION_LABEL_FIELD = '_option_label'
    output_type: type = None

    value = serializers.SerializerMethodField(method_name='get_value_option')
    label = serializers.SerializerMethodField(method_name='get_label_option')

    def __init__(
        self,
        *args,
        option_value_field: str | None = None,
        option_label_field: str | None = None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self._option_value_field = option_value_field or self.DEFAULT_OPTION_VALUE_FIELD
        self._option_label_field = option_label_field or self.DEFAULT_OPTION_LABEL_FIELD

    def get_value_option(self, obj) -> T:
        if isinstance(obj, dict):
            value = obj.get(self._option_value_field)
        else:
            value = getattr(obj, self._option_value_field, None)
            if value is None and isinstance(obj, models.Model):
                value = obj.pk
        if value is None:
            return None

        if self.output_type is None:
            log.warning('Output type is None for %s', self.__class__.__name__)
            return value

        return cast_option_value(value, self.output_type)

    def get_label_option(self, obj) -> str:
        if isinstance(obj, dict):
            label = obj.get(self._option_label_field)
        else:
            label = getattr(obj, self._option_label_field, None)
            if label is None and isinstance(obj, models.Model):
                label = str(obj)
        return str(person_label(label)) if label is not None else ''


# Dynamic classes are cached so each (type, base) pair yields a single class.
# Without it, every field instance creates a new class with the same name and
# drf-spectacular reports duplicated components.
_option_serializer_classes: dict[tuple, type[OptionBaseSerializer]] = {}
_paginated_options_serializer_classes: dict[
    tuple, type[PaginatedOptionsBaseSerializer]
] = {}


def _get_type_name(output_type: type) -> str:
    return getattr(output_type, '__name__', 'Any').title()


def _create_option_serializer_class(
    output_type: type,
    base_class: type[OptionBaseSerializer] | None = None,
    namespace: dict[str, Any] | None = None,
    name_prefix: str = 'Option',
) -> type[OptionBaseSerializer]:
    """Return the cached option serializer class typed with ``output_type``."""
    key = (
        output_type,
        base_class,
        name_prefix,
        tuple(sorted((namespace or {}).items())),
    )
    if key not in _option_serializer_classes:
        _option_serializer_classes[key] = _build_option_serializer_class(
            output_type=output_type,
            base_class=base_class,
            namespace=dict(namespace or {}),
            name_prefix=name_prefix,
        )
    return _option_serializer_classes[key]


def _build_option_serializer_class(
    output_type: type,
    base_class: type[OptionBaseSerializer] | None,
    namespace: dict[str, Any],
    name_prefix: str,
) -> type[OptionBaseSerializer]:
    if base_class is None:
        base_class = OptionBaseSerializer[output_type]

    # Re-declared only to attach the concrete value type to the OpenAPI schema.
    @extend_schema_field(output_type)
    def get_value_option(self, obj):
        return base_class.get_value_option(self, obj=obj)

    namespace.setdefault('output_type', output_type)
    namespace.setdefault('get_value_option', get_value_option)
    option_class = type(
        f'{name_prefix}{_get_type_name(output_type)}Serializer',
        (base_class,),
        namespace,
    )
    return extend_schema_serializer(description=_('Value/label option.'))(option_class)


class PaginatedOptionsBaseSerializer[T](serializers.Serializer):
    """
    Paginated list of options for a relation field.

    Built by ``ModelSerializer.build_relational_field`` (it receives the related
    ``queryset``), so it must accept the same kwargs as a ``RelatedField``.
    Pagination follows ``DEFAULT_PAGINATION_CLASS`` and reads ``page``/``page_size``
    from the request, which means every relation field in the response shares
    the same page parameters.

    Opt-in kwargs (set per field in the source serializer
    ``Meta.options_extra_kwargs``):

    - ``label_field_name``: field name or expression annotated as the label;
      defaults to ``str(obj)``.
    - ``value_field_name``: field name or expression for the value; defaults to
      ``pk``.
    - ``filter_field_name`` / ``filter_lookup_expr``: enables text search with
      ``?<field>=<text>``.
    - ``queryset_filter``: callable ``(queryset, context) -> queryset`` that
      narrows the options per request (after scoping, before search), e.g. to
      exclude members already in a team.

    ``option_serializer_class`` and ``filter_lookup_expr`` are also class
    attributes; the kwargs override them per field. Any lookup is accepted,
    including transforms such as ``unaccent__icontains``.
    """

    pagination_class = None
    option_serializer_class: type[OptionBaseSerializer[T]] | None = None
    filter_lookup_expr: str = filters_settings.DEFAULT_LOOKUP_EXPR
    output_type: type = None

    count = serializers.SerializerMethodField()
    num_pages = serializers.SerializerMethodField()
    page_number = serializers.SerializerMethodField()
    results = serializers.SerializerMethodField()

    def __init__(
        self,
        *args,
        queryset: query.QuerySet[models.Model] | None = None,
        value_field_name: Combinable | str | None = None,
        label_field_name: Combinable | str | None = None,
        option_serializer_class: type[OptionBaseSerializer] | None = None,
        filter_field_name: str | None = None,
        filter_lookup_expr: str | None = None,
        queryset_filter=None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.queryset = queryset
        self.queryset_filter = queryset_filter
        self.value_field_name = value_field_name
        self.label_field_name = label_field_name
        self.filter_field_name = filter_field_name
        if option_serializer_class is not None:
            self.option_serializer_class = option_serializer_class
        if filter_lookup_expr is not None:
            self.filter_lookup_expr = filter_lookup_expr
        self._paginator = None
        self._page_data: PageDataType | None = None

    def get_pagination_class(self):
        """
        ``pagination_class`` or, by default, ``DEFAULT_PAGINATION_CLASS`` read at
        call time (DRF reloads ``api_settings`` when the settings change).
        """
        return self.pagination_class or api_settings.DEFAULT_PAGINATION_CLASS

    def get_option_serializer_class(self) -> type[OptionBaseSerializer]:
        if self.option_serializer_class is not None:
            return self.option_serializer_class
        return _create_option_serializer_class(output_type=self.output_type)

    def get_queryset(self) -> query.QuerySet[models.Model]:
        """
        Base queryset of the options. Scoping mixins (organization, active)
        override this method and filter on top of it.
        """
        queryset = self.queryset.all()
        # Pagination over an unordered queryset is unstable between pages.
        if not queryset.ordered:
            queryset = queryset.order_by('pk')
        return queryset

    def filter_queryset(
        self, queryset: query.QuerySet[models.Model]
    ) -> query.QuerySet[models.Model]:
        """
        Apply ``?<field>=<text>`` as a search filter, only when the field opted in
        with ``filter_field_name`` or ``label_field_name``. Without that
        configuration the field cannot be filtered: the value is ignored (and a
        warning is logged) and the query param just selects the field (see
        ``OptionsSerializer.fields``).
        """
        if not self.source_attrs or self.context.get('options_search') is False:
            return queryset
        request = self.context.get('request')
        params = getattr(request, 'query_params', None) or {}
        if not (filter_value := params.get(self.source_attrs[0])):
            return queryset

        if not self.filter_field_name and not self.label_field_name:
            log.warning(
                'Filter field and label field are not set in %s.%s',
                self.parent.__class__.__name__ if self.parent else None,
                self.field_name,
            )
            return queryset

        # Without ``filter_field_name``, search on the annotated label.
        option_serializer_class = self.get_option_serializer_class()
        field_name = (
            self.filter_field_name or option_serializer_class.DEFAULT_OPTION_LABEL_FIELD
        )
        field_expr = f'{field_name}__{self.filter_lookup_expr}'
        return queryset.filter(**{field_expr: filter_value})

    def get_object_list(
        self,
    ) -> (
        query.QuerySet[models.Model, models.Model]
        | query.QuerySet[models.Model, dict[str, Any]]
    ):
        """
        Return the queryset to paginate. A configured value is annotated on the
        rows; with a configured label, rows are returned as ``values()`` dicts.
        Otherwise model instances are returned and rendered with ``pk``/``str(obj)``.
        """
        option_serializer_class = self.get_option_serializer_class()
        value_key = option_serializer_class.DEFAULT_OPTION_VALUE_FIELD
        label_key = option_serializer_class.DEFAULT_OPTION_LABEL_FIELD
        value_expression = self._get_expression(self.value_field_name)
        label_expression = self._get_expression(self.label_field_name)
        annotations = {}
        if value_expression is not None:
            annotations[value_key] = value_expression
        if label_expression is not None:
            annotations[label_key] = label_expression
            annotations.setdefault(value_key, F('pk'))

        queryset = self.get_queryset()
        if self.queryset_filter is not None:
            queryset = self.queryset_filter(queryset, self.context)
        if annotations:
            queryset = queryset.annotate(**annotations)

        queryset = self.filter_queryset(queryset=queryset)

        if label_expression is not None:
            return queryset.values(*annotations)
        return queryset

    @staticmethod
    def _get_expression(field_name: Combinable | str | None) -> Combinable | None:
        if not field_name:
            return None
        return F(field_name) if isinstance(field_name, str) else field_name

    def _get_page_data(self) -> PageDataType | None:
        request = self.context.get('request')
        paginator = self.get_pagination_class()()

        if not (page_size := paginator.get_page_size(request)):
            return None

        django_paginator = paginator.django_paginator_class(
            self.get_object_list(),
            page_size,
        )
        page_number = paginator.get_page_number(request, django_paginator)

        try:
            page = django_paginator.page(page_number)
        except EmptyPage as exc:
            # The pagination is shared by every paginated field: a page past the
            # end of this field is an empty page, not an error for the response.
            if (number := int(page_number)) > django_paginator.num_pages:
                self._page_data = PageDataType(
                    count=django_paginator.count,
                    num_pages=django_paginator.num_pages,
                    page_number=number,
                    data=[],
                )
                return self._page_data
            raise self._get_invalid_page_error(paginator, page_number, exc) from exc
        except InvalidPage as exc:
            raise self._get_invalid_page_error(paginator, page_number, exc) from exc

        self._page_data = PageDataType(
            count=page.paginator.count,
            num_pages=django_paginator.num_pages,
            page_number=int(page_number or 0),
            data=page.object_list,
        )
        return self._page_data

    @staticmethod
    def _get_invalid_page_error(paginator, page_number, exc) -> NotFound:
        return NotFound(
            paginator.invalid_page_message.format(
                page_number=page_number, message=str(exc)
            )
        )

    def get_page_data(self, cache: bool = True) -> PageDataType | None:
        """Page data computed once and shared by the four envelope fields."""
        if self._page_data is None or not cache:
            self._page_data = self._get_page_data()
        return self._page_data

    def get_count(self, instance) -> int:
        if (page_data := self.get_page_data()) is None:
            return 0
        return page_data.get('count')

    def get_num_pages(self, instance) -> int:
        if (page_data := self.get_page_data()) is None:
            return 0
        return page_data.get('num_pages')

    def get_page_number(self, instance) -> int:
        if (page_data := self.get_page_data()) is None:
            return 0
        return page_data.get('page_number')

    def get_results(self, instance) -> list[dict[str, Any]]:
        if (page_data := self.get_page_data()) is None:
            return []
        serializer_class = self.get_option_serializer_class()
        return serializer_class(  # type: ignore
            page_data.get('data'),
            many=True,
            context=self.context,
        ).data

    def get_attribute(self, instance):
        # The options do not depend on the instance being serialized; return a
        # non-None placeholder so DRF still calls ``to_representation``.
        return SimpleNamespace(pk=None)


def _create_paginated_options_serializer_class(
    output_type: type,
    bases: tuple[type] | None = None,
) -> type[PaginatedOptionsBaseSerializer]:
    """Return the cached paginated serializer class typed with ``output_type``."""
    key = (output_type, bases or ())
    if key not in _paginated_options_serializer_classes:
        serializer_class = _build_paginated_options_serializer_class(
            output_type=output_type,
            bases=bases,
        )
        canonical_bases = (PaginatedOptionsSerializer,)
        if bases and bases != canonical_bases:
            # Scoped variants (e.g. Organization-scoped querysets) share the
            # canonical component: same shape, one schema name.
            canonical = _create_paginated_options_serializer_class(
                output_type=output_type, bases=canonical_bases
            )
            extend_schema_field(canonical)(serializer_class)
        _paginated_options_serializer_classes[key] = serializer_class
    return _paginated_options_serializer_classes[key]


def _build_paginated_options_serializer_class(
    output_type: type,
    bases: tuple[type] | None = None,
    namespace: dict[str, Any] | None = None,
) -> type[PaginatedOptionsBaseSerializer]:
    bases = bases or ()
    namespace = namespace or {}
    has_base_paginated = bool(
        [x for x in bases if issubclass(x, PaginatedOptionsBaseSerializer)]
    )
    if not has_base_paginated:
        bases += (PaginatedOptionsBaseSerializer[output_type],)

    base_class = type(
        f'Paginated{_get_type_name(output_type)}BaseOptionsSerializer',
        bases,
        namespace,
    )

    option_serializer_class = _create_option_serializer_class(output_type=output_type)

    # Re-declared only to type ``results`` items in the OpenAPI schema.
    @extend_schema_field(option_serializer_class(many=True))
    def get_results(self, instance):
        return base_class.get_results(self=self, instance=instance)

    namespace = namespace or {}
    namespace.setdefault('output_type', output_type)
    namespace.setdefault('get_results', get_results)
    paginated_class = type(
        f'Paginated{_get_type_name(output_type)}OptionsSerializer',
        (base_class,),
        namespace,
    )
    return extend_schema_serializer(description=_('Paginated value/label options.'))(
        paginated_class
    )


class PaginatedOptionsSerializer(PaginatedOptionsBaseSerializer):
    """
    Entry point used as ``serializer_related_field``.

    On instantiation it infers the value type (from ``option_serializer_class``
    or from the queryset ``value_field_name``/``pk`` output field) and returns an
    instance of a typed subclass, e.g. ``PaginatedIntOptionsSerializer``. Scoping
    mixins placed before this class in the MRO are kept in the typed subclass.
    """

    @classmethod
    def output_init(
        cls,
        output_type: type,
        *args,
        **kwargs,
    ) -> PaginatedOptionsBaseSerializer:
        serializer_class = _create_paginated_options_serializer_class(
            output_type,
            bases=(cls,),
        )
        return serializer_class(*args, **kwargs)

    def __new__(cls, *args, **kwargs):
        # Already a typed subclass: regular instantiation.
        if cls.output_type:
            return super().__new__(cls, *args, **kwargs)

        output_type: type | None = kwargs.pop('output_type', None)
        if output_type is None:
            option_serializer_class = kwargs.get(
                'option_serializer_class',
                getattr(cls, 'option_serializer_class', None),
            )
            output_type = getattr(option_serializer_class, 'output_type', None)
            if not output_type and (queryset := kwargs.get('queryset')) is not None:
                # Resolve the value expression to read its Django output field.
                value_field_name = kwargs.get('value_field_name') or 'pk'
                if isinstance(value_field_name, str):
                    value_expression = F(value_field_name)
                else:
                    value_expression = value_field_name
                expression = value_expression.resolve_expression(
                    query=queryset.all().query,
                )
                output_field = expression.output_field
                output_type = get_python_type(output_field)
        if output_type is None:
            raise TypeError('output_type must be provided')
        return cls.output_init(*args, output_type=output_type, **kwargs)


class ListChoicesOptionsSerializer(serializers.ListSerializer):
    """
    List of choice options.

    Renders its own ``initial_data`` (the choices) instead of reading an attribute
    from the serialized instance. A non-empty ``?<field>=<regex>`` keeps only the
    options whose label or value matches the regular expression, ignoring case and
    accents; an invalid expression is matched as plain text. Matching runs with the
    ``regex`` package under ``CHOICES_SEARCH_TIMEOUT``, so a catastrophic expression
    cannot hold the worker.

    ``choices_filter`` (a callable ``(choices, context) -> choices``) narrows the
    options per request before the search, e.g. to the roles the requester may
    assign.
    """

    def __init__(self, *args, choices_filter=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.choices_filter = choices_filter

    def get_attribute(self, instance):
        choices = self.initial_data
        if self.choices_filter is not None:
            choices = self.choices_filter(choices, self.context)
        return self.filter_choices(choices)

    def get_search_pattern(self) -> regex.Pattern | None:
        if self.context.get('options_search') is False:
            return None
        request = self.context.get('request')
        params = getattr(request, 'query_params', None) or {}
        if not (value := params.get(self.field_name)):
            return None
        # Combining marks are never regex metacharacters, so the pattern can be
        # normalized the same way as the searched text.
        value = strip_accents(value)
        try:
            return regex.compile(value, regex.IGNORECASE)
        except regex.error:
            return regex.compile(regex.escape(value), regex.IGNORECASE)

    def filter_choices(self, choices: list[OptionType]) -> list[OptionType]:
        if (pattern := self.get_search_pattern()) is None:
            return choices
        matches = []
        try:
            for choice in choices:
                for text in (choice['label'], choice['value']):
                    searched = strip_accents(str(text))
                    if pattern.search(searched, timeout=CHOICES_SEARCH_TIMEOUT):
                        matches.append(choice)
                        break
        except TimeoutError:
            log.warning(
                'Choices search timed out in %s.%s',
                self.parent.__class__.__name__ if self.parent else None,
                self.field_name,
            )
            return []
        return matches


class ChoicesOptionsSerializer(OptionBaseSerializer):
    """
    Entry point used as ``serializer_choice_field``.

    Called with ``choices=...`` (as ``ModelSerializer.build_standard_field`` does),
    it returns a list serializer over the ``{value, label}`` pairs, typed after the
    first choice value. The child is instantiated again with ``output_type`` only,
    which returns the typed option class.
    """

    DEFAULT_OPTION_VALUE_FIELD = 'value'
    DEFAULT_OPTION_LABEL_FIELD = 'label'

    class Meta:
        list_serializer_class = ListChoicesOptionsSerializer

    def __new__(cls, *args, **kwargs):
        choices_filter = kwargs.pop('choices_filter', None)
        if choices := kwargs.pop('choices', None):
            list_kwargs = kwargs.copy()
            if isinstance(choices, enums.ChoicesType):
                choices = choices.choices
            data = [OptionType(value=value, label=label) for value, label in choices]
            output_type = type(data[0].get('value')) if data else None
            list_kwargs.update(
                {
                    'data': data,
                    'output_type': output_type,
                }
            )
            list_serializer = cls.many_init(*args, **list_kwargs)
            if choices_filter is not None:
                list_serializer.choices_filter = choices_filter
                list_serializer._kwargs['choices_filter'] = choices_filter
            return list_serializer
        if output_type := kwargs.pop('output_type', None):
            klass = _create_option_serializer_class(
                output_type=output_type,
                namespace={
                    'DEFAULT_OPTION_VALUE_FIELD': cls.DEFAULT_OPTION_VALUE_FIELD,
                    'DEFAULT_OPTION_LABEL_FIELD': cls.DEFAULT_OPTION_LABEL_FIELD,
                },
                name_prefix='ChoiceOption',
            )
            return klass(*args, **kwargs)
        return super().__new__(cls, *args, **kwargs)
