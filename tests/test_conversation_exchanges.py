from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

import pytest

from app import CAMPUS_TIMEZONE, MEETUP_LOCATIONS, Exchange, Listing, Meetup, app, db
from conftest import post_form
from test_messaging import marketplace, messaging_token, start_conversation


@pytest.fixture
def thread(marketplace):
    clients, ids, listing_id, other_listing = marketplace
    url = start_conversation(clients["buyer"], listing_id)
    with app.app_context():
        offered = Listing(title="My Calculator", description="Working", price=12, user_id=ids["buyer"])
        db.session.add(offered)
        db.session.commit()
        offered_id = offered.id
    return clients, url, listing_id, offered_id, other_listing


def action(client, url, path, **fields):
    assert client.get(url).status_code == 200
    return client.post(f"{url}/{path}", data={**fields, "csrf_token": messaging_token(client)})


def future_meetup():
    day = datetime.now(CAMPUS_TIMEZONE).date() + timedelta(days=7)
    return {
        "scheduled_at": f"{day}T12:00",
        "location": MEETUP_LOCATIONS[0],
    }


def latest_id(model):
    with app.app_context():
        return db.session.scalar(db.select(db.func.max(model.id)))


def listing_statuses(*ids):
    with app.app_context():
        return [db.session.get(Listing, listing_id).status for listing_id in ids]


def test_meetup_workflow(thread):
    clients, url, *_ = thread
    buyer, seller = clients["buyer"], clients["seller"]
    fields = future_meetup()
    assert all(location.encode() in seller.get(url).data for location in MEETUP_LOCATIONS)
    assert action(seller, url, "meetup/propose", **fields).location == url
    first_id = latest_id(Meetup)
    assert action(seller, url, "meetup/accept", meetup_id=first_id).status_code == 403
    assert action(buyer, url, "meetup/propose", **fields).status_code == 409
    assert action(buyer, url, "meetup/decline", meetup_id=first_id).status_code == 303
    assert b"Declined" in seller.get(url).data
    assert action(buyer, url, "meetup/propose", **fields).status_code == 303
    meetup_id = latest_id(Meetup)
    assert action(seller, url, "meetup/accept", meetup_id=first_id).status_code == 409
    assert action(seller, url, "meetup/accept", meetup_id=meetup_id).status_code == 303
    assert b"Accepted" in buyer.get(url).data
    assert action(seller, url, "meetup/decline", meetup_id=meetup_id).status_code == 409
    assert action(seller, url, "meetup/cancel", meetup_id=meetup_id).status_code == 303
    assert b"Cancelled" in buyer.get(url).data
    with app.app_context():
        meetup = db.session.get(Meetup, meetup_id)
        assert meetup.campus_time.isoformat(timespec="minutes").startswith(fields["scheduled_at"])


@pytest.mark.parametrize("fields", [
    {"scheduled_at": ""}, {"scheduled_at": "not a date"},
    {"scheduled_at": "2099-02-29T13:00"}, {"scheduled_at": "2000-01-01T12:00"},
    {"scheduled_at": "2099-01-01T12:00+01:00"}, {"scheduled_at": "2099-03-08T02:30"},
    {"scheduled_at": "2099-11-01T01:30"}, {"location": "Off campus"},
])
def test_invalid_meetup(thread, fields):
    clients, url, *_ = thread
    assert action(clients["buyer"], url, "meetup/propose", **(future_meetup() | fields)).status_code == 400
    assert latest_id(Meetup) is None


@pytest.mark.parametrize("path", [
    "meetup/propose", "meetup/accept", "meetup/decline", "meetup/cancel",
    "exchange/offer", "exchange/accept", "exchange/decline", "exchange/confirm-sale",
    "exchange/confirm-trade",
])
def test_actions_require_login_participation_and_csrf(thread, path):
    clients, url, listing_id, *_ = thread
    endpoint = f"{url}/{path}"
    assert app.test_client().post(endpoint).location == "/login"
    other = clients["other"]
    start_conversation(other, listing_id)
    assert other.post(endpoint, data={"csrf_token": messaging_token(other)}).status_code == 404
    buyer = clients["buyer"]
    assert buyer.post(endpoint).status_code == 403
    assert buyer.post(endpoint, data={"csrf_token": "invalid"}).status_code == 403
    assert buyer.get(endpoint).status_code == 405


