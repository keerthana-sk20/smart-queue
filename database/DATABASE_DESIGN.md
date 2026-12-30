# MongoDB database design

The application uses MongoDB collections through PyMongo. Django's ORM, SQL
migrations, and Django's database-backed user model are not used.

## Collections

ObjectId references are application-enforced references; MongoDB does not add
foreign-key behavior for them. Password hashes and internal fields must never be
included in API responses.

### `users`

```javascript
{
  _id: ObjectId,
  email: "person@example.com", // trimmed and lower-cased
  password_hash: "Django password-hasher output",
  role: "patient", // patient | doctor | admin
  full_name: "Example Person",
  phone: "...", // optional
  is_active: true,
  created_at: ISODate,
  updated_at: ISODate
}
```

### `doctors`

```javascript
{
  _id: ObjectId,
  user_id: ObjectId, // users._id; the login identity
  specialty: "Cardiology",
  average_consultation_minutes: 15,
  timezone: "Asia/Kolkata",
  is_accepting_patients: true,
  created_at: ISODate,
  updated_at: ISODate
}
```

### `doctor_schedules`

```javascript
{
  _id: ObjectId,
  doctor_id: ObjectId,
  weekday: 1, // ISO weekday: Monday=1 through Sunday=7
  start_time: "09:00",
  end_time: "17:00",
  slot_length_minutes: 15,
  valid_from: "2026-01-01",
  valid_until: "2026-12-31", // optional
  is_active: true
}
```

Times are interpreted in the doctor's `timezone`; appointment instants are
stored in UTC. Schedule overlap and date validity are checked by the service
layer.

### `appointments`

```javascript
{
  _id: ObjectId,
  appointment_code: "opaque-unique-id",
  patient_id: ObjectId, // users._id
  doctor_id: ObjectId, // doctors._id
  scheduled_start_at: ISODate, // UTC instant
  queue_date: "2026-07-14", // clinic-local calendar date
  status: "confirmed",
  is_active_booking: true,
  reason: "...", // optional, access restricted
  created_at: ISODate,
  updated_at: ISODate,
  cancelled_at: null
}
```

Statuses are `confirmed`, `waiting`, `in_progress`, `completed`, `cancelled`,
and `no_show`. A status transition service maintains `is_active_booking`;
cancelled and completed appointments release their reserved time slot.

### `queue_tokens`

```javascript
{
  _id: ObjectId,
  appointment_id: ObjectId, // appointments._id
  doctor_id: ObjectId,
  queue_date: "2026-07-14",
  token_number: 12,
  state: "waiting", // waiting | serving | completed | cancelled | no_show
  issued_at: ISODate,
  called_at: null
}
```

The token number is a stable daily identifier. Live queue position is derived
from the active tokens and queue state, so serving or cancelling a patient
updates positions without renumbering already-issued tokens.

### `notifications`

```javascript
{
  _id: ObjectId,
  user_id: ObjectId,
  appointment_id: ObjectId, // optional
  type: "appointment_confirmed",
  message: "...",
  read_at: null,
  created_at: ISODate
}
```

### `queue_counters` (supporting collection)

```javascript
{
  _id: ObjectId,
  doctor_id: ObjectId,
  queue_date: "2026-07-14",
  next_token_number: 12,
  is_paused: false,
  current_token_id: ObjectId // optional
}
```

This supporting collection is needed to atomically allocate token numbers and
store per-doctor/day pause state. `find_one_and_update` with `$inc` allocates
numbers safely when multiple bookings arrive concurrently.

## Indexes

The application creates these indexes when accounts are initialized:

| Collection | Index | Purpose |
|---|---|---|
| `users` | `{ email: 1 }`, unique | One login per normalized email |
| `doctors` | `{ user_id: 1 }`, unique | One doctor profile per login |
| `doctor_schedules` | `{ doctor_id: 1, weekday: 1, start_time: 1, valid_from: 1 }`, unique | Avoid duplicate schedule rows |
| `appointments` | `{ appointment_code: 1 }`, unique | Public appointment lookup |
| `appointments` | `{ doctor_id: 1, scheduled_start_at: 1 }`, unique, partial filter `{ is_active_booking: true }` | Prevent two active reservations for a doctor time slot |
| `appointments` | `{ patient_id: 1, created_at: -1 }` | Patient history |
| `appointments` | `{ doctor_id: 1, queue_date: 1, status: 1 }` | Doctor's daily appointment list |
| `queue_tokens` | `{ appointment_id: 1 }`, unique | At most one token per appointment |
| `queue_tokens` | `{ doctor_id: 1, queue_date: 1, token_number: 1 }`, unique | Unique daily token per doctor |
| `queue_tokens` | `{ doctor_id: 1, queue_date: 1, state: 1, token_number: 1 }` | Find the next waiting token |
| `queue_counters` | `{ doctor_id: 1, queue_date: 1 }`, unique | One atomic counter per daily queue |
| `notifications` | `{ user_id:  1, created_at: -1 }` | User notification feed |
| `notifications` | `{ user_id: 1, read_at: 1 }` | Unread notification lookup |

MongoDB collection validators will enforce required fields, BSON types, enum
values, and positive consultation/token durations. Application service functions additionally validate cross-document rules,
schedule bounds, ownership, and status transitions.

## Consistency and privacy rules

- The current local development database is standalone MongoDB. The MVP uses
  unique indexes and compensating cleanup when one of the booking writes fails;
  that cannot recover from a process or machine failure between writes.
  Production must use MongoDB Atlas or a local replica set and transact the
  appointment, counter, and queue-token writes together.
- The unique partial appointment index is the final defense against concurrent
  double-booking; the web form reports duplicate-key conflicts to the patient.
- Signed session cookies contain only the user id. Each protected request looks
  up the active account and checks its role and object ownership in MongoDB.
- Patients can see only their own appointments and notifications. Doctor
  access is scoped to that doctor's appointments; admin access is role-checked.
- Store UTC instants; use the clinic timezone only to calculate schedule days
  and display local times.

## Application account setup

Patients can create their own accounts at `/register/`. Doctor accounts are
created by an authenticated administrator. Create the first administrator from
the backend directory with `python manage.py create_admin`; the command prompts
for an email and a password without echoing the password.
