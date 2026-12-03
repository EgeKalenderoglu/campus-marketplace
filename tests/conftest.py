import sys
import os
import tempfile
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

test_folder = tempfile.TemporaryDirectory(prefix="campus-marketplace-test-")

os.environ["DATABASE_URL"] = (
    f"sqlite:///{Path(test_folder.name) / 'test.db'}"
)

@pytest.fixture
def simulated_login_client():
    from app import app, db, User

    with app.app_context():
        user = User(
            username="teststudent",
            email="teststudent@example.edu",
            password_hash="test-password-placeholder",
            is_verified=True,
        )
        db.session.add(user)
        db.session.commit()
        user_id = user.id

    return signed_in_client(user_id)


def signed_in_client(user_id):
    from app import User, app, credential_version, db

    with app.app_context():
        version = credential_version(db.session.get(User, user_id), "session")

    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["credential_version"] = version
    return client


def post_form(client, url, data=None, *, page=None, **kwargs):
    assert client.get(page or url).status_code == 200
    with client.session_transaction() as session:
        token = session["form_token"]
    return client.post(url, data={**(data or {}), "csrf_token": token}, **kwargs)


@pytest.fixture(autouse=True)
def external_services(monkeypatch):
    import mailer
    import moderation

    smtp = MagicMock()
    monkeypatch.setattr(mailer.smtplib, "SMTP", smtp)
    ai = MagicMock()
    ai.moderations.create.return_value = SimpleNamespace(
        results=[SimpleNamespace(flagged=False)]
    )
    monkeypatch.setattr(moderation, "OpenAI", lambda: ai)
    return smtp


@pytest.fixture(autouse=True)
def setup_test_database():
    from app import app, db

    with app.app_context():
        if "campus-marketplace-test-" not in str(db.engine.url):
            raise RuntimeError(
                "SAFETY STOP: Tests are not using the temporary database!"
            )

        db.session.remove()
        db.drop_all()
        db.create_all()

        yield

        db.session.remove()
        db.drop_all()