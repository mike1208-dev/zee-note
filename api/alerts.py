"""
Errors in the API go to Sentry when SENTRY_DSN is set (DEPLOY.md, step 6), so the team sees a problem before anyone
reports it. Only what fixing it needs is sent: the error's type, its stack trace (the code around each line) and which
address was called. Never the notes, reports, passwords, sign-in tokens or keys: no error messages, as one can quote the
notes, no request bodies, no headers but a few plain ones, no query strings, no cookies, no variables' values, no log
lines, and no user: an email in the address is cut out too.

Without SENTRY_DSN, as on this computer and in the tests, nothing is sent and Sentry isn't even loaded.
"""

import logging
import os
import re

log = logging.getLogger("uvicorn.error")

KEPT_HEADERS = {"user-agent", "content-type", "origin"}  # the rest can carry a sign-in token
EMAIL_IN_PATH = re.compile(r"[^/?#]*(@|%40)[^/?#]*")  # /api/teams/3/people/<email>: who it was


def scrub(event: dict, hint: dict | None = None) -> dict:
    """
    The error as Sentry gets it, without anything a person wrote or anything secret. Run on every error before it's sent.
    """
    request = event.get("request")
    if isinstance(request, dict):
        for name in ("data", "cookies", "query_string", "env"):
            request.pop(name, None)
        headers = request.get("headers") or {}
        request["headers"] = {key: value for key, value in headers.items() if key.lower() in KEPT_HEADERS} if isinstance(headers, dict) else {}
        if isinstance(request.get("url"), str):
            request["url"] = EMAIL_IN_PATH.sub("[email]", request["url"])
    for name in ("user", "breadcrumbs", "extra", "logentry", "message"):
        event.pop(name, None)
    for error in (event.get("exception") or {}).get("values") or []:
        error.pop("value", None)  # "broke on <notes>": the type and the line say where, without it
    # the error's stack trace, and the other threads' Sentry can add
    for part in ((event.get("exception") or {}).get("values") or []) + ((event.get("threads") or {}).get("values") or []):
        for frame in (part.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    return event


def start() -> bool:
    """
    Sends the API's errors to Sentry, when SENTRY_DSN is set. Whether it did.
    """
    dsn = os.getenv("SENTRY_DSN", "").strip()
    if not dsn:
        return False
    import sentry_sdk  # only here: without a DSN, the API runs without it

    sentry_sdk.init(
        dsn=dsn,
        environment=os.getenv("SENTRY_ENVIRONMENT", "").strip() or "production",
        # what Sentry gathers by itself, kept to the least; scrub() then checks each error again
        data_collection={
            "user_info": False,  # no users or addresses
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "allowlist", "terms": sorted(KEPT_HEADERS)}},
            "http_bodies": [],  # a request's body holds the notes, and a call to the AI holds them too
            "url_query_params": {"mode": "off"},
            "gen_ai": {"inputs": False, "outputs": False},
            "mcp": {"inputs": False, "outputs": False},
            "database_query_data": False,
            "stack_frame_variables": False,  # a variable can hold the notes
        },
        max_request_body_size="never",
        traces_sample_rate=0,  # errors only: no timing of every request, which the free plan limits
        before_send=scrub,
        before_breadcrumb=lambda crumb, hint: None,  # log lines and calls before the error: none kept
        before_send_log=lambda record, hint: None,  # Sentry sends every log line by itself (who signed in, accounts): none
    )
    log.info("Errors are sent to Sentry")
    return True
