import json
import os
import sys
import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from dotenv import load_dotenv

# A database of their own, never the team's: each test makes a schema in it and drops it after. On this computer it can be
# the same database as DATABASE_URL, whose tables the tests never touch
load_dotenv()
TEST_URL = os.getenv("TEST_DATABASE_URL", "")
if "supabase" in TEST_URL:
    raise RuntimeError("TEST_DATABASE_URL must never be the team's database: use a Postgres on this computer")
if not TEST_URL:
    if os.getenv("CI"):
        raise RuntimeError("Set TEST_DATABASE_URL: the API tests need a Postgres database")
    pytest.skip("Set TEST_DATABASE_URL in .env to a Postgres database on this computer to run the API tests", allow_module_level=True)

fastapi = pytest.importorskip("fastapi")
psycopg = pytest.importorskip("psycopg")
from fastapi.testclient import TestClient  # noqa: E402
from psycopg.conninfo import make_conninfo  # noqa: E402


def new_schema() -> str:
    name = f"test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute(f"create schema {name}")
    return name


def drop_schema(name: str) -> None:
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute(f"drop schema if exists {name} cascade")


# Loading the API sets up its database, so it gets a schema of its own first
IMPORT_SCHEMA = new_schema()
os.environ["DATABASE_URL"] = make_conninfo(TEST_URL, options=f"-c search_path={IMPORT_SCHEMA}")

from api import db, main  # noqa: E402
from checker import llm_checks, local_model  # noqa: E402
from checker.writer import Draft, Task  # noqa: E402

DAY = date.today().isoformat()  # a report must be within a year of today


@pytest.fixture(scope="module", autouse=True)
def drop_import_schema():
    yield
    main.app.state.pool.close()
    drop_schema(IMPORT_SCHEMA)


@pytest.fixture
def database():
    """
    An empty schema of the test database, dropped after the test.
    """
    name = new_schema()
    yield db.in_schema(TEST_URL, name)
    drop_schema(name)


@pytest.fixture
def client(database, monkeypatch):
    monkeypatch.setattr(db, "FAKE_PASSWORD", "shared-test-password")  # as with ZEENOTE_PASSWORD in .env
    monkeypatch.setattr(db, "ADMIN_PASSWORD", "admin-only-secret")  # as with ZEENOTE_ADMIN_PASSWORD in .env
    app = main.create_app(database)
    yield TestClient(app)
    app.state.pool.close()


def sign_in(client, who: str) -> dict:
    email = dict(db.USERS)[who.capitalize()][0] if who.capitalize() in db.USERS else f"{who}@zeenote.ai"
    password = db.ADMIN_PASSWORD if who == "admin" else db.FAKE_PASSWORD
    token = client.post("/api/login", json={"email": email, "password": password}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def team_id(client, headers, name: str) -> int:
    return next(team["id"] for team in client.get("/api/me", headers=headers).json()["teams"] if team["name"] == name)


@pytest.fixture
def no_ai(monkeypatch):
    """
    The AI's sorting of the notes, without calling Groq.
    """

    def extract(notes, day: date, first_section: str, titles=None, done_statuses=None, **_):
        return Draft(done=[Task("Fixed the login page", status="Merged")], plans=[Task("Write the tests")], no_blockers=True, notes=notes)

    monkeypatch.setattr(main, "extract", extract)


def test_health_needs_no_sign_in_and_no_connection_of_the_pool(client, monkeypatch):
    monkeypatch.setattr(client.app.state.pool, "getconn", lambda *args, **kwargs: pytest.fail("the pool may be full"))
    assert client.get("/api/health").json() == {"ok": True}


def test_the_routes_arent_listed_to_anyone(client):
    assert [client.get(path).status_code for path in ("/docs", "/redoc", "/openapi.json")] == [404, 404, 404]


def test_only_the_web_apps_own_addresses_may_call_it(database, monkeypatch):
    monkeypatch.setattr(main, "WEB_ORIGINS", ["https://zeenote.pages.dev", "https://*.zeenote.pages.dev"])
    app = main.create_app(database)
    client = TestClient(app)

    def asks(origin: str):  # what the browser sends before a call from another address
        headers = {"Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"}
        return client.options("/api/login", headers=headers).headers.get("access-control-allow-origin")

    try:
        assert asks("https://zeenote.pages.dev") == "https://zeenote.pages.dev"
        assert asks("https://fix-issue-17.zeenote.pages.dev") == "https://fix-issue-17.zeenote.pages.dev"  # a preview
        for other in ("https://evil.example", "https://zeenote.pages.dev.evil.example", "https://a.b.zeenote.pages.dev", "http://zeenote.pages.dev"):
            assert asks(other) is None
    finally:
        app.state.pool.close()


def test_the_ai_work_holds_no_database_connection(client, monkeypatch):
    pool, out, taken = client.app.state.pool, [0], []
    getconn, putconn = pool.getconn, pool.putconn

    def take(*args, **kwargs):
        out[0] += 1
        return getconn(*args, **kwargs)

    def give_back(*args, **kwargs):
        out[0] -= 1
        return putconn(*args, **kwargs)

    monkeypatch.setattr(pool, "getconn", take)
    monkeypatch.setattr(pool, "putconn", give_back)
    in_use = lambda: out[0]  # noqa: E731

    def extract(notes, day: date, first_section: str, titles=None, done_statuses=None, **_):
        taken.append(in_use())
        return Draft(done=[Task("Fixed the login page", status="Merged")], plans=[Task("Write the tests")], no_blockers=True, notes=notes)

    def run_checks(text, style, use_llm=True):
        taken.append(in_use())
        return []

    monkeypatch.setattr(main, "extract", extract)
    monkeypatch.setattr(main, "run_checks", run_checks)
    mike = sign_in(client, "mike")
    cova = team_id(client, mike, "Cova Team")
    body = {"team_id": cova, "notes": "fixed the login page", "day": DAY, "reviewer": "Illia"}
    assert client.post("/api/reports/write", headers=mike, json=body).status_code == 200
    assert client.post("/api/reports/check", headers=mike, json={"team_id": cova, "text": "- **Today**"}).status_code == 200
    assert taken == [0, 0, 0]  # writing (the notes, then the rules) and checking again: every connection back in the pool


def test_a_hidden_nul_character_is_refused_not_a_crash(client):
    assert client.post("/api/login", json={"email": "mike\x00@zeenote.ai", "password": "x"}).status_code == 422
    illia = sign_in(client, "illia")
    cova = team_id(client, illia, "Cova Team")
    body = {"team_id": cova, "notes": "fixed\x00 the login page", "day": DAY}
    assert client.post("/api/reports/write", headers=illia, json=body).status_code == 422
    data = client.get(f"/api/teams/{cova}/template", headers=illia).json()
    rule = {"id": "", "check": "llm", "title": "Names", "question": "Does it?", "known_terms": ["a\x00b"], "enabled": True}
    assert client.put(f"/api/teams/{cova}/template", headers=illia, json={**data, "rules": [*data["rules"], rule]}).status_code == 422
    dan = sign_in(client, "dan")
    assert client.delete(f"/api/teams/{cova}/people/mike%00@zeenote.ai", headers=dan).status_code == 404


def test_two_migrations_with_the_same_number_stop_the_start(tmp_path, monkeypatch):
    for name in ("001_start.sql", "002_reports.sql", "002_notes.sql"):
        (tmp_path / name).write_text("select 1", encoding="utf-8")
    monkeypatch.setattr(db, "MIGRATIONS", tmp_path)
    with pytest.raises(RuntimeError, match="same number"):
        db.setup(TEST_URL)


def test_wrong_password_and_no_token(client):
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": "wrong"}).status_code == 401
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers={"Authorization": "Bearer made-up"}).status_code == 401


