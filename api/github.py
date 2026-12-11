"""
ZeeNote's GitHub App: it reads a team's PRs and issues, so the writer knows their titles and states without asking.

The App is registered once on GitHub (DEPLOY.md), with read-only access to Metadata, Issues and Pull requests. A team's
manager installs it on their account or organization; ZeeNote keeps only the installation's ID. For each call, the API
signs a short JWT with the App's private key and trades it for an installation token that lasts an hour. No person's
token is ever kept.

Everything here fails quietly to None: without GitHub, the writer checks the notes as it always did.
"""

import base64
import json
import logging
import os
import re
import time

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from checker.github import Facts, from_graphql

log = logging.getLogger("uvicorn.error")  # in the API's own output; never a code, key or token

API = "https://api.github.com"
TIMEOUT = 8  # seconds: a slow GitHub mustn't hold the report up for long
MOST_NUMBERS = 30  # looked up at once: more than any daily report has


def settings() -> dict[str, str]:
    # "\n" written as two characters, as a .env file or Render's dashboard keeps a PEM key on one line
    key = os.getenv("GITHUB_APP_PRIVATE_KEY", "").replace("\\n", "\n").strip()
    return {
        "id": os.getenv("GITHUB_APP_ID", "").strip(),
        "slug": os.getenv("GITHUB_APP_SLUG", "").strip(),
        "client_id": os.getenv("GITHUB_APP_CLIENT_ID", "").strip(),
        "client_secret": os.getenv("GITHUB_APP_CLIENT_SECRET", "").strip(),
        "key": key,
    }


def configured() -> bool:
    return all(settings().values())


