"""
The ZeeNote API. The web app (web/) calls it to sign in, write a report from notes, save it, and change a team's template
and rules. The writer and the checks are in checker/.

Run it with:  uvicorn api.main:app --reload
"""

import os
import re
import secrets
import threading
import time
from collections import defaultdict
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict
from datetime import date
from typing import Annotated, Literal

import psycopg
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field, field_validator, model_validator

load_dotenv()  # GROQ_API_KEY and DATABASE_URL from .env, before the checker and api/db.py read them

from api import alerts, db, github  # noqa: E402
from checker import statuses  # noqa: E402
from checker.markup import to_html, to_slack  # noqa: E402
from checker.points import points_to_check, split_point, vague_asks  # noqa: E402
from checker.report import count, run_checks  # noqa: E402
from checker.result import PASS, SKIP  # noqa: E402
from checker.styles import Style, slugify  # noqa: E402
from checker.validation import validate_style  # noqa: E402
from checker.writer import GREETING, LONG_DAY_WARNING, NOT_IN_REPO, UNUSED_RULES, Draft, Layout, Settings, Task, WriterError, extract, render, rules_for_layout, settings_questions, unknown_terms  # noqa: E402

REPO = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+")


def other_repos(name: str) -> re.Pattern:
    """Links to GitHub repos other than this one ("acme/app"), whose PR and issue numbers aren't its own."""
    return re.compile(rf"(?:https?://)?github\.com/(?!{re.escape(name)}(?:[/#?\s]|$))\S+", re.IGNORECASE)


SESSION_DAYS = 14  # a sign-in lasts this long
REPORT_DAYS = 14  # the newest days with reports that Team reports offers as buttons
# "3 rules not checked. …" from points_to_check (checker/points.py): rules that didn't fail, only couldn't be checked
NOT_CHECKED = re.compile(r"\d+ rules? not checked\.")
MOST_TRIES, LOCK_SECONDS = 10, 15 * 60  # wrong passwords for one email before it waits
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
    email: str
    password: str


LONGEST_REPORT = 20_000  # characters; a daily report is far shorter
Answer = Annotated[str, Field(max_length=500)]


def near_today(day: date) -> date:
    if abs((day - date.today()).days) > 366:
        raise ValueError("Pick a date within a year of today.")
    return day


def one_line(value: str) -> str:
    return " ".join(value.split())


class SettingsIn(In):
    """
    A person's report settings for a team, kept for their next report: saved as they change them and with each report.
    """

    first_section: Literal["Yesterday", "Weekend"] = "Yesterday"
    done_hours: float | None = Field(None, ge=0, le=24)
    plan_hours: float | None = Field(None, ge=0, le=24)
    reviewer: str = Field("", max_length=60)
    repo: str = Field("", max_length=200)
    greeting: str = Field("", max_length=300)

    # on one line: a line break in them would add parts of its own to the report, such as a heading
    @field_validator("reviewer", "greeting")
    @classmethod
    def on_one_line(cls, value: str) -> str:
        return one_line(value)

    def kept(self) -> dict:
        repo = self.repo.strip().rstrip("/")
        if repo and not REPO.fullmatch(repo):
            raise HTTPException(422, "Write a repo link such as https://github.com/acme/app, or leave it empty.")
        return {"reviewer": self.reviewer.strip().lstrip("@"), "first_section": self.first_section, "done_hours": self.done_hours, "plan_hours": self.plan_hours, "repo": repo, "greeting": self.greeting}


class WriteIn(SettingsIn):
    team_id: int
    notes: str = Field(max_length=10_000)  # the writer itself takes up to 8,000 and says so
    day: date
    answers: list[Answer] = Field([], max_length=50)  # to the questions about the notes, written as notes
    titles: dict[Annotated[str, Field(max_length=200)], Answer] = Field({}, max_length=50)  # to "What is the title of", by its item: code gives each to its task
    done_statuses: dict[Annotated[str, Field(max_length=200)], Answer] = Field({}, max_length=50)  # to "What is the status (Done or In progress)?", the same way
    exact: dict[Annotated[str, Field(max_length=200)], Answer] = Field({}, max_length=50)  # to "What exactly was done, or will be done?"
    issues: dict[Annotated[str, Field(max_length=200)], Answer] = Field({}, max_length=50)  # to "Which issue is this (PR) for?"
    days: dict[Annotated[str, Field(max_length=200)], Answer] = Field({}, max_length=50)  # to "Is this a plan, or is it done already?"
    blockers: dict[Annotated[str, Field(max_length=200)], Answer] = Field({}, max_length=50)  # to "Is this a blocker?"
    pr_statuses: dict[Annotated[str, Field(max_length=200)], Answer] = Field({}, max_length=50)  # to "Your notes say this PR is merged, but GitHub says it isn't"
    check_ai: bool = True

    _day = field_validator("day")(near_today)


