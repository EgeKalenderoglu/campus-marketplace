import sys
import os
import tempfile
import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

test_folder = tempfile.mkdtemp(prefix="campus-marketplace-test-")

os.environ["DATABASE_URL"] = (
    f"sqlite:///{Path(test_folder) / 'test.db'}"
)

@pytest.fixture
def simulated_login_client():
    from app import app, db, User

    with app.app_context():
        user = User(
            username="teststudent",
            email="teststudent@example.edu",
            password_hash="test-password-placeholder"
        )
        db.session.add(user)
        db.session.commit()
        user_id = user.id

    client = app.test_client()

    with client.session_transaction() as session:
        session["user_id"] = user_id

    return client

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