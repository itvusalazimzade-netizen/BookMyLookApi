# BookMyLook Backend

Multi-salon reservation and management REST API built with **Python 3.12**, **Django 5.2**, **Django REST Framework**, and **PostgreSQL 15** for the BookMyLook platform (`FR-01`–`FR-22`).

---

## Architecture Overview

Every domain module follows a **Layered Service Architecture**:

```text
HTTP Request -> DRF View / Serializer -> services.py -> Django ORM Model -> PostgreSQL 15
```

Domain rules—real-time slot math, `SELECT ... FOR UPDATE` double-booking prevention, price/duration snapshotting, Pay-at-Salon settlement, rating rollups, Expo Push dispatch, and admin audit logging—live inside each app's `services.py` module, keeping views and serializers thin.

### Modular Django Apps

| App | Responsibility |
|---|---|
| `accounts` | Email-authenticated `User` model (`CUSTOMER`, `STAFF`, `OWNER`, `ADMIN`), BCrypt (`rounds=12`) password hashing in `password_hash`, SimpleJWT token claims, role permissions (`IsCustomer`, `IsStaff`, `IsOwner`, `IsAdmin`, `IsStaffOrSalonOwner`), and `DeviceToken` registration |
| `salons` | Service categories, salon onboarding & gallery photos, 7-day operating hours, services, staff profiles/qualifications/shifts/time-off/portfolio photos, public discovery (Haversine `distance_km`), customer favorites, and owner analytics |
| `bookings` | 15-minute slot availability engine, ACID row-level locking (`StaffProfile.objects.select_for_update()`), `BML-XXXXXX` vouchers, 2-hour customer reschedule/cancel policy, staff schedule & status updates, and Pay-at-Salon settlement |
| `reviews` | Verified customer reviews (`COMPLETED` appointments only, 1 review per appointment), multi-photo uploads, and atomic recalculation of `Salon.avg_rating` and `StaffProfile.avg_rating` |
| `notifications` | Persisted notifications, Expo Push dispatch (`https://exp.host/--/api/v2/push/send`), deduplicated 2-hour appointment reminders (`send_due_reminders` command & optional `APScheduler`) |
| `moderation` | Admin salon approval/suspension workflow, user activation/suspension, immutable `AuditLog` (`JSONB` details), category CRUD, and idempotent `seed_data` management command |

### Core Infrastructure (`config/`)

- `config/settings.py`: Environment-driven Django settings (`dj-database-url`, `Asia/Baku` timezone, `USE_TZ = True`, SimpleJWT, `drf-spectacular`, `corsheaders`, `whitenoise`, optional Cloudinary media storage).
- `config/urls.py`: Mounts `/admin/`, `/api/auth/`, `/api/`, `/api/schema/`, and `/api/docs/`.
- `config/exceptions.py`: `BusinessRuleError` (`400`), `ForbiddenActionError` (`403`), `ConflictError` (`409`), and `custom_exception_handler` (normalizes Django `ValidationError` into `400`).
- `config/storage.py`: `save_uploaded_media()` helper supporting local `MEDIA_ROOT` (`FileSystemStorage`) in development and `CloudinaryMediaStorage` when `CLOUDINARY_URL` is configured.

---

## Database Schema (20 Tables)

All 20 models specify `Meta.db_table` explicitly and are registered in Django Admin (`/admin/`).

