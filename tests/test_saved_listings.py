import pytest
from sqlalchemy.exc import IntegrityError

from app import app, db, Listing, SavedListing, User
from conftest import post_form, signed_in_client


@pytest.fixture
def marketplace(simulated_login_client):
    client = simulated_login_client
    with client.session_transaction() as session:
        user_id = session["user_id"]

    seller = User(
        username="seller",
        email="seller@example.edu",
        password_hash="test-password-placeholder",
        is_verified=True,
    )
    seller_listing = Listing(
        title="Physics Textbook", description="Second edition", price=20,
        user=seller,
    )
    buyer_listing = Listing(
        title="Graphing Calculator", description="Includes batteries", price=40,
        user_id=user_id,
    )
    db.session.add_all([seller_listing, buyer_listing])
    db.session.commit()
    return client, user_id, seller.id, seller_listing.id, buyer_listing.id


def bookmark(client, listing_id, action, **fields):
    with client.session_transaction() as session:
        token = session["saved_listings_token"]
    return client.post(
        f"/listings/{listing_id}/bookmark",
        data={"action": action, "csrf_token": token, **fields},
    )


def test_save_and_unsave_listing(marketplace):
    client, user_id, _, listing_id, _ = marketplace
    empty_message = b"You haven't saved any listings yet."
    home = client.get("/?q=Physics")
    assert b'href="/saved-listings"' in home.data
    assert b'Save Listing' in home.data
    assert empty_message in client.get("/saved-listings").data

    response = bookmark(client, listing_id, "save", q="Physics")
    assert response.status_code == 303
    assert response.location == "/?q=Physics"
    assert b"Unsave Listing" in client.get(response.location).data

    fresh_client = signed_in_client(user_id)
    saved = fresh_client.get("/saved-listings")
    assert b"Physics Textbook" in saved.data
    assert b"$20.00" in saved.data
    assert f'href="/buy/{listing_id}"'.encode() in saved.data
    assert b"Graphing Calculator" not in saved.data
    assert empty_message not in saved.data

    response = bookmark(fresh_client, listing_id, "unsave", from_saved_listings="1")
    assert response.status_code == 303
    assert response.location == "/saved-listings"
    assert empty_message in fresh_client.get(response.location).data
    assert db.session.get(SavedListing, (user_id, listing_id)) is None


@pytest.mark.parametrize("user_id", [None, 99999])
def test_saved_listings_require_login(marketplace, user_id):
    _, _, _, listing_id, _ = marketplace
    client = app.test_client()
    if user_id is not None:
        with client.session_transaction() as session:
            session["user_id"] = user_id
    home = client.get("/")
    assert b'href="/saved-listings"' not in home.data
    assert b"Save Listing" not in home.data
    for action in ("save", "unsave"):
        response = client.post(
            f"/listings/{listing_id}/bookmark", data={"action": action}
        )
        assert response.status_code == 302
        assert response.location == "/login"

    if user_id is not None:
        with client.session_transaction() as session:
            session["user_id"] = user_id
    assert client.get("/saved-listings").location == "/login"
    assert SavedListing.query.count() == 0


def test_bookmarks_are_private(marketplace):
    buyer, buyer_id, seller_id, listing_id, buyer_listing_id = marketplace
    seller = signed_in_client(seller_id)
    buyer.get("/")
    seller.get("/")
    assert bookmark(buyer, listing_id, "save", user_id=seller_id).status_code == 303
    assert bookmark(seller, buyer_listing_id, "save").status_code == 303
    assert b"Physics Textbook" not in seller.get("/saved-listings").data
    assert b"Graphing Calculator" not in buyer.get("/saved-listings").data

    assert bookmark(seller, listing_id, "unsave", user_id=buyer_id).status_code == 303
    assert db.session.get(SavedListing, (buyer_id, listing_id)) is not None
    assert db.session.get(SavedListing, (seller_id, listing_id)) is None

    assert bookmark(seller, listing_id, "save").status_code == 303
    assert bookmark(buyer, listing_id, "unsave").status_code == 303
    assert db.session.get(SavedListing, (seller_id, listing_id)) is not None


@pytest.mark.parametrize("action", ["save", "unsave"])
@pytest.mark.parametrize("token", [None, "wrong-token", "invalid-é"])
def test_bookmark_requires_csrf_token(marketplace, action, token):
    client, user_id, _, listing_id, _ = marketplace
    client.get("/")
    if action == "unsave":
        assert bookmark(client, listing_id, "save").status_code == 303

    data = {"action": action}
    if token is not None:
        data["csrf_token"] = token
    response = client.post(f"/listings/{listing_id}/bookmark", data=data)

    assert response.status_code == 403
    assert (db.session.get(SavedListing, (user_id, listing_id)) is not None) == (
        action == "unsave"
    )


def test_bookmark_rejects_get_and_missing_listing(marketplace):
    client, _, _, listing_id, _ = marketplace
    client.get("/")
    assert client.get(f"/listings/{listing_id}/bookmark?action=save").status_code == 405
    assert bookmark(client, 99999, "save").status_code == 404
    assert bookmark(client, 99999, "unsave").status_code == 404
    assert SavedListing.query.count() == 0


def test_duplicate_bookmarks_are_prevented(marketplace):
    client, user_id, _, listing_id, _ = marketplace
    client.get("/")
    for _ in range(2):
        assert bookmark(client, listing_id, "save").status_code == 303
    assert SavedListing.query.count() == 1

    db.session.add(SavedListing(user_id=user_id, listing_id=listing_id))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()
    assert SavedListing.query.count() == 1


def test_deleting_listing_cascades_to_bookmarks(marketplace):
    buyer, buyer_id, seller_id, listing_id, buyer_listing_id = marketplace
    seller = signed_in_client(seller_id)
    db.session.add_all([
        SavedListing(user_id=buyer_id, listing_id=listing_id),
        SavedListing(user_id=seller_id, listing_id=listing_id),
        SavedListing(user_id=seller_id, listing_id=buyer_listing_id),
    ])
    db.session.commit()

    assert post_form(seller, f"/delete/{listing_id}", page="/my-listings").status_code == 302
    assert SavedListing.query.filter_by(listing_id=listing_id).count() == 0
    assert db.session.get(SavedListing, (seller_id, buyer_listing_id)) is not None
    assert b"You haven't saved any listings yet." in buyer.get("/saved-listings").data


def test_deleting_account_cascades_to_bookmarks(marketplace):
    buyer, buyer_id, seller_id, listing_id, buyer_listing_id = marketplace
    db.session.add_all([
        SavedListing(user_id=buyer_id, listing_id=listing_id),
        SavedListing(user_id=seller_id, listing_id=buyer_listing_id),
        SavedListing(user_id=seller_id, listing_id=listing_id),
    ])
    db.session.commit()
    buyer.get("/account-settings")
    with buyer.session_transaction() as session:
        token = session["delete_account_token"]

    assert buyer.post("/delete-account", data={"csrf_token": token}).status_code == 302
    remaining = SavedListing.query.one()
    assert (remaining.user_id, remaining.listing_id) == (seller_id, listing_id)
