# BookMyLook Backend Design Specification

**Date:** 2026-12-12  
**Target Directory:** `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend`  
**Canonical Spec Status:** Self-contained design specification derived from `c:\Users\Vusal\Downloads\BACKEND_PROMPT.md` (this document is authoritative where it specifies behavior or settles defaults; `BACKEND_PROMPT.md` contains no conflicting rules).

---

## 1. Intent & Why

Build the **BookMyLook** multi-salon reservation and management backend (**Python 3.12+ / Django 5.x / DRF / PostgreSQL 15+**) for a 1-day rapid delivery while a teammate builds the **React Native (Expo, TypeScript)** mobile client in parallel.

Success looks like:
- All 20 database tables (`Meta.db_table` exact match), 4 RBAC roles (`CUSTOMER`, `STAFF`, `OWNER`, `ADMIN`), and full REST API contract implemented cleanly under `ViewSet / Serializer -> services.py -> ORM Model`.
- Real PostgreSQL 15 `SELECT ... FOR UPDATE` row-level locking verified with a multi-threaded concurrency test yielding zero double-bookings.
- Strict Red -> Green -> Refactor TDD (`>= 80%` coverage via `pytest --cov`), clean `ruff` lint, OpenAPI/Swagger UI at `/api/docs/` and `/api/schema/`, idempotent `seed_data`, and clean feature-branch git workflow with CI and deployment configs.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- Complete coverage of `FR-01`–`FR-22`, `NFR-02`, and `NFR-04` across 6 modular Django apps: `accounts`, `salons`, `bookings`, `reviews`, `notifications`, `moderation`.
- Authentic PostgreSQL 15 local dev/test execution from test #1 (no SQLite divergence for locking or `JSONB`).
- Exact SimpleJWT custom claims (`role` formatted `ROLE_CUSTOMER`/`ROLE_STAFF`/`ROLE_OWNER`/`ROLE_ADMIN`, `user_id`, `full_name`), BCrypt work factor 12 stored in `users.password_hash`, and Pay-at-Salon settlement (`CASH` | `CARD_AT_POS`).
- Ready-to-run `seed_data`, `docker-compose.yml`, `.github/workflows/ci.yml`, `render.yaml` / `Procfile`, `.env.example`, and `README.md`.

### Non-Goals
- Building the React Native (Expo) mobile frontend.
- Integrating any online payment gateway or storing card/banking data.
- Automated provisioning of external cloud accounts (GitHub remote repo, Cloudinary credentials, Render/Railway deployment) without user credentials.

### Anti-Goals
- Writing product code before failing tests exist (Red -> Green -> Refactor must hold per module).
- Placing slot math, locking, payment settlement, analytics, rating rollups, or audit logging inside DRF views/serializers.
- Pushing one giant commit directly to `main`.

---

## 3. Environment & Technical Constraints

- **Python Runtime:** Host has Python 3.14.6 and `uv`. We will install/pin **Python 3.12** via `uv` inside `.venv` (`Django>=5.2,<5.3`, `psycopg[binary]>=3.2`, `djangorestframework`, `djangorestframework-simplejwt`, `django[bcrypt]`, `django-filter`, `django-cors-headers`, `drf-spectacular`, `dj-database-url`, `python-dotenv`, `APScheduler`, `requests`, `django-storages`, `cloudinary`, `whitenoise`, `gunicorn`, `pytest`, `pytest-django`, `pytest-cov`, `factory-boy`, `ruff`).
- **PostgreSQL 15:** Neither `docker` nor `psql` is installed locally. We will install `PostgreSQL.PostgreSQL.15` (`15.20-4`) via `winget` and also include `docker-compose.yml` (Postgres 15) for portability. *(If Windows UAC/elevation blocks unattended install during setup, we will pause to ask the user to confirm elevation or supply a remote `DATABASE_URL`.)*
- **Git & GitHub:** `git` 2.56.1 is installed; `gh` CLI and global git identity are unset. We will initialize `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend`, configure repo-local git author metadata, keep `main` stable, work across focused feature branches (`chore/project-setup`, `feat/accounts-jwt-devices`, `feat/salons-catalog-discovery`, `feat/booking-engine-locking`, `feat/staff-owner-portals`, `feat/reviews-notifications-admin`, `chore/ci-deploy`), use TDD atomic commits (`test(...)` -> `feat(...)` -> `refactor(...)`), merge with `--no-ff` summary commits referencing `FR-*`, configure `.github/workflows/ci.yml`, and tag `v1.0.0`.
- **Timezone & Weekday Convention:** `USE_TZ = True`, `TIME_ZONE = "Asia/Baku"`. DB persists UTC `TIMESTAMPTZ`. `salon_operating_hours` / `staff_shifts` `TIME` values are evaluated in `Asia/Baku` (`ZoneInfo("Asia/Baku")`). **`day_of_week` uses `0 = Monday .. 6 = Sunday`** (Python `date.weekday()`, confirmed by user).

