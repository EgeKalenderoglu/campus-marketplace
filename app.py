from dotenv import load_dotenv
load_dotenv()

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import hmac
import math
import re
import os
import secrets
import sqlite3
from flask import Flask, Blueprint, render_template, flash, request, redirect, url_for, session, abort
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import HTTPException
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.serving import WSGIRequestHandler
from itsdangerous import URLSafeTimedSerializer, BadSignature
from mailer import send_password_reset_email, send_verification_email

import moderation

app = Flask(__name__)

app.config["MAIL_SERVER"] = os.environ.get("MAIL_SERVER", "smtp.gmail.com")
app.config["MAIL_PORT"] = int(os.environ.get("MAIL_PORT", "587"))
app.config["MAIL_USERNAME"] = os.environ.get("MAIL_USERNAME")
app.config["MAIL_PASSWORD"] = os.environ.get("MAIL_PASSWORD")
app.config["MAIL_DEFAULT_SENDER"] = os.environ.get(
    "MAIL_DEFAULT_SENDER", os.environ.get("MAIL_USERNAME")
)

app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["PUBLIC_BASE_URL"] = os.environ.get(
    "PUBLIC_BASE_URL", "http://localhost:5000"
)
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = app.config["PUBLIC_BASE_URL"].startswith("https://")
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
    "DATABASE_URL", "sqlite:///marketplace.db"
)
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)

def enable_sqlite_foreign_keys(connection, _):
    if isinstance(connection, sqlite3.Connection):
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

