"""
The ZeeNote API. The web app (web/) calls it to sign in, write a report from notes, save it, and change a team's template
and rules. The writer and the checks are in checker/.

Run it with:  uvicorn api.main:app --reload
"""

import os
import re
import secrets
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict
from datetime import date
from typing import Annotated, Literal

import psycopg
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field, field_validator, model_validator

load_dotenv()  # GROQ_API_KEY and DATABASE_URL from .env, before the checker and api/db.py read them

from api import db, passwords  # noqa: E402
from checker.markup import to_html, to_slack  # noqa: E402
from checker.points import points_to_check, split_point  # noqa: E402
from checker.report import count, run_checks  # noqa: E402
from checker.result import PASS, SKIP  # noqa: E402
from checker.styles import Style, slugify  # noqa: E402
from checker.validation import validate_style  # noqa: E402
from checker.writer import GREETING, UNUSED_RULES, Draft, Layout, Settings, Task, WriterError, extract, render, rules_for_layout, settings_questions, unknown_terms  # noqa: E402

REPO = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+")
SESSION_DAYS = 14  # a sign-in lasts this long
MOST_TRIES, LOCK_SECONDS = 10, 15 * 60  # wrong passwords for one email before it waits
# How long a link to set a password works: a week for someone new, a day after a forgotten password. The owner sends it
NEW_LINK_HOURS, RESET_LINK_HOURS = 7 * 24, 24
RUN_OUT = "This link has run out or was used already. Ask your company's owner for a new one."
# The proxies in front of the API that add the address they got the request from to X-Forwarded-For: 1 on Render, 2 with
# the web app on Cloudflare in front of it. 0 (on this computer) trusts no header, as anyone can send one
PROXIES = int(os.getenv("ZEENOTE_PROXIES") or 0)
# The web app's addresses, the only ones whose pages may call the API: comma-separated, with * for one part of an
# address, such as Cloudflare's preview of a pull request (https://*.zeenote.pages.dev). This computer's by default
WEB_ORIGINS = [part.strip().rstrip("/") for part in (os.getenv("ZEENOTE_WEB_ORIGINS") or "http://localhost:3000,http://127.0.0.1:3000").split(",") if part.strip()]
# A time as the web app reads it: in UTC, without the time zone, as SQLite gave it before
UTC_TIME = "to_char({} at time zone 'UTC', 'YYYY-MM-DD HH24:MI:SS')"


def client_address(request: Request) -> str:
    """
    The visitor's own address. Each trusted proxy adds the one it got the request from to the end of X-Forwarded-For, so
    it's the one that many places from the end: anything before it, the visitor could have written themselves.
    """
    where = request.client.host if request.client else ""
    if not PROXIES:
        return where
    seen = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()] + [where]
    return seen[-(PROXIES + 1)] if len(seen) > PROXIES else seen[0]


def origin_pattern(origins: list[str]) -> str:
    """
    The addresses as one pattern, where * is one part of an address: never a dot, so no other site's address fits.
    """
    return "|".join(re.escape(origin).replace(r"\*", "[a-z0-9-]+") for origin in origins)


def markup(text: str) -> dict:
    """
    The report for the preview, and for pasting into Slack.
    """
    return {"html": to_html(text), "slack": to_slack(text)}


def has_nul(value) -> bool:
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(has_nul(key) or has_nul(item) for key, item in value.items())
    if isinstance(value, list):
        return any(has_nul(item) for item in value)
    return False


class In(BaseModel):
    """
    What the web app sends. Postgres can't keep the hidden character NUL in text, so a request with one gets a 422, not a 500.
    """

    @model_validator(mode="before")
    @classmethod
    def no_nul(cls, data):
        if has_nul(data):
            raise ValueError("The text has a hidden character (NUL) that can't be saved. Remove it and try again.")
        return data


class Login(In):
    email: str = Field(max_length=200)
    password: str = Field(max_length=passwords.LONGEST)  # longer ones would only make hashing slow


class LinkIn(In):
    email: str = Field(max_length=200)


class TokenIn(In):
    token: str = Field(max_length=100)


class PasswordIn(TokenIn):
    password: str

    @field_validator("password")
    @classmethod
    def strong(cls, password: str) -> str:
        if found := passwords.problem(password):
            raise ValueError(found)
        return password


LONGEST_REPORT = 20_000  # characters; a daily report is far shorter
Answer = Annotated[str, Field(max_length=500)]