def install_url() -> str:
    return f"https://github.com/apps/{settings()['slug']}/installations/new" if configured() else ""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def app_jwt(now: float | None = None) -> str:
    """
    The App's own token, signed with its private key (RS256), as GitHub asks: at most 10 minutes long, and dated a
    minute back in case the clocks differ.
    """
    now = int(time.time() if now is None else now)
    header = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    payload = _b64(json.dumps({"iat": now - 60, "exp": now + 540, "iss": settings()["id"]}).encode())
    key = serialization.load_pem_private_key(settings()["key"].encode(), password=None)
    signature = key.sign(f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{payload}.{_b64(signature)}"


_tokens: dict[int, tuple[str, float]] = {}  # installation -> (token, when it stops working), kept in memory


def _client() -> httpx.Client:
    # one more try when the connection itself fails, as a busy network or a VPN sometimes makes it
    return httpx.Client(
        base_url=API, timeout=TIMEOUT, transport=httpx.HTTPTransport(retries=1), headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    )


PAGES = 10  # at most 1,000 repos or installations: more than any team reports on


def _every(http: httpx.Client, path: str, key: str, headers: dict) -> list[dict]:
    """
    Every item of a list GitHub sends 100 at a time ("repositories" or "installations"), page by page.
    """
    items: list[dict] = []
    for page in range(1, PAGES + 1):
        reply = http.get(path, params={"per_page": 100, "page": page}, headers=headers)
        reply.raise_for_status()
        found = reply.json().get(key, [])
        items += found
        if len(found) < 100:
            break
    return items


def installation_token(installation: int) -> str:
    token, until = _tokens.get(installation, ("", 0))
    if token and until - time.time() > 300:  # five minutes to spare, so it never ends in the middle of a report
        return token
    with _client() as http:
        reply = http.post(f"/app/installations/{installation}/access_tokens", headers={"Authorization": f"Bearer {app_jwt()}"})
    reply.raise_for_status()
    token = reply.json()["token"]
    _tokens[installation] = (token, time.time() + 3600)
    return token


_gone: set[int] = set()  # installations GitHub says no longer exist: the app was uninstalled there
_down: set[int] = set()  # installations whose last repos call failed: GitHub isn't asked more about them for now


def gone(installation: int) -> bool:
    return installation in _gone


def down(installation: int) -> bool:
    return installation in _down


def _missing(installation: int, e: Exception) -> bool:
    """
    Whether GitHub answered that the installation doesn't exist (404). Then nothing about it is kept, and the API shows
    the connections to it as not connected until it restarts. They aren't deleted: a 404 also comes from another App's
    ID and key set by mistake, and the connections work again once they're fixed.
    """
    if not (isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 404):
        return False
    _gone.add(installation)
    for kept in (_tokens, _repos, _pages):
        kept.pop(installation, None)
    return True


_pages: dict[int, tuple[str, float]] = {}  # installation -> (its settings page on GitHub, when GitHub said so)
PAGE_FOR = 3600  # seconds: an organization's new name shows within the hour


def settings_page(installation: int) -> str:
    """
    GitHub's settings page of the installation, where the owner of its account or organization changes its repos or
    uninstalls the app; GitHub checks who may. "" when GitHub doesn't answer, and then it isn't asked again for two
    minutes, so a slow GitHub doesn't slow each Write report down.
    """
    page, when = _pages.get(installation, ("", 0))
    if time.time() - when < (PAGE_FOR if page else REPOS_FOR):
        return page
    try:
        with _client() as http:
            reply = http.get(f"/app/installations/{installation}", headers={"Authorization": f"Bearer {app_jwt()}"})
        reply.raise_for_status()
        page = reply.json().get("html_url") or ""
    except Exception as e:  # GitHub, or a key it can't use: the page opens without the link
        if not _missing(installation, e):
            log.warning("GitHub: reading the installation's page failed: %s", type(e).__name__)
            _pages[installation] = ("", time.time())
        return ""
    page = page if page.startswith("https://github.com/") else ""
    _pages[installation] = (page, time.time())
    return page


_repos: dict[int, tuple[list[str], float]] = {}  # installation -> (its repos, when GitHub said so), kept in memory
REPOS_FOR = 120  # seconds: Write report asks each time it opens; short, so repos chosen on GitHub show soon


def repos(installation: int, fresh: bool = False) -> list[str] | None:
    """
    The repos the installation may read, such as ["acme/app"], or None when GitHub doesn't answer and they were never
    known. Kept for two minutes, and the last ones known are used while GitHub doesn't answer. fresh: asked again now,
    as after coming back from GitHub, where repos were just chosen or the app uninstalled. Then a new token is asked
    for too: a kept one doesn't show that the installation is gone.
    """
    known, when = _repos.get(installation, (None, 0))
    if known is not None and not fresh and time.time() - when < REPOS_FOR:
        return known
    if fresh:
        _tokens.pop(installation, None)
    try:
        with _client() as http:
            found = sorted(repo["full_name"] for repo in _every(http, "/installation/repositories", "repositories", {"Authorization": f"Bearer {installation_token(installation)}"}))
    except Exception as e:  # GitHub, or a key it can't use: the page still opens, with the repos known
        if _missing(installation, e):
            return None
        log.warning("GitHub: reading the repos failed: %s", type(e).__name__)
        _down.add(installation)
        return known
    _down.discard(installation)
    _repos[installation] = (found, time.time())
    return found


def authorize_url() -> str:
    """
    GitHub's sign-in page for the App, for a team whose account already has it installed: GitHub then opens the
    install's settings instead of sending the person back, so they sign in to say which install is theirs.
    """
    return f"https://github.com/login/oauth/authorize?client_id={settings()['client_id']}" if configured() else ""


def installations_seen(code: str, chosen: int | None = None) -> dict[int, dict] | None:
    """
    The App's installations the person can see, each with its account ("acme"). The one chosen, or the only one, also
    has "repos": those in it the person can open, such as ["acme/app"], so their reports read only those. GitHub sends
    the code with them after the install or the sign-in; it's traded for their token, used once and never kept. So no
    one can connect to an installation that isn't theirs by sending its number, nor read a repo in it they can't open.
    None when GitHub fails or the code isn't good.
    """
    try:
        with _client() as http:
            reply = http.post(
                "https://github.com/login/oauth/access_token",
                data={"client_id": settings()["client_id"], "client_secret": settings()["client_secret"], "code": code},
                headers={"Accept": "application/json"},
            )
            reply.raise_for_status()
            token = reply.json().get("access_token")
            if not token:
                log.warning("GitHub: the sign-in code was refused (%s)", reply.json().get("error", "no token"))
                return None
            mine = {"Authorization": f"Bearer {token}"}
            seen = _every(http, "/user/installations", "installations", mine)
            found = {item["id"]: {"account": (item.get("account") or {}).get("login", "")} for item in seen if isinstance(item.get("id"), int)}
            target = chosen if chosen in found else next(iter(found)) if not chosen and len(found) == 1 else None
            if target:
                found[target]["repos"] = sorted(repo["full_name"] for repo in _every(http, f"/user/installations/{target}/repositories", "repositories", mine))
        log.info("GitHub: the person can see %s", {key: value["account"] for key, value in found.items()} or "no installation")
        return found
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        log.warning("GitHub: checking the sign-in failed: %s %s", type(e).__name__, str(e)[:120])
        return None


NUMBER = re.compile(r"^\d{1,7}$")


def lookup(installation: int, repo: str, numbers: list[str]) -> Facts | None:
    """
    What GitHub has for each number in the repo ("acme/app"), with one request: a PR or an issue, or None when the repo
    has no such number. None in all when the repo can't be read or GitHub doesn't answer.
    """
    # "#0123" is asked as 123, as GraphQL refuses a number with a leading zero, and answered for "0123" too
    asked = {number: str(int(number)) for number in dict.fromkeys(number for number in numbers if NUMBER.match(number)) if int(number)}
    numbers = list(dict.fromkeys(asked.values()))[:MOST_NUMBERS]
    owner, _, name = repo.partition("/")
    if not numbers or not owner or not name:
        return None
    fields = (
        "__typename ... on Issue { title state stateReason }"
        " ... on PullRequest { title state merged isDraft reviewDecision closingIssuesReferences(first: 5) { nodes { number } } }"
    )
    query = "query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { " + " ".join(
        f"n{number}: issueOrPullRequest(number: {number}) {{ {fields} }}" for number in numbers
    ) + " } }"
    try:
        with _client() as http:
            reply = http.post("/graphql", json={"query": query, "variables": {"owner": owner, "name": name}}, headers={"Authorization": f"Bearer {installation_token(installation)}"})
        reply.raise_for_status()
        found = (reply.json().get("data") or {}).get("repository")
    except Exception as e:  # GitHub, or a key it can't use: the report is written without it
        log.warning("GitHub: the lookup failed: %s", type(e).__name__)
        return None
    if found is None:  # a repo the App can't read, or that doesn't exist
        return None
    facts = {number: from_graphql(found.get(f"n{number}")) for number in numbers}
    return {**facts, **{written: facts[number] for written, number in asked.items() if number in facts}}
