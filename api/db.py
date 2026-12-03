"""
The ZeeNote database: people, teams, each team's template and rules, each person's report settings, saved reports and sign-ins. Postgres: the team's
hosted one (Supabase), or one on this computer, as DATABASE_URL in .env says. The tables come from the numbered SQL files in api/migrations/, and the
sample companies are added the first time.
"""

import os
from dataclasses import asdict
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from checker.store import YamlStore
from checker.writer import GREETING, Layout

DATABASE_URL = os.getenv("DATABASE_URL") or ""
MIGRATIONS = Path(__file__).resolve().parent / "migrations"
# The first version has no real sign-in: every account uses this password, from .env. There is no default, because the
# README lists the sample emails: the API doesn't start without one (see password_problem)
FAKE_PASSWORD = os.getenv("ZEENOTE_PASSWORD") or ""
SHORTEST_PASSWORD = 10
# The ZeeNote admin sees every company, so not with the password every company's people share: with this one only
ADMIN_PASSWORD = os.getenv("ZEENOTE_ADMIN_PASSWORD") or ""

# name: (email, owner, admin, company). In ZeeSpires, Illia manages three teams and Mike works in two of them; the Support
# Team has its own manager. Northwind is a second, small company, to show that companies don't see each other
USERS = {
    "Dan": ("dan@zeenote.ai", True, False, "ZeeSpires"),
    "Illia": ("illia@zeenote.ai", False, False, "ZeeSpires"),
    "Mike": ("mike@zeenote.ai", False, False, "ZeeSpires"),
    "Lina": ("lina@zeenote.ai", False, False, "ZeeSpires"),
    "Noah": ("noah@zeenote.ai", False, False, "ZeeSpires"),
    "Yuki": ("yuki@zeenote.ai", False, False, "ZeeSpires"),
    "Leo": ("leo@zeenote.ai", False, False, "ZeeSpires"),
    "Nora": ("nora@northwind.ai", True, False, "Northwind"),
    "Paul": ("paul@northwind.ai", False, False, "Northwind"),
    "Olivia": ("olivia@northwind.ai", False, False, "Northwind"),
    "Admin": ("admin@zeenote.ai", False, True, None),
}
COMPANIES = {
    "ZeeSpires": {
        "Cova Team": [("Illia", "Manager"), ("Mike", "Member"), ("Lina", "Member")],
        "Commity Team": [("Illia", "Manager"), ("Noah", "Member")],
        "AI-Training Team": [("Illia", "Manager"), ("Mike", "Member"), ("Noah", "Member")],
        "Support Team": [("Yuki", "Manager"), ("Leo", "Member")],
    },
    "Northwind": {
        "Sales Team": [("Paul", "Manager"), ("Olivia", "Member")],
    },
}


def password_problem() -> str:
    """
    Why the API mustn't start with this password, or "" when it may.
    """
    # long but guessable ones too, such as "passwordpassword" or "zeenote-zeenote"
    if len(FAKE_PASSWORD) < SHORTEST_PASSWORD or any(word in FAKE_PASSWORD.lower() for word in ("password", "zeenote", "changeme", "qwerty", "123456")):
        return f"Set ZEENOTE_PASSWORD in .env to a password of your own, {SHORTEST_PASSWORD} characters or more and without common words such as password or 123456, before starting the API."
    return ""


def default_template() -> dict:
    """
    What a new team starts with: the built-in daily report rules, all turned on, and the usual format.
    """
    return {"rules": [{**rule, "enabled": True} for rule in YamlStore().list_styles()["daily_report"].rules], "layout": asdict(Layout())}


def default_settings(reviewer: str = "") -> dict:
    """
    A person's first report settings for a team. They change them on Write report, and the next report starts from those.
    The repo and hours start empty: each person's own repo, and only the hours they worked, never ones made up for them.
    """
    return {"reviewer": reviewer, "first_section": "Yesterday", "done_hours": None, "plan_hours": None, "repo": "", "greeting": GREETING}


def connect(url: str = DATABASE_URL) -> psycopg.Connection:
    """
    A connection whose rows are dicts. Used with "with", it commits at the end, or rolls back after an error, and closes.
    """
    if not url:
        raise RuntimeError("Set DATABASE_URL in .env to a Postgres database, such as postgresql://postgres:<password>@localhost:5432/zeenote.")
    return psycopg.connect(url, row_factory=dict_row)


def in_schema(url: str, schema: str) -> str:
    """
    The same database with its tables in this schema: one for each test, so tests don't see each other's data.
    """
    return make_conninfo(url, options=f"-c search_path={schema}")


def setup(url: str = DATABASE_URL) -> None:
    """
    Applies the migrations that aren't applied yet, then adds the sample companies to a database without people.
    """
    files = sorted(MIGRATIONS.glob("*.sql"))
    versions = [int(file.name.split("_")[0]) for file in files]
    if len(set(versions)) < len(versions):  # two branches that both added the next number: one would be skipped
        raise RuntimeError(f"Two files in api/migrations/ have the same number: give the newer one the next free number. {[file.name for file in files]}")
    with connect(url) as db:
        db.execute("select pg_advisory_xact_lock(15)")  # two APIs starting at the same moment take turns
        db.execute("create table if not exists schema_migrations (version integer primary key, applied_at timestamptz not null default now())")
        done = {row["version"] for row in db.execute("select version from schema_migrations")}
        for version, file in zip(versions, files):
            if version not in done:
                db.execute(file.read_text(encoding="utf-8"))
                db.execute("insert into schema_migrations (version) values (%s)", (version,))
        if db.execute("select count(*) as people from users").fetchone()["people"]:
            return
        ids = {company: db.execute("insert into companies (name) values (%s) returning id", (company,)).fetchone()["id"] for company in COMPANIES}
        with db.cursor() as cursor:
            cursor.executemany(
                "insert into users (email, name, company_id, owner, admin) values (%s, %s, %s, %s, %s)",
                [(email, name, ids.get(company), owner, admin) for name, (email, owner, admin, company) in USERS.items()],
            )
            for company, teams in COMPANIES.items():
                for name, people in teams.items():
                    team_id = add_team(db, ids[company], name)
                    cursor.executemany("insert into members values (%s, %s, %s)", [(team_id, USERS[who][0], role) for who, role in people])


def add_team(db: psycopg.Connection, company_id: int, name: str) -> int:
    """
    A new team of the company, with the built-in template.
    """
    team_id = db.execute("insert into teams (company_id, name) values (%s, %s) returning id", (company_id, name)).fetchone()["id"]
    db.execute("insert into templates (team_id, data) values (%s, %s)", (team_id, Jsonb(default_template())))
    return team_id
