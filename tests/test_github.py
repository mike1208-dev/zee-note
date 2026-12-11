import base64
import json
from datetime import date

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from api import github
from checker.github import Found, from_graphql
from checker.writer import extract
from tests.test_writer import ANSWER, FakeClient, asked


def write(notes, answer, facts, **answers):
    return extract(notes, client=FakeClient({**ANSWER, **answer}), day=date(2026, 11, 25), github=facts, **answers)


def test_github_gives_a_prs_title_issue_and_status_so_none_is_asked():
    answer = {"done": [{"task": "", "refs": [{"ref": "PR #140", "status": ""}]}], "plans": [{"task": "Write the tests"}]}
    notes = "yesterday: pr 140\ntoday: write the tests\nno blockers"
    without = write(notes, answer, None)
    assert asked(without, "What is the title of") and asked(without, "Which issue is this PR for?")
    facts = {"140": Found("pr", "[FIX] Keep the date after a page change", "Merged", ["131"])}
    draft = write(notes, answer, facts)
    item = draft.done[0]
    assert (item.issue, item.label, item.task, item.ref_statuses) == ("131", "FIX", "Keep the date after a page change", {"PR #140": "Merged"})
    assert not asked(draft, "What is the title of") and not asked(draft, "Which issue is this PR for?") and not asked(draft, "What is the status of the PR")
    assert "Keep the date" not in draft.notes  # GitHub's words aren't kept as if the person wrote them


def test_a_title_that_only_names_the_number_gets_githubs():
    answer = {
        "done": [{"task": "Worked on issue-48", "issue": "48", "refs": [{"ref": "PR #49", "status": "In review"}]}],
        "plans": [{"task": "Work on issue-45", "issue": "45"}, {"task": "Write the tests for the login page", "issue": "33"}],
    }
    notes = "yesterday: worked on issue-48, pr 49 in review\ntoday: issue-45, issue-33 write the tests for the login page\nno blockers"
    facts = {"48": Found("issue", "[FEAT] Read PR and issue details from GitHub", "Open"), "49": Found("pr", "feat: read PR details", "In review", ["48"]),
             "45": Found("issue", "[FEAT] Edit the daily report like Slack", "Open"), "33": Found("issue", "[CHORE] Know when the live app breaks", "Open")}
    draft = write(notes, answer, facts)
    assert [(item.label, item.task) for item in [*draft.done, *draft.plans]] == [
        ("FEAT", "Read PR and issue details from GitHub"), ("FEAT", "Edit the daily report like Slack"), ("", "Write the tests for the login page")]  # the person's own words stay
    assert write(notes, answer, None).done[0].task == "Worked on issue-48"  # without GitHub, as before
    assert not asked(draft, "It isn't clearly in your notes")  # GitHub's title isn't in the notes, and needn't be


def test_the_notes_status_stays_and_github_only_fills_a_missing_one():
    answer = {"done": [{"task": "Fixed the booking date", "issue": "95", "refs": [{"ref": "PR #102", "status": "In review"}]}], "plans": [{"task": "Write the tests"}]}
    notes = "yesterday: issue 95 fixed the booking date, pr 102 in review\ntoday: write the tests\nno blockers"
    draft = write(notes, answer, {"95": Found("issue", "Booking date", "Open"), "102": Found("pr", "Booking date", "Merged", ["95"])})
    assert draft.done[0].ref_statuses == {"PR #102": "In review"}  # yesterday it was in review, as the notes say


def test_a_pr_changes_were_asked_for_on_is_in_review():
    answer = {"done": [{"task": "Fixed the booking date", "issue": "95", "refs": [{"ref": "PR #102", "status": ""}]}], "plans": [{"task": "Write the tests"}]}
    notes = "yesterday: issue 95 fixed the booking date, pr 102\ntoday: write the tests\nno blockers"
    draft = write(notes, answer, {"95": Found("issue", "Booking date", "Open"), "102": Found("pr", "Booking date", "Changes requested", ["95"])})
    assert draft.done[0].ref_statuses == {"PR #102": "In review"}  # a report's word, not GitHub's


def test_a_reviewed_pr_doesnt_give_its_issue():
    answer = {"done": [{"task": "Reviewed Dan's booking fix", "refs": [{"ref": "PR #102", "status": "Approved"}]}], "plans": [{"task": "Write the tests"}]}
    notes = "yesterday: reviewed pr 102, dan's booking fix\ntoday: write the tests\nno blockers"
    draft = write(notes, answer, {"102": Found("pr", "Booking date", "In review", ["95"])})
    assert draft.done[0].issue == ""  # someone else's work: its issue isn't the person's


