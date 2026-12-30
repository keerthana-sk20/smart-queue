from datetime import date, datetime, time, timezone
from functools import wraps
import logging
from zoneinfo import ZoneInfo

from bson import ObjectId
from bson.errors import InvalidId
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST
from pymongo.errors import DuplicateKeyError, PyMongoError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from config.mongodb import get_mongo_database
from config.services import book_appointment, ensure_indexes

logger = logging.getLogger(__name__)

ROLE_PATHS = {
    "patient": "patient-dashboard",
    "doctor": "doctor-dashboard",
    "admin": "admin-dashboard",
}


def current_user(request):
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    try:
        object_id = ObjectId(user_id)
    except (InvalidId, TypeError):
        request.session.flush()
        return None
    user = get_mongo_database().users.find_one({"_id": object_id, "is_active": True})
    if user is None:
        request.session.flush()
    return user


def role_required(role):
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            user = current_user(request)
            if user is None:
                return redirect(f"{reverse('login')}?next={request.path}")
            if user.get("role") != role:
                return HttpResponseForbidden("This page is not available for your account.")
            return view(request, user, *args, **kwargs)

        return wrapped

    return decorator


def dashboard_redirect(user):
    route_name = ROLE_PATHS.get(user.get("role"))
    return redirect(route_name or "home")


@require_http_methods(["GET"])
def home(request):
    user = current_user(request)
    if user:
        return dashboard_redirect(user)
    return render(request, "home.html")


@require_http_methods(["GET"])
def status_page(request):
    try:
        get_mongo_database().command("ping")
    except PyMongoError:
        logger.exception("MongoDB status page check failed.")
        return render(
            request,
            "status.html",
            {"connected": False},
            status=503,
        )
    return render(request, "status.html", {"connected": True})


@require_http_methods(["GET", "POST"])
def register(request):
    if current_user(request):
        return dashboard_redirect(current_user(request))

    error = ""
    if request.method == "POST":
        name = request.POST.get("full_name", "").strip()
        email = request.POST.get("email", "").strip().lower()
        password = request.POST.get("password", "")
        confirmation = request.POST.get("confirm_password", "")
        try:
            validate_email(email)
        except ValidationError:
            error = "Enter a valid email address."
        if not error and (not name or len(name) > 120):
            error = "Enter your name (up to 120 characters)."
        if not error and len(password) < 8:
            error = "Password must be at least 8 characters."
        if not error and password != confirmation:
            error = "The passwords do not match."
        if not error:
            db = ensure_indexes()
            now = datetime.now(timezone.utc)
            try:
                result = db.users.insert_one(
                    {
                        "email": email,
                        "password_hash": make_password(password),
                        "role": "patient",
                        "full_name": name,
                        "phone": request.POST.get("phone", "").strip()[:40] or None,
                        "is_active": True,
                        "created_at": now,
                        "updated_at": now,
                    }
                )
            except DuplicateKeyError:
                error = "An account with that email already exists."
            else:
                request.session.flush()
                request.session["user_id"] = str(result.inserted_id)
                return redirect("patient-dashboard")

    return render(request, "auth.html", {"mode": "register", "error": error})


@require_http_methods(["GET", "POST"])
def login(request):
    if current_user(request):
        return dashboard_redirect(current_user(request))

    error = ""
    if request.method == "POST":
        email = request.POST.get("email", "").strip().lower()
        password = request.POST.get("password", "")
        user = get_mongo_database().users.find_one({"email": email, "is_active": True})
        if user is None or not check_password(password, user.get("password_hash", "")):
            error = "Email or password is incorrect."
        else:
            request.session.flush()
            request.session["user_id"] = str(user["_id"])
            return dashboard_redirect(user)
    return render(request, "auth.html", {"mode": "login", "error": error})


@require_POST
def logout(request):
    request.session.flush()
    return redirect("home")