@pytest.mark.parametrize("first", ["buyer", "seller"])
def test_sale_requires_both_confirmations_and_prevents_other_sale(thread, first):
    clients, url, listing_id, *_ = thread
    second = "seller" if first == "buyer" else "buyer"
    other_url = start_conversation(clients["other"], listing_id)
    assert action(clients["other"], other_url, "exchange/confirm-sale").status_code == 303
    assert action(clients[first], url, "exchange/confirm-sale").status_code == 303
    assert listing_statuses(listing_id) == ["Available"]
    assert action(clients[first], url, "exchange/confirm-sale").status_code == 409
    assert action(clients[second], url, "exchange/confirm-sale").status_code == 303
    assert listing_statuses(listing_id) == ["Sold"]
    assert action(clients["seller"], other_url, "exchange/confirm-sale").status_code == 409
    assert b"Exchange completed." in clients[first].get(url).data
    with app.app_context():
        exchanges = db.session.scalars(db.select(Exchange)).all()
        assert sum(exchange.completed for exchange in exchanges) == 1


def test_trade_validates_offer_and_both_confirmations(thread):
    clients, url, listing_id, offered_id, other_listing = thread
    buyer, seller = clients["buyer"], clients["seller"]
    assert b"My Calculator" in buyer.get(url).data
    assert b"My Calculator" not in seller.get(url).data
    assert action(seller, url, "exchange/offer", listing_id=listing_id).status_code == 403
    assert action(buyer, url, "exchange/offer", listing_id=other_listing).status_code == 403
    assert action(buyer, url, "exchange/offer", listing_id="bad").status_code == 400
    assert action(buyer, url, "exchange/offer", listing_id=2**70).status_code == 400
    assert action(buyer, url, "exchange/offer", listing_id=offered_id).status_code == 303
    trade_id = latest_id(Exchange)
    assert action(buyer, url, "exchange/offer", listing_id=offered_id).status_code == 409
    assert action(buyer, url, "exchange/accept", exchange_id=trade_id).status_code == 403
    assert action(seller, url, "exchange/confirm-trade", exchange_id=trade_id).status_code == 409
    assert action(seller, url, "exchange/confirm-sale").status_code == 409
    assert action(seller, url, "exchange/decline", exchange_id=trade_id).status_code == 303
    assert b"Declined" in buyer.get(url).data
    assert action(buyer, url, "exchange/offer", listing_id=offered_id).status_code == 303
    replacement_id = latest_id(Exchange)
    assert action(seller, url, "exchange/accept", exchange_id=trade_id).status_code == 409
    assert action(seller, url, "exchange/accept", exchange_id=replacement_id).status_code == 303
    assert action(seller, url, "exchange/confirm-sale").status_code == 409
    assert action(buyer, url, "exchange/confirm-trade", exchange_id=replacement_id).status_code == 303
    assert listing_statuses(listing_id, offered_id) == ["Available", "Available"]
    assert action(buyer, url, "exchange/confirm-trade", exchange_id=replacement_id).status_code == 409
    assert action(seller, url, "exchange/confirm-trade", exchange_id=replacement_id).status_code == 303
    assert listing_statuses(listing_id, offered_id) == ["Sold", "Sold"]