def test_teams_of_each_role(client):
    owner = client.get("/api/me", headers=sign_in(client, "dan")).json()
    assert owner["owner"] and [team["role"] for team in owner["teams"]] == ["Owner"] * 4
    illia = client.get("/api/me", headers=sign_in(client, "illia")).json()
    assert [(team["name"], team["role"]) for team in illia["teams"]] == [("Cova Team", "Manager"), ("Commity Team", "Manager"), ("AI-Training Team", "Manager")]
    token = client.post("/api/login", json={"email": " Mike@ZeeNote.ai", "password": db.FAKE_PASSWORD}).json()["token"]  # not case sensitive
    mike = client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert [(team["name"], team["role"]) for team in mike["teams"]] == [("Cova Team", "Member"), ("AI-Training Team", "Member")]


def test_admin_sees_numbers_only(client, no_ai):
    admin = sign_in(client, "admin")
    me = client.get("/api/me", headers=admin).json()
    assert me["admin"] and not me["owner"] and me["teams"] == []
    mike = sign_in(client, "mike")
    app_team = team_id(client, mike, "Cova Team")
    client.post("/api/reports", headers=mike, json={"team_id": app_team, "day": DAY, "text": "- **Today**"})
    company = client.get("/api/console", headers=admin).json()["companies"][0]
    assert (company["name"], company["owner"], company["people"], company["teams"], company["reports"]) == ("ZeeSpires", "Dan", 7, 4, 1)
    assert client.get(f"/api/teams/{app_team}/template", headers=admin).status_code == 404  # in no company, so no team of one
    assert client.get("/api/console", headers=sign_in(client, "dan")).status_code == 403


def test_one_report_a_person_team_and_day_even_past_the_api(database):
    db.setup(database)
    insert = "insert into reports (email, team_id, day, notes, text) values ('mike@zeenote.ai', 1, %s, '', %s)"
    with db.connect(database) as conn:
        conn.execute(insert, (DAY, "first"))
    with db.connect(database) as conn, pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(insert, (DAY, "second"))


def test_logout(client):
    headers = sign_in(client, "mike")
    client.post("/api/logout", headers=headers)
    assert client.get("/api/me", headers=headers).status_code == 401


def test_first_settings(client):
    mike, illia = sign_in(client, "mike"), sign_in(client, "illia")
    web = team_id(client, mike, "AI-Training Team")
    assert client.get(f"/api/teams/{web}/settings", headers=mike).json() == db.default_settings("Illia")
    assert client.get(f"/api/teams/{web}/settings", headers=illia).json()["reviewer"] == ""  # not himself
    assert client.get(f"/api/teams/{web}/settings", headers=sign_in(client, "leo")).status_code == 403


def test_write_uses_and_keeps_my_settings(client, no_ai):
    mike = sign_in(client, "mike")
    web, app_team = team_id(client, mike, "AI-Training Team"), team_id(client, mike, "Cova Team")
    body = {"team_id": web, "notes": "fixed the login page, merged", "day": DAY, "done_hours": 7, "plan_hours": 8, "reviewer": "@Mina ",
            "repo": "https://github.com/acme/web/", "greeting": "Hello team.", "check_ai": False}
    result = client.post("/api/reports/write", headers=mike, json=body).json()
    assert result["text"].startswith("@Mina  \nHello team.")
    assert "Fixed the login page ― **Merged**" in result["text"] and "(7 hours)" in result["text"]
    assert "<strong>" in result["html"] and '"ops"' in result["slack"]
    assert "rules passed" in result["summary"]
    kept = client.get(f"/api/teams/{web}/settings", headers=mike).json()
    assert (kept["reviewer"], kept["repo"], kept["greeting"], kept["done_hours"]) == ("Mina", "https://github.com/acme/web", "Hello team.", 7)
    assert client.get(f"/api/teams/{app_team}/settings", headers=mike).json()["reviewer"] == "Illia"  # each team has its own
    client.post("/api/reports/write", headers=mike, json={**body, "repo": "", "greeting": ""})
    kept = client.get(f"/api/teams/{web}/settings", headers=mike).json()
    assert (kept["repo"], kept["greeting"]) == ("", db.GREETING)  # no one else's repo is filled in; the greeting gets its default back

    wrong = client.post("/api/reports/write", headers=mike, json={**body, "repo": "github.com/acme"})
    assert wrong.status_code == 422 and "repo link" in wrong.json()["detail"]


def test_settings_are_kept_as_they_change(client):
    mike = sign_in(client, "mike")
    cova = team_id(client, mike, "Cova Team")
    changed = {"first_section": "Weekend", "done_hours": 6, "plan_hours": None, "reviewer": "@Mina", "repo": "https://github.com/acme/web/", "greeting": "Hi.\nAll"}
    assert client.put(f"/api/teams/{cova}/settings", headers=mike, json=changed).status_code == 200
    kept = client.get(f"/api/teams/{cova}/settings", headers=mike).json()  # as after a reload, before any report
    assert (kept["first_section"], kept["done_hours"], kept["reviewer"], kept["repo"], kept["greeting"]) == ("Weekend", 6, "Mina", "https://github.com/acme/web", "Hi. All")
    assert client.put(f"/api/teams/{cova}/settings", headers=mike, json={**changed, "repo": "github.com/acme"}).status_code == 422
    assert client.put(f"/api/teams/{cova}/settings", headers=sign_in(client, "paul"), json=changed).status_code in (403, 404)


def test_answers_join_the_notes(client, no_ai):
    mike = sign_in(client, "mike")
    body = {"team_id": team_id(client, mike, "Cova Team"), "notes": "fixed the login page \n", "day": DAY, "check_ai": False,
            "answers": ["pr 30 is merged", " ", " QA means testing "]}
    result = client.post("/api/reports/write", headers=mike, json=body).json()
    assert result["notes"] == "fixed the login page\npr 30 is merged\nQA means testing"


def test_writer_errors_are_messages(client, monkeypatch):
    mike = sign_in(client, "mike")
    body = {"team_id": team_id(client, mike, "Cova Team"), "notes": " ", "day": DAY, "check_ai": False}
    response = client.post("/api/reports/write", headers=mike, json=body)
    assert response.status_code == 422 and response.json()["detail"] == "Please write some notes first."


