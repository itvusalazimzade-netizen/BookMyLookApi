# BookMyLook Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` (recommended) or `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the complete BookMyLook multi-salon reservation & management REST API (6 modular Django apps, 20 PostgreSQL 15 tables, >= 80% TDD test coverage, OpenAPI docs, `seed_data`, CI/deploy configs, and structured git history).

**Architecture:** Vertical-slice TDD across 7 git branches merging into `main`, structured strictly as `DRF ViewSet/APIView & Serializer -> services.py -> Django ORM Model`. All slot intersection math, `SELECT ... FOR UPDATE` concurrency locking, Pay-at-Salon settlement, rating rollups, Expo Push dispatch, analytics aggregations, and audit logging live inside domain `services.py` modules.

**Tech Stack:** Python 3.12 (via `uv`), Django 5.2 LTS, Django REST Framework, PostgreSQL 15 (`psycopg[binary]`), `djangorestframework-simplejwt`, `bcrypt` (`BCryptSHA256PasswordHasher` rounds=12), `django-filter`, `django-cors-headers`, `drf-spectacular`, `APScheduler`, `requests`, `django-storages` + `cloudinary` (local `MEDIA_ROOT` fallback), `pytest`, `pytest-django`, `pytest-cov`, `factory-boy`, `ruff`.

