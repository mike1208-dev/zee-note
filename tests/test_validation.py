import json
from types import SimpleNamespace

import pytest

from checker.basic_checks import must_contain, pattern
from checker.report import run_checks
from checker.result import FAIL, PASS, SKIP
from checker.styles import Style, load_styles
from checker.validation import validate_style

# --- Validation -------------------------------------------------------------------------------


def test_example_rule_files_are_valid():
    for style in load_styles().values():
        assert validate_style(style) == [], style.id


def test_validation_finds_problems():
    style = Style(
        id="Bad ID",
        name="",
        rules=[
            {"id": "a", "check": "llm"},
            {"id": "a", "check": "no_secrets"},
            {"id": "b", "check": "pattern", "pattern": "("},
            {"id": "c", "check": "spellcheck"},
            {"id": "d", "check": "word_count", "min": 100, "max": 10},
        ],
    )
    text = " ".join(validate_style(style))
    for expected in ["Style ID", "name is required", "'question' is required", "used twice", "not a valid regular expression", "unknown check type", "minimum is larger"]:
        assert expected in text


@pytest.mark.parametrize(
    "rule",
    [
        {"check": "word_count", "min": "50", "max": 100},
        {"check": "long_sentences", "max_words": None},
        {"check": "mention_at_top", "lines": 0},
        {"check": "required_sections", "sections": "Today"},
        {"check": "required_sections", "sections": [[]]},
        {"check": "must_contain", "phrases": [["a"]]},
        {"check": "pattern", "pattern": ["a"]},
        {"check": "llm", "question": 3},
        {"check": "no_secrets", "title": 5},
    ],
)
def test_validation_finds_wrong_types(rule):
    assert validate_style(Style(id="s", name="S", rules=[{"id": "a", **rule}]))


# --- New check types and safe running ---------------------------------------------------------


def test_must_contain():
    rule = {"id": "link", "phrases": ["Ticket:", "Reviewed by"]}
    assert must_contain("Ticket: ABC-1\nreviewed by Dan", rule).status == PASS
    result = must_contain("Ticket: ABC-1", rule)
    assert result.status == FAIL and "Reviewed by" in result.message


def test_pattern_must_match_and_must_not_match():
    ticket = {"id": "ticket", "pattern": r"[A-Z]+-\d+", "label": "ticket number"}
    assert pattern("Fixes ABC-123", ticket).status == PASS
    assert "No ticket number found" in pattern("Fixes the bug", ticket).message

    no_ip = {"id": "no_ip", "pattern": r"\b\d{1,3}(\.\d{1,3}){3}\b", "must": "not_match", "label": "an IP address"}
    result = pattern("Server\nat 10.0.0.12", no_ip)
    assert result.status == FAIL and result.where == "line 2"


def test_broken_rule_is_skipped_not_crashed():
    style = Style(id="t", name="Test", rules=[{"id": "x", "check": "pattern", "pattern": "("}])
    [result] = run_checks("text", style, use_llm=False)
    assert result.status == SKIP and "error" in result.message


def test_a_pattern_that_could_freeze_the_app_is_refused_and_never_run():
    rule = {"id": "words", "check": "pattern", "pattern": r"^(\w+\s?)+$", "must": "not_match"}
    assert any("too long to check" in problem for problem in validate_style(Style("t", "Test", [rule])))
    assert pattern("a" * 40 + "!", rule).status == SKIP  # an older saved rule isn't run either
    ip = {"id": "ip", "check": "pattern", "pattern": r"\b\d{1,3}(\.\d{1,3}){3}\b"}
    assert validate_style(Style("t", "Test", [ip])) == []  # a fixed count is fine


def test_must_and_ids_are_checked_exactly():
    odd = {"id": "x", "check": "pattern", "pattern": "x", "must": "never"}
    assert any("'must'" in problem for problem in validate_style(Style("t", "Test", [odd])))
    assert any("ID must" in problem for problem in validate_style(Style("t", "Test", [{"id": "abc\n", "check": "llm", "question": "q"}])))


def test_after_the_ai_limit_the_other_ai_rules_dont_ask_again():
    class Limited:
        calls = 0

        def create(self, **kwargs):
            Limited.calls += 1
            error = Exception("Rate limit reached")
            error.status_code = 429
            raise error

    client = SimpleNamespace(chat=SimpleNamespace(completions=Limited()))
    rules = [{"id": f"r{n}", "check": "llm", "question": "Is it fine?"} for n in range(4)]
    results = run_checks("Some report", Style("t", "Test", rules), client=client)
    assert Limited.calls == 1 and all(result.status == SKIP and "limit" in result.message for result in results)


def test_a_key_never_goes_to_the_ai_even_without_the_secrets_rule():
    asked = []
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kwargs: asked.append(kwargs))))
    rules = [{"id": "q", "check": "llm", "question": "Is it fine?"}]  # no no_secrets rule
    [result] = run_checks("token: ghp_" + "a" * 36, Style("t", "Test", rules), client=client)
    assert result.status == SKIP and "secret" in result.message and not asked


def test_ai_rules_are_asked_at_the_same_time_and_kept_in_order():
    import threading
    import time

    running, most = [0], [0]
    lock = threading.Lock()

    def create(**kwargs):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.05)
        with lock:
            running[0] -= 1
        question = kwargs["messages"][0]["content"]
        verdict = "pass" if "Rule 2" not in question else "fail"
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"verdict": verdict, "reason": "r", "quote": ""})))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    rules = [{"id": f"r{n}", "check": "llm", "question": f"Rule {n}?"} for n in range(6)]
    results = run_checks("A short report", Style("t", "Test", rules), client=client)
    assert [result.rule_id for result in results] == [f"r{n}" for n in range(6)]
    assert [result.status for result in results][2] == FAIL and most[0] > 1


@pytest.mark.parametrize("risky", [r"^((\w+)\s?)+$", r"((a+))+", r"(?:(x*)y?)*"])
def test_a_repeat_inside_a_repeat_is_found_at_any_depth(risky):
    from checker.basic_checks import risky_pattern

    assert risky_pattern(risky)


@pytest.mark.parametrize("fine", [r"\d{1,3}(\.\d{1,3}){3}", r"[A-Z]+-\d+", r"([(+*])+", r"(ab)+", r"\(\w+\)+"])
def test_usual_patterns_are_fine(fine):
    from checker.basic_checks import risky_pattern

    assert not risky_pattern(fine)


def test_a_slow_pattern_that_isnt_found_still_stops_in_time():
    import time

    rule = {"id": "slow", "check": "pattern", "pattern": r"^(a|aa)+$", "must": "not_match"}
    start = time.monotonic()
    result = pattern("a" * 60 + "b", rule)
    assert result.status == SKIP and "too long" in result.message and time.monotonic() - start < 5
