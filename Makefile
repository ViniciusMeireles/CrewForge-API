# Makefile for Django/Docker operations

.PHONY: help check build up down logs uv_add uv_upgrade makemigrations migrate createsuperuser shell_plus spectacular format_code test precommit makemessages compilemessages l_makemessages l_compilemessages

DEFAULT_GOAL := help

I18N_SETTINGS = DJANGO_SETTINGS_MODULE=config.settings.local ENVIRONMENT=test
I18N_IGNORES = --ignore ".*" --ignore "htmlcov" --ignore "media" --ignore "node_modules" --ignore "staticfiles"

help:  ## Display this help message
	@awk 'BEGIN {FS = ":.*##"; printf "\nUsage:\n  make \033[36m<target>\033[0m\n"} /^[a-zA-Z_-]+:.*?##/ { printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2 } /^##@/ { printf "\n\033[1m%s\033[0m\n", substr($$0, 5) } ' $(MAKEFILE_LIST)

##@ General

build:  ## Build Docker images
	docker compose build \
      --build-arg USER_NAME=$(shell whoami) \
	  --build-arg USER_ID=$(shell id -u) \
	  --build-arg GROUP_ID=$(shell id -g) \
	  --no-cache

up:  ## Start containers in background mode
	docker compose up -d

up_db:  ## Start only the database container in background mode
	docker compose up postgres_db -d

down:  ## Stop and remove containers
	docker compose down --remove-orphans

down_api:  ## Down only django_api container
	docker compose down django_api --remove-orphans

logs:  ## Show django_api container logs
	docker compose logs -f django_api

uv_add:  ## Add a new library to the uv project
	@if [ -z "$(lib)" ]; then \
		echo "Error: lib variable is not set. Usage: make uv_add lib=<library_name>"; \
		exit 1; \
	fi
	docker compose exec django_api uv add $$lib

uv_upgrade:  ## Upgrade all libraries and write the locked versions as pyproject floors
	docker compose exec django_api sh -c 'uv lock --upgrade && uv run python scripts/pin_dependency_floors.py && uv lock && uv sync'


##@ Celery

up_celery:  ## Start celery worker in foreground (manual)
	docker compose exec celery_worker uv run celery -A config worker -l INFO

restart_celery:  ## Restart celery worker
	docker compose restart celery_worker

up_flower:  ## Start flower monitoring in foreground
	docker compose exec flower uv run celery -A config flower --port=5555

up_beat:  ## Start celery beat in foreground
	docker compose exec celery_beat uv run celery -A config beat -l INFO

##@ Services

up_partial:  ## Start all services except django_api
	docker compose up postgres_db redis mailpit celery_worker celery_beat flower -d

##@ Development

makemigrations:  ## Make migrations for the Django project
	docker compose exec django_api uv run python manage.py makemigrations

migrate:  ## Apply migrations for the Django project
	docker compose exec django_api uv run python manage.py migrate

createsuperuser:  ## Create a superuser for the Django project
	docker compose exec django_api uv run python manage.py createsuperuser

shell_plus:  ## Open Django shell with all models imported
	docker compose exec django_api uv run python manage.py shell_plus

spectacular:  ## Generate OpenAPI schema for the Django project
	docker compose exec django_api uv run python manage.py spectacular --color --file schema.yml

makemessages:  ## Extract translatable strings into locale/pt_BR
	docker compose exec django_api env $(I18N_SETTINGS) uv run python manage.py makemessages -l pt_BR $(I18N_IGNORES)

compilemessages:  ## Compile translation catalogs to .mo
	docker compose exec django_api env $(I18N_SETTINGS) uv run python manage.py compilemessages $(I18N_IGNORES)

format_code:  ## Format code with ruff
	docker compose exec django_api uv run ruff check . --fix
	docker compose exec django_api uv run ruff format .

test: compilemessages  ## Run tests for the Django project
	docker compose exec django_api env DJANGO_SETTINGS_MODULE=config.settings.testing uv run pytest --reuse-db

precommit: format_code spectacular test  ## Run code formatting and tests
	@echo "Pre-commit checks passed."


##@ Local venv development

