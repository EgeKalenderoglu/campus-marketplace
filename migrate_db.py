"""Upgrade an existing marketplace database or initialize a new one."""

from sqlalchemy import inspect


# The remaining tables were introduced with their complete schemas. create_all
# creates them when absent, while these alterations upgrade existing tables.
COLUMN_UPGRADES = {
    "user": {
        "is_verified": "BOOLEAN NOT NULL DEFAULT FALSE",
        "community_id": "INTEGER REFERENCES communities(id)",
        "role": "VARCHAR(20) DEFAULT 'member'",
        "verification_code_hash": "VARCHAR(255)",
        "verification_expires_at": "DATETIME",
        "verification_attempts": "INTEGER NOT NULL DEFAULT 0",
        "last_code_sent_at": "DATETIME",
    },
    "listing": {
        "user_id": 'INTEGER REFERENCES "user"(id)',
        "status": "VARCHAR(20) NOT NULL DEFAULT 'Available'",
        "category": "VARCHAR(50) NOT NULL DEFAULT 'Other'",
    },
}


def migrate_database(engine, metadata):
    with engine.begin() as connection:
        sqlite = connection.dialect.name == "sqlite"
        if sqlite:
            # SQLite's legacy transaction mode does not begin a transaction for DDL.
            connection.exec_driver_sql("BEGIN IMMEDIATE")

        metadata.create_all(connection)
        inspector = inspect(connection)
        for table, upgrades in COLUMN_UPGRADES.items():
            existing = {column["name"] for column in inspector.get_columns(table)}
            for name, definition in upgrades.items():
                if name not in existing:
                    if connection.dialect.name == "postgresql":
                        definition = definition.replace("DATETIME", "TIMESTAMP WITH TIME ZONE")
                    connection.exec_driver_sql(f'ALTER TABLE "{table}" ADD COLUMN {name} {definition}')


def main():
    from app import app, db

    with app.app_context():
        migrate_database(db.engine, db.metadata)
    print("Database schema is up to date.")


if __name__ == "__main__":
    main()
