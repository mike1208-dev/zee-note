"""
Each person's password: kept only as an argon2 hash, never as text. Also a command to set one without a link, for this
computer or the first owner of a new database:

    python -m api.passwords dan@zeenote.ai
"""

import functools
import getpass
import hashlib
import sys
import threading

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

SHORTEST, LONGEST = 10, 200
COMMON = ("password", "zeenote", "changeme", "qwerty", "123456")
HASHER = PasswordHasher()
# Each check takes 64 MiB, and anyone can ask for one, made-up emails too. Render's instance has 512 MB, so no more than
# two run at once: the others wait their turn, which only makes sign-in slower when many come at once
AT_ONCE = threading.BoundedSemaphore(2)
# Checked when the email has no password, so a wrong email takes as long as a wrong password and shows nothing
NO_ONE = HASHER.hash("no one has this password")


def problem(password: str) -> str:
    """
    Why this can't be a password, or "" when it can. Long but guessable ones too, such as "passwordpassword".
    """
    if len(password) < SHORTEST:
        return f"Use {SHORTEST} characters or more."
    if len(password) > LONGEST:
        return f"Use {LONGEST} characters or fewer."
    if any(word in password.lower() for word in COMMON):
        return "Leave out common words such as password or 123456."
    return ""


def hashed(password: str) -> str:
    with AT_ONCE:
        return HASHER.hash(password)


def matches(password_hash: str | None, password: str) -> bool:
    try:
        with AT_ONCE:
            return HASHER.verify(password_hash or NO_ONE, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


@functools.lru_cache(maxsize=1)
def admin_hash(password: str) -> str:
    """
    The admin's password from the host, hashed once, so checking it takes as long as checking anyone else's.
    """
    return hashed(password)


def token_hash(token: str) -> str:
    """
    What is kept of a link's secret. It's long and random, so a fast hash is enough, and it can be looked up.
    """
    return hashlib.sha256(token.encode()).hexdigest()


def main(email: str) -> None:
    from dotenv import load_dotenv

    load_dotenv()
    from api import db

    password = getpass.getpass(f"New password for {email}: ")
    if found := problem(password):
        sys.exit(found)
    if getpass.getpass("Again: ") != password:
        sys.exit("The two passwords are different.")
    db.setup()
    with db.connect() as conn:
        if not conn.execute("update users set password_hash = %s where email = %s and not admin", (hashed(password), email.strip().lower())).rowcount:
            sys.exit(f"No one with the email {email} uses ZeeNote. (The admin uses ZEENOTE_ADMIN_PASSWORD.)")
        # as from a link: signed out everywhere, and an older link can't change it again
        for table in ("sessions", "login_failures"):
            conn.execute(f"delete from {table} where email = %s", (email.strip().lower(),))
        conn.execute("delete from password_links where email = %s and used_at is null", (email.strip().lower(),))
    print(f"Done. {email} signs in with this password now.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m api.passwords <email>")
    main(sys.argv[1])
