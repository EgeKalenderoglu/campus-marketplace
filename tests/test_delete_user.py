from app import app, db, User, Listing


def test_delete_user(simulated_login_client):
    client = simulated_login_client

    with client.session_transaction() as session:
        user_id = session["user_id"]

    client.get("/account-settings")

    with client.session_transaction() as session:
        token = session["delete_account_token"]

    response = client.post(
        "/delete-account",
        data={"csrf_token": token}
    )

    assert response.status_code == 302
    assert response.headers["Location"] == "/"

    with app.app_context():
        assert db.session.get(User, user_id) is None

    with client.session_transaction() as session:
        assert "user_id" not in session

def test_delete_user_invalid_token(simulated_login_client):
    client = simulated_login_client

    with client.session_transaction() as session:
        user_id = session["user_id"]

    client.get("/account-settings")

    response = client.post(
        "/delete-account",
        data={"csrf_token": "invalid-token"}
    )

    assert response.status_code == 403

    with app.app_context():
        assert db.session.get(User, user_id) is not None

    with client.session_transaction() as session:
        assert session["user_id"] == user_id


def test_delete_only_intended_user(simulated_login_client):
    client = simulated_login_client

    with client.session_transaction() as session:
        user_id = session["user_id"]

    with app.app_context():
        other_user = User(
            username="otherstudent",
            email="otherstudent@example.edu",
            password_hash="test-password-placeholder"
        )

        db.session.add(other_user)
        db.session.commit()
        other_user_id = other_user.id

        listing1 = Listing(
            title="Textbook",
            description="Used textbook",
            price=20,
            user_id=user_id
        )

        listing2 = Listing(
            title="Calculator",
            description="Used calculator",
            price=30,
            user_id=other_user_id
        )

        db.session.add_all([listing1, listing2])
        db.session.commit()

        listing1_id = listing1.id
        listing2_id = listing2.id

    client.get("/account-settings")

    with client.session_transaction() as session:
        token = session["delete_account_token"]

    response = client.post(
        "/delete-account",
        data={"csrf_token": token}
    )

    assert response.status_code == 302

    with app.app_context():
        assert db.session.get(User, user_id) is None
        assert db.session.get(User, other_user_id) is not None
        assert db.session.get(Listing, listing1_id) is None
        assert db.session.get(Listing, listing2_id) is not None

def test_delete_user_not_logged_in():
    client = app.test_client()

    response = client.post("/delete-account")

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"

def test_delete_user_missing_token(simulated_login_client):
    client = simulated_login_client

    with client.session_transaction() as session:
        user_id = session["user_id"]

    client.get("/account-settings")

    response = client.post("/delete-account")

    assert response.status_code == 403

    with app.app_context():
        assert db.session.get(User, user_id) is not None

    with client.session_transaction() as session:
        assert session["user_id"] == user_id

def test_delete_user_get_request(simulated_login_client):
    client = simulated_login_client

    with client.session_transaction() as session:
        user_id = session["user_id"]

    response = client.get("/delete-account")

    assert response.status_code == 405

    with app.app_context():
        assert db.session.get(User, user_id) is not None

def test_delete_user_stale_session():
    client = app.test_client()

    with client.session_transaction() as session:
        session["user_id"] = 99999

    response = client.post("/delete-account")

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"

    with client.session_transaction() as session:
        assert "user_id" not in session

def test_delete_account_form(simulated_login_client):
    client = simulated_login_client

    response = client.get("/account-settings")

    assert response.status_code == 200
    assert b"Delete Account" in response.data
    assert b"/delete-account" in response.data
    assert b"return confirm(" in response.data
    assert b'name="csrf_token"' in response.data

    with client.session_transaction() as session:
        token = session["delete_account_token"]

    assert token.encode() in response.data

def test_delete_user_multiple_listings(simulated_login_client):
    client = simulated_login_client

    with client.session_transaction() as session:
        user_id = session["user_id"]

    with app.app_context():
        listings = [
            Listing(
                title="Textbook",
                description="Used textbook",
                price=20,
                status="Available",
                user_id=user_id
            ),
            Listing(
                title="Calculator",
                description="Used calculator",
                price=30,
                status="Sold",
                user_id=user_id
            )
        ]

        db.session.add_all(listings)
        db.session.commit()

    client.get("/account-settings")

    with client.session_transaction() as session:
        token = session["delete_account_token"]

    response = client.post(
        "/delete-account",
        data={"csrf_token": token}
    )

    assert response.status_code == 302

    with app.app_context():
        assert Listing.query.filter_by(user_id=user_id).count() == 0
        assert Listing.query.count() == 0
        assert db.session.get(User, user_id) is None

def test_delete_user_non_ascii_token(simulated_login_client):
    client = simulated_login_client

    with client.session_transaction() as session:
        user_id = session["user_id"]

    client.get("/account-settings")

    response = client.post(
        "/delete-account",
        data={"csrf_token": "invalid-é"}
    )

    assert response.status_code == 403

    with app.app_context():
        assert db.session.get(User, user_id) is not None