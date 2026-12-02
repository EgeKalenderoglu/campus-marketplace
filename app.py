
from dotenv import load_dotenv
load_dotenv()

import math
import os
import secrets
import sqlite3
from flask import Flask, render_template, request, redirect, url_for, session, abort
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

import moderation

app = Flask(__name__)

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


with app.app_context():
    event.listen(db.engine, "connect", enable_sqlite_foreign_keys)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)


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


def current_user():
    user_id = session.get("user_id")
    return db.session.get(User, user_id) if user_id is not None else None


def saved_listings_token():
    if "saved_listings_token" not in session:
        session["saved_listings_token"] = secrets.token_hex(32)
    return session["saved_listings_token"]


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
            password_hash=generate_password_hash(password)
        )

        db.session.add(user)
        db.session.commit()

        session.clear()
        session["user_id"] = user.id

        return redirect(url_for("index"))

    return render_template("register.html")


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

        user.password_hash = generate_password_hash(password)
        db.session.commit()

        return redirect(url_for("login"))

    return render_template("reset_password.html")


@app.route("/buy/<int:listing_id>")
def buy_listing(listing_id):
    listing = db.get_or_404(Listing, listing_id)

    return render_template(
        "buy_listing.html",
        listing=listing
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


if __name__ == "__main__":
    with app.app_context():
        db.create_all()

    app.run(debug=True)
