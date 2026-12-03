from unittest.mock import Mock

import pytest

from app import Listing, app, db, moderation
from conftest import post_form


@pytest.fixture(params=["create", "edit"])
def listing_form(request, simulated_login_client):
    client = simulated_login_client
    if request.param == "create":
        return client, "/create", None

    with client.session_transaction() as session:
        user_id = session["user_id"]

    listing = Listing(
        title="Original title",
        description="Original description",
        price=15.0,
        user_id=user_id,
    )
    db.session.add(listing)
    db.session.commit()
    return client, f"/edit/{listing.id}", listing.id


@pytest.mark.parametrize(
    ("price", "error"),
    [
        ("NaN", b"Please enter a valid price"),
        ("inf", b"Please enter a valid price"),
        ("-Infinity", b"Please enter a valid price"),
        ("1e309", b"Please enter a valid price"),
        ("-0.01", b"Please enter a valid price"),
        ("invalid", b"Please enter a valid price"),
        ("", b"All fields are required"),
    ],
)
def test_listing_form_rejects_invalid_price(listing_form, monkeypatch, price, error):
    client, url, listing_id = listing_form
    moderate = Mock(return_value={"allowed": True})
    monkeypatch.setattr(moderation, "moderate_listing", moderate)

    response = post_form(
        client, url, data={"title": "Textbook", "description": "Used textbook", "price": price}
    )

    assert response.status_code == 200
    assert error in response.data
    moderate.assert_not_called()
    with app.app_context():
        if listing_id is None:
            assert Listing.query.count() == 0
        else:
            listing = db.session.get(Listing, listing_id)
            assert (listing.title, listing.description, listing.price) == (
                "Original title", "Original description", 15.0
            )


@pytest.mark.parametrize(("price", "saved_price"), [("0", 0.0), ("19.99", 19.99)])
def test_listing_form_saves_valid_price(listing_form, monkeypatch, price, saved_price):
    client, url, listing_id = listing_form
    moderate = Mock(return_value={"allowed": True})
    monkeypatch.setattr(moderation, "moderate_listing", moderate)

    response = post_form(
        client, url, data={"title": "Textbook", "description": "Used textbook", "price": price}
    )

    assert response.status_code == 302
    moderate.assert_called_once_with("Textbook", "Used textbook")
    with app.app_context():
        listing = Listing.query.one()
        if listing_id is not None:
            assert listing.id == listing_id
        assert (listing.title, listing.description, listing.price) == (
            "Textbook", "Used textbook", saved_price
        )
