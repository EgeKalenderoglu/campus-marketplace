import pytest

from app import Conversation, Listing, MAX_MESSAGE_LENGTH, Message, User, app, db


@pytest.fixture
def marketplace():
    with app.app_context():
        users = {
            role: User(username=role, email=f"{role}@example.edu", password_hash="placeholder")
            for role in ("buyer", "seller", "other")
        }
        listing = Listing(title="Calculus Textbook", description="Used textbook", price=25, user=users["seller"])
        ownerless = Listing(title="Old Listing", description="No seller", price=5)
        db.session.add_all([*users.values(), listing, ownerless])
        db.session.commit()
        ids = {role: user.id for role, user in users.items()}
        listing_id, ownerless_id = listing.id, ownerless.id

    clients = {}
    for role, user_id in ids.items():
        client = app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = user_id
        clients[role] = client

    return clients, ids, listing_id, ownerless_id


def contact_url(listing_id):
    return f"/listings/{listing_id}/contact"


def messaging_token(client):
    with client.session_transaction() as session:
        return session["messaging_token"]


def post_message(client, url, content):
    return client.post(url, data={"csrf_token": messaging_token(client), "content": content})


def start_conversation(client, listing_id, content="Is this available?"):
    url = contact_url(listing_id)
    assert client.get(url).status_code == 200
    response = post_message(client, url, content)
    assert response.status_code == 303
    return response.location


def test_buyer_and_seller_exchange_messages(marketplace):
    clients, ids, listing_id, _ = marketplace
    buyer, seller = clients["buyer"], clients["seller"]
    assert b'/inbox' in buyer.get("/").data
    assert b"You have no conversations yet." in buyer.get("/inbox").data
    details = buyer.get(f"/buy/{listing_id}")
    assert b"Contact Seller" in details.data
    assert contact_url(listing_id).encode() in details.data

    url = start_conversation(buyer, listing_id, "  Is this available?  ")
    assert buyer.get(contact_url(listing_id)).location == url
    for client, counterpart in ((buyer, b"seller"), (seller, b"buyer")):
        inbox = client.get("/inbox")
        assert b"Calculus Textbook" in inbox.data
        assert b"Conversation with " + counterpart in inbox.data
        assert url.encode() in inbox.data

    page = seller.get(url)
    assert b"Is this available?" in page.data
    assert b"<time datetime=" in page.data
    assert messaging_token(seller).encode() in page.data
    assert post_message(seller, url, "Yes!\n<script>alert(1)</script>").location == url
    thread = buyer.get(url).data
    assert thread.index(b"Is this available?") < thread.index(b"Yes!")
    assert b"&lt;script&gt;alert(1)&lt;/script&gt;" in thread
    assert b"<script>alert(1)</script>" not in thread

    with app.app_context():
        conversation = db.session.scalars(db.select(Conversation)).one()
        assert (conversation.buyer_id, conversation.seller_id, conversation.listing_id) == (
            ids["buyer"], ids["seller"], listing_id
        )
        messages = db.session.scalars(db.select(Message).order_by(Message.id)).all()
        assert [(message.sender_id, message.content) for message in messages] == [
            (ids["buyer"], "Is this available?"),
            (ids["seller"], "Yes!\n<script>alert(1)</script>"),
        ]
        assert all(message.conversation_id == conversation.id and message.created_at for message in messages)


def test_only_participants_can_access_a_thread(marketplace):
    clients, _, listing_id, _ = marketplace
    url = start_conversation(clients["buyer"], listing_id)
    other = clients["other"]
    assert b"You have no conversations yet." in other.get("/inbox").data
    assert other.get(contact_url(listing_id)).status_code == 200
    assert other.get(url).status_code == 404
    assert post_message(other, url, "Unauthorized").status_code == 404
    other_url = start_conversation(other, listing_id, "What's your price?")
    assert other_url != url
    assert clients["buyer"].get(other_url).status_code == 404
    inbox = clients["seller"].get("/inbox").data
    assert inbox.index(other_url.encode()) < inbox.index(url.encode())
    assert post_message(clients["buyer"], url, "Following up").status_code == 303
    inbox = clients["seller"].get("/inbox").data
    assert inbox.index(url.encode()) < inbox.index(other_url.encode())


@pytest.mark.parametrize("stale", [False, True])
def test_messaging_requires_login(marketplace, stale):
    clients, _, listing_id, _ = marketplace
    url = start_conversation(clients["buyer"], listing_id)
    for method, path in [
        ("get", "/inbox"), ("get", contact_url(listing_id)), ("post", contact_url(listing_id)),
        ("get", url), ("post", url),
    ]:
        guest = app.test_client()
        if stale:
            with guest.session_transaction() as session:
                session["user_id"] = 99999
        response = guest.open(path, method=method.upper())
        assert (response.status_code, response.location) == (302, "/login")
        with guest.session_transaction() as session:
            assert "user_id" not in session