---

## 4. Approaches Considered

1. **Approach 1 — Vertical-slice TDD feature branches (Selected):**
   - Scaffold Django + Postgres 15 + CI config on `chore/project-setup`, then build one domain slice at a time on its own feature branch using strict Red -> Green -> Refactor (`accounts` -> `salons` -> `bookings` -> `staff/owner` portals -> `reviews/notifications/moderation/seed_data` -> `ci/deploy`).
   - *Trade-offs:* Cleanest git/TDD history matching the PR workflow and `>= 80%` coverage per slice; cross-app foreign-key migrations follow the natural dependency DAG (`accounts` -> `salons` -> `bookings` -> `reviews` -> `notifications`/`moderation`).

2. **Approach 2 — Schema-first foundation, then domain TDD slices (Rejected):**
   - Author all 20 models and initial migrations before writing feature tests.
   - *Why rejected:* Puts untested model code onto `main` ahead of feature tests and breaks per-module Red -> Green discipline.

3. **SQLite-first / Monolithic single app (Dropped):**
   - SQLite breaks `SELECT ... FOR UPDATE` and `JSONB` fidelity; a single app violates the 6-app modular contract.

---

## 5. Exact Database Schema (All 20 Tables)

Every model sets `Meta.db_table` explicitly and uses `models.TextChoices` for enums and `models.JSONField` for `JSONB`.