| App | `Meta.db_table` | Model | Key Columns & Constraints |
|---|---|---|---|
| `accounts` | `users` | `User` | `email` (UK), `phone` (UK), `password` (`db_column="password_hash"`), `role` (`CUSTOMER`, `STAFF`, `OWNER`, `ADMIN`), `is_active`, `created_at`, `last_login` |
| `accounts` | `device_tokens` | `DeviceToken` | `user_id` FK -> `users`, `expo_push_token` (UK), `platform` (`ANDROID`, `IOS`), `created_at` |
| `salons` | `service_categories` | `ServiceCategory` | `name` (UK), `description`, `is_active` |
| `salons` | `salons` | `Salon` | `owner_id` FK, `reviewed_by` FK nullable, `gender_type` (`MEN`, `WOMEN`, `UNISEX`), `latitude`/`longitude` `DECIMAL(9,6)`, `tax_id` (UK), `status` (`PENDING`, `APPROVED`, `REJECTED`, `CHANGES_REQUESTED`, `SUSPENDED`), `avg_rating` |
| `salons` | `salon_operating_hours` | `SalonOperatingHour` | `salon_id` FK, `day_of_week` (`0..6`), `open_time`, `close_time`, `is_closed`; `UniqueConstraint(salon, day_of_week)` |
| `salons` | `salon_photos` | `SalonPhoto` | `salon_id` FK, `image_url`, `uploaded_at` |
| `salons` | `services` | `Service` | `salon_id` FK, `category_id` FK (`PROTECT`), `gender_applicability` (`MEN`, `WOMEN`, `ALL`), `price`, `duration_minutes`, `is_active` |
| `salons` | `staff_profiles` | `StaffProfile` | `user_id` OneToOne UK, `salon_id` FK, `specialization`, `bio`, `avg_rating`, `is_active`, `joined_at` |
| `salons` | `staff_services` | `StaffService` | `staff_id` FK, `service_id` FK; `UniqueConstraint(staff, service)` |
| `salons` | `staff_portfolio_photos` | `StaffPortfolioPhoto` | `staff_id` FK, `image_url`, `caption` |
| `salons` | `staff_shifts` | `StaffShift` | `staff_id` FK, `day_of_week` (`0..6`), `start_time`, `end_time` |
| `salons` | `staff_time_off` | `StaffTimeOff` | `staff_id` FK, `start_datetime`, `end_datetime`, `type` (`BREAK`, `LUNCH`, `VACATION`, `DAY_OFF`), `reason` |
| `salons` | `favorites` | `Favorite` | `customer_id` FK, `salon_id` FK, `created_at`; `UniqueConstraint(customer, salon)` |
| `bookings` | `appointments` | `Appointment` | `customer_id`, `salon_id`, `staff_id` (nullable), `confirmation_code` (UK), `start_datetime`, `end_datetime`, `status` (`PENDING`, `CONFIRMED`, `IN_PROGRESS`, `COMPLETED`, `CANCELLED`, `NO_SHOW`), `any_staff_requested`, `total_duration_minutes`, `estimated_total_price` |
| `bookings` | `appointment_services` | `AppointmentService` | `appointment_id` FK, `service_id` FK, `price_at_booking`, `duration_at_booking` |
| `bookings` | `in_salon_payments` | `InSalonPayment` | `appointment_id` OneToOne UK, `amount`, `method` (`CASH`, `CARD_AT_POS`), `status` (`UNPAID`, `PAID`), `paid_at` nullable |
| `reviews` | `reviews` | `Review` | `appointment_id` OneToOne UK, `customer_id`, `salon_id`, `staff_id` (nullable), `rating` (`1..5`), `comment`, `created_at` |
| `reviews` | `review_photos` | `ReviewPhoto` | `review_id` FK, `image_url` |
| `notifications` | `notifications` | `Notification` | `user_id` FK, `appointment_id` FK nullable, `type` (`BOOKING_CONFIRMED`, `REMINDER`, `CANCELLED`, `STATUS_CHANGED`), `title`, `body`, `is_read`, `sent_at`; unique reminder constraint `(appointment, user, type="REMINDER")` |
| `moderation` | `audit_logs` | `AuditLog` | `actor_id` FK, `action`, `target_type`, `target_id`, `details` (`JSONField` / `JSONB`), `created_at` |

---

## Local Setup

### 1. Prerequisites

- Python 3.12+
- PostgreSQL 15+ (via Docker Compose or local PostgreSQL 15)

### 2. Start PostgreSQL 15

Using Docker Compose:

```bash
docker-compose up -d
```

Or ensure a local PostgreSQL 15 instance is running with database `bookmylook` matching your `DATABASE_URL`.

### 3. Configure Virtual Environment & Dependencies

macOS / Linux:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 4. Configure Environment Variables

Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

Environment variables read by the application:

