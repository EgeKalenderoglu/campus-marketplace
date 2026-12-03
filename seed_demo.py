"""Build a fresh, local-only demo database without opening an application database."""

import argparse
from datetime import datetime, time, timedelta, timezone
import os
from pathlib import Path
import shlex
from tempfile import TemporaryDirectory

from werkzeug.security import generate_password_hash

DEMO_DOMAIN = "campus.example"
DEMO_PASSWORD = "CampusDemo2026!"
DEMO_USERS = ("maya", "leo", "nina", "sam")
INSTANCE_DIR = Path(__file__).resolve().parent / "instance"


def populate_demo():
    from app import (
        CAMPUS_TIMEZONE, MEETUP_LOCATIONS, Community, Conversation, Exchange,
        Listing, Meetup, Message, Post, SavedListing, User, db,
    )

    community = Community(
        name="Demo Campus",
        slug="demo-campus",
        email_domain=DEMO_DOMAIN,
        description="A fictional student community for the Campus Marketplace demo.",
    )
    students = {
        name: User(
            username=name,
            email=f"{name}@{DEMO_DOMAIN}",
            password_hash=generate_password_hash(DEMO_PASSWORD, method="pbkdf2:sha256"),
            is_verified=True,
            community=community,
        )
        for name in DEMO_USERS
    }

    listings = {}
    listing_data = [
        ("monitor", "leo", "24-inch IPS monitor", "HDMI cable and adjustable stand included. No dead pixels.", 65, "Electronics"),
        ("calculator", "maya", "TI-84 Plus calculator", "Working graphing calculator with slide cover and fresh batteries.", 38, "Electronics"),
        ("biology", "nina", "Intro biology textbook", "Light highlighting in the first three chapters. No access code.", 28, "Textbooks"),
        ("lamp", "sam", "Adjustable LED desk lamp", "Three brightness settings. Fits a small dorm desk.", 15, "Furniture"),
        ("jacket", "leo", "Packable rain jacket, medium", "Navy shell with a hood. Clean and ready for rainy walks to class.", 20, "Clothing"),
        ("racket", "maya", "Tennis racket and sleeve", "Adult 27-inch racket with a recently replaced grip.", 25, "Sports & Recreation"),
        ("notebooks", "nina", "Three unused lab notebooks", "Graph paper with numbered pages. Selling as a set.", 9, "School Supplies"),
        ("kettle", "sam", "1-liter electric kettle", "Automatic shutoff. Includes the base and power cord.", 12, "Other"),
        ("desk", "maya", "Compact folding study desk", "Folds flat for storage and fits in a small dorm room.", 30, "Furniture"),
    ]
    for key, owner, title, description, price, category in listing_data:
        listings[key] = Listing(
            title=title, description=description, price=price, category=category,
            user=students[owner],
        )
    listings["desk"].status = "Sold"
    db.session.add_all(listings.values())
    db.session.flush()

    for buyer, item in (("maya", "monitor"), ("maya", "biology"), ("leo", "racket"), ("nina", "kettle")):
        db.session.add(SavedListing(user_id=students[buyer].id, listing_id=listings[item].id))

    monitor_thread = Conversation(listing=listings["monitor"], buyer=students["maya"], seller=students["leo"])
    biology_thread = Conversation(listing=listings["biology"], buyer=students["sam"], seller=students["nina"])
    db.session.add_all([monitor_thread, biology_thread])
    db.session.flush()

    now = datetime.now(timezone.utc)
    messages = [
        (monitor_thread, "maya", "Hi Leo, is the monitor still available? Would you consider trading for my TI-84?"),
        (monitor_thread, "leo", "It is! I have a stats class next term, so I'm interested. I can bring the HDMI cable."),
        (biology_thread, "sam", "Does the biology book have the chapter on cell signaling?"),
        (biology_thread, "nina", "Yes, it's chapter 11 in this edition. I can bring the book to the library."),
    ]
    for offset, (thread, sender, content) in enumerate(messages):
        db.session.add(Message(
            conversation=thread, sender=students[sender], content=content,
            created_at=now - timedelta(hours=4) + timedelta(minutes=offset),
        ))

    campus_today = now.astimezone(CAMPUS_TIMEZONE).date()
    for days, thread, proposer, location, status in (
        (2, monitor_thread, "maya", MEETUP_LOCATIONS[0], "pending"),
        (4, biology_thread, "nina", MEETUP_LOCATIONS[1], "accepted"),
    ):
        db.session.add(Meetup(
            conversation_id=thread.id, proposed_by=students[proposer].id,
            location=location, status=status,
            scheduled_at=datetime.combine(
                campus_today + timedelta(days=days), time(14, 30), CAMPUS_TIMEZONE
            ).astimezone(timezone.utc),
        ))

    db.session.add_all([
        Exchange(conversation_id=monitor_thread.id, offered_listing=listings["calculator"], status="pending"),
        Exchange(conversation_id=biology_thread.id, offered_listing=listings["kettle"], status="accepted"),
        Post(community=community, author=students["nina"], title="Textbook swap this Friday",
             content="Bring books from last semester to the student union at noon. Please include the edition when you post."),
        Post(community=community, author=students["leo"], title="Study group for intro statistics",
             content="We're meeting at the library on Wednesday at 4 p.m. Bring a calculator and a practice problem."),
        Post(community=community, author=students["maya"], title="Extra moving boxes",
             content="I have three flattened boxes left over from move-in. Message me through my calculator listing if you need them."),
    ])
    db.session.commit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="demo", help="New database name inside instance/ (default: demo)")
    args = parser.parse_args()
    if not args.name.isascii() or not args.name.replace("-", "").isalnum() or not args.name.startswith("demo"):
        parser.error("--name must start with demo and contain only ASCII letters, digits, or hyphens")

    destination = INSTANCE_DIR / f"{args.name}.db"
    if os.path.lexists(destination):
        parser.error(f"{destination} already exists. Use a new --name, such as demo-fresh.")

    INSTANCE_DIR.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix=".demo-seed-", dir=INSTANCE_DIR) as temporary_dir:
        staging = Path(temporary_dir) / "seed.db"
        os.environ["DATABASE_URL"] = f"sqlite:///{staging}"
        from app import app, db

        with app.app_context():
            try:
                db.create_all()
                populate_demo()
            finally:
                db.session.remove()
                db.engine.dispose()

        # Publish atomically. A concurrent seed or an existing symlink cannot be replaced.
        try:
            os.link(staging, destination)
        except FileExistsError:
            parser.error(f"{destination} already exists. Choose a new --name.")

    database_url = shlex.quote(f"sqlite:///{destination}")
    print(f"Created {destination}")
    print(f"DATABASE_URL={database_url} PUBLIC_BASE_URL=http://127.0.0.1:5000 python app.py")
    print("Demo logins:", ", ".join(f"{name}@{DEMO_DOMAIN}" for name in DEMO_USERS))
    print(f"Demo password: {DEMO_PASSWORD}")


if __name__ == "__main__":
    main()
