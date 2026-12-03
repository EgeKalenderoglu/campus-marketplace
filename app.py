from dotenv import load_dotenv
load_dotenv()

from datetime import datetime, timedelta, timezone
import math
import os
import secrets
import sqlite3
from flask import Flask, Blueprint, render_template, flash, request, redirect, url_for, session, abort
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from mailer import send_verification_email

import moderation

app = Flask(__name__)

app.config["MAIL_SERVER"] = os.environ.get("MAIL_SERVER", "smtp.gmail.com")
app.config["MAIL_PORT"] = int(os.environ.get("MAIL_PORT", "587"))
app.config["MAIL_USERNAME"] = os.environ.get("MAIL_USERNAME")
app.config["MAIL_PASSWORD"] = os.environ.get("MAIL_PASSWORD")
app.config["MAIL_DEFAULT_SENDER"] = os.environ.get(
    "MAIL_DEFAULT_SENDER", os.environ.get("MAIL_USERNAME")
)

app.config["SECRET_KEY"] = os.environ.get(
    "SECRET_KEY", "dev-secret-change-before-deployment"
)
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

# def extract_exact_domain(email: str) -> str | None:
#   if not email or "@" not in email:
#     return None
#   return email.strip().lower().split("@")[-1]

def to_utc(value):
    """Return a timezone-aware UTC datetime for SQLite-loaded values."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


with app.app_context():
    event.listen(db.engine, "connect", enable_sqlite_foreign_keys)

communities_bp = Blueprint("communities", __name__, url_prefix="/communities")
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

  # Automatically gives you a list of all User objects in this community
  members = db.relationship(
      "User", back_populates="community", lazy="selectin"
  )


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

    # Automatically gives you the Community object this user belongs to
    community = db.relationship("Community", back_populates="members")

    # Verification code fields
    verification_code_hash = db.Column(db.String(255), nullable=True)
    verification_expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    verification_attempts = db.Column(db.Integer, default=0, nullable=False)
    last_code_sent_at = db.Column(db.DateTime(timezone=True), nullable=True)

    def generate_verification_code(self, ttl_minutes: int = 15) -> str:
        """Generates a cryptographically secure 6-digit code and stores its hash."""
        code = f"{secrets.randbelow(1_000_000):06d}"
        now = datetime.now(timezone.utc)

        self.verification_code_hash = generate_password_hash(code, method="pbkdf2:sha256")
        self.verification_expires_at = now + timedelta(minutes=ttl_minutes)
        self.verification_attempts = 0
        self.last_code_sent_at = now
        return code

    def verify_code(self, submitted_code: str, max_attempts: int = 5) -> tuple[bool, str]:
        """Validates the submitted 6-digit code."""
        now = datetime.now(timezone.utc)

        if not self.verification_code_hash or not self.verification_expires_at:
            return False, "No active verification code. Please request a new one."

        if now > to_utc(self.verification_expires_at):
            return False, "This code has expired. Please request a new one."

        if self.verification_attempts >= max_attempts:
            return False, "Too many failed attempts. Please request a new code."

        if not check_password_hash(self.verification_code_hash, submitted_code.strip()):
            self.verification_attempts += 1
            return False, "Invalid verification code."

        # Success: mark verified and clear temporary code fields
        self.is_verified = True
        self.verification_code_hash = None
        self.verification_expires_at = None
        self.verification_attempts = 0
        return True, "Email verified successfully."


class Listing(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text, nullable=False)
    price = db.Column(db.Float, nullable=False)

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
    author = db.relationship("User", backref="community_posts")


def current_user():
    user_id = session.get("user_id")
    return db.session.get(User, user_id) if user_id is not None else None

@app.context_processor
def inject_user():
    user = current_user()
    return {"user": user, "current_user": user}

def saved_listings_token():
    if "saved_listings_token" not in session:
        session["saved_listings_token"] = secrets.token_hex(32)
    return session["saved_listings_token"]


def verify_messaging_csrf():
    expected = session.get("messaging_token")
    submitted = request.form.get("csrf_token", "")
    if not expected or not submitted.isascii() or not secrets.compare_digest(expected, submitted):
        abort(403)


def render_conversation(listing, recipient, messages=(), content="", error=None):
    if "messaging_token" not in session:
        session["messaging_token"] = secrets.token_hex(32)
    page = render_template(
        "conversation.html",
        listing=listing,
        recipient=recipient,
        messages=messages,
        content=content,
        error=error,
        csrf_token=session["messaging_token"],
        max_message_length=MAX_MESSAGE_LENGTH,
    )
    return page, 400 if error else 200


def message_content():
    verify_messaging_csrf()
    content = request.form.get("content", "").strip()
    if not content:
        return content, "Enter a message."
    if len(content) > MAX_MESSAGE_LENGTH:
        return content, f"Messages can contain up to {MAX_MESSAGE_LENGTH} characters."
    if "\x00" in content:
        return content, "Your message contains an invalid character."
    return content, None


@app.get("/inbox")
def inbox():
    user = current_user()
    if not user:
        session.clear()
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
        session.clear()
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
    return render_conversation(
        conversation.listing, conversation.other_participant(user_id), messages, content, error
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
        session.clear()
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


# Password reset token helper
def generate_reset_token(user):
    serializer = URLSafeTimedSerializer(app.config["SECRET_KEY"])
    return serializer.dumps(
        {"user_id": user.id},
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
        return db.session.get(User, data["user_id"])

    except (BadSignature, SignatureExpired, KeyError):
        return None


@app.route("/")
def index():
    q = request.args.get("q", "")
    listings = Listing.query.order_by(Listing.id.desc())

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
        user=user,
        saved_listing_ids=saved_listing_ids,
        csrf_token=saved_listings_token() if user else None
    )


@app.get("/saved-listings")
def saved_listings():
    user = current_user()
    if not user:
        session.clear()
        return redirect(url_for("login"))

    listings = db.session.scalars(
        db.select(Listing)
        .join(SavedListing, SavedListing.listing_id == Listing.id)
        .where(SavedListing.user_id == user.id)
        .order_by(Listing.id.desc())
    ).all()
    return render_template(
        "saved_listings.html", listings=listings, csrf_token=saved_listings_token()
    )


@app.post("/listings/<int:listing_id>/bookmark")
def bookmark_listing(listing_id):
    user = current_user()
    if not user:
        session.clear()
        return redirect(url_for("login"))

    expected_token = session.get("saved_listings_token")
    submitted_token = request.form.get("csrf_token", "")
    if (
        not expected_token
        or not submitted_token.isascii()
        or not secrets.compare_digest(expected_token, submitted_token)
    ):
        abort(403)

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
    return redirect(url_for("index", q=q or None), code=303)


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not username or not email or not password:
            return render_template(
                "register.html",
                error="All fields are required."
            )

        if not email.endswith(".edu"):
            return render_template(
                "register.html",
                error="Please use a valid .edu email address."
            )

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

        user = User(
            username=username,
            email=email,
            password_hash=generate_password_hash(password, method="pbkdf2:sha256")
        )
        code = user.generate_verification_code(ttl_minutes=15)

        db.session.add(user)
        db.session.commit()

        session.clear()
        session["pending_verification_email"] = user.email

        try:
            send_verification_email(user.email, code)
        except Exception as error:
            flash(f"Account created, but the verification email could not be sent: {error}", "danger")
        else:
            flash("We sent a 6-digit code to your email. Check Junk if you dont see it.", "info")

        return redirect(url_for("verify_email"))

    return render_template("register.html")

@app.route("/verify-email", methods=["GET", "POST"])
def verify_email():
    email = session.get("pending_verification_email")
    if not email:
        return redirect(url_for("register"))

    user = User.query.filter_by(email=email).first()
    if not user:
        return redirect(url_for("register"))

    if request.method == "POST":
        code = request.form.get("code", "").strip()
        ok, message = user.verify_code(code)
        db.session.commit()

        if ok:
            session.pop("pending_verification_email", None)
            flash(message, "success")
            return redirect(url_for("login"))

        flash(message, "danger")

    return render_template("verify_email.html", email=email)


@app.route("/resend-code", methods=["POST"])
def resend_code():
    email = session.get("pending_verification_email")
    user = User.query.filter_by(email=email).first() if email else None

    if not user or user.is_verified:
        return redirect(url_for("register"))

    # 60-second cooldown to prevent spam and Outlook rate-limiting
    now = datetime.now(timezone.utc)
    if user.last_code_sent_at and (now - to_utc(user.last_code_sent_at)) < timedelta(seconds=60):
        flash("Please wait 60 seconds before requesting another code.", "warning")
        return redirect(url_for("verify_email"))

    code = user.generate_verification_code(ttl_minutes=15)
    db.session.commit()

    try:
        send_verification_email(user.email, code)
    except Exception as error:
        flash(f"A new code could not be sent: {error}", "danger")
    else:
        flash("A new 6-digit code has been sent.", "info")

    return redirect(url_for("verify_email"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        user = User.query.filter_by(email=email).first()

        if not user or not check_password_hash(
            user.password_hash, password
        ):
            return render_template(
                "login.html",
                error="Invalid email or password."
            )

        session.clear()
        session["user_id"] = user.id

        return redirect(url_for("index"))

    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("index"))


# Account Settings: Update Username
@app.route("/account-settings", methods=["GET", "POST"])
def account_settings():
    if "user_id" not in session:
        return redirect(url_for("login"))

    user = db.session.get(User, session["user_id"])

    if not user:
        session.clear()
        return redirect(url_for("login"))

    if "delete_account_token" not in session:
        session["delete_account_token"] = secrets.token_hex(32)

    if request.method == "POST":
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
        db.session.commit()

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
    if "user_id" not in session:
        return redirect(url_for("login"))

    user = db.session.get(User, session["user_id"])

    if not user:
        session.clear()
        return redirect(url_for("login"))

    expected_token = session.get("delete_account_token")
    submitted_token = request.form.get("csrf_token", "")

    if (
        not expected_token
        or not submitted_token.isascii()
        or not secrets.compare_digest(expected_token, submitted_token)
    ):
        abort(403)

    Listing.query.filter_by(user_id=user.id).delete()

    db.session.delete(user)
    db.session.commit()

    session.clear()

    return redirect(url_for("index"))


# Password recovery: request a reset link
@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        user = User.query.filter_by(email=email).first()

        if user:
            token = generate_reset_token(user)
            reset_link = url_for(
                "reset_password",
                token=token,
                _external=True
            )

            print("\nPASSWORD RESET LINK:")
            print(reset_link)
            print("This link expires in 30 minutes.\n")

        return render_template(
            "forgot_password.html",
            message="If an account exists with that email, a reset link has been generated. Check the application terminal."
        )

    return render_template("forgot_password.html")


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

        user.password_hash = generate_password_hash(password, method="pbkdf2:sha256")
        db.session.commit()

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
    if "user_id" not in session:
        return redirect(url_for("login"))

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        price = request.form.get("price", "").strip()

        if not title or not description or not price:
            return render_template(
                "create_listing.html",
                error="All fields are required."
            )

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
            user_id=session["user_id"]
        )

        db.session.add(listing)
        db.session.commit()

        return redirect(url_for("index"))

    return render_template("create_listing.html")


@app.route("/mark-sold/<int:listing_id>", methods=["POST"])
def mark_sold(listing_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    listing = db.get_or_404(Listing, listing_id)

    if listing.user_id != session["user_id"]:
        abort(403)

    if listing.status == "Available":
        listing.status = "Sold"
        db.session.commit()

    return redirect(url_for("index"))


@app.route("/edit/<int:listing_id>", methods=["GET", "POST"])
def edit_listing(listing_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    listing = db.get_or_404(Listing, listing_id)

    if listing.user_id != session["user_id"]:
        abort(403)

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        price = request.form.get("price", "").strip()

        if not title or not description or not price:
            return render_template(
                "edit_listing.html",
                listing=listing,
                error="All fields are required."
            )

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

        db.session.commit()

        return redirect(url_for("index"))

    return render_template(
        "edit_listing.html",
        listing=listing
    )


@app.route("/delete/<int:listing_id>", methods=["POST"])
def delete_listing(listing_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    listing = db.get_or_404(Listing, listing_id)

    if listing.user_id != session["user_id"]:
        abort(403)

    db.session.delete(listing)
    db.session.commit()

    return redirect(url_for("index"))


@app.get("/my-listings")
def my_listings():
    user = current_user()
    if not user:
        session.clear()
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
        session.clear()
        return redirect(url_for("login"))

    community = Community.query.filter_by(slug=slug).first()
    if not community:
        abort(404)

    if user.community_id != community.id:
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
        member_count=len(community.members),
    )


@communities_bp.route("/<slug>/posts", methods=["POST"])
def create_community_post(slug):
    user = current_user()
    if not user:
        session.clear()
        return redirect(url_for("login"))

    community = Community.query.filter_by(slug=slug).first_or_404()
    if user.community_id != community.id:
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
        session.clear()
        return redirect(url_for("login"))

    community = Community.query.filter_by(slug=slug).first_or_404()
    if user.community_id != community.id:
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
        session.clear()
        return redirect(url_for("login"))

    if user.community:
        return redirect(url_for("communities.view_community", slug=user.community.slug))

    email_parts = user.email.strip().lower().rsplit("@", 1)
    domain = email_parts[-1] if len(email_parts) == 2 else ""
    community = Community.query.filter_by(email_domain=domain).first()

    if not community and domain == "students.towson.edu":
        community = Community(
            name="Towson University",
            slug="towson",
            email_domain=domain,
            description="Official campus community for Towson students.",
            logo_path="assets/towson.png",
        )
        db.session.add(community)

    if not community:
        flash("This community has not been created yet.", "danger")
        return redirect(url_for("index"))

    if community.slug == "towson":
        community.logo_path = "assets/towson.png"

    user.community = community
    db.session.commit()

    flash(f"Welcome to {community.name}!", "success")
    return redirect(url_for("communities.view_community", slug=community.slug))


app.register_blueprint(communities_bp)


if __name__ == "__main__":
    with app.app_context():
        db.create_all()
        towson = Community.query.filter_by(email_domain="students.towson.edu").first()
        if not towson:
            towson = Community(
                name="Towson University",
                slug="towson",
                email_domain="students.towson.edu",
                description="Official campus community for Towson students.",
                logo_path="assets/towson.png",
            )
            db.session.add(towson)
        else:
            towson.logo_path = "assets/towson.png"
        db.session.commit()

    app.run(debug=True)