def test_only_team_people_write_and_the_owner_doesnt(client, no_ai):
    leo = sign_in(client, "leo")
    app_team = team_id(client, sign_in(client, "mike"), "Cova Team")
    body = {"team_id": app_team, "notes": "fixed it", "day": DAY, "check_ai": False}
    assert client.post("/api/reports/write", headers=leo, json=body).status_code == 403
    assert client.post("/api/reports/write", headers=sign_in(client, "dan"), json=body).status_code == 403
    assert client.post("/api/reports", headers=leo, json={"team_id": app_team, "day": DAY, "text": "x"}).status_code == 403


def test_my_reports_come_a_page_at_a_time(client):
    mike = sign_in(client, "mike")
    app_team = team_id(client, mike, "Cova Team")
    days = [(date.today() - timedelta(days=n)).isoformat() for n in range(35)]
    for day in days:
        client.post("/api/reports", headers=mike, json={"team_id": app_team, "day": day, "text": f"- **Today** {day}"})
    first = client.get("/api/reports?limit=30", headers=mike).json()
    assert [row["day"] for row in first] == days[:30]  # newest first
    rest = client.get(f"/api/reports?limit=30&before={first[-1]['id']}", headers=mike).json()
    assert [row["day"] for row in rest] == days[30:]
    assert client.get(f"/api/reports?team_id={app_team}", headers=mike).json() == first  # 30 by default
    assert client.get("/api/reports?limit=500", headers=mike).status_code == 422
    other = client.get(f"/api/reports?before={first[0]['id']}", headers=sign_in(client, "lina"))
    assert other.status_code == 404  # not her report


def test_one_teams_reports_and_those_of_teams_i_left(client):
    mike = sign_in(client, "mike")
    cova, ai = team_id(client, mike, "Cova Team"), team_id(client, mike, "AI-Training Team")
    commity = team_id(client, sign_in(client, "illia"), "Commity Team")
    for team in (cova, ai):  # two teams on the same day: the page goes on by day and id
        client.post("/api/reports", headers=mike, json={"team_id": team, "day": DAY, "text": "- **Today** x"})
    with db.connect(client.app.state.database_url) as conn:  # a report of a team Mike isn't in any more
        conn.execute("insert into reports (email, team_id, day, notes, text) values ('mike@zeenote.ai', %s, %s, '', 'old')", (commity, DAY))
    mine = client.get(f"/api/reports?team_id={cova}", headers=mike).json()
    assert sorted(row["team_id"] for row in mine) == sorted([cova, commity])  # not the AI-Training one
    first = client.get("/api/reports?limit=1", headers=mike).json()
    rest = client.get(f"/api/reports?limit=5&before={first[0]['id']}", headers=mike).json()
    assert len(first) == 1 and len(rest) == 2 and first[0]["id"] not in {row["id"] for row in rest}


def test_saved_reports_are_only_mine(client):
    mike, lina = sign_in(client, "mike"), sign_in(client, "lina")
    app_team = team_id(client, mike, "Cova Team")
    report_id = client.post("/api/reports", headers=mike, json={"team_id": app_team, "day": DAY, "notes": "n", "text": "- **Today**"}).json()["id"]
    assert [row["id"] for row in client.get("/api/reports", headers=mike).json()] == [report_id]
    assert client.get("/api/reports", headers=lina).json() == []
    assert client.get(f"/api/reports/{report_id}", headers=lina).status_code == 404
    report = client.get(f"/api/reports/{report_id}", headers=mike).json()
    assert report["team"] == "Cova Team" and "<strong>Today</strong>" in report["html"]
    assert client.post("/api/reports", headers=mike, json={"team_id": app_team, "day": DAY, "text": "  "}).status_code == 422
    again = client.post("/api/reports", headers=mike, json={"team_id": app_team, "day": DAY, "notes": "n2", "text": "- **Today** fixed"}).json()
    assert again == {"id": report_id, "replaced": True}  # the same day's report is replaced, not added
    assert len(client.get("/api/reports", headers=mike).json()) == 1 and "fixed" in client.get(f"/api/reports/{report_id}", headers=mike).json()["text"]
    assert client.delete(f"/api/reports/{report_id}", headers=lina).status_code == 404  # only my own
    assert client.delete(f"/api/reports/{report_id}", headers=mike).status_code == 200
    assert client.get("/api/reports", headers=mike).json() == []


def test_who_can_change_the_template(client):
    illia, mike, yuki, dan = (sign_in(client, who) for who in ("illia", "mike", "yuki", "dan"))
    app_team, support = team_id(client, dan, "Cova Team"), team_id(client, dan, "AI-Training Team")
    data = client.get(f"/api/teams/{app_team}/template", headers=mike).json()
    assert data["can_edit"] is False and len(data["rules"]) == 8
    assert client.put(f"/api/teams/{app_team}/template", headers=mike, json=data).status_code == 403
    assert client.put(f"/api/teams/{app_team}/template", headers=yuki, json=data).status_code == 403
    assert client.get(f"/api/teams/{support}/template", headers=sign_in(client, "lina")).status_code == 403  # not in the team
    rules = [{**rule, "title": "Has the parts"} if rule["id"] == "has_sections" else rule for rule in data["rules"]]
    saved = client.put(f"/api/teams/{app_team}/template", headers=dan, json={**data, "rules": rules}).json()
    assert saved["rules"][0]["title"] == "Has the parts" and saved["updated_by"] == "Dan" and saved["can_edit"]
    assert client.get("/api/teams/999/template", headers=dan).status_code == 404


def test_rules_turned_off_new_and_wrong(client):
    illia = sign_in(client, "illia")
    app_team = team_id(client, illia, "Cova Team")
    data = client.get(f"/api/teams/{app_team}/template", headers=illia).json()
    rules = [{**rule, "enabled": rule["id"] == "has_sections"} for rule in data["rules"]]
    rules.append({"id": "", "check": "llm", "title": "Names the client", "question": "Does it name the client?", "enabled": True})
    saved = client.put(f"/api/teams/{app_team}/template", headers=illia, json={**data, "rules": rules}).json()
    assert saved["rules"][-1]["id"] == "custom_names_the_client"
    result = client.post("/api/reports/check", headers=illia, json={"team_id": app_team, "text": "- **Today**", "check_ai": False}).json()
    assert [rule["title"] for rule in result["rules"]] == ["Has Yesterday / Today / Blockers sections", "Names the client"]
    assert any(point.startswith("Has Yesterday") for point in result["points"])

    no_question = [*data["rules"], {"id": "", "check": "llm", "title": "Empty", "enabled": True}]
    assert client.put(f"/api/teams/{app_team}/template", headers=illia, json={**data, "rules": no_question}).status_code == 422


def test_ai_rules_off_with_the_local_model_are_not_points(client, monkeypatch):
    monkeypatch.setenv("LOCAL_MODEL_PATH", "notes.gguf")
    monkeypatch.setitem(sys.modules, "groq", None)  # any use of Groq would fail
    illia = sign_in(client, "illia")
    app_team = team_id(client, illia, "Cova Team")
    text = "- **Yesterday**\n  - Fixed the login page\n- **Today**\n  - Write the tests\n- **Blockers**\n  - None"
    result = client.post("/api/reports/check", headers=illia, json={"team_id": app_team, "text": text, "check_ai": True}).json()
    skipped = [rule for rule in result["rules"] if rule["status"] == "SKIP"]
    assert skipped and local_model._client is None  # the model wasn't even loaded
    assert not any("not checked" in point for point in result["points"])  # nothing to answer
    assert result["summary"].endswith(f", {len(skipped)} not checked")