**Spec:** [2026-12-12-bookmylook-backend-design.md](file:///C:/Users/Vusal/.gemini/antigravity/brain/9a07c455-f500-4d5c-95b0-79d7783e9688/specs/2026-12-12-bookmylook-backend-design.md)

## Global Constraints

- Exact `Meta.db_table` on all 20 tables (`users`, `device_tokens`, `salons`, `salon_operating_hours`, `salon_photos`, `service_categories`, `services`, `staff_profiles`, `staff_services`, `staff_portfolio_photos`, `staff_shifts`, `staff_time_off`, `appointments`, `appointment_services`, `in_salon_payments`, `reviews`, `review_photos`, `favorites`, `notifications`, `audit_logs`), all registered in `/admin/`.
- `users.password` mapped via `db_column="password_hash"` using BCrypt work factor 12; JWT claims include `role` (`ROLE_CUSTOMER`, `ROLE_STAFF`, `ROLE_OWNER`, `ROLE_ADMIN`), `user_id`, `full_name`; login returns `{access, refresh, user}`.
- `USE_TZ = True`, `TIME_ZONE = "Asia/Baku"`, and `day_of_week` convention `0 = Monday .. 6 = Sunday`.
- Pay-at-Salon only (`in_salon_payments`: `CASH` | `CARD_AT_POS`), never any online payment gateway or card storage.
- Authentic PostgreSQL 15 in dev, tests, and CI (`pytest --cov=. --cov-fail-under=80` and `ruff check .` must pass on every slice).
- Strict Red -> Green -> Refactor TDD with atomic feature-branch commits (`test(...)` -> `feat(...)` -> `refactor(...)`) merged via `--no-ff` to `main`.

## Review Focus

1. **Malformed or cross-salon `service_ids` / past date on `/api/salons/{id}/slots/`** -> must return `400 Bad Request` (not `500 ValueError`, and never compute slots for inactive services or services from another salon) *(pinned in Task 4)*.
2. **Invalid `day_of_week` (`<0` or `>6`) or inverted time ranges (`open_time >= close_time`, `start_time >= end_time`, `start_datetime >= end_datetime`)** -> must fail with `400 Bad Request` rather than corrupting slot intersections *(pinned in Task 5)*.
3. **Concurrent `any_staff_requested=True` bookings colliding on the last stylist** -> must lock candidate stylists in deterministic `order_by("id")` order (`select_for_update()`) so neither deadlocks nor double-assignments occur *(pinned in Task 4)*.
4. **Haversine `lat`/`lng`/`radius_km` edge inputs (`lat` without `lng`, `|lat| > 90`, or zero-distance floating-point `acos(1.0000000000000002)`)** -> clamp dot product to `[-1.0, 1.0]` and return `400` on malformed/partial coordinates *(pinned in Task 3)*.
5. **Upload fallback & non-blocking Expo Push errors** -> empty/missing `CLOUDINARY_URL` must smoothly use local `MEDIA_ROOT` storage with valid URL strings while rejecting non-image/oversized uploads (`400`), and Expo Push network errors/5xx must never fail or roll back a booking/cancellation *(pinned in Task 5 & Task 6)*.

---

### Task 1: Environment Setup, Django 5.2 Scaffold & PostgreSQL 15 Connection (`chore/project-setup`)

**Files:**
- Create: `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend\.gitignore`
- Create: `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend\.env.example`
- Create: `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend\pyproject.toml`
- Create: `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend\requirements.txt`
- Create: `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend\docker-compose.yml`
- Create: `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend\manage.py`
- Create: `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend\config\__init__.py`
- Create: `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend\config\settings.py`
- Create: `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend\config\urls.py`
- Create: `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend\config\wsgi.py`
- Create: `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend\config\exceptions.py`
- Create: `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend\config\storage.py`
- Create: `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend\tests\conftest.py`
- Create: `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend\tests\test_setup.py`
- Copy: approved spec & plan into `docs/superpowers/specs/` and `docs/superpowers/plans/`

**Interfaces:**
- Produces:
  - `config.exceptions.ConflictError` (HTTP `409`), `BusinessRuleError` (HTTP `400`), `ForbiddenActionError` (HTTP `403`), `custom_exception_handler(exc, context)`
  - `config.storage.save_uploaded_media(uploaded_file, subdir: str, allowed_exts: tuple[str, ...], max_mb: int = 5) -> str`
  - Pytest fixtures in `tests/conftest.py`: `api_client` (`APIClient`), `auth_client(user)`

- [ ] **Step 1: Provision Python 3.12 + PostgreSQL 15 & initialize Git repository**
  - Run `uv python install 3.12`, create `C:\Users\Vusal\.gemini\antigravity\scratch\bookmylook-backend`, create `.venv` (`uv venv --python 3.12`), install `PostgreSQL.PostgreSQL.15` via `winget` (and create `bookmylook` / `bookmylook_test` DBs + local `.env`), initialize git with `main` and checkout `chore/project-setup`, configure repo-local git user/email, copy spec & plan into `docs/superpowers/`.
  - Verify `psql` connects and `python --version` prints `3.12.x`.

- [ ] **Step 2: Write the failing setup & infrastructure tests (`tests/test_setup.py`)**
  - Assert Postgres backend (`django.db.connection.vendor == "postgresql"`), `TIME_ZONE == "Asia/Baku"`, `USE_TZ is True`, `GET /api/schema/` returns `200`, `GET /api/docs/` returns `200`, `ConflictError` maps to `409`, and `save_uploaded_media` stores a valid `.jpg` returning a URL string while rejecting `.exe` with `BusinessRuleError`.

- [ ] **Step 3: Run tests to verify failure**
  - Run: `pytest tests/test_setup.py -v`
  - Expected: FAIL (`ModuleNotFoundError` / missing config).

- [ ] **Step 4: Create `pyproject.toml`, `requirements.txt`, `.env.example`, `.gitignore`, `docker-compose.yml`, and `config/*` modules**
  - Configure `settings.py` (reads `DATABASE_URL` via `dj-database-url`, `django-cors-headers` allowing Expo dev origins, `drf-spectacular` at `/api/schema/` and `/api/docs/`, `REST_FRAMEWORK` default auth/pagination/filter/exception handler, `CLOUDINARY_URL` optional media backend falling back to `MEDIA_ROOT`/`MEDIA_URL`), `config/exceptions.py`, `config/storage.py`, `config/urls.py`, `tests/conftest.py`.

- [ ] **Step 5: Run setup tests & lint**
  - Run: `pytest tests/test_setup.py -v` and `ruff check .`
  - Expected: PASS, zero lint errors.

- [ ] **Step 6: Commit & merge `chore/project-setup` to `main`**
  - Commit TDD (`test(setup): ...`, `chore(setup): ...`), merge `--no-ff` to `main`.

---

### Task 2: `accounts` App — Users, BCrypt-12, SimpleJWT Claims, RBAC & Device Tokens (`feat/accounts-jwt-devices`)

**Files:**
- Create: `accounts/__init__.py`, `accounts/apps.py`, `accounts/models.py`, `accounts/hashers.py`, `accounts/tokens.py`, `accounts/permissions.py`, `accounts/services.py`, `accounts/serializers.py`, `accounts/views.py`, `accounts/urls.py`, `accounts/admin.py`, `accounts/migrations/0001_initial.py`
- Modify: `config/settings.py` (`AUTH_USER_MODEL = "accounts.User"`, `PASSWORD_HASHERS`, `SIMPLE_JWT`), `config/urls.py`
- Create: `tests/test_accounts.py`

**Interfaces:**
- Consumes: `config.exceptions.BusinessRuleError`
- Produces:
  - `accounts.models.User` (`db_table="users"`, `User.Role` enum: `CUSTOMER`, `STAFF`, `OWNER`, `ADMIN`)
  - `accounts.models.DeviceToken` (`db_table="device_tokens"`, `DeviceToken.Platform` enum: `ANDROID`, `IOS`)
  - `accounts.permissions`: `IsCustomer`, `IsStaff`, `IsOwner`, `IsAdmin`, `IsStaffOrSalonOwner`
  - `accounts.services`: `register_user(...) -> User`, `upsert_device_token(user, expo_push_token, platform) -> DeviceToken`, `delete_device_token(user, expo_push_token) -> None`

- [ ] **Step 1: Checkout `feat/accounts-jwt-devices` and write failing `tests/test_accounts.py` (`FR-01`, `FR-02`, `NFR-02`)**
  - Test `POST /api/auth/register/` succeeds (`201`) for `CUSTOMER` and `OWNER`, hashes password with BCrypt work factor 12 (`$2b$12$`) in `password_hash` DB column, and rejects `ADMIN` and `STAFF` (`400`).
  - Test `POST /api/auth/login/` returns `access`, `refresh`, `user`, and decoded JWT contains `role="ROLE_CUSTOMER"` (or `ROLE_OWNER`, etc.), `user_id`, `full_name`; `POST /api/auth/refresh/` rotates tokens.
  - Test inactive user (`is_active=False`) receives `401` on login and `401` when presenting an existing token.
  - Test `GET/PATCH /api/auth/me/` (unauthenticated -> `401`, customer updates `full_name`/`phone` -> `200`, cannot mutate `role` -> ignored/`400`).
  - Test `POST/DELETE /api/auth/device-tokens/` upserts duplicate `expo_push_token` cleanly without integrity errors and deletes scoped to `request.user`.
  - Test role permission matrix (`IsCustomer`, `IsStaff`, `IsOwner`, `IsAdmin`) returns `403` across mismatched roles.

- [ ] **Step 2: Run tests to confirm Red**
  - Run: `pytest tests/test_accounts.py -v`
  - Expected: FAIL (`accounts` app/models missing).

- [ ] **Step 3: Implement `accounts` models, `BookMyLookBCryptHasher` (`rounds = 12`), SimpleJWT serializer/claims, permissions, services, serializers, views, admin, and migrations**
  - Create migrations (`python manage.py makemigrations accounts`) and migrate Postgres DB.

- [ ] **Step 4: Run tests & refactor (`select_related`, clean validation)**
  - Run: `pytest tests/test_accounts.py -v` and `ruff check .`
  - Expected: All PASS.

- [ ] **Step 5: Commit TDD pair & merge `--no-ff` to `main`**
  - `test(accounts): ...` -> `feat(accounts): ...`, merge `feat/accounts-jwt-devices` into `main` referencing `FR-01, FR-02, NFR-02`.

---

### Task 3: `salons` App Models, Admin, Public Discovery, Haversine & Favorites (`feat/salons-catalog-discovery`)

**Files:**
- Create: `salons/__init__.py`, `salons/apps.py`, `salons/models.py`, `salons/services.py`, `salons/serializers.py`, `salons/views.py`, `salons/urls.py`, `salons/admin.py`, `salons/migrations/0001_initial.py`
- Modify: `config/settings.py` (`INSTALLED_APPS`), `config/urls.py`
- Create: `tests/test_salons_discovery.py`

**Interfaces:**
- Consumes: `accounts.models.User`, `accounts.permissions.IsCustomer`, `config.exceptions.BusinessRuleError`
- Produces:
  - Models (`db_table` exact): `ServiceCategory` (`service_categories`), `Salon` (`salons`), `SalonOperatingHour` (`salon_operating_hours`), `SalonPhoto` (`salon_photos`), `Service` (`services`), `StaffProfile` (`staff_profiles`), `StaffService` (`staff_services`), `StaffPortfolioPhoto` (`staff_portfolio_photos`), `StaffShift` (`staff_shifts`), `StaffTimeOff` (`staff_time_off`), `Favorite` (`favorites`)
  - `salons.services`: `haversine_km(lat1, lng1, lat2, lng2) -> float`, `list_public_salons(filters) -> list[Salon]`, `get_public_salon_detail(salon_id) -> Salon`, `toggle_favorite(...)`

- [ ] **Step 1: Checkout `feat/salons-catalog-discovery` and write failing `tests/test_salons_discovery.py` (`FR-03`, `FR-04`, `FR-10`)**
  - Test `GET /api/categories/` returns only `is_active=True` categories.
  - Test `GET /api/salons/` returns ONLY `status="APPROVED"` salons with active owners (`PENDING`/`REJECTED`/`CHANGES_REQUESTED`/`SUSPENDED` and suspended-owner salons excluded).
  - Test filters: `search`, `city`, `gender_type`, `category_id`, `min_rating`, `min_price`, `max_price`.
  - Test Haversine: `lat`, `lng`, `radius_km` sorts ascending by `distance_km`, excludes out-of-radius salons, handles identical coordinates (`distance_km == 0.0` without `acos` domain error), and rejects partial `lat` without `lng` or out-of-bounds `lat=95` with `400`.
  - Test `GET /api/salons/{id}/` returns `404` for non-approved salon, and full nested payload (hours, photos, active services, active staff + portfolio photos, recent reviews placeholder/count) for approved salon.
  - Test `GET/POST /api/favorites/` and `DELETE /api/favorites/{salon_id}/` (idempotent/scoped to customer, `403` for non-customer or `401` unauthenticated).

- [ ] **Step 2: Run tests to confirm Red**
  - Run: `pytest tests/test_salons_discovery.py -v`
  - Expected: FAIL.

- [ ] **Step 3: Implement all 11 `salons` models, `admin.py` registrations, `services.py`, serializers, public/favorite views, URLs, and migrations**
  - Clamp cosine term `max(-1.0, min(1.0, cos_val))` in `haversine_km`.
  - Use `prefetch_related` / `select_related` on detail & listing queries.

- [ ] **Step 4: Run tests & lint**
  - Run: `pytest tests/test_salons_discovery.py -v` and `ruff check .`
  - Expected: All PASS.

- [ ] **Step 5: Commit & merge `--no-ff` to `main`**
  - Referencing `FR-03, FR-04, FR-10`.

---

### Task 4: `bookings` App — Slot Engine, ACID `SELECT ... FOR UPDATE`, Concurrency Test & Voucher/Cancel (`feat/booking-engine-locking`)

**Files:**
- Create: `bookings/__init__.py`, `bookings/apps.py`, `bookings/models.py`, `bookings/services.py`, `bookings/serializers.py`, `bookings/views.py`, `bookings/urls.py`, `bookings/admin.py`, `bookings/migrations/0001_initial.py`
- Modify: `config/settings.py`, `config/urls.py`
- Create: `tests/test_bookings_slots_locking.py`

**Interfaces:**
- Consumes: `accounts.models.User`, `salons.models.*`, `config.exceptions.{ConflictError, BusinessRuleError, ForbiddenActionError}`
- Produces:
  - Models: `Appointment` (`appointments`), `AppointmentService` (`appointment_services`), `InSalonPayment` (`in_salon_payments`)
  - `bookings.services`:
    - `compute_available_slots(salon_id: int, target_date: date, service_ids: list[int], staff_id: int | None = None) -> list[dict]`
    - `create_appointment(customer: User, salon_id: int, service_ids: list[int], start_datetime: datetime, staff_id: int | None = None, customer_note: str = "") -> Appointment`
    - `reschedule_appointment(customer: User, appointment_id: int, new_start_datetime: datetime, staff_id: int | None = None) -> Appointment`
    - `cancel_appointment(customer: User, appointment_id: int, cancellation_reason: str) -> Appointment`
    - `get_voucher_data(user: User, appointment_id: int) -> dict`

- [ ] **Step 1: Checkout `feat/booking-engine-locking` and write failing `tests/test_bookings_slots_locking.py` (`FR-05`–`FR-09`, `NFR-04`)**
  - Test `GET /api/salons/{id}/slots/`:
    - Closed weekday (`is_closed=True`) returns `[]`; operating bounds respected.
    - Multi-service duration sums properly (`30 + 45 = 75 min`); only stylists qualified in ALL selected `service_ids` are eligible.
    - Subtract `staff_shifts`, `staff_time_off` (`BREAK`, `LUNCH`, `VACATION`, `DAY_OFF`), and active `appointments` (`PENDING`, `CONFIRMED`, `IN_PROGRESS`), while ignoring `CANCELLED`/`NO_SHOW` appointments.
    - `staff_id` omitted evaluates across all qualified stylists (`available_staff_ids`).
    - Invalid/non-numeric `service_ids`, cross-salon `service_ids`, inactive service, or past `date` returns `400 Bad Request`.
  - Test `POST /api/appointments/`:
    - Creates `Appointment(status="CONFIRMED")`, unique `BML-*` `confirmation_code`, `appointment_services` snapshots, and `in_salon_payments(amount=estimated_total_price, method="CASH", status="UNPAID", paid_at=None)`.
    - Price/duration mutation on `Service` after booking does NOT alter `appointment_services.price_at_booking` or `estimated_total_price`.
    - Overlapping slot returns `409 Conflict`.
    - **Multi-threaded PostgreSQL concurrency tests (`@pytest.mark.django_db(transaction=True)`):**
      1. Fixed `staff_id`: 2 threads race on the same slot -> exactly 1 `201 Created`, 1 `409 Conflict`, 1 DB row.
      2. `any_staff_requested=True` with 1 qualified stylist: 2 threads race -> deterministic `order_by("id").select_for_update()` allows exactly 1 `201`, 1 `409`, zero double-booking.
  - Test `GET /api/appointments/{id}/voucher/` returns full itemized voucher (and `403` to another customer).
  - Test `POST /api/appointments/{id}/reschedule/` & `/cancel/`:
    - Allowed when `start_datetime - now >= 2h`; reschedule preserves original `price_at_booking`/`duration_at_booking` and re-locks (`any_staff_requested` reassigns if original stylist busy); cancel sets `status="CANCELLED"`, `cancellation_reason`, `cancelled_at`.
    - Rejected (`400`) when `< 2h` before `start_datetime` or `status == "IN_PROGRESS"`.

- [ ] **Step 2: Run tests to confirm Red**
  - Run: `pytest tests/test_bookings_slots_locking.py -v`
  - Expected: FAIL.

- [ ] **Step 3: Implement `bookings` models, migrations, `services.py` (slot math + deterministic `select_for_update()`), serializers, views, URLs, admin**
  - Note: emit clean extension hook / helper call for notifications if `notifications` app isn't merged yet (or wire notification trigger in Task 6 cleanly via service/signal/direct call).

- [ ] **Step 4: Run tests (including multi-threaded concurrency) & lint**
  - Run: `pytest tests/test_bookings_slots_locking.py -v` and `ruff check .`
  - Expected: All PASS on PostgreSQL 15.

- [ ] **Step 5: Commit & merge `--no-ff` to `main`**
  - Referencing `FR-05, FR-06, FR-07, FR-08, FR-09, NFR-04`.

---

### Task 5: Staff & Salon Owner Portals + Analytics (`feat/staff-owner-portals`)

**Files:**
- Modify: `salons/services.py`, `salons/serializers.py`, `salons/views.py`, `salons/urls.py`
- Modify: `bookings/services.py`, `bookings/serializers.py`, `bookings/views.py`, `bookings/urls.py`
- Create: `tests/test_staff_owner_portals.py`

**Interfaces:**
- Consumes: `accounts.permissions.{IsStaff, IsOwner, IsStaffOrSalonOwner}`, `config.storage.save_uploaded_media`, `bookings.models.*`, `salons.models.*`
- Produces:
  - `bookings.services`: `get_staff_schedule(...)`, `update_appointment_status(actor, appointment_id, new_status)`, `settle_in_salon_payment(actor, appointment_id, method, status)`
  - `salons.services`: owner salon onboarding/update, `upsert_operating_hours(...)`, salon photos/services/staff/shifts/time-off/portfolio CRUD, `get_salon_analytics(owner, salon_id, period)`

- [ ] **Step 1: Checkout `feat/staff-owner-portals` and write failing `tests/test_staff_owner_portals.py` (`FR-08`, `FR-11`–`FR-17`)**
  - Staff portal tests:
    - `GET /api/staff/schedule/?from=&to=` returns only the authenticated staff member's schedule; `403` for `CUSTOMER`.
    - `PATCH /api/staff/appointments/{id}/status/` validates transitions (`CONFIRMED -> IN_PROGRESS/COMPLETED/NO_SHOW`), rejects invalid transitions (`COMPLETED -> CONFIRMED`, `CANCELLED -> IN_PROGRESS`) with `400`, allows salon `STAFF` and salon `OWNER`, rejects other salons/customers with `403`.
    - `PATCH /api/staff/appointments/{id}/payment/` transitions `UNPAID -> PAID` (`CASH` | `CARD_AT_POS`) setting `paid_at`, allows `OWNER` or salon `STAFF`, rejects `CANCELLED`/`NO_SHOW` with `400`.
    - `/api/staff/shifts/`, `/api/staff/time-off/`, `/api/staff/portfolio-photos/` CRUD: validates `day_of_week` in `0..6`, `start_time < end_time`, `start_datetime < end_datetime` (`400` on invalid bounds), and multipart image upload for portfolio photos.
  - Owner portal tests:
    - `GET/POST/PATCH /api/owner/salons/`: multipart upload saves `registration_certificate_url` & `cover_photo_url`; updating `CHANGES_REQUESTED` salon resets `status="PENDING"`; `PATCH` on `REJECTED` or `SUSPENDED` returns `403`; cross-owner access returns `403`.
    - `PUT /api/owner/salons/{id}/operating-hours/`: validates `0..6` uniqueness and `open_time < close_time` (when `is_closed=False`).
    - `/api/owner/salons/{id}/photos/`, `/services/`, `/staff/` (creates new `STAFF` user OR links existing user / owner self-assign + links `staff_services` + manages staff shifts/time-off).
    - `GET /api/owner/salons/{id}/analytics/?period=daily|monthly`: excludes `CANCELLED` & `NO_SHOW`, computes revenue strictly from `PAID` + `COMPLETED`, returns `revenue_series`, `total_revenue`, `volume_by_status`, `peak_hours`, `top_staff`.

- [ ] **Step 2: Run tests to confirm Red**
  - Run: `pytest tests/test_staff_owner_portals.py -v`
  - Expected: FAIL.

- [ ] **Step 3: Implement staff & owner services, serializers, views, and URL routes**

- [ ] **Step 4: Run tests & lint**
  - Run: `pytest tests/test_staff_owner_portals.py -v` and `ruff check .`
  - Expected: All PASS.

- [ ] **Step 5: Commit & merge `--no-ff` to `main`**
  - Referencing `FR-08, FR-11–FR-17`.

---

### Task 6: `reviews`, `notifications`, `moderation` & `seed_data` (`feat/reviews-notifications-admin`)

**Files:**
- Create: `reviews/__init__.py`, `reviews/apps.py`, `reviews/models.py`, `reviews/services.py`, `reviews/serializers.py`, `reviews/views.py`, `reviews/urls.py`, `reviews/admin.py`, `reviews/migrations/0001_initial.py`
- Create: `notifications/__init__.py`, `notifications/apps.py`, `notifications/models.py`, `notifications/services.py`, `notifications/scheduler.py`, `notifications/serializers.py`, `notifications/views.py`, `notifications/urls.py`, `notifications/admin.py`, `notifications/management/commands/send_due_reminders.py`, `notifications/migrations/0001_initial.py`
- Create: `moderation/__init__.py`, `moderation/apps.py`, `moderation/models.py`, `moderation/services.py`, `moderation/serializers.py`, `moderation/views.py`, `moderation/urls.py`, `moderation/admin.py`, `moderation/management/commands/seed_data.py`, `moderation/migrations/0001_initial.py`
- Modify: `bookings/services.py` (hook `notify_booking_confirmed`, `notify_booking_cancelled`, `notify_status_changed`), `salons/serializers.py` (include recent reviews + review photos on `GET /api/salons/{id}/`), `config/settings.py`, `config/urls.py`
- Create: `tests/test_reviews_notifications_moderation.py`, `tests/test_seed_and_schema.py`

**Interfaces:**
- Consumes: `accounts.models.{User, DeviceToken}`, `salons.models.*`, `bookings.models.Appointment`, `config.storage.save_uploaded_media`
- Produces:
  - `reviews.services.create_review(customer, appointment_id, rating, comment, photos) -> Review`
  - `notifications.services`: `dispatch_expo_push(tokens, title, body, data)`, `notify_appointment_event(...)`, `send_due_reminders() -> int`
  - `moderation.services`: `review_salon(admin_user, salon_id, status, admin_note) -> Salon`, `moderate_user(admin_user, user_id, is_active, reason) -> User`

- [ ] **Step 1: Checkout `feat/reviews-notifications-admin` and write failing `tests/test_reviews_notifications_moderation.py` & `tests/test_seed_and_schema.py` (`FR-18`–`FR-22`)**
  - Reviews: reject non-`COMPLETED` appointment (`400`), non-owner customer (`403`), duplicate review (`400`/`409`); accept `COMPLETED` with multipart `review_photos`; assert `Salon.avg_rating` and `StaffProfile.avg_rating` update atomically; `GET /api/salons/{id}/reviews/` returns paginated reviews with photos.
  - Notifications: booking creation, cancellation, and status change create `Notification` rows (`BOOKING_CONFIRMED` & `CANCELLED` to both customer and assigned staff; `STATUS_CHANGED` to customer) and POST Expo Push payloads (asserted via `unittest.mock.patch` on `requests.post`); Expo Push timeout/5xx logs warning without failing booking; `GET /api/notifications/`, `PATCH .../read/`, `POST .../read-all/` work; `send_due_reminders` command dispatches only `CONFIRMED` appointments in `(now, now + 2h]`, deduplicated per `(appointment_id, user_id, REMINDER)`.
  - Moderation: `GET /api/admin/salons/?status=PENDING`, `PATCH /api/admin/salons/{id}/review/` sets `status`, `reviewed_by`, `reviewed_at`, `admin_note`, and creates `AuditLog` (`JSONB` details); `GET /api/admin/users/` & `PATCH /api/admin/users/{id}/moderate/` updates `is_active`, writes `AuditLog`, and immediately blocks suspended user's JWT/login; suspended salon immediately disappears from `GET /api/salons/` and rejects new bookings; `GET /api/admin/audit-logs/` & `/api/admin/categories/` CRUD work; `403` for non-admin.
  - Django Admin smoke test: verify all 20 models are registered in `django.contrib.admin.site._registry` and `/admin/` changelist renders `200` for an `ADMIN` user.
  - Seed & schema tests: running `call_command("seed_data")` twice produces identical counts (4 demo users, 6 categories, 4 `APPROVED` + 1 `PENDING` salons, hours, photos, services, staff, appointments, payments, reviews, notifications), all 4 demo accounts log in via `POST /api/auth/login/`, and `call_command("spectacular", validate=True)` succeeds cleanly.

- [ ] **Step 2: Run tests to confirm Red**
  - Run: `pytest tests/test_reviews_notifications_moderation.py tests/test_seed_and_schema.py -v`
  - Expected: FAIL.

- [ ] **Step 3: Implement `reviews`, `notifications`, `moderation`, `bookings` notification hooks, `salons` detail recent-reviews wiring, `seed_data`, and migrations**

- [ ] **Step 4: Run full test suite & coverage**
  - Run: `pytest --cov=. --cov-fail-under=80 -v` and `ruff check .`
  - Expected: All PASS, coverage >= 80%.

- [ ] **Step 5: Commit & merge `--no-ff` to `main`**
  - Referencing `FR-18–FR-22`.

---

### Task 7: CI/CD Workflow, Deployment Files, README & `v1.0.0` Release (`chore/ci-deploy`)

**Files:**
- Create: `.github/workflows/ci.yml`
- Create: `render.yaml`
- Create: `Procfile`
- Create: `README.md`

**Interfaces:**
- Consumes: All 6 Django apps, `requirements.txt`, `docker-compose.yml`, `.env.example`, `seed_data`, OpenAPI schema

- [ ] **Step 1: Checkout `chore/ci-deploy` and add `.github/workflows/ci.yml`, `render.yaml`, `Procfile`, and comprehensive `README.md`**
  - `.github/workflows/ci.yml`: Postgres 15 service container on `push` & `pull_request` to `main`, runs `ruff check .` and `pytest --cov=. --cov-fail-under=80`.
  - `render.yaml` & `Procfile`: `web: gunicorn config.wsgi --bind 0.0.0.0:$PORT`, `migrate` + `collectstatic` build/release steps.
  - `README.md`: architecture overview, 20-table ER summary, local setup (`docker-compose up` / local Postgres, migrations, `seed_data`), TDD test command (`pytest --cov`), `/api/docs/` Swagger link, `day_of_week` (`0=Mon..6=Sun`) note for Expo teammate, and all 4 demo credentials.

- [ ] **Step 2: Run complete final verification gates**
  - Run: `ruff check .`
  - Run: `pytest --cov=. --cov-fail-under=80 -v`
  - Run: `python manage.py spectacular --validate`
  - Run: `python manage.py seed_data` twice and verify idempotency.
  - Expected: All exit 0 cleanly with zero failures or warnings.

- [ ] **Step 3: Commit, merge `--no-ff` to `main`, and tag `v1.0.0`**
  - `git tag -a v1.0.0 -m "BookMyLook Backend v1.0.0 (FR-01 to FR-22)"`
  - Verify `git log --oneline --graph` shows clean feature-branch history and `v1.0.0` on `main`.
