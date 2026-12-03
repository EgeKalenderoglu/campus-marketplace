# Campus Marketplace

Campus Marketplace is a web application developed for COSC 412 Software Engineering at Towson University. The application is designed to provide students with a simple marketplace for creating and searching item listings.

## Current Features

- Create, search, filter, and save marketplace listings with categories and AI moderation.
- Register with email verification, recover a password, and participate in campus communities.
- Message a seller from a listing and return to the thread through **Messages**.
- Schedule campus meetups, confirm completed exchanges, and offer trades from an existing conversation.

## Meetups, Sales, and Trades

- Open **Campus meetup** in a conversation. Either participant can propose a future date and time in Eastern time at a designated Towson location. The other participant can accept or decline, and either participant can cancel an upcoming meetup. The campus options are the University Union, Albert S. Cook Library, and Center for the Arts main entrances.
- Open **Exchange and trade** after a sale. The buyer and seller each confirm once. The second confirmation marks the listing sold. A meetup is optional.
- To barter, the buyer selects one of their own available listings and sends an offer. The seller accepts or declines. After the trade takes place, both participants confirm and both listings are marked sold together.
- Each conversation can have one active meetup and one active trade offer. A pending or accepted offer leaves both items available elsewhere. If either item sells or is deleted, the trade can no longer complete. Sellers can still use the existing manual **Mark Sold** action.

## Technologies

- Python
- Flask
- Flask-SQLAlchemy
- SQLite
- HTML/CSS
- Pytest
- GitHub Actions

## Project Structure

```text
campus-marketplace/
├── app.py
├── requirements.txt
├── static/
├── templates/
├── tests/
│   ├── conftest.py
│   ├── test_create_listing.py
│   └── test_search.py
└── .github/
    └── workflows/
        └── tests.yml
```

## Setup

Clone the repository:

```bash
git clone https://github.com/EgeKalenderoglu/campus-marketplace.git
cd campus-marketplace
```

Create and activate a virtual environment:

```bash
python3 -m venv venv
source venv/bin/activate
```

Install the dependencies:

```bash
python -m pip install -r requirements.txt
```

Set `SECRET_KEY` to a stable, random value. Without it, sessions and reset links expire when the process restarts. Set `PUBLIC_BASE_URL` to the browser-facing origin. Local development defaults to `http://localhost:5000`. An HTTPS origin enables secure session cookies. Redact password reset paths in any reverse proxy or WSGI access logs because the URL contains a bearer token.

Set `MAIL_USERNAME` and `MAIL_PASSWORD` for email verification and password recovery. The mailer defaults to Gmail SMTP on port 587 and uses a Gmail app password. `MAIL_SERVER`, `MAIL_PORT`, and `MAIL_DEFAULT_SENDER` can override the SMTP host, port, and sender.

Start the application at `http://localhost:5000`:

```bash
python app.py
```

Startup upgrades the configured database. For deployments that import the Flask app through a WSGI server, run the migration separately against the configured `DATABASE_URL` before serving traffic:

```bash
python migrate_db.py
```

The migration can be run repeatedly. It creates the meetup and exchange tables alongside existing conversations and messages. Existing listing categories and verification status are retained. Listings without a category receive `Other`. Accounts from schemas that predate verification must verify their email. They can sign in with their password to reach the verification screen and request a code.

## Automated Testing

```bash
venv/bin/python -m pytest -v
```

Tests use a temporary SQLite database and stub external SMTP and AI calls. Coverage includes listings, filters, moderation, saved listings, messaging, email verification, password recovery, account deletion, campus communities, meetup validation, trade offers, concurrent exchange confirmation, and schema upgrades.

## Continuous Integration

GitHub Actions automatically runs the test suite when code is pushed or when a pull request is opened.

This helps verify that new changes do not break existing functionality before they are merged into the main branch.

## Development Workflow

New work should be completed on a separate Git branch.

Typical workflow:

```text
Create feature branch
        ↓
Make changes
        ↓
Run tests
        ↓
Push branch to GitHub
        ↓
Open pull request
        ↓
GitHub Actions runs tests
        ↓
Review and merge into main
```