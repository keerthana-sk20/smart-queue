# Smart Queue

A Django and MongoDB clinic appointment and queue application.

## Features

- Patient registration, sign-in, appointment booking, and cancellation
- Doctor daily queues with call, complete, and no-show actions
- Admin doctor-account and schedule setup
- Human-readable system status at `/status/` and JSON health API at `/api/health/`

## Local setup

1. Install Python 3.12 or newer and run MongoDB.
2. From the project root, create a virtual environment and install dependencies:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. Copy `.env.example` to `.env`, then set a private `DJANGO_SECRET_KEY` and the MongoDB connection settings. Do not commit `.env`.
4. Create the first admin account:

   ```powershell
   .\.venv\Scripts\python.exe .\backend\manage.py create_admin
   ```

   The command prompts for the admin email and password.
5. Start the server:

   ```powershell
   Set-Location backend
   ..\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
   ```

Open `http://127.0.0.1:8000/`. Patients can register; an admin can create doctor accounts and schedules.

The local MVP supports standalone MongoDB with compensating cleanup on booking-write failures. Production should use MongoDB Atlas or a replica set to enable transactions for booking consistency.

## Deploy to Render

The root `render.yaml` defines a free Python web service. In Render, create a
Blueprint from this GitHub repository and provide `MONGODB_URI` for a MongoDB
Atlas cluster (with network access configured for Render). Render generates a
private `DJANGO_SECRET_KEY` and sets the production host and HTTPS settings.
If the service already exists, sync the Blueprint after pulling changes so the
generated secret is applied. For a manually created web service, set
`DJANGO_SECRET_KEY` and `MONGODB_URI` in its Environment settings.

After the first successful deploy, open the service Shell and run
`python backend/manage.py create_admin` to create the first administrator.
