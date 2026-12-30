import secrets
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from config.mongodb import get_mongo_database


def ensure_indexes():
    db = get_mongo_database()
    db.users.create_index("email", unique=True)
    db.doctors.create_index("user_id", unique=True)
    db.doctor_schedules.create_index(
        [("doctor_id", 1), ("weekday", 1), ("start_time", 1), ("valid_from", 1)],
        unique=True,
    )
    db.appointments.create_index("appointment_code", unique=True)
    db.appointments.create_index(
        [("doctor_id", 1), ("scheduled_start_at", 1)],
        unique=True,
        partialFilterExpression={"is_active_booking": True},
    )
    db.appointments.create_index([("patient_id", 1), ("created_at", -1)])
    db.appointments.create_index([("doctor_id", 1), ("queue_date", 1), ("status", 1)])
    db.queue_tokens.create_index("appointment_id", unique=True)
    db.queue_tokens.create_index(
        [("doctor_id", 1), ("queue_date", 1), ("token_number", 1)],
        unique=True,
    )
    db.queue_tokens.create_index(
        [("doctor_id", 1), ("queue_date", 1), ("state", 1), ("token_number", 1)]
    )
    db.queue_counters.create_index(
        [("doctor_id", 1), ("queue_date", 1)],
        unique=True,
    )
    db.notifications.create_index([("user_id", 1), ("created_at", -1)])
    db.notifications.create_index([("user_id", 1), ("read_at", 1)])
    return db


def book_appointment(patient, doctor_id, appointment_date, appointment_time, reason):
    db = ensure_indexes()
    doctor = db.doctors.find_one(
        {"_id": ObjectId(doctor_id), "is_accepting_patients": True}
    )
    if doctor is None:
        raise ValueError("That doctor is not accepting appointments.")

    user = db.users.find_one({"_id": doctor["user_id"], "is_active": True})
    if user is None:
        raise ValueError("That doctor account is unavailable.")

    appointment_day = datetime.strptime(appointment_date, "%Y-%m-%d").date()
    requested_time = datetime.strptime(appointment_time, "%H:%M").time()
    local_zone = ZoneInfo(doctor.get("timezone", "UTC"))
    local_start = datetime.combine(appointment_day, requested_time, tzinfo=local_zone)
    if local_start <= datetime.now(local_zone):
        raise ValueError("Choose a future appointment time.")

    schedule = db.doctor_schedules.find_one(
        {
            "doctor_id": doctor["_id"],
            "weekday": appointment_day.isoweekday(),
            "is_active": True,
            "valid_from": {"$lte": appointment_date},
            "$or": [
                {"valid_until": None},
                {"valid_until": {"$exists": False}},
                {"valid_until": {"$gte": appointment_date}},
            ],
        }
    )
    if schedule is None:
        raise ValueError("The doctor is not scheduled on that date.")

    start_time = time.fromisoformat(schedule["start_time"])
    end_time = time.fromisoformat(schedule["end_time"])
    slot_length = int(schedule["slot_length_minutes"])
    requested_minutes = requested_time.hour * 60 + requested_time.minute
    schedule_start = start_time.hour * 60 + start_time.minute
    schedule_end = end_time.hour * 60 + end_time.minute
    if (
        requested_minutes < schedule_start
        or requested_minutes >= schedule_end
        or (requested_minutes - schedule_start) % slot_length
    ):
        raise ValueError("Choose one of the doctor's scheduled appointment times.")

    utc_start = local_start.astimezone(timezone.utc)
    queue_date = appointment_day.isoformat()
    counter_key = {"doctor_id": doctor["_id"], "queue_date": queue_date}
    try:
        counter = db.queue_counters.find_one_and_update(
            counter_key,
            {"$inc": {"next_token_number": 1}, "$setOnInsert": {"is_paused": False}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError:
        counter = db.queue_counters.find_one_and_update(
            counter_key,
            {"$inc": {"next_token_number": 1}},
            return_document=ReturnDocument.AFTER,
        )
    now = datetime.now(timezone.utc)
    appointment_id = ObjectId()
    appointment = {
        "_id": appointment_id,
        "appointment_code": secrets.token_urlsafe(16),
        "patient_id": patient["_id"],
        "doctor_id": doctor["_id"],
        "scheduled_start_at": utc_start,
        "queue_date": queue_date,
        "status": "confirmed",
        "is_active_booking": True,
        "reason": reason.strip()[:500],
        "created_at": now,
        "updated_at": now,
        "cancelled_at": None,
    }

    try:
        db.appointments.insert_one(appointment)
        db.queue_tokens.insert_one(
            {
                "appointment_id": appointment_id,
                "doctor_id": doctor["_id"],
                "queue_date": queue_date,
                "token_number": counter["next_token_number"],
                "state": "waiting",
                "issued_at": now,
                "called_at": None,
            }
        )
    except PyMongoError:
        db.queue_tokens.delete_one({"appointment_id": appointment_id})
        db.appointments.delete_one({"_id": appointment_id})
        raise

    return appointment