@role_required("patient")
@require_http_methods(["GET", "POST"])
def patient_dashboard(request, user):
    db = get_mongo_database()
    error = ""
    notice = ""
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "book":
            doctor_id = request.POST.get("doctor_id", "")
            try:
                ObjectId(doctor_id)
                appointment = book_appointment(
                    user,
                    doctor_id,
                    request.POST.get("date", ""),
                    request.POST.get("time", ""),
                    request.POST.get("reason", ""),
                )
            except (InvalidId, TypeError, ValueError):
                error = "Choose a valid doctor, date, and appointment time."
            except DuplicateKeyError:
                error = "That appointment time was just booked. Please choose another time."
            else:
                notice = (
                    "Appointment booked. Your queue token is being prepared."
                )
                token = db.queue_tokens.find_one(
                    {"appointment_id": appointment["_id"]}
                )
                if token:
                    notice = f"Appointment booked. Your queue token is #{token['token_number']}."
        elif action == "cancel":
            try:
                appointment_id = ObjectId(request.POST.get("appointment_id", ""))
            except (InvalidId, TypeError):
                error = "That appointment could not be found."
            else:
                result = db.appointments.update_one(
                    {
                        "_id": appointment_id,
                        "patient_id": user["_id"],
                        "is_active_booking": True,
                        "status": {"$in": ["confirmed", "waiting"]},
                    },
                    {
                        "$set": {
                            "status": "cancelled",
                            "is_active_booking": False,
                            "cancelled_at": datetime.now(timezone.utc),
                            "updated_at": datetime.now(timezone.utc),
                        }
                    },
                )
                if result.modified_count:
                    db.queue_tokens.update_one(
                        {"appointment_id": appointment_id, "state": "waiting"},
                        {"$set": {"state": "cancelled"}},
                    )
                    notice = "Appointment cancelled."
                else:
                    error = "That appointment cannot be cancelled."

    doctors = list(db.doctors.find({"is_accepting_patients": True}))
    doctor_cards = []
    for doctor in doctors:
        doctor_user = db.users.find_one(
            {"_id": doctor["user_id"], "is_active": True},
            {"full_name": 1},
        )
        if doctor_user:
            doctor_cards.append(
                {
                    "id": str(doctor["_id"]),
                    "name": doctor_user.get("full_name", "Doctor"),
                    "specialty": doctor.get("specialty", "General practice"),
                    "duration": doctor.get("average_consultation_minutes", 15),
                    "timezone": doctor.get("timezone", "UTC"),
                    "schedule": list(
                        db.doctor_schedules.find(
                            {"doctor_id": doctor["_id"], "is_active": True}
                        ).sort("weekday", 1)
                    ),
                }
            )

    appointments = list(
        db.appointments.find({"patient_id": user["_id"]}).sort(
            "scheduled_start_at", -1
        )
    )
    appointment_rows = []
    for appointment in appointments:
        doctor = db.doctors.find_one({"_id": appointment["doctor_id"]})
        doctor_user = (
            db.users.find_one({"_id": doctor["user_id"]}, {"full_name": 1})
            if doctor
            else None
        )
        token = db.queue_tokens.find_one(
            {"appointment_id": appointment["_id"]}, {"token_number": 1, "state": 1}
        )
        scheduled_start = appointment["scheduled_start_at"]
        if scheduled_start.tzinfo is None:
            scheduled_start = scheduled_start.replace(tzinfo=timezone.utc)
        doctor_timezone = ZoneInfo(doctor.get("timezone", "UTC")) if doctor else ZoneInfo("UTC")
        appointment_rows.append(
            {
                **appointment,
                "local_time": scheduled_start.astimezone(doctor_timezone).strftime(
                    "%a, %b %d, %Y at %I:%M %p"
                ),
                "doctor_name": doctor_user.get("full_name", "Doctor")
                if doctor_user
                else "Doctor",
                "token": token,
            }
        )

    return render(
        request,
        "dashboard.html",
        {
            "role": "patient",
            "user": user,
            "doctors": doctor_cards,
            "appointments": appointment_rows,
            "error": error,
            "notice": notice,
            "today": date.today().isoformat(),
        },
    )


@role_required("doctor")
@require_http_methods(["GET", "POST"])
def doctor_dashboard(request, user):
    db = get_mongo_database()
    doctor = db.doctors.find_one({"user_id": user["_id"]})
    if doctor is None:
        return render(
            request,
            "dashboard.html",
            {
                "role": "doctor",
                "user": user,
                "error": "Your doctor profile has not been configured. Contact the clinic administrator.",
            },
        )

    error = ""
    notice = ""
    local_today = datetime.now(ZoneInfo(doctor.get("timezone", "UTC"))).date()
    queue_date = local_today.isoformat()

    if request.method == "POST":
        try:
            token_id = ObjectId(request.POST.get("token_id", ""))
        except (InvalidId, TypeError):
            token_id = None
        token = (
            db.queue_tokens.find_one(
                {"_id": token_id, "doctor_id": doctor["_id"], "queue_date": queue_date}
            )
            if token_id
            else None
        )
        if token is None:
            error = "Queue entry not found."
        else:
            action = request.POST.get("action")
            transitions = {
                ("waiting", "call"): ("serving", "in_progress"),
                ("serving", "complete"): ("completed", "completed"),
                ("waiting", "no_show"): ("no_show", "no_show"),
            }
            transition = transitions.get((token["state"], action))
            if transition is None:
                error = "That queue status change is not allowed."
            else:
                token_state, appointment_status = transition
                now = datetime.now(timezone.utc)
                changed = db.queue_tokens.update_one(
                    {"_id": token["_id"], "state": token["state"]},
                    {
                        "$set": {
                            "state": token_state,
                            **({"called_at": now} if action == "call" else {}),
                        }
                    },
                )
                if changed.modified_count != 1:
                    error = "The queue entry changed. Refresh and try again."
                else:
                    db.appointments.update_one(
                        {"_id": token["appointment_id"], "doctor_id": doctor["_id"]},
                        {
                            "$set": {
                                "status": appointment_status,
                                "is_active_booking": appointment_status
                                not in {"completed", "no_show"},
                                "updated_at": now,
                            }
                        },
                    )
                    notice = "Queue updated."

    tokens = list(
        db.queue_tokens.find(
            {"doctor_id": doctor["_id"], "queue_date": queue_date}
        ).sort("token_number", 1)
    )
    queue_rows = []
    for token in tokens:
        appointment = db.appointments.find_one({"_id": token["appointment_id"]})
        patient = (
            db.users.find_one(
                {"_id": appointment["patient_id"]},
                {"full_name": 1, "phone": 1},
            )
            if appointment
            else None
        )
        if appointment:
            scheduled_start = appointment["scheduled_start_at"]
            if scheduled_start.tzinfo is None:
                scheduled_start = scheduled_start.replace(tzinfo=timezone.utc)
            queue_rows.append(
                {
                    "token": token,
                    "appointment": appointment,
                    "local_time": scheduled_start.astimezone(
                        ZoneInfo(doctor.get("timezone", "UTC"))
                    ).strftime("%I:%M %p"),
                    "patient": patient or {},
                }
            )

    return render(
        request,
        "dashboard.html",
        {
            "role": "doctor",
            "user": user,
            "doctor": doctor,
            "queue_rows": queue_rows,
            "queue_date": queue_date,
            "error": error,
            "notice": notice,
        },
    )