def test_a_failed_rule_says_why_and_where(client, monkeypatch):
    for name in ("LOCAL_MODEL_PATH", "LOCAL_MODEL_REPO", "LOCAL_MODEL_FILE"):
        monkeypatch.delenv(name, raising=False)  # the AI rules run with Groq, here a stand-in that fails every rule
    answer = json.dumps({"verdict": "fail", "reason": "The task has no status.", "quote": "Practiced the presentation"})
    reply = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=answer))])
    groq = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kwargs: reply)))
    monkeypatch.setattr(llm_checks, "default_client", lambda model=None: groq)
    illia = sign_in(client, "illia")
    app_team = team_id(client, illia, "Cova Team")
    text = "- **Yesterday**\n  - Practiced the presentation\n- **Today**\n  - Write the tests\n- **Blockers**\n  - None"
    result = client.post("/api/reports/check", headers=illia, json={"team_id": app_team, "text": text, "check_ai": True}).json()
    rule = next(rule for rule in result["rules"] if rule["id"] == "status_or_result")
    assert (rule["status"], rule["message"], rule["where"]) == ("FAIL", "The task has no status.", '"Practiced the presentation"')


def test_reset(client):
    illia = sign_in(client, "illia")
    app_team = team_id(client, illia, "Cova Team")
    data = client.get(f"/api/teams/{app_team}/template", headers=illia).json()
    client.put(f"/api/teams/{app_team}/template", headers=illia, json={"rules": data["rules"][:1]})
    reset = client.post(f"/api/teams/{app_team}/template/reset", headers=illia).json()
    assert reset["rules"] == db.default_template()["rules"]


def test_a_team_format_is_used_checked_and_reset(client, no_ai):
    illia, mike = sign_in(client, "illia"), sign_in(client, "mike")
    cova = team_id(client, illia, "Cova Team")
    data = client.get(f"/api/teams/{cova}/template", headers=illia).json()
    assert data["layout"]["done"] == "Yesterday" and data["layout"]["icons"] is True
    layout = {**data["layout"], "done": "Done", "today": "Plan", "icons": False}
    assert client.put(f"/api/teams/{cova}/template", headers=illia, json={**data, "layout": layout}).json()["layout"]["done"] == "Done"
    body = {"team_id": cova, "notes": "fixed the login page, merged", "day": DAY, "done_hours": 7, "plan_hours": 8, "reviewer": "Illia",
            "repo": "", "greeting": "Hi", "check_ai": False}
    result = client.post("/api/reports/write", headers=mike, json=body).json()
    assert "**Done** (7 hours)" in result["text"] and ":dart:" not in result["text"]
    assert {rule["id"]: rule["status"] for rule in result["rules"]}["has_sections"] == "PASS"  # the rule follows the names

    for wrong in ({"done": " "}, {"done": "plan"}, {"today": "**Plan**"}):  # empty, the same as another, markup
        response = client.put(f"/api/teams/{cova}/template", headers=illia, json={**data, "layout": {**layout, **wrong}})
        assert response.status_code == 422
    preview = client.post("/api/template/preview", headers=mike, json={"done": "Shipped"}).json()
    assert "Shipped" in preview["html"]
    assert client.post(f"/api/teams/{cova}/template/reset", headers=illia).json()["layout"]["done"] == "Yesterday"


def test_only_the_owner_renames_the_company(client):
    dan, illia, admin = sign_in(client, "dan"), sign_in(client, "illia"), sign_in(client, "admin")
    assert client.get("/api/me", headers=illia).json()["company"] == "ZeeSpires"
    for someone in (illia, admin):
        assert client.put("/api/company", headers=someone, json={"name": "Other"}).status_code == 403
    assert client.put("/api/company", headers=dan, json={"name": "  "}).status_code == 422
    assert client.put("/api/company", headers=dan, json={"name": " ZeeSpires   Labs "}).json() == {"name": "ZeeSpires Labs"}
    assert client.get("/api/me", headers=illia).json()["company"] == "ZeeSpires Labs"
    assert client.get("/api/console", headers=admin).json()["companies"][0]["name"] == "ZeeSpires Labs"


def test_companies_see_nothing_of_each_other(client, no_ai):
    nora, paul, mike = sign_in(client, "nora"), sign_in(client, "paul"), sign_in(client, "mike")
    me = client.get("/api/me", headers=nora).json()
    assert me["company"] == "Northwind" and [team["name"] for team in me["teams"]] == ["Sales Team"]
    sales, cova = team_id(client, nora, "Sales Team"), team_id(client, mike, "Cova Team")
    for headers, other in ((nora, cova), (paul, cova), (mike, sales)):  # another company's team doesn't exist for them
        assert client.get(f"/api/teams/{other}/template", headers=headers).status_code == 404
        assert client.get(f"/api/teams/{other}/settings", headers=headers).status_code == 404
        assert client.post("/api/reports", headers=headers, json={"team_id": other, "day": DAY, "text": "x"}).status_code == 404
    report = client.post("/api/reports", headers=mike, json={"team_id": cova, "day": DAY, "text": "- **Today**"}).json()["id"]
    assert client.get(f"/api/reports/{report}", headers=paul).status_code == 404
    assert client.put("/api/company", headers=nora, json={"name": "ZeeSpires"}).status_code == 422  # taken
    client.put("/api/company", headers=nora, json={"name": "Northwind Labs"})
    assert client.get("/api/me", headers=mike).json()["company"] == "ZeeSpires"  # only her own company is renamed


def test_the_admin_adds_a_company(client):
    admin = sign_in(client, "admin")
    new = {"name": "Contoso", "owner_name": "Carla", "owner_email": " Carla@Contoso.ai "}
    assert client.post("/api/companies", headers=sign_in(client, "dan"), json=new).status_code == 403
    assert client.post("/api/companies", headers=admin, json=new).json()["name"] == "Contoso"
    assert client.post("/api/companies", headers=admin, json=new).status_code == 422  # the same name
    assert client.post("/api/companies", headers=admin, json={**new, "name": "Other", "owner_email": "dan@zeenote.ai"}).status_code == 422
    assert client.post("/api/companies", headers=admin, json={**new, "name": "Other", "owner_email": "carla"}).status_code == 422
    carla = client.post("/api/login", json={"email": "carla@contoso.ai", "password": db.FAKE_PASSWORD}).json()["token"]
    me = client.get("/api/me", headers={"Authorization": f"Bearer {carla}"}).json()
    assert me["owner"] and me["company"] == "Contoso" and me["teams"] == []
    companies = client.get("/api/console", headers=admin).json()["companies"]
    assert [(row["name"], row["owner"], row["people"], row["teams"]) for row in companies] == [
        ("ZeeSpires", "Dan", 7, 4), ("Northwind", "Nora", 3, 1), ("Contoso", "Carla", 1, 0)]


