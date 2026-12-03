import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import pytest
from werkzeug.security import generate_password_hash

from app import Community, Listing, Post, User, app, db
from conftest import post_form


PASSWORD = "initial-test-password"


@pytest.fixture
def sent_mail(monkeypatch, external_services):
    monkeypatch.setitem(app.config, "MAIL_USERNAME", "marketplace@example.edu")
    monkeypatch.setitem(app.config, "MAIL_DEFAULT_SENDER", "marketplace@example.edu")
    monkeypatch.setitem(app.config, "MAIL_PASSWORD", "a" * 16)
    send_message = external_services.return_value.__enter__.return_value.send_message
    return send_message


def create_user(email, *, verified=True):
    user = User(
        username=email.partition("@")[0],
        email=email,
        password_hash=generate_password_hash(PASSWORD),
        is_verified=verified,
    )
    db.session.add(user)
    db.session.commit()
    return user


def log_in(client, email, password=PASSWORD):
    return post_form(client, "/login", {"email": email, "password": password})


def test_category_create_edit_filter_and_bookmark(simulated_login_client):
    client = simulated_login_client
    fields = {"title": "Campus Calculator", "description": "Working condition", "price": "15"}
    assert client.post("/create", data=fields).status_code == 403
    assert b"valid category" in post_form(client, "/create", {**fields, "category": "Invalid"}).data
    assert post_form(client, "/create", {**fields, "category": "Electronics"}).status_code == 302
    listing = Listing.query.one()
    listing_id = listing.id
    assert listing.category == "Electronics"

    db.session.add_all([
        Listing(title="Campus Desk", description="Wood", price=10, category="Furniture"),
        Listing(title="Sold Calculator", description="Used", price=5, category="Electronics", status="Sold"),
        Listing(title="Headphones", description="Wired", price=10, category="Electronics"),
    ])
    db.session.commit()
    home = client.get("/?category=Electronics&q=Calculator")
    assert b"Campus Calculator" in home.data
    assert b"Campus Desk" not in home.data
    assert b"Sold Calculator" not in home.data
    assert b"Headphones" not in home.data
    assert b' name="category" value="Electronics"' in home.data

    with client.session_transaction() as session:
        token = session["saved_listings_token"]
    saved = client.post(f"/listings/{listing_id}/bookmark", data={
        "csrf_token": token, "action": "save", "category": "Electronics", "q": "Calculator",
    })
    assert saved.location == "/?q=Calculator&category=Electronics"

    edit = f"/edit/{listing_id}"
    assert b"valid category" in post_form(client, edit, {**fields, "category": "Invalid"}).data
    assert post_form(client, edit, {**fields, "category": "School Supplies"}).status_code == 302
    assert b"Campus Calculator" not in client.get("/?category=Electronics").data
    assert b"Campus Calculator" in client.get("/?category=School+Supplies").data
    assert b"Campus Calculator" in client.get("/?category=Invalid").data


def test_registration_can_resume_verification_and_log_in(sent_mail):
    email = "student@students.towson.edu"
    client = app.test_client()
    response = post_form(client, "/register", {
        "username": "student", "email": email, "password": PASSWORD,
    })
    assert response.location == "/verify-email"
    assert sent_mail.call_args.args[0]["To"] == email

    resumed = app.test_client()
    assert b"Invalid email or password" in log_in(resumed, email, "wrong-password").data
    assert log_in(resumed, email).location == "/verify-email"
    assert resumed.get("/account-settings").location == "/login"
    assert resumed.get("/verify-email").status_code == 200
    assert resumed.post("/resend-code").status_code == 403
    post_form(resumed, "/resend-code", page="/verify-email")
    assert sent_mail.call_count == 1

    user = User.query.filter_by(email=email).one()
    user.last_code_sent_at = datetime.now(timezone.utc) - timedelta(minutes=20)
    user.verification_expires_at = user.last_code_sent_at
    db.session.commit()
    assert b"This code has expired" in post_form(resumed, "/verify-email", {"code": "000000"}).data

    assert post_form(resumed, "/resend-code", page="/verify-email").location == "/verify-email"
    assert sent_mail.call_count == 2
    code = sent_mail.call_args.args[0]["Subject"].split()[0]
    wrong_code = "000001" if code == "000000" else "000000"
    assert b"Invalid verification code" in post_form(resumed, "/verify-email", {"code": wrong_code}).data
    assert resumed.post("/verify-email", data={"code": code}).status_code == 403
    assert post_form(resumed, "/verify-email", {"code": code}).location == "/login"
    assert User.query.filter_by(email=email).one().verification_code_hash is None
    assert log_in(resumed, email).location == "/"
    assert resumed.get("/account-settings").status_code == 200
    assert resumed.get("/logout").status_code == 405
    assert resumed.post("/logout").status_code == 403
    assert post_form(resumed, "/logout", page="/").location == "/"
    assert resumed.get("/account-settings").location == "/login"