| Variable | Default | Description |
|---|---|---|
| `DEBUG` | `False` (`True` in `.env.example`) | Enables Django debug mode, local `/media/` serving, and local Expo/LAN CORS regexes |
| `SECRET_KEY` | `django-insecure-dev-only-change-me` | Django cryptographic secret key (override in production) |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated allowed hostnames |
| `DATABASE_URL` | `postgres://postgres:postgres@127.0.0.1:5432/bookmylook` | PostgreSQL connection URI |
| `DB_CONN_MAX_AGE` | `60` | Persistent DB connection max age in seconds |
| `CORS_ALLOWED_ORIGINS` | Local Expo/web origins (`8081`, `19006`, `19000`, `3000`) | Comma-separated allowed CORS origins |
| `CORS_ALLOWED_ORIGIN_REGEXES` | `""` (dev fallback regexes when `DEBUG=True`) | Comma-separated CORS origin regex patterns |
| `CLOUDINARY_URL` | `""` | Optional Cloudinary URI (`cloudinary://...`); uses local `MEDIA_ROOT` when empty |
| `EXPO_ACCESS_TOKEN` | `""` | Optional Expo Push API bearer token |
| `ENABLE_REMINDER_SCHEDULER` | `False` | Enables in-process `APScheduler` 5-minute interval job in WSGI/ASGI or `runserver` worker |

### 5. Migrate, Seed Demo Data & Run

```bash
python manage.py migrate
python manage.py seed_data
python manage.py runserver
```

Optional 2-hour appointment reminder dispatch (for cron / manual execution when `ENABLE_REMINDER_SCHEDULER=False`):

```bash
python manage.py send_due_reminders
```

---

## TDD & Verification Commands

All tests run directly against PostgreSQL 15 (configured via `DATABASE_URL` / `.env`) so `SELECT ... FOR UPDATE` row locking and `JSONB` queries execute against real PostgreSQL behavior.

```bash
# Run full test suite with coverage gate (>= 80%)
pytest --cov=. --cov-fail-under=80 -v

# Lint with ruff
ruff check .

# Django system checks & migration drift check
python manage.py check
python manage.py makemigrations --check --dry-run

# Validate OpenAPI 3 schema with zero warnings
python manage.py spectacular --validate --fail-on-warn
```

---

## API Documentation & Endpoint Overview

- **Swagger UI:** `http://127.0.0.1:8000/api/docs/`
- **OpenAPI Schema (YAML):** `http://127.0.0.1:8000/api/schema/`
- **Django Admin (20 models):** `http://127.0.0.1:8000/admin/`

### Route Groups

- **Auth & Devices (`/api/auth/`):** `POST register/`, `POST login/`, `POST refresh/`, `GET/PATCH me/`, `POST/DELETE device-tokens/`
- **Public Discovery & Customer:**
  - `GET /api/categories/`
  - `GET /api/salons/` (`search`, `city`, `gender_type`, `category_id`, `min_rating`, `min_price`, `max_price`, `lat`, `lng`, `radius_km`)
  - `GET /api/salons/{salon_id}/`
  - `GET /api/salons/{salon_id}/slots/?date=YYYY-MM-DD&service_ids=1,2&staff_id=`
  - `GET /api/salons/{salon_id}/reviews/`
  - `GET/POST /api/favorites/`, `DELETE /api/favorites/{salon_id}/`
  - `GET/POST /api/appointments/`, `GET /api/appointments/{appointment_id}/`, `GET /api/appointments/{appointment_id}/voucher/`, `POST /api/appointments/{appointment_id}/reschedule/`, `POST /api/appointments/{appointment_id}/cancel/`
  - `POST /api/reviews/`
  - `GET /api/notifications/`, `PATCH /api/notifications/{notification_id}/read/`, `POST /api/notifications/read-all/`
- **Staff Portal (`/api/staff/`):** `GET schedule/?from=YYYY-MM-DD&to=YYYY-MM-DD`, `PATCH appointments/{appointment_id}/status/`, `PATCH appointments/{appointment_id}/payment/`, CRUD `shifts/`, `time-off/`, `portfolio-photos/`
- **Salon Owner Portal (`/api/owner/salons/`):** `GET/POST` collection & `GET/PATCH` detail, `PUT {salon_id}/operating-hours/`, `GET/POST/DELETE {salon_id}/photos/`, CRUD `{salon_id}/services/`, `{salon_id}/staff/`, `{salon_id}/staff/{staff_id}/shifts/`, `{salon_id}/staff/{staff_id}/time-off/`, `GET {salon_id}/analytics/?period=daily|monthly`
- **Admin Portal (`/api/admin/`):** `GET salons/`, `PATCH salons/{salon_id}/review/`, `GET users/`, `PATCH users/{user_id}/moderate/`, `GET audit-logs/`, CRUD `categories/`

