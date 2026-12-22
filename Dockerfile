# syntax=docker/dockerfile:1
FROM python:3.14.11-slim-trixie
LABEL authors="Vinicius Meireles"
ARG USER_NAME=app_user
ARG USER_ID=1000
ARG GROUP_ID=1000

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_CACHE_DIR=/tmp/uv-cache \
    UV_PROJECT_ENVIRONMENT=/app/.docker_venv \
    PATH="/app/.docker_venv/bin:${PATH}" \
    STATIC_ROOT=/staticfiles

RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    rm -f /etc/apt/apt.conf.d/docker-clean \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
    postgresql-client \
    gettext

RUN groupadd -g ${GROUP_ID} ${USER_NAME} \
    && useradd -u ${USER_ID} -g ${GROUP_ID} -d /app -s /bin/sh -m ${USER_NAME} \
    && mkdir -p /media /staticfiles \
    && chown ${USER_NAME}:${USER_NAME} /media /staticfiles

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/

WORKDIR /app
USER ${USER_NAME}

RUN --mount=type=cache,target=/tmp/uv-cache,uid=${USER_ID},gid=${GROUP_ID} \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-dev --no-editable

COPY --chown=${USER_NAME}:${USER_NAME} . /app

RUN for po in locale/*/LC_MESSAGES/*.po; do \
        msgfmt -c --check-format -o "${po%.po}.mo" "$po"; \
    done \
    && DJANGO_SETTINGS_MODULE=config.settings.base DJANGO_SECRET_KEY=build-only-unused \
    python manage.py collectstatic --noinput

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)" || exit 1

ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["/app/run.sh"]