def test_a_link_to_another_repo_isnt_looked_up_in_this_one():
    answer = {"done": [{"task": "", "refs": [{"ref": "https://github.com/other/app/pull/140", "status": ""}]}], "plans": [{"task": "Write the tests"}]}
    notes = "yesterday: https://github.com/other/app/pull/140\ntoday: write the tests\nno blockers"
    facts = {"140": Found("pr", "Something else in this repo", "Merged", ["131"])}
    draft = write(notes, answer, facts, repo="acme/app")
    assert (draft.done[0].issue, draft.done[0].task) == ("", "")  # #140 here is another PR


def test_an_issue_closed_on_github_is_done():
    answer = {"done": [{"task": "Fixed the booking date", "issue": "95", "status": ""}], "plans": [{"task": "Write the tests"}]}
    notes = "yesterday: issue 95 fixed the booking date\ntoday: write the tests\nno blockers"
    assert asked(write(notes, answer, None), "What is the status (Done or In progress)?")
    draft = write(notes, answer, {"95": Found("issue", "Booking date", "Done")})
    assert draft.done[0].status == "Done" and not asked(draft, "What is the status (Done or In progress)?")
    draft = write(notes, answer, {"95": Found("issue", "Booking date", "Open")})
    assert asked(draft, "What is the status (Done or In progress)?")  # an open issue says nothing about yesterday's work


def test_a_pr_the_notes_call_merged_but_github_doesnt_is_asked_about():
    answer = {"done": [{"task": "Fixed the booking date", "issue": "95", "refs": [{"ref": "PR #102", "status": "Merged"}]}], "plans": [{"task": "Write the tests"}]}
    notes = "yesterday: issue 95 fixed the booking date, pr 102 merged\ntoday: write the tests\nno blockers"
    draft = write(notes, answer, {"95": Found("issue", "Booking date", "Open"), "102": Found("pr", "Booking date", "Changes requested", ["95"])})
    assert "Your notes say this PR is merged, but GitHub says it isn't. Which is right? PR #102 (GitHub: Changes requested)" in draft.questions
    assert draft.done[0].ref_statuses == {"PR #102": "Merged"}  # asked, never changed
    draft = write(notes, answer, {"95": Found("issue", "Booking date", "Done"), "102": Found("pr", "Booking date", "Merged", ["95"])})
    assert not asked(draft, "Your notes say this PR is merged")
    draft = write(notes, answer, {"95": Found("issue", "Booking date", "Open"), "102": Found("pr", "Booking date", "Closed", ["95"])})
    assert asked(draft, "Your notes say this PR is merged")  # closed without a merge


def test_an_answer_to_a_github_question_stands_and_isnt_asked_again():
    answer = {"done": [{"task": "Fixed the booking date", "issue": "95", "refs": [{"ref": "PR #102", "status": "Merged"}]}], "plans": [{"task": "Write the tests"}]}
    notes = "yesterday: issue 95 fixed the booking date, pr 102 merged\ntoday: write the tests\nno blockers"
    facts = {"95": Found("issue", "Booking date", "Open"), "102": Found("pr", "Booking date", "Changes requested", ["95"])}
    for said, status in (("Merged", "Merged"), ("Not merged yet", "In review")):
        draft = write(notes, answer, facts, pr_statuses={"PR #102 (GitHub: Changes requested)": said})
        assert not asked(draft, "Your notes say this PR is merged") and draft.done[0].ref_statuses == {"PR #102": status}
        assert "GitHub:" not in draft.notes  # GitHub's words never become the person's notes

    answer = {"done": [{"task": "Fixed the booking date", "issue": "95", "status": "Done"}], "plans": [{"task": "Add the email check", "issue": "96"}]}
    notes = "yesterday: issue 95 fixed the booking date, done\ntoday: issue 96 add the email check\nno blockers"
    facts = {"95": Found("issue", "Booking date", "Done"), "96": Found("issue", "Email check", "Done")}
    draft = write(notes, answer, facts, days={"issue-96": "Still a plan for today"})
    assert not asked(draft, "This is finished on GitHub already") and [item.issue for item in draft.plans] == ["96"]

    answer = {"done": [{"task": "Fixed the booking date", "issue": "48", "refs": [{"ref": "PR #50", "status": "In review"}]}], "plans": [{"task": "Write the tests"}]}
    notes = "yesterday: issue 48 fixed the booking date, pr 50 in review\ntoday: write the tests\nno blockers"
    facts = {"48": Found("issue", "Booking date", "Open"), "50": Found("pr", "Edit like Slack", "In review", ["45"])}
    draft = write(notes, answer, facts, issues={"PR #50 (on GitHub it closes issue-45)": "48"})
    assert not asked(draft, "This PR is under another issue") and draft.done[0].issue == "48"