---

## Expo React Native Handoff Notes

1. **`day_of_week` Convention:** `0 = Monday .. 6 = Sunday` (matches Python `date.weekday()`). Used consistently across `salon_operating_hours` and `staff_shifts`.
2. **Timezone (`Asia/Baku`):** All datetimes are stored in UTC (`TIMESTAMPTZ`), while operating hours, staff shifts, slot queries (`?date=YYYY-MM-DD`), and staff schedule filters (`?from=...&to=...`) are evaluated in `Asia/Baku`.
3. **JWT Payload & Auth:** Send `Authorization: Bearer <access>`. `POST /api/auth/login/` returns `{ access, refresh, user }`. Decoded JWT claims include:
   - `role`: `"ROLE_CUSTOMER"`, `"ROLE_STAFF"`, `"ROLE_OWNER"`, or `"ROLE_ADMIN"`
   - `user_id`: integer user ID
   - `full_name`: user's display name
   - Access tokens expire after **24 hours**; refresh tokens last **7 days** (`ROTATE_REFRESH_TOKENS = True`).
4. **Pay-at-Salon Only:** No online payment gateway is used. Booking creates an `in_salon_payments` record (`status = "UNPAID"`, initial `method = "CASH"`). Staff or salon owners settle payment in person via `PATCH /api/staff/appointments/{id}/payment/` with `method`: `"CASH"` or `"CARD_AT_POS"` and `status`: `"PAID"`.
5. **Reschedule / Cancel Cutoff & Slot Conflicts:** Customer reschedule and cancel requests return `400 Bad Request` if `start_datetime - now < 2 hours`. Concurrent booking conflicts return `409 Conflict`.
6. **Pagination:** List endpoints use `PageNumberPagination` with `PAGE_SIZE = 20`.

---

## Demo Accounts (`seed_data`)

Running `python manage.py seed_data` is idempotent and ensures 6 service categories, 4 `APPROVED` Baku salons (`MEN`, `WOMEN`, `UNISEX`) + 1 `PENDING` salon, operating hours, photos, services, staff profiles/shifts, sample bookings, reviews, notifications, and the 4 core demo accounts (all sharing password `Password123!`):

| Role | Email | Password | Name |
|---|---|---|---|
| `CUSTOMER` | `customer@bookmylook.az` | `Password123!` | Aysel Mammadova |
| `STAFF` | `staff@bookmylook.az` | `Password123!` | Rashad Aliyev |
| `OWNER` | `owner@bookmylook.az` | `Password123!` | Kamran Hasanov |
| `ADMIN` | `admin@bookmylook.az` | `Password123!` | Nigar Karimova |

*(Additional seeded stylist accounts: `staff.leyla@bookmylook.az`, `staff.tural@bookmylook.az`, `staff.sabina@bookmylook.az` with the same password.)*

---

## Deployment & CI

- **GitHub Actions (`.github/workflows/ci.yml`):** Runs on `push` and `pull_request` to `main` using `postgres:15` and Python 3.12 (`ruff check .`, `manage.py check`, `manage.py makemigrations --check --dry-run`, `manage.py spectacular --validate --fail-on-warn`, and `pytest --cov=. --cov-fail-under=80 -v`).
- **Render Blueprint (`render.yaml`):** Provisions a free-tier managed PostgreSQL 15 database and Python web service (`buildCommand` installs dependencies and runs `collectstatic --noinput`, and `startCommand` runs `migrate --noinput` before launching `gunicorn config.wsgi --bind 0.0.0.0:$PORT`).
- **Procfile (`Procfile`):** Defines `release: python manage.py migrate --noinput && python manage.py collectstatic --noinput` and `web: gunicorn config.wsgi --bind 0.0.0.0:$PORT` for PaaS deployments.
