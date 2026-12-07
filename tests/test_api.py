import json
import os
import sys
import uuid
from datetime import date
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

from api import db, main, passwords  # noqa: E402
from checker import llm_checks, local_model  # noqa: E402
from checker.writer import Draft, Task  # noqa: E402

DAY = date.today().isoformat()  # a report must be within a year of today
PASSWORD = "each-persons-own-test"  # the sample people's, set in the database as if from their links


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
    monkeypatch.setattr(db, "ADMIN_PASSWORD", "admin-only-secret")  # as with ZEENOTE_ADMIN_PASSWORD in .env
    app = main.create_app(database)
    with db.connect(database) as conn:
        conn.execute("update users set password_hash = %s where not admin", (passwords.hashed(PASSWORD),))
    yield TestClient(app)
    app.state.pool.close()


def sign_in(client, who: str) -> dict:
    email = dict(db.USERS)[who.capitalize()][0] if who.capitalize() in db.USERS else f"{who}@zeenote.ai"
    password = db.ADMIN_PASSWORD if who == "admin" else PASSWORD
    token = client.post("/api/login", json={"email": email, "password": password}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def from_link(client, maker: dict, email: str, password: str = "a-new-own-secret") -> dict:
    """
    Signs someone in the way a new person does: the owner (or admin) makes their link, and they set a password with it.
    """
    link = client.post("/api/links", headers=maker, json={"email": email}).json()
    token = client.post("/api/password", json={"token": link["token"], "password": password}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def team_id(client, headers, name: str) -> int:
    return next(team["id"] for team in client.get("/api/me", headers=headers).json()["teams"] if team["name"] == name)


@pytest.fixture
def no_ai(monkeypatch):
    """
    The AI's sorting of the notes, without calling Groq.
    """

    def extract(notes, day: date, first_section: str):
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

    def extract(notes, day: date, first_section: str):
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
    token = client.post("/api/login", json={"email": " Mike@ZeeNote.ai", "password": PASSWORD}).json()["token"]  # not case sensitive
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
    me = client.get("/api/me", headers=from_link(client, admin, "carla@contoso.ai")).json()
    assert me["owner"] and me["company"] == "Contoso" and me["teams"] == []
    companies = client.get("/api/console", headers=admin).json()["companies"]
    assert [(row["name"], row["owner"], row["people"], row["teams"]) for row in companies] == [
        ("ZeeSpires", "Dan", 7, 4), ("Northwind", "Nora", 3, 1), ("Contoso", "Carla", 1, 0)]


def test_the_owner_sets_up_teams_and_people(client):
    admin = sign_in(client, "admin")
    client.post("/api/companies", headers=admin, json={"name": "Contoso", "owner_name": "Carla", "owner_email": "carla@contoso.ai"})
    carla = from_link(client, admin, "carla@contoso.ai")
    team = client.post("/api/teams", headers=carla, json={"name": " Web  Team "}).json()
    assert team["name"] == "Web Team" and client.post("/api/teams", headers=carla, json={"name": "web team"}).status_code == 422  # the same name
    assert client.post("/api/teams", headers=sign_in(client, "illia"), json={"name": "Mine"}).status_code == 403  # owners only
    people = client.put(f"/api/teams/{team['id']}/people", headers=carla, json={"name": "Raj", "email": "Raj@Contoso.ai", "role": "Manager"}).json()
    assert people == [{"email": "raj@contoso.ai", "name": "Raj", "role": "Manager", "has_password": False, "has_link": False}]
    for email in ("mike@zeenote.ai", "admin@zeenote.ai", "carla@contoso.ai"):  # another company's, ZeeNote's own, the owner
        assert client.put(f"/api/teams/{team['id']}/people", headers=carla, json={"name": "X", "email": email}).status_code == 422
    raj = from_link(client, carla, "raj@contoso.ai")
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
        assert [row["version"] for row in conn.execute("select version from schema_migrations")] == [1, 2]  # each migration once


def test_a_name_taken_at_the_same_moment_is_the_same_message():
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as caught, main.unique("Another company already has this name."):
        raise psycopg.errors.UniqueViolation('duplicate key value violates unique constraint "company_names"')
    assert (caught.value.status_code, caught.value.detail) == (422, "Another company already has this name.")


def test_each_person_signs_in_with_their_own_password(client):
    assert client.post("/api/login", json={"email": "admin@zeenote.ai", "password": PASSWORD}).status_code == 401  # not a person's
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": db.ADMIN_PASSWORD}).status_code == 401  # not the admin's
    with db.connect(client.app.state.database_url) as conn:
        conn.execute("update users set password_hash = %s where email = 'lina@zeenote.ai'", (passwords.hashed("linas-own-secret"),))
        stored = conn.execute("select password_hash from users where email = 'lina@zeenote.ai'").fetchone()["password_hash"]
    assert stored.startswith("$argon2") and "linas-own-secret" not in stored  # only the hash
    assert client.post("/api/login", json={"email": "lina@zeenote.ai", "password": PASSWORD}).status_code == 401
    assert client.post("/api/login", json={"email": "lina@zeenote.ai", "password": "linas-own-secret"}).status_code == 200


def test_someone_new_has_no_password_until_they_use_their_link(client):
    dan = sign_in(client, "dan")
    cova = team_id(client, dan, "Cova Team")
    people = client.put(f"/api/teams/{cova}/people", headers=dan, json={"name": "Sara", "email": "sara@zeenote.ai"}).json()
    assert {person["email"]: person["has_password"] for person in people}["sara@zeenote.ai"] is False
    for guess in ("", PASSWORD):
        assert client.post("/api/login", json={"email": "sara@zeenote.ai", "password": guess}).status_code in (401, 422)
    link = client.post("/api/links", headers=dan, json={"email": "Sara@zeenote.ai"}).json()
    assert link["new"] and len(link["token"]) > 30
    assert client.post("/api/links/check", json={"token": link["token"]}).json() == {"email": "sara@zeenote.ai", "name": "Sara", "new": True}
    weak = client.post("/api/password", json={"token": link["token"], "password": "password123"})
    assert weak.status_code == 422 and "common words" in weak.json()["detail"][0]["msg"]
    sara = client.post("/api/password", json={"token": link["token"], "password": "saras-own-secret"})
    assert client.get("/api/me", headers={"Authorization": f"Bearer {sara.json()['token']}"}).json()["name"] == "Sara"  # signed in at once
    again = client.post("/api/password", json={"token": link["token"], "password": "someone-elses-key"})
    assert again.status_code == 404 and "run out" in again.json()["detail"]  # a link works once
    assert client.post("/api/links/check", json={"token": link["token"]}).status_code == 404
    assert client.post("/api/login", json={"email": "sara@zeenote.ai", "password": "saras-own-secret"}).status_code == 200
    with db.connect(client.app.state.database_url) as conn:  # only a hash of the link is kept
        assert conn.execute("select count(*) as found from password_links where token_hash = %s", (link["token"],)).fetchone()["found"] == 0


def test_a_forgotten_password_is_reset_from_a_link_that_runs_out(client):
    dan, mike = sign_in(client, "dan"), sign_in(client, "mike")
    first = client.post("/api/links", headers=dan, json={"email": "mike@zeenote.ai"}).json()
    newest = client.post("/api/links", headers=dan, json={"email": "mike@zeenote.ai"}).json()
    assert not newest["new"]
    assert client.post("/api/links/check", json={"token": first["token"]}).status_code == 404  # only the newest link works
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": PASSWORD}).status_code == 200  # until it's used
    with db.connect(client.app.state.database_url) as conn:
        conn.execute("update password_links set expires_at = now() - interval '1 minute'")
    assert client.post("/api/password", json={"token": newest["token"], "password": "mikes-new-secret"}).status_code == 404
    from_link(client, dan, "mike@zeenote.ai", "mikes-new-secret")
    assert client.get("/api/me", headers=mike).status_code == 401  # signed out everywhere else
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": PASSWORD}).status_code == 401
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": "mikes-new-secret"}).status_code == 200


def test_who_makes_whose_link(client):
    dan, illia, nora, admin = (sign_in(client, who) for who in ("dan", "illia", "nora", "admin"))
    assert client.post("/api/links", headers=illia, json={"email": "mike@zeenote.ai"}).status_code == 403  # a manager isn't the owner
    for email in ("paul@northwind.ai", "dan@zeenote.ai", "admin@zeenote.ai", "nobody@zeenote.ai"):  # another company's, the owner, staff
        assert client.post("/api/links", headers=dan, json={"email": email}).status_code == 404
    assert client.post("/api/links", headers=nora, json={"email": "mike@zeenote.ai"}).status_code == 404
    assert client.post("/api/links", headers=admin, json={"email": "mike@zeenote.ai"}).status_code == 404  # the admin: owners only
    assert client.post("/api/links", headers=admin, json={"email": "dan@zeenote.ai"}).status_code == 200
    owners = {row["name"]: (row["owner_email"], row["owner_ready"]) for row in client.get("/api/console", headers=admin).json()["companies"]}
    assert owners["ZeeSpires"] == ("dan@zeenote.ai", True)


def test_a_person_taken_out_of_every_team_cant_use_their_link(client):
    dan = sign_in(client, "dan")
    support = team_id(client, dan, "Support Team")
    link = client.post("/api/links", headers=dan, json={"email": "leo@zeenote.ai"}).json()
    client.delete(f"/api/teams/{support}/people/leo@zeenote.ai", headers=dan)
    assert client.post("/api/password", json={"token": link["token"], "password": "leos-own-secret"}).status_code == 404
    # nor sign in with the password they had, nor get a new link while they're in no team
    assert client.post("/api/login", json={"email": "leo@zeenote.ai", "password": PASSWORD}).status_code == 401
    assert client.post("/api/links", headers=dan, json={"email": "leo@zeenote.ai"}).status_code == 404
    # added again, they set a new password from a new link
    client.put(f"/api/teams/{support}/people", headers=dan, json={"email": "leo@zeenote.ai", "name": "Leo", "role": "Member"})
    assert client.get("/api/me", headers=from_link(client, dan, "leo@zeenote.ai")).status_code == 200


def test_adding_someone_to_another_team_keeps_their_link(client):
    dan = sign_in(client, "dan")
    cova, support = team_id(client, dan, "Cova Team"), team_id(client, dan, "Support Team")
    client.put(f"/api/teams/{cova}/people", headers=dan, json={"name": "Sara", "email": "sara@zeenote.ai", "role": "Member"})
    link = client.post("/api/links", headers=dan, json={"email": "sara@zeenote.ai"}).json()
    people = client.put(f"/api/teams/{support}/people", headers=dan, json={"name": "Sara", "email": "sara@zeenote.ai", "role": "Member"}).json()
    assert next(who for who in people if who["email"] == "sara@zeenote.ai")["has_link"]  # so the web app makes no new one
    assert client.post("/api/password", json={"token": link["token"], "password": "saras-own-secret"}).status_code == 200


def test_trying_while_held_doesnt_make_the_wait_longer(client):
    for _ in range(main.MOST_TRIES):
        client.post("/api/login", json={"email": "mike@zeenote.ai", "password": "a-wrong-guess"})
    for _ in range(3):
        assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": PASSWORD}).status_code == 429
    with client.app.state.pool.connection() as conn:
        assert conn.execute("select count(*) as n from login_failures where email = 'mike@zeenote.ai'").fetchone()["n"] == main.MOST_TRIES


def test_the_admins_password_takes_as_long_as_anyones(client, monkeypatch):
    checked = []
    real = main.passwords.matches
    monkeypatch.setattr(main.passwords, "matches", lambda found, password: checked.append(found) or real(found, password))
    assert client.post("/api/login", json={"email": "admin@zeenote.ai", "password": db.ADMIN_PASSWORD}).status_code == 200
    assert client.post("/api/login", json={"email": "admin@zeenote.ai", "password": "a-wrong-guess"}).status_code == 401
    assert checked == [main.passwords.admin_hash(db.ADMIN_PASSWORD)] * 2  # an argon2 hash, as for everyone else


def test_guesses_sent_at_once_check_no_more_than_the_limit(client):
    from concurrent.futures import ThreadPoolExecutor

    guess = lambda _: client.post("/api/login", json={"email": "mike@zeenote.ai", "password": "a-wrong-guess"}).status_code  # noqa: E731
    with ThreadPoolExecutor(8) as threads:
        answers = list(threads.map(guess, range(main.MOST_TRIES + 6)))
    assert answers.count(401) <= main.MOST_TRIES and answers.count(429) >= 6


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
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": PASSWORD}).status_code == 429
    assert client.post("/api/login", json={"email": "dan@zeenote.ai", "password": PASSWORD}).status_code == 200  # others aren't held
    # with no proxy in front, a made-up header doesn't start the count again
    other = client.post("/api/login", json={"email": "mike@zeenote.ai", "password": PASSWORD}, headers={"x-forwarded-for": "203.0.113.7"})
    assert other.status_code == 429


def test_the_sign_in_limit_survives_a_restart(client, database):
    for _ in range(main.MOST_TRIES):
        client.post("/api/login", json={"email": "mike@zeenote.ai", "password": "guess"})
    again = main.create_app(database)  # as after a deploy on Render
    try:
        assert TestClient(again).post("/api/login", json={"email": "mike@zeenote.ai", "password": PASSWORD}).status_code == 429
    finally:
        again.state.pool.close()


def test_behind_a_proxy_someone_guessing_elsewhere_doesnt_keep_a_person_out(client, monkeypatch):
    monkeypatch.setattr(main, "PROXIES", 1)  # as on Render: its proxy adds the visitor's address to the end
    guesser = {"x-forwarded-for": "198.51.100.9"}
    for _ in range(main.MOST_TRIES):
        client.post("/api/login", json={"email": "mike@zeenote.ai", "password": "guess"}, headers=guesser)
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": PASSWORD}, headers=guesser).status_code == 429
    # writing Mike's address in front of their own doesn't help them: the proxy's one at the end counts
    pretending = {"x-forwarded-for": "203.0.113.7, 198.51.100.9"}
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": PASSWORD}, headers=pretending).status_code == 429
    mike = {"x-forwarded-for": "203.0.113.7"}
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": PASSWORD}, headers=mike).status_code == 200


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
    assert client.post("/api/login", json={"email": "mike@zeenote.ai", "password": PASSWORD}).status_code == 429


@pytest.mark.parametrize("password", ["", "zeenote", "short", "passwordpassword", "zeenote-zeenote"])
def test_the_api_doesnt_start_without_an_admin_password_of_its_own(database, monkeypatch, password):
    monkeypatch.setattr(db, "ADMIN_PASSWORD", password)
    app = main.create_app(database)
    try:
        with pytest.raises(RuntimeError, match="ZEENOTE_ADMIN_PASSWORD"):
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
    assert client.get("/api/me", headers=from_link(client, admin, "ceo@bigcorp.ai")).json()["company"] == "BigCorp"
    assert "ceo@bigcorp.ai" not in [person["email"] for person in client.get(f"/api/teams/{cova}/people", headers=dan).json()]


def test_an_email_someone_signed_in_with_stays_theirs(client):
    dan, admin = sign_in(client, "dan"), sign_in(client, "admin")
    cova = team_id(client, dan, "Cova Team")
    client.put(f"/api/teams/{cova}/people", headers=dan, json={"name": "Paul", "email": "paul@x.ai", "role": "Manager"})
    from_link(client, dan, "paul@x.ai")  # Paul uses ZeeNote, without a report yet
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