@pytest.mark.parametrize("remove", ["delete", "mark-sold"])
def test_unavailable_offered_listing_cannot_complete_trade(thread, remove):
    clients, url, listing_id, offered_id, _ = thread
    buyer, seller = clients["buyer"], clients["seller"]
    assert action(buyer, url, "exchange/offer", listing_id=offered_id).status_code == 303
    trade_id = latest_id(Exchange)
    assert action(seller, url, "exchange/accept", exchange_id=trade_id).status_code == 303
    assert action(seller, url, "exchange/confirm-trade", exchange_id=trade_id).status_code == 303
    assert post_form(buyer, f"/{remove}/{offered_id}", page="/my-listings").status_code == 302
    assert b"Unavailable" in seller.get(url).data
    assert action(buyer, url, "exchange/confirm-trade", exchange_id=trade_id).status_code == 409
    assert action(buyer, url, "exchange/confirm-sale").status_code == 303
    assert listing_statuses(listing_id) == ["Available"]
    with app.app_context():
        offer = db.session.get(Exchange, trade_id)
        assert offer.offered_listing_id == (None if remove == "delete" else offered_id)
    assert action(seller, url, "exchange/confirm-sale").status_code == 303
    assert listing_statuses(listing_id) == ["Sold"]


@pytest.mark.parametrize("deleted", ["listing", "buyer", "seller"])
def test_deletion_cascades_to_conversation_activity(thread, deleted):
    clients, url, listing_id, offered_id, _ = thread
    assert action(clients["buyer"], url, "exchange/offer", listing_id=offered_id).status_code == 303
    assert action(clients["seller"], url, "meetup/propose", **future_meetup()).status_code == 303
    if deleted == "listing":
        assert post_form(clients["seller"], f"/delete/{listing_id}", page="/my-listings").status_code == 302
    else:
        client = clients[deleted]
        client.get("/account-settings")
        with client.session_transaction() as session:
            token = session["delete_account_token"]
        assert client.post("/delete-account", data={"csrf_token": token}).status_code == 302
    assert latest_id(Exchange) is None
    assert latest_id(Meetup) is None


def test_concurrent_trade_and_sale_cannot_complete_for_same_item(thread):
    clients, url, listing_id, offered_id, _ = thread
    buyer, seller, other = (clients[role] for role in ("buyer", "seller", "other"))
    # The item offered in barter is also the target listing of a separate sale.
    sale_url = start_conversation(other, offered_id)
    assert action(other, sale_url, "exchange/confirm-sale").status_code == 303
    assert action(buyer, url, "exchange/offer", listing_id=offered_id).status_code == 303
    trade_id = latest_id(Exchange)
    assert action(seller, url, "exchange/accept", exchange_id=trade_id).status_code == 303
    assert action(buyer, url, "exchange/confirm-trade", exchange_id=trade_id).status_code == 303
    barrier = Barrier(2, timeout=5)

    def confirm(client, endpoint, fields):
        barrier.wait()
        return client.post(endpoint, data={**fields, "csrf_token": messaging_token(client)}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        trade = pool.submit(confirm, seller, f"{url}/exchange/confirm-trade", {"exchange_id": trade_id})
        sale = pool.submit(confirm, buyer, f"{sale_url}/exchange/confirm-sale", {})
        trade_status, sale_status = trade.result(), sale.result()
    assert sorted((trade_status, sale_status)) == [303, 409]
    assert listing_statuses(listing_id, offered_id) == [
        "Sold" if trade_status == 303 else "Available", "Sold"
    ]
    with app.app_context():
        assert sum(exchange.completed for exchange in db.session.scalars(db.select(Exchange))) == 1


def test_expired_meetup_can_be_replaced(thread):
    clients, url, *_ = thread
    buyer, seller = clients["buyer"], clients["seller"]
    assert action(buyer, url, "meetup/propose", **future_meetup()).status_code == 303
    meetup_id = latest_id(Meetup)
    with app.app_context():
        db.session.get(Meetup, meetup_id).scheduled_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.session.commit()
    assert b"Expired" in seller.get(url).data
    assert action(seller, url, "meetup/accept", meetup_id=meetup_id).status_code == 409
    assert action(seller, url, "meetup/propose", **future_meetup()).status_code == 303