def test_cannot_contact_yourself_or_an_ownerless_listing(marketplace):
    clients, _, listing_id, ownerless_id = marketplace
    seller = clients["seller"]
    assert seller.get(contact_url(ownerless_id)).status_code == 403
    other_url = contact_url(listing_id)
    other_thread = start_conversation(clients["buyer"], listing_id)
    assert seller.get(other_thread).status_code == 200

    for target in (listing_id, ownerless_id):
        assert b"Contact Seller" not in seller.get(f"/buy/{target}").data
        assert seller.get(contact_url(target)).status_code == 403
        assert post_message(seller, contact_url(target), "Hello").status_code == 403


@pytest.mark.parametrize("token", [None, "", "incorrect", "é"])
def test_csrf_required_for_start_and_reply(marketplace, token):
    clients, _, listing_id, _ = marketplace
    buyer = clients["buyer"]
    contact = contact_url(listing_id)
    buyer.get(contact)
    data = {"content": "Unauthorized"}
    if token is not None:
        data["csrf_token"] = token
    assert buyer.post(contact, data=data).status_code == 403
    url = start_conversation(buyer, listing_id)
    assert buyer.post(url, data=data).status_code == 403
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(Message)) == 1


@pytest.mark.parametrize(
    "content",
    [None, "", " \t\n ", "x" * (MAX_MESSAGE_LENGTH + 1), "hello\x00world"],
    ids=["missing", "empty", "whitespace", "too-long", "null-character"],
)
def test_invalid_content_does_not_create_a_thread_or_reply(marketplace, content):
    clients, _, listing_id, _ = marketplace
    buyer = clients["buyer"]
    contact = contact_url(listing_id)
    buyer.get(contact)
    data = {"csrf_token": messaging_token(buyer)}
    if content is not None:
        data["content"] = content
    assert buyer.post(contact, data=data).status_code == 400
    with app.app_context():
        assert db.session.scalars(db.select(Conversation)).all() == []
    url = start_conversation(buyer, listing_id, "x" * MAX_MESSAGE_LENGTH)
    response = buyer.post(url, data=data)
    assert response.status_code == 400
    assert b'role="alert"' in response.data
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(Message)) == 1


def test_contact_reuses_existing_thread(marketplace):
    clients, _, listing_id, _ = marketplace
    buyer = clients["buyer"]
    url = start_conversation(buyer, listing_id)
    assert post_message(buyer, contact_url(listing_id), "Another question").location == url
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(Conversation)) == 1
        assert db.session.scalar(db.select(db.func.count()).select_from(Message)) == 2


def test_marking_a_listing_sold_preserves_messaging(marketplace):
    clients, _, listing_id, _ = marketplace
    buyer, seller = clients["buyer"], clients["seller"]
    url = start_conversation(buyer, listing_id)
    assert seller.post(f"/mark-sold/{listing_id}").status_code == 302
    assert seller.get(url).status_code == 200
    assert post_message(seller, url, "The item has sold.").status_code == 303
    assert b"The item has sold." in buyer.get(url).data


@pytest.mark.parametrize("deleted", ["listing", "buyer", "seller"])
def test_deletion_cleans_up_only_affected_threads(marketplace, deleted):
    clients, ids, listing_id, _ = marketplace
    buyer, seller, other = (clients[role] for role in ("buyer", "seller", "other"))
    url = start_conversation(buyer, listing_id)
    seller.get(url)
    assert post_message(seller, url, "Yes").status_code == 303

    with app.app_context():
        unrelated = Listing(title="Notebook", description="Unused", price=2, user_id=ids["other"])
        db.session.add(unrelated)
        db.session.commit()
        unrelated_id = unrelated.id
    start_conversation(seller if deleted == "buyer" else buyer, unrelated_id)

    if deleted == "listing":
        assert seller.post(f"/delete/{listing_id}").status_code == 302
    else:
        client = clients[deleted]
        client.get("/account-settings")
        with client.session_transaction() as session:
            token = session["delete_account_token"]
        assert client.post("/delete-account", data={"csrf_token": token}).status_code == 302

    remaining_participant = seller if deleted == "buyer" else buyer
    assert remaining_participant.get(url).status_code == 404
    assert post_message(remaining_participant, url, "Late reply").status_code == 404
    assert url.encode() not in remaining_participant.get("/inbox").data
    assert b"Notebook" in other.get("/inbox").data
    with app.app_context():
        assert db.session.scalars(db.select(Conversation)).one().listing_id == unrelated_id
        assert db.session.scalar(db.select(db.func.count()).select_from(Message)) == 1
        assert (db.session.get(Listing, listing_id) is not None) == (deleted == "buyer")
