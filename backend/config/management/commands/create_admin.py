from getpass import getpass
from datetime import datetime, timezone

from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from pymongo.errors import DuplicateKeyError

from config.services import ensure_indexes


class Command(BaseCommand):
    help = "Create the first Smart Queue administrator account."

    def handle(self, *args, **options):
        db = ensure_indexes()
        if db.users.count_documents({"role": "admin"}):
            raise CommandError("An administrator account already exists.")

        email = input("Admin email: ").strip().lower()
        try:
            validate_email(email)
        except ValidationError as error:
            raise CommandError("Enter a valid email address.") from error

        password = getpass("Admin password (at least 12 characters): ")
        confirmation = getpass("Confirm admin password: ")
        if len(password) < 12:
            raise CommandError("Admin password must be at least 12 characters.")
        if password != confirmation:
            raise CommandError("Passwords do not match.")

        try:
            db.users.insert_one(
                {
                    "email": email,
                    "password_hash": make_password(password),
                    "role": "admin",
                    "full_name": "Clinic Administrator",
                    "phone": None,
                    "is_active": True,
                    "created_at": datetime.now(timezone.utc),
                    "updated_at": datetime.now(timezone.utc),
                }
            )
        except DuplicateKeyError as error:
            raise CommandError("An account with that email already exists.") from error

        self.stdout.write(self.style.SUCCESS("Administrator account created."))