def test_the_owner_sets_up_teams_and_people(client):
    admin = sign_in(client, "admin")
    client.post("/api/companies", headers=admin, json={"name": "Contoso", "owner_name": "Carla", "owner_email": "carla@contoso.ai"})
    carla = {"Authorization": "Bearer " + client.post("/api/login", json={"email": "carla@contoso.ai", "password": db.FAKE_PASSWORD}).json()["token"]}
    team = client.post("/api/teams", headers=carla, json={"name": " Web  Team "}).json()
    assert team["name"] == "Web Team" and client.post("/api/teams", headers=carla, json={"name": "web team"}).status_code == 422  # the same name
    assert client.post("/api/teams", headers=sign_in(client, "illia"), json={"name": "Mine"}).status_code == 403  # owners only
    people = client.put(f"/api/teams/{team['id']}/people", headers=carla, json={"name": "Raj", "email": "Raj@Contoso.ai", "role": "Manager"}).json()
    assert people == [{"email": "raj@contoso.ai", "name": "Raj", "role": "Manager"}]
    for email in ("mike@zeenote.ai", "admin@zeenote.ai", "carla@contoso.ai"):  # another company's, ZeeNote's own, the owner
        assert client.put(f"/api/teams/{team['id']}/people", headers=carla, json={"name": "X", "email": email}).status_code == 422
    raj = {"Authorization": "Bearer " + client.post("/api/login", json={"email": "raj@contoso.ai", "password": db.FAKE_PASSWORD}).json()["token"]}
    assert client.get("/api/me", headers=raj).json()["teams"] == [{"id": team["id"], "name": "Web Team", "role": "Manager"}]
    cova = team_id(client, sign_in(client, "dan"), "Cova Team")
    assert client.get(f"/api/teams/{cova}/people", headers=carla).status_code == 404  # another company's team
    assert client.delete(f"/api/teams/{team['id']}/people/raj@contoso.ai", headers=carla).json() == []
    assert client.get("/api/me", headers=raj).status_code == 401  # in no team any more: signed out


def test_names_differ_by_more_than_capitals(client):
    admin = sign_in(client, "admin")
    assert client.post("/api/companies", headers=admin, json={"name": "ZEESPIRES", "owner_name": "Z", "owner_email": "z@z.ai"}).status_code == 422
    assert client.put("/api/company", headers=sign_in(client, "nora"), json={"name": "zeespires"}).status_code == 422
    with db.connect(client.app.state.database_url) as conn, pytest.raises(psycopg.IntegrityError):  # even past the checks
        conn.execute("insert into companies (name) values ('zeeSPIRES')")


def test_a_membership_across_companies_shows_nothing(client):
    paul = sign_in(client, "paul")
    cova = team_id(client, sign_in(client, "mike"), "Cova Team")
    with db.connect(client.app.state.database_url) as conn:
        conn.execute("insert into members values (%s, 'paul@northwind.ai', 'Member')", (cova,))
    assert "Cova Team" not in [team["name"] for team in client.get("/api/me", headers=paul).json()["teams"]]


def test_real_companies_stay_when_the_api_starts_again(database):
    db.setup(database)
    with db.connect(database) as conn:
        conn.execute("insert into companies (name) values ('Contoso')")
    db.setup(database)
    with db.connect(database) as conn:
        assert conn.execute("select count(*) as found from companies where name = 'Contoso'").fetchone()["found"] == 1
        files = sorted(int(file.name.split("_")[0]) for file in db.MIGRATIONS.glob("*.sql"))
        assert [row["version"] for row in conn.execute("select version from schema_migrations order by version")] == files  # each migration once


def test_a_name_taken_at_the_same_moment_is_the_same_message():
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as caught, main.unique("Another company already has this name."):
        raise psycopg.errors.UniqueViolation('duplicate key value violates unique constraint "company_names"')
    assert (caught.value.status_code, caught.value.detail) == (422, "Another company already has this name.")


def test_the_admin_needs_a_password_of_their_own(client, monkeypatch):
    # the password every company's people share never opens the admin
    assert client.post("/api/login", json={"email": "admin@zeenote.ai", "password": db.FAKE_PASSWORD}).status_code == 401
    for unsafe in ("", db.FAKE_PASSWORD):  # not set, or the same as everyone's
        monkeypatch.setattr(db, "ADMIN_PASSWORD", unsafe)
        response = client.post("/api/login", json={"email": "admin@zeenote.ai", "password": unsafe})
        assert response.status_code == 401 and "ZEENOTE_ADMIN_PASSWORD" in response.json()["detail"]
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": db.FAKE_PASSWORD}).status_code == 200


def test_new_rules_get_short_different_ids(client):
    illia = sign_in(client, "illia")
    cova = team_id(client, illia, "Cova Team")
    data = client.get(f"/api/teams/{cova}/template", headers=illia).json()
    new = {"id": "", "check": "llm", "title": "Names the client for every client-facing task done this week", "question": "Does it?", "enabled": True}
    saved = client.put(f"/api/teams/{cova}/template", headers=illia, json={**data, "rules": [*data["rules"], new, new]}).json()
    ids = [rule["id"] for rule in saved["rules"][-2:]]
    assert ids[0] != ids[1] and all(len(rule_id) <= 50 and rule_id.startswith("custom_") for rule_id in ids)


def test_the_report_says_its_day_and_settings_are_kept(client, no_ai):
    mike = sign_in(client, "mike")
    cova = team_id(client, mike, "Cova Team")
    body = {"team_id": cova, "notes": "fixed the login page", "day": DAY, "reviewer": "Illia", "greeting": "Hi", "check_ai": False}
    assert client.post("/api/reports/write", headers=mike, json=body).json()["day"] == DAY
    assert client.get(f"/api/teams/{cova}/settings", headers=mike).json()["greeting"] == "Hi"


def test_many_wrong_passwords_wait(client):
    for _ in range(main.MOST_TRIES):
        assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": "guess"}).status_code == 401
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": db.FAKE_PASSWORD}).status_code == 429
    assert client.post("/api/login", json={"email": "dan@zeenote.ai", "password": db.FAKE_PASSWORD}).status_code == 200  # others aren't held
    # with no proxy in front, a made-up header doesn't start the count again
    other = client.post("/api/login", json={"email": "mike@zeenote.ai", "password": db.FAKE_PASSWORD}, headers={"x-forwarded-for": "203.0.113.7"})
    assert other.status_code == 429


def test_behind_a_proxy_someone_guessing_elsewhere_doesnt_keep_a_person_out(client, monkeypatch):
    monkeypatch.setattr(main, "PROXIES", 1)  # as on Render: its proxy adds the visitor's address to the end
    guesser = {"x-forwarded-for": "198.51.100.9"}
    for _ in range(main.MOST_TRIES):
        client.post("/api/login", json={"email": "mike@zeenote.ai", "password": "guess"}, headers=guesser)
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": db.FAKE_PASSWORD}, headers=guesser).status_code == 429
    # writing Mike's address in front of their own doesn't help them: the proxy's one at the end counts
    pretending = {"x-forwarded-for": "203.0.113.7, 198.51.100.9"}
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": db.FAKE_PASSWORD}, headers=pretending).status_code == 429
    mike = {"x-forwarded-for": "203.0.113.7"}
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": db.FAKE_PASSWORD}, headers=mike).status_code == 200


