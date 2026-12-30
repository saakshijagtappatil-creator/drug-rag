"""Ask questions in the terminal: `make ask`."""

import sys
from getpass import getpass
from uuid import UUID

from app.access.activity import Action, record
from app.access.assistant import Assistant, Busy, NotFound
from app.access.build import build_assistant
from app.access.users import Logins, TooManyTries, User
from app.agent.message import show
from app.answers.gateway import ModelError
from app.db.session import get_engine


def log_in() -> User:
    engine = get_engine()
    logins = Logins(engine)
    while True:
        name = input("Name: ")
        password = getpass("Password (nothing shows while you type): ")
        employee_id = input("Employee ID (pharmacists only, or press Enter): ")
        try:
            user = logins.check(name, password, employee_id)
        except TooManyTries:
            sys.exit("Too many failed logins. Try again in 15 minutes.")
        record(engine, Action.LOGIN if user else Action.LOGIN_FAILED, user.id if user else None)
        if user:
            return user
        print("The login details are wrong. Try again.\n")


def chat(assistant: Assistant, user: User) -> None:
    conversation: UUID | None = None
    while question := input("\nQuestion: ").strip():
        if question.casefold() == "new":
            conversation = None
            print("Started a new conversation.")
        elif question.casefold() == "last":
            saved = assistant.conversations(user)
            if saved:
                conversation = saved[0].id
                for message in assistant.open(user, conversation):
                    print(f"\nQuestion: {message.question}\n\n{show(message)}")
            else:
                print("You have no saved conversation.")
        else:
            try:
                conversation, message = assistant.ask(user, question, conversation)
                print(f"\n{show(message)}")
            except NotFound:
                conversation = None
                print("This conversation can't be continued. Ask again to start a new one.")
            except (ModelError, Busy) as error:
                print(error)


def main() -> None:
    try:
        user = log_in()
        assistant = build_assistant()
        print(
            f"\nHello {user.name}. You can ask follow-up questions.\n"
            'Type "new" to start over, or "last" to continue your last conversation.\n'
            "The first answer takes longer, because the models load. An empty line stops."
        )
        chat(assistant, user)
    except (ModelError, ValueError) as error:
        sys.exit(str(error))
    except (EOFError, KeyboardInterrupt):
        print()


if __name__ == "__main__":
    main()
