from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Avg
from django.utils import timezone

from accounts.models import User
from bookings.models import Appointment, AppointmentService, InSalonPayment
from notifications.models import Notification
from reviews.models import Review, ReviewPhoto
from salons.models import (
    Favorite,
    Salon,
    SalonOperatingHour,
    SalonPhoto,
    Service,
    ServiceCategory,
    StaffPortfolioPhoto,
    StaffProfile,
    StaffService,
    StaffShift,
)

BAKU_TZ = ZoneInfo("Asia/Baku")
DEMO_PASSWORD = "Password123!"


def _ensure_user(
    *,
    email: str,
    full_name: str,
    phone: str,
    role: str,
) -> User:
    user = User.objects.filter(email=email).first()
    if user is None:
        return User.objects.create_user(
            email=email,
            full_name=full_name,
            phone=phone,
            password=DEMO_PASSWORD,
            role=role,
            is_active=True,
        )
    return user


def _quantize_rating(raw_avg) -> Decimal:
    if raw_avg is None:
        return Decimal("0.00")
    dec = raw_avg if isinstance(raw_avg, Decimal) else Decimal(str(raw_avg))
    return dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _next_open_baku_date(base_date, offset_days: int):
    candidate = base_date + timedelta(days=offset_days)
    if candidate.weekday() == 6:
        candidate += timedelta(days=1 if offset_days >= 0 else -1)
    return candidate


def _ensure_appointment(
    *,
    confirmation_code: str,
    customer: User,
    salon: Salon,
    staff: StaffProfile,
    services: list[Service],
    start_dt: datetime,
    appt_status: str,
    payment_method: str,
    payment_status: str,
    customer_note: str = "",
) -> Appointment:
    total_duration = sum(s.duration_minutes for s in services)
    total_price = sum((s.price for s in services), Decimal("0.00"))
    end_dt = start_dt + timedelta(minutes=total_duration)

    appt, _ = Appointment.objects.get_or_create(
        confirmation_code=confirmation_code,
        defaults={
            "customer": customer,
            "salon": salon,
            "staff": staff,
            "start_datetime": start_dt,
            "end_datetime": end_dt,
            "status": appt_status,
            "any_staff_requested": False,
            "total_duration_minutes": total_duration,
            "estimated_total_price": total_price,
            "customer_note": customer_note,
        },
    )
    for svc in services:
        AppointmentService.objects.get_or_create(
            appointment=appt,
            service=svc,
            defaults={
                "price_at_booking": svc.price,
                "duration_at_booking": svc.duration_minutes,
            },
        )
    InSalonPayment.objects.get_or_create(
        appointment=appt,
        defaults={
            "amount": total_price,
            "method": payment_method,
            "status": payment_status,
            "paid_at": end_dt if payment_status == InSalonPayment.Status.PAID else None,
        },
    )
    return appt