def test_a_plan_github_says_is_finished_is_asked_about():
    answer = {"done": [{"task": "Fixed the booking date", "issue": "95", "status": "Done"}], "plans": [{"task": "Add the email check", "issue": "96"}, {"task": "Write the tests", "issue": "97"}]}
    notes = "yesterday: issue 95 fixed the booking date, done\ntoday: issue 96 add the email check, issue 97 write the tests\nno blockers"
    facts = {"95": Found("issue", "Booking date", "Done"), "96": Found("issue", "Email check", "Done"), "97": Found("issue", "Tests", "Open")}
    assert "This is finished on GitHub already. Is it still a plan for today? issue-96" in write(notes, answer, facts).questions


def test_a_pr_under_an_issue_it_doesnt_close_is_asked_about():
    answer = {"done": [{"task": "Fixed the booking date", "issue": "48", "refs": [{"ref": "PR #50", "status": "In review"}]}], "plans": [{"task": "Write the tests"}]}
    notes = "yesterday: issue 48 fixed the booking date, pr 50 in review\ntoday: write the tests\nno blockers"
    draft = write(notes, answer, {"48": Found("issue", "Booking date", "Open"), "50": Found("pr", "Edit like Slack", "In review", ["45"])})
    assert "This PR is under another issue in your notes. Which issue is it for? PR #50 (on GitHub it closes issue-45)" in draft.questions
    draft = write(notes, answer, {"48": Found("issue", "Booking date", "Open"), "50": Found("pr", "Booking date", "In review", ["48"])})
    assert not asked(draft, "This PR is under another issue")


def test_a_number_the_repo_doesnt_have_is_said():
    answer = {"done": [{"task": "Reviewed the login change", "refs": [{"ref": "PR #1170", "status": "Approved"}]}], "plans": [{"task": "Write the tests"}]}
    notes = "yesterday: reviewed the login change, pr 1170 approved\ntoday: write the tests\nno blockers"
    draft = write(notes, answer, {"1170": None})
    assert "#1170 isn't in the repo on GitHub. If it's a typo, fix it in your notes and click Check notes again." in draft.questions


@pytest.mark.parametrize(
    "node, kind, status",
    [
        ({"__typename": "PullRequest", "title": "A", "state": "MERGED", "merged": True}, "pr", "Merged"),
        ({"__typename": "PullRequest", "title": "A", "state": "OPEN", "isDraft": True}, "pr", "Draft"),
        ({"__typename": "PullRequest", "title": "A", "state": "OPEN", "reviewDecision": "APPROVED"}, "pr", "Approved"),
        ({"__typename": "PullRequest", "title": "A", "state": "OPEN", "reviewDecision": "CHANGES_REQUESTED"}, "pr", "Changes requested"),
        ({"__typename": "PullRequest", "title": "A", "state": "OPEN", "reviewDecision": None}, "pr", "In review"),
        ({"__typename": "PullRequest", "title": "A", "state": "CLOSED"}, "pr", "Closed"),
        ({"__typename": "Issue", "title": "A", "state": "CLOSED", "stateReason": "COMPLETED"}, "issue", "Done"),
        ({"__typename": "Issue", "title": "A", "state": "CLOSED", "stateReason": "NOT_PLANNED"}, "issue", "Closed"),
        ({"__typename": "Issue", "title": "A", "state": "OPEN"}, "issue", "Open"),
    ],
)
def test_github_states_in_a_reports_words(node, kind, status):
    found = from_graphql(node)
    assert (found.kind, found.status) == (kind, status)
    assert from_graphql(None) is None