def test_the_visitor_is_found_behind_each_trusted_proxy(monkeypatch):
    request = lambda forwarded: SimpleNamespace(client=SimpleNamespace(host="10.0.0.5"), headers={"x-forwarded-for": forwarded})  # noqa: E731
    monkeypatch.setattr(main, "PROXIES", 0)
    assert main.client_address(request("203.0.113.7")) == "10.0.0.5"  # no proxy trusted: the header is ignored
    monkeypatch.setattr(main, "PROXIES", 2)  # Cloudflare, then Render
    assert main.client_address(request("198.51.100.9, 203.0.113.7, 172.68.1.1")) == "203.0.113.7"
    assert main.client_address(request("")) == "10.0.0.5"  # a header missing: the nearest address there is


def test_wrong_passwords_at_the_same_time_all_count(client):
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: client.post("/api/login", json={"email": "mike@zeenote.ai", "password": "guess"}), range(main.MOST_TRIES)))
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": db.FAKE_PASSWORD}).status_code == 429


@pytest.mark.parametrize("password", ["", "zeenote", "short", "passwordpassword", "zeenote-zeenote"])
def test_the_api_doesnt_start_without_a_password_of_its_own(database, monkeypatch, password):
    monkeypatch.setattr(db, "FAKE_PASSWORD", password)
    app = main.create_app(database)
    try:
        with pytest.raises(RuntimeError, match="ZEENOTE_PASSWORD"):
            with TestClient(app):
                pass
    finally:
        app.state.pool.close()


def test_new_settings_have_no_one_elses_repo_or_made_up_hours(client):
    mike = sign_in(client, "mike")
    settings = client.get(f"/api/teams/{team_id(client, mike, 'Cova Team')}/settings", headers=mike).json()
    assert (settings["repo"], settings["done_hours"], settings["plan_hours"]) == ("", None, None)


def test_a_sign_in_lasts_two_weeks(client):
    mike = sign_in(client, "mike")
    with db.connect(client.app.state.database_url) as conn:
        conn.execute("update sessions set created_at = now() - interval '15 days'")
    assert client.get("/api/me", headers=mike).status_code == 401


def test_a_rule_that_could_freeze_the_app_isnt_saved(client):
    illia = sign_in(client, "illia")
    cova = team_id(client, illia, "Cova Team")
    data = client.get(f"/api/teams/{cova}/template", headers=illia).json()
    bad = [{"id": "", "check": "pattern", "title": "Words", "pattern": r"^(\w+\s?)+$", "enabled": True},
           {"id": "", "check": "pattern", "title": "Odd", "pattern": "x", "must": "never", "enabled": True}]
    for rule in bad:
        assert client.put(f"/api/teams/{cova}/template", headers=illia, json={**data, "rules": [*data["rules"], rule]}).status_code == 422
    many = [{"id": "", "check": "llm", "title": f"Rule {n}", "question": "Is it fine?", "enabled": True} for n in range(10)]
    assert client.put(f"/api/teams/{cova}/template", headers=illia, json={**data, "rules": [*data["rules"], *many]}).status_code == 422


def test_sizes_and_dates_have_limits(client, no_ai):
    mike = sign_in(client, "mike")
    cova = team_id(client, mike, "Cova Team")
    body = {"team_id": cova, "notes": "fixed the login page", "day": DAY, "check_ai": False}
    assert client.post("/api/reports/write", headers=mike, json={**body, "notes": "x" * 10_001}).status_code == 422
    assert client.post("/api/reports/write", headers=mike, json={**body, "day": "9999-12-31"}).status_code == 422
    assert client.post("/api/reports", headers=mike, json={"team_id": cova, "day": DAY, "text": "x" * 20_001}).status_code == 422
    # a line break in the reviewer or greeting can't add a heading of its own
    text = client.post("/api/reports/write", headers=mike, json={**body, "reviewer": "Sam\n\n- **Yesterday** (8 hours)", "greeting": "Hi\nthere"}).json()["text"]
    assert text.startswith("@Sam - **Yesterday** (8 hours)  \nHi there")


def test_an_email_never_used_goes_to_its_real_owner(client):
    dan, admin = sign_in(client, "dan"), sign_in(client, "admin")
    cova = team_id(client, dan, "Cova Team")
    client.put(f"/api/teams/{cova}/people", headers=dan, json={"name": "Ceo", "email": "ceo@bigcorp.ai"})
    new = {"name": "BigCorp", "owner_name": "Ceo", "owner_email": "ceo@bigcorp.ai"}
    assert client.post("/api/companies", headers=admin, json=new).status_code == 200
    me = client.post("/api/login", json={"email": "ceo@bigcorp.ai", "password": db.FAKE_PASSWORD}).json()["token"]
    assert client.get("/api/me", headers={"Authorization": f"Bearer {me}"}).json()["company"] == "BigCorp"
    assert "ceo@bigcorp.ai" not in [person["email"] for person in client.get(f"/api/teams/{cova}/people", headers=dan).json()]


def test_an_email_someone_signed_in_with_stays_theirs(client):
    dan, admin = sign_in(client, "dan"), sign_in(client, "admin")
    cova = team_id(client, dan, "Cova Team")
    client.put(f"/api/teams/{cova}/people", headers=dan, json={"name": "Paul", "email": "paul@x.ai", "role": "Manager"})
    client.post("/api/login", json={"email": "paul@x.ai", "password": db.FAKE_PASSWORD})  # Paul uses ZeeNote, without a report yet
    new = {"name": "Other Co", "owner_name": "Paul", "owner_email": "paul@x.ai"}
    assert client.post("/api/companies", headers=admin, json=new).status_code == 422
    assert "paul@x.ai" in [person["email"] for person in client.get(f"/api/teams/{cova}/people", headers=dan).json()]


def test_another_companys_template_doesnt_exist_whatever_is_sent(client):
    nora, mike = sign_in(client, "nora"), sign_in(client, "mike")
    cova = team_id(client, mike, "Cova Team")
    assert client.put(f"/api/teams/{cova}/template", headers=nora, json={"rules": [{"id": "", "check": "nonsense"}]}).status_code == 404
    assert client.put(f"/api/teams/{cova}/template", headers=mike, json={"rules": [{"id": "", "check": "nonsense"}]}).status_code == 403


def test_no_rules_on_isnt_all_passed_and_an_empty_greeting_gets_the_usual_one(client, no_ai):
    illia, mike = sign_in(client, "illia"), sign_in(client, "mike")
    cova = team_id(client, illia, "Cova Team")
    data = client.get(f"/api/teams/{cova}/template", headers=illia).json()
    client.put(f"/api/teams/{cova}/template", headers=illia, json={**data, "rules": [{**rule, "enabled": False} for rule in data["rules"]]})
    body = {"team_id": cova, "notes": "fixed the login page", "day": DAY, "reviewer": "Illia", "greeting": "", "check_ai": False}
    result = client.post("/api/reports/write", headers=mike, json=body).json()
    assert result["summary"] == "No rules checked" and "Good morning" in result["text"]