def test_password_recovery_emails_single_use_link_and_revokes_sessions(sent_mail, capsys, monkeypatch):
    email = "reset@example.edu"
    create_user(email)
    signed_in = app.test_client()
    assert log_in(signed_in, email).location == "/"
    recovery = app.test_client()
    monkeypatch.setitem(app.config, "PUBLIC_BASE_URL", "https://marketplace.example.edu")

    unknown = post_form(recovery, "/forgot-password", {"email": "nobody@example.edu"})
    sent_mail.assert_not_called()
    untrusted_host = "http://untrusted.example"
    form = recovery.get("/forgot-password", base_url=untrusted_host)
    token = re.search(rb'name="csrf_token" value="([a-f0-9]+)"', form.data)[1].decode()
    known = recovery.post(
        "/forgot-password", base_url=untrusted_host, data={"email": email, "csrf_token": token}
    )
    confirmation = b"If an account exists with that email, you will receive a password reset link."
    assert known.status_code == unknown.status_code == 200
    assert confirmation in known.data and confirmation in unknown.data
    message = sent_mail.call_args.args[0]
    assert message["To"] == email
    link = next(line for line in message.get_content().splitlines() if line.startswith("https://"))
    assert urlsplit(link).netloc == "marketplace.example.edu"
    assert link not in capsys.readouterr().out
    path = urlsplit(link).path

    password = "replacement-test-password"
    fields = {"password": password, "confirm_password": password}
    assert recovery.get(path).headers["Referrer-Policy"] == "no-referrer"
    assert recovery.post(path, data=fields).status_code == 403
    assert b"Passwords do not match" in post_form(
        recovery, path, {**fields, "confirm_password": "different"}
    ).data
    assert post_form(recovery, path, fields).location == "/login"
    assert b"invalid or has expired" in recovery.get(path).data
    assert b"invalid or has expired" in recovery.post(path, data=fields).data
    assert signed_in.get("/inbox").location == "/login"
    assert b"Invalid email or password" in log_in(recovery, email).data
    assert log_in(recovery, email, password).location == "/"


def test_community_membership_post_permissions_and_account_deletion():
    member = create_user("member@students.towson.edu")
    peer = create_user("peer@students.towson.edu")
    outsider = create_user("outsider@students.towson.edu.example.edu")
    join = "/communities/join-my-community"
    campus = "/communities/towson"
    posts = f"{campus}/posts"

    member_client, peer_client, outsider_client = (app.test_client() for _ in range(3))
    for client, user in [(member_client, member), (peer_client, peer), (outsider_client, outsider)]:
        assert log_in(client, user.email).location == "/"
    assert member_client.post(join).status_code == 403
    assert post_form(member_client, join, page="/").location == campus
    assert post_form(member_client, join, page="/").location == campus
    assert Community.query.count() == 1
    assert post_form(outsider_client, join, page="/").location == "/"
    assert outsider_client.get(campus).location == "/"
    assert post_form(outsider_client, posts, {"title": "Blocked", "content": "Private"}, page="/").status_code == 403

    assert post_form(peer_client, join, page="/").location == campus
    details = {"title": "Campus announcement", "content": "A new community post"}
    assert member_client.post(posts, data=details).status_code == 403
    assert post_form(member_client, posts, details, page=campus).status_code == 303
    assert b"Campus announcement" in peer_client.get(campus).data
    post_id = Post.query.one().id
    delete_url = f"{posts}/{post_id}/delete"
    assert post_form(peer_client, delete_url, page=campus).status_code == 403
    assert post_form(member_client, delete_url, page=campus).status_code == 303
    assert Post.query.count() == 0

    post_form(member_client, posts, details, page=campus)
    user_id = member.id
    assert member_client.get("/account-settings").status_code == 200
    with member_client.session_transaction() as session:
        token = session["delete_account_token"]
    assert member_client.post("/delete-account", data={"csrf_token": token}).location == "/"
    assert db.session.get(User, user_id) is None
    assert Post.query.count() == 0
    assert Community.query.count() == 1
    assert peer_client.get(campus).status_code == 200