| App | Model / `db_table` | Columns, Types & Constraints |
|---|---|---|
| `accounts` | `User` / `users` | `id` BIGINT PK; `full_name` VARCHAR(100); `email` VARCHAR(255) UK; `phone` VARCHAR(20) UK; `password` (`db_column="password_hash"`, VARCHAR(255)); `role` (`CUSTOMER`, `STAFF`, `OWNER`, `ADMIN`); `is_active` BOOLEAN; `created_at` TIMESTAMP; `last_login` TIMESTAMP nullable. Subclasses `AbstractBaseUser` (`USERNAME_FIELD="email"`), exposes `is_staff`/`is_superuser`/`has_perm`/`has_module_perms` from `role == "ADMIN"`. |
| `accounts` | `DeviceToken` / `device_tokens` | `id` BIGINT PK; `user` (`user_id` FK -> `users`); `expo_push_token` VARCHAR(255) UK; `platform` (`ANDROID`, `IOS`); `created_at` TIMESTAMP. |
| `salons` | `Salon` / `salons` | `id` BIGINT PK; `owner` (`owner_id` FK -> `users`); `reviewed_by` (`reviewed_by` FK -> `users`, nullable); `name` VARCHAR(150); `description` TEXT; `gender_type` (`MEN`, `WOMEN`, `UNISEX`); `address` VARCHAR(255); `city` VARCHAR(100); `latitude` DECIMAL(9,6); `longitude` DECIMAL(9,6); `phone` VARCHAR(20); `email` VARCHAR(255); `tax_id` VARCHAR(50) UK; `registration_certificate_url` VARCHAR(500); `cover_photo_url` VARCHAR(500); `status` (`PENDING`, `APPROVED`, `REJECTED`, `CHANGES_REQUESTED`, `SUSPENDED`); `admin_note` TEXT nullable; `reviewed_at` TIMESTAMP nullable; `avg_rating` DECIMAL(3,2) default `0.00`; `created_at` TIMESTAMP. |
| `salons` | `SalonOperatingHour` / `salon_operating_hours` | `id` BIGINT PK; `salon` (`salon_id` FK); `day_of_week` SMALLINT (`0..6`); `open_time` TIME; `close_time` TIME; `is_closed` BOOLEAN. `UniqueConstraint(salon, day_of_week)`. |
| `salons` | `SalonPhoto` / `salon_photos` | `id` BIGINT PK; `salon` (`salon_id` FK); `image_url` VARCHAR(500); `uploaded_at` TIMESTAMP. |
| `salons` | `ServiceCategory` / `service_categories` | `id` BIGINT PK; `name` VARCHAR(100) UK; `description` TEXT; `is_active` BOOLEAN. |
| `salons` | `Service` / `services` | `id` BIGINT PK; `salon` (`salon_id` FK); `category` (`category_id` FK); `name` VARCHAR(150); `description` TEXT; `gender_applicability` (`MEN`, `WOMEN`, `ALL`); `price` DECIMAL(10,2); `duration_minutes` INT; `is_active` BOOLEAN. |
| `salons` | `StaffProfile` / `staff_profiles` | `id` BIGINT PK; `user` (`user_id` OneToOneField UK -> `users`); `salon` (`salon_id` FK -> `salons`); `specialization` VARCHAR(100); `bio` TEXT; `avg_rating` DECIMAL(3,2) default `0.00`; `is_active` BOOLEAN; `joined_at` DATE. |
| `salons` | `StaffService` / `staff_services` | `id` BIGINT PK; `staff` (`staff_id` FK); `service` (`service_id` FK). `UniqueConstraint(staff, service)`. *(Our call: explicit join model rather than `CompositePrimaryKey` for clean Django Admin & DRF compatibility.)* |
| `salons` | `StaffPortfolioPhoto` / `staff_portfolio_photos` | `id` BIGINT PK; `staff` (`staff_id` FK); `image_url` VARCHAR(500); `caption` VARCHAR(255). |
| `salons` | `StaffShift` / `staff_shifts` | `id` BIGINT PK; `staff` (`staff_id` FK); `day_of_week` SMALLINT (`0..6`); `start_time` TIME; `end_time` TIME. |
| `salons` | `StaffTimeOff` / `staff_time_off` | `id` BIGINT PK; `staff` (`staff_id` FK); `start_datetime` TIMESTAMP; `end_datetime` TIMESTAMP; `type` (`BREAK`, `LUNCH`, `VACATION`, `DAY_OFF`); `reason` VARCHAR(255). |
| `salons` | `Favorite` / `favorites` | `id` BIGINT PK; `customer` (`customer_id` FK -> `users`); `salon` (`salon_id` FK -> `salons`); `created_at` TIMESTAMP. `UniqueConstraint(customer, salon)`. *(Our call: explicit join model with `UniqueConstraint` for Admin/DRF compatibility.)* |
| `bookings` | `Appointment` / `appointments` | `id` BIGINT PK; `customer` (`customer_id` FK); `salon` (`salon_id` FK); `staff` (`staff_id` FK nullable); `confirmation_code` VARCHAR(20) UK; `start_datetime` TIMESTAMP; `end_datetime` TIMESTAMP; `status` (`PENDING`, `CONFIRMED`, `IN_PROGRESS`, `COMPLETED`, `CANCELLED`, `NO_SHOW`); `any_staff_requested` BOOLEAN; `total_duration_minutes` INT; `estimated_total_price` DECIMAL(10,2); `customer_note` TEXT; `cancellation_reason` VARCHAR(255) nullable; `cancelled_at` TIMESTAMP nullable; `created_at` TIMESTAMP; `updated_at` TIMESTAMP. |
| `bookings` | `AppointmentService` / `appointment_services` | `id` BIGINT PK; `appointment` (`appointment_id` FK); `service` (`service_id` FK); `price_at_booking` DECIMAL(10,2); `duration_at_booking` INT. |
| `bookings` | `InSalonPayment` / `in_salon_payments` | `id` BIGINT PK; `appointment` (`appointment_id` OneToOneField UK); `amount` DECIMAL(10,2); `method` (`CASH`, `CARD_AT_POS`); `status` (`UNPAID`, `PAID`); `paid_at` TIMESTAMP nullable. |
| `reviews` | `Review` / `reviews` | `id` BIGINT PK; `appointment` (`appointment_id` OneToOneField UK); `customer` (`customer_id` FK); `salon` (`salon_id` FK); `staff` (`staff_id` FK nullable); `rating` SMALLINT (`1..5`); `comment` TEXT; `created_at` TIMESTAMP. |
| `reviews` | `ReviewPhoto` / `review_photos` | `id` BIGINT PK; `review` (`review_id` FK); `image_url` VARCHAR(500). |
| `notifications` | `Notification` / `notifications` | `id` BIGINT PK; `user` (`user_id` FK); `appointment` (`appointment_id` FK nullable); `type` (`BOOKING_CONFIRMED`, `REMINDER`, `CANCELLED`, `STATUS_CHANGED`); `title` VARCHAR(150); `body` TEXT; `is_read` BOOLEAN default False; `sent_at` TIMESTAMP. |
| `moderation` | `AuditLog` / `audit_logs` | `id` BIGINT PK; `actor` (`actor_id` FK -> `users`); `action` VARCHAR(100); `target_type` VARCHAR(50); `target_id` BIGINT; `details` JSONField (`JSONB`); `created_at` TIMESTAMP. |