l_uv_upgrade:  ## Upgrade all libraries and write the locked versions as pyproject floors
	uv lock --upgrade
	uv run python scripts/pin_dependency_floors.py
	uv lock
	uv sync

l_makemigrations:  ## Make migrations for the Django project
	POSTGRES_HOST=localhost uv run python manage.py makemigrations

l_migrate:  ## Apply migrations for the Django project
	POSTGRES_HOST=localhost uv run python manage.py migrate

l_createsuperuser:  ## Create a superuser for the Django project
	POSTGRES_HOST=localhost uv run python manage.py createsuperuser

l_shell_plus:  ## Open Django shell with all models imported
	POSTGRES_HOST=localhost EMAIL_HOST=localhost CELERY_BROKER_URL=redis://localhost:6379/0 CELERY_RESULT_BACKEND=redis://localhost:6379/0 uv run python manage.py shell_plus

l_spectacular:  ## Generate OpenAPI schema for the Django project
	uv run python manage.py spectacular --color --file schema.yml

l_makemessages:  ## Extract translatable strings into locale/pt_BR (local)
	$(I18N_SETTINGS) uv run python manage.py makemessages -l pt_BR $(I18N_IGNORES)

l_compilemessages:  ## Compile translation catalogs to .mo (local)
	$(I18N_SETTINGS) uv run python manage.py compilemessages $(I18N_IGNORES)

l_format_code:  ## Format code with ruff
	uv run ruff check . --fix
	uv run ruff format .

l_typecheck:  ## Check types with mypy
	uv run mypy apps config

l_test: l_compilemessages  ## Run tests with coverage (sequential, for CI)
	POSTGRES_HOST=localhost uv run --env-file test.env pytest --reuse-db

l_test_fast: l_compilemessages  ## Run tests without coverage (faster for local iteration)
	POSTGRES_HOST=localhost uv run --env-file test.env pytest --reuse-db --no-cov -x

l_test_parallel: l_compilemessages  ## Run tests in parallel (fastest)
	POSTGRES_HOST=localhost uv run --env-file test.env pytest --reuse-db -n auto

l_test_parallel_nocov: l_compilemessages  ## Run tests in parallel without coverage (fastest)
	POSTGRES_HOST=localhost uv run --env-file test.env pytest --reuse-db -n auto --no-cov -x

check: l_compilemessages  ## Run every quality check of CI
	uv export --frozen --no-emit-project --format requirements-txt -o /tmp/crewforge-requirements.txt
	uvx pip-audit@2.10.1 --disable-pip --ignore-vuln GHSA-rr9w-vmjp-9cg9 -r /tmp/crewforge-requirements.txt
	uv run ruff format --check .
	uv run ruff check .
	uv run mypy apps config
	$(MAKE) l_makemessages
	git diff --exit-code -I 'POT-Creation-Date' -I '^#: ' -- locale
	DATABASE_URL=postgres://postgres:postgres@localhost:5432/postgres \
		DJANGO_SETTINGS_MODULE=config.settings.production ENVIRONMENT=production \
		MEDIA_ROOT=/tmp/media NUM_PROXIES=1 \
		BILLING_GATEWAY=asaas ASAAS_API_KEY=ci-placeholder ASAAS_WEBHOOK_TOKEN=ci-placeholder \
		DJANGO_SECRET_KEY=$$(python3 -c "import secrets; print(secrets.token_urlsafe(64))") \
		uv run python manage.py check --deploy --fail-level WARNING
	POSTGRES_HOST=localhost uv run --env-file test.env python manage.py makemigrations --check --dry-run
	$(I18N_SETTINGS) uv run python manage.py spectacular --file /tmp/crewforge-schema.yml
	diff schema.yml /tmp/crewforge-schema.yml
	$(I18N_SETTINGS) uv run python manage.py collectstatic --noinput
	POSTGRES_HOST=localhost uv run --env-file test.env pytest --cov-report=xml --cov-report=json \
		--junitxml=pytest.xml --reuse-db -n auto
	python3 -c "import json,sys; sys.exit(0 if json.load(open('coverage.json'))['totals']['percent_covered'] >= 88 else 1)"

l_precommit: l_format_code l_typecheck l_spectacular l_test  ## Run code formatting and tests (sequential with coverage)
	@echo "Pre-commit checks passed."