def to_utc(value):
    """Return a timezone-aware UTC datetime for SQLite-loaded values."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


with app.app_context():
    event.listen(db.engine, "connect", enable_sqlite_foreign_keys)

LISTING_CATEGORIES = (
    "Textbooks", "Electronics", "Furniture", "Clothing",
    "Sports & Recreation", "School Supplies", "Other",
)
TOWSON_COMMUNITY = {
    "name": "Towson University",
    "slug": "towson",
    "email_domain": "students.towson.edu",
    "description": "Official campus community for Towson students.",
    "logo_path": "assets/towson.png",
}

communities_bp = Blueprint("communities", __name__, url_prefix="/communities")


def email_domain(email):
    local, separator, domain = email.strip().lower().rpartition("@")
    return domain if separator and local and "@" not in local else ""


def community_for_user(user):
    if user.community and email_domain(user.email) == user.community.email_domain.lower():
        return user.community
    return None


class Community(db.Model):
    __tablename__ = "communities"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    slug = db.Column(db.String(80), unique=True, nullable=False)
    email_domain = db.Column(
        db.String(120), unique=True, index=True, nullable=False
    )
    description = db.Column(db.Text)
    logo_path = db.Column(
        db.String(255), nullable=True, default="assets/default_school.png"
    )

    members = db.relationship("User", back_populates="community")


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    is_verified = db.Column(db.Boolean, default=False, nullable=False)
    community_id = db.Column(
        db.Integer, db.ForeignKey("communities.id"), nullable=True
    )
    role = db.Column(db.String(20), default="member")  # 'member', 'moderator'

    community = db.relationship("Community", back_populates="members")

    # Verification code fields
    verification_code_hash = db.Column(db.String(255), nullable=True)
    verification_expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    verification_attempts = db.Column(db.Integer, default=0, nullable=False)
    last_code_sent_at = db.Column(db.DateTime(timezone=True), nullable=True)

    def verify_code(self, submitted_code, max_attempts=5):
        now = datetime.now(timezone.utc)
        if not self.verification_code_hash or not self.verification_expires_at:
            return False, "No active verification code. Please request a new one."
        if now > to_utc(self.verification_expires_at):
            return False, "This code has expired. Please request a new one."
        if self.verification_attempts >= max_attempts:
            return False, "Too many failed attempts. Please request a new code."

        valid = bool(re.fullmatch(r"[0-9]{6}", submitted_code)) and check_password_hash(
            self.verification_code_hash, submitted_code
        )
        updates = (
            dict(
                is_verified=True,
                verification_code_hash=None,
                verification_expires_at=None,
                verification_attempts=0,
            )
            if valid
            else dict(verification_attempts=User.verification_attempts + 1)
        )
        result = db.session.execute(
            db.update(User)
            .where(
                User.id == self.id,
                User.password_hash == self.password_hash,
                User.is_verified.is_(False),
                User.verification_code_hash == self.verification_code_hash,
                User.verification_attempts < max_attempts,
            )
            .values(**updates)
        )
        if result.rowcount != 1:
            return False, "This code is no longer active. Please request a new one."
        if valid:
            return True, "Email verified successfully."
        return False, "Invalid verification code."

    def verify_recovery_code(self, submitted_code, max_attempts=5):
        now = datetime.now(timezone.utc)
        if not self.verification_code_hash or not self.verification_expires_at:
            return False, "No active recovery code. Please request a new one."
        if now > to_utc(self.verification_expires_at):
            return False, "This recovery code has expired. Please request a new one."
        if self.verification_attempts >= max_attempts:
            return False, "Too many failed attempts. Please request a new code."

        valid = bool(re.fullmatch(r"[0-9]{6}", submitted_code)) and check_password_hash(
            self.verification_code_hash, submitted_code
        )
        result = db.session.execute(
            db.update(User)
            .where(
                User.id == self.id,
                User.password_hash == self.password_hash,
                User.is_verified.is_(True),
                User.verification_code_hash == self.verification_code_hash,
                User.verification_attempts < max_attempts,
            )
            .values(
                **(
                    dict(
                        verification_code_hash=None,
                        verification_expires_at=None,
                        verification_attempts=0,
                    )
                    if valid
                    else dict(verification_attempts=User.verification_attempts + 1)
                )
            )
        )
        db.session.commit()
        if result.rowcount != 1:
            return False, "This recovery code is no longer active."
        if valid:
            return True, "Logged in with a one-time recovery code."
        return False, "Invalid recovery code."


def new_verification_code(now):
    code = f"{secrets.randbelow(1_000_000):06d}"
    return code, {
        "verification_code_hash": generate_password_hash(code, method="pbkdf2:sha256"),
        "verification_expires_at": now + timedelta(minutes=15),
        "verification_attempts": 0,
        "last_code_sent_at": now,
    }


class Listing(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text, nullable=False)
    price = db.Column(db.Float, nullable=False)
    category = db.Column(db.String(50), nullable=False, default="Other", server_default="Other")

    status = db.Column(
        db.String(20),
        default="Available",
        nullable=False
    )

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    user = db.relationship("User", backref="listings")


class SavedListing(db.Model):
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    listing_id = db.Column(
        db.Integer, db.ForeignKey("listing.id", ondelete="CASCADE"),
        primary_key=True, index=True
    )


MAX_MESSAGE_LENGTH = 2000


class Conversation(db.Model):
    __table_args__ = (
        db.UniqueConstraint("listing_id", "buyer_id"),
        db.CheckConstraint("buyer_id <> seller_id"),
        {"sqlite_autoincrement": True},
    )

    id = db.Column(db.Integer, primary_key=True)
    listing_id = db.Column(
        db.Integer, db.ForeignKey("listing.id", ondelete="CASCADE"), nullable=False
    )
    buyer_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    seller_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )

    listing = db.relationship("Listing")
    buyer = db.relationship("User", foreign_keys=[buyer_id])
    seller = db.relationship("User", foreign_keys=[seller_id])

    def other_participant(self, user_id):
        return self.seller if self.buyer_id == user_id else self.buyer


class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("conversation.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sender_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    content = db.Column(db.String(MAX_MESSAGE_LENGTH), nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    conversation = db.relationship("Conversation")
    sender = db.relationship("User")


CAMPUS_TIMEZONE = ZoneInfo("America/New_York")
MEETUP_LOCATIONS = (
    "University Union main entrance",
    "Albert S. Cook Library main entrance",
    "Center for the Arts main entrance",
)


class Meetup(db.Model):
    __table_args__ = ({"sqlite_autoincrement": True},)

    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("conversation.id", ondelete="CASCADE"), nullable=False, index=True
    )
    proposed_by = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False
    )
    location = db.Column(db.String(100), nullable=False)
    scheduled_at = db.Column(db.DateTime(timezone=True), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending")

    @property
    def campus_time(self):
        return to_utc(self.scheduled_at).astimezone(CAMPUS_TIMEZONE)

    @property
    def active(self):
        return self.status in ("pending", "accepted") and to_utc(
            self.scheduled_at
        ) > datetime.now(timezone.utc)


class Exchange(db.Model):
    __table_args__ = ({"sqlite_autoincrement": True},)

    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("conversation.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # A deleted offered listing leaves the offer history and its type intact.
    offered_listing_id = db.Column(
        db.Integer, db.ForeignKey("listing.id", ondelete="SET NULL"), index=True
    )
    offered_listing = db.relationship("Listing")
    status = db.Column(db.String(20), nullable=False)
    buyer_confirmed = db.Column(db.Boolean, nullable=False, default=False)
    seller_confirmed = db.Column(db.Boolean, nullable=False, default=False)

    @property
    def completed(self):
        return self.buyer_confirmed and self.seller_confirmed


class Post(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    community_id = db.Column(
        db.Integer, db.ForeignKey("communities.id", ondelete="CASCADE"), nullable=False
    )
    author_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False
    )
    title = db.Column(db.String(120), nullable=False)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    community = db.relationship("Community", backref="posts")
    author = db.relationship(
        "User", backref=db.backref("community_posts", passive_deletes="all")
    )


def credential_version(user, purpose):
    return hmac.digest(
        app.secret_key.encode(),
        f"{purpose}:{user.id}:{user.password_hash}".encode(),
        "sha256",
    ).hex()


def current_user():
    user_id = session.get("user_id")
    if user_id is None:
        return None

    user = db.session.get(User, user_id)
    version = session.get("credential_version")
    if user and user.is_verified and version == credential_version(user, "session"):
        return user

    session.clear()
    return None


@app.context_processor
def inject_user():
    user = current_user()
    return {
        "user": user,
        "current_user": user,
        "user_community": community_for_user(user) if user else None,
        "listing_categories": LISTING_CATEGORIES,
        "form_token": session_token,
    }


def session_token(key="form_token"):
    if key not in session:
        session[key] = secrets.token_hex(32)
    return session[key]


def require_csrf(key="form_token"):
    expected = session.get(key)
    submitted = request.form.get("csrf_token", "")
    if not expected or not submitted.isascii() or not secrets.compare_digest(expected, submitted):
        abort(403)


def render_conversation(listing, recipient, messages=(), content="", error=None, **details):
    page = render_template(
        "conversation.html",
        listing=listing,
        recipient=recipient,
        messages=messages,
        content=content,
        error=error,
        csrf_token=session_token("messaging_token"),
        max_message_length=MAX_MESSAGE_LENGTH,
        **details,
    )
    return page, 400 if error else 200


def message_content():
    require_csrf("messaging_token")
    content = request.form.get("content", "").strip()
    if not content:
        return content, "Enter a message."
    if len(content) > MAX_MESSAGE_LENGTH:
        return content, f"Messages can contain up to {MAX_MESSAGE_LENGTH} characters."
    if "\x00" in content:
        return content, "Your message contains an invalid character."

    moderation_result = moderation.moderate_message(content)
    if not moderation_result["allowed"]:
        return content, moderation_result["reason"]

    return content, None


@app.get("/inbox")
def inbox():
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    latest_message = (
        db.select(db.func.max(Message.id))
        .where(Message.conversation_id == Conversation.id)
        .scalar_subquery()
    )
    conversations = db.session.scalars(
        db.select(Conversation)
        .where((Conversation.buyer_id == user.id) | (Conversation.seller_id == user.id))
        .options(
            db.joinedload(Conversation.listing),
            db.joinedload(Conversation.buyer),
            db.joinedload(Conversation.seller),
        )
        .order_by(latest_message.desc())
    ).all()
    return render_template("inbox.html", conversations=conversations, user=user)


@app.route("/listings/<int:listing_id>/contact", methods=["GET", "POST"])
def contact_seller(listing_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    if request.method == "POST":
        content, error = message_content()

    listing = db.get_or_404(Listing, listing_id)
    if listing.user_id is None or listing.user_id == user.id:
        abort(403)

    buyer_id = user.id
    conversations = db.select(Conversation).filter_by(listing_id=listing_id, buyer_id=buyer_id)
    conversation = db.session.scalar(conversations)
    if conversation:
        if request.method == "GET":
            return redirect(url_for("view_conversation", conversation_id=conversation.id))
        if error:
            return show_conversation(conversation, buyer_id, content, error)
        return send_message(conversation, buyer_id, content)
    elif request.method == "GET":
        return render_conversation(listing, listing.user)
    elif error:
        return render_conversation(listing, listing.user, content=content, error=error)

    conversation = Conversation(listing_id=listing_id, buyer_id=buyer_id, seller_id=listing.user_id)
    db.session.add(Message(conversation=conversation, sender_id=buyer_id, content=content))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        # Another first message may have created the thread concurrently.
        conversation = db.session.scalar(conversations)
        if conversation is None:
            db.get_or_404(Listing, listing_id)
            db.get_or_404(User, buyer_id)
            raise
        return send_message(conversation, buyer_id, content)
    return redirect(url_for("view_conversation", conversation_id=conversation.id), code=303)


def show_conversation(conversation, user_id, content="", error=None):
    messages = db.session.scalars(
        db.select(Message)
        .filter_by(conversation_id=conversation.id)
        .options(db.joinedload(Message.sender))
        .order_by(Message.id)
    ).all()
    meetup = latest_activity(Meetup, conversation.id)
    exchange = latest_activity(Exchange, conversation.id)
    available = listing_available(conversation.listing, conversation.seller_id)
    trade_available = trade_is_available(exchange, conversation.buyer_id)
    is_buyer = user_id == conversation.buyer_id
    offered_listings = []
    if available and is_buyer and can_offer_trade(exchange, trade_available):
        offered_listings = db.session.scalars(
            db.select(Listing).filter_by(user_id=user_id, status="Available").order_by(Listing.title)
        ).all()
    return render_conversation(
        conversation.listing, conversation.other_participant(user_id), messages, content, error,
        conversation=conversation, meetup=meetup, meetup_locations=MEETUP_LOCATIONS,
        exchange=exchange, available=available, trade_available=trade_available,
        offered_listings=offered_listings, is_buyer=is_buyer,
    )


def send_message(conversation, sender_id, content):
    conversation_id = conversation.id
    db.session.add(Message(conversation_id=conversation_id, sender_id=sender_id, content=content))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        db.get_or_404(Conversation, conversation_id)
        raise
    return redirect(url_for("view_conversation", conversation_id=conversation_id), code=303)


@app.route("/inbox/<int:conversation_id>", methods=["GET", "POST"])
def view_conversation(conversation_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    conversation = db.first_or_404(
        db.select(Conversation)
        .options(
            db.joinedload(Conversation.listing),
            db.joinedload(Conversation.buyer),
            db.joinedload(Conversation.seller),
        )
        .where(
            Conversation.id == conversation_id,
            (Conversation.buyer_id == user.id) | (Conversation.seller_id == user.id),
        )
    )
    if request.method == "POST":
        content, error = message_content()
        if error:
            return show_conversation(conversation, user.id, content, error)
        return send_message(conversation, user.id, content)
    return show_conversation(conversation, user.id)


def lock_exchange_writes():
    """Serialize marketplace writes that can change exchange eligibility."""
    connection = db.session.connection()
    if connection.dialect.name == "sqlite":
        connection.exec_driver_sql("BEGIN IMMEDIATE")
    elif connection.dialect.name == "postgresql":
        connection.exec_driver_sql("LOCK TABLE listing IN SHARE ROW EXCLUSIVE MODE")


def latest_activity(model, conversation_id):
    return db.session.scalar(
        db.select(model).filter_by(conversation_id=conversation_id).order_by(model.id.desc()).limit(1)
    )


def listing_available(listing, owner_id):
    return listing is not None and listing.user_id == owner_id and listing.status == "Available"


def trade_is_available(exchange, buyer_id):
    return bool(
        exchange and exchange.status in ("pending", "accepted")
        and listing_available(exchange.offered_listing, buyer_id)
    )


def can_offer_trade(exchange, trade_available):
    return exchange is None or (
        exchange.status != "sale" and not exchange.completed and not trade_available
    )


def meetup_time():
    submitted = request.form.get("scheduled_at", "")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}", submitted):
        abort(400, "Enter a campus date and time.")
    try:
        local = datetime.fromisoformat(submitted)
        campus = local.replace(tzinfo=CAMPUS_TIMEZONE)
        if campus.utcoffset() != campus.replace(fold=1).utcoffset():
            abort(400, "Choose a time outside the daylight saving transition.")
        scheduled = campus.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        abort(400, "Enter a valid campus date and time.")
    if scheduled <= datetime.now(timezone.utc):
        abort(400, "Choose a future meetup time.")
    return scheduled


def update_meetup(conversation, user_id, action):
    meetup = latest_activity(Meetup, conversation.id)
    if action == "propose":
        if not listing_available(conversation.listing, conversation.seller_id):
            abort(409, "This listing is no longer available.")
        if meetup and meetup.active:
            abort(409, "Resolve the current meetup before proposing another.")
        location = request.form.get("location")
        if location not in MEETUP_LOCATIONS:
            abort(400, "Choose a designated campus meetup location.")
        db.session.add(Meetup(
            conversation_id=conversation.id, proposed_by=user_id,
            location=location, scheduled_at=meetup_time(),
        ))
        return

    if not meetup or request.form.get("meetup_id", type=int) != meetup.id or not meetup.active:
        abort(409, "This meetup is no longer active.")
    if action == "cancel":
        meetup.status = "cancelled"
        return
    if user_id == meetup.proposed_by:
        abort(403)
    if meetup.status != "pending":
        abort(409, "This meetup already has a response.")
    if action == "accept" and not listing_available(conversation.listing, conversation.seller_id):
        abort(409, "This listing is no longer available.")
    meetup.status = "accepted" if action == "accept" else "declined"


def update_exchange(conversation, user_id, action):
    listing = conversation.listing
    if not listing_available(listing, conversation.seller_id):
        abort(409, "This listing is no longer available.")

    exchange = latest_activity(Exchange, conversation.id)
    is_buyer = user_id == conversation.buyer_id
    trade_available = trade_is_available(exchange, conversation.buyer_id)
    if action == "offer":
        if not is_buyer:
            abort(403)
        if not can_offer_trade(exchange, trade_available):
            abort(409, "An exchange is already in progress.")
        offered_id = request.form.get("listing_id", type=int)
        if offered_id is None or not 0 < offered_id <= 2**63 - 1:
            abort(400, "Choose a listing to offer.")
        offered = db.get_or_404(Listing, offered_id)
        if offered.user_id != user_id:
            abort(403)
        if not listing_available(offered, user_id):
            abort(409, "Your offered listing is no longer available.")
        db.session.add(Exchange(
            conversation_id=conversation.id, offered_listing=offered, status="pending"
        ))
        return

    if action in ("accept", "decline"):
        if is_buyer:
            abort(403)
        if not trade_available or exchange.status != "pending" or (
            request.form.get("exchange_id", type=int) != exchange.id
        ):
            abort(409, "This trade offer is no longer pending.")
        exchange.status = "accepted" if action == "accept" else "declined"
        return

    if action == "confirm-trade":
        if not trade_available or exchange.status != "accepted" or (
            request.form.get("exchange_id", type=int) != exchange.id
        ):
            abort(409, "This trade offer is no longer available for confirmation.")
    elif trade_available:
        abort(409, "This conversation has an active trade offer.")
    elif exchange is None or exchange.status != "sale":
        exchange = Exchange(conversation_id=conversation.id, status="sale")
        db.session.add(exchange)

    confirmation = "buyer_confirmed" if is_buyer else "seller_confirmed"
    if getattr(exchange, confirmation):
        abort(409, "You already confirmed this exchange.")
    setattr(exchange, confirmation, True)
    if exchange.completed:
        listing.status = "Sold"
        if action == "confirm-trade":
            exchange.offered_listing.status = "Sold"


@app.post("/inbox/<int:conversation_id>/<family>/<action>")
def conversation_action(conversation_id, family, action):
    if "user_id" not in session:
        return redirect(url_for("login"))
    try:
        lock_exchange_writes()
        user = current_user()
        if not user:
            db.session.rollback()
            return redirect(url_for("login"))
        require_csrf("messaging_token")
        if conversation_id > 2**63 - 1:
            abort(404)
        conversation = db.first_or_404(db.select(Conversation).where(
            Conversation.id == conversation_id,
            (Conversation.buyer_id == user.id) | (Conversation.seller_id == user.id),
        ))

        if family == "meetup" and action in ("propose", "accept", "decline", "cancel"):
            update_meetup(conversation, user.id, action)
        elif family == "exchange" and action in ("offer", "accept", "decline", "confirm-sale", "confirm-trade"):
            update_exchange(conversation, user.id, action)
        else:
            abort(404)
        db.session.commit()
    except HTTPException:
        db.session.rollback()
        raise
    return redirect(url_for("view_conversation", conversation_id=conversation_id), code=303)


# Password reset token helper
def generate_reset_token(user):
    serializer = URLSafeTimedSerializer(app.config["SECRET_KEY"])
    return serializer.dumps(
        {"user_id": user.id, "version": credential_version(user, "reset")},
        salt="password-reset"
    )


def verify_reset_token(token, max_age=1800):
    serializer = URLSafeTimedSerializer(app.config["SECRET_KEY"])

    try:
        data = serializer.loads(
            token,
            salt="password-reset",
            max_age=max_age
        )
        user = db.session.get(User, data["user_id"])
        if user and data.get("version") == credential_version(user, "reset"):
            return user
    except (BadSignature, KeyError):
        pass
    return None


@app.route("/")
def index():
    q = request.args.get("q", "").strip()
    category = request.args.get("category", "All")
    if category not in LISTING_CATEGORIES:
        category = "All"

    listings = Listing.query.filter_by(status="Available").order_by(Listing.id.desc())
    if category != "All":
        listings = listings.filter_by(category=category)

    if q:
        listings = listings.filter(Listing.title.contains(q))

    user = current_user()
    saved_listing_ids = set()
    if user:
        saved_listing_ids = set(db.session.scalars(
            db.select(SavedListing.listing_id).filter_by(user_id=user.id)
        ))

    return render_template(
        "index.html",
        listings=listings.all(),
        q=q,
        category=category,
        categories=LISTING_CATEGORIES,
        user=user,
        saved_listing_ids=saved_listing_ids,
        csrf_token=session_token("saved_listings_token") if user else None
    )


@app.get("/saved-listings")
def saved_listings():
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    listings = db.session.scalars(
        db.select(Listing)
        .join(SavedListing, SavedListing.listing_id == Listing.id)
        .where(SavedListing.user_id == user.id)
        .order_by(Listing.id.desc())
    ).all()
    return render_template(
        "saved_listings.html", listings=listings, csrf_token=session_token("saved_listings_token")
    )


@app.post("/listings/<int:listing_id>/bookmark")
def bookmark_listing(listing_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    require_csrf("saved_listings_token")

    action = request.form.get("action")
    if action not in ("save", "unsave"):
        abort(400)

    db.get_or_404(Listing, listing_id)
    user_id = user.id
    if action == "save":
        db.session.add(SavedListing(user_id=user_id, listing_id=listing_id))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            db.get_or_404(Listing, listing_id)
            if db.session.get(SavedListing, (user_id, listing_id)) is None:
                raise
    else:
        db.session.execute(
            db.delete(SavedListing).filter_by(user_id=user_id, listing_id=listing_id)
        )
        db.session.commit()

    if request.form.get("from_saved_listings") == "1":
        return redirect(url_for("saved_listings"), code=303)

    q = request.form.get("q")
    category = request.form.get("category")
    return redirect(url_for("index", q=q or None, category=category or None), code=303)


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        require_csrf()
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not username or not email or not password:
            return render_template(
                "register.html",
                error="All fields are required."
            )

        if len(email) > 120 or not re.fullmatch(r"[^@\s]+@(?:[a-z0-9-]+\.)+edu", email):
            return render_template(
                "register.html",
                error="Please use a valid .edu email address."
            )

        if len(username) > 80:
            return render_template("register.html", error="Username cannot exceed 80 characters.")

        if len(password) < 8:
            return render_template(
                "register.html",
                error="Password must be at least 8 characters."
            )

        existing_user = User.query.filter(
            (User.email == email) | (User.username == username)
        ).first()

        if existing_user:
            return render_template(
                "register.html",
                error="Email or username already exists."
            )

        code, verification_fields = new_verification_code(datetime.now(timezone.utc))
        user = User(
            username=username,
            email=email,
            password_hash=generate_password_hash(password, method="pbkdf2:sha256"),
            **verification_fields,
        )

        db.session.add(user)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            if not User.query.filter((User.email == email) | (User.username == username)).first():
                raise
            return render_template("register.html", error="Email or username already exists.")

        session.clear()
        session["pending_verification_id"] = user.id
        session["pending_verification_version"] = credential_version(user, "verification")

        try:
            send_verification_email(user.email, code)
        except Exception:
            app.logger.warning("Verification email delivery failed")
            flash("Account created. Use Resend code to try email delivery again.", "danger")
        else:
            flash("We sent a 6-digit code to your email. Check your junk folder if you don't see it.", "info")

        return redirect(url_for("verify_email"))

    return render_template("register.html")


def pending_verification_user():
    user_id = session.get("pending_verification_id")
    if user_id is None:
        return None

    user = db.session.get(User, user_id)
    version = session.get("pending_verification_version")
    if user and not user.is_verified and version == credential_version(user, "verification"):
        return user

    session.pop("pending_verification_id", None)
    session.pop("pending_verification_version", None)
    return None


@app.route("/verify-email", methods=["GET", "POST"])
def verify_email():
    user = pending_verification_user()
    if not user:
        return redirect(url_for("login"))

    if request.method == "POST":
        require_csrf()
        code = request.form.get("code", "").strip()
        ok, message = user.verify_code(code)
        db.session.commit()

        if ok:
            session.clear()
            flash(message, "success")
            return redirect(url_for("login"))

        flash(message, "danger")

    return render_template("verify_email.html", email=user.email)


@app.route("/resend-code", methods=["POST"])
def resend_code():
    user = pending_verification_user()
    if not user:
        return redirect(url_for("login"))

    require_csrf()
    now = datetime.now(timezone.utc)
    cooldown_end = now - timedelta(seconds=60)
    if user.last_code_sent_at and to_utc(user.last_code_sent_at) > cooldown_end:
        flash("Please wait 60 seconds before requesting another code.", "warning")
        return redirect(url_for("verify_email"))

    code, verification_fields = new_verification_code(now)
    result = db.session.execute(
        db.update(User)
        .where(
            User.id == user.id,
            User.password_hash == user.password_hash,
            User.is_verified.is_(False),
            db.or_(User.last_code_sent_at.is_(None), User.last_code_sent_at <= cooldown_end),
        )
        .values(**verification_fields)
        .execution_options(synchronize_session=False)
    )
    db.session.commit()
    if result.rowcount != 1:
        return redirect(url_for("verify_email"))

    try:
        send_verification_email(user.email, code)
    except Exception:
        app.logger.warning("Verification email delivery failed")
        flash("A new code could not be sent. Please try again.", "danger")
    else:
        flash("A new 6-digit code has been sent.", "info")

    return redirect(url_for("verify_email"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        require_csrf()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        user = User.query.filter_by(email=email).first()

        if not user:
            return render_template("login.html", error="Invalid email or password.")

        if check_password_hash(user.password_hash, password):
            session.clear()
            if not user.is_verified:
                session["pending_verification_id"] = user.id
                session["pending_verification_version"] = credential_version(user, "verification")
                return redirect(url_for("verify_email"))

            session["user_id"] = user.id
            session["credential_version"] = credential_version(user, "session")
            return redirect(url_for("index"))

        recovery_ok, _ = user.verify_recovery_code(password)
        if recovery_ok:
            session.clear()
            session["user_id"] = user.id
            session["credential_version"] = credential_version(user, "session")
            return redirect(url_for("index"))

        return render_template("login.html", error="Invalid email or password.")

    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    require_csrf()
    session.clear()
    return redirect(url_for("index"))


# Account Settings: Update Username
@app.route("/account-settings", methods=["GET", "POST"])
def account_settings():
    user = current_user()
    if not user:
        return redirect(url_for("login"))


    if request.method == "POST":
        require_csrf()
        new_username = request.form.get("username", "").strip()

        if not new_username:
            return render_template(
                "edit_profile.html",
                user=user,
                error="Username cannot be empty."
            )

        if len(new_username) > 80:
            return render_template(
                "edit_profile.html",
                user=user,
                error="Username cannot exceed 80 characters."
            )

        existing_user = User.query.filter(
            User.username == new_username,
            User.id != user.id
        ).first()

        if existing_user:
            return render_template(
                "edit_profile.html",
                user=user,
                error="That username is already taken."
            )

        user.username = new_username
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            if not User.query.filter_by(username=new_username).first():
                raise
            return render_template("edit_profile.html", user=user, error="That username is already taken.")

        return render_template(
            "edit_profile.html",
            user=user,
            message="Username updated successfully!"
        )

    return render_template(
        "edit_profile.html",
        user=user
    )

# Delete User Account
@app.route("/delete-account", methods=["POST"])
def delete_account():
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    require_csrf("delete_account_token")

    Listing.query.filter_by(user_id=user.id).delete()

    db.session.delete(user)
    db.session.commit()

    session.clear()

    return redirect(url_for("index"))


# Password recovery: request a reset link
@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        require_csrf()
        email = request.form.get("email", "").strip().lower()
        user = User.query.filter_by(email=email).first()

        if user and user.is_verified:
            now = datetime.now(timezone.utc)
            code, recovery_fields = new_verification_code(now)
            db.session.execute(
                db.update(User)
                .where(User.id == user.id, User.password_hash == user.password_hash)
                .values(**recovery_fields)
            )
            db.session.commit()

            try:
                send_password_reset_email(user.email, code)
            except Exception:
                app.logger.warning("Password recovery email delivery failed")

        return render_template(
            "forgot_password.html",
            message="If an account exists with that email, you will receive a 6-digit login code."
        )

    return render_template("forgot_password.html")


@app.after_request
def protect_reset_pages(response):
    if request.endpoint == "reset_password":
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
    return response


# Reset password using the token
@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    user = verify_reset_token(token)

    if not user:
        return render_template(
            "forgot_password.html",
            error="This password reset link is invalid or has expired."
        )

    if request.method == "POST":
        require_csrf()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if len(password) < 8:
            return render_template(
                "reset_password.html",
                error="Password must be at least 8 characters."
            )

        if password != confirm_password:
            return render_template(
                "reset_password.html",
                error="Passwords do not match."
            )

        updated = db.session.execute(
            db.update(User)
            .where(User.id == user.id, User.password_hash == user.password_hash)
            .values(password_hash=generate_password_hash(password, method="pbkdf2:sha256"))
        )
        db.session.commit()
        if updated.rowcount != 1:
            return render_template("forgot_password.html", error="This password reset link is invalid or has expired.")

        session.clear()
        return redirect(url_for("login"))

    return render_template("reset_password.html")


@app.route("/buy/<int:listing_id>")
def buy_listing(listing_id):
    listing = db.get_or_404(Listing, listing_id)

    return render_template(
        "buy_listing.html",
        listing=listing,
        user=current_user(),
    )


def parse_listing_price(price):
    price_value = float(price)
    if not math.isfinite(price_value) or price_value < 0:
        raise ValueError("Please enter a valid price.")
    return price_value


@app.route("/create", methods=["GET", "POST"])
def create_listing():
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    if request.method == "POST":
        require_csrf()
        category = request.form.get("category", "Other").strip()
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        price = request.form.get("price", "").strip()

        if not title or not description or not price:
            return render_template(
                "create_listing.html",
                error="All fields are required."
            )

        if category not in LISTING_CATEGORIES:
            return render_template("create_listing.html", error="Please select a valid category.")

        try:
            price_value = parse_listing_price(price)
        except ValueError:
            return render_template(
                "create_listing.html",
                error="Please enter a valid price."
            )

        moderation_result = moderation.moderate_listing(
            title, description
        )

        if not moderation_result["allowed"]:
            return render_template(
                "create_listing.html",
                error=moderation_result["reason"]
            )

        listing = Listing(
            title=title,
            description=description,
            price=price_value,
            category=category,
            user_id=user.id
        )

        db.session.add(listing)
        db.session.commit()

        return redirect(url_for("index"))

    return render_template("create_listing.html")


@app.route("/mark-sold/<int:listing_id>", methods=["POST"])
def mark_sold(listing_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    require_csrf()

    listing = db.get_or_404(Listing, listing_id)

    if listing.user_id != user.id:
        abort(403)

    if listing.status == "Available":
        listing.status = "Sold"
        db.session.commit()

    return redirect(url_for("index"))


@app.route("/edit/<int:listing_id>", methods=["GET", "POST"])
def edit_listing(listing_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    listing = db.get_or_404(Listing, listing_id)

    if listing.user_id != user.id:
        abort(403)

    if request.method == "POST":
        require_csrf()
        category = request.form.get("category", listing.category).strip()
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        price = request.form.get("price", "").strip()

        if not title or not description or not price:
            return render_template(
                "edit_listing.html",
                listing=listing,
                error="All fields are required."
            )

        if category not in LISTING_CATEGORIES:
            return render_template("edit_listing.html", listing=listing, error="Please select a valid category.")

        try:
            price_value = parse_listing_price(price)
        except ValueError:
            return render_template(
                "edit_listing.html",
                listing=listing,
                error="Please enter a valid price."
            )

        moderation_result = moderation.moderate_listing(
            title, description
        )

        if not moderation_result["allowed"]:
            return render_template(
                "edit_listing.html",
                listing=listing,
                error=moderation_result["reason"]
            )

        listing.title = title
        listing.description = description
        listing.price = price_value
        listing.category = category

        db.session.commit()

        return redirect(url_for("index"))

    return render_template(
        "edit_listing.html",
        listing=listing
    )


@app.route("/delete/<int:listing_id>", methods=["POST"])
def delete_listing(listing_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    require_csrf()

    listing = db.get_or_404(Listing, listing_id)

    if listing.user_id != user.id:
        abort(403)

    db.session.delete(listing)
    db.session.commit()

    return redirect(url_for("index"))


@app.get("/my-listings")
def my_listings():
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    status_filter = request.args.get("status", "All")
    if status_filter not in ("All", "Available", "Sold"):
        status_filter = "All"

    all_listings = db.session.scalars(
        db.select(Listing)
        .where(Listing.user_id == user.id)
    ).all()

    listings = all_listings
    if status_filter != "All":
        listings = [listing for listing in all_listings if listing.status == status_filter]

    listings.sort(key=lambda listing: listing.id, reverse=True)

    return render_template(
        "my_listings.html",
        listings=listings,
        status_filter=status_filter,
        total_count=len(all_listings),
        available_count=sum(listing.status == "Available" for listing in all_listings),
        sold_count=sum(listing.status == "Sold" for listing in all_listings),
    )


@communities_bp.route("/<slug>")
def view_community(slug):
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    community = Community.query.filter_by(slug=slug).first()
    if not community:
        abort(404)

    if community_for_user(user) != community:
        flash("Join this community to view it.", "warning")
        return redirect(url_for("index"))

    posts = db.session.scalars(
        db.select(Post)
        .where(Post.community_id == community.id)
        .options(db.joinedload(Post.author))
        .order_by(Post.created_at.desc(), Post.id.desc())
    ).all()

    return render_template(
        "community.html",
        community=community,
        posts=posts,
        member_count=sum(
            member.is_verified and community_for_user(member) == community
            for member in community.members
        ),
    )


@communities_bp.route("/<slug>/posts", methods=["POST"])
def create_community_post(slug):
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    require_csrf()

    community = Community.query.filter_by(slug=slug).first_or_404()
    if community_for_user(user) != community:
        abort(403)

    title = request.form.get("title", "").strip()
    content = request.form.get("content", "").strip()

    if not title or not content:
        flash("A post title and message are required.", "danger")
        return redirect(url_for("communities.view_community", slug=slug))

    if len(title) > 120:
        flash("Post titles must be 120 characters or fewer.", "danger")
        return redirect(url_for("communities.view_community", slug=slug))

    if len(content) > 4000:
        flash("Posts must be 4000 characters or fewer.", "danger")
        return redirect(url_for("communities.view_community", slug=slug))

    moderation_result = moderation.moderate_post(title, content)
    if not moderation_result["allowed"]:
        flash(moderation_result["reason"], "danger")
        return redirect(url_for("communities.view_community", slug=slug))

    db.session.add(Post(
        community_id=community.id,
        author_id=user.id,
        title=title,
        content=content,
    ))
    db.session.commit()

    flash("Your community post was published.", "success")
    return redirect(url_for("communities.view_community", slug=slug), code=303)


@communities_bp.route("/<slug>/posts/<int:post_id>/delete", methods=["POST"])
def delete_community_post(slug, post_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    require_csrf()

    community = Community.query.filter_by(slug=slug).first_or_404()
    if community_for_user(user) != community:
        abort(403)

    post = db.session.scalar(db.select(Post).where(Post.id == post_id, Post.community_id == community.id))
    if post is None:
        abort(404)
    if post.author_id != user.id:
        abort(403)

    db.session.delete(post)
    db.session.commit()
    flash("Your post was deleted.", "success")
    return redirect(url_for("communities.view_community", slug=slug), code=303)


@communities_bp.route("/join-my-community", methods=["POST"])
def join_my_community():
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    require_csrf()

    membership = community_for_user(user)
    if membership:
        return redirect(url_for("communities.view_community", slug=membership.slug))

    domain = email_domain(user.email)
    community = Community.query.filter_by(email_domain=domain).first()
    if not community and domain == TOWSON_COMMUNITY["email_domain"]:
        community = Community(**TOWSON_COMMUNITY)
        db.session.add(community)

    if not community:
        flash("This community has not been created yet.", "danger")
        return redirect(url_for("index"))

    user.community = community
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        community = Community.query.filter_by(email_domain=domain).first()
        if not community:
            raise
        user.community = community
        db.session.commit()

    flash(f"Welcome to {community.name}!", "success")
    return redirect(url_for("communities.view_community", slug=community.slug))


app.register_blueprint(communities_bp)


def seed_towson_community():
    domain = TOWSON_COMMUNITY["email_domain"]
    towson = Community.query.filter_by(email_domain=domain).first()
    if not towson:
        db.session.add(Community(**TOWSON_COMMUNITY))
    elif towson.logo_path != TOWSON_COMMUNITY["logo_path"]:
        towson.logo_path = TOWSON_COMMUNITY["logo_path"]
    db.session.commit()


class MarketplaceRequestHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        if getattr(self, "path", "").startswith("/reset-password/"):
            self.log("info", '"%s /reset-password/[redacted]" %s %s', self.command, code, size)
            return
        super().log_request(code, size)


if __name__ == "__main__":
    from migrate_db import migrate_database

    with app.app_context():
        migrate_database(db.engine, db.metadata)
        seed_towson_community()

    app.run(request_handler=MarketplaceRequestHandler)
