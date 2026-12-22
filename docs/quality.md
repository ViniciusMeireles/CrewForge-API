# Quality Score

This document defines CrewForge's quality targets, coverage requirements,
and quality gates. Agents must meet these standards before considering work
complete.

---

## Table of Contents

- [Coverage Targets](#coverage-targets)
- [Quality Gates](#quality-gates)
- [Test Coverage Requirements](#test-coverage-requirements)
- [Quality Grading](#quality-grading)

---

## Coverage Targets

### Minimum Coverage by Module

Ranked by risk: a missed branch in a permission is a data leak, one in a helper is
usually a crash a view test already catches.

| Module | Minimum Target |
|--------|----------------|
| Permissions | 100% |
| Views/ViewSets | 90% |
| Serializers | 85% |
| Models and managers | 85% |
| Management commands | 85% |
| Utils/Helpers | 80% |
| Overall (CI gate) | 88% |

### How to Measure

```bash
# Local with coverage
make l_test

# Parallel without coverage (faster iteration)
make l_test_parallel_nocov
```

Coverage configuration is in `pyproject.toml`:

```toml
[tool.coverage.run]
branch = true
omit = [
    "*/migrations/*",
    "*/tests/*",
    "*/__init__.py",
    "*/.agents/skills/*",
    "config/settings/local.py",
    "config/settings/production.py",
    "manage.py",
    "wsgi.py",
    "asgi.py"
]
```

Management commands are measured; migrations are not (they run once per database
and would only inflate the total).

---

## Quality Gates

**Lint.** Ruff selects `E, F, I, B, W, S, DJ, UP, SIM, RUF, PL`. `pyproject.toml` ignores `RUF012` (declarative Django
and DRF attributes), `DJ001` (changing a nullable text field needs a migration), `PLC0415`, `PLR0911` and `PLR0913`.
Tests also ignore `S`, `PLR0402`, `PLR2004` and `SIM117`.

**Types.** `make l_typecheck` runs mypy with `django-stubs` and `djangorestframework-stubs` in CI. New modules are
checked by default, and `apps.accounts` and `apps.teams` services, selectors and `access` need complete annotations.
Modules that predate the gate are listed under `ignore_errors` in `pyproject.toml`. Remove a module from that list when
you refactor it, and never add one.

**Architecture.** `apps/generics/tests/test_architecture.py` fails on a module-level import cycle or a `models/__init__.py`
that discovers files.

**Dependency audit.** `make check` and CI export the locked requirements and run `pip-audit`; any known advisory fails
the build. An advisory is fixed in the same pull request by raising the package in `uv.lock` and its floor in
`pyproject.toml`. When no fixed release exists yet, the advisory goes into `--ignore-vuln` in both the `Makefile` and
`.github/workflows/django.yml`, with an entry in the [tech debt tracker](./exec-plans/tech-debt-tracker.md) that says
when to drop it. Today: GHSA-rr9w-vmjp-9cg9 (Pillow `ImageMath`, TD-005).

**Upgrades.** `make l_uv_upgrade` (or `make uv_upgrade` in Docker) upgrades `uv.lock`, then
`scripts/pin_dependency_floors.py` writes each locked version as the `>=` floor in `pyproject.toml`, keeping upper
bounds such as Django's `<5.3`. Python is pinned in `.python-version` and in the `Dockerfile` image, and the uv version
in the `Dockerfile`; change them together.

### Pre-Merge Requirements

Every change must pass these checks before merge:

| Gate | Command | Blocking |
|------|---------|----------|
| Lint + format | `make l_format_code` | Yes |
| Tests | `make l_test` | Yes |
| Schema | `make l_spectacular` | Yes (if API changed) |
| Migrations | Review migration files | Yes (if models changed) |

### Non-Blocking Checks

| Check | Purpose |
|-------|---------|
| Coverage trend | Coverage should not decrease |
| Test count trend | New features should add tests |
| Doc freshness | Docs should reflect current code |

---

## Test Coverage Requirements

Every new endpoint or modified behavior should have tests covering:

| # | Scenario | Expected | File |
|---|----------|----------|------|
| 1 | Happy path CRUD | 200/201/204 | `test_crud.py` |
| 2 | Unauthenticated | 401 | `test_permission.py` |
| 3 | Authorization (wrong role) | 403 | `test_permission.py` |
| 4 | Inactive member | 403 | `test_permission.py` |
| 5 | Cross-org isolation | 404 | `test_permission.py` |
| 6 | Edge cases | 400/404 | `test_crud.py`, `test_serializer.py` |

### Reference Implementations

- `apps/accounts/tests/test_organization_images/` — 92 tests, clean example
- `apps/accounts/tests/test_stored_files/` — 9 files, extended example
- `apps/accounts/tests/test_organization_profiles/` — 68 tests

---

## Quality Grading

### Per-Domain Quality Score

Each domain (accounts, teams, generics) is graded on:

| Dimension | Weight | Measurement |
|-----------|--------|-------------|
| Test coverage | 40% | `pytest-cov` percentage |
| Test structure | 20% | Follows modular pattern |
| Documentation | 20% | Docs exist and are current |
| Lint compliance | 10% | `ruff check` passes |
| Schema compliance | 10% | `spectacular` passes |

### Grade Scale

| Grade | Coverage | Description |
|-------|----------|-------------|
| A | ≥ 90% | Excellent — production ready |
| B | 80-89% | Good — minor gaps |
| C | 70-79% | Acceptable — needs improvement |
| D | 60-69% | Poor — significant gaps |
| F | < 60% | Failing — must improve before merge |

### Tracking

Quality scores are tracked in `docs/exec-plans/tech-debt-tracker.md` for
domains that fall below target.