def near_today(day: date) -> date:
    if abs((day - date.today()).days) > 366:
        raise ValueError("Pick a date within a year of today.")
    return day


def one_line(value: str) -> str:
    return " ".join(value.split())


class WriteIn(In):
    team_id: int
    notes: str = Field(max_length=10_000)  # the writer itself takes up to 8,000 and says so
    day: date
    first_section: Literal["Yesterday", "Weekend"] = "Yesterday"
    done_hours: float | None = Field(None, ge=0, le=24)
    plan_hours: float | None = Field(None, ge=0, le=24)
    reviewer: str = Field("", max_length=60)
    repo: str = Field("", max_length=200)
    greeting: str = Field("", max_length=300)
    answers: list[Answer] = Field([], max_length=50)  # to the questions about the notes, written as notes
    check_ai: bool = True

    _day = field_validator("day")(near_today)

    # on one line: a line break in them would add parts of its own to the report, such as a heading
    @field_validator("reviewer", "greeting")
    @classmethod
    def on_one_line(cls, value: str) -> str:
        return one_line(value)


class CheckIn(In):
    team_id: int
    text: str = Field(max_length=LONGEST_REPORT)
    questions: list[Answer] = Field([], max_length=50)
    check_ai: bool = True


class TextIn(In):
    text: str = Field(max_length=LONGEST_REPORT)


class ReportIn(In):
    team_id: int
    day: date
    notes: str = Field("", max_length=12_000)  # the notes with the answers
    text: str = Field(max_length=LONGEST_REPORT)

    _day = field_validator("day")(near_today)


class Rule(In, extra="allow"):
    id: str
    check: str
    title: str = ""
    enabled: bool = True


class LayoutIn(In):
    """
    The team's format of the report: its section names and a few details. See Layout.
    """

    done: str = "Yesterday"
    weekend: str = "Weekend"
    today: str = "Today"
    blockers: str = "Blockers"
    notes: str = "Notes"
    icons: bool = True
    hours: bool = True
    links: bool = True
    greeting: bool = True

    @field_validator("done", "weekend", "today", "blockers", "notes")
    @classmethod
    def plain_name(cls, name: str) -> str:
        name = " ".join(name.split())
        if not name:
            raise ValueError("Write a name for each section.")
        if len(name) > 30 or re.search(r"[*_`#\[\]/@:<>]", name):
            raise ValueError("Keep section names short, with letters, numbers and spaces only.")
        return name

    @model_validator(mode="after")
    def different_names(self) -> "LayoutIn":
        names = [self.done, self.weekend, self.today, self.blockers, self.notes]
        if len({name.lower() for name in names}) < len(names):
            raise ValueError("Give each section a different name.")
        return self


def plain_text(value: str, problem: str, longest: int = 60) -> str:
    value = " ".join(value.split())
    if not value or len(value) > longest:
        raise ValueError(problem)
    return value


def email_address(value: str, problem: str) -> str:
    value = value.strip().lower()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
        raise ValueError(problem)
    return value


class CompanyIn(In):
    name: str

    @field_validator("name")
    @classmethod
    def company_name(cls, name: str) -> str:
        return plain_text(name, "Write the company's name, up to 60 characters.")


class NewCompanyIn(CompanyIn):
    owner_name: str
    owner_email: str

    @field_validator("owner_name")
    @classmethod
    def person_name(cls, name: str) -> str:
        return plain_text(name, "Write the owner's name.")

    @field_validator("owner_email")
    @classmethod
    def email(cls, email: str) -> str:
        return email_address(email, "Write the owner's email, such as nora@northwind.ai.")


class TeamIn(In):
    name: str

    @field_validator("name")
    @classmethod
    def team_name(cls, name: str) -> str:
        return plain_text(name, "Write the team's name, up to 40 characters.", 40)


class MemberIn(In):
    name: str
    email: str
    role: Literal["Manager", "Member"] = "Member"

    @field_validator("name")
    @classmethod
    def person_name(cls, name: str) -> str:
        return plain_text(name, "Write their name.")

    @field_validator("email")
    @classmethod
    def email(cls, email: str) -> str:
        return email_address(email, "Write their email, such as olivia@northwind.ai.")


@contextmanager
def unique(message: str):
    """
    A name or email that another request took at the same moment gets the same message as one taken before.
    """
    try:
        yield
    except psycopg.IntegrityError as e:
        raise HTTPException(422, message) from e


class TemplateIn(In):
    rules: list[Rule]
    layout: LayoutIn = LayoutIn()