def test_managers_and_the_owner_read_their_teams_reports_for_a_day(client):
    mike, lina, illia, dan, yuki, nora = (sign_in(client, who) for who in ("mike", "lina", "illia", "dan", "yuki", "nora"))
    cova = team_id(client, mike, "Cova Team")
    earlier = date.fromordinal(date.today().toordinal() - 3).isoformat()
    client.post("/api/reports", headers=mike, json={"team_id": cova, "day": DAY, "notes": "mike's own notes", "text": "- **Today** fixed the login page"})
    client.post("/api/reports", headers=lina, json={"team_id": cova, "day": earlier, "text": "- **Today** older"})
    client.post("/api/reports", headers=illia, json={"team_id": cova, "day": earlier, "text": "- **Today** the manager's own"})
    # the team's manager: never their own report, nor themselves under "No report yet"; it's in My reports
    data = client.get(f"/api/teams/{cova}/reports", headers=illia, params={"day": DAY}).json()
    assert [(row["name"], row["text"]) for row in data["reports"]] == [("Mike", "- **Today** fixed the login page")]
    assert [person["name"] for person in data["missing"]] == ["Lina"]
    assert [(row["day"], row["reports"]) for row in data["days"]] == [(DAY, 1), (earlier, 1)]  # newest day first, without their own
    assert [row["name"] for row in client.get(f"/api/teams/{cova}/reports", headers=illia, params={"day": earlier}).json()["reports"]] == ["Lina"]
    # the company's owner, who writes none, sees everyone's
    data = client.get(f"/api/teams/{cova}/reports", headers=dan, params={"day": DAY}).json()
    assert [row["name"] for row in data["reports"]] == ["Mike"] and [person["name"] for person in data["missing"]] == ["Illia", "Lina"]
    assert [(row["day"], row["reports"]) for row in data["days"]] == [(DAY, 1), (earlier, 2)]
    assert [row["name"] for row in client.get(f"/api/teams/{cova}/reports", headers=dan, params={"day": earlier}).json()["reports"]] == ["Illia", "Lina"]
    assert client.get(f"/api/teams/{cova}/reports", headers=mike, params={"day": DAY}).status_code == 403  # a member sees only their own
    assert client.get(f"/api/teams/{cova}/reports", headers=yuki, params={"day": DAY}).status_code == 403  # another team's manager
    assert client.get(f"/api/teams/{cova}/reports", headers=nora, params={"day": DAY}).status_code == 404  # another company's team


def test_a_teams_report_opens_read_only_for_its_manager(client):
    mike, lina, illia, dan, yuki, nora = (sign_in(client, who) for who in ("mike", "lina", "illia", "dan", "yuki", "nora"))
    cova = team_id(client, mike, "Cova Team")
    report = client.post("/api/reports", headers=mike, json={"team_id": cova, "day": DAY, "notes": "mike's own notes", "text": "- **Today**"}).json()["id"]
    own = client.get(f"/api/reports/{report}", headers=mike).json()
    assert own["mine"] and own["notes"] == "mike's own notes" and own["author"] == "Mike"
    for reader in (illia, dan):
        seen = client.get(f"/api/reports/{report}", headers=reader).json()
        assert not seen["mine"] and seen["author"] == "Mike" and seen["notes"] == "" and "<strong>Today</strong>" in seen["html"]  # not his notes
        assert client.delete(f"/api/reports/{report}", headers=reader).status_code == 404  # read-only
    for other in (lina, yuki, nora):  # in the team but not its manager, another team's manager, another company
        assert client.get(f"/api/reports/{report}", headers=other).status_code == 404
    assert client.get("/api/reports", headers=illia).json() == []  # My reports stays their own


def test_failed_rules_are_hints_and_titles_reach_the_writer(client, monkeypatch):
    seen = {}

    def extract(notes, day: date, first_section: str, titles=None, done_statuses=None, **_):
        seen["titles"], seen["notes"], seen["statuses"] = titles, notes, done_statuses
        return Draft(done=[Task("Fixed the login page", status="Merged")], plans=[Task("Write the tests")], no_blockers=True, notes=notes)

    monkeypatch.setattr(main, "extract", extract)
    mike = sign_in(client, "mike")
    cova = team_id(client, mike, "Cova Team")
    body = {"team_id": cova, "notes": "issue 96 done", "day": DAY, "reviewer": "Illia", "check_ai": False, "titles": {"issue-96": "Fix the login page"}}
    body["done_statuses"] = {"Practiced the project presentation": "In progress"}
    assert client.post("/api/reports/write", headers=mike, json=body).status_code == 200
    # neither mixed into the AI's notes
    assert seen == {"titles": {"issue-96": "Fix the login page"}, "notes": "issue 96 done", "statuses": {"Practiced the project presentation": "In progress"}}
    checked = client.post("/api/reports/check", headers=mike, json={"team_id": cova, "text": "- **Today**", "questions": ["Something else"], "check_ai": False}).json()
    assert {ask["ask"]: ask["hint"] for ask in checked["asks"]}["Something else"] is False
    assert any(ask["hint"] and ask["ask"].startswith("Has Yesterday") for ask in checked["asks"])  # a failed rule, nothing to answer
    # rules that couldn't be checked didn't fail: marked apart, so the page doesn't list them as failed
    monkeypatch.setattr(main, "points_to_check", lambda questions, results, edited: ["2 rules not checked. Turn on AI checks.", "Has Yesterday: add it"])
    asks = client.post("/api/reports/check", headers=mike, json={"team_id": cova, "text": "- **Today**", "check_ai": False}).json()["asks"]
    assert [(ask["hint"], ask["skipped"]) for ask in asks] == [(True, True), (True, False)]