@role_required("admin")
@require_http_methods(["GET", "POST"])
def admin_dashboard(request, user):
    db = get_mongo_database()
    error = ""
    notice = ""
    if request.method == "POST":
        email = request.POST.get("email", "").strip().lower()
        full_name = request.POST.get("full_name", "").strip()
        password = request.POST.get("password", "")
        specialty = request.POST.get("specialty", "").strip()[:100]
        try:
            validate_email(email)
        except ValidationError:
            error = "Enter a valid doctor email."
        try:
            weekday = int(request.POST.get("weekday", ""))
            slot_length = int(request.POST.get("slot_length_minutes", ""))
            start_time = time.fromisoformat(request.POST.get("start_time", ""))
            end_time = time.fromisoformat(request.POST.get("end_time", ""))
        except (TypeError, ValueError):
            weekday = 0
            slot_length = 0
            start_time = time(0, 0)
            end_time = time(0, 0)
            error = error or "Enter a valid schedule."
        if not error and (not full_name or len(full_name) > 120):
            error = "Enter the doctor's name (up to 120 characters)."
        if not error and len(password) < 8:
            error = "Doctor password must be at least 8 characters."
        if not error and (not specialty or weekday not in range(1, 8)):
            error = "Enter a specialty and choose a weekday."
        if not error and (
            end_time <= start_time
            or slot_length <= 0
            or slot_length > 240
            or (
                (end_time.hour * 60 + end_time.minute)
                - (start_time.hour * 60 + start_time.minute)
            )
            % slot_length
        ):
            error = "Schedule times and slot length are invalid."

        if not error:
            db = ensure_indexes()
            now = datetime.now(timezone.utc)
            try:
                created_user = db.users.insert_one(
                    {
                        "email": email,
                        "password_hash": make_password(password),
                        "role": "doctor",
                        "full_name": full_name,
                        "phone": None,
                        "is_active": True,
                        "created_at": now,
                        "updated_at": now,
                    }
                )
            except DuplicateKeyError:
                error = "An account with that email already exists."
            else:
                doctor_id = ObjectId()
                try:
                    db.doctors.insert_one(
                        {
                            "_id": doctor_id,
                            "user_id": created_user.inserted_id,
                            "specialty": specialty,
                            "average_consultation_minutes": slot_length,
                            "timezone": request.POST.get("timezone", "Asia/Kolkata"),
                            "is_accepting_patients": True,
                            "created_at": now,
                            "updated_at": now,
                        }
                    )
                    db.doctor_schedules.insert_one(
                        {
                            "doctor_id": doctor_id,
                            "weekday": weekday,
                            "start_time": start_time.strftime("%H:%M"),
                            "end_time": end_time.strftime("%H:%M"),
                            "slot_length_minutes": slot_length,
                            "valid_from": date.today().isoformat(),
                            "is_active": True,
                        }
                    )
                except PyMongoError:
                    db.doctors.delete_one({"_id": doctor_id})
                    db.doctor_schedules.delete_one({"doctor_id": doctor_id})
                    db.users.delete_one({"_id": created_user.inserted_id})
                    raise
                notice = "Doctor account and schedule created."

    users = list(
        db.users.find({}, {"email": 1, "full_name": 1, "role": 1, "is_active": 1})
        .sort("created_at", -1)
        .limit(100)
    )
    doctor_profiles = list(db.doctors.find({}))
    doctor_by_user = {str(item["user_id"]): item for item in doctor_profiles}
    for account in users:
        account["doctor"] = doctor_by_user.get(str(account["_id"]))

    return render(
        request,
        "dashboard.html",
        {
            "role": "admin",
            "user": user,
            "users": users,
            "user_count": db.users.count_documents({}),
            "doctor_count": db.doctors.count_documents({}),
            "appointment_count": db.appointments.count_documents({}),
            "error": error,
            "notice": notice,
        },
    )


class DatabaseHealthView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        try:
            get_mongo_database().command("ping")
        except PyMongoError:
            return Response(
                {"status": "unavailable", "database": "unreachable"},
                status=503,
            )

        return Response({"status": "ok", "database": "connected"})