class GitHubIn(In):
    code: str = Field(min_length=1, max_length=100)  # GitHub's one-time code after the install or sign-in, to see whose it is
    installation_id: int | None = Field(default=None, gt=0)  # none after a sign-in: the person's one installation is used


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
    # without a password of its own, anyone with the link could sign in as the sample owner: the API doesn't start
    if problem := db.password_problem():
        raise RuntimeError(problem)
    yield
    app.state.pool.close()


alerts.start()  # the API's errors to Sentry, when SENTRY_DSN is set: before the app, so its errors are caught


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
        rows = conn.execute("select email, name, role from members join users using (email) where team_id = %s order by role, name", (team_id,))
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

    # tasks: the report's tasks, so a vague one the AI rule finds is asked about in step 2 (vague_asks)
    def checked(text: str, data: dict, questions: list[str], check_ai: bool, edited: bool, tasks: list[str] = ()) -> dict:
        results = run_checks(text, style_of(data), use_llm=check_ai)
        questions = vague_asks(questions, results, list(tasks))
        not_checked, points = count(results, SKIP), points_to_check(questions, results, edited=edited)
        return {
            **markup(text),
            "questions": questions,
            "points": points,
            # each item of a question, to answer on its own. A failed rule is a hint: there's nothing to answer. So are
            # the rules that couldn't be checked, which didn't fail: skipped, so the page says them apart. A notice is a
            # warning in the questions, such as a long day in the settings, with nothing to answer
            "asks": [{**split_point(point), "hint": point not in questions, "skipped": point not in questions and bool(NOT_CHECKED.match(point)), "notice": bool(LONG_DAY_WARNING.match(point) or NOT_IN_REPO.match(point))} for point in points],
            # with the reason and the text it's about, so the page can say what to fix
            "rules": [
                {"id": result.rule_id, "title": result.title, "status": result.status, "message": result.message, "where": result.where}
                for result in results
            ],
            "summary": (f"{count(results, PASS)} of {len(results) - not_checked} rules passed" if len(results) > not_checked else "No rules checked")
            + (f", {not_checked} not checked" if not_checked else ""),
        }

    # Wrong passwords in this run of the API, by email and the address they come from: someone guessing elsewhere can't
    # keep a person out. Only for people who exist, so made-up emails don't fill memory
    failures: dict[tuple[str, str], list[float]] = defaultdict(list)
    failures_lock = threading.Lock()

    @app.post("/api/login")
    def login(body: Login, request: Request, conn: psycopg.Connection = Database):
        email = body.email.strip().lower()
        key, now = (email, client_address(request)), time.monotonic()
        with failures_lock:
            recent = [moment for moment in failures.get(key, []) if now - moment < LOCK_SECONDS]
            if len(recent) >= MOST_TRIES:
                raise HTTPException(429, "Too many wrong passwords. Wait 15 minutes and try again.")
        user = conn.execute("select * from users where email = %s", (email,)).fetchone()
        password = db.ADMIN_PASSWORD if user and user["admin"] else db.FAKE_PASSWORD
        if user and user["admin"] and (not password or password == db.FAKE_PASSWORD):
            raise HTTPException(401, "The ZeeNote admin signs in only with its own password, set as ZEENOTE_ADMIN_PASSWORD in .env.")
        if not user or not secrets.compare_digest(body.password.encode(), password.encode()):
            if user:
                with failures_lock:  # counted from what is there now, so wrong tries at the same time all count
                    failures[key] = [moment for moment in failures.get(key, []) if now - moment < LOCK_SECONDS] + [now]
                    if len(failures) > 10_000:  # forget the old ones
                        for old in [k for k, moments in failures.items() if now - moments[-1] >= LOCK_SECONDS]:
                            del failures[old]
            raise HTTPException(401, "Wrong email or password.")
        with failures_lock:
            failures.pop(key, None)
        conn.execute("delete from sessions where created_at <= now() - make_interval(days => %s)", (SESSION_DAYS,))  # old sign-ins
        conn.execute("update users set signed_in_at = now() where email = %s", (email,))
        token = secrets.token_urlsafe(32)
        conn.execute("insert into sessions (token, email) values (%s, %s)", (token, user["email"]))
        return {"token": token}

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
        Adds someone to the team, or changes their role. Someone new joins the owner's company and signs in with the
        shared password of v1.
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
        conn.execute("delete from github_links where team_id = %s and email = %s", (team_id, email.lower()))  # their own GitHub, there
        if not conn.execute("select 1 from members where email = %s", (email.lower(),)).fetchone():
            conn.execute("delete from sessions where email = %s", (email.lower(),))  # in no team any more: signed out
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
                (select string_agg(name, ', ') from users where company_id = companies.id and owner) as owner,
                (select count(*) from users where company_id = companies.id) as people,
                (select count(*) from teams where company_id = companies.id) as teams,
                (select count(*) from reports join teams on teams.id = team_id where teams.company_id = companies.id) as reports,
                (select count(*) from reports join teams on teams.id = team_id
                    where teams.company_id = companies.id and reports.created_at::date = current_date) as reports_today
            from companies order by companies.id
            """
        )
        return {"companies": [{**dict(row), "owner": row["owner"] or ""} for row in rows]}

    @app.post("/api/companies")
    def add_company(body: NewCompanyIn, user=Depends(signed_in), conn: psycopg.Connection = Database):
        """
        A new company with its owner, added by a ZeeNote admin. The owner signs in with the shared password of v1.
        """
        if not user["admin"]:
            raise HTTPException(403, "Only ZeeNote admins can add a company.")
        name_taken, email_taken = "A company with this name already uses ZeeNote.", "Someone with this email already uses ZeeNote."
        if conn.execute("select 1 from companies where lower(name) = lower(%s)", (body.name,)).fetchone():
            raise HTTPException(422, name_taken)
        taken_by = conn.execute("select * from users where email = %s", (body.owner_email,)).fetchone()
        if taken_by and (taken_by["owner"] or taken_by["admin"] or taken_by["signed_in_at"]):
            raise HTTPException(422, email_taken)
        if taken_by:  # added to a team by another company's owner, but never signed in: the address goes to its real owner
            for table in ("members", "settings", "sessions", "users"):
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
            link = my_github(conn, user, body.team_id)
        mine = body.kept()
        repo, reviewer = mine["repo"], mine["reviewer"]
        settings = Settings(body.day, reviewer, body.first_section, body.done_hours, body.plan_hours, repo, body.greeting or GREETING)
        notes = "\n".join([body.notes.rstrip(), *[answer.strip() for answer in body.answers if answer.strip()]])
        # the PRs and issues of the notes and answers, from the team's GitHub, while no connection is held
        facts, name = None, repo.removeprefix("https://github.com/")
        if link and name.lower() in {known.lower() for known in link["repos"]} and github.configured() and not github.gone(link["installation"]):
            # not the numbers in links to other repos; "PR 101, 102" gives both
            text = other_repos(name).sub(" ", "\n".join([notes, *body.titles, *body.done_statuses, *body.issues, *body.issues.values()]))
            numbers = list(dict.fromkeys([*statuses.by_number(text), *(match["number"] for match in statuses.NUMBER.finditer(text))]))
            facts = github.lookup(link["installation"], name, numbers)
        try:
            draft = extract(
                notes,
                day=body.day,
                first_section=body.first_section,
                titles=body.titles,
                done_statuses=body.done_statuses,
                exact=body.exact,
                issues=body.issues,
                days=body.days,
                blockers=body.blockers,
                pr_statuses=body.pr_statuses,
                github=facts,
                repo=name,
            )
        except WriterError as e:
            raise HTTPException(422, str(e)) from e
        text = render(draft, settings, Layout(**data["layout"]))
        questions = settings_questions(draft, settings) + draft.questions
        known = [term for rule in data["rules"] if rule.get("enabled", True) for term in rule.get("known_terms") or []]
        if terms := unknown_terms(draft, known):
            questions.append("A reader who isn't technical may not know: " + ", ".join(terms))
        result = {"notes": draft.notes or notes, "day": body.day.isoformat(), "text": text, "questions": questions, "github": facts is not None, **checked(text, data, questions, body.check_ai, edited=False, tasks=[item.task for item in [*draft.done, *draft.plans] if item.task])}
        with app.state.pool.connection() as conn:
            keep_settings(conn, user, body.team_id, mine)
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
    def my_reports(
        user=Depends(signed_in),
        conn: psycopg.Connection = Database,
        limit: int = Query(30, ge=1, le=100),
        before: int | None = None,
        team_id: int | None = None,
    ):
        """
        My reports, newest first, a page at a time. before: the last report shown, so the page goes on after it. team_id:
        that team's reports, and those of teams I've left, which no menu can choose any more.
        """
        where, values = "email = %s", [user["email"]]
        if before is not None:
            last = conn.execute("select day, id from reports where id = %s and email = %s", (before, user["email"])).fetchone()
            if last is None:
                raise HTTPException(404, "That report isn't in your reports any more. Reload the page.")
            where += " and (day, reports.id) < (%s, %s)"
            values += [last["day"], last["id"]]
        if team_id is not None:
            # "left" as the team menu has it (teams_of): the owner's menu has every team of the company
            where += " and (team_id = %s or team_id <> all(%s))"
            values += [team_id, [team["id"] for team in teams_of(conn, user)]]
        rows = conn.execute(
            "select reports.id, day, team_id, teams.name as team, substr(text, 1, 300) as text, " + UTC_TIME.format("created_at") + " as created_at"
            f" from reports join teams on teams.id = team_id where {where} order by day desc, reports.id desc limit %s",
            (*values, limit),
        )
        return [dict(row) for row in rows]

    def reads_team(conn, user, team_id: int) -> None:
        if team_role(conn, user, team_id) not in ("Owner", "Manager"):
            raise HTTPException(403, "Only the team's managers and the company's owner see the team's reports.")

    @app.get("/api/reports/{report_id}")
    def one_report(report_id: int, user=Depends(signed_in), conn: psycopg.Connection = Database):
        """
        A person's own report, or one of a team they manage (or of their company, for the owner), read-only. Someone
        else's notes stay theirs: the report is what they wrote for the manager.
        """
        row = conn.execute(
            "select reports.id, email, users.name as author, team_id, day, notes, text, " + UTC_TIME.format("reports.created_at") + " as created_at,"
            " teams.name as team, teams.company_id from reports join teams on teams.id = team_id join users using (email) where reports.id = %s",
            (report_id,),
        ).fetchone()
        mine = bool(row) and row["email"] == user["email"]
        if not mine and (not row or row["company_id"] != user["company_id"] or team_role(conn, user, row["team_id"]) not in ("Owner", "Manager")):
            raise HTTPException(404, "This report doesn't exist.")  # nothing shows that someone else's is there
        report = {key: value for key, value in dict(row).items() if key != "company_id"}
        return {**report, "notes": row["notes"] if mine else "", "mine": mine, **markup(row["text"])}

    @app.get("/api/teams/{team_id}/reports")
    def team_reports(team_id: int, day: date, user=Depends(signed_in), conn: psycopg.Connection = Database):
        """
        A team's reports for one day, for its managers and the company's owner, with who in the team has none yet, and the
        last days that have reports, newest first. Never the reader's own: those are in My reports, and they know whether
        they've written one
        """
        reads_team(conn, user, team_id)
        reports = conn.execute(
            "select reports.id, email, users.name, substr(text, 1, 300) as text, " + UTC_TIME.format("reports.created_at") + " as created_at"
            " from reports join users using (email) where team_id = %s and day = %s and email <> %s order by users.name, email",
            (team_id, day, user["email"]),
        )
        missing = conn.execute(
            "select email, name, role from members join users using (email) where team_id = %s and email <> %s"
            " and email not in (select email from reports where team_id = %s and day = %s) order by name, email",
            (team_id, user["email"], team_id, day),
        )
        days = conn.execute(
            "select day, count(*) as reports from reports where team_id = %s and email <> %s group by day order by day desc limit %s", (team_id, user["email"], REPORT_DAYS)
        )
        return {
            "day": day.isoformat(),
            "reports": [dict(row) for row in reports],
            "missing": [dict(row) for row in missing],
            "days": [{"day": row["day"].isoformat(), "reports": row["reports"]} for row in days],
        }

    @app.delete("/api/reports/{report_id}")
    def delete_report(report_id: int, user=Depends(signed_in), conn: psycopg.Connection = Database):
        if not conn.execute("delete from reports where id = %s and email = %s", (report_id, user["email"])).rowcount:
            raise HTTPException(404, "This report doesn't exist.")
        return {"ok": True}

    def keep_settings(conn, user, team_id: int, mine: dict) -> None:
        conn.execute(
            "insert into settings (email, team_id, data) values (%s, %s, %s) on conflict (email, team_id) do update set data = excluded.data",
            (user["email"], team_id, Jsonb(mine)),
        )

    @app.put("/api/teams/{team_id}/settings")
    def save_my_settings(team_id: int, body: SettingsIn, user=Depends(signed_in), conn: psycopg.Connection = Database):
        """
        Kept as the person changes them, so a reload or another day shows what they chose before a report is written.
        """
        in_team(conn, user, team_id)
        mine = body.kept()
        keep_settings(conn, user, team_id, mine)
        return mine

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

    # GitHub: each person in a team connects it to the GitHub App's installation on their account or organization, on
    # Write report; their reports then use it. The calls to GitHub are made with no connection held, as with the AI
    def my_github(conn, user, team_id: int) -> dict | None:
        return conn.execute("select installation, repos from github_links where email = %s and team_id = %s", (user["email"], team_id)).fetchone()

    def github_of(user, team_id: int) -> dict | None:
        with app.state.pool.connection() as conn:
            if not team_role(conn, user, team_id):
                raise HTTPException(403, "You aren't in this team.")
            return my_github(conn, user, team_id)

    def github_state(link: dict | None, fresh: bool = False) -> dict:
        # the person's repos that the app still reads, or theirs as they were while GitHub doesn't answer (None: none known)
        # settings_url: GitHub's page of their installation, to uninstall the app there
        repos, settings_url = None, ""
        if link and github.configured():
            installation = link["installation"]
            now = github.repos(installation, fresh)
            if github.gone(installation):  # the app was uninstalled there: shown as not connected, to connect again
                link = None
            else:
                repos = (link["repos"] or None) if now is None else [repo for repo in now if repo in link["repos"]]
                settings_url = "" if github.down(installation) or now is None else github.settings_page(installation)  # GitHub failed just now: not asked again
        return {
            "available": github.configured(),
            "install_url": github.install_url(),
            "authorize_url": github.authorize_url(),
            "connected": bool(link),
            "repos": repos,
            "settings_url": settings_url,
        }

    @app.get("/api/teams/{team_id}/github")
    def my_team_github(team_id: int, fresh: bool = False, user=Depends(signed_in_briefly)):
        return github_state(github_of(user, team_id), fresh)

    @app.post("/api/teams/{team_id}/github")
    def connect_github(team_id: int, body: GitHubIn, user=Depends(signed_in_briefly)):
        """
        Saves the installation the GitHub sign-in's code shows is the person's. Or says what the page does next:
        install the app (no choices) or choose the account (several). Signing in again after a change of repos on GitHub
        keeps the repos they can open now.
        """
        github_of(user, team_id)
        github.log.info("GitHub: connecting a person in team %s (installation %s)", team_id, body.installation_id or "not given")
        if not github.configured():
            raise HTTPException(503, "GitHub isn't set up for ZeeNote yet. Ask the person who runs ZeeNote.")
        seen = github.installations_seen(body.code, body.installation_id)
        if seen is None:
            raise HTTPException(502, "GitHub didn't answer. Try Connect GitHub again.")
        if body.installation_id:
            if body.installation_id not in seen:
                raise HTTPException(403, "GitHub says this installation isn't yours. Install the app again from this page.")
            installation = body.installation_id
        elif len(seen) == 1:
            installation = next(iter(seen))
        else:
            # none: the page sends them on to install the app. Several: they choose the account, and sign in again
            return {**github_state(None), "choices": [{"id": key, "account": value["account"]} for key, value in seen.items()]}
        link = {"installation": installation, "repos": seen[installation].get("repos", [])}
        with app.state.pool.connection() as conn:
            conn.execute(
                "insert into github_links (email, team_id, installation, repos) values (%s, %s, %s, %s)"
                " on conflict (email, team_id) do update set installation = excluded.installation, repos = excluded.repos",
                (user["email"], team_id, installation, link["repos"]),
            )
        return github_state(link, fresh=True)

    @app.delete("/api/teams/{team_id}/github")
    def disconnect_github(team_id: int, user=Depends(signed_in_briefly)):
        github_of(user, team_id)
        with app.state.pool.connection() as conn:
            conn.execute("delete from github_links where email = %s and team_id = %s", (user["email"], team_id))
        return github_state(None)

    @app.post("/api/teams/{team_id}/template/reset")
    def reset_template(team_id: int, user=Depends(signed_in), conn: psycopg.Connection = Database):
        return save_template(conn, user, team_id, db.default_template())

    return app


app = create_app()
