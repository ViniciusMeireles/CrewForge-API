# Execution Plan: Notifications

## Table of Contents

- [Status](#status)
- [Context](#context)
- [Goal](#goal)
- [Approach](#approach)
- [Progress Log](#progress-log)
- [Decisions](#decisions)
- [Done Criteria](#done-criteria)

---

## Status

- [ ] Active
- [x] Completed
- [ ] Cancelled

---

## Context

In-app notifications for billing, invitations, membership and platform events, plus per-type email preferences
(`specs/notifications/` — product, UX, UI, tech; ADR-016). Implementation spec: [`specs/notifications.md`](../../../specs/notifications.md);
test plan: `specs/notifications/test-plan.md` (root).

---

## Goal

`apps/notifications/` live, with:

- the 18 catalog keys created at their triggers;
- the notification and preference endpoints of `tech.md`;
- the three new emails, with the footer on optional emails;
- the preference audit event;
- the 90-day purge.

The Frontend consumes the synced `schema.yml`.

---

## Approach

### Phase 1: App and catalog

- [ ] App, models, queryset, migration, catalog, rendering
- [ ] `notify()` with savepoint, `wants_email`, recipients helpers (tests first: `tdd`)

### Phase 2: Triggers

- [ ] Billing (`queue_billing_email`) + Owner preference filter
- [ ] Platform notices
- [ ] Invitations (`created_by`, received, answered)
- [ ] Members (role changed, removed)
- [ ] New emails, previews, footer

### Phase 3: Endpoints and operations

- [ ] Notification viewset + preferences actions, endpoint test matrix
- [ ] Audit action + migration; purge task + beat entry
- [ ] pt-BR translations; `make l_spectacular`; integration guide; root `make sync-docs`

---

## Progress Log

| Date | Update |
|------|--------|
| 2026-12-23 | Plan created |
| 2026-12-23 | Phases 1–3 implemented on `feat/notifications`; preference rows are 15 (spec said 14) |
| 2026-12-24 | Merged in #118 after a clean code review and CI; design QA closed with every API row of the test plan passing |

---

## Decisions

| Decision | Rationale | Alternatives considered |
|----------|-----------|------------------------|
| Notifications created where the email is queued | One trigger per event, consistent with the email | Django signals (implicit, harder to test) |
| Models outside `BaseModel` | Purged system records (ADR-016) | Soft-delete (rows never leave) |

---

## Done Criteria

- [x] Every API row of the test plan passing
- [x] Code review clean (`code-review`)
- [x] Tests pass (`make l_test`)
- [x] Lint passes (`make l_format_code`)
- [x] Schema regenerated if API changed (`make l_spectacular`)
- [x] `docs/frontend-integration-guide.md` updated if request/response changed
