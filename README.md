# Campus Marketplace

Campus Marketplace is a COSC 412 Software Engineering project at Towson University. Students can browse and save listings, contact sellers, organize campus meetups, trade items, and post in their campus community.

## Installation

Use Python 3.12, matching CI. From the repository root on macOS or Linux:

```bash
python3.12 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install pytest
```

## Configuration

Set environment variables in the shell or in a local, ignored `.env` file. Shell values take precedence. Keep deployment secrets in the hosting environment or secret manager.

| Variable | Purpose and default |
| --- | --- |
| `DATABASE_URL` | SQLAlchemy URL. Defaults to `sqlite:///marketplace.db`, resolved as `instance/marketplace.db`. SQLite is the tested backend. To choose a file explicitly, use `sqlite:////absolute/path/to/marketplace.db`. |
| `SECRET_KEY` | Stable random value for signed sessions and reset links. Generate one privately with `python -c 'import secrets; print(secrets.token_hex(32))'`. Without this setting, both expire on restart and separate worker processes use different keys. |
| `PUBLIC_BASE_URL` | Browser-facing origin, default `http://localhost:5000`. Set your HTTPS origin in deployments so reset links point to the right host and session cookies are secure. |
| `OPENAI_API_KEY` | Key for listing creation and editing through the OpenAI moderation API with `omni-moderation-latest`. Listing writes fail if moderation is unavailable or flags the content. |
| `MAIL_USERNAME` | SMTP login used to send verification and password reset messages. |
| `MAIL_PASSWORD` | Gmail app password. The mailer requires 16 characters after removing spaces. |
| `MAIL_SERVER`, `MAIL_PORT` | SMTP host and STARTTLS port. Default `smtp.gmail.com` and `587`. |
| `MAIL_DEFAULT_SENDER` | Sender email, defaulting to `MAIL_USERNAME`. |

The development server redacts password reset URLs from access logs. Configure the same redaction in any WSGI server, reverse proxy, or access logging system because reset URLs contain bearer tokens.

## Database migrations and startup

Confirm the database target and back up existing data before a deployment migration. Run this command with the same configuration the server will use:

```bash
python migrate_db.py
```

The migration initializes an empty database or upgrades existing tables in place and can be rerun. It retains existing categories and verification status. Listings from a schema without categories receive `Other`. Accounts from a schema without verification can sign in and request a code to verify their email.

For local development, start the app and open http://localhost:5000:

```bash
python app.py
```

This entry point runs the migration and initializes the Towson community before serving. For a deployment that imports `app:app`, run the migration as a separate step before serving traffic. The Towson community is also initialized on the first eligible join.

## Local demo

From the repository root with the virtual environment active:

```bash
python seed_demo.py
DATABASE_URL="sqlite:///$PWD/instance/demo.db" PUBLIC_BASE_URL=http://127.0.0.1:5000 python app.py
```

Open http://127.0.0.1:5000. Each fictional student uses the password **`CampusDemo2026!`**.

| Email | What to try |
| --- | --- |
| `maya@campus.example` | Browse saved listings, see a sold listing in My Listings, and open the monitor conversation where Maya proposed a meetup and offered her calculator. |
| `leo@campus.example` | Accept or decline the monitor meetup and trade offer from Messages. |
| `sam@campus.example` | Open the biology textbook conversation to see an accepted meetup and trade. |
| `nina@campus.example` | Reply to Sam, confirm the other side of the trade, and browse the Demo Campus posts. |

The demo uses pre-verified accounts on a reserved `.example` domain. Seeding, signing in, and trying the seeded messages, trades, meetups, and community features require no external credentials. Listing creation and editing still use the configured moderation service. Use an inbox you control for live registration or password recovery checks.

The seed command ignores the application's database setting. It creates a new file under `instance/` and refuses to replace an existing file. For another copy with fresh meetup dates:

```bash
python seed_demo.py --name demo-fresh
DATABASE_URL="sqlite:///$PWD/instance/demo-fresh.db" PUBLIC_BASE_URL=http://127.0.0.1:5000 python app.py
```

Keep demo databases local because their passwords are public. Use separate browser profiles or a private window to act as both participants.

### Meetups, sales, and trades

- Either participant can propose a future meetup in Eastern time at a designated campus location. The other participant can accept or decline, and either can cancel an active meetup.
- For a sale, both participants confirm after the exchange. The second confirmation marks the listing sold. Sellers can also use **Mark Sold**.
- To trade, a buyer offers one of their available listings and the seller responds. Once both confirm the accepted trade, both listings are marked sold. A pending or accepted offer leaves the items available elsewhere. A sale or deletion can make an offer unavailable.

## Testing

```bash
python -m pip check
python -m pytest -v
```

The full suite uses temporary SQLite databases. It exercises migrations, listing management and search, saved listings, messaging, meetup and exchange state transitions, concurrent confirmations, campus membership and posts, verification, password reset, and account deletion. GitHub Actions runs it on pushes and pull requests.

**Mocked integration checks.** Tests stub OpenAI and SMTP. They cover moderation allow, flag, and failure behavior, and validate the app's verification and reset workflows and generated email. They need no service credentials.

**Live smoke checks.** In a local or staging database, use a configured OpenAI key and submit or edit a harmless listing through the UI to check live moderation. With SMTP configured, register using a test `.edu` mailbox you control, verify the received code, then request and use a password reset link. Confirm delivery and verify that the reset link points to the configured origin. Record service success or failure without copying credentials, codes, or reset URLs into logs or reports.
