import sys
import types

from api import alerts


def test_an_error_is_sent_without_notes_tokens_or_variables():
    notes = "yesterday: fixed issue 95, pr 102 merged " * 20
    event = {
        "request": {
            "url": "https://zeenote-api.onrender.com/api/teams/3/people/alice%40corp.com",
            "method": "POST",
            "data": {"notes": notes},
            "query_string": "id=42&code=secret",
            "cookies": {"session": "x"},
            "env": {"REMOTE_ADDR": "1.2.3.4"},
            "headers": {"Authorization": "Bearer token", "Cookie": "x", "User-Agent": "Chrome", "Content-Type": "application/json"},
        },
        "user": {"email": "mike@zeenote.ai", "ip_address": "1.2.3.4"},
        "breadcrumbs": {"values": [{"message": notes}]},
        "extra": {"notes": notes},
        "exception": {"values": [{"type": "ValueError", "value": notes, "stacktrace": {"frames": [{"function": "write", "lineno": 640, "vars": {"notes": notes}}]}}]},
        "threads": {"values": [{"stacktrace": {"frames": [{"function": "run", "vars": {"notes": notes}}]}}]},
    }
    sent = alerts.scrub(event)
    assert sent["request"] == {"url": "https://zeenote-api.onrender.com/api/teams/3/people/[email]", "method": "POST", "headers": {"User-Agent": "Chrome", "Content-Type": "application/json"}}
    assert not {"user", "breadcrumbs", "extra"} & sent.keys()
    error = sent["exception"]["values"][0]
    assert error["type"] == "ValueError" and "value" not in error  # a message can quote the notes
    assert error["stacktrace"]["frames"] == [{"function": "write", "lineno": 640}]  # where it broke, without values
    assert sent["threads"]["values"][0]["stacktrace"]["frames"] == [{"function": "run"}]


def test_an_email_in_the_address_is_cut_out():
    for address in ("https://x/api/teams/3/people/alice@corp.com", "https://x/api/teams/3/people/alice%40corp.com?x=1"):
        url = alerts.scrub({"request": {"url": address}})["request"]["url"]
        assert "alice" not in url and url.startswith("https://x/api/teams/3/people/[email]")
    assert alerts.scrub({"request": {"url": "https://x/api/reports/7"}})["request"]["url"] == "https://x/api/reports/7"


def test_an_error_without_a_request_is_sent_as_it_is():
    event = {"level": "error", "exception": {"values": [{"type": "KeyError", "value": "'repos'"}]}, "message": "x"}
    assert alerts.scrub(event) == {"level": "error", "exception": {"values": [{"type": "KeyError"}]}}


def test_sentry_starts_only_with_a_dsn(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "sentry_sdk", types.SimpleNamespace(init=lambda **options: calls.append(options)))
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    monkeypatch.delenv("SENTRY_ENVIRONMENT", raising=False)
    assert alerts.start() is False and calls == []  # this computer and the tests: nothing sent
    monkeypatch.setenv("SENTRY_DSN", "https://key@o1.ingest.sentry.io/1")
    assert alerts.start() is True
    options = calls[0]
    collected = options["data_collection"]
    assert collected["user_info"] is False and collected["http_bodies"] == [] and collected["stack_frame_variables"] is False
    assert collected["cookies"] == collected["url_query_params"] == {"mode": "off"} and collected["database_query_data"] is False
    assert collected["http_headers"]["request"] == {"mode": "allowlist", "terms": ["content-type", "origin", "user-agent"]}
    assert options["max_request_body_size"] == "never" and options["before_send"] is alerts.scrub
    assert options["before_breadcrumb"]({"message": "x"}, {}) is None and options["environment"] == "production"
    assert options["before_send_log"]({"body": "signed in: alice@corp.com"}, {}) is None  # no log lines