All 20 models are registered in `/admin/`.

---

## 6. REST API Surface & Architecture (`ViewSet/View -> services.py -> Model`)

### 6.1 Endpoints & SRS Mapping
- **Docs & Health:** `/api/schema/` (`drf-spectacular` OpenAPI 3), `/api/docs/` (Swagger UI).
- **Auth, Profile & Devices (`FR-01`, `FR-02`):**
  - `POST /api/auth/register/` (`full_name`, `email`, `phone`, `password`, `role`)
  - `POST /api/auth/login/` (returns `access`, `refresh`, `user`)
  - `POST /api/auth/refresh/`
  - `GET/PATCH /api/auth/me/`
  - `POST/DELETE /api/auth/device-tokens/` (`expo_push_token`, `platform`: `ANDROID` | `IOS`)
- **Public Discovery & Customer (`FR-03`–`FR-10`, `FR-18`, `FR-19`):**
  - `GET /api/categories/` (`is_active=True`)
  - `GET /api/salons/` (`status="APPROVED"` & active owner; supports `search`, `city`, `gender_type`, `category_id`, `min_rating`, `min_price`, `max_price`, `lat`, `lng`, `radius_km` -> Haversine `distance_km` + sorting)
  - `GET /api/salons/{id}/` (full profile, operating hours, photos, active services, active staff + portfolio photos, recent reviews + review photos)
  - `GET /api/salons/{id}/slots/?date=YYYY-MM-DD&service_ids=1,2&staff_id=`
  - `GET/POST /api/favorites/` & `DELETE /api/favorites/{salon_id}/`
  - `GET/POST /api/appointments/` (filterable by `status`; creates appointment + `appointment_services` + `in_salon_payments`)
  - `GET /api/appointments/{id}/voucher/`
  - `POST /api/appointments/{id}/reschedule/`
  - `POST /api/appointments/{id}/cancel/` (`cancellation_reason`)
  - `POST /api/reviews/` (supports `review_photos` upload) & `GET /api/salons/{id}/reviews/`
  - `GET /api/notifications/`, `PATCH /api/notifications/{id}/read/`, `POST /api/notifications/read-all/`
- **Staff Portal (`FR-11`–`FR-13`, `FR-08`):**
  - `GET /api/staff/schedule/?from=YYYY-MM-DD&to=YYYY-MM-DD`
  - `PATCH /api/staff/appointments/{id}/status/` (`CONFIRMED`, `IN_PROGRESS`, `COMPLETED`, `NO_SHOW`)
  - `PATCH /api/staff/appointments/{id}/payment/` (`method`: `CASH` | `CARD_AT_POS`, `status`: `PAID`)
  - `GET/POST/PATCH/DELETE /api/staff/shifts/`
  - `GET/POST/DELETE /api/staff/time-off/`
  - `GET/POST/DELETE /api/staff/portfolio-photos/`
- **Salon Owner Portal (`FR-14`–`FR-17`):**
  - `GET/POST/PATCH /api/owner/salons/`
  - `PUT /api/owner/salons/{id}/operating-hours/` (bulk upsert 7-day schedule)
  - `POST/DELETE /api/owner/salons/{id}/photos/`
  - `GET/POST/PATCH/DELETE /api/owner/salons/{id}/services/`
  - `GET/POST/PATCH/DELETE /api/owner/salons/{id}/staff/` (create/assign staff, link `staff_services`, manage staff shifts/time-off)
  - `GET /api/owner/salons/{id}/analytics/?period=daily|monthly`
- **Admin Portal (`FR-20`–`FR-22`):**
  - `GET /api/admin/salons/?status=PENDING`
  - `PATCH /api/admin/salons/{id}/review/` (`status`: `APPROVED` | `REJECTED` | `CHANGES_REQUESTED` | `SUSPENDED`, `admin_note`; sets `reviewed_by`, `reviewed_at`, inserts `audit_logs`)
  - `GET /api/admin/users/` & `PATCH /api/admin/users/{id}/moderate/` (`is_active`, `reason`; inserts `audit_logs`)
  - `GET /api/admin/audit-logs/`
  - `GET/POST/PATCH/DELETE /api/admin/categories/`