@pytest.fixture
def app_key(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    for name, value in {"GITHUB_APP_ID": "123", "GITHUB_APP_SLUG": "zeenote", "GITHUB_APP_CLIENT_ID": "id", "GITHUB_APP_CLIENT_SECRET": "secret"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", pem.replace("\n", "\\n"))  # on one line, as in .env
    monkeypatch.setattr(github, "_tokens", {})
    monkeypatch.setattr(github, "_repos", {})
    monkeypatch.setattr(github, "_pages", {})
    monkeypatch.setattr(github, "_gone", set())
    monkeypatch.setattr(github, "_down", set())
    return key


def test_the_apps_token_is_signed_with_its_key(app_key):
    assert github.configured() and github.install_url() == "https://github.com/apps/zeenote/installations/new"
    assert github.authorize_url() == "https://github.com/login/oauth/authorize?client_id=id"
    header, payload, signature = github.app_jwt(now=1_000_000).split(".")
    app_key.public_key().verify(base64.urlsafe_b64decode(signature + "=="), f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())
    claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
    assert claims == {"iat": 999_940, "exp": 1_000_540, "iss": "123"}  # at most 10 minutes, as GitHub asks


def fake_github(monkeypatch, answer):
    sent = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if request.url.path.endswith("/access_tokens"):
            return httpx.Response(201, json={"token": "installation-token"})
        return answer(request)

    monkeypatch.setattr(github, "_client", lambda: httpx.Client(base_url=github.API, transport=httpx.MockTransport(handle)))
    return sent


def test_one_request_looks_up_every_number(app_key, monkeypatch):
    repository = {"n140": {"__typename": "PullRequest", "title": "Keep the date", "state": "MERGED", "merged": True, "closingIssuesReferences": {"nodes": [{"number": 131}]}}, "n9": None}
    sent = fake_github(monkeypatch, lambda request: httpx.Response(200, json={"data": {"repository": repository}}))
    facts = github.lookup(7, "acme/app", ["140", "9", "140", "x"])
    assert facts == {"140": Found("pr", "Keep the date", "Merged", ["131"]), "9": None}
    query = json.loads(sent[-1].content)
    assert query["variables"] == {"owner": "acme", "name": "app"} and "n140:" in query["query"] and "n9:" in query["query"]
    assert sent[-1].headers["Authorization"] == "Bearer installation-token"
    github.lookup(7, "acme/app", ["140"])
    assert sum(request.url.path.endswith("/access_tokens") for request in sent) == 1  # the token is used again while it lasts


def test_a_number_with_a_leading_zero_is_asked_without_it(app_key, monkeypatch):
    repository = {"n123": {"__typename": "Issue", "title": "Booking date", "state": "OPEN"}}
    sent = fake_github(monkeypatch, lambda request: httpx.Response(200, json={"data": {"repository": repository}}))
    facts = github.lookup(7, "acme/app", ["0123", "123"])
    assert "number: 123)" in json.loads(sent[-1].content)["query"] and "0123" not in json.loads(sent[-1].content)["query"]
    assert facts["0123"] == facts["123"] == Found("issue", "Booking date", "Open")


def test_a_key_github_cant_use_means_no_facts_not_a_failure(app_key, monkeypatch):
    monkeypatch.setattr(github, "installation_token", lambda installation: (_ for _ in ()).throw(TypeError("not an RSA key")))
    assert github.lookup(7, "acme/app", ["140"]) is None
    assert github.repos(7) is None


def test_every_page_of_repos_is_read(app_key, monkeypatch):
    names = [f"acme/repo{n:03}" for n in range(150)]

    def answer(request):
        page = int(request.url.params["page"])
        return httpx.Response(200, json={"repositories": [{"full_name": name} for name in names[(page - 1) * 100 : page * 100]]})

    fake_github(monkeypatch, answer)
    assert github.repos(7) == names


@pytest.mark.parametrize("answer", [lambda request: httpx.Response(200, json={"data": {"repository": None}}), lambda request: httpx.Response(502)])
def test_a_repo_github_wont_show_or_a_failure_means_no_facts(app_key, monkeypatch, answer):
    fake_github(monkeypatch, answer)
    assert github.lookup(7, "acme/app", ["140"]) is None
    assert github.lookup(7, "acme/app", []) is None


def test_the_code_shows_the_installations_the_person_can_see(app_key, monkeypatch):
    def answer(request):
        if request.url.path == "/login/oauth/access_token":
            return httpx.Response(200, json={"access_token": "user-token"})
        if request.url.path == "/user/installations":
            return httpx.Response(200, json={"installations": [{"id": 7, "account": {"login": "mike"}}, {"id": 9, "account": {"login": "acme"}}]})
        if request.url.path == "/user/installations/9/repositories":  # an organization member who can open one of its repos
            return httpx.Response(200, json={"repositories": [{"full_name": "acme/web"}]})
        return httpx.Response(404)

    sent = fake_github(monkeypatch, answer)
    assert github.installations_seen("code") == {7: {"account": "mike"}, 9: {"account": "acme"}}  # several, none chosen: no repos asked for
    assert github.installations_seen("code", 9) == {7: {"account": "mike"}, 9: {"account": "acme", "repos": ["acme/web"]}}
    assert all("/installation/" not in str(request.url) for request in sent)  # not the app's own list: only theirs


def test_a_bad_code_or_a_failure_shows_no_installations(app_key, monkeypatch):
    fake_github(monkeypatch, lambda request: httpx.Response(200, json={"error": "bad_verification_code"}))
    assert github.installations_seen("old") is None
    fake_github(monkeypatch, lambda request: httpx.Response(502))
    assert github.installations_seen("code") is None


def test_the_repos_are_kept_and_used_while_github_doesnt_answer(app_key, monkeypatch):
    answers = [httpx.Response(200, json={"repositories": [{"full_name": "acme/web"}, {"full_name": "acme/app"}]})]
    sent = fake_github(monkeypatch, lambda request: answers[0])
    assert github.repos(7) == ["acme/app", "acme/web"]
    answers[0] = httpx.Response(502)
    assert github.repos(7) == ["acme/app", "acme/web"]  # kept: GitHub isn't asked again so soon
    asked = len(sent)
    monkeypatch.setattr(github, "REPOS_FOR", 0)
    assert github.repos(7) == ["acme/app", "acme/web"] and len(sent) > asked  # asked again, failed: the last ones known
    assert github.repos(8) is None  # never known
    monkeypatch.setattr(github, "REPOS_FOR", 600)
    answers[0] = httpx.Response(200, json={"repositories": [{"full_name": "acme/new"}]})
    assert github.repos(7) == ["acme/app", "acme/web"] and github.repos(7, fresh=True) == ["acme/new"]  # chosen just now on GitHub


def test_the_installations_settings_page_is_read_once(app_key, monkeypatch):
    page = "https://github.com/organizations/acme/settings/installations/7"
    answers = [httpx.Response(200, json={"id": 7, "html_url": page})]
    sent = fake_github(monkeypatch, lambda request: answers[0])
    assert github.settings_page(7) == page
    assert sent[-1].url.path == "/app/installations/7" and sent[-1].headers["Authorization"].startswith("Bearer ")
    answers[0] = httpx.Response(502)
    assert github.settings_page(7) == page and len(sent) == 1  # kept: it doesn't change
    assert github.settings_page(8) == ""  # GitHub failed: no link
    asked = len(sent)
    assert github.settings_page(8) == "" and len(sent) == asked  # and not asked again so soon
    answers[0] = httpx.Response(200, json={"html_url": "https://evil.example/settings"})
    assert github.settings_page(9) == ""  # only a page on GitHub
    monkeypatch.setattr(github, "PAGE_FOR", 0)
    answers[0] = httpx.Response(200, json={"html_url": page.replace("acme", "acme-inc")})
    assert github.settings_page(7) == page.replace("acme", "acme-inc")  # an organization's new name shows


def test_an_uninstalled_installation_is_gone(app_key, monkeypatch):
    def answer(request):
        return httpx.Response(404, json={"message": "Not Found"})

    sent = fake_github(monkeypatch, answer)
    monkeypatch.setattr(github, "installation_token", lambda installation: (_ for _ in ()).throw(httpx.HTTPStatusError("gone", request=httpx.Request("POST", github.API), response=httpx.Response(404))))
    github._repos[7] = (["acme/app"], 0)
    assert github.repos(7) is None and github.gone(7)  # not the repos known before: it's uninstalled
    assert 7 not in github._repos
    github._gone.clear()
    assert github.settings_page(7) == "" and github.gone(7) and sent[-1].url.path == "/app/installations/7"
    assert not github.gone(8)


def test_a_fresh_read_asks_a_new_token_so_an_uninstall_shows(app_key, monkeypatch):
    uninstalled = []

    def handle(request):
        if request.url.path.endswith("/access_tokens"):
            return httpx.Response(404) if uninstalled else httpx.Response(201, json={"token": "installation-token"})
        return httpx.Response(401) if uninstalled else httpx.Response(200, json={"repositories": [{"full_name": "acme/app"}]})

    monkeypatch.setattr(github, "_client", lambda: httpx.Client(base_url=github.API, transport=httpx.MockTransport(handle)))
    assert github.repos(7) == ["acme/app"] and 7 in github._tokens
    uninstalled.append(True)  # the kept token stops working, and a new one isn't given
    assert github.repos(7, fresh=True) is None and github.gone(7)


def test_a_failed_repos_call_marks_the_installation_down(app_key, monkeypatch):
    answers = [httpx.Response(200, json={"repositories": [{"full_name": "acme/app"}]})]
    fake_github(monkeypatch, lambda request: answers[0])
    assert github.repos(7) == ["acme/app"] and not github.down(7)
    answers[0] = httpx.Response(502)
    assert github.repos(7, fresh=True) == ["acme/app"] and github.down(7)  # the repos known, but GitHub failed
    answers[0] = httpx.Response(200, json={"repositories": [{"full_name": "acme/app"}]})
    assert github.repos(7, fresh=True) == ["acme/app"] and not github.down(7)
