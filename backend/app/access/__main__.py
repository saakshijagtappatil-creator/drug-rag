"""Creates the two demo users: `make users`. You type the passwords, and nobody else sees them."""

import sys
from getpass import getpass

from sqlalchemy.exc import IntegrityError

from app.access.roles import Role
from app.access.users import MIN_PASSWORD, save_user
from app.db.session import get_engine

DEMO_USERS = (("visitor", Role.PUBLIC, None), ("pharmacist", Role.PHARMACIST, "EMP-1001"))


def main() -> None:
    print(f"Choose a password of at least {MIN_PASSWORD} characters for each demo user.")
    print("Nothing shows while you type. A user that exists gets the new password.")
    for name, role, employee_id in DEMO_USERS:
        password = _new_password(name)
        try:
            save_user(get_engine(), name, role, password, employee_id)
        except IntegrityError:
            sys.exit(f"Another user already has the employee ID {employee_id}.")
        with_id = f", employee ID {employee_id}" if employee_id else ""
        print(f"Saved: {name}{with_id}")


def _new_password(name: str) -> str:
    while True:
        password = getpass(f"\nPassword for {name}: ")
        if len(password) < MIN_PASSWORD:
            print(f"That is too short. Use at least {MIN_PASSWORD} characters.")
        elif password != getpass("The same password again: "):
            print("Those were not the same. Try again.")
        else:
            return password


if __name__ == "__main__":
    main()
