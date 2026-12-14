import os

import pytest

# Sentry is off in the tests, whatever .env says: set before api.main is imported, its load_dotenv() keeps it
os.environ["SENTRY_DSN"] = ""


@pytest.fixture(autouse=True)
def no_local_model(monkeypatch):
    """
    The tests use Groq's model unless they set up the local one, whatever .env says.
    """
    for name in ("LOCAL_MODEL_PATH", "LOCAL_MODEL_REPO", "LOCAL_MODEL_FILE"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def no_github_app(monkeypatch):
    """
    ZeeNote's GitHub App isn't set up in the tests unless they set it up, whatever .env says.
    """
    for name in ("GITHUB_APP_ID", "GITHUB_APP_SLUG", "GITHUB_APP_CLIENT_ID", "GITHUB_APP_CLIENT_SECRET", "GITHUB_APP_PRIVATE_KEY"):
        monkeypatch.delenv(name, raising=False)
