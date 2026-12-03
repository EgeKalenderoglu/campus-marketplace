import os
import sqlite3
import subprocess
import sys

from app import Conversation, Exchange, Listing, Meetup, Post, SavedListing, app
from conftest import post_form
from seed_demo import DEMO_DOMAIN, DEMO_PASSWORD, DEMO_USERS, populate_demo


def test_seed_cli_never_replaces_existing_databases(tmp_path):
    existing_db = tmp_path / "marketplace.db"
    existing_db.write_bytes(b"existing application data")
    demo_db = tmp_path / "demo.db"
    command = [
        sys.executable, "-c",
        "import sys; from pathlib import Path; import seed_demo; "
        "seed_demo.INSTANCE_DIR = Path(sys.argv.pop(1)); seed_demo.main()",
        str(tmp_path),
    ]
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{existing_db}"}

    subprocess.run(command, env=env, check=True, capture_output=True, text=True)
    before = demo_db.read_bytes()
    retry = subprocess.run(command, env=env, capture_output=True, text=True)
    assert retry.returncode == 2
    assert "already exists" in retry.stderr
    assert demo_db.read_bytes() == before
    assert existing_db.read_bytes() == b"existing application data"

    with sqlite3.connect(demo_db) as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("SELECT count(*) FROM user").fetchone() == (4,)

    invalid = subprocess.run(
        [*command, "--name", "../marketplace"], env=env, capture_output=True, text=True
    )
    assert invalid.returncode == 2
    assert existing_db.read_bytes() == b"existing application data"


def test_demo_accounts_render_seeded_workflows():
    populate_demo()
    assert Listing.query.filter_by(status="Sold").count() == 1
    assert SavedListing.query.count() == 4
    assert Post.query.count() == 3
    assert {meetup.status for meetup in Meetup.query.all() if meetup.active} == {"pending", "accepted"}
    assert {exchange.status for exchange in Exchange.query.all()} == {"pending", "accepted"}

    for name in DEMO_USERS:
        client = app.test_client()
        response = post_form(client, "/login", {
            "email": f"{name}@{DEMO_DOMAIN}",
            "password": DEMO_PASSWORD,
        })
        assert response.location == "/"
        for path in ("/", "/saved-listings", "/my-listings", "/inbox", "/communities/demo-campus"):
            assert client.get(path).status_code == 200, (name, path)
        for thread in Conversation.query.all():
            path = f"/inbox/{thread.id}"
            is_participant = name in (thread.buyer.username, thread.seller.username)
            response = client.get(path)
            assert response.status_code == (200 if is_participant else 404)
            if is_participant:
                assert b"Campus meetup" in response.data
                assert b"Trade offer" in response.data


def test_demo_account_settings_and_assets():
    populate_demo()
    client = app.test_client()
    assert post_form(client, "/login", {
        "email": f"maya@{DEMO_DOMAIN}",
        "password": DEMO_PASSWORD,
    }).location == "/"
    response = post_form(client, "/account-settings", {"username": "demo-maya"})
    assert response.status_code == 200
    assert b"Username updated successfully!" in response.data
    assert b"demo-maya" in client.get("/account-settings").data
    for path, content_type in (
        ("/static/style.css", "text/css"),
        ("/static/assets/default_school.png", "image/png"),
        ("/static/assets/towson.png", "image/png"),
    ):
        asset = client.get(path)
        assert asset.status_code == 200
        assert asset.mimetype == content_type