def test_each_person_connects_their_own_github(client, monkeypatch):
    illia, mike = sign_in(client, "illia"), sign_in(client, "mike")
    cova = team_id(client, mike, "Cova Team")
    assert client.get(f"/api/teams/{cova}/github", headers=mike).json() == {"available": False, "install_url": "", "authorize_url": "", "connected": False, "repos": None, "settings_url": ""}
    body = {"code": "abc", "installation_id": 7}
    assert client.post(f"/api/teams/{cova}/github", headers=mike, json=body).status_code == 503  # GitHub isn't set up
    monkeypatch.setattr(main.github, "configured", lambda: True)
    monkeypatch.setattr(main.github, "repos", lambda installation, fresh=False: {7: ["mike/app"], 9: ["acme/app", "acme/secret"]}[installation])
    monkeypatch.setattr(main.github, "settings_page", lambda installation: f"https://github.com/settings/installations/{installation}")
    mine, acme = {"account": "mike"}, {"account": "acme"}

    def installations_seen(code, chosen=None):
        seen = {"abc": {7: mine}, "two": {7: mine, 9: acme}, "none": {}, "bad": None}[code]
        target = chosen if seen and chosen in seen else next(iter(seen)) if seen and not chosen and len(seen) == 1 else None
        return seen and {key: {**value, "repos": {7: ["mike/app"], 9: ["acme/app"]}[key]} if key == target else value for key, value in seen.items()}

    monkeypatch.setattr(main.github, "installations_seen", installations_seen)
    assert client.post(f"/api/teams/{cova}/github", headers=mike, json={**body, "installation_id": 8}).status_code == 403  # not theirs
    assert client.post(f"/api/teams/{cova}/github", headers=mike, json={"code": "bad"}).status_code == 502  # GitHub failed
    nothing = client.post(f"/api/teams/{cova}/github", headers=mike, json={"code": "none"}).json()  # nothing installed: install it
    assert (nothing["connected"], nothing["choices"]) == (False, [])
    two = client.post(f"/api/teams/{cova}/github", headers=mike, json={"code": "two"}).json()  # which one isn't known: they choose
    assert (two["connected"], two["choices"]) == (False, [{"id": 7, "account": "mike"}, {"id": 9, "account": "acme"}])
    assert client.post(f"/api/teams/{cova}/github", headers=mike, json={"code": "two", "installation_id": 9}).json()["repos"] == ["acme/app"]  # not one they can't open
    assert client.post(f"/api/teams/{cova}/github", headers=mike, json={"code": "abc"}).json()["repos"] == ["mike/app"]  # signed in: their one install
    mine_now = client.get(f"/api/teams/{cova}/github", headers=mike).json()
    assert mine_now["connected"] and mine_now["settings_url"] == "https://github.com/settings/installations/7"  # to uninstall it there
    assert client.get(f"/api/teams/{cova}/github", headers=illia).json()["connected"] is False  # only Mike's
    assert client.get(f"/api/teams/{cova}/github", headers=sign_in(client, "paul")).status_code in (403, 404)  # another company's team
    assert client.delete(f"/api/teams/{cova}/github", headers=mike).json()["connected"] is False
    client.post(f"/api/teams/{cova}/github", headers=mike, json={"code": "abc"})
    with db.connect(client.app.state.database_url) as conn:
        assert conn.execute("select installation from github_links where team_id = %s", (cova,)).fetchone()["installation"] == 7
    client.delete(f"/api/teams/{cova}/people/{dict(db.USERS)['Mike'][0]}", headers=sign_in(client, "dan"))  # taken out of the team
    with db.connect(client.app.state.database_url) as conn:
        assert conn.execute("select 1 from github_links where team_id = %s", (cova,)).fetchone() is None  # their GitHub there goes too


def test_writing_looks_up_the_notes_numbers_on_github(client, no_ai, monkeypatch):
    mike = sign_in(client, "mike")
    cova = team_id(client, mike, "Cova Team")
    asked_for = []
    monkeypatch.setattr(main.github, "configured", lambda: True)
    monkeypatch.setattr(main.github, "lookup", lambda installation, repo, numbers: asked_for.append((installation, repo, numbers)) or {})
    body = {"team_id": cova, "notes": "pr 102 merged, issue 95 done, 8 hours", "day": DAY, "check_ai": False, "repo": "https://github.com/acme/app"}
    assert client.post("/api/reports/write", headers=mike, json=body).json()["github"] is False  # not connected: not asked
    with db.connect(client.app.state.database_url) as conn:
        conn.execute("insert into github_links (email, team_id, installation, repos) values (%s, %s, 7, '{acme/app}')", (dict(db.USERS)["Mike"][0], cova))
    notes = "pr 102 merged, 103 too. issue 95 done, 8 hours. Same as https://github.com/other/app/pull/104"
    assert client.post("/api/reports/write", headers=mike, json={**body, "notes": notes, "titles": {"issue-96": "Fix it"}}).json()["github"] is True
    assert sorted(asked_for[0][2]) == ["102", "103", "95", "96"]  # the numbers and the list's next one, not the hours or another repo's
    assert asked_for[0][:2] == (7, "acme/app")
    client.post("/api/reports/write", headers=mike, json={**body, "repo": "https://github.com/acme/secret"})
    assert len(asked_for) == 1  # a repo they couldn't open when they connected
    client.post("/api/reports/write", headers=mike, json={**body, "repo": ""})
    assert len(asked_for) == 1  # no repo, nothing to look up


def test_a_number_github_doesnt_have_is_a_notice_and_its_questions_list_their_items(client, monkeypatch):
    mike = sign_in(client, "mike")
    cova = team_id(client, mike, "Cova Team")
    said = "#102 isn't in the repo on GitHub. If it's a typo, fix it in your notes and click Check notes again."
    finished = "This is finished on GitHub already. Is it still a plan for today? issue-17; PR #16"
    draft = Draft(done=[Task("Fixed the login page", status="Done")], plans=[Task("Write the tests")], no_blockers=True, questions=[said, finished])
    monkeypatch.setattr(main, "extract", lambda notes, **_: draft)
    body = {"team_id": cova, "notes": "yesterday: pr 102 fixed the login page\ntoday: write the tests\nno blockers", "day": DAY, "check_ai": False}
    asks = {ask["ask"]: ask for ask in client.post("/api/reports/write", headers=mike, json=body).json()["asks"]}
    assert asks[said]["notice"] and not asks[said]["hint"]  # said, with nothing to answer
    assert asks["This is finished on GitHub already. Is it still a plan for today?"]["items"] == ["issue-17", "PR #16"]  # a choice for each


def test_a_connection_to_an_uninstalled_app_shows_as_not_connected(client, monkeypatch):
    mike, illia = sign_in(client, "mike"), sign_in(client, "illia")
    cova = team_id(client, mike, "Cova Team")
    with db.connect(client.app.state.database_url) as conn:
        for name in ("Mike", "Illia"):
            conn.execute("insert into github_links (email, team_id, installation, repos) values (%s, %s, 7, '{acme/app}')", (dict(db.USERS)[name][0], cova))
    monkeypatch.setattr(main.github, "configured", lambda: True)
    pages = []
    monkeypatch.setattr(main.github, "settings_page", lambda installation: pages.append(installation) or "https://github.com/settings/installations/7")
    monkeypatch.setattr(main.github, "repos", lambda installation, fresh=False: ["acme/app"])  # the repos known before
    monkeypatch.setattr(main.github, "down", lambda installation: True)  # but GitHub failed just now
    monkeypatch.setattr(main.github, "gone", lambda installation: False)
    failed = client.get(f"/api/teams/{cova}/github", headers=mike).json()
    assert failed["connected"] and failed["repos"] == ["acme/app"] and failed["settings_url"] == "" and pages == []  # not asked again
    monkeypatch.setattr(main.github, "down", lambda installation: False)
    assert client.get(f"/api/teams/{cova}/github", headers=mike).json()["settings_url"] and pages == [7]
    monkeypatch.setattr(main.github, "gone", lambda installation: True)  # uninstalled on GitHub
    assert client.get(f"/api/teams/{cova}/github", headers=mike).json()["connected"] is False
    assert client.get(f"/api/teams/{cova}/github", headers=illia).json()["connected"] is False  # everyone's connection to it
    with db.connect(client.app.state.database_url) as conn:  # kept: a wrong App on Render also says 404, and is fixed
        assert conn.execute("select count(*) as n from github_links where team_id = %s", (cova,)).fetchone()["n"] == 2
