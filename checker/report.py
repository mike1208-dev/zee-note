from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from checker import basic_checks, llm_checks, local_model
from checker.result import ICONS, PASS, SKIP, CheckResult
from checker.styles import Style


AI_AT_ONCE = 4  # AI rules asked at the same time


LOCAL_OFF = "AI checks are off with the local model, which isn't trained for them yet."  # not a point to check: nobody can answer it


def run_checks(
    text: str,
    style: Style,
    use_llm: bool = True,
    model: str | None = None,
    client=None,
) -> list[CheckResult]:
    """
    Runs every rule of the style on the text, and gives the results in the order of the rules. model: llm_checks.app_model() by default.
    """
    # the web app's local model is trained to write reports, not to check rules, and is slow at it: no AI checks with it
    # until it's scored on them. A model chosen by name (the Streamlit pages) is still asked
    untrained = model is None and llm_checks.app_model() == local_model.MODEL_ID
    model = model or llm_checks.app_model()
    # whatever the rules are, a text that may hold a key or a password never goes to the AI service
    secret_found = basic_checks.no_secrets(text, {}).status != PASS
    results: list[CheckResult | None] = [None] * len(style.rules)
    ai = []  # the AI rules to ask
    for i, rule in enumerate(style.rules):
        check = rule.get("check")
        if check == "llm":
            if not use_llm:
                results[i] = CheckResult.from_rule(rule, SKIP, message="AI checks are turned off.")
            elif untrained:
                results[i] = CheckResult.from_rule(rule, SKIP, message=LOCAL_OFF)
            elif secret_found and model != local_model.MODEL_ID:
                message = "Not sent to the AI service, because the text may contain a secret. Remove it and check again."
                results[i] = CheckResult.from_rule(rule, SKIP, message=message)
            else:
                ai.append(i)
        elif check in basic_checks.CHECKS:
            try:
                results[i] = basic_checks.CHECKS[check](text, rule)
            except Exception as e:  # a badly edited rule must not break the whole report
                results[i] = CheckResult.from_rule(rule, SKIP, message=f"This rule has an error: {e}")
        else:
            results[i] = CheckResult.from_rule(rule, SKIP, message=f"Unknown check type '{check}' in the rules file.")
    if ai:
        ask = lambda i: llm_checks.llm_check(text, style.rules[i], model=model, client=client)  # noqa: E731
        # The first one alone: if the service's limit is reached, the others don't ask it again
        results[ai[0]] = first = ask(ai[0])
        if first.status == SKIP and "limit" in first.message:
            for i in ai[1:]:
                results[i] = CheckResult.from_rule(style.rules[i], SKIP, message=first.message)
        else:
            # the others at the same time, so many rules don't add up to minutes. A model inside the app runs one at a time
            with ThreadPoolExecutor(max_workers=1 if model == local_model.MODEL_ID else AI_AT_ONCE) as pool:
                for i, result in zip(ai[1:], pool.map(ask, ai[1:])):
                    results[i] = result
    return results


def count(results: list[CheckResult], status: str) -> int:
    return sum(r.status == status for r in results)


def summary(results: list[CheckResult]) -> str:
    skipped = count(results, SKIP)
    text = f"{count(results, PASS)} / {len(results) - skipped} rules passed"
    return text + (f" ({skipped} skipped)" if skipped else "")


def to_dataframe(results: list[CheckResult]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"Result": ICONS[r.status], "Rule": r.title, "Where": r.where, "Why / suggested fix": r.message}
            for r in results
        ]
    )