# A short made-up report, to show a team's format before it's saved
SAMPLE_DRAFT = Draft(
    done=[
        Task("Booking list shows the wrong date", issue="95", label="FIX", refs=["PR #102"], ref_statuses={"PR #102": "Merged"}),
        Task("Practiced the project presentation", status="Done"),
    ],
    plans=[Task("Add validation to the password reset form", issue="97", label="CHORE")],
    blockers=["Waiting for QA validation on staging"],
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # the admin is the way into a new database, so not with a guessable password: the API doesn't start
    if problem := db.password_problem():
        raise RuntimeError(problem)
    yield
    app.state.pool.close()


def create_app(url: str = db.DATABASE_URL) -> FastAPI:
    db.setup(url)
    # the API is public on Render, so it doesn't list its routes to anyone: no /docs, /redoc or /openapi.json
    app = FastAPI(title="ZeeNote API", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.database_url = url
    # The web app is plain files on another address (Cloudflare Pages), so the browser asks first whether it may call
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=origin_pattern(WEB_ORIGINS),
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        max_age=600,
    )
    # Connections kept open, so a request doesn't wait for a new one. The calls that wait for the AI give theirs back first
    app.state.pool = ConnectionPool(url, min_size=1, max_size=10, kwargs={"row_factory": dict_row}, open=True)

    def database(request: Request):
        with request.app.state.pool.connection() as connection:  # committed at the end, or rolled back after an error
            yield connection

    # "function": the changes are committed before the reply is sent, so a request right after it sees them
    Database = Depends(database, scope="function")

    def signed_in(authorization: str = Header(""), conn: psycopg.Connection = Database) -> dict:
        return user_of(conn, authorization)

    def signed_in_briefly(authorization: str = Header("")) -> dict:
        """
        For the calls that wait for the AI, up to two minutes: the connection goes back to the pool at once, so ten
        reports written at the same time don't keep everyone else from signing in.
        """
        with app.state.pool.connection() as conn:
            return user_of(conn, authorization)

    def user_of(conn, authorization: str) -> dict:
        token = authorization.removeprefix("Bearer ").strip()
        user = conn.execute(
            "select users.* from sessions join users using (email) where token = %s and sessions.created_at > now() - make_interval(days => %s)", (token, SESSION_DAYS)
        ).fetchone()
        if not token or not user:
            raise HTTPException(401, "Please sign in again.")
        return user

    def team_role(conn, user, team_id: int) -> str:
        """
        Owner, Manager or Member for this team, or "" when the person isn't in it. A team of another company doesn't
        exist for them, so nothing shows that it's there.
        """
        if not conn.execute("select 1 from teams where id = %s and company_id = %s", (team_id, user["company_id"])).fetchone():
            raise HTTPException(404, "This team doesn't exist.")
        if user["owner"]:
            return "Owner"
        row = conn.execute("select role from members where team_id = %s and email = %s", (team_id, user["email"])).fetchone()
        return row["role"] if row else ""

    def teams_of(conn, user) -> list[dict]:
        """
        The teams a person sees: all of their company's for the owner, the ones they're in for the others. Only ever
        teams of their own company, so a membership that crosses companies shows nothing.
        """
        if user["owner"]:
            rows = conn.execute("select id, name, 'Owner' as role from teams where company_id = %s order by id", (user["company_id"],))
        else:
            rows = conn.execute(
                "select teams.id, teams.name, members.role from members join teams on teams.id = team_id where email = %s and teams.company_id = %s order by teams.id",
                (user["email"], user["company_id"]),
            )
        return [dict(row) for row in rows]

    def owns_team(conn, user, team_id: int) -> None:
        if team_role(conn, user, team_id) != "Owner":
            raise HTTPException(403, "Only the company's owner can change its teams.")

    def people_of(conn, team_id: int) -> list[dict]:
        rows = conn.execute(
            "select email, name, role, password_hash is not null as has_password,"
            " exists (select 1 from password_links where password_links.email = users.email and used_at is null and expires_at > now()) as has_link"
            " from members join users using (email) where team_id = %s order by role, name",
            (team_id,),
        )
        return [dict(row) for row in rows]

    def in_team(conn, user, team_id: int) -> None:
        if team_role(conn, user, team_id) not in ("Manager", "Member"):
            raise HTTPException(403, "You aren't in this team.")

    def template(conn, team_id: int) -> dict:
        data = conn.execute("select data from templates where team_id = %s", (team_id,)).fetchone()["data"]
        # an older template has no format yet, and the settings that each person has now
        return {"rules": data["rules"], "layout": {**asdict(Layout()), **data.get("layout", {})}}

    def style_of(data: dict) -> Style:
        rules = [{key: value for key, value in rule.items() if key != "enabled"} for rule in data["rules"] if rule.get("enabled", True)]
        rules = rules_for_layout(rules, Layout(**data["layout"]))  # the section rules use the team's names
        return Style("daily_report", "Daily report", [rule for rule in rules if rule["id"] not in UNUSED_RULES])

    def checked(text: str, data: dict, questions: list[str], check_ai: bool, edited: bool) -> dict:
        results = run_checks(text, style_of(data), use_llm=check_ai)
        not_checked, points = count(results, SKIP), points_to_check(questions, results, edited=edited)
        return {
            **markup(text),
            "points": points,
            "asks": [split_point(point) for point in points],  # each item of a question, to answer on its own
            # with the reason and the text it's about, so the page can say what to fix
            "rules": [
                {"id": result.rule_id, "title": result.title, "status": result.status, "message": result.message, "where": result.where}
                for result in results
            ],
            "summary": (f"{count(results, PASS)} of {len(results) - not_checked} rules passed" if len(results) > not_checked else "No rules checked")
            + (f", {not_checked} not checked" if not_checked else ""),
        }

    def new_session(conn, email: str) -> str:
        conn.execute("delete from sessions where created_at <= now() - make_interval(days => %s)", (SESSION_DAYS,))  # old sign-ins
        conn.execute("update users set signed_in_at = now() where email = %s", (email,))
        token = secrets.token_urlsafe(32)
        conn.execute("insert into sessions (token, email) values (%s, %s)", (token, email))
        return token

    @app.post("/api/login")
    def login(body: Login, request: Request):
        """
        Wrong passwords are counted in the database, by email and the address they come from, so a restart doesn't start
        the count again, and someone guessing elsewhere can't keep a person out. Only for people who exist, so made-up
        emails don't fill the table.

        Each try is written down as a wrong one before the password is checked, and taken back if it's right: guesses
        sent all at once each see the ones before them, so no more than MOST_TRIES get checked.
        """
        email = body.email.strip().lower()
        key = (email, client_address(request))
        with app.state.pool.connection() as conn:  # its own, so a wrong password is committed before the error is sent
            user = conn.execute("select * from users where email = %s", (email,)).fetchone()
            if user:
                conn.execute("delete from login_failures where failed_at <= now() - make_interval(secs => %s)", (LOCK_SECONDS,))  # the old ones
                conn.execute("insert into login_failures (email, address) values (%s, %s)", key)
                conn.commit()
                tries = conn.execute(
                    "select count(*) as tries from login_failures where email = %s and address = %s and failed_at > now() - make_interval(secs => %s)",
                    (*key, LOCK_SECONDS),
                ).fetchone()["tries"]
                if tries > MOST_TRIES:  # this try's own row is counted too
                    # a try that wasn't checked isn't a wrong password: taken back, so trying while held doesn't make the wait longer
                    conn.execute(
                        "delete from login_failures where ctid = (select ctid from login_failures where email = %s and address = %s order by failed_at desc limit 1)", key
                    )
                    conn.commit()
                    raise HTTPException(429, "Too many wrong passwords. Wait 15 minutes and try again.")
            # the admin's password is checked against a hash as well, so every email takes as long as a wrong password,
            # and the admin's can't be told apart by the time it takes. Someone with no password yet, or no one, too
            right = passwords.matches(passwords.admin_hash(db.ADMIN_PASSWORD) if user and user["admin"] else user and user["password_hash"], body.password)
            if not right:
                raise HTTPException(401, "Wrong email or password.")
            conn.execute("delete from login_failures where email = %s and address = %s", key)
            return {"token": new_session(conn, email)}

    @app.post("/api/links")
    def new_link(body: LinkIn, user=Depends(signed_in), conn: psycopg.Connection = Database):
        """
        A one-time link to set a password: the owner makes one for each of their people, the ZeeNote admin for each owner.
        The person's old password works until they use it. Only the newest link works. The API sends no email: the web
        app shows the link, and the owner sends it.
        """
        email = body.email.strip().lower()
        person = conn.execute("select * from users where email = %s", (email,)).fetchone()
        if user["admin"]:
            allowed = person and person["owner"]
        elif user["owner"]:
            allowed = person and person["company_id"] == user["company_id"] and not person["owner"] and not person["admin"]
        else:
            raise HTTPException(403, "Only the company's owner can make sign-in links.")
        # someone the owner took out of every team is out of the company's sign-in too, until they're added again
        if allowed and not user["admin"] and not conn.execute("select 1 from members where email = %s", (email,)).fetchone():
            allowed = False
        if not allowed:
            raise HTTPException(404, "No owner of a company has this email." if user["admin"] else "No one in your company has this email.")
        token, hours = secrets.token_urlsafe(32), RESET_LINK_HOURS if person["password_hash"] else NEW_LINK_HOURS
        conn.execute("delete from password_links where email = %s", (email,))
        row = conn.execute(
            "insert into password_links (token_hash, email, expires_at) values (%s, %s, now() + make_interval(hours => %s)) returning "
            + UTC_TIME.format("expires_at") + " as expires_at",
            (passwords.token_hash(token), email, hours),
        ).fetchone()
        return {"token": token, "expires_at": row["expires_at"], "new": person["password_hash"] is None}

    @app.post("/api/links/check")
    def check_link(body: TokenIn, conn: psycopg.Connection = Database):
        """
        Whose link it is, to greet them on the page where they set their password.
        """
        row = conn.execute(
            "select users.email, users.name, users.password_hash is null as new from password_links join users using (email)"
            " where token_hash = %s and used_at is null and expires_at > now()",
            (passwords.token_hash(body.token),),
        ).fetchone()
        if not row:
            raise HTTPException(404, RUN_OUT)
        return dict(row)

    @app.post("/api/password")
    def set_password(body: PasswordIn, conn: psycopg.Connection = Database):
        """
        Sets the password from a link, and signs the person in. The link is used up at once, so two tabs can't both use it.
        Every other sign-in of theirs ends: after a forgotten password, someone else may have had it.
        """
        row = conn.execute(
            "update password_links set used_at = now() where token_hash = %s and used_at is null and expires_at > now() returning email",
            (passwords.token_hash(body.token),),
        ).fetchone()
        if not row:
            raise HTTPException(404, RUN_OUT)
        email = row["email"]
        conn.execute("update users set password_hash = %s where email = %s", (passwords.hashed(body.password), email))
        for table in ("sessions", "login_failures"):
            conn.execute(f"delete from {table} where email = %s", (email,))
        conn.execute("delete from password_links where email = %s and used_at is null", (email,))
        return {"token": new_session(conn, email)}

    @app.get("/api/health")
    def health():
        """
        For the host (Render): the API runs and reaches its database. Says nothing else. With a short connection of its own,
        not one of the pool, so it answers at once even while ten reports are being written.
        """
        with psycopg.connect(app.state.database_url, connect_timeout=3) as conn:
            conn.execute("select 1")
        return {"ok": True}

    @app.post("/api/logout")
    def logout(authorization: str = Header(""), conn: psycopg.Connection = Database):
        conn.execute("delete from sessions where token = %s", (authorization.removeprefix("Bearer ").strip(),))
        return {"ok": True}

    @app.get("/api/me")
    def me(user=Depends(signed_in), conn: psycopg.Connection = Database):
        company = conn.execute("select name from companies where id = %s", (user["company_id"],)).fetchone()
        return {
            "email": user["email"], "name": user["name"], "owner": bool(user["owner"]), "admin": bool(user["admin"]),
            "teams": teams_of(conn, user), "company": company["name"] if company else "",
        }

    @app.put("/api/company")
    def rename_company(body: CompanyIn, user=Depends(signed_in), conn: psycopg.Connection = Database):
        """
        Only the company's owner renames it. ZeeNote's admins see the name, but don't change it.
        """
        if not user["owner"]:
            raise HTTPException(403, "Only the company's owner can change its name.")
        taken = "Another company already has this name."
        if conn.execute("select 1 from companies where lower(name) = lower(%s) and id != %s", (body.name, user["company_id"])).fetchone():
            raise HTTPException(422, taken)
        with unique(taken):
            conn.execute("update companies set name = %s where id = %s", (body.name, user["company_id"]))
        return {"name": body.name}

    @app.post("/api/teams")
    def add_team(body: TeamIn, user=Depends(signed_in), conn: psycopg.Connection = Database):
        """
        A new team of the owner's company, with the built-in template.
        """
        if not user["owner"]:
            raise HTTPException(403, "Only the company's owner can add teams.")
        taken = "Your company already has a team with this name."
        if conn.execute("select 1 from teams where company_id = %s and lower(name) = lower(%s)", (user["company_id"], body.name)).fetchone():
            raise HTTPException(422, taken)
        with unique(taken):
            team_id = db.add_team(conn, user["company_id"], body.name)
        return {"id": team_id, "name": body.name}

    @app.get("/api/teams/{team_id}/people")
    def team_people(team_id: int, user=Depends(signed_in), conn: psycopg.Connection = Database):
        owns_team(conn, user, team_id)
        return people_of(conn, team_id)

    @app.put("/api/teams/{team_id}/people")
    def add_person(team_id: int, body: MemberIn, user=Depends(signed_in), conn: psycopg.Connection = Database):
        """
        Adds someone to the team, or changes their role. Someone new joins the owner's company, and sets their password
        from the link the owner makes for them (/api/links).
        """
        owns_team(conn, user, team_id)
        person = conn.execute("select * from users where email = %s", (body.email,)).fetchone()
        if person and (person["company_id"] != user["company_id"] or person["admin"]):
            raise HTTPException(422, "This email belongs to someone outside your company.")
        if person and person["owner"]:
            raise HTTPException(422, "The owner already sees every team.")
        if not person:
            conn.execute("insert into users (email, name, company_id) values (%s, %s, %s)", (body.email, body.name, user["company_id"]))
        conn.execute(
            "insert into members (team_id, email, role) values (%s, %s, %s) on conflict (team_id, email) do update set role = excluded.role",
            (team_id, body.email, body.role),
        )
        return people_of(conn, team_id)

    @app.delete("/api/teams/{team_id}/people/{email}")
    def remove_person(team_id: int, email: str, user=Depends(signed_in), conn: psycopg.Connection = Database):
        """
        Takes someone out of the team. Their reports and their place in the company stay.
        """
        owns_team(conn, user, team_id)
        if "\x00" in email or not conn.execute("delete from members where team_id = %s and email = %s", (team_id, email.lower())).rowcount:
            raise HTTPException(404, "They aren't in this team.")
        if not conn.execute("select 1 from members where email = %s", (email.lower(),)).fetchone():
            # in no team any more: signed out, their link stops working, and their password with it. Added again, they
            # set a new one from a new link
            for table in ("sessions", "password_links", "login_failures"):
                conn.execute(f"delete from {table} where email = %s", (email.lower(),))
            conn.execute("update users set password_hash = null where email = %s and not owner and not admin", (email.lower(),))
        return people_of(conn, team_id)

    @app.get("/api/console")
    def console(user=Depends(signed_in), conn: psycopg.Connection = Database):
        """
        ZeeNote's own overview, for its admins: numbers only, never a company's reports or notes.
        """
        if not user["admin"]:
            raise HTTPException(403, "Only ZeeNote admins can open the console.")
        rows = conn.execute(
            """
            select companies.id, companies.name,
                owners.name as owner, owners.email as owner_email, coalesce(owners.password_hash is not null, false) as owner_ready,
                (select count(*) from users where company_id = companies.id) as people,
                (select count(*) from teams where company_id = companies.id) as teams,
                (select count(*) from reports join teams on teams.id = team_id where teams.company_id = companies.id) as reports,
                (select count(*) from reports join teams on teams.id = team_id
                    where teams.company_id = companies.id and reports.created_at::date = current_date) as reports_today
            from companies
            -- a company has one owner (add_company makes it), so the name, the email and the link are all that one's
            left join lateral (
                select name, email, password_hash from users where company_id = companies.id and owner order by email limit 1
            ) owners on true
            order by companies.id
            """
        )
        return {"companies": [{**dict(row), "owner": row["owner"] or ""} for row in rows]}

    @app.post("/api/companies")
    def add_company(body: NewCompanyIn, user=Depends(signed_in), conn: psycopg.Connection = Database):
        """
        A new company with its owner, added by a ZeeNote admin. The admin then makes the owner's link to set a password.
        """
        if not user["admin"]:
            raise HTTPException(403, "Only ZeeNote admins can add a company.")
        name_taken, email_taken = "A company with this name already uses ZeeNote.", "Someone with this email already uses ZeeNote."
        if conn.execute("select 1 from companies where lower(name) = lower(%s)", (body.name,)).fetchone():
            raise HTTPException(422, name_taken)
        taken_by = conn.execute("select * from users where email = %s", (body.owner_email,)).fetchone()
        if taken_by and (taken_by["owner"] or taken_by["admin"] or taken_by["signed_in_at"] or taken_by["password_hash"]):
            raise HTTPException(422, email_taken)
        if taken_by:  # added to a team by another company's owner, but never signed in: the address goes to its real owner
            for table in ("members", "settings", "sessions", "password_links", "users"):
                conn.execute(f"delete from {table} where email = %s", (body.owner_email,))
        with unique(name_taken):
            company_id = conn.execute("insert into companies (name) values (%s) returning id", (body.name,)).fetchone()["id"]
        with unique(email_taken):
            conn.execute("insert into users (email, name, company_id, owner) values (%s, %s, %s, true)", (body.owner_email, body.owner_name, company_id))
        return {"id": company_id, "name": body.name}

    @app.post("/api/reports/write")
    def write(body: WriteIn, user=Depends(signed_in_briefly)):
        # a connection only to read and to save, not while the AI works
        with app.state.pool.connection() as conn:
            in_team(conn, user, body.team_id)
            data = template(conn, body.team_id)
        repo, reviewer = body.repo.strip().rstrip("/"), body.reviewer.strip().lstrip("@")
        if repo and not REPO.fullmatch(repo):
            raise HTTPException(422, "Write a repo link such as https://github.com/acme/app, or leave it empty.")
        mine = {"reviewer": reviewer, "first_section": body.first_section, "done_hours": body.done_hours, "plan_hours": body.plan_hours, "repo": repo, "greeting": body.greeting}
        settings = Settings(body.day, reviewer, body.first_section, body.done_hours, body.plan_hours, repo, body.greeting or GREETING)
        notes = "\n".join([body.notes.rstrip(), *[answer.strip() for answer in body.answers if answer.strip()]])
        try:
            draft = extract(notes, day=body.day, first_section=body.first_section)
        except WriterError as e:
            raise HTTPException(422, str(e)) from e
        text = render(draft, settings, Layout(**data["layout"]))
        questions = settings_questions(draft, settings) + draft.questions
        known = [term for rule in data["rules"] if rule.get("enabled", True) for term in rule.get("known_terms") or []]
        if terms := unknown_terms(draft, known):
            questions.append("A reader who isn't technical may not know: " + ", ".join(terms))
        result = {"notes": notes, "day": body.day.isoformat(), "text": text, "questions": questions, **checked(text, data, questions, body.check_ai, edited=False)}
        with app.state.pool.connection() as conn:
            conn.execute(
                "insert into settings (email, team_id, data) values (%s, %s, %s) on conflict (email, team_id) do update set data = excluded.data",
                (user["email"], body.team_id, Jsonb(mine)),
            )
        return result

    @app.post("/api/reports/check")
    def check(body: CheckIn, user=Depends(signed_in_briefly)):
        """
        Checks an edited report again. The questions of the first check stay, unless the edits answered them.
        """
        with app.state.pool.connection() as conn:  # given back before the AI rules run
            in_team(conn, user, body.team_id)
            data = template(conn, body.team_id)
        return checked(body.text, data, body.questions, body.check_ai, edited=True)

    @app.post("/api/template/preview")
    def preview(body: LayoutIn, user=Depends(signed_in)):
        """
        A made-up report in a format that isn't saved yet.
        """
        settings = Settings(date.today(), "Illia", "Yesterday", 8.0, 8.0, "https://github.com/acme/app", GREETING)
        return markup(render(SAMPLE_DRAFT, settings, Layout(**body.model_dump())))

    @app.post("/api/render")
    def rendered(body: TextIn, user=Depends(signed_in)):
        return markup(body.text)

    @app.post("/api/reports")
    def save(body: ReportIn, user=Depends(signed_in), conn: psycopg.Connection = Database):
        in_team(conn, user, body.team_id)
        if not body.text.strip():
            raise HTTPException(422, "The report is empty.")
        key = (user["email"], body.team_id, body.day)
        replaced = conn.execute("select 1 from reports where email = %s and team_id = %s and day = %s", key).fetchone() is not None
        conn.execute(
            "insert into reports (email, team_id, day, notes, text) values (%s, %s, %s, %s, %s)"
            " on conflict (email, team_id, day) do update set notes = excluded.notes, text = excluded.text, created_at = now()",
            (*key, body.notes, body.text),
        )
        report_id = conn.execute("select id from reports where email = %s and team_id = %s and day = %s", key).fetchone()["id"]
        return {"id": report_id, "replaced": replaced}

    @app.get("/api/reports")
    def my_reports(user=Depends(signed_in), conn: psycopg.Connection = Database):
        rows = conn.execute(
            "select reports.id, day, team_id, teams.name as team, substr(text, 1, 300) as text, " + UTC_TIME.format("created_at") + " as created_at"
            " from reports join teams on teams.id = team_id where email = %s order by day desc, reports.id desc",
            (user["email"],),
        )
        return [dict(row) for row in rows]

    @app.get("/api/reports/{report_id}")
    def one_report(report_id: int, user=Depends(signed_in), conn: psycopg.Connection = Database):
        row = conn.execute(
            "select reports.id, email, team_id, day, notes, text, " + UTC_TIME.format("reports.created_at") + " as created_at, teams.name as team"
            " from reports join teams on teams.id = team_id where reports.id = %s and email = %s",
            (report_id, user["email"]),
        ).fetchone()
        if not row:
            raise HTTPException(404, "This report doesn't exist.")
        return {**dict(row), **markup(row["text"])}

    @app.delete("/api/reports/{report_id}")
    def delete_report(report_id: int, user=Depends(signed_in), conn: psycopg.Connection = Database):
        if not conn.execute("delete from reports where id = %s and email = %s", (report_id, user["email"])).rowcount:
            raise HTTPException(404, "This report doesn't exist.")
        return {"ok": True}

    @app.get("/api/teams/{team_id}/settings")
    def my_settings(team_id: int, user=Depends(signed_in), conn: psycopg.Connection = Database):
        """
        What this person used for the team's last report. The first time, the reviewer is the team's manager.
        """
        in_team(conn, user, team_id)
        row = conn.execute("select data from settings where email = %s and team_id = %s", (user["email"], team_id)).fetchone()
        if row:  # every field is needed now, so one left empty before gets its default
            saved = row["data"]
            return {**saved, "greeting": saved.get("greeting") or GREETING}
        manager = conn.execute(
            "select name from members join users using (email) where team_id = %s and role = 'Manager' and email != %s order by name", (team_id, user["email"])
        ).fetchone()
        return db.default_settings(manager["name"] if manager else "")

    @app.get("/api/teams/{team_id}/template")
    def get_template(team_id: int, user=Depends(signed_in), conn: psycopg.Connection = Database):
        role = team_role(conn, user, team_id)
        if not role:
            raise HTTPException(403, "You aren't in this team.")
        row = conn.execute("select " + UTC_TIME.format("updated_at") + " as updated_at, updated_by from templates where team_id = %s", (team_id,)).fetchone()
        return {**template(conn, team_id), "can_edit": role in ("Owner", "Manager"), "updated_at": row["updated_at"], "updated_by": row["updated_by"]}

    def may_edit(conn, user, team_id: int) -> None:
        if team_role(conn, user, team_id) not in ("Owner", "Manager"):
            raise HTTPException(403, "Only the team's managers and the owner can change the template.")

    def save_template(conn, user, team_id: int, data: dict) -> dict:
        may_edit(conn, user, team_id)
        conn.execute("update templates set data = %s, updated_at = now(), updated_by = %s where team_id = %s", (Jsonb(data), user["name"], team_id))
        return get_template(team_id, user, conn)

    @app.put("/api/teams/{team_id}/template")
    def put_template(team_id: int, body: TemplateIn, user=Depends(signed_in), conn: psycopg.Connection = Database):
        may_edit(conn, user, team_id)  # first: another company's team doesn't exist, whatever was sent
        data = body.model_dump()
        ids = {rule["id"] for rule in data["rules"]}
        for rule in data["rules"]:
            if not rule["id"]:  # a new rule of the team gets its ID from the title, short enough and not used yet
                base = "custom_" + (slugify(rule["title"])[:36].strip("-_") or "rule")
                rule["id"] = next(f"{base}_{n}" if n else base for n in range(len(ids) + 1) if (f"{base}_{n}" if n else base) not in ids)
                ids.add(rule["id"])
        problems = validate_style(Style("daily_report", "Daily report", data["rules"]))
        if problems:
            raise HTTPException(422, " ".join(problems))
        return save_template(conn, user, team_id, data)

    @app.post("/api/teams/{team_id}/template/reset")
    def reset_template(team_id: int, user=Depends(signed_in), conn: psycopg.Connection = Database):
        return save_template(conn, user, team_id, db.default_template())

    return app


app = create_app()