class Command(BaseCommand):
    help = "Idempotently seed demo users, Baku salons, catalog, bookings, reviews & notifications."

    def handle(self, *args, **options):
        with transaction.atomic():
            self._seed_all()
        self.stdout.write(self.style.SUCCESS("BookMyLook demo seed data ensured successfully."))

    def _seed_all(self) -> None:
        now_utc = timezone.now()
        today_baku = now_utc.astimezone(BAKU_TZ).date()

        # 1. Demo accounts (4 core roles + 3 additional salon stylists)
        customer = _ensure_user(
            email="customer@bookmylook.az",
            full_name="Aysel Mammadova",
            phone="+994501112233",
            role=User.Role.CUSTOMER,
        )
        staff_main_user = _ensure_user(
            email="staff@bookmylook.az",
            full_name="Rashad Aliyev",
            phone="+994502223344",
            role=User.Role.STAFF,
        )
        owner = _ensure_user(
            email="owner@bookmylook.az",
            full_name="Kamran Hasanov",
            phone="+994503334455",
            role=User.Role.OWNER,
        )
        admin_user = _ensure_user(
            email="admin@bookmylook.az",
            full_name="Nigar Karimova",
            phone="+994504445566",
            role=User.Role.ADMIN,
        )
        staff_leyla_user = _ensure_user(
            email="staff.leyla@bookmylook.az",
            full_name="Leyla Rustamova",
            phone="+994505551101",
            role=User.Role.STAFF,
        )
        staff_tural_user = _ensure_user(
            email="staff.tural@bookmylook.az",
            full_name="Tural Gurbanov",
            phone="+994505551102",
            role=User.Role.STAFF,
        )
        staff_sabina_user = _ensure_user(
            email="staff.sabina@bookmylook.az",
            full_name="Sabina Babayeva",
            phone="+994505551103",
            role=User.Role.STAFF,
        )

        # 2. 6 Service Categories
        categories_spec = [
            ("Haircut & Styling", "Precision haircuts, fades, blowouts, and styling."),
            ("Beard & Shaving", "Beard sculpting, hot towel shaves, and grooming."),
            ("Hair Coloring", "Balayage, highlights, toning, and full color treatments."),
            ("Manicure & Pedicure", "Classic and gel nail care in-salon."),
            ("Facial & Skincare", "Deep cleansing, hydration, and facial therapy."),
            ("Makeup & Brows", "Event makeup, brow shaping, and lamination."),
        ]
        categories: dict[str, ServiceCategory] = {}
        for cat_name, cat_desc in categories_spec:
            cat, _ = ServiceCategory.objects.get_or_create(
                name=cat_name,
                defaults={"description": cat_desc, "is_active": True},
            )
            categories[cat_name] = cat

        # 3. 4 APPROVED Baku salons (MEN, WOMEN, UNISEX) + 1 PENDING salon
        salons_spec = [
            {
                "key": "caspian",
                "name": "Caspian Blade Barbershop",
                "description": "Classic & modern men's grooming in the heart of Fountain Square.",
                "gender_type": Salon.GenderType.MEN,
                "address": "Nizami St 45",
                "city": "Baku",
                "latitude": Decimal("40.371200"),
                "longitude": Decimal("49.836400"),
                "phone": "+994124901101",
                "email": "caspian@bookmylook.az",
                "tax_id": "BML-TAX-1001",
                "status": Salon.Status.APPROVED,
                "cover_photo_url": "https://images.bookmylook.az/salons/caspian-cover.jpg",
                "registration_certificate_url": "https://images.bookmylook.az/certs/caspian.pdf",
                "photos": [
                    "https://images.bookmylook.az/salons/caspian-1.jpg",
                    "https://images.bookmylook.az/salons/caspian-2.jpg",
                ],
                "services": [
                    (
                        "Haircut & Styling",
                        "Signature Fade & Cut",
                        Service.GenderApplicability.MEN,
                        Decimal("25.00"),
                        30,
                    ),
                    (
                        "Beard & Shaving",
                        "Hot Towel Beard Trim",
                        Service.GenderApplicability.MEN,
                        Decimal("18.00"),
                        30,
                    ),
                ],
            },
            {
                "key": "nargiz",
                "name": "Nargiz Beauty Atelier",
                "description": "Women's hair design, color studio, and nail bar near 28 May.",
                "gender_type": Salon.GenderType.WOMEN,
                "address": "28 May St 18",
                "city": "Baku",
                "latitude": Decimal("40.379800"),
                "longitude": Decimal("49.848700"),
                "phone": "+994124901102",
                "email": "nargiz@bookmylook.az",
                "tax_id": "BML-TAX-1002",
                "status": Salon.Status.APPROVED,
                "cover_photo_url": "https://images.bookmylook.az/salons/nargiz-cover.jpg",
                "registration_certificate_url": "https://images.bookmylook.az/certs/nargiz.pdf",
                "photos": [
                    "https://images.bookmylook.az/salons/nargiz-1.jpg",
                    "https://images.bookmylook.az/salons/nargiz-2.jpg",
                ],
                "services": [
                    (
                        "Haircut & Styling",
                        "Silk Blowout & Trim",
                        Service.GenderApplicability.WOMEN,
                        Decimal("40.00"),
                        45,
                    ),
                    (
                        "Hair Coloring",
                        "Balayage Gloss",
                        Service.GenderApplicability.WOMEN,
                        Decimal("120.00"),
                        90,
                    ),
                    (
                        "Manicure & Pedicure",
                        "Gel Manicure",
                        Service.GenderApplicability.WOMEN,
                        Decimal("35.00"),
                        45,
                    ),
                ],
            },
            {
                "key": "portbaku",
                "name": "Port Baku Hair & Spa",
                "description": "Full-service unisex hair & skincare lounge at Port Baku.",
                "gender_type": Salon.GenderType.UNISEX,
                "address": "Neftchilar Ave 153",
                "city": "Baku",
                "latitude": Decimal("40.376500"),
                "longitude": Decimal("49.860800"),
                "phone": "+994124901103",
                "email": "portbaku@bookmylook.az",
                "tax_id": "BML-TAX-1003",
                "status": Salon.Status.APPROVED,
                "cover_photo_url": "https://images.bookmylook.az/salons/portbaku-cover.jpg",
                "registration_certificate_url": "https://images.bookmylook.az/certs/portbaku.pdf",
                "photos": [
                    "https://images.bookmylook.az/salons/portbaku-1.jpg",
                    "https://images.bookmylook.az/salons/portbaku-2.jpg",
                ],
                "services": [
                    (
                        "Haircut & Styling",
                        "Executive Unisex Cut",
                        Service.GenderApplicability.ALL,
                        Decimal("45.00"),
                        45,
                    ),
                    (
                        "Facial & Skincare",
                        "Hydra Glow Facial",
                        Service.GenderApplicability.ALL,
                        Decimal("75.00"),
                        60,
                    ),
                ],
            },
            {
                "key": "oldcity",
                "name": "Icherisheher Grooming Lounge",
                "description": "Boutique unisex styling and brow artistry in Old City.",
                "gender_type": Salon.GenderType.UNISEX,
                "address": "Boyuk Gala St 12",
                "city": "Baku",
                "latitude": Decimal("40.366100"),
                "longitude": Decimal("49.835200"),
                "phone": "+994124901104",
                "email": "oldcity@bookmylook.az",
                "tax_id": "BML-TAX-1004",
                "status": Salon.Status.APPROVED,
                "cover_photo_url": "https://images.bookmylook.az/salons/oldcity-cover.jpg",
                "registration_certificate_url": "https://images.bookmylook.az/certs/oldcity.pdf",
                "photos": [
                    "https://images.bookmylook.az/salons/oldcity-1.jpg",
                ],
                "services": [
                    (
                        "Makeup & Brows",
                        "Brow Lamination & Shape",
                        Service.GenderApplicability.ALL,
                        Decimal("30.00"),
                        30,
                    ),
                    (
                        "Haircut & Styling",
                        "Classic Restyle",
                        Service.GenderApplicability.ALL,
                        Decimal("35.00"),
                        45,
                    ),
                ],
            },
            {
                "key": "ganjlik",
                "name": "Ganjlik Glow Studio",
                "description": "Newly onboarded studio awaiting admin verification.",
                "gender_type": Salon.GenderType.WOMEN,
                "address": "Ataturk Ave 30",
                "city": "Baku",
                "latitude": Decimal("40.400300"),
                "longitude": Decimal("49.852500"),
                "phone": "+994124901105",
                "email": "ganjlik@bookmylook.az",
                "tax_id": "BML-TAX-1005",
                "status": Salon.Status.PENDING,
                "cover_photo_url": "https://images.bookmylook.az/salons/ganjlik-cover.jpg",
                "registration_certificate_url": "https://images.bookmylook.az/certs/ganjlik.pdf",
                "photos": [],
                "services": [
                    (
                        "Makeup & Brows",
                        "Evening Makeup",
                        Service.GenderApplicability.WOMEN,
                        Decimal("80.00"),
                        60,
                    ),
                ],
            },
        ]

        salons_by_key: dict[str, Salon] = {}
        services_by_key: dict[str, list[Service]] = {}

        for spec in salons_spec:
            is_approved = spec["status"] == Salon.Status.APPROVED
            salon, _ = Salon.objects.get_or_create(
                tax_id=spec["tax_id"],
                defaults={
                    "owner": owner,
                    "reviewed_by": admin_user if is_approved else None,
                    "reviewed_at": now_utc if is_approved else None,
                    "name": spec["name"],
                    "description": spec["description"],
                    "gender_type": spec["gender_type"],
                    "address": spec["address"],
                    "city": spec["city"],
                    "latitude": spec["latitude"],
                    "longitude": spec["longitude"],
                    "phone": spec["phone"],
                    "email": spec["email"],
                    "registration_certificate_url": spec["registration_certificate_url"],
                    "cover_photo_url": spec["cover_photo_url"],
                    "status": spec["status"],
                },
            )
            salons_by_key[spec["key"]] = salon

            for dow in range(7):
                is_closed = dow == 6
                SalonOperatingHour.objects.get_or_create(
                    salon=salon,
                    day_of_week=dow,
                    defaults={
                        "open_time": time(0, 0) if is_closed else time(9, 0),
                        "close_time": time(0, 0) if is_closed else time(21, 0),
                        "is_closed": is_closed,
                    },
                )

            for photo_url in spec["photos"]:
                SalonPhoto.objects.get_or_create(salon=salon, image_url=photo_url)

            salon_svcs: list[Service] = []
            for cat_name, svc_name, gender_app, price, duration in spec["services"]:
                svc, _ = Service.objects.get_or_create(
                    salon=salon,
                    name=svc_name,
                    defaults={
                        "category": categories[cat_name],
                        "description": f"{svc_name} by {salon.name}",
                        "gender_applicability": gender_app,
                        "price": price,
                        "duration_minutes": duration,
                        "is_active": True,
                    },
                )
                salon_svcs.append(svc)
            services_by_key[spec["key"]] = salon_svcs

        # 4. Staff profiles, services, shifts, and portfolio photos
        staff_assignments = [
            (
                "caspian",
                staff_main_user,
                "Master Barber & Fade Specialist",
                "8 years experience in classic and modern cuts.",
                "https://images.bookmylook.az/portfolio/rashad-fade.jpg",
                "Skin fade & beard sculpting",
            ),
            (
                "nargiz",
                staff_leyla_user,
                "Senior Stylist & Nail Artist",
                "Coloring and gel care specialist.",
                "https://images.bookmylook.az/portfolio/leyla-balayage.jpg",
                "Warm caramel balayage",
            ),
            (
                "portbaku",
                staff_tural_user,
                "Lead Stylist & Esthetician",
                "Executive cuts and skincare treatments.",
                "https://images.bookmylook.az/portfolio/tural-cut.jpg",
                "Executive scissor cut",
            ),
            (
                "oldcity",
                staff_sabina_user,
                "Brow & Beauty Specialist",
                "Precision brow shaping and restyles.",
                "https://images.bookmylook.az/portfolio/sabina-brows.jpg",
                "Natural brow lamination",
            ),
        ]

        staff_by_salon_key: dict[str, StaffProfile] = {}
        for salon_key, s_user, spec_title, bio, port_url, caption in staff_assignments:
            salon = salons_by_key[salon_key]
            sp, _ = StaffProfile.objects.get_or_create(
                user=s_user,
                defaults={
                    "salon": salon,
                    "specialization": spec_title,
                    "bio": bio,
                    "is_active": True,
                },
            )
            staff_by_salon_key[salon_key] = sp

            for svc in services_by_key[salon_key]:
                StaffService.objects.get_or_create(staff=sp, service=svc)

            for dow in range(6):
                StaffShift.objects.get_or_create(
                    staff=sp,
                    day_of_week=dow,
                    start_time=time(9, 0),
                    end_time=time(20, 0),
                )

            StaffPortfolioPhoto.objects.get_or_create(
                staff=sp,
                image_url=port_url,
                defaults={"caption": caption},
            )

        # 5. Customer favorite
        Favorite.objects.get_or_create(customer=customer, salon=salons_by_key["caspian"])

        # 6. Sample completed & upcoming appointments + in_salon_payments
        past_day = _next_open_baku_date(today_baku, -3)
        future_day = _next_open_baku_date(today_baku, 2)

        appt_completed_1 = _ensure_appointment(
            confirmation_code="BML-SEED01",
            customer=customer,
            salon=salons_by_key["caspian"],
            staff=staff_by_salon_key["caspian"],
            services=services_by_key["caspian"],
            start_dt=datetime.combine(past_day, time(11, 0), tzinfo=BAKU_TZ),
            appt_status=Appointment.Status.COMPLETED,
            payment_method=InSalonPayment.Method.CASH,
            payment_status=InSalonPayment.Status.PAID,
            customer_note="Low skin fade please",
        )
        appt_completed_2 = _ensure_appointment(
            confirmation_code="BML-SEED02",
            customer=customer,
            salon=salons_by_key["nargiz"],
            staff=staff_by_salon_key["nargiz"],
            services=[services_by_key["nargiz"][0], services_by_key["nargiz"][2]],
            start_dt=datetime.combine(past_day, time(14, 0), tzinfo=BAKU_TZ),
            appt_status=Appointment.Status.COMPLETED,
            payment_method=InSalonPayment.Method.CARD_AT_POS,
            payment_status=InSalonPayment.Status.PAID,
        )
        appt_upcoming_1 = _ensure_appointment(
            confirmation_code="BML-SEED03",
            customer=customer,
            salon=salons_by_key["caspian"],
            staff=staff_by_salon_key["caspian"],
            services=[services_by_key["caspian"][0]],
            start_dt=datetime.combine(future_day, time(10, 0), tzinfo=BAKU_TZ),
            appt_status=Appointment.Status.CONFIRMED,
            payment_method=InSalonPayment.Method.CASH,
            payment_status=InSalonPayment.Status.UNPAID,
            customer_note="Looking forward to it",
        )
        _ensure_appointment(
            confirmation_code="BML-SEED04",
            customer=customer,
            salon=salons_by_key["portbaku"],
            staff=staff_by_salon_key["portbaku"],
            services=[services_by_key["portbaku"][0]],
            start_dt=datetime.combine(future_day, time(15, 0), tzinfo=BAKU_TZ),
            appt_status=Appointment.Status.CONFIRMED,
            payment_method=InSalonPayment.Method.CASH,
            payment_status=InSalonPayment.Status.UNPAID,
        )

        # 7. Verified reviews (+ ReviewPhoto) and avg_rating recalculation
        rev1, _ = Review.objects.get_or_create(
            appointment=appt_completed_1,
            defaults={
                "customer": customer,
                "salon": salons_by_key["caspian"],
                "staff": staff_by_salon_key["caspian"],
                "rating": 5,
                "comment": "Best fade in Baku! Clean tools and great atmosphere.",
            },
        )
        ReviewPhoto.objects.get_or_create(
            review=rev1,
            image_url="https://images.bookmylook.az/reviews/seed-rev1.jpg",
        )
        Review.objects.get_or_create(
            appointment=appt_completed_2,
            defaults={
                "customer": customer,
                "salon": salons_by_key["nargiz"],
                "staff": staff_by_salon_key["nargiz"],
                "rating": 4,
                "comment": "Lovely blowout and attentive stylists.",
            },
        )

        for salon_key in ("caspian", "nargiz"):
            salon = salons_by_key[salon_key]
            avg = _quantize_rating(
                Review.objects.filter(salon=salon).aggregate(avg=Avg("rating"))["avg"]
            )
            if salon.avg_rating != avg:
                salon.avg_rating = avg
                salon.save(update_fields=["avg_rating"])

            sp = staff_by_salon_key[salon_key]
            sp_avg = _quantize_rating(
                Review.objects.filter(staff=sp).aggregate(avg=Avg("rating"))["avg"]
            )
            if sp.avg_rating != sp_avg:
                sp.avg_rating = sp_avg
                sp.save(update_fields=["avg_rating"])

        # 8. Sample Notifications
        Notification.objects.get_or_create(
            user=customer,
            appointment=appt_upcoming_1,
            type=Notification.Type.BOOKING_CONFIRMED,
            defaults={
                "title": f"Booking Confirmed: {salons_by_key['caspian'].name}",
                "body": (
                    f"Your appointment {appt_upcoming_1.confirmation_code} "
                    f"at {salons_by_key['caspian'].name} is confirmed."
                ),
                "is_read": False,
            },
        )
        Notification.objects.get_or_create(
            user=staff_main_user,
            appointment=appt_upcoming_1,
            type=Notification.Type.BOOKING_CONFIRMED,
            defaults={
                "title": f"New Booking: {appt_upcoming_1.confirmation_code}",
                "body": f"{customer.full_name} booked an appointment.",
                "is_read": False,
            },
        )
        Notification.objects.get_or_create(
            user=customer,
            appointment=appt_completed_1,
            type=Notification.Type.STATUS_CHANGED,
            defaults={
                "title": f"Appointment Completed: {appt_completed_1.confirmation_code}",
                "body": "Thank you for visiting Caspian Blade Barbershop! Leave a review.",
                "is_read": True,
            },
        )