### 6.2 Settled Design & Business Logic Rules (Including Our Calls)
1. **Registration & `STAFF` Provisioning (`[Our call]`):**
   - `POST /api/auth/register/` accepts `CUSTOMER` (default) and `OWNER`. It rejects `ADMIN` and `STAFF` with `400 Bad Request` so self-registration cannot escalate privileges or create salonless staff accounts.
   - `POST /api/owner/salons/{id}/staff/` accepts **either** new user fields (`full_name`, `email`, `phone`, `password` -> creates `User(role="STAFF")` + `StaffProfile`) **or** an existing user (`user_id` or `email` -> links `StaffProfile`), including allowing the salon's `OWNER` to create a `StaffProfile` for themselves on their own salon while retaining `role="OWNER"`.
2. **Owner Access to Staff Appointment Actions (`[Our call]`):**
   - `PATCH /api/staff/appointments/{id}/payment/` and `PATCH /api/staff/appointments/{id}/status/` accept **both** `STAFF` assigned to that salon (with `StaffProfile` matching the appointment's salon/staff) **and** the `OWNER` of `appointment.salon` (`IsStaffOrSalonOwner`), while returning `403 Forbidden` to `CUSTOMER` users and staff/owners of other salons.
   - `/api/staff/schedule/`, `/api/staff/shifts/`, `/api/staff/time-off/`, `/api/staff/portfolio-photos/` work for any user with an active `StaffProfile` (including solo `OWNER`s who assigned themselves a `StaffProfile`).
3. **Slot Engine & Atomic Locking (`FR-05`, `FR-06`, `FR-07`, `NFR-04`):**
   - Candidate slot start times step every **15 minutes** (`[Our call]`) inside `salon_operating_hours` (`is_closed=False`) intersected with active `staff_profiles` qualified for **all** requested `service_ids` (`staff_services`), their `staff_shifts`, minus `staff_time_off`, active `appointments` (`PENDING`, `CONFIRMED`, `IN_PROGRESS`), and past timestamps (`slot_start <= now()`).
   - Booking runs inside `transaction.atomic()` locking candidate `StaffProfile` rows in deterministic `order_by("id")` with `.select_for_update()` (deadlock-free for `any_staff_requested=True`). Returns `409 Conflict` if no slot/stylist is free.
   - Generates unique `confirmation_code` (`BML-XXXXXX`), snapshots `appointment_services` (`price_at_booking`, `duration_at_booking`), creates `InSalonPayment(amount=estimated_total_price, method="CASH", status="UNPAID", paid_at=None)` (`[Our call]` for default initial `method="CASH"` since `method` is non-nullable in the schema), and creates the `Appointment` in initial status **`CONFIRMED`** (`[Our call]`).
4. **Appointment Status State Machine & Payment Coupling (`[Our call]`):**
   - Allowed transitions via staff/owner endpoint: `PENDING -> CONFIRMED | CANCELLED`, `CONFIRMED -> IN_PROGRESS | COMPLETED | NO_SHOW`, `IN_PROGRESS -> COMPLETED | NO_SHOW`.
   - `PATCH /api/staff/appointments/{id}/payment/` can set `PAID` (`CASH` | `CARD_AT_POS`, `paid_at=now()`) on `CONFIRMED`, `IN_PROGRESS`, or `COMPLETED` appointments (in either order relative to `COMPLETED`), and rejects `CANCELLED` or `NO_SHOW` with `400 Bad Request`.
   - Customer `cancel` / `reschedule` is rejected (`400 Bad Request`) if `status` is `IN_PROGRESS`, `COMPLETED`, `CANCELLED`, or `NO_SHOW`, OR if `start_datetime - now() < timedelta(hours=2)`.
5. **Reschedule Rules (`FR-09`, `[Our call]`):**
   - Preserves original `appointment_services` (`price_at_booking`, `duration_at_booking`), `total_duration_minutes`, `estimated_total_price`, and `in_salon_payments.amount` unchanged so catalog price changes never mutate existing bookings.
   - When `any_staff_requested=True` (and no explicit `staff_id` is sent in the reschedule body), `reschedule_appointment()` re-runs the deterministic ordered multi-stylist lock and keeps the current stylist if free or assigns the first free qualified stylist (`409` if none). When `any_staff_requested=False`, locks only the assigned stylist (unless owner/customer didn't change stylist).
6. **Moderation & Suspension Behavior (`FR-20`–`FR-22`, `[Our call]`):**
   - Owners may configure `operating_hours`, `photos`, `services`, and `staff` on salons in `PENDING` or `CHANGES_REQUESTED` status so onboarding completes before admin review.
   - Updating a `CHANGES_REQUESTED` salon via `PATCH /api/owner/salons/{id}/` resets `status` to `PENDING` for re-review; `REJECTED` or `SUSPENDED` salons cannot self-reinstate via `PATCH` (`403`).
   - Suspending a user (`is_active=False`) immediately blocks login (`401`) and API authentication (`401`). Suspending a salon (`SUSPENDED`) or suspending its owner immediately hides the salon from public discovery/detail/slots and blocks new bookings (`400`/`403`), while keeping existing historical/upcoming appointment rows intact (`[Our call]`: non-destructive default).
7. **Notifications & 2-Hour Reminders (`FR-19`, `[Our call]`):**
   - `BOOKING_CONFIRMED`, `CANCELLED`, and `REMINDER` insert `notifications` rows and send Expo Push payloads (`https://exp.host/--/api/v2/push/send`, non-blocking on network errors) to **both** the `customer` and the assigned `staff.user` (when assigned); `STATUS_CHANGED` notifies the `customer`.
   - 2-hour reminder job (`python manage.py send_due_reminders`, hookable via `APScheduler`) selects `status="CONFIRMED"` appointments with `now < start_datetime <= now + 2 hours` and deduplicates per **`(appointment_id, user_id, type="REMINDER")`** so both customer and assigned stylist receive at most one reminder per appointment.
8. **Media Storage, Reviews & Analytics:**
   - Upload endpoints accept `multipart/form-data` image/file fields OR direct URL strings, storing uploads via Django default storage (`Cloudinary` when `CLOUDINARY_URL` is configured, local `MEDIA_ROOT` otherwise) and saving the resolved URL in `*_url`.
   - Reviews (`POST /api/reviews/`) require `appointment.customer == request.user`, `appointment.status == "COMPLETED"`, and no existing review for `appointment`; atomically update `Salon.avg_rating` and `StaffProfile.avg_rating`.
   - Owner analytics (`GET /api/owner/salons/{id}/analytics/?period=daily|monthly`) exclude `CANCELLED` and `NO_SHOW`, sum revenue from `PAID` + `COMPLETED` appointments, and return `revenue_series`, `total_revenue`, `volume_by_status`, `peak_hours`, and `top_staff`.

---

## 7. Delivery Plan & Verification Gates

- **Git Workflow (Local Repo Ready for GitHub):**
  - Branches: `main` (stable) <- `chore/project-setup`, `feat/accounts-jwt-devices`, `feat/salons-catalog-discovery`, `feat/booking-engine-locking`, `feat/staff-owner-portals`, `feat/reviews-notifications-admin`, `chore/ci-deploy`.
  - Atomic TDD commits (`test(...)` -> `feat(...)` -> `refactor(...)`) merged via `--no-ff` commits citing `FR-*` traceability; final verified release tagged `v1.0.0`.
  - `.github/workflows/ci.yml`: Postgres 15 service container running `ruff check .` and `pytest --cov=. --cov-fail-under=80`.
- **Verification Gates:**
  - `pytest --cov=. --cov-fail-under=80` passes against real PostgreSQL 15, including multi-threaded `SELECT ... FOR UPDATE` zero-double-booking concurrency test (`409` on contention).
  - `ruff check .` passes with zero errors.
  - `python manage.py spectacular --validate` passes.
  - `python manage.py seed_data` runs idempotently twice and verifies all 4 demo logins (`customer@bookmylook.az`, `staff@bookmylook.az`, `owner@bookmylook.az`, `admin@bookmylook.az`, password `Password123!`).

---

## 8. Left to the Builder

- Pagination page size (`20` default via DRF `PageNumberPagination`), exact confirmation code retry count (`max_attempts=5`), Haversine math implementation, exact OpenAPI tags/descriptions, and Baku demo salon/service fixture copy in `seed_data`.
- Concrete `pytest` test fixtures/factories and edge-case test assertions across all 6 apps.
