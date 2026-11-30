import pytest


@pytest.fixture(autouse=True)
def no_local_model(monkeypatch):
    """
    The tests use Groq's model unless they set up the local one, whatever .env says.
    """
    for name in ("LOCAL_MODEL_PATH", "LOCAL_MODEL_REPO", "LOCAL_MODEL_FILE"):
        monkeypatch.delenv(name, raising=False)
